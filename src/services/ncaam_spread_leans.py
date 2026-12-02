"""Prospective DK/FD paper observations for the full board, including passes."""
from collections import defaultdict
from statistics import NormalDist

from psycopg2.extras import Json

from src.database import _exec, get_db_connection
from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.services.ncaam_spread_study import OPENER_SD
from src.services.ncaam_independent_opener import season_spread_forecast
from src.utils.model_performance import payout_per_unit

TABLE = """CREATE TABLE IF NOT EXISTS ncaam_spread_leans (
    event_id text NOT NULL, book text NOT NULL, version text NOT NULL,
    forecast_at timestamptz NOT NULL, quote_at timestamptz NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT statement_timestamp(), sides jsonb NOT NULL,
    PRIMARY KEY(event_id,book,version,forecast_at,quote_at))"""

# Latest quotes first, then validate the pair. Never substitute an older price.
CANDIDATES = """
SELECT statement_timestamp() seen,e.id event_id,d.model_version version,d.computed_at forecast_at,e.start_time,
       (d.context_json->>'mu_spread_power')::float8 fair,
       (d.context_json->>'sigma_spread')::float8 sigma,
       o.captured_at opener_at,(o.forecast->>'spread_home')::float8 opener,
       b.book,h.line_value home_line,h.price home_price,a.price away_price,h.captured_at quote_at
FROM daily_top_picks d JOIN events e ON e.id=d.event_id
CROSS JOIN (VALUES ('DraftKings'),('FanDuel')) b(book)
LEFT JOIN ncaam_independent_openers o ON o.event_id=e.id
 AND NOT EXISTS (SELECT 1 FROM odds_snapshots prev WHERE prev.event_id=e.id
     AND prev.market_type='SPREAD' AND lower(prev.book) IN ('draftkings','fanduel')
     AND prev.captured_at<=o.captured_at)
CROSS JOIN LATERAL (SELECT line_value,price,captured_at FROM odds_snapshots
 WHERE event_id=e.id AND lower(book)=lower(b.book) AND market_type='SPREAD'
 AND side='HOME' AND captured_at<=statement_timestamp() ORDER BY captured_at DESC,id DESC LIMIT 1) h
CROSS JOIN LATERAL (SELECT line_value,price,captured_at FROM odds_snapshots
 WHERE event_id=e.id AND lower(book)=lower(b.book) AND market_type='SPREAD'
 AND side='AWAY' AND captured_at<=statement_timestamp() ORDER BY captured_at DESC,id DESC LIMIT 1) a
WHERE d.model_version=%s AND e.league='NCAAM'
 AND d.date_et=(e.start_time AT TIME ZONE 'America/New_York')::date
 AND d.computed_at BETWEEN statement_timestamp()-interval '90 minutes' AND statement_timestamp()
 AND e.start_time BETWEEN statement_timestamp()+interval '30 minutes' AND statement_timestamp()+interval '48 hours'
 AND d.context_json->>'line_at_prediction_spread_home' IS NOT NULL
 AND h.captured_at=a.captured_at AND h.line_value=-a.line_value
 AND h.captured_at>=statement_timestamp()-interval '90 minutes'
 AND abs(h.price)>=100 AND abs(a.price)>=100
"""


def sides_for(r, model):
    line = float(r['home_line'])
    raw = NormalDist(r['fair'], r['sigma']).cdf(line)
    early = r['start_time'].month in (11, 12)
    prices = (r['home_price'], r['away_price'])
    breaks = [1 / (1 + payout_per_unit(price)) for price in prices]
    result = []
    blend = season_spread_forecast(r['fair'], r['opener']) if r['opener'] is not None else None
    for i, side in enumerate(('HOME', 'AWAY')):
        handicap = line if i == 0 else -line
        prob = model._calibrate_win_prob(raw if i == 0 else 1-raw, is_early_season=early)
        opener = r['opener']
        basement = None if opener is None else NormalDist(opener if i == 0 else -opener, OPENER_SD).cdf(handicap)
        result.append(dict(side=side, line=handicap, price=prices[i], break_even=breaks[i],
                           market=breaks[i]/sum(breaks), v3=prob, basement=basement,
                           season_blend_home=blend,
                           opener_at=r['opener_at'].isoformat() if basement is not None else None))
    return result


