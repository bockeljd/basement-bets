from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

import src.api as api_mod
import src.database as db_mod
from src.config import settings
from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.utils.model_performance import compute_top6_quality_score


def test_ncaam_top6_cutoffs_sql_uses_date_comparison_not_text(monkeypatch):
    seen_queries = []

    @contextmanager
    def _dummy_conn():
        yield object()

    class _DummyResult:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    def _fake_exec(conn, sql, params=None):
        seen_queries.append(sql)
        if "FROM recommended_slates" in sql:
            return _DummyResult(None)
        return _DummyResult({
            "upcoming_pre_cutoff": 4,
            "latest_computed_at": datetime.now(timezone.utc) - timedelta(hours=2),
            "latest_odds_at": datetime.now(timezone.utc) - timedelta(hours=2),
        })

    # Import the publisher before patching its database dependencies.
    monkeypatch.setattr("src.services.ncaam_publisher.publish_slate", lambda: {"status": "rolling"})
    monkeypatch.setattr(db_mod, "get_db_connection", _dummy_conn)
    monkeypatch.setattr(db_mod, "_exec", _fake_exec)
    monkeypatch.setattr(settings, "CRON_SECRET", "test-secret")

    client = TestClient(api_mod.app)
    resp = client.get("/api/jobs/ncaam_top6_cutoffs", headers={"Authorization": "Bearer test-secret"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["stale_refresh_needed"] is True

    dtp_queries = [q for q in seen_queries if "daily_top_picks" in q]
    assert dtp_queries
    assert "::date::text" not in dtp_queries[0]
    assert "::date" in dtp_queries[0]


def test_november_situational_clamp_bounds_heuristic_noise_while_keeping_injuries(monkeypatch):
    def _make_model(inj_adj: float) -> NCAAMMarketFirstModelV2:
        m = NCAAMMarketFirstModelV2()
        m.torvik_service = MagicMock()
        m.torvik_service.get_projection.return_value = {"margin": 1.4, "official_margin": 1.4, "total": 149.0, "lean": "Home"}
        m.torvik_service.get_matchup_team_stats.return_value = {
            "game_tempo": 68.0,
            "home": {"luck": 0.0, "continuity": 0.65, "record": "3-2"},
            "away": {"luck": 0.0, "continuity": 0.65, "record": "3-2"},
        }
        m.kenpom_client = MagicMock()
        m.kenpom_client.calculate_kenpom_adjustment.return_value = {
            "spread_adj": 2.4, "fair_margin": 2.4, "fair_total": 150.0, "total_adj": 0.0, "summary": "KP"
        }
        m.kenpom_client.get_team_player_agg.return_value = None
        m.kenpom_client.get_team_rating.return_value = None
        m.kenpom_client.get_home_court.return_value = {"hca": 4.8}
        m.kenpom_client.get_player_stats_for_team.return_value = []
        m.haslametrics_client = MagicMock()
        m.haslametrics_client.calculate_projection.return_value = {"available": False}
        m.geo_service = MagicMock()
        m.geo_service.get_altitude_adjustment.return_value = 0.6
        m.geo_service.calculate_distance.return_value = 1500.0
        m.injury_service = MagicMock()
        m.injury_service.get_matchup_injuries.return_value = {
            "has_injuries": bool(inj_adj),
            "injuries": [],
            "spread_adj": inj_adj,
            "total_adj": 0.0,
        }
        m.news_service = MagicMock()
        m.news_service.fetch_game_context.return_value = {}
        m.news_service.summarize_impact.return_value = ""
        monkeypatch.setattr(m, "_get_council_verdict", lambda eid: None)
        monkeypatch.setattr(m, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
        monkeypatch.setattr(m, "_load_winprob_calibration", lambda: {"points": []})
        monkeypatch.setattr(m, "_load_adaptive_learning", lambda: {})
        monkeypatch.setattr(m, "_calculate_shooting_regression", lambda t, as_of_date=None: 1.0 if t == "Home" else 0.0)
        monkeypatch.setattr(m, "_calculate_situational_spots", lambda t, ev: 0.5 if t == "Home" else 0.0)
        monkeypatch.setattr(m, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.7 if t == "Home" else 0.0)
        return m

    ev = {"id": "evt_nov_sit", "home_team": "Home", "away_team": "Away", "start_time": datetime(2026, 11, 24, 23, 0, tzinfo=timezone.utc)}
    snap = {"spread_home": -1.75, "spread_price_home": -105, "total": 149.0}

    no_inj = _make_model(0.0).analyze("evt_nov_sit", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    mu_no_inj = no_inj["debug"]["mu_spread_final"]
    # agree_count == 0 in November -> market (-1.75) + tiny rating shift - max 0.50 situational shift -> within 0.65 pts of market
    assert abs(mu_no_inj - (-1.75)) <= 0.65

    with_inj = _make_model(-1.2).analyze("evt_nov_sit", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    mu_with_inj = with_inj["debug"]["mu_spread_final"]
    # Residual injury lag on live market line (0.35x) bypasses situational clamp, then Nov anchoring retains 75%.
    assert abs(with_inj["debug"]["raw_injury_spread_adj"] - (-1.2)) < 1e-6
    assert abs(with_inj["debug"]["injury_spread_adj"] - round(-1.2 * 0.35, 2)) < 1e-6
    assert abs((mu_with_inj - mu_no_inj) - (round(-1.2 * 0.35, 2) * 0.75)) < 0.05


def test_smart_risk_rejects_zero_consensus_retail_lag_but_allows_consensus_or_steam(monkeypatch):
    monkeypatch.setenv("NCAAM_GATE_HOME_FAV", "0")
    model = NCAAMMarketFirstModelV2()
    model._get_archetype_stats = lambda k: {"n": 80, "mean": 0.03, "sd": 0.10}
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})

    retail_lag_only = {
        "market": "SPREAD",
        "side": "home",
        "ev": 0.073,
        "edge_points": 2.0,
        "win_prob_lb10": 0.513,
        "_agree_count": 0,
        "sharp_edge_pts": 0.5,
        "movement_tags": ["sharp_price_edge"],
    }
    assert model._passes_publish_gates(retail_lag_only, -1.5, True) is False

    rlm_backed = {
        "market": "SPREAD",
        "side": "home",
        "ev": 0.042,
        "edge_points": 1.6,
        "win_prob_lb10": 0.512,
        "_agree_count": 0,
        "movement_tags": ["rlm_confirmed"],
    }
    assert model._passes_publish_gates(rlm_backed, -1.5, True) is True
    assert rlm_backed["is_smart_risk"] is True

    two_model_consensus = {
        "market": "SPREAD",
        "side": "home",
        "ev": 0.040,
        "edge_points": 1.8,
        "win_prob_lb10": 0.512,
        "_agree_count": 2,
    }
    assert model._passes_publish_gates(two_model_consensus, -4.5, True) is True
    assert two_model_consensus["is_smart_risk"] is True


def test_core_consensus_outranks_smart_risk_in_quality_score():
    core_3of3 = {
        "market_type": "SPREAD",
        "side": "away",
        "bet_line": 1.5,
        "ev_per_unit": 0.050,
        "win_prob_lb10": 0.523,
        "conviction_sources": 3,
        "is_smart_risk": False,
        "risk_tier": "CORE",
    }
    smart_risk_zero_agree = {
        "market_type": "SPREAD",
        "side": "home",
        "bet_line": -1.5,
        "ev_per_unit": 0.0736,
        "win_prob_lb10": 0.513,
        "conviction_sources": 0,
        "is_smart_risk": True,
        "risk_tier": "SMART_RISK",
        "movement_tags": ["smart_risk_high_return", "sharp_price_edge"],
    }
    assert compute_top6_quality_score(core_3of3) > compute_top6_quality_score(smart_risk_zero_agree)


def test_1h_early_season_requires_consensus_and_penalizes_heavy_juice(monkeypatch):
    model = NCAAMMarketFirstModelV2()
    now_iso = datetime.now(timezone.utc).isoformat()
    snap = {
        "spread_home": -2.0,
        "spread_price_home": -110,
        "total": 146.0,
        "_quote_as_of": now_iso,
        "_raw_snaps": [
            {"market_type": "SPREAD_1H", "side": "HOME", "line_value": -1.0, "price": -110, "book": "DraftKings", "captured_at": now_iso},
            {"market_type": "TOTAL_1H", "side": "OVER", "line_value": 66.5, "price": -120, "book": "FanDuel", "captured_at": now_iso},
        ],
    }
    ev = {"id": "evt_1h_nov", "home_team": "Home", "away_team": "Away"}

    # Zero-consensus early season blocks 1H under normal gates even with strong 1H edge
    recs_no_cons = model._generate_recommendations(
        mu_s=-6.0,
        sig_s=10.5,
        mu_t=152.0,
        sig_t=14.0,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 11, "min_rec_games": 4, "is_early_season": True, "agree_count": 0, "agree_count_total": 0},
    )
    assert not any(r["market"] in ("SPREAD_1H", "TOTAL_1H") for r in recs_no_cons)

    # With 2-model consensus and modest total edge over -120 juice, heavy juice (-120 -> +1.0% hurdle) + early bump (+1.0% hurdle) trims marginal -120 1H OVER
    recs_marginal_juice = model._generate_recommendations(
        mu_s=-2.0,
        sig_s=10.5,
        mu_t=150.2,
        sig_t=14.0,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 11, "min_rec_games": 4, "is_early_season": True, "agree_count": 2, "agree_count_total": 2},
    )
    assert not any(r["market"] == "TOTAL_1H" for r in recs_marginal_juice)


def test_away_fav_tightening_and_extreme_unconfirmed_ev_guard(monkeypatch):
    monkeypatch.setenv("NCAAM_GATE_HOME_FAV", "0")
    model = NCAAMMarketFirstModelV2()
    model._get_archetype_stats = lambda k: {"n": 80, "mean": 0.03, "sd": 0.10}
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})

    # Tightened Away Favorite gates: base 2.0% + 2.4% (< 5.5) = 4.4%, base 2.0% + 3.2% (>= 5.5) = 5.2%, or +1.2% with sharp
    small_road_fav_low = {
        "market": "SPREAD",
        "side": "away",
        "ev": 0.041,
        "edge_points": 1.6,
        "win_prob_lb10": 0.525,
        "_agree_count": 2,
    }
    assert model._passes_publish_gates(small_road_fav_low, 3.5, True) is False
    small_road_fav_ok = {**small_road_fav_low, "ev": 0.045}
    assert model._passes_publish_gates(small_road_fav_ok, 3.5, True) is True

    big_road_fav_low = {**small_road_fav_low, "ev": 0.049}
    assert model._passes_publish_gates(big_road_fav_low, 7.5, True) is False
    big_road_fav_sharp = {**small_road_fav_low, "ev": 0.035, "movement_tags": ["rlm_confirmed"]}
    assert model._passes_publish_gates(big_road_fav_sharp, 7.5, True) is True

    # Unconfirmed extreme EV (>12%) without sharp signal or 3-model consensus is blocked
    extreme_trap = {
        "market": "SPREAD",
        "side": "home",
        "ev": 0.14,
        "edge_points": 2.4,
        "win_prob_lb10": 0.55,
        "_agree_count": 2,
        "movement_tags": [],
    }
    assert model._passes_publish_gates(extreme_trap, -4.5, True) is False
    assert "requires sharp-book or 3-model confirmation" in extreme_trap["_publish_pass_reason"]

    # Confirmed by 3-model consensus or sharp backing -> allowed
    extreme_3of3 = {**extreme_trap, "_agree_count": 3}
    assert model._passes_publish_gates(extreme_3of3, -4.5, True) is True
    extreme_sharp = {**extreme_trap, "movement_tags": ["rlm_confirmed"]}
    assert model._passes_publish_gates(extreme_sharp, -4.5, True) is True


