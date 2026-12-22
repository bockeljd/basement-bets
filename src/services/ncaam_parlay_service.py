"""Reusable NCAAM parlay math, leg validation, grading, and 2-leg / 3-leg builder helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo


def dec_from_american(a: int) -> float:
    a = int(a)
    if abs(a) < 100:
        return 1.0
    return 1.0 + (a / 100.0) if a > 0 else 1.0 + (100.0 / abs(a))


def implied_prob_american(a: int) -> float:
    a = int(a)
    if abs(a) < 100:
        return 0.5
    return 100.0 / (a + 100.0) if a > 0 else abs(a) / (abs(a) + 100.0)


def american_from_dec(d: float) -> int:
    if d <= 1.0:
        return 0
    x = d - 1.0
    if x >= 1.0:
        return int(round(x * 100))
    return int(round(-100 / x))


def leg_has_contra_risk(raw_tags: Any) -> bool:
    if not raw_tags:
        return False
    if isinstance(raw_tags, str):
        tag_list = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
    elif isinstance(raw_tags, (list, tuple, set)):
        tag_list = [str(t or "").strip().lower() for t in raw_tags]
    else:
        return False
    return any(
        t in ("contra_sharp_money", "contra_sharp_line") or t.startswith("reverse_steam=")
        for t in tag_list
    )


def combine_leg_outcomes(outcomes: Sequence[Any]) -> str:
    norm = [str(o or "").upper() for o in outcomes]
    if any(o == "LOST" for o in norm):
        return "LOST"
    if not norm or any(o in ("PENDING", "") for o in norm):
        return "PENDING"
    if any(o == "VOID" for o in norm):
        return "VOID"
    if all(o == "WON" for o in norm):
        return "WON"
    if all(o == "PUSH" for o in norm):
        return "PUSH"
    if any(o == "WON" for o in norm) and any(o == "PUSH" for o in norm):
        return "WON (partial)"
    return "PENDING"


def grade_parlay_leg_from_scores(lg: dict, gr: dict) -> Optional[str]:
    """Grade a single parlay leg (MONEYLINE, SPREAD, SPREAD_1H, TOTAL, TOTAL_1H) against final scores."""
    h_team = str(gr.get("home_team") or "").strip().lower()
    a_team = str(gr.get("away_team") or "").strip().lower()
    pick_str = str(lg.get("team_pick") or lg.get("selection") or lg.get("pick") or "").strip()
    pick_low = pick_str.lower()
    mkt = str(lg.get("market_type") or "MONEYLINE").upper()
    is_home = (
        bool(lg.get("is_home_pick"))
        or (str(lg.get("side") or "").upper() == "HOME")
        or (bool(h_team) and h_team in pick_low and (not a_team or a_team not in pick_low))
    )

    if "1H" in mkt:
        if gr.get("home_score_1h") is None or gr.get("away_score_1h") is None:
            return None
        hs = float(gr["home_score_1h"])
        as_ = float(gr["away_score_1h"])
    else:
        if gr.get("home_score") is None or gr.get("away_score") is None:
            return None
        hs = float(gr["home_score"])
        as_ = float(gr["away_score"])

    if "SPREAD" in mkt:
        m_ln = re.search(r"([+-]\d+(?:\.\d+)?)\s*$", pick_str)
        if m_ln:
            ln_val = float(m_ln.group(1))
        elif lg.get("market_line") is not None:
            ln_val = float(lg["market_line"])
        else:
            return None
        margin = ((hs - as_) if is_home else (as_ - hs)) + ln_val
        return "PUSH" if margin == 0 else ("WON" if margin > 0 else "LOST")

    if "TOTAL" in mkt:
        m_ln = re.search(r"(\d+(?:\.\d+)?)\s*$", pick_str)
        if not m_ln and lg.get("market_line") is not None:
            ln_val = float(lg["market_line"])
        elif m_ln:
            ln_val = float(m_ln.group(1))
        else:
            return None
        tot_pts = hs + as_
        is_over = ("OVER" in pick_str.upper()) or (str(lg.get("side") or "").upper() == "OVER")
        diff = (tot_pts - ln_val) if is_over else (ln_val - tot_pts)
        return "PUSH" if diff == 0 else ("WON" if diff > 0 else "LOST")

    diff = (hs - as_) if is_home else (as_ - hs)
    return "PUSH" if diff == 0 else ("WON" if diff > 0 else "LOST")


def _parse_leg_start_utc(val: Any) -> Optional[datetime]:
    if not val:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    try:
        txt = str(val).strip()
        if not txt:
            return None
        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def publication_timing(locked_at, starts):
    locked = _parse_leg_start_utc(locked_at)
    tips = [_parse_leg_start_utc(value) for value in starts]
    if locked is None or len(tips) < 2 or None in tips:
        return "unverified"
    lead = min(tips) - locked
    if lead <= timedelta(0):
        return "after_tip"
    return "on_time" if lead >= timedelta(minutes=30) else "late_pregame"


def ml_win_prob_from_spread(
    fair_spread_home: float,
    sigma_spread: float,
    *,
    side: str = "HOME",
    start_time: Any = None,
    is_early_season: Optional[bool] = None,
    calibrate_fn=None,
) -> float:
    """Convert fair home spread into a heavy-tail, PAVA-calibrated moneyline win probability."""
    if is_early_season is not None:
        early = bool(is_early_season)
    else:
        tip_dt = _parse_leg_start_utc(start_time)
        early = bool(tip_dt is not None and tip_dt.month in (11, 12))

    base_sig = max(8.5, float(sigma_spread or 10.8))
    ml_sigma = base_sig * (1.12 if early else 1.06)
    p_home_raw = 0.5 * (1.0 - math.erf(float(fair_spread_home) / (ml_sigma * math.sqrt(2.0))))
    side_up = str(side or "HOME").strip().upper()
    p_raw = p_home_raw if side_up == "HOME" else (1.0 - p_home_raw)

    if callable(calibrate_fn):
        def _call_cal(val: float) -> float:
            try:
                return float(calibrate_fn(val, is_early_season=early))
            except TypeError:
                return float(calibrate_fn(val))

        yes = _call_cal(p_raw)
        no = _call_cal(1.0 - p_raw)
        wp = (yes / (yes + no)) if (yes + no) > 0 else p_raw
    else:
        wp = p_raw

    return max(0.02, min(0.98, float(wp)))


def evaluate_value_underdog_ml_leg(
    *,
    event_id: str,
    home_team: str,
    away_team: str,
    start_time: Any,
    side: str,
    ml_price: int,
    ml_book: str,
    fair_spread_home: float,
    sigma_spread: float,
    conviction_sources: int,
    calibrate_fn=None,
) -> Optional[dict]:
    """Return a Smart-Risk Value Underdog ML leg (+110..+175) when model & consensus back the upset."""
    try:
        pr = int(ml_price)
        if not (110 <= pr <= 175):
            return None
        if int(conviction_sources or 0) < 2:
            return None
        side_up = str(side or "").strip().upper()
        wp = ml_win_prob_from_spread(
            float(fair_spread_home),
            float(sigma_spread or 10.8),
            side=side_up,
            start_time=start_time,
            calibrate_fn=calibrate_fn,
        )
        ip = implied_prob_american(pr)
        prob_edge = wp - ip
        ev_leg = wp * (dec_from_american(pr) - 1.0) - (1.0 - wp)
        if wp < 0.38 or prob_edge < 0.03 or ev_leg < 0.04:
            return None
        team_nm = home_team if side_up == "HOME" else away_team
        return {
            "event_id": event_id,
            "matchup": f"{away_team} @ {home_team}",
            "away_team": away_team,
            "home_team": home_team,
            "start_time": str(start_time or ""),
            "team_pick": f"{team_nm} ML",
            "pick": team_nm,
            "selection": f"{team_nm} ML",
            "market_type": "MONEYLINE",
            "side": side_up,
            "price": pr,
            "book": ml_book or "Consensus",
            "win_prob": round(wp, 4),
            "ev": round(ev_leg, 4),
            "ev_per_unit": round(ev_leg, 4),
            "outcome": "PENDING",
            "is_home_pick": (side_up == "HOME"),
            "is_sweet_spot_7pt": False,
            "is_value_underdog": True,
            "is_smart_risk": True,
            "risk_tier": "SMART_RISK",
            "conviction_sources": int(conviction_sources),
        }
    except Exception:
        return None


_MAX_PARLAY_SPREAD_LINE = 20.0
_PARLAY_EARLY_LOCK_DRIVERS = frozenset({
    "sharp_price_edge",
    "lagging_book_edge",
    "rlm_confirmed",
    "sharp_backing",
    "our_public_steam",
})

_INTERNAL_LEG_KEYS = (
    "_min_leg_ev",
    "_book_times",
    "_dk_fd_prices",
    "_timing_context",
    "_timing_payload",
    "_book_changed",
    "_price_worsened",
)


def _strip_internal_leg_keys(leg: dict) -> dict:
    return {k: v for k, v in leg.items() if k not in _INTERNAL_LEG_KEYS}


def _safe_json_dict(val: Any) -> Optional[dict]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def _combo_pair_key(combo: dict) -> str:
    return "|".join(sorted(str(lg.get("event_id") or "") for lg in (combo.get("legs") or [])))


def _dtp_has_contra_risk(dtp_entry: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(dtp_entry, dict):
        return False
    rec_obj = dtp_entry.get("rec")
    if isinstance(rec_obj, dict) and leg_has_contra_risk(rec_obj.get("movement_tags")):
        return True
    ctx_obj = dtp_entry.get("context")
    lean_obj = ctx_obj.get("closest_lean") if isinstance(ctx_obj, dict) else None
    if isinstance(lean_obj, dict) and leg_has_contra_risk(lean_obj.get("movement_tags")):
        return True
    return False


def _dtp_has_zero_conviction(dtp_entry: Optional[Dict[str, Any]]) -> bool:
    """Return True when daily_top_picks context explicitly records 0 agreeing rating sources."""
    if not isinstance(dtp_entry, dict):
        return False
    ctx_obj = dtp_entry.get("context")
    if not isinstance(ctx_obj, dict):
        return False
    conv = ctx_obj.get("conviction_sources")
    if conv is None:
        return False
    try:
        return int(conv) <= 0
    except Exception:
        return False


def _dtp_leg_conviction(dtp_entry: Optional[Dict[str, Any]], market_type: str = "SPREAD") -> Optional[int]:
    """Extract numeric conviction_sources for a parlay leg from daily_top_picks rec/context."""
    if not isinstance(dtp_entry, dict):
        return None
    mkt_u = str(market_type or "SPREAD").upper()
    keys = ("conviction_sources_total", "conviction_sources") if "TOTAL" in mkt_u else ("conviction_sources",)
    for container_key in ("rec", "context"):
        obj = dtp_entry.get(container_key)
        if not isinstance(obj, dict):
            continue
        for k in keys:
            val = obj.get(k)
            if val is not None:
                try:
                    return int(val)
                except Exception:
                    continue
    return None


def _dtp_is_non_d1(dtp_entry: Optional[Dict[str, Any]]) -> bool:
    """Return True when daily_top_picks indicates a non-D1 or unrated matchup."""
    if not isinstance(dtp_entry, dict):
        return False
    rec_obj = dtp_entry.get("rec")
    ctx_obj = dtp_entry.get("context")
    if isinstance(rec_obj, dict) and bool(rec_obj.get("is_non_d1")):
        return True
    if isinstance(ctx_obj, dict):
        if bool(ctx_obj.get("is_non_d1")):
            return True
        if ("torvik_spread_home" in ctx_obj and "kenpom_spread_home" in ctx_obj) and (
            ctx_obj.get("torvik_spread_home") is None
            and ctx_obj.get("kenpom_spread_home") is None
        ):
            return True
    return False


def _dtp_should_skip_parlay_leg(dtp_entry: Optional[Dict[str, Any]]) -> bool:
    return (
        _dtp_has_contra_risk(dtp_entry)
        or _dtp_has_zero_conviction(dtp_entry)
        or _dtp_is_non_d1(dtp_entry)
    )


def _attach_leg_timing(leg: dict, dtp_entry: Optional[Dict[str, Any]], ref_now: datetime) -> None:
    from src.utils.bet_timing import VALID_TIMING_ACTIONS, compute_bet_timing

    timing_payload = leg.get("_timing_payload") if isinstance(leg.get("_timing_payload"), dict) else {}
    ctx_obj = dtp_entry.get("context") if isinstance(dtp_entry, dict) and isinstance(dtp_entry.get("context"), dict) else None
    rec_obj = dtp_entry.get("rec") if isinstance(dtp_entry, dict) and isinstance(dtp_entry.get("rec"), dict) else None

    leg_mkt = str(leg.get("market_type") or "MONEYLINE").upper().strip()
    if leg_mkt == "ML":
        leg_mkt = "MONEYLINE"
    leg_side = str(leg.get("side") or "").upper().strip()

    rec_matches = False
    if rec_obj:
        rec_mkt = str(rec_obj.get("bet_type") or rec_obj.get("market_type") or "").upper().strip()
        if rec_mkt in ("ML", "H2H"):
            rec_mkt = "MONEYLINE"
        rec_side = str(rec_obj.get("side") or "").upper().strip()
        rec_matches = (rec_mkt == leg_mkt) and (not rec_side or not leg_side or rec_side == leg_side)

    timing_input: Dict[str, Any] = {}
    if rec_matches and rec_obj:
        timing_input.update(rec_obj)
    elif rec_obj and isinstance(rec_obj.get("signals"), dict):
        timing_input["signals"] = rec_obj["signals"]

    if timing_payload:
        timing_input.update(timing_payload)

    rec_book = str((rec_obj or {}).get("book") or "").strip().lower()
    leg_book = str(leg.get("book") or "").strip().lower()
    book_changed = bool(leg.get("_book_changed")) or (
        bool(leg_book) and bool(rec_book) and leg_book != rec_book
    )

    # Preserve leg-level canonical price/book/ev after DK/FD best-price enrichment
    for k in (
        "event_id",
        "matchup",
        "away_team",
        "home_team",
        "start_time",
        "team_pick",
        "pick",
        "selection",
        "market_type",
        "side",
        "market_line",
        "price",
        "book",
        "win_prob",
        "ev",
        "ev_per_unit",
        "is_smart_risk",
        "risk_tier",
        "conviction_sources",
        "conviction_sources_total",
    ):
        if leg.get(k) is not None:
            timing_input[k] = leg.get(k)

    # When combo pricing switches a leg onto a worse-priced shared book,
    # strip book-specific sharp-price tags that belonged to the other sportsbook.
    if book_changed and leg.get("_price_worsened"):
        raw_tags = timing_input.get("movement_tags")
        if isinstance(raw_tags, str):
            raw_tags = [t.strip() for t in raw_tags.split(",") if t and t.strip()]
        if isinstance(raw_tags, (list, tuple, set)):
            timing_input["movement_tags"] = [
                t for t in raw_tags
                if str(t).strip().lower() not in ("sharp_price_edge", "lagging_book_edge")
            ]
        timing_input.pop("sharp_edge_pts", None)

    # Ensure signals dictionary retains game-level injury/public split context when available
    if not isinstance(timing_input.get("signals"), dict):
        if isinstance(ctx_obj, dict) and isinstance(ctx_obj.get("signals"), dict):
            timing_input["signals"] = ctx_obj["signals"]

    precomputed_bt = (
        timing_payload.get("bet_timing")
        if isinstance(timing_payload.get("bet_timing"), dict)
        else (rec_obj.get("bet_timing") if rec_matches and isinstance(rec_obj, dict) else None)
    )
    has_rich_inputs = bool(
        timing_input.get("signals")
        or timing_input.get("movement_tags")
        or timing_input.get("sharp_edge_pts") is not None
    )

    pre_reason_low = (
        str(precomputed_bt.get("reason") or "").lower()
        if isinstance(precomputed_bt, dict)
        else ""
    )
    book_mismatch_in_pre = book_changed or any(
        bk in pre_reason_low and bool(leg_book) and bk != leg_book
        for bk in ("draftkings", "fanduel")
    )

    tip_dt = _parse_leg_start_utc(leg.get("start_time"))
    mins_to_tip = ((tip_dt - ref_now).total_seconds() / 60.0) if tip_dt is not None else None
    pre_act = str(precomputed_bt.get("action") or "").upper() if isinstance(precomputed_bt, dict) else ""

    if (
        isinstance(precomputed_bt, dict)
        and pre_act in VALID_TIMING_ACTIONS
        and precomputed_bt.get("label")
        and precomputed_bt.get("reason")
        and not book_mismatch_in_pre
        and not has_rich_inputs
        and (mins_to_tip is None or (mins_to_tip > 0 and not (mins_to_tip <= 60.0 and pre_act != "BET_NOW")))
    ):
        t_res = dict(precomputed_bt)
        if mins_to_tip is not None:
            t_res["minutes_to_tip"] = round(mins_to_tip, 1)
    else:
        t_res = compute_bet_timing(
            timing_input,
            start_time=leg.get("start_time"),
            now_utc=ref_now,
            context=ctx_obj,
            home_team=leg.get("home_team"),
            away_team=leg.get("away_team"),
        )

    if t_res is not None:
        leg["bet_timing"] = t_res


def _price_multi_leg_combo(
    legs,
    min_leg_ev,
    *,
    dtp_by_eid: Optional[Dict[str, Dict[str, Any]]] = None,
    now_utc: Optional[datetime] = None,
):
    """Select the highest payout whose individual legs qualify at the quoted prices."""
    from src.utils.ncaam_quotes import PLAYABLE_BOOKS
    shared = [book for book in PLAYABLE_BOOKS
              if all(book in leg.get("_dk_fd_prices", {}) for leg in legs)]
    best = None
    ref_now = now_utc or datetime.now(timezone.utc)
    for book in shared:
        priced = []
        decimal = 1.0
        for leg in legs:
            price = int(leg["_dk_fd_prices"][book])
            odds = dec_from_american(price)
            probability = float(leg["win_prob"])
            ev = probability * odds - 1
            floor = max(min_leg_ev, leg.get("_min_leg_ev", 0))
            if ev < floor:
                break
            if leg.get("is_value_underdog") and (
                not 110 <= price <= 220 or probability - 1 / odds < 0.03 or ev < 0.035
            ):
                break
            orig_book = str(leg.get("book") or "").strip().lower()
            orig_price = leg.get("price")
            book_changed = bool(orig_book and book.lower() != orig_book)
            try:
                price_worsened = bool(
                    orig_price is not None and odds < dec_from_american(int(orig_price))
                )
            except Exception:
                price_worsened = False
            work_leg = dict(leg)
            work_leg.update(price=price, ev=ev, ev_per_unit=ev)
            work_leg.update(book=book, quote_at=leg.get("_book_times", {}).get(book))
            if str(work_leg.get("outcome") or "PENDING").upper() in ("PENDING", "") and (
                book_changed or price != orig_price or not work_leg.get("bet_timing")
            ):
                work_leg["_book_changed"] = book_changed
                work_leg["_price_worsened"] = price_worsened
                _attach_leg_timing(
                    work_leg,
                    (dtp_by_eid or {}).get(str(work_leg.get("event_id") or "")),
                    ref_now,
                )
            item = _strip_internal_leg_keys(work_leg)
            priced.append(item)
            decimal *= odds
        if len(priced) != len(legs) or (best and decimal <= best[1]):
            continue
        best = priced, decimal, book, True
    return best


def build_three_leg_high_payout_parlays(
    norm_legs: Sequence[dict],
    *,
    min_ev: float = 0.04,
    odds_lo: int = 300,
    odds_hi: int = 1000,
    limit: int = 3,
    max_source_legs: int = 18,
    now_utc: Optional[datetime] = None,
    dtp_by_eid: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[dict]:
    """Build independent 3-leg high-payout parlays (+300 to +1000) from the strongest +EV legs."""
    if not norm_legs or len(norm_legs) < 3:
        return []

    from src.utils.bet_timing import combine_parlay_bet_timing

    ref_now = now_utc or datetime.now(timezone.utc)

    ranked_legs = sorted(
        [
            lg for lg in norm_legs
            if lg.get("event_id")
            and float(lg.get("win_prob") or 0.0) > 0.35
            and float(lg.get("ev_per_unit") or lg.get("ev") or 0.0) >= 0.015
            and abs(int(lg.get("price") or 0)) >= 100
        ],
        key=lambda x: (float(x.get("ev_per_unit") or x.get("ev") or 0.0), float(x.get("win_prob") or 0.0)),
        reverse=True,
    )[: int(max_source_legs)]

    if len(ranked_legs) < 3:
        return []

    from src.utils.ev import compute_recommended_bet_size

    candidates: List[dict] = []
    n = len(ranked_legs)
    for i in range(n):
        for j in range(i + 1, n):
            if ranked_legs[i]["event_id"] == ranked_legs[j]["event_id"]:
                continue
            for k in range(j + 1, n):
                if ranked_legs[k]["event_id"] in (ranked_legs[i]["event_id"], ranked_legs[j]["event_id"]):
                    continue
                trio = (ranked_legs[i], ranked_legs[j], ranked_legs[k])
                p = float(trio[0]["win_prob"]) * float(trio[1]["win_prob"]) * float(trio[2]["win_prob"])
                priced = _price_multi_leg_combo(
                    trio,
                    0.015,
                    dtp_by_eid=dtp_by_eid,
                    now_utc=ref_now,
                )
                if priced is None:
                    continue
                clean_legs, dec, parlay_book, same_book = priced
                amer = american_from_dec(dec)
                ev = p * (dec - 1.0) - (1.0 - p)
                if ev < float(min_ev) or not (int(odds_lo) <= amer <= int(odds_hi)):
                    continue
                try:
                    sizing = compute_recommended_bet_size(
                        p, amer, ev=ev, confidence_tier="LOW", min_units=0.25, max_units=0.5,
                    )
                except Exception:
                    sizing = {"units": 0.25, "bankroll_pct": 0.25, "kelly_fraction": 0.0025, "sizing_tier": "Quarter-Unit High-Payout Parlay"}
                candidates.append({
                    "legs": clean_legs,
                    "leg_count": 3,
                    "p_win": round(p, 4),
                    "decimal_odds": round(dec, 4),
                    "american_odds": amer,
                    "ev": round(ev, 4),
                    "outcome": combine_leg_outcomes([lg.get("outcome") for lg in clean_legs]),
                    "same_book": same_book,
                    "parlay_book": parlay_book,
                    "has_smart_risk_leg": any(bool(lg.get("is_smart_risk")) for lg in clean_legs),
                    "has_value_underdog": any(bool(lg.get("is_value_underdog")) for lg in clean_legs),
                    "suggested_units": min(float(sizing["units"]), 0.5),
                    "bankroll_pct": min(float(sizing["bankroll_pct"]), 0.5),
                    "sizing_tier": "Quarter-Unit High-Payout Parlay" if float(sizing["units"]) <= 0.3 else "Half-Unit High-Payout Parlay",
                    "kelly": sizing["kelly_fraction"],
                    "bet_timing": combine_parlay_bet_timing(clean_legs, now_utc=ref_now),
                })

    candidates.sort(
        key=lambda x: (
            round(float(x["ev"]) + (0.015 if x.get("same_book") else 0.0), 3),
            round(float(x["p_win"]), 3),
            1 if x.get("same_book") else 0,
            _combo_pair_key(x),
        ),
        reverse=True,
    )
    accepted: List[dict] = []
    used_eids: set[str] = set()
    for c in candidates:
        eids = {str(lg["event_id"]) for lg in c["legs"]}
        if eids & used_eids:
            continue
        accepted.append(c)
        used_eids.update(eids)
        if len(accepted) >= int(limit):
            break
    return accepted


def compute_ncaam_parlays_today(
    min_ev_per_unit: float = 0.02,
    parlay_odds_lo: int = -120,
    parlay_odds_hi: int = 800,
    max_legs: int = 2,
    limit_legs: int = 80,
    strategy: str = "all",  # 'all' | 'home_fav'
    days_ago: int = 0,
    date: Optional[str] = None,
    persist: bool = False,
) -> Dict[str, Any]:
    """Compute (and optionally lock/persist) 2-leg and 3-leg NCAAM parlays without FastAPI."""
    if int(max_legs) not in (2, 3):
        raise ValueError("Only 2-leg and 3-leg parlays are supported")

    target_date = None
    if date is not None and str(date).strip():
        target_date = str(date).strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", target_date):
            raise ValueError("date must be YYYY-MM-DD")

    _strategy = str(strategy or "all").lower().strip()
    if _strategy == "home_fav":
        if parlay_odds_lo in (-120, -200):
            parlay_odds_lo = -165
        if parlay_odds_hi in (800, 120):
            parlay_odds_hi = 140

    from src.database import _exec, get_db_connection

    date_predicate = (
        "(e.start_time AT TIME ZONE 'America/New_York')::date = %(target_date)s::date"
        if target_date
        else "(e.start_time AT TIME ZONE 'America/New_York')::date = (NOW() AT TIME ZONE 'America/New_York' - (%(days)s || ' days')::interval)::date"
    )
    q = f"""
      WITH latest_preds AS (
        SELECT DISTINCT ON (m.event_id)
          m.event_id,
          m.model_version,
          m.market_type,
          m.pick,
          m.outcome,
          m.bet_line,
          COALESCE(m.bet_price, m.price) AS price,
          m.win_prob,
          m.ev_per_unit,
          m.selection,
          e.away_team,
          e.home_team,
          e.start_time,
          (e.start_time AT TIME ZONE 'America/New_York')::date::text AS day_et
        FROM model_predictions m
        JOIN events e ON m.event_id = e.id
        WHERE e.league = 'NCAAM'
          AND UPPER(COALESCE(m.market_type,'')) IN ('MONEYLINE','ML')
          AND {date_predicate}
          AND m.analyzed_at <= LEAST(NOW(), e.start_time)
        ORDER BY m.event_id, m.analyzed_at DESC, m.id DESC
      )
      SELECT * FROM latest_preds
      WHERE ev_per_unit >= %(min_ev)s AND price IS NOT NULL
      ORDER BY win_prob DESC
      LIMIT %(lim)s
    """

    query_params: Dict[str, Any] = {
        "min_ev": float(min_ev_per_unit),
        "lim": int(limit_legs),
        "days": int(days_ago),
    }
    if target_date:
        query_params["target_date"] = target_date

    with get_db_connection() as conn:
        legs = [dict(r) for r in _exec(conn, q, query_params).fetchall()]
        resolved_date_et = target_date or _exec(
            conn,
            "SELECT (NOW() AT TIME ZONE 'America/New_York' - (%s || ' days')::interval)::date::text",
            (int(days_ago),),
        ).fetchone()[0]

    now_utc = datetime.now(timezone.utc)
    today_et = now_utc.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    is_today_et = (int(days_ago or 0) == 0) and (str(resolved_date_et) == str(today_et))

    dtp_rows: List[dict] = []
    dtp_by_eid: Dict[str, Dict[str, Any]] = {}
    try:
        if resolved_date_et:
            with get_db_connection() as conn:
                fetched_dtp = _exec(
                    conn,
                    """
                    SELECT d.event_id, d.model_version, d.is_actionable, d.rec_json, d.context_json,
                           e.away_team, e.home_team, e.start_time
                    FROM daily_top_picks d
                    JOIN events e ON e.id = d.event_id
                    WHERE d.league = 'NCAAM'
                      AND d.date_et = %s
                    """,
                    (resolved_date_et,),
                ).fetchall()
            for sr in (fetched_dtp or []):
                srd = dict(sr)
                eid_dtp = srd.get("event_id")
                if not eid_dtp:
                    continue
                rj = _safe_json_dict(srd.get("rec_json"))
                cj = _safe_json_dict(srd.get("context_json"))
                dtp_rows.append(srd)
                dtp_by_eid[str(eid_dtp)] = {
                    "is_actionable": bool(srd.get("is_actionable")),
                    "rec": rj,
                    "context": cj,
                    "row": srd,
                }
    except Exception as dtp_e:
        print(f"[parlays] daily_top_picks preload skipped: {dtp_e}")

    norm_legs: List[dict] = []
    for r in legs:
        eid = r.get("event_id")
        if _dtp_should_skip_parlay_leg(dtp_by_eid.get(str(eid or ""))):
            continue
        try:
            price = int(r.get("price"))
        except Exception:
            continue
        if abs(price) < 100:
            continue
        wp = r.get("win_prob")
        try:
            wp = float(wp) if wp is not None else None
        except Exception:
            wp = None
        if wp is None or not (0.52 <= wp < 1.0):
            continue

        home_team = r.get("home_team") or ""
        pick = r.get("pick") or r.get("selection") or ""
        is_home_pick = pick.strip().lower() == home_team.strip().lower()

        norm_legs.append({
            "event_id": eid,
            "matchup": f"{r.get('away_team')} @ {r.get('home_team')}",
            "away_team": r.get("away_team"),
            "home_team": home_team,
            "team_pick": r.get("selection") or r.get("pick"),
            "market_type": "MONEYLINE",
            "side": "HOME" if is_home_pick else "AWAY",
            "price": price,
            "win_prob": wp,
            "ev_per_unit": float(r.get("ev_per_unit") or 0),
            "outcome": r.get("outcome"),
            "_min_leg_ev": float(min_ev_per_unit),
            "model_version": r.get("model_version"),
            "start_time": str(r.get("start_time") or ""),
            "is_home_pick": is_home_pick,
            "is_smart_risk": False,
            "risk_tier": "CORE",
            "is_lean_fallback": False,
        })

    # Enrich legs with board spread context and qualifying -4.5 to -9.5 Home Favorites
    try:
        from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2

        hf_query = f"""
          SELECT
            e.id AS event_id,
            e.away_team,
            e.home_team,
            e.start_time,
            s_home.line_value AS home_spread,
            ml_home.price AS ml_home_price,
            ml_home.book AS ml_home_book,
            p_latest.mu_final,
            p_latest.sigma,
            p_latest.pick AS pred_pick,
            p_latest.model_version, dtp_latest.model_version AS board_version,
            dtp_latest.context_json AS dtp_context_json,
            dtp_latest.rec_json AS dtp_rec_json
          FROM events e
          JOIN LATERAL (
            SELECT line_value
            FROM odds_snapshots
            WHERE event_id = e.id AND market_type = 'SPREAD' AND side = 'HOME'
              AND COALESCE(book, '') NOT IN ('action_open', 'open')
            ORDER BY (CASE WHEN book = 'consensus' THEN 0 ELSE 1 END), captured_at DESC
            LIMIT 1
          ) s_home ON TRUE
          JOIN LATERAL (
            SELECT price, book FROM (
              SELECT DISTINCT ON (lower(book)) book, price, captured_at FROM odds_snapshots
              WHERE event_id=e.id AND market_type='MONEYLINE' AND side='HOME'
                AND lower(book) IN ('draftkings','fanduel')
                AND captured_at BETWEEN LEAST(now(),e.start_time)-interval '90 minutes' AND LEAST(now(),e.start_time)
              ORDER BY lower(book),captured_at DESC,id DESC
            ) latest WHERE abs(price)>=100 ORDER BY price DESC,captured_at DESC
            LIMIT 1
          ) ml_home ON TRUE
          LEFT JOIN LATERAL (
            SELECT mu_final, sigma, pick, model_version
            FROM model_predictions
            WHERE event_id = e.id AND market_type = 'SPREAD'
            ORDER BY analyzed_at DESC
            LIMIT 1
          ) p_latest ON TRUE
          LEFT JOIN LATERAL (
            SELECT context_json, rec_json, model_version
            FROM daily_top_picks
            WHERE event_id = e.id AND league = 'NCAAM'
            ORDER BY date_et DESC
            LIMIT 1
          ) dtp_latest ON TRUE
          WHERE e.league = 'NCAAM'
            AND COALESCE(e.neutral_site, FALSE) = FALSE
            AND {date_predicate}
            AND s_home.line_value BETWEEN -9.5 AND -4.5
            AND ml_home.price BETWEEN -380 AND -155
          ORDER BY e.start_time ASC
          LIMIT 40
        """
        hf_params: Dict[str, Any] = {"days": int(days_ago)}
        if target_date:
            hf_params["target_date"] = target_date
        with get_db_connection() as conn:
            hf_rows = [dict(r) for r in _exec(conn, hf_query, hf_params).fetchall()]

        if hf_rows:
            cal_model = NCAAMMarketFirstModelV2()
            existing_by_eid = {leg.get("event_id"): leg for leg in norm_legs if leg.get("event_id")}
            for hr in hf_rows:
                try:
                    eid = hr.get("event_id")
                    home_team = hr.get("home_team") or ""
                    away_team = hr.get("away_team") or ""
                    home_sp = float(hr.get("home_spread"))
                    ml_price = int(hr.get("ml_home_price"))
                    if abs(ml_price) < 100:
                        continue
                except Exception:
                    continue
                mu_raw = hr.get("mu_final")
                sigma_raw = hr.get("sigma")
                pred_pick = str(hr.get("pred_pick") or "").strip().lower()
                if mu_raw is not None:
                    mu_f = float(mu_raw)
                    fair_sp_home = (
                        mu_f
                        if (not pred_pick or pred_pick == home_team.strip().lower() or pred_pick.startswith(home_team.strip().lower()))
                        else -mu_f
                    )
                else:
                    ctx_raw = hr.get("dtp_context_json")
                    if isinstance(ctx_raw, str):
                        try:
                            ctx_raw = json.loads(ctx_raw)
                        except Exception:
                            ctx_raw = None
                    ctx_dict = ctx_raw if isinstance(ctx_raw, dict) else {}
                    dtp_fair = (
                        ctx_dict.get("fair_spread_home")
                        if ctx_dict.get("fair_spread_home") is not None
                        else ctx_dict.get("mu_spread_power")
                    )
                    if dtp_fair is not None:
                        fair_sp_home = float(dtp_fair)
                        if sigma_raw is None and ctx_dict.get("sigma_spread") is not None:
                            sigma_raw = ctx_dict.get("sigma_spread")
                    else:
                        continue
                wp_cal = ml_win_prob_from_spread(
                    float(fair_sp_home),
                    float(sigma_raw or 10.8),
                    side="HOME",
                    start_time=hr.get("start_time"),
                    calibrate_fn=cal_model._calibrate_win_prob,
                )
                ev_leg = wp_cal * (dec_from_american(ml_price) - 1.0) - (1.0 - wp_cal)
                is_sweet = (
                    (-9.5 <= home_sp <= -4.5)
                    and (fair_sp_home <= home_sp - 1.0)
                    and (wp_cal >= 0.68)
                    and (ev_leg >= 0.015)
                )

                if _dtp_should_skip_parlay_leg(dtp_by_eid.get(str(eid or ""))):
                    continue

                if eid in existing_by_eid and existing_by_eid[eid].get("is_home_pick"):
                    existing_by_eid[eid]["home_spread"] = round(home_sp, 1)
                    existing_by_eid[eid]["fair_spread_home"] = round(fair_sp_home, 1)
                    existing_by_eid[eid]["is_sweet_spot_7pt"] = bool(is_sweet)
                    continue

                if not is_sweet or eid in existing_by_eid:
                    continue
                if _strategy == "home_fav" and ev_leg < 0.005:
                    continue
                if _strategy != "home_fav" and ev_leg < float(min_ev_per_unit):
                    continue

                norm_legs.append({
                    "event_id": eid,
                    "matchup": f"{away_team} @ {home_team}",
                    "away_team": away_team,
                    "home_team": home_team,
                    "team_pick": home_team,
                    "market_type": "MONEYLINE",
                    "side": "HOME",
                    "price": ml_price,
                    "book": hr.get("ml_home_book") or "Consensus",
                    "win_prob": round(wp_cal, 4),
                    "ev_per_unit": round(ev_leg, 4),
                    "outcome": "PENDING",
                    "model_version": hr.get("model_version") if mu_raw is not None else hr.get("board_version"),
                    "start_time": str(hr.get("start_time") or ""),
                    "is_home_pick": True,
                    "home_spread": round(home_sp, 1),
                    "fair_spread_home": round(fair_sp_home, 1),
                    "is_sweet_spot_7pt": True,
                    "is_lean_fallback": False,
                })
    except Exception:
        pass

    if _strategy == "home_fav":
        norm_legs = [
            leg for leg in norm_legs
            if leg.get("is_home_pick") and -380 <= int(leg.get("price") or 0) <= -150
        ]

    combos: List[dict] = []
    if _strategy != "home_fav":
        gate_totals = str(os.getenv("NCAAM_GATE_LIVE_TOTALS", "0")).strip().lower() not in ("0", "false", "no")
        gate_home_fav = str(os.getenv("NCAAM_GATE_HOME_FAV", "0")).strip().lower() not in ("0", "false", "no")
        try:
            seen_sp_eids = {leg.get("event_id") for leg in norm_legs if leg.get("event_id")}
            for srd in dtp_rows:
                try:
                    eid = srd.get("event_id")
                    if not eid or eid in seen_sp_eids:
                        continue

                    entry_dtp = dtp_by_eid.get(str(eid)) or {}
                    if _dtp_should_skip_parlay_leg(entry_dtp):
                        continue
                    is_act = bool(entry_dtp.get("is_actionable"))
                    rj = entry_dtp.get("rec")
                    cj = entry_dtp.get("context")

                    cand_obj = None
                    leg_smart_risk = False
                    if is_act and isinstance(rj, dict):
                        bt = str(rj.get("bet_type") or "").upper()
                        if bt in ("SPREAD", "SPREAD_1H", "TOTAL", "TOTAL_1H"):
                            ev_val = float(rj.get("ev") or 0.0)
                            wp_val = float(rj.get("win_prob") or 0.0)
                            if ev_val >= 0.035 and wp_val >= 0.525 and not leg_has_contra_risk(rj.get("movement_tags")):
                                cand_obj = rj
                                leg_smart_risk = bool(rj.get("is_smart_risk", False))
                    elif (not is_act) and isinstance(cj, dict):
                        lean = cj.get("closest_lean")
                        if isinstance(lean, dict):
                            bt = str(lean.get("bet_type") or "").upper()
                            if bt in ("SPREAD", "TOTAL"):
                                if gate_totals and bt in ("TOTAL", "TOTAL_1H"):
                                    continue
                                if gate_home_fav and bt in ("SPREAD", "SPREAD_1H"):
                                    lean_sel = str(lean.get("selection") or lean.get("pick") or "").strip().lower()
                                    lean_home = str(srd.get("home_team") or "").strip().lower()
                                    lean_side = str(lean.get("side") or "").strip().upper()
                                    is_lean_home = (
                                        lean_side == "HOME"
                                        or (not lean_side and bool(lean_home) and lean_home in lean_sel)
                                    )
                                    lean_line = lean.get("market_line")
                                    try:
                                        if is_lean_home and lean_line is not None and float(lean_line) < 0.0:
                                            continue
                                    except Exception:
                                        pass
                                ev_val = float(lean.get("ev") or 0.0)
                                wp_val = float(lean.get("win_prob") or 0.0)
                                if ev_val >= 0.025 and wp_val >= 0.53 and not leg_has_contra_risk(lean.get("movement_tags")):
                                    cand_obj = lean
                                    leg_smart_risk = True

                    if not cand_obj:
                        continue

                    bt = str(cand_obj.get("bet_type") or "").upper()
                    ev_sp = float(cand_obj.get("ev") or 0.0)
                    wp_sp = float(cand_obj.get("win_prob") or 0.0)
                    pr_sp = int(cand_obj.get("price") or -110)
                    if abs(pr_sp) < 100 or not (0.0 < wp_sp < 1.0):
                        continue
                    sel_str = str(cand_obj.get("selection") or cand_obj.get("pick") or "").strip()
                    if not sel_str:
                        continue
                    home_nm = str(srd.get("home_team") or "").strip()
                    if bt in ("TOTAL", "TOTAL_1H"):
                        side_hint = str(cand_obj.get("side") or sel_str).upper()
                        sp_side = "OVER" if "OVER" in side_hint else "UNDER"
                    else:
                        side_hint = str(cand_obj.get("side") or "").strip().upper()
                        if side_hint in ("HOME", "AWAY"):
                            sp_side = side_hint
                        else:
                            sp_side = "HOME" if (home_nm and home_nm.lower() in sel_str.lower()) else "AWAY"

                    mkt_line_val = cand_obj.get("market_line")
                    if mkt_line_val is None:
                        m_ln_match = re.search(r"([+-]?\d+(?:\.\d+)?)\s*$", sel_str)
                        if m_ln_match:
                            try:
                                mkt_line_val = float(m_ln_match.group(1))
                            except Exception:
                                mkt_line_val = None
                    else:
                        try:
                            mkt_line_val = float(mkt_line_val)
                        except Exception:
                            mkt_line_val = None

                    risk_tier_val = str(
                        cand_obj.get("risk_tier") or ("SMART_RISK" if leg_smart_risk else "CORE")
                    )
                    timing_payload = {
                        k: cand_obj.get(k)
                        for k in (
                            "movement_tags",
                            "signals",
                            "sharp_edge_pts",
                            "conviction_sources",
                            "conviction_sources_total",
                            "bet_timing",
                        )
                        if cand_obj.get(k) is not None
                    }
                    norm_legs.append({
                        "event_id": eid,
                        "matchup": f"{srd.get('away_team')} @ {srd.get('home_team')}",
                        "away_team": srd.get("away_team"),
                        "home_team": srd.get("home_team"),
                        "start_time": str(srd.get("start_time") or ""),
                        "team_pick": sel_str,
                        "pick": sel_str,
                        "selection": sel_str,
                        "market_type": bt,
                        "side": sp_side,
                        "market_line": mkt_line_val,
                        "price": pr_sp,
                        "book": cand_obj.get("book") or "Consensus",
                        "model_version": cand_obj.get("model_version") or srd.get("model_version"),
                        "win_prob": wp_sp,
                        "ev": ev_sp,
                        "ev_per_unit": ev_sp,
                        "outcome": "PENDING",
                        "is_home_pick": (sp_side == "HOME"),
                        "is_sweet_spot_7pt": False,
                        "is_smart_risk": leg_smart_risk,
                        "risk_tier": risk_tier_val,
                        "is_lean_fallback": (not is_act),
                        "_timing_payload": timing_payload,
                        "_timing_context": cj,
                    })
                    seen_sp_eids.add(eid)
                except Exception:
                    continue
        except Exception as sp_e:
            print(f"[parlays] spread/total leg enrichment skipped: {sp_e}")

        # Value Underdog Moneyline legs (+110..+220 with >=2 model consensus & >=+3.5% EV)
        try:
            from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2

            ud_query = f"""
              SELECT
                e.id AS event_id,
                e.away_team,
                e.home_team,
                e.start_time,
                ml_dog.side AS dog_side,
                ml_dog.price AS dog_price,
                ml_dog.book AS dog_book,
                dtp.model_version, dtp.context_json AS dtp_context_json
              FROM events e
              JOIN daily_top_picks dtp
                ON dtp.event_id = e.id AND dtp.league = 'NCAAM' AND dtp.date_et = %(sp_date)s
              JOIN LATERAL (
                SELECT side, price, book FROM (
                  SELECT DISTINCT ON (lower(book), side) side, price, book, captured_at
                  FROM odds_snapshots
                  WHERE event_id=e.id AND market_type='MONEYLINE'
                    AND lower(book) IN ('draftkings','fanduel')
                    AND captured_at BETWEEN LEAST(NOW(), e.start_time)-interval '90 minutes' AND LEAST(NOW(), e.start_time)
                  ORDER BY lower(book), side, captured_at DESC, id DESC
                ) latest WHERE price BETWEEN 110 AND 220
                ORDER BY price DESC, captured_at DESC
                LIMIT 1
              ) ml_dog ON TRUE
              WHERE e.league = 'NCAAM'
                AND {date_predicate}
              LIMIT 40
            """
            ud_params: Dict[str, Any] = {"days": int(days_ago), "sp_date": resolved_date_et or target_date}
            if target_date:
                ud_params["target_date"] = target_date
            with get_db_connection() as conn:
                ud_rows = [dict(r) for r in _exec(conn, ud_query, ud_params).fetchall()]
            if ud_rows:
                cal_model_ud = NCAAMMarketFirstModelV2()
                seen_ud_eids = {leg.get("event_id") for leg in norm_legs if leg.get("event_id")}
                for ur in ud_rows:
                    try:
                        eid = ur.get("event_id")
                        if not eid or eid in seen_ud_eids:
                            continue
                        if _dtp_should_skip_parlay_leg(dtp_by_eid.get(str(eid))):
                            continue
                        cj_u = ur.get("dtp_context_json")
                        if isinstance(cj_u, str):
                            cj_u = json.loads(cj_u)
                        if not isinstance(cj_u, dict):
                            continue
                        fair_sp = cj_u.get("fair_spread_home") if cj_u.get("fair_spread_home") is not None else cj_u.get("mu_spread_power")
                        if fair_sp is None:
                            continue
                        dog_leg = evaluate_value_underdog_ml_leg(
                            event_id=eid,
                            home_team=str(ur.get("home_team") or ""),
                            away_team=str(ur.get("away_team") or ""),
                            start_time=ur.get("start_time"),
                            side=str(ur.get("dog_side") or ""),
                            ml_price=int(ur.get("dog_price")),
                            ml_book=str(ur.get("dog_book") or "Consensus"),
                            fair_spread_home=float(fair_sp),
                            sigma_spread=float(cj_u.get("sigma_spread") or 10.8),
                            conviction_sources=int(cj_u.get("conviction_sources") or 0),
                            calibrate_fn=cal_model_ud._calibrate_win_prob,
                        )
                        if dog_leg:
                            dog_leg["model_version"] = ur.get("model_version")
                            dog_leg["is_lean_fallback"] = False
                            norm_legs.append(dog_leg)
                            seen_ud_eids.add(eid)
                    except Exception:
                        continue
        except Exception as ud_e:
            print(f"[parlays] value underdog enrichment skipped: {ud_e}")

    # Exclude already-started games when building today's parlays (preserve historical viewing/grading)
    if is_today_et:
        pre_tip_legs: List[dict] = []
        for lg in norm_legs:
            tip_dt = _parse_leg_start_utc(lg.get("start_time"))
            if tip_dt is not None and tip_dt <= now_utc:
                continue
            pre_tip_legs.append(lg)
        norm_legs = pre_tip_legs

    min_leg_ev_post = 0.005 if _strategy == "home_fav" else 0.0
    # Attach latest DraftKings & FanDuel prices (90-min freshness guard for today's slate)
    try:
        leg_eids = list({str(leg.get("event_id")) for leg in norm_legs if leg.get("event_id")})
        if leg_eids:
            freshness_sql = (
                "AND o.captured_at BETWEEN NOW() - interval '90 minutes' AND NOW()"
                if is_today_et
                else "AND o.captured_at < e.start_time"
            )
            with get_db_connection() as conn:
                dk_fd_rows = _exec(
                    conn,
                    f"""
                    SELECT DISTINCT ON (o.event_id, o.market_type, o.side,
                      CASE WHEN LOWER(o.book) LIKE '%%draftkings%%' THEN 'DraftKings' ELSE 'FanDuel' END)
                      o.event_id,
                      o.market_type,
                      o.side,
                      CASE WHEN LOWER(o.book) LIKE '%%draftkings%%' THEN 'DraftKings' ELSE 'FanDuel' END AS canon_book,
                      o.line_value, o.captured_at,
                      o.price
                    FROM odds_snapshots o
                    JOIN events e ON e.id = o.event_id
                    WHERE o.event_id = ANY(%s)
                      {freshness_sql}
                      AND LOWER(o.book) IN ('draftkings','fanduel')
                    ORDER BY o.event_id, o.market_type, o.side,
                      CASE WHEN LOWER(o.book) LIKE '%%draftkings%%' THEN 'DraftKings' ELSE 'FanDuel' END,
                      o.captured_at DESC, o.id DESC
                    """,
                    (leg_eids,),
                ).fetchall()
            dk_fd_map: Dict[Tuple[str, str, str], Dict[str, Dict[str, Any]]] = {}
            for r in (dk_fd_rows or []):
                rd = dict(r)
                if rd.get("price") is None or abs(rd["price"]) < 100:
                    continue
                k = (str(rd["event_id"]), str(rd["market_type"]).upper(), str(rd["side"]).upper())
                dk_fd_map.setdefault(k, {})[rd["canon_book"]] = {
                    "price": int(rd["price"]),
                    "captured_at": str(rd.get("captured_at") or ""),
                    "line_value": (float(rd["line_value"]) if rd.get("line_value") is not None else None),
                }
            for leg in norm_legs:
                mkt_k = str(leg.get("market_type") or "MONEYLINE").upper()
                if mkt_k == "ML":
                    mkt_k = "MONEYLINE"
                side_k = str(leg.get("side") or ("HOME" if leg.get("is_home_pick") else "AWAY")).upper()
                raw_bk_map = dk_fd_map.get((str(leg.get("event_id")), mkt_k, side_k), {})
                leg_line = leg.get("market_line")
                prices_by_book: Dict[str, int] = {}
                for bk_name, bk_info in raw_bk_map.items():
                    if not isinstance(bk_info, dict):
                        continue
                    bk_lv = bk_info.get("line_value")
                    if (
                        mkt_k in ("MONEYLINE", "ML")
                        or (leg_line is not None and bk_lv is not None and abs(float(bk_lv) - float(leg_line)) < 0.01)
                    ):
                        prices_by_book[bk_name] = int(bk_info["price"])
                leg["_book_times"] = {bk: raw_bk_map[bk]["captured_at"] for bk in prices_by_book}
                leg["_dk_fd_prices"] = prices_by_book
                if prices_by_book:
                    best_bk, best_pr = max(prices_by_book.items(), key=lambda kv: dec_from_american(kv[1]))
                    if abs(int(best_pr)) >= 100:
                        leg["price"] = int(best_pr)
                        leg["book"] = best_bk
                        leg["ev_per_unit"] = round(
                            float(leg["win_prob"]) * (dec_from_american(best_pr) - 1.0) - (1.0 - float(leg["win_prob"])),
                            4,
                        )
            norm_legs = [
                lg for lg in norm_legs
                if float(lg.get("ev_per_unit") if lg.get("ev_per_unit") is not None else 0.0) >= min_leg_ev_post
            ]
    except Exception as dkfd_e:
        print(f"[parlays] DK/FD price enrichment skipped: {dkfd_e}")

    def _combine_two_leg_outcome(oa_raw: Any, ob_raw: Any) -> str:
        return combine_leg_outcomes((oa_raw, ob_raw))

    def _grade_parlay_legs_from_results(target_legs: list) -> None:
        if not target_legs:
            return
        pending_eids = list({
            str(lg.get("event_id"))
            for lg in target_legs
            if lg.get("event_id") and str(lg.get("outcome") or "PENDING").upper() in ("PENDING", "")
        })
        if not pending_eids:
            return
        try:
            with get_db_connection() as conn:
                gr_rows = _exec(
                    conn,
                    """
                    SELECT e.id AS event_id, e.home_team, e.away_team,
                           g.home_score, g.away_score, g.home_score_1h, g.away_score_1h, g.final
                    FROM events e
                    JOIN game_results g ON g.event_id = e.id
                    WHERE e.id = ANY(%s)
                      AND (
                        (COALESCE(g.final, FALSE) = TRUE AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL)
                        OR (g.home_score_1h IS NOT NULL AND g.away_score_1h IS NOT NULL)
                      )
                    """,
                    (pending_eids,),
                ).fetchall()
            gr_map = {str(r["event_id"]): dict(r) for r in (gr_rows or [])}
            for lg in target_legs:
                if str(lg.get("outcome") or "PENDING").upper() not in ("PENDING", ""):
                    continue
                gr = gr_map.get(str(lg.get("event_id")))
                if not gr:
                    continue
                mkt_u = str(lg.get("market_type") or "MONEYLINE").upper()
                if "1H" in mkt_u:
                    if gr.get("home_score_1h") is None or gr.get("away_score_1h") is None:
                        continue
                elif not bool(gr.get("final")) or gr.get("home_score") is None or gr.get("away_score") is None:
                    continue
                graded = grade_parlay_leg_from_scores(lg, gr)
                if graded:
                    lg["outcome"] = graded
        except Exception as gr_e:
            print(f"[parlays] leg grading from game_results skipped: {gr_e}")

    _grade_parlay_legs_from_results(norm_legs)

    for leg in norm_legs:
        if str(leg.get("outcome") or "PENDING").upper() in ("PENDING", ""):
            _attach_leg_timing(leg, dtp_by_eid.get(str(leg.get("event_id") or "")), now_utc)

    from src.utils.bet_timing import combine_parlay_bet_timing

    for i in range(len(norm_legs)):
        for j in range(i + 1, len(norm_legs)):
            a = norm_legs[i]
            b = norm_legs[j]
            if not a.get("event_id") or a.get("event_id") == b.get("event_id"):
                continue

            parlay_outcome = _combine_two_leg_outcome(a.get("outcome"), b.get("outcome"))
            p = float(a["win_prob"]) * float(b["win_prob"])

            priced = _price_multi_leg_combo(
                (a, b),
                min_leg_ev_post,
                dtp_by_eid=dtp_by_eid,
                now_utc=now_utc,
            )
            if priced is None:
                continue
            (leg_a, leg_b), dec, parlay_book, same_book = priced

            amer = american_from_dec(dec)
            ev = p * (dec - 1.0) - (1.0 - p)
            try:
                from src.utils.ev import compute_recommended_bet_size

                parlay_sizing = compute_recommended_bet_size(
                    p,
                    amer,
                    ev=ev,
                    confidence_tier="LOW" if ev < 0.08 else "MEDIUM",
                    min_units=0.25,
                    max_units=0.75,
                )
            except Exception:
                parlay_sizing = {"units": 0.5, "bankroll_pct": 0.5, "kelly_fraction": 0.005, "sizing_tier": "Half-Unit Play"}
            combo_legs = [leg_a, leg_b]
            combo_timing = (
                combine_parlay_bet_timing(combo_legs, now_utc=now_utc)
                if str(parlay_outcome).upper() in ("PENDING", "")
                else None
            )
            combos.append({
                "legs": combo_legs,
                "p_win": p,
                "decimal_odds": dec,
                "american_odds": amer,
                "ev": ev,
                "outcome": parlay_outcome,
                "same_book": same_book,
                "parlay_book": parlay_book,
                "sweet_spot_legs": sum(1 for leg_item in combo_legs if leg_item.get("is_sweet_spot_7pt")),
                "suggested_units": parlay_sizing["units"],
                "bankroll_pct": parlay_sizing["bankroll_pct"],
                "sizing_tier": parlay_sizing["sizing_tier"],
                "kelly": parlay_sizing["kelly_fraction"],
                "bet_timing": combo_timing,
            })

    def in_parlay_band(c: dict) -> bool:
        try:
            a = int(c.get("american_odds") or 0)
        except Exception:
            return False
        min_combo_ev = 0.01 if _strategy == "home_fav" else float(min_ev_per_unit)
        if float(c.get("ev") or 0.0) < min_combo_ev:
            return False
        return int(parlay_odds_lo) <= a <= int(parlay_odds_hi)

    combos_in_band = [c for c in combos if in_parlay_band(c)]

    def get_independent_combos(combo_list: Sequence[dict], limit: int, avoid_eids=None):
        used = set(avoid_eids) if avoid_eids else set()
        accepted_list = []
        for c in combo_list:
            e1 = c["legs"][0].get("event_id")
            e2 = c["legs"][1].get("event_id")
            if e1 not in used and e2 not in used:
                accepted_list.append(c)
                used.add(e1)
                used.add(e2)
            if len(accepted_list) >= limit:
                break
        return accepted_list, used

    if _strategy == "home_fav":
        sorted_by_win = sorted(
            combos_in_band,
            key=lambda x: (
                int(x.get("sweet_spot_legs") or 0),
                round(float(x["p_win"]) + (0.015 if x.get("same_book") else 0.0), 3),
                round(float(x["ev"]) + (0.01 if x.get("same_book") else 0.0), 3),
                1 if x.get("same_book") else 0,
                _combo_pair_key(x),
            ),
            reverse=True,
        )
    else:
        sorted_by_win = sorted(
            combos_in_band,
            key=lambda x: (
                round(float(x["p_win"]) + (0.015 if x.get("same_book") else 0.0), 3),
                sum(1 for lg in (x.get("legs") or []) if str(lg.get("market_type") or "MONEYLINE").upper() == "MONEYLINE"),
                int(x.get("sweet_spot_legs") or 0),
                round(float(x["ev"]) + (0.01 if x.get("same_book") else 0.0), 3),
                1 if x.get("same_book") else 0,
                _combo_pair_key(x),
            ),
            reverse=True,
        )
    if _strategy == "home_fav":
        high_conf, used_eids = get_independent_combos(sorted_by_win, 5)
    else:
        high_conf_pool = [
            c for c in sorted_by_win
            if float(c.get("p_win") or 0.0) >= 0.30
            and int(c.get("american_odds") or 999) <= 280
            and not any(lg.get("is_value_underdog") for lg in (c.get("legs") or []))
        ]
        high_conf, used_eids = get_independent_combos(high_conf_pool, 5)

    plus_money = [c for c in combos_in_band if (c.get("american_odds") or 0) >= 100]
    sorted_plus_money = sorted(
        plus_money,
        key=lambda x: (
            round(float(x["ev"]) + (0.015 if x.get("same_book") else 0.0), 3),
            round(float(x["p_win"]), 3),
            1 if x.get("same_book") else 0,
            _combo_pair_key(x),
        ),
        reverse=True,
    )
    payout_band, payout_eids = get_independent_combos(sorted_plus_money, 5, avoid_eids=used_eids)

    if len(payout_band) < 5:
        sorted_chalk = sorted([c for c in combos_in_band if c not in plus_money], key=lambda x: (x["ev"], x["p_win"]), reverse=True)
        combined_avoid = used_eids.union(payout_eids)
        extra_chalk, _ = get_independent_combos(sorted_chalk, 5 - len(payout_band), avoid_eids=combined_avoid)
        payout_band.extend(extra_chalk)

    if not payout_band:
        payout_band, _ = get_independent_combos(sorted_by_win, 5, avoid_eids=used_eids)
        if not payout_band:
            payout_band = [c for c in sorted_by_win if c not in high_conf][:5]

    three_leg_high_payout = (
        build_three_leg_high_payout_parlays(
            norm_legs,
            min_ev=max(0.04, float(min_ev_per_unit)),
            now_utc=now_utc,
            dtp_by_eid=dtp_by_eid,
        )
        if _strategy != "home_fav"
        else []
    )

    official_daily_parlay = None
    official_value_parlay = None
    official_three_leg_parlay = None
    try:
        if _strategy != "home_fav":
            date_et_val = str(resolved_date_et or "")
            if not date_et_val:
                try:
                    with get_db_connection() as conn:
                        date_et_val = _exec(conn, "SELECT (NOW() AT TIME ZONE 'America/New_York')::date::text").fetchone()[0]
                except Exception:
                    date_et_val = datetime.now(timezone.utc).date().isoformat()

            def _hydrate_locked_parlay(locked_row: dict, kind: str = "ML2", parlay_tier: str = "official_2leg") -> Optional[dict]:
                if not locked_row or not locked_row.get("parlay_json"):
                    return None
                pj = locked_row["parlay_json"]
                if isinstance(pj, str):
                    pj = json.loads(pj)
                if not isinstance(pj, dict):
                    return None
                if isinstance(pj.get("legs"), list) and len(pj["legs"]) >= 2:
                    pj["legs"] = [_strip_internal_leg_keys(lg) for lg in pj["legs"]]
                    _grade_parlay_legs_from_results(pj["legs"])
                    pj["outcome"] = combine_leg_outcomes([lg.get("outcome") for lg in pj["legs"]])
                row_kind = str(locked_row.get("kind") or pj.get("kind") or kind).upper()
                pj["id"] = locked_row.get("id")
                pj["kind"] = row_kind
                pj["parlay_tier"] = pj.get("parlay_tier") or parlay_tier
                pj["leg_count"] = len(pj.get("legs") or [])
                pj["is_locked"] = True
                pj["locked_at"] = str(locked_row.get("locked_at") or "")
                pj["lock_reason"] = pj.get("lock_reason") or "pre_tip_cutoff"
                pj["is_official_daily"] = (row_kind == "ML2")
                pj["is_tracked_daily"] = True
                if str(pj.get("outcome") or "PENDING").upper() in ("PENDING", "") and isinstance(pj.get("legs"), list):
                    pj["bet_timing"] = combine_parlay_bet_timing(pj["legs"], now_utc=now_utc)
                else:
                    pj["bet_timing"] = None
                return pj

            existing_locked_by_kind: Dict[str, dict] = {}
            try:
                with get_db_connection() as conn:
                    rows_lk = _exec(
                        conn,
                        """
                        SELECT parlay_json, locked_at, kind, american_odds, p_win, ev, bucket, id
                        FROM recommended_parlays
                        WHERE league = 'NCAAM' AND date_et = %s AND kind IN ('ML2', 'VALUE2', 'ML3')
                          AND locked_at IS NOT NULL AND parlay_json IS NOT NULL
                        ORDER BY locked_at ASC
                        """,
                        (date_et_val,),
                    ).fetchall()
                    for r_lk in (rows_lk or []):
                        rd_lk = dict(r_lk)
                        k_lk = str(rd_lk.get("kind") or "ML2").upper()
                        if k_lk not in existing_locked_by_kind:
                            existing_locked_by_kind[k_lk] = rd_lk
            except Exception:
                existing_locked_by_kind = {}

            def _lock_or_hydrate_daily_parlay(
                kind: str,
                parlay_tier: str,
                default_bucket: Optional[str],
                candidate_pools: Sequence[Sequence[dict]],
                *,
                required_legs: int,
                min_p_win: float,
                min_combo_ev: float = 0.06,
                min_odds: int,
                max_odds: int,
                exclude_pair_keys: Optional[set] = None,
                exclude_event_ids: Optional[set] = None,
                allow_value_underdog: bool = False,
                require_ml_anchor: bool = False,
            ) -> Optional[dict]:
                existing_row = existing_locked_by_kind.get(kind)
                if existing_row and existing_row.get("parlay_json"):
                    try:
                        hydrated = _hydrate_locked_parlay(existing_row, kind=kind, parlay_tier=parlay_tier)
                        if hydrated is not None:
                            return hydrated
                    except Exception:
                        pass

                def _leg_lock_eligible(leg: dict) -> bool:
                    if _dtp_is_non_d1(dtp_by_eid.get(str(leg.get("event_id") or ""))):
                        return False
                    if (
                        not str(leg.get("model_version") or "").strip()
                        or not leg.get("quote_at")
                        or bool(leg.get("is_lean_fallback"))
                    ):
                        return False
                    mkt = str(leg.get("market_type") or "MONEYLINE").upper()
                    if mkt in ("SPREAD_1H", "TOTAL_1H"):
                        return False
                    if mkt == "SPREAD":
                        line_val = leg.get("market_line")
                        if line_val is None:
                            pick_txt = str(leg.get("team_pick") or leg.get("selection") or "").strip()
                            m_ln = re.search(r"([+-]\d+(?:\.\d+)?)\s*$", pick_txt)
                            if m_ln:
                                line_val = m_ln.group(1)
                        if line_val is not None:
                            try:
                                if abs(float(line_val)) > _MAX_PARLAY_SPREAD_LINE:
                                    return False
                            except Exception:
                                pass
                    if bool(leg.get("is_smart_risk")) and not (allow_value_underdog and bool(leg.get("is_value_underdog"))):
                        return False
                    raw_conv = leg.get("conviction_sources")
                    conv = None
                    if raw_conv is not None:
                        try:
                            conv = int(raw_conv)
                        except Exception:
                            conv = None
                    if conv is None:
                        conv = _dtp_leg_conviction(dtp_by_eid.get(str(leg.get("event_id") or "")), mkt)
                    if conv is not None and int(conv) < 2:
                        return False
                    leg_ev = float(leg.get("ev_per_unit") if leg.get("ev_per_unit") is not None else (leg.get("ev") or 0.0))
                    leg_wp = float(leg.get("win_prob") or 0.0)
                    if mkt in ("SPREAD", "TOTAL"):
                        return leg_ev >= 0.05 and leg_wp >= 0.54
                    if bool(leg.get("is_value_underdog")):
                        return leg_ev >= 0.04 and leg_wp >= 0.38
                    return leg_ev >= 0.03 and leg_wp >= 0.54

                def _combo_eligible(combo: dict) -> bool:
                    legs = combo.get("legs") or []
                    has_ml_anchor = (
                        not require_ml_anchor
                        or any(
                            str(leg.get("market_type") or "MONEYLINE").upper() == "MONEYLINE"
                            and not bool(leg.get("is_value_underdog"))
                            for leg in legs
                        )
                    )
                    return (
                        is_today_et
                        and bool(combo.get("same_book"))
                        and len(legs) == int(required_legs)
                        and float(combo.get("p_win") or 0.0) >= float(min_p_win)
                        and float(combo.get("ev") or 0.0) >= float(min_combo_ev)
                        and int(min_odds) <= int(combo.get("american_odds") or 9999) <= int(max_odds)
                        and (not exclude_pair_keys or _combo_pair_key(combo) not in exclude_pair_keys)
                        and (not exclude_event_ids or not any(str(leg.get("event_id") or "") in exclude_event_ids for leg in legs))
                        and publication_timing(now_utc, [leg.get("start_time") for leg in legs]) == "on_time"
                        and has_ml_anchor
                        and all(_leg_lock_eligible(leg) for leg in legs)
                    )

                chosen = next(
                    (c for pool in candidate_pools for c in (pool or []) if _combo_eligible(c)),
                    None,
                )
                if chosen is None:
                    return None

                earliest_tip = None
                for lg in (chosen.get("legs") or []):
                    st_dt = _parse_leg_start_utc(lg.get("start_time"))
                    if st_dt is not None and (earliest_tip is None or st_dt < earliest_tip):
                        earliest_tip = st_dt

                timing_obj = chosen.get("bet_timing") or {}
                timing_action = str(timing_obj.get("action") or "").upper()
                timing_drivers = {str(d or "") for d in (timing_obj.get("drivers") or [])}
                is_pre_tip = earliest_tip is not None and earliest_tip > now_utc
                near_cutoff = is_pre_tip and earliest_tip <= (now_utc + timedelta(minutes=35))
                within_rating_lock_window = is_pre_tip and earliest_tip <= (now_utc + timedelta(minutes=180))
                has_market_lock_driver = bool(timing_drivers & _PARLAY_EARLY_LOCK_DRIVERS)
                timing_triggers_lock = (
                    is_pre_tip
                    and timing_action == "BET_NOW"
                    and (within_rating_lock_window or has_market_lock_driver)
                )
                should_lock = bool(persist) or (is_today_et and (timing_triggers_lock or near_cutoff))
                lock_reason = (
                    "manual_persist"
                    if persist
                    else (
                        "bet_now"
                        if timing_triggers_lock and not near_cutoff
                        else ("pre_tip_cutoff" if near_cutoff else None)
                    )
                )

                clean_chosen_legs = [_strip_internal_leg_keys(lg) for lg in (chosen.get("legs") or [])]
                tracked_parlay = {
                    **chosen,
                    "kind": kind,
                    "parlay_tier": parlay_tier,
                    "leg_count": len(clean_chosen_legs),
                    "price_source": "calculated_from_same_book_legs",
                    "legs": clean_chosen_legs,
                    "is_official_daily": (kind == "ML2"),
                    "is_tracked_daily": True,
                    "is_locked": bool(should_lock),
                    "locked_at": (now_utc.isoformat() if should_lock else None),
                    "locks_at": ((earliest_tip - timedelta(minutes=30)).isoformat() if earliest_tip else None),
                    "lock_reason": lock_reason,
                }

                if not should_lock:
                    return tracked_parlay

                eids = sorted(str(lg.get("event_id") or "") for lg in clean_chosen_legs)
                pair_key = "|".join(eids)
                ukey = hashlib.sha256((f"NCAAM|{kind}|" + pair_key).encode()).hexdigest()
                bucket = default_bucket or ("high_confidence" if chosen in high_conf else "payout_band")
                pid = hashlib.sha256((str(date_et_val) + "|" + ukey).encode()).hexdigest()

                with get_db_connection() as conn:
                    _exec(conn, "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"NCAAM:{kind}:{date_et_val}",))
                    saved = _exec(conn, """
                      INSERT INTO recommended_parlays (id, league, date_et, kind, bucket, american_odds, p_win, ev, event_id_1, event_id_2, parlay_json, locked_at)
                      SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,stamp FROM (SELECT clock_timestamp() AS stamp) t
                      WHERE stamp <= %s::timestamptz - interval '30 minutes'
                        AND stamp <= %s::timestamptz + interval '90 minutes'
                        AND %s = (
                          SELECT count(*) FROM jsonb_array_elements(%s::jsonb) leg
                          JOIN events e ON e.id=leg->>'event_id'
                          JOIN LATERAL (
                            SELECT price,line_value,captured_at FROM odds_snapshots
                            WHERE event_id=e.id AND market_type=leg->>'market_type'
                              AND side=upper(leg->>'side') AND lower(book)=lower(leg->>'book')
                              AND captured_at BETWEEN stamp-interval '90 minutes' AND stamp
                            ORDER BY captured_at DESC,id DESC LIMIT 1
                          ) quote ON true
                          WHERE e.start_time >= stamp+interval '30 minutes'
                            AND quote.price=(leg->>'price')::numeric
                            AND quote.captured_at >= (leg->>'quote_at')::timestamptz
                            AND (leg->>'market_type'='MONEYLINE' OR quote.line_value=(leg->>'market_line')::numeric)
                        )
                        AND NOT EXISTS (SELECT 1 FROM recommended_parlays
                          WHERE league='NCAAM' AND date_et=%s AND kind=%s AND locked_at IS NOT NULL)
                      ON CONFLICT DO NOTHING RETURNING locked_at
                    """, (
                        pid, "NCAAM", str(date_et_val), kind, bucket,
                        int(chosen.get("american_odds") or 0),
                        float(chosen.get("p_win") or 0.0),
                        float(chosen.get("ev") or 0.0),
                        eids[0], eids[1],
                        json.dumps(tracked_parlay, default=str), earliest_tip,
                        min(_parse_leg_start_utc(lg["quote_at"]) for lg in clean_chosen_legs),
                        len(clean_chosen_legs),
                        json.dumps(clean_chosen_legs, default=str), date_et_val, kind,
                    )).fetchone()
                    if saved:
                        tracked_parlay["id"] = pid
                        tracked_parlay["locked_at"] = str(saved["locked_at"])
                        try:
                            from src.services.notification_service import notify_locked_parlay

                            notify_locked_parlay(tracked_parlay)
                        except Exception as notify_exc:
                            print(f"[parlays] warning: lock notification failed: {notify_exc}")
                    else:
                        raced_row = _exec(
                            conn,
                            """
                            SELECT parlay_json, locked_at, kind, american_odds, p_win, ev, bucket, id
                            FROM recommended_parlays
                            WHERE league = 'NCAAM' AND date_et = %s AND kind = %s
                              AND locked_at IS NOT NULL AND parlay_json IS NOT NULL
                            ORDER BY locked_at ASC
                            LIMIT 1
                            """,
                            (date_et_val, kind),
                        ).fetchone()
                        tracked_parlay = (
                            _hydrate_locked_parlay(dict(raced_row), kind=kind, parlay_tier=parlay_tier)
                            if raced_row
                            else None
                        )
                    if hasattr(conn, "commit"):
                        conn.commit()
                return tracked_parlay

            official_daily_parlay = _lock_or_hydrate_daily_parlay(
                "ML2",
                "official_2leg",
                None,
                (high_conf, sorted_by_win),
                required_legs=2,
                min_p_win=0.36,
                min_combo_ev=0.06,
                min_odds=-150,
                max_odds=235,
                allow_value_underdog=False,
                require_ml_anchor=True,
            )
            used_pair_keys = {_combo_pair_key(official_daily_parlay)} if official_daily_parlay else set()
            used_event_ids = {
                str(lg.get("event_id") or "")
                for lg in ((official_daily_parlay or {}).get("legs") or [])
                if lg.get("event_id")
            }
            enable_value2_locks = (
                str(os.getenv("NCAAM_ENABLE_VALUE2_LOCKS", "0")).strip().lower() in ("1", "true", "yes")
            )
            if enable_value2_locks:
                official_value_parlay = _lock_or_hydrate_daily_parlay(
                    "VALUE2",
                    "value_2leg",
                    "payout_band",
                    (payout_band, sorted_plus_money),
                    required_legs=2,
                    min_p_win=0.28,
                    min_combo_ev=0.08,
                    min_odds=100,
                    max_odds=320,
                    exclude_pair_keys=used_pair_keys,
                    exclude_event_ids=used_event_ids,
                    allow_value_underdog=True,
                )
            else:
                existing_val2 = existing_locked_by_kind.get("VALUE2")
                official_value_parlay = (
                    _hydrate_locked_parlay(existing_val2, kind="VALUE2", parlay_tier="value_2leg")
                    if existing_val2 and existing_val2.get("parlay_json")
                    else None
                )
            existing_ml3 = existing_locked_by_kind.get("ML3")
            official_three_leg_parlay = (
                _hydrate_locked_parlay(existing_ml3, kind="ML3", parlay_tier="high_payout_3leg")
                if existing_ml3 and existing_ml3.get("parlay_json")
                else None
            )

            def _merge_tracked_front(pool_list: List[dict], tracked: Optional[dict]) -> List[dict]:
                if not tracked:
                    return pool_list
                t_key = _combo_pair_key(tracked)
                return [tracked, *[c for c in pool_list if _combo_pair_key(c) != t_key]]

            if official_value_parlay:
                payout_band = _merge_tracked_front(payout_band, official_value_parlay)[:5]
            if official_three_leg_parlay:
                three_leg_high_payout = _merge_tracked_front(three_leg_high_payout, official_three_leg_parlay)[:3]
    except Exception as e:
        official_daily_parlay = None
        official_value_parlay = None
        official_three_leg_parlay = None
        try:
            print(f"[parlays] official daily lock/persist failed: {e}")
            from src.services.error_tracker import capture_error

            capture_error("parlays", e, severity="warning", context={"step": "official_daily_lock"})
        except Exception:
            pass

    locked_daily_parlays = [
        p for p in (official_daily_parlay, official_value_parlay, official_three_leg_parlay) if p
    ]

    return {
        "status": "success",
        "date_et": resolved_date_et,
        "strategy": _strategy,
        "legs_considered": len(norm_legs),
        "combos_considered": len(combos),
        "params": {
            "min_ev_per_unit": float(min_ev_per_unit),
            "odds_lo": int(parlay_odds_lo),
            "odds_hi": int(parlay_odds_hi),
        },
        "official_daily_parlay": official_daily_parlay,
        "official_value_parlay": official_value_parlay,
        "official_three_leg_parlay": official_three_leg_parlay,
        "locked_daily_parlays": locked_daily_parlays,
        "high_confidence": high_conf,
        "payout_band": payout_band,
        "three_leg_high_payout": three_leg_high_payout,
    }
