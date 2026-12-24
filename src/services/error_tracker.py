"""Lightweight runtime Bug Catcher & Live Health Watchdog for Basement Bets.

Captures uncaught API 500s, silent job/SQL warnings, and daily integrity anomalies
into Postgres (`app_error_events`) with secret scrubbing, fingerprint deduplication,
and optional non-blocking push alerts via `notification_service`.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_TABLE_READY = False

_KEY_QS_RE = re.compile(r"([?&](?:key|api_key|apikey|token|access_token|secret)=)[^&\s'\"]+", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE)
_PG_URL_RE = re.compile(r"(postgres(?:ql)?://)[^\s'\"]+", re.IGNORECASE)
_TOKEN_KV_RE = re.compile(r"((?:token|password|secret)\s*[:=]\s*['\"]?)[^\s,'\"&}]+", re.IGNORECASE)

_WATCHDOG_FEED_MAX_HOURS: Dict[str, int] = {
    "odds": 12,
    "action_splits": 12,
    "kenpom": 36,
    "torvik": 36,
    "haslametrics": 36,
    "results": 36,
}


def _scrub_secrets(text: str) -> str:
    """Redact API keys, bearer tokens, passwords, and Postgres DSNs from error text."""
    s = str(text or "")
    s = _KEY_QS_RE.sub(r"\1[REDACTED]", s)
    s = _BEARER_RE.sub(r"\1[REDACTED]", s)
    s = _PG_URL_RE.sub(r"\1[REDACTED]", s)
    s = _TOKEN_KV_RE.sub(r"\1[REDACTED]", s)
    return s


def ensure_error_events_table(conn) -> None:
    """Idempotently create `app_error_events` table once per process."""
    global _TABLE_READY
    if _TABLE_READY:
        return
    from src.database import _exec

    _exec(
        conn,
        """
        CREATE TABLE IF NOT EXISTS app_error_events (
            fingerprint TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'error',
            error_type TEXT,
            message TEXT NOT NULL,
            context_json JSONB,
            occurrences INTEGER NOT NULL DEFAULT 1,
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            resolved_at TIMESTAMPTZ
        )
        """,
    )
    _exec(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_app_error_events_open_last
        ON app_error_events (last_seen_at DESC)
        WHERE resolved_at IS NULL
        """,
    )
    _TABLE_READY = True


def _make_fingerprint(source: str, err_type: str, msg: str) -> str:
    norm = re.sub(r"\s+", " ", (msg or "").strip().lower())[:120]
    raw = f"{str(source or 'unknown').strip().lower()}|{str(err_type or '').strip().lower()}|{norm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def capture_error(
    source: str,
    exc_or_msg: Any,
    *,
    severity: str = "error",
    context: Optional[Dict[str, Any]] = None,
    notify: bool = False,
) -> Optional[str]:
    """Record or increment a deduplicated error event. Never raises."""
    try:
        from src.database import _exec, get_db_connection

        src_clean = str(source or "unknown").strip().lower()[:64]
        sev_clean = str(severity or "error").strip().lower()
        if sev_clean not in ("info", "warning", "error", "critical"):
            sev_clean = "error"

        if isinstance(exc_or_msg, BaseException):
            err_type = type(exc_or_msg).__name__
            raw_msg = str(exc_or_msg) or err_type
        else:
            err_type = "Message"
            raw_msg = str(exc_or_msg or "")

        clean_msg = _scrub_secrets(raw_msg)[:600]
        fp = _make_fingerprint(src_clean, err_type, clean_msg)

        ctx_clean: Optional[str] = None
        if isinstance(context, dict) and context:
            safe_ctx = {str(k)[:64]: _scrub_secrets(str(v))[:240] for k, v in context.items()}
            ctx_clean = json.dumps(safe_ctx)

        is_new_or_reopened = False
        with get_db_connection() as conn:
            ensure_error_events_table(conn)
            row = _exec(
                conn,
                """
                INSERT INTO app_error_events (
                    fingerprint, source, severity, error_type, message, context_json,
                    occurrences, first_seen_at, last_seen_at, resolved_at
                )
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, 1, NOW(), NOW(), NULL)
                ON CONFLICT (fingerprint) DO UPDATE SET
                    occurrences = app_error_events.occurrences + 1,
                    last_seen_at = NOW(),
                    message = EXCLUDED.message,
                    context_json = COALESCE(EXCLUDED.context_json, app_error_events.context_json),
                    severity = EXCLUDED.severity,
                    resolved_at = NULL
                RETURNING (occurrences = 1) AS is_new, (xmax = 0) AS inserted
                """,
                (fp, src_clean, sev_clean, err_type, clean_msg, ctx_clean),
            ).fetchone()
            conn.commit()
            if row is not None:
                d = dict(row) if hasattr(row, "keys") else {"is_new": bool(row[0]), "inserted": bool(row[1])}
                is_new_or_reopened = bool(d.get("is_new") or d.get("inserted"))

        if notify and is_new_or_reopened:
            try:
                from src.services.notification_service import (
                    _dispatch_message,
                    format_error_alert_telegram_html,
                )

                alert_text = f"[{sev_clean.upper()}] {src_clean} ({err_type}): {clean_msg[:220]}"
                _dispatch_message(
                    alert_text,
                    {
                        "event": "app_error_detected",
                        "source": src_clean,
                        "severity": sev_clean,
                        "error_type": err_type,
                        "fingerprint": fp,
                        "message": clean_msg,
                    },
                    title="Basement Bets - Bug Catcher Alert",
                    telegram_html=format_error_alert_telegram_html(
                        src_clean,
                        err_type,
                        clean_msg,
                        severity=sev_clean,
                        context=context,
                    ),
                    timeout=4.0,
                )
            except Exception:
                pass
        return fp
    except Exception:
        return None


