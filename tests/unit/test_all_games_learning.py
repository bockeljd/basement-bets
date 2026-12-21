import pytest


def test_all_games_learning_bias_sigma_and_feed_accuracy():
    from src.services.archetype_learning_service import (
        fit_adaptive_learning_from_rows,
        fit_all_games_learning,
    )

    # Simulate 50 completed lined games where:
    # - actual scoring runs +4.0 pts higher than fair_total
    # - model sigma_spread is over-inflated (15.0) vs realized spread residual SD (~9.0)
    # - KenPom is sharper than Haslametrics
    slate_rows = []
    for i in range(50):
        sign = 1.0 if i % 2 == 0 else -1.0
        # Spread residual alternates +/-9 around market (-4.0)
        mkt_sp = -4.0
        actual_margin_home = 4.0 + (sign * 9.0)  # home - away
        away_score = 70.0
        home_score = away_score + actual_margin_home
        fair_tot = (home_score + away_score) - 4.0
        mkt_tot = fair_tot + 0.5  # model leans UNDER by 0.5 while actual goes OVER
        slate_rows.append(
            {
                "event_id": f"evt:{i}",
                "home_score": home_score,
                "away_score": away_score,
                "context_json": {
                    "current_spread_home": mkt_sp,
                    "fair_spread_home": mkt_sp - (1.0 * sign),
                    "kenpom_spread_home": mkt_sp - (2.0 * sign),
                    "torvik_spread_home": mkt_sp - (1.0 * sign),
                    "hasla_spread_home": mkt_sp + (3.0 * sign),
                    "current_total": mkt_tot,
                    "fair_total": fair_tot,
                    "sigma_spread": 15.0,
                    "sigma_total": 19.0,
                },
            }
        )

    summary = fit_all_games_learning(slate_rows)
    assert summary["n_games"] == 50
    assert summary["total_bias_sample"] == 50
    # 50/(50+25) * 4.0 = 2.667 -> clamped to +2.5
    assert summary["total_bias_pts"] == pytest.approx(2.5, abs=0.01)

    sig = summary["sigma_calibration"]
    assert sig["spread_n"] == 50
    assert sig["spread_realized_sd"] < 10.0
    assert sig["spread_model_avg_sigma"] == pytest.approx(15.0, abs=0.01)
    assert 0.88 <= sig["spread_sigma_scale"] < 0.96

    feeds = summary["feed_accuracy"]
    assert feeds["kenpom"]["mae"] < feeds["haslametrics"]["mae"]
    assert feeds["kenpom"]["ats_win_rate"] == 1.0
    assert feeds["haslametrics"]["ats_win_rate"] == 0.0

    # Even with ZERO published bets (rows=[]), adaptive learning now picks up full-slate bias & sigma scale
    payload = fit_adaptive_learning_from_rows([], baseline_bins={}, all_games_rows=slate_rows)
    assert payload["total_graded"] == 0  # official published-bet count stays untouched
    la = payload["learned_adjustments"]
    assert la["total_bias_source"] == "all_completed_games"
    assert la["total_bias_sample"] == 50
    assert la["total_bias_pts"] == pytest.approx(2.5, abs=0.01)
    assert 0.88 <= la["spread_sigma_scale"] < 0.96
    assert payload["all_games_summary"]["n_games"] == 50


