"""Non-blocking webhook alerts (Discord / Telegram / generic webhook) when NCAAM picks lock."""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

DEFAULT_DASHBOARD_URL = "https://basement-bets.vercel.app"


def _fmt_american_odds(price: Any) -> str:
    try:
        val = int(round(float(price)))
    except (TypeError, ValueError):
        return ""
    if val == 0:
        return ""
    return f"+{val}" if val > 0 else str(val)


def _fmt_tip_et(start_time: Any) -> str:
    if not start_time:
        return ""
    parsed: Optional[dt.datetime] = None
    if isinstance(start_time, dt.datetime):
        parsed = start_time
    elif isinstance(start_time, str):
        raw = start_time.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = dt.datetime.fromisoformat(raw)
        except ValueError:
            return ""
    if parsed is None:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    if ZoneInfo is not None:
        local = parsed.astimezone(ZoneInfo("America/New_York"))
    else:  # pragma: no cover
        local = parsed.astimezone(dt.timezone(dt.timedelta(hours=-5)))
    return local.strftime("%-I:%M %p ET")


def _fmt_pick_line(pick: Dict[str, Any]) -> str:
    rank = pick.get("rank")
    prefix = f"#{rank} " if rank else ""
    selection = str(pick.get("selection") or "").strip() or "Pick"
    market = str(pick.get("market_type") or "").upper()
    line = pick.get("bet_line")
    odds_str = _fmt_american_odds(pick.get("bet_price"))

    # Append line if not already visible in selection
    bet_str = selection
    if line is not None and line != "":
        try:
            line_num = float(line)
            line_disp = f"+{line_num:g}" if ("SPREAD" in market and line_num > 0) else f"{line_num:g}"
            if line_disp not in selection and f"{line_num:g}" not in selection:
                bet_str = f"{selection} {line_disp}"
        except (TypeError, ValueError):
            pass
    if odds_str:
        bet_str = f"{bet_str} ({odds_str})"

    book = str(pick.get("book") or "").strip()
    away = str(pick.get("away_team") or "").strip()
    home = str(pick.get("home_team") or "").strip()
    matchup = f"{away} @ {home}" if away and home else (away or home)
    tip = _fmt_tip_et(pick.get("start_time"))

    meta_parts = [p for p in (book, matchup, tip) if p]
    meta = " · ".join(meta_parts)
    return f"• {prefix}{bet_str}" + (f" — {meta}" if meta else "")


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=False)


def _fmt_pct_val(val: Any) -> str:
    if val is None or val == "":
        return ""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return ""
    if 0.0 <= num <= 1.0:
        num *= 100.0
    return f"{num:.1f}%"


def _fmt_ev_pct(val: Any) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, str) and "%" in val:
        s = val.strip()
        return s if s.startswith(("+", "-")) else f"+{s}"
    try:
        num = float(val)
    except (TypeError, ValueError):
        return ""
    if abs(num) <= 1.0:
        num *= 100.0
    return f"{num:+.1f}%"


def _build_bet_label(pick: Dict[str, Any]) -> tuple[str, str]:
    selection = str(pick.get("selection") or "").strip() or "Pick"
    market = str(pick.get("market_type") or "").upper()
    line = pick.get("bet_line")
    odds_str = _fmt_american_odds(pick.get("bet_price"))
    bet_str = selection
    if line is not None and line != "":
        try:
            line_num = float(line)
            line_disp = f"+{line_num:g}" if ("SPREAD" in market and line_num > 0) else f"{line_num:g}"
            if line_disp not in selection and f"{line_num:g}" not in selection:
                bet_str = f"{selection} {line_disp}"
        except (TypeError, ValueError):
            pass
    return bet_str, odds_str


