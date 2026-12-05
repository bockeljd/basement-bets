"""Compare recorded NCAAM wagers with their published sportsbook prices."""
from collections import defaultdict

from src.utils.model_performance import normalize_market_type, normalize_sport


def _text(value):
    return " ".join(str(value or "").lower().split())


def match_locked_prices(bets, tickets):
    by_id = defaultdict(list)
    by_terms = defaultdict(list)
    for t in tickets:
        terms = (_text(t["matchup"]), _text(t["selection"]), t["market"])
        by_id[t["ticket_id"], terms].append(t)
        by_terms[t["day"], _text(t["book"]), terms].append(t)
    for b in bets:
        if b.get("is_live") or normalize_sport(b.get("sport")) != "NCAAM":
            continue
        raw_market = _text(b.get("bet_type")).replace("over / under", "total").replace("over/under", "total")
        market = normalize_market_type(raw_market)
        day = str(b.get("date_et") or b.get("date") or "")[:10]
        for game in (b.get("description"), b.get("event_text")):
            terms = (_text(game), _text(b.get("selection")), market)
            ref = b.get("model_ticket_id")
            candidates = by_id.get((ref, terms), []) if ref else by_terms.get((day, _text(b.get("provider")), terms), [])
            if len(candidates) == 1:
                t = candidates[0]
                b.update(locked_odds=t["price"], locked_book=t["book"])
                break


def with_locked_prices(bets):
    from src.database import _exec, get_db_connection
    bets = [dict(b) for b in bets]
    eligible = [b for b in bets if normalize_sport(b.get("sport")) == "NCAAM" and not b.get("is_live")]
    if not eligible:
        return bets
    dates = list({str(b.get("date_et") or b.get("date") or "")[:10] for b in eligible})
    ids = [b["model_ticket_id"] for b in eligible if b.get("model_ticket_id")]
    with get_db_connection() as conn:
        tickets = _exec(conn, """
        SELECT i.prediction_id AS ticket_id, s.date_et AS day, e.away_team||' @ '||e.home_team AS matchup,
               i.selection, i.market_type AS market, i.bet_price AS price, i.snapshot->>'book' AS book
        FROM recommended_slate_items i JOIN recommended_slates s ON s.id=i.slate_id
        JOIN events e ON e.id=i.event_id
        WHERE s.league='NCAAM' AND s.source IN ('cached','superseded')
          AND (s.date_et=ANY(%s) OR i.prediction_id=ANY(%s))
          AND (i.snapshot->>'locked_at')::timestamptz < e.start_time AND abs(i.bet_price)>=100
        UNION ALL
        SELECT p.id,p.date_et,legs.matchup,legs.selection,'PARLAY',p.american_odds,p.parlay_json::jsonb->>'parlay_book'
        FROM recommended_parlays p
        JOIN events a ON a.id=p.event_id_1 JOIN events b ON b.id=p.event_id_2
        CROSS JOIN LATERAL (
            SELECT string_agg(l->>'matchup',' + ' ORDER BY n) AS matchup,
                   string_agg(l->>'team_pick',' + ' ORDER BY n) AS selection
            FROM jsonb_array_elements(p.parlay_json::jsonb->'legs') WITH ORDINALITY AS leg(l,n)
        ) legs
        WHERE p.league='NCAAM' AND p.kind IN ('ML2', 'VALUE2', 'ML3') AND (p.date_et=ANY(%s) OR p.id=ANY(%s))
          AND p.locked_at IS NOT NULL AND greatest(p.locked_at,p.created_at)<=least(a.start_time,b.start_time)-interval '30 minutes'
    """, (dates, ids, dates, ids)).fetchall()
    match_locked_prices(eligible, tickets)
    return bets
