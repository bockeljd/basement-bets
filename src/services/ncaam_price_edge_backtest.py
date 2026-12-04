"""Read-only NCAAM CLV & top-down price-discrepancy backtest diagnostics.

Evaluates:
1. Odds & checkpoint coverage across completed NCAAM games.
2. Pre-tip `ncaam_ev_observations` CLV + realized ROI.
3. Full-slate model leans (`daily_top_picks`) CLV vs closing line + realized ATS/O-U ROI.
4. Zero-lookahead top-down price-discrepancy strategies (retail books vs Pinnacle/sharp
   benchmarks & all-book market consensus) at T-30m and T-60m before tipoff.
"""

from __future__ import annotations

import collections
import json
import math
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from src.utils.ncaam_quotes import is_playable_retail_book
from src.utils.ev import ev_per_unit, implied_prob_american


SHARP_BOOKS = {
    "pinnacle",
    "circa sports",
    "circa",
    "lowvig",
    "bookmaker",
    "betonline",
    "betonlineag",
}

EXCLUDED_BOOKS = {"", "open", "action_open", "consensus", "unknown"}


def normal_cdf(x: float, mu: float = 0.0, sigma: float = 1.0) -> float:
    s = max(1e-6, float(sigma))
    return 0.5 * (1.0 + math.erf((float(x) - float(mu)) / (s * math.sqrt(2.0))))


def _norm_book(book: Any) -> str:
    return str(book or "").strip().lower()


def is_sharp_book(book: Any) -> bool:
    b = _norm_book(book)
    return b in SHARP_BOOKS or any(k in b for k in SHARP_BOOKS)


def is_named_live_book(book: Any) -> bool:
    b = _norm_book(book)
    return b not in EXCLUDED_BOOKS and not b.startswith("action_book_")


def devig_two_way(price_a: Any, price_b: Any) -> Tuple[Optional[float], Optional[float]]:
    """Proportional two-way devig returning fair win probabilities (p_a, p_b)."""
    ia = implied_prob_american(price_a)
    ib = implied_prob_american(price_b)
    if ia is None or ib is None:
        return None, None
    total = ia + ib
    if total <= 0:
        return None, None
    return ia / total, ib / total


def compute_clv_pts(market: str, side: str, bet_line: Any, close_line: Any) -> Optional[float]:
    """Positive CLV means the bettor got a better number than closing line."""
    if bet_line is None or close_line is None:
        return None
    try:
        bl = float(bet_line)
        cl = float(close_line)
    except Exception:
        return None
    mkt = str(market or "").upper().strip()
    sd = str(side or "").upper().strip()
    if mkt.startswith("TOTAL"):
        return round((cl - bl) if sd == "OVER" else (bl - cl), 3)
    if mkt.startswith("SPREAD"):
        return round(bl - cl, 3)
    return None


def compute_ml_clv_pct(bet_price: Any, close_price: Any) -> Optional[float]:
    """Positive means closing implied win probability is higher than bet implied probability."""
    ib = implied_prob_american(bet_price)
    ic = implied_prob_american(close_price)
    if ib is None or ic is None:
        return None
    return round((ic - ib) * 100.0, 3)


def eval_price_discrepancy(
    market: str,
    side: str,
    retail_line: Any,
    retail_price: Any,
    bench_line: Any,
    bench_fair_prob: Optional[float],
    *,
    sigma_spread: float = 11.2,
    sigma_total: float = 15.5,
    full_precision: bool = False,
) -> Dict[str, Optional[float]]:
    """Compute line edge (pts), fair win prob, and EV vs a two-way benchmark."""
    mkt = str(market or "").upper().strip()
    sd = str(side or "").upper().strip()

    if retail_price is None or abs(float(retail_price)) < 100:
        return {"line_edge_pts": None, "fair_win_prob": None, "ev_per_unit": None}

    base_p = float(bench_fair_prob) if bench_fair_prob is not None else 0.5
    base_p = max(0.02, min(0.98, base_p))

    if mkt == "MONEYLINE":
        ev = ev_per_unit(base_p, retail_price)
        return {
            "line_edge_pts": 0.0,
            "fair_win_prob": base_p if full_precision else round(base_p, 4),
            "ev_per_unit": ev if full_precision or ev is None else round(ev, 4),
        }

    if retail_line is None or bench_line is None:
        return {"line_edge_pts": None, "fair_win_prob": None, "ev_per_unit": None}

    rl = float(retail_line)
    bl = float(bench_line)
    sigma = float(sigma_total) if mkt.startswith("TOTAL") else float(sigma_spread)

    # Edge points in bettor's favor
    if mkt.startswith("TOTAL"):
        edge_pts = (bl - rl) if sd == "OVER" else (rl - bl)
    else:
        edge_pts = rl - bl

    # Translate benchmark fair prob (for its own line bl) to expected latent mean
    # For normal(mu, sigma) centered around bl: P(cover bl) = base_p => edge_pts shifts z by edge_pts/sigma.
    # Use inverse-normal approx around 0.5 (linearized near 0.5 is exact to <0.1% for 0.40-0.60):
    # More accurately, solve z0 via binary search so Phi(z0) = base_p, then Phi(z0 + edge_pts/sigma).
    lo, hi = -4.0, 4.0
    for _ in range(28):
        mid = 0.5 * (lo + hi)
        if normal_cdf(mid) < base_p:
            lo = mid
        else:
            hi = mid
    z0 = 0.5 * (lo + hi)
    fair_p = max(0.02, min(0.98, normal_cdf(z0 + (edge_pts / max(1.0, sigma)))))
    ev = ev_per_unit(fair_p, retail_price)
    return {
        "line_edge_pts": round(edge_pts, 3),
        "fair_win_prob": fair_p if full_precision else round(fair_p, 4),
        "ev_per_unit": ev if full_precision or ev is None else round(ev, 4),
    }