def format_locked_picks_telegram_html(
    picks: List[Dict[str, Any]],
    dashboard_url: Optional[str] = None,
) -> str:
    """Format newly locked NCAAM picks as clean, scannable Telegram HTML."""
    if not picks:
        return ""
    noun = "Pick" if len(picks) == 1 else "Picks"
    blocks = [f"🏀 <b>Basement Bets · {len(picks)} NCAAM {noun} Locked</b>"]
    for p in picks:
        rank = p.get("rank")
        prefix = f"#{rank} " if rank else ""
        bet_str, odds_str = _build_bet_label(p)
        odds_html = f" <code>({_esc(odds_str)})</code>" if odds_str else ""
        lines = [f"<b>{_esc(prefix + bet_str)}</b>{odds_html}"]

        book = str(p.get("book") or "").strip()
        away = str(p.get("away_team") or "").strip()
        home = str(p.get("home_team") or "").strip()
        matchup = f"{away} @ {home}" if away and home else (away or home)
        tip = _fmt_tip_et(p.get("start_time"))
        meta = " · ".join(
            part for part in (
                _esc(matchup) if matchup else "",
                f"<b>{_esc(book)}</b>" if book else "",
                _esc(tip) if tip else "",
            )
            if part
        )
        if meta:
            lines.append(meta)

        win_pct = _fmt_pct_val(p.get("win_prob"))
        ev_pct = _fmt_ev_pct(p.get("edge") if p.get("edge") is not None else p.get("ev_per_unit") if p.get("ev_per_unit") is not None else p.get("ev"))
        stat_parts = []
        if win_pct:
            stat_parts.append(f"Win <b>{_esc(win_pct)}</b>")
        if ev_pct:
            stat_parts.append(f"Edge <b>{_esc(ev_pct)}</b>")
        if stat_parts:
            lines.append("📊 " + " · ".join(stat_parts))

        blocks.append("\n".join(lines))

    url = (dashboard_url or os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL).strip()
    if url:
        blocks.append(f'<a href="{_esc(url)}">Open Dashboard →</a>')
    return "\n\n".join(blocks)


def format_locked_parlay_telegram_html(
    parlay: Dict[str, Any],
    dashboard_url: Optional[str] = None,
) -> str:
    """Format a newly locked daily NCAAM parlay as scannable Telegram HTML."""
    if not isinstance(parlay, dict) or not (parlay.get("legs") or []):
        return ""
    legs = list(parlay.get("legs") or [])
    odds_str = _fmt_american_odds(parlay.get("american_odds"))
    kind = str(parlay.get("kind") or "Parlay").strip()
    book = str(parlay.get("book") or "").strip()

    header = f"🎯 <b>Basement Bets · {_esc(kind)} Parlay Locked</b>"
    summary_parts = []
    if odds_str:
        summary_parts.append(f"<b>{_esc(odds_str)}</b>")
    if book:
        summary_parts.append(_esc(book))
    win_pct = _fmt_pct_val(parlay.get("p_win"))
    ev_pct = _fmt_ev_pct(parlay.get("ev"))
    if win_pct:
        summary_parts.append(f"Win <b>{_esc(win_pct)}</b>")
    if ev_pct:
        summary_parts.append(f"Edge <b>{_esc(ev_pct)}</b>")

    blocks = [header + ("\n" + " · ".join(summary_parts) if summary_parts else "")]
    leg_lines = []
    for idx, lg in enumerate(legs, start=1):
        bet_str, leg_odds = _build_bet_label(
            {
                "selection": lg.get("selection") or lg.get("pick"),
                "market_type": lg.get("market_type"),
                "bet_line": lg.get("market_line") if lg.get("market_line") is not None else lg.get("bet_line"),
                "bet_price": lg.get("price") if lg.get("price") is not None else lg.get("bet_price"),
            }
        )
        odds_html = f" <code>({_esc(leg_odds)})</code>" if leg_odds else ""
        leg_lines.append(f"<b>{idx}. {_esc(bet_str)}</b>{odds_html}")
        away = str(lg.get("away_team") or "").strip()
        home = str(lg.get("home_team") or "").strip()
        matchup = f"{away} @ {home}" if away and home else (away or home)
        tip = _fmt_tip_et(lg.get("start_time"))
        meta = " · ".join(_esc(x) for x in (matchup, tip) if x)
        if meta:
            leg_lines.append(f"   {meta}")
    blocks.append("\n".join(leg_lines))

    url = (dashboard_url or os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL).strip()
    if url:
        blocks.append(f'<a href="{_esc(url)}">Open Parlays →</a>')
    return "\n\n".join(blocks)