def test_total_over_home_fav_leaks_guarded_and_spread_role_bumps(monkeypatch):
    from src.services.archetype_learning_service import fit_adaptive_learning_from_rows

    # 1. Verify archetype_learning_service emits role-specific spread_role_ev_bump
    fake_rows = []
    for i in range(15):
        fake_rows.append(
            {
                "event_id": f"hf:{i}",
                "market_type": "SPREAD",
                "side": "home",
                "bet_line": -5.5,
                "bet_price": -110,
                "outcome": "LOST" if i < 12 else "WON",
                "ev_per_unit": 0.06,
                "home_team": "Home",
                "away_team": "Away",
            }
        )
        fake_rows.append(
            {
                "event_id": f"hd:{i}",
                "market_type": "SPREAD",
                "side": "home",
                "bet_line": 5.5,
                "bet_price": -110,
                "outcome": "WON" if i < 10 else "LOST",
                "ev_per_unit": 0.06,
                "home_team": "Home",
                "away_team": "Away",
            }
        )
    learned = fit_adaptive_learning_from_rows(fake_rows, baseline_bins={}, all_games_rows=[])
    sr_bumps = (learned.get("learned_adjustments") or {}).get("spread_role_ev_bump") or {}
    assert sr_bumps.get("home_fav", 0.0) > 0.0
    assert sr_bumps.get("home_dog", 0.0) <= 0.0

    # 2. Verify model applies spread_role_ev_bump to home_fav without punishing home_dog via SPREAD:home
    monkeypatch.setenv("NCAAM_GATE_HOME_FAV", "0")
    monkeypatch.setenv("NCAAM_GATE_LIVE_TOTALS", "0")
    model = NCAAMMarketFirstModelV2()
    model._get_archetype_stats = lambda k: {"n": 80, "mean": 0.03, "sd": 0.10}
    monkeypatch.setattr(
        model,
        "_load_adaptive_learning",
        lambda: {
            "learned_adjustments": {
                "market_side_ev_bump": {"SPREAD:home": 0.015, "TOTAL:over": 0.015},
                "spread_role_ev_bump": {"home_fav": 0.015},
            }
        },
    )

    home_dog = {
        "market": "SPREAD",
        "side": "home",
        "ev": 0.030,
        "edge_points": 1.6,
        "win_prob_lb10": 0.530,
        "_agree_count": 2,
    }
    assert model._passes_publish_gates(home_dog, 4.5, True) is True

    early_home_fav_marginal = {
        "market": "SPREAD",
        "side": "home",
        "ev": 0.042,
        "edge_points": 1.8,
        "win_prob_lb10": 0.530,
        "_agree_count": 2,
        "_is_early_season": True,
    }
    # 0.020 + 0.014 (early home_fav) + 0.015 (role bump) = 4.9% required > 4.2%
    assert model._passes_publish_gates(early_home_fav_marginal, -5.5, True) is False

    # 3. Early TOTAL:over blocks unconfirmed Smart Risk lb10 < 0.52 while TOTAL:under stays eligible
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    early_over_smart = {
        "market": "TOTAL",
        "side": "over",
        "line": 146.5,
        "ev": 0.068,
        "edge_points": 2.1,
        "win_prob_lb10": 0.512,
        "_agree_count_total": 2,
        "_is_early_season": True,
    }
    assert model._passes_publish_gates(early_over_smart, None, True) is False

    early_under_smart = {
        "market": "TOTAL",
        "side": "under",
        "line": 154.5,
        "ev": 0.055,
        "edge_points": 2.0,
        "win_prob_lb10": 0.512,
        "_agree_count_total": 2,
        "_is_early_season": True,
    }
    assert model._passes_publish_gates(early_under_smart, None, True) is True
    assert early_under_smart["is_smart_risk"] is True


def test_1h_blocks_outlier_book_adverse_selection_and_caps_sizing(monkeypatch):
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setenv("NCAAM_GATE_LIVE_TOTALS", "0")
    monkeypatch.setenv("NCAAM_ALLOW_EARLY_1H", "1")
    now_dt = datetime.now(timezone.utc)
    ev = {"id": "action:ncaam:299462", "home_team": "St. Thomas Tommies", "away_team": "Liberty Flames"}

    # 1. Exact Liberty @ St. Thomas adverse-selection trap:
    # Full-game edge is weak (+1.1 pts), slow books sit at 69.0, sharp-moved bet365 is at 67.5 -> MUST BLOCK
    trap_snap = {
        "spread_home": -1.25,
        "spread_price_home": -110,
        "total": 146.5,
        "_quote_as_of": now_dt,
        "_raw_snaps": [
            {"market_type": "TOTAL_1H", "side": "OVER", "line_value": 69.0, "price": -110, "book": "DraftKings", "captured_at": now_dt},
            {"market_type": "TOTAL_1H", "side": "OVER", "line_value": 69.0, "price": -110, "book": "FanDuel", "captured_at": now_dt},
            {"market_type": "TOTAL_1H", "side": "OVER", "line_value": 67.5, "price": -110, "book": "bet365", "captured_at": now_dt},
        ],
    }
    trap_recs = model._generate_recommendations(
        mu_s=-1.4,
        sig_s=10.5,
        mu_t=147.6,
        sig_t=14.0,
        snap=trap_snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 11, "min_rec_games": 5, "is_early_season": True, "agree_count": 0, "agree_count_total": 3},
    )
    assert not any(r["market"] == "TOTAL_1H" for r in trap_recs)

    # 2. Legitimate aligned 1H Under (all books near 68.5 AND strong full-game Under edge -6.5 pts -> -3.12 in 1H) passes
    aligned_snap = {
        "spread_home": -1.25,
        "spread_price_home": -110,
        "total": 146.5,
        "_quote_as_of": now_dt,
        "_raw_snaps": [
            {"market_type": "TOTAL_1H", "side": "UNDER", "line_value": 68.5, "price": -110, "book": "DraftKings", "captured_at": now_dt},
            {"market_type": "TOTAL_1H", "side": "UNDER", "line_value": 68.5, "price": -110, "book": "bet365", "captured_at": now_dt},
        ],
    }
    aligned_recs = model._generate_recommendations(
        mu_s=-1.4,
        sig_s=10.5,
        mu_t=140.0,
        sig_t=14.0,
        snap=aligned_snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 11, "min_rec_games": 5, "is_early_season": True, "agree_count": 0, "agree_count_total": 3},
    )
    h1_under = [r for r in aligned_recs if r["market"] == "TOTAL_1H" and r["side"] == "under"]
    assert len(h1_under) == 1

    # 3. Verify 1H sizing cap & TOTAL_1H -> TOTAL split mapping in _apply_split_and_injury_signals
    contra_out = model._apply_split_and_injury_signals(
        h1_under,
        action_splits={
            "TOTAL": {
                "UNDER": {"bet_pct": 25.0, "handle_pct": 20.0},
                "OVER": {"bet_pct": 25.0, "handle_pct": 80.0},
            }
        },
        relax_gates=True,
    )
    assert "contra_sharp_money" in contra_out[0]["movement_tags"]

    # 4. Verify analyze() caps 1H sizing at 0.5u ('Half-Unit 1H Derivative') instead of 1.5u
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    jan_aligned_snap = {
        "spread_home": -1.25,
        "spread_price_home": -110,
        "total": 146.5,
        "_quote_as_of": jan_dt,
        "_best_total_under": {"line_value": 146.5, "price": -110, "captured_at": jan_dt, "book": "DraftKings"},
        "_best_total_over": {"line_value": 146.5, "price": -110, "captured_at": jan_dt, "book": "DraftKings"},
        "_raw_snaps": [
            {"market_type": "TOTAL_1H", "side": "UNDER", "line_value": 68.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
            {"market_type": "TOTAL_1H", "side": "UNDER", "line_value": 68.5, "price": -110, "book": "bet365", "captured_at": jan_dt},
        ],
    }
    monkeypatch.setattr(model, "_get_council_verdict", lambda eid: None)
    monkeypatch.setattr(model.torvik_service, "get_projection", lambda h, a, date=None, neutral_site=False: {"margin": 1.0, "total": 140.6, "lean": "Home"})
    monkeypatch.setattr(model.torvik_service, "get_matchup_team_stats", lambda h, a, date=None: {"home": {"continuity": 0.72, "luck": 0.0, "record": "15-3"}, "away": {"continuity": 0.72, "luck": 0.0, "record": "15-3"}, "game_tempo": 67.0})
    monkeypatch.setattr(model.kenpom_client, "calculate_kenpom_adjustment", lambda h, a, neutral_site=False: {"spread_adj": 1.0, "fair_margin": 1.0, "fair_total": 140.6, "total_adj": 0.0})
    monkeypatch.setattr(model.kenpom_client, "get_player_stats_for_team", lambda t, limit=50: [])
    monkeypatch.setattr(model.kenpom_client, "get_team_player_agg", lambda t: None)
    monkeypatch.setattr(model.kenpom_client, "get_team_rating", lambda t: None)
    monkeypatch.setattr(model.kenpom_client, "get_home_court", lambda t: None)
    monkeypatch.setattr(model.haslametrics_client, "calculate_projection", lambda h, a, neutral_site=False, asof_date=None: {"available": True, "margin": 1.0, "total": 140.6})
    monkeypatch.setattr(model.geo_service, "get_altitude_adjustment", lambda h, neutral_site=False: 0.0)
    monkeypatch.setattr(model.geo_service, "calculate_distance", lambda h, a: 100.0)
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda t, ev_arg: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)
    monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    res_full = model.analyze(
        "action:ncaam:299462",
        event_context={**ev, "start_time": jan_dt, "neutral_site": True},
        market_snapshot=jan_aligned_snap,
        relax_gates=True,
        persist=False,
    )
    h1_ui = [r for r in res_full["recommendations"] if r["bet_type"] == "TOTAL_1H"]
    assert h1_ui
    assert h1_ui[0]["suggested_units"] <= 0.5
    assert h1_ui[0]["sizing_tier"] == "Half-Unit 1H Derivative"


