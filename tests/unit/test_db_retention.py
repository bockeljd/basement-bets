"""Unit tests for safe DB retention pruning, index deduplication, and maintenance workflow."""

import inspect
import os
import re
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("REQUIRE_DATABASE", "0")


def _sqlite_equivalent_sql(pg_sql: str, lock_cutoff_expr: str) -> str:
    """Adapt PostgreSQL-only syntax in build_odds_prune_sql for in-memory SQLite verification."""
    sql = pg_sql
    sql = sql.replace("WHERE id = ANY(%s)", "WHERE id IN (SELECT id FROM target_id_list)")
    sql = sql.replace("e.start_time - INTERVAL '30 minutes'", lock_cutoff_expr)
    return sql


def test_odds_prune_sql_preserves_open_lock_close_in_sqlite():
    from src.scripts.prune_db_retention import build_odds_prune_sql

    pg_count_sql = build_odds_prune_sql(dry_run=True)
    pg_delete_sql = build_odds_prune_sql(dry_run=False)

    assert "ROW_NUMBER() OVER" in pg_count_sql
    assert "rn_open" in pg_count_sql and "rn_lock" in pg_count_sql and "rn_close" in pg_count_sql
    assert "DELETE FROM odds_snapshots" in pg_delete_sql
    assert "SELECT COUNT(*) FROM to_delete" in pg_count_sql

    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE events (id TEXT PRIMARY KEY, start_time INTEGER)")
    db.execute(
        """
        CREATE TABLE odds_snapshots (
            id INTEGER PRIMARY KEY,
            event_id TEXT,
            book TEXT,
            market_type TEXT,
            side TEXT,
            captured_at INTEGER
        )
        """
    )
    db.execute("CREATE TABLE target_id_list (id TEXT PRIMARY KEY)")

    # T = 10_000; lock cutoff T-30m = 8_200
    tip = 10_000
    lock_cutoff = tip - 1800  # 8_200

    # Event 1: full pre-tip timeline + post-tip rows
    db.execute("INSERT INTO events VALUES ('ev_full', ?)", (tip,))
    db.execute("INSERT INTO target_id_list VALUES ('ev_full')")
    db.executemany(
        "INSERT INTO odds_snapshots VALUES (?, 'ev_full', 'fanduel', 'SPREAD', 'AWAY', ?)",
        [
            (1, 2000),   # open -> KEEP
            (2, 5000),   # intermediate -> DELETE
            (3, 8100),   # T-30m lock (latest <= 8200) -> KEEP
            (4, 9000),   # intermediate late -> DELETE
            (5, 9900),   # close (latest < 10000) -> KEEP
            (6, 10200),  # post-tip -> DELETE
            (7, 11000),  # post-tip -> DELETE
        ],
    )

    # Event 2: no ticks in final 30m -> lock == close, keeps open + lock/close (2 rows)
    db.execute("INSERT INTO events VALUES ('ev_no_late', ?)", (tip,))
    db.execute("INSERT INTO target_id_list VALUES ('ev_no_late')")
    db.executemany(
        "INSERT INTO odds_snapshots VALUES (?, 'ev_no_late', 'draftkings', 'TOTAL', 'OVER', ?)",
        [
            (11, 3000),  # open -> KEEP
            (12, 6000),  # intermediate -> DELETE
            (13, 8000),  # lock == close (<= 8200 and < 10000) -> KEEP
        ],
    )

    # Event 3: only post-tip rows -> keeps earliest (rn_open = 1)
    db.execute("INSERT INTO events VALUES ('ev_post_only', ?)", (tip,))
    db.execute("INSERT INTO target_id_list VALUES ('ev_post_only')")
    db.executemany(
        "INSERT INTO odds_snapshots VALUES (?, 'ev_post_only', 'consensus', 'SPREAD', 'HOME', ?)",
        [
            (21, 10100),  # earliest overall -> KEEP
            (22, 10500),  # later post-tip -> DELETE
        ],
    )

    # Event 4: NOT in target_id_list (recent event) -> untouched even if many rows
    db.execute("INSERT INTO events VALUES ('ev_recent', ?)", (tip,))
    db.executemany(
        "INSERT INTO odds_snapshots VALUES (?, 'ev_recent', 'fanduel', 'SPREAD', 'HOME', ?)",
        [(31, 2000), (32, 4000), (33, 6000), (34, 9500)],
    )

    count_sql = _sqlite_equivalent_sql(pg_count_sql, "(e.start_time - 1800)")
    delete_sql = _sqlite_equivalent_sql(pg_delete_sql, "(e.start_time - 1800)")

    would_delete = db.execute(count_sql).fetchone()[0]
    assert would_delete == 6  # ids 2, 4, 6, 7, 12, 22

    db.execute(delete_sql)
    remaining_by_event = {}
    for eid, sid in db.execute("SELECT event_id, id FROM odds_snapshots ORDER BY id"):
        remaining_by_event.setdefault(eid, []).append(sid)

    assert remaining_by_event["ev_full"] == [1, 3, 5]
    assert remaining_by_event["ev_no_late"] == [11, 13]
    assert remaining_by_event["ev_post_only"] == [21]
    assert remaining_by_event["ev_recent"] == [31, 32, 33, 34]


