from src.services.actual_bet_prices import match_locked_prices


def test_taken_price_is_preserved_and_ambiguous_historical_prices_are_excluded():
    ticket = dict(ticket_id="p", day="2026-12-02", matchup="A @ B", selection="A +3.5",
                  market="SPREAD", book="DraftKings", price=-105)
    bet = dict(description="A @ B", selection="A +3.5", bet_type="Spread", provider="DraftKings",
               odds=-115, sport="NCAAM", date="2026-12-02")
    rows = [bet.copy(), dict(bet, model_ticket_id="p", provider="FanDuel"), dict(bet, selection="A +2.5"),
            dict(bet, is_live=True), dict(bet, bet_type="1H Spread")]
    match_locked_prices(rows, [ticket, dict(ticket, ticket_id="older", price=-106)])
    assert [b.get("locked_odds") for b in rows] == [None, -105, None, None, None]
    match_locked_prices([rows[0]], [ticket])
    assert (rows[0]["odds"], rows[0]["locked_odds"]) == (-115, -105)
