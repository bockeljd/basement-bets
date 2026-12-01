"""Prospective paper tickets for independent-opener / v3 spread disagreements."""
from src.database import _exec, get_db_connection


def capture_disagreements():
    with get_db_connection() as conn:
        _exec(conn, """CREATE TABLE IF NOT EXISTS ncaam_spread_disagreements (
            event_id text NOT NULL, book text NOT NULL, observed_at timestamptz NOT NULL,
            start_time timestamptz NOT NULL, home_team text NOT NULL, away_team text NOT NULL,
            opener_version text NOT NULL, v3_version text NOT NULL,
            opener_spread numeric NOT NULL, v3_spread numeric NOT NULL,
            home_line numeric NOT NULL, home_price integer NOT NULL, away_price integer NOT NULL,
            quote_at timestamptz NOT NULL, v3_at timestamptz NOT NULL,
            PRIMARY KEY(event_id,book))""")
        rows = _exec(conn, """WITH candidates AS (
            SELECT o.event_id,b.book,statement_timestamp() AS observed_at,e.start_time,
                   e.home_team,e.away_team,o.version AS opener_version,d.model_version AS v3_version,
                   (o.forecast->>'spread_home')::numeric AS opener_spread,
                   (d.context_json->>'fair_spread_home')::numeric AS v3_spread,
                   h.line_value AS home_line,h.price AS home_price,a.price AS away_price,
                   h.captured_at AS quote_at,d.computed_at AS v3_at
            FROM ncaam_independent_openers o JOIN events e ON e.id=o.event_id
            JOIN daily_top_picks d ON d.event_id=e.id AND d.date_et=(e.start_time AT TIME ZONE 'America/New_York')::date
            CROSS JOIN (VALUES ('DraftKings'),('FanDuel')) b(book)
            CROSS JOIN LATERAL (SELECT line_value,price,captured_at FROM odds_snapshots
                WHERE event_id=e.id AND lower(book)=lower(b.book) AND market_type='SPREAD' AND side='HOME'
                AND captured_at<=statement_timestamp() ORDER BY captured_at DESC,id DESC LIMIT 1) h
            CROSS JOIN LATERAL (SELECT line_value,price,captured_at FROM odds_snapshots
                WHERE event_id=e.id AND lower(book)=lower(b.book) AND market_type='SPREAD' AND side='AWAY'
                AND captured_at<=statement_timestamp() ORDER BY captured_at DESC,id DESC LIMIT 1) a
            WHERE d.model_version LIKE '3.%%' AND e.start_time>statement_timestamp()+interval '30 minutes'
              AND d.context_json->>'line_at_prediction_spread_home' IS NOT NULL
              AND d.computed_at BETWEEN statement_timestamp()-interval '90 minutes' AND statement_timestamp()
              AND h.captured_at>=statement_timestamp()-interval '90 minutes' AND h.captured_at=a.captured_at
              AND h.line_value=-a.line_value AND abs(h.price)>=100 AND abs(a.price)>=100
        ), opposite AS (
            SELECT * FROM candidates WHERE (opener_spread-home_line)*(v3_spread-home_line)<0
        ), saved AS (
            INSERT INTO ncaam_spread_disagreements SELECT * FROM opposite
            ON CONFLICT(event_id,book) DO NOTHING
        ) SELECT * FROM opposite ORDER BY start_time,event_id,book""").fetchall()
        conn.commit()
        return [dict(r) for r in rows]


def score_tickets(rows):
    tickets = []
    summaries = {}
    for row in rows:
        for model, key in (("Basement Line", "opener_spread"), ("v3", "v3_spread")):
            home = row[key] < row["home_line"]
            line = float(row["home_line"]) * (1 if home else -1)
            price = row["home_price"] if home else row["away_price"]
            pnl = None
            result = "pending"
            if row["final"] and row["home_score"] is not None and row["away_score"] is not None:
                margin = (row["home_score"]-row["away_score"]) * (1 if home else -1) + line
                result = "win" if margin > 0 else "loss" if margin < 0 else "push"
                pnl = (100/-price if price < 0 else price/100) if margin > 0 else -1 if margin < 0 else 0
            close = row["close_home_line"]
            clv = None if close is None else line - float(close)*(1 if home else -1)
            tickets.append({**row, "model": model, "team": row["home_team"] if home else row["away_team"],
                            "line": line, "price": price, "result": result, "profit_units": pnl, "clv_points": clv})
            stats = summaries.setdefault((model,row["book"]), dict(win=0,loss=0,push=0,pending=0,profit_units=0,
                                                                    clv_count=0,clv_sum=0))
            stats[result] += 1
            stats["profit_units"] += pnl or 0
            if clv is not None:
                stats["clv_count"] += 1
                stats["clv_sum"] += clv
    summary = []
    for (model,book), s in summaries.items():
        decisions = s["win"]+s["loss"]
        settled = decisions+s["push"]
        summary.append(dict(model=model,book=book,**s,win_rate=s["win"]/decisions if decisions else None,
                            roi=s["profit_units"]/settled if settled else None,
                            mean_clv_points=s["clv_sum"]/s["clv_count"] if s["clv_count"] else None))
    return {"tickets": tickets, "summary": summary}


def report(day=None):
    with get_db_connection() as conn:
        rows = _exec(conn, """SELECT t.*,g.final,g.home_score,g.away_score,
            close.line_value AS close_home_line,close.captured_at AS close_at
            FROM ncaam_spread_disagreements t JOIN events e ON e.id=t.event_id
            LEFT JOIN game_results g ON g.event_id=t.event_id
            LEFT JOIN LATERAL (SELECT line_value,captured_at FROM odds_snapshots
                WHERE event_id=t.event_id AND market_type='SPREAD' AND side='HOME'
                AND lower(book)=lower(t.book) AND captured_at>t.observed_at
                AND captured_at>=e.start_time-interval '30 minutes' AND captured_at<e.start_time
                AND e.start_time<=statement_timestamp()
                ORDER BY captured_at DESC,id DESC LIMIT 1) close ON true
            WHERE (%s::date IS NULL OR (t.start_time AT TIME ZONE 'America/New_York')::date=%s::date)
            ORDER BY t.start_time,t.event_id,t.book""",(day,day)).fetchall()
    return score_tickets([dict(row) for row in rows])
