from __future__ import annotations

import io
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

os.environ.setdefault("REQUIRE_DATABASE", "0")

from src.api import app
from src.config import settings
from src.api_clients.fanduel_client import FanDuelAPIClient
from src.parsers.statement_csv import parse_sportsbook_statement_csv
from src.services.bet_sync_service import (
    compute_actuals_model_reconciliation,
    ingest_browser_payload,
    ingest_normalized_bets,
)
from scripts.install_mac_sync_agent import build_launchd_plist


def test_fanduel_client_open_settled_and_cashout():
    open_resp = {
        "bets": [
            {
                "betId": "O/111/222",
                "placedDate": "2026-11-16T18:10:00.000Z",
                "currentSize": 25.0,
                "isSettled": False,
                "isInPlay": False,
                "betType": "SGL",
                "odds": {"american": -110},
                "legs": [
                    {
                        "parts": [
                            {
                                "selectionName": "Duke -3.5",
                                "eventMarketDescription": "Point Spread",
                                "eventDescription": "Duke @ North Carolina",
                                "competitionName": "NCAAB College Basketball",
                            }
                        ]
                    }
                ],
            }
        ]
    }
    settled_resp = {
        "bets": [
            {
                "betId": "O/111/222",  # Duplicate betId also in settled must dedupe cleanly
                "placedDate": "2026-11-16T18:10:00.000Z",
                "currentSize": 25.0,
                "payout": 47.73,
                "settledResult": "WIN",
                "isSettled": True,
                "betType": "SGL",
                "odds": {"american": -110},
                "legs": [
                    {
                        "parts": [
                            {
                                "selectionName": "Duke -3.5",
                                "eventMarketDescription": "Point Spread",
                                "eventDescription": "Duke @ North Carolina",
                                "competitionName": "NCAAB",
                            }
                        ]
                    }
                ],
            },
            {
                "betId": "O/333/444",
                "placedDate": "2026-11-15T20:00:00.000Z",
                "currentSize": 50.0,
                "payout": 32.0,
                "settledResult": "CASHOUT",
                "isSettled": True,
                "isInPlay": True,
                "betType": "SGL",
                "legs": [
                    {
                        "parts": [
                            {
                                "selectionName": "Over 148.5",
                                "eventMarketDescription": "Total Points",
                                "eventDescription": "Kansas @ Baylor",
                                "competitionName": "Men's College Basketball",
                                "decimalPrice": 1.91,
                            }
                        ]
                    }
                ],
            },
        ]
    }

    client = FanDuelAPIClient(auth_token="tok_abc")
    open_parsed = client._parse_api_response(open_resp, default_settled=False)
    assert len(open_parsed) == 1
    assert open_parsed[0]["status"] == "PENDING"
    assert open_parsed[0]["profit"] == 0.0
    assert open_parsed[0]["external_id"] == "O/111/222"
    assert open_parsed[0]["sport"] == "NCAAM"

    settled_parsed = client._parse_api_response(settled_resp, default_settled=True)
    assert len(settled_parsed) == 2
    assert settled_parsed[0]["status"] == "WON"
    assert settled_parsed[0]["profit"] == 22.73
    # Cashout below stake must record LOST with partial negative profit (-18.0)
    assert settled_parsed[1]["status"] == "LOST"
    assert settled_parsed[1]["profit"] == -18.0
    assert settled_parsed[1]["is_live"] is True
    assert settled_parsed[1]["odds"] == -110

    with patch.object(client, "fetch_bets", side_effect=[open_parsed, settled_parsed]):
        combined = client.fetch_all_recent_bets()
    assert len(combined) == 2
    assert {b["external_id"] for b in combined} == {"O/111/222", "O/333/444"}


