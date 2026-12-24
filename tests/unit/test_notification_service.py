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
    send_test_alert,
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
    for var in (
        "DISCORD_WEBHOOK_URL",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "PICK_ALERT_WEBHOOK_URL",
        "NTFY_TOPIC_URL",
        "NTFY_ACCESS_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)

    assert notify_locked_picks([]) == {"sent": [], "errors": {}, "skipped": True}
    assert notify_locked_picks([{"selection": "Duke -3.5"}]) == {"sent": [], "errors": {}, "skipped": True}


def test_notify_locked_picks_dispatches_and_isolates_failures(monkeypatch):
    monkeypatch.delenv("NTFY_TOPIC_URL", raising=False)
    monkeypatch.delenv("NTFY_ACCESS_TOKEN", raising=False)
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
    monkeypatch.delenv("NTFY_TOPIC_URL", raising=False)
    monkeypatch.delenv("NTFY_ACCESS_TOKEN", raising=False)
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


def test_ntfy_alerts_require_https_send_bearer_token_and_sanitize_errors(monkeypatch):
    for var in (
        "DISCORD_WEBHOOK_URL",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "PICK_ALERT_WEBHOOK_URL",
        "NTFY_TOPIC_URL",
        "NTFY_ACCESS_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)

    # Plaintext http:// ntfy URLs are rejected
    monkeypatch.setenv("NTFY_TOPIC_URL", "http://ntfy.sh/insecure-topic")
    assert get_notification_channel_status() == {"configured": False, "channels": []}

    # HTTPS URL + bearer token enabled
    secret_url = "https://ntfy.sh/bb-secret-topic-xyz123"
    secret_tok = "tk_super_secret_token"
    monkeypatch.setenv("NTFY_TOPIC_URL", secret_url)
    monkeypatch.setenv("NTFY_ACCESS_TOKEN", secret_tok)
    status = get_notification_channel_status()
    assert status == {"configured": True, "channels": ["ntfy"]}
    assert "xyz123" not in str(status)

    captured = []

    class _OkResp:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return b"ok"

    def _fake_urlopen(req, timeout=5.0):
        captured.append((req.full_url, dict(req.header_items()), req.data.decode("utf-8"), timeout))
        return _OkResp()

    monkeypatch.setattr("src.services.notification_service.urllib.request.urlopen", _fake_urlopen)
    res = send_test_alert(timeout=4.0)
    assert res == {"sent": ["ntfy"], "errors": {}, "skipped": False}
    assert len(captured) == 1
    url, hdrs, body, to = captured[0]
    assert url == secret_url
    assert hdrs.get("Authorization") == f"Bearer {secret_tok}"
    assert hdrs.get("Title") == "Basement Bets - Test Alert"
    assert hdrs.get("Click") == "https://basement-bets.vercel.app"
    assert "phone notifications are connected" in body
    assert to == 4.0

    # Errors never leak the secret topic URL or token
    def _failing_urlopen(req, timeout=5.0):
        raise RuntimeError(f"failed reaching {secret_url} with {secret_tok}")

    monkeypatch.setattr("src.services.notification_service.urllib.request.urlopen", _failing_urlopen)
    err_res = send_test_alert()
    assert err_res["sent"] == []
    assert err_res["errors"]["ntfy"] == "RuntimeError"
    assert "xyz123" not in err_res["errors"]["ntfy"]
    assert secret_tok not in err_res["errors"]["ntfy"]


def test_api_alerts_test_endpoint_requires_auth_and_never_leaks_secrets(monkeypatch):
    from fastapi.testclient import TestClient
    from src import api as api_mod
    from src.config import settings

    for var in ("DISCORD_WEBHOOK_URL", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "PICK_ALERT_WEBHOOK_URL", "NTFY_TOPIC_URL", "NTFY_ACCESS_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(settings, "BASEMENT_PASSWORD", "test-secret")
    client = TestClient(api_mod.app)

    # Unauthenticated requests are blocked
    unauth = client.post("/api/alerts/test")
    assert unauth.status_code == 403

    # Configured without webhook returns 400
    no_cfg = client.post("/api/alerts/test", headers={"X-BASEMENT-KEY": "test-secret"})
    assert no_cfg.status_code == 400

    # Configured ntfy returns 200 without leaking secret URL
    secret_url = "https://ntfy.sh/bb-private-test-topic-999"
    monkeypatch.setenv("NTFY_TOPIC_URL", secret_url)
    monkeypatch.setattr(
        "src.services.notification_service.send_test_alert",
        lambda timeout=5.0: {"sent": ["ntfy"], "errors": {}, "skipped": False},
    )
    ok_resp = client.post("/api/alerts/test", headers={"X-BASEMENT-KEY": "test-secret"})
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["ok"] is True
    assert body["sent"] == ["ntfy"]
    assert body["channels"] == ["ntfy"]
    assert "999" not in str(body)


def test_ntfy_topic_and_server_env_configuration(monkeypatch):
    from src.services.notification_service import _configured_webhook_targets, get_notification_channel_status

    for var in (
        "DISCORD_WEBHOOK_URL",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "PICK_ALERT_WEBHOOK_URL",
        "NTFY_TOPIC_URL",
        "NTFY_TOPIC",
        "NTFY_SERVER_URL",
        "NTFY_ACCESS_TOKEN",
        "NTFY_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)

    # NTFY_TOPIC + default server + NTFY_TOKEN fallback
    monkeypatch.setenv("NTFY_TOPIC", "/bb-topic-123")
    monkeypatch.setenv("NTFY_TOKEN", "tok-abc")
    cfg = _configured_webhook_targets()
    assert cfg["ntfy_url"] == "https://ntfy.sh/bb-topic-123"
    assert cfg["ntfy_token"] == "tok-abc"
    assert get_notification_channel_status() == {"configured": True, "channels": ["ntfy"]}

    # Custom https server strips trailing slash
    monkeypatch.setenv("NTFY_SERVER_URL", "https://alerts.example.com/")
    assert _configured_webhook_targets()["ntfy_url"] == "https://alerts.example.com/bb-topic-123"

    # Non-https NTFY_SERVER_URL rejected
    monkeypatch.setenv("NTFY_SERVER_URL", "http://insecure.example.com")
    assert _configured_webhook_targets()["ntfy_url"] == ""
    assert get_notification_channel_status() == {"configured": False, "channels": []}


def test_telegram_html_formatters_escape_and_include_stats():
    from src.services.notification_service import (
        format_error_alert_telegram_html,
        format_locked_parlay_telegram_html,
        format_locked_picks_telegram_html,
        format_test_alert_telegram_html,
    )

    picks_html = format_locked_picks_telegram_html(
        [
            {
                "rank": 1,
                "selection": "Texas A&M -4.5",
                "market_type": "SPREAD",
                "bet_line": -4.5,
                "bet_price": -108,
                "book": "FanDuel",
                "away_team": "Texas A&M",
                "home_team": "William & Mary",
                "start_time": dt.datetime(2026, 12, 24, 23, 0, tzinfo=dt.timezone.utc),
                "win_prob": 0.572,
                "edge": 0.048,
            }
        ],
        dashboard_url="https://basement-bets.vercel.app",
    )
    assert "<b>Basement Bets · 1 NCAAM Pick Locked</b>" in picks_html
    assert "Texas A&amp;M -4.5" in picks_html
    assert "William &amp; Mary" in picks_html
    assert "<code>(-108)</code>" in picks_html
    assert "Win <b>57.2%</b>" in picks_html
    assert "Edge <b>+4.8%</b>" in picks_html
    assert '<a href="https://basement-bets.vercel.app">Open Dashboard →</a>' in picks_html

    parlay_html = format_locked_parlay_telegram_html(
        {
            "kind": "Official 2-Leg",
            "american_odds": 265,
            "book": "DraftKings",
            "p_win": 0.31,
            "ev": 0.062,
            "legs": [
                {"selection": "Duke -5.5", "market_type": "SPREAD", "price": -110, "away_team": "Duke", "home_team": "UNC"},
                {"selection": "UNDER 148.5", "market_type": "TOTAL", "price": -105, "away_team": "A&M", "home_team": "LSU"},
            ],
        }
    )
    assert "<b>Basement Bets · Official 2-Leg Parlay Locked</b>" in parlay_html
    assert "<b>+265</b>" in parlay_html
    assert "A&amp;M @ LSU" in parlay_html
    assert "Win <b>31.0%</b>" in parlay_html
    assert "Edge <b>+6.2%</b>" in parlay_html

    err_html = format_error_alert_telegram_html(
        "api_500",
        "ImportError",
        "bad <module> & 'quote'",
        severity="error",
        context={"method": "GET", "path": "/api/jobs/policy_refresh"},
    )
    assert "Bug Catcher · ERROR" in err_html
    assert "GET /api/jobs/policy_refresh" in err_html
    assert "&lt;module&gt; &amp;" in err_html

    test_html = format_test_alert_telegram_html()
    assert "Alerts Connected" in test_html
    assert "Locked NCAAM Picks" in test_html


def test_telegram_dispatch_uses_html_and_falls_back_on_http_400(monkeypatch):
    from src.services.notification_service import _dispatch_message

    for var in ("DISCORD_WEBHOOK_URL", "PICK_ALERT_WEBHOOK_URL", "NTFY_TOPIC_URL", "NTFY_TOPIC"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999888")

    payloads = []
    calls = {"n": 0}

    def _fake_urlopen(req, timeout=5.0):
        calls["n"] += 1
        payloads.append(json.loads(req.data.decode("utf-8")))
        if calls["n"] == 1:
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b"parse error"))
        return _DummyResp()

    monkeypatch.setattr("src.services.notification_service.urllib.request.urlopen", _fake_urlopen)
    res = _dispatch_message("plain fallback", {"event": "x"}, telegram_html="<b>broken")
    assert res["sent"] == ["telegram"]
    assert res["errors"] == {}
    assert len(payloads) == 2
    assert payloads[0]["parse_mode"] == "HTML"
    assert "parse_mode" not in payloads[1]
    assert payloads[1]["text"] == "plain fallback"
