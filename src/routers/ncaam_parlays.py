"""NCAAM parlay endpoints extracted from src/api.py."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Response

router = APIRouter()


@router.get("/api/ncaam/parlays/today")
async def get_ncaam_parlays_today(
    response: Response,
    min_ev_per_unit: float = 0.02,
    parlay_odds_lo: int = -120,
    parlay_odds_hi: int = 800,
    max_legs: int = 2,
    limit_legs: int = 80,
    strategy: str = "all",  # 'all' | 'home_fav'
    days_ago: int = 0,
    date: Optional[str] = None,
    persist: bool = False,
):
    """2-leg and 3-leg parlay recommendations for today's NCAAM slate."""
    import src.api as api_mod

    response.headers["Cache-Control"] = "private, max-age=30, stale-while-revalidate=300"
    return api_mod._compute_ncaam_parlays_today(
        min_ev_per_unit=min_ev_per_unit,
        parlay_odds_lo=parlay_odds_lo,
        parlay_odds_hi=parlay_odds_hi,
        max_legs=max_legs,
        limit_legs=limit_legs,
        strategy=strategy,
        days_ago=days_ago,
        date=date,
        persist=persist,
    )


@router.get("/api/ncaam/parlays/performance-report")
async def ncaam_parlay_performance_report(
    response: Response,
    days: int = 400,
    season: Optional[str] = None,
):
    """Performance report for Official Daily 2-leg NCAAM parlays (spread/total/ML/1H legs)."""
    import src.api as api_mod
    from src.database import get_db_connection, _exec
    from src.services.ncaam_parlay_service import (
        combine_leg_outcomes,
        dec_from_american,
        grade_parlay_leg_from_scores,
        publication_timing,
    )
    from src.utils.bet_timing import extract_bet_timing_action
    from src.utils.model_performance import get_row_season, payout_per_unit

    response.headers["Cache-Control"] = "no-store, max-age=0"

    try:
        days = int(days)
    except Exception:
        days = 400
    days = max(1, min(days, 1200))

    season_filter = (
        str(season).strip()
        if season is not None and str(season).strip() and str(season).strip().upper() != "ALL"
        else None
    )

    use_cache = os.getenv("REQUIRE_DATABASE") != "0"
    cache_key = f"parlay_perf:{days}:{season_filter or ''}"
    if use_cache:
        hit = api_mod._PERF_RESPONSE_CACHE.get(cache_key)
        if hit and (time.time() - float(hit[0])) < 30.0:
            return hit[1]

    rows = []
    with get_db_connection() as conn:
        try:
            rows = _exec(
                conn,
                """
                SELECT
                  p.id,
                  p.kind,
                  p.date_et,
                  p.american_odds,
                  p.p_win,
                  p.ev,
                  p.bucket,
                  p.event_id_1,
                  p.event_id_2,
                  p.parlay_json,
                  p.locked_at,
                  p.created_at
                FROM recommended_parlays p
                WHERE p.league = 'NCAAM'
                  AND p.kind IN ('ML2', 'VALUE2', 'ML3')
                  AND (
                    p.date_et >= (NOW() AT TIME ZONE 'America/New_York' - (%(d)s || ' days')::interval)::date::text
                    OR p.created_at >= NOW() - (%(d)s || ' days')::interval
                  )
                ORDER BY p.date_et DESC, COALESCE(p.locked_at, p.created_at) DESC
                """,
                {"d": int(days)},
            ).fetchall()
        except Exception:
            rows = []

        parsed_rows = []
        event_ids_set = set()
        legacy_event_ids_set = set()

        for raw_r in rows or []:
            d = dict(raw_r)
            pj = d.get("parlay_json")
            if isinstance(pj, str):
                try:
                    pj = json.loads(pj)
                except Exception:
                    pj = None
            raw_legs = pj.get("legs") if isinstance(pj, dict) and isinstance(pj.get("legs"), list) else None
            if raw_legs:
                for lg in raw_legs:
                    if isinstance(lg, dict) and lg.get("event_id"):
                        event_ids_set.add(str(lg["event_id"]))
            else:
                for eid_col in ("event_id_1", "event_id_2"):
                    if d.get(eid_col):
                        eid_s = str(d[eid_col])
                        event_ids_set.add(eid_s)
                        legacy_event_ids_set.add(eid_s)
            parsed_rows.append((d, pj if isinstance(pj, dict) else {}, raw_legs))

        gr_map = {}
        if event_ids_set:
            try:
                gr_rows = _exec(
                    conn,
                    """
                    SELECT
                      e.id AS event_id,
                      e.home_team,
                      e.away_team,
                      e.start_time,
                      gr.home_score,
                      gr.away_score,
                      gr.home_score_1h,
                      gr.away_score_1h,
                      COALESCE(gr.final, FALSE) AS final
                    FROM events e
                    LEFT JOIN game_results gr ON gr.event_id = e.id
                    WHERE e.id = ANY(%s)
                    """,
                    (list(event_ids_set),),
                ).fetchall()
                for gr in gr_rows or []:
                    gd = dict(gr)
                    gr_map[str(gd["event_id"])] = gd
            except Exception:
                gr_map = {}

        legacy_pred_map = {}
        if legacy_event_ids_set:
            try:
                mp_rows = _exec(
                    conn,
                    """
                    SELECT DISTINCT ON (event_id)
                      event_id, pick, selection, price, bet_price, outcome, win_prob, ev_per_unit
                    FROM model_predictions
                    WHERE event_id = ANY(%s)
                      AND UPPER(COALESCE(market_type, '')) IN ('MONEYLINE', 'ML', 'H2H')
                    ORDER BY event_id, analyzed_at DESC
                    """,
                    (list(legacy_event_ids_set),),
                ).fetchall()
                for mr in mp_rows or []:
                    md = dict(mr)
                    legacy_pred_map[str(md["event_id"])] = md
            except Exception:
                legacy_pred_map = {}

    items = []
    for d, pj, raw_legs in parsed_rows:
        date_et_val = str(d.get("date_et") or "")[:10]
        if not date_et_val and d.get("created_at"):
            date_et_val = str(d.get("created_at"))[:10]
        row_season = get_row_season({"sport": "NCAAM", "day_et": date_et_val})
        if season_filter and row_season != season_filter:
            continue

        graded_legs = []
        if raw_legs:
            for lg in raw_legs:
                if not isinstance(lg, dict):
                    continue
                eid_s = str(lg.get("event_id") or "")
                gr = gr_map.get(eid_s) or {}
                mkt_u = str(lg.get("market_type") or "MONEYLINE").upper()
                existing_out = str(lg.get("outcome") or "PENDING").upper()
                leg_out = existing_out if existing_out in ("WON", "LOST", "PUSH", "VOID") else "PENDING"

                is_1h = "1H" in mkt_u
                if is_1h:
                    if gr.get("home_score_1h") is not None and gr.get("away_score_1h") is not None:
                        scored_out = grade_parlay_leg_from_scores(lg, gr)
                        if scored_out in ("WON", "LOST", "PUSH", "VOID"):
                            leg_out = scored_out
                elif bool(gr.get("final")) and gr.get("home_score") is not None and gr.get("away_score") is not None:
                    scored_out = grade_parlay_leg_from_scores(lg, gr)
                    if scored_out in ("WON", "LOST", "PUSH", "VOID"):
                        leg_out = scored_out

                score_txt = None
                if is_1h and gr.get("away_score_1h") is not None and gr.get("home_score_1h") is not None:
                    score_txt = f"{gr['away_score_1h']}-{gr['home_score_1h']}"
                elif gr.get("away_score") is not None and gr.get("home_score") is not None:
                    score_txt = f"{gr['away_score']}-{gr['home_score']}"

                away_nm = lg.get("away_team") or gr.get("away_team") or ""
                home_nm = lg.get("home_team") or gr.get("home_team") or ""
                matchup_txt = lg.get("matchup") or (f"{away_nm} @ {home_nm}" if away_nm and home_nm else "")
                team_pick_txt = lg.get("team_pick") or lg.get("selection") or lg.get("pick") or matchup_txt

                graded_legs.append({
                    "event_id": eid_s or None,
                    "matchup": matchup_txt,
                    "team_pick": team_pick_txt,
                    "model_version": lg.get("model_version"),
                    "market_type": lg.get("market_type") or "MONEYLINE",
                    "side": lg.get("side"),
                    "market_line": lg.get("market_line"),
                    "price": lg.get("price"),
                    "book": lg.get("book"),
                    "win_prob": lg.get("win_prob"),
                    "ev": lg.get("ev") if lg.get("ev") is not None else lg.get("ev_per_unit"),
                    "outcome": leg_out,
                    "score": score_txt,
                })
        else:
            for eid_col in ("event_id_1", "event_id_2"):
                eid_s = str(d.get(eid_col) or "")
                gr = gr_map.get(eid_s) or {}
                mp = legacy_pred_map.get(eid_s) or {}
                home_nm = gr.get("home_team") or ""
                away_nm = gr.get("away_team") or ""
                matchup_txt = f"{away_nm} @ {home_nm}" if away_nm and home_nm else eid_s
                pick_txt = mp.get("selection") or mp.get("pick") or home_nm or matchup_txt
                mp_out = str(mp.get("outcome") or "").upper()
                leg_out = mp_out if mp_out in ("WON", "LOST", "PUSH", "VOID") else "PENDING"
                if leg_out == "PENDING" and bool(gr.get("final")) and gr.get("home_score") is not None and gr.get("away_score") is not None:
                    leg_spec = {
                        "market_type": "MONEYLINE",
                        "team_pick": pick_txt,
                        "selection": pick_txt,
                        "is_home_pick": (bool(home_nm) and pick_txt.strip().lower() == home_nm.strip().lower()) if mp else True,
                    }
                    scored_out = grade_parlay_leg_from_scores(leg_spec, gr)
                    if scored_out in ("WON", "LOST", "PUSH", "VOID"):
                        leg_out = scored_out
                score_txt = (
                    f"{gr['away_score']}-{gr['home_score']}"
                    if gr.get("away_score") is not None and gr.get("home_score") is not None
                    else None
                )
                graded_legs.append({
                    "event_id": eid_s or None,
                    "matchup": matchup_txt,
                    "team_pick": pick_txt,
                    "market_type": "MONEYLINE",
                    "side": None,
                    "market_line": None,
                    "price": mp.get("bet_price") if mp.get("bet_price") is not None else mp.get("price"),
                    "book": None,
                    "win_prob": mp.get("win_prob"),
                    "ev": mp.get("ev_per_unit"),
                    "outcome": leg_out,
                    "score": score_txt,
                })

        parlay_out = combine_leg_outcomes([lg["outcome"] for lg in graded_legs])
        price = d.get("american_odds") if d.get("american_odds") is not None else pj.get("american_odds")
        roi = None
        if parlay_out == "WON":
            roi = round(payout_per_unit(price), 4)
        elif parlay_out == "LOST":
            roi = -1.0
        elif parlay_out == "WON (partial)":
            won_prices = []
            for lg in graded_legs:
                if lg["outcome"] == "WON" and lg.get("price") is not None:
                    try:
                        pr_i = int(lg["price"])
                        if abs(pr_i) >= 100:
                            won_prices.append(pr_i)
                    except Exception:
                        continue
            if won_prices:
                dec_won = 1.0
                for pr_i in won_prices:
                    dec_won *= dec_from_american(pr_i)
                roi = round(dec_won - 1.0, 4)
            else:
                roi = 0.0
        elif parlay_out in ("PUSH", "VOID"):
            roi = 0.0

        lk_raw = d.get("locked_at") or pj.get("locked_at") or d.get("created_at")
        if hasattr(lk_raw, "isoformat"):
            lk_raw = lk_raw.isoformat().replace("+00:00", "Z")

        ids = (
            [str(lg.get("event_id")) for lg in raw_legs if isinstance(lg, dict) and lg.get("event_id")]
            if raw_legs
            else [d.get("event_id_1"), d.get("event_id_2")]
        )
        stamps = [d.get("locked_at"), d.get("created_at")]
        timing = publication_timing(
            max(filter(None, stamps)) if d.get("locked_at") else None,
            [gr_map.get(str(eid), {}).get("start_time") for eid in ids],
        )
        items.append({
            "publication_timing": timing,
            "id": d.get("id"),
            "kind": d.get("kind") or "ML2",
            "leg_count": len(graded_legs),
            "date_et": date_et_val,
            "season": row_season,
            "bucket": d.get("bucket") or ("high_confidence" if graded_legs else None),
            "american_odds": price,
            "p_win": float(d.get("p_win") or pj.get("p_win") or 0.0),
            "ev": float(d.get("ev") or pj.get("ev") or 0.0),
            "outcome": parlay_out,
            "roi_per_unit": roi,
            "locked_at": lk_raw,
            "lock_reason": pj.get("lock_reason"),
            "bet_timing_action": extract_bet_timing_action(pj),
            "legs": graded_legs,
        })

    audit_items = [item for item in items if item["publication_timing"] != "on_time"]
    items = [item for item in items if item["publication_timing"] == "on_time"]

    won = sum(1 for x in items if x["outcome"] in ("WON", "WON (partial)"))
    lost = sum(1 for x in items if x["outcome"] == "LOST")
    push = sum(1 for x in items if x["outcome"] == "PUSH")
    void = sum(1 for x in items if x["outcome"] == "VOID")
    pending = sum(1 for x in items if x["outcome"] == "PENDING")

    decided = won + lost
    settled = decided + push
    win_rate = round((won / decided) * 100.0, 1) if decided > 0 else 0.0

    roi_vals = [
        float(x["roi_per_unit"])
        for x in items
        if x["outcome"] in ("WON", "WON (partial)", "LOST", "PUSH") and x["roi_per_unit"] is not None
    ]
    profit_units = round(sum(roi_vals), 2)
    roi_pct = round((sum(roi_vals) / settled) * 100.0, 2) if settled > 0 else 0.0

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "league": "NCAAM",
        "kind": "ALL",
        "days": int(days),
        "season": season_filter,
        "record": {
            "won": won,
            "lost": lost,
            "push": push,
            "void": void,
            "decided": decided,
            "settled": settled,
        },
        "pending": pending,
        "win_rate": win_rate,
        "profit_units": profit_units,
        "roi_pct": roi_pct,
        "items": items,
        "audit_items": audit_items[:100],
    }
    if use_cache:
        api_mod._PERF_RESPONSE_CACHE[cache_key] = (time.time(), payload)
    return payload
