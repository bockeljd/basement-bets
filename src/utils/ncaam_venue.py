"""Match an ESPN venue record to the listed teams, including neutral-court reversals."""
from datetime import datetime
from src.utils.ncaam_slate import normalize_ncaam_team_key

_VENUE_ALIASES = {
    'longbeachstate49ers': 'longbeachstatebeach',
    'grandcanyonantelopes': 'grandcanyonlopes',
}


def venue_matches(row, event_date, home, away, neutral, matcher):
    from src.services.injury_service import _team_names_match
    if not event_date or not row.get('start_time'):
        return False
    tip = datetime.fromisoformat(str(event_date).replace('Z','+00:00'))
    if abs((tip-row['start_time']).total_seconds()) > 12*3600:
        return False

    def same(a, b):
        ka, kb = map(normalize_ncaam_team_key, (a, b))
        return bool(ka and kb) and (
            _VENUE_ALIASES.get(ka,ka) == _VENUE_ALIASES.get(kb,kb) or _team_names_match(matcher,a,b)
        )

    return (same(row['home_team'],home) and same(row['away_team'],away)) or (
        neutral is True and same(row['away_team'],home) and same(row['home_team'],away)
    )
