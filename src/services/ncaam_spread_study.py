"""Prospective same-ticket comparison. Only the scheduled research worker writes entries."""
from collections import defaultdict
from datetime import datetime, timezone
from statistics import NormalDist

from src.database import _exec, get_db_connection
from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2
from src.utils.model_performance import has_top6_risk_flag
from src.utils.ncaam_quotes import recent_retail_quote

COHORTS = ("Qualifier", "EV-only miss", "Sharp-movement-only block")
# Fixed research assumption for translating an independent point forecast to probability.
OPENER_SD = 12.0

DDL = """CREATE TABLE IF NOT EXISTS ncaam_spread_study (
    event_id text NOT NULL, book text NOT NULL, side text NOT NULL, cohort text NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(), quote_at timestamptz NOT NULL,
    opener_at timestamptz NOT NULL, opener_version text NOT NULL, v3_version text NOT NULL,
    opener_home float8 NOT NULL, v3_home float8 NOT NULL, opener_prob float8 NOT NULL,
    v3_prob float8 NOT NULL, line float8 NOT NULL, price integer NOT NULL,
    ev float8 NOT NULL, cutoff float8, reason text,
    PRIMARY KEY(event_id,book,side,cohort,v3_version))"""


class StudyScored(Exception):
    """End the shadow analysis before official selection, news, or persistence."""


class SpreadStudy(NCAAMMarketFirstModelV2):
    def _passes_publish_gates(self, rec, market_line_home, torvik_ok):
        passed = super()._passes_publish_gates(rec, market_line_home, torvik_ok, study_skip=self.skip)
        self.last_candidate = dict(rec)
        return passed

    def _generate_recommendations(self, mu_s, sig_s, mu_t, sig_t, snap, event, **kwargs):
        now = datetime.now(timezone.utc)
        for q in snap.get('_raw_snaps', []):
            if q['market_type'] != 'SPREAD' or not recent_retail_quote(q, now):
                continue
            if q['side'] not in ('HOME', 'AWAY') or q['line_value'] is None or abs(q['price'] or 0) < 100:
                continue

            def evaluate(skip):
                self.skip = skip
                self.last_candidate = None
                return super(SpreadStudy, self)._generate_recommendations(
                    mu_s, sig_s, mu_t, sig_t, {**snap, '_best_spread_' + q['side'].lower(): q},
                    event, **kwargs, study_quote=q)

            passed = evaluate(None)
            candidate = self.last_candidate
            if candidate is None:
                continue
            reason = candidate.get('_publish_pass_reason') or ''
            cohort = "Other pass"
            if passed:
                cohort = COHORTS[2] if has_top6_risk_flag(passed[0]) else COHORTS[0]
            elif reason.startswith('EV ') and 'below required' in reason:
                passed = evaluate('ev')
                if passed and not has_top6_risk_flag(passed[0]) and 0 < passed[0]['ev_cutoff'] - passed[0]['ev'] <= 0.0100000001:
                    cohort = COHORTS[1]
            elif reason == 'Line moves against sharp sportsbooks':
                passed = evaluate('sharp')
                if passed:
                    cohort = COHORTS[2]
            result = passed[0] if passed else candidate
            home = q['side'] == 'HOME'
            fair = self.opener['spread_home'] * (1 if home else -1)
            self.entries.append(dict(
                book=q['book'], side=q['side'], cohort=cohort, quote_at=q['captured_at'],
                v3_home=mu_s, opener_prob=NormalDist().cdf((float(q['line_value'])-fair)/OPENER_SD),
                v3_prob=result['win_prob'], line=q['line_value'], price=q['price'],
                ev=result['ev'], cutoff=result.get('ev_cutoff'), reason=reason))
        raise StudyScored


