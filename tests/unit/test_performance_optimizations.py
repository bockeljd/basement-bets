"""Unit tests for backend speed optimizations (connection reuse, GZip, caching, fast parsing, Today bundle)."""

import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

os.environ.setdefault("REQUIRE_DATABASE", "0")


def test_reuse_db_connection_shares_and_handles_nested():
    from src import database

    created = []

    def _fake_connect(*args, **kwargs):
        conn = MagicMock()
        conn.closed = 0
        conn.info.transaction_status = 0
        created.append(conn)
        return conn

    with patch.object(database.settings, "DATABASE_URL", "postgresql://localhost:5432/test"), patch(
        "src.database.psycopg2.connect", side_effect=_fake_connect
    ):
        with database.reuse_db_connection():
            with database.get_db_connection() as c1:
                assert len(created) == 1
                # Nested acquisition inside active c1 must open a dedicated fallback cleanly
                with database.get_db_connection() as c_nested:
                    assert c_nested is not c1
                    assert len(created) == 2
                c_nested.close.assert_called_once()
            # Sequential acquisition reuses c1 without opening another socket
            with database.get_db_connection() as c2:
                assert c2 is c1
                assert len(created) == 2
        # Exiting scope closes the pooled connection once
        created[0].close.assert_called_once()


def test_gzip_and_cached_json_headers_and_304():
    from src.api import app, _HTTP_CACHE, _cached_json
    from starlette.requests import Request

    _HTTP_CACHE.clear()
    scope = {"type": "http", "method": "GET", "path": "/api/test-cache", "headers": []}
    req1 = Request(scope)
    resp1 = _cached_json(req1, "k1", ttl_s=30, build_fn=lambda: {"hello": "world"}, swr_s=300)
    assert resp1.status_code == 200
    assert resp1.headers["Cache-Control"] == "public, max-age=30, s-maxage=30, stale-while-revalidate=300"
    etag = resp1.headers["ETag"]

    req2 = Request({"type": "http", "method": "GET", "path": "/api/test-cache", "headers": [(b"if-none-match", etag.encode())]})
    resp2 = _cached_json(req2, "k1", ttl_s=30, build_fn=lambda: {"changed": True}, swr_s=300)
    assert resp2.status_code == 304

    client = TestClient(app)
    with patch("src.api._build_data_health", return_value={"status": "success", "items": [{"source": f"s{i}", "notes": "x" * 80} for i in range(40)]}):
        _HTTP_CACHE.clear()
        r = client.get("/api/data-health", headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200
        assert r.headers.get("content-encoding") == "gzip"
        assert "s-maxage=60" in (r.headers.get("cache-control") or "")
        assert "stale-while-revalidate=600" in (r.headers.get("cache-control") or "")


def test_fast_parse_dt_iso_and_fallback():
    from src.analytics import _fast_parse_dt

    assert _fast_parse_dt("2026-11-30") == datetime(2026, 11, 30, 0, 0)
    assert _fast_parse_dt("2026-11-30T15:04:05Z", naive_utc=True) == datetime(2026, 11, 30, 15, 4, 5)
    assert _fast_parse_dt("2026-11-30T10:04:05-05:00", naive_utc=True) == datetime(2026, 11, 30, 15, 4, 5)
    assert _fast_parse_dt(date(2026, 11, 30)) == datetime(2026, 11, 30, 0, 0)
    parsed_text = _fast_parse_dt("Nov 30, 2026")
    assert parsed_text is not None and (parsed_text.year, parsed_text.month, parsed_text.day) == (2026, 11, 30)


def test_reconciliation_fast_date_bucketed_speed_and_accuracy():
    from src.services.bet_sync_service import compute_actuals_model_reconciliation

    base_day = date(2026, 1, 1)
    preds = []
    for i in range(1000):
        d = (base_day + timedelta(days=i % 120)).isoformat()
        preds.append(
            {
                "event_id": f"ev_{i}",
                "date_et": d,
                "sport": "NCAAM",
                "home_team": f"HomeTeam{i % 50}",
                "away_team": f"AwayTeam{i % 50}",
                "market_type": "SPREAD",
                "pick": "AWAY",
                "selection": f"AwayTeam{i % 50} +4.5",
                "bet_price": -110,
                "outcome": "WON",
            }
        )

    bets = []
    for j in range(2000):
        idx = j % 1000
        d = (base_day + timedelta(days=idx % 120)).isoformat()
        bets.append(
            {
                "id": j,
                "category": "Bet",
                "provider": "DraftKings",
                "sport": "NCAAM",
                "bet_type": "Spread",
                "date_et": d,
                "event_text": f"AwayTeam{idx % 50} @ HomeTeam{idx % 50}",
                "selection": f"AwayTeam{idx % 50} +4.5",
                "odds": -105,
                "wager": 100.0,
                "profit": 95.24,
                "status": "WON",
            }
        )

    t0 = time.perf_counter()
    res = compute_actuals_model_reconciliation(bets, preds)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5
    assert res["summary"]["matched_to_model"] == 2000
    assert res["summary"]["aligned_count"] == 2000


def test_live_score_enrichment_skips_espn_for_future_games():
    from src.api import _enrich_ncaam_board_with_live_scores

    future_start = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat().replace("+00:00", "Z")
    today_d = date.today()
    items = [{"id": "action:ncaam:1", "home_team": "Duke", "away_team": "UNC", "start_time": future_start, "day_et": today_d.isoformat()}]

    with patch("src.api._fetch_espn_live_scoreboard_date") as mock_fetch:
        _enrich_ncaam_board_with_live_scores(items, today_d, today_d + timedelta(days=2))
        mock_fetch.assert_not_called()


def test_slate_cte_placeholder_count():
    from src.utils.ncaam_slate import SLATE_CTE

    assert "?" not in SLATE_CTE
    transformed = SLATE_CTE.replace("%%", "")
    assert transformed.count("%s") == 2


def test_today_bundle_endpoint_shape():
    from src.api import app, _HTTP_CACHE

    _HTTP_CACHE.clear()
    client = TestClient(app)

    fake_board = [{"id": "ev1", "home_team": "Houston Christian", "away_team": "Western Illinois"}]
    fake_top = {"date": "2026-11-30", "days": 3, "picks": {"ev1": {"locked": True, "rec": {"selection": "Western Illinois +13.5"}}}}
    fake_pub = {"day": "2026-11-30", "status": "rolling", "picks": []}
    fake_prof = {"date": "2026-11-30", "matchups": []}
    fake_health = {"status": "success", "items": []}

    with patch("src.api._build_board_data", return_value=("board:NCAAM:2026-11-30:2026-12-02", lambda: fake_board)), patch(
        "src.api._get_ncaam_top_picks_data", return_value=fake_top
    ), patch("src.api._build_ncaam_publication_status_payload", return_value=fake_pub), patch(
        "src.api._build_matchup_profiles_payload", return_value=fake_prof
    ), patch("src.api._build_data_health", return_value=fake_health):
        resp = client.get("/api/ncaam/today-bundle?date=2026-11-30&days=3&limit_games=250")

    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {
        "date",
        "days",
        "board",
        "top_picks",
        "publication_status",
        "matchup_profiles",
        "data_health",
    }
    assert body["board"] == fake_board
    assert body["top_picks"] == fake_top
    assert body["publication_status"] == fake_pub
    assert "s-maxage=60" in (resp.headers.get("cache-control") or "")
    assert "stale-while-revalidate=600" in (resp.headers.get("cache-control") or "")


def test_top_picks_and_board_sql_single_base_events_cte():
    from src import api as api_mod
    from src import database as db_mod

    captured_sql = []

    class _FakeCur:
        def fetchall(self):
            return []

        def fetchone(self):
            return None

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_exec(_conn, sql, params=None):
        captured_sql.append(sql)
        return _FakeCur()

    api_mod._top_picks_cache.clear()
    with patch.object(db_mod, "get_db_connection", return_value=_FakeConn()), patch.object(
        db_mod, "_exec", side_effect=_fake_exec
    ), patch.object(api_mod, "_ingest_league_odds_window", return_value=0):
        api_mod._get_ncaam_top_picks_data(date="2026-11-30", days=3, limit_games=50, refresh=True)
        _, board_builder = api_mod._build_board_data(league="NCAAM", date="2026-11-30", days=3, live=False)
        board_builder()

    base_queries = [sql for sql in captured_sql if "base_events" in sql]
    assert len(base_queries) == 2
    for sql in base_queries:
        assert "WITH bounds AS" in sql
        assert sql.count("FROM events e") == 1
        assert sql.count("END AS src_rank") == 1



def test_live_board_matches_american_eagles_to_espn():
    from src.api import _norm_live_team_key

    assert _norm_live_team_key("American Eagles") == _norm_live_team_key("American University Eagles")
    assert _norm_live_team_key("Maryland Terrapins") != _norm_live_team_key("Loyola Maryland Greyhounds")


def test_prefetch_recent_odds_and_distinct_on_dedup(monkeypatch):
    from contextlib import contextmanager
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2

    monkeypatch.setenv("REQUIRE_DATABASE", "1")
    queries = []
    batch_rows = [
        {"event_id": "ev_1", "book": "DraftKings", "market_type": "SPREAD", "side": "HOME", "line_value": -4.5, "price": -110, "captured_at": "2026-12-07T18:00:00Z"},
        {"event_id": "ev_2", "book": "FanDuel", "market_type": "TOTAL", "side": "OVER", "line_value": 144.5, "price": -108, "captured_at": "2026-12-07T18:00:00Z"},
    ]
    fallback_rows = [
        {"book": "DraftKings", "market_type": "SPREAD", "side": "AWAY", "line_value": 3.5, "price": -110, "captured_at": "2026-12-07T18:00:00Z"},
    ]

    class _Cur:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    @contextmanager
    def _conn():
        yield object()

    def _fake_exec(_c, sql, params=None):
        queries.append((sql, params))
        return _Cur(batch_rows if len(queries) == 1 else fallback_rows)

    monkeypatch.setattr("src.models.ncaam_market_first_model_v2.get_db_connection", _conn)
    monkeypatch.setattr("src.models.ncaam_market_first_model_v2._exec", _fake_exec)

    model = NCAAMMarketFirstModelV2()
    assert model.prefetch_recent_odds(["ev_1", "ev_2", "ev_1", "ev_3"]) == 3
    assert len(queries) == 1
    assert "SELECT DISTINCT ON (event_id, lower(book), market_type, side)" in queries[0][0]
    assert queries[0][1] == (["ev_1", "ev_2", "ev_3"],)

    # Prefetched hits (including empty event ev_3) make zero DB calls
    assert len(model._get_all_recent_odds("ev_1")) == 1
    assert len(model._get_all_recent_odds("ev_2")) == 1
    assert model._get_all_recent_odds("ev_3") == []
    assert len(queries) == 1

    # Unprefetched fallback uses per-event DISTINCT ON
    uncached = model._get_all_recent_odds("ev_uncached")
    assert len(uncached) == 1
    assert len(queries) == 2
    assert "SELECT DISTINCT ON (lower(book), market_type, side)" in queries[1][0]


def test_odds_client_timestamp_only_cache_fresh_and_active_window_first(monkeypatch):
    from src.models.odds_client import OddsAPIClient

    monkeypatch.setenv("REQUIRE_DATABASE", "1")
    oac = OddsAPIClient()
    ts_calls = []

    monkeypatch.setattr(oac, "_load_quota_state", lambda: {"month_credits_used": 0, "day_credits_used": 0})
    monkeypatch.setattr(oac, "get_budget_status", lambda: {"month_credits_used": 0, "monthly_budget": 460})
    monkeypatch.setattr(oac, "_read_cache_entry", lambda k: (_ for _ in ()).throw(AssertionError("Should not read full cache blob")))
    monkeypatch.setattr(oac, "_read_cache_timestamp", lambda k: (ts_calls.append(k), time.time() - 1200.0)[1])

    # 1. No upcoming games returns immediately before checking api_cache
    monkeypatch.setattr(oac, "_active_ncaam_tip_window", lambda horizon_hours=10: (0, None))
    res_idle = oac.fetch_ncaam_sharp_odds_budgeted()
    assert res_idle["status"] == "no_upcoming_games"
    assert ts_calls == []

    # 2. Fresh cache uses timestamp-only check without reading api_cache.response
    monkeypatch.setattr(oac, "_active_ncaam_tip_window", lambda horizon_hours=10: (4, 120.0))
    res_fresh = oac.fetch_ncaam_sharp_odds_budgeted()
    assert res_fresh["status"] == "cache_fresh"
    assert res_fresh["events"] == []
    assert len(ts_calls) == 1


def test_grading_skips_calibration_rebuild_when_zero_graded_and_fresh(monkeypatch):
    from src.services.grading_service import GradingService

    svc = GradingService()
    monkeypatch.setattr("src.services.grading_service.find_pending_backfill_dates", lambda conn, max_dates=10: {})
    monkeypatch.setattr(svc, "_ingest_latest_scores", lambda *a, **kw: 0)
    monkeypatch.setattr(svc, "_compute_clv_for_started_games", lambda **kw: 0)
    monkeypatch.setattr(svc, "_repair_invalid_zero_zero_results", lambda: None)
    monkeypatch.setattr(svc, "_fetch_unreflected_graded_results", lambda **kw: [])
    monkeypatch.setattr("src.services.live_calibration_service.grade_pending_live_snapshots", lambda: 0)
    monkeypatch.setattr("src.services.live_calibration_service.get_active_live_calibration", lambda: {"active": True})

    cal_calls = []
    adapt_calls = []
    monkeypatch.setattr("scripts.build_winprob_calibration_ncaam.rebuild_pregame_winprob_calibration", lambda **kw: cal_calls.append(kw))
    monkeypatch.setattr("src.services.archetype_learning_service.rebuild_adaptive_model_learning", lambda **kw: adapt_calls.append(kw))

    # Case A: graded=0 & cache fresh -> skip both heavy rebuilds
    monkeypatch.setattr(svc, "_evaluate_db_predictions", lambda **kw: (0, []))
    monkeypatch.setattr(svc, "_is_adaptive_learning_stale", lambda max_age_hours=6: False)
    svc.grade_predictions(skip_clv=True)
    assert cal_calls == [] and adapt_calls == []

    # Case B: graded=0 & cache stale -> run rebuilds
    monkeypatch.setattr(svc, "_is_adaptive_learning_stale", lambda max_age_hours=6: True)
    svc.grade_predictions(skip_clv=True)
    assert len(cal_calls) == 1 and len(adapt_calls) == 1

    # Case C: graded=1 -> run rebuilds
    monkeypatch.setattr(svc, "_evaluate_db_predictions", lambda **kw: (1, [{"event_id": "e1"}]))
    svc.grade_predictions(skip_clv=True)
    assert len(cal_calls) == 2 and len(adapt_calls) == 2


def test_archetype_learning_q_all_games_projects_compact_jsonb(monkeypatch):
    from contextlib import contextmanager
    from src.services.archetype_learning_service import rebuild_adaptive_model_learning

    monkeypatch.setenv("REQUIRE_DATABASE", "1")
    seen_sql = []

    class _Cur:
        def fetchall(self):
            return []

    @contextmanager
    def _conn():
        yield object()

    def _fake_exec(_c, sql, params=None):
        seen_sql.append(sql)
        return _Cur()

    monkeypatch.setattr("src.database.get_db_connection", _conn)
    monkeypatch.setattr("src.database._exec", _fake_exec)
    rebuild_adaptive_model_learning(persist=False)

    all_games_sql = [s for s in seen_sql if "FROM daily_top_picks" in s]
    assert len(all_games_sql) == 1
    assert "jsonb_build_object(" in all_games_sql[0]
    assert "d.context_json," not in all_games_sql[0]


def test_kenpom_client_caches_asof_player_agg_and_team_players(monkeypatch):
    from contextlib import contextmanager
    from src.services.kenpom_client import KenPomClient

    KenPomClient._ASOF_DATE_CACHE.clear()
    KenPomClient._ALL_PLAYER_AGG_CACHE.clear()
    KenPomClient._TEAM_BT_PLAYERS_CACHE.clear()
    KenPomClient._TEAM_KP_PLAYERS_CACHE.clear()

    queries = []

    class _Cur:
        def __init__(self, rows):
            self._rows = rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return self._rows

    @contextmanager
    def _conn():
        yield object()

    def _fake_exec(_c, sql, params=None):
        queries.append(sql)
        if "SELECT MAX(asof_date)" in sql:
            return _Cur([{"d": "2026-12-07"}])
        if "FROM kenpom_team_player_agg_daily" in sql:
            return _Cur([
                {"team_name": "Duke", "asof_date": "2026-12-07", "n_players": 9, "minutes_weight_sum": 200.0,
                 "ortg_w": 115.0, "usage_w": 20.0, "efg_w": 55.0, "ts_w": 58.0, "ast_rate_w": 18.0,
                 "reb_rate_w": 12.0, "tov_rate_w": 15.0, "ft_rate_w": 34.0, "three_par_w": 40.0, "top7_minutes_pct": 88.0},
                {"team_name": "North Carolina", "asof_date": "2026-12-07", "n_players": 9, "minutes_weight_sum": 200.0,
                 "ortg_w": 112.0, "usage_w": 20.0, "efg_w": 53.0, "ts_w": 56.0, "ast_rate_w": 17.0,
                 "reb_rate_w": 13.0, "tov_rate_w": 16.0, "ft_rate_w": 32.0, "three_par_w": 38.0, "top7_minutes_pct": 86.0},
            ])
        if "FROM bt_player_stats_daily" in sql:
            return _Cur([
                {"player_name": "P1", "team_text": "Duke", "gp": 8, "min_pct": 75.0, "ortg": 120.0, "usg": 24.0, "porpag": 4.2, "bpm": 8.0},
            ])
        return _Cur([])

    monkeypatch.setattr("src.services.kenpom_client.get_db_connection", _conn)
    monkeypatch.setattr("src.services.kenpom_client._exec", _fake_exec)

    kp = KenPomClient()
    monkeypatch.setattr(kp.matcher, "find_source_name", lambda nm, tbl, col: nm)

    # 4 calls across 2 teams -> only 1 asof lookup + 1 bulk player_agg query
    assert kp.get_team_player_agg("Duke")["ortg_w"] == 115.0
    assert kp.get_team_player_agg("North Carolina")["ortg_w"] == 112.0
    assert kp.get_team_player_agg("Duke")["ortg_w"] == 115.0
    assert kp.get_team_player_agg("North Carolina")["ortg_w"] == 112.0
    assert sum("kenpom_team_player_agg_daily" in q for q in queries) == 2  # MAX(asof) + 1 bulk SELECT

    # Repeated team player stats lookup hits cache after first call
    assert len(kp.get_player_stats_for_team("Duke", limit=15)) == 1
    assert len(kp.get_player_stats_for_team("Duke", limit=15)) == 1
    assert sum("SELECT player_name" in q and "FROM bt_player_stats_daily" in q for q in queries) == 1
    assert sum("SELECT MAX(asof_date)" in q and "bt_player_stats_daily" in q for q in queries) == 1


def test_financials_and_history_server_caches_and_invalidation(monkeypatch):
    from src import api as api_mod
    from src import database as db_mod

    monkeypatch.setenv("REQUIRE_DATABASE", "1")
    api_mod._FINANCIALS_CACHE.clear()
    api_mod._PERF_RESPONSE_CACHE.clear()
    client = TestClient(api_mod.app)

    fake_engine = MagicMock()
    fake_engine.get_financial_summary.return_value = {"total_in_play": 50.0, "realized_profit": 12.5}
    api_mod.app.dependency_overrides[api_mod.get_current_user] = lambda: {"sub": "u1"}
    try:
        with patch("src.api.get_analytics_engine", return_value=fake_engine) as mock_eng:
            r1 = client.get("/api/financials", headers={"X-BASEMENT-KEY": os.environ.get("BASEMENT_PASSWORD", "Xavier")})
            r2 = client.get("/api/financials", headers={"X-BASEMENT-KEY": os.environ.get("BASEMENT_PASSWORD", "Xavier")})
            assert r1.status_code == 200 and r2.status_code == 200
            assert r1.headers.get("cache-control") == "private, max-age=30, stale-while-revalidate=120"
            assert mock_eng.call_count == 1
            assert fake_engine.get_financial_summary.call_count == 1

            api_mod.invalidate_analytics_cache("u1")
            r3 = client.get("/api/financials", headers={"X-BASEMENT-KEY": os.environ.get("BASEMENT_PASSWORD", "Xavier")})
            assert r3.status_code == 200
            assert fake_engine.get_financial_summary.call_count == 2

        hist_row = {"id": "p1", "sport": "NCAAM", "day_et": "2026-12-07", "selection": "Duke -4.5"}
        with patch.object(
            db_mod, "fetch_recommended_history_canonical", return_value=[hist_row]
        ) as mock_hist, patch.object(db_mod, "fetch_model_history", return_value=[]):
            h1 = client.get(
                "/api/research/history?sport=NCAAM&season=2026-27&limit=20000&lookback_days=400",
                headers={"X-BASEMENT-KEY": os.environ.get("BASEMENT_PASSWORD", "Xavier")},
            )
            h2 = client.get(
                "/api/research/history?sport=NCAAM&season=2026-27&limit=20000&lookback_days=400",
                headers={"X-BASEMENT-KEY": os.environ.get("BASEMENT_PASSWORD", "Xavier")},
            )
            assert h1.status_code == 200 and h2.status_code == 200
            assert h1.headers.get("cache-control") == "no-store, max-age=0"
            assert mock_hist.call_count == 1
    finally:
        api_mod.app.dependency_overrides.clear()


def test_live_scores_endpoint_zero_db_and_espn_name_matching(monkeypatch):
    from src import api as api_mod
    from src import database as db_mod

    assert api_mod._norm_live_team_key("Long Beach State 49ers") == api_mod._norm_live_team_key("Long Beach State Beach")
    assert api_mod._norm_live_team_key("Loyola (IL) Ramblers") == api_mod._norm_live_team_key("Loyola Chicago Ramblers")

    fake_espn = [
        {
            "espn_id": "401001",
            "home_variants": {"illinoisstateredbirds", "illinoisstate"},
            "away_variants": {"longbeachstatebeach", "longbeachstate"},
            "live_status": "IN_PROGRESS",
            "final": False,
            "home_score": 41,
            "away_score": 38,
            "home_score_1h": 35,
            "away_score_1h": 31,
            "period": 2,
            "clock": "14:22",
            "status_detail": "14:22 - 2nd",
        },
        {
            "espn_id": "401002",
            "home_variants": {"howardbison", "howard"},
            "away_variants": {"loyolachicagoramblers", "loyolachicago"},
            "live_status": "HALFTIME",
            "final": False,
            "home_score": 30,
            "away_score": 33,
            "home_score_1h": 30,
            "away_score_1h": 33,
            "period": 1,
            "clock": "0:00",
            "status_detail": "Halftime",
        },
    ]

    board = [
        {
            "id": "action:ncaam:1",
            "day_et": "2026-12-10",
            "home_team": "Illinois State Redbirds",
            "away_team": "Long Beach State 49ers",
            "start_time": datetime.now(timezone.utc).isoformat(),
            "status": "inprogress",
            "final": None,
            "total_line": 144.5,
            "home_spread": -6.5,
        },
        {
            "id": "action:ncaam:2",
            "day_et": "2026-12-10",
            "home_team": "Howard Bison",
            "away_team": "Loyola (IL) Ramblers",
            "start_time": datetime.now(timezone.utc).isoformat(),
            "status": "inprogress",
            "final": None,
            "total_line": 140.5,
            "home_spread": 4.5,
        },
    ]

    with patch("src.api._fetch_espn_live_scoreboard_date", return_value=fake_espn), patch(
        "src.services.live_calibration_service.maybe_record_live_snapshots", return_value=None
    ):
        api_mod._enrich_ncaam_board_with_live_scores(board, date(2026, 12, 10), date(2026, 12, 10))

    assert board[0]["home_score"] == 41 and board[0]["away_score"] == 38
    assert board[0]["live_status"] == "IN_PROGRESS" and board[0]["clock"] == "14:22"
    assert board[1]["home_score"] == 30 and board[1]["away_score"] == 33
    assert board[1]["live_status"] == "HALFTIME"

    client = TestClient(api_mod.app)
    with patch.object(db_mod, "get_db_connection", side_effect=AssertionError("DB must not be called")), patch(
        "src.api._fetch_espn_live_scoreboard_date", return_value=fake_espn
    ):
        resp = client.get("/api/ncaam/live-scores?date=2026-12-10")
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"
        data = resp.json()
        assert data["date"] == "2026-12-10"
        assert len(data["games"]) == 2
        assert sorted(data["games"][0]["away_variants"]) == ["longbeachstate", "longbeachstatebeach"]


def test_build_team_mapper_rolls_back_on_missing_optional_table(monkeypatch):
    from src.services import edge_engine_ncaab as ee

    conn = MagicMock()
    tx_aborted = {"flag": False}

    def _fake_exec(_conn, sql, params=None):
        if "bt_team_features_daily" in sql:
            tx_aborted["flag"] = True
            raise RuntimeError('relation "bt_team_features_daily" does not exist')
        if tx_aborted["flag"]:
            raise RuntimeError("current transaction is aborted")
        cur = MagicMock()
        cur.fetchall.return_value = [("Houston",), ("Illinois",)]
        return cur

    def _fake_rollback():
        tx_aborted["flag"] = False

    conn.rollback.side_effect = _fake_rollback
    monkeypatch.setattr(ee, "_exec", _fake_exec)

    mapper = ee.build_team_mapper(conn)
    assert conn.rollback.call_count == 1
    assert mapper("Houston Cougars") == "Houston"
    assert mapper("Illinois Fighting Illini") == "Illinois"


def test_collect_new_alerts_filters_and_dedupes(monkeypatch):
    from scripts.mac_pick_alerts import collect_new_alerts, resolve_status_url

    monkeypatch.delenv("BASEMENT_BETS_URL", raising=False)
    assert resolve_status_url(None, "2026-12-10").endswith("/api/ncaam/publication-status?date=2026-12-10")

    payload = {
        "day": "2026-12-10",
        "picks": [
            {
                "event_id": "evt-1",
                "selection": "Lamar Cardinals -1.5",
                "market_type": "spread",
                "bet_line": -1.5,
                "bet_price": -105,
                "book": "FanDuel",
                "home_team": "Portland Pilots",
                "away_team": "Lamar Cardinals",
                "recommendation": {
                    "bet_timing": {"action": "BET_NOW", "reason": "Best price"}
                },
            },
            {
                "event_id": "evt-seen",
                "selection": "OVER 140.5",
                "market_type": "TOTAL",
                "bet_line": 140.5,
                "bet_price": -110,
                "book": "DraftKings",
            },
        ],
        "provisional": [
            {
                "event_id": "evt-2",
                "selection": "Duke -4.5",
                "market_type": "SPREAD",
                "bet_line": -4.5,
                "bet_price": -110,
                "book": "DraftKings",
                "bet_timing": {"action": "BET_NOW", "reason": "Lineup confirmed"},
            },
            {
                "event_id": "evt-3",
                "selection": "Kansas -2.5",
                "market_type": "SPREAD",
                "bet_timing": {"action": "WAIT_LINEUPS", "reason": "Injury news pending"},
            },
            {
                "event_id": "evt-4",
                "selection": "UNDER 135.5",
                "market_type": "TOTAL",
                "bet_timing": {"action": "MONITOR", "reason": "Wait for market"},
            },
        ],
    }
    seen_keys = {"2026-12-10|LOCKED|evt-seen|TOTAL|OVER 140.5"}

    alerts = collect_new_alerts(payload, seen_keys)
    assert len(alerts) == 2
    assert [(a["alert_kind"], a["event_id"], a["market_type"]) for a in alerts] == [
        ("LOCKED", "evt-1", "SPREAD"),
        ("BET_NOW", "evt-2", "SPREAD"),
    ]
    assert alerts[0]["bet_timing"]["action"] == "BET_NOW"


def test_init_snapshots_and_game_results_db_decoupled(monkeypatch):
    from contextlib import contextmanager
    import src.database as db

    executed = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            executed.append(str(sql))

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

    @contextmanager
    def _fake_admin_conn():
        yield FakeConn()

    monkeypatch.setattr(db, "get_admin_db_connection", _fake_admin_conn)

    db.init_snapshots_db()
    assert executed
    assert not any("game_results" in stmt.lower() for stmt in executed)

    executed.clear()
    db.init_game_results_db()
    joined = "\n".join(executed).lower()
    assert "create table if not exists game_results" in joined
    assert "home_score_1h" in joined
    assert "away_score_1h" in joined


def test_live_scores_etag_ignores_fetched_at_and_returns_304():
    from src.api import app

    client = TestClient(app)
    sample_games = [
        {
            "espn_id": "401",
            "home_team": "Duke",
            "away_team": "UNC",
            "home_variants": ["duke"],
            "away_variants": ["unc"],
            "live_status": "in",
            "final": False,
            "home_score": 40,
            "away_score": 38,
            "home_score_1h": 35,
            "away_score_1h": 33,
            "period": 2,
            "clock": "18:00",
            "status_detail": "2nd 18:00",
        }
    ]
    with patch("src.api._fetch_espn_live_scoreboard_date", return_value=sample_games):
        r1 = client.get("/api/ncaam/live-scores?date=2026-12-22&days=1")
        assert r1.status_code == 200
        assert r1.headers.get("cache-control") == "no-cache"
        etag = r1.headers.get("etag")
        assert etag

        r2 = client.get(
            "/api/ncaam/live-scores?date=2026-12-22&days=1",
            headers={"If-None-Match": etag},
        )
        assert r2.status_code == 304
        assert r2.content == b""
        assert r2.headers.get("etag") == etag
        assert r2.headers.get("cache-control") == "no-cache"

        # Changed score yields a new ETag and 200
        changed_games = [{**sample_games[0], "home_score": 42}]
        with patch("src.api._fetch_espn_live_scoreboard_date", return_value=changed_games):
            r3 = client.get(
                "/api/ncaam/live-scores?date=2026-12-22&days=1",
                headers={"If-None-Match": etag},
            )
            assert r3.status_code == 200
            assert r3.headers.get("etag") != etag


def test_slim_pick_context_preserves_ui_fields_and_drops_noise():
    from src.api import _slim_pick_context

    raw = {
        "fair_spread_home": -6.123456,
        "fair_total": 144.8765,
        "w_base": 0.25,
        "w_hasla": 0.15,
        "w_kp": 0.6,
        "closest_lean": {"selection": "Duke -5.5", "edge": 0.02345, "unused": None},
        "internal_debug_blob": "x" * 500,
        "line_at_prediction_spread_home": -5.5,
        "kp_hca": None,
        "sos_adj": None,
        "projected_score": {"home": 75.4321, "away": 69.1234, "extra": None},
    }
    slim = _slim_pick_context(raw)
    assert slim["fair_spread_home"] == -6.123
    assert slim["fair_total"] == 144.876
    assert slim["w_base"] == 0.25
    assert slim["closest_lean"] == {"selection": "Duke -5.5", "edge": 0.023}
    assert slim["projected_score"] == {"home": 75.432, "away": 69.123}
    assert "internal_debug_blob" not in slim
    assert "line_at_prediction_spread_home" not in slim
    assert "kp_hca" not in slim
    assert "sos_adj" not in slim


def test_council_verdict_bulk_cache_queries_db_once():
    from contextlib import contextmanager
    from src.models import ncaam_market_first_model_v2 as m_mod

    model = m_mod.NCAAMMarketFirstModelV2()
    calls = []

    class _FakeCur:
        def fetchall(self):
            return [
                ({"ev_1": {"verdict": "BULLISH", "delta": 0.5}},),
                ({"ev_1": {"verdict": "OLD", "delta": -1.0}, "ev_2": {"verdict": "CAUTION", "delta": -0.2}},),
            ]

    class _FakeConn:
        pass

    @contextmanager
    def _fake_get_conn():
        yield _FakeConn()

    def _fake_exec(_conn, sql, params=None):
        calls.append(sql)
        return _FakeCur()

    with patch.object(m_mod, "get_db_connection", _fake_get_conn), patch.object(
        m_mod, "_exec", side_effect=_fake_exec
    ):
        v1 = model._get_council_verdict("ev_1")
        v2 = model._get_council_verdict("ev_2")
        v3 = model._get_council_verdict("ev_missing")

    assert len(calls) == 1
    assert v1 == {"verdict": "BULLISH", "delta": 0.5}
    assert v2 == {"verdict": "CAUTION", "delta": -0.2}
    assert v3 is None


def test_prune_db_retention_neon_free_defaults():
    import inspect
    from src.scripts import prune_db_retention as pdr

    assert inspect.signature(pdr.reclaim_space).parameters["auto_compact_mb"].default == 320
    assert inspect.signature(pdr.run_retention).parameters["auto_compact_mb"].default == 320
    src_text = inspect.getsource(pdr.reclaim_space)
    assert "threshold_bytes = 8 * 1024 * 1024" in src_text


def test_net_ratings_client_caches_per_conn():
    from src.services import ncaa_net_client as net_mod

    net_mod.NetRatingsClient.clear_cache()
    client = net_mod.NetRatingsClient()
    exec_calls = []

    class _FakeCur:
        def __init__(self, rows=None, one=None):
            self._rows = rows or []
            self._one = one

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._rows

    def _fake_exec(_conn, sql, params=None):
        exec_calls.append(sql)
        if "MAX(asof_date)" in sql:
            return _FakeCur(one={"d": "2026-12-22"})
        return _FakeCur(
            rows=[
                {
                    "school": "Duke",
                    "rank": 5,
                    "prev": 6,
                    "record": "10-1",
                    "conf": "ACC",
                    "home": "6-0",
                    "road": "2-1",
                    "neutral": "2-0",
                    "quad1": "3-1",
                    "quad2": "2-0",
                    "quad3": "2-0",
                    "quad4": "3-0",
                    "asof_date": "2026-12-22",
                }
            ]
        )

    conn1 = object()
    conn2 = object()
    with patch("src.database._exec", side_effect=_fake_exec):
        for _ in range(50):
            assert client.get_team_net("Duke", conn=conn1)["rank"] == 5
        assert len(exec_calls) == 2  # 1 MAX(asof_date) + 1 SELECT rows

        # A distinct connection reloads cleanly (cached per conn object)
        assert client.get_team_net("Duke", conn=conn2)["rank"] == 5
        assert len(exec_calls) == 4


def test_store_odds_snapshots_dedups_plateau_open_and_action_book():
    from contextlib import contextmanager
    from src import database as db_mod

    t1 = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 22, 15, 30, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)

    existing_rows = [
        # action_open already stored with same line/price -> skip insert
        (10, "ev1", "action_open", "SPREAD", "HOME", -5.5, -110, t1, 1),
        # DraftKings flat plateau (2 identical rows) -> UPDATE captured_at on row 21
        (21, "ev1", "DraftKings", "SPREAD", "HOME", -5.5, -110, t2, 1),
        (20, "ev1", "DraftKings", "SPREAD", "HOME", -5.5, -110, t1, 2),
        # FanDuel line moved -> INSERT new row
        (31, "ev1", "FanDuel", "SPREAD", "HOME", -5.0, -110, t2, 1),
        (30, "ev1", "FanDuel", "SPREAD", "HOME", -5.0, -110, t1, 2),
    ]

    executed_values = []

    class _FakeCur:
        def __init__(self):
            self.rowcount = 0

        def execute(self, sql, params=None):
            self._last_sql = sql

        def fetchall(self):
            return existing_rows

    class _FakeConn:
        def __init__(self):
            self._cur = _FakeCur()

        def cursor(self):
            return self._cur

        def commit(self):
            pass

        def rollback(self):
            pass

    fake_conn = _FakeConn()

    @contextmanager
    def _fake_get_conn():
        yield fake_conn

    def _fake_exec_values(cur, sql, argslist, **kwargs):
        executed_values.append((sql.strip().splitlines()[0], list(argslist)))
        cur.rowcount = len(argslist)

    snaps = [
        {"event_id": "ev1", "book": "action_book_2988", "market_type": "SPREAD", "side": "HOME", "line_value": -5.5, "price": -110, "captured_at": t3},
        {"event_id": "ev1", "book": "action_open", "market_type": "SPREAD", "side": "HOME", "line_value": -5.5, "price": -110, "captured_at": t3},
        {"event_id": "ev1", "book": "DraftKings", "market_type": "SPREAD", "side": "HOME", "line_value": -5.5, "price": -110, "captured_at": t3},
        {"event_id": "ev1", "book": "FanDuel", "market_type": "SPREAD", "side": "HOME", "line_value": -5.5, "price": -108, "captured_at": t3},
    ]

    with patch.object(db_mod, "get_db_connection", _fake_get_conn), patch(
        "psycopg2.extras.execute_values", side_effect=_fake_exec_values
    ):
        total = db_mod.store_odds_snapshots(snaps)

    assert total == 2  # 1 in-place UPDATE (DK) + 1 INSERT (FD)
    updates = [args for head, args in executed_values if head.startswith("UPDATE")]
    inserts = [args for head, args in executed_values if head.startswith("INSERT")]
    assert len(updates) == 1 and updates[0] == [(t3, 21)]
    assert len(inserts) == 1 and len(inserts[0]) == 1 and inserts[0][0][1] == "FanDuel"


