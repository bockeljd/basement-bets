from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.utils.walkforward_weights import (
    MAX_COMBINED_WEIGHT,
    resolve_bounded_walkforward_weights,
)


def _valid_payload(**overrides):
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    payload = {
        "mode": "tune_weights",
        "status": "recommendation_ready",
        "updated_at": (now - timedelta(days=2)).isoformat(),
        "n_games": 188,
        "n_bets": 92,
        "oos_summary": {
            "oos_bets": 45,
            "oos_profit_units": 3.6,
            "oos_roi": 0.08,
            "oos_baseline_roi": 0.02,
        },
        "baseline": {
            "weights": {"NCAAM_W_BASE": 0.25, "NCAAM_W_KENPOM": 0.20, "NCAAM_W_HASLA": 0.08},
            "n_bets": 90,
            "roi": 0.01,
            "mae_vs_final": 8.40,
        },
        "top_candidate": {
            "weights": {"NCAAM_W_BASE": 0.35, "NCAAM_W_KENPOM": 0.25, "NCAAM_W_HASLA": 0.12},
            "n_bets": 92,
            "roi": 0.06,
            "mae_vs_final": 8.50,
        },
        "recommended_weights": {
            "NCAAM_W_BASE": 0.35,
            "NCAAM_W_KENPOM": 0.25,
            "NCAAM_W_HASLA": 0.12,
        },
    }
    payload.update(overrides)
    return payload, now


def _make_stub_model(monkeypatch):
    model = NCAAMMarketFirstModelV2()
    model.torvik_service = MagicMock()
    model.kenpom_client = MagicMock()
    model.haslametrics_client = MagicMock()
    model.injury_service = MagicMock()
    model.geo_service = MagicMock()
    model.news_service = MagicMock()

    model.torvik_service.get_projection.return_value = {"margin": 6.0, "total": 150.0, "lean": "Home"}
    model.torvik_service.get_matchup_team_stats.return_value = {
        "game_tempo": 69.0,
        "home": {"luck": 0.0, "continuity": 75.0, "record": "12-4"},
        "away": {"luck": 0.0, "continuity": 75.0, "record": "10-6"},
    }
    model.kenpom_client.calculate_kenpom_adjustment.return_value = {
        "spread_adj": 6.0,
        "neutral_margin": 3.5,
        "fair_margin": 6.0,
        "fair_total": 150.0,
        "total_adj": 0.0,
        "summary": "Home +6.0",
    }
    model.kenpom_client.get_home_court.return_value = None
    model.kenpom_client.get_player_stats_for_team.return_value = []
    model.kenpom_client.get_team_rating.return_value = None
    model.kenpom_client.get_team_player_agg.return_value = None
    model.haslametrics_client.calculate_projection.return_value = {
        "available": True,
        "margin": 5.5,
        "total": 149.5,
    }
    model.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": []}
    model.geo_service.get_altitude_adjustment.return_value = 0.0
    model.geo_service.calculate_distance.return_value = 100.0
    model.news_service.get_team_news.return_value = []
    model.news_service.summarize_impact.return_value = ""

    monkeypatch.setattr(model, "_get_council_verdict", lambda eid: None)
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
    monkeypatch.setattr(model, "_load_winprob_calibration", lambda: {"points": []})
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    return model


def test_resolver_rejects_ineligible_payloads(monkeypatch):
    payload, now = _valid_payload()

    monkeypatch.setenv("NCAAM_AUTO_WALKFORWARD_WEIGHTS", "0")
    assert resolve_bounded_walkforward_weights(payload, now=now)["reason"] == "disabled_by_env"
    monkeypatch.delenv("NCAAM_AUTO_WALKFORWARD_WEIGHTS", raising=False)

    assert resolve_bounded_walkforward_weights(None, now=now)["reason"] == "missing_payload"
    assert resolve_bounded_walkforward_weights({**payload, "status": "keep_defaults"}, now=now)["reason"] == "status_keep_defaults"
    assert resolve_bounded_walkforward_weights({**payload, "n_games": 149}, now=now)["reason"] == "insufficient_sample"
    assert resolve_bounded_walkforward_weights({**payload, "n_bets": 74}, now=now)["reason"] == "insufficient_sample"

    low_oos_bets = {**payload, "oos_summary": {**payload["oos_summary"], "oos_bets": 29}}
    assert resolve_bounded_walkforward_weights(low_oos_bets, now=now)["reason"] == "insufficient_oos_lift"

    low_oos_lift = {**payload, "oos_summary": {**payload["oos_summary"], "oos_roi": 0.025, "oos_baseline_roi": 0.02}}
    assert resolve_bounded_walkforward_weights(low_oos_lift, now=now)["reason"] == "insufficient_oos_lift"

    worse_mae = {**payload, "top_candidate": {**payload["top_candidate"], "mae_vs_final": 8.70}}
    assert resolve_bounded_walkforward_weights(worse_mae, now=now)["reason"] == "mae_degradation"

    stale = {**payload, "updated_at": (now - timedelta(days=22)).isoformat()}
    assert resolve_bounded_walkforward_weights(stale, now=now)["reason"] == "stale_payload"


