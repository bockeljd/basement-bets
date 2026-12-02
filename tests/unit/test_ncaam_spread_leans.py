from datetime import datetime, timezone

import pytest

from src.services.ncaam_spread_leans import sides_for, summarize


class Identity:
    def _calibrate_win_prob(self, p, **kwargs):
        return p


def test_unequal_prices_and_opposite_sides():
    now = datetime.now(timezone.utc)
    row = dict(home_line=-3, fair=-4, sigma=10, start_time=now,
               home_price=-115, away_price=-105, opener=-2, opener_at=now)
    home, away = sides_for(row, Identity())
    assert home['break_even'] == pytest.approx(115/215)
    assert home['v3'] > home['break_even'] and away['basement'] > away['break_even']
    assert home['line'] == -away['line']
    test_game = dict(sides=[home, away], version='v3', book='FanDuel', final=True, home_score=73, away_score=69)
    grades = {s['model']:s for s in summarize([test_game])}
    assert grades['basement']['roi'] == -1
    assert grades['v3']['roi'] == pytest.approx(100/115)
    assert all(s['pushes'] == 1 and s['roi'] == 0 for s in summarize([{**test_game,'home_score':72}]))
    assert all(s['pending'] == 1 and s['roi'] is None for s in summarize([{**test_game,'final':False}]))
    row.update(opener=None, opener_at=None)
    assert all(s['basement'] is None for s in sides_for(row, Identity()))


def test_season_blend_freeze_and_tracker():
    from scripts.backtest_ncaam_spread_blend import replay
    from src.services.ncaam_independent_opener import SEASON_SPREAD_OPENER_WEIGHT

    assert replay()['opener_weight'] == pytest.approx(SEASON_SPREAD_OPENER_WEIGHT)
    now = datetime.now(timezone.utc)
    row = dict(home_line=-3, fair=-5, sigma=10, start_time=now,
               home_price=-112, away_price=-108, opener=-2, opener_at=now)
    sides = sides_for(row, Identity())
    game = dict(sides=sides, version='v3', book='DraftKings', final=True,
                home_score=80, away_score=76)
    blended = [r for r in summarize([game]) if r['model'] == 'season_blend']
    assert len(blended) == 1 and blended[0]['roi'] == pytest.approx(100/112)
    # Performance can select different first snapshots for each model.
    split_rows = [{**game, 'tracked_model': name} for name in ('v3','basement','season_blend')]
    assert summarize(split_rows) == summarize([game])
    for side in sides:
        side.pop('season_blend_home')  # Legacy snapshots have no blend.
    assert all(r['model'] != 'season_blend' for r in summarize([game]))