def format_error_alert_telegram_html(
    source: str,
    err_type: str,
    message: str,
    *,
    severity: str = "error",
    context: Optional[Dict[str, Any]] = None,
    dashboard_url: Optional[str] = None,
) -> str:
    """Format a Bug Catcher or Watchdog alert as scannable Telegram HTML."""
    sev = str(severity or "error").strip().lower()
    icon = "🚨" if sev in ("error", "critical") else ("⚠️" if sev == "warning" else "ℹ️")
    lines = [
        f"{icon} <b>Bug Catcher · {_esc(sev.upper())}</b>",
        f"<b>Source:</b> <code>{_esc(source)}</code> · <code>{_esc(err_type)}</code>",
    ]
    if isinstance(context, dict):
        where_parts = []
        if context.get("method") and context.get("path"):
            where_parts.append(f"{context['method']} {context['path']}")
        elif context.get("path"):
            where_parts.append(str(context["path"]))
        elif context.get("url"):
            where_parts.append(str(context["url"])[:120])
        elif context.get("agent"):
            where_parts.append(str(context["agent"]))
        elif context.get("step"):
            where_parts.append(str(context["step"]))
        if where_parts:
            lines.append(f"<b>Where:</b> <code>{_esc(' · '.join(where_parts))}</code>")

    snippet = str(message or "").strip()[:320]
    if snippet:
        lines.append(f"\n<pre>{_esc(snippet)}</pre>")

    url = (dashboard_url or os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL).strip()
    if url:
        lines.append(f'\n<a href="{_esc(url)}">Inspect Data Health →</a>')
    return "\n".join(lines)


def format_test_alert_telegram_html(dashboard_url: Optional[str] = None) -> str:
    """Format a Telegram connectivity test message in HTML."""
    url = (dashboard_url or os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL).strip()
    lines = [
        "✅ <b>Basement Bets · Alerts Connected</b>",
        "",
        "Telegram HTML formatting is live for:",
        "• 🏀 Locked NCAAM Picks (with odds, book &amp; tip time)",
        "• 🎯 Official Locked Parlays",
        "• 🚨 Bug Catcher &amp; Watchdog Alerts",
    ]
    if url:
        lines.extend(["", f'<a href="{_esc(url)}">Open Dashboard →</a>'])
    return "\n".join(lines)


def format_locked_picks_text(
    picks: List[Dict[str, Any]],
    dashboard_url: Optional[str] = None,
) -> str:
    """Format newly locked NCAAM picks into plain-English notification copy."""
    if not picks:
        return ""
    noun = "Pick" if len(picks) == 1 else "Picks"
    header = f"Basement Bets — {len(picks)} NCAAM {noun} Locked"
    lines = [header] + [_fmt_pick_line(p) for p in picks]
    url = (dashboard_url or os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL).strip()
    if url:
        lines.append(f"View slate: {url}")
    return "\n".join(lines)


def _post_json(url: str, payload: Dict[str, Any], *, timeout: float) -> None:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "BasementBets-Notifier/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


def _post_ntfy(
    url: str,
    message: str,
    *,
    title: str,
    click_url: str,
    token: str = "",
    timeout: float = 5.0,
) -> None:
    safe_title = title.encode("ascii", "ignore").decode("ascii").strip() or "Basement Bets Alert"
    headers: Dict[str, str] = {
        "Title": safe_title,
        "Priority": "default",
        "Tags": "basketball",
        "Content-Type": "text/plain; charset=utf-8",
        "User-Agent": "BasementBets-Notifier/1.0",
    }
    if click_url:
        headers["Click"] = click_url
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url,
        data=message.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


