"""Safe Neon PostgreSQL retention pruning and space reclamation.

Prunes historical intermediate `odds_snapshots` ticks (preserving open, T-30m lock,
and closing quotes per event/book/market/side), trims selected high-volume ephemeral
tables, drops known redundant `odds_snapshots` indexes, and runs VACUUM / compaction
with DiskFull-safe fallback.
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
from typing import Any, Dict, List, Optional, Sequence

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../../")))

from src.database import get_admin_db_connection

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_BYTES_PER_MB = 1024.0 * 1024.0


def _validate_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Unsafe SQL identifier: {name!r}")
    return name


def _table_exists(conn, table_name: str) -> bool:
    ident = _validate_ident(table_name)
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s);", (f"public.{ident}",))
        row = cur.fetchone()
    if not row:
        return False
    val = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    return val is not None


def _row_val(row: Any, key: str, idx: int = 0) -> Any:
    if row is None:
        return None
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[key]
    except Exception:
        return row[idx]


def collect_db_stats(conn) -> Dict[str, Any]:
    """Collect total DB size, top 25 public relations, and odds_snapshots indexes."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT pg_database_size(current_database()) AS db_bytes,
                   pg_size_pretty(pg_database_size(current_database())) AS db_pretty
            """
        )
        size_row = cur.fetchone()
        db_bytes = int(_row_val(size_row, "db_bytes", 0) or 0)
        db_pretty = str(_row_val(size_row, "db_pretty", 1) or "")

        cur.execute(
            """
            SELECT c.relname,
                   c.relkind,
                   pg_total_relation_size(c.oid) AS total_bytes,
                   pg_size_pretty(pg_total_relation_size(c.oid)) AS total_pretty,
                   pg_relation_size(c.oid) AS table_bytes,
                   pg_indexes_size(c.oid) AS idx_bytes,
                   COALESCE(s.n_live_tup, c.reltuples::bigint, 0) AS live_rows,
                   COALESCE(s.n_dead_tup, 0) AS dead_rows
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            LEFT JOIN pg_stat_all_tables s ON s.relid = c.oid
            WHERE n.nspname = 'public'
              AND c.relkind IN ('r', 'm')
            ORDER BY pg_total_relation_size(c.oid) DESC
            LIMIT 25
            """
        )
        rel_rows = cur.fetchall() or []

        cur.execute(
            """
            SELECT idx_cls.relname AS index_name,
                   pg_relation_size(idx_cls.oid) AS index_bytes,
                   pg_size_pretty(pg_relation_size(idx_cls.oid)) AS index_pretty,
                   ix.indisunique AS is_unique,
                   EXISTS (
                       SELECT 1 FROM pg_constraint con WHERE con.conindid = ix.indexrelid
                   ) AS is_constraint,
                   i.indexdef AS indexdef
            FROM pg_index ix
            JOIN pg_class tbl ON tbl.oid = ix.indrelid
            JOIN pg_namespace n ON n.oid = tbl.relnamespace
            JOIN pg_class idx_cls ON idx_cls.oid = ix.indexrelid
            LEFT JOIN pg_indexes i
              ON i.schemaname = 'public'
             AND i.tablename = tbl.relname
             AND i.indexname = idx_cls.relname
            WHERE n.nspname = 'public'
              AND tbl.relname = 'odds_snapshots'
            ORDER BY pg_relation_size(idx_cls.oid) DESC
            """
        )
        idx_rows = cur.fetchall() or []

    relations = [
        {
            "relname": _row_val(r, "relname", 0),
            "relkind": _row_val(r, "relkind", 1),
            "total_bytes": int(_row_val(r, "total_bytes", 2) or 0),
            "total_pretty": _row_val(r, "total_pretty", 3),
            "table_bytes": int(_row_val(r, "table_bytes", 4) or 0),
            "idx_bytes": int(_row_val(r, "idx_bytes", 5) or 0),
            "live_rows": int(_row_val(r, "live_rows", 6) or 0),
            "dead_rows": int(_row_val(r, "dead_rows", 7) or 0),
        }
        for r in rel_rows
    ]
    odds_indexes = [
        {
            "index_name": _row_val(r, "index_name", 0),
            "index_bytes": int(_row_val(r, "index_bytes", 1) or 0),
            "index_pretty": _row_val(r, "index_pretty", 2),
            "is_unique": bool(_row_val(r, "is_unique", 3)),
            "is_constraint": bool(_row_val(r, "is_constraint", 4)),
            "indexdef": _row_val(r, "indexdef", 5),
        }
        for r in idx_rows
    ]
    return {
        "db_bytes": db_bytes,
        "db_mb": round(db_bytes / _BYTES_PER_MB, 2),
        "db_pretty": db_pretty,
        "relations": relations,
        "odds_indexes": odds_indexes,
    }


def print_db_stats(conn, label: str) -> Dict[str, Any]:
    """Print database size, top relations, and odds_snapshots index sizes."""
    stats = collect_db_stats(conn)
    print(f"\n=== DB STATS ({label}) ===")
    print(f"Total DB size: {stats['db_mb']:.2f} MB ({stats['db_pretty']}, {stats['db_bytes']} bytes)")
    print("Top public tables / materialized views:")
    for rel in stats["relations"]:
        t_mb = rel["table_bytes"] / _BYTES_PER_MB
        i_mb = rel["idx_bytes"] / _BYTES_PER_MB
        tot_mb = rel["total_bytes"] / _BYTES_PER_MB
        print(
            f"  - {rel['relname']} [{rel['relkind']}]: total={tot_mb:.2f} MB "
            f"(table={t_mb:.2f} MB, idx={i_mb:.2f} MB) live={rel['live_rows']} dead={rel['dead_rows']}"
        )
    if stats["odds_indexes"]:
        print("odds_snapshots indexes:")
        for ix in stats["odds_indexes"]:
            flags = []
            if ix["is_unique"]:
                flags.append("UNIQUE")
            if ix["is_constraint"]:
                flags.append("CONSTRAINT")
            flag_str = f" ({', '.join(flags)})" if flags else ""
            print(
                f"  - {ix['index_name']}: {ix['index_bytes'] / _BYTES_PER_MB:.2f} MB"
                f"{flag_str} -> {ix['indexdef']}"
            )
    return stats


def find_redundant_odds_indexes(conn) -> List[str]:
    """Return redundant odds_snapshots index names that can be safely dropped."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT idx_cls.relname AS index_name,
                   ix.indisunique AS is_unique,
                   EXISTS (
                       SELECT 1 FROM pg_constraint con WHERE con.conindid = ix.indexrelid
                   ) AS is_constraint,
                   ARRAY(
                       SELECT a.attname
                       FROM unnest(ix.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord)
                       JOIN pg_attribute a ON a.attrelid = tbl.oid AND a.attnum = k.attnum
                       ORDER BY k.ord
                   ) AS cols
            FROM pg_index ix
            JOIN pg_class tbl ON tbl.oid = ix.indrelid
            JOIN pg_namespace n ON n.oid = tbl.relnamespace
            JOIN pg_class idx_cls ON idx_cls.oid = ix.indexrelid
            WHERE n.nspname = 'public'
              AND tbl.relname = 'odds_snapshots'
              AND ix.indisvalid
            ORDER BY idx_cls.relname ASC
            """
        )
        rows = cur.fetchall() or []

    parsed: List[Dict[str, Any]] = []
    for r in rows:
        cols_raw = _row_val(r, "cols", 3) or []
        cols = [str(c) for c in cols_raw]
        parsed.append(
            {
                "index_name": str(_row_val(r, "index_name", 0)),
                "is_unique": bool(_row_val(r, "is_unique", 1)),
                "is_constraint": bool(_row_val(r, "is_constraint", 2)),
                "cols": cols,
            }
        )

    by_name = {item["index_name"]: item for item in parsed}
    redundant: List[str] = []

    # 1. Duplicate unique index on (snapshot_key)
    snap_key_uniques = [
        item
        for item in parsed
        if item["is_unique"] and item["cols"] == ["snapshot_key"]
    ]
    ux_item = by_name.get("ux_odds_snapshots_snapshot_key")
    if len(snap_key_uniques) >= 2 and ux_item and not ux_item["is_constraint"]:
        redundant.append("ux_odds_snapshots_snapshot_key")

    # 2. idx_snap_event is a strict prefix of ix_odds_lookup(event_id, market_type, side, captured_at DESC)
    idx_event = by_name.get("idx_snap_event")
    idx_lookup = by_name.get("ix_odds_lookup")
    if idx_event and idx_lookup and not idx_event["is_constraint"]:
        redundant.append("idx_snap_event")

    # 3. Unused standalone created_at index
    idx_created = by_name.get("idx_snap_created")
    if idx_created and not idx_created["is_constraint"]:
        redundant.append("idx_snap_created")

    return redundant


def drop_redundant_odds_indexes(conn, dry_run: bool = False) -> List[str]:
    """Drop redundant odds_snapshots indexes immediately (commits per drop)."""
    if not _table_exists(conn, "odds_snapshots"):
        return []
    targets = find_redundant_odds_indexes(conn)
    if not targets:
        print("[prune_db_retention] No redundant odds_snapshots indexes found.")
        return []

    if dry_run:
        print(f"[prune_db_retention] [DRY-RUN] Would drop redundant odds_snapshots indexes: {targets}")
        return targets

    dropped: List[str] = []
    for idx_name in targets:
        safe_idx = _validate_ident(idx_name)
        with conn.cursor() as cur:
            cur.execute(f"DROP INDEX IF EXISTS public.{safe_idx};")
        conn.commit()
        dropped.append(safe_idx)
        print(f"[prune_db_retention] Dropped redundant index public.{safe_idx}")
    return dropped


def build_odds_prune_sql(dry_run: bool) -> str:
    """Build SQL to count or delete intermediate odds_snapshots while keeping open, T-30m lock, and close."""
    cte = """
    WITH target_events AS (
        SELECT id, start_time
        FROM events
        WHERE id = ANY(%s)
          AND start_time IS NOT NULL
    ),
    ranked AS (
        SELECT
            o.id,
            ROW_NUMBER() OVER (
                PARTITION BY o.event_id, COALESCE(o.book, ''), COALESCE(o.market_type, ''), COALESCE(o.side, '')
                ORDER BY o.captured_at ASC, o.id ASC
            ) AS rn_open,
            CASE
                WHEN o.captured_at <= e.start_time - INTERVAL '30 minutes' THEN
                    ROW_NUMBER() OVER (
                        PARTITION BY o.event_id, COALESCE(o.book, ''), COALESCE(o.market_type, ''), COALESCE(o.side, ''),
                                     (o.captured_at <= e.start_time - INTERVAL '30 minutes')
                        ORDER BY o.captured_at DESC, o.id DESC
                    )
            END AS rn_lock,
            CASE
                WHEN o.captured_at < e.start_time THEN
                    ROW_NUMBER() OVER (
                        PARTITION BY o.event_id, COALESCE(o.book, ''), COALESCE(o.market_type, ''), COALESCE(o.side, ''),
                                     (o.captured_at < e.start_time)
                        ORDER BY o.captured_at DESC, o.id DESC
                    )
            END AS rn_close
        FROM odds_snapshots o
        JOIN target_events e ON e.id = o.event_id
    ),
    to_delete AS (
        SELECT id
        FROM ranked
        WHERE COALESCE(rn_open, 0) <> 1
          AND COALESCE(rn_lock, 0) <> 1
          AND COALESCE(rn_close, 0) <> 1
    )
    """
    if dry_run:
        return cte + "\nSELECT COUNT(*) FROM to_delete;"
    return cte + "\nDELETE FROM odds_snapshots WHERE id IN (SELECT id FROM to_delete);"


def _vacuum_table_autocommit(table_name: str, analyze: bool = False) -> None:
    safe_tbl = _validate_ident(table_name)
    stmt = f"VACUUM (ANALYZE) public.{safe_tbl};" if analyze else f"VACUUM public.{safe_tbl};"
    with get_admin_db_connection() as admin_conn:
        admin_conn.autocommit = True
        with admin_conn.cursor() as cur:
            cur.execute(stmt)


def prune_odds_snapshots(
    conn,
    odds_keep_days: int,
    batch_events: int = 200,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Prune intermediate odds_snapshots for events older than `odds_keep_days`."""
    if not _table_exists(conn, "odds_snapshots") or not _table_exists(conn, "events"):
        return {"candidate_events": 0, "batches": 0, "deleted": 0, "dry_run": dry_run}

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT e.id
            FROM events e
            WHERE e.start_time IS NOT NULL
              AND e.start_time < NOW() - make_interval(days => %s)
              AND EXISTS (SELECT 1 FROM odds_snapshots o WHERE o.event_id = e.id)
            ORDER BY e.start_time ASC
            """,
            (int(odds_keep_days),),
        )
        rows = cur.fetchall() or []

    event_ids = [str(_row_val(r, "id", 0)) for r in rows]
    sql = build_odds_prune_sql(dry_run=dry_run)
    chunk_size = max(1, int(batch_events))

    total_deleted = 0
    since_vacuum = 0
    batches = 0

    for idx in range(0, len(event_ids), chunk_size):
        chunk = event_ids[idx : idx + chunk_size]
        batches += 1
        with conn.cursor() as cur:
            cur.execute(sql, (chunk,))
            if dry_run:
                row = cur.fetchone()
                n = int(_row_val(row, "count", 0) or 0)
            else:
                n = int(cur.rowcount or 0)
        if not dry_run:
            conn.commit()
        total_deleted += n
        since_vacuum += n

        if (not dry_run) and batches % 10 == 0 and since_vacuum >= 50000:
            print(
                f"[prune_db_retention] odds_snapshots progress: batches={batches} "
                f"deleted={total_deleted}; running intermediate VACUUM"
            )
            _vacuum_table_autocommit("odds_snapshots", analyze=False)
            since_vacuum = 0

    action_word = "would delete" if dry_run else "deleted"
    print(
        f"[prune_db_retention] odds_snapshots: candidate_events={len(event_ids)} "
        f"batches={batches} {action_word}={total_deleted} (keep_days={odds_keep_days})"
    )
    return {
        "candidate_events": len(event_ids),
        "batches": batches,
        "deleted": total_deleted,
        "dry_run": dry_run,
    }


def _batched_delete(
    conn,
    table_name: str,
    where_sql: str,
    params: Sequence[Any],
    dry_run: bool = False,
    batch_size: int = 5000,
) -> int:
    safe_tbl = _validate_ident(table_name)
    if dry_run:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM public.{safe_tbl} WHERE {where_sql};", tuple(params))
            row = cur.fetchone()
            return int(_row_val(row, "count", 0) or 0)

    deleted_total = 0
    while True:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                DELETE FROM public.{safe_tbl}
                WHERE ctid IN (
                    SELECT ctid FROM public.{safe_tbl}
                    WHERE {where_sql}
                    LIMIT %s
                );
                """,
                tuple(params) + (int(batch_size),),
            )
            n = int(cur.rowcount or 0)
        conn.commit()
        deleted_total += n
        if n < int(batch_size):
            break
    return deleted_total


