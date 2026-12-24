"""Refresh provisional Top 6 slots and commit eligible picks at their game cutoffs."""
import os
from datetime import datetime, timedelta

from src.database import _exec, get_db_connection, ensure_recommended_slates_tables
from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.utils.ncaam_quotes import is_playable_retail_book
from src.utils.model_performance import rank_top6_items
from psycopg2.extras import Json


def _slate_items(conn, slate_id):
    rows = _exec(conn, """
        SELECT i.rank,i.event_id,i.selection,i.bet_price,i.bet_line,i.market_type,
               e.home_team,e.away_team,e.start_time,i.snapshot->>'book' AS book,
               i.snapshot->>'model_version' AS model_version,
               i.snapshot->>'edge' AS edge,i.snapshot->>'confidence' AS confidence
        FROM recommended_slate_items i LEFT JOIN events e ON e.id=i.event_id
        WHERE i.slate_id=%s AND i.rank BETWEEN 1 AND 6 ORDER BY i.rank
    """, (slate_id,)).fetchall()
    return [dict(row) for row in rows]


def _archive_replaced_tickets(conn, slate_id, day, event_ids):
    """Move the original rows, with their prediction IDs, ranks, quotes and timestamps."""
    _exec(conn, """
        WITH outgoing AS MATERIALIZED (
            SELECT i.prediction_id, %s || ':release:' || (i.snapshot->>'model_version') AS archive_id
            FROM recommended_slate_items i JOIN events e ON e.id=i.event_id
            WHERE i.slate_id=%s AND i.event_id=ANY(%s)
              AND e.start_time > clock_timestamp()+interval '30 minutes'
        ), archives AS (
            INSERT INTO recommended_slates(id,league,date_et,source)
            SELECT DISTINCT archive_id,'NCAAM',%s,'superseded' FROM outgoing
            ON CONFLICT (id) DO NOTHING
        )
        UPDATE recommended_slate_items i SET slate_id=o.archive_id
        FROM outgoing o WHERE i.slate_id=%s AND i.prediction_id=o.prediction_id
    """, (slate_id,slate_id,event_ids,day,slate_id))


def _release_number(version):
    parts = (version or '').split('-', 1)[0].split('.')
    return tuple(map(int, parts)) if all(p.isdigit() for p in parts) else ()