def test_action_enrichment_stores_slim_payload():
    from contextlib import contextmanager
    from src.services import action_enrichment_service as aes

    svc = aes.ActionEnrichmentService()
    captured = []

    class _FakeConn:
        def commit(self):
            pass

        def rollback(self):
            pass

    @contextmanager
    def _fake_get_conn():
        yield _FakeConn()

    def _fake_exec(_conn, sql, params=None):
        captured.append(params)

    big_game = {
        "id": 999111,
        "num_bets": 12450,
        "status": "scheduled",
        "markets": {"huge": "x" * 10000},
        "teams": [{"name": "A"}, {"name": "B"}],
    }
    with patch.object(aes, "get_db_connection", _fake_get_conn), patch.object(
        aes, "_exec", side_effect=_fake_exec
    ):
        svc._store_raw_enrichment("action:ncaam:999111", big_game)

    assert len(captured) == 1
    payload = json.loads(captured[0][3])
    assert payload == {"id": 999111, "num_bets": 12450, "status": "scheduled"}


def test_referee_assignments_bulk_cache_queries_once(monkeypatch):
    from contextlib import contextmanager
    from src.models import ncaam_market_first_model_v2 as m_mod

    monkeypatch.setenv("REQUIRE_DATABASE", "1")
    model = m_mod.NCAAMMarketFirstModelV2()
    calls = []

    class _FakeCur:
        def fetchall(self):
            return [
                {"event_id": "ev_a", "referee_1": "Ref One", "referee_2": None, "referee_3": None, "crew_avg_fouls": 38.5, "fetched_at": None},
                {"event_id": "ev_b", "referee_1": "Ref Two", "referee_2": None, "referee_3": None, "crew_avg_fouls": 34.0, "fetched_at": None},
            ]

    class _FakeConn:
        pass

    @contextmanager
    def _fake_get_conn():
        yield _FakeConn()

    def _fake_exec(_conn, sql, params=None):
        calls.append(sql)
        return _FakeCur()

    with patch.object(m_mod, "get_db_connection", _fake_get_conn), patch.object(
        m_mod, "_exec", side_effect=_fake_exec
    ):
        assert model._get_referee_assignment_cached("ev_a")["crew_avg_fouls"] == 38.5
        assert model._get_referee_assignment_cached("ev_b")["referee_1"] == "Ref Two"
        assert model._get_referee_assignment_cached("ev_missing") == {}

    assert len(calls) == 1







