"""Ingest daily NCAA NET rankings from NCAA.com into Postgres and update data_health.

Usage:
  python src/scripts/ingest_ncaa_net.py
  python src/scripts/ingest_ncaa_net.py --if-stale-hours 6
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
import sys
import time

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from src.database import (
    _exec,
    get_admin_db_connection,
    get_db_connection,
    init_ncaam_net_rankings_db,
    upsert_ncaam_net_rankings_daily,
)
from src.scripts.update_data_health import upsert as upsert_health
from src.services.ncaa_net_client import (
    NcaamNetClient,
    NetRatingsClient,
    parse_through_games_date,
)


def _hours_since_last_ingest() -> float | None:
    try:
        with get_db_connection() as conn:
            row = _exec(
                conn,
                "SELECT MAX(created_at) AS ts FROM ncaam_net_rankings_daily",
            ).fetchone()
            ts = (dict(row).get("ts") if isinstance(row, dict) or hasattr(row, "keys") else row[0]) if row else None
            if not ts:
                return None
            if getattr(ts, "tzinfo", None) is None:
                ts = ts.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - ts).total_seconds() / 3600.0
    except Exception:
        return None


def _ensure_daily_table_exists() -> None:
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.ncaam_net_rankings_daily')")
                exists = cur.fetchone()[0]
        if not exists:
            init_ncaam_net_rankings_db()
    except Exception:
        init_ncaam_net_rankings_db()


def _upsert_legacy_net_table(rows) -> None:
    from psycopg2.extras import execute_values

    deduped: dict[str, object] = {}
    for r in rows or []:
        school = str(getattr(r, "school", "") or "").strip()
        if school:
            deduped[school] = r
    if not deduped:
        return

    values = [
        (
            school,
            r.rank,
            r.record,
            r.conf,
            r.road,
            r.neutral,
            r.home,
            r.quad1,
            r.quad2,
            r.quad3,
            r.quad4,
        )
        for school, r in deduped.items()
    ]

    sql = """
    INSERT INTO ncaam_net_rankings
    (team_name, rank, record, conf, road, neutral, home, quad1, quad2, quad3, quad4)
    VALUES %s
    ON CONFLICT (team_name)
    DO UPDATE SET
        rank = EXCLUDED.rank,
        record = EXCLUDED.record,
        conf = EXCLUDED.conf,
        road = EXCLUDED.road,
        neutral = EXCLUDED.neutral,
        home = EXCLUDED.home,
        quad1 = EXCLUDED.quad1,
        quad2 = EXCLUDED.quad2,
        quad3 = EXCLUDED.quad3,
        quad4 = EXCLUDED.quad4,
        updated_at = CURRENT_TIMESTAMP
    """

    with get_admin_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.ncaam_net_rankings')")
            exists = cur.fetchone()[0]
            if not exists:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ncaam_net_rankings (
                        team_name TEXT PRIMARY KEY,
                        rank INTEGER,
                        record TEXT,
                        conf TEXT,
                        road TEXT,
                        neutral TEXT,
                        home TEXT,
                        quad1 TEXT,
                        quad2 TEXT,
                        quad3 TEXT,
                        quad4 TEXT,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            cur.execute("SET LOCAL lock_timeout = '10s'")
            execute_values(cur, sql, values, page_size=200)
        conn.commit()


def ingest_ncaa_net(if_stale_hours: float | None = None) -> dict:
    t0 = time.monotonic()
    print("[ncaa-net] Checking daily NET table...", flush=True)
    _ensure_daily_table_exists()

    if if_stale_hours is not None:
        age_h = _hours_since_last_ingest()
        if age_h is not None and age_h < float(if_stale_hours):
            print(
                f"[ncaa-net] Skipping ingest; latest snapshot is {age_h:.2f}h old (< {if_stale_hours}h)",
                flush=True,
            )
            return {"status": "skipped", "age_hours": round(age_h, 2)}

    t_fetch = time.monotonic()
    print("[ncaa-net] Fetching live HTML from NCAA.com...", flush=True)
    client = NcaamNetClient()
    raw = client.fetch()
    print(f"[ncaa-net] Fetched HTML in {time.monotonic() - t_fetch:.2f}s; parsing...", flush=True)

    t_parse = time.monotonic()
    through_games, rows = client.parse(raw.get("html") or "")
    asof = parse_through_games_date(through_games)
    print(
        f"[ncaa-net] Parsed {len(rows)} rows (asof={asof}, {through_games}) in {time.monotonic() - t_parse:.2f}s",
        flush=True,
    )

    if len(rows) < 300:
        msg = f"NCAA NET table has only {len(rows)} rows (likely preseason before first release)"
        print(f"[ncaa-net] {msg}", flush=True)
        upsert_health("ncaa_net", "stale", row_count=len(rows), notes=msg[:220])
        return {
            "status": "unavailable",
            "asof_date": asof,
            "through_games": through_games,
            "rows": len(rows),
        }

    payload = [
        {
            "asof_date": asof,
            "rank": r.rank,
            "school": r.school,
            "record": r.record,
            "conf": r.conf,
            "road": r.road,
            "neutral": r.neutral,
            "home": r.home,
            "prev": r.prev,
            "quad1": r.quad1,
            "quad2": r.quad2,
            "quad3": r.quad3,
            "quad4": r.quad4,
            "raw": r.raw,
        }
        for r in rows
        if r.school
    ]

    t_daily = time.monotonic()
    upsert_ncaam_net_rankings_daily(payload)
    print(f"[ncaa-net] Batch upserted {len(payload)} daily rows in {time.monotonic() - t_daily:.2f}s", flush=True)

    t_legacy = time.monotonic()
    try:
        _upsert_legacy_net_table(rows)
        print(f"[ncaa-net] Synced legacy table in {time.monotonic() - t_legacy:.2f}s", flush=True)
    except Exception as exc:
        print(f"[ncaa-net] Legacy table sync warning: {exc}", flush=True)

    NetRatingsClient.clear_cache()

    notes = f"ncaam_net_rankings_daily asof={asof} ({through_games or asof}) rows={len(payload)}"
    t_health = time.monotonic()
    upsert_health("ncaa_net", "ok", row_count=len(payload), notes=notes[:240])
    print(
        f"[ncaa-net] Updated data_health in {time.monotonic() - t_health:.2f}s "
        f"(total {time.monotonic() - t0:.2f}s)",
        flush=True,
    )
    return {
        "status": "ok",
        "asof_date": asof,
        "through_games": through_games,
        "rows": len(payload),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest NCAA NET rankings")
    parser.add_argument(
        "--if-stale-hours",
        type=float,
        default=None,
        help="Skip fetch if last DB ingest occurred within this many hours.",
    )
    args = parser.parse_args()
    try:
        ingest_ncaa_net(if_stale_hours=args.if_stale_hours)
        return 0
    except Exception as exc:
        upsert_health("ncaa_net", "error", notes=f"ingest failed: {str(exc)[:220]}")
        print(f"[ncaa-net] ERROR: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
