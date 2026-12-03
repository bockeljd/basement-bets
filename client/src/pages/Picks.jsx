import React, { useEffect, useMemo, useRef, useState } from 'react';
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import api from '../api/axios';
import { computeRecordStats, computeRowProfitUnits, formatLineAndOdds, formatMarketLabel, formatMatchup,
  formatPickLabel, getEffectivePrice, getModelSeries, getPerformanceDay, getRawOutcome, matchesModelSeries,
  normalizeOutcome, performanceGroup, toEtDay } from '../utils/modelPerformance';
import { getCurrentNcaamSeasonShort } from '../utils/ncaamSeason';
import { computeParlayAnalytics } from '../utils/parlayPerformance';

const dollars = units => (units < 0 ? '−$' : '$') + Math.abs(units * 10).toFixed(2);
const tipTime = new Intl.DateTimeFormat('en-US', {timeZone:'America/New_York', hour:'numeric', minute:'2-digit'});
function tipLabel(r) {
  const tip = new Date(r.start_time);
  return r.start_time && Number.isFinite(tip.getTime()) ? tipTime.format(tip)+' ET' : '';
}
const moneyColor = value => value > 0 ? 'text-emerald-300' : value < 0 ? 'text-rose-300' : 'text-slate-200';
const outcomes = [
  ['wins','Won','bg-emerald-400'], ['losses','Lost','bg-rose-400'], ['pushes','Tied','bg-slate-400'],
  ['pending','Waiting','bg-sky-400'], ['voids','Void','bg-amber-400'],
];
const gradeLabel = { WON:'Won', LOST:'Lost', PUSH:'Tied', VOID:'Void' };
const gradeColor = { WON:'text-emerald-300', LOST:'text-rose-300', PUSH:'text-slate-300', VOID:'text-amber-300' };

function ResultsBar({stats}) {
  return <div className="flex h-3 overflow-hidden rounded-full bg-slate-800" aria-hidden="true">
    {outcomes.map(([k,,color]) => stats[k] > 0 &&
      <span key={k} className={color} style={{width: (100*stats[k]/stats.total)+'%'}} />)}
  </div>;
}

function SeasonRecord({ stats, stake }) {
  return <>
    <ResultsBar stats={stats}/>
    <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
      {outcomes.filter(([key]) => stats[key] || key === 'wins' || key === 'losses').map(([key,label,color]) =>
        <span key={key}><i className={'inline-block h-2 w-2 mr-1 rounded-full '+color}/>{stats[key]} {label.toLowerCase()}</span>)}
      <strong className={moneyColor(stats.profitUnits)}>{dollars(stats.profitUnits)} profit at $10 per {stake}</strong>
    </p>
  </>;
}