def test_csv_statement_parser_bets_and_financials():
    dk_csv = "\n".join(
        [
            "Bet ID,Date Placed,Sport,Event,Bet Type,Selection,Odds,Stake,Payout,Status,Balance",
            "DK-9001,2026-11-15,NCAAM,Duke @ UNC,Spread,Duke -3.5,-105,$50.00,$97.62,WON,$450.25",
            "DK-9002,2026-11-16,NCAAM,Kansas @ Baylor,Total,Over 146.5,-110,$25.00,$0.00,OPEN,$425.25",
        ]
    )
    parsed_bets = parse_sportsbook_statement_csv(dk_csv, sportsbook="DraftKings", account_id="Main")
    assert parsed_bets["provider"] == "DraftKings"
    assert parsed_bets["closing_balance"] == 450.25 or parsed_bets["closing_balance"] == 425.25
    assert len(parsed_bets["bets"]) == 2
    assert parsed_bets["bets"][0]["external_id"] == "DK-9001"
    assert parsed_bets["bets"][0]["odds"] == -105
    assert parsed_bets["bets"][1]["status"] == "PENDING"

    fd_ledger_csv = "\n".join(
        [
            "Transaction ID,Date,Type,Description,Amount,Balance",
            "TX1,2026-11-14,Deposit,ACH Deposit,$500.00,$500.00",
            "TX2,2026-11-15,Wager Placed,O/99/1 Duke -3.5,-$50.00,$450.00",
            "TX3,2026-11-15,Wager Won,O/99/1 Duke -3.5,$95.45,$545.45",
            "TX4,2026-11-16,Withdrawal,PayPal Withdrawal,-$100.00,$445.45",
        ]
    )
    parsed_fd = parse_sportsbook_statement_csv(fd_ledger_csv, sportsbook="FanDuel", account_id="User2")
    assert parsed_fd["provider"] == "FanDuel"
    assert len(parsed_fd["transactions"]) == 2
    assert parsed_fd["transactions"][0]["type"] == "Deposit"
    assert parsed_fd["transactions"][0]["amount"] == 500.0
    assert parsed_fd["transactions"][1]["type"] == "Withdrawal"
    assert parsed_fd["transactions"][1]["amount"] == -100.0
    assert len(parsed_fd["bets"]) == 1
    assert parsed_fd["bets"][0]["status"] == "WON"
    assert parsed_fd["bets"][0]["profit"] == 45.45
    assert parsed_fd["closing_balance"] == 445.45


def test_ingest_normalized_bets_updates_existing_external_id():
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = {"id": 777, "status": "PENDING", "profit": 0.0}
    mock_conn.execute.return_value = mock_cur

    with patch("src.database.get_db_connection") as mock_ctx, \
         patch("src.database._exec", return_value=mock_cur) as mock_exec, \
         patch("src.database._sync_transaction_for_bet") as mock_txn_sync, \
         patch("src.database.insert_bet_v2") as mock_ins_v2:
        mock_ctx.return_value.__enter__ = lambda s: mock_conn
        mock_ctx.return_value.__exit__ = MagicMock(return_value=False)

        res = ingest_normalized_bets(
            [
                {
                    "provider": "FanDuel",
                    "external_id": "O/111/222",
                    "date": "2026-11-16",
                    "sport": "NCAAM",
                    "bet_type": "Spread",
                    "wager": 50.0,
                    "profit": 45.45,
                    "status": "WON",
                    "description": "Duke @ North Carolina",
                    "selection": "Duke -3.5",
                    "odds": -110,
                }
            ],
            user_id="00000000-0000-0000-0000-000000000000",
        )

    assert res["updated"] == 1
    assert res["inserted"] == 0
    assert res["bet_ids"] == [777]
    mock_txn_sync.assert_called_once()
    mock_ins_v2.assert_not_called()
    assert mock_exec.call_count >= 2
    assert any("UPDATE bets SET" in str(c) for c in mock_exec.call_args_list)


