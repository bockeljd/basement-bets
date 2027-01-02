"""Sharp benchmark helpers and publish gating extracted from NCAAMMarketFirstModelV2."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional


def _safe_float(x: Any) -> Optional[float]:
    try:
        if x is None or x == "":
            return None
        return float(x)
    except Exception:
        return None


def anchor_with_sharp(retail_val: Any, sharp_val: Any, max_diff: float = 3.0) -> Optional[float]:
    """Blend market baseline 75% sharp / 25% retail when within sanity bounds."""
    r = _safe_float(retail_val)
    if r is None:
        return None
    s = _safe_float(sharp_val)
    if s is not None and abs(s - r) <= float(max_diff):
        return round((0.75 * s) + (0.25 * r), 2)
    return float(r)


def sharp_line_for_side(
    market: str,
    side: str,
    sharp_spread_home: Any = None,
    sharp_total: Any = None,
) -> Optional[float]:
    """Return the sharp benchmark line aligned to the bet's side."""
    mkt = str(market or "").upper()
    s_low = str(side or "").strip().lower()
    if mkt == "SPREAD":
        sh = _safe_float(sharp_spread_home)
        if sh is None:
            return None
        val = sh if s_low == "home" else -sh
        return round(val, 1)
    if mkt == "TOTAL":
        st = _safe_float(sharp_total)
        return round(st, 1) if st is not None else None
    return None


def compute_sharp_edge_pts(
    market: str,
    side: str,
    bet_line: Any,
    sharp_spread_home: Any = None,
    sharp_total: Any = None,
) -> Optional[float]:
    """Points the bettable retail line beats (+) or trails (-) the sharp benchmark line."""
    bl = _safe_float(bet_line)
    if bl is None:
        return None
    mkt = str(market or "").upper()
    s_low = str(side or "").strip().lower()
    if mkt == "SPREAD":
        sh = _safe_float(sharp_spread_home)
        if sh is None:
            return None
        sharp_side = sh if s_low == "home" else -sh
        return round(bl - sharp_side, 2)
    if mkt == "TOTAL":
        st = _safe_float(sharp_total)
        if st is None:
            return None
        diff = (st - bl) if s_low == "over" else (bl - st)
        return round(diff, 2)
    return None


