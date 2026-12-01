import pytest

from src.services.ncaam_spread_disagreements import score_tickets


@pytest.mark.parametrize("margin,final,grades", [(5,True,["loss","win"]), (4,True,["push","push"]),
                                                (0,False,["pending","pending"])])
def test_opposite_sides_are_graded_at_entry(margin, final, grades):
    rows = [dict(home_line=-4,opener_spread=-3,v3_spread=-5,book="FanDuel",
                 home_team="Home",away_team="Away",home_price=-110,away_price=105,
                 home_score=70+margin,away_score=70,final=final,close_home_line=-5 if final else None)]
    out = score_tickets(rows)
    assert [t["result"] for t in out["tickets"]] == grades
    assert [t["clv_points"] for t in out["tickets"]] == ([-1,1] if final else [None,None])
    if final and margin==5:
        assert out["summary"][1]["roi"] == pytest.approx(100/110)
    if not final:
        assert all(s["roi"] is None for s in out["summary"])