def test_actuals_model_reconciliation_metrics():
    bets = [
        {
            "id": 1,
            "date": "2026-11-15",
            "provider": "FanDuel",
            "sport": "NCAAM",
            "bet_type": "Spread",
            "selection": "Duke -3.5",
            "description": "Duke @ UNC",
            "odds": -102,  # Better price than model -110!
            "wager": 100.0,
            "profit": 98.04,
            "status": "WON",
        },
        {
            "id": 2,
            "date": "2026-11-15",
            "provider": "DraftKings",
            "sport": "NCAAM",
            "bet_type": "Total",
            "selection": "Under 148.5",  # Opposite of model Over
            "description": "Kansas @ Baylor",
            "odds": -110,
            "wager": 50.0,
            "profit": -50.0,
            "status": "LOST",
        },
    ]
    predictions = [
        {
            "event_id": "evt1",
            "start_time": "2026-11-15T20:00:00Z",
            "sport": "NCAAM",
            "away_team": "Duke",
            "home_team": "UNC",
            "market_type": "SPREAD",
            "pick": "AWAY",
            "selection": "Duke -3.5",
            "bet_price": -110,
            "ev_per_unit": 0.055,
            "outcome": "WON",
        },
        {
            "event_id": "evt2",
            "start_time": "2026-11-15T21:00:00Z",
            "sport": "NCAAM",
            "away_team": "Kansas",
            "home_team": "Baylor",
            "market_type": "TOTAL",
            "pick": "OVER",
            "selection": "Over 148.5",
            "bet_price": -110,
            "ev_per_unit": 0.04,
            "outcome": "WON",
        },
    ]

    rec = compute_actuals_model_reconciliation(bets, predictions)
    s = rec["summary"]
    assert s["matched_to_model"] == 2
    assert s["aligned_count"] == 1
    assert s["faded_count"] == 1
    assert s["follow_rate_pct"] == 50.0
    assert s["actual_roi_pct"] == 98.0
    assert s["model_roi_on_same_picks_pct"] == 90.9
    assert s["avg_price_edge_vs_model_pct"] > 0  # -102 beats -110 implied probability


def test_actuals_reconciliation_dk_fd_only_ticket_id_day_et_and_spread_guard():
    bets = [
        {
            "id": 10,
            "date": "2026-12-03",
            "provider": "Caesars",
            "sport": "NCAAM",
            "bet_type": "Spread",
            "selection": "Ohio State -4.5",
            "description": "Ohio State @ Rutgers",
            "odds": -110,
            "wager": 25.0,
            "profit": 22.73,
            "status": "WON",
        },
        {
            "id": 11,
            "date": "2026-12-03",
            "provider": "DK",
            "sport": "NCAAM",
            "bet_type": "Spread",
            "selection": "Ohio State Buckeyes -4.5",
            "description": "Quick log",
            "model_ticket_id": "ticket_123",
            "odds": -108,
            "wager": 25.0,
            "profit": 23.15,
            "status": "WON",
        },
        {
            "id": 12,
            "date": "2026-11-17",
            "provider": "DraftKings",
            "sport": "NCAAM",
            "bet_type": "Spread",
            "selection": "XAVIER -6.5",
            "description": "",
            "odds": -110,
            "wager": 20.0,
            "profit": -20.0,
            "status": "LOST",
        },
    ]
    predictions = [
        {
            "prediction_id": "ticket_123",
            "day_et": "2026-12-03",
            "sport": "NCAAM",
            "away_team": "Ohio State Buckeyes",
            "home_team": "Rutgers Scarlet Knights",
            "market_type": "SPREAD",
            "pick": "AWAY",
            "selection": "Ohio State Buckeyes -4.5",
            "bet_line": -4.5,
            "bet_price": -110,
            "ev_per_unit": 0.05,
            "outcome": "WON",
        },
        {
            "prediction_id": "ticket_cleveland_st",
            "day_et": "2026-11-17",
            "sport": "NCAAM",
            "away_team": "Cleveland State Vikings",
            "home_team": "Xavier Musketeers",
            "market_type": "SPREAD",
            "pick": "AWAY",
            "selection": "Cleveland State Vikings +32.5",
            "bet_line": 32.5,
            "bet_price": -110,
            "ev_per_unit": 0.04,
            "outcome": "LOST",
        },
    ]

    rec = compute_actuals_model_reconciliation(bets, predictions)
    # Caesars excluded; Xavier -6.5 must NOT falsely match Cleveland State +32.5;
    # DK ticket_123 matches via model_ticket_id and canonical day_et.
    assert rec["summary"]["total_actual_bets"] == 2
    assert rec["summary"]["matched_to_model"] == 1
    assert rec["summary"]["aligned_count"] == 1
    assert rec["matches"][0]["bet_id"] == 11
    assert rec["matches"][0]["date"] == "2026-12-03"


