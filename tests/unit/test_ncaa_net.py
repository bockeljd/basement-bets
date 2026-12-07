"""Unit tests for NCAA NET pipeline, safe team matching, quadrant logic, and model shadow-logging."""

from datetime import date, datetime, timezone
import os
from unittest.mock import MagicMock

os.environ.setdefault("REQUIRE_DATABASE", "0")

from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.scripts import ingest_ncaa_net as net_ingest
from src.services.ncaa_net_client import (
    NetRatingsClient,
    NetRow,
    compute_game_quadrant,
    parse_through_games_date,
    parse_wl,
)


def test_parse_through_games_date_and_wl_and_quadrant_boundaries():
    assert parse_through_games_date("Through Games Dec. 06 2026") == "2026-12-06"
    assert parse_through_games_date("Through Games February 14, 2027") == "2027-02-14"
    assert parse_wl("3-1") == (3, 1)
    assert parse_wl("0-0") == (0, 0)
    assert parse_wl("—") is None

    # Home thresholds: Q1 1-30, Q2 31-75, Q3 76-160, Q4 161+
    assert compute_game_quadrant(30, "home") == "Q1"
    assert compute_game_quadrant(31, "home") == "Q2"
    assert compute_game_quadrant(75, "home") == "Q2"
    assert compute_game_quadrant(76, "home") == "Q3"
    assert compute_game_quadrant(160, "home") == "Q3"
    assert compute_game_quadrant(161, "home") == "Q4"

    # Neutral thresholds: Q1 1-50, Q2 51-100, Q3 101-200, Q4 201+
    assert compute_game_quadrant(50, "neutral") == "Q1"
    assert compute_game_quadrant(51, "neutral") == "Q2"
    assert compute_game_quadrant(100, "neutral") == "Q2"
    assert compute_game_quadrant(200, "neutral") == "Q3"
    assert compute_game_quadrant(201, "neutral") == "Q4"

    # Away thresholds: Q1 1-75, Q2 76-135, Q3 136-240, Q4 241+
    assert compute_game_quadrant(75, "away") == "Q1"
    assert compute_game_quadrant(76, "away") == "Q2"
    assert compute_game_quadrant(135, "away") == "Q2"
    assert compute_game_quadrant(240, "away") == "Q3"
    assert compute_game_quadrant(241, "away") == "Q4"
    assert compute_game_quadrant(None, "away") is None


