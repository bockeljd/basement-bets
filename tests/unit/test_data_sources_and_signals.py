import json
from contextlib import contextmanager
from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import brotli
import pytest
from fastapi.testclient import TestClient

from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.scripts.ingest_kenpom import parse_kenpom_csv_text
from src.services.action_enrichment_service import ActionEnrichmentService
from src.services.espn_ncaa_client import ESPNNCAAClient
from src.services.haslametrics_client import (
    _decode_response_bytes,
    compute_matchup_projection,
    parse_haslametrics_xml,
)
from src.services.injury_service import InjuryService
from scripts.build_winprob_calibration_ncaam import Obs, fit_calibration_artifact


def test_haslametrics_xml_parse_brotli_and_projection():
    xml_sample = """<?xml version="1.0" encoding="utf-8"?>
    <ratings>
      <dt md="1111" />
      <av e="109.5" u="70.0" />
      <ha e="4.2" u="0.1" />
      <mr rk="1" t="Texas A&amp;M" c="SEC" w="2" l="0" oe="122.0" de="94.0" ou="72.0" du="70.0" ap="-999" sos="999" mom="0.2" inc="0.1" />
      <mr rk="45" t="Montana St." c="BigSky" w="1" l="1" oe="105.0" de="108.0" ou="68.0" du="68.0" ap="0.4" sos="-0.1" mom="0.0" inc="0.0" />
    </ratings>"""

    compressed = brotli.compress(xml_sample.encode("utf-8"))
    decoded = _decode_response_bytes(compressed, headers={"Content-Encoding": "br"})
    assert "<mr " in decoded

    parsed = parse_haslametrics_xml(decoded, fallback_date="2026-11-11")
    assert parsed["asof_date"].endswith("-11-11")
    assert len(parsed["teams"]) == 2
    home = parsed["teams"][0]
    away = parsed["teams"][1]
    assert home["team_name"] == "Texas A&M"
    assert home["ap"] is None
    assert home["sos"] is None
    assert home["net_eff"] == pytest.approx(28.0)

    proj = compute_matchup_projection(home, away, neutral_site=False)
    assert proj is not None
    assert proj["margin"] > 20.0
    assert proj["total"] > 140.0
    assert "-" in proj["projected_score"]

    with pytest.raises(ValueError):
        parse_haslametrics_xml("<!DOCTYPE html><html><body>Sorry, you have been blocked</body></html>")


def test_action_splits_v2_pregame_preference_and_v1_fallback():
    v2_game = {
        "id": 123456,
        "markets": {
            "15": {
                "event": {
                    "spread": [
                        {
                            "side": "home",
                            "value": -5.5,
                            "is_live": True,
                            "bet_info": {"tickets": {"percent": 80}, "money": {"percent": 80}},
                        },
                        {
                            "side": "home",
                            "value": -4.5,
                            "is_live": False,
                            "bet_info": {"tickets": {"percent": 32}, "money": {"percent": 68}},
                        },
                        {
                            "side": "away",
                            "value": 4.5,
                            "is_live": False,
                            "bet_info": {"tickets": {"percent": 68}, "money": {"percent": 32}},
                        },
                    ],
                    "total": [
                        {
                            "side": "over",
                            "value": 152.5,
                            "is_live": False,
                            "bet_info": {"tickets": {"percent": 55}, "money": {"percent": 72}},
                        },
                        {
                            "side": "under",
                            "value": 152.5,
                            "is_live": False,
                            "bet_info": {"tickets": {"percent": 45}, "money": {"percent": 28}},
                        },
                    ],
                }
            }
        },
    }

    rows = ActionEnrichmentService.parse_splits_from_game(v2_game)
    by_key = {(r["market"], r["selection"]): r for r in rows}

    # Pregame row (-4.5, is_live=False) wins over live row
    assert by_key[("SPREAD", "HOME")]["line"] == -4.5
    assert by_key[("SPREAD", "HOME")]["bet_pct"] == 32
    assert by_key[("SPREAD", "HOME")]["handle_pct"] == 68
    assert by_key[("SPREAD", "HOME")]["sharp_indicator"] == "RLM"
    assert by_key[("TOTAL", "OVER")]["sharp_indicator"] == "SHARP_MONEY"

    v1_legacy_game = {
        "id": 999,
        "odds": [
            {
                "spread_home": -3.0,
                "total": 144.0,
                "spread_home_public": 40,
                "spread_away_public": 60,
                "spread_home_money": 62,
                "spread_away_money": 38,
                "ml_home_public": 55,
                "ml_away_public": 45,
                "ml_home_money": 50,
                "ml_away_money": 50,
            }
        ],
    }
    legacy_rows = ActionEnrichmentService.parse_splits_from_game(v1_legacy_game)
    assert any(r["market"] == "SPREAD" and r["selection"] == "HOME" and r["handle_pct"] == 62 for r in legacy_rows)