def prune_ephemeral_tables(
    conn,
    ephemeral_keep_days: int,
    cache_keep_days: int,
    dry_run: bool = False,
) -> Dict[str, int]:
    """Prune old rows from safe ephemeral/cache/log tables in committed batches."""
    results: Dict[str, int] = {}

    # 1. api_cache (preserve odds_api:quota:% state keys!)
    if _table_exists(conn, "api_cache"):
        n = _batched_delete(
            conn,
            "api_cache",
            "timestamp IS NOT NULL AND timestamp < EXTRACT(EPOCH FROM NOW() - make_interval(days => %s)) "
            "AND key NOT LIKE 'odds_api:quota:%%'",
            (int(cache_keep_days),),
            dry_run=dry_run,
        )
        results["api_cache"] = n

    # 2. action_game_enrichment (preserve newest row by as_of_ts)
    if _table_exists(conn, "action_game_enrichment"):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM public.action_game_enrichment ORDER BY as_of_ts DESC NULLS LAST, id DESC LIMIT 1;"
            )
            latest_row = cur.fetchone()
        latest_id = _row_val(latest_row, "id", 0)
        if latest_id is not None:
            n = _batched_delete(
                conn,
                "action_game_enrichment",
                "as_of_ts IS NOT NULL AND as_of_ts < NOW() - make_interval(days => %s) AND id <> %s",
                (min(int(ephemeral_keep_days), 7), latest_id),
                dry_run=dry_run,
            )
        else:
            n = 0
        results["action_game_enrichment"] = n

    # 3. action_props
    if _table_exists(conn, "action_props"):
        n = _batched_delete(
            conn,
            "action_props",
            "as_of_ts IS NOT NULL AND as_of_ts < NOW() - make_interval(days => %s)",
            (int(ephemeral_keep_days),),
            dry_run=dry_run,
        )
        results["action_props"] = n

    # 4. agent_traces
    if _table_exists(conn, "agent_traces"):
        n = _batched_delete(
            conn,
            "agent_traces",
            "timestamp IS NOT NULL AND timestamp < NOW() - make_interval(days => %s)",
            (int(ephemeral_keep_days),),
            dry_run=dry_run,
        )
        results["agent_traces"] = n

    # 5. job_runs (keep at least 60 days + newest row per job_name)
    if _table_exists(conn, "job_runs"):
        job_keep_days = max(60, int(ephemeral_keep_days))
        n = _batched_delete(
            conn,
            "job_runs",
            "started_at IS NOT NULL AND started_at < NOW() - make_interval(days => %s) "
            "AND id NOT IN ("
            "    SELECT DISTINCT ON (job_name) id FROM public.job_runs "
            "    ORDER BY job_name, started_at DESC, id DESC"
            ")",
            (int(job_keep_days),),
            dry_run=dry_run,
        )
        results["job_runs"] = n

    # 6. action_splits (high-volume public split telemetry)
    if _table_exists(conn, "action_splits"):
        n = _batched_delete(
            conn,
            "action_splits",
            "as_of_ts IS NOT NULL AND as_of_ts < NOW() - make_interval(days => %s)",
            (int(ephemeral_keep_days),),
            dry_run=dry_run,
        )
        results["action_splits"] = n

    # 7. council_signals (keep at least 30 days)
    if _table_exists(conn, "council_signals"):
        council_keep_days = max(30, int(ephemeral_keep_days))
        n = _batched_delete(
            conn,
            "council_signals",
            "created_at IS NOT NULL AND created_at < NOW() - make_interval(days => %s)",
            (int(council_keep_days),),
            dry_run=dry_run,
        )
        results["council_signals"] = n

    # 8. app_error_events (prune resolved rows older than 14 days)
    if _table_exists(conn, "app_error_events"):
        n = _batched_delete(
            conn,
            "app_error_events",
            "resolved_at IS NOT NULL AND resolved_at < NOW() - make_interval(days => %s)",
            (14,),
            dry_run=dry_run,
        )
        results["app_error_events"] = n

    action_word = "would delete" if dry_run else "deleted"
    print(f"[prune_db_retention] ephemeral tables ({action_word}): {results}")
    return results


