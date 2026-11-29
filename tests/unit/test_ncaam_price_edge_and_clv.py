"""Unit tests for CLV closing-line capture and top-down price-discrepancy backtest."""

import os
from unittest.mock import MagicMock, patch

os.environ.setdefault("REQUIRE_DATABASE", "0")

from fastapi.testclient import TestClient

from src.services.grading_service import GradingService
from src.services.ncaam_price_edge_backtest import (
    compute_clv_pts,
    compute_ml_clv_pct,
    devig_two_way,
    eval_price_discrepancy,
    grade_bet,
    summarize_bets,
)


def test_devig_and_price_discrepancy_math():
    p_a, p_b = devig_two_way(-110, -110)
    assert abs(p_a - 0.5) < 1e-6
    assert abs(p_b - 0.5) < 1e-6

    p_fav, p_dog = devig_two_way(-200, 170)
    assert abs((p_fav + p_dog) - 1.0) < 1e-6
    assert 0.63 < p_fav < 0.65

    # Spread: retail +4.5 (-105) vs Pinnacle +3.5 (50% fair) -> ~+1.0 pt cushion & +EV
    res_sp = eval_price_discrepancy("SPREAD", "AWAY", 4.5, -105, 3.5, 0.50)
    assert res_sp["line_edge_pts"] == 1.0
    assert res_sp["fair_win_prob"] > 0.53
    assert res_sp["ev_per_unit"] > 0.03

    # Total OVER: retail 142.5 (-110) vs benchmark 144.5 (50%) -> +2.0 pt edge
    res_over = eval_price_discrepancy("TOTAL", "OVER", 142.5, -110, 144.5, 0.50)
    assert res_over["line_edge_pts"] == 2.0
    assert res_over["ev_per_unit"] > 0.04

    # Total UNDER: retail 146.5 (-105) vs benchmark 144.5 (50%) -> +2.0 pt edge
    res_under = eval_price_discrepancy("TOTAL", "UNDER", 146.5, -105, 144.5, 0.50)
    assert res_under["line_edge_pts"] == 2.0
    assert res_under["ev_per_unit"] > 0.05

    # Moneyline: retail +135 vs benchmark fair win prob 0.45 -> EV = 0.45*1.35 - 0.55 = +0.0575
    res_ml = eval_price_discrepancy("MONEYLINE", "AWAY", None, 135, None, 0.45)
    assert abs(res_ml["ev_per_unit"] - 0.0575) < 1e-4


def test_clv_grade_and_summarize_bets():
    assert compute_clv_pts("SPREAD", "AWAY", 5.5, 4.0) == 1.5
    assert compute_clv_pts("SPREAD_1H", "HOME", -2.5, -3.5) == 1.0
    assert compute_clv_pts("TOTAL", "OVER", 141.5, 143.0) == 1.5
    assert compute_clv_pts("TOTAL_1H", "UNDER", 68.5, 67.0) == 1.5
    assert compute_ml_clv_pct(150, 120) > 5.0

    assert grade_bet("SPREAD", "HOME", -3.5, -110, 75, 70) == ("WIN", 0.9091)
    assert grade_bet("SPREAD", "AWAY", 3.5, -110, 75, 70) == ("LOSS", -1.0)
    assert grade_bet("TOTAL", "UNDER", 145.0, -110, 75, 70) == ("PUSH", 0.0)
    assert grade_bet("MONEYLINE", "AWAY", None, 140, 70, 72) == ("WIN", 1.4)

    summary = summarize_bets([
        {
            "event_id": "g1",
            "day_et": "2026-11-20",
            "start_time": "2026-11-20T19:00:00Z",
            "market": "SPREAD",
            "book": "DraftKings",
            "outcome": "WIN",
            "pnl_units": 0.9524,
            "clv_pts": 1.0,
        },
        {
            "event_id": "g2",
            "day_et": "2026-11-21",
            "start_time": "2026-11-21T19:00:00Z",
            "market": "TOTAL",
            "book": "FanDuel",
            "outcome": "LOSS",
            "pnl_units": -1.0,
            "clv_pts": -0.5,
        },
    ])
    assert summary["n_bets"] == 2
    assert summary["wins"] == 1
    assert summary["losses"] == 1
    assert summary["beat_close_pct"] == 50.0
    assert summary["mean_clv_pts"] == 0.25
    assert summary["max_drawdown_units"] == 1.0