def test_espn_extract_officials_and_injuries():
    summary = {
        "gameInfo": {
            "officials": [
                {"displayName": "Ted Valentine"},
                {"fullName": "Roger Ayers"},
                {"displayName": "Doug Sirmons"},
            ]
        },
        "injuries": [
            {
                "team": {"displayName": "Michigan State Spartans"},
                "injuries": [
                    {
                        "athlete": {"displayName": "Jeremy Fears", "position": {"abbreviation": "G"}},
                        "status": "Out",
                        "shortComment": "Ankle",
                    }
                ],
            }
        ],
    }

    refs = ESPNNCAAClient.extract_officials_from_summary(summary)
    assert refs == ["Ted Valentine", "Roger Ayers", "Doug Sirmons"]

    injs = ESPNNCAAClient.extract_injuries_from_summary(summary)
    assert len(injs) == 1
    assert injs[0]["player"] == "Jeremy Fears"
    assert injs[0]["team"] == "Michigan State Spartans"
    assert injs[0]["status"] == "Out"


def test_injury_service_disambiguation_and_sigma_mult():
    svc = InjuryService()
    raw = [
        {"player_name": "Star Guard", "team_id": "Michigan State", "status": "Out", "description": "Knee"},
        {"player_name": "Reserve F", "team_id": "Michigan", "status": "Questionable", "description": "Illness"},
    ]

    # Home = Michigan State Spartans, Away = Duke Blue Devils -> only MSU player counts as Out; Michigan must NOT false-match MSU
    res = svc.evaluate_injuries(raw, home_team="Michigan State Spartans", away_team="Duke Blue Devils")
    assert res["has_injuries"] is True
    assert res["home_out_count"] == 1
    assert res["away_out_count"] == 0
    assert res["sigma_mult"] == pytest.approx(1.04)
    sides = {i["player"]: i["side"] for i in res["injuries"]}
    assert sides["Star Guard"] == "home"
    assert sides["Reserve F"] is None


def test_parse_kenpom_csv_and_tsv_with_seeds():
    csv_summary = (
        "Season,TeamName,RankAdjEM,Conf,Wins,Losses,AdjEM,AdjOE,AdjDE,AdjTempo\n"
        "2026,Duke,2,ACC,25,3,31.4,124.2,92.8,68.9\n"
        "2026,Houston,1,B12,26,2,32.1,121.0,88.9,63.5\n"
    )
    rows_csv = parse_kenpom_csv_text(csv_summary)
    assert len(rows_csv) == 2
    assert rows_csv[0]["team_name"] == "Duke"
    assert rows_csv[0]["adj_em"] == pytest.approx(31.4)
    assert rows_csv[0]["record"] == "25-3"

    tsv_paste = (
        "Rk\tTeam\tConf\tW-L\tNetRtg\tORtg\tDRtg\tAdjT\n"
        "1\tDuke 1\tACC\t25-3\t+31.40\t124.2\t92.8\t68.9\n"
        "12\tN.C. State 11\tACC\t19-10\t+18.25\t116.4\t98.1\t70.1\n"
    )
    rows_tsv = parse_kenpom_csv_text(tsv_paste)
    assert len(rows_tsv) == 2
    assert rows_tsv[0]["team_name"] == "Duke"
    assert rows_tsv[1]["team_name"] == "N.C. State"
    assert rows_tsv[1]["adj_em"] == pytest.approx(18.25)


