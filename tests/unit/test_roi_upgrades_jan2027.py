"""Unit tests for Jan 2027 full-season ROI-driven model gates and ranking upgrades."""

from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.models.ncaam_publish_gates import evaluate_publish_gates
from src.utils.model_performance import compute_top6_quality_score


def _make_model(monkeypatch):
    model = NCAAMMarketFirstModelV2()
    model._get_archetype_stats = lambda _k: {"n": 80, "mean": 0.03, "sd": 0.10}
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    return model


def test_top_down_tier1_sharp_guard_blocks_lowvig_allows_pinnacle(monkeypatch):
    model = _make_model(monkeypatch)

    td_sp_lowvig = {
        "market": "SPREAD",
        "side": "home",
        "line": -3.5,
        "price": -110,
        "ev": 0.05,
        "edge_points": 1.0,
        "win_prob": 0.55,
        "win_prob_lb10": 0.54,
        "top_down_edge": True,
        "top_down_verified_sharp": True,
        "sharp_book": "LowVig",
        "sharp_edge_pts": 1.0,
        "movement_tags": ["top_down_spread_edge", "sharp_price_edge"],
        "_agree_count": 1,
        "_kp_available": True,
    }
    assert evaluate_publish_gates(model, dict(td_sp_lowvig), -3.5, True) is False

    # LowVig on >= 6 pt spread is blocked even with 2-model consensus
    assert evaluate_publish_gates(model, {**td_sp_lowvig, "line": -7.5, "_agree_count": 2}, -7.5, True) is False

    # Pinnacle tight spread passes
    assert evaluate_publish_gates(model, {**td_sp_lowvig, "sharp_book": "Pinnacle"}, -3.5, True) is True

    # LowVig top-down TOTAL is blocked from top_down_total fast-track (and rejected outright when <2 models);
    # Pinnacle total < 155 passes as top_down_total
    td_tot = {
        "market": "TOTAL",
        "side": "under",
        "line": 146.5,
        "price": -110,
        "ev": 0.05,
        "edge_points": 1.8,
        "win_prob": 0.55,
        "win_prob_lb10": 0.54,
        "top_down_edge": True,
        "top_down_verified_sharp": True,
        "sharp_book": "LowVig",
        "sharp_edge_pts": 1.5,
        "movement_tags": ["top_down_total_edge", "sharp_price_edge"],
        "_agree_count_total": 1,
    }
    assert evaluate_publish_gates(model, dict(td_tot), -4.0, True) is False
    td_tot_2m = {**td_tot, "_agree_count_total": 2}
    assert evaluate_publish_gates(model, td_tot_2m, -4.0, True) is True
    assert td_tot_2m["archetype"]["key"] != "top_down_total"
    td_tot_pin = {**td_tot, "sharp_book": "Pinnacle"}
    assert evaluate_publish_gates(model, td_tot_pin, -4.0, True) is True
    assert td_tot_pin["archetype"]["key"] == "top_down_total"


def test_high_total_under_155_gate_and_top6_penalty(monkeypatch):
    model = _make_model(monkeypatch)

    td_high_under = {
        "market": "TOTAL",
        "side": "under",
        "line": 158.5,
        "price": -110,
        "ev": 0.032,
        "edge_points": 1.8,
        "win_prob": 0.545,
        "win_prob_lb10": 0.535,
        "top_down_edge": True,
        "top_down_verified_sharp": True,
        "sharp_book": "Pinnacle",
        "sharp_edge_pts": 1.5,
        "movement_tags": ["top_down_total_edge", "sharp_price_edge"],
        "_agree_count_total": 2,
    }
    # Fails easy top-down (+1.5 pts, 3.2% EV) and falls through to bottom-up (also fails < 5.0% EV)
    assert evaluate_publish_gates(model, dict(td_high_under), -4.0, True) is False

    # Passes with Pinnacle >= +2.0 pts, 2+ models, and >= 4.5% EV
    td_high_under_strong = {**td_high_under, "sharp_edge_pts": 2.0, "ev": 0.048}
    assert evaluate_publish_gates(model, dict(td_high_under_strong), -4.0, True) is True

    # Bottom-up unconfirmed UNDER >= 155 rejected
    bu_high_under = {
        "market": "TOTAL",
        "side": "under",
        "line": 160.0,
        "price": -110,
        "ev": 0.06,
        "edge_points": 2.5,
        "win_prob": 0.56,
        "win_prob_lb10": 0.54,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_agree_count_total": 2,
    }
    assert evaluate_publish_gates(model, dict(bu_high_under), -4.0, True) is False

    # Top 6 ranking penalizes shootout UNDER >= 155 vs sweet-spot UNDER < 155
    q_normal = compute_top6_quality_score(
        {"market_type": "TOTAL", "side": "under", "market_line": 146.5, "ev_per_unit": 0.05, "win_prob": 0.55}
    )
    q_shootout = compute_top6_quality_score(
        {"market_type": "TOTAL", "side": "under", "market_line": 158.5, "ev_per_unit": 0.05, "win_prob": 0.55}
    )
    assert q_normal > q_shootout


