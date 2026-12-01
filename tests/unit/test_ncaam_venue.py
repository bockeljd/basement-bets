from datetime import datetime, timezone

import pytest

from src.utils.team_matcher import TeamMatcher
from src.utils.ncaam_venue import venue_matches


@pytest.mark.parametrize('listed,espn', [
    ('Albany Great Danes','UAlbany Great Danes'),
    ('Nicholls State Colonels','Nicholls Colonels'),
    ('Seattle Redhawks','Seattle U Redhawks'),
    ('Grand Canyon Antelopes','Grand Canyon Lopes'),
    ('Long Beach State 49ers','Long Beach State Beach'),
])
def test_venue_matches_espn_alias_and_neutral_reversal(listed, espn):
    tip = datetime(2026,11,25,tzinfo=timezone.utc)
    row = dict(home_team=listed,away_team='Vermont Catamounts',start_time=tip)
    m = TeamMatcher()
    assert venue_matches(row,tip,espn,row['away_team'],False,m)
    assert venue_matches(row,tip,row['away_team'],espn,True,m)
    assert not venue_matches(row,tip,row['away_team'],espn,False,m)
    assert not venue_matches(row,tip.replace(day=26),espn,row['away_team'],True,m)