def test_net_ratings_client_safe_team_matching_and_matchup_context(monkeypatch):
    NetRatingsClient.clear_cache()
    sample_rows = [
        {"asof_date": "2026-12-06", "rank": 1, "school": "Illinois", "record": "8-1", "home": "7-0", "road": "1-1", "neutral": "0-0", "quad1": "2-1", "quad2": "0-0", "quad3": "2-0", "quad4": "4-0"},
        {"asof_date": "2026-12-06", "rank": 12, "school": "Michigan", "record": "7-1", "home": "5-0", "road": "1-1", "neutral": "1-0", "quad1": "1-1", "quad2": "2-0", "quad3": "2-0", "quad4": "2-0"},
        {"asof_date": "2026-12-06", "rank": 38, "school": "Michigan St.", "record": "6-2", "home": "4-0", "road": "1-2", "neutral": "1-0", "quad1": "1-2", "quad2": "2-0", "quad3": "1-0", "quad4": "2-0"},
        {"asof_date": "2026-12-06", "rank": 18, "school": "North Carolina", "record": "7-2", "home": "5-0", "road": "1-1", "neutral": "1-1", "quad1": "2-2", "quad2": "1-0", "quad3": "2-0", "quad4": "2-0"},
        {"asof_date": "2026-12-06", "rank": 295, "school": "North Carolina A&T", "record": "2-6", "home": "2-1", "road": "0-5", "neutral": "0-0", "quad1": "0-2", "quad2": "0-1", "quad3": "0-2", "quad4": "2-1"},
        {"asof_date": "2026-12-06", "rank": 9, "school": "UConn", "record": "8-1", "home": "5-0", "road": "2-0", "neutral": "1-1", "quad1": "2-1", "quad2": "1-0", "quad3": "2-0", "quad4": "3-0"},
        {"asof_date": "2026-12-06", "rank": 27, "school": "St. John's (NY)", "record": "7-2", "home": "6-0", "road": "1-1", "neutral": "0-1", "quad1": "1-2", "quad2": "2-0", "quad3": "2-0", "quad4": "2-0"},
        {"asof_date": "2026-12-06", "rank": 42, "school": "Miami (FL)", "record": "6-2", "home": "5-0", "road": "0-1", "neutral": "1-1", "quad1": "0-1", "quad2": "2-1", "quad3": "2-0", "quad4": "2-0"},
    ]
    snap = NetRatingsClient._build_snapshot_index(sample_rows, "2026-12-06")
    client = NetRatingsClient()
    monkeypatch.setattr(client, "_load_snapshot", lambda asof_date=None, conn=None: snap)

    assert client.get_team_net("Michigan Wolverines")["school"] == "Michigan"
    assert client.get_team_net("Michigan State Spartans")["school"] == "Michigan St."
    assert client.get_team_net("North Carolina Tar Heels")["school"] == "North Carolina"
    assert client.get_team_net("North Carolina A&T Aggies")["school"] == "North Carolina A&T"
    assert client.get_team_net("Connecticut Huskies")["school"] == "UConn"
    assert client.get_team_net("St. John's Red Storm")["school"] == "St. John's (NY)"
    assert client.get_team_net("Miami Hurricanes")["school"] == "Miami (FL)"

    # In December: bubble_urgency stays 0 even for NET #38 in a Q1 spot
    dec_ctx = client.get_matchup_context(
        "Michigan St.",
        "Illinois",
        is_neutral=False,
        home_kp_rank=20,
        away_kp_rank=4,
        game_month=12,
    )
    assert dec_ctx["home"]["game_quad"] == "Q1"
    assert dec_ctx["away"]["game_quad"] == "Q1"
    assert dec_ctx["home"]["q1_q2_games"] == 5
    assert dec_ctx["home"]["net_vs_kp_gap"] == 20 - 38
    assert dec_ctx["home"]["bubble_urgency"] == 0

    # In February: bubble team (NET #38) in a Q1/Q2 game gets bubble_urgency=1
    feb_ctx = client.get_matchup_context(
        "Michigan St.",
        "Illinois",
        is_neutral=False,
        home_kp_rank=20,
        away_kp_rank=4,
        game_month=2,
    )
    assert feb_ctx["home"]["bubble_urgency"] == 1
    assert feb_ctx["away"]["bubble_urgency"] == 0


def test_ingest_ncaa_net_upserts_full_table_and_handles_preseason_empty(monkeypatch):
    monkeypatch.setattr(net_ingest, "init_ncaam_net_rankings_db", lambda: None)
    health_calls = []
    daily_batches = []
    legacy_batches = []

    monkeypatch.setattr(
        net_ingest,
        "upsert_health",
        lambda source, status, row_count=None, notes=None: health_calls.append(
            {"source": source, "status": status, "row_count": row_count, "notes": notes}
        ),
    )
    monkeypatch.setattr(net_ingest, "upsert_ncaam_net_rankings_daily", lambda rows: daily_batches.append(rows))
    monkeypatch.setattr(net_ingest, "_upsert_legacy_net_table", lambda rows: legacy_batches.append(rows))

    # 1. Preseason (<300 rows) logs stale health cleanly without raising
    fake_client_small = MagicMock()
    fake_client_small.fetch.return_value = {"html": "<html></html>"}
    fake_client_small.parse.return_value = (None, [NetRow(rank=1, school="Duke")])
    monkeypatch.setattr(net_ingest, "NcaamNetClient", lambda: fake_client_small)

    res_small = net_ingest.ingest_ncaa_net()
    assert res_small["status"] == "unavailable"
    assert health_calls[-1]["source"] == "ncaa_net"
    assert health_calls[-1]["status"] == "stale"
    assert daily_batches == []

    # 2. Full 365-team release upserts both daily + legacy tables and sets health ok
    full_rows = [
        NetRow(rank=i, school=f"Team {i}", record="8-1", conf="ACC", road="2-1", neutral="1-0", home="5-0", prev=None, quad1="2-1", quad2="2-0", quad3="2-0", quad4="2-0")
        for i in range(1, 366)
    ]
    fake_client_full = MagicMock()
    fake_client_full.fetch.return_value = {"html": "<html></table></html>"}
    fake_client_full.parse.return_value = ("Through Games Dec. 06 2026", full_rows)
    monkeypatch.setattr(net_ingest, "NcaamNetClient", lambda: fake_client_full)

    res_full = net_ingest.ingest_ncaa_net()
    assert res_full["status"] == "ok"
    assert res_full["asof_date"] == "2026-12-06"
    assert res_full["rows"] == 365
    assert len(daily_batches) == 1 and len(daily_batches[0]) == 365
    assert len(legacy_batches) == 1 and len(legacy_batches[0]) == 365
    assert health_calls[-1]["status"] == "ok"
    assert health_calls[-1]["row_count"] == 365