def _dedupe_tables(tables: Sequence[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    if "odds_snapshots" in tables:
        ordered.append("odds_snapshots")
        seen.add("odds_snapshots")
    for tbl in tables:
        if tbl and tbl not in seen:
            ordered.append(tbl)
            seen.add(tbl)
    return ordered


def _get_table_indexes(conn, table_name: str) -> List[str]:
    safe_tbl = _validate_ident(table_name)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.relname
            FROM pg_index ix
            JOIN pg_class tbl ON tbl.oid = ix.indrelid
            JOIN pg_namespace n ON n.oid = tbl.relnamespace
            JOIN pg_class c ON c.oid = ix.indexrelid
            WHERE n.nspname = 'public'
              AND tbl.relname = %s
            ORDER BY pg_relation_size(c.oid) ASC
            """,
            (safe_tbl,),
        )
        rows = cur.fetchall() or []
    return [str(_row_val(r, "relname", 0)) for r in rows]


def _get_db_and_table_mb(conn, tables: Sequence[str]) -> Dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute("SELECT pg_database_size(current_database()) AS db_bytes;")
        db_bytes = int(_row_val(cur.fetchone(), "db_bytes", 0) or 0)
        table_bytes: Dict[str, int] = {}
        for tbl in tables:
            safe_tbl = _validate_ident(tbl)
            cur.execute("SELECT pg_total_relation_size(%s) AS sz;", (f"public.{safe_tbl}",))
            row = cur.fetchone()
            table_bytes[safe_tbl] = int(_row_val(row, "sz", 0) or 0)
    return {
        "db_bytes": db_bytes,
        "db_mb": round(db_bytes / _BYTES_PER_MB, 2),
        "table_bytes": table_bytes,
    }


_RECREATABLE_ODDS_INDEXES = (
    (
        "idx_snap_captured",
        "CREATE INDEX IF NOT EXISTS idx_snap_captured ON public.odds_snapshots USING btree (captured_at DESC);",
    ),
    (
        "ix_odds_lookup",
        "CREATE INDEX IF NOT EXISTS ix_odds_lookup ON public.odds_snapshots USING btree (event_id, market_type, side, captured_at DESC);",
    ),
)


def _is_disk_full_error(exc: Exception) -> bool:
    msg = str(exc or "").lower()
    return "diskfull" in msg or "size limit" in msg or "no space left" in msg


def _free_disk_headroom_for_vacuum(conn) -> List[str]:
    """Drop recreatable non-unique odds_snapshots indexes to break a DiskFull deadlock."""
    dropped: List[str] = []
    if not _table_exists(conn, "odds_snapshots"):
        return dropped
    existing = set(_get_table_indexes(conn, "odds_snapshots"))
    for idx_name, _ in _RECREATABLE_ODDS_INDEXES:
        if idx_name not in existing:
            continue
        safe_idx = _validate_ident(idx_name)
        try:
            with conn.cursor() as cur:
                cur.execute(f"DROP INDEX IF EXISTS public.{safe_idx};")
            dropped.append(safe_idx)
            print(f"[prune_db_retention] Temporarily dropped public.{safe_idx} to free vacuum headroom")
        except Exception as drop_exc:
            print(f"[prune_db_retention] Headroom drop warning for public.{safe_idx}: {drop_exc}")
    return dropped


def _recreate_odds_nonunique_indexes(conn, dropped_names: Sequence[str]) -> None:
    """Recreate any non-unique odds_snapshots indexes temporarily dropped for DiskFull recovery."""
    if not dropped_names:
        return
    stmt_map = dict(_RECREATABLE_ODDS_INDEXES)
    for idx_name in dropped_names:
        ddl = stmt_map.get(idx_name)
        if not ddl:
            continue
        try:
            with conn.cursor() as cur:
                cur.execute(ddl)
            print(f"[prune_db_retention] Recreated public.{idx_name}")
        except Exception as rec_exc:
            print(f"[prune_db_retention] Recreate index warning for public.{idx_name}: {rec_exc}")


def reclaim_space(
    tables_pruned: Sequence[str],
    compact: bool = False,
    auto_compact_mb: int = 320,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Run VACUUM (ANALYZE) on pruned tables, plus VACUUM FULL / REINDEX fallback when needed."""
    ordered_tables = _dedupe_tables(list(tables_pruned))
    vacuumed: List[str] = []
    compacted: List[str] = []
    reindexed: List[str] = []
    dropped_for_headroom: List[str] = []
    pre_compacted = set()

    with get_admin_db_connection() as conn:
        conn.autocommit = True

        existing_tables = [tbl for tbl in ordered_tables if _table_exists(conn, tbl)]

        if dry_run:
            snap = _get_db_and_table_mb(conn, existing_tables)
            print(
                f"[prune_db_retention] [DRY-RUN] Skipping VACUUM/compaction; "
                f"current db_mb={snap['db_mb']:.2f} MB"
            )
            return {
                "dry_run": True,
                "vacuumed": [],
                "compacted": [],
                "reindexed": [],
                "db_mb_after": snap["db_mb"],
            }

        vac_order = list(existing_tables)
        if len(vac_order) > 1:
            pre_vac = _get_db_and_table_mb(conn, vac_order)
            vac_order.sort(key=lambda tbl: pre_vac["table_bytes"].get(tbl, 0))

        try:
            for tbl in vac_order:
                safe_tbl = _validate_ident(tbl)
                try:
                    with conn.cursor() as cur:
                        cur.execute(f"VACUUM (ANALYZE) public.{safe_tbl};")
                    vacuumed.append(safe_tbl)
                    print(f"[prune_db_retention] VACUUM (ANALYZE) public.{safe_tbl} done")
                except Exception as exc:
                    if not _is_disk_full_error(exc):
                        raise
                    print(
                        f"[prune_db_retention] VACUUM (ANALYZE) public.{safe_tbl} hit DiskFull; "
                        "freeing index/smaller-table headroom first..."
                    )
                    if not dropped_for_headroom:
                        dropped_for_headroom.extend(_free_disk_headroom_for_vacuum(conn))
                    for small_tbl in vac_order:
                        if small_tbl == "odds_snapshots" or small_tbl in pre_compacted:
                            continue
                        safe_small = _validate_ident(small_tbl)
                        try:
                            with conn.cursor() as cur:
                                cur.execute(f"VACUUM (FULL, ANALYZE) public.{safe_small};")
                            pre_compacted.add(small_tbl)
                            if safe_small not in compacted:
                                compacted.append(safe_small)
                            print(f"[prune_db_retention] Emergency compact public.{safe_small} done")
                        except Exception as small_exc:
                            print(f"[prune_db_retention] Emergency compact warning on public.{safe_small}: {small_exc}")
                    try:
                        with conn.cursor() as cur:
                            cur.execute(f"VACUUM (ANALYZE) public.{safe_tbl};")
                        vacuumed.append(safe_tbl)
                        print(f"[prune_db_retention] VACUUM (ANALYZE) public.{safe_tbl} done after headroom cleanup")
                    except Exception as retry_exc:
                        print(
                            f"[prune_db_retention] Retry VACUUM (ANALYZE) public.{safe_tbl} warning: {retry_exc}; "
                            "proceeding directly to compaction"
                        )

            post_vac = _get_db_and_table_mb(conn, existing_tables)
            db_mb_after_vac = post_vac["db_mb"]
            print(f"[prune_db_retention] DB size after VACUUM (ANALYZE): {db_mb_after_vac:.2f} MB")

            if compact or db_mb_after_vac > float(auto_compact_mb):
                threshold_bytes = 8 * 1024 * 1024
                compact_targets = [
                    tbl
                    for tbl in existing_tables
                    if tbl not in pre_compacted
                    and (tbl == "odds_snapshots" or post_vac["table_bytes"].get(tbl, 0) > threshold_bytes)
                ]
                compact_targets.sort(key=lambda tbl: post_vac["table_bytes"].get(tbl, 0))
                for tbl in compact_targets:
                    safe_tbl = _validate_ident(tbl)
                    try:
                        print(f"[prune_db_retention] Running VACUUM (FULL, ANALYZE) public.{safe_tbl}...")
                        with conn.cursor() as cur:
                            cur.execute(f"VACUUM (FULL, ANALYZE) public.{safe_tbl};")
                        compacted.append(safe_tbl)
                        print(f"[prune_db_retention] VACUUM (FULL, ANALYZE) public.{safe_tbl} done")
                    except Exception as exc:
                        print(
                            f"[prune_db_retention] VACUUM FULL warning on public.{safe_tbl}: {exc}; "
                            "falling back to REINDEX INDEX + VACUUM (ANALYZE)"
                        )
                        for idx_name in _get_table_indexes(conn, safe_tbl):
                            safe_idx = _validate_ident(idx_name)
                            try:
                                with conn.cursor() as cur:
                                    cur.execute(f"REINDEX INDEX public.{safe_idx};")
                                reindexed.append(safe_idx)
                            except Exception as re_exc:
                                print(f"[prune_db_retention] REINDEX warning on public.{safe_idx}: {re_exc}")
                        try:
                            with conn.cursor() as cur:
                                cur.execute(f"VACUUM (ANALYZE) public.{safe_tbl};")
                        except Exception as vac_exc:
                            print(f"[prune_db_retention] post-REINDEX VACUUM warning on public.{safe_tbl}: {vac_exc}")
        finally:
            _recreate_odds_nonunique_indexes(conn, dropped_for_headroom)

        final_snap = _get_db_and_table_mb(conn, existing_tables)

    return {
        "dry_run": False,
        "vacuumed": vacuumed,
        "compacted": compacted,
        "reindexed": reindexed,
        "db_mb_after": final_snap["db_mb"],
    }


def _record_retention_health(total_deleted: int, notes: str) -> None:
    try:
        from src.scripts.update_data_health import upsert

        upsert("db_retention", status="ok", row_count=int(total_deleted), notes=notes[:500])
    except Exception as exc:
        print(f"[prune_db_retention] data_health upsert skipped: {exc}")


def run_retention(
    odds_keep_days: int = 14,
    ephemeral_keep_days: int = 30,
    cache_keep_days: int = 7,
    batch_events: int = 200,
    compact: bool = False,
    auto_compact_mb: int = 320,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Execute full DB diagnostics, index cleanup, batched pruning, and space reclamation."""
    print(
        f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] "
        f"prune_db_retention start (odds_keep_days={odds_keep_days}, "
        f"ephemeral_keep_days={ephemeral_keep_days}, cache_keep_days={cache_keep_days}, "
        f"batch_events={batch_events}, compact={compact}, auto_compact_mb={auto_compact_mb}, "
        f"dry_run={dry_run})"
    )

    with get_admin_db_connection() as conn:
        before_stats = print_db_stats(conn, "BEFORE")
        dropped_indexes = drop_redundant_odds_indexes(conn, dry_run=dry_run)
        odds_res = prune_odds_snapshots(
            conn,
            odds_keep_days=odds_keep_days,
            batch_events=batch_events,
            dry_run=dry_run,
        )
        ephemeral_res = prune_ephemeral_tables(
            conn,
            ephemeral_keep_days=ephemeral_keep_days,
            cache_keep_days=cache_keep_days,
            dry_run=dry_run,
        )

    tables_pruned = [tbl for tbl, cnt in ephemeral_res.items() if cnt > 0]
    if odds_res.get("deleted", 0) > 0 or dropped_indexes:
        tables_pruned.insert(0, "odds_snapshots")
    if compact or before_stats["db_mb"] > float(auto_compact_mb):
        for big_tbl in ("action_game_enrichment", "odds_snapshots"):
            if big_tbl not in tables_pruned:
                tables_pruned.append(big_tbl)

    reclaim_res = reclaim_space(
        tables_pruned=tables_pruned,
        compact=compact,
        auto_compact_mb=auto_compact_mb,
        dry_run=dry_run,
    )

    with get_admin_db_connection() as conn:
        after_stats = print_db_stats(conn, "AFTER")

    total_deleted = int(odds_res.get("deleted", 0)) + sum(int(v) for v in ephemeral_res.values())
    if not dry_run:
        notes = (
            f"before_mb={before_stats['db_mb']},after_mb={after_stats['db_mb']},"
            f"dropped_idx={len(dropped_indexes)},odds_deleted={odds_res.get('deleted', 0)},"
            f"ephemeral={ephemeral_res},compacted={reclaim_res.get('compacted', [])}"
        )
        _record_retention_health(total_deleted=total_deleted, notes=notes)

    return {
        "before_mb": before_stats["db_mb"],
        "after_mb": after_stats["db_mb"],
        "dropped_indexes": dropped_indexes,
        "odds": odds_res,
        "ephemeral": ephemeral_res,
        "reclaim": reclaim_res,
        "total_deleted": total_deleted,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Prune Neon PostgreSQL retention data safely.")
    parser.add_argument(
        "--odds-keep-days",
        type=int,
        default=int(os.getenv("DB_RETENTION_ODDS_DAYS", "14")),
        help="Keep full tick history for events within this many days (default: 14).",
    )
    parser.add_argument(
        "--ephemeral-keep-days",
        type=int,
        default=int(os.getenv("DB_RETENTION_EPHEMERAL_DAYS", "30")),
        help="Keep ephemeral enrichment/prop/trace rows for this many days (default: 30).",
    )
    parser.add_argument(
        "--cache-keep-days",
        type=int,
        default=int(os.getenv("DB_RETENTION_CACHE_DAYS", "7")),
        help="Keep non-quota api_cache rows for this many days (default: 7).",
    )
    parser.add_argument(
        "--batch-events",
        type=int,
        default=200,
        help="Number of events per odds_snapshots delete transaction (default: 200).",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        default=False,
        help="Force VACUUM (FULL, ANALYZE) on pruned tables (and odds_snapshots).",
    )
    parser.add_argument(
        "--auto-compact-mb",
        type=int,
        default=int(os.getenv("DB_RETENTION_AUTO_COMPACT_MB", "320")),
        help="Automatically run VACUUM FULL if DB size exceeds this MB after VACUUM ANALYZE.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Report stats, redundant indexes, and deletable counts without modifying data.",
    )
    args = parser.parse_args(argv)

    run_retention(
        odds_keep_days=args.odds_keep_days,
        ephemeral_keep_days=args.ephemeral_keep_days,
        cache_keep_days=args.cache_keep_days,
        batch_events=args.batch_events,
        compact=args.compact,
        auto_compact_mb=args.auto_compact_mb,
        dry_run=args.dry_run,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