def test_fit_calibration_artifact_monotonic():
    obs = []
    for p, rate in ((0.42, 0.40), (0.50, 0.50), (0.58, 0.59), (0.66, 0.68), (0.74, 0.77)):
        wins = int(round(rate * 20))
        for idx in range(20):
            obs.append(Obs(p=p, y=(1 if idx < wins else 0), w=1.0))

    artifact = fit_calibration_artifact(obs, days=30, min_points=5)
    pts = artifact["points"]
    assert len(pts) >= 2
    for i in range(1, len(pts)):
        assert pts[i]["p"] >= pts[i - 1]["p"]
        assert pts[i]["p_cal"] >= pts[i - 1]["p_cal"]


def test_model_v2_haslametrics_blend_injuries_and_splits(monkeypatch):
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

    # Simulate KenPom absent -> Haslametrics 35% + Torvik 65% fallback blend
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
        "margin": 12.0,
        "total": 152.0,
        "projected_score": "70-82",
    }

    model.injury_service = MagicMock()
    model.injury_service.get_matchup_injuries.return_value = {
        "has_injuries": True,
        "home_out_count": 1,
        "away_out_count": 0,
        "gtd_count": 0,
        "sigma_mult": 1.04,
        "injuries": [
            {"player": "Rotation Wing", "team": "Duke", "side": "home", "status": "Out", "severity": "OUT", "detail": "Ankle"}
        ],
    }

    model.geo_service = MagicMock()
    model.geo_service.get_altitude_adjustment.return_value = 0.0
    model.geo_service.calculate_distance.return_value = 150.0

    model.news_service = MagicMock()
    model.news_service.get_team_news.return_value = []
    model.news_service.summarize_impact.return_value = ""

    monkeypatch.setattr(model, "_calculate_shooting_regression", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_calculate_situational_spots", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_calculate_fatigue_penalty", lambda *a, **kw: 0.0)
    monkeypatch.setattr(model, "_apply_referee_signal", lambda eid, tot, avg_ftr=None: tot)
    monkeypatch.setattr(model, "_load_winprob_calibration", lambda: {"points": []})

    event = {
        "id": "evt_sig_1",
        "home_team": "Duke Blue Devils",
        "away_team": "Wake Forest Demon Deacons",
        "start_time": datetime(2026, 2, 15, 19, 0, 0),
    }
    snap = {"spread_home": -3.5, "total": 148.0}
    snap["_best_spread_home"] = {"line_value": -3.5, "price": -110, "book": "DraftKings", "captured_at": datetime.now(timezone.utc)}
    res = model.analyze("evt_sig_1", event_context=event, market_snapshot=snap, relax_gates=True, persist=False)

    # Signals populated for UI drawer and strictly JSON-serializable without default=str
    assert res["signals"]["haslametrics"]["fair_spread_home"] == pytest.approx(-12.0, abs=0.1)
    assert res["signals"]["haslametrics"]["asof_date"] == "2026-02-15"
    assert res["signals"]["haslametrics"]["fair_total"] == pytest.approx(152.0, abs=0.1)
    assert res["signals"]["kenpom"] is None
    assert len(res["signals"]["injuries"]) == 1
    assert res["recommendations"]
    assert res["recommendations"][0]["signals"]["haslametrics"]["projected_score"] == "70-82"
    serialized_rec = json.dumps(res["recommendations"][0])
    assert '"asof_date": "2026-02-15"' in serialized_rec
    # Haslametrics contributes non-zero weight in 2-way blend when KenPom is absent
    assert res["signals"]["weights"]["haslametrics"] > 0.0
    assert res["signals"]["weights"]["torvik"] > res["signals"]["weights"]["haslametrics"]
    assert res["debug"]["sigma_spread"] > 10.5

    # Sharp split vs contra-sharp logic
    annotated = model._apply_split_and_injury_signals(
        [
            {"market": "SPREAD", "side": "home", "ev": 0.06, "movement_tags": []},
            {"market": "TOTAL", "side": "over", "ev": 0.05, "movement_tags": []},
        ],
        action_splits={
            "SPREAD": {"HOME": {"bet_pct": 30, "handle_pct": 66}, "AWAY": {"bet_pct": 70, "handle_pct": 34}},
            "TOTAL": {"OVER": {"bet_pct": 72, "handle_pct": 25}, "UNDER": {"bet_pct": 28, "handle_pct": 75}},
        },
        injury_context=model.injury_service.get_matchup_injuries.return_value,
    )
    assert "sharp_backing" in annotated[0]["movement_tags"]
    assert "injury_report_active" in annotated[0]["movement_tags"]
    assert "contra_sharp_money" in annotated[1]["movement_tags"]
    assert annotated[1]["ev"] == pytest.approx(0.04, abs=1e-4)


