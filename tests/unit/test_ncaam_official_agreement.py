import pytest

from src.services.ncaam_official_agreement import summarize


def ticket(**changes):
    row = dict(prediction_id=1, selection="Home", book="DraftKings", side="HOME",
               bet_line=-3, bet_price=-120, opener_home=-4, locked_at="2026-12-01T14:00:00+00:00",
               outcome="WON", closing=dict(fresh=True, line=-3.5, quote_at="2026-12-01T15:00:00+00:00"))
    return {**row, **changes}


def test_groups_use_locked_side_price_and_available_closes():
    rows = [ticket(), ticket(outcome="PUSH", closing=None),
            ticket(side="AWAY", bet_line=3, outcome="LOST", closing=None),
            ticket(outcome=None), ticket(outcome="VOID", closing=None),
            ticket(opener_home=None), ticket(opener_home=-3), ticket(bet_price=0)]
    report = summarize(rows)
    agree, disagree = (report["groups"][k] for k in ("Agrees", "Disagrees"))
    assert agree["win_rate"] == 1 and agree["roi"] == pytest.approx((100/120)/2)
    assert agree["pending"] == agree["voids"] == 1
    assert agree["closes"] == 2 and agree["mean_clv"] == .5
    assert disagree["roi"] == -1 and disagree["mean_clv"] is None
    assert report["excluded"] == dict(no_opener=1, even=1, invalid_ticket=1)


def test_stale_or_prelock_quote_does_not_supply_clv():
    report = summarize([ticket(closing=dict(fresh=False, line=-5, quote_at="2026-12-01T15:00:00+00:00")),
                        ticket(closing=dict(fresh=True, line=-5, quote_at="2026-12-01T13:00:00+00:00"))])
    assert report["groups"]["Agrees"]["closes"] == 0
    assert report["groups"]["Disagrees"]["win_rate"] is None
