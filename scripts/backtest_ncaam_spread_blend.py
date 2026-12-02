"""Replay the November spread blend with a chronological split and one stake per game."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean

from src.services.ncaam_independent_opener import season_spread_forecast
from src.utils.model_performance import payout_per_unit

ARCHIVE = Path(__file__).resolve().parents[1] / 'data/research/ncaam_spread_blend_nov2026.jsonl'
FREEZE = datetime(2026, 11, 24, 5, tzinfo=timezone.utc)


def evaluate(rows, weight):
    errors, profits, closes = [], [], []
    for row in rows:
        prediction = season_spread_forecast(row['v3'], row['opener'], weight)
        errors.append(abs(row['actual'] - prediction))
        line = row['home_line']
        if prediction == line:
            continue
        home = prediction < line
        cover = (line - row['actual']) * (1 if home else -1)
        payout = payout_per_unit(row['home_price'] if home else row['away_price'])
        profits.append(payout if cover > 0 else -1 if cover < 0 else 0)
        if row['closing_home_line'] is not None:
            closes.append((line - row['closing_home_line']) * (1 if home else -1))
    return dict(games=len(rows), mae=mean(errors), wins=sum(p > 0 for p in profits),
                losses=sum(p < 0 for p in profits), roi=mean(profits) if profits else None,
                clv=mean(closes) if closes else None, closes=len(closes))


def replay():
    by_game = {}
    for line in ARCHIVE.read_text().splitlines():
        row = json.loads(line)
        # Preselect DK when both books covered a game, independent of price or grade.
        if row['event'] not in by_game or row['book'] == 'DraftKings':
            by_game[row['event']] = row
    train = [r for r in by_game.values() if datetime.fromisoformat(r['tip']) < FREEZE - timedelta(days=1)]
    test = [r for r in by_game.values() if datetime.fromisoformat(r['forecast_at']) >= FREEZE]
    # Least squares fit between two forecasts, bounded to interpolation.
    gaps = [r['opener'] - r['v3'] for r in train]
    weight = sum(g * (r['actual'] - r['v3']) for g, r in zip(gaps, train)) / sum(g*g for g in gaps)
    weight = min(1., max(0., weight))
    models = {name: evaluate(test, w) for name, w in [('v3', 0), ('blend', weight), ('opener', 1)]}
    return dict(training_games=len(train), opener_weight=weight, models=models,
                market_mae=mean(abs(r['actual']-r['home_line']) for r in test))


if __name__ == '__main__':
    print(json.dumps(replay(), indent=2))