def test_api_smoke_run_council_and_kenpom_csv_validation(monkeypatch):
    from src.api import app
    from src.config import settings

    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    client = TestClient(app)

    # 1. /api/jobs/run_council_today gracefully reports skipped when GEMINI_API_KEY unset
    resp_council = client.post(
        "/api/jobs/run_council_today",
        headers={"X-BASEMENT-KEY": "test-secret"},
    )
    assert resp_council.status_code == 200
    body_council = resp_council.json()
    assert body_council["status"] == "skipped"

    # 2. /api/admin/kenpom/upload-csv rejects empty or insufficient CSV cleanly with 400
    resp_empty = client.post(
        "/api/admin/kenpom/upload-csv",
        headers={"X-BASEMENT-KEY": "test-secret"},
        json={"csv_text": ""},
    )
    assert resp_empty.status_code == 400

    resp_short = client.post(
        "/api/admin/kenpom/upload-csv",
        headers={"X-BASEMENT-KEY": "test-secret"},
        json={"csv_text": "Team,AdjEM\nDuke,31.0\n"},
    )
    assert resp_short.status_code == 400

    # 3. /api/admin/kenpom/upload-csv multipart upload calls ingest_kenpom_csv cleanly
    import src.scripts.ingest_kenpom as ik
    monkeypatch.setattr(ik, "ingest_kenpom_csv", lambda text, asof_date=None: {"status": "ok", "asof_date": "2026-11-12", "rows": 365})
    resp_ok = client.post(
        "/api/admin/kenpom/upload-csv",
        headers={"X-BASEMENT-KEY": "test-secret"},
        files={"file": ("kenpom.csv", b"Team,AdjEM\nDuke,31.0\n", "text/csv")},
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json() == {"status": "ok", "asof_date": "2026-11-12", "rows": 365}


def test_update_data_health_records_haslametrics_and_splits(monkeypatch):
    from contextlib import contextmanager
    import src.scripts.update_data_health as udh

    recorded = {}

    class _FakeCursor:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql)

        def fetchone(self):
            if "haslametrics_ratings_daily" in self._sql:
                return (365,)
            if "action_splits" in self._sql:
                return (12,)
            if "bt_team_metrics_daily" in self._sql:
                return (360, "2026-11-12", "2026-11-12")
            return (100,)

        def fetchall(self):
            return []

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def commit(self):
            pass

    @contextmanager
    def _fake_conn():
        yield _FakeConn()

    monkeypatch.setattr(udh, "get_admin_db_connection", _fake_conn)
    monkeypatch.setattr(udh, "ensure_table", lambda: None)
    monkeypatch.setattr(udh, "upsert", lambda src, status, row_count=None, notes=None: recorded.__setitem__(src, (status, row_count, notes)))

    udh.main()
    assert recorded["haslametrics"] == ("ok", 365, "rows in last 48h")
    assert recorded["action_splits"] == ("ok", 12, "splits in last 24h")


