"""Bounded automatic resolution of weekly NCAAM walk-forward blend weights."""

from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

BASELINE_WEIGHTS: Dict[str, float] = {
    "NCAAM_W_BASE": 0.25,
    "NCAAM_W_KENPOM": 0.20,
    "NCAAM_W_HASLA": 0.08,
}

WEIGHT_BOUNDS: Dict[str, tuple[float, float]] = {
    "NCAAM_W_BASE": (0.15, 0.35),
    "NCAAM_W_KENPOM": (0.12, 0.28),
    "NCAAM_W_HASLA": (0.03, 0.12),
}

MAX_COMBINED_WEIGHT = 0.58
MIN_GAMES = 150
MIN_BETS = 75
MIN_OOS_BETS = 30
MIN_OOS_ROI_LIFT = 0.01
MAX_MAE_DEGRADATION = 0.25
MAX_AGE_DAYS = 21
SHRINKAGE = 0.50

_DEFAULT_MULTIPLIERS: Dict[str, float] = {"w_base": 1.0, "w_kp": 1.0, "w_hasla": 1.0}


def _finite_float(val: Any) -> Optional[float]:
    try:
        if val is None or isinstance(val, bool):
            return None
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _disabled_result(
    reason: str,
    *,
    n_games: Optional[int] = None,
    n_bets: Optional[int] = None,
    oos_roi_lift: Optional[float] = None,
    age_days: Optional[float] = None,
) -> Dict[str, Any]:
    return {
        "applied": False,
        "reason": reason,
        "applied_weights": None,
        "multipliers": dict(_DEFAULT_MULTIPLIERS),
        "n_games": n_games,
        "n_bets": n_bets,
        "oos_roi_lift": oos_roi_lift,
        "age_days": age_days,
    }