def test_api_sync_token_csv_browser_and_reconciliation_routes(monkeypatch):
    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")
    headers = {"X-BASEMENT-KEY": "test-secret"}
    client = TestClient(app)

    # 1. Verify /api/sync/fanduel/token no longer hits NameError `user.get("sub")`
    with patch("src.database.update_user_preference"), \
         patch("src.api_clients.fanduel_client.FanDuelAPIClient.fetch_all_recent_bets", return_value=[
             {
                 "provider": "FanDuel",
                 "external_id": "O/888/999",
                 "date": "2026-11-16",
                 "sport": "NCAAM",
                 "bet_type": "Spread",
                 "wager": 20.0,
                 "profit": 0.0,
                 "status": "PENDING",
                 "description": "Duke @ UNC",
                 "selection": "Duke -3.5",
                 "odds": -110,
             }
         ]), \
         patch("src.services.bet_sync_service._upsert_bet_by_external_id_or_v2", return_value=(101, "inserted")):
        r1 = client.post(
            "/api/sync/fanduel/token",
            headers=headers,
            json={"curl_or_token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig", "account_id": "Primary"},
        )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["status"] == "success"
    assert b1["account_id"] == "Main"
    assert b1["bets_saved"] == 1

    # 2. Verify /api/sync/browser-payload
    with patch("src.services.bet_sync_service._upsert_bet_by_external_id_or_v2", return_value=(102, "inserted")), \
         patch("src.database.insert_balance_snapshot", return_value=True) as mock_snap:
        r2 = client.post(
            "/api/sync/browser-payload",
            headers=headers,
            json={
                "provider": "FanDuel",
                "account_id": "Main",
                "balance": 612.40,
                "api_bets": [
                    {
                        "external_id": "O/777/888",
                        "date": "2026-11-16",
                        "sport": "NCAAM",
                        "bet_type": "Total",
                        "wager": 30.0,
                        "status": "PENDING",
                        "description": "Kansas @ Baylor",
                        "selection": "Over 145.5",
                        "odds": -110,
                    }
                ],
            },
        )
    assert r2.status_code == 200
    assert r2.json()["bets_saved"] == 1
    assert r2.json()["balance_snapshot_saved"] is True
    mock_snap.assert_called_once()

    # 3. Verify /api/bets/import-csv (both multipart file upload and JSON csv_text without python-multipart)
    csv_bytes = (
        "Bet ID,Date Placed,Sport,Event,Bet Type,Selection,Odds,Stake,Payout,Status,Balance\n"
        "DK-500,2026-11-16,NCAAM,Duke @ UNC,Spread,Duke -3.5,-110,$40,$76.36,WON,$510.00\n"
    ).encode("utf-8")
    with patch("src.services.bet_sync_service._upsert_bet_by_external_id_or_v2", return_value=(103, "inserted")), \
         patch("src.database.insert_balance_snapshot", return_value=True):
        r3 = client.post(
            "/api/bets/import-csv",
            headers=headers,
            data={"sportsbook": "DraftKings", "account_id": "Main"},
            files={"file": ("dk_bets.csv", io.BytesIO(csv_bytes), "text/csv")},
        )
        r3_json = client.post(
            "/api/bets/import-csv",
            headers=headers,
            json={"csv_text": csv_bytes.decode("utf-8"), "sportsbook": "DraftKings", "account_id": "Main"},
        )
    assert r3.status_code == 200
    assert r3_json.status_code == 200
    b3 = r3.json()
    assert b3["provider"] == "DraftKings"
    assert b3["bets_saved"] == 1
    assert b3["closing_balance"] == 510.0
    assert r3_json.json()["bets_saved"] == 1

    # 4. Verify /api/actuals/model-reconciliation
    with patch("src.database.fetch_all_bets", return_value=[]), \
         patch("src.database.fetch_recommended_history_canonical", return_value=[]):
        r4 = client.get("/api/actuals/model-reconciliation", headers=headers)
    assert r4.status_code == 200
    assert r4.json()["summary"]["total_actual_bets"] == 0


