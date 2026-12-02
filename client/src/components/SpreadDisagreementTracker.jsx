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

function OfficialAgreement({ report }) {
  const { groups, excluded, tickets } = report;
  return <section className="space-y-3">
    <h3 className="text-lg font-semibold">Official v3 spreads at lock</h3>
    <p className="text-sm text-slate-300">Includes Top 6 tickets from each day’s official slate. Superseded tickets stay in release history. Agrees means Basement Line projected the official side to cover its locked DraftKings or FanDuel spread. ROI uses one unit per settled ticket at its locked price. CLV compares the locked spread with a fresh closing quote from the same book.</p>
    <Table title="Official v3 spread agreement at lock" headings={['Basement Line','W–L–P','Pending','Void','Win rate','Avg. CLV (pts)','Closes','ROI']}>
      {Object.entries(groups).map(([label, s]) => <tr key={label}>
        <th scope="row">{label}</th><td>{s.wins}–{s.losses}–{s.pushes}</td><td>{s.pending}</td><td>{s.voids}</td>
        <td>{pct(s.win_rate)}</td><td>{signed(s.mean_clv, 2)}</td><td>{s.closes}</td><td>{pct(s.roi)}</td>
      </tr>)}
    </Table>
    <p className="text-xs text-slate-400">Outside both groups · {excluded.no_opener} without a forecast at lock · {excluded.even} projected exactly on the spread · {excluded.invalid_ticket} incomplete locks</p>
    {tickets.length > 0 && <details><summary className="cursor-pointer">Official spread tickets ({tickets.length})</summary>
      <Table title="Official v3 spread tickets" headings={['Locked (ET)','Official pick','Book','Spread','Price','Basement Line on pick','Group','Grade','CLV (pts)']}>
        {tickets.map(t => <tr key={t.id}><td>{et.format(new Date(t.locked_at))}</td><td>{t.selection}</td><td>{t.book}</td>
          <td>{signed(t.line, 2)}</td><td>{signed(t.price, 0)}</td><td>{signed(t.opener_line, 2)}</td>
          <td>{t.group}</td><td>{t.outcome}</td><td>{signed(t.clv_points, 2)}</td></tr>)}
      </Table>
    </details>}
  </section>;
}

function SpreadStudy({ study }) {
  const [book, setBook] = useState('');
  const summary = book ? study.by_book[book] : study.summary;
  const tickets = study.tickets.filter(t => !book || t.book.toLowerCase() === book.toLowerCase());
  return <section className="space-y-3">
    <h3 className="text-lg font-semibold">Prospective spread test</h3>
    <p className="text-sm text-slate-300">Basement Line freezes before the first recorded DraftKings or FanDuel spread. Each row compares the same side, spread and price. V3 paper results grade every candidate in the group. Basement Line takes it only when its estimated probability beats the price, using a fixed 12-point margin standard deviation.</p>
    <label className="block text-sm">Study sportsbook <select value={book} onChange={e => setBook(e.target.value)} className="rounded bg-slate-800 p-2">
      <option value="">Both books</option><option>DraftKings</option><option>FanDuel</option>
    </select></label>
    <Table title="Prospective spread cohorts" headings={['V3 decision','Paper strategy','Games in group','Bets','W–L–P','Pending','Win rate','CLV (pts)','Closes','ROI','Brier score']}>
      {summary.map(s => <tr key={s.cohort+s.model}><td>{s.cohort}</td><td>{s.model}</td><td>{s.games}</td><td>{s.bets}</td>
        <td>{s.wins}–{s.losses}–{s.pushes}</td><td>{s.pending}</td><td>{pct(s.win_rate)}</td><td>{signed(s.clv,2)}</td><td>{s.closes}</td><td>{pct(s.roi)}</td><td>{s.brier == null ? '—' : s.brier.toFixed(3)}</td></tr>)}
    </Table>
    <p className="text-xs text-slate-400">EV-only misses fall within one percentage point of their cutoff. Both blocked groups must clear the remaining spread checks. Each group records the first eligible quote per game, book, side and v3 release. Lower Brier scores mean more accurate probabilities across all decided quotes in the group. Games can appear in multiple groups. ROI uses one unit per settled ticket.</p>
    {!!tickets.length && <details><summary>Matched quotes ({tickets.length})</summary>
      <Table title="Prospective spread observations" headings={['Observed (ET)','Matchup / side','Book','Spread','Price','Group','V3 probability','Basement probability','V3 EV','Cutoff']}>
        {tickets.map(t => <tr key={[t.event_id,t.book,t.side,t.cohort,t.v3_version].join('|')}>
          <td>{et.format(new Date(t.observed_at))}</td><td>{t.away_team} at {t.home_team} · {t.side}</td><td>{t.book}</td>
          <td>{signed(t.line,2)}</td><td>{signed(t.price,0)}</td><td>{t.cohort}</td><td>{pct(t.v3_prob)}</td>
          <td>{pct(t.opener_prob)}</td><td>{pct(t.ev)}</td><td>{pct(t.cutoff)}</td></tr>)}
      </Table>
    </details>}
  </section>;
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

    {failed && <p role="alert">Couldn’t refresh the spread tracker. <button className="underline" onClick={() => setAttempt(n => n + 1)}>Retry</button></p>}
    {!failed && !data && <p role="status">Loading spread tickets…</p>}
    {data && <>
      <h3 className="text-lg font-semibold">Full-board spread leans</h3>
      <p className="text-sm text-slate-300">One paper unit per game, book, model and release at the first paired quote. A lean exceeds the book’s no-vig probability. Estimated value also clears break-even at the offered price. The season blend grades the side favored by its projected spread.</p>
      {data.lean_performance?.length ? <Table title="Full-board spread lean results" headings={['Release','Book','Model','Verdict','W–L–P','Pending','Units','ROI']}>
        {data.lean_performance.map(s => <tr key={[s.version,s.book,s.model,s.category].join('|')}><td>{s.version}</td><td>{s.book}</td><td>{({ basement: 'Basement Line', season_blend: 'Season spread blend', v3: 'v3' })[s.model] ?? s.model}</td><td>{s.category}</td><td>{s.wins}–{s.losses}–{s.pushes}</td><td>{s.pending}</td><td>{signed(s.profit,2)}</td><td>{pct(s.roi)}</td></tr>)}
      </Table> : <p className="text-sm text-slate-400">No paired lean observations recorded yet.</p>}
      {data.official_agreement && <OfficialAgreement report={data.official_agreement} />}
      {data.spread_study && <SpreadStudy study={data.spread_study} />}
      <h3 className="text-lg font-semibold">Paper spread disagreements</h3>
    <p className="text-sm text-slate-300">NCAAM paper picks since tracking began. Each model risks one unit at the first recorded price where the two models took opposite sides at a sportsbook.</p>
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