def capture():
    with get_db_connection() as conn:
        _exec(conn, DDL)
        games = _exec(conn, """SELECT o.*, (o.forecast->>'spread_home')::float8 spread_home
            FROM ncaam_independent_openers o JOIN events e ON e.id=o.event_id
            WHERE e.start_time BETWEEN now()+interval '30 minutes' AND now()+interval '24 hours'
            AND NOT EXISTS (SELECT 1 FROM odds_snapshots q WHERE q.event_id=e.id
                AND q.market_type='SPREAD' AND lower(q.book) IN ('draftkings','fanduel')
                AND q.captured_at<=o.captured_at)
            AND EXISTS (SELECT 1 FROM odds_snapshots q WHERE q.event_id=e.id
                AND q.market_type='SPREAD' AND lower(q.book) IN ('draftkings','fanduel')
                AND q.captured_at BETWEEN now()-interval '90 minutes' AND now())
            ORDER BY e.start_time""").fetchall()
        conn.commit()
    model = SpreadStudy()
    try:
        model.prefetch_recent_odds([g['event_id'] for g in games])
    except Exception:
        pass
    saved = 0
    for game in games:
        model.opener, model.entries = game, []
        try:
            model.analyze(game['event_id'], persist=False)
        except StudyScored:
            pass
        with get_db_connection() as conn:
            for entry in model.entries:
                saved += _exec(conn, """INSERT INTO ncaam_spread_study
                    (event_id,book,side,cohort,quote_at,opener_at,opener_version,v3_version,
                     opener_home,v3_home,opener_prob,v3_prob,line,price,ev,cutoff,reason)
                    SELECT e.id,%(book)s,%(side)s,%(cohort)s,q.captured_at,%(captured_at)s,%(version)s,
                        %(v3_version)s,%(spread_home)s,%(v3_home)s,%(opener_prob)s,%(v3_prob)s,
                        q.line_value,q.price,%(ev)s,%(cutoff)s,%(reason)s
                    FROM events e CROSS JOIN LATERAL (SELECT captured_at,line_value,price FROM odds_snapshots
                        WHERE event_id=e.id AND market_type='SPREAD' AND side=%(side)s
                        AND lower(book)=lower(%(book)s) AND captured_at<=statement_timestamp()
                        ORDER BY captured_at DESC,id DESC LIMIT 1) q
                    WHERE e.id=%(event_id)s AND e.start_time>statement_timestamp()+interval '30 minutes'
                      AND q.captured_at=%(quote_at)s AND q.line_value=%(line)s AND q.price=%(price)s
                      AND q.captured_at>%(captured_at)s AND q.captured_at>=statement_timestamp()-interval '90 minutes'
                    ON CONFLICT DO NOTHING""", {**dict(game), **entry, 'v3_version':model.VERSION}).rowcount
            conn.commit()
    return {"eligible_games":len(games), "new_entries":saved}


def summarize(rows):
    groups = defaultdict(dict)
    for cohort in COHORTS:
        for name in ("v3 candidate", "Basement Line"):
            groups[cohort][name] = dict(games=set(), bets=0, wins=0, losses=0, pushes=0,
                                        closes=0, clv_sum=0., profit=0., squared_error=0., scored=0)
    for r in rows:
        for name, stats in groups[r['cohort']].items():
            stats['games'].add(r['event_id'])
            price = r['price']
            payout = 100/-price if price < 0 else price/100
            cover = None
            if r['final'] and r['home_score'] is not None and r['away_score'] is not None:
                margin = r['home_score'] - r['away_score']
                cover = (margin if r['side']=='HOME' else -margin) + r['line']
                if cover != 0:
                    probability = r['opener_prob'] if name == 'Basement Line' else r['v3_prob']
                    stats['squared_error'] += (probability - int(cover > 0)) ** 2
                    stats['scored'] += 1
            if name == 'Basement Line' and r['opener_prob'] * (1+payout) <= 1:
                continue
            stats['bets'] += 1
            if r['close_line'] is not None:
                stats['closes'] += 1
                stats['clv_sum'] += r['line'] - float(r['close_line'])
            if cover is not None:
                result = 'wins' if cover>0 else 'losses' if cover<0 else 'pushes'
                stats[result] += 1
                stats['profit'] += payout if cover>0 else -1 if cover<0 else 0
    output = []
    for cohort, models in groups.items():
        for name, s in models.items():
            decisions = s['wins'] + s['losses']
            settled = decisions + s['pushes']
            output.append(dict(cohort=cohort, model=name, games=len(s['games']), bets=s['bets'],
                               wins=s['wins'], losses=s['losses'], pushes=s['pushes'], pending=s['bets']-settled,
                               closes=s['closes'], win_rate=s['wins']/decisions if decisions else None,
                               clv=s['clv_sum']/s['closes'] if s['closes'] else None,
                               roi=s['profit']/settled if settled else None,
                               brier=s['squared_error']/s['scored'] if s['scored'] else None))
    return output


def report(conn, day=None):
    if not _exec(conn, "SELECT to_regclass('ncaam_spread_study')").fetchone()[0]:
        empty = summarize([])
        return dict(summary=empty, by_book={"DraftKings": empty, "FanDuel": empty}, tickets=[])
    rows = _exec(conn, """SELECT t.*,e.home_team,e.away_team,g.final,g.home_score,g.away_score,
            c.line_value close_line FROM ncaam_spread_study t JOIN events e ON e.id=t.event_id
            LEFT JOIN game_results g ON g.event_id=t.event_id
            LEFT JOIN LATERAL (SELECT line_value FROM odds_snapshots WHERE event_id=e.id
                AND market_type='SPREAD' AND side=t.side AND lower(book)=lower(t.book)
                AND captured_at>t.observed_at AND captured_at>=e.start_time-interval '30 minutes'
                AND captured_at<e.start_time AND e.start_time<=now() AND line_value IS NOT NULL
                AND abs(price)>=100 ORDER BY captured_at DESC,id DESC LIMIT 1) c ON true
            WHERE t.cohort=ANY(%s) AND (%s::date IS NULL OR
                (e.start_time AT TIME ZONE 'America/New_York')::date=%s::date)
            ORDER BY observed_at DESC""",(list(COHORTS),day,day)).fetchall()
    by_book = {book: summarize([r for r in rows if r['book'].lower() == book.lower()])
               for book in ("DraftKings", "FanDuel")}
    return dict(summary=summarize(rows), by_book=by_book, tickets=[dict(r) for r in rows])


if __name__ == '__main__':
    print(capture())
