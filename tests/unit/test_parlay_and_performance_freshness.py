import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from src.api import app
from src.config import settings
from src.utils.model_performance import normalize_history_row, normalize_market_type


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_fetch_recommended_history_canonical_preserves_snapshot_and_smart_risk(monkeypatch):
    import src.database as db

    ts = datetime(2026, 11, 20, 22, 0, tzinfo=timezone.utc)
    slate_rows = [
        {
            "day_et": "2026-11-20",
            "rank": 1,
            "prediction_id": "pred_sr_1",
            "event_id": "action:ncaam:sr1",
            "market_type": "SPREAD",
            "selection": "Drake +5.5",
            "bet_line": 5.5,
            "bet_price": -108,
            "price": -108,
            "sport": "NCAAM",
            "home_team": "Creighton",
            "away_team": "Drake",
            "start_time": ts,
            "score": "72-70",
            "final": True,
            "id": "pred_sr_1",
            "analyzed_at": ts,
            "ev_per_unit": 0.064,
            "confidence_0_100": 72,
            "outcome": "WON",
            "source": "cached",
            "snapshot": {
                "is_smart_risk": True,
                "risk_tier": "SMART_RISK",
                "movement_tags": ["sharp_backing", "smart_risk_high_return"],
                "bet_timing": {"action": "BET_NOW", "reason": "Sharp backing"},
                "suggested_units": 0.5,
                "win_prob_lb10": 0.535,
            },
        }
    ]
    dtp_rows = [
        {
            "day_et": "2026-11-21",
            "event_id": "action:ncaam:sr2",
            "computed_at": ts,
            "rec_json": {
                "bet_type": "SPREAD_1H",
                "side": "away",
                "selection": "Vermont 1H +3.5",
                "market_line": 3.5,
                "price": -110,
                "ev": 0.055,
                "confidence": 66,
                "is_smart_risk": True,
                "risk_tier": "SMART_RISK",
                "suggested_units": 0.5,
                "bet_timing": {"action": "MONITOR"},
                "movement_tags": ["smart_risk_high_return"],
            },
            "sport": "NCAAM",
            "home_team": "UConn",
            "away_team": "Vermont",
            "start_time": ts,
            "score": "65-80",
            "home_score_1h": 38,
            "away_score_1h": 36,
            "final": True,
            "id": "pred_sr_2",
            "prediction_id": "pred_sr_2",
            "analyzed_at": ts,
            "pred_ev": 0.055,
            "pred_conf": 66,
            "pred_outcome": "PENDING",
            "pred_market": "SPREAD_1H",
        }
    ]

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "from winner_slates" in s:
            return _FakeCursor(slate_rows)
        if "from daily_top_picks" in s:
            return _FakeCursor(dtp_rows)
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    rows = db.fetch_recommended_history_canonical(limit=50, league="NCAAM", lookback_days=30)
    assert len(rows) == 2

    slate_row = next(r for r in rows if r["event_id"] == "action:ncaam:sr1")
    assert slate_row["is_smart_risk"] is True
    assert slate_row["risk_tier"] == "SMART_RISK"
    assert "sharp_backing" in slate_row["movement_tags"]
    assert slate_row["bet_timing_action"] == "BET_NOW"
    assert slate_row["suggested_units"] == 0.5
    assert slate_row["win_prob_lb10"] == 0.535
    assert "snapshot" not in slate_row

    dtp_row = next(r for r in rows if r["event_id"] == "action:ncaam:sr2")
    assert dtp_row["market_type"] == "SPREAD_1H"
    assert dtp_row["is_smart_risk"] is True
    assert dtp_row["risk_tier"] == "SMART_RISK"
    assert dtp_row["suggested_units"] == 0.5
    assert dtp_row["bet_timing_action"] == "MONITOR"
    # 1H margin: Vermont 36 vs UConn 38 with +3.5 => 39.5 > 38 => WON
    assert dtp_row["outcome"] == "WON"


def test_normalize_market_type_and_1h_grading():
    assert normalize_market_type("SPREAD_1H") == "SPREAD_1H"
    assert normalize_market_type("TOTAL_1H") == "TOTAL_1H"
    assert normalize_market_type("spreads") == "SPREAD"
    assert normalize_market_type("totals") == "TOTAL"

    # TOTAL_1H must NOT grade from full-game score when 1H scores are missing
    tot_1h_missing = normalize_history_row({
        "event_id": "evt_1h_missing",
        "market_type": "TOTAL_1H",
        "selection": "1H OVER 66.5",
        "bet_line": 66.5,
        "home_team": "Duke",
        "away_team": "UNC",
        "score": "80-80",
        "final": True,
        "outcome": "PENDING",
    })
    assert tot_1h_missing["market_type"] == "TOTAL_1H"
    assert tot_1h_missing["outcome"] == "PENDING"

    # Grades accurately once home_score_1h and away_score_1h exist (36 + 35 = 71 > 66.5)
    tot_1h_ready = normalize_history_row({
        "event_id": "evt_1h_ready",
        "market_type": "TOTAL_1H",
        "selection": "1H OVER 66.5",
        "bet_line": 66.5,
        "home_team": "Duke",
        "away_team": "UNC",
        "score": "80-80",
        "home_score_1h": 36,
        "away_score_1h": 35,
        "final": True,
        "outcome": "PENDING",
    })
    assert tot_1h_ready["outcome"] == "WON"


def test_parlay_performance_report_grades_away_ml_spread_total_and_partial_push(monkeypatch):
    import src.database as db

    parlay_rows = [
        {
            "id": "p_win",
            "date_et": "2026-11-22",
            "american_odds": 260,
            "p_win": 0.42,
            "ev": 0.08,
            "bucket": "high_confidence",
            "event_id_1": "e1",
            "event_id_2": "e2",
            "locked_at": datetime(2026, 11, 22, 18, 25, tzinfo=timezone.utc),
            "created_at": datetime(2026, 11, 22, 18, 25, tzinfo=timezone.utc),
            "parlay_json": json.dumps({
                "american_odds": 260,
                "legs": [
                    {
                        "event_id": "e1",
                        "matchup": "AwayDogs @ HomeFavs",
                        "team_pick": "AwayDogs ML",
                        "market_type": "MONEYLINE",
                        "side": "AWAY",
                        "price": 120,
                        "win_prob": 0.48,
                        "ev": 0.056,
                        "outcome": "PENDING",
                    },
                    {
                        "event_id": "e2",
                        "matchup": "Visitors @ Hosts",
                        "team_pick": "Hosts -4.5",
                        "market_type": "SPREAD",
                        "side": "HOME",
                        "market_line": -4.5,
                        "price": -110,
                        "outcome": "PENDING",
                    },
                ],
            }),
        },
        {
            "id": "p_lost",
            "date_et": "2026-11-21",
            "american_odds": 264,
            "p_win": 0.34,
            "ev": 0.06,
            "bucket": "payout_band",
            "event_id_1": "e3",
            "event_id_2": "e4",
            "locked_at": datetime(2026, 11, 21, 17, 25, tzinfo=timezone.utc),
            "created_at": datetime(2026, 11, 21, 17, 25, tzinfo=timezone.utc),
            "parlay_json": json.dumps({
                "american_odds": 264,
                "legs": [
                    {
                        "event_id": "e3",
                        "matchup": "SlowA @ SlowB",
                        "team_pick": "UNDER 145.5",
                        "market_type": "TOTAL",
                        "side": "UNDER",
                        "market_line": 145.5,
                        "price": -110,
                        "outcome": "PENDING",
                    },
                    {
                        "event_id": "e4",
                        "matchup": "RoadTeam @ HomeTeam",
                        "team_pick": "RoadTeam 1H +2.5",
                        "market_type": "SPREAD_1H",
                        "side": "AWAY",
                        "market_line": 2.5,
                        "price": -110,
                        "outcome": "PENDING",
                    },
                ],
            }),
        },
        {
            "id": "p_partial",
            "date_et": "2026-11-20",
            "american_odds": 250,
            "p_win": 0.45,
            "ev": 0.07,
            "bucket": "high_confidence",
            "event_id_1": "e5",
            "event_id_2": "e6",
            "locked_at": datetime(2026, 11, 20, 17, 25, tzinfo=timezone.utc),
            "created_at": datetime(2026, 11, 20, 17, 25, tzinfo=timezone.utc),
            "parlay_json": json.dumps({
                "american_odds": 250,
                "legs": [
                    {
                        "event_id": "e5",
                        "matchup": "RoadWinner @ HostLoser",
                        "team_pick": "RoadWinner ML",
                        "market_type": "MONEYLINE",
                        "side": "AWAY",
                        "price": -120,
                        "outcome": "PENDING",
                    },
                    {
                        "event_id": "e6",
                        "matchup": "PushAway @ PushHome",
                        "team_pick": "PushHome -3.0",
                        "market_type": "SPREAD",
                        "side": "HOME",
                        "market_line": -3.0,
                        "price": -110,
                        "outcome": "PENDING",
                    },
                ],
            }),
        },
    ]

    game_rows = [
        {"event_id": "e1", "away_team": "AwayDogs", "home_team": "HomeFavs", "start_time": datetime(2026, 11, 22, 19, 0, tzinfo=timezone.utc), "away_score": 75, "home_score": 70, "home_score_1h": 32, "away_score_1h": 36, "final": True},
        {"event_id": "e2", "away_team": "Visitors", "home_team": "Hosts", "start_time": datetime(2026, 11, 22, 19, 0, tzinfo=timezone.utc), "away_score": 72, "home_score": 80, "home_score_1h": 40, "away_score_1h": 35, "final": True},
        {"event_id": "e3", "away_team": "SlowA", "home_team": "SlowB", "start_time": datetime(2026, 11, 21, 18, 0, tzinfo=timezone.utc), "away_score": 80, "home_score": 78, "home_score_1h": 38, "away_score_1h": 38, "final": True},
        {"event_id": "e4", "away_team": "RoadTeam", "home_team": "HomeTeam", "start_time": datetime(2026, 11, 21, 18, 0, tzinfo=timezone.utc), "away_score": 70, "home_score": 72, "home_score_1h": 36, "away_score_1h": 35, "final": True},
        {"event_id": "e5", "away_team": "RoadWinner", "home_team": "HostLoser", "start_time": datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc), "away_score": 68, "home_score": 61, "home_score_1h": 30, "away_score_1h": 35, "final": True},
        {"event_id": "e6", "away_team": "PushAway", "home_team": "PushHome", "start_time": datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc), "away_score": 70, "home_score": 73, "home_score_1h": 36, "away_score_1h": 34, "final": True},
    ]

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "from recommended_parlays" in s:
            return _FakeCursor(parlay_rows)
        if "from events e" in s and "left join game_results gr" in s:
            return _FakeCursor(game_rows)
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)
    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")

    client = TestClient(app)
    resp = client.get(
        "/api/ncaam/parlays/performance-report?days=400&season=2026-27",
        headers={"X-BASEMENT-KEY": "test-secret"},
    )
    assert resp.status_code == 200
    assert "no-store" in (resp.headers.get("cache-control") or "").lower()

    data = resp.json()
    assert data["record"]["won"] == 2
    assert data["record"]["lost"] == 1
    assert data["win_rate"] == 66.7
    # +2.60 - 1.00 + 0.8333 = +2.43u
    assert data["profit_units"] == 2.43

    by_id = {x["id"]: x for x in data["items"]}
    assert by_id["p_win"]["outcome"] == "WON"
    assert [lg["outcome"] for lg in by_id["p_win"]["legs"]] == ["WON", "WON"]
    assert by_id["p_win"]["legs"][0]["win_prob"] == 0.48
    assert by_id["p_win"]["legs"][0]["ev"] == 0.056
    assert "win_prob" in by_id["p_win"]["legs"][1]
    assert "ev" in by_id["p_win"]["legs"][1]
    assert by_id["p_lost"]["outcome"] == "LOST"
    assert [lg["outcome"] for lg in by_id["p_lost"]["legs"]] == ["LOST", "WON"]
    assert by_id["p_partial"]["outcome"] == "WON (partial)"
    assert abs(by_id["p_partial"]["roi_per_unit"] - 0.8333) < 1e-3