def test_mac_sync_agent_plist_builder():
    plist = build_launchd_plist(
        repo_dir=Path("/tmp/repo"),
        python_bin=Path("/tmp/repo/venv/bin/python"),
        log_path=Path("/tmp/sync.log"),
        dk_profile_path=Path("/tmp/dk_prof"),
        sleep_seconds=30,
    )
    assert plist["Label"] == "com.basementbets.syncworker"
    assert "--loop" in plist["ProgramArguments"]
    assert plist["EnvironmentVariables"]["DK_PROFILE_PATH"] == "/tmp/dk_prof"


def test_dk_text_parser_rejects_false_won_tab_and_zero_payout():
    from src.parsers.draftkings_text import DraftKingsTextParser

    # Case 1: UI filter tabs ("All / Open / Settled / Won / Lost") captured above card + Paid: $0.00
    raw_with_tabs = """All
Open
Settled
Won
Lost
FLORIDA A&M +26.5
-125
Spread
FLORIDA A&M @ UTEP
LOST
Wager: $5.00
Paid: $0.00
Nov 16, 2026, 7:15:00 PM
DK638991234567890
"""
    parser = DraftKingsTextParser()
    bets = parser.parse(raw_with_tabs)
    assert len(bets) == 1
    b = bets[0]
    assert b["status"] == "LOST"
    assert b["profit"] == -5.0
    assert b["event_text"] == "FLORIDA A&M @ UTEP"

    # Case 2: Card with "Paid: $0.00" where "Won" appeared earlier -> Paid: $0.00 must win -> LOST (-$5.00)
    raw_paid_zero = """Won Boost Promo
FLORIDA A&M +26.5
-125
Spread
FLORIDA A&M @ UTEP
Wager: $5.00
Paid: $0.00
Nov 16, 2026, 7:15:00 PM
DK638991234567891
"""
    bets2 = parser.parse(raw_paid_zero)
    assert len(bets2) == 1
    assert bets2[0]["status"] == "LOST"
    assert bets2[0]["profit"] == -5.0


def test_extract_event_text_strips_market_odds_prefix():
    from src.database import _extract_event_text_from_fields

    ev = _extract_event_text_from_fields(
        "",
        "Spread -125: Florida A&M @ Utep",
        "FLORIDA A&M +26.5",
    )
    assert ev == "Florida A&M @ Utep"


def test_add_balance_snapshot_invalidates_analytics_cache(monkeypatch):
    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")
    headers = {"X-BASEMENT-KEY": "test-secret"}
    client = TestClient(app)

    with patch("src.database.insert_balance_snapshot", return_value=True) as mock_snap, \
         patch("src.api.invalidate_analytics_cache") as mock_inv:
        resp = client.post(
            "/api/balances/snapshots",
            headers=headers,
            json={"provider": "DraftKings", "account_id": "Primary", "balance": 12.34},
        )
    assert resp.status_code == 200
    assert resp.json()["status"] == "success"
    mock_snap.assert_called_once()
    mock_inv.assert_called_once()


