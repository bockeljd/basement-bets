import datetime as dt
import io
import json
import urllib.error

from src.services.notification_service import (
    format_locked_parlay_text,
    format_locked_picks_text,
    get_notification_channel_status,
    notify_locked_parlay,
    notify_locked_picks,
)


class _DummyResp:
    def __init__(self, body: bytes = b'{"ok":true}'):
        self._buf = io.BytesIO(body)

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_format_locked_picks_text_includes_details():
    picks = [
        {
            "rank": 1,
            "selection": "Marist -2.5",
            "market_type": "SPREAD",
            "bet_line": -2.5,
            "bet_price": -110,
            "book": "FanDuel",
            "away_team": "Marist",
            "home_team": "Manhattan",
            "start_time": dt.datetime(2026, 12, 4, 23, 0, tzinfo=dt.timezone.utc),
        },
        {
            "rank": 2,
            "selection": "UNDER 142.5",
            "market_type": "TOTAL",
            "bet_line": 142.5,
            "bet_price": -105,
            "book": "DraftKings",
            "away_team": "Duke",
            "home_team": "UNC",
        },
    ]
    text = format_locked_picks_text(picks, dashboard_url="https://basement-bets.vercel.app")
    assert "2 NCAAM Picks Locked" in text
    assert "#1 Marist -2.5 (-110)" in text
    assert "FanDuel · Marist @ Manhattan" in text
    assert "6:00 PM ET" in text
    assert "#2 UNDER 142.5 (-105)" in text
    assert "DraftKings · Duke @ UNC" in text
    assert "https://basement-bets.vercel.app" in text


def test_notify_locked_picks_skips_when_unconfigured_or_empty(monkeypatch):
    for var in ("DISCORD_WEBHOOK_URL", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "PICK_ALERT_WEBHOOK_URL"):
        monkeypatch.delenv(var, raising=False)

    assert notify_locked_picks([]) == {"sent": [], "errors": {}, "skipped": True}
    assert notify_locked_picks([{"selection": "Duke -3.5"}]) == {"sent": [], "errors": {}, "skipped": True}


def test_notify_locked_picks_dispatches_and_isolates_failures(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    monkeypatch.setenv("PICK_ALERT_WEBHOOK_URL", "https://hooks.example/locked")

    posted = []

    def fake_urlopen(req, timeout=5.0):
        posted.append((req.full_url, json.loads(req.data.decode("utf-8")), timeout))
        if "discord.example" in req.full_url:
            raise urllib.error.URLError("simulated discord outage")
        return _DummyResp()

    monkeypatch.setattr("src.services.notification_service.urllib.request.urlopen", fake_urlopen)

    picks = [
        {
            "rank": 1,
            "event_id": "ev1",
            "selection": "Fairleigh Dickinson +1.5",
            "market_type": "SPREAD",
            "bet_line": 1.5,
            "bet_price": -110,
            "book": "DraftKings",
            "away_team": "Fairleigh Dickinson",
            "home_team": "Iona",
            "start_time": dt.datetime(2026, 12, 5, 0, 0, tzinfo=dt.timezone.utc),
        }
    ]
    res = notify_locked_picks(picks, timeout=3.5)

    assert res["skipped"] is False
    assert "discord" in res["errors"]
    assert res["sent"] == ["telegram", "webhook"]
    assert len(posted) == 3

    tg_url, tg_payload, tg_timeout = posted[1]
    assert tg_url == "https://api.telegram.org/botbot123/sendMessage"
    assert tg_payload["chat_id"] == "999"
    assert "1 NCAAM Pick Locked" in tg_payload["text"]
    assert tg_timeout == 3.5

    hook_url, hook_payload, _ = posted[2]
    assert hook_url == "https://hooks.example/locked"
    assert hook_payload["event"] == "ncaam_picks_locked"
    assert hook_payload["count"] == 1
    assert hook_payload["picks"][0]["start_time"] == "2026-12-05T00:00:00+00:00"


def test_notification_channel_status_and_locked_parlay_alerts(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("PICK_ALERT_WEBHOOK_URL", raising=False)

    assert get_notification_channel_status() == {"configured": False, "channels": []}

    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/hook")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot999")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
    assert get_notification_channel_status() == {"configured": True, "channels": ["Discord", "Telegram"]}

    parlay = {
        "kind": "ML2",
        "american_odds": 165,
        "legs": [
            {
                "selection": "Duke",
                "market_type": "MONEYLINE",
                "price": -145,
                "book": "FanDuel",
                "away_team": "UNC",
                "home_team": "Duke",
                "start_time": "2026-12-16T23:00:00Z",
            },
            {
                "selection": "Kansas -3.5",
                "market_type": "SPREAD",
                "market_line": -3.5,
                "price": -110,
                "book": "FanDuel",
                "away_team": "Baylor",
                "home_team": "Kansas",
                "start_time": "2026-12-17T01:00:00Z",
            },
        ],
    }
    text = format_locked_parlay_text(parlay)
    assert "NCAAM ML2 Parlay Locked (+165)" in text
    assert "Duke (-145)" in text
    assert "Kansas -3.5 (-110)" in text

    posted = []
    monkeypatch.setattr(
        "src.services.notification_service._post_json",
        lambda url, payload, timeout=5.0: posted.append((url, payload)),
    )
    res = notify_locked_parlay(parlay)
    assert res["skipped"] is False
    assert res["sent"] == ["discord", "telegram"]
    assert len(posted) == 2
    assert "NCAAM ML2 Parlay Locked (+165)" in posted[0][1]["content"]