def test_ncaam_top6_cutoffs_triggers_parlay_sync_when_unlocked(monkeypatch):
    import src.api as api_mod
    import src.database as db

    now_utc = datetime.now(timezone.utc)

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "rolling_board" in s:
            return _FakeCursor([])
        if "upcoming_pre_cutoff" in s:
            return _FakeCursor([{"upcoming_pre_cutoff": 1, "latest_computed_at": now_utc, "latest_odds_at": now_utc}])
        if "from recommended_parlays" in s:
            return _FakeCursor([])
        return _FakeCursor([])

    calls = []

    def fake_compute_parlays(**kwargs):
        calls.append(kwargs)
        return {"official_daily_parlay": {"is_locked": True}}

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)
    monkeypatch.setattr(api_mod, "_compute_ncaam_parlays_today", fake_compute_parlays)
    monkeypatch.setattr(settings, "CRON_SECRET", "cron-secret")

    client = TestClient(app)
    resp = client.get(
        "/api/jobs/ncaam_top6_cutoffs",
        headers={"Authorization": "Bearer cron-secret"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "no_cutoffs_due"
    assert body["parlay_locked"] is True
    assert calls == [{"persist": False}]

    # Resilient if parlay computation raises
    def broken_parlays(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(api_mod, "_compute_ncaam_parlays_today", broken_parlays)
    resp2 = client.get(
        "/api/jobs/ncaam_top6_cutoffs",
        headers={"Authorization": "Bearer cron-secret"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["parlay_locked"] is False


def test_history_and_calibration_endpoints_set_no_store(monkeypatch):
    import src.database as db
    import src.services.archetype_learning_service as als
    import src.services.live_calibration_service as lcs

    monkeypatch.setattr(db, "fetch_recommended_history_canonical", lambda **kwargs: [])
    monkeypatch.setattr(db, "fetch_model_history", lambda **kwargs: [])
    monkeypatch.setattr(db, "fetch_evaluated_ncaam_days", lambda **kwargs: set())
    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", lambda _conn, sql, params=None: _FakeCursor([("2026-11-23",)] if "interval '1 day'" in sql.lower() else []))
    monkeypatch.setattr(lcs, "get_live_calibration_summary", lambda: {"active": False, "bins": [], "params": {}})
    monkeypatch.setattr(als, "load_adaptive_model_learning", lambda: {})
    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")

    client = TestClient(app)
    for path in (
        "/api/research/history",
        "/api/ncaam/recommended-slate/yesterday",
        "/api/ncaam/live-calibration",
        "/api/ncaam/model-learning",
    ):
        resp = client.get(path, headers={"X-BASEMENT-KEY": "test-secret"})
        assert resp.status_code == 200
        assert (resp.headers.get("cache-control") or "").lower() == "no-store, max-age=0"


def test_combine_parlay_bet_timing_precedence_and_started_guard():
    from src.utils.bet_timing import combine_parlay_bet_timing

    now = datetime(2026, 11, 24, 18, 0, tzinfo=timezone.utc)
    tip_300 = (now + timedelta(minutes=300)).isoformat()
    tip_180 = (now + timedelta(minutes=180)).isoformat()
    tip_45 = (now + timedelta(minutes=45)).isoformat()
    tip_past = (now - timedelta(minutes=5)).isoformat()

    leg_wait = {
        "event_id": "e_wait",
        "team_pick": "Alpha ML",
        "market_type": "MONEYLINE",
        "side": "HOME",
        "start_time": tip_300,
        "signals": {"injuries": [{"player": "Star Guard", "status": "Questionable"}]},
    }
    leg_sharp = {
        "event_id": "e_sharp",
        "team_pick": "Beta ML",
        "market_type": "MONEYLINE",
        "side": "AWAY",
        "book": "FanDuel",
        "sharp_edge_pts": 1.0,
        "movement_tags": ["sharp_price_edge"],
        "start_time": tip_180,
    }
    leg_mon1 = {
        "event_id": "e_m1",
        "team_pick": "Gamma ML",
        "market_type": "MONEYLINE",
        "side": "HOME",
        "start_time": tip_300,
    }
    leg_mon2 = {
        "event_id": "e_m2",
        "team_pick": "Delta ML",
        "market_type": "MONEYLINE",
        "side": "AWAY",
        "start_time": tip_300,
    }

    # WAIT_LINEUPS beats BET_NOW outside imminent 60m window
    t_wait = combine_parlay_bet_timing([leg_wait, leg_sharp], now_utc=now)
    assert t_wait["action"] == "WAIT_LINEUPS"
    assert "Alpha ML" in t_wait["reason"]

    # BET_NOW beats MONITOR
    t_sharp = combine_parlay_bet_timing([leg_mon1, leg_sharp], now_utc=now)
    assert t_sharp["action"] == "BET_NOW"
    assert "Beta ML" in t_sharp["reason"]

    # Two distant no-rush legs -> MONITOR
    t_mon = combine_parlay_bet_timing([leg_mon1, leg_mon2], now_utc=now)
    assert t_mon["action"] == "MONITOR"

    # Imminent tip (<= 60m) flips to BET_NOW even with injury watch
    leg_wait_soon = {**leg_wait, "start_time": tip_45}
    t_soon = combine_parlay_bet_timing([leg_wait_soon, leg_mon1], now_utc=now)
    assert t_soon["action"] == "BET_NOW"
    assert "tipoff_imminent" in t_soon["drivers"]
    assert "45 min" in t_soon["reason"]

    # Started leg -> None
    leg_started = {**leg_mon1, "start_time": tip_past}
    assert combine_parlay_bet_timing([leg_started, leg_mon2], now_utc=now) is None


def _mock_parlay_db(monkeypatch, *, today_et, ml_rows, dtp_rows, inserts_out):
    import src.database as db

    class _CommitFakeConn(_FakeConn):
        def commit(self):
            pass

        def cursor(self):
            return _FakeCursor([])

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "with latest_preds as" in s:
            return _FakeCursor(ml_rows)
        if "select (now() at time zone 'america/new_york'" in s:
            return _FakeCursor([(today_et,)])
        if "from daily_top_picks d" in s and "join events e" in s:
            return _FakeCursor(dtp_rows)
        if "canon_book" in s:
            quotes = [dict(event_id=r["event_id"], market_type="MONEYLINE", side="HOME",
                           canon_book="DraftKings", line_value=None, price=r["price"]) for r in ml_rows]
            for row in dtp_rows:
                rec = row.get("rec_json") or (row.get("context_json") or {}).get("closest_lean") or {}
                if rec.get("market_line") is not None:
                    quotes.append(dict(event_id=row["event_id"], market_type=rec["bet_type"], side=rec["side"],
                                       canon_book="DraftKings", line_value=rec["market_line"], price=rec["price"]))
            return _FakeCursor([{**r, "captured_at": datetime.now(timezone.utc)} for r in quotes])
        if "insert into recommended_parlays" in s:
            inserts_out.append((sql, params))
            return _FakeCursor([{"locked_at": datetime.now(timezone.utc)}])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "get_admin_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)


def test_compute_ncaam_parlays_today_locks_on_bet_now_with_explicit_today_date(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_5h = (now + timedelta(minutes=300)).isoformat()

    ml_rows = [
        {
            "event_id": "evt_1",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "Duke",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -145,
            "win_prob": 0.65,
            "ev_per_unit": 0.095,
            "selection": "Duke",
            "away_team": "Siena",
            "home_team": "Duke",
            "start_time": tip_5h,
            "day_et": today_et,
        },
    ]
    dtp_rows = [
        {
            "event_id": "evt_2",
            "model_version": "v3",
            "is_actionable": True,
            "away_team": "Marist",
            "home_team": "Iona",
            "start_time": tip_5h,
            "rec_json": {
                "bet_type": "SPREAD",
                "side": "HOME",
                "selection": "Iona -3.5",
                "market_line": -3.5,
                "price": -110,
                "book": "DraftKings",
                "win_prob": 0.58,
                "ev": 0.105,
                "sharp_edge_pts": 1.0,
                "movement_tags": ["sharp_price_edge"],
            },
            "context_json": {},
        }
    ]
    inserts = []
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=ml_rows, dtp_rows=dtp_rows, inserts_out=inserts)

    res = compute_ncaam_parlays_today(date=today_et, persist=False)
    odp = res["official_daily_parlay"]
    assert odp is not None
    assert odp["is_locked"] is True
    assert odp["lock_reason"] == "bet_now"
    assert odp["bet_timing"]["action"] == "BET_NOW"
    assert len(inserts) == 1

    saved_json = json.loads(inserts[0][1][10])
    assert {leg["event_id"]: leg["model_version"] for leg in saved_json["legs"]} == {"evt_1": "v2", "evt_2": "v3"}
    assert saved_json["lock_reason"] == "bet_now"
    assert saved_json["bet_timing"]["action"] == "BET_NOW"
    for lg in odp["legs"]:
        assert "_dk_fd_prices" not in lg
        assert "_timing_context" not in lg
        assert "_timing_payload" not in lg

    del dtp_rows[0]["model_version"]
    assert compute_ncaam_parlays_today(date=today_et, persist=True)["official_daily_parlay"] is None
    assert len(inserts) == 1


def test_compute_ncaam_parlays_today_waits_on_monitor_and_locks_at_30m_cutoff(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_5h = (now + timedelta(minutes=300)).isoformat()
    tip_25m = (now + timedelta(minutes=25)).isoformat()

    ml_rows_far = [
        {
            "event_id": "evt_a",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "UConn",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -150,
            "win_prob": 0.62,
            "ev_per_unit": 0.03,
            "selection": "UConn",
            "away_team": "Rider",
            "home_team": "UConn",
            "start_time": tip_5h,
            "day_et": today_et,
        },
        {
            "event_id": "evt_b",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "Kansas",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -140,
            "win_prob": 0.61,
            "ev_per_unit": 0.03,
            "selection": "Kansas",
            "away_team": "Omaha",
            "home_team": "Kansas",
            "start_time": tip_5h,
            "day_et": today_et,
        },
    ]
    inserts_far = []
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=ml_rows_far, dtp_rows=[], inserts_out=inserts_far)

    res_far = compute_ncaam_parlays_today(date=today_et, persist=False)
    odp_far = res_far["official_daily_parlay"]
    assert odp_far is not None
    assert odp_far["is_locked"] is False
    assert odp_far["lock_reason"] is None
    assert odp_far["bet_timing"]["action"] == "MONITOR"
    assert len(inserts_far) == 0

    ml_rows_cutoff = [
        {**ml_rows_far[0], "start_time": tip_25m},
        ml_rows_far[1],
    ]
    inserts_cutoff = []
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=ml_rows_cutoff, dtp_rows=[], inserts_out=inserts_cutoff)

    res_cutoff = compute_ncaam_parlays_today(date=today_et, persist=False)
    odp_cutoff = res_cutoff["official_daily_parlay"]
    assert odp_cutoff is None
    assert not inserts_cutoff
    assert compute_ncaam_parlays_today(date=today_et, persist=True)["official_daily_parlay"] is None
    assert not inserts_cutoff


def test_compute_ncaam_parlays_today_excludes_started_games_contra_sharp_and_leans_from_official(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_past = (now - timedelta(minutes=20)).isoformat()
    tip_4h = (now + timedelta(minutes=240)).isoformat()

    ml_rows = [
        {
            "event_id": "evt_started",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "StartedTeam",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -150,
            "win_prob": 0.90,
            "ev_per_unit": 0.25,
            "selection": "StartedTeam",
            "away_team": "Visitor",
            "home_team": "StartedTeam",
            "start_time": tip_past,
            "day_et": today_et,
        },
        {
            "event_id": "evt_contra",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "ContraTeam",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -130,
            "win_prob": 0.72,
            "ev_per_unit": 0.14,
            "selection": "ContraTeam",
            "away_team": "AwayX",
            "home_team": "ContraTeam",
            "start_time": tip_4h,
            "day_et": today_et,
        },
    ]
    dtp_rows = [
        {
            "event_id": "evt_contra",
            "is_actionable": True,
            "away_team": "AwayX",
            "home_team": "ContraTeam",
            "start_time": tip_4h,
            "rec_json": {
                "bet_type": "SPREAD",
                "side": "HOME",
                "selection": "ContraTeam -2.5",
                "movement_tags": ["contra_sharp_money"],
            },
            "context_json": {},
        },
        {
            "event_id": "evt_lean_total",
            "is_actionable": False,
            "away_team": "LeanB",
            "home_team": "HomeB",
            "start_time": tip_4h,
            "rec_json": None,
            "context_json": {
                "closest_lean": {
                    "bet_type": "TOTAL",
                    "side": "UNDER",
                    "selection": "UNDER 142.5",
                    "market_line": 142.5,
                    "price": -110,
                    "win_prob": 0.57,
                    "ev": 0.05,
                }
            },
        },
        {
            "event_id": "evt_lean_home_fav",
            "is_actionable": False,
            "away_team": "LeanA",
            "home_team": "HomeA",
            "start_time": tip_4h,
            "rec_json": None,
            "context_json": {
                "closest_lean": {
                    "bet_type": "SPREAD",
                    "side": "HOME",
                    "selection": "HomeA -4.5",
                    "market_line": -4.5,
                    "price": -110,
                    "win_prob": 0.56,
                    "ev": 0.04,
                }
            },
        },
        {
            "event_id": "evt_lean_away1",
            "is_actionable": False,
            "away_team": "RoadDog1",
            "home_team": "HomeC",
            "start_time": tip_4h,
            "rec_json": None,
            "context_json": {
                "closest_lean": {
                    "bet_type": "SPREAD",
                    "side": "AWAY",
                    "selection": "RoadDog1 +6.5",
                    "market_line": 6.5,
                    "price": -110,
                    "win_prob": 0.56,
                    "ev": 0.04,
                }
            },
        },
        {
            "event_id": "evt_lean_away2",
            "is_actionable": False,
            "away_team": "RoadDog2",
            "home_team": "HomeD",
            "start_time": tip_4h,
            "rec_json": None,
            "context_json": {
                "closest_lean": {
                    "bet_type": "SPREAD",
                    "side": "AWAY",
                    "selection": "RoadDog2 +8.5",
                    "market_line": 8.5,
                    "price": -110,
                    "win_prob": 0.57,
                    "ev": 0.05,
                }
            },
        },
    ]
    inserts = []
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=ml_rows, dtp_rows=dtp_rows, inserts_out=inserts)

    res = compute_ncaam_parlays_today(date=today_et, persist=False)
    all_leg_eids = {
        lg["event_id"]
        for c in (res["high_confidence"] + res["payout_band"])
        for lg in c["legs"]
    }
    assert "evt_started" not in all_leg_eids
    assert "evt_contra" not in all_leg_eids
    assert "evt_lean_total" in all_leg_eids
    assert "evt_lean_home_fav" in all_leg_eids
    assert "evt_lean_away1" in all_leg_eids and "evt_lean_away2" in all_leg_eids
    assert res["official_daily_parlay"] is None
    assert len(inserts) == 0

    monkeypatch.setenv("NCAAM_GATE_LIVE_TOTALS", "1")
    monkeypatch.setenv("NCAAM_GATE_HOME_FAV", "1")
    res_gated = compute_ncaam_parlays_today(date=today_et, persist=False)
    gated_leg_eids = {
        lg["event_id"]
        for c in (res_gated["high_confidence"] + res_gated["payout_band"])
        for lg in c["legs"]
    }
    assert "evt_lean_total" not in gated_leg_eids
    assert "evt_lean_home_fav" not in gated_leg_eids


def test_parlay_floors_and_underdog_ml_cap(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today, evaluate_value_underdog_ml_leg

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_5h = (now + timedelta(minutes=300)).isoformat()

    # +220 underdog ML must be rejected by updated (+110..+175) cap
    assert evaluate_value_underdog_ml_leg(
        event_id="evt_u220",
        home_team="HomeU",
        away_team="AwayU",
        start_time=tip_5h,
        side="AWAY",
        ml_price=220,
        ml_book="DraftKings",
        fair_spread_home=-3.5,
        sigma_spread=10.5,
        conviction_sources=3,
    ) is None

    # Qualifying +145 underdog ML passes when fair probability covers updated >=0.38 & >=4% EV
    assert evaluate_value_underdog_ml_leg(
        event_id="evt_u145",
        home_team="HomeU",
        away_team="AwayU",
        start_time=tip_5h,
        side="AWAY",
        ml_price=145,
        ml_book="DraftKings",
        fair_spread_home=-1.5,
        sigma_spread=10.5,
        conviction_sources=3,
    ) is not None

    # Lottery combos (> +320 / p_win < 0.28) appear in payout_band, NOT high_confidence or official_daily_parlay
    # (+110 x +105 = +331 > +320, p_win = 0.526 * 0.526 = 0.2767 < 0.28)
    dtp_rows = [
        {
            "event_id": "evt_dog1",
            "is_actionable": True,
            "away_team": "Dog1",
            "home_team": "Fav1",
            "start_time": tip_5h,
            "rec_json": {
                "bet_type": "SPREAD",
                "side": "AWAY",
                "selection": "Dog1 +4.5",
                "market_line": 4.5,
                "price": 110,
                "book": "DraftKings",
                "win_prob": 0.526,
                "ev": 0.105,
                "sharp_edge_pts": 1.0,
                "movement_tags": ["sharp_price_edge"],
            },
            "context_json": {},
        },
        {
            "event_id": "evt_dog2",
            "is_actionable": True,
            "away_team": "Dog2",
            "home_team": "Fav2",
            "start_time": tip_5h,
            "rec_json": {
                "bet_type": "SPREAD",
                "side": "AWAY",
                "selection": "Dog2 +5.5",
                "market_line": 5.5,
                "price": 105,
                "book": "DraftKings",
                "win_prob": 0.526,
                "ev": 0.078,
                "sharp_edge_pts": 1.0,
                "movement_tags": ["sharp_price_edge"],
            },
            "context_json": {},
        },
    ]
    inserts = []
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=[], dtp_rows=dtp_rows, inserts_out=inserts)

    res = compute_ncaam_parlays_today(date=today_et, persist=False)
    assert res["high_confidence"] == []
    assert res["official_daily_parlay"] is None
    assert len(res["payout_band"]) == 1
    assert res["payout_band"][0]["american_odds"] == 330 or res["payout_band"][0]["american_odds"] == 331
    assert len(inserts) == 0


def test_ml_win_prob_from_spread_heavy_tail_and_early_season():
    import math
    from src.services.ncaam_parlay_service import ml_win_prob_from_spread

    raw_gaussian = 0.5 * (1.0 - math.erf(-8.0 / (10.5 * math.sqrt(2.0))))
    late_prob = ml_win_prob_from_spread(
        -8.0,
        10.5,
        side="HOME",
        start_time="2027-03-10T23:00:00Z",
    )
    early_prob = ml_win_prob_from_spread(
        -8.0,
        10.5,
        side="HOME",
        start_time="2026-11-24T23:00:00Z",
    )
    away_early = ml_win_prob_from_spread(
        -8.0,
        10.5,
        side="AWAY",
        start_time="2026-11-24T23:00:00Z",
    )

    assert early_prob < late_prob < raw_gaussian
    assert abs((early_prob + away_early) - 1.0) < 1e-9

    # Symmetry preserved with nonlinear 1-arg calibrate_fn
    p_home_cal = ml_win_prob_from_spread(
        -6.0,
        10.5,
        side="HOME",
        start_time="2026-11-24T23:00:00Z",
        calibrate_fn=lambda p: 0.9 * p + 0.05,
    )
    p_away_cal = ml_win_prob_from_spread(
        -6.0,
        10.5,
        side="AWAY",
        start_time="2026-11-24T23:00:00Z",
        calibrate_fn=lambda p: 0.9 * p + 0.05,
    )
    assert abs((p_home_cal + p_away_cal) - 1.0) < 1e-9


def test_secondary_and_official_parlays_require_a_shared_playable_book(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_5h = (now + timedelta(minutes=300)).isoformat()

    # Strong mixed-book pair: evt_m1 + evt_m2 (p_win=0.72*0.72=0.5184, mixed books DK + FD)
    # Weak same-book pair: evt_s1 + evt_s2 (p_win=0.55*0.55=0.3025, both DraftKings)
    ml_rows = [
        {
            "event_id": "evt_m1",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "MixA",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -145,
            "win_prob": 0.72,
            "ev_per_unit": 0.21,
            "selection": "MixA",
            "away_team": "Opp1",
            "home_team": "MixA",
            "start_time": tip_5h,
            "day_et": today_et,
        },
        {
            "event_id": "evt_m2",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "MixB",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -145,
            "win_prob": 0.72,
            "ev_per_unit": 0.21,
            "selection": "MixB",
            "away_team": "Opp2",
            "home_team": "MixB",
            "start_time": tip_5h,
            "day_et": today_et,
        },
        {
            "event_id": "evt_s1",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "SameA",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -110,
            "win_prob": 0.55,
            "ev_per_unit": 0.05,
            "selection": "SameA",
            "away_team": "Opp3",
            "home_team": "SameA",
            "start_time": tip_5h,
            "day_et": today_et,
        },
        {
            "event_id": "evt_s2",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "SameB",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -110,
            "win_prob": 0.55,
            "ev_per_unit": 0.05,
            "selection": "SameB",
            "away_team": "Opp4",
            "home_team": "SameB",
            "start_time": tip_5h,
            "day_et": today_et,
        },
    ]

    import src.database as db

    class _CommitFakeConn(_FakeConn):
        def commit(self):
            pass

        def cursor(self):
            return _FakeCursor([])

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "with latest_preds as" in s:
            return _FakeCursor(ml_rows)
        if "select (now() at time zone 'america/new_york'" in s:
            return _FakeCursor([(today_et,)])
        if "from odds_snapshots" in s and "canon_book" in s:
            return _FakeCursor([
                {"event_id": "evt_m1", "market_type": "MONEYLINE", "side": "HOME", "captured_at": datetime.now(timezone.utc), "canon_book": "DraftKings", "line_value": None, "price": -145},
                {"event_id": "evt_m2", "market_type": "MONEYLINE", "side": "HOME", "captured_at": datetime.now(timezone.utc), "canon_book": "FanDuel", "line_value": None, "price": -145},
                {"event_id": "evt_s1", "market_type": "MONEYLINE", "side": "HOME", "captured_at": datetime.now(timezone.utc), "canon_book": "DraftKings", "line_value": None, "price": -110},
                {"event_id": "evt_s2", "market_type": "MONEYLINE", "side": "HOME", "captured_at": datetime.now(timezone.utc), "canon_book": "DraftKings", "line_value": None, "price": -110},
            ])
        if "insert into recommended_parlays" in s:
            return _FakeCursor([{"locked_at": datetime.now(timezone.utc)}])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "get_admin_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    res = compute_ncaam_parlays_today(date=today_et, persist=False)
    hc = res["high_confidence"]
    assert hc
    assert all(combo["same_book"] for combo in hc)
    assert all({leg["event_id"] for leg in combo["legs"]} != {"evt_m1", "evt_m2"} for combo in hc)
    odp = res["official_daily_parlay"]
    assert odp is not None
    assert odp["same_book"] is True
    assert all(lg["book"] == odp["parlay_book"] == "DraftKings" for lg in odp["legs"])


def test_publication_timing_uses_earliest_tip_and_requires_a_verified_lock():
    from src.services.ncaam_parlay_service import publication_timing

    tip = datetime(2026, 11, 25, 0, 0, tzinfo=timezone.utc)
    starts = [tip + timedelta(hours=2), tip]
    assert publication_timing(tip - timedelta(minutes=30), starts) == "on_time"
    assert publication_timing(tip - timedelta(minutes=29, seconds=59), starts) == "late_pregame"
    assert publication_timing(tip, starts) == "after_tip"
    assert publication_timing(None, starts) == "unverified"
    assert publication_timing(tip, [None, tip]) == "unverified"


def test_ticket_prices_apply_leg_floor_before_maximizing_payout():
    from src.services.ncaam_parlay_service import _price_multi_leg_combo

    legs = [
        {"win_prob": 0.55, "price": 120, "_dk_fd_prices": {"DraftKings": -150, "FanDuel": -105}},
        {"win_prob": 0.55, "price": 170, "_dk_fd_prices": {"DraftKings": 170, "FanDuel": -105}},
    ]
    priced, _, book, _ = _price_multi_leg_combo(legs, 0.02)
    assert book == "FanDuel"
    for leg in priced:
        assert abs(leg["ev_per_unit"] - (0.55 * (1 + 100 / 105) - 1)) < 1e-10
        assert leg["ev"] == leg["ev_per_unit"]
    assert _price_multi_leg_combo(legs, 0.1) is None


def test_compute_ncaam_parlays_today_recovers_concurrent_locked_parlay(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today
    import src.database as db

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_2h = (now + timedelta(minutes=120)).isoformat()

    ml_rows = [
        {
            "event_id": "evt_r1",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "Duke",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -145,
            "win_prob": 0.65,
            "ev_per_unit": 0.095,
            "selection": "Duke",
            "away_team": "Siena",
            "home_team": "Duke",
            "start_time": tip_2h,
            "day_et": today_et,
        },
        {
            "event_id": "evt_r2",
            "model_version": "v2",
            "market_type": "MONEYLINE",
            "pick": "UConn",
            "outcome": "PENDING",
            "bet_line": None,
            "price": -145,
            "win_prob": 0.66,
            "ev_per_unit": 0.11,
            "selection": "UConn",
            "away_team": "Rider",
            "home_team": "UConn",
            "start_time": tip_2h,
            "day_et": today_et,
        },
    ]

    raced_locked_at = (now - timedelta(seconds=2)).isoformat()
    raced_payload = {
        "american_odds": 215,
        "p_win": 0.43,
        "ev": 0.09,
        "lock_reason": "bet_now",
        "legs": [
            {
                "event_id": "evt_r1",
                "matchup": "Siena @ Duke",
                "team_pick": "Duke",
                "market_type": "MONEYLINE",
                "side": "HOME",
                "price": -145,
                "start_time": tip_2h,
                "outcome": "PENDING",
            },
            {
                "event_id": "evt_r2",
                "matchup": "Rider @ UConn",
                "team_pick": "UConn",
                "market_type": "MONEYLINE",
                "side": "HOME",
                "price": -145,
                "start_time": tip_2h,
                "outcome": "PENDING",
            },
        ],
    }

    select_locked_calls = {"n": 0}

    class _CommitFakeConn(_FakeConn):
        def commit(self):
            pass

        def cursor(self):
            return _FakeCursor([])

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "with latest_preds as" in s:
            return _FakeCursor(ml_rows)
        if "select (now() at time zone 'america/new_york'" in s:
            return _FakeCursor([(today_et,)])
        if "from odds_snapshots" in s and "canon_book" in s:
            return _FakeCursor([
                {"event_id": "evt_r1", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -145},
                {"event_id": "evt_r2", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -145},
            ])
        if "insert into recommended_parlays" in s:
            return _FakeCursor([])  # Lost race via ON CONFLICT DO NOTHING
        if "select parlay_json, locked_at" in s and "from recommended_parlays" in s:
            select_locked_calls["n"] += 1
            if select_locked_calls["n"] == 1:
                return _FakeCursor([])  # Not yet locked before race
            return _FakeCursor([{
                "parlay_json": json.dumps(raced_payload),
                "locked_at": raced_locked_at,
                "american_odds": 215,
                "p_win": 0.43,
                "ev": 0.09,
                "bucket": "high_confidence",
            }])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "get_admin_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    res = compute_ncaam_parlays_today(date=today_et, persist=False)
    odp = res["official_daily_parlay"]
    assert select_locked_calls["n"] == 2
    assert odp is not None
    assert odp["is_locked"] is True
    assert odp["locked_at"] == raced_locked_at
    assert odp["american_odds"] == 215
    assert odp["lock_reason"] == "bet_now"


def test_parlay_shared_book_switch_syncs_leg_and_combo_bet_timing():
    """When _price_multi_leg_combo locks a leg onto a different shared book (e.g. FanDuel -> DraftKings), timing text matches the parlay book."""
    from datetime import datetime, timedelta, timezone
    from src.services.ncaam_parlay_service import (
        _attach_leg_timing,
        _price_multi_leg_combo,
        build_three_leg_high_payout_parlays,
    )
    from src.utils.bet_timing import combine_parlay_bet_timing

    now = datetime(2026, 11, 25, 16, 0, tzinfo=timezone.utc)
    tip_5h = (now + timedelta(hours=5)).isoformat()

    # Leg A's standalone best book is FanDuel (-110 with sharp price edge),
    # while DraftKings also qualifies (-115) and is the only shared book with Leg B/C.
    leg_a = {
        "event_id": "evt_sync_a",
        "matchup": "Away A @ Home A",
        "away_team": "Away A",
        "home_team": "Home A",
        "team_pick": "Home A -3.5",
        "market_type": "SPREAD",
        "side": "HOME",
        "market_line": -3.5,
        "price": -110,
        "book": "FanDuel",
        "win_prob": 0.62,
        "ev": 0.1836,
        "ev_per_unit": 0.1836,
        "outcome": "PENDING",
        "start_time": tip_5h,
        "_dk_fd_prices": {"FanDuel": -110, "DraftKings": -115},
        "_book_times": {"FanDuel": now.isoformat(), "DraftKings": now.isoformat()},
        "_timing_payload": {
            "movement_tags": ["sharp_price_edge"],
            "sharp_edge_pts": 1.0,
            "bet_timing": {
                "action": "BET_NOW",
                "label": "Bet Now",
                "short_label": "Bet Now",
                "tone": "emerald",
                "reason": "FanDuel is offering a better number than sharp books — take it before it adjusts.",
            },
        },
        "_timing_context": {},
    }
    leg_b = {
        "event_id": "evt_sync_b",
        "matchup": "Away B @ Home B",
        "away_team": "Away B",
        "home_team": "Home B",
        "team_pick": "Home B ML",
        "market_type": "MONEYLINE",
        "side": "HOME",
        "price": 135,
        "book": "DraftKings",
        "win_prob": 0.56,
        "ev": 0.316,
        "ev_per_unit": 0.316,
        "outcome": "PENDING",
        "start_time": tip_5h,
        "_dk_fd_prices": {"DraftKings": 135},
        "_book_times": {"DraftKings": now.isoformat()},
        "_timing_payload": {"movement_tags": ["sharp_price_edge"], "sharp_edge_pts": 0.8},
        "_timing_context": {},
    }
    leg_c = {
        "event_id": "evt_sync_c",
        "matchup": "Away C @ Home C",
        "away_team": "Away C",
        "home_team": "Home C",
        "team_pick": "Home C ML",
        "market_type": "MONEYLINE",
        "side": "HOME",
        "price": 120,
        "book": "DraftKings",
        "win_prob": 0.56,
        "ev": 0.232,
        "ev_per_unit": 0.232,
        "outcome": "PENDING",
        "start_time": tip_5h,
        "_dk_fd_prices": {"DraftKings": 120},
        "_book_times": {"DraftKings": now.isoformat()},
        "_timing_payload": {},
        "_timing_context": {},
    }

    dtp_by_eid = {
        "evt_sync_a": {
            "is_actionable": True,
            "rec": {
                "bet_type": "SPREAD",
                "side": "HOME",
                "book": "FanDuel",
                "movement_tags": ["sharp_price_edge"],
                "sharp_edge_pts": 1.0,
                "bet_timing": leg_a["_timing_payload"]["bet_timing"],
            },
            "context": {},
        }
    }

    for lg in (leg_a, leg_b, leg_c):
        _attach_leg_timing(lg, dtp_by_eid.get(lg["event_id"]), now)

    priced_2 = _price_multi_leg_combo((leg_a, leg_b), 0.0, dtp_by_eid=dtp_by_eid, now_utc=now)
    assert priced_2 is not None
    combo_legs, _dec, parlay_book, same_book = priced_2
    assert same_book is True
    assert parlay_book == "DraftKings"
    for cl in combo_legs:
        assert cl["book"] == "DraftKings"
        reason = str((cl.get("bet_timing") or {}).get("reason") or "")
        assert "FanDuel" not in reason
    combo_bt = combine_parlay_bet_timing(combo_legs, now_utc=now)
    assert combo_bt is not None
    assert "FanDuel" not in str(combo_bt.get("reason") or "")

    # Also test 3-leg high-payout parlays re-syncing book timing onto DraftKings
    threes = build_three_leg_high_payout_parlays(
        [leg_a, leg_b, leg_c],
        min_ev=0.04,
        odds_lo=100,
        odds_hi=1500,
        now_utc=now,
        dtp_by_eid=dtp_by_eid,
    )
    assert len(threes) == 1
    assert threes[0]["parlay_book"] == "DraftKings"
    assert "FanDuel" not in str((threes[0].get("bet_timing") or {}).get("reason") or "")
    for cl in threes[0]["legs"]:
        assert "FanDuel" not in str((cl.get("bet_timing") or {}).get("reason") or "")


def test_ncaam_slate_team_key_normalization_and_sql():
    from src.utils.ncaam_slate import SLATE_CTE, normalize_ncaam_team_key, team_key_sql

    assert normalize_ncaam_team_key("St. Peter's") == normalize_ncaam_team_key("Saint Peter's")
    assert normalize_ncaam_team_key("SE Louisiana") == normalize_ncaam_team_key("Southeastern Louisiana")
    assert normalize_ncaam_team_key("Grambling State") == normalize_ncaam_team_key("Grambling")
    assert normalize_ncaam_team_key("Warner Southern") == normalize_ncaam_team_key("Warner Royals")
    assert normalize_ncaam_team_key("Mt. St. Mary's") == normalize_ncaam_team_key("Mount St. Mary's")
    # Do not corrupt trailing "St." into "Saint"
    assert normalize_ncaam_team_key("Michigan St.") != normalize_ncaam_team_key("Michigan Saint")
    assert normalize_ncaam_team_key("NC State") != normalize_ncaam_team_key("North Carolina")

    sql_expr = team_key_sql("e.home_team")
    # Must use Postgres POSIX regex syntax (never PCRE \b) and never '?' (turns into %s in _exec) or bare '%'
    assert "\\b" not in sql_expr
    assert "?" not in sql_expr
    assert "%" not in sql_expr
    assert "?" not in SLATE_CTE
    assert "LEAST(home_key, away_key)" in SLATE_CTE
    # Simulate _exec's '?' -> '%s' substitution and verify only the 2 BETWEEN date params remain
    transformed = SLATE_CTE.replace("?", "%s").replace("%%", "")
    assert transformed.count("%s") == 2


def test_publication_timing_supports_three_leg_parlays():
    from src.services.ncaam_parlay_service import publication_timing

    tip = datetime(2026, 12, 5, 20, 0, tzinfo=timezone.utc)
    starts = [tip + timedelta(hours=3), tip + timedelta(hours=1), tip]
    assert publication_timing(tip - timedelta(minutes=30), starts) == "on_time"
    assert publication_timing(tip - timedelta(minutes=29), starts) == "late_pregame"
    assert publication_timing(tip - timedelta(minutes=60), [tip, tip + timedelta(hours=1), None]) == "unverified"


def test_compute_ncaam_parlays_today_locks_disjoint_ml2_and_value2_only(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today
    import src.database as db

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_5h = (now + timedelta(minutes=300)).isoformat()

    # 3 legs: Leg 1 & Leg 2 form ML2 (~+185), Leg 1/2/3 form ML3 (~+440),
    # and we add a 4th leg so VALUE2 (+100..+500) also has a distinct non-ML2 pair!
    ml_rows = [
        {"event_id": "evt_t1", "model_version": "3.0.5-dk-fd", "market_type": "MONEYLINE", "pick": "Duke", "selection": "Duke ML", "outcome": "PENDING", "bet_line": None, "price": -145, "win_prob": 0.66, "ev_per_unit": 0.11, "away_team": "Wake", "home_team": "Duke", "start_time": tip_5h},
        {"event_id": "evt_t2", "model_version": "3.0.5-dk-fd", "market_type": "MONEYLINE", "pick": "UConn", "selection": "UConn ML", "outcome": "PENDING", "bet_line": None, "price": -145, "win_prob": 0.65, "ev_per_unit": 0.10, "away_team": "Xavier", "home_team": "UConn", "start_time": tip_5h},
        {"event_id": "evt_t3", "model_version": "3.0.5-dk-fd", "market_type": "MONEYLINE", "pick": "Kansas", "selection": "Kansas ML", "outcome": "PENDING", "bet_line": None, "price": -115, "win_prob": 0.59, "ev_per_unit": 0.10, "away_team": "Baylor", "home_team": "Kansas", "start_time": tip_5h},
        {"event_id": "evt_t4", "model_version": "3.0.5-dk-fd", "market_type": "MONEYLINE", "pick": "Gonzaga", "selection": "Gonzaga ML", "outcome": "PENDING", "bet_line": None, "price": -110, "win_prob": 0.58, "ev_per_unit": 0.10, "away_team": "UCLA", "home_team": "Gonzaga", "start_time": tip_5h},
    ]

    inserted_kinds = []

    class _CommitFakeConn(_FakeConn):
        def commit(self):
            pass

        def cursor(self):
            return _FakeCursor([])

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "with latest_preds as" in s:
            return _FakeCursor(ml_rows)
        if "select (now() at time zone 'america/new_york'" in s:
            return _FakeCursor([(today_et,)])
        if "from odds_snapshots" in s and "canon_book" in s:
            return _FakeCursor([
                {"event_id": "evt_t1", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -145},
                {"event_id": "evt_t2", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -145},
                {"event_id": "evt_t3", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -115},
                {"event_id": "evt_t4", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -110},
            ])
        if "insert into recommended_parlays" in s:
            if params and len(params) >= 4:
                inserted_kinds.append(params[3])
            return _FakeCursor([{"locked_at": now}])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "get_admin_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    # By default VALUE2 is paused: only ML2 locks.
    res_default = compute_ncaam_parlays_today(date=today_et, persist=True)
    assert inserted_kinds == ["ML2"]
    assert res_default["official_daily_parlay"]["kind"] == "ML2"
    assert res_default["official_value_parlay"] is None
    assert res_default["official_three_leg_parlay"] is None
    assert len(res_default["locked_daily_parlays"]) == 1

    # With NCAAM_ENABLE_VALUE2_LOCKS=1, both ML2 and disjoint VALUE2 lock.
    inserted_kinds.clear()
    monkeypatch.setenv("NCAAM_ENABLE_VALUE2_LOCKS", "1")
    res = compute_ncaam_parlays_today(date=today_et, persist=True)
    assert set(inserted_kinds) == {"ML2", "VALUE2"}
    assert res["official_daily_parlay"]["kind"] == "ML2"
    assert res["official_value_parlay"]["kind"] == "VALUE2"
    assert res["official_three_leg_parlay"] is None
    ml2_eids = {lg["event_id"] for lg in res["official_daily_parlay"]["legs"]}
    val2_eids = {lg["event_id"] for lg in res["official_value_parlay"]["legs"]}
    assert ml2_eids.isdisjoint(val2_eids)
    assert len(res["locked_daily_parlays"]) == 2


def test_parlay_performance_report_includes_and_grades_value2_and_ml3(monkeypatch):
    import src.database as db

    locked_at = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    tip = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)

    parlay_rows = [
        {
            "id": "p_ml3",
            "kind": "ML3",
            "date_et": "2026-12-04",
            "american_odds": 520,
            "p_win": 0.19,
            "ev": 0.178,
            "bucket": "three_leg",
            "event_id_1": "e1",
            "event_id_2": "e2",
            "locked_at": locked_at,
            "created_at": locked_at,
            "parlay_json": json.dumps({
                "american_odds": 520,
                "legs": [
                    {"event_id": "e1", "team_pick": "A -2.5", "market_type": "SPREAD", "side": "HOME", "market_line": -2.5, "price": -110, "model_version": "3.0.5-dk-fd", "outcome": "PENDING"},
                    {"event_id": "e2", "team_pick": "B +4.5", "market_type": "SPREAD", "side": "AWAY", "market_line": 4.5, "price": -110, "model_version": "3.0.5-dk-fd", "outcome": "PENDING"},
                    {"event_id": "e3", "team_pick": "C ML", "market_type": "MONEYLINE", "side": "HOME", "price": -130, "model_version": "3.0.5-dk-fd", "outcome": "PENDING"},
                ],
            }),
        },
        {
            "id": "p_val2",
            "kind": "VALUE2",
            "date_et": "2026-12-04",
            "american_odds": 264,
            "p_win": 0.30,
            "ev": 0.09,
            "bucket": "payout_band",
            "event_id_1": "e1",
            "event_id_2": "e3",
            "locked_at": locked_at,
            "created_at": locked_at,
            "parlay_json": json.dumps({
                "american_odds": 264,
                "legs": [
                    {"event_id": "e1", "team_pick": "A -2.5", "market_type": "SPREAD", "side": "HOME", "market_line": -2.5, "price": -110, "model_version": "3.0.5-dk-fd", "outcome": "PENDING"},
                    {"event_id": "e3", "team_pick": "C ML", "market_type": "MONEYLINE", "side": "HOME", "price": -110, "model_version": "3.0.5-dk-fd", "outcome": "PENDING"},
                ],
            }),
        },
    ]

    game_rows = [
        {"event_id": "e1", "away_team": "OppA", "home_team": "A", "start_time": tip, "away_score": 70, "home_score": 80, "home_score_1h": 40, "away_score_1h": 34, "final": True},
        {"event_id": "e2", "away_team": "B", "home_team": "OppB", "start_time": tip + timedelta(hours=1), "away_score": 72, "home_score": 74, "home_score_1h": 35, "away_score_1h": 35, "final": True},
        {"event_id": "e3", "away_team": "OppC", "home_team": "C", "start_time": tip + timedelta(hours=2), "away_score": 65, "home_score": 70, "home_score_1h": 32, "away_score_1h": 30, "final": True},
    ]

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "from recommended_parlays" in s:
            return _FakeCursor(parlay_rows)
        if "from events e" in s and "left join game_results gr" in s:
            return _FakeCursor(game_rows)
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)
    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")

    client = TestClient(app)
    resp = client.get(
        "/api/ncaam/parlays/performance-report?days=400&season=2026-27",
        headers={"X-BASEMENT-KEY": "test-secret"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["record"]["won"] == 2
    by_id = {x["id"]: x for x in data["items"]}
    assert by_id["p_ml3"]["kind"] == "ML3"
    assert by_id["p_ml3"]["leg_count"] == 3
    assert by_id["p_ml3"]["outcome"] == "WON"
    assert by_id["p_val2"]["kind"] == "VALUE2"
    assert by_id["p_val2"]["outcome"] == "WON"


def test_historical_parlay_alternate_odds_enforce_pre_tip_cutoff(monkeypatch):
    import src.database as db
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    past_day = "2026-11-20"
    tip = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)
    seen_odds_sql = []

    ml_rows = [
        {"event_id": "evt_p1", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "Duke", "selection": "Duke ML", "outcome": "WON", "bet_line": None, "price": -145, "win_prob": 0.66, "ev_per_unit": 0.10, "away_team": "Wake", "home_team": "Duke", "start_time": tip.isoformat()},
        {"event_id": "evt_p2", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "UConn", "selection": "UConn ML", "outcome": "WON", "bet_line": None, "price": -145, "win_prob": 0.65, "ev_per_unit": 0.10, "away_team": "Xavier", "home_team": "UConn", "start_time": tip.isoformat()},
    ]

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "with latest_preds as" in s:
            return _FakeCursor(ml_rows)
        if "from odds_snapshots" in s and "canon_book" in s:
            seen_odds_sql.append(s)
            return _FakeCursor([])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    compute_ncaam_parlays_today(date=past_day, persist=False)
    assert len(seen_odds_sql) == 1
    assert "join events e on e.id = o.event_id" in seen_odds_sql[0]
    assert "o.captured_at < e.start_time" in seen_odds_sql[0]


def test_grading_needs_half_includes_parlay_1h_legs_and_grades_half_scores(monkeypatch):
    import src.database as db
    import src.services.grading_service as gs_mod
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    seen_queries = []

    def fake_gs_exec(_conn, sql, params=None):
        seen_queries.append(" ".join(sql.split()))
        return _FakeCursor([])

    monkeypatch.setattr(gs_mod, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(gs_mod, "_exec", fake_gs_exec)
    monkeypatch.setattr(gs_mod, "fetch_espn_scoreboard_finals", lambda *a, **kw: [])
    monkeypatch.setattr("requests.get", lambda *a, **kw: type("R", (), {"status_code": 200, "raise_for_status": lambda s: None, "json": lambda s: {"games": []}})())

    svc = gs_mod.GradingService()
    svc._ingest_latest_scores("NCAAM", backfill_days=1, extra_dates=["2026-12-10"])
    assert any("recommended_parlays" in q and "_1H" in q for q in seen_queries)

    # Verify locked 1H parlay leg grades from 1H scores even when full game isn't final yet
    day_str = "2026-12-10"
    locked_row = {
        "id": "rp_1h_test",
        "kind": "ML2",
        "bucket": "high_confidence",
        "american_odds": 260,
        "p_win": 0.34,
        "ev": 0.12,
        "locked_at": datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc),
        "parlay_json": json.dumps({
            "kind": "ML2",
            "american_odds": 260,
            "p_win": 0.34,
            "ev": 0.12,
            "legs": [
                {
                    "event_id": "evt_1h_only",
                    "team_pick": "1H OVER 65.5",
                    "market_type": "TOTAL_1H",
                    "side": "OVER",
                    "market_line": 65.5,
                    "price": -110,
                    "outcome": "PENDING",
                },
                {
                    "event_id": "evt_fg_wait",
                    "team_pick": "Duke ML",
                    "market_type": "MONEYLINE",
                    "side": "HOME",
                    "price": -140,
                    "outcome": "PENDING",
                },
            ],
        }),
    }

    def fake_parlay_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "from recommended_parlays" in s and "locked_at is not null" in s:
            return _FakeCursor([locked_row])
        if "join game_results g on g.event_id = e.id" in s:
            assert "home_score_1h is not null" in s
            return _FakeCursor([
                {"event_id": "evt_1h_only", "home_team": "Idaho St", "away_team": "Sac St", "home_score": 38, "away_score": 34, "home_score_1h": 38, "away_score_1h": 34, "final": False},
                {"event_id": "evt_fg_wait", "home_team": "Duke", "away_team": "Wake", "home_score": 40, "away_score": 35, "home_score_1h": 40, "away_score_1h": 35, "final": False},
            ])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_parlay_exec)
    res = compute_ncaam_parlays_today(date=day_str, persist=False)
    odp = res["official_daily_parlay"]
    assert odp is not None
    assert odp["legs"][0]["outcome"] == "WON"
    assert odp["legs"][1]["outcome"] == "PENDING"
    assert odp["outcome"] == "PENDING"


def test_parlay_blocks_zero_conviction_and_excludes_1h_from_new_locks(monkeypatch):
    import src.database as db
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    today_et = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    tip_4h = (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    ml_rows = [
        {"event_id": "evt_conv0", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "NonD1Host", "selection": "NonD1Host", "outcome": "PENDING", "bet_line": None, "price": -200, "win_prob": 0.72, "ev_per_unit": 0.08, "away_team": "West Florida", "home_team": "NonD1Host", "start_time": tip_4h},
        {"event_id": "evt_ok1", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "GoodA", "selection": "GoodA", "outcome": "PENDING", "bet_line": None, "price": -145, "win_prob": 0.66, "ev_per_unit": 0.11, "away_team": "OppA", "home_team": "GoodA", "start_time": tip_4h},
    ]
    dtp_rows = [
        {
            "event_id": "evt_conv0",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "West Florida",
            "home_team": "NonD1Host",
            "start_time": tip_4h,
            "rec_json": {"bet_type": "SPREAD", "side": "HOME", "selection": "NonD1Host -7.5", "market_line": -7.5, "price": -110, "win_prob": 0.56, "ev": 0.06, "model_version": "3.0.7-dk-fd"},
            "context_json": {"conviction_sources": 0},
        },
        {
            "event_id": "evt_1h_cand",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "Road1H",
            "home_team": "Home1H",
            "start_time": tip_4h,
            "rec_json": {"bet_type": "SPREAD_1H", "side": "AWAY", "selection": "Road1H 1H +2.5", "market_line": 2.5, "price": -110, "win_prob": 0.57, "ev": 0.08, "book": "DraftKings", "model_version": "3.0.7-dk-fd"},
            "context_json": {"conviction_sources": 3},
        },
        {
            "event_id": "evt_low_sp",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "LowAway",
            "home_team": "LowHome",
            "start_time": tip_4h,
            "rec_json": {"bet_type": "SPREAD", "side": "AWAY", "selection": "LowAway +3.5", "market_line": 3.5, "price": -110, "win_prob": 0.54, "ev": 0.025, "book": "DraftKings", "model_version": "3.0.7-dk-fd"},
            "context_json": {"conviction_sources": 2},
        },
        {
            "event_id": "evt_ok2",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "RoadGoodB",
            "home_team": "HomeGoodB",
            "start_time": tip_4h,
            "rec_json": {"bet_type": "SPREAD", "side": "AWAY", "selection": "RoadGoodB +4.5", "market_line": 4.5, "price": -110, "win_prob": 0.56, "ev": 0.065, "book": "DraftKings", "model_version": "3.0.7-dk-fd"},
            "context_json": {"conviction_sources": 3},
        },
    ]

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "with latest_preds as" in s:
            return _FakeCursor(ml_rows)
        if "from daily_top_picks" in s:
            return _FakeCursor(dtp_rows)
        if "from odds_snapshots" in s and "canon_book" in s:
            return _FakeCursor([
                {"event_id": "evt_ok1", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now_iso, "canon_book": "DraftKings", "line_value": None, "price": -145},
                {"event_id": "evt_1h_cand", "market_type": "SPREAD_1H", "side": "AWAY", "captured_at": now_iso, "canon_book": "DraftKings", "line_value": 2.5, "price": -110},
                {"event_id": "evt_low_sp", "market_type": "SPREAD", "side": "AWAY", "captured_at": now_iso, "canon_book": "DraftKings", "line_value": 3.5, "price": -110},
                {"event_id": "evt_ok2", "market_type": "SPREAD", "side": "AWAY", "captured_at": now_iso, "canon_book": "DraftKings", "line_value": 4.5, "price": -110},
            ])
        if "from recommended_parlays" in s:
            return _FakeCursor([])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    res = compute_ncaam_parlays_today(date=today_et, persist=False)
    all_leg_eids = {lg["event_id"] for c in (res["high_confidence"] + res["payout_band"]) for lg in c["legs"]}
    assert "evt_conv0" not in all_leg_eids
    assert "evt_low_sp" not in all_leg_eids  # 0.025 < 0.035 spread floor

    odp = res.get("official_daily_parlay")
    if odp:
        assert all(str(lg.get("market_type") or "").upper() not in ("SPREAD_1H", "TOTAL_1H") for lg in odp["legs"])
        assert {lg["event_id"] for lg in odp["legs"]} == {"evt_ok1", "evt_ok2"}


def test_parlay_no_leg_reuse_when_only_three_qualifying_legs_exist(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today
    import src.database as db

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_5h = (now + timedelta(minutes=300)).isoformat()

    ml_rows = [
        {"event_id": "evt_d1", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "Duke", "selection": "Duke ML", "outcome": "PENDING", "bet_line": None, "price": -145, "win_prob": 0.66, "ev_per_unit": 0.11, "away_team": "Wake", "home_team": "Duke", "start_time": tip_5h},
        {"event_id": "evt_d2", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "UConn", "selection": "UConn ML", "outcome": "PENDING", "bet_line": None, "price": -145, "win_prob": 0.65, "ev_per_unit": 0.10, "away_team": "Xavier", "home_team": "UConn", "start_time": tip_5h},
        {"event_id": "evt_d3", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "Kansas", "selection": "Kansas ML", "outcome": "PENDING", "bet_line": None, "price": -115, "win_prob": 0.59, "ev_per_unit": 0.10, "away_team": "Baylor", "home_team": "Kansas", "start_time": tip_5h},
    ]
    inserted_kinds = []

    class _CommitFakeConn(_FakeConn):
        def commit(self):
            pass

        def cursor(self):
            return _FakeCursor([])

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "with latest_preds as" in s:
            return _FakeCursor(ml_rows)
        if "select (now() at time zone 'america/new_york'" in s:
            return _FakeCursor([(today_et,)])
        if "from odds_snapshots" in s and "canon_book" in s:
            return _FakeCursor([
                {"event_id": "evt_d1", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -145},
                {"event_id": "evt_d2", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -145},
                {"event_id": "evt_d3", "market_type": "MONEYLINE", "side": "HOME", "captured_at": now, "canon_book": "DraftKings", "line_value": None, "price": -115},
            ])
        if "insert into recommended_parlays" in s:
            if params and len(params) >= 4:
                inserted_kinds.append(params[3])
            return _FakeCursor([{"locked_at": now}])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "get_admin_db_connection", lambda: _CommitFakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    res = compute_ncaam_parlays_today(date=today_et, persist=True)
    assert inserted_kinds == ["ML2"]
    assert res["official_daily_parlay"] is not None
    assert res["official_value_parlay"] is None
    assert res["official_three_leg_parlay"] is None
    assert len(res["locked_daily_parlays"]) == 1


def test_historical_locked_ml3_still_hydrates(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today
    import src.database as db

    past_day = "2026-12-12"
    locked_at = datetime(2026, 12, 12, 16, 0, tzinfo=timezone.utc)
    tip = datetime(2026, 12, 12, 21, 0, tzinfo=timezone.utc)

    ml3_row = {
        "id": "hist_ml3",
        "kind": "ML3",
        "american_odds": 615,
        "p_win": 0.16,
        "ev": 0.14,
        "bucket": "three_leg",
        "locked_at": locked_at,
        "parlay_json": json.dumps({
            "kind": "ML3",
            "american_odds": 615,
            "p_win": 0.16,
            "ev": 0.14,
            "lock_reason": "bet_now",
            "legs": [
                {"event_id": "e1", "team_pick": "UNC +1.5", "market_type": "SPREAD", "side": "AWAY", "market_line": 1.5, "price": -110, "start_time": tip.isoformat(), "outcome": "LOST"},
                {"event_id": "e2", "team_pick": "SMC +5.5", "market_type": "SPREAD", "side": "AWAY", "market_line": 5.5, "price": -110, "start_time": tip.isoformat(), "outcome": "WON"},
                {"event_id": "e3", "team_pick": "Butler +8.5", "market_type": "SPREAD", "side": "AWAY", "market_line": 8.5, "price": -110, "start_time": tip.isoformat(), "outcome": "WON"},
            ],
        }),
    }

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "from recommended_parlays" in s and "locked_at is not null" in s:
            return _FakeCursor([ml3_row])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    res = compute_ncaam_parlays_today(date=past_day, persist=False)
    o3 = res["official_three_leg_parlay"]
    assert o3 is not None
    assert o3["kind"] == "ML3"
    assert o3["is_locked"] is True
    assert len(o3["legs"]) == 3


def test_stricter_parlay_leg_and_ml2_gates(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_5h = (now + timedelta(minutes=300)).isoformat()

    # Subcase A: Two -110 spread legs (+264, p_win=0.3136, conv=3) fail ML2 (requires ML anchor, <=+235, >=36%),
    # and VALUE2 is paused by default unless NCAAM_ENABLE_VALUE2_LOCKS=1.
    dtp_spread_pair = [
        {
            "event_id": "evt_sp1",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "Away1",
            "home_team": "Home1",
            "start_time": tip_5h,
            "rec_json": {"bet_type": "SPREAD", "side": "AWAY", "selection": "Away1 +4.5", "market_line": 4.5, "price": -110, "book": "DraftKings", "win_prob": 0.56, "ev": 0.069, "sharp_edge_pts": 1.0, "movement_tags": ["sharp_price_edge"], "conviction_sources": 3},
            "context_json": {"conviction_sources": 3},
        },
        {
            "event_id": "evt_sp2",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "Away2",
            "home_team": "Home2",
            "start_time": tip_5h,
            "rec_json": {"bet_type": "SPREAD", "side": "AWAY", "selection": "Away2 +5.5", "market_line": 5.5, "price": -110, "book": "DraftKings", "win_prob": 0.56, "ev": 0.069, "sharp_edge_pts": 1.0, "movement_tags": ["sharp_price_edge"], "conviction_sources": 3},
            "context_json": {"conviction_sources": 3},
        },
    ]
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=[], dtp_rows=dtp_spread_pair, inserts_out=[])
    res_a = compute_ncaam_parlays_today(date=today_et, persist=False)
    assert res_a["official_daily_parlay"] is None
    assert res_a["official_value_parlay"] is None

    monkeypatch.setenv("NCAAM_ENABLE_VALUE2_LOCKS", "1")
    res_a_val = compute_ncaam_parlays_today(date=today_et, persist=False)
    assert res_a_val["official_daily_parlay"] is None
    assert res_a_val["official_value_parlay"] is not None
    assert res_a_val["official_value_parlay"]["kind"] == "VALUE2"

    # Subcase B: Spread legs with conviction_sources=1, is_smart_risk=True, or ev=0.04 (< 0.05)
    # are all rejected from locked daily parlays even with a strong ML anchor leg.
    anchor_ml = [
        {"event_id": "evt_ml_anchor", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "Duke", "selection": "Duke ML", "outcome": "PENDING", "bet_line": None, "price": -145, "win_prob": 0.66, "ev_per_unit": 0.11, "away_team": "Wake", "home_team": "Duke", "start_time": tip_5h},
    ]
    disqualified_variants = [
        {"event_id": "evt_bad_conv1", "conviction_sources": 1, "is_smart_risk": False, "win_prob": 0.56, "ev": 0.07},
        {"event_id": "evt_bad_smart", "conviction_sources": 3, "is_smart_risk": True, "win_prob": 0.56, "ev": 0.07},
        {"event_id": "evt_bad_ev", "conviction_sources": 3, "is_smart_risk": False, "win_prob": 0.545, "ev": 0.04},
    ]
    for bad in disqualified_variants:
        dtp_bad = [
            {
                "event_id": bad["event_id"],
                "is_actionable": True,
                "model_version": "3.0.7-dk-fd",
                "away_team": "BadAway",
                "home_team": "BadHome",
                "start_time": tip_5h,
                "rec_json": {
                    "bet_type": "SPREAD",
                    "side": "AWAY",
                    "selection": "BadAway +4.5",
                    "market_line": 4.5,
                    "price": -110,
                    "book": "DraftKings",
                    "win_prob": bad["win_prob"],
                    "ev": bad["ev"],
                    "is_smart_risk": bad["is_smart_risk"],
                    "sharp_edge_pts": 1.0,
                    "movement_tags": ["sharp_price_edge"],
                    "conviction_sources": bad["conviction_sources"],
                },
                "context_json": {"conviction_sources": bad["conviction_sources"]},
            }
        ]
        _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=anchor_ml, dtp_rows=dtp_bad, inserts_out=[])
        res_b = compute_ncaam_parlays_today(date=today_et, persist=False)
        assert res_b["official_daily_parlay"] is None, f"expected ML2 rejection for {bad['event_id']}"
        assert res_b["official_value_parlay"] is None, f"expected VALUE2 rejection for {bad['event_id']}"


def test_parlay_blocks_extreme_blowout_spread_and_gates_early_rating_lock(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today

    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_6h = (now + timedelta(hours=6)).isoformat()

    ml_anchor = [
        {"event_id": "evt_ml_base", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "Elon", "selection": "Elon ML", "outcome": "PENDING", "bet_line": None, "price": -135, "win_prob": 0.65, "ev_per_unit": 0.10, "away_team": "Longwood", "home_team": "Elon", "start_time": tip_6h},
    ]

    # 1) Extreme blowout spread (+34.5 > 20.0 cap) cannot lock into ML2 or VALUE2.
    dtp_blowout = [
        {
            "event_id": "evt_blowout_34",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "LIU",
            "home_team": "Louisville",
            "start_time": tip_6h,
            "rec_json": {
                "bet_type": "SPREAD",
                "side": "AWAY",
                "selection": "LIU +34.5",
                "market_line": 34.5,
                "price": -115,
                "book": "DraftKings",
                "win_prob": 0.58,
                "ev": 0.086,
                "sharp_edge_pts": 1.0,
                "movement_tags": ["sharp_price_edge"],
                "conviction_sources": 3,
            },
            "context_json": {"conviction_sources": 3},
        }
    ]
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=ml_anchor, dtp_rows=dtp_blowout, inserts_out=[])
    res_blow = compute_ncaam_parlays_today(date=today_et, persist=False)
    assert res_blow["official_daily_parlay"] is None
    assert res_blow["official_value_parlay"] is None

    # 2) Valid spread (+6.5) at >3h out without sharp/steam trigger stays unlocked (MONITOR);
    # adding a sharp_price_edge trigger locks immediately.
    dtp_rating_only = [
        {
            "event_id": "evt_early_spread",
            "is_actionable": True,
            "model_version": "3.0.7-dk-fd",
            "away_team": "Oakland",
            "home_team": "Toledo",
            "start_time": tip_6h,
            "rec_json": {
                "bet_type": "SPREAD",
                "side": "AWAY",
                "selection": "Oakland +6.5",
                "market_line": 6.5,
                "price": -110,
                "book": "DraftKings",
                "win_prob": 0.58,
                "ev": 0.086,
                "movement_tags": [],
                "conviction_sources": 3,
            },
            "context_json": {"conviction_sources": 3},
        }
    ]
    inserts_rating = []
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=ml_anchor, dtp_rows=dtp_rating_only, inserts_out=inserts_rating)
    res_rating = compute_ncaam_parlays_today(date=today_et, persist=False)
    odp_rating = res_rating["official_daily_parlay"]
    assert odp_rating is not None
    assert odp_rating["is_locked"] is False
    assert odp_rating["bet_timing"]["action"] == "MONITOR"
    assert len(inserts_rating) == 0

    dtp_sharp = [
        {
            **dtp_rating_only[0],
            "rec_json": {
                **dtp_rating_only[0]["rec_json"],
                "sharp_edge_pts": 1.0,
                "movement_tags": ["sharp_price_edge"],
            },
        }
    ]
    inserts_sharp = []
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=ml_anchor, dtp_rows=dtp_sharp, inserts_out=inserts_sharp)
    res_sharp = compute_ncaam_parlays_today(date=today_et, persist=False)
    odp_sharp = res_sharp["official_daily_parlay"]
    assert odp_sharp is not None
    assert odp_sharp["is_locked"] is True
    assert odp_sharp["lock_reason"] == "bet_now"
    assert len(inserts_sharp) == 1


def test_historical_locked_value2_hydrates_and_ml2_rejects_sub36_winprob(monkeypatch):
    from src.services.ncaam_parlay_service import compute_ncaam_parlays_today
    import src.database as db

    past_day = "2026-12-12"
    locked_at = datetime(2026, 12, 12, 16, 0, tzinfo=timezone.utc)
    tip = datetime(2026, 12, 12, 21, 0, tzinfo=timezone.utc)

    val2_row = {
        "id": "hist_val2",
        "kind": "VALUE2",
        "american_odds": 262,
        "p_win": 0.31,
        "ev": 0.12,
        "bucket": "payout_band",
        "locked_at": locked_at,
        "parlay_json": json.dumps({
            "kind": "VALUE2",
            "american_odds": 262,
            "p_win": 0.31,
            "ev": 0.12,
            "lock_reason": "bet_now",
            "legs": [
                {"event_id": "e1", "team_pick": "UNC +1.5", "market_type": "SPREAD", "side": "AWAY", "market_line": 1.5, "price": -110, "start_time": tip.isoformat(), "outcome": "WON"},
                {"event_id": "e2", "team_pick": "SMC +5.5", "market_type": "SPREAD", "side": "AWAY", "market_line": 5.5, "price": -110, "start_time": tip.isoformat(), "outcome": "WON"},
            ],
        }),
    }

    def fake_exec(_conn, sql, params=None):
        s = " ".join(sql.split()).lower()
        if "from recommended_parlays" in s and "locked_at is not null" in s:
            return _FakeCursor([val2_row])
        return _FakeCursor([])

    monkeypatch.setattr(db, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(db, "_exec", fake_exec)

    res_hist = compute_ncaam_parlays_today(date=past_day, persist=False)
    ov = res_hist["official_value_parlay"]
    assert ov is not None
    assert ov["kind"] == "VALUE2"
    assert ov["is_locked"] is True

    # ML2 rejects ML-anchored combo with p_win = 0.62 * 0.56 = 0.3472 < 0.36
    now = datetime.now(timezone.utc)
    today_et = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    tip_2h = (now + timedelta(minutes=120)).isoformat()
    sub36_ml = [
        {"event_id": "evt_sub1", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "FavA", "selection": "FavA ML", "outcome": "PENDING", "bet_line": None, "price": -135, "win_prob": 0.62, "ev_per_unit": 0.079, "away_team": "Opp1", "home_team": "FavA", "start_time": tip_2h},
        {"event_id": "evt_sub2", "model_version": "3.0.7-dk-fd", "market_type": "MONEYLINE", "pick": "FavB", "selection": "FavB ML", "outcome": "PENDING", "bet_line": None, "price": -110, "win_prob": 0.56, "ev_per_unit": 0.069, "away_team": "Opp2", "home_team": "FavB", "start_time": tip_2h},
    ]
    _mock_parlay_db(monkeypatch, today_et=today_et, ml_rows=sub36_ml, dtp_rows=[], inserts_out=[])
    res_sub = compute_ncaam_parlays_today(date=today_et, persist=False)
    assert res_sub["official_daily_parlay"] is None


def test_parlay_combine_leg_outcomes_settles_lost_with_pending_1h_and_grades_1h():
    from src.services.ncaam_parlay_service import combine_leg_outcomes, grade_parlay_leg_from_scores

    assert combine_leg_outcomes(["LOST", "PENDING"]) == "LOST"
    assert combine_leg_outcomes(["PENDING", "LOST"]) == "LOST"
    assert combine_leg_outcomes(["WON", "PENDING"]) == "PENDING"
    assert combine_leg_outcomes(["WON", "PUSH"]) == "WON (partial)"

    # 1H leg grades strictly off 1H scores even when full-game scores are None
    res_won = grade_parlay_leg_from_scores(
        {"market_type": "TOTAL_1H", "side": "OVER", "market_line": 65.5, "selection": "1H OVER 65.5"},
        {"home_score": None, "away_score": None, "home_score_1h": 36, "away_score_1h": 32},
    )
    assert res_won == "WON"

    res_missing_1h = grade_parlay_leg_from_scores(
        {"market_type": "TOTAL_1H", "side": "OVER", "market_line": 65.5, "selection": "1H OVER 65.5"},
        {"home_score": 78, "away_score": 70, "home_score_1h": None, "away_score_1h": None},
    )
    assert res_missing_1h is None

    res_missing_fg = grade_parlay_leg_from_scores(
        {"market_type": "SPREAD", "side": "HOME", "market_line": -4.5, "selection": "Home -4.5"},
        {"home_score": None, "away_score": None},
    )
    assert res_missing_fg is None