def test_db_signal_loaders_and_daily_top_picks_serialize_datetimes(monkeypatch):
    import src.database as db
    import src.scripts.build_daily_top_picks as bdtp

    ts_now = datetime(2026, 11, 12, 20, 30, 0, tzinfo=timezone.utc)

    class _FakeCursor:
        def __init__(self, conn):
            self._conn = conn
            self._sql = ""

        def execute(self, sql, params=None):
            self._sql = str(sql)
            self._conn.captured.append((self._sql, params))

        def fetchall(self):
            if "FROM action_splits" in self._sql:
                return [
                    {
                        "market_type": "SPREAD",
                        "selection": "HOME",
                        "line": -3.5,
                        "bet_pct": 34,
                        "handle_pct": 68,
                        "sharp_indicator": True,
                        "as_of_ts": ts_now,
                    }
                ]
            if "FROM action_injuries" in self._sql:
                return [
                    {
                        "player_name": "Star Guard",
                        "team_id": "Duke",
                        "status": "Out",
                        "description": "Ankle",
                        "reported_at": ts_now,
                        "source_url": "https://www.rotowire.com/",
                    }
                ]
            return []

        def fetchone(self):
            if "FROM action_game_enrichment" in self._sql:
                return {"num_bets": 1240}
            return None

    class _FakeConn:
        def __init__(self):
            self.captured = []

        def cursor(self):
            return _FakeCursor(self)

        def commit(self):
            pass

    fake_conn = _FakeConn()

    @contextmanager
    def _fake_get_conn():
        yield fake_conn

    monkeypatch.setattr(db, "get_db_connection", _fake_get_conn)

    splits = db.get_latest_action_splits("evt_ser_1")
    assert splits["num_bets"] == 1240
    assert splits["SPREAD"]["HOME"]["as_of_ts"] == ts_now.isoformat()
    assert json.loads(json.dumps(splits))["SPREAD"]["HOME"]["handle_pct"] == 68

    injuries = db.get_latest_action_injuries("evt_ser_1")
    assert injuries[0]["reported_at"] == ts_now.isoformat()
    assert json.loads(json.dumps(injuries))[0]["player_name"] == "Star Guard"

    # Also ensure upsert_pick succeeds when nested fields contain raw date/datetime objects
    fake_conn.captured.clear()
    res = {
        "model_version": "ncaam_market_first_v2",
        "recommendations": [
            {
                "bet_type": "SPREAD",
                "pick": "Duke -3.5",
                "ev": 0.06,
                "signals": {
                    "haslametrics": {"asof_date": date(2026, 11, 12)},
                    "public_splits": splits,
                },
            }
        ],
        "context_json": {"captured_at": ts_now},
    }
    bdtp.upsert_pick("2026-11-12", "evt_ser_1", res, conn=fake_conn)
    assert len(fake_conn.captured) == 1
    params = fake_conn.captured[0][1]
    assert params["act"] is True
    assert json.loads(params["rec"])["signals"]["haslametrics"]["asof_date"] == "2026-11-12"
    assert json.loads(params["ctx"])["captured_at"] == str(ts_now)


