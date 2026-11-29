"""Read-only CLV & top-down price-discrepancy diagnostics over production history.

Usage (requires DATABASE_URL in your shell, writes nothing):
    ./venv/bin/python scripts/analyze_edge_clv.py [--days 60] [--limit 1000]
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from src.services.ncaam_price_edge_backtest import run_price_edge_and_clv_report  # noqa: E402


def _fmt_pct(v):
    return f"{v * 100:.1f}%" if v is not None else "—"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--json", action="store_true", help="Print full JSON output")
    args = ap.parse_args()

    report = run_price_edge_and_clv_report(days=args.days, limit_games=args.limit)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
        return

    cov = report.get("odds_coverage") or {}
    print(f"=== NCAAM Edge & CLV Report (last {report.get('days')}d) ===")
    print(
        f"Completed games: {cov.get('completed_games', 0)} | "
        f"With pre-tip snaps: {cov.get('games_with_pretip_snaps', 0)} | "
        f"With daily_top_picks: {cov.get('games_with_daily_top_picks', 0)} | "
        f"EV obs: {cov.get('ev_observations_total', 0)} "
        f"({cov.get('ev_observations_with_close', 0)} w/ close)"
    )

    print("\n--- Top Books Coverage ---")
    for bk in (cov.get("top_books_by_games") or [])[:12]:
        print(f"  {bk['book']:22s} [{bk['tier']:6s}]  games={bk['games']}")

    print("\n--- Full-Slate Model Leans (CLV & Final W/L) ---")
    for k, s in (report.get("all_games_model_clv") or {}).items():
        print(
            f"  {k:32s} n={s['n_bets']:4d}  W-L={s['wins']}-{s['losses']}-{s['pushes']} "
            f"WR={_fmt_pct(s.get('win_rate')):6s}  ROI={s.get('roi_pct') or 0:+6.2f}%  "
            f"CLV={s.get('mean_clv_pts') if s.get('mean_clv_pts') is not None else '—'}  "
            f"BeatClose={s.get('beat_close_pct') if s.get('beat_close_pct') is not None else '—'}%"
        )

    for horizon, block in (report.get("price_discrepancy_backtest") or {}).items():
        print(
            f"\n--- Price Discrepancy Backtest @ {horizon} "
            f"(sharp={block.get('games_with_sharp_benchmark')}, "
            f"consensus={block.get('games_with_market_consensus')}) ---"
        )
        for sname, s in (block.get("strategies") or {}).items():
            print(
                f"  {sname:40s} n={s['n_bets']:4d} ({s['bets_per_day']:.1f}/d) "
                f"W-L={s['wins']}-{s['losses']} WR={_fmt_pct(s.get('win_rate')):6s} "
                f"PnL={s['total_pnl_units']:+6.2f}u ROI={s.get('roi_pct') or 0:+6.2f}% "
                f"CLV={s.get('mean_clv_pts') if s.get('mean_clv_pts') is not None else '—'} "
                f"BeatClose={s.get('beat_close_pct') if s.get('beat_close_pct') is not None else '—'}%"
            )


if __name__ == "__main__":
    main()