def resolve_bounded_walkforward_weights(
    payload: Optional[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    auto_enabled: Optional[bool] = None,
) -> Dict[str, Any]:
    """Validate and bound weekly walk-forward weight recommendations.

    Returns a dictionary describing whether bounded multipliers should be applied.
    """
    if auto_enabled is None:
        auto_enabled = os.getenv("NCAAM_AUTO_WALKFORWARD_WEIGHTS", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
    if not auto_enabled:
        return _disabled_result("disabled_by_env")

    if not isinstance(payload, dict):
        return _disabled_result("missing_payload")

    if payload.get("mode") != "tune_weights":
        return _disabled_result("missing_payload")

    status = str(payload.get("status") or "").strip()
    if status != "recommendation_ready":
        return _disabled_result(f"status_{status or 'unknown'}")

    rec_weights = payload.get("recommended_weights")
    if not isinstance(rec_weights, dict):
        return _disabled_result("missing_recommended_weights")

    parsed_rec: Dict[str, float] = {}
    for key in BASELINE_WEIGHTS:
        val = _finite_float(rec_weights.get(key))
        if val is None:
            return _disabled_result("invalid_recommended_weights")
        parsed_rec[key] = val

    # Freshness gate
    age_days: Optional[float] = None
    updated_dt = _parse_iso_utc(payload.get("updated_at"))
    if updated_dt is not None:
        ref_now = now if now is not None else datetime.now(timezone.utc)
        if ref_now.tzinfo is None:
            ref_now = ref_now.replace(tzinfo=timezone.utc)
        age_days = round((ref_now.astimezone(timezone.utc) - updated_dt).total_seconds() / 86400.0, 2)
        if age_days > MAX_AGE_DAYS:
            return _disabled_result("stale_payload", age_days=age_days)

    # Sample size gates
    top_candidate = payload.get("top_candidate") if isinstance(payload.get("top_candidate"), dict) else {}
    raw_n_games = payload.get("n_games")
    raw_n_bets = payload.get("n_bets")
    if raw_n_bets is None:
        raw_n_bets = top_candidate.get("n_bets")
    n_games = int(raw_n_games) if _finite_float(raw_n_games) is not None else 0
    n_bets = int(raw_n_bets) if _finite_float(raw_n_bets) is not None else 0
    if n_games < MIN_GAMES or n_bets < MIN_BETS:
        return _disabled_result(
            "insufficient_sample",
            n_games=n_games,
            n_bets=n_bets,
            age_days=age_days,
        )

    # Out-of-sample lift & accuracy guard
    oos_summary = payload.get("oos_summary") if isinstance(payload.get("oos_summary"), dict) else {}
    raw_oos_bets = oos_summary.get("oos_bets")
    oos_bets = int(raw_oos_bets) if _finite_float(raw_oos_bets) is not None else 0
    oos_roi = _finite_float(oos_summary.get("oos_roi"))
    oos_base_roi = _finite_float(oos_summary.get("oos_baseline_roi"))
    if oos_bets < MIN_OOS_BETS or oos_roi is None or oos_base_roi is None:
        return _disabled_result(
            "insufficient_oos_lift",
            n_games=n_games,
            n_bets=n_bets,
            age_days=age_days,
        )

    oos_roi_lift = round(oos_roi - oos_base_roi, 6)
    if oos_roi_lift < MIN_OOS_ROI_LIFT:
        return _disabled_result(
            "insufficient_oos_lift",
            n_games=n_games,
            n_bets=n_bets,
            oos_roi_lift=oos_roi_lift,
            age_days=age_days,
        )

    baseline_obj = payload.get("baseline") if isinstance(payload.get("baseline"), dict) else {}
    cand_roi = _finite_float(top_candidate.get("roi"))
    base_roi = _finite_float(baseline_obj.get("roi"))
    cand_mae = _finite_float(top_candidate.get("mae_vs_final"))
    base_mae = _finite_float(baseline_obj.get("mae_vs_final"))
    if cand_roi is not None and base_roi is not None and cand_roi <= base_roi:
        return _disabled_result(
            "insufficient_oos_lift",
            n_games=n_games,
            n_bets=n_bets,
            oos_roi_lift=oos_roi_lift,
            age_days=age_days,
        )
    if cand_mae is not None and base_mae is not None and cand_mae > base_mae + MAX_MAE_DEGRADATION:
        return _disabled_result(
            "mae_degradation",
            n_games=n_games,
            n_bets=n_bets,
            oos_roi_lift=oos_roi_lift,
            age_days=age_days,
        )

    # Damping (shrinkage toward baseline) & hard per-source clamping
    bounded: Dict[str, float] = {}
    for key, base_val in BASELINE_WEIGHTS.items():
        lo, hi = WEIGHT_BOUNDS[key]
        damped = base_val + SHRINKAGE * (parsed_rec[key] - base_val)
        bounded[key] = max(lo, min(hi, damped))

    combined = sum(bounded.values())
    if combined > MAX_COMBINED_WEIGHT and combined > 0:
        scale = MAX_COMBINED_WEIGHT / combined
        bounded = {k: v * scale for k, v in bounded.items()}

    applied_weights = {k: round(v, 4) for k, v in bounded.items()}
    multipliers = {
        "w_base": round(applied_weights["NCAAM_W_BASE"] / BASELINE_WEIGHTS["NCAAM_W_BASE"], 4),
        "w_kp": round(applied_weights["NCAAM_W_KENPOM"] / BASELINE_WEIGHTS["NCAAM_W_KENPOM"], 4),
        "w_hasla": round(applied_weights["NCAAM_W_HASLA"] / BASELINE_WEIGHTS["NCAAM_W_HASLA"], 4),
    }

    return {
        "applied": True,
        "reason": "applied",
        "applied_weights": applied_weights,
        "multipliers": multipliers,
        "n_games": n_games,
        "n_bets": n_bets,
        "oos_roi_lift": oos_roi_lift,
        "age_days": age_days,
    }