def test_oracle_fast_mode_and_gemini_rest_no_sleep_on_400(monkeypatch):
    import requests as req_lib
    import src.utils.gemini_rest as gr
    from src.agents.contracts import EventContext
    from src.agents.oracle_agent import OracleAgent

    sleep_calls = []
    monkeypatch.setattr(gr.time, "sleep", lambda s: sleep_calls.append(s))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    class _BadResp:
        status_code = 400
        text = '{"error":{"message":"Bad request"}}'

        def raise_for_status(self):
            raise req_lib.HTTPError("400 Bad Request", response=self)

    monkeypatch.setattr(gr.requests, "post", lambda *a, **kw: _BadResp())
    with pytest.raises(req_lib.HTTPError):
        gr.generate_content("gemini-2.5-flash-lite", "test", retries=5)
    assert sleep_calls == []

    # Oracle fast_mode executes single pass cleanly without calling Pass 2 / Pass 3
    calls = []
    sample_oracle_json = json.dumps({
        "evt_fast_1": {
            "debate": [
                {"agent": "Executive Summary", "message": "Edge looks solid."},
                {"agent": "Research & Roster", "message": "No actionable news found."},
                {"agent": "Historical Context", "message": "No prior lessons."},
                {"agent": "Contrarian Auditor", "message": "Check shooting variance."},
                {"agent": "Verdict", "message": "Lean Duke."},
            ],
            "oracle_verdict": "Lean Duke -3.5",
            "signals": {"confidence": 0.68, "data_points": [], "sources": [], "red_flags": []},
        }
    })
    import src.agents.oracle_agent as oa_mod
    monkeypatch.setattr(oa_mod, "generate_content", lambda **kw: calls.append(kw.get("model")) or sample_oracle_json)
    oracle = OracleAgent()
    monkeypatch.setattr(oracle, "_persist_signals", lambda *a, **kw: None)

    ev = EventContext(event_id="evt_fast_1", league="NCAAM", home_team="Duke", away_team="UNC", start_time="2026-11-12T23:00:00Z")
    out, _ = oracle.run({"events": [ev], "edges": {"evt_fast_1": "SPREAD Duke -3.5"}, "fast_mode": True})
    assert len(calls) == 1
    assert calls[0] == "gemini-2.5-flash-lite"

    # Gemini REST uses x-goog-api-key header (no ?key= in URL) and maps gemini-2.0-flash -> gemini-2.5-flash-lite
    seen_reqs = []

    class _OkGenResp:
        status_code = 200
        text = "{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                "embedding": {"values": [0.1, 0.2]},
            }

    def _fake_post(url, **kw):
        seen_reqs.append((url, kw))
        return _OkGenResp()

    monkeypatch.setattr(gr.requests, "post", _fake_post)
    assert gr.generate_content("gemini-2.0-flash", "hello", retries=1) == "ok"
    assert gr.embed_content("text-embedding-004", "hello", retries=1) == [0.1, 0.2]
    assert len(seen_reqs) == 2
    gen_url, gen_kw = seen_reqs[0]
    emb_url, emb_kw = seen_reqs[1]
    assert "gemini-2.5-flash-lite:generateContent" in gen_url
    assert "?key=" not in gen_url and "test-key" not in gen_url
    assert gen_kw["headers"]["x-goog-api-key"] == "test-key"
    assert "text-embedding-004:embedContent" in emb_url
    assert "?key=" not in emb_url and "test-key" not in emb_url
    assert emb_kw["headers"]["x-goog-api-key"] == "test-key"
    assert out["evt_fast_1"]["oracle_verdict"] == "Lean Duke -3.5"


def test_update_data_health_upsert_preserves_last_success_and_torvik_uses_1_day(monkeypatch):
    from contextlib import contextmanager
    import src.scripts.update_data_health as udh

    captured = []

    class _FakeCursor:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql)
            captured.append((self._sql, params))

        def fetchone(self):
            if "bt_team_metrics_daily" in self._sql:
                return (0,)
            return (100,)

        def fetchall(self):
            return []

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def commit(self):
            pass

    @contextmanager
    def _fake_conn():
        yield _FakeConn()

    monkeypatch.setattr(udh, "get_admin_db_connection", _fake_conn)

    # 1) Direct upsert SQL check: non-ok statuses preserve prior last_success_at
    udh.upsert("torvik", "stale", row_count=None, notes="blocked")
    assert len(captured) == 1
    sql_text, params = captured[0]
    assert "CASE WHEN %s = 'ok' THEN NOW() ELSE NULL END" in sql_text
    assert "WHEN EXCLUDED.status = 'ok' THEN NOW()" in sql_text
    assert "ELSE data_health.last_success_at" in sql_text
    assert params == ("torvik", "stale", None, "stale", "blocked")

    # 2) main() uses INTERVAL '1 day' for Torvik and records stale when count == 0
    recorded = {}
    torvik_sqls = []
    orig_exec = _FakeCursor.execute

    def _spy_exec(self, sql, params=None):
        orig_exec(self, sql, params)
        if "bt_team_metrics_daily" in self._sql:
            torvik_sqls.append(self._sql)

    monkeypatch.setattr(_FakeCursor, "execute", _spy_exec)
    monkeypatch.setattr(udh, "ensure_table", lambda: None)
    monkeypatch.setattr(udh, "upsert", lambda src, status, row_count=None, notes=None: recorded.__setitem__(src, (status, row_count, notes)))

    udh.main()
    assert len(torvik_sqls) == 1
    assert "INTERVAL '1 day'" in torvik_sqls[0]
    assert recorded["torvik"] == ("stale", 0, "no rows in last 1 day")