def test_resolver_applies_shrinkage_bounds_and_sum_cap():
    payload, now = _valid_payload()
    res = resolve_bounded_walkforward_weights(payload, now=now)
    assert res["applied"] is True
    assert res["reason"] == "applied"
    # 50% shrinkage from (0.25, 0.20, 0.08) toward (0.35, 0.25, 0.12) = (0.30, 0.225, 0.10) -> sum 0.625 > 0.58
    applied = res["applied_weights"]
    assert sum(applied.values()) <= MAX_COMBINED_WEIGHT + 1e-4
    assert applied["NCAAM_W_BASE"] == pytest.approx(0.30 * (0.58 / 0.625), abs=1e-3)
    assert applied["NCAAM_W_KENPOM"] == pytest.approx(0.225 * (0.58 / 0.625), abs=1e-3)
    assert applied["NCAAM_W_HASLA"] == pytest.approx(0.10 * (0.58 / 0.625), abs=1e-3)

    # Extreme raw weights still respect hard per-source bounds after damping + clamping
    extreme_payload, now = _valid_payload(
        recommended_weights={"NCAAM_W_BASE": 0.90, "NCAAM_W_KENPOM": 0.01, "NCAAM_W_HASLA": -0.50}
    )
    ext = resolve_bounded_walkforward_weights(extreme_payload, now=now)
    assert ext["applied"] is True
    assert 0.15 <= ext["applied_weights"]["NCAAM_W_BASE"] <= 0.35
    assert 0.12 <= ext["applied_weights"]["NCAAM_W_KENPOM"] <= 0.28
    assert 0.03 <= ext["applied_weights"]["NCAAM_W_HASLA"] <= 0.12


def test_model_offline_skips_db_and_uses_defaults(monkeypatch):
    import src.database as db

    called = False

    def _boom(_key):
        nonlocal called
        called = True
        raise AssertionError("DB should not be queried offline")

    monkeypatch.setenv("REQUIRE_DATABASE", "0")
    monkeypatch.setattr(db, "get_model_param", _boom)

    model = _make_stub_model(monkeypatch)
    wf = model._load_walkforward_weights()
    assert called is False
    assert wf["applied"] is False
    assert wf["multipliers"] == {"w_base": 1.0, "w_kp": 1.0, "w_hasla": 1.0}


def test_model_applies_bounded_walkforward_weights_without_mutating_defaults(monkeypatch):
    import src.database as db

    payload, _ = _valid_payload(
        updated_at=datetime.now(timezone.utc).isoformat(),
        recommended_weights={"NCAAM_W_BASE": 0.35, "NCAAM_W_KENPOM": 0.24, "NCAAM_W_HASLA": 0.04},
    )
    monkeypatch.setenv("REQUIRE_DATABASE", "1")
    monkeypatch.delenv("NCAAM_AUTO_WALKFORWARD_WEIGHTS", raising=False)
    monkeypatch.delenv("NCAAM_W_BASE", raising=False)
    monkeypatch.delenv("NCAAM_W_KENPOM", raising=False)
    monkeypatch.delenv("NCAAM_W_HASLA", raising=False)
    monkeypatch.setattr(db, "get_model_param", lambda key: payload if key == "ncaam_walkforward_weights" else None)

    ev = {"id": "evt_wf", "home_team": "Duke", "away_team": "Siena", "start_time": datetime(2027, 2, 15, 19, 0)}
    snap = {"spread_home": -3.5, "total": 150.0}

    # Baseline (kill switch off)
    monkeypatch.setenv("NCAAM_AUTO_WALKFORWARD_WEIGHTS", "0")
    base_model = _make_stub_model(monkeypatch)
    base_res = base_model.analyze("evt_wf", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    assert base_res["debug"]["walkforward_weights_applied"] is False

    # Auto-applied
    monkeypatch.setenv("NCAAM_AUTO_WALKFORWARD_WEIGHTS", "1")
    wf_model = _make_stub_model(monkeypatch)
    wf_res = wf_model.analyze("evt_wf", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    assert wf_res["debug"]["walkforward_weights_applied"] is True
    assert wf_model.W_BASE == pytest.approx(wf_model.DEFAULT_W_BASE)
    assert wf_res["debug"]["w_base"] > base_res["debug"]["w_base"]
    assert wf_res["debug"]["w_kp"] > base_res["debug"]["w_kp"]
    assert wf_res["debug"]["w_hasla"] < base_res["debug"]["w_hasla"]

    # Explicit env overrides take precedence over walk-forward multipliers
    monkeypatch.setenv("NCAAM_W_BASE", "0.21")
    monkeypatch.setenv("NCAAM_W_KENPOM", "0.17")
    monkeypatch.setenv("NCAAM_W_HASLA", "0.09")
    ov_model = _make_stub_model(monkeypatch)
    ov_res = ov_model.analyze("evt_wf", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    assert ov_res["debug"]["w_base"] == pytest.approx(0.21)
    assert ov_res["debug"]["w_kp"] == pytest.approx(0.17)
    assert ov_res["debug"]["w_hasla"] == pytest.approx(0.09)


def test_api_walkforward_weights_includes_auto_apply(monkeypatch):
    import src.api as api_mod
    from src.config import settings
    import src.database as db

    payload, _ = _valid_payload(updated_at=datetime.now(timezone.utc).isoformat())
    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")
    monkeypatch.setenv("REQUIRE_DATABASE", "1")
    monkeypatch.setattr(db, "get_model_param", lambda key: payload if key == "ncaam_walkforward_weights" else None)

    client = TestClient(api_mod.app)
    resp = client.get("/api/ncaam/walkforward-weights", headers={"X-BASEMENT-KEY": "test-secret"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["status"] == "recommendation_ready"
    assert body["n_games"] == 188
    assert isinstance(body["auto_apply"], dict)
    assert body["auto_apply"]["applied"] is True
    assert body["auto_apply"]["reason"] == "applied"