def evaluate_publish_gates(
    model: Any,
    rec: Dict[str, Any],
    market_line_home: Optional[float],
    torvik_ok: bool,
    *,
    study_skip: Optional[str] = None,
) -> bool:
    """Apply research & sharp-market publish gates for NCAAM spread/total/ML recommendations."""
    ev = float(rec.get("ev") or 0.0)
    edge_pts = float(rec.get("edge_points") or 0.0)
    market = str(rec.get("market") or "").upper()
    side_lower = str(rec.get("side") or "").strip().lower()

    gate_totals = str(os.getenv("NCAAM_GATE_LIVE_TOTALS", "0")).strip().lower() not in ("0", "false", "no")
    gate_home_fav = str(os.getenv("NCAAM_GATE_HOME_FAV", "0")).strip().lower() not in ("0", "false", "no")
    if gate_totals and market in ("TOTAL", "TOTAL_1H"):
        rec["_publish_pass_reason"] = "Totals gated while closing-line edge is negative"
        return False
    if gate_home_fav and market in ("SPREAD", "SPREAD_1H") and side_lower == "home" and market_line_home is not None:
        try:
            if float(market_line_home) < 0.0:
                rec["_publish_pass_reason"] = "Home favorites gated (negative season ROI & CLV)"
                return False
        except Exception:
            pass

    spread_bucket = None
    if market == "SPREAD":
        spread_bucket = model._spread_bucket(market_line_home or 0.0)

    key = model._archetype_key(
        market,
        side=str(rec.get("side") or ""),
        edge_pts=edge_pts,
        spread_bucket=spread_bucket,
        torvik_ok=torvik_ok,
    )
    stats = model._get_archetype_stats(key)

    min_n = model.PUBLISH_MIN_N_TORVIK_OK if torvik_ok else model.PUBLISH_MIN_N_TORVIK_MISSING
    tags = [str(t or "").strip().lower() for t in (rec.get("movement_tags") or [])]
    sharp_edge_pts = rec.get("sharp_edge_pts")
    if market == "TOTAL":
        sharp_price_min_pts = 1.5
    else:
        _abs_ml = abs(float(market_line_home)) if market_line_home is not None else 0.0
        sharp_price_min_pts = 1.5 if _abs_ml >= 18.0 else (1.0 if _abs_ml >= 12.0 else 0.5)
    _sharp_book_low = str(rec.get("sharp_book") or "").strip().lower()
    _is_tier1_sharp_book = (not _sharp_book_low) or (_sharp_book_low in ("pinnacle", "circa"))
    has_sharp_price = False
    try:
        has_sharp_price = _is_tier1_sharp_book and sharp_edge_pts is not None and float(sharp_edge_pts) >= sharp_price_min_pts
    except Exception:
        has_sharp_price = False
    has_sharp = (
        ("sharp_backing" in tags)
        or ("rlm_confirmed" in tags)
        or ("lagging_book_edge" in tags)
        or (_is_tier1_sharp_book and ("sharp_price_edge" in tags) and (sharp_edge_pts is None or has_sharp_price))
        or has_sharp_price
    )
    has_contra_sharp_line = False
    try:
        has_contra_sharp_line = sharp_edge_pts is not None and float(sharp_edge_pts) <= -0.5
    except Exception:
        has_contra_sharp_line = False
    has_contra = has_contra_sharp_line or any(
        t in ("contra_sharp_money", "contra_sharp_line") or t.startswith("reverse_steam=")
        for t in tags
    )
    if has_contra and market in ("SPREAD", "TOTAL") and study_skip != "sharp":
        rec["_publish_pass_reason"] = "Line moves against sharp sportsbooks"
        return False

    if market == "SPREAD" and sharp_edge_pts is not None and study_skip != "sharp":
        try:
            spread_sharp_min = float(os.getenv("NCAAM_SPREAD_SHARP_MIN_EDGE", "0.0"))
            if float(sharp_edge_pts) < spread_sharp_min:
                rec["_publish_pass_reason"] = (
                    f"Spread trails sharp benchmark ({float(sharp_edge_pts):+.1f} pts < {spread_sharp_min:+.1f})"
                )
                return False
        except Exception:
            pass

    verified_sharp_edge = bool(rec.get("top_down_verified_sharp")) or has_sharp_price
    if market == "SPREAD" and rec.get("line") is not None and study_skip != "sharp":
        try:
            bet_line_val = float(rec["line"])
            if bet_line_val >= 10.0 and not verified_sharp_edge:
                mv_home = _safe_float(rec.get("_spread_move_home"))
                opp_move = ((-mv_home) if side_lower == "away" else mv_home) if mv_home is not None else None
                if opp_move is not None and opp_move >= 1.0:
                    rec["_publish_pass_reason"] = "Double-digit underdog fading live market steam"
                    return False
        except Exception:
            pass

    def _lookup_adaptive_ev_bump() -> float:
        try:
            learned_adj = (model._load_adaptive_learning() or {}).get("learned_adjustments") or {}
            ms_bumps = learned_adj.get("market_side_ev_bump") or {}
            sr_bumps = learned_adj.get("spread_role_ev_bump") or {}
            if market == "SPREAD" and market_line_home is not None and sr_bumps:
                mkt_home_f = float(market_line_home)
                role_key = None
                if side_lower == "home" and mkt_home_f < 0.0:
                    role_key = "home_fav"
                elif side_lower == "home" and mkt_home_f > 0.0:
                    role_key = "home_dog"
                elif side_lower == "away" and mkt_home_f > 0.0:
                    role_key = "away_fav"
                elif side_lower == "away" and mkt_home_f < 0.0:
                    role_key = "away_dog"
                if role_key is not None:
                    return float(sr_bumps.get(role_key) or 0.0)
            ms_key = f"{market}:{side_lower}"
            if ms_key in ms_bumps:
                return float(ms_bumps[ms_key])
        except Exception:
            pass
        return 0.0

    # Top-down line-shopping path: verified sharp/market line discrepancy
    _td_price = int(rec.get("price") or -110)
    _td_big_spread_ok = not (
        market == "SPREAD"
        and market_line_home is not None
        and abs(float(market_line_home)) >= 12.0
        and not bool(rec.get("top_down_verified_sharp"))
    )
    _td_adaptive_raw = _lookup_adaptive_ev_bump()
    _adaptive_bump = _td_adaptive_raw
    try:
        sb_bumps = ((model._load_adaptive_learning() or {}).get("learned_adjustments") or {}).get("spread_bucket_ev_bump") or {}
    except Exception:
        sb_bumps = {}
    _td_sharp_book = str(rec.get("sharp_book") or "").strip().lower()
    _td_is_tier1_sharp = (not _td_sharp_book) or (_td_sharp_book in ("pinnacle", "circa"))
    _td_agree_sp = rec.get("_agree_count")
    _td_agree_tot = rec.get("_agree_count_total")
    _tot_line_val = _safe_float(rec.get("line")) if market == "TOTAL" else None
    _td_adaptive_bump = (
        min(0.020, max(0.0, _td_adaptive_raw))
        if (_td_agree_sp is not None and int(_td_agree_sp) == 0)
        else min(0.015, max(0.0, _td_adaptive_raw * 0.5))
    )
    _td_sp_disagree = _safe_float(rec.get("_spread_disagreement"))
    _conv0_spread_quality_ok = True
    if market == "SPREAD" and _td_agree_sp is not None and int(_td_agree_sp) == 0:
        if _td_sharp_book == "lowvig" and _td_sp_disagree is not None and _td_sp_disagree >= 2.0:
            _conv0_spread_quality_ok = False
        elif _td_adaptive_raw > 0.0 and _td_sharp_book != "pinnacle":
            _conv0_spread_quality_ok = False
        elif _td_price < -115:
            _conv0_spread_quality_ok = False
        elif rec.get("_kp_available") is False:
            _conv0_spread_quality_ok = False
        elif market_line_home is not None:
            try:
                _td_abs_sp = abs(float(market_line_home))
                if _td_abs_sp >= 6.0:
                    _td_bucket_key = "mid_6_14" if _td_abs_sp < 14.0 else ("blowout_14_22" if _td_abs_sp < 22.0 else "blowout_22_plus")
                    _td_bucket_bump = float(sb_bumps.get(_td_bucket_key) or 0.0)
                    if _td_adaptive_raw > 0.0 or _td_bucket_bump > 0.0:
                        _conv0_spread_quality_ok = False
            except Exception:
                pass
    _td_spread_quality_ok = _conv0_spread_quality_ok
    _td_total_quality_ok = True
    if _td_spread_quality_ok and market == "SPREAD":
        if _td_price < -120:
            _td_spread_quality_ok = False
        elif not _td_is_tier1_sharp and (
            (_td_agree_sp is None or int(_td_agree_sp) < 2)
            or (market_line_home is not None and abs(float(market_line_home)) >= 6.0)
        ):
            _td_spread_quality_ok = False
        elif market_line_home is not None:
            try:
                _td_abs_sp_line = abs(float(market_line_home))
                if _td_abs_sp_line >= 14.0 and _td_agree_sp is not None and int(_td_agree_sp) < 2:
                    _td_spread_quality_ok = False
                elif 6.0 <= _td_abs_sp_line < 14.0 and _td_agree_sp is not None and int(_td_agree_sp) < 2:
                    _td_se_val = _safe_float(sharp_edge_pts)
                    if not _td_is_tier1_sharp or _td_se_val is None or _td_se_val < 1.5:
                        _td_spread_quality_ok = False
            except Exception:
                pass
    if market == "TOTAL":
        if not _td_is_tier1_sharp:
            _td_total_quality_ok = False
        elif (
            side_lower == "under"
            and _tot_line_val is not None
            and _tot_line_val >= 155.0
            and os.getenv("NCAAM_DISABLE_HIGH_TOTAL_UNDER_GATE") is None
        ):
            _td_tot_se = _safe_float(sharp_edge_pts)
            if (
                not _td_is_tier1_sharp
                or _td_tot_se is None
                or _td_tot_se < 2.0
                or _td_agree_tot is None
                or int(_td_agree_tot) < 2
                or ev < 0.045
            ):
                _td_total_quality_ok = False
    _td_cutoff = (
        (0.038 if _td_price <= -115 else float(model.PUBLISH_MIN_EV))
        if market == "SPREAD"
        else (0.030 if _td_price <= -116 else float(model.PUBLISH_MIN_EV))
    ) + _td_adaptive_bump
    if (
        market in ("SPREAD", "TOTAL")
        and bool(rec.get("top_down_edge"))
        and not has_contra
        and _td_big_spread_ok
        and _td_spread_quality_ok
        and _td_total_quality_ok
        and ev >= _td_cutoff
        and _td_price >= (-120 if market == "SPREAD" else -125)
    ):
        rec["ev_cutoff"] = round(_td_cutoff, 4)
        rec["gate_ev"] = ev
        rec["is_smart_risk"] = False
        rec["risk_tier"] = "CORE"
        if rec.get("movement_tags"):
            rec["movement_tags"] = [t for t in rec["movement_tags"] if t != "smart_risk_high_return"]
        rec["archetype"] = {
            "key": "top_down_spread" if market == "SPREAD" else "top_down_total",
        }
        return True

    is_early = bool(rec.get("_is_early_season"))
    min_games = rec.get("_min_rec_games")
    low_sample = min_games is not None and int(min_games) < 6
    agree_sp = rec.get("_agree_count")
    agree_tot = rec.get("_agree_count_total")
    agree_for_mkt = agree_tot if market == "TOTAL" else agree_sp

    # Require multi-model agreement (2+) or sharp-book backing on bottom-up picks
    if market in ("SPREAD", "TOTAL") and not has_sharp and agree_for_mkt is not None and int(agree_for_mkt) < 2:
        rec["_publish_pass_reason"] = "Needs at least 2 agreeing models or sharp-book support"
        return False

    # When sharp benchmark exists on a spread without a sharp-book edge, demand 3-model agreement.
    if market == "SPREAD" and sharp_edge_pts is not None and not has_sharp and study_skip != "sharp":
        if agree_sp is not None and int(agree_sp) < 3:
            rec["_publish_pass_reason"] = "Spread without sharp edge requires 3-model agreement or +0.5 pt sharp edge"
            return False

    # When zero models agree, block marginal line blips unless backed by RLM/sharp money or strong sharp edge
    has_steam_or_money_sharp = ("sharp_backing" in tags) or ("rlm_confirmed" in tags)
    if (
        market in ("SPREAD", "TOTAL")
        and agree_for_mkt is not None
        and int(agree_for_mkt) == 0
        and not has_steam_or_money_sharp
    ):
        _se_val = _safe_float(sharp_edge_pts)
        _p_val = int(rec.get("price") or -110)
        if not (
            _conv0_spread_quality_ok
            and has_sharp_price
            and _se_val is not None
            and _se_val >= 1.5
            and _p_val >= -112
        ):
            rec["_publish_pass_reason"] = "Zero model agreement requires stronger sharp confirmation"
            return False

    if market == "TOTAL":
        if has_sharp:
            base_ev = 0.030
        else:
            base_ev = (
                float(getattr(model, "PUBLISH_MIN_EV_TOTAL_OVER", 0.042))
                if side_lower == "over"
                else float(model.PUBLISH_MIN_EV_TOTAL)
            )
    else:
        base_ev = float(model.PUBLISH_MIN_EV)
    min_ev = base_ev if torvik_ok else (base_ev + float(model.PUBLISH_MIN_EV_TORVIK_MISSING_BUMP))

    # Spread-bucket (competitive 6-14 vs blowout 14-22 / 22+) and selectivity gates
    if market == "SPREAD" and market_line_home is not None:
        try:
            abs_sp_line = abs(float(market_line_home))
            bet_line_val = _safe_float(rec.get("line"))
            is_mid_dog = (
                (bet_line_val is not None and 6.0 <= bet_line_val < 15.0)
                or (
                    6.0 <= abs_sp_line < 14.5
                    and (
                        (side_lower == "away" and float(market_line_home) < 0.0)
                        or (side_lower == "home" and float(market_line_home) > 0.0)
                    )
                )
            )
            if is_mid_dog and os.getenv("NCAAM_DISABLE_MID_SPREAD_GATE") is None and study_skip != "sharp":
                if not has_sharp and (agree_sp is None or int(agree_sp) < 3):
                    rec["_publish_pass_reason"] = "Mid-range underdog (+6 to +14.5) requires sharp-book edge or 3-model agreement"
                    return False
                if not has_sharp:
                    min_ev += 0.012
            if 6.0 <= abs_sp_line < 14.0 and os.getenv("NCAAM_DISABLE_MID_SPREAD_GATE") is None:
                mid_bump = 0.0 if (has_sharp or (agree_sp is not None and int(agree_sp) >= 2)) else 0.004
                if _adaptive_bump > 0.0 or float(sb_bumps.get("mid_6_14") or 0.0) > 0.0:
                    if not has_sharp and (agree_sp is None or int(agree_sp) < 3):
                        rec["_publish_pass_reason"] = "Mid spread (6-14 pts) in losing segment requires sharp-book edge or 3-model agreement"
                        return False
                    mid_bump = max(mid_bump, 0.010)
                min_ev += max(0.0, mid_bump)
            elif 14.0 <= abs_sp_line < 22.0:
                min_ev += 0.006 if has_sharp else 0.014
            elif abs_sp_line >= 22.0:
                min_ev += 0.015 if has_sharp else 0.025
            if abs_sp_line >= 14.0 and study_skip != "sharp" and not verified_sharp_edge and (agree_sp is None or int(agree_sp) < 3):
                rec["_publish_pass_reason"] = "14+ pt blowout spread requires sharp-book edge or 3-model agreement"
                return False
            _bu_sp_price = int(rec.get("price") or -110)
            if _bu_sp_price < -120:
                rec["_publish_pass_reason"] = "Spread juice heavier than -120 rejected"
                return False
            if _bu_sp_price <= -115:
                min_ev = max(min_ev + 0.015, 0.038)
            if abs_sp_line >= 30.0 and study_skip != "sharp":
                _se30 = _safe_float(sharp_edge_pts)
                _has_strong_sharp30 = verified_sharp_edge or (_se30 is not None and _se30 >= 1.0)
                if not _has_strong_sharp30 or agree_sp is None or int(agree_sp) < 2:
                    rec["_publish_pass_reason"] = "30+ pt extreme spread requires sharp-book edge and 2+ agreeing models"
                    return False
            if rec.get("line") is not None and float(rec["line"]) >= 10.0 and not verified_sharp_edge:
                min_ev += 0.008
            if (is_early or low_sample) and not has_sharp:
                if abs_sp_line < 6.0 and os.getenv("NCAAM_DISABLE_UNDER6_GATE") is None:
                    min_ev += 0.012
                elif low_sample and (agree_sp is not None and int(agree_sp) < 2):
                    min_ev += 0.008
            if side_lower == "away" and float(market_line_home) > 0.0 and os.getenv("NCAAM_DISABLE_AWAY_FAV_GATE") is None:
                if has_sharp:
                    min_ev += 0.012
                elif float(market_line_home) >= 5.5:
                    min_ev += 0.032
                else:
                    min_ev += 0.024
            if (
                side_lower == "home"
                and float(market_line_home) < 0.0
                and (is_early or low_sample)
                and os.getenv("NCAAM_DISABLE_HOME_FAV_GATE") is None
            ):
                min_ev += 0.004 if has_sharp else 0.014
        except Exception:
            pass
    elif market == "TOTAL" and side_lower == "over" and os.getenv("NCAAM_DISABLE_OVER_DAMP") is None:
        if not has_sharp and (agree_tot is None or int(agree_tot) < 3):
            rec["_publish_pass_reason"] = "Total OVER without sharp confirmation requires 3-model agreement"
            return False
        try:
            if not has_sharp and (is_early or low_sample):
                if agree_tot is None or int(agree_tot) < 2:
                    min_ev += 0.018
                elif int(agree_tot) == 2:
                    min_ev += 0.012
                else:
                    min_ev += 0.006
            tot_line_val = rec.get("line")
            if not has_sharp and tot_line_val is not None and float(tot_line_val) >= 152.0:
                min_ev += 0.008
        except Exception:
            pass
    elif (
        market == "TOTAL"
        and side_lower == "under"
        and _tot_line_val is not None
        and _tot_line_val >= 155.0
        and os.getenv("NCAAM_DISABLE_HIGH_TOTAL_UNDER_GATE") is None
    ):
        has_high_tot_ok = (has_sharp and agree_tot is not None and int(agree_tot) >= 2) or (
            agree_tot is not None and int(agree_tot) >= 3
        )
        if not has_high_tot_ok:
            rec["_publish_pass_reason"] = "High-total UNDER (>=155) requires sharp confirmation and 2+ agreeing models"
            return False
        min_ev = max(min_ev + 0.015, 0.050)

    min_ev += _adaptive_bump
    if market == "TOTAL" and side_lower == "over" and not has_sharp and os.getenv("NCAAM_DISABLE_OVER_DAMP") is None:
        min_ev = max(min_ev, 0.055)

    if market == "SPREAD" and sharp_edge_pts is not None and not has_sharp and study_skip != "sharp":
        min_ev += 0.015

    # Prevent early-season + adaptive penalties from stacking above 4.5% on non-blowout consensus spreads
    # unless adaptive learning explicitly flagged this role as losing (_adaptive_bump > 0).
    if (
        market == "SPREAD"
        and _adaptive_bump <= 0.0
        and (has_sharp or sharp_edge_pts is None)
        and market_line_home is not None
        and abs(float(market_line_home)) < 14.0
        and not (side_lower == "away" and float(market_line_home) > 0.0)
        and agree_sp is not None
        and int(agree_sp) >= 2
    ):
        min_ev = min(min_ev, 0.045)

    rec["ev_cutoff"] = min_ev
    rec["gate_ev"] = ev
    if ev < min_ev and study_skip != "ev":
        rec["_publish_pass_reason"] = f"EV {ev:+.1%} below required {min_ev:.1%}"
        return False

    max_unconfirmed_ev = float(os.getenv("PUBLISH_MAX_UNCONFIRMED_EV", "0.105"))
    agree_for_mkt = agree_tot if market == "TOTAL" else agree_sp
    if (
        market in ("SPREAD", "TOTAL")
        and ev > max_unconfirmed_ev
        and not has_sharp
        and (agree_for_mkt is None or int(agree_for_mkt) < 3)
    ):
        rec["_publish_pass_reason"] = f"Extreme EV {ev:+.1%} requires sharp-book or 3-model confirmation"
        return False

    lb10 = rec.get("win_prob_lb10")
    is_smart_risk_play = False
    if lb10 is not None:
        base_min_lb10 = float(
            os.getenv(
                "PUBLISH_MIN_WINPROB_LB10",
                str(getattr(model, "PUBLISH_MIN_WINPROB_LB10", 0.52)),
            )
        )
        min_lb10 = base_min_lb10
        has_contra_sharp_line = False
        try:
            has_contra_sharp_line = sharp_edge_pts is not None and float(sharp_edge_pts) <= -0.5
        except Exception:
            has_contra_sharp_line = False
        has_contra = has_contra_sharp_line or any(
            t in ("contra_sharp_money", "contra_sharp_line") or t.startswith("reverse_steam=")
            for t in tags
        )
        has_sharp_steam = ("rlm_confirmed" in tags) or ("sharp_backing" in tags)
        if not has_contra:
            try:
                is_away_dog_mid_plus = (
                    side_lower == "away"
                    and market_line_home is not None
                    and float(market_line_home) <= -6.0
                )
            except Exception:
                is_away_dog_mid_plus = False
            if (
                market == "SPREAD"
                and is_away_dog_mid_plus
                and has_sharp
                and _adaptive_bump <= 0.0
                and ev >= 0.028
                and agree_sp is not None
                and int(agree_sp) >= 2
            ):
                min_lb10 = min(min_lb10, 0.502)
            elif market == "SPREAD" and ev >= 0.035 and (
                (agree_sp is not None and int(agree_sp) >= 3)
                or (agree_sp is not None and int(agree_sp) >= 2 and (ev >= 0.036 or has_sharp))
                or (has_sharp_steam and ev >= 0.038)
            ):
                min_lb10 = min(min_lb10, 0.506)
            elif market == "TOTAL":
                if side_lower != "over" and ev >= 0.040 and (
                    (agree_tot is not None and int(agree_tot) >= 2) or (has_sharp_steam and ev >= 0.042)
                ):
                    min_lb10 = min(min_lb10, 0.506)
                elif side_lower == "over" and ev >= 0.045:
                    if is_early or low_sample:
                        if has_sharp_steam or has_sharp_price or (agree_tot is not None and int(agree_tot) >= 3):
                            min_lb10 = min(min_lb10, 0.506)
                    elif (agree_tot is not None and int(agree_tot) >= 2) or has_sharp_steam or has_sharp_price:
                        min_lb10 = min(min_lb10, 0.506)
        lb10_val = float(lb10)
        if lb10_val < min_lb10:
            rec["_publish_pass_reason"] = f"Lower win probability {lb10_val:.1%} below required {min_lb10:.1%}"
            return False
        if lb10_val < base_min_lb10:
            is_smart_risk_play = True

    if (stats.get("n") or 0) < min_n:
        rec["_publish_pass_reason"] = f"Comparable bets {stats.get('n') or 0} below required {min_n}"
        return False

    n = int(stats.get("n") or 0)
    mean = float(stats.get("mean") or 0.0)
    sd = float(stats.get("sd") or 0.0)
    se = (sd / (n ** 0.5)) if (n > 1 and sd > 0) else 0.0
    lb = mean - (model.PUBLISH_CI_Z * se)

    override_ev = float(os.getenv("PUBLISH_OVERRIDE_MIN_EV", "0.025"))
    override_edge = float(os.getenv("PUBLISH_OVERRIDE_MIN_EDGE_PTS", "1.1"))
    if market == "TOTAL":
        if side_lower == "over" and mean < -0.03:
            override_ev = float(os.getenv("PUBLISH_OVERRIDE_MIN_EV_TOTAL_OVER", "0.048"))
            override_edge = float(os.getenv("PUBLISH_OVERRIDE_MIN_EDGE_PTS_TOTAL_OVER", "1.8"))
        else:
            override_ev = float(os.getenv("PUBLISH_OVERRIDE_MIN_EV_TOTAL", "0.04"))
            override_edge = float(os.getenv("PUBLISH_OVERRIDE_MIN_EDGE_PTS_TOTAL", "1.3"))

    override_ok = (ev >= override_ev) and (edge_pts >= override_edge) and (n >= min_n)

    if lb < 0.0 and not override_ok:
        rec["_publish_pass_reason"] = f"Comparable bets have a negative lower ROI bound ({lb:.1%})"
        return False

    if is_smart_risk_play:
        rec["is_smart_risk"] = True
        rec["risk_tier"] = "SMART_RISK"
        tags_list = list(rec.get("movement_tags") or [])
        if "smart_risk_high_return" not in tags_list:
            tags_list.append("smart_risk_high_return")
        rec["movement_tags"] = tags_list
    else:
        rec["is_smart_risk"] = False
        rec["risk_tier"] = "CORE"
        if rec.get("movement_tags"):
            rec["movement_tags"] = [t for t in rec["movement_tags"] if t != "smart_risk_high_return"]

    rec["archetype"] = {"key": key, "n": n, "mean": mean, "lb95": lb, "override_ok": override_ok}
    return True
