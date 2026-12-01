"""Classify official spread tickets against the independent opener available at lock."""
from datetime import datetime

from src.database import _exec


def agreement_report(conn, official_slates, day=None):
    rows = _exec(conn, f"""
        SELECT i.prediction_id,i.selection,i.bet_line,i.bet_price,
               i.snapshot->>'book' AS book,upper(i.snapshot->>'side') AS side,
               i.snapshot->>'locked_at' AS locked_at,p.outcome,
               (o.forecast->>'spread_home')::numeric AS opener_home,
               i.snapshot->'close_quotes'->'sides'->upper(i.snapshot->>'side') AS closing
        FROM {official_slates} s JOIN recommended_slate_items i ON i.slate_id=s.id
        LEFT JOIN model_predictions p ON p.id=i.prediction_id
        LEFT JOIN ncaam_independent_openers o ON o.event_id=i.event_id
          AND o.captured_at <= (i.snapshot->>'locked_at')::timestamptz
        WHERE i.rank BETWEEN 1 AND 6 AND i.market_type='SPREAD' AND i.snapshot->>'model_version' LIKE '3.%%'
          AND lower(i.snapshot->>'book') IN ('draftkings','fanduel')
          AND (%s::date IS NULL OR s.date_et=%s::text)
        ORDER BY i.snapshot->>'locked_at' DESC
    """, (day,day)).fetchall()
    return summarize(rows)


def summarize(rows):
    groups = {label: dict(wins=0, losses=0, pushes=0, pending=0, voids=0, profit=0.0, closes=0, clv_sum=0.0)
              for label in ("Agrees", "Disagrees")}
    excluded = dict(no_opener=0, even=0, invalid_ticket=0)
    tickets = []
    for r in rows:
        line, price, side = r["bet_line"], r["bet_price"], r["side"]
        if line is None or price is None or abs(price)<100 or side not in ("HOME","AWAY") or not r["locked_at"]:
            excluded["invalid_ticket"] += 1
            continue
        price = float(price)
        if r["opener_home"] is None:
            excluded["no_opener"] += 1
            continue
        fair = float(r["opener_home"]) * (1 if side=="HOME" else -1)
        edge = float(line) - fair
        if edge == 0:
            excluded["even"] += 1
            continue
        group = "Agrees" if edge > 0 else "Disagrees"
        stats = groups[group]
        outcome = (r["outcome"] or "PENDING").upper()
        grade = {"WON":"wins","WIN":"wins","LOST":"losses","LOSS":"losses","PUSH":"pushes","VOID":"voids"}.get(outcome,"pending")
        stats[grade] += 1
        if grade == "wins":
            stats["profit"] += 100/-price if price < 0 else price/100
        elif grade == "losses":
            stats["profit"] -= 1
        close = r["closing"] or {}
        clv = None
        if close.get("fresh") and close.get("line") is not None and close.get("quote_at"):
            if datetime.fromisoformat(close["quote_at"]) > datetime.fromisoformat(r["locked_at"]):
                clv = float(line) - float(close["line"])
                stats["closes"] += 1
                stats["clv_sum"] += clv
        tickets.append(dict(id=r["prediction_id"],selection=r["selection"],book=r["book"],locked_at=r["locked_at"],
                            line=line,price=price,opener_line=fair,group=group,outcome=outcome,clv_points=clv))
    for stats in groups.values():
        decisions = stats["wins"] + stats["losses"]
        settled = decisions + stats["pushes"]
        stats["win_rate"] = stats["wins"]/decisions if decisions else None
        stats["roi"] = stats["profit"]/settled if settled else None
        stats["mean_clv"] = stats["clv_sum"]/stats["closes"] if stats["closes"] else None
    return dict(groups=groups,excluded=excluded,tickets=tickets)