def american_profit_per_unit(price: Any) -> float:
    try:
        p = float(price)
        if abs(p) < 100:
            p = -110.0
    except Exception:
        p = -110.0
    return (p / 100.0) if p > 0 else (100.0 / abs(p))


def grade_bet(
    market: str,
    side: str,
    line: Any,
    price: Any,
    home_score: float,
    away_score: float,
) -> Tuple[str, float]:
    """Grade SPREAD/TOTAL/MONEYLINE (and 1H variants) against final scores."""
    mkt = str(market or "").upper().strip()
    sd = str(side or "").upper().strip()
    hs = float(home_score)
    as_ = float(away_score)

    if mkt == "MONEYLINE":
        if hs == as_:
            return "PUSH", 0.0
        won = (hs > as_) if sd == "HOME" else (as_ > hs)
        return ("WIN", round(american_profit_per_unit(price), 4)) if won else ("LOSS", -1.0)

    if line is None:
        return "VOID", 0.0
    lv = float(line)

    if mkt.startswith("SPREAD"):
        adj = (hs + lv - as_) if sd == "HOME" else (as_ + lv - hs)
        if abs(adj) < 1e-9:
            return "PUSH", 0.0
        return ("WIN", round(american_profit_per_unit(price), 4)) if adj > 0 else ("LOSS", -1.0)

    if mkt.startswith("TOTAL"):
        tot = hs + as_
        if abs(tot - lv) < 1e-9:
            return "PUSH", 0.0
        won = (tot > lv) if sd == "OVER" else (tot < lv)
        return ("WIN", round(american_profit_per_unit(price), 4)) if won else ("LOSS", -1.0)

    return "VOID", 0.0


