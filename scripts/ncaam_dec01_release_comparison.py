"""Read-only, paired release comparison for the Dec 1 slate; JSONL observations are append-only."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import threading
import types

from src import database as db
from src.utils.ncaam_slate import SLATE_CTE
from src.utils.ncaam_quotes import recent_retail_quote
from src.utils.model_performance import payout_per_unit

DAY = '2026-12-01'
ROOT = Path('data/research')
BEFORE = ROOT / 'ncaam_release_2026_12_01_old_fit.json'
FIT = ROOT / 'ncaam_release_2026_12_01_fit.json'
LOG = ROOT / 'ncaam_dec01_paired_forecasts.jsonl'
local = threading.local()
connect = db.get_db_connection


@contextmanager
def snapshot_connection(**kwargs):
    conn = getattr(local, 'conn', None)
    if conn is None:
        with connect(**kwargs) as conn:
            yield conn
    else:
        yield conn


def parsed(t):
    return datetime.fromisoformat(str(t))


def prices(quotes, at):
    return {f"{q['book'].lower()}|{q['market_type']}|{q['side'].upper()}":
            [float(q['line_value']) if q['line_value'] is not None else None, int(q['price'])]
            for q in quotes if recent_retail_quote(q,at) and abs(q.get('price') or 0)>=100
            and q['market_type'] in ('SPREAD','TOTAL','MONEYLINE','SPREAD_1H','TOTAL_1H')}


def merge_archive(local_rows):
    # Dedicated experiment ledger. Only these two research tables accept writes.
    from psycopg2.extras import Json, execute_values
    with connect(dedicated=True) as conn:
        db._exec(conn, '''CREATE TABLE IF NOT EXISTS ncaam_dec01_release_observations (
            event_id text NOT NULL, observed_at timestamptz NOT NULL, payload jsonb NOT NULL,
            PRIMARY KEY(event_id,observed_at))''')
        if local_rows:
            with conn.cursor() as cur:
                execute_values(cur, 'INSERT INTO ncaam_dec01_release_observations VALUES %s ON CONFLICT DO NOTHING',
                    [(r['event'],r['at'],Json(r)) for r in local_rows])
        rows=db._exec(conn,'SELECT payload FROM ncaam_dec01_release_observations ORDER BY observed_at,event_id').fetchall()
        conn.commit()
        return [r[0] for r in rows]


def capture(near=False):
    # Import model dependencies after installing the thread-local transaction scope.
    db.get_db_connection = snapshot_connection
    from src.models.ncaam_market_first_model_v2 import NCAAMMarketFirstModelV2 as Model
    old_injury = types.ModuleType('legacy_injury')
    source = subprocess.check_output(['git','show','55b66fa3:src/services/injury_service.py'],text=True)
    exec(compile(source,'legacy_injury','exec'),old_injury.__dict__)
    old_injury.get_latest_action_injuries = lambda eid: db.get_latest_action_injuries(eid)[:25]
    old_fit = json.loads(BEFORE.read_text())
    new_fit = json.loads(FIT.read_text())
    with connect() as conn:
        games = db._exec(conn,SLATE_CTE + """SELECT * FROM dedup_events WHERE start_time>now()+interval '30 minutes'
            AND (NOT %s OR start_time<now()+interval '120 minutes') ORDER BY start_time,id""",(DAY,DAY,near)).fetchall()
    def score(row):
        game = dict(row)
        with connect(dedicated=True) as conn:
            conn.set_session(readonly=True,isolation_level='REPEATABLE READ')
            local.conn=conn
            try:
                at=db._exec(conn,'SELECT transaction_timestamp()').fetchone()[0]
                o,n=Model(),Model()
                o.VERSION='3.0.3-dk-fd'
                o.injury_service=old_injury.InjuryService()
                o._adaptive_learning_cache=old_fit
                n._adaptive_learning_cache=new_fit
                quotes=n._get_all_recent_odds(game['id'])
                menu=prices(quotes,at)
                out=dict(event=game['id'],home=game['home_team'],away=game['away_team'],tip=str(game['start_time']),
                         at=str(at),menu=menu,decisions={})
                for model in (o,n):
                    model._get_all_recent_odds=lambda eid: [dict(q) for q in quotes]
                    res=model.analyze(game['id'],event_context=game.copy(),persist=False)
                    rec=next(iter(res.get('recommendations') or []),None)
                    reason=res.get('error') or res.get('block_reason') or res.get('headline')
                    if res.get('error') or not res.get('context_json') or not menu:
                        out['error']=reason or 'incomplete market or model'
                    if rec and rec.get('top6_eligible',True):
                        market=rec['bet_type'].upper()
                        side=str(rec['side']).upper()
                        quote=menu.get(f"{rec['book'].lower()}|{market}|{side}")
                        if not quote or rec.get('price')!=quote[1] or (market!='MONEYLINE' and rec.get('market_line')!=quote[0]):
                            out['error']='recommendation lacks exact paired quote'
                        out['decisions'][model.VERSION]=dict(book=rec['book'],market=market,side=side,
                            line=rec.get('market_line'),price=rec['price'],selection=rec['selection'])
                    else:
                        out['decisions'][model.VERSION]=None
                if datetime.now(timezone.utc)>game['start_time']-timedelta(minutes=30):
                    out['error']='comparison completed after lock'
                return out
            except Exception as exc:
                return dict(event=game['id'],tip=str(game['start_time']),at=str(at),error=str(exc))
            finally:
                local.conn=None
    with ThreadPoolExecutor(max_workers=6) as pool, LOG.open('a') as f:
        for row in pool.map(score,games):
            f.write(json.dumps(row,default=str)+'\n')
            f.flush()


def report(track=False):
    rows=[json.loads(s) for s in LOG.read_text().splitlines()] if LOG.exists() else []
    if track:
        rows=merge_archive(rows)
    with connect() as conn:
        games=db._exec(conn,SLATE_CTE+"""SELECT e.id,e.home_team,e.away_team,e.start_time,g.final,
          g.home_score,g.away_score,g.home_score_1h,g.away_score_1h,statement_timestamp() seen
          FROM dedup_events e LEFT JOIN game_results g ON g.event_id=e.id ORDER BY e.start_time,e.id""",(DAY,DAY)).fetchall()
        output=[]
        for game in games:
            eid=game['id']; lock=game['start_time']-timedelta(minutes=30); due=lock<=game['seen']
            row=max((r for r in rows if r['event']==eid and parsed(r['at'])<=lock),key=lambda r:r['at'],default={})
            item=dict(event=eid,matchup=f"{game['away_team']} at {game['home_team']}",lock=str(lock),due=due)
            output.append(item)
            if not row or row.get('error') or (due and lock-parsed(row['at'])>timedelta(minutes=90)):
                item['status']='unverified' if due else 'awaiting observation'
                continue
            if due:
                quotes=db._exec(conn,"""SELECT DISTINCT ON(lower(book),market_type,side) book,market_type,side,line_value,price,captured_at
                    FROM odds_snapshots WHERE event_id=%s AND lower(book) in ('draftkings','fanduel')
                    AND captured_at<=%s AND captured_at >= %s-interval '90 minutes'
                    ORDER BY lower(book),market_type,side,captured_at DESC,id DESC""",(eid,lock,lock)).fetchall()
                if prices(quotes,lock)!=row['menu']:
                    item['status']='unverified: quote menu changed'
                    continue
            a,b=[row['decisions'][v] for v in ('3.0.3-dk-fd','3.0.4-dk-fd')]
            item.update(old=a,new=b,status='pass' if not a and not b else 'added' if not a else 'removed' if not b else
                        'opposite' if a['market']==b['market'] and a['side']!=b['side'] else 'unchanged' if a==b else 'repriced' if a['market']==b['market'] else 'different markets')
            if not due or not game['final']:continue
            for version,t in [('old',a),('new',b)]:
                if not t:continue
                suffix='_1h' if t['market'].endswith('_1H') else ''
                h,w=game['home_score'+suffix],game['away_score'+suffix]
                if h is None or w is None:continue
                margin=(h+w-t['line'])*(1 if t['side']=='OVER' else -1) if t['market'].startswith('TOTAL') else (
                    (h-w)*(1 if t['side']=='HOME' else -1)+(t['line'] if t['market'].startswith('SPREAD') else 0))
                item[version+'_profit']=payout_per_unit(t['price']) if margin>0 else -1 if margin<0 else 0
    stats={}
    for category in ('added','removed','opposite','repriced'):
        stats[category]={}
        for side in ('old','new'):
            tickets=[r for r in output if r['due'] and (r['status']==category or (r['status']=='different markets' and (category,side) in (('removed','old'),('added','new')))) and r[side]]
            pnl=[r[side+'_profit'] for r in tickets if side+'_profit' in r]
            w,l=sum(x>0 for x in pnl),sum(x<0 for x in pnl)
            stats[category][side]=dict(wins=w,losses=l,pushes=len(pnl)-w-l,pending=len(tickets)-len(pnl),
               units=sum(pnl),win_rate=w/(w+l) if w+l else None,roi=sum(pnl)/len(pnl) if pnl else None)
    result=dict(as_of=str(games[0]['seen']) if games else None,games=output,groups=stats)
    Path('NCAAM Dec 1 release lock comparison.json').write_text(json.dumps(result,indent=2))
    if track:
        from psycopg2.extras import Json
        with connect(dedicated=True) as conn:
            db._exec(conn,'CREATE TABLE IF NOT EXISTS ncaam_dec01_release_reports (as_of timestamptz PRIMARY KEY, payload jsonb NOT NULL)')
            db._exec(conn,'INSERT INTO ncaam_dec01_release_reports VALUES (%s,%s) ON CONFLICT DO NOTHING',
                     (result['as_of'],Json(result)))
            conn.commit()
    print(Counter((r['due'],r['status']) for r in output))


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--capture',action='store_true')
    cli.add_argument('--near-lock',action='store_true')
    cli.add_argument('--track',action='store_true')
    args=cli.parse_args()
    if args.capture:capture(args.near_lock)
    report(args.track)