def test_model_sign_fix_et_date_and_calendar_rest(monkeypatch):
    from contextlib import contextmanager
    from datetime import datetime, timezone
    from unittest.mock import MagicMock
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2

    model = NCAAMMarketFirstModelV2()

    # 1. Eastern Time date conversion: 8:00 PM ET on Nov 21 = 01:00 UTC on Nov 22 -> "20261121"
    assert model._to_et_yyyymmdd("2026-11-22T01:00:00Z") == "20261121"
    assert model._to_et_yyyymmdd(datetime(2026, 11, 22, 1, 0, tzinfo=timezone.utc)) == "20261121"

    # 2. 46-hour turnaround across 2 ET calendar days (Nov 18 9:00 PM ET -> Nov 20 7:00 PM ET) is NOT a back-to-back
    @contextmanager
    def _dummy_conn():
        yield object()

    class _DummyCur:
        def fetchall(self):
            return [
                {
                    "id": "prev1",
                    "home_team": "Indiana Hoosiers",
                    "away_team": "Other Team",
                    "start_time": datetime(2026, 11, 19, 2, 0, tzinfo=timezone.utc),  # Nov 18 9:00 PM ET
                }
            ]

    monkeypatch.setattr("src.database.get_db_connection", _dummy_conn)
    monkeypatch.setattr("src.database._exec", lambda conn, q, params=None: _DummyCur())
    curr_game = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)  # Nov 20 7:00 PM ET (46h later)
    assert model._calculate_fatigue_penalty("Indiana Hoosiers", "curr1", curr_game) == 0.0

    # 3. Inverted sign fix: penalized home team (fatigue/spot/shooting < 0) moves fair spread UP (less negative / fades home)
    model.torvik_service = MagicMock()
    model.torvik_service.get_projection.return_value = {"margin": 4.0, "official_margin": 4.0, "total": 146.0, "lean": "Home"}
    model.torvik_service.get_matchup_team_stats.return_value = {
        "game_tempo": 68.0,
        "home": {"luck": 0.0, "continuity": 0.75, "record": "12-4"},
        "away": {"luck": 0.0, "continuity": 0.75, "record": "12-4"},
    }
    model.kenpom_client = MagicMock()
    model.kenpom_client.calculate_kenpom_adjustment.return_value = {
        "spread_adj": 4.0, "fair_margin": 4.0, "fair_total": 146.0, "total_adj": 0.0, "summary": "KP"
    }
    model.kenpom_client.get_team_player_agg.return_value = None
    model.kenpom_client.get_team_rating.return_value = None
    model.kenpom_client.get_home_court.return_value = None
    model.kenpom_client.get_player_stats_for_team.return_value = []
    model.haslametrics_client = MagicMock()
    model.haslametrics_client.calculate_projection.return_value = {"available": True, "margin": 4.0, "total": 146.0}
    model.geo_service = MagicMock()
    model.geo_service.get_altitude_adjustment.return_value = 0.0
    model.geo_service.calculate_distance.return_value = 100.0
    model.injury_service = MagicMock()
    model.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": []}
    model.news_service = MagicMock()
    model.news_service.fetch_game_context.return_value = {}
    model.news_service.summarize_impact.return_value = ""
    monkeypatch.setattr(model, "_get_council_verdict", lambda eid: None)
    monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
    monkeypatch.setattr(model, "_load_winprob_calibration", lambda: {"points": []})
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda t, as_of_date=None: -1.0 if t == "Home" else 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda t, ev: -0.8 if t == "Home" else 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda t, eid, gd: -0.7 if t == "Home" else 0.0)

    monkeypatch.setenv("NCAAM_ENABLE_HEURISTIC_SHIFTS", "1")
    ev = {"id": "evt_sign_fix", "home_team": "Home", "away_team": "Away", "start_time": datetime(2027, 1, 20, 20, 0, tzinfo=timezone.utc)}
    res = model.analyze("evt_sign_fix", event_context=ev, market_snapshot={"spread_home": -4.0, "total": 146.0}, relax_gates=True, persist=False)
    # Market is -4.0 and all feeds match -4.0, so home penalty pushes mu_spread_final > -4.0 (less favored)
    assert res["debug"]["mu_spread_final"] > -2.5