def test_model_v2_shadow_logs_ncaa_net_without_altering_spread_or_total(monkeypatch):
    def _build_model(net_ctx_payload):
        model = NCAAMMarketFirstModelV2()
        model.torvik_service = MagicMock()
        model.torvik_service.get_projection.return_value = {
            "margin": 8.0,
            "official_margin": 8.0,
            "total": 146.0,
            "projected_score": "69-77",
            "lean": "Duke",
        }
        model.torvik_service.get_matchup_team_stats.return_value = {
            "game_tempo": 69.0,
            "home": {"luck": 0.0, "continuity": 70.0, "record": "15-5"},
            "away": {"luck": 0.0, "continuity": 70.0, "record": "12-8"},
        }
        model.kenpom_client = MagicMock()
        model.kenpom_client.calculate_kenpom_adjustment.return_value = None
        model.kenpom_client.get_team_player_agg.return_value = None
        model.kenpom_client.get_team_rating.return_value = None
        model.kenpom_client.get_home_court.return_value = None
        model.kenpom_client.get_player_stats_for_team.return_value = []
        model.haslametrics_client = MagicMock()
        model.haslametrics_client.calculate_projection.return_value = {
            "available": True,
            "asof_date": date(2026, 2, 15),
            "margin": 11.0,
            "total": 150.0,
            "projected_score": "70-81",
        }
        model.injury_service = MagicMock()
        model.injury_service.get_matchup_injuries.return_value = {"has_injuries": False, "injuries": [], "sigma_mult": 1.0}
        model.geo_service = MagicMock()
        model.geo_service.get_altitude_adjustment.return_value = 0.0
        model.geo_service.calculate_distance.return_value = 120.0
        model.news_service = MagicMock()
        model.news_service.get_team_news.return_value = []
        model.news_service.summarize_impact.return_value = ""
        model.net_client = MagicMock()
        model.net_client.get_matchup_context.return_value = net_ctx_payload
        monkeypatch.setattr(model, "_calculate_shooting_regression", lambda *a, **kw: 0.0)
        monkeypatch.setattr(model, "_calculate_situational_spots", lambda *a, **kw: 0.0)
        monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda *a, **kw: 0.0)
        monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
        monkeypatch.setattr(model, "_load_winprob_calibration", lambda: {"points": []})
        return model

    event = {
        "id": "evt_net_shadow",
        "home_team": "Duke Blue Devils",
        "away_team": "Wake Forest Demon Deacons",
        "start_time": datetime(2026, 2, 15, 19, 0, 0),
    }
    snap = {
        "spread_home": -3.5,
        "total": 148.0,
        "_best_spread_home": {"line_value": -3.5, "price": -110, "book": "DraftKings", "captured_at": datetime.now(timezone.utc)},
    }

    res_no_net = _build_model(None).analyze("evt_net_shadow", event_context=event, market_snapshot=dict(snap), relax_gates=True, persist=False)
    net_payload = {
        "asof_date": "2026-02-14",
        "is_neutral": False,
        "home": {"rank": 4, "game_quad": "Q2", "net_vs_kp_gap": -1, "q1_q2_games": 11, "bubble_urgency": 0},
        "away": {"rank": 45, "game_quad": "Q1", "net_vs_kp_gap": 12, "q1_q2_games": 9, "bubble_urgency": 1},
    }
    res_with_net = _build_model(net_payload).analyze("evt_net_shadow", event_context=event, market_snapshot=dict(snap), relax_gates=True, persist=False)

    assert res_with_net["debug"]["mu_spread_final"] == res_no_net["debug"]["mu_spread_final"]
    assert res_with_net["debug"]["mu_total_final"] == res_no_net["debug"]["mu_total_final"]
    assert res_with_net["debug"]["sigma_spread"] == res_no_net["debug"]["sigma_spread"]
    assert res_with_net["signals"]["ncaa_net"] == net_payload
    assert res_with_net["context"]["net_rank_home"] == 4
    assert res_with_net["context"]["net_rank_away"] == 45
    assert res_with_net["context"]["net_game_quad_away"] == "Q1"
    assert res_with_net["context"]["net_bubble_urgency_diff"] == -1