def test_analytics_timezone_aware_snapshot_cutoff():
    from datetime import datetime, timezone
    from src.analytics import AnalyticsEngine

    # Snapshot captured at 20:00 UTC (15:00 -05:00 EST); bet created at 19:00 UTC (BEFORE snapshot!)
    # Without astimezone(utc), 15:00 EST naive would look <= 19:00 UTC and falsely double-count the bet.
    snaps = {
        "DraftKings": {
            "balance": 20.00,
            "captured_at": datetime.fromisoformat("2026-11-16T15:00:00-05:00"),
            "source": "manual",
            "accounts": {
                "Main": {
                    "balance": 20.00,
                    "captured_at": datetime.fromisoformat("2026-11-16T15:00:00-05:00"),
                    "source": "manual",
                }
            },
        }
    }
    bets = [
        {
            "id": 1,
            "user_id": "u1",
            "provider": "DraftKings",
            "account_id": "Main",
            "date": "2026-11-16",
            "status": "LOST",
            "wager": 5.0,
            "profit": -5.0,
            "created_at": datetime(2026, 11, 16, 19, 0, 0),  # 19:00 UTC == 14:00 EST -> BEFORE 15:00 EST snapshot!
        }
    ]
    with patch("src.analytics.fetch_all_bets", return_value=bets), \
         patch("src.database.fetch_latest_balance_snapshots", return_value=snaps), \
         patch("src.analytics.get_db_connection") as mock_conn, \
         patch("src.database.get_db_connection", new=mock_conn):
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [{"provider": "DraftKings", "account_id": "Main", "date": "2026-11-14", "type": "Deposit", "description": "Deposit", "amount": 50.0, "balance": None}]
        mock_conn.return_value.__enter__.return_value.execute.return_value = mock_cur
        with patch("src.database._exec", return_value=mock_cur):
            eng = AnalyticsEngine(user_id="u1")
            fin = eng.get_financial_summary(user_id="u1")

    dk_main = [r for r in fin["breakdown"] if r["provider"] == "DraftKings" and r["account_id"] == "Main"][0]
    dk_user2 = [r for r in fin["breakdown"] if r["provider"] == "DraftKings" and r["account_id"] == "User2"][0]
    fd_main = [r for r in fin["breakdown"] if r["provider"] == "FanDuel" and r["account_id"] == "Main"][0]
    fd_user2 = [r for r in fin["breakdown"] if r["provider"] == "FanDuel" and r["account_id"] == "User2"][0]
    assert dk_main["ledger_delta"] == 0.0
    assert dk_main["ledger_in_play"] == 20.00
    assert dk_main["last_sync_at"] == "2026-11-16T20:00:00Z"
    assert dk_user2["last_sync_at"] is None
    assert dk_user2["ledger_delta"] == 0.0
    assert dk_user2["ledger_in_play"] == 0.0
    assert fd_main["last_sync_at"] is None
    assert fd_user2["last_sync_at"] is None


