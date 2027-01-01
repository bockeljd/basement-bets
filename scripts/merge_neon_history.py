"""Idempotent Neon PostgreSQL historical database merge utility.

Merges pre-Dec 10 historical records from a paused/older Neon database
(`basement-bets-neon`) into the active database (`basement-bets-neon-2`)
using strict parent->child ordering and `ON CONFLICT DO NOTHING`.

Usage:
    python3 scripts/merge_neon_history.py \
        --source-dsn "$SOURCE_DATABASE_URL" \
        --target-dsn "$DATABASE_URL" \
        --dry-run
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Strict foreign-key-safe parent -> child ordering across all historical tables.
MERGE_TABLES: Tuple[str, ...] = (
    # Tier 1: Roots
    "users",
    "events",
    # Tier 2: Core records
    "game_results",
    "bets",
    "transactions",
    "balance_snapshots",
    "recommended_slates",
    "model_predictions",
    "daily_top_picks",
    "recommended_parlays",
    "model_params_store",
    # Tier 3: Child records & studies
    "bet_legs",
    "settlement_events",
    "settlements",
    "recommended_slate_items",
    "ncaam_spread_study",
    "ncaam_spread_leans",
    "ncaam_independent_openers",
    "ncaam_market_checkpoints",
    "ncaam_ev_observations",
    # Tier 4: Daily rating snapshots & team logs
    "kenpom_team_ratings_daily",
    "kenpom_home_court_daily",
    "kenpom_ref_ratings_daily",
    "kenpom_player_stats_daily",
    "kenpom_player_stats_norm_daily",
    "kenpom_team_player_agg_daily",
    "kenpom_fanmatch_daily",
    "bt_team_metrics_daily",
    "haslametrics_ratings_daily",
    "ncaam_net_rankings_daily",
    "team_game_logs",
)

# Tables whose serial `id` PK is populated in target, has natural UNIQUE keys,
# and has zero incoming foreign keys. Omitting `id` avoids silent row drops on
# serial-ID collision while ON CONFLICT DO NOTHING deduplicates on natural keys.
SURROGATE_ID_TABLES: frozenset[str] = frozenset({
    "game_results",
    "bt_team_metrics_daily",
    "ncaam_net_rankings_daily",
    "team_game_logs",
})


def _validate_ident(name: str) -> str:
    if not _IDENT_RE.match(str(name or "")):
        raise ValueError(f"Unsafe SQL identifier: {name!r}")
    return name


def _dsn_identity(dsn: str) -> Tuple[str, int, str]:
    parsed = urlparse(str(dsn or "").strip())
    host = (parsed.hostname or "").lower()
    port = int(parsed.port or 5432)
    dbname = (parsed.path or "").lstrip("/").lower()
    return (host, port, dbname)


def validate_distinct_dsns(source_dsn: str, target_dsn: str) -> None:
    if not source_dsn or not target_dsn:
        raise ValueError("Both --source-dsn and --target-dsn are required.")
    src_id = _dsn_identity(source_dsn)
    tgt_id = _dsn_identity(target_dsn)
    if src_id == tgt_id and src_id[0]:
        raise ValueError(
            f"Refusing to merge a database into itself ({src_id[0]}:{src_id[1]}/{src_id[2]})."
        )


def compute_shared_columns(
    source_cols: Sequence[Tuple[str, str]],
    target_cols: Sequence[Tuple[str, str]],
    *,
    drop_cols: Sequence[str] = (),
) -> List[Tuple[str, str]]:
    """Return ordered list of (column_name, data_type) present in both schemas."""
    drop_set = set(drop_cols)
    tgt_map = {col: dtype for col, dtype in target_cols}
    return [(col, tgt_map[col]) for col, _ in source_cols if col in tgt_map and col not in drop_set]


def build_insert_sql(table: str, columns: Sequence[str]) -> str:
    safe_tbl = _validate_ident(table)
    safe_cols = ", ".join(f'"{_validate_ident(c)}"' for c in columns)
    return f'INSERT INTO public."{safe_tbl}" ({safe_cols}) VALUES %s ON CONFLICT DO NOTHING'


def _fetch_table_columns(conn, table: str) -> List[Tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            ORDER BY ordinal_position
            """,
            (table,),
        )
        return [(r[0], r[1]) for r in cur.fetchall()]


