from src.services.ncaam_independent_opener import project


def test_equal_teams_venue_and_missing_inputs():
    team = dict(adj_off=110, adj_def=110, adj_tempo=70)
    neutral = project(team, team, 110, 70, True)
    home = project(team, team, 110, 70, False)
    assert neutral["possessions"] == 70
    assert neutral["total"] == home["total"] == 154
    assert neutral["spread_home"] == 0
    assert home["spread_home"] == -3.2
    assert project({}, team, 110, 70, False) is None