def publish_slate(date_et=None):
    ensure_recommended_slates_tables()
    with get_db_connection() as conn:
        _exec(conn, "SET LOCAL TIME ZONE 'UTC'")
        today = _exec(conn, "SELECT (NOW() AT TIME ZONE 'America/New_York')::date::text").fetchone()[0]
        day = str(date_et or today)
        slate_id = f"NCAAM:{day}:cached"
        _exec(conn, "SELECT pg_advisory_xact_lock(hashtext(%s))", (slate_id,))
        existing = _exec(conn, """
            SELECT id,rolling_board FROM recommended_slates WHERE league='NCAAM' AND date_et=%s
            AND source='cached' ORDER BY created_at,id LIMIT 1
        """, (day,)).fetchone()
        if existing and existing["rolling_board"] is None:
            items = _slate_items(conn, existing[0])
            conn.commit()
            return {"status": "already_locked", "slate_id": existing[0], "items": items}
        if day != today:
            raise ValueError("Only today's pregame slate can be published")
        from src.utils.ncaam_slate import SLATE_CTE
        rows = _exec(conn, SLATE_CTE + """
            SELECT d.event_id,d.is_actionable,d.reason,d.rec_json,d.computed_at,d.model_version,
                   e.start_time,e.home_team,e.away_team,p.id,p.market_type,p.selection,p.bet_line,p.bet_price,p.book,
                   quote.captured_at,quote.price AS current_price,quote.line_value AS current_line,
                   opposite.price AS opposite_price,opposite.line_value AS opposite_line,
                   opposite.captured_at AS opposite_at
            FROM daily_top_picks d JOIN dedup_events e ON e.id=d.event_id
            LEFT JOIN model_predictions p ON p.id=d.rec_json->>'prediction_id'
                AND p.event_id=d.event_id AND p.model_version=d.model_version
                AND p.analyzed_at <= NOW() AND p.analyzed_at < e.start_time
            LEFT JOIN LATERAL (
                SELECT o.captured_at,o.price,o.line_value FROM odds_snapshots o
                WHERE o.event_id=p.event_id AND LOWER(COALESCE(o.book,''))=LOWER(COALESCE(p.book,'')) AND o.market_type=p.market_type
                    AND o.side=upper(d.rec_json->>'side')
                    AND o.captured_at BETWEEN NOW()-interval '90 minutes' AND NOW()
                ORDER BY o.captured_at DESC,o.id DESC LIMIT 1
            ) quote ON TRUE
            LEFT JOIN LATERAL (
                SELECT o.price,o.line_value,o.captured_at FROM odds_snapshots o
                WHERE o.event_id=p.event_id AND LOWER(COALESCE(o.book,''))=LOWER(COALESCE(p.book,'')) AND o.market_type=p.market_type
                    AND o.side=CASE upper(d.rec_json->>'side') WHEN 'HOME' THEN 'AWAY'
                        WHEN 'AWAY' THEN 'HOME' WHEN 'OVER' THEN 'UNDER' WHEN 'UNDER' THEN 'OVER' END
                    AND o.captured_at BETWEEN NOW()-interval '90 minutes' AND NOW()
                ORDER BY o.captured_at DESC,o.id DESC LIMIT 1
            ) opposite ON TRUE
            WHERE d.date_et=%s AND d.league='NCAAM' AND e.league='NCAAM'
                AND (e.start_time AT TIME ZONE 'America/New_York')::date=%s::date
            ORDER BY d.event_id
        """, (day, day, day, day)).fetchall()
        if not rows and not existing:
            raise RuntimeError("NCAAM daily cache unavailable")
        now = _exec(conn, "SELECT clock_timestamp()").fetchone()[0]
        previous = existing["rolling_board"] if existing else {}
        if not existing:
            _exec(conn, """INSERT INTO recommended_slates(id,league,date_et,source,rolling_board)
                VALUES (%s,'NCAAM',%s,'cached','{}')""", (slate_id, day))
        locked = _slate_items(conn, slate_id)
        version = NCAAMMarketFirstModelV2.VERSION
        # A delayed worker from a previous deployment cannot roll the board back.
        if _release_number(previous.get("model_version")) > _release_number(version):
            conn.commit()
            return {"status": "newer_release_active", "slate_id": slate_id, "items": locked}
        cutoff_time = now + timedelta(minutes=30)
        outgoing = [i["event_id"] for i in locked if i.get("model_version")
                    and _release_number(i["model_version"]) < _release_number(version)
                    and i["start_time"] and i["start_time"] > cutoff_time]
        if outgoing:
            # Rank the full pregame slate together even if a scoring batch is still in progress.
            upcoming = _exec(conn, SLATE_CTE + """
                SELECT id FROM dedup_events WHERE start_time > %s
            """, (day, day, cutoff_time)).fetchall()
            required = {r["id"] for r in upcoming}
            evaluated = {r["event_id"] for r in rows if r["model_version"] == version
                         and timedelta(0) <= now-r["computed_at"] <= timedelta(minutes=90)
                         and not (r.get("reason") or "").lower().startswith("analysis unavailable")
                         and (not r["is_actionable"] or r["id"])}
            incomplete = {r["event_id"] for r in rows if r["event_id"] in outgoing and
                          (r.get("reason") or "").lower().startswith(("market data waiting", "no line", "data unavailable", "odds stale", "stale odds"))}
            if incomplete or not evaluated.issuperset(required.union(outgoing)):
                conn.commit()
                return {"status": "awaiting_release_scores", "slate_id": slate_id, "items": locked}
            _archive_replaced_tickets(conn, slate_id, day, outgoing)
            locked = _slate_items(conn, slate_id)
        free_ranks = sorted(set(range(1, 7)) - {i["rank"] for i in locked})
        seen = {item["event_id"] for item in locked}
        passes = dict(previous.get("passes", {}))
        for item in previous.get("provisional", []):
            if item["event_id"] not in seen and now >= datetime.fromisoformat(item["locks_at"]):
                passes[item["event_id"]] = "Missed 30-minute publication deadline"

        allow_sr_top6 = str(os.getenv("NCAAM_ALLOW_SMART_RISK_TOP6", "0")).strip().lower() in ("1", "true", "yes")
        candidates = []
        stale_holds = {}
        for row in rows:
            rec = row["rec_json"] or {}
            cutoff = row["start_time"] - timedelta(minutes=30)
            is_sr = bool(rec.get("is_smart_risk")) or str(rec.get("risk_tier") or "").strip().upper() == "SMART_RISK"
            if row["model_version"] != version or now >= cutoff or row["event_id"] in seen or not row["is_actionable"] or rec.get("top6_eligible") is False or (is_sr and not allow_sr_top6):
                continue
            matchup_label = f"{row['away_team']} @ {row['home_team']}"
            if not row["id"]:
                stale_holds[row["event_id"]] = f"{matchup_label} · Model prediction awaiting persistence"
                continue
            if not is_playable_retail_book(row["book"]):
                stale_holds[row["event_id"]] = f"{matchup_label} · Awaiting a DraftKings or FanDuel price"
                continue
            if not timedelta(0) <= now - row["computed_at"] <= timedelta(minutes=90):
                stale_holds[row["event_id"]] = f"{matchup_label} · Model forecast stale (>90m old)"
                continue
            if not row["captured_at"]:
                stale_holds[row["event_id"]] = f"{matchup_label} · Book odds stale (>90m since last quote for {row['book']})"
                continue
            if row["current_price"] is None or row["bet_price"] is None or row["current_price"] < row["bet_price"] or row["current_line"] != row["bet_line"]:
                stale_holds[row["event_id"]] = f"{matchup_label} · Line moved since last model run — awaiting re-score"
                continue
            item = {**rec, **{k: row[k] for k in ("home_team","away_team","model_version","event_id","id",
                        "selection","book","bet_price","bet_line","market_type")}, "locks_at": cutoff.isoformat(),
                    "computed_at": row["computed_at"].isoformat(), "quote_captured_at": row["captured_at"].isoformat(),
                    "referees": (rec.get("signals") or {}).get("referees")}
            opposite_line = -item["bet_line"] if item["market_type"].startswith("SPREAD") else item["bet_line"]
            if row["opposite_price"] and row["opposite_line"] == opposite_line:
                item.update(opposite_price=row["opposite_price"], opposite_captured_at=row["opposite_at"].isoformat())
            candidates.append(item)
        lock_immediate = str(os.getenv("NCAAM_LOCK_IMMEDIATE", "0")).strip().lower() not in ("0", "false", "no")
        allow_bet_now_lock = str(os.getenv("NCAAM_DISABLE_BET_NOW_LOCK", "0")).strip().lower() not in ("1", "true", "yes")
        lock_window_minutes = int(os.getenv("NCAAM_LOCK_WINDOW_MINUTES", "180"))
        pending = []
        newly_locked = []
        candidates = rank_top6_items(candidates, limit=None if lock_immediate else len(free_ranks))
        for item in candidates:
            if not free_ranks:
                break
            deadline = datetime.fromisoformat(item["locks_at"])
            is_bet_now = allow_bet_now_lock and str((item.get("bet_timing") or {}).get("action") or "").strip().upper() == "BET_NOW"
            if not lock_immediate and not is_bet_now and deadline - now > timedelta(minutes=lock_window_minutes):
                pending.append(item)
                continue
            # The scheduled checker runs every five minutes. Never backdate a late run.
            opposite = {"HOME": "AWAY", "AWAY": "HOME", "OVER": "UNDER", "UNDER": "OVER"}[item["side"].upper()]
            item["rank"] = free_ranks[0]
            params = {**item, "slate": slate_id, "side": item["side"].upper(),
                      "opposite": opposite, "snapshot": Json(item), "deadline": deadline}
            saved = _exec(conn, """
                WITH stamp AS MATERIALIZED (SELECT clock_timestamp() AS published),
                latest AS (
                    SELECT DISTINCT ON (o.side) o.side,o.price,o.line_value,o.captured_at
                    FROM odds_snapshots o CROSS JOIN stamp
                    WHERE o.event_id=%(event_id)s AND o.market_type=%(market_type)s
                      AND lower(o.book)=lower(%(book)s)
                      AND o.captured_at BETWEEN published-interval '90 minutes' AND published
                    ORDER BY o.side,o.captured_at DESC,o.id DESC
                )
                INSERT INTO recommended_slate_items
                    (slate_id,prediction_id,rank,event_id,selection,bet_price,bet_line,market_type,snapshot)
                SELECT %(slate)s,%(id)s,%(rank)s,%(event_id)s,%(selection)s,%(bet_price)s,%(bet_line)s,
                       %(market_type)s,%(snapshot)s::jsonb || jsonb_build_object(
                         'locked_at',published,'quote_captured_at',q.captured_at,
                         'first_qualifying_quote',(
                           SELECT jsonb_build_object('book',a.book,'line',a.line,'price',a.price,
                             'quote_at',a.quote_at,'observed_at',a.observed_at,'ev_cutoff',a.ev_cutoff)
                           FROM ncaam_ev_observations a WHERE a.event_id=%(event_id)s
                             AND a.model_version=%(model_version)s AND a.market=%(market_type)s
                             AND upper(a.side)=%(side)s AND a.cohort='qualified'
                             AND a.observed_at<=published ORDER BY a.observed_at LIMIT 1),
                         'opposite_price',opp.price,'opposite_captured_at',opp.captured_at,
                         'lock_quotes',jsonb_build_object(q.side,to_jsonb(q),opp.side,to_jsonb(opp)))
                FROM stamp JOIN latest q ON q.side=%(side)s JOIN latest opp ON opp.side=%(opposite)s
                JOIN events e ON e.id=%(event_id)s
                JOIN model_predictions prediction ON prediction.id=%(id)s
                  AND prediction.event_id=e.id AND prediction.model_version=%(model_version)s
                  AND prediction.analyzed_at AT TIME ZONE 'UTC' <= published
                WHERE published <= %(deadline)s AND e.start_time-interval '30 minutes'=%(deadline)s
                  AND q.price >= %(bet_price)s AND abs(opp.price)>=100
                  AND q.line_value IS NOT DISTINCT FROM %(bet_line)s
                  AND opp.line_value IS NOT DISTINCT FROM
                      (CASE WHEN %(market_type)s LIKE 'SPREAD%%' THEN -q.line_value ELSE q.line_value END)
                RETURNING event_id
            """, params).fetchone()
            if saved:
                free_ranks.pop(0)
                seen.add(item["event_id"])
                passes.pop(item["event_id"], None)
                newly_locked.append({
                    "rank": item.get("rank"),
                    "event_id": item.get("event_id"),
                    "selection": item.get("selection"),
                    "market_type": item.get("market_type"),
                    "bet_line": item.get("bet_line"),
                    "bet_price": item.get("bet_price"),
                    "book": item.get("book"),
                    "home_team": item.get("home_team"),
                    "away_team": item.get("away_team"),
                    "start_time": row["start_time"],
                    "edge": item.get("edge") if item.get("edge") is not None else (item.get("ev_per_unit") if item.get("ev_per_unit") is not None else item.get("ev")),
                    "win_prob": item.get("win_prob"),
                })
            else:
                pending.append(item)
                stale_holds[item["event_id"]] = "Waiting for a verified same-book pair before deadline"
        pending = pending[:len(free_ranks)]
        for rank, item in zip(free_ranks, pending):
            item["rank"] = rank
        provisional = pending
        board = {"model_version": version, "provisional": provisional, "passes": passes, "stale_holds": stale_holds, "updated_at": now.isoformat(),
                 "open": len(seen)<6 and any(r["start_time"]-timedelta(minutes=30)>now for r in rows)}
        _exec(conn,"UPDATE recommended_slates SET rolling_board=%s WHERE id=%s",(Json(board),slate_id))
        items = _slate_items(conn, slate_id)
        conn.commit()
        if newly_locked:
            try:
                from src.services.notification_service import notify_locked_picks
                notify_locked_picks(newly_locked)
            except Exception as exc:
                print(f"[NCAAM_PUBLISHER] Warning: pick-lock notification failed: {exc}")
        status = "rolling" if board["open"] else ("locked" if items else "no_eligible_picks")
        return {"status": status,
                "slate_id": slate_id, "items": items, **board}