def _table_count(conn, table: str) -> int:
    safe_tbl = _validate_ident(table)
    with conn.cursor() as cur:
        cur.execute(f'SELECT COUNT(*) FROM public."{safe_tbl}"')
        return int(cur.fetchone()[0] or 0)


def _reset_serial_sequences(conn, table: str, columns: Sequence[str]) -> List[str]:
    safe_tbl = _validate_ident(table)
    reset: List[str] = []
    with conn.cursor() as cur:
        for col in columns:
            safe_col = _validate_ident(col)
            cur.execute("SELECT pg_get_serial_sequence(%s, %s)", (f"public.{safe_tbl}", safe_col))
            row = cur.fetchone()
            seq_name = row[0] if row else None
            if not seq_name:
                continue
            cur.execute(
                f'SELECT setval(%s, COALESCE((SELECT MAX("{safe_col}") FROM public."{safe_tbl}"), 1), '
                f'(SELECT MAX("{safe_col}") IS NOT NULL FROM public."{safe_tbl}"))',
                (seq_name,),
            )
            reset.append(seq_name)
    return reset


def _adapt_row(row: Sequence[Any], json_indices: Sequence[int]) -> Tuple[Any, ...]:
    if not json_indices:
        return tuple(row)
    from psycopg2.extras import Json

    out = list(row)
    for idx in json_indices:
        val = out[idx]
        if isinstance(val, (dict, list)):
            out[idx] = Json(val)
    return tuple(out)


def backfill_prediction_key(row: Sequence[Any], col_names: Sequence[str]) -> Tuple[Any, ...]:
    """Ensure legacy model_predictions rows with NULL/empty prediction_key satisfy NOT NULL."""
    if "prediction_key" not in col_names or "id" not in col_names:
        return tuple(row)
    pk_idx = col_names.index("prediction_key")
    id_idx = col_names.index("id")
    if row[pk_idx] is None or str(row[pk_idx]).strip() == "":
        out = list(row)
        out[pk_idx] = f"legacy:{row[id_idx]}"
        return tuple(out)
    return tuple(row)


