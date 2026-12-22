"""Unit tests for the built-in Bug Catcher (error_tracker) and Council fixes."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


def test_scrub_secrets_redacts_keys_bearer_and_dsns():
    from src.services.error_tracker import _scrub_secrets

    raw = (
        "503 on https://generativelanguage.googleapis.com/v1beta/models/x:generateContent?key=AIzaTEST123&foo=bar "
        "auth=Bearer eyJhbGciOiJIUzI1NiJ9.abc "
        "dsn=postgresql://user:secretpass@host.neon.tech/db?sslmode=require "
        "token=mysecret"
    )
    cleaned = _scrub_secrets(raw)
    assert "AIzaTEST123" not in cleaned
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "secretpass" not in cleaned
    assert "mysecret" not in cleaned
    assert "[REDACTED]" in cleaned


def test_error_tracker_capture_get_resolve_and_fail_safe():
    from src.services import error_tracker as et

    et._TABLE_READY = True
    mock_conn = MagicMock()

    @contextmanager
    def fake_conn():
        yield mock_conn

    capture_cur = MagicMock()
    capture_cur.fetchone.return_value = {"is_new": True, "inserted": True}

    with patch("src.database.get_db_connection", fake_conn), patch(
        "src.database._exec", return_value=capture_cur
    ) as mock_exec, patch(
        "src.services.notification_service._dispatch_message"
    ) as mock_dispatch:
        fp = et.capture_error(
            "grading",
            RuntimeError("Failed URL ?key=SECRET999"),
            severity="warning",
            context={"step": "backfill"},
            notify=True,
        )

    assert fp and len(fp) == 32
    assert mock_exec.called
    insert_params = mock_exec.call_args[0][2]
    assert "SECRET999" not in insert_params[4]
    assert "[REDACTED]" in insert_params[4]
    assert mock_dispatch.called

    # get_recent_errors returns clean structured items
    counts_cur = MagicMock()
    counts_cur.fetchone.return_value = {"total_open": 2, "open_24h": 1}
    items_cur = MagicMock()
    now = datetime(2026, 12, 22, 17, 0, tzinfo=timezone.utc)
    items_cur.fetchall.return_value = [
        {
            "fingerprint": fp,
            "source": "grading",
            "severity": "warning",
            "error_type": "RuntimeError",
            "message": "boom",
            "occurrences": 3,
            "first_seen_at": now,
            "last_seen_at": now,
            "context_json": {"step": "backfill"},
        }
    ]
    with patch("src.database.get_db_connection", fake_conn), patch(
        "src.database._exec", side_effect=[counts_cur, items_cur]
    ):
        summary = et.get_recent_errors(hours=24, limit=10)
    assert summary["open_24h"] == 1
    assert summary["total_open"] == 2
    assert summary["items"][0]["occurrences"] == 3
    assert summary["items"][0]["source"] == "grading"

    # resolve_errors updates and returns count
    res_cur = MagicMock()
    res_cur.rowcount = 1
    with patch("src.database.get_db_connection", fake_conn), patch(
        "src.database._exec", return_value=res_cur
    ):
        assert et.resolve_errors(fp) == 1

    # capture_error and get_recent_errors never raise when DB is down
    with patch("src.database.get_db_connection", side_effect=RuntimeError("db down")):
        assert et.capture_error("api_500", "boom", notify=True) is None
        assert et.get_recent_errors() == {"open_24h": 0, "total_open": 0, "items": []}
        assert et.resolve_errors() == 0


def test_council_delta_parser_rejects_hallucinated_totals_and_clamps(monkeypatch):
    from unittest.mock import MagicMock as MM
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2

    model = NCAAMMarketFirstModelV2()
    model.torvik_service = MM()
    model.kenpom_client = MM()
    model.haslametrics_client = MM()
    model.injury_service = MM()
    model.geo_service = MM()
    model.news_service = MM()
    model.torvik_service.get_projection.return_value = {"margin": 3.5, "total": 152.0, "lean": "Home"}
    model.torvik_service.get_matchup_team_stats.return_value = {
        "game_tempo": 70.0,
        "home": {"luck": 0.0, "continuity": 75.0, "record": "10-2"},
        "away": {"luck": 0.0, "continuity": 75.0, "record": "8-4"},
    }
    model.kenpom_client.calculate_kenpom_adjustment.return_value = {
        "spread_adj": 3.5,
        "neutral_margin": 0.5,
        "fair_margin": 3.5,
        "fair_total": 152.0,
        "total_adj": 0.0,
        "summary": "Home +3.5",
    }
    model.kenpom_client.get_home_court.return_value = None
    model.kenpom_client.get_player_stats_for_team.return_value = []
    model.kenpom_client.get_team_rating.return_value = None
    model.kenpom_client.get_team_player_agg.return_value = {"ortg_w": 110.0}
    model.haslametrics_client.calculate_projection.return_value = None
    model.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": []}
    model.geo_service.get_altitude_adjustment.return_value = 0.0
    model.geo_service.calculate_distance.return_value = 100.0
    model.news_service.get_team_news.return_value = []
    model.news_service.summarize_impact.return_value = ""
    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
    monkeypatch.setattr(model, "_load_winprob_calibration", lambda: {"points": []})
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})

    ev = {"id": "evt_council", "home_team": "Alpha", "away_team": "Beta", "start_time": datetime(2027, 2, 15, 19, 0)}

    # 1. Hallucinated absolute total (167.5) and spread (25.0) are rejected -> 0.0
    monkeypatch.setattr(
        model,
        "_get_council_verdict",
        lambda eid: {
            "signals": {
                "market_lean": {
                    "spread": {"side": "HOME", "points": 25.0},
                    "total": {"side": "UNDER", "points": 167.5},
                }
            }
        },
    )
    res_bad = model.analyze("evt_council", event_context=ev, market_snapshot={"spread_home": -3.5, "total": 152.0}, relax_gates=True, persist=False)
    assert res_bad["debug"]["council_adj_spread"] == 0.0
    assert res_bad["debug"]["council_adj_total"] == 0.0

    # 2. Valid small delta passes through; oversized-but-plausible delta clamps to bounds (4.0 spread, 6.0 total)
    monkeypatch.setattr(
        model,
        "_get_council_verdict",
        lambda eid: {
            "signals": {
                "market_lean": {
                    "spread": {"side": "AWAY", "points": 2.5},
                    "total": {"side": "UNDER", "points": 10.0},
                }
            }
        },
    )
    res_ok = model.analyze("evt_council", event_context=ev, market_snapshot={"spread_home": -3.5, "total": 152.0}, relax_gates=True, persist=False)
    assert res_ok["debug"]["council_adj_spread"] == pytest.approx(2.5)
    assert res_ok["debug"]["council_adj_total"] == pytest.approx(-6.0)


def test_council_today_prioritizes_locked_picks():
    api_src = Path("src/api.py").read_text(encoding="utf-8")
    fn_start = api_src.index("def trigger_run_council_today(")
    fn_body = api_src[fn_start : fn_start + 3500]
    assert "recommended_slate_items" in fn_body
    assert "is_locked DESC" in fn_body
    assert "rec_json->>'ev'" in fn_body


def test_run_live_health_audit_uses_valid_data_health_upsert():
    from src.services import error_tracker as et

    et._TABLE_READY = True
    mock_conn = MagicMock()

    @contextmanager
    def fake_conn():
        yield mock_conn

    now = datetime.now(timezone.utc)
    dh_cur = MagicMock()
    dh_cur.fetchall.return_value = [
        {"source": s, "status": "ok", "last_success_at": now, "updated_at": now}
        for s in ("kenpom", "torvik", "haslametrics", "odds", "results", "action_splits")
    ]
    zero_cur = MagicMock()
    zero_cur.fetchone.return_value = {"n": 0}
    upd_cur = MagicMock()

    with patch("src.database.get_db_connection", fake_conn), patch(
        "src.database._exec", side_effect=[dh_cur, zero_cur, zero_cur, upd_cur]
    ), patch("src.scripts.update_data_health.upsert") as mock_upsert:
        res = et.run_live_health_audit()

    assert res["status"] == "ok"
    assert res["issues"] == []
    mock_upsert.assert_called_once()
    assert mock_upsert.call_args.kwargs["source"] == "watchdog"
    assert mock_upsert.call_args.kwargs["status"] == "ok"