def test_grading_clv_sql_includes_1h_and_sharp_fallback():
    svc = GradingService()
    mock_conn = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_conn

    with patch("src.services.grading_service.get_db_connection", return_value=mock_ctx), \
         patch("src.services.grading_service._exec") as mock_exec:
        mock_exec.return_value.rowcount = 4
        updated = svc._compute_clv_for_started_games(max_rows=100, lookback_days=30)

    assert updated == 4
    sql_executed = mock_exec.call_args[0][1]
    assert "m.market_type='MONEYLINE' AND m.close_price IS NULL" in sql_executed
    assert "'SPREAD_1H','TOTAL_1H'" in sql_executed
    assert "odds_snapshot_ml_prob_before_tip" in sql_executed
    assert "odds_snapshot_same_book_before_tip" in sql_executed
    assert "odds_snapshot_sharp_before_tip" in sql_executed
    assert "LOWER(TRIM(m.pick)) = LOWER(TRIM(e.away_team))" in sql_executed
    assert "COALESCE(m.bet_line, m.open_line)" in sql_executed
    assert "c.league <> 'NCAAM'" not in sql_executed


def test_edge_clv_diagnostics_endpoint():
    from src.api import app

    client = TestClient(app)
    stub = {
        "days": 60,
        "odds_coverage": {"completed_games": 500},
        "ev_observations_clv": {},
        "all_games_model_clv": {},
        "price_discrepancy_backtest": {},
    }
    with patch("src.services.ncaam_price_edge_backtest.run_price_edge_and_clv_report", return_value=stub) as mock_fn:
        resp = client.get(
            "/api/ncaam/edge-clv-diagnostics?days=45&limit_games=250",
            headers={"X-BASEMENT-KEY": os.environ.get("BASEMENT_PASSWORD", "Xavier")},
        )
    assert resp.status_code == 200
    assert resp.json()["odds_coverage"]["completed_games"] == 500
    mock_fn.assert_called_once_with(days=45, limit_games=250)


def test_ev_observations_clv_uppercase_sides_lookup():
    from datetime import datetime, timezone
    from src.services.ncaam_price_edge_backtest import run_price_edge_and_clv_report

    tip_dt = datetime(2026, 11, 25, 23, 0, tzinfo=timezone.utc)
    games_rows = [{
        "id": "action:ncaam:777001",
        "home_team": "Home Team",
        "away_team": "Away Team",
        "start_time": tip_dt,
        "home_score": 72,
        "away_score": 70,
        "home_score_1h": 35,
        "away_score_1h": 34,
    }]
    ev_obs_rows = [{
        "event_id": "action:ncaam:777001",
        "model_version": "2.5.0-topdown-spread-guard",
        "market": "SPREAD",
        "side": "away",
        "cohort": "play",
        "book": "DraftKings",
        "line": 5.5,
        "price": -110,
        "ev": 0.03,
        "ev_cutoff": 0.02,
        "win_prob": 0.54,
        "observed_at": tip_dt,
        "tip_at": tip_dt,
        "lock_quotes": None,
        "close_quotes": {"book": "Pinnacle", "sides": {"AWAY": {"line": 4.0, "price": -110}}},
        "home_score": 72,
        "away_score": 70,
        "home_score_1h": 35,
        "away_score_1h": 34,
    }]
    query_results = [games_rows, [], [], ev_obs_rows, []]

    def fake_exec(_conn, _sql, _params=None):
        res = MagicMock()
        res.fetchall.return_value = query_results.pop(0) if query_results else []
        return res

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = MagicMock()
    with patch("src.database.get_db_connection", return_value=mock_ctx), \
         patch("src.database._exec", side_effect=fake_exec):
        report = run_price_edge_and_clv_report(days=60, limit_games=100)

    ev_clv = report["ev_observations_clv"]["ALL"]
    assert ev_clv["n_obs"] == 1
    assert ev_clv["n_close"] == 1
    assert ev_clv["mean_clv_pts"] == 1.5