export default function Picks({ onAddBet }) {
  const season = getCurrentNcaamSeasonShort();
  const historyParams = { sport:'NCAAM', season, limit:20000, lookback_days:400 };
  const [history,setHistory] = useState([]);
  const [version,setVersion] = useState(null);
  const [updated,setUpdated] = useState(null);
  const [loading,setLoading] = useState(true);
  const [err,setErr] = useState(null);
  const [isGrading,setIsGrading] = useState(false);
  const [gradeMessage,setGradeMessage] = useState(null);
  const [extrasOpen,setExtrasOpen] = useState(false);
  const [parlays,setParlays] = useState(null);
  const currentParlays = useMemo(() => version && parlays
    ? computeParlayAnalytics(parlays, {modelVersion:version}) : null, [parlays, version]);
  const [parlayError,setParlayError] = useState(false);
  const [extras,setExtras] = useState(null);
  const [extrasError,setExtrasError] = useState(false);
  const [limit,setLimit] = useState(30);
  const historyRequest = useRef(0);
  const load = async ({ checkPending = true } = {}) => {
    const request = ++historyRequest.current;
    setLoading(true);
    setErr(null);

    try {
      const [res, build] = await Promise.all([
        api.get('/api/research/history', { params: historyParams }),
        api.get('/api/version'),
      ]);
      if (request !== historyRequest.current) return;
      if (!build.data?.ncaam_model_version) throw new Error('Could not identify the current model.');
      setVersion(build.data.ncaam_model_version);
      let rows = res.data || [];

      if (!Array.isArray(rows)) throw new Error('The history service returned an invalid response.');

      if (request !== historyRequest.current) return;
      setHistory(rows);

      // Auto-grade once per 15-minute cooldown if yesterday or finished today (>3.5h since tip) still has open picks
      try {
        const todayEtStr = toEtDay(new Date());
        const yesterdayEtStr = toEtDay(new Date(Date.now() - 86400000));
        const nowMs = Date.now();
        const needsGrade = (rows || []).some((h) => {
          const norm = normalizeOutcome(getRawOutcome(h));
          if (norm !== null) return false; // already WON/LOST/PUSH/VOID
          const day = getPerformanceDay(h);
          if (day === yesterdayEtStr) return true;
          if (day === todayEtStr && h.start_time) {
            const stMs = Date.parse(h.start_time);
            if (Number.isFinite(stMs) && nowMs - stMs > 3.5 * 3600 * 1000) return true;
          }
          return false;
        });

        const cooldownKey = 'grade_auto_attempt_ts';
        const lastAttemptMs = Number(sessionStorage.getItem(cooldownKey) || 0);
        if (checkPending && needsGrade && (!lastAttemptMs || nowMs - lastAttemptMs > 15 * 60 * 1000)) {
          sessionStorage.setItem(cooldownKey, String(nowMs));
          await api.post('/api/research/grade', null, {
            params: { backfill_pending: true, backfill_days: 7, max_grade_rows: 1000 },
          });

          const res2 = await api.get('/api/research/history', { params: historyParams });
          rows = res2.data || rows;
        }
      } catch (e) {
        // non-blocking
      }

      if (request !== historyRequest.current) return;
      setHistory(rows);
      setUpdated(new Date());
    } catch (e) {
      if (request !== historyRequest.current) return;
      setErr(e?.response?.data?.detail || e?.response?.data?.message || e?.message || 'Failed to load model performance');
    } finally {
      if (request === historyRequest.current) setLoading(false);
    }
  };

  useEffect(() => {
    load();
    return () => { historyRequest.current++; };
  }, []);

  const gradeNow = async () => {
    try {
      setIsGrading(true);
      setGradeMessage(null);
      setErr(null);
      try {
        sessionStorage.setItem('grade_auto_attempt_ts', String(Date.now()));
      } catch {
        // ignore storage errors
      }
      const res = await api.post('/api/research/grade', null, {
        params: {
          backfill_pending: true,
          backfill_days: 30,
          max_grade_rows: 5000,
        },
      });
      const data = res?.data || {};
      const gradedCount = Number(data.graded ?? data.graded_predictions ?? data.predictions_graded ?? 0);
      const checkedGames = Number(data.scores_ingested ?? data.ingested_games ?? data.games_checked ?? 0);
      setGradeMessage(
        `Checked ${checkedGames.toLocaleString()} final game scores and updated ${gradedCount.toLocaleString()} pending pick(s).`
      );
      await load();
    } catch (e) {
      setErr(e?.response?.data?.detail || e?.message || 'Could not update past pick results right now.');
    } finally {
      setIsGrading(false);
    }
  };

  useEffect(() => {
    if (!updated) return;
    let active = true;
    setParlayError(false);
    api.get('/api/ncaam/parlays/performance-report', { params: { days:400, season } })
      .then(({data}) => {
        if (!Array.isArray(data?.items)) throw new Error('Missing parlay history');
        if (active) setParlays(computeParlayAnalytics(data, { selectedSeason:season }));
      }).catch(() => { if (active) setParlayError(true); });
    return () => { active = false; };
  }, [updated, season]);

  useEffect(() => {
    if (!extrasOpen || !version) return;
    let active = true;
    setExtrasError(false);
    setExtras(null);
    api.get('/api/ncaam/spread-disagreements').then(({data}) => {
      if (active) setExtras((data.lean_performance || []).filter(r => matchesModelSeries(r.version, version) && r.model === 'season_blend'));
    }).catch(() => { if (active) setExtrasError(true); });
    return () => { active = false; };
  }, [extrasOpen, updated, season, version]);

  const modelSeries = getModelSeries(version);
  const exactVersion = version ? version.split('-')[0] : null;
  const picks = useMemo(() => history.filter(r => version && matchesModelSeries(r.model_version, version) &&
    r.source_type === 'canonical_slate' && ['cached','full'].includes(r.source)), [history,version]);
  const core = picks.filter(r => performanceGroup(r) === 'core');
  const seasonCore = history.filter(r => performanceGroup(r) === 'core');
  const activeCore = core.length > 0 ? core : seasonCore;
  useEffect(() => {
    if (loading || isGrading || !updated) return;
    const refresh = () => {
      if (document.hidden || Date.now() - updated.getTime() < 60_000) return;
      void load({ checkPending: false });
    };
    const checkForFinals = () => {
      if (picks.some(r => !normalizeOutcome(getRawOutcome(r)) && Date.parse(r.start_time) <= Date.now())) refresh();
    };
    const timer = window.setInterval(checkForFinals, 5 * 60_000);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [updated, loading, isGrading, picks]);

  const seasonGraded = history.filter(r => performanceGroup(r) === 'core' &&
    ['WON','LOST','PUSH'].includes(normalizeOutcome(getRawOutcome(r))));
  const seasonStats = computeRecordStats(seasonGraded);
  const seasonMain = computeRecordStats(seasonCore);
  const risk = history.filter(r => performanceGroup(r) === 'smart');
  const riskStats = computeRecordStats(risk);
  const currentRiskStats = computeRecordStats(risk.filter(r => version && matchesModelSeries(r.locked_model_version, version)));
  const allRecommended = history
    .filter(r => ['core', 'smart'].includes(performanceGroup(r)))
    .sort((a, b) => {
      const dayA = getPerformanceDay(a) || '';
      const dayB = getPerformanceDay(b) || '';
      if (dayA !== dayB) return dayB.localeCompare(dayA);
      const tA = Date.parse(a.start_time || a.analyzed_at || '') || 0;
      const tB = Date.parse(b.start_time || b.analyzed_at || '') || 0;
      if (tA !== tB) return tB - tA;
      return Number(!!normalizeOutcome(getRawOutcome(b))) - Number(!!normalizeOutcome(getRawOutcome(a)));
    });
  const resultsFirst = allRecommended;
  const stats = computeRecordStats(core);
  const activeStats = core.length > 0 ? stats : seasonMain;
  const showingSeasonFallback = core.length === 0 && seasonCore.length > 0;
  const markets = new Map();
  const daily = new Map();
  for (const r of activeCore) {
    const market = formatMarketLabel(r);
    if (!markets.has(market)) markets.set(market, []);
    markets.get(market).push(r);
    const day = getPerformanceDay(r);
    if (day && ['WON','LOST','PUSH'].includes(normalizeOutcome(getRawOutcome(r)))) {
      daily.set(day,(daily.get(day) || 0) + computeRowProfitUnits(r));
    }
  }
  let profit = 0;
  const trend = [...daily.keys()].sort().map(day => ({day, profit: Number((profit += daily.get(day)).toFixed(2))}));
  const groups = [...markets].map(([name,rows]) => ({name,...computeRecordStats(rows)}))
    .sort((a,b) => b.profitUnits-a.profitUnits);
  const settledGroups = groups.filter(g => g.settled);
  const waiting = activeCore.filter(r => !normalizeOutcome(getRawOutcome(r)))
    .sort((a,b) => Date.parse(a.start_time) - Date.parse(b.start_time));
  const tipGroups = new Map();
  for (const r of waiting) {
    const label = [getPerformanceDay(r)?.slice(5), tipLabel(r)].filter(Boolean).join(' · ');
    tipGroups.set(label, (tipGroups.get(label) || 0) + 1);
  }
  const strongest = waiting.filter(r => Number(r.win_prob) > 0 && Number(r.win_prob) < 1)
    .sort((a,b) => Number(b.win_prob) - Number(a.win_prob))[0];
  const best = settledGroups[0];
  const worst = settledGroups.at(-1);
  const analysis = !activeStats.total ? 'No main picks have been published yet.' : !activeStats.settled ?
    'The first results are still to come. Each finished game will add to the record below.' :
    [best?.profitUnits > 0 && best.name+' picks have earned '+dollars(best.profitUnits)+'.',
     worst?.profitUnits < 0 && worst.name+' picks have lost '+dollars(Math.abs(worst.profitUnits))+'.']
      .filter(Boolean).join(' ') || 'The finished picks have broken even.';

  function ledger(rows, showLockVersion = true) {
    return <ul className="divide-y divide-slate-800">
      {rows.slice(0,limit).map(r => {
        const outcome = normalizeOutcome(getRawOutcome(r));
        const modelLabel = (r.locked_model_version || r.model_version || '').split('-')[0];
        const isHigherRisk = performanceGroup(r) === 'smart';
        return <li key={r.prediction_id || r.id || r.event_id} className="flex flex-wrap justify-between gap-3 py-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold">{formatPickLabel(r)}</span>
              {isHigherRisk && <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-300">Higher risk</span>}
            </div>
            <div className="text-sm text-slate-300">{formatMatchup(r)}</div>
            <div className="text-xs text-slate-400">{getPerformanceDay(r)} {tipLabel(r)} · {r.book} · {formatLineAndOdds(r)}{showLockVersion && modelLabel ? ` · Model ${modelLabel}` : ''}</div>
            {showLockVersion && isHigherRisk && <div className="text-xs text-slate-400">{r.locked_model_version
              ? 'Locked with model '+r.locked_model_version
              : 'Lock unverified'+(r.model_version ? ' · Recorded model '+r.model_version : '')}</div>}
          </div>
          <div className="text-right"><strong className={gradeColor[outcome] || 'text-sky-300'}>{gradeLabel[outcome] || 'Waiting'}</strong>
            {r.final && r.score && <div className="text-xs text-slate-300">Final: {r.score} (away–home)</div>}
            {outcome && outcome !== 'VOID' && <div className="text-xs">{dollars(computeRowProfitUnits(r))} at $10</div>}
            {onAddBet && outcome !== 'VOID' && <button className="block ml-auto text-xs text-indigo-300 underline" onClick={() => onAddBet({sport:'NCAAM',modelTicketId:r.locked_model_version ? r.prediction_id : null,market:formatMarketLabel(r),game:formatMatchup(r),pick:formatPickLabel(r),odds:getEffectivePrice(r),book:r.book,status:outcome || 'PENDING',placed_at:getPerformanceDay(r)})}>Log bet</button>}
          </div></li>;
      })}
      {rows.length > limit && <li><button className="p-3 text-indigo-300" onClick={() => setLimit(n => n+30)}>Show more picks</button></li>}
    </ul>;
  }

  return <main className="space-y-5 pb-12">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><h1>Model Performance</h1><p className="text-sm text-slate-400">Men’s college basketball{modelSeries ? ` · Model ${modelSeries}${exactVersion && exactVersion !== modelSeries ? ` (v${exactVersion})` : ''}` : ''}</p></div>
      <div className="flex gap-2"><button className="btn-secondary" disabled={loading || isGrading} onClick={load}>Refresh</button>
        <button className="btn-secondary" disabled={loading || isGrading} onClick={gradeNow}>{isGrading ? 'Checking…' : 'Check scores'}</button></div>
    </header>
    {err && <p role="alert" className="text-rose-300">{err}</p>}
    {gradeMessage && <p role="status">{gradeMessage}</p>}
    {!updated ? !err && <p role="status">Loading current picks…</p> : <>
      <section className="ui-card p-4" aria-labelledby="comparison-title">
        <h2 id="comparison-title" className="text-lg font-semibold">Results at $10 per bet</h2>
        <table className="w-full mt-3 text-left text-sm"><thead><tr>
          <th>Pick group</th><th>{modelSeries ? `Model ${modelSeries}` : 'Current model'}</th><th>Full season</th>
        </tr></thead><tbody>{[['Main picks', stats, seasonMain], ['Higher-risk picks', currentRiskStats, riskStats],
          ['Parlays', currentParlays, parlays]].map(([label, current, seasonRecord]) =>
          <tr key={label} className="border-t border-slate-800"><th scope="row" className="py-3 pr-2">{label}</th>
            {[current, seasonRecord].map((r,i) => <td key={i} className="py-2 pr-1">{r ? <>
              <strong className={moneyColor(r.profitUnits)}>{dollars(r.profitUnits)}</strong>
              <div className="text-xs text-slate-400">{r.settled} settled · {r.pending} pending</div>
            </> : parlayError ? 'Unavailable' : 'Loading…'}</td>)}</tr>)}</tbody></table>
        <p className="mt-2 text-xs text-slate-400">{modelSeries ? `Includes all Model ${modelSeries} releases${exactVersion && exactVersion !== modelSeries ? ` (currently v${exactVersion})` : ''}. ` : ''}Today’s picks appear here once locked before tipoff.</p>
      </section>
      <section className="ui-card p-5 space-y-4" aria-labelledby="results-title">
        <h2 id="results-title" className="text-xl font-semibold">{showingSeasonFallback ? 'Recommended main picks · full season' : (modelSeries ? `Model ${modelSeries} · main picks` : 'Current model · main picks')}</h2>
        <p className="text-xs text-slate-400">{showingSeasonFallback ? `Model ${modelSeries || exactVersion} has no locked picks yet — showing all recommended main picks · ` : ''}Results checked {tipTime.format(updated)} ET</p>
        <div className="grid gap-5 grid-cols-2 sm:grid-cols-3">
          <div><p className="text-sm text-slate-400">Profit at $10 per pick</p><p className={'text-3xl font-bold '+moneyColor(activeStats.profitUnits)}>{dollars(activeStats.profitUnits)}</p></div>
          <div><p className="text-sm text-slate-400">Win rate</p><p className="text-3xl font-bold">{activeStats.decided ? activeStats.winRate.toFixed(1)+'%' : <span className="text-base">Awaiting a decision</span>}</p></div>
          <div><p className="text-sm text-slate-400">Return on bets</p><p className={'text-3xl font-bold '+moneyColor(activeStats.profitUnits)}>{activeStats.settled ? activeStats.roiPct.toFixed(1)+'%' : <span className="text-base">Awaiting a result</span>}</p></div>
        </div>
        <ResultsBar stats={activeStats}/>
        <div className="flex flex-wrap gap-4 text-sm">{outcomes.filter(([k])=>activeStats[k] || k==='wins' || k==='losses').map(([k,label,color])=><span key={k}><i className={'inline-block h-2 w-2 mr-1 rounded-full '+color}/>{activeStats[k]} {label.toLowerCase()}</span>)}</div>
      </section>
      <div className="grid gap-4 md:grid-cols-2">
        <section className="ui-card p-5"><h2 className="text-lg font-semibold">{trend.length ? 'Profit over time' : 'When picks play'}</h2>
          {trend.length ? <div className="mt-4 h-40" aria-label="Running profit from finished main picks at $10 per pick"><ResponsiveContainer width="100%" height="100%"><LineChart data={trend.map(r => ({day:r.day, dollars:Number((10*r.profit).toFixed(2))}))} margin={{top:10,right:12,left:0,bottom:0}}>
            <CartesianGrid vertical={false} stroke="#334155"/><XAxis dataKey="day" tickFormatter={d=>d.slice(5)} stroke="#94a3b8"/><YAxis width={48} tickFormatter={v=>'$'+v} stroke="#94a3b8"/><ReferenceLine y={0} stroke="#94a3b8"/>
            <Tooltip contentStyle={{background:'#0f172a',borderColor:'#475569'}} formatter={v=>['$'+Number(v).toFixed(2),'Running profit']}/><Line type="linear" dataKey="dollars" stroke={profit<0?'#fb7185':'#34d399'} strokeWidth={3} dot={{r:3}}/></LineChart></ResponsiveContainer></div> :
            <div className="mt-4 space-y-2">{[...tipGroups].map(([time,count]) => <div key={time} className="grid grid-cols-[9rem_1fr_3rem] items-center gap-2 text-xs">
              <span className="text-slate-300">{time}</span><span aria-hidden="true" className="h-3 rounded bg-indigo-400" style={{width:(count / Math.max(...tipGroups.values())*100)+'%'}}/>
              <span>{count} {count === 1 ? 'pick' : 'picks'}</span></div>)}
              {!waiting.length && <p className="text-slate-400">No games waiting.</p>}</div>}
        </section>
        <section className="ui-card p-5 space-y-3"><h2 className="text-lg font-semibold">Results by bet type</h2>
          {groups.map(g=><div key={g.name}><div className="flex justify-between gap-2 text-sm mb-1"><strong>{g.name}</strong><span>{g.wins} won · {g.losses} lost{g.pending ? ' · '+g.pending+' waiting' : ''}</span></div><ResultsBar stats={g}/></div>)}
          <p className="text-sm text-slate-300">{analysis}</p>
          {strongest && <p className="text-sm text-slate-300">Among the open picks, the model gave {formatPickLabel(strongest)} in {formatMatchup(strongest)} its highest chance to win: {(100 * strongest.win_prob).toFixed(1)}% when picked.</p>}
        </section>
      </div>
      <section className="ui-card p-5" aria-labelledby="pick-history-heading"><h2 id="pick-history-heading" className="text-lg font-semibold">Pick history</h2>{ledger(resultsFirst)}</section>
      {seasonStats.settled > 0 && <section className="ui-card p-5 space-y-2" aria-labelledby="season-record">
        <h2 id="season-record" className="text-lg font-semibold">This season’s graded main picks</h2>
        <p className="text-sm text-slate-400">Includes picks tracked before the current model started.</p>
        <p>{seasonStats.wins} won · {seasonStats.losses} lost · {seasonStats.pushes} tied · <span className={moneyColor(seasonStats.profitUnits)}>{dollars(seasonStats.profitUnits)} at $10 per pick</span></p>
        <details><summary className="cursor-pointer text-sm text-indigo-300">See {seasonStats.settled} graded picks</summary>{ledger(seasonGraded)}</details>
      </section>}
      <section className="ui-card p-5 space-y-3" aria-labelledby="risk-title">
        <h2 id="risk-title" className="text-lg font-semibold">This season’s higher-risk picks</h2>
        <h3 className="font-semibold">Model {modelSeries || exactVersion}</h3>
        <SeasonRecord stats={currentRiskStats} stake="pick"/>
        <h3 className="font-semibold">Full season · all versions</h3>
        <SeasonRecord stats={riskStats} stake="pick"/>
        {risk.length ? <details><summary className="cursor-pointer text-sm text-indigo-300">See {risk.length} higher-risk picks</summary>{ledger(risk, true)}</details>
          : <p>No higher-risk picks this season yet.</p>}
      </section>
      <section className="ui-card p-5 space-y-3" aria-labelledby="parlay-title">
        <h2 id="parlay-title" className="text-lg font-semibold">This season’s official parlays</h2>
        {parlayError && <p role="alert">Couldn’t refresh parlay history. Use Refresh to try again.</p>}
        {parlays ? <>
          {currentParlays && <div>
            <h3 className="font-semibold">Model {modelSeries || exactVersion}</h3>
            <p className="text-sm text-slate-400">Both legs must come from Model {modelSeries || exactVersion}.</p>
            <SeasonRecord stats={currentParlays} stake="ticket"/>
          </div>}
          <h3 className="font-semibold">Full season · all versions</h3>
          <SeasonRecord stats={parlays} stake="ticket"/>
          {parlays.items.length ? <details><summary className="cursor-pointer text-sm text-indigo-300">See {parlays.total} parlay tickets</summary>
            <ul className="divide-y divide-slate-800">{parlays.items.map(t => {
              const partial = t.outcome === 'WON (PARTIAL)';
              const result = partial ? 'WON' : normalizeOutcome(t.outcome);
              return <li key={t.id} className="flex flex-wrap justify-between gap-3 py-3">
                <div><p className="font-semibold">{t.legs.map(l => l.team_pick).join(' + ')}</p>
                  <p className="text-xs text-slate-400">{t.date_et} · {formatLineAndOdds({price:t.american_odds})}</p>
                  <p className="text-xs text-slate-400">{t.legs.map(l => l.model_version || 'Version unknown').join(' / ')}</p></div>
                <div className="text-right"><strong className={gradeColor[result] || 'text-sky-300'}>{partial ? 'Partial win' : gradeLabel[result] || 'Waiting'}</strong>
                  {result && t.roi_per_unit != null && <p className="text-xs">{dollars(t.roi_per_unit)} at $10</p>}</div>
              </li>;
            })}</ul></details> : <p>No official parlays this season yet.</p>}
        </> : !parlayError && <p role="status">Loading parlay results…</p>}
      </section>
      <details className="ui-card p-5" onToggle={e=>setExtrasOpen(e.currentTarget.open)}>
        <summary className="cursor-pointer font-semibold">Basement Line practice picks</summary>
        {extrasOpen && (extrasError ? <p role="alert">Couldn’t load practice results. Use Refresh to try again.</p> : !extras ? <p>Loading results…</p> :
          extras.length ? extras.map(r=><p key={r.book} className="text-sm">{r.book} · {r.wins} won · {r.losses} lost · {r.pushes} tied · {r.pending} waiting</p>) : <p>No practice picks recorded yet.</p>)}
      </details>
    </>}
  </main>;
}