def test_find_redundant_odds_indexes_checks_duplicates_and_constraints():
    from src.scripts.prune_db_retention import find_redundant_odds_indexes

    def _conn_with_rows(rows):
        cur = MagicMock()
        cur.fetchall.return_value = rows
        cur.__enter__ = MagicMock(return_value=cur)
        cur.__exit__ = MagicMock(return_value=False)
        conn = MagicMock()
        conn.cursor.return_value = cur
        return conn

    # Only ONE unique index on snapshot_key + NO ix_odds_lookup -> neither ux nor idx_snap_event dropped
    conn1 = _conn_with_rows(
        [
            ("ux_odds_snapshots_snapshot_key", True, False, ["snapshot_key"]),
            ("idx_snap_event", False, False, ["event_id"]),
            ("idx_snap_created", False, False, ["created_at"]),
        ]
    )
    assert find_redundant_odds_indexes(conn1) == ["idx_snap_created"]

    # Two unique indexes on snapshot_key + ix_odds_lookup present -> drops ux, idx_snap_event, idx_snap_created
    conn2 = _conn_with_rows(
        [
            ("odds_snapshots_snapshot_key_key", True, True, ["snapshot_key"]),
            ("ux_odds_snapshots_snapshot_key", True, False, ["snapshot_key"]),
            ("idx_snap_event", False, False, ["event_id"]),
            ("ix_odds_lookup", False, False, ["event_id", "market_type", "side", "captured_at"]),
            ("idx_snap_created", False, False, ["created_at"]),
        ]
    )
    assert find_redundant_odds_indexes(conn2) == [
        "ux_odds_snapshots_snapshot_key",
        "idx_snap_event",
        "idx_snap_created",
    ]


def test_prune_ephemeral_tables_preserves_quota_and_latest_rows():
    from src.scripts.prune_db_retention import prune_ephemeral_tables

    executed = []

    class FakeCur:
        def __init__(self):
            self._last_sql = ""
            self._last_params = ()

        def execute(self, sql, params=()):
            self._last_sql = sql
            self._last_params = params
            executed.append((sql, params))
            self.rowcount = 12

        def fetchone(self):
            if "to_regclass" in self._last_sql:
                return ("public.ok",)
            if "ORDER BY as_of_ts DESC" in self._last_sql:
                return ("latest-enrich-uuid",)
            return (0,)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    conn = MagicMock()
    conn.cursor.side_effect = lambda: FakeCur()

    res = prune_ephemeral_tables(conn, ephemeral_keep_days=30, cache_keep_days=7, dry_run=False)
    assert set(res.keys()) == {
        "api_cache",
        "action_game_enrichment",
        "action_props",
        "agent_traces",
        "job_runs",
        "action_splits",
        "council_signals",
        "app_error_events",
    }

    all_sql = "\n".join(sql for sql, _ in executed)
    assert "key NOT LIKE 'odds_api:quota:%%'" in all_sql
    assert "id <> %s" in all_sql
    assert "DISTINCT ON (job_name)" in all_sql
    assert any(params == (60, 5000) for _, params in executed)
    assert any(params == (30, "latest-enrich-uuid", 5000) for _, params in executed)


def test_reclaim_space_falls_back_to_reindex_when_vacuum_full_fails():
    from src.scripts.prune_db_retention import reclaim_space

    statements = []

    class FakeCur:
        def __init__(self):
            self._last_sql = ""

        def execute(self, sql, params=None):
            self._last_sql = sql
            statements.append(sql.strip())
            if sql.strip().startswith("VACUUM (FULL"):
                raise RuntimeError("DiskFull: project size limit (1024 MB) exceeded")

        def fetchone(self):
            if "to_regclass" in self._last_sql:
                return ("public.odds_snapshots",)
            if "pg_database_size" in self._last_sql:
                return (800 * 1024 * 1024,)
            if "pg_total_relation_size" in self._last_sql:
                return (500 * 1024 * 1024,)
            return (0,)

        def fetchall(self):
            if "FROM pg_index ix" in self._last_sql:
                return [("odds_snapshots_pkey",), ("ix_odds_lookup",)]
            return []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake_conn = MagicMock()
    fake_conn.cursor.side_effect = lambda: FakeCur()
    fake_conn.__enter__ = MagicMock(return_value=fake_conn)
    fake_conn.__exit__ = MagicMock(return_value=False)

    with patch("src.scripts.prune_db_retention.get_admin_db_connection", return_value=fake_conn):
        res = reclaim_space(
            tables_pruned=["odds_snapshots"],
            compact=True,
            auto_compact_mb=750,
            dry_run=False,
        )

    assert fake_conn.autocommit is True
    assert res["vacuumed"] == ["odds_snapshots"]
    assert res["compacted"] == []
    assert res["reindexed"] == ["odds_snapshots_pkey", "ix_odds_lookup"]
    assert "REINDEX INDEX public.odds_snapshots_pkey;" in statements
    assert "REINDEX INDEX public.ix_odds_lookup;" in statements