def capture():
    model = NCAAMMarketFirstModelV2()
    with get_db_connection() as conn:
        _exec(conn, TABLE)
        saved = 0
        # One statement snapshot for quotes, forecasts, and observation time.
        for r in _exec(conn, CANDIDATES,
                       (model.VERSION,)).fetchall():
            if r['fair'] is None or not r['sigma'] or r['sigma'] <= 0:
                continue
            saved += _exec(conn, """INSERT INTO ncaam_spread_leans
                (event_id,book,version,forecast_at,quote_at,observed_at,sides)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (r['event_id'],r['book'],r['version'],r['forecast_at'],r['quote_at'],r['seen'],
                 Json(sides_for(r, model)))).rowcount
        conn.commit()
    return saved


def report(conn, day=None):
    if not _exec(conn, "SELECT to_regclass('ncaam_spread_leans')").fetchone()[0]:
        return []
    # A model can first appear after earlier snapshots (e.g. a newly released blend).
    # Choose its first observed forecast before grading, even when that forecast passes.
    if not day:
        rows = _exec(conn, """SELECT DISTINCT ON(t.event_id,t.book,t.version,m.name)
                t.*,m.name tracked_model,g.home_score,g.away_score,g.final
            FROM ncaam_spread_leans t
            CROSS JOIN (VALUES ('v3','v3'), ('basement','basement'),
                               ('season_blend','season_blend_home')) m(name,field)
            LEFT JOIN game_results g ON g.event_id=t.event_id
            WHERE (t.sides->0->>m.field) IS NOT NULL
            ORDER BY t.event_id,t.book,t.version,m.name,t.observed_at,t.quote_at,t.forecast_at""").fetchall()
        return summarize(rows)
    rows = _exec(conn, """SELECT DISTINCT ON(t.event_id,t.book)
            t.*,e.start_time,g.home_score,g.away_score,g.final
            FROM ncaam_spread_leans t JOIN events e ON e.id=t.event_id
            LEFT JOIN game_results g ON g.event_id=e.id
            WHERE (e.start_time AT TIME ZONE 'America/New_York')::date=%s::date
            ORDER BY t.event_id,t.book,t.observed_at DESC,t.quote_at DESC,t.forecast_at DESC""",(day,)).fetchall()
    return [dict(row) for row in rows]


def summarize(rows):
    groups = defaultdict(lambda: dict(wins=0, losses=0, pushes=0, pending=0, profit=0.0))
    for r in rows:
        selections = []
        for model in ('v3','basement'):
            # One preferred side at the posted prices, ranked by expected return.
            # v3 independently calibrates each side. Normalize only to identify
            # direction relative to the no-vig market. Grade its quoted cover
            # probability against break-even without changing v3.
            total = sum(s[model] or 0 for s in r['sides'])
            candidates = [s for s in r['sides'] if total and s[model] is not None
                          and s[model] / total > s['market'] + 1e-12]
            if not candidates:
                continue
            s = max(candidates, key=lambda s:s[model]/s['break_even'])
            category = 'Estimated value' if s[model]>s['break_even'] else 'Lean only'
            selections.append((model, category, s))
        for side in r['sides']:
            fair = side.get('season_blend_home')
            if fair is None:
                continue
            side_fair = fair if side['side'] == 'HOME' else -fair
            if side['line'] > side_fair:
                selections.append(('season_blend', 'Directional lean', side))
        for model, category, s in selections:
            if r.get('tracked_model') and r['tracked_model'] != model:
                continue
            stats = groups[(r['version'],r['book'],model,category)]
            if not r['final'] or r['home_score'] is None or r['away_score'] is None:
                stats['pending'] += 1
                continue
            margin = r['home_score']-r['away_score']
            cover = s['line'] + (margin if s['side']=='HOME' else -margin)
            stats['wins' if cover>0 else 'losses' if cover<0 else 'pushes'] += 1
            stats['profit'] += payout_per_unit(s['price']) if cover>0 else -1 if cover<0 else 0
    output = []
    for (version,book,model,category), stats in sorted(groups.items()):
        settled = stats['wins']+stats['losses']+stats['pushes']
        output.append(dict(version=version,book=book,model=model,category=category,**stats,
                           roi=stats['profit']/settled if settled else None))
    return output


if __name__ == '__main__':
    print('New DK/FD paper pairs:', capture())
