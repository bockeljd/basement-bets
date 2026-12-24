"""Read-only NCAAM spread signal & calibration audit script.

Evaluates graded official locked Top-6 picks and broader daily predictions by:
- Market type (SPREAD / TOTAL / ML / 1H)
- Spread band (<6, 6-14, 14-22, 22+) x Role (Favorite/Underdog x Home/Away)
- Multi-model agreement (conviction_sources) & sharp edge confirmation
- Rating-source alignment (Torvik, KenPom, Haslametrics vs closing/current line)

Usage:
    python3 scripts/audit_ncaam_spread_signals.py
    python3 scripts/audit_ncaam_spread_signals.py --days 30 --locked-only
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except Exception:
        return None


def _flat_roi(wins: int, losses: int, prices: List[int]) -> float:
    total = wins + losses
    if total == 0:
        return 0.0
    net = 0.0
    for idx, price in enumerate(prices):
        if idx < wins:
            p = float(price if price else -110)
            net += (p / 100.0) if p > 0 else (100.0 / abs(p))
        else:
            net -= 1.0
    return (net / total) * 100.0


def _fmt_bucket(rows: List[Dict[str, Any]]) -> str:
    wins = sum(1 for r in rows if r["outcome"] == "WON")
    losses = sum(1 for r in rows if r["outcome"] == "LOST")
    pushes = sum(1 for r in rows if r["outcome"] == "PUSH")
    decided = wins + losses
    win_pct = (wins / decided * 100.0) if decided else 0.0
    clvs = [float(r["clv_points"]) for r in rows if r.get("clv_points") is not None]
    avg_clv = (sum(clvs) / len(clvs)) if clvs else 0.0
    win_prices = [int(r.get("bet_price") or -110) for r in rows if r["outcome"] == "WON"]
    loss_prices = [int(r.get("bet_price") or -110) for r in rows if r["outcome"] == "LOST"]
    roi = _flat_roi(wins, losses, win_prices + loss_prices)
    return f"{wins}-{losses}-{pushes} ({win_pct:5.1f}% | ROI {roi:+6.1f}% | CLV {avg_clv:+5.2f} pts)"


def _print_group(title: str, grouped: Dict[str, List[Dict[str, Any]]]) -> None:
    print(f"\n=== {title} ===")
    if not grouped:
        print("  (no graded rows)")
        return
    for key in sorted(grouped.keys()):
        print(f"  {key:28s}: {_fmt_bucket(grouped[key])}")


def _spread_band(line_val: Optional[float]) -> str:
    if line_val is None:
        return "unknown"
    a = abs(float(line_val))
    if a < 6.0:
        return "1_tight_<6"
    if a < 14.5:
        return "2_mid_6_14"
    if a < 22.0:
        return "3_large_14_22"
    return "4_blowout_22+"


def _parse_ctx(val: Any) -> Dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _model_agrees_with_spread_side(
    model_spread_home: Optional[float],
    market_spread_home: Optional[float],
    bet_side: str,
) -> Optional[bool]:
    if model_spread_home is None or market_spread_home is None:
        return None
    diff = float(model_spread_home) - float(market_spread_home)
    if abs(diff) < 0.25:
        return None
    s = str(bet_side or "").lower()
    if s == "home":
        return diff < 0.0  # lower/more-negative home spread favors home
    if s == "away":
        return diff > 0.0  # higher/less-negative home spread favors away
    return None


def _analyze_cohort(label: str, rows: List[Dict[str, Any]]) -> None:
    print(f"\n{'=' * 72}")
    print(f"COHORT: {label} (n={len(rows)} graded)")
    print("=" * 72)
    if not rows:
        print("  (no graded rows)")
        return

    print(f"  OVERALL                     : {_fmt_bucket(rows)}")

    by_market: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    spreads: List[Dict[str, Any]] = []
    for r in rows:
        mkt = str(r.get("market_type") or "UNKNOWN").upper()
        by_market[mkt].append(r)
        if mkt == "SPREAD":
            spreads.append(r)
    _print_group("BY MARKET", by_market)

    if not spreads:
        return

    by_band: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_role: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_conv: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_sharp: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_source_align: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
        "torvik": defaultdict(list),
        "kenpom": defaultdict(list),
        "haslametrics": defaultdict(list),
    }

    for r in spreads:
        bl = _safe_float(r.get("bet_line"))
        side = str(r.get("side") or "").lower()
        ctx = _parse_ctx(r.get("context_json"))
        if not side and bl is not None:
            cur_home = _safe_float(ctx.get("current_spread_home"))
            if cur_home is not None:
                side = "home" if abs(bl - cur_home) < 0.2 else "away"

        role_fav = "FAV" if (bl is not None and bl < 0) else ("DOG" if (bl is not None and bl > 0) else "PK")
        by_band[f"{_spread_band(bl)}_{role_fav}"].append(r)
        by_role[f"{side.upper() or 'UNK'}_{role_fav}"].append(r)

        conv = ctx.get("conviction_sources")
        by_conv[f"conv={conv}" if conv is not None else "conv=unknown"].append(r)

        sharp_home = _safe_float(ctx.get("sharp_spread_home"))
        cur_home = _safe_float(ctx.get("current_spread_home"))
        if sharp_home is not None and bl is not None and side in ("home", "away"):
            sharp_side = sharp_home if side == "home" else -sharp_home
            se = bl - sharp_side
            by_sharp["sharp_edge_pos(>0)" if se > 0.0 else "sharp_edge_le_0"].append(r)
        else:
            by_sharp["no_sharp_quote"].append(r)

        for src_name, ctx_key in (
            ("torvik", "torvik_spread_home"),
            ("kenpom", "kenpom_spread_home"),
            ("haslametrics", "hasla_spread_home"),
        ):
            agrees = _model_agrees_with_spread_side(_safe_float(ctx.get(ctx_key)), cur_home, side)
            bucket = "agrees" if agrees is True else ("disagrees" if agrees is False else "unavailable")
            by_source_align[src_name][bucket].append(r)

    _print_group("SPREAD BAND x FAV/DOG", by_band)
    _print_group("SPREAD HOME/AWAY x FAV/DOG", by_role)
    _print_group("SPREAD BY MODEL AGREEMENT", by_conv)
    _print_group("SPREAD BY SHARP EDGE", by_sharp)
    for src_name, grp in by_source_align.items():
        _print_group(f"SPREAD ALIGNMENT: {src_name.upper()}", grp)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Audit NCAAM spread signals and calibration.")
    parser.add_argument("--days", type=int, default=90, help="Lookback days (default: 90).")
    parser.add_argument("--locked-only", action="store_true", help="Only print Official Locked Top-6 cohort.")
    args = parser.parse_args(argv)

    import psycopg2
    import psycopg2.extras

    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        raise SystemExit("DATABASE_URL is required.")

    with psycopg2.connect(dsn, cursor_factory=psycopg2.extras.RealDictCursor) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT i.event_id, i.market_type, i.bet_line, i.bet_price,
                   mp.outcome, mp.clv_points,
                   COALESCE(i.snapshot->>'side', mp.pick) AS side,
                   d.context_json
            FROM recommended_slate_items i
            JOIN recommended_slates rs ON rs.id = i.slate_id
            LEFT JOIN model_predictions mp ON mp.id = i.prediction_id
            LEFT JOIN daily_top_picks d ON d.event_id = i.event_id AND d.league = 'NCAAM'
            WHERE rs.league = 'NCAAM'
              AND rs.source = 'cached'
              AND i.rank BETWEEN 1 AND 6
              AND mp.outcome IN ('WON', 'LOST', 'PUSH')
              AND mp.analyzed_at >= NOW() - (%s || ' days')::interval
            """,
            (int(args.days),),
        )
        locked_rows = [dict(r) for r in cur.fetchall()]
        _analyze_cohort(f"OFFICIAL LOCKED TOP-6 (last {args.days}d)", locked_rows)

        if not args.locked_only:
            cur.execute(
                """
                SELECT DISTINCT ON (mp.event_id, mp.market_type)
                       mp.event_id, mp.market_type, mp.bet_line, mp.bet_price,
                       mp.outcome, mp.clv_points, mp.pick AS side,
                       COALESCE(d.context_json, mp.context_json::jsonb) AS context_json
                FROM model_predictions mp
                LEFT JOIN daily_top_picks d ON d.event_id = mp.event_id AND d.league = 'NCAAM'
                WHERE mp.outcome IN ('WON', 'LOST', 'PUSH')
                  AND mp.analyzed_at >= NOW() - (%s || ' days')::interval
                ORDER BY mp.event_id, mp.market_type, mp.analyzed_at DESC
                """,
                (int(args.days),),
            )
            all_rows = [dict(r) for r in cur.fetchall()]
            _analyze_cohort(f"ALL DEDUPED GRADED PREDICTIONS (last {args.days}d)", all_rows)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
