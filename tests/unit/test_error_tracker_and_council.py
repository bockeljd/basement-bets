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


def test_cached_json_returns_empty_body_304_on_etag_match():
    from starlette.requests import Request
    from src import api

    req_first = Request({"type": "http", "method": "GET", "path": "/api/test-304", "headers": []})
    resp_first = api._cached_json(req_first, "test_304_key", ttl_s=60, build_fn=lambda: {"ok": True}, bypass=True)
    assert resp_first.status_code == 200
    etag = resp_first.headers["etag"]

    req_match = Request(
        {"type": "http", "method": "GET", "path": "/api/test-304", "headers": [(b"if-none-match", etag.encode())]}
    )
    resp_304 = api._cached_json(req_match, "test_304_key", ttl_s=60, build_fn=lambda: {"ok": True})
    assert resp_304.status_code == 304
    assert resp_304.body == b""
    assert resp_304.headers["etag"] == etag
    api._HTTP_CACHE.pop("test_304_key", None)


def test_memory_agent_requires_team_match_or_high_similarity(monkeypatch):
    from src.agents.contracts import EventContext
    from src.agents.memory_agent import MemoryAgent

    ma = MemoryAgent()
    ma._load_all_memories = lambda: [
        {"team_a": "OtherA", "team_b": "OtherB", "lesson": "Generic unrelated lesson", "timestamp": "2026-12-10", "embedding": [0.70, 0.714]},
        {"team_a": "Duke", "team_b": "Siena", "lesson": "Duke team-specific lesson", "timestamp": "2026-12-11", "embedding": [0.65, 0.76]},
        {"team_a": "OtherC", "team_b": "OtherD", "lesson": "Near-identical matchup lesson", "timestamp": "2026-12-12", "embedding": [0.85, 0.527]},
    ]
    monkeypatch.setattr("src.agents.memory_agent.embed_content", lambda **kw: [1.0, 0.0])
    monkeypatch.setattr(ma, "log_trace", lambda *a, **kw: None)

    ev = EventContext(event_id="evt_m", league="NCAAM", home_team="Duke Blue Devils", away_team="UNC Tar Heels", start_time="2026-12-22T23:00:00Z")
    out = ma.execute({"events": [ev], "fast_mode": True})
    lessons = [m["lesson"] for m in out["evt_m"]]
    assert "Generic unrelated lesson" not in lessons
    assert "Duke team-specific lesson" in lessons
    assert "Near-identical matchup lesson" in lessons


def test_council_sigma_ignores_generic_red_flags_and_bounds_concrete_injury(monkeypatch):
    from unittest.mock import MagicMock as MM
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2

    def _run_case(verdict, inj_mult=1.0):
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
            "spread_adj": 3.5, "neutral_margin": 0.5, "fair_margin": 3.5,
            "fair_total": 152.0, "total_adj": 0.0, "summary": "Home +3.5",
        }
        model.kenpom_client.get_home_court.return_value = None
        model.kenpom_client.get_player_stats_for_team.return_value = []
        model.kenpom_client.get_team_rating.return_value = None
        model.kenpom_client.get_team_player_agg.return_value = {"ortg_w": 110.0}
        model.haslametrics_client.calculate_projection.return_value = None
        model.injury_service.get_matchup_injuries.return_value = {"has_injuries": inj_mult > 1.0, "injuries": [], "sigma_mult": inj_mult}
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
        monkeypatch.setattr(model, "_get_council_verdict", lambda eid: verdict)
        ev = {"id": "evt_sig", "home_team": "Alpha", "away_team": "Beta", "start_time": datetime(2027, 2, 15, 19, 0)}
        return model.analyze("evt_sig", event_context=ev, market_snapshot={"spread_home": -3.5, "total": 152.0}, relax_gates=True, persist=False)

    base = _run_case(None)
    red_flag_only = _run_case({"signals": {"red_flags": ["Recurring historical lesson pattern of unders failing"], "data_points": []}})
    assert red_flag_only["debug"]["sigma_spread"] == pytest.approx(base["debug"]["sigma_spread"], rel=1e-4)

    concrete = _run_case({"signals": {"red_flags": [], "data_points": [{"type": "injury", "team": "Alpha", "detail": "Starter out"}]}})
    assert concrete["debug"]["sigma_spread"] == pytest.approx(base["debug"]["sigma_spread"] * 1.06, rel=1e-3)

    already_inj_base = _run_case(None, inj_mult=1.05)
    already_inj_both = _run_case({"signals": {"red_flags": [], "data_points": [{"type": "injury", "team": "Alpha", "detail": "Starter out"}]}}, inj_mult=1.05)
    assert already_inj_both["debug"]["sigma_spread"] == pytest.approx(already_inj_base["debug"]["sigma_spread"], rel=1e-4)