def test_financial_summary_last_sync_per_account_from_bets_snaps_and_ingest():
    from datetime import datetime, timezone
    from src.analytics import AnalyticsEngine
    from src.services.bet_sync_service import record_sync_run

    snaps = {
        "DraftKings": {
            "balance": 46.00,
            "captured_at": datetime(2026, 11, 16, 20, 0, 0, tzinfo=timezone.utc),
            "source": "manual",
            "accounts": {
                "Main": {
                    "balance": 46.00,
                    "captured_at": datetime(2026, 11, 16, 20, 0, 0, tzinfo=timezone.utc),
                    "source": "manual",
                }
            },
        }
    }
    bets = [
        {
            "id": 10,
            "user_id": "u1",
            "provider": "DraftKings",
            "account_id": "User2",
            "date": "2026-11-17",
            "status": "PENDING",
            "wager": 10.0,
            "profit": 0.0,
            "created_at": datetime(2026, 11, 17, 15, 30, 0),
        }
    ]

    def _fake_exec(_conn, sql, _params=None):
        cur = MagicMock()
        sql_low = str(sql or "").lower()
        if "from book_ingest_runs" in sql_low:
            cur.fetchall.return_value = [
                {
                    "book": "FanDuel",
                    "account_id": "Main",
                    "last_ingest_at": datetime(2026, 11, 17, 18, 45, 0, tzinfo=timezone.utc),
                },
                {
                    "book": "FanDuel",
                    "account_id": "User2",
                    "last_ingest_at": datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc),
                },
            ]
        elif "from transactions" in sql_low and "deposit" in sql_low:
            cur.fetchall.return_value = []
        else:
            cur.fetchall.return_value = []
        return cur

    with patch("src.analytics.fetch_all_bets", return_value=bets), \
         patch("src.database.fetch_latest_balance_snapshots", return_value=snaps), \
         patch("src.analytics.get_db_connection") as mock_conn, \
         patch("src.database.get_db_connection", new=mock_conn), \
         patch("src.database._exec", side_effect=_fake_exec):
        eng = AnalyticsEngine(user_id="u1")
        fin = eng.get_financial_summary(user_id="u1")

    by_key = {(r["provider"], r["account_id"]): r for r in fin["breakdown"]}
    assert by_key[("DraftKings", "Main")]["last_sync_at"] == "2026-11-16T20:00:00Z"
    assert by_key[("DraftKings", "User2")]["last_sync_at"] == "2026-11-17T15:30:00Z"
    # User2 without snapshot remains anchored at 0 rather than subtracting unanchored bets
    assert by_key[("DraftKings", "User2")]["ledger_delta"] == 0.0
    assert by_key[("DraftKings", "User2")]["ledger_in_play"] == 0.0
    assert by_key[("FanDuel", "Main")]["last_sync_at"] == "2026-11-17T18:45:00Z"
    assert by_key[("FanDuel", "User2")]["last_sync_at"] == "2026-11-15T12:00:00Z"
    assert by_key[("FanDuel", None)]["last_sync_at"] == "2026-11-17T18:45:00Z"

    with patch("src.database.get_db_connection") as mock_conn2, patch("src.database._exec") as mock_exec2:
        ok = record_sync_run("fd", "Secondary", count_parsed=5, inserted=2, updated=1, message="test")
        assert ok is True
        assert mock_exec2.called
        assert mock_conn2.return_value.__enter__.return_value.commit.called




def test_failed_fanduel_request_is_not_an_empty_history():
    import pytest
    client = FanDuelAPIClient("test")
    with patch("src.api_clients.fanduel_client.requests.get") as request:
        request.return_value.status_code = 403
        with pytest.raises(PermissionError, match="login required"):
            client.fetch_bets()


def test_settlement_replaces_open_ticket_across_pages():
    client = FanDuelAPIClient("test")
    def page(from_record, to_record, is_settled):
        if not is_settled:
            return [{"external_id":"A", "status":"PENDING"}]
        return ([{"external_id":"A", "status":"WON"}, {"external_id":"B", "status":"LOST"}]
                if from_record == 1 else [{"external_id":"C", "status":"WON"}])
    with patch.object(client, "fetch_bets", side_effect=page):
        bets = client.fetch_all_recent_bets(settled_limit=2)
    assert [(b["external_id"], b["status"]) for b in bets] == [("A","WON"),("B","LOST"),("C","WON")]


