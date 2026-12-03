"""Unit tests for Option A: immediate NCAAM pick locking, live-quote status, and blowout guard."""

import os
from datetime import datetime, timedelta, timezone
from typing import Optional
from unittest.mock import MagicMock, patch

os.environ.setdefault("REQUIRE_DATABASE", "0")


def test_compute_live_quote_status_spread_total_and_moneyline():
    from src.utils.model_performance import compute_live_quote_status

    # Spread: locked West Florida +28.5 (-110) at Caesars, moved to +26.5 (-110) -> MOVED_PAST (-2.0)
    moved = compute_live_quote_status(
        "SPREAD",
        "AWAY",
        28.5,
        -110,
        "Caesars",
        {"book": "FanDuel", "line_value": 26.5, "price": -110, "captured_at": "2026-11-29T15:00:00Z"},
    )
    assert moved["status"] == "MOVED_PAST"
    assert moved["line_delta"] == -2.0
    assert moved["same_book"] is False

    # Spread: same line, same price -> AVAILABLE
    avail = compute_live_quote_status(
        "SPREAD",
        "AWAY",
        9.5,
        -110,
        "FanDuel",
        {"book": "FanDuel", "line_value": 9.5, "price": -110},
    )
    assert avail["status"] == "AVAILABLE"
    assert avail["same_book"] is True

    # Spread: same line, -118 (-8 cents) -> MOVED_SLIGHT
    slight = compute_live_quote_status(
        "SPREAD",
        "HOME",
        -3.5,
        -110,
        "DraftKings",
        {"book": "DraftKings", "line_value": -3.5, "price": -118},
    )
    assert slight["status"] == "MOVED_SLIGHT"

    # Total OVER: locked 142.5, live 141.5 (lower total is better for Over -> +1.0) -> BETTER
    better_over = compute_live_quote_status(
        "TOTAL",
        "OVER",
        142.5,
        -110,
        "DraftKings",
        {"book": "DraftKings", "line_value": 141.5, "price": -110},
    )
    assert better_over["status"] == "BETTER"
    assert better_over["line_delta"] == 1.0

    # Total UNDER: locked 142.5, live 141.5 (-1.0 for Under) -> MOVED_PAST
    worse_under = compute_live_quote_status(
        "TOTAL",
        "UNDER",
        142.5,
        -110,
        "DraftKings",
        {"book": "DraftKings", "line_value": 141.5, "price": -110},
    )
    assert worse_under["status"] == "MOVED_PAST"
    assert worse_under["line_delta"] == -1.0

    # Moneyline: locked +120, live +100 (-20) -> MOVED_PAST
    ml_worse = compute_live_quote_status(
        "MONEYLINE",
        "AWAY",
        None,
        120,
        "BetMGM",
        {"book": "BetMGM", "price": 100},
    )
    assert ml_worse["status"] == "MOVED_PAST"
    assert ml_worse["line"] is None
    assert ml_worse["price_delta"] == -20


def test_publish_slate_locks_immediately_when_enabled(monkeypatch):
    from src.services.ncaam_publisher import publish_slate, NCAAMMarketFirstModelV2

    now = datetime(2026, 11, 30, 14, 0, tzinfo=timezone.utc)
    tip = now + timedelta(hours=4)

    def _run_with_mode(immediate_val: Optional[str] = None, tip_offset_hours: float = 4.0):
        if immediate_val is None:
            monkeypatch.delenv("NCAAM_LOCK_IMMEDIATE", raising=False)
        else:
            monkeypatch.setenv("NCAAM_LOCK_IMMEDIATE", immediate_val)
        exec_calls = []
        run_tip = now + timedelta(hours=tip_offset_hours)

        def fake_exec(_conn, sql, params=None):
            sql_norm = " ".join(str(sql).split())
            exec_calls.append((sql_norm, params))
            res = MagicMock()
            if "AS::date" in sql_norm or "AT TIME ZONE 'America/New_York')::date::text" in sql_norm:
                res.fetchone.return_value = ("2026-11-30",)
            elif "FROM recommended_slates WHERE" in sql_norm:
                res.fetchone.return_value = None
            elif "FROM daily_top_picks d JOIN dedup_events" in sql_norm:
                res.fetchall.return_value = [
                    {
                        "event_id": "action:ncaam:9001",
                        "is_actionable": True,
                        "rec_json": {"prediction_id": "pred-9001", "side": "away", "ev": 0.04, "market_line": 5.5},
                        "computed_at": now - timedelta(minutes=5),
                        "model_version": NCAAMMarketFirstModelV2.VERSION,
                        "start_time": run_tip,
                        "home_team": "Home Team",
                        "away_team": "Away Dog",
                        "id": "pred-9001",
                        "market_type": "SPREAD",
                        "selection": "Away Dog +5.5",
                        "bet_line": 5.5,
                        "bet_price": -110,
                        "book": "DraftKings",
                        "captured_at": now - timedelta(minutes=2),
                        "current_price": -110,
                        "current_line": 5.5,
                        "opposite_price": -110,
                        "opposite_line": -5.5,
                        "opposite_at": now - timedelta(minutes=2),
                    }
                ]
            elif "SELECT clock_timestamp()" in sql_norm:
                res.fetchone.return_value = (now,)
            elif "INSERT INTO recommended_slate_items" in sql_norm:
                res.fetchone.return_value = ("action:ncaam:9001",)
            elif "FROM recommended_slate_items i" in sql_norm:
                res.fetchall.return_value = []
            else:
                res.fetchone.return_value = None
                res.fetchall.return_value = []
            return res

        mock_conn = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_conn
        with patch("src.services.ncaam_publisher.ensure_recommended_slates_tables"), \
             patch("src.services.ncaam_publisher.get_db_connection", return_value=mock_ctx), \
             patch("src.services.ncaam_publisher._exec", side_effect=fake_exec):
            publish_slate("2026-11-30")
        return [s for s, _ in exec_calls if "INSERT INTO recommended_slate_items" in s]

    inserts_immediate = _run_with_mode("1")
    assert len(inserts_immediate) == 1

    inserts_deferred = _run_with_mode("0")
    assert len(inserts_deferred) == 0

    # Default mode (NCAAM_LOCK_IMMEDIATE unset -> 0): defers 4h+ overnight, locks inside 3.5h pre-tip window
    assert len(_run_with_mode(None, tip_offset_hours=4.0)) == 0
    assert len(_run_with_mode(None, tip_offset_hours=2.5)) == 1


