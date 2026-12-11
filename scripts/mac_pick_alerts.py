#!/usr/bin/env python3
"""
mac_pick_alerts.py — Local macOS notifications for newly locked or BET_NOW picks.

Polls the public Basement Bets publication-status JSON endpoint and fires native
macOS notifications (via osascript argv) when new LOCKED or provisional BET_NOW
picks appear, deduplicated per ET slate day.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_STATUS_URL = "https://basement-bets.vercel.app/api/ncaam/publication-status"
STATE_PATH = Path.home() / "Library" / "Application Support" / "Basement Bets" / "seen_pick_alerts.json"


def _norm_key(day: str, alert_kind: str, item: dict[str, Any]) -> str:
    event_id = str(item.get("event_id") or "").strip()
    market_type = str(item.get("market_type") or "").strip().upper()
    selection = str(item.get("selection") or "").strip()
    return f"{day}|{alert_kind}|{event_id}|{market_type}|{selection}"


def _extract_bet_timing(raw: dict[str, Any]) -> dict[str, Any] | None:
    timing = raw.get("bet_timing")
    if isinstance(timing, dict):
        return timing
    rec = raw.get("recommendation")
    if isinstance(rec, dict):
        rec_timing = rec.get("bet_timing")
        if isinstance(rec_timing, dict):
            return rec_timing
    return None


def _build_alert_record(day: str, alert_kind: str, alert_key: str, item: dict[str, Any]) -> dict[str, Any]:
    rec = item.get("recommendation") if isinstance(item.get("recommendation"), dict) else {}
    bet_line = item.get("bet_line") if item.get("bet_line") is not None else rec.get("line")
    bet_price = item.get("bet_price") if item.get("bet_price") is not None else rec.get("price")
    book = item.get("book") or rec.get("book")
    return {
        "alert_key": alert_key,
        "alert_kind": alert_kind,
        "day": day,
        "event_id": item.get("event_id"),
        "selection": item.get("selection"),
        "market_type": str(item.get("market_type") or "").strip().upper(),
        "bet_line": bet_line,
        "bet_price": bet_price,
        "book": book,
        "home_team": item.get("home_team"),
        "away_team": item.get("away_team"),
        "start_time": item.get("start_time"),
        "bet_timing": _extract_bet_timing(item),
    }


def collect_new_alerts(payload: dict[str, Any], seen_keys: set[str]) -> list[dict[str, Any]]:
    """
    Extract unseen LOCKED picks (`picks` / `items`) and provisional BET_NOW picks (`provisional`).
    Pure helper for unit testing and dedupe across scheduled runs.
    """
    if not isinstance(payload, dict):
        return []

    day = str(payload.get("day") or "")
    alerts: list[dict[str, Any]] = []
    batch_seen: set[str] = set()

    locked_items = payload.get("picks") if payload.get("picks") is not None else (payload.get("items") or [])
    if isinstance(locked_items, list):
        for raw in locked_items:
            if not isinstance(raw, dict):
                continue
            key = _norm_key(day, "LOCKED", raw)
            if key in seen_keys or key in batch_seen:
                continue
            batch_seen.add(key)
            alerts.append(_build_alert_record(day, "LOCKED", key, raw))

    provisional_items = payload.get("provisional") or []
    if isinstance(provisional_items, list):
        for raw in provisional_items:
            if not isinstance(raw, dict):
                continue
            timing = _extract_bet_timing(raw)
            action = timing.get("action") if isinstance(timing, dict) else None
            if action != "BET_NOW":
                continue
            key = _norm_key(day, "BET_NOW", raw)
            if key in seen_keys or key in batch_seen:
                continue
            batch_seen.add(key)
            alerts.append(_build_alert_record(day, "BET_NOW", key, raw))

    return alerts


def _recent_keep_days(payload_day: str | None = None) -> set[str]:
    try:
        from zoneinfo import ZoneInfo

        now_et = datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        now_et = datetime.now(timezone(timedelta(hours=-5)))
    today_str = now_et.date().isoformat()
    yesterday_str = (now_et.date() - timedelta(days=1)).isoformat()
    keep = {today_str, yesterday_str}
    if payload_day:
        keep.add(str(payload_day))
    return keep


def load_seen_state(path: Path = STATE_PATH) -> tuple[dict[str, list[str]], set[str]]:
    if not path.exists():
        return {}, set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        days = raw.get("days") if isinstance(raw, dict) else {}
        if not isinstance(days, dict):
            return {}, set()
        cleaned: dict[str, list[str]] = {}
        seen: set[str] = set()
        for k, vals in days.items():
            if isinstance(vals, list):
                cleaned[str(k)] = [str(v) for v in vals]
                seen.update(str(v) for v in vals)
        return cleaned, seen
    except Exception:
        return {}, set()


def save_seen_state(
    days_map: dict[str, list[str]],
    new_alerts: list[dict[str, Any]],
    payload_day: str,
    path: Path = STATE_PATH,
) -> None:
    keep = _recent_keep_days(payload_day)
    updated: dict[str, list[str]] = {}
    for d, keys in days_map.items():
        if d in keep:
            updated[d] = list(dict.fromkeys(keys))

    day_key = payload_day or max(keep)
    existing = set(updated.get(day_key, []))
    for alert in new_alerts:
        k = str(alert.get("alert_key") or "")
        if k and k not in existing:
            updated.setdefault(day_key, []).append(k)
            existing.add(k)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"days": updated}, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def fetch_publication_status(url: str, timeout: float = 15.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "BasementBets-MacPickAlerts/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read().decode("utf-8")
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object from publication-status endpoint")
    return parsed


def _format_price(price: Any) -> str:
    if price is None or price == "":
        return ""
    try:
        p = int(round(float(price)))
        return f"{p:+d}"
    except Exception:
        return str(price)


def format_alert_summary(alert: dict[str, Any]) -> tuple[str, str, str]:
    kind = alert.get("alert_kind") or "PICK"
    book = alert.get("book") or "Book"
    title = "Basement Bets: Locked Pick" if kind == "LOCKED" else "Basement Bets: Bet Now"
    away = alert.get("away_team") or ""
    home = alert.get("home_team") or ""
    matchup = f"{away} @ {home}".strip(" @") or str(alert.get("event_id") or "")
    price_str = _format_price(alert.get("bet_price"))
    line = alert.get("bet_line")
    selection = str(alert.get("selection") or "").strip()
    line_suffix = f" ({line})" if line is not None and str(line) not in selection else ""
    subtitle = f"{selection}{line_suffix} {price_str} [{book}]".strip()
    reason = ""
    timing = alert.get("bet_timing")
    if isinstance(timing, dict) and timing.get("reason"):
        reason = f" — {timing['reason']}"
    body = f"{matchup}{reason}"
    return title, subtitle, body


def send_macos_notification(title: str, subtitle: str, body: str) -> None:
    script = (
        "on run argv\n"
        'display notification (item 1 of argv) with title (item 2 of argv) subtitle (item 3 of argv) sound name "Glass"\n'
        "end run"
    )
    subprocess.run(["osascript", "-e", script, body, title, subtitle], check=False)


def _forward_webhooks(new_alerts: list[dict[str, Any]]) -> None:
    if not any(
        os.environ.get(var)
        for var in ("DISCORD_WEBHOOK_URL", "TELEGRAM_BOT_TOKEN", "PICK_ALERT_WEBHOOK_URL")
    ):
        return
    try:
        from src.services.notification_service import notify_locked_picks

        notify_locked_picks(new_alerts)
    except Exception as exc:
        print(f"[pick-alerts] webhook forward warning: {exc}", file=sys.stderr)


def _today_et_iso() -> str:
    try:
        from zoneinfo import ZoneInfo

        now_et = datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        now_et = datetime.now(timezone(timedelta(hours=-5)))
    return now_et.date().isoformat()


def resolve_status_url(explicit_url: str | None, date_str: str | None = None) -> str:
    target_date = (date_str or _today_et_iso()).strip()
    if explicit_url:
        url = explicit_url.strip()
    else:
        base = (os.environ.get("BASEMENT_BETS_URL") or "").strip()
        if not base:
            url = DEFAULT_STATUS_URL
        elif "/api/" in base:
            url = base
        else:
            url = f"{base.rstrip('/')}/api/ncaam/publication-status"
    if "date=" not in url:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}date={target_date}"
    return url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Notify on new LOCKED and BET_NOW picks.")
    parser.add_argument("--url", help="Override publication-status URL")
    parser.add_argument("--date", help="ET slate date YYYY-MM-DD (defaults to today ET)")
    parser.add_argument("--dry-run", action="store_true", help="Print new alerts without notifying or writing state")
    args = parser.parse_args(argv)

    url = resolve_status_url(args.url, args.date)
    try:
        payload = fetch_publication_status(url, timeout=15.0)
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        print(f"[pick-alerts] Failed to fetch {url}: {exc}", file=sys.stderr)
        return 1

    day = str(payload.get("day") or "")
    days_map, seen_keys = load_seen_state()
    new_alerts = collect_new_alerts(payload, seen_keys)

    if args.dry_run:
        locked_list = payload.get("picks") if payload.get("picks") is not None else (payload.get("items") or [])
        locked_cnt = len(locked_list) if isinstance(locked_list, list) else 0
        prov_cnt = len(payload.get("provisional") or [])
        print(
            f"[pick-alerts] dry-run day={day or 'unknown'} "
            f"locked={locked_cnt} provisional={prov_cnt} new_alerts={len(new_alerts)}"
        )
        for alert in new_alerts:
            title, subtitle, body = format_alert_summary(alert)
            print(f"  - [{alert['alert_kind']}] {title} | {subtitle} | {body}")
        return 0

    if not new_alerts:
        print(f"[pick-alerts] No new alerts for day={day or 'unknown'}.")
        return 0

    for alert in new_alerts:
        title, subtitle, body = format_alert_summary(alert)
        send_macos_notification(title, subtitle, body)
        print(f"[pick-alerts] Notified [{alert['alert_kind']}]: {subtitle} ({body})")

    _forward_webhooks(new_alerts)
    save_seen_state(days_map, new_alerts, day)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