def test_juiced_and_blowout_spread_gates_and_top6_tight_spread_priority(monkeypatch):
    model = _make_model(monkeypatch)

    # Heavy juice (-115 at 3.2% EV) rejected on top-down spread; -122 rejected outright
    td_juiced = {
        "market": "SPREAD",
        "side": "home",
        "line": -3.5,
        "price": -115,
        "ev": 0.032,
        "edge_points": 1.0,
        "win_prob": 0.55,
        "win_prob_lb10": 0.54,
        "top_down_edge": True,
        "top_down_verified_sharp": True,
        "sharp_book": "Pinnacle",
        "sharp_edge_pts": 1.0,
        "movement_tags": ["top_down_spread_edge", "sharp_price_edge"],
        "_agree_count": 2,
        "_kp_available": True,
    }
    assert evaluate_publish_gates(model, dict(td_juiced), -3.5, True) is False
    assert evaluate_publish_gates(model, {**td_juiced, "price": -122, "ev": 0.055}, -3.5, True) is False

    # Mid spread (6..14) top-down with < 2 models and only +1.0 pt sharp edge is blocked from top_down_spread fast-track;
    # passes as top_down_spread with +1.5 pt Pinnacle edge
    td_mid_weak = {**td_juiced, "line": -8.5, "price": -110, "ev": 0.045, "_agree_count": 1, "sharp_edge_pts": 1.0}
    td_mid_weak_res = dict(td_mid_weak)
    evaluate_publish_gates(model, td_mid_weak_res, -8.5, True)
    assert (td_mid_weak_res.get("archetype") or {}).get("key") != "top_down_spread"
    td_mid_strong = {**td_mid_weak, "sharp_edge_pts": 1.5}
    assert evaluate_publish_gates(model, td_mid_strong, -8.5, True) is True
    assert td_mid_strong["archetype"]["key"] == "top_down_spread"

    # Bottom-up 14..19.5 unconfirmed blowout spread requires sharp edge or 3-model consensus
    bu_blowout = {
        "market": "SPREAD",
        "side": "away",
        "line": 16.5,
        "price": -110,
        "ev": 0.065,
        "edge_points": 2.0,
        "win_prob": 0.56,
        "win_prob_lb10": 0.54,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_agree_count": 2,
    }
    assert evaluate_publish_gates(model, dict(bu_blowout), -16.5, True) is False

    # Top 6: tight < 6 outranks mid 6..14, and Home Dog outranks Away Dog
    q_tight = compute_top6_quality_score(
        {"market_type": "SPREAD", "side": "home", "market_line": -3.5, "ev_per_unit": 0.05, "win_prob": 0.55}
    )
    q_mid = compute_top6_quality_score(
        {"market_type": "SPREAD", "side": "home", "market_line": -8.5, "ev_per_unit": 0.05, "win_prob": 0.55}
    )
    assert q_tight > q_mid

    q_home_dog = compute_top6_quality_score(
        {"market_type": "SPREAD", "side": "home", "market_line": 4.5, "ev_per_unit": 0.05, "win_prob": 0.55}
    )
    q_away_dog = compute_top6_quality_score(
        {"market_type": "SPREAD", "side": "away", "market_line": 4.5, "ev_per_unit": 0.05, "win_prob": 0.55}
    )
    assert q_home_dog > q_away_dog


def test_unconfirmed_total_over_requires_3_models_and_55_ev(monkeypatch):
    model = _make_model(monkeypatch)
    bu_over = {
        "market": "TOTAL",
        "side": "over",
        "line": 144.5,
        "price": -110,
        "ev": 0.06,
        "edge_points": 2.2,
        "win_prob": 0.56,
        "win_prob_lb10": 0.54,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_agree_count_total": 2,
    }
    assert evaluate_publish_gates(model, dict(bu_over), -4.0, True) is False
    assert evaluate_publish_gates(model, {**bu_over, "_agree_count_total": 3, "ev": 0.052}, -4.0, True) is False
    assert evaluate_publish_gates(model, {**bu_over, "_agree_count_total": 3, "ev": 0.058}, -4.0, True) is True


def test_moneyline_gates_raise_underdog_ev_and_add_mid_dog_band():
    model = NCAAMMarketFirstModelV2()
    # Underdog EV < 8% blocked
    assert model._passes_ml_persist_gates(win_prob=0.47, ev=0.065, price=125) is False
    assert model._passes_ml_persist_gates(win_prob=0.39, ev=0.075, price=180) is False
    # Underdog EV >= 8% passes
    assert model._passes_ml_persist_gates(win_prob=0.49, ev=0.09, price=125) is True
    # Mid-dog (+201..+225) passes with strong EV & edge; +226+ blocked
    assert model._passes_ml_persist_gates(win_prob=0.38, ev=0.197, price=215) is True
    assert model._passes_ml_persist_gates(win_prob=0.35, ev=0.10, price=215) is False
    assert model._passes_ml_persist_gates(win_prob=0.36, ev=0.24, price=245) is False