def test_adaptive_hasla_scaling_and_model_guards(monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import MagicMock
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
    from src.services.archetype_learning_service import (
        fit_adaptive_learning_from_rows,
        fit_all_games_learning,
    )
    from src.services.ncaam_parlay_service import _dtp_should_skip_parlay_leg

    # 1. fit_all_games_learning downweights Haslametrics (0.25x, ineligible for conviction)
    # when Haslametrics lags peers (>= 40 games and < 44% ATS), and recovers when healthy.
    lag_rows = []
    healthy_rows = []
    for i in range(45):
        sign = 1.0 if i % 2 == 0 else -1.0
        mkt_sp = -4.0
        away_score = 70.0
        home_score = away_score + 4.0 + (sign * 8.0)
        lag_rows.append(
            {
                "event_id": f"lag:{i}",
                "home_score": home_score,
                "away_score": away_score,
                "context_json": {
                    "current_spread_home": mkt_sp,
                    "fair_spread_home": mkt_sp - (1.0 * sign),
                    "kenpom_spread_home": mkt_sp - (2.0 * sign),
                    "torvik_spread_home": mkt_sp - (1.5 * sign),
                    "hasla_spread_home": mkt_sp + (3.0 * sign),
                    "current_total": 145.0,
                    "fair_total": 145.0,
                    "sigma_spread": 10.5,
                    "sigma_total": 13.0,
                },
            }
        )
        healthy_rows.append(
            {
                "event_id": f"ok:{i}",
                "home_score": home_score,
                "away_score": away_score,
                "context_json": {
                    "current_spread_home": mkt_sp,
                    "fair_spread_home": mkt_sp - (1.0 * sign),
                    "kenpom_spread_home": mkt_sp - (1.5 * sign),
                    "torvik_spread_home": mkt_sp - (1.5 * sign),
                    "hasla_spread_home": mkt_sp - (1.8 * sign),
                    "current_total": 145.0,
                    "fair_total": 145.0,
                    "sigma_spread": 10.5,
                    "sigma_total": 13.0,
                },
            }
        )

    lag_summary = fit_all_games_learning(lag_rows)
    assert lag_summary["hasla_weight_scale"] == pytest.approx(0.25)
    assert lag_summary["hasla_conviction_eligible"] is False
    lag_payload = fit_adaptive_learning_from_rows([], baseline_bins={}, all_games_rows=lag_rows)
    assert lag_payload["learned_adjustments"]["hasla_weight_scale"] == pytest.approx(0.25)
    assert lag_payload["learned_adjustments"]["hasla_conviction_eligible"] is False

    healthy_summary = fit_all_games_learning(healthy_rows)
    assert healthy_summary["hasla_weight_scale"] == pytest.approx(1.0)
    assert healthy_summary["hasla_conviction_eligible"] is True

    # 2. Model v2 guards:
    # - Never shrinks sigma when spread_sigma_scale/total_sigma_scale < 1.0, DOES widen when > 1.0
    # - Blocks positive total_bias_pts on small sample or negative TOTAL:over ROI
    # - Downweights Haslametrics and removes it from conviction count when ineligible
    # - Rejects non-D1 unrated opponents
    def _build_mocked_model():
        m = NCAAMMarketFirstModelV2()
        m.torvik_service = MagicMock()
        m.torvik_service.get_projection.return_value = {
            "margin": 4.0,
            "official_margin": 4.0,
            "total": 145.0,
            "lean": "Home",
        }
        m.torvik_service.get_matchup_team_stats.return_value = {
            "game_tempo": 68.0,
            "home": {"luck": 0.0, "continuity": 0.75, "record": "8-3"},
            "away": {"luck": 0.0, "continuity": 0.75, "record": "7-4"},
        }
        m.kenpom_client = MagicMock()
        m.kenpom_client.calculate_kenpom_adjustment.return_value = {
            "spread_adj": 4.0,
            "fair_margin": 4.0,
            "fair_total": 145.0,
            "total_adj": 0.0,
            "summary": "KP",
        }
        m.kenpom_client.get_team_player_agg.return_value = None
        m.kenpom_client.get_team_rating.return_value = None
        m.kenpom_client.get_home_court.return_value = None
        m.kenpom_client.get_player_stats_for_team.return_value = []
        m.haslametrics_client = MagicMock()
        m.haslametrics_client.calculate_projection.return_value = {
            "available": True,
            "margin": 8.0,  # -8.0 vs -4.0 market (-4.0 diff)
            "total": 150.0,  # +5.0 vs 145.0 market
        }
        m.geo_service = MagicMock()
        m.geo_service.get_altitude_adjustment.return_value = 0.0
        m.geo_service.calculate_distance.return_value = 100.0
        m.injury_service = MagicMock()
        m.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": []}
        m.news_service = MagicMock()
        m.news_service.fetch_game_context.return_value = {}
        m.news_service.summarize_impact.return_value = ""
        monkeypatch.setattr(m, "_get_council_verdict", lambda eid: None)
        monkeypatch.setattr(m, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
        monkeypatch.setattr(m, "_load_winprob_calibration", lambda: {"points": []})
        monkeypatch.setattr(m, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
        monkeypatch.setattr(m, "_calculate_situational_spots", lambda t, ev: 0.0)
        monkeypatch.setattr(m, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)
        return m

    ev = {
        "id": "evt_guards",
        "home_team": "Home",
        "away_team": "Away",
        "start_time": datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc),
    }
    snap = {"spread_home": -4.0, "total": 145.0}

    m_base = _build_mocked_model()
    monkeypatch.setattr(m_base, "_load_adaptive_learning", lambda: {})
    res_base = m_base.analyze("evt_guards", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)

    m_shrink_blocked = _build_mocked_model()
    monkeypatch.setattr(
        m_shrink_blocked,
        "_load_adaptive_learning",
        lambda: {
            "learned_adjustments": {
                "spread_sigma_scale": 0.90,
                "total_sigma_scale": 0.90,
                "total_bias_pts": 1.6,
                "total_bias_sample": 120,  # < 200 -> positive bias blocked
                "hasla_weight_scale": 0.25,
                "hasla_conviction_eligible": False,
            },
            "by_market_side": {
                "TOTAL:over": {"n": 16, "roi_per_unit": -0.35},
            },
        },
    )
    res_guarded = m_shrink_blocked.analyze(
        "evt_guards", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False
    )

    assert res_guarded["context"]["sigma_spread"] == pytest.approx(res_base["context"]["sigma_spread"], abs=0.05)
    assert res_guarded["context"]["sigma_total"] == pytest.approx(res_base["context"]["sigma_total"], abs=0.05)
    # Positive total bias should NOT push total upward when sample < 200 or TOTAL:over ROI < -0.05
    assert res_guarded["context"]["fair_total"] <= res_base["context"]["fair_total"]
    # Haslametrics at 0.25x pulls mu_spread_final less than 1.0x
    assert abs(res_guarded["debug"]["mu_spread_final"] - (-4.0)) < abs(res_base["debug"]["mu_spread_final"] - (-4.0))
    # Only Haslametrics differed on this slate -> conviction stays 0 when ineligible
    assert res_guarded["context"]["conviction_sources"] == 0
    assert res_guarded["context"]["conviction_sources_total"] == 0

    m_widen = _build_mocked_model()
    monkeypatch.setattr(
        m_widen,
        "_load_adaptive_learning",
        lambda: {
            "learned_adjustments": {
                "spread_sigma_scale": 1.08,
                "total_sigma_scale": 1.08,
                "total_bias_pts": 1.6,
                "total_bias_sample": 250,
            },
            "by_market_side": {"TOTAL:over": {"n": 30, "roi_per_unit": 0.04}},
        },
    )
    res_widen = m_widen.analyze("evt_guards", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    assert res_widen["context"]["sigma_spread"] > res_base["context"]["sigma_spread"] + 0.5
    assert res_widen["context"]["sigma_total"] > res_base["context"]["sigma_total"] + 0.5
    assert res_widen["context"]["fair_total"] > res_base["context"]["fair_total"] + 0.5

    # Non-D1 verification check in model + parlay leg filter
    m_non_d1 = _build_mocked_model()
    m_non_d1.torvik_service.get_matchup_team_stats.return_value = {"home": {"adj_off": 110.0}, "away": None}
    m_non_d1.kenpom_client.calculate_kenpom_adjustment.return_value = None
    res_non_d1 = m_non_d1.analyze("evt_nond1", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    assert res_non_d1["is_actionable"] is False
    assert res_non_d1.get("is_non_d1") is True

    assert _dtp_should_skip_parlay_leg({"rec": {"is_non_d1": True}, "context": {}}) is True
    assert _dtp_should_skip_parlay_leg(
        {"rec": {}, "context": {"torvik_spread_home": None, "kenpom_spread_home": None}}
    ) is True


def test_build_model_confidence_params_guards_small_samples(tmp_path, monkeypatch):
    import json
    from scripts import build_model_confidence_params_ncaam as conf_script

    out_file = tmp_path / "model_confidence_params_ncaam.json"
    baseline = {
        "sport": "ncaam",
        "days": 365,
        "n_spread": 865,
        "n_total": 589,
        "tau_spread": 2.4497549555583755,
        "tau_total": 2.8748195757464288,
    }
    out_file.write_text(json.dumps(baseline), encoding="utf-8")

    # Case A: 54 spread / 44 total fails default min_obs=150 -> existing artifact preserved
    monkeypatch.setattr(
        conf_script,
        "_fetch_tau_errors",
        lambda _days: ([1.0, -1.0] * 27, [1.5, -1.5] * 22),
    )
    conf_script.main(days=365, out_path=str(out_file))
    assert json.loads(out_file.read_text(encoding="utf-8")) == baseline

    # Case B: Even with --min-obs 20, small candidate (54 < 250) must not overwrite existing n_spread=865
    conf_script.main(days=365, out_path=str(out_file), min_obs=20)
    assert json.loads(out_file.read_text(encoding="utf-8")) == baseline


def test_side_aligned_conviction_td_bounds_adaptive_gate_and_mid_fav_compression(monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import MagicMock
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
    from src.models.ncaam_publish_gates import evaluate_publish_gates

    # 1. Side-aligned conviction, top-down ub90 consistency, and mid-favorite (8-12 pt) compression
    model = NCAAMMarketFirstModelV2()
    model.torvik_service = MagicMock()
    model.torvik_service.get_projection.return_value = {
        "margin": 6.5,  # fair_spread_home = -6.5 (leans AWAY by +3.0 vs -9.5 market)
        "official_margin": 6.5,
        "total": 146.0,
        "lean": "Home",
    }
    model.torvik_service.get_matchup_team_stats.return_value = {
        "game_tempo": 68.0,
        "home": {"luck": 0.0, "continuity": 0.75, "record": "9-2"},
        "away": {"luck": 0.0, "continuity": 0.75, "record": "5-6"},
    }
    model.kenpom_client = MagicMock()
    model.kenpom_client.calculate_kenpom_adjustment.return_value = {
        "spread_adj": 6.8,  # -6.8 (leans AWAY by +2.7 vs -9.5 market)
        "fair_margin": 6.8,
        "fair_total": 146.0,
        "total_adj": 0.0,
        "summary": "KP",
    }
    model.kenpom_client.get_team_player_agg.return_value = None
    model.kenpom_client.get_team_rating.return_value = None
    model.kenpom_client.get_home_court.return_value = None
    model.kenpom_client.get_player_stats_for_team.return_value = []
    model.haslametrics_client = MagicMock()
    model.haslametrics_client.calculate_projection.return_value = {
        "available": True,
        "margin": 6.2,
        "total": 146.0,
    }
    model.geo_service = MagicMock()
    model.geo_service.get_altitude_adjustment.return_value = 0.0
    model.geo_service.calculate_distance.return_value = 100.0
    model.injury_service = MagicMock()
    model.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": []}
    model.news_service = MagicMock()
    model.news_service.fetch_game_context.return_value = {}
    model.news_service.summarize_impact.return_value = ""
    monkeypatch.setattr(model, "_get_council_verdict", lambda eid: None)
    monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
    monkeypatch.setattr(model, "_load_winprob_calibration", lambda: {"points": []})
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda t, ev: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)

    from datetime import timedelta

    now_utc = datetime.now(timezone.utc)
    tip_utc = datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc)
    quote_ts = (now_utc - timedelta(minutes=5)).isoformat()
    ev = {
        "id": "evt_side_conv",
        "home_team": "Home Fav",
        "away_team": "Away Dog",
        "start_time": tip_utc,
    }
    monkeypatch.setattr(
        model,
        "_get_all_recent_odds",
        lambda eid: [
            {"book": "FanDuel", "market_type": "SPREAD", "side": "HOME", "line_value": -9.5, "price": -110, "captured_at": quote_ts},
            {"book": "FanDuel", "market_type": "SPREAD", "side": "AWAY", "line_value": 9.5, "price": -110, "captured_at": quote_ts},
            {"book": "DraftKings", "market_type": "SPREAD", "side": "HOME", "line_value": -11.5, "price": -110, "captured_at": quote_ts},
            {"book": "DraftKings", "market_type": "SPREAD", "side": "AWAY", "line_value": 11.5, "price": -110, "captured_at": quote_ts},
            {"book": "Pinnacle", "market_type": "SPREAD", "side": "HOME", "line_value": -12.0, "price": -110, "captured_at": quote_ts},
            {"book": "Pinnacle", "market_type": "SPREAD", "side": "AWAY", "line_value": 12.0, "price": -110, "captured_at": quote_ts},
            {"book": "DraftKings", "market_type": "TOTAL", "side": "OVER", "line_value": 146.0, "price": -110, "captured_at": quote_ts},
            {"book": "DraftKings", "market_type": "TOTAL", "side": "UNDER", "line_value": 146.0, "price": -110, "captured_at": quote_ts},
        ],
    )
    res = model.analyze("evt_side_conv", event_context=ev, market_snapshot=None, relax_gates=False, persist=False)
    # 8-12 pt early-season favorite compression fix should engage when ratings pull toward underdog
    assert res["debug"]["fav_compression_adj"] < 0.0
    recs = res.get("recommendations") or []
    home_td = next((r for r in recs if r.get("bet_type") == "SPREAD" and r.get("side") == "home"), None)
    assert home_td is not None
    # Models leaned AWAY while bet is top-down HOME -> side-aligned conviction on the recommendation is 0
    assert home_td["conviction_sources"] == 0
    assert home_td["win_prob_lb10"] <= home_td["win_prob"] <= home_td["win_prob_ub90"]

    # 2. Adaptive away_dog penalty (+0.015) must NOT be erased by 0.045 cap or 0.502 lb10 discount
    monkeypatch.setattr(
        model,
        "_load_adaptive_learning",
        lambda: {"learned_adjustments": {"spread_role_ev_bump": {"away_dog": 0.015}}},
    )
    model._get_archetype_stats = lambda k: {"n": 80, "mean": 0.03, "sd": 0.10}
    away_dog_rec = {
        "market": "SPREAD",
        "side": "away",
        "line": 4.5,
        "price": -110,
        "ev": 0.046,
        "edge_points": 2.0,
        "win_prob": 0.545,
        "win_prob_lb10": 0.530,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_is_early_season": True,
        "_min_rec_games": 8,
        "_agree_count": 2,
    }
    # base 0.020 + early under-6 0.012 + adaptive away_dog 0.015 = 0.047 (must NOT be capped to 0.045)
    assert evaluate_publish_gates(model, away_dog_rec, -4.5, True) is False
    assert away_dog_rec["ev_cutoff"] == pytest.approx(0.047, abs=1e-4)

    away_dog_low_lb10 = {
        "market": "SPREAD",
        "side": "away",
        "line": 8.5,
        "price": -110,
        "ev": 0.06,
        "edge_points": 2.0,
        "win_prob": 0.545,
        "win_prob_lb10": 0.504,
        "sharp_edge_pts": 0.5,
        "movement_tags": ["sharp_price_edge"],
        "_is_early_season": True,
        "_min_rec_games": 8,
        "_agree_count": 2,
    }
    # Without away_dog 0.502 discount, 2-model consensus + sharp requires 0.506
    assert evaluate_publish_gates(model, away_dog_low_lb10, -8.5, True) is False

    # 3. Top-down spread fast-track blocks LowVig wide-disagreement and adaptive losing-role 0-conviction spots
    td_lowvig_disagree = {
        "market": "SPREAD",
        "side": "home",
        "line": -1.5,
        "price": -110,
        "ev": 0.055,
        "edge_points": 1.0,
        "win_prob": 0.552,
        "win_prob_lb10": 0.542,
        "top_down_edge": True,
        "top_down_verified_sharp": True,
        "sharp_book": "LowVig",
        "sharp_edge_pts": 1.5,
        "movement_tags": ["top_down_spread_edge", "sharp_price_edge"],
        "_spread_disagreement": 3.0,
        "_agree_count": 0,
    }
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    assert evaluate_publish_gates(model, dict(td_lowvig_disagree), -1.5, True) is False

    # Adaptive away_dog losing role + LowVig + 0 conviction -> blocked from fast-track
    monkeypatch.setattr(
        model,
        "_load_adaptive_learning",
        lambda: {"learned_adjustments": {"spread_role_ev_bump": {"away_dog": 0.015}}},
    )
    td_away_lowvig = {
        **td_lowvig_disagree,
        "side": "away",
        "line": 1.5,
        "_spread_disagreement": 1.0,
    }
    assert evaluate_publish_gates(model, dict(td_away_lowvig), -1.5, True) is False

    # Whereas Pinnacle sharp or 2-model consensus still passes top-down fast-track
    td_pinnacle = {**td_away_lowvig, "sharp_book": "Pinnacle"}
    assert evaluate_publish_gates(model, dict(td_pinnacle), -1.5, True) is True

    td_consensus = {**td_lowvig_disagree, "_agree_count": 2}
    assert evaluate_publish_gates(model, dict(td_consensus), -1.5, True) is True


def test_dec19_accuracy_guardrails_luck_1h_topdown_and_publish_gates(monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import MagicMock

    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
    from src.models.ncaam_publish_gates import evaluate_publish_gates

    # 1. Top-down spread with conv=0 blocks heavy juice (price < -115) and missing KenPom (_kp_available=False)
    model = NCAAMMarketFirstModelV2()
    model._get_archetype_stats = lambda k: {"n": 80, "mean": 0.03, "sd": 0.10}
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})

    td_base = {
        "market": "SPREAD",
        "side": "home",
        "line": -10.5,
        "price": -110,
        "ev": 0.055,
        "edge_points": 1.2,
        "win_prob": 0.552,
        "win_prob_lb10": 0.542,
        "top_down_edge": True,
        "top_down_verified_sharp": True,
        "sharp_book": "Pinnacle",
        "sharp_edge_pts": 1.0,
        "movement_tags": ["top_down_spread_edge", "sharp_price_edge"],
        "_spread_disagreement": 1.0,
        "_agree_count": 0,
        "_kp_available": True,
    }
    assert evaluate_publish_gates(model, dict(td_base), -10.5, True) is True
    assert evaluate_publish_gates(model, {**td_base, "price": -120}, -10.5, True) is False
    assert evaluate_publish_gates(model, {**td_base, "_kp_available": False}, -10.5, True) is False

    # 2. Adaptive losing mid_6_14 requires sharp or 3-model consensus; 20+ blowout unconfirmed blocked
    monkeypatch.setattr(
        model,
        "_load_adaptive_learning",
        lambda: {
            "learned_adjustments": {
                "spread_role_ev_bump": {"away_dog": 0.015},
                "spread_bucket_ev_bump": {"mid_6_14": 0.010},
                "market_side_ev_bump": {"TOTAL:over": 0.012},
            }
        },
    )
    mid_sp_no_sharp = {
        "market": "SPREAD",
        "side": "away",
        "line": 8.5,
        "price": -110,
        "ev": 0.080,
        "edge_points": 3.0,
        "win_prob": 0.565,
        "win_prob_lb10": 0.540,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_is_early_season": True,
        "_min_rec_games": 8,
        "_agree_count": 2,
    }
    assert evaluate_publish_gates(model, dict(mid_sp_no_sharp), -8.5, True) is False
    assert evaluate_publish_gates(model, {**mid_sp_no_sharp, "_agree_count": 3}, -8.5, True) is True

    blowout_unconfirmed = {
        "market": "SPREAD",
        "side": "home",
        "line": 21.5,
        "price": -110,
        "ev": 0.095,
        "edge_points": 3.5,
        "win_prob": 0.575,
        "win_prob_lb10": 0.545,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_is_early_season": False,
        "_min_rec_games": 10,
        "_agree_count": 2,
    }
    assert evaluate_publish_gates(model, dict(blowout_unconfirmed), 21.5, True) is False
    assert evaluate_publish_gates(model, {**blowout_unconfirmed, "_agree_count": 3}, 21.5, True) is True

    # 3. Adaptive losing TOTAL:over without sharp/3-model consensus blocked while TOTAL:under stays allowed
    tot_over_2 = {
        "market": "TOTAL",
        "side": "over",
        "line": 146.5,
        "price": -110,
        "ev": 0.075,
        "edge_points": 3.0,
        "win_prob": 0.565,
        "win_prob_lb10": 0.540,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_is_early_season": False,
        "_min_rec_games": 10,
        "_agree_count_total": 2,
    }
    assert evaluate_publish_gates(model, dict(tot_over_2), None, True) is False

    tot_over_3_low_ev = {**tot_over_2, "_agree_count_total": 3, "ev": 0.054}
    assert evaluate_publish_gates(model, dict(tot_over_3_low_ev), None, True) is False
    assert evaluate_publish_gates(model, {**tot_over_3_low_ev, "ev": 0.056}, None, True) is True

    tot_under_2 = {
        **tot_over_2,
        "side": "under",
        "ev": 0.050,
    }
    assert evaluate_publish_gates(model, dict(tot_under_2), None, True) is True

    # 4. Early-season 1H blocked under normal gates unless NCAAM_ALLOW_EARLY_1H=1
    monkeypatch.delenv("NCAAM_ALLOW_EARLY_1H", raising=False)
    monkeypatch.setenv("NCAAM_GATE_LIVE_TOTALS", "0")
    now_dt = datetime.now(timezone.utc)
    snap_1h = {
        "spread_home": -1.25,
        "spread_price_home": -110,
        "total": 146.5,
        "_quote_as_of": now_dt,
        "_raw_snaps": [
            {"market_type": "TOTAL_1H", "side": "UNDER", "line_value": 68.5, "price": -110, "book": "DraftKings", "captured_at": now_dt},
            {"market_type": "TOTAL_1H", "side": "UNDER", "line_value": 68.5, "price": -110, "book": "bet365", "captured_at": now_dt},
        ],
    }
    ev_1h = {"id": "evt_1h_early_block", "home_team": "Home", "away_team": "Away"}
    recs_blocked = model._generate_recommendations(
        mu_s=-1.4,
        sig_s=10.5,
        mu_t=140.0,
        sig_t=14.0,
        snap=snap_1h,
        event=ev_1h,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 12, "min_rec_games": 8, "is_early_season": True, "agree_count": 0, "agree_count_total": 3},
    )
    assert not any(r["market"] == "TOTAL_1H" for r in recs_blocked)

    monkeypatch.setenv("NCAAM_ALLOW_EARLY_1H", "1")
    recs_allowed = model._generate_recommendations(
        mu_s=-1.4,
        sig_s=10.5,
        mu_t=140.0,
        sig_t=14.0,
        snap=snap_1h,
        event=ev_1h,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 12, "min_rec_games": 8, "is_early_season": True, "agree_count": 0, "agree_count_total": 3},
    )
    assert any(r["market"] == "TOTAL_1H" and r["side"] == "under" for r in recs_allowed)

    # 5. luck_adjustment does not shift mu_spread_final when NCAAM_ENABLE_HEURISTIC_SHIFTS is unset/0
    def _run_luck_case(enable_env: str | None):
        if enable_env is None:
            monkeypatch.delenv("NCAAM_ENABLE_HEURISTIC_SHIFTS", raising=False)
        else:
            monkeypatch.setenv("NCAAM_ENABLE_HEURISTIC_SHIFTS", enable_env)
        m = NCAAMMarketFirstModelV2()
        m.torvik_service = MagicMock()
        m.kenpom_client = MagicMock()
        m.haslametrics_client = MagicMock()
        m.injury_service = MagicMock()
        m.geo_service = MagicMock()
        m.news_service = MagicMock()
        m.torvik_service.get_projection.return_value = {"margin": 3.5, "total": 152.0, "lean": "Home"}
        m.torvik_service.get_matchup_team_stats.return_value = {
            "game_tempo": 70.0,
            "home": {"luck": 0.04, "continuity": 75.0, "record": "12-4"},
            "away": {"luck": 0.0, "continuity": 75.0, "record": "12-4"},
        }
        m.kenpom_client.calculate_kenpom_adjustment.return_value = {
            "spread_adj": 3.5,
            "neutral_margin": 0.5,
            "fair_margin": 3.5,
            "fair_total": 152.0,
            "total_adj": 0.0,
            "summary": "Home +3.5",
        }
        m.kenpom_client.get_home_court.return_value = None
        m.kenpom_client.get_player_stats_for_team.return_value = []
        m.kenpom_client.get_team_rating.return_value = None
        m.kenpom_client.get_team_player_agg.return_value = {"ortg_w": 112.0}
        m.haslametrics_client.calculate_projection.return_value = None
        m.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": []}
        m.geo_service.get_altitude_adjustment.return_value = 0.0
        m.geo_service.calculate_distance.return_value = 100.0
        m.news_service.get_team_news.return_value = []
        m.news_service.summarize_impact.return_value = ""
        monkeypatch.setattr(m, "_get_council_verdict", lambda eid: None)
        monkeypatch.setattr(m, "_calculate_shooting_regression", lambda *a, **kw: 0.0)
        monkeypatch.setattr(m, "_calculate_situational_spots", lambda *a, **kw: 0.0)
        monkeypatch.setattr(m, "_calculate_fatigue_penalty", lambda *a, **kw: 0.0)
        monkeypatch.setattr(m, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
        monkeypatch.setattr(m, "_load_winprob_calibration", lambda: {"points": []})
        monkeypatch.setattr(m, "_load_adaptive_learning", lambda: {})
        event = {
            "id": "evt_luck_gate",
            "home_team": "Alpha",
            "away_team": "Beta",
            "start_time": datetime(2027, 2, 15, 19, 0),
        }
        return m.analyze(
            "evt_luck_gate",
            event_context=event,
            market_snapshot={"spread_home": -3.5, "total": 152.0},
            relax_gates=True,
            persist=False,
        )

    r_off = _run_luck_case("0")
    r_on = _run_luck_case("1")
    assert r_off["debug"]["luck_adj"] != 0.0
    assert r_off["debug"]["mu_spread_final"] == pytest.approx(-3.5)
    assert abs(r_on["debug"]["mu_spread_final"] - (-3.5)) > 0.25


def test_dec21_audit_fixes_topdown_6plus_parlay_clv_and_publisher(monkeypatch):
    from pathlib import Path
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
    from src.models.ncaam_publish_gates import evaluate_publish_gates

    # 1. conv=0 top-down spread >= 6.0 pts in losing adaptive bucket or role is blocked; < 6.0 Pinnacle still passes
    model = NCAAMMarketFirstModelV2()
    model._get_archetype_stats = lambda k: {"n": 80, "mean": 0.03, "sd": 0.10}
    monkeypatch.setattr(
        model,
        "_load_adaptive_learning",
        lambda: {"learned_adjustments": {"spread_bucket_ev_bump": {"mid_6_14": 0.015}}},
    )
    td_mid = {
        "market": "SPREAD",
        "side": "away",
        "line": 7.5,
        "price": -102,
        "ev": 0.055,
        "edge_points": 1.0,
        "win_prob": 0.552,
        "win_prob_lb10": 0.542,
        "top_down_edge": True,
        "top_down_verified_sharp": True,
        "sharp_book": "Pinnacle",
        "sharp_edge_pts": 1.0,
        "movement_tags": ["top_down_spread_edge", "sharp_price_edge"],
        "_spread_disagreement": 1.0,
        "_agree_count": 0,
        "_kp_available": True,
    }
    assert evaluate_publish_gates(model, dict(td_mid), -7.5, True) is False

    # Role bump alone on 7.5 pt spread also blocks conv=0 top-down
    monkeypatch.setattr(
        model,
        "_load_adaptive_learning",
        lambda: {"learned_adjustments": {"spread_role_ev_bump": {"away_dog": 0.015}}},
    )
    assert evaluate_publish_gates(model, dict(td_mid), -7.5, True) is False

    # Close < 6.0 spread (-1.5) with Pinnacle sharp still passes even with role bump
    td_close = {**td_mid, "side": "home", "line": -1.5, "price": -110}
    assert evaluate_publish_gates(model, dict(td_close), -1.5, True) is True

    # 2. Parlay lock SQL uses >= on quote.captured_at instead of exact equality
    parlay_src = Path("src/services/ncaam_parlay_service.py").read_text(encoding="utf-8")
    assert "quote.captured_at >= (leg->>'quote_at')::timestamptz" in parlay_src
    assert "quote.captured_at=(leg->>'quote_at')::timestamptz" not in parlay_src

    # 3. CLV lookup prefers closing snapshot within 20 minutes of tip before 4-hour tier
    grading_src = Path("src/services/grading_service.py").read_text(encoding="utf-8")
    idx_20 = grading_src.find("INTERVAL '20 minutes'")
    idx_4h = grading_src.find("INTERVAL '4 hours'")
    assert idx_20 != -1 and idx_4h != -1 and idx_20 < idx_4h

    # 4. Publisher locks BET_NOW immediately and accepts improved prices (>= bet_price)
    pub_src = Path("src/services/ncaam_publisher.py").read_text(encoding="utf-8")
    assert "is_bet_now" in pub_src
    assert '== "BET_NOW"' in pub_src
    assert "q.price >= %(bet_price)s" in pub_src
    assert 'row["current_price"] < row["bet_price"]' in pub_src