def test_draftkings_per_account_profiles_and_launchd_plist(monkeypatch, tmp_path):
    import importlib.util
    import sys

    if importlib.util.find_spec("undetected_chromedriver") is None:
        monkeypatch.setitem(sys.modules, "undetected_chromedriver", MagicMock())
    if importlib.util.find_spec("selenium") is None:
        for mod in (
            "selenium",
            "selenium.webdriver",
            "selenium.webdriver.common",
            "selenium.webdriver.common.by",
            "selenium.webdriver.support",
            "selenium.webdriver.support.ui",
            "selenium.webdriver.support.expected_conditions",
        ):
            monkeypatch.setitem(sys.modules, mod, MagicMock())
    from src.services.dk_ingest_service import resolve_dk_profile_path
    from src.scrapers.user_draftkings import DraftKingsScraper

    monkeypatch.delenv("DK_PROFILE_PATH", raising=False)
    monkeypatch.delenv("DK_PROFILE_PATH_MAIN", raising=False)
    monkeypatch.delenv("DK_PROFILE_PATH_USER2", raising=False)
    p_main_default = resolve_dk_profile_path("Main")
    p_user2_default = resolve_dk_profile_path("User2")
    assert p_main_default != p_user2_default
    assert p_main_default.endswith("dk_chrome_profile_main")
    assert p_user2_default.endswith("dk_chrome_profile_user2")

    legacy = str(tmp_path / "dk_prof")
    monkeypatch.setenv("DK_PROFILE_PATH", legacy)
    assert resolve_dk_profile_path("Main") == legacy
    assert resolve_dk_profile_path("User2") == f"{legacy}_user2"

    main_ovr = str(tmp_path / "custom_main")
    user2_ovr = str(tmp_path / "custom_user2")
    monkeypatch.setenv("DK_PROFILE_PATH_MAIN", main_ovr)
    monkeypatch.setenv("DK_PROFILE_PATH_USER2", user2_ovr)
    assert resolve_dk_profile_path("Main") == main_ovr
    assert resolve_dk_profile_path("User2") == user2_ovr

    plist = build_launchd_plist(
        repo_dir=Path("/tmp/repo"),
        python_bin=Path("/tmp/repo/venv/bin/python"),
        log_path=Path("/tmp/sync.log"),
        dk_profile_path=Path("/tmp/dk_main"),
    )
    assert plist["EnvironmentVariables"]["DK_PROFILE_PATH"] == "/tmp/dk_main"
    assert plist["EnvironmentVariables"]["DK_PROFILE_PATH_MAIN"] == "/tmp/dk_main"
    assert plist["EnvironmentVariables"]["DK_PROFILE_PATH_USER2"] == "/tmp/dk_main_user2"

    # Explicit scraper profile_path must win over fallback DK_PROFILE_PATH env var
    launched = []

    class _FakeDriver:
        def launch(self, profile_path=None):
            launched.append(profile_path)
            raise RuntimeError("stop_after_launch")

    monkeypatch.setattr("src.scrapers.user_draftkings.UserDriver", lambda: _FakeDriver())
    scraper = DraftKingsScraper(profile_path=user2_ovr)
    try:
        scraper.scrape_settled_bets_automated()
    except RuntimeError as e:
        assert "stop_after_launch" in str(e)
    assert launched == [user2_ovr]


def test_account_scoped_claim_clear_stale_and_launchd_account(monkeypatch):
    from src.sync_jobs import claim_next_job

    captured = {}

    def _fake_exec(conn, sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        cur = MagicMock()
        cur.fetchone.return_value = None
        return cur

    mock_conn = MagicMock()
    with patch("src.sync_jobs.ensure_sync_jobs_table"), \
         patch("src.sync_jobs.get_db_connection") as mock_ctx, \
         patch("src.sync_jobs._exec", side_effect=_fake_exec):
        mock_ctx.return_value.__enter__ = lambda s: mock_conn
        mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
        res = claim_next_job("mac-b:123", provider="draftkings", account_id="User2")

    assert res is None
    assert "payload_json->>'account_id'" in captured["sql"]
    assert "User2" in captured["params"]

    plist_u2 = build_launchd_plist(
        repo_dir=Path("/tmp/repo"),
        python_bin=Path("/tmp/repo/venv/bin/python"),
        log_path=Path("/tmp/sync.log"),
        dk_profile_path=Path("/tmp/dk_main"),
        account_id="User2",
    )
    assert plist_u2["EnvironmentVariables"]["SYNC_ACCOUNT_ID"] == "User2"
    assert plist_u2["ProgramArguments"][-2:] == ["--account", "User2"]

    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")
    client = TestClient(app)
    with patch("src.sync_jobs.clear_stale_queued_jobs", return_value=4) as mock_clear:
        resp = client.post(
            "/api/sync/clear-stale?older_than_minutes=60",
            headers={"X-BASEMENT-KEY": "test-secret"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "cancelled": 4}
    mock_clear.assert_called_once()