def test_250_default_gates_block_totals_and_home_fav(monkeypatch):
    monkeypatch.delenv("NCAAM_GATE_LIVE_TOTALS", raising=False)
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990001", "home_team": "Home Favs", "away_team": "Away Dogs"}
    snap = {
        "spread_home": -6.5,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 145.5,
        "_quote_as_of": jan_dt,
        "_best_spread_home": {"line_value": -5.0, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 6.5, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_best_total_over": {"line_value": 141.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_total_under": {"line_value": 148.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD_1H", "side": "HOME", "line_value": -3.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
            {"market_type": "TOTAL_1H", "side": "UNDER", "line_value": 68.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        ],
    }
    # v3.0.0: neither Totals nor Home Favorites are hard-blocked by default when genuine edge exists
    recs = model._generate_recommendations(
        mu_s=-10.0,
        sig_s=10.5,
        mu_t=138.0,
        sig_t=13.5,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    assert any(r["market"] == "SPREAD" and r["side"] == "home" for r in recs)
    assert any(r["market"] in ("TOTAL", "TOTAL_1H") for r in recs)

    # Opt-in env flags still enforce explicit gates if requested
    monkeypatch.setenv("NCAAM_GATE_LIVE_TOTALS", "1")
    monkeypatch.setenv("NCAAM_GATE_HOME_FAV", "1")
    recs_gated = model._generate_recommendations(
        mu_s=-10.0,
        sig_s=10.5,
        mu_t=138.0,
        sig_t=13.5,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    assert not any(r["market"] in ("TOTAL", "TOTAL_1H") for r in recs_gated)
    assert not any(r["market"] in ("SPREAD", "SPREAD_1H") and r["side"] == "home" for r in recs_gated)


def test_250_topdown_spread_line_shopping_unlocks_core_half_unit_and_respects_veto(monkeypatch):
    monkeypatch.delenv("NCAAM_GATE_LIVE_TOTALS", raising=False)
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    monkeypatch.delenv("NCAAM_TOPDOWN_SPREAD_ENABLE", raising=False)
    monkeypatch.delenv("NCAAM_FLAT_HALF_UNIT", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990002", "home_team": "Home Team", "away_team": "Away Dog"}

    # Market consensus has Home -4.0 (Away +4.0). DK offers Away +5.5 (-110) -> +1.5 pt edge.
    # Model mu_s = -4.2 (supports Away/aligned within 1.5 pts; no veto).
    snap = {
        "spread_home": -4.0,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 144.0,
        "_quote_as_of": jan_dt,
        "_best_spread_home": {"line_value": -4.0, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 5.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_total_over": {"line_value": 144.0, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_total_under": {"line_value": 144.0, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
    }
    recs = model._generate_recommendations(
        mu_s=-4.2,
        sig_s=10.5,
        mu_t=144.0,
        sig_t=13.5,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Away"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    sp_away = [r for r in recs if r["market"] == "SPREAD" and r["side"] == "away"]
    assert len(sp_away) == 1
    assert sp_away[0].get("top_down_edge") is True
    assert "top_down_spread_edge" in (sp_away[0].get("movement_tags") or [])
    assert model._passes_publish_gates(sp_away[0], None, False) is True
    assert sp_away[0].get("risk_tier") == "CORE"

    # Model opposing Away by > 1.5 pts (mu_s = -7.5 -> fair Away +7.5 vs DK +5.5 = -2.0 < -1.5) MUST veto
    vetoed = model._generate_recommendations(
        mu_s=-7.5,
        sig_s=10.5,
        mu_t=144.0,
        sig_t=13.5,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    assert not any(r["market"] == "SPREAD" and r["side"] == "away" for r in vetoed)

    # Full analyze() output caps bet size at 0.5u ('Half-Unit Flat (CLV Validation)')
    monkeypatch.setattr(model, "_get_council_verdict", lambda eid: None)
    monkeypatch.setattr(model.torvik_service, "get_projection", lambda h, a, date=None, neutral_site=False: {"margin": 4.2, "total": 144.0, "lean": "Home"})
    monkeypatch.setattr(model.torvik_service, "get_matchup_team_stats", lambda h, a, date=None: {"home": {"continuity": 0.72, "luck": 0.0, "record": "12-5"}, "away": {"continuity": 0.72, "luck": 0.0, "record": "12-5"}, "game_tempo": 67.0})
    monkeypatch.setattr(model.kenpom_client, "calculate_kenpom_adjustment", lambda h, a, neutral_site=False: {"spread_adj": 4.2, "fair_margin": 4.2, "fair_total": 144.0, "total_adj": 0.0})
    monkeypatch.setattr(model.kenpom_client, "get_player_stats_for_team", lambda t, limit=50: [])
    monkeypatch.setattr(model.kenpom_client, "get_team_player_agg", lambda t: None)
    monkeypatch.setattr(model.kenpom_client, "get_team_rating", lambda t: None)
    monkeypatch.setattr(model.kenpom_client, "get_home_court", lambda t: None)
    monkeypatch.setattr(model.haslametrics_client, "calculate_projection", lambda h, a, neutral_site=False, asof_date=None: {"available": True, "margin": 4.2, "total": 144.0})
    monkeypatch.setattr(model.geo_service, "get_altitude_adjustment", lambda h, neutral_site=False: 0.0)
    monkeypatch.setattr(model.geo_service, "calculate_distance", lambda h, a: 100.0)
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda t, ev_arg: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)
    monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    res = model.analyze(
        "action:ncaam:990002",
        event_context={**ev, "start_time": jan_dt, "neutral_site": True},
        market_snapshot=snap,
        relax_gates=False,
        persist=False,
    )
    recs_out = [r for r in res["recommendations"] if r["bet_type"] == "SPREAD" and r["side"] == "away"]
    assert len(recs_out) == 1
    assert recs_out[0]["suggested_units"] == 0.5
    assert recs_out[0]["sizing_tier"] == "Half-Unit Flat (CLV Validation)"


def test_odds_selection_max_line_diff_keeps_spread_line_edge():
    from src.services.odds_selection_service import OddsSelectionService

    selector = OddsSelectionService()
    snaps = [
        {"market_type": "SPREAD", "side": "AWAY", "book": "Consensus", "line_value": 4.0, "price": -110},
        {"market_type": "SPREAD", "side": "AWAY", "book": "FanDuel", "line_value": 4.0, "price": -110},
        {"market_type": "SPREAD", "side": "AWAY", "book": "DraftKings", "line_value": 5.5, "price": -110},
    ]
    strict = selector.get_best_price_for_side(snaps, "SPREAD", "AWAY", target_line=4.0, prefer_dk_fd=True)
    assert strict is not None and strict["line_value"] == 4.0

    wide = selector.get_best_price_for_side(snaps, "SPREAD", "AWAY", target_line=4.0, prefer_dk_fd=True, max_line_diff=2.0)
    assert wide is not None and wide["book"] == "DraftKings" and wide["line_value"] == 5.5


def test_251_topdown_scans_all_retail_books_and_rejects_market_price_only(monkeypatch):
    monkeypatch.delenv("NCAAM_GATE_LIVE_TOTALS", raising=False)
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    monkeypatch.delenv("NCAAM_TOPDOWN_SPREAD_ENABLE", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990010", "home_team": "Home Team", "away_team": "Away Dog"}

    # BetMGM +5.5 (-135) fails the -125 juice cap, but DraftKings +5.0 (-108) in _raw_snaps
    # beats Pinnacle +4.0 by +1.0 pt and MUST still be found and published as CORE top_down_edge.
    snap = {
        "spread_home": -4.0,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 144.0,
        "_quote_as_of": jan_dt,
        "_best_spread_home": {"line_value": -4.0, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 5.5, "price": -135, "book": "BetMGM", "captured_at": jan_dt},
        "_best_total_over": {"line_value": 144.0, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_total_under": {"line_value": 144.0, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "HOME", "book": "Pinnacle", "line_value": -4.0, "price": -108, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "Pinnacle", "line_value": 4.0, "price": -108, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "BetMGM", "line_value": 5.5, "price": -135, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "DraftKings", "line_value": 5.0, "price": -108, "captured_at": jan_dt},
        ],
    }
    recs = model._generate_recommendations(
        mu_s=-4.1,
        sig_s=10.5,
        mu_t=144.0,
        sig_t=13.5,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    sp_away = [r for r in recs if r["market"] == "SPREAD" and r["side"] == "away"]
    assert len(sp_away) == 1
    assert sp_away[0]["book"] == "DraftKings"
    assert sp_away[0]["line"] == 5.0
    assert sp_away[0]["price"] == -108
    assert sp_away[0]["top_down_edge"] is True
    assert model._passes_publish_gates(sp_away[0], -4.0, True) is True

    # Market-only price edge (same 4.0 line at +102 vs market -110 = ~3% EV, 0.0 pt line edge, no sharp EV >= 3%)
    # must NOT trigger top_down_edge.
    snap_price_only = {
        "spread_home": -4.0,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 144.0,
        "_quote_as_of": jan_dt,
        "_best_spread_home": {"line_value": -4.0, "price": -110, "book": "FanDuel", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 4.0, "price": 102, "book": "FanDuel", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "HOME", "book": "FanDuel", "line_value": -4.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "FanDuel", "line_value": 4.0, "price": 102, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "BetMGM", "line_value": -4.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "BetMGM", "line_value": 4.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "DraftKings", "line_value": -4.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "DraftKings", "line_value": 4.0, "price": -110, "captured_at": jan_dt},
        ],
    }
    recs_po = model._generate_recommendations(
        mu_s=-4.0,
        sig_s=10.5,
        mu_t=144.0,
        sig_t=13.5,
        snap=snap_price_only,
        event=ev,
        torvik_view={"lean": "Away"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    assert not any(r.get("top_down_edge") for r in recs_po)

    # Sharp-only price EV >= 3% (same 4.0 line at +105 vs Pinnacle +4.0 at -115/+105 devigged ~51.1% -> EV ~4.8%) qualifies
    snap_sharp_ev = {
        **snap_price_only,
        "_best_spread_away": {"line_value": 4.0, "price": 105, "book": "DraftKings", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "HOME", "book": "Pinnacle", "line_value": -4.0, "price": 102, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "Pinnacle", "line_value": 4.0, "price": -115, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "DraftKings", "line_value": 4.0, "price": 105, "captured_at": jan_dt},
        ],
    }
    recs_se = model._generate_recommendations(
        mu_s=-4.0,
        sig_s=10.5,
        mu_t=144.0,
        sig_t=13.5,
        snap=snap_sharp_ev,
        event=ev,
        torvik_view={"lean": "Away"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    assert any(r["market"] == "SPREAD" and r["side"] == "away" and r.get("top_down_edge") for r in recs_se)


def test_251_gated_home_fav_does_not_shadow_qualifying_away_dog_and_role_hurdles(monkeypatch):
    monkeypatch.setenv("NCAAM_GATE_HOME_FAV", "1")
    monkeypatch.delenv("NCAAM_DISABLE_UNDER6_GATE", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990011", "home_team": "Home Fav", "away_team": "Away Dog"}

    # Even if Home Fav (-6.5 vs Pinnacle -8.0, or better home quote) has higher raw EV than Away Dog,
    # NCAAM_GATE_HOME_FAV=1 blocks Home Fav and must let qualifying Away Dog publish.
    snap = {
        "spread_home": -8.0,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 144.0,
        "_quote_as_of": jan_dt,
        "_best_spread_home": {"line_value": -6.0, "price": -105, "book": "DraftKings", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 9.5, "price": -108, "book": "FanDuel", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "HOME", "book": "Pinnacle", "line_value": -8.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "Pinnacle", "line_value": 8.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "DraftKings", "line_value": -6.0, "price": -105, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "FanDuel", "line_value": 9.5, "price": -108, "captured_at": jan_dt},
        ],
    }
    recs = model._generate_recommendations(
        mu_s=-7.5,  # slightly favors away within top-down non-veto (-7.5 vs +9.5: diff -2.0 on home? away fair +7.5 vs +9.5 => +2.0)
        sig_s=10.5,
        mu_t=144.0,
        sig_t=13.5,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Away"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    assert len([r for r in recs if r["market"] == "SPREAD"]) == 1
    assert recs[0]["side"] == "away"

    # Unconfirmed conv=2 mid-range underdog (+8.5) is blocked without sharp backing or 3-model agreement
    unconfirmed_mid_dog = {
        "market": "SPREAD",
        "side": "away",
        "line": 8.5,
        "ev": 0.029,
        "edge_points": 1.6,
        "win_prob_lb10": 0.503,
        "price": -110,
        "movement_tags": [],
        "_is_early_season": True,
        "_min_rec_games": 5,
        "_agree_count": 2,
    }
    assert model._passes_publish_gates(unconfirmed_mid_dog, -8.5, True) is False
    assert "Mid-range underdog" in (unconfirmed_mid_dog.get("_publish_pass_reason") or "")

    # Sharp-backed conv=2 mid-range underdog (+8.5) qualifies down to lb10 = 0.502 / ev >= 0.028
    away_dog_rec = {
        "market": "SPREAD",
        "side": "away",
        "line": 8.5,
        "ev": 0.029,
        "edge_points": 1.6,
        "win_prob_lb10": 0.503,
        "price": -110,
        "movement_tags": ["sharp_backing"],
        "_is_early_season": True,
        "_min_rec_games": 5,
        "_agree_count": 2,
    }
    assert model._passes_publish_gates(away_dog_rec, -8.5, True) is True
    assert away_dog_rec["risk_tier"] == "SMART_RISK"

    # Unconfirmed conv=3 mid-range underdog (+8.5) gets the +0.012 hurdle (0.020 + 0.012 = 0.032)
    conv3_mid_dog = {
        "market": "SPREAD",
        "side": "away",
        "line": 8.5,
        "ev": 0.029,
        "edge_points": 1.6,
        "win_prob_lb10": 0.525,
        "price": -110,
        "movement_tags": [],
        "_is_early_season": False,
        "_min_rec_games": 15,
        "_agree_count": 3,
    }
    assert model._passes_publish_gates(conv3_mid_dog, -8.5, True) is False
    assert abs(conv3_mid_dog["ev_cutoff"] - 0.032) < 1e-6

    # Early-season under-6 spread gets the +0.012 hurdle even with 2+ model consensus (requires 3.2%, so 2.5% fails)
    under6_rec = {
        "market": "SPREAD",
        "side": "away",
        "ev": 0.025,
        "edge_points": 1.2,
        "win_prob_lb10": 0.525,
        "price": -110,
        "movement_tags": [],
        "_is_early_season": True,
        "_min_rec_games": 18,
        "_agree_count": 2,
    }
    assert model._passes_publish_gates(under6_rec, -3.5, True) is False
    assert abs(under6_rec["ev_cutoff"] - 0.032) < 1e-6


def test_300_sharp_first_anchor_and_no_heuristic_home_bias(monkeypatch):
    monkeypatch.delenv("NCAAM_ENABLE_HEURISTIC_SHIFTS", raising=False)
    m = NCAAMMarketFirstModelV2()

    # 1. _anchor_with_sharp uses 75% sharp / 25% retail when within 3.0 pts
    assert m._anchor_with_sharp(-4.5, -6.5) == -6.0
    assert m._anchor_with_sharp(144.0, 142.0) == 142.5

    # 2. Default analyze() does not fabricate home-court bias from altitude/KP HCA/travel/shooting heuristics
    # when ratings agree with the market, while still applying verified player injuries.
    def _make(inj_adj: float) -> NCAAMMarketFirstModelV2:
        mod = NCAAMMarketFirstModelV2()
        mod.torvik_service = MagicMock()
        mod.torvik_service.get_projection.return_value = {"margin": 4.0, "official_margin": 4.0, "total": 146.0, "lean": "Home"}
        mod.torvik_service.get_matchup_team_stats.return_value = {
            "game_tempo": 68.0,
            "home": {"luck": 0.0, "continuity": 0.75, "record": "12-4"},
            "away": {"luck": 0.0, "continuity": 0.75, "record": "12-4"},
        }
        mod.kenpom_client = MagicMock()
        mod.kenpom_client.calculate_kenpom_adjustment.return_value = {
            "spread_adj": 4.0, "fair_margin": 4.0, "fair_total": 146.0, "total_adj": 0.0, "summary": "KP"
        }
        mod.kenpom_client.get_team_player_agg.return_value = None
        mod.kenpom_client.get_team_rating.return_value = None
        mod.kenpom_client.get_home_court.return_value = {"hca": 5.0}
        mod.kenpom_client.get_player_stats_for_team.return_value = []
        mod.haslametrics_client = MagicMock()
        mod.haslametrics_client.calculate_projection.return_value = {"available": True, "margin": 4.0, "total": 146.0}
        mod.geo_service = MagicMock()
        mod.geo_service.get_altitude_adjustment.return_value = 0.7
        mod.geo_service.calculate_distance.return_value = 1800.0
        mod.injury_service = MagicMock()
        mod.injury_service.get_matchup_injuries.return_value = {
            "has_injuries": bool(inj_adj),
            "injuries": [],
            "spread_adj": inj_adj,
            "total_adj": 0.0,
        }
        mod.news_service = MagicMock()
        mod.news_service.fetch_game_context.return_value = {}
        mod.news_service.summarize_impact.return_value = ""
        monkeypatch.setattr(mod, "_get_council_verdict", lambda eid: None)
        monkeypatch.setattr(mod, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
        monkeypatch.setattr(mod, "_load_winprob_calibration", lambda: {"points": []})
        monkeypatch.setattr(mod, "_load_adaptive_learning", lambda: {})
        monkeypatch.setattr(mod, "_calculate_shooting_regression", lambda t, as_of_date=None: 1.2 if t == "Home" else 0.0)
        monkeypatch.setattr(mod, "_calculate_situational_spots", lambda t, ev: 0.8 if t == "Home" else 0.0)
        monkeypatch.setattr(mod, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.9 if t == "Home" else 0.0)
        return mod

    ev = {"id": "evt_v3_no_bias", "home_team": "Home", "away_team": "Away", "start_time": datetime(2027, 1, 20, 20, 0, tzinfo=timezone.utc)}
    snap = {"spread_home": -4.0, "spread_price_home": -110, "total": 146.0}

    no_inj = _make(0.0).analyze("evt_v3_no_bias", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    assert abs(no_inj["debug"]["mu_spread_final"] - (-4.0)) < 1e-6

    with_inj = _make(1.5).analyze("evt_v3_no_bias", event_context=ev, market_snapshot=snap, relax_gates=True, persist=False)
    assert abs(with_inj["debug"]["raw_injury_spread_adj"] - 1.5) < 1e-6
    assert abs(with_inj["debug"]["injury_spread_adj"] - round(1.5 * 0.35, 2)) < 1e-6
    assert abs((with_inj["debug"]["mu_spread_final"] - (-4.0)) - round(1.5 * 0.35, 2)) < 0.05


def test_300_topdown_home_fav_and_total_unlock_and_contra_sharp_block(monkeypatch):
    monkeypatch.delenv("NCAAM_GATE_LIVE_TOTALS", raising=False)
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    monkeypatch.delenv("NCAAM_TOPDOWN_SPREAD_ENABLE", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990300", "home_team": "Home Fav", "away_team": "Away Dog"}

    # DraftKings offers Home -6.5 (-110) vs Pinnacle -8.0 (-110) (+1.5 pt sharp edge)
    # and DraftKings offers UNDER 146.5 (-108) vs Pinnacle 144.5 (-110) (+2.0 pt sharp edge)
    snap = {
        "spread_home": -8.0,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 144.5,
        "_quote_as_of": jan_dt,
        "_sharp_spread_book": "Pinnacle",
        "_sharp_spread_home": -8.0,
        "_sharp_total_book": "Pinnacle",
        "_sharp_total": 144.5,
        "_best_spread_home": {"line_value": -8.0, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 8.0, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_best_total_over": {"line_value": 144.5, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_best_total_under": {"line_value": 144.5, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "HOME", "book": "Pinnacle", "line_value": -8.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "Pinnacle", "line_value": 8.0, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "DraftKings", "line_value": -6.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "OVER", "book": "Pinnacle", "line_value": 144.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "UNDER", "book": "Pinnacle", "line_value": 144.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "UNDER", "book": "DraftKings", "line_value": 146.5, "price": -108, "captured_at": jan_dt},
        ],
    }
    recs = model._generate_recommendations(
        mu_s=-7.5,  # model within 1.5 pt non-veto of Home -6.5
        sig_s=10.5,
        mu_t=145.5,  # model within 2.5 pt non-veto of Under 146.5
        sig_t=15.0,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Home"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 2, "agree_count_total": 2},
    )
    sp_home = [r for r in recs if r["market"] == "SPREAD" and r["side"] == "home"]
    tot_under = [r for r in recs if r["market"] == "TOTAL" and r["side"] == "under"]
    assert len(sp_home) == 1
    assert sp_home[0].get("top_down_edge") is True
    assert sp_home[0].get("risk_tier") == "CORE"
    assert len(tot_under) == 1
    assert tot_under[0].get("top_down_edge") is True
    assert tot_under[0].get("risk_tier") == "CORE"

    # Tightened contra-sharp block: sharp_edge_pts <= -0.5 must be rejected
    contra_rec = {
        "market": "SPREAD",
        "side": "away",
        "ev": 0.055,
        "edge_points": 2.0,
        "win_prob_lb10": 0.53,
        "sharp_edge_pts": -0.5,
        "movement_tags": [],
        "_agree_count": 3,
    }
    assert model._passes_publish_gates(contra_rec, -4.5, True) is False


def test_line_shopping_requires_earned_ev_and_does_not_invent_backtest_results(monkeypatch):
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_get_archetype_stats", lambda _: {"n": 0, "mean": 0, "sd": 0})
    monkeypatch.setattr(model, "_calibrate_win_prob", lambda p, **kw: p)
    now = datetime.now(timezone.utc)

    def quote(market, book, side, line):
        return dict(market_type=market, book=book, side=side, line_value=line, price=-110, captured_at=now)

    for spread_sigma, total_sigma, eligible in [(14, 22, False), (10, 10, True)]:
        raw = [quote("SPREAD", "Pinnacle", "AWAY", 8), quote("SPREAD", "Pinnacle", "HOME", -8),
               quote("TOTAL", "Pinnacle", "OVER", 145), quote("TOTAL", "Pinnacle", "UNDER", 145)]
        dog = quote("SPREAD", "DraftKings", "AWAY", 9)
        under = quote("TOTAL", "DraftKings", "UNDER", 146.5)
        snap = dict(spread_home=-8, total=145, _quote_as_of=now, _sharp_spread_home=-8,
                    _sharp_total=145, _best_spread_away=dog, _best_total_under=under,
                    _raw_snaps=[*raw, dog, under, {**dog, "book":"BetRivers", "price":110},
                                {**under, "book":"Caesars", "price":110}])
        recs = model._generate_recommendations(
            mu_s=-8, sig_s=spread_sigma, mu_t=145, sig_t=total_sigma, snap=snap,
            event={"id":"regression","home_team":"Home","away_team":"Away"}, torvik_view={"lean":"Home"},
            model_ctx={"game_month":12,"min_rec_games":10,"agree_count":2,"agree_count_total":2},
        )
        topdown = [r for r in recs if r.get("top_down_edge")]
        assert {r["market"] for r in topdown} == ({"SPREAD", "TOTAL"} if eligible else set())
        for rec in topdown:
            assert rec["book"] == "DraftKings"
            assert rec["archetype"] == {"key": "top_down_" + rec["market"].lower()}
            expected = model._calculate_ev(rec["win_prob"], rec["price"], model._push_probability(rec["line"]))
            assert abs(rec["top_down_ev"] - expected) < 0.0011  # probability displayed to three decimals
            assert rec["ev"] >= rec["ev_cutoff"] == 0.02


def test_305_sharp_total_guard_td_spread_volume_and_smart_risk_top6(monkeypatch):
    monkeypatch.delenv("NCAAM_GATE_LIVE_TOTALS", raising=False)
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990305", "home_team": "Home Team", "away_team": "Away Team"}

    # 1. LowVig-only total edge (+2.0 pts) is rejected by top-down Total shopping (requires Pinnacle/Circa),
    # and Pinnacle total where our model disagrees (mu_t=148.0 OVER vs DraftKings UNDER 146.5) is also rejected.
    lowvig_snap = {
        "spread_home": -5.0,
        "total": 144.5,
        "_quote_as_of": jan_dt,
        "_sharp_total_book": "LowVig",
        "_sharp_total": 144.5,
        "_best_total_over": {"line_value": 144.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_total_under": {"line_value": 146.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "TOTAL", "side": "OVER", "book": "LowVig", "line_value": 144.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "UNDER", "book": "LowVig", "line_value": 144.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "UNDER", "book": "DraftKings", "line_value": 146.5, "price": -110, "captured_at": jan_dt},
        ],
    }
    recs_lv = model._generate_recommendations(
        mu_s=-5.0, sig_s=10.5, mu_t=145.5, sig_t=15.0,
        snap=lowvig_snap, event=ev, torvik_view={"lean": "Home"},
        model_ctx={"game_month": 1, "min_rec_games": 15, "agree_count": 2, "agree_count_total": 2, "td_sigma_spread": 10.5},
    )
    assert not any(r["market"] == "TOTAL" and r.get("top_down_edge") for r in recs_lv)

    pin_snap = {
        **lowvig_snap,
        "_sharp_total_book": "Pinnacle",
        "_raw_snaps": [
            {"market_type": "TOTAL", "side": "OVER", "book": "Pinnacle", "line_value": 144.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "UNDER", "book": "Pinnacle", "line_value": 144.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "UNDER", "book": "DraftKings", "line_value": 146.5, "price": -110, "captured_at": jan_dt},
        ],
    }
    recs_disagree = model._generate_recommendations(
        mu_s=-5.0, sig_s=10.5, mu_t=148.0, sig_t=15.0,  # model projects OVER 146.5 -> vetoes UNDER
        snap=pin_snap, event=ev, torvik_view={"lean": "Home"},
        model_ctx={"game_month": 1, "min_rec_games": 15, "agree_count": 2, "agree_count_total": 2, "td_sigma_spread": 10.5},
    )
    assert not any(r["market"] == "TOTAL" and r.get("top_down_edge") for r in recs_disagree)

    recs_agree = model._generate_recommendations(
        mu_s=-5.0, sig_s=10.5, mu_t=145.5, sig_t=15.0,  # model <= 146.5 -> agrees with UNDER
        snap=pin_snap, event=ev, torvik_view={"lean": "Home"},
        model_ctx={"game_month": 1, "min_rec_games": 15, "agree_count": 2, "agree_count_total": 2, "td_sigma_spread": 10.5},
    )
    assert any(r["market"] == "TOTAL" and r.get("top_down_edge") and r["side"] == "under" for r in recs_agree)

    # 2. +1.0 pt TOTAL sharp edge does NOT slash Total EV hurdle down to 3.0%
    tot_1pt = {
        "market": "TOTAL",
        "side": "under",
        "ev": 0.032,
        "edge_points": 1.8,
        "win_prob_lb10": 0.525,
        "sharp_edge_pts": 1.0,
        "movement_tags": [],
        "_agree_count_total": 2,
    }
    assert model._passes_publish_gates(tot_1pt, None, True) is False

    # 3. +1.0 pt DK spread clears 2.0% EV via calibrated td_sigma_spread=10.5 even when rating sig_s=12.5
    sp_snap = {
        "spread_home": -6.5,
        "total": 144.0,
        "_quote_as_of": jan_dt,
        "_sharp_spread_book": "Pinnacle",
        "_sharp_spread_home": -6.5,
        "_best_spread_home": {"line_value": -5.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 6.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "HOME", "book": "Pinnacle", "line_value": -6.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "Pinnacle", "line_value": 6.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "DraftKings", "line_value": -5.5, "price": -110, "captured_at": jan_dt},
        ],
    }
    recs_sp = model._generate_recommendations(
        mu_s=-6.5, sig_s=12.5, mu_t=144.0, sig_t=15.0,
        snap=sp_snap, event=ev, torvik_view={"lean": "Home"},
        model_ctx={"game_month": 12, "min_rec_games": 8, "agree_count": 2, "agree_count_total": 2, "td_sigma_spread": 10.5},
    )
    sp_home = [r for r in recs_sp if r["market"] == "SPREAD" and r["side"] == "home"]
    assert len(sp_home) == 1
    assert sp_home[0].get("top_down_edge") is True
    assert sp_home[0]["ev"] >= 0.02

    # 4. Unconfirmed SMART_RISK (no sharp backing tags / top_down_edge) gets top6_eligible=False in analyze()
    model.torvik_service = MagicMock()
    model.torvik_service.get_projection.return_value = {"margin": 0.5, "official_margin": 0.5, "total": 150.0, "lean": "Home"}
    model.torvik_service.get_matchup_team_stats.return_value = {
        "game_tempo": 68.0,
        "home": {"luck": 0.0, "continuity": 0.70, "record": "6-2"},
        "away": {"luck": 0.0, "continuity": 0.70, "record": "6-2"},
    }
    model.kenpom_client = MagicMock()
    model.kenpom_client.calculate_kenpom_adjustment.return_value = {"spread_adj": 0.5, "fair_margin": 0.5, "fair_total": 150.0, "summary": "KP"}
    model.kenpom_client.get_team_player_agg.return_value = None
    model.kenpom_client.get_team_rating.return_value = None
    model.kenpom_client.get_home_court.return_value = None
    model.kenpom_client.get_player_stats_for_team.return_value = []
    model.haslametrics_client = MagicMock()
    model.haslametrics_client.calculate_projection.return_value = {"available": True, "margin": 0.5, "total": 150.0}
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
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda t, ev_arg: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)
    sr_snap = {
        "spread_home": -3.5,
        "spread_price_home": -110,
        "total": 150.0,
        "_quote_as_of": jan_dt,
        "_best_spread_home": {"line_value": -3.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 4.2, "price": -105, "book": "DraftKings", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "AWAY", "book": "DraftKings", "line_value": 4.2, "price": -105, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "DraftKings", "line_value": -4.2, "price": -115, "captured_at": jan_dt},
        ],
    }
    monkeypatch.setattr(model, "_generate_recommendations", lambda *a, **kw: [{
        "market": "SPREAD", "side": "away", "line": 2.5, "price": -106,
        "prob": 0.539, "win_prob": 0.539, "win_prob_lb10": 0.513, "win_prob_ub90": 0.566,
        "ev": 0.048, "kelly": 0.01, "book": "DraftKings", "edge_points": 1.8,
        "is_smart_risk": True, "risk_tier": "SMART_RISK", "movement_tags": ["smart_risk_high_return"],
    }])
    res_sr = model.analyze("action:ncaam:990306", event_context={**ev, "start_time": jan_dt}, market_snapshot=sr_snap, persist=False)
    assert res_sr["recommendations"][0]["risk_tier"] == "SMART_RISK"
    assert res_sr["recommendations"][0]["top6_eligible"] is False


def test_305_topdown_spread_not_penalized_for_book_disagreement(monkeypatch):
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990307", "home_team": "North Dakota State Bison", "away_team": "UC Davis Aggies"}

    # +1.0 pt line-shopping spread (+5.5 -110 vs consensus +4.5) earns ~+2.3% EV;
    # 1.0 pt spread_disagreement across books must NOT subtract -0.5% EV on a top_down_edge play.
    snap = {
        "spread_home": -4.5,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 141.5,
        "_quote_as_of": jan_dt,
        "_market_consensus": {"spread_disagreement": 1.0},
        "_best_spread_home": {"line_value": -4.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 5.5, "price": -110, "book": "FanDuel", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "AWAY", "book": "DraftKings", "line_value": 4.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "DraftKings", "line_value": -4.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "BetMGM", "line_value": 4.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "BetMGM", "line_value": -4.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "FanDuel", "line_value": 5.5, "price": -110, "captured_at": jan_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "FanDuel", "line_value": -5.5, "price": -110, "captured_at": jan_dt},
        ],
    }
    recs = model._generate_recommendations(
        mu_s=-4.6,
        sig_s=11.5,
        mu_t=142.8,
        sig_t=15.0,
        snap=snap,
        event=ev,
        torvik_view={"lean": "Away"},
        relax_gates=False,
        model_ctx={
            "game_month": 12,
            "min_rec_games": 8,
            "agree_count": 2,
            "agree_count_total": 3,
            "td_sigma_spread": 10.5,
        },
    )
    sp = [r for r in recs if r["market"] == "SPREAD" and r["side"] == "away"]
    assert len(sp) == 1
    assert sp[0]["top_down_edge"] is True
    assert sp[0]["risk_tier"] == "CORE"
    assert sp[0]["ev_penalty"] == 0.0
    assert sp[0]["ev"] >= 0.02


def test_306_contra_sharp_heavy_handle_big_dog_steam_smart_risk_venue_bias_and_ttl(monkeypatch):
    from contextlib import contextmanager
    import time
    from src.models.odds_client import OddsAPIClient
    from src.services import ncaam_publisher
    from src.utils.bet_timing import compute_bet_timing
    from src.utils.model_performance import compute_top6_quality_score

    monkeypatch.delenv("NCAAM_ALLOW_SMART_RISK_TOP6", raising=False)
    monkeypatch.delenv("NCAAM_HOME_VENUE_BIAS_Z", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    monkeypatch.setattr(model, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)

    # 1. Heavy-handle SHARP_MONEY consensus (82% money / 68% bets) triggers contra_sharp_money
    annotated = model._apply_split_and_injury_signals(
        [
            {
                "market": "SPREAD",
                "side": "away",
                "line": 14.5,
                "win_prob": 0.547,
                "win_prob_lb10": 0.525,
                "price": -110,
                "ev": 0.044,
                "confidence": "Medium",
                "confidence_tier": "MEDIUM",
                "confidence_0_100": 56,
                "movement_tags": [],
            }
        ],
        action_splits={
            "SPREAD": {
                "AWAY": {"bet_pct": 32.0, "handle_pct": 18.0, "sharp_indicator": None},
                "HOME": {"bet_pct": 68.0, "handle_pct": 82.0, "sharp_indicator": "SHARP_MONEY"},
            }
        },
        injury_context={"has_injuries": False},
        relax_gates=True,
    )
    assert len(annotated) == 1
    assert "contra_sharp_money" in (annotated[0].get("movement_tags") or [])
    assert annotated[0]["ev"] < 0.044

    # 2. Double-digit underdog (+21.5) fading live steam (-3.0 toward home fav) blocked unless sharp-verified;
    #    competitive dog (+6.5) with lagging book passes normally.
    big_dog_retail = {
        "market": "SPREAD",
        "side": "away",
        "line": 21.5,
        "price": -110,
        "ev": 0.032,
        "win_prob": 0.541,
        "win_prob_lb10": 0.528,
        "edge_points": 2.0,
        "top_down_edge": True,
        "top_down_verified_sharp": False,
        "_spread_move_home": -3.0,
        "movement_tags": ["lagging_book_edge", "top_down_spread_edge"],
        "_is_early_season": False,
        "_min_rec_games": 10,
        "_agree_count": 2,
    }
    assert model._passes_publish_gates(dict(big_dog_retail), market_line_home=-22.5, torvik_ok=True) is False
    big_dog_sharp = {**big_dog_retail, "top_down_verified_sharp": True, "sharp_book": "Pinnacle", "sharp_edge_pts": 1.0}
    assert model._passes_publish_gates(dict(big_dog_sharp), market_line_home=-22.5, torvik_ok=True) is True
    comp_dog = {**big_dog_retail, "line": 6.5}
    assert model._passes_publish_gates(dict(comp_dog), market_line_home=-7.5, torvik_ok=True) is True

    # 3. SMART_RISK receives top6_eligible=False even with sharp_backing, and publish_slate excludes it
    model.torvik_service = MagicMock()
    model.torvik_service.get_projection.return_value = {"margin": 0.5, "official_margin": 0.5, "total": 150.0, "lean": "Home"}
    model.torvik_service.get_matchup_team_stats.return_value = {
        "game_tempo": 68.0,
        "home": {"luck": 0.0, "continuity": 0.70, "record": "10-2"},
        "away": {"luck": 0.0, "continuity": 0.70, "record": "10-2"},
    }
    model.kenpom_client = MagicMock()
    model.kenpom_client.calculate_kenpom_adjustment.return_value = {"spread_adj": 0.5, "fair_margin": 0.5, "fair_total": 150.0, "summary": "KP"}
    model.kenpom_client.get_team_player_agg.return_value = None
    model.kenpom_client.get_team_rating.return_value = None
    model.kenpom_client.get_home_court.return_value = None
    model.kenpom_client.get_player_stats_for_team.return_value = []
    model.haslametrics_client = MagicMock()
    model.haslametrics_client.calculate_projection.return_value = {"available": True, "margin": 0.5, "total": 150.0}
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
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda t, ev_arg: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)
    sr_snap = {
        "spread_home": -3.5,
        "spread_price_home": -110,
        "total": 153.5,
        "_quote_as_of": jan_dt,
        "_best_total_under": {"line_value": 153.5, "price": -105, "book": "FanDuel", "captured_at": jan_dt},
        "_raw_snaps": [
            {"market_type": "TOTAL", "side": "UNDER", "book": "FanDuel", "line_value": 153.5, "price": -105, "captured_at": jan_dt},
            {"market_type": "TOTAL", "side": "OVER", "book": "FanDuel", "line_value": 153.5, "price": -115, "captured_at": jan_dt},
        ],
    }
    monkeypatch.setattr(model, "_generate_recommendations", lambda *a, **kw: [{
        "market": "TOTAL", "side": "under", "line": 153.5, "price": -105,
        "prob": 0.539, "win_prob": 0.539, "win_prob_lb10": 0.515, "win_prob_ub90": 0.563,
        "ev": 0.052, "kelly": 0.013, "book": "FanDuel", "edge_points": 2.0,
        "is_smart_risk": True, "risk_tier": "SMART_RISK", "movement_tags": ["sharp_backing", "smart_risk_high_return"],
    }])
    res_sr = model.analyze(
        "action:ncaam:990308",
        event_context={"id": "action:ncaam:990308", "home_team": "Cincinnati Bearcats", "away_team": "Xavier Musketeers", "start_time": jan_dt},
        market_snapshot=sr_snap,
        persist=False,
    )
    assert res_sr["recommendations"][0]["top6_eligible"] is False

    # Publisher also rejects legacy SMART_RISK rows without top6_eligible=False explicitly set
    now_utc = datetime.now(timezone.utc)
    fake_rows = [
        {
            "event_id": "evt_sr",
            "is_actionable": True,
            "reason": None,
            "rec_json": {"prediction_id": "p_sr", "side": "under", "ev": 0.06, "is_smart_risk": True, "risk_tier": "SMART_RISK"},
            "computed_at": now_utc - timedelta(minutes=5),
            "model_version": NCAAMMarketFirstModelV2.VERSION,
            "start_time": now_utc + timedelta(hours=5),
            "home_team": "Cincinnati",
            "away_team": "Xavier",
            "id": "p_sr",
            "market_type": "TOTAL",
            "selection": "UNDER 153.5",
            "bet_line": 153.5,
            "bet_price": -105,
            "book": "FanDuel",
            "captured_at": now_utc - timedelta(minutes=2),
            "current_price": -105,
            "current_line": 153.5,
            "opposite_price": -115,
            "opposite_line": 153.5,
            "opposite_at": now_utc - timedelta(minutes=2),
        },
        {
            "event_id": "evt_core",
            "is_actionable": True,
            "reason": None,
            "rec_json": {"prediction_id": "p_core", "side": "home", "ev": 0.04, "is_smart_risk": False, "risk_tier": "CORE"},
            "computed_at": now_utc - timedelta(minutes=5),
            "model_version": NCAAMMarketFirstModelV2.VERSION,
            "start_time": now_utc + timedelta(hours=5),
            "home_team": "Duke",
            "away_team": "Wake Forest",
            "id": "p_core",
            "market_type": "SPREAD",
            "selection": "Duke -4.5",
            "bet_line": -4.5,
            "bet_price": -110,
            "book": "DraftKings",
            "captured_at": now_utc - timedelta(minutes=2),
            "current_price": -110,
            "current_line": -4.5,
            "opposite_price": -110,
            "opposite_line": 4.5,
            "opposite_at": now_utc - timedelta(minutes=2),
        },
    ]

    class _FakeCur:
        def __init__(self, rows):
            self._rows = rows
        def fetchone(self):
            return self._rows[0] if self._rows else None
        def fetchall(self):
            return list(self._rows)

    class _FakeConn:
        def commit(self):
            pass

    def _fake_exec(conn, sql, params=None):
        q = " ".join(sql.split()).lower()
        if "to_char" in q or ")::date::text" in q:
            return _FakeCur([("2027-01-15",)])
        if "from recommended_slates" in q:
            return _FakeCur([])
        if "from daily_top_picks" in q:
            return _FakeCur(fake_rows)
        if "select clock_timestamp()" in q:
            return _FakeCur([(now_utc,)])
        return _FakeCur([])

    @contextmanager
    def _fake_conn_ctx():
        yield _FakeConn()

    monkeypatch.setattr(ncaam_publisher, "ensure_recommended_slates_tables", lambda: None)
    monkeypatch.setattr(ncaam_publisher, "get_db_connection", _fake_conn_ctx)
    monkeypatch.setattr(ncaam_publisher, "_exec", _fake_exec)
    monkeypatch.setattr(ncaam_publisher, "_slate_items", lambda c, sid: [])
    pub_res = ncaam_publisher.publish_slate("2027-01-15")
    prov_ids = [p["event_id"] for p in (pub_res.get("provisional") or [])]
    assert prov_ids == ["evt_core"]

    # 4. Venue-aware home-court calibration reduces home cover prob on true home games vs neutral site
    model_venue = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model_venue, "_load_winprob_calibration", lambda: {"points": []})
    common_snap = {
        "spread_home": -4.5,
        "spread_price_home": -110,
        "total": 144.0,
        "_quote_as_of": jan_dt,
        "_best_spread_home": {"line_value": -4.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 4.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
    }
    home_recs = model_venue._generate_recommendations(
        mu_s=-6.5, sig_s=11.0, mu_t=144.0, sig_t=15.0, snap=common_snap,
        event={"id": "e_home", "home_team": "Duke", "away_team": "UNC"},
        torvik_view={"lean": "Home"}, relax_gates=True,
        model_ctx={"is_neutral": False, "agree_count": 3},
    )
    neut_recs = model_venue._generate_recommendations(
        mu_s=-6.5, sig_s=11.0, mu_t=144.0, sig_t=15.0, snap=common_snap,
        event={"id": "e_neut", "home_team": "Duke", "away_team": "UNC"},
        torvik_view={"lean": "Home"}, relax_gates=True,
        model_ctx={"is_neutral": True, "agree_count": 3},
    )
    home_sp = next(r for r in home_recs if r["market"] == "SPREAD")
    neut_sp = next(r for r in neut_recs if r["market"] == "SPREAD")
    assert home_sp["side"] == "home" and neut_sp["side"] == "home"
    assert home_sp["raw_win_prob"] < neut_sp["raw_win_prob"]

    # 5. OddsAPIClient default peak TTL is 5400s (so 3600s cache stays cache_fresh)
    monkeypatch.setenv("REQUIRE_DATABASE", "0")
    monkeypatch.delenv("ODDS_API_PEAK_TTL_SECONDS", raising=False)
    oac = OddsAPIClient()
    monkeypatch.setattr(oac, "_active_ncaam_tip_window", lambda horizon_hours=10: (5, 120.0))
    monkeypatch.setattr(oac, "_read_cache_entry", lambda k: ([{"id": "g1"}], time.time() - 3600.0))
    sharp_res = oac.fetch_ncaam_sharp_odds_budgeted()
    assert sharp_res["status"] == "cache_fresh"
    assert sharp_res["ttl_seconds"] == 5400

    # 6. compute_top6_quality_score ranks higher calibrated cover probability higher at equal EV
    low_cov = {"market_type": "SPREAD", "side": "home", "bet_line": -4.5, "ev_per_unit": 0.04, "win_prob": 0.535, "win_prob_lb10": 0.521}
    high_cov = {"market_type": "SPREAD", "side": "home", "bet_line": -4.5, "ev_per_unit": 0.04, "win_prob": 0.575, "win_prob_lb10": 0.545}
    assert compute_top6_quality_score(high_cov) > compute_top6_quality_score(low_cov)

    # 7. Retail-lag timing guidance does not falsely claim sharp-book edge when sharp_book is absent
    lag_timing = compute_bet_timing(
        {"bet_type": "SPREAD", "book": "DraftKings", "selection": "Queens -7.5", "movement_tags": ["lagging_book_edge"]},
        start_time=now_utc + timedelta(hours=2),
        now_utc=now_utc,
    )
    assert "lagging behind market consensus" in lag_timing["reason"]
    assert "sharp books" not in lag_timing["reason"]


def test_307_fav_compression_total_script_td_sigma_adaptive_and_conv0_guards(monkeypatch):
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    monkeypatch.delenv("NCAAM_GATE_LIVE_TOTALS", raising=False)

    def _build_model(
        *,
        torvik_margin: float,
        kp_margin: float,
        adaptive_adj: dict | None = None,
    ) -> NCAAMMarketFirstModelV2:
        m = NCAAMMarketFirstModelV2()
        m.torvik_service = MagicMock()
        m.torvik_service.get_projection.return_value = {
            "margin": torvik_margin,
            "official_margin": torvik_margin,
            "total": 145.0,
            "lean": "Home" if torvik_margin >= 0 else "Away",
        }
        m.torvik_service.get_matchup_team_stats.return_value = {
            "game_tempo": 68.0,
            "home": {"luck": 0.0, "continuity": 0.65, "record": "6-2"},
            "away": {"luck": 0.0, "continuity": 0.65, "record": "6-2"},
        }
        m.kenpom_client = MagicMock()
        m.kenpom_client.calculate_kenpom_adjustment.return_value = {
            "spread_adj": kp_margin,
            "fair_margin": kp_margin,
            "fair_total": 145.0,
            "total_adj": 0.0,
            "summary": "KP",
        }
        m.kenpom_client.get_team_player_agg.return_value = None
        m.kenpom_client.get_team_rating.return_value = None
        m.kenpom_client.get_home_court.return_value = None
        m.kenpom_client.get_player_stats_for_team.return_value = []
        m.haslametrics_client = MagicMock()
        m.haslametrics_client.calculate_projection.return_value = {"available": False}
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
        monkeypatch.setattr(m, "_load_adaptive_learning", lambda: {"learned_adjustments": adaptive_adj or {}})
        monkeypatch.setattr(m, "_get_archetype_stats", lambda key: {"n": 80, "mean": 0.04, "sd": 0.10})
        monkeypatch.setattr(m, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
        monkeypatch.setattr(m, "_calculate_situational_spots", lambda t, ev_arg: 0.0)
        monkeypatch.setattr(m, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)
        return m

    dec_dt = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "evt_307", "home_team": "Home", "away_team": "Away", "start_time": dec_dt}

    # 1. Early-season favorite compression de-biasing on 12+ pt mismatches:
    # Market -18.5 vs compressed ratings (+13.5 margin -> -13.5 spread) pulls toward market (-18.5),
    # while ratings favoring the favorite (+22.0 -> -22.0) stay untouched (fav_compression_adj == 0.0).
    res_comp = _build_model(torvik_margin=13.5, kp_margin=13.5).analyze(
        "evt_307",
        event_context=ev,
        market_snapshot={"spread_home": -18.5, "spread_price_home": -110, "total": 145.0, "_quote_as_of": dec_dt},
        relax_gates=True,
        persist=False,
    )
    assert res_comp["debug"]["fav_compression_adj"] < 0.0
    assert res_comp["debug"]["mu_spread_final"] < -17.5

    res_fav_lean = _build_model(torvik_margin=22.0, kp_margin=22.0).analyze(
        "evt_307",
        event_context=ev,
        market_snapshot={"spread_home": -18.5, "spread_price_home": -110, "total": 145.0, "_quote_as_of": dec_dt},
        relax_gates=True,
        persist=False,
    )
    assert res_fav_lean["debug"]["fav_compression_adj"] == 0.0

    # 2 & 3. Game-script total physics, blowout_total_sigma_add, and calibrated td_sigma_spread:
    res_close = _build_model(torvik_margin=2.5, kp_margin=2.5).analyze(
        "evt_307",
        event_context=ev,
        market_snapshot={"spread_home": -2.5, "spread_price_home": -110, "total": 145.0, "_quote_as_of": dec_dt},
        relax_gates=True,
        persist=False,
    )
    res_blow = _build_model(
        torvik_margin=22.0,
        kp_margin=22.0,
        adaptive_adj={"spread_sigma_scale": 1.08},
    ).analyze(
        "evt_307",
        event_context=ev,
        market_snapshot={"spread_home": -22.0, "spread_price_home": -110, "total": 145.0, "_quote_as_of": dec_dt},
        relax_gates=True,
        persist=False,
    )
    assert res_close["debug"]["total_script_adj"] == 0.0
    assert res_close["debug"]["blowout_total_sigma_add"] == 0.0
    assert res_blow["debug"]["total_script_adj"] == -1.12
    assert res_blow["debug"]["blowout_total_sigma_add"] == 2.0
    assert res_blow["debug"]["sigma_total"] > res_close["debug"]["sigma_total"] + 1.5
    assert res_blow["debug"]["td_sigma_spread"] > res_close["debug"]["td_sigma_spread"] + 2.5

    # 4. Top-down quality + calibrated blowout td_sigma + heavy vig + adaptive learning + NO 15-pt exclusion ban:
    gate_model = _build_model(torvik_margin=18.5, kp_margin=18.5)
    snap_big_thin = {
        "spread_home": -18.5,
        "spread_price_home": -110,
        "spread_price_away": -110,
        "total": 145.0,
        "_quote_as_of": dec_dt,
        "_sharp_spread_book": "Pinnacle",
        "_sharp_spread_home": -18.5,
        "_best_spread_home": {"line_value": -17.5, "price": -110, "book": "DraftKings", "captured_at": dec_dt},
        "_best_spread_away": {"line_value": 18.5, "price": -110, "book": "DraftKings", "captured_at": dec_dt},
        "_raw_snaps": [
            {"market_type": "SPREAD", "side": "HOME", "book": "Pinnacle", "line_value": -18.5, "price": -110, "captured_at": dec_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "Pinnacle", "line_value": 18.5, "price": -110, "captured_at": dec_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "DraftKings", "line_value": -17.5, "price": -110, "captured_at": dec_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "DraftKings", "line_value": 17.5, "price": -110, "captured_at": dec_dt},
            {"market_type": "SPREAD", "side": "HOME", "book": "FanDuel", "line_value": -18.5, "price": -110, "captured_at": dec_dt},
            {"market_type": "SPREAD", "side": "AWAY", "book": "FanDuel", "line_value": 18.5, "price": -110, "captured_at": dec_dt},
        ],
    }
    # Thin +1.0-pt discrepancy (-17.5 vs Pinnacle -18.5) on high-variance -18.5 game (td_sigma_spread=12.5)
    # yields only +1.54% EV (< 2.0%), so calibrated td_sigma_spread blocks it as a phantom edge!
    recs_big_thin = gate_model._generate_recommendations(
        mu_s=-18.5, sig_s=12.5, mu_t=145.0, sig_t=16.5, snap=snap_big_thin, event=ev,
        torvik_view={"lean": "Home"}, relax_gates=False,
        model_ctx={"game_month": 12, "min_rec_games": 8, "agree_count": 2, "agree_count_total": 0, "td_sigma_spread": 12.5},
    )
    assert not any(r["market"] == "SPREAD" and r.get("top_down_edge") for r in recs_big_thin)

    # Genuine +1.5-pt edge (-17.0 vs Pinnacle -18.5 @ -110, ~+4.5% EV) with aligned fair line (-18.5) STILL qualifies!
    snap_big_real = {
        **snap_big_thin,
        "_best_spread_home": {"line_value": -17.0, "price": -110, "book": "DraftKings", "captured_at": dec_dt},
        "_raw_snaps": [
            {"**": None, **s, "line_value": -17.0} if (s["book"] == "DraftKings" and s["side"] == "HOME") else s
            for s in snap_big_thin["_raw_snaps"]
        ],
    }
    snap_big_real["_raw_snaps"] = [
        {k: v for k, v in s.items() if k != "**"} for s in snap_big_real["_raw_snaps"]
    ]
    recs_big_pass = gate_model._generate_recommendations(
        mu_s=-18.5, sig_s=12.5, mu_t=145.0, sig_t=16.5, snap=snap_big_real, event=ev,
        torvik_view={"lean": "Home"}, relax_gates=False,
        model_ctx={"game_month": 12, "min_rec_games": 8, "agree_count": 2, "agree_count_total": 0, "td_sigma_spread": 12.5},
    )
    assert any(r["market"] == "SPREAD" and r["side"] == "home" and r["top_down_edge"] for r in recs_big_pass)

    # Model disagreeing (-16.5 vs -17.0 -> -0.5 < 0.0 on 12+ pt spread) blocks top-down on 18.5
    recs_big_disagree = gate_model._generate_recommendations(
        mu_s=-16.5, sig_s=12.5, mu_t=145.0, sig_t=16.5, snap=snap_big_real, event=ev,
        torvik_view={"lean": "Home"}, relax_gates=False,
        model_ctx={"game_month": 12, "min_rec_games": 8, "agree_count": 2, "agree_count_total": 0, "td_sigma_spread": 12.5},
    )
    assert not any(r.get("top_down_edge") for r in recs_big_disagree)

    # Retail-only lag (no Pinnacle/Circa) on 18.5 spread is rejected
    snap_big_retail_only = {
        **snap_big_real,
        "_sharp_spread_book": None,
        "_sharp_spread_home": None,
        "_raw_snaps": [s for s in snap_big_real["_raw_snaps"] if s["book"] != "Pinnacle"],
    }
    recs_big_retail = gate_model._generate_recommendations(
        mu_s=-18.5, sig_s=12.5, mu_t=145.0, sig_t=16.5, snap=snap_big_retail_only, event=ev,
        torvik_view={"lean": "Home"}, relax_gates=False,
        model_ctx={"game_month": 12, "min_rec_games": 8, "agree_count": 2, "agree_count_total": 0, "td_sigma_spread": 12.5},
    )
    assert not any(r.get("top_down_edge") for r in recs_big_retail)

    # Heavy vig (-120) requires >= 3.0% EV, and adaptive learning raises top_down cutoff
    monkeypatch.setattr(
        gate_model,
        "_load_adaptive_learning",
        lambda: {"learned_adjustments": {"spread_role_ev_bump": {"home_fav": 0.015}}},
    )
    td_heavy_vig = {
        "market": "SPREAD", "side": "home", "line": -15.5, "price": -120,
        "ev": 0.024, "edge_points": 1.0, "win_prob_lb10": 0.54,
        "top_down_edge": True, "top_down_verified_sharp": True, "sharp_edge_pts": 1.0,
    }
    assert gate_model._passes_publish_gates(dict(td_heavy_vig), market_line_home=-16.5, torvik_ok=True) is False
    td_adaptive_fail = {**td_heavy_vig, "price": -110, "ev": 0.025}  # cutoff = 0.020 + 0.0075 = 0.0275
    assert gate_model._passes_publish_gates(dict(td_adaptive_fail), market_line_home=-16.5, torvik_ok=True) is False
    td_adaptive_pass = {**td_adaptive_fail, "ev": 0.031}
    assert gate_model._passes_publish_gates(td_adaptive_pass, market_line_home=-16.5, torvik_ok=True) is True
    assert td_adaptive_pass["ev_cutoff"] == 0.0275

    # 5. Proportional sharp_edge_pts & conv == 0 guard (NJIT +25.5 @ -114 with sharp_edge_pts=1.0 blocked)
    njit_trap = {
        "market": "SPREAD", "side": "away", "line": 25.5, "price": -114,
        "ev": 0.048, "edge_points": 2.0, "win_prob_lb10": 0.535,
        "_agree_count": 0, "sharp_edge_pts": 1.0, "movement_tags": ["sharp_price_edge"],
    }
    assert gate_model._passes_publish_gates(dict(njit_trap), market_line_home=-25.5, torvik_ok=True) is False
    njit_strong_sharp = {**njit_trap, "price": -110, "sharp_edge_pts": 1.5}
    assert gate_model._passes_publish_gates(dict(njit_strong_sharp), market_line_home=-25.5, torvik_ok=True) is True


def test_sp1h_uses_binary_calibration_sanity_guard_and_ml_requires_conviction(monkeypatch):
    monkeypatch.setenv("NCAAM_GATE_HOME_FAV", "0")
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_winprob_calibration", lambda: {"points": []})
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    # 1. SPREAD_1H matches _binary_probabilities normalization and rejects steam_block under normal gates
    snap_clean = {
        "spread_home": -2.0,
        "spread_price_home": -110,
        "total": 144.0,
        "_quote_as_of": now_dt,
        "_raw_snaps": [
            {"market_type": "SPREAD_1H", "side": "AWAY", "line_value": 2.5, "price": -108, "book": "DraftKings", "captured_at": now_iso},
        ],
    }
    ev = {"id": "evt_1h_bin", "home_team": "Home", "away_team": "Away"}
    recs_1h = model._generate_recommendations(
        mu_s=1.6, sig_s=10.5, mu_t=144.0, sig_t=14.0,
        snap=snap_clean, event=ev,
        torvik_view={"lean": "Away", "margin": -1.6}, relax_gates=False,
        model_ctx={"game_month": 2, "min_rec_games": 20, "agree_count": 3, "agree_count_total": 3},
    )
    sp1h = [r for r in recs_1h if r["market"] == "SPREAD_1H"]
    assert sp1h
    assert sp1h[0]["win_prob"] == round(model._binary_probabilities(sp1h[0]["raw_win_prob"], False)[0], 3)

    snap_steamed = {
        **snap_clean,
        "_market_consensus": {"spread_move_home": 3.0},  # heavy steam against AWAY
    }
    recs_steamed = model._generate_recommendations(
        mu_s=1.6, sig_s=10.5, mu_t=144.0, sig_t=14.0,
        snap=snap_steamed, event=ev,
        torvik_view={"lean": "Away", "margin": -1.6}, relax_gates=False,
        model_ctx={"game_month": 2, "min_rec_games": 20, "agree_count": 3, "agree_count_total": 3},
    )
    assert not [r for r in recs_steamed if r["market"] == "SPREAD_1H"]

    # 2. ML persistence (10b) skips conv == 0 games while persisting multi-source consensus ML rows
    def _build_ml_model(kp_margin: float) -> NCAAMMarketFirstModelV2:
        m = NCAAMMarketFirstModelV2()
        m.torvik_service = MagicMock()
        m.torvik_service.get_projection.return_value = {"margin": 7.5, "official_margin": 7.5, "total": 144.0, "lean": "Home"}
        m.torvik_service.get_matchup_team_stats.return_value = {
            "game_tempo": 68.0,
            "home": {"luck": 0.0, "continuity": 0.75, "record": "12-4"},
            "away": {"luck": 0.0, "continuity": 0.75, "record": "9-7"},
        }
        m.kenpom_client = MagicMock()
        m.kenpom_client.calculate_kenpom_adjustment.return_value = {"spread_adj": kp_margin, "fair_margin": kp_margin, "fair_total": 144.0, "summary": "KP"}
        m.kenpom_client.get_team_player_agg.return_value = None
        m.kenpom_client.get_team_rating.return_value = None
        m.kenpom_client.get_home_court.return_value = {"hca": 3.5}
        m.kenpom_client.get_player_stats_for_team.return_value = []
        m.haslametrics_client = MagicMock()
        m.haslametrics_client.calculate_projection.return_value = {"available": True, "margin": kp_margin, "total": 144.0}
        m.geo_service = MagicMock()
        m.geo_service.get_altitude_adjustment.return_value = 0.0
        m.geo_service.calculate_distance.return_value = 100.0
        m.injury_service = MagicMock()
        m.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": [], "spread_adj": 0.0, "total_adj": 0.0}
        m.news_service = MagicMock()
        m.news_service.fetch_game_context.return_value = {}
        m.news_service.summarize_impact.return_value = ""
        monkeypatch.setattr(m, "_get_council_verdict", lambda eid: None)
        monkeypatch.setattr(m, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
        monkeypatch.setattr(m, "_load_winprob_calibration", lambda: {"points": []})
        monkeypatch.setattr(m, "_load_adaptive_learning", lambda: {})
        monkeypatch.setattr(m, "_calculate_shooting_regression", lambda t, as_of_date=None: 0.0)
        monkeypatch.setattr(m, "_calculate_situational_spots", lambda t, ev_arg: 0.0)
        monkeypatch.setattr(m, "_calculate_fatigue_penalty", lambda t, eid, gd: 0.0)
        return m

    tip_later = datetime(2027, 2, 10, 23, 0, tzinfo=timezone.utc)
    ev_ml = {"id": "evt_ml_conv", "home_team": "Home", "away_team": "Away", "start_time": tip_later}
    snap_ml = {
        "spread_home": -3.5,
        "spread_price_home": -110,
        "total": 144.0,
        "_quote_as_of": now_dt,
        "_best_moneyline_home": {"price": -125, "book": "DraftKings", "captured_at": now_iso},
        "_best_moneyline_away": {"price": 105, "book": "DraftKings", "captured_at": now_iso},
    }

    persisted_zero = []
    monkeypatch.setattr("src.models.ncaam_market_first_model_v2.insert_model_prediction", lambda doc: persisted_zero.append(doc) or doc.get("id"))
    _build_ml_model(kp_margin=3.5).analyze("evt_ml_conv", event_context=ev_ml, market_snapshot=dict(snap_ml), relax_gates=False, persist=True)
    assert not [d for d in persisted_zero if d.get("market_type") == "MONEYLINE"]

    persisted_ok = []
    monkeypatch.setattr("src.models.ncaam_market_first_model_v2.insert_model_prediction", lambda doc: persisted_ok.append(doc) or doc.get("id"))
    _build_ml_model(kp_margin=7.5).analyze("evt_ml_conv", event_context=ev_ml, market_snapshot=dict(snap_ml), relax_gates=False, persist=True)
    assert [d for d in persisted_ok if d.get("market_type") == "MONEYLINE"]


def test_spread_publish_gate_requires_sharp_non_opposition_and_confirmation():
    m = NCAAMMarketFirstModelV2()
    m._archetype_stats = {}
    m._get_archetype_stats = lambda key: {"n": 80, "mean": 0.04, "sd": 0.10}
    m._load_adaptive_learning = lambda: {}

    base = {
        "market": "SPREAD",
        "side": "AWAY",
        "line": 4.5,
        "price": -110,
        "ev": 0.055,
        "edge_points": 1.8,
        "movement_tags": [],
        "_is_early_season": False,
        "_min_rec_games": 12,
        "_agree_count": 2,
        "_agree_count_total": 2,
    }
    # 1. Trailing sharp book by -0.25 pts is rejected when sharp benchmark exists
    assert m._passes_publish_gates({**base, "sharp_edge_pts": -0.25}, market_line_home=-4.5, torvik_ok=True) is False
    # 2. Matching sharp (0.0) with only 2-model agreement and no sharp edge is rejected
    assert m._passes_publish_gates({**base, "sharp_edge_pts": 0.0}, market_line_home=-4.5, torvik_ok=True) is False
    # 3. Matching sharp (0.0) with 3-model agreement + strong EV (>= ~5.8%) passes
    assert m._passes_publish_gates({**base, "sharp_edge_pts": 0.0, "_agree_count": 3, "ev": 0.060}, market_line_home=-4.5, torvik_ok=True) is True
    # 4. Beating sharp (+0.5) with 2-model agreement passes
    assert m._passes_publish_gates({**base, "sharp_edge_pts": 0.5, "movement_tags": ["sharp_price_edge"], "ev": 0.045}, market_line_home=-4.5, torvik_ok=True) is True