def get_recent_errors(
    hours: int = 24,
    limit: int = 10,
    include_resolved: bool = False,
) -> Dict[str, Any]:
    """Return compact summary of open errors for /api/data-health and UI."""
    empty = {"open_24h": 0, "total_open": 0, "items": []}
    try:
        from src.database import _exec, get_db_connection

        hrs = max(1, min(int(hours or 24), 720))
        lim = max(1, min(int(limit or 10), 50))
        with get_db_connection() as conn:
            ensure_error_events_table(conn)
            counts_row = _exec(
                conn,
                """
                SELECT
                    COUNT(*) FILTER (WHERE resolved_at IS NULL) AS total_open,
                    COUNT(*) FILTER (
                        WHERE resolved_at IS NULL
                          AND last_seen_at >= NOW() - (%s || ' hours')::interval
                    ) AS open_24h
                FROM app_error_events
                """,
                (str(hrs),),
            ).fetchone()
            where_clause = "" if include_resolved else "WHERE resolved_at IS NULL"
            rows = _exec(
                conn,
                f"""
                SELECT fingerprint, source, severity, error_type, message,
                       occurrences, first_seen_at, last_seen_at, context_json
                FROM app_error_events
                {where_clause}
                ORDER BY last_seen_at DESC
                LIMIT %s
                """,
                (lim,),
            ).fetchall()

        cd = dict(counts_row) if (counts_row is not None and hasattr(counts_row, "keys")) else {}
        items: List[Dict[str, Any]] = []
        for r in rows or []:
            d = dict(r)
            fs = d.get("first_seen_at")
            ls = d.get("last_seen_at")
            ctx = d.get("context_json")
            if isinstance(ctx, str):
                try:
                    ctx = json.loads(ctx)
                except Exception:
                    ctx = None
            items.append(
                {
                    "fingerprint": d.get("fingerprint"),
                    "source": d.get("source"),
                    "severity": d.get("severity"),
                    "error_type": d.get("error_type"),
                    "message": d.get("message"),
                    "occurrences": int(d.get("occurrences") or 1),
                    "first_seen_at": fs.isoformat() if hasattr(fs, "isoformat") else fs,
                    "last_seen_at": ls.isoformat() if hasattr(ls, "isoformat") else ls,
                    "context": ctx if isinstance(ctx, dict) else None,
                }
            )
        return {
            "open_24h": int(cd.get("open_24h") or 0),
            "total_open": int(cd.get("total_open") or 0),
            "items": items,
        }
    except Exception:
        return empty


def resolve_errors(fingerprint: Optional[str] = None) -> int:
    """Resolve one open error by fingerprint, or all open errors when omitted."""
    try:
        from src.database import _exec, get_db_connection

        with get_db_connection() as conn:
            ensure_error_events_table(conn)
            if fingerprint and str(fingerprint).strip():
                cur = _exec(
                    conn,
                    """
                    UPDATE app_error_events
                    SET resolved_at = NOW()
                    WHERE resolved_at IS NULL AND fingerprint = %s
                    """,
                    (str(fingerprint).strip(),),
                )
            else:
                cur = _exec(
                    conn,
                    """
                    UPDATE app_error_events
                    SET resolved_at = NOW()
                    WHERE resolved_at IS NULL
                    """,
                )
            conn.commit()
            return int(cur.rowcount or 0)
    except Exception:
        return 0