def summarize_bets(bets: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarize outcomes, ROI, drawdown, CLV, and market/book splits."""
    valid = [b for b in bets if b.get("outcome") in ("WIN", "LOSS", "PUSH")]
    wins = sum(1 for b in valid if b["outcome"] == "WIN")
    losses = sum(1 for b in valid if b["outcome"] == "LOSS")
    pushes = sum(1 for b in valid if b["outcome"] == "PUSH")
    decided = wins + losses
    total_pnl = round(sum(float(b.get("pnl_units") or 0.0) for b in valid), 4)
    days_set = {str(b.get("day_et")) for b in valid if b.get("day_et")}
    n_days = len(days_set)

    # Max drawdown chronologically
    ordered = sorted(valid, key=lambda b: (str(b.get("start_time") or ""), str(b.get("event_id") or "")))
    eq = 0.0
    peak = 0.0
    max_dd = 0.0
    for b in ordered:
        eq += float(b.get("pnl_units") or 0.0)
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd

    clv_vals = [float(b["clv_pts"]) for b in valid if b.get("clv_pts") is not None]
    ml_clv_vals = [float(b["ml_clv_pct"]) for b in valid if b.get("ml_clv_pct") is not None]
    beat_close_flags = [
        (float(b["clv_pts"]) > 0.0 if b.get("clv_pts") is not None else float(b["ml_clv_pct"]) > 0.0)
        for b in valid
        if (b.get("clv_pts") is not None or b.get("ml_clv_pct") is not None)
    ]

    by_market: Dict[str, Any] = {}
    mkt_groups = collections.defaultdict(list)
    book_groups = collections.defaultdict(list)
    for b in valid:
        mkt_groups[str(b.get("market") or "OTHER")].append(b)
        book_groups[str(b.get("book") or "Unknown")].append(b)

    for mk, grp in sorted(mkt_groups.items()):
        mw = sum(1 for x in grp if x["outcome"] == "WIN")
        ml = sum(1 for x in grp if x["outcome"] == "LOSS")
        mp = sum(1 for x in grp if x["outcome"] == "PUSH")
        m_pnl = round(sum(float(x.get("pnl_units") or 0.0) for x in grp), 4)
        m_dec = mw + ml
        m_clv = [float(x["clv_pts"]) for x in grp if x.get("clv_pts") is not None]
        by_market[mk] = {
            "n": len(grp),
            "wins": mw,
            "losses": ml,
            "pushes": mp,
            "win_rate": round(mw / m_dec, 4) if m_dec else None,
            "total_pnl_units": m_pnl,
            "roi_pct": round((m_pnl / m_dec) * 100.0, 2) if m_dec else None,
            "mean_clv_pts": round(sum(m_clv) / len(m_clv), 3) if m_clv else None,
        }

    by_book: Dict[str, Any] = {}
    for bk, grp in sorted(book_groups.items(), key=lambda kv: -len(kv[1])):
        bw = sum(1 for x in grp if x["outcome"] == "WIN")
        bl = sum(1 for x in grp if x["outcome"] == "LOSS")
        b_dec = bw + bl
        b_pnl = round(sum(float(x.get("pnl_units") or 0.0) for x in grp), 4)
        by_book[bk] = {
            "n": len(grp),
            "wins": bw,
            "losses": bl,
            "win_rate": round(bw / b_dec, 4) if b_dec else None,
            "total_pnl_units": b_pnl,
            "roi_pct": round((b_pnl / b_dec) * 100.0, 2) if b_dec else None,
        }

    return {
        "n_bets": len(valid),
        "active_days": n_days,
        "bets_per_day": round(len(valid) / n_days, 2) if n_days else 0.0,
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "win_rate": round(wins / decided, 4) if decided else None,
        "total_pnl_units": total_pnl,
        "roi_pct": round((total_pnl / decided) * 100.0, 2) if decided else None,
        "max_drawdown_units": round(max_dd, 4),
        "clv_n": len(clv_vals) + len(ml_clv_vals),
        "mean_clv_pts": round(sum(clv_vals) / len(clv_vals), 3) if clv_vals else None,
        "beat_close_pct": round(
            (sum(1 for flag in beat_close_flags if flag) / len(beat_close_flags)) * 100.0, 1
        ) if beat_close_flags else None,
        "mean_ml_clv_pct": round(sum(ml_clv_vals) / len(ml_clv_vals), 3) if ml_clv_vals else None,
        "by_market": by_market,
        "by_book": by_book,
    }


def _to_utc(dt_val: Any) -> Optional[datetime]:
    if dt_val is None:
        return None
    if isinstance(dt_val, str):
        try:
            dt_val = datetime.fromisoformat(dt_val.replace("Z", "+00:00"))
        except Exception:
            return None
    if not isinstance(dt_val, datetime):
        return None
    if dt_val.tzinfo is None:
        return dt_val.replace(tzinfo=timezone.utc)
    return dt_val.astimezone(timezone.utc)


def _et_day(dt_val: Any) -> str:
    dt = _to_utc(dt_val)
    if dt is None:
        return ""
    return (dt - timedelta(hours=5)).strftime("%Y-%m-%d")


def _safe_float(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def _build_benchmarks_at_cutoff(
    snaps: List[Dict[str, Any]],
    cutoff: datetime,
    *,
    window_minutes: int = 90,
    sharp_window_minutes: Optional[int] = None,
) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Build latest quotes per (book, market, side) within [cutoff-window, cutoff]."""
    cutoff_dt = _to_utc(cutoff)
    if cutoff_dt is None:
        return {}
    retail_earliest = cutoff_dt - timedelta(minutes=window_minutes)
    sharp_earliest = (
        cutoff_dt - timedelta(minutes=max(int(sharp_window_minutes), int(window_minutes)))
        if sharp_window_minutes is not None
        else retail_earliest
    )
    latest_by_bms: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for s in snaps:
        cap = _to_utc(s.get("captured_at"))
        if cap is None or cap > cutoff_dt:
            continue
        bk = _norm_book(s.get("book"))
        if not is_named_live_book(bk):
            continue
        earliest = sharp_earliest if is_sharp_book(bk) else retail_earliest
        if cap < earliest:
            continue
        mkt = str(s.get("market_type") or "").upper()
        sd = str(s.get("side") or "").upper()
        if mkt not in ("SPREAD", "TOTAL", "MONEYLINE"):
            continue
        pr = s.get("price")
        if pr is None or abs(int(pr)) < 100:
            continue
        if mkt in ("SPREAD", "TOTAL") and s.get("line_value") is None:
            continue
        key = (bk, mkt, sd)
        prev = latest_by_bms.get(key)
        if prev is None or _to_utc(prev["captured_at"]) <= cap:
            latest_by_bms[key] = s

    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for mkt in ("SPREAD", "TOTAL", "MONEYLINE"):
        s1, s2 = ("OVER", "UNDER") if mkt == "TOTAL" else ("HOME", "AWAY")
        sharp_pairs: List[Tuple[str, Dict[str, Any], Dict[str, Any], float, float]] = []
        named_pairs: List[Tuple[str, Dict[str, Any], Dict[str, Any], float, float]] = []
        books = {bk for (bk, m, _) in latest_by_bms.keys() if m == mkt}

        for bk in sorted(books):
            q1 = latest_by_bms.get((bk, mkt, s1))
            q2 = latest_by_bms.get((bk, mkt, s2))
            if not q1 or not q2:
                continue
            if mkt in ("SPREAD", "TOTAL"):
                l1 = float(q1["line_value"])
                l2 = float(q2["line_value"])
                if mkt == "SPREAD" and abs(l1 + l2) > 0.01:
                    continue
                if mkt == "TOTAL" and abs(l1 - l2) > 0.01:
                    continue
            p1, p2 = devig_two_way(q1["price"], q2["price"])
            if p1 is None or p2 is None:
                continue
            row = (bk, q1, q2, p1, p2)
            named_pairs.append(row)
            if is_sharp_book(bk):
                sharp_pairs.append(row)

        retail_quotes: Dict[str, List[Dict[str, Any]]] = {s1: [], s2: []}
        for bk in sorted(books):
            if not is_playable_retail_book(bk):
                continue
            for sd_k in (s1, s2):
                q = latest_by_bms.get((bk, mkt, sd_k))
                if q:
                    retail_quotes[sd_k].append(q)

        sharp_bench = None
        if sharp_pairs:
            # Prefer Pinnacle -> Circa -> first available sharp book, or median if 2+
            sharp_pairs.sort(key=lambda r: (0 if "pinnacle" in r[0] else 1 if "circa" in r[0] else 2, r[0]))
            lines = [float(r[1]["line_value"]) for r in sharp_pairs if r[1].get("line_value") is not None]
            sharp_bench = {
                "books": [r[0] for r in sharp_pairs],
                "line_s1": statistics.median(lines) if lines else None,
                "line_s2": (
                    (statistics.median([float(r[2]["line_value"]) for r in sharp_pairs]))
                    if mkt in ("SPREAD", "TOTAL")
                    else None
                ),
                "p_s1": statistics.median([r[3] for r in sharp_pairs]),
                "p_s2": statistics.median([r[4] for r in sharp_pairs]),
                "close_s1_price": sharp_pairs[0][1]["price"],
                "close_s2_price": sharp_pairs[0][2]["price"],
            }

        market_bench = None
        if len(named_pairs) >= 3:
            lines_1 = [float(r[1]["line_value"]) for r in named_pairs if r[1].get("line_value") is not None]
            lines_2 = [float(r[2]["line_value"]) for r in named_pairs if r[2].get("line_value") is not None]
            market_bench = {
                "n_books": len(named_pairs),
                "line_s1": statistics.median(lines_1) if lines_1 else None,
                "line_s2": statistics.median(lines_2) if lines_2 else None,
                "p_s1": statistics.median([r[3] for r in named_pairs]),
                "p_s2": statistics.median([r[4] for r in named_pairs]),
                "close_s1_price": int(round(statistics.median([float(r[1]["price"]) for r in named_pairs]))),
                "close_s2_price": int(round(statistics.median([float(r[2]["price"]) for r in named_pairs]))),
            }

        out[(mkt, s1)] = {
            "retail": retail_quotes[s1],
            "sharp": None if not sharp_bench else {
                "line": sharp_bench["line_s1"],
                "fair_prob": sharp_bench["p_s1"],
                "price": sharp_bench["close_s1_price"],
                "books": sharp_bench["books"],
            },
            "market": None if not market_bench else {
                "line": market_bench["line_s1"],
                "fair_prob": market_bench["p_s1"],
                "price": market_bench["close_s1_price"],
                "n_books": market_bench["n_books"],
            },
        }
        out[(mkt, s2)] = {
            "retail": retail_quotes[s2],
            "sharp": None if not sharp_bench else {
                "line": sharp_bench["line_s2"],
                "fair_prob": sharp_bench["p_s2"],
                "price": sharp_bench["close_s2_price"],
                "books": sharp_bench["books"],
            },
            "market": None if not market_bench else {
                "line": market_bench["line_s2"],
                "fair_prob": market_bench["p_s2"],
                "price": market_bench["close_s2_price"],
                "n_books": market_bench["n_books"],
            },
        }
    return out


def _best_retail_quote(quotes: List[Dict[str, Any]], market: str, side: str) -> Optional[Dict[str, Any]]:
    if not quotes:
        return None
    if market == "SPREAD":
        return max(quotes, key=lambda q: (float(q["line_value"]), float(q["price"])))
    if market == "TOTAL" and side == "OVER":
        return max(quotes, key=lambda q: (-float(q["line_value"]), float(q["price"])))
    if market == "TOTAL" and side == "UNDER":
        return max(quotes, key=lambda q: (float(q["line_value"]), float(q["price"])))
    return max(quotes, key=lambda q: float(q["price"]))


def run_price_edge_and_clv_report(days: int = 60, limit_games: int = 1000) -> Dict[str, Any]:
    """Read-only report over production Neon DB for all-games CLV and price-discrepancy."""
    from src.database import get_db_connection, _exec

    days = max(3, min(int(days), 365))
    limit_games = max(20, min(int(limit_games), 2500))

    with get_db_connection() as conn:
        games_rows = [
            dict(r)
            for r in _exec(
                conn,
                """
                SELECT e.id, e.home_team, e.away_team, e.start_time,
                       r.home_score, r.away_score, r.home_score_1h, r.away_score_1h
                FROM events e
                JOIN game_results r ON r.event_id = e.id
                WHERE e.league = 'NCAAM'
                  AND COALESCE(r.final, FALSE) = TRUE
                  AND r.home_score IS NOT NULL
                  AND r.away_score IS NOT NULL
                  AND (r.home_score + r.away_score) > 30
                  AND e.start_time < NOW()
                  AND e.start_time >= NOW() - (%(d)s || ' days')::interval
                ORDER BY e.start_time DESC
                LIMIT %(lim)s
                """,
                {"d": days, "lim": limit_games},
            ).fetchall()
        ]

        if not games_rows:
            return {"days": days, "completed_games": 0, "error": "No completed NCAAM games found"}

        event_ids = [g["id"] for g in games_rows]
        games_by_id = {g["id"]: g for g in games_rows}

        # Book / snapshot coverage + all pre-tip snapshots within 12h of start_time
        snaps_rows = [
            dict(r)
            for r in _exec(
                conn,
                """
                SELECT o.event_id, o.book, o.market_type, o.side, o.line_value, o.price, o.captured_at
                FROM odds_snapshots o
                JOIN events e ON e.id = o.event_id
                WHERE o.event_id = ANY(%(eids)s)
                  AND o.market_type IN ('SPREAD', 'TOTAL', 'MONEYLINE')
                  AND o.captured_at < e.start_time
                  AND o.captured_at >= e.start_time - INTERVAL '12 hours'
                ORDER BY o.event_id, o.captured_at ASC
                """,
                {"eids": event_ids},
            ).fetchall()
        ]

        dtp_rows = [
            dict(r)
            for r in _exec(
                conn,
                """
                SELECT DISTINCT ON (d.event_id)
                       d.event_id, d.computed_at, d.model_version, d.is_actionable, d.rec_json, d.context_json
                FROM daily_top_picks d
                JOIN events e ON e.id = d.event_id
                WHERE d.event_id = ANY(%(eids)s)
                  AND d.league = 'NCAAM'
                  AND d.context_json IS NOT NULL
                  AND d.computed_at < e.start_time
                ORDER BY d.event_id, d.computed_at DESC
                """,
                {"eids": event_ids},
            ).fetchall()
        ]

        ev_obs_rows = [
            dict(r)
            for r in _exec(
                conn,
                """
                SELECT a.event_id, a.model_version, a.market, a.side, a.cohort, a.book,
                       a.line, a.price, a.ev, a.ev_cutoff, a.win_prob, a.observed_at,
                       a.tip_at, a.lock_quotes, a.close_quotes,
                       r.home_score, r.away_score, r.home_score_1h, r.away_score_1h
                FROM ncaam_ev_observations a
                JOIN events e ON e.id = a.event_id
                LEFT JOIN game_results r ON r.event_id = e.id AND COALESCE(r.final, FALSE) = TRUE
                WHERE a.tip_at < NOW()
                  AND a.tip_at >= NOW() - (%(d)s || ' days')::interval
                ORDER BY a.observed_at DESC
                """,
                {"d": days},
            ).fetchall()
        ]

        ckpt_rows = [
            dict(r)
            for r in _exec(
                conn,
                """
                SELECT stage, COUNT(*) AS cnt
                FROM ncaam_market_checkpoints
                WHERE event_id = ANY(%(eids)s)
                GROUP BY stage
                """,
                {"eids": event_ids},
            ).fetchall()
        ]

    # ---- A. Odds Coverage ----
    snaps_by_event: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    events_per_book: Dict[str, set] = collections.defaultdict(set)
    for s in snaps_rows:
        snaps_by_event[s["event_id"]].append(s)
        events_per_book[str(s.get("book") or "")].add(s["event_id"])

    book_counts = [
        {
            "book": bk,
            "games": len(eids),
            "tier": "sharp" if is_sharp_book(bk) else ("retail" if is_playable_retail_book(bk) else "other"),
        }
        for bk, eids in sorted(events_per_book.items(), key=lambda kv: -len(kv[1]))[:20]
    ]

    odds_coverage = {
        "completed_games": len(games_rows),
        "games_with_pretip_snaps": len(snaps_by_event),
        "games_with_daily_top_picks": len(dtp_rows),
        "total_snaps_12h": len(snaps_rows),
        "ev_observations_total": len(ev_obs_rows),
        "ev_observations_with_close": sum(1 for r in ev_obs_rows if r.get("close_quotes")),
        "checkpoints_by_stage": {str(r["stage"]): int(r["cnt"]) for r in ckpt_rows},
        "top_books_by_games": book_counts,
    }

    # ---- B. ncaam_ev_observations CLV + realized ROI ----
    obs_groups = collections.defaultdict(
        lambda: {"n": 0, "clv": [], "dp": [], "bets": []}
    )
    for r in ev_obs_rows:
        cq = r.get("close_quotes") or {}
        sides_map = cq.get("sides") if isinstance(cq, dict) else None
        q_close = (
            (sides_map or {}).get(str(r["side"] or "").upper()) or (sides_map or {}).get(r["side"])
            if isinstance(sides_map, dict)
            else None
        )
        clv = compute_clv_pts(r["market"], r["side"], r["line"], q_close.get("line")) if q_close else None
        dp = compute_ml_clv_pct(r["price"], q_close.get("price")) if (q_close and q_close.get("price")) else None

        outcome, pnl = ("VOID", 0.0)
        mkt_u = str(r["market"] or "").upper()
        hs = r.get("home_score_1h") if mkt_u.endswith("_1H") else r.get("home_score")
        as_ = r.get("away_score_1h") if mkt_u.endswith("_1H") else r.get("away_score")
        if hs is not None and as_ is not None:
            outcome, pnl = grade_bet(mkt_u, r["side"], r["line"], r["price"], hs, as_)

        ev_v = float(r.get("ev") or 0.0)
        ev_b = "ev<4%" if ev_v < 0.04 else "ev4-8%" if ev_v < 0.08 else "ev8-12%" if ev_v < 0.12 else "ev12%+"
        keys = (
            ("ALL",),
            ("cohort", str(r["cohort"])),
            ("market", mkt_u),
            ("side", mkt_u, str(r["side"])),
            ("ev", ev_b),
            ("book", str(r["book"])),
            ("model", str(r["model_version"])),
        )
        for k in keys:
            g = obs_groups[k]
            g["n"] += 1
            if clv is not None:
                g["clv"].append(clv)
            if dp is not None:
                g["dp"].append(dp)
            if outcome in ("WIN", "LOSS", "PUSH"):
                g["bets"].append({"outcome": outcome, "pnl_units": pnl})

    ev_obs_summary = {}
    for k, g in sorted(obs_groups.items(), key=lambda kv: -kv[1]["n"]):
        c = g["clv"]
        d = g["dp"]
        dec_bets = [b for b in g["bets"] if b["outcome"] in ("WIN", "LOSS")]
        wins_b = sum(1 for b in dec_bets if b["outcome"] == "WIN")
        pnl_b = round(sum(b["pnl_units"] for b in g["bets"]), 3)
        ev_obs_summary[" | ".join(k)] = {
            "n_obs": g["n"],
            "n_close": len(c) if c else len(d),
            "mean_clv_pts": round(sum(c) / len(c), 3) if c else None,
            "beat_close_pct": round(sum(1 for x in c if x > 0) / len(c) * 100.0, 1) if c else None,
            "mean_price_move_pct": round(sum(d) / len(d), 3) if d else None,
            "n_graded": len(dec_bets),
            "win_rate": round(wins_b / len(dec_bets), 4) if dec_bets else None,
            "roi_pct": round(pnl_b / len(dec_bets) * 100.0, 2) if dec_bets else None,
        }

    # ---- Precompute closing benchmarks per event right before tip ----
    close_bench_by_event: Dict[str, Dict[Tuple[str, str], Dict[str, Any]]] = {}
    dtp_by_event: Dict[str, Dict[str, Any]] = {}
    for row in dtp_rows:
        dtp_by_event[row["event_id"]] = row

    for g in games_rows:
        eid = g["id"]
        st = _to_utc(g["start_time"])
        if st is None:
            continue
        close_bench_by_event[eid] = _build_benchmarks_at_cutoff(
            snaps_by_event.get(eid, []), st - timedelta(seconds=1), window_minutes=240
        )

    # ---- C. All-Games Model CLV & Accuracy (`daily_top_picks` vs Close & Final) ----
    all_games_slices: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for row in dtp_rows:
        eid = row["event_id"]
        g = games_by_id.get(eid)
        if not g:
            continue
        ctx = row.get("context_json")
        if isinstance(ctx, str):
            try:
                ctx = json.loads(ctx)
            except Exception:
                ctx = None
        if not isinstance(ctx, dict):
            continue

        cb = close_bench_by_event.get(eid) or {}
        hs, as_ = float(g["home_score"]), float(g["away_score"])
        day_et = _et_day(g["start_time"])

        fair_sp_h = _safe_float(ctx.get("fair_spread_home"))
        mkt_sp_h = _safe_float(ctx.get("line_at_prediction_spread_home") or ctx.get("current_spread_home"))
        if fair_sp_h is not None and mkt_sp_h is not None:
            diff_sp = fair_sp_h - mkt_sp_h
            if abs(diff_sp) >= 0.5:
                side = "HOME" if diff_sp < 0 else "AWAY"
                bet_line = mkt_sp_h if side == "HOME" else -mkt_sp_h
                close_entry = cb.get(("SPREAD", side), {})
                close_src = close_entry.get("sharp") or close_entry.get("market") or {}
                clv = compute_clv_pts("SPREAD", side, bet_line, close_src.get("line"))
                outcome, pnl = grade_bet("SPREAD", side, bet_line, -110, hs, as_)
                role = (
                    ("home_fav" if mkt_sp_h < 0 else "home_dog")
                    if side == "HOME"
                    else ("away_fav" if mkt_sp_h > 0 else "away_dog")
                )
                abs_sp = abs(mkt_sp_h)
                sp_bkt = "under_6" if abs_sp < 6 else "mid_6_14" if abs_sp < 14 else "blowout_14_22" if abs_sp < 22 else "blowout_22_plus"
                div_abs = abs(diff_sp)
                div_bkt = "0.5_to_1.5" if div_abs < 1.5 else "1.5_to_2.5" if div_abs < 2.5 else "2.5_to_4.0" if div_abs < 4.0 else "4.0_plus"
                rec_b = {
                    "event_id": eid,
                    "day_et": day_et,
                    "start_time": str(g["start_time"]),
                    "market": "SPREAD",
                    "book": "Consensus@-110",
                    "outcome": outcome,
                    "pnl_units": pnl,
                    "clv_pts": clv,
                }
                for s_name in ("spread_all", f"spread_div:{div_bkt}", f"spread_role:{role}", f"spread_bucket:{sp_bkt}"):
                    all_games_slices[s_name].append(rec_b)

        fair_tot = _safe_float(ctx.get("fair_total"))
        mkt_tot = _safe_float(ctx.get("line_at_prediction_total") or ctx.get("current_total"))
        if fair_tot is not None and mkt_tot is not None:
            diff_tot = fair_tot - mkt_tot
            if abs(diff_tot) >= 0.5:
                side = "OVER" if diff_tot > 0 else "UNDER"
                close_entry = cb.get(("TOTAL", side), {})
                close_src = close_entry.get("sharp") or close_entry.get("market") or {}
                clv = compute_clv_pts("TOTAL", side, mkt_tot, close_src.get("line"))
                outcome, pnl = grade_bet("TOTAL", side, mkt_tot, -110, hs, as_)
                div_abs = abs(diff_tot)
                div_bkt = "0.5_to_2.0" if div_abs < 2.0 else "2.0_to_4.0" if div_abs < 4.0 else "4.0_plus"
                rec_b = {
                    "event_id": eid,
                    "day_et": day_et,
                    "start_time": str(g["start_time"]),
                    "market": "TOTAL",
                    "book": "Consensus@-110",
                    "outcome": outcome,
                    "pnl_units": pnl,
                    "clv_pts": clv,
                }
                for s_name in ("total_all", f"total_side:{side}", f"total_div:{div_bkt}"):
                    all_games_slices[s_name].append(rec_b)

    all_games_model_clv = {k: summarize_bets(v) for k, v in sorted(all_games_slices.items())}

    # ---- D. Price-Discrepancy Backtest (T-30m & T-60m, zero lookahead) ----
    strategy_names = [
        "sharp_ev_2pct",
        "sharp_ev_3pct",
        "sharp_ev_4pct",
        "sharp_line_05pt",
        "sharp_line_10pt",
        "market_ev_2pct",
        "market_ev_3pct",
        "market_ev_4pct",
        "market_line_10pt",
        "hybrid_market_ev_2pct_model_non_veto",
        "dk_fd_market_line_10pt_spread",
        "dk_fd_sharp_line_10pt_spread",
        "dk_fd_sharp_ev_2pct_spread",
        "dk_fd_market_ev_2pct_spread",
        "all_retail_line_10pt_spread_no_home_fav",
        "dk_fd_line_10pt_spread_no_home_fav",
    ]
    price_discrepancy_results: Dict[str, Any] = {}

    for lead_mins in (30, 60):
        strat_bets: Dict[str, List[Dict[str, Any]]] = {s: [] for s in strategy_names}
        games_with_sharp_at_cutoff = 0
        games_with_market_at_cutoff = 0

        for g in games_rows:
            eid = g["id"]
            st = _to_utc(g["start_time"])
            if st is None:
                continue
            cutoff = st - timedelta(minutes=lead_mins)
            bench_map = _build_benchmarks_at_cutoff(snaps_by_event.get(eid, []), cutoff, window_minutes=90)
            close_map = close_bench_by_event.get(eid) or {}
            hs, as_ = float(g["home_score"]), float(g["away_score"])
            day_et = _et_day(st)

            has_sharp_any = any(v.get("sharp") for v in bench_map.values())
            has_market_any = any(v.get("market") for v in bench_map.values())
            if has_sharp_any:
                games_with_sharp_at_cutoff += 1
            if has_market_any:
                games_with_market_at_cutoff += 1

            # Optional model fair line check for hybrid filter
            ctx_model = None
            if eid in dtp_by_event:
                raw_ctx = dtp_by_event[eid].get("context_json")
                if isinstance(raw_ctx, str):
                    try:
                        ctx_model = json.loads(raw_ctx)
                    except Exception:
                        ctx_model = None
                elif isinstance(raw_ctx, dict):
                    ctx_model = raw_ctx

            # Evaluate each market and pick best candidate per game+market per strategy
            for mkt in ("SPREAD", "TOTAL", "MONEYLINE"):
                sides = ("OVER", "UNDER") if mkt == "TOTAL" else ("HOME", "AWAY")
                best_per_strat: Dict[str, Tuple[float, Dict[str, Any]]] = {}

                for sd in sides:
                    slot = bench_map.get((mkt, sd)) or {}
                    retail_all = slot.get("retail") or []
                    best_q = _best_retail_quote(retail_all, mkt, sd)
                    if not best_q:
                        continue
                    r_line = best_q.get("line_value")
                    r_price = best_q.get("price")
                    r_book = best_q.get("book")

                    close_slot = close_map.get((mkt, sd)) or {}
                    close_src = close_slot.get("sharp") or close_slot.get("market") or {}
                    clv_pts = compute_clv_pts(mkt, sd, r_line, close_src.get("line")) if mkt != "MONEYLINE" else None
                    ml_clv = compute_ml_clv_pct(r_price, close_src.get("price")) if mkt == "MONEYLINE" else None
                    outcome, pnl = grade_bet(mkt, sd, r_line, r_price, hs, as_)
                    if outcome == "VOID":
                        continue

                    base_rec = {
                        "event_id": eid,
                        "day_et": day_et,
                        "start_time": str(g["start_time"]),
                        "market": mkt,
                        "side": sd,
                        "book": r_book,
                        "line": r_line,
                        "price": r_price,
                        "outcome": outcome,
                        "pnl_units": pnl,
                        "clv_pts": clv_pts,
                        "ml_clv_pct": ml_clv,
                    }

                    sharp_ref = slot.get("sharp")
                    mkt_ref = slot.get("market")
                    is_home_fav_ref = False
                    if mkt == "SPREAD" and sd == "HOME":
                        ref_line = (sharp_ref or {}).get("line")
                        if ref_line is None:
                            ref_line = (mkt_ref or {}).get("line")
                        if ref_line is not None and float(ref_line) < 0.0:
                            is_home_fav_ref = True

                    if sharp_ref:
                        res_s = eval_price_discrepancy(
                            mkt, sd, r_line, r_price, sharp_ref.get("line"), sharp_ref.get("fair_prob")
                        )
                        ev_s = res_s.get("ev_per_unit")
                        le_s = res_s.get("line_edge_pts")
                        if ev_s is not None:
                            for thr, sname in ((0.02, "sharp_ev_2pct"), (0.03, "sharp_ev_3pct"), (0.04, "sharp_ev_4pct")):
                                if ev_s >= thr:
                                    prev = best_per_strat.get(sname)
                                    if prev is None or ev_s > prev[0]:
                                        best_per_strat[sname] = (ev_s, {**base_rec, "ev": ev_s, "line_edge_pts": le_s})
                        if mkt in ("SPREAD", "TOTAL") and le_s is not None and int(r_price) >= -120:
                            for pthr, sname in ((0.5, "sharp_line_05pt"), (1.0, "sharp_line_10pt")):
                                if le_s >= pthr:
                                    prev = best_per_strat.get(sname)
                                    if prev is None or le_s > prev[0]:
                                        best_per_strat[sname] = (le_s, {**base_rec, "line_edge_pts": le_s})

                    if mkt_ref:
                        res_m = eval_price_discrepancy(
                            mkt, sd, r_line, r_price, mkt_ref.get("line"), mkt_ref.get("fair_prob")
                        )
                        ev_m = res_m.get("ev_per_unit")
                        le_m = res_m.get("line_edge_pts")
                        if ev_m is not None:
                            for thr, sname in ((0.02, "market_ev_2pct"), (0.03, "market_ev_3pct"), (0.04, "market_ev_4pct")):
                                if ev_m >= thr:
                                    prev = best_per_strat.get(sname)
                                    if prev is None or ev_m > prev[0]:
                                        best_per_strat[sname] = (ev_m, {**base_rec, "ev": ev_m, "line_edge_pts": le_m})

                            # Hybrid: market EV >= 2% where model does not strongly oppose (> 1.0 pt)
                            if ev_m >= 0.02:
                                opposes = False
                                if ctx_model and r_line is not None:
                                    if mkt == "SPREAD":
                                        f_sp_h = _safe_float(ctx_model.get("fair_spread_home"))
                                        if f_sp_h is not None:
                                            f_side = f_sp_h if sd == "HOME" else -f_sp_h
                                            # If retail line is worse/lower than fair side by < -1.0 (model wants other side by >1pt)
                                            if float(r_line) - f_side < -1.0:
                                                opposes = True
                                    elif mkt == "TOTAL":
                                        f_tot = _safe_float(ctx_model.get("fair_total"))
                                        if f_tot is not None:
                                            diff_t = (f_tot - float(r_line)) if sd == "OVER" else (float(r_line) - f_tot)
                                            if diff_t < -1.0:
                                                opposes = True
                                if not opposes:
                                    prev = best_per_strat.get("hybrid_market_ev_2pct_model_non_veto")
                                    if prev is None or ev_m > prev[0]:
                                        best_per_strat["hybrid_market_ev_2pct_model_non_veto"] = (
                                            ev_m,
                                            {**base_rec, "ev": ev_m, "line_edge_pts": le_m},
                                        )

                        if mkt in ("SPREAD", "TOTAL") and le_m is not None and int(r_price) >= -120 and le_m >= 1.0:
                            prev = best_per_strat.get("market_line_10pt")
                            if prev is None or le_m > prev[0]:
                                best_per_strat["market_line_10pt"] = (le_m, {**base_rec, "line_edge_pts": le_m})

                    # Dedicated SPREAD-only strategies (all-retail no-home-fav + DK/FD-only)
                    if mkt == "SPREAD" and not is_home_fav_ref and int(r_price) >= -120:
                        best_edge_any = max(
                            [
                                v
                                for v in (
                                    (eval_price_discrepancy(mkt, sd, r_line, r_price, sharp_ref.get("line"), sharp_ref.get("fair_prob")).get("line_edge_pts") if sharp_ref else None),
                                    (eval_price_discrepancy(mkt, sd, r_line, r_price, mkt_ref.get("line"), mkt_ref.get("fair_prob")).get("line_edge_pts") if mkt_ref else None),
                                )
                                if v is not None
                            ],
                            default=None,
                        )
                        if best_edge_any is not None and best_edge_any >= 1.0:
                            prev = best_per_strat.get("all_retail_line_10pt_spread_no_home_fav")
                            if prev is None or best_edge_any > prev[0]:
                                best_per_strat["all_retail_line_10pt_spread_no_home_fav"] = (
                                    best_edge_any,
                                    {**base_rec, "line_edge_pts": best_edge_any},
                                )

                    if mkt == "SPREAD":
                        dk_fd_q = _best_retail_quote(
                            [q for q in retail_all if _norm_book(q.get("book")) in ("draftkings", "fanduel")],
                            mkt,
                            sd,
                        )
                        if dk_fd_q:
                            df_line = dk_fd_q.get("line_value")
                            df_price = dk_fd_q.get("price")
                            df_book = dk_fd_q.get("book")
                            df_clv = compute_clv_pts(mkt, sd, df_line, close_src.get("line"))
                            df_out, df_pnl = grade_bet(mkt, sd, df_line, df_price, hs, as_)
                            if df_out != "VOID":
                                df_rec = {
                                    "event_id": eid,
                                    "day_et": day_et,
                                    "start_time": str(g["start_time"]),
                                    "market": mkt,
                                    "side": sd,
                                    "book": df_book,
                                    "line": df_line,
                                    "price": df_price,
                                    "outcome": df_out,
                                    "pnl_units": df_pnl,
                                    "clv_pts": df_clv,
                                    "ml_clv_pct": None,
                                }
                                df_le_best = None
                                if sharp_ref:
                                    df_s = eval_price_discrepancy(mkt, sd, df_line, df_price, sharp_ref.get("line"), sharp_ref.get("fair_prob"))
                                    df_ev_s = df_s.get("ev_per_unit")
                                    df_le_s = df_s.get("line_edge_pts")
                                    if df_ev_s is not None and df_ev_s >= 0.02:
                                        prev = best_per_strat.get("dk_fd_sharp_ev_2pct_spread")
                                        if prev is None or df_ev_s > prev[0]:
                                            best_per_strat["dk_fd_sharp_ev_2pct_spread"] = (df_ev_s, {**df_rec, "ev": df_ev_s, "line_edge_pts": df_le_s})
                                    if df_le_s is not None and int(df_price) >= -120 and df_le_s >= 1.0:
                                        df_le_best = df_le_s if (df_le_best is None or df_le_s > df_le_best) else df_le_best
                                        prev = best_per_strat.get("dk_fd_sharp_line_10pt_spread")
                                        if prev is None or df_le_s > prev[0]:
                                            best_per_strat["dk_fd_sharp_line_10pt_spread"] = (df_le_s, {**df_rec, "line_edge_pts": df_le_s})
                                if mkt_ref:
                                    df_m = eval_price_discrepancy(mkt, sd, df_line, df_price, mkt_ref.get("line"), mkt_ref.get("fair_prob"))
                                    df_ev_m = df_m.get("ev_per_unit")
                                    df_le_m = df_m.get("line_edge_pts")
                                    if df_ev_m is not None and df_ev_m >= 0.02:
                                        prev = best_per_strat.get("dk_fd_market_ev_2pct_spread")
                                        if prev is None or df_ev_m > prev[0]:
                                            best_per_strat["dk_fd_market_ev_2pct_spread"] = (df_ev_m, {**df_rec, "ev": df_ev_m, "line_edge_pts": df_le_m})
                                    if df_le_m is not None and int(df_price) >= -120 and df_le_m >= 1.0:
                                        df_le_best = df_le_m if (df_le_best is None or df_le_m > df_le_best) else df_le_best
                                        prev = best_per_strat.get("dk_fd_market_line_10pt_spread")
                                        if prev is None or df_le_m > prev[0]:
                                            best_per_strat["dk_fd_market_line_10pt_spread"] = (df_le_m, {**df_rec, "line_edge_pts": df_le_m})
                                if df_le_best is not None and not is_home_fav_ref and int(df_price) >= -120 and df_le_best >= 1.0:
                                    prev = best_per_strat.get("dk_fd_line_10pt_spread_no_home_fav")
                                    if prev is None or df_le_best > prev[0]:
                                        best_per_strat["dk_fd_line_10pt_spread_no_home_fav"] = (df_le_best, {**df_rec, "line_edge_pts": df_le_best})

                for sname, (_, picked) in best_per_strat.items():
                    strat_bets[sname].append(picked)

        price_discrepancy_results[f"T-{lead_mins}m"] = {
            "games_with_sharp_benchmark": games_with_sharp_at_cutoff,
            "games_with_market_consensus": games_with_market_at_cutoff,
            "strategies": {sname: summarize_bets(strat_bets[sname]) for sname in strategy_names},
        }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "days": days,
        "odds_coverage": odds_coverage,
        "ev_observations_clv": ev_obs_summary,
        "all_games_model_clv": all_games_model_clv,
        "price_discrepancy_backtest": price_discrepancy_results,
    }