def merge_databases(
    source_dsn: str,
    target_dsn: str,
    *,
    tables: Optional[Sequence[str]] = None,
    batch_size: int = 500,
    dry_run: bool = False,
    skip_rebuild: bool = False,
) -> Dict[str, Any]:
    """Merge selected tables from source Neon DB into target Neon DB idempotently."""
    import psycopg2
    from psycopg2.extras import execute_values

    validate_distinct_dsns(source_dsn, target_dsn)
    requested = tuple(tables) if tables else MERGE_TABLES
    for t in requested:
        _validate_ident(t)

    summary: Dict[str, Any] = {"dry_run": bool(dry_run), "tables": {}, "total_inserted": 0}
    src_conn = psycopg2.connect(source_dsn)
    tgt_conn = psycopg2.connect(target_dsn)
    try:
        for tbl in requested:
            src_cols = _fetch_table_columns(src_conn, tbl)
            tgt_cols = _fetch_table_columns(tgt_conn, tbl)
            if not src_cols or not tgt_cols:
                summary["tables"][tbl] = {"status": "skipped_missing", "source_rows": 0, "target_rows": 0, "inserted": 0}
                print(f"[merge] {tbl}: skipped (missing in {'source' if not src_cols else 'target'})")
                continue

            drop_cols = ("id",) if tbl in SURROGATE_ID_TABLES else ()
            shared = compute_shared_columns(src_cols, tgt_cols, drop_cols=drop_cols)
            if not shared:
                summary["tables"][tbl] = {"status": "skipped_no_shared_cols", "source_rows": 0, "target_rows": 0, "inserted": 0}
                print(f"[merge] {tbl}: skipped (no shared columns)")
                continue

            col_names = [c for c, _ in shared]
            json_indices = [i for i, (_, dt) in enumerate(shared) if dt in ("json", "jsonb")]
            src_count = _table_count(src_conn, tbl)
            tgt_before = _table_count(tgt_conn, tbl)

            if dry_run:
                summary["tables"][tbl] = {
                    "status": "dry_run",
                    "shared_cols": len(col_names),
                    "source_rows": src_count,
                    "target_rows": tgt_before,
                    "inserted": 0,
                }
                print(f"[merge][DRY-RUN] {tbl}: src={src_count} tgt={tgt_before} shared_cols={len(col_names)}")
                continue

            if src_count == 0:
                summary["tables"][tbl] = {"status": "empty_source", "source_rows": 0, "target_rows": tgt_before, "inserted": 0}
                print(f"[merge] {tbl}: src=0 (nothing to merge)")
                continue

            safe_tbl = _validate_ident(tbl)
            select_cols = ", ".join(f'"{_validate_ident(c)}"' for c in col_names)
            insert_sql = build_insert_sql(tbl, col_names)
            inserted = 0

            with src_conn.cursor() as src_cur, tgt_conn.cursor() as tgt_cur:
                src_cur.execute(f'SELECT {select_cols} FROM public."{safe_tbl}"')
                while True:
                    batch = src_cur.fetchmany(int(batch_size))
                    if not batch:
                        break
                    if tbl == "model_predictions":
                        batch = [backfill_prediction_key(r, col_names) for r in batch]
                    adapted = [_adapt_row(r, json_indices) for r in batch]
                    execute_values(tgt_cur, insert_sql, adapted, page_size=int(batch_size))
                    if tgt_cur.rowcount and tgt_cur.rowcount > 0:
                        inserted += tgt_cur.rowcount

            _reset_serial_sequences(tgt_conn, tbl, col_names)
            tgt_conn.commit()
            tgt_after = _table_count(tgt_conn, tbl)
            summary["total_inserted"] += inserted
            summary["tables"][tbl] = {
                "status": "merged",
                "shared_cols": len(col_names),
                "source_rows": src_count,
                "target_before": tgt_before,
                "target_after": tgt_after,
                "inserted": inserted,
            }
            print(f"[merge] {tbl}: src={src_count} inserted={inserted} tgt={tgt_before}->{tgt_after}")
    finally:
        src_conn.close()
        tgt_conn.close()

    if not dry_run and not skip_rebuild:
        os.environ["DATABASE_URL"] = target_dsn
        try:
            from src.services.archetype_learning_service import rebuild_adaptive_model_learning
            rebuild_adaptive_model_learning()
            print("[merge] Rebuilt adaptive_learning_ncaam")
        except Exception as exc:
            print(f"[merge] WARNING: rebuild_adaptive_model_learning failed: {exc}")
        try:
            from scripts.build_winprob_calibration_ncaam import main as rebuild_cal
            rebuild_cal(league="NCAAM", days=180, min_obs=75)
            print("[merge] Rebuilt winprob_calibration_ncaam")
        except Exception as exc:
            print(f"[merge] WARNING: build_winprob_calibration_ncaam failed: {exc}")

    return summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Idempotently merge historical Neon DB data.")
    parser.add_argument("--source-dsn", default=os.getenv("SOURCE_DATABASE_URL", ""), help="Source Neon PostgreSQL DSN.")
    parser.add_argument(
        "--target-dsn",
        default=os.getenv("TARGET_DATABASE_URL") or os.getenv("DATABASE_URL", ""),
        help="Target Neon PostgreSQL DSN.",
    )
    parser.add_argument("--batch-size", type=int, default=500, help="Rows per batch (default: 500).")
    parser.add_argument("--tables", default="", help="Comma-separated subset of tables to merge.")
    parser.add_argument("--dry-run", action="store_true", default=False, help="Preview counts without writing.")
    parser.add_argument("--skip-rebuild", action="store_true", default=False, help="Skip adaptive learning/calibration rebuild.")
    args = parser.parse_args(argv)

    table_subset = [t.strip() for t in args.tables.split(",") if t.strip()] or None
    merge_databases(
        args.source_dsn,
        args.target_dsn,
        tables=table_subset,
        batch_size=args.batch_size,
        dry_run=args.dry_run,
        skip_rebuild=args.skip_rebuild,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
