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
    assert "s-maxage=30" in (resp.headers.get("cache-control") or "")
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