def test_upsert_pick_refreshes_forecast_until_deadline():
    from src.scripts.build_daily_top_picks import upsert_pick

    captured = {}

    def fake_exec(_conn, sql, params=None):
        captured["sql"] = " ".join(str(sql).split())
        captured["params"] = params
        return MagicMock()

    mock_conn = MagicMock()
    with patch("src.scripts.build_daily_top_picks._exec", side_effect=fake_exec), \
         patch("src.scripts.build_daily_top_picks.archive_ev_observations"):
        upsert_pick("2026-11-30", "action:ncaam:9001", {"recommendations": []}, conn=mock_conn)

    assert "is_actionable = EXCLUDED.is_actionable" in captured["sql"]
    assert "model_version = EXCLUDED.model_version" in captured["sql"]
    assert "rec_json = EXCLUDED.rec_json" in captured["sql"]
    assert "e.start_time <= (clock_timestamp() + INTERVAL '30 minutes')" in captured["sql"]


def test_250_blowout_spread_requires_full_one_point_cushion(monkeypatch):
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2

    monkeypatch.delenv("NCAAM_GATE_LIVE_TOTALS", raising=False)
    monkeypatch.delenv("NCAAM_GATE_HOME_FAV", raising=False)
    monkeypatch.delenv("NCAAM_TOPDOWN_SPREAD_ENABLE", raising=False)
    model = NCAAMMarketFirstModelV2()
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})
    jan_dt = datetime(2027, 1, 15, 23, 0, tzinfo=timezone.utc)
    ev = {"id": "action:ncaam:990015", "home_team": "Big Fav", "away_team": "Big Dog"}

    # Market consensus -19.5 (Away +19.5); Pinnacle +19.0; FanDuel +19.5 (-102): only +0.5 pt vs Pinnacle -> BLOCKED on >=15 pt spread
    snap_half_pt = {
        "spread_home": -19.5,
        "spread_price_home": -110,
        "spread_price_away": -102,
        "total": 141.5,
        "_quote_as_of": jan_dt,
        "_sharp_spread_book": "Pinnacle",
        "_sharp_spread_home": -19.0,
        "_best_spread_home": {"line_value": -19.5, "price": -110, "book": "Consensus", "captured_at": jan_dt},
        "_best_spread_away": {"line_value": 19.5, "price": -102, "book": "FanDuel", "captured_at": jan_dt},
    }
    recs_half = model._generate_recommendations(
        mu_s=-19.0,
        sig_s=12.0,
        mu_t=141.5,
        sig_t=13.5,
        snap=snap_half_pt,
        event=ev,
        torvik_view={"lean": "Away"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    assert not any(r["market"] == "SPREAD" and r.get("top_down_edge") for r in recs_half)

    # Full >= +1.0 pt line cushion (DraftKings +20.5 vs consensus +19.5 / Pinnacle +19.0) PASSES even on >=15 pt spread
    snap_full_pt = {
        **snap_half_pt,
        "_best_spread_away": {"line_value": 20.5, "price": -110, "book": "DraftKings", "captured_at": jan_dt},
    }
    recs_full = model._generate_recommendations(
        mu_s=-19.0,
        sig_s=12.0,
        mu_t=141.5,
        sig_t=13.5,
        snap=snap_full_pt,
        event=ev,
        torvik_view={"lean": "Away"},
        relax_gates=False,
        model_ctx={"game_month": 1, "min_rec_games": 15, "is_early_season": False, "agree_count": 3, "agree_count_total": 3},
    )
    sp = [r for r in recs_full if r["market"] == "SPREAD" and r["side"] == "away"]
    assert len(sp) == 1
    assert sp[0].get("top_down_edge") is True