def _configured_webhook_targets() -> Dict[str, Any]:
    discord_url = (os.getenv("DISCORD_WEBHOOK_URL") or "").strip()
    tg_token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    tg_chat_id = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    generic_url = (os.getenv("PICK_ALERT_WEBHOOK_URL") or "").strip()
    raw_ntfy_url = (os.getenv("NTFY_TOPIC_URL") or "").strip()
    ntfy_topic = (os.getenv("NTFY_TOPIC") or "").strip().lstrip("/")
    raw_server_url = (os.getenv("NTFY_SERVER_URL") or "https://ntfy.sh").strip().rstrip("/")
    if raw_ntfy_url.startswith("https://"):
        ntfy_url = raw_ntfy_url
    elif ntfy_topic and raw_server_url.startswith("https://"):
        ntfy_url = f"{raw_server_url}/{ntfy_topic}"
    else:
        ntfy_url = ""
    ntfy_token = (os.getenv("NTFY_ACCESS_TOKEN") or os.getenv("NTFY_TOKEN") or "").strip()
    return {
        "discord_url": discord_url,
        "tg_token": tg_token,
        "tg_chat_id": tg_chat_id,
        "generic_url": generic_url,
        "ntfy_url": ntfy_url,
        "ntfy_token": ntfy_token,
    }


def get_notification_channel_status() -> Dict[str, Any]:
    """Return configured alert channel names without exposing secrets."""
    cfg = _configured_webhook_targets()
    channels: List[str] = []
    if cfg["ntfy_url"]:
        channels.append("ntfy")
    if cfg["discord_url"]:
        channels.append("Discord")
    if cfg["tg_token"] and cfg["tg_chat_id"]:
        channels.append("Telegram")
    if cfg["generic_url"]:
        channels.append("Webhook")
    return {"configured": bool(channels), "channels": channels}


def _sanitize_delivery_error(exc: Exception) -> str:
    """Return safe exception class/HTTP code without leaking secret topic URLs or tokens."""
    code = getattr(exc, "code", None)
    if code is not None:
        return f"{type(exc).__name__} {code}"
    return type(exc).__name__


