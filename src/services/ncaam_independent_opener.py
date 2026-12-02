"""Market-independent NCAAM score projection. All efficiencies are per 100 possessions."""
from math import isfinite
from statistics import mean

# Frozen November training split, reproduced by backtest_ncaam_spread_blend.
SEASON_SPREAD_OPENER_WEIGHT = 0.3587567522883192


def season_spread_forecast(v3, opener, weight=SEASON_SPREAD_OPENER_WEIGHT):
    """Directional paper forecast in home-handicap points."""
    return v3 + weight * (opener - v3)


def project(home, away, league_efficiency, league_pace, neutral_site):
    if not home or not away:
        return None
    values = [r.get(k) for r in (home, away) for k in ("adj_off", "adj_def", "adj_tempo")]
    if any(v is None or not isfinite(v) or v <= 0 for v in (*values, league_efficiency, league_pace)):
        return None
    # Multiplicative matchup adjustment relative to an average Division I opponent.
    pace = home["adj_tempo"] * away["adj_tempo"] / league_pace
    home_points = pace * home["adj_off"] * away["adj_def"] / (100 * league_efficiency)
    away_points = pace * away["adj_off"] * home["adj_def"] / (100 * league_efficiency)
    venue_shift = 0.0 if neutral_site else 1.6
    home_points += venue_shift
    away_points -= venue_shift
    return dict(home_score=round(home_points, 2), away_score=round(away_points, 2),
                spread_home=round(away_points-home_points, 2), total=round(home_points+away_points, 2),
                possessions=round(pace, 2))


def league_baselines(ratings):
    valid = [r for r in ratings if all(r.get(k) is not None and isfinite(r[k]) and r[k] > 0
                                       for k in ("adj_off", "adj_def", "adj_tempo"))]
    if len(valid) < 50:
        return None
    return mean((r["adj_off"] + r["adj_def"]) / 2 for r in valid), mean(r["adj_tempo"] for r in valid)