def test_publish_gates_blocks_30plus_spread_without_sharp_edge(monkeypatch):
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
    from src.models.ncaam_publish_gates import evaluate_publish_gates

    model = NCAAMMarketFirstModelV2()
    model._get_archetype_stats = lambda k: {"n": 80, "mean": 0.03, "sd": 0.10}
    monkeypatch.setattr(model, "_load_adaptive_learning", lambda: {})

    rec_34 = {
        "market": "SPREAD",
        "side": "away",
        "line": 34.5,
        "price": -106,
        "ev": 0.095,
        "edge_points": 3.5,
        "win_prob": 0.575,
        "win_prob_lb10": 0.545,
        "sharp_edge_pts": None,
        "movement_tags": [],
        "_is_early_season": False,
        "_min_rec_games": 10,
        "_agree_count": 3,
    }
    assert evaluate_publish_gates(model, dict(rec_34), -34.5, True) is False

    rec_34_sharp = {
        **rec_34,
        "sharp_edge_pts": 1.0,
        "movement_tags": ["sharp_price_edge"],
        "top_down_verified_sharp": True,
    }
    assert evaluate_publish_gates(model, dict(rec_34_sharp), -34.5, True) is True

    rec_34_sharp_low_conv = {**rec_34_sharp, "_agree_count": 1}
    assert evaluate_publish_gates(model, dict(rec_34_sharp_low_conv), -34.5, True) is False


def test_policy_engine_refresh_uses_adaptive_learning():
    from src.services.policy_engine import PolicyEngine

    with patch(
        "src.services.archetype_learning_service.rebuild_adaptive_model_learning",
        return_value={"total_graded": 182},
    ) as mock_rebuild:
        res = PolicyEngine().refresh_policies()

    mock_rebuild.assert_called_once()
    assert res["status"] == "ok"
    assert res["total_graded"] == 182


def test_client_errors_endpoint_records_and_filters_noise():
    from fastapi.testclient import TestClient
    from src import api as api_mod

    api_mod._CLIENT_ERR_LAST_SEEN.clear()
    client = TestClient(api_mod.app)

    with patch("src.services.error_tracker.capture_error") as mock_cap:
        r_noise = client.post(
            "/api/client-errors",
            json={"message": "ResizeObserver loop limit exceeded", "error_type": "WindowError"},
        )
        assert r_noise.status_code == 200
        assert r_noise.json()["status"] == "ignored"
        mock_cap.assert_not_called()

        r_ok = client.post(
            "/api/client-errors",
            json={
                "message": "Cannot read properties of undefined (reading 'map')",
                "error_type": "TypeError",
                "url": "/today",
                "stack": "TypeError: ...\n  at TodayPlayCard",
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "recorded"
        mock_cap.assert_called_once()
        assert mock_cap.call_args.args[0] == "frontend_ui"
        assert mock_cap.call_args.kwargs["notify"] is True

        # Second identical crash within 60s is rate-limited
        r_dup = client.post(
            "/api/client-errors",
            json={
                "message": "Cannot read properties of undefined (reading 'map')",
                "error_type": "TypeError",
                "url": "/today",
            },
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["status"] == "rate_limited"
        assert mock_cap.call_count == 1