def test_reclaim_space_recovers_when_vacuum_analyze_hits_disk_full():
    from src.scripts.prune_db_retention import reclaim_space

    statements = []
    odds_vac_attempts = {"n": 0}

    class FakeCur:
        def __init__(self):
            self._last_sql = ""

        def execute(self, sql, params=None):
            self._last_sql = sql
            s = sql.strip()
            statements.append(s)
            if s == "VACUUM (ANALYZE) public.odds_snapshots;":
                odds_vac_attempts["n"] += 1
                if odds_vac_attempts["n"] == 1:
                    raise RuntimeError("DiskFull: project size limit (1024 MB) has been exceeded")

        def fetchone(self):
            if "to_regclass" in self._last_sql:
                return ("public.tbl",)
            if "pg_database_size" in self._last_sql:
                return (900 * 1024 * 1024,)
            if "action_game_enrichment" in self._last_sql:
                return (120 * 1024 * 1024,)
            if "pg_total_relation_size" in self._last_sql:
                return (550 * 1024 * 1024,)
            return (0,)

        def fetchall(self):
            if "FROM pg_index ix" in self._last_sql:
                return [("odds_snapshots_pkey",), ("idx_snap_captured",), ("ix_odds_lookup",)]
            return []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake_conn = MagicMock()
    fake_conn.cursor.side_effect = lambda: FakeCur()
    fake_conn.__enter__ = MagicMock(return_value=fake_conn)
    fake_conn.__exit__ = MagicMock(return_value=False)

    with patch("src.scripts.prune_db_retention.get_admin_db_connection", return_value=fake_conn):
        res = reclaim_space(
            tables_pruned=["odds_snapshots", "action_game_enrichment"],
            compact=True,
            auto_compact_mb=750,
            dry_run=False,
        )

    assert "DROP INDEX IF EXISTS public.idx_snap_captured;" in statements
    assert "DROP INDEX IF EXISTS public.ix_odds_lookup;" in statements
    assert "VACUUM (FULL, ANALYZE) public.action_game_enrichment;" in statements
    assert "VACUUM (FULL, ANALYZE) public.odds_snapshots;" in statements
    assert any("CREATE INDEX IF NOT EXISTS idx_snap_captured" in s for s in statements)
    assert any("CREATE INDEX IF NOT EXISTS ix_odds_lookup" in s for s in statements)
    assert "action_game_enrichment" in res["compacted"]
    assert "odds_snapshots" in res["compacted"]


def test_init_snapshots_db_avoids_redundant_indexes():
    from src import database

    src_text = inspect.getsource(database.init_snapshots_db)
    assert "idx_snap_event" not in src_text
    assert "idx_snap_created" not in src_text
    assert "IF NOT EXISTS (" in src_text
    assert "ix_odds_lookup" in src_text
    assert "idx_snap_captured" in src_text


def test_db_maintenance_workflow_yaml_valid():
    wf_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "db_maintenance.yml"
    assert wf_path.exists()
    raw = wf_path.read_text(encoding="utf-8")

    # No tabs allowed in YAML indentation
    assert "\t" not in raw

    try:
        import yaml  # type: ignore

        data = yaml.safe_load(raw)
        on_block = data.get("on") if "on" in data else data.get(True)
        assert isinstance(on_block, dict)
        assert on_block["schedule"] == [{"cron": "30 9 * * *"}]
        inputs = on_block["workflow_dispatch"]["inputs"]
        assert set(inputs.keys()) >= {"odds_keep_days", "ephemeral_keep_days", "compact", "dry_run"}
        assert "prune_db_retention.py" in str(data["jobs"]["maintain"]["steps"][-1]["run"])
    except ImportError:
        assert "cron: '30 9 * * *'" in raw
        for key in ("odds_keep_days:", "ephemeral_keep_days:", "compact:", "dry_run:"):
            assert re.search(rf"^\s+{re.escape(key)}", raw, re.MULTILINE)
        assert "src/scripts/prune_db_retention.py" in raw
        assert "${{ secrets.DATABASE_URL }}" in raw