def test_torvik_cron_endpoint_updates_data_health_on_empty_and_success(monkeypatch):
    import asyncio
    from contextlib import contextmanager
    import src.api as api_mod
    import src.database as db_mod
    import src.services.barttorvik as bt_mod
    import src.services.job_service as js_mod
    import src.scripts.update_data_health as udh

    class _FakeCtx:
        def __init__(self):
            self.state = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    @contextmanager
    def _fake_job_ctx(job_key):
        yield _FakeCtx()

    health_calls = []
    monkeypatch.setattr(js_mod, "JobContext", _fake_job_ctx)
    monkeypatch.setattr(db_mod, "init_bt_team_metrics_db", lambda: None)
    monkeypatch.setattr(udh, "upsert", lambda src, status, row_count=None, notes=None: health_calls.append((src, status, row_count, notes)))

    # Empty response -> warning + torvik marked stale
    monkeypatch.setattr(bt_mod.BartTorvikClient, "get_efficiency_ratings", lambda self: {})
    res_empty = asyncio.run(api_mod.trigger_torvik_ingestion(request=None, authorized=True))
    assert res_empty["status"] == "warning"
    assert health_calls[-1][0:3] == ("torvik", "stale", None)

    # Populated response -> success + torvik marked ok
    monkeypatch.setattr(bt_mod.BartTorvikClient, "get_efficiency_ratings", lambda self: {"Duke": {"adjoe": 122.0}})
    res_ok = asyncio.run(api_mod.trigger_torvik_ingestion(request=None, authorized=True))
    assert res_ok["status"] == "success"
    assert health_calls[-1][0:3] == ("torvik", "ok", 1)


def test_ingest_enrichment_upserts_injuries_health_and_parlay_router_mounted(monkeypatch):
    import src.api as api_mod
    import src.scripts.ingest_enrichment_live as iel
    import src.services.action_enrichment_service as aes
    import src.services.espn_ncaa_client as espn_mod
    import src.services.injury_service as inj_mod

    recorded = {}
    monkeypatch.setattr(iel, "init_enrichment_db", lambda: None)
    monkeypatch.setattr(iel, "init_events_db", lambda: None)
    monkeypatch.setattr(iel, "init_team_game_logs_table", lambda: None)
    monkeypatch.setattr(iel, "upsert_health", lambda src, status, row_count=None, notes=None: recorded.__setitem__(src, (status, row_count, notes)))
    monkeypatch.setattr(aes.ActionEnrichmentService, "ingest_enrichment_for_league", lambda self, league, date_str=None: {"games_processed": 10, "splits_saved": 20})
    monkeypatch.setattr(espn_mod.ESPNNCAAClient, "sync_pregame_officials", lambda self, dates_yyyymmdd=None: {"matched_events": 10, "crews_saved": 4, "neutral_synced": 1, "espn_injuries": [{"player": "X"}]})
    monkeypatch.setattr(espn_mod.ESPNNCAAClient, "sync_completed_game_logs", lambda self, days_back=1: 12)
    monkeypatch.setattr(inj_mod.InjuryService, "sync_injuries_for_dates", lambda self, dates_iso=None, extra_espn_injuries=None: 7)

    assert iel.main() == 0
    assert "injuries" in recorded
    assert recorded["injuries"][0] == "ok"
    assert recorded["injuries"][1] == 7
    assert "action_splits" in recorded

    route_paths = {getattr(r, "path", None) for r in api_mod.app.routes}
    assert "/api/ncaam/parlays/today" in route_paths
    assert "/api/ncaam/parlays/performance-report" in route_paths
