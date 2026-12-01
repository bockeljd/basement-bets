import React, { useEffect, useState } from 'react';
import api from '../api/axios';

const et = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', month: 'short', day: 'numeric', year: 'numeric',
  hour: 'numeric', minute: '2-digit',
});
const signed = (n, digits) => n == null ? '—' : Number(n).toLocaleString('en-US', {
  signDisplay: 'exceptZero', maximumFractionDigits: digits,
});
const pct = n => n == null ? '—' : (Number(n) * 100).toFixed(1) + '%';

function Table({ title, headings, children }) {
  return <div className="overflow-x-auto rounded-xl border border-slate-700">
    <table aria-label={title} className="w-full text-left text-sm tabular-nums [&_td]:px-3 [&_td]:py-2 [&_th]:px-3 [&_th]:py-2">
      <thead className="bg-slate-900 text-xs text-slate-300"><tr>
        {headings.map(h => <th key={h} scope="col">{h}</th>)}
      </tr></thead>
      <tbody className="divide-y divide-slate-800">{children}</tbody>
    </table>
  </div>;
}

export default function SpreadDisagreementTracker({ refreshedAt }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [model, setModel] = useState('');
  const [book, setBook] = useState('');
  const [limit, setLimit] = useState(50);
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    api.get('/api/ncaam/spread-disagreements', { signal: controller.signal })
      .then(({data: report}) => { if (!controller.signal.aborted) setData(report); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [attempt, refreshedAt]);
  const matches = row => (!book || book === row.book) && (!model || model === row.model);
  const tickets = (data?.tickets || []).filter(matches).sort((a,b) => b.start_time.localeCompare(a.start_time));
  const summary = (data?.summary || []).filter(matches);
  return <section className="ui-card p-4 sm:p-6 space-y-4">
    <h2 className="text-xl font-bold">Basement Line vs v3 · Spread tracker</h2>
    <p className="text-sm text-slate-300">NCAAM paper picks since tracking began. Each model risks one unit at the first recorded price where the two models took opposite sides at a sportsbook.</p>
    {failed && <p role="alert">Couldn’t refresh the spread tracker. <button className="underline" onClick={() => setAttempt(n => n + 1)}>Retry</button></p>}
    {!failed && !data && <p role="status">Loading spread tickets…</p>}
    {data && <>
      <div className="flex flex-wrap gap-4 text-sm">
        <label>Model <select className="rounded bg-slate-800 p-2" value={model} onChange={e => { setModel(e.target.value); setLimit(50); }}>
          <option value="">All models</option><option>Basement Line</option><option>v3</option>
        </select></label>
        <label>Sportsbook <select className="rounded bg-slate-800 p-2" value={book} onChange={e => { setBook(e.target.value); setLimit(50); }}>
          <option value="">Both books</option><option>DraftKings</option><option>FanDuel</option>
        </select></label>
      </div>
      {tickets.length === 0 ? <p>No paper tickets match this selection.</p> : <>
        <Table title="Performance by model and sportsbook" headings={['Model','Sportsbook','W–L–P','Pending','Win rate','Avg. CLV (pts)','Closes','ROI']}>
          {summary.map(r => <tr key={r.model+r.book}><td>{r.model}</td><td>{r.book}</td><td>{r.win}–{r.loss}–{r.push}</td><td>{r.pending}</td><td>{pct(r.win_rate)}</td><td>{signed(r.mean_clv_points,2)}</td><td>{r.clv_count}</td><td>{pct(r.roi)}</td></tr>)}
        </Table>
        <p className="text-xs text-slate-400">Win rate excludes pushes. ROI uses settled stakes. Positive closing-line value (CLV) means the pick captured a better spread than the same book’s close. A dash means the metric is unavailable.</p>
        <h3 className="font-semibold">Paper tickets ({tickets.length})</h3>
        <Table title="Paper ticket ledger" headings={['Tip (ET) / matchup','Model','Sportsbook','Pick','Price','Grade','CLV (pts)','Profit (u)']}>
          {tickets.slice(0,limit).map(t => <tr key={[t.event_id,t.model,t.book].join('|')}>
            <td><div className="text-xs text-slate-400">{et.format(new Date(t.start_time))}</div>{t.away_team} at {t.home_team}</td>
            <td>{t.model}</td><td>{t.book}</td><td>{t.team} {signed(t.line,2)}</td><td>{signed(t.price,0)}</td>
            <td className="capitalize">{t.result}</td><td>{signed(t.clv_points,2)}</td><td>{signed(t.profit_units,2)}</td>
          </tr>)}
        </Table>
        {tickets.length > limit && <button className="btn-secondary" onClick={() => setLimit(n => n + 50)}>Show more tickets</button>}
      </>}
    </>}
  </section>;
}