def _dispatch_message(
    message: str,
    generic_payload: Dict[str, Any],
    *,
    title: str = "Basement Bets Alert",
    telegram_html: Optional[str] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    cfg = _configured_webhook_targets()
    discord_url = cfg["discord_url"]
    tg_token = cfg["tg_token"]
    tg_chat_id = cfg["tg_chat_id"]
    generic_url = cfg["generic_url"]
    ntfy_url = cfg["ntfy_url"]
    ntfy_token = cfg["ntfy_token"]

    if not ntfy_url and not discord_url and not (tg_token and tg_chat_id) and not generic_url:
        return {"sent": [], "errors": {}, "skipped": True}

    sent: List[str] = []
    errors: Dict[str, str] = {}
    click_url = (os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL).strip()

    if ntfy_url:
        try:
            _post_ntfy(
                ntfy_url,
                message,
                title=title,
                click_url=click_url,
                token=ntfy_token,
                timeout=timeout,
            )
            sent.append("ntfy")
        except Exception as exc:
            errors["ntfy"] = _sanitize_delivery_error(exc)

    if discord_url:
        try:
            _post_json(discord_url, {"content": message}, timeout=timeout)
            sent.append("discord")
        except Exception as exc:
            errors["discord"] = str(exc)

    if tg_token and tg_chat_id:
        tg_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        try:
            tg_payload: Dict[str, Any] = {
                "chat_id": tg_chat_id,
                "text": telegram_html if telegram_html else message,
                "disable_web_page_preview": True,
            }
            if telegram_html:
                tg_payload["parse_mode"] = "HTML"
            _post_json(tg_url, tg_payload, timeout=timeout)
            sent.append("telegram")
        except urllib.error.HTTPError as exc:
            if telegram_html and exc.code == 400:
                try:
                    _post_json(
                        tg_url,
                        {"chat_id": tg_chat_id, "text": message, "disable_web_page_preview": True},
                        timeout=timeout,
                    )
                    sent.append("telegram")
                except Exception as retry_exc:
                    errors["telegram"] = _sanitize_delivery_error(retry_exc)
            else:
                errors["telegram"] = _sanitize_delivery_error(exc)
        except Exception as exc:
            errors["telegram"] = _sanitize_delivery_error(exc)

    if generic_url:
        try:
            _post_json(generic_url, generic_payload, timeout=timeout)
            sent.append("webhook")
        except Exception as exc:
            errors["webhook"] = str(exc)

    return {"sent": sent, "errors": errors, "skipped": False}


def notify_locked_picks(
    picks: List[Dict[str, Any]],
    *,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Dispatch non-blocking alerts for newly locked picks to configured webhooks."""
    if not picks:
        return {"sent": [], "errors": {}, "skipped": True}

    message = format_locked_picks_text(picks)
    return _dispatch_message(
        message,
        {
            "event": "ncaam_picks_locked",
            "count": len(picks),
            "message": message,
            "picks": [
                {
                    "rank": p.get("rank"),
                    "event_id": p.get("event_id"),
                    "selection": p.get("selection"),
                    "market_type": p.get("market_type"),
                    "bet_line": p.get("bet_line"),
                    "bet_price": p.get("bet_price"),
                    "book": p.get("book"),
                    "home_team": p.get("home_team"),
                    "away_team": p.get("away_team"),
                    "start_time": p.get("start_time").isoformat()
                    if isinstance(p.get("start_time"), dt.datetime)
                    else p.get("start_time"),
                }
                for p in picks
            ],
        },
        title="Basement Bets - Picks Locked",
        telegram_html=format_locked_picks_telegram_html(picks),
        timeout=timeout,
    )


def format_locked_parlay_text(
    parlay: Dict[str, Any],
    dashboard_url: Optional[str] = None,
) -> str:
    """Format a newly locked daily NCAAM parlay into plain-English notification copy."""
    if not isinstance(parlay, dict) or not (parlay.get("legs") or []):
        return ""
    legs = list(parlay.get("legs") or [])
    odds_str = _fmt_american_odds(parlay.get("american_odds"))
    kind = str(parlay.get("kind") or "Parlay").strip()
    header = f"Basement Bets — NCAAM {kind} Parlay Locked" + (f" ({odds_str})" if odds_str else "")
    lines = [header]
    for lg in legs:
        lines.append(
            _fmt_pick_line(
                {
                    "selection": lg.get("selection") or lg.get("pick"),
                    "market_type": lg.get("market_type"),
                    "bet_line": lg.get("market_line") if lg.get("market_line") is not None else lg.get("bet_line"),
                    "bet_price": lg.get("price") if lg.get("price") is not None else lg.get("bet_price"),
                    "book": lg.get("book") or parlay.get("book"),
                    "home_team": lg.get("home_team"),
                    "away_team": lg.get("away_team"),
                    "start_time": lg.get("start_time"),
                }
            )
        )
    url = (dashboard_url or os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL).strip()
    if url:
        lines.append(f"View slate: {url}")
    return "\n".join(lines)


def notify_locked_parlay(
    parlay: Dict[str, Any],
    *,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Dispatch non-blocking alerts when a daily NCAAM parlay locks."""
    if not isinstance(parlay, dict) or not (parlay.get("legs") or []):
        return {"sent": [], "errors": {}, "skipped": True}
    message = format_locked_parlay_text(parlay)
    return _dispatch_message(
        message,
        {
            "event": "ncaam_parlay_locked",
            "kind": parlay.get("kind"),
            "american_odds": parlay.get("american_odds"),
            "p_win": parlay.get("p_win"),
            "ev": parlay.get("ev"),
            "message": message,
            "legs": parlay.get("legs") or [],
        },
        title="Basement Bets - Parlay Locked",
        telegram_html=format_locked_parlay_telegram_html(parlay),
        timeout=timeout,
    )


def send_test_alert(*, timeout: float = 5.0) -> Dict[str, Any]:
    """Dispatch a test push notification to all configured alert channels."""
    message = "Test alert from Basement Bets - phone notifications are connected."
    return _dispatch_message(
        message,
        {"event": "ncaam_test_alert", "message": message},
        title="Basement Bets - Test Alert",
        telegram_html=format_test_alert_telegram_html(),
        timeout=timeout,
    )