def run_live_health_audit() -> Dict[str, Any]:
    """Audit live feed freshness, ungraded finalized picks, and missing CLV."""
    from src.database import _exec, get_db_connection
    from src.scripts.update_data_health import upsert as upsert_data_health

    now_utc = datetime.now(timezone.utc)
    issues: List[str] = []

    with get_db_connection() as conn:
        ensure_error_events_table(conn)

        # 1. Core data_health feed status & staleness
        dh_rows = _exec(
            conn,
            """
            SELECT source, status, last_success_at, updated_at
            FROM data_health
            WHERE source = ANY(%s)
            """,
            (list(_WATCHDOG_FEED_MAX_HOURS.keys()),),
        ).fetchall()
        dh_map = {dict(r)["source"]: dict(r) for r in (dh_rows or [])}
        for src, max_h in _WATCHDOG_FEED_MAX_HOURS.items():
            row = dh_map.get(src)
            if not row:
                issues.append(f"Missing data_health row for {src}")
                continue
            st = str(row.get("status") or "").lower()
            ts = row.get("last_success_at") or row.get("updated_at")
            if st != "ok":
                issues.append(f"Feed {src} status={st}")
                continue
            if ts is not None:
                if getattr(ts, "tzinfo", None) is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                age_h = (now_utc - ts).total_seconds() / 3600.0
                if age_h > float(max_h):
                    issues.append(f"Feed {src} stale ({age_h:.1f}h > {max_h}h)")

        # 2. Ungraded finalized locked slate items (>3h after tip)
        ungraded_row = _exec(
            conn,
            """
            SELECT COUNT(*) AS n
            FROM recommended_slate_items i
            JOIN recommended_slates s ON s.id = i.slate_id
            JOIN events e ON e.id = i.event_id
            JOIN game_results gr ON gr.event_id = i.event_id
            LEFT JOIN model_predictions m ON m.id = i.prediction_id
            WHERE UPPER(COALESCE(s.league, 'NCAAM')) = 'NCAAM'
              AND COALESCE(gr.final, FALSE) = TRUE
              AND e.start_time < NOW() - INTERVAL '3 hours'
              AND (m.outcome IS NULL OR UPPER(TRIM(m.outcome)) IN ('', 'PENDING'))
            """,
        ).fetchone()
        ungraded_n = int((dict(ungraded_row).get("n") if ungraded_row else 0) or 0)
        if ungraded_n > 0:
            issues.append(f"{ungraded_n} finalized locked pick(s) still ungraded")

        # 3. Missing/null CLV on finalized locked slate items from last 7 days
        missing_clv_row = _exec(
            conn,
            """
            SELECT COUNT(*) AS n
            FROM recommended_slate_items i
            JOIN recommended_slates s ON s.id = i.slate_id
            JOIN events e ON e.id = i.event_id
            JOIN game_results gr ON gr.event_id = i.event_id
            LEFT JOIN model_predictions m ON m.id = i.prediction_id
            WHERE UPPER(COALESCE(s.league, 'NCAAM')) = 'NCAAM'
              AND COALESCE(gr.final, FALSE) = TRUE
              AND e.start_time >= NOW() - INTERVAL '7 days'
              AND e.start_time < NOW() - INTERVAL '3 hours'
              AND m.clv_points IS NULL
            """,
        ).fetchone()
        missing_clv_n = int((dict(missing_clv_row).get("n") if missing_clv_row else 0) or 0)
        if missing_clv_n > 0:
            issues.append(f"{missing_clv_n} finalized locked pick(s) missing CLV (7d)")

        if not issues:
            _exec(
                conn,
                """
                UPDATE app_error_events
                SET resolved_at = NOW()
                WHERE source = 'watchdog' AND resolved_at IS NULL
                """,
            )
            conn.commit()

    if issues:
        for issue in issues:
            capture_error("watchdog", issue, severity="warning", notify=True)
        status = "alert"
        notes = "; ".join(issues)[:400]
    else:
        status = "ok"
        notes = "All core feeds fresh, 0 ungraded finalized locked picks, 0 missing 7d CLV"

    try:
        upsert_data_health(
            source="watchdog",
            status=status,
            row_count=len(issues),
            notes=notes,
        )
    except Exception:
        pass

    return {
        "status": status,
        "issues": issues,
        "checked_at": now_utc.isoformat(),
    }
