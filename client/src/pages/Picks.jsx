import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import api from '../api/axios';
import { loadCache } from '../utils/httpCache';
import {
  computeClvBreakdown,
  computeClvStats,
  computeRecordStats,
  computeRowClvCents,
  computeRowClvPoints,
  computeRowProfitUnits,
  formatLineAndOdds,
  formatMarketLabel,
  formatMatchup,
  formatPickLabel,
  getEffectivePrice,
  getPerformanceDay,
  getRawOutcome,
  matchesModelSeries,
  normalizeMarketType,
  normalizeOutcome,
  performanceGroup,
  toEtDay,
} from '../utils/modelPerformance';
import { getCurrentNcaamSeasonShort } from '../utils/ncaamSeason';
import { computeParlayAnalytics } from '../utils/parlayPerformance';

const dollars = (units) => (units < 0 ? '−$' : '$') + Math.abs(units * 10).toFixed(2);
const formatSignedDollars = (val) => (val < 0 ? '−$' : '$') + Math.abs(val).toFixed(2);
const tipTime = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' });
const shortDayFmt = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric' });

function shortDate(dayStr) {
  if (!dayStr || String(dayStr).length < 10) return dayStr || '';
  const dt = new Date(`${String(dayStr).slice(0, 10)}T12:00:00Z`);
  return Number.isFinite(dt.getTime()) ? shortDayFmt.format(dt) : String(dayStr).slice(5);
}

function tipLabel(r) {
  const tip = new Date(r.start_time);
  return r.start_time && Number.isFinite(tip.getTime()) ? `${tipTime.format(tip)} ET` : '';
}

function recordLine(stats) {
  if (!stats) return '0–0';
  const base = `${stats.wins}–${stats.losses}${stats.pushes > 0 ? `–${stats.pushes}` : ''}`;
  return stats.pending > 0 ? `${base} · ${stats.pending} waiting` : base;
}

const moneyColor = (value) => (value > 0 ? 'text-emerald-300' : value < 0 ? 'text-rose-300' : 'text-slate-200');
const gradeLabel = { WON: 'Won', LOST: 'Lost', PUSH: 'Tied', VOID: 'Void' };
const gradeColor = { WON: 'text-emerald-300', LOST: 'text-rose-300', PUSH: 'text-slate-300', VOID: 'text-amber-300' };
const formDotColor = { WON: 'bg-emerald-400', LOST: 'bg-rose-400', PUSH: 'bg-slate-400' };

function CompareProfitTooltip({ active, payload }) {
  if (!active || !payload?.length) return null;
  const pt = payload[0]?.payload;
  if (!pt) return null;
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-950/95 px-3 py-2 text-xs shadow-lg space-y-1">
      <p className="font-semibold text-white">{shortDate(pt.day)}</p>
      <p className="font-mono font-bold text-emerald-300">
        Main Picks: {formatSignedDollars(pt.mainDollars)}
      </p>
      <p className="font-mono font-bold text-violet-300">
        Parlays: {formatSignedDollars(pt.parlayDollars)}
      </p>
    </div>
  );
}

function DailyChartTooltip({ active, payload }) {
  if (!active || !payload?.length) return null;
  const pt = payload[0]?.payload;
  if (!pt) return null;
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-950/95 px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-white">{shortDate(pt.day)}</p>
      <p className={`mt-1 font-mono font-bold ${pt.dayDollars >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
        {pt.dayDollars >= 0 ? 'Won ' : 'Lost '}
        {formatSignedDollars(Math.abs(pt.dayDollars))}
      </p>
      <p className="text-slate-300">Record: {pt.recordText}</p>
    </div>
  );
}

function BetTypeTooltip({ active, payload }) {
  if (!active || !payload?.length) return null;
  const pt = payload[0]?.payload;
  if (!pt) return null;
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-950/95 px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-white">{pt.name}</p>
      <p className={`mt-1 font-mono font-bold ${pt.profitDollars >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
        Profit: {formatSignedDollars(pt.profitDollars)}
      </p>
      <p className="text-slate-300">Record: {pt.recordText}</p>
    </div>
  );
}

export default function Picks({ onAddBet }) {
  const season = getCurrentNcaamSeasonShort();
  const historyParams = useMemo(() => ({ sport: 'NCAAM', season, limit: 20000, lookback_days: 400 }), [season]);
  const initialCachedHistory = loadCache('/api/research/history', historyParams)?.payload;
  const initialHistory = Array.isArray(initialCachedHistory) ? initialCachedHistory : [];
  const initialCachedParlays = loadCache('/api/ncaam/parlays/performance-report', { days: 400, season })?.payload;
  const initialParlays = Array.isArray(initialCachedParlays?.items) ? initialCachedParlays : null;
  const [history, setHistory] = useState(initialHistory);
  const [version, setVersion] = useState(null);
  const [updated, setUpdated] = useState(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const [loading, setLoading] = useState(initialHistory.length === 0);
  const [err, setErr] = useState(null);
  const [isGrading, setIsGrading] = useState(false);
  const [gradeMessage, setGradeMessage] = useState(null);
  const [rawParlays, setRawParlays] = useState(initialParlays);
  const [parlayError, setParlayError] = useState(false);
  const [walkforward, setWalkforward] = useState(null);
  const [showEarlier, setShowEarlier] = useState(false);
  const [historyTab, setHistoryTab] = useState('all'); // all | main | risk | parlays
  const [betTypeBreakdownMode, setBetTypeBreakdownMode] = useState('market'); // market | side
  const [clvDim, setClvDim] = useState('market'); // market | conviction | timing
  const [limit, setLimit] = useState(30);
  const historyRequest = useRef(0);
  const hasHistoryRef = useRef(initialHistory.length > 0);

  const load = useCallback(async ({ checkPending = true } = {}) => {
    const request = ++historyRequest.current;
    if (!hasHistoryRef.current) setLoading(true);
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
      hasHistoryRef.current = rows.length > 0;
      setHistory(rows);

      // Auto-grade once per 15-minute cooldown if yesterday or finished today (>3.5h since tip) still has open picks
      try {
        const todayEtStr = toEtDay(new Date());
        const yesterdayEtStr = toEtDay(new Date(Date.now() - 86400000));
        const nowMs = Date.now();
        const needsGrade = (rows || []).some((h) => {
          const norm = normalizeOutcome(getRawOutcome(h));
          if (norm !== null) return false;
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
      } catch {
        // non-blocking
      }

      if (request !== historyRequest.current) return;
      hasHistoryRef.current = rows.length > 0;
      setHistory(rows);
      setUpdated(new Date());
    } catch (e) {
      if (request !== historyRequest.current) return;
      setErr(e?.response?.data?.detail || e?.response?.data?.message || e?.message || 'Failed to load model performance');
    } finally {
      if (request === historyRequest.current) setLoading(false);
    }
  }, [historyParams]);

  useEffect(() => {
    load();
    const reqRef = historyRequest;
    return () => {
      reqRef.current += 1;
    };
  }, [load]);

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
      setRefreshTick((t) => t + 1);
    } catch (e) {
      setErr(e?.response?.data?.detail || e?.message || 'Could not update past pick results right now.');
    } finally {
      setIsGrading(false);
    }
  };

  useEffect(() => {
    let active = true;
    setParlayError(false);
    api
      .get('/api/ncaam/parlays/performance-report', { params: { days: 400, season } })
      .then(({ data }) => {
        if (!Array.isArray(data?.items)) throw new Error('Missing parlay history');
        if (active) setRawParlays(data);
      })
      .catch(() => {
        if (active) setParlayError(true);
      });
    return () => {
      active = false;
    };
  }, [season, refreshTick]);

  useEffect(() => {
    let active = true;
    api
      .get('/api/ncaam/walkforward-weights')
      .then(({ data }) => {
        if (active && data && typeof data === 'object') setWalkforward(data);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [refreshTick]);

  const seasonParlays = useMemo(
    () => (rawParlays ? computeParlayAnalytics(rawParlays, { selectedSeason: season }) : null),
    [rawParlays, season]
  );
  const updateParlays = useMemo(
    () => (rawParlays && version ? computeParlayAnalytics(rawParlays, { selectedSeason: season, modelVersion: version }) : null),
    [rawParlays, season, version]
  );
  const updateStartDay = useMemo(() => {
    if (!version) return '2026-12-01';
    const matchingDays = history
      .filter((r) => matchesModelSeries(r.model_version, version))
      .map((r) => getPerformanceDay(r))
      .filter(Boolean)
      .sort();
    return matchingDays[0] || '2026-12-01';
  }, [history, version]);

  const allCore = useMemo(() => history.filter((r) => performanceGroup(r) === 'core'), [history]);
  const core = useMemo(
    () =>
      allCore.filter(
        (r) =>
          version &&
          matchesModelSeries(r.model_version, version) &&
          r.source_type === 'canonical_slate' &&
          ['cached', 'full'].includes(r.source)
      ),
    [allCore, version]
  );

  const allRisk = useMemo(() => history.filter((r) => performanceGroup(r) === 'smart'), [history]);
  const risk = useMemo(
    () => allRisk.filter((r) => version && matchesModelSeries(r.locked_model_version, version)),
    [allRisk, version]
  );

  const activeParlays = updateParlays;

  useEffect(() => {
    if (loading || isGrading || !updated) return;
    const refresh = () => {
      if (document.hidden || Date.now() - updated.getTime() < 60_000) return;
      void load({ checkPending: false });
    };
    const checkForFinals = () => {
      if (core.some((r) => !normalizeOutcome(getRawOutcome(r)) && Date.parse(r.start_time) <= Date.now())) refresh();
    };
    const timer = window.setInterval(checkForFinals, 5 * 60_000);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [updated, loading, isGrading, core, load]);

  const stats = useMemo(() => computeRecordStats(core), [core]);
  const fullSeasonMainStats = useMemo(() => computeRecordStats(allCore), [allCore]);
  const riskStats = useMemo(() => computeRecordStats(risk), [risk]);
  const clvStats = useMemo(() => computeClvStats(core), [core]);
  const clvBreakdown = useMemo(() => computeClvBreakdown([...core, ...risk]), [core, risk]);

  const recentForm = useMemo(() => {
    const decided = core
      .filter((r) => ['WON', 'LOST', 'PUSH'].includes(normalizeOutcome(getRawOutcome(r))))
      .slice()
      .sort((a, b) => {
        const dayA = getPerformanceDay(a) || '';
        const dayB = getPerformanceDay(b) || '';
        if (dayA !== dayB) return dayA.localeCompare(dayB);
        return (Date.parse(a.start_time || a.analyzed_at || '') || 0) - (Date.parse(b.start_time || b.analyzed_at || '') || 0);
      });
    return decided.slice(-10);
  }, [core]);

  const last10Stats = useMemo(() => computeRecordStats(recentForm.slice(-10)), [recentForm]);

  const { dailySeries, marketGroups, sideGroups } = useMemo(() => {
    const markets = new Map();
    const sides = new Map();
    const daily = new Map();
    const formatSideLabel = (row) => {
      const mkt = normalizeMarketType(row);
      const sideText = `${row?.side || ''} ${row?.selection || ''} ${row?.pick || ''}`.toUpperCase();
      if (mkt === 'TOTAL' || mkt === 'TOTAL_1H') {
        const prefix = mkt === 'TOTAL_1H' ? '1H Totals' : 'Totals';
        if (sideText.includes('UNDER')) return `${prefix} · Under`;
        if (sideText.includes('OVER')) return `${prefix} · Over`;
        return prefix;
      }
      if (mkt === 'SPREAD' || mkt === 'SPREAD_1H' || mkt === 'MONEYLINE') {
        const base =
          mkt === 'MONEYLINE' ? 'Moneyline' : mkt === 'SPREAD_1H' ? '1H Spread' : 'Spread';
        const sideHint = String(row?.side || '').trim().toLowerCase();
        if (sideHint === 'home') return `${base} · Home`;
        if (sideHint === 'away') return `${base} · Away`;
        const homeName = String(row?.home_team || '').trim().toLowerCase();
        const awayName = String(row?.away_team || '').trim().toLowerCase();
        const pickLow = String(row?.selection || row?.pick || '').trim().toLowerCase();
        if (homeName && pickLow.includes(homeName) && (!awayName || !pickLow.includes(awayName))) {
          return `${base} · Home`;
        }
        if (awayName && pickLow.includes(awayName) && (!homeName || !pickLow.includes(homeName))) {
          return `${base} · Away`;
        }
        return base;
      }
      return formatMarketLabel(row);
    };
    for (const r of core) {
      const market = formatMarketLabel(r);
      if (!markets.has(market)) markets.set(market, []);
      markets.get(market).push(r);
      const sideLbl = formatSideLabel(r);
      if (!sides.has(sideLbl)) sides.set(sideLbl, []);
      sides.get(sideLbl).push(r);
      const day = getPerformanceDay(r);
      const out = normalizeOutcome(getRawOutcome(r));
      if (day && ['WON', 'LOST', 'PUSH'].includes(out)) {
        const bucket = daily.get(day) || { units: 0, wins: 0, losses: 0, pushes: 0 };
        bucket.units += computeRowProfitUnits(r);
        if (out === 'WON') bucket.wins += 1;
        else if (out === 'LOST') bucket.losses += 1;
        else if (out === 'PUSH') bucket.pushes += 1;
        daily.set(day, bucket);
      }
    }
    let cumUnits = 0;
    const series = [...daily.keys()].sort().map((day) => {
      const bucket = daily.get(day) || { units: 0, wins: 0, losses: 0, pushes: 0 };
      cumUnits += bucket.units;
      const recordText = `${bucket.wins}–${bucket.losses}${bucket.pushes > 0 ? `–${bucket.pushes}` : ''}`;
      return {
        day,
        label: shortDate(day),
        wins: bucket.wins,
        losses: bucket.losses,
        pushes: bucket.pushes,
        recordText,
        dayDollars: Number((bucket.units * 10).toFixed(2)),
        cumDollars: Number((cumUnits * 10).toFixed(2)),
      };
    });
    const mGroups = [...markets]
      .map(([name, rows]) => ({ name, ...computeRecordStats(rows), clv: computeClvStats(rows) }))
      .sort((a, b) => b.profitUnits - a.profitUnits);
    const sGroups = [...sides]
      .map(([name, rows]) => ({ name, ...computeRecordStats(rows), clv: computeClvStats(rows) }))
      .sort((a, b) => b.profitUnits - a.profitUnits);
    return { dailySeries: series, marketGroups: mGroups, sideGroups: sGroups };
  }, [core]);

  const seasonCompareSeries = useMemo(() => {
    const mainByDay = new Map();
    for (const r of allCore) {
      const day = getPerformanceDay(r);
      const out = normalizeOutcome(getRawOutcome(r));
      if (day && ['WON', 'LOST', 'PUSH'].includes(out)) {
        mainByDay.set(day, (mainByDay.get(day) || 0) + computeRowProfitUnits(r));
      }
    }
    const parlayByDay = new Map();
    for (const item of seasonParlays?.items || []) {
      const day = item?.date_et ? String(item.date_et).slice(0, 10) : null;
      const out = item?.outcome === 'WON (PARTIAL)' ? 'WON' : normalizeOutcome(item?.outcome);
      if (day && ['WON', 'LOST', 'PUSH'].includes(out) && item?.roi_per_unit != null) {
        parlayByDay.set(day, (parlayByDay.get(day) || 0) + Number(item.roi_per_unit || 0));
      }
    }
    const allDays = [...new Set([...mainByDay.keys(), ...parlayByDay.keys()])].sort();
    let cumMain = 0;
    let cumParlay = 0;
    return allDays.map((day) => {
      cumMain += mainByDay.get(day) || 0;
      cumParlay += parlayByDay.get(day) || 0;
      return {
        day,
        mainDollars: Number((cumMain * 10).toFixed(2)),
        parlayDollars: Number((cumParlay * 10).toFixed(2)),
      };
    });
  }, [allCore, seasonParlays]);

  const updateMarkerDay = seasonCompareSeries.find((d) => d.day >= updateStartDay)?.day || null;

  const activeBetGroups = betTypeBreakdownMode === 'side' ? sideGroups : marketGroups;
  const marketRowsWithParlays = useMemo(() => {
    if (!activeParlays || !activeParlays.total) return activeBetGroups;
    return [
      ...activeBetGroups,
      {
        name: 'Parlays',
        total: activeParlays.total,
        settled: activeParlays.settled,
        wins: activeParlays.wins,
        losses: activeParlays.losses,
        pushes: activeParlays.pushes,
        voids: activeParlays.voids,
        pending: activeParlays.pending,
        profitUnits: activeParlays.profitUnits,
      },
    ];
  }, [activeBetGroups, activeParlays]);

  const betTypeChartData = useMemo(
    () =>
      marketRowsWithParlays.map((g) => ({
        ...g,
        profitDollars: Number(((g.profitUnits || 0) * 10).toFixed(2)),
        recordText: recordLine(g),
      })),
    [marketRowsWithParlays]
  );

  const historyCore = showEarlier ? allCore : core;
  const historyRisk = showEarlier ? allRisk : risk;
  const historyParlays = showEarlier ? seasonParlays : activeParlays;

  const allRecommended = useMemo(() => {
    const straightRows = [...historyCore, ...historyRisk].map((r) => ({ ...r, _isParlay: false }));
    const parlayRows = (historyParlays?.items || []).map((t) => ({
      ...t,
      _isParlay: true,
      day_et: t.date_et,
    }));
    return [...straightRows, ...parlayRows].sort((a, b) => {
      const dayA = a._isParlay ? String(a.date_et || '') : getPerformanceDay(a) || '';
      const dayB = b._isParlay ? String(b.date_et || '') : getPerformanceDay(b) || '';
      if (dayA !== dayB) return dayB.localeCompare(dayA);
      const tA = Date.parse(a.start_time || a.analyzed_at || a.locked_at || '') || 0;
      const tB = Date.parse(b.start_time || b.analyzed_at || b.locked_at || '') || 0;
      if (tA !== tB) return tB - tA;
      const outA = a._isParlay ? a.outcome !== 'PENDING' : Boolean(normalizeOutcome(getRawOutcome(a)));
      const outB = b._isParlay ? b.outcome !== 'PENDING' : Boolean(normalizeOutcome(getRawOutcome(b)));
      return Number(outB) - Number(outA);
    });
  }, [historyCore, historyRisk, historyParlays]);

  const resultsFirst = useMemo(() => {
    if (historyTab === 'main') return allRecommended.filter((r) => !r._isParlay && performanceGroup(r) === 'core');
    if (historyTab === 'risk') return allRecommended.filter((r) => !r._isParlay && performanceGroup(r) === 'smart');
    if (historyTab === 'parlays') return allRecommended.filter((r) => r._isParlay);
    return allRecommended;
  }, [allRecommended, historyTab]);

  function ledger(rows) {
    if (!rows.length) {
      return <p className="py-4 text-sm text-slate-400">No picks in this view yet.</p>;
    }
    return (
      <ul className="divide-y divide-slate-800">
        {rows.slice(0, limit).map((r) => {
          if (r._isParlay) {
            const partial = r.outcome === 'WON (PARTIAL)';
            const result = partial ? 'WON' : normalizeOutcome(r.outcome);
            const legCount = Number(r.leg_count || (r.legs || []).length || 2);
            const tierBadge =
              legCount >= 3 || String(r.kind || '').toUpperCase() === 'ML3'
                ? '3-Leg Parlay'
                : String(r.kind || '').toUpperCase() === 'VALUE2'
                  ? 'Value 2-Leg'
                  : '2-Leg Parlay';
            return (
              <li key={`parlay-${r.id}`} className="flex items-start justify-between gap-3 py-3">
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold">{(r.legs || []).map((l) => l.team_pick).join(' + ')}</span>
                    <span className="rounded-full bg-indigo-500/15 px-2 py-0.5 text-[11px] font-medium text-indigo-300">
                      {tierBadge}
                    </span>
                  </div>
                  <div className="text-xs text-slate-400">
                    {shortDate(r.date_et)} · {formatLineAndOdds({ price: r.american_odds })}
                  </div>
                </div>
                <div className="shrink-0 text-right flex flex-col items-end gap-0.5">
                  <strong className={gradeColor[result] || 'text-sky-300'}>
                    {partial ? 'Won' : gradeLabel[result] || 'Waiting'}
                  </strong>
                  {result && r.roi_per_unit != null && <div className="text-xs">{dollars(r.roi_per_unit)} at $10</div>}
                </div>
              </li>
            );
          }

          const outcome = normalizeOutcome(getRawOutcome(r));
          const isHigherRisk = performanceGroup(r) === 'smart';
          const dayStr = getPerformanceDay(r);
          const clv = computeRowClvPoints(r);
          const clvCents = computeRowClvCents(r);
          return (
            <li key={r.prediction_id || r.id || r.event_id} className="flex items-start justify-between gap-3 py-3">
              <div className="flex-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold">{formatPickLabel(r)}</span>
                  {isHigherRisk && (
                    <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-300">
                      Higher risk
                    </span>
                  )}
                </div>
                <div className="text-sm text-slate-300">{formatMatchup(r)}</div>
                <div className="text-xs text-slate-400">
                  {shortDate(dayStr)} {tipLabel(r)} · {r.book} · {formatLineAndOdds(r)}
                  {clv !== null ? (
                    <span className={clv > 0 ? 'text-emerald-300' : clv < 0 ? 'text-amber-300' : 'text-slate-400'}>
                      {clv > 0
                        ? ` · Beat close +${clv.toFixed(1)}`
                        : clv < 0
                          ? ` · Missed close −${Math.abs(clv).toFixed(1)}`
                          : ' · Matched close'}
                    </span>
                  ) : clvCents !== null ? (
                    <span className={clvCents > 0 ? 'text-emerald-300' : clvCents < 0 ? 'text-amber-300' : 'text-slate-400'}>
                      {clvCents > 0
                        ? ` · +${clvCents.toFixed(1)}¢ CLV`
                        : clvCents < 0
                          ? ` · −${Math.abs(clvCents).toFixed(1)}¢ CLV`
                          : ' · Even CLV'}
                    </span>
                  ) : null}
                </div>
              </div>
              <div className="shrink-0 text-right flex flex-col items-end gap-0.5">
                <strong className={gradeColor[outcome] || 'text-sky-300'}>{gradeLabel[outcome] || 'Waiting'}</strong>
                {r.final && r.score && <div className="text-xs text-slate-300">Final: {r.score}</div>}
                {outcome && outcome !== 'VOID' && <div className="text-xs">{dollars(computeRowProfitUnits(r))} at $10</div>}
                {onAddBet && outcome !== 'VOID' && (
                  <button
                    className="mt-1 text-xs text-indigo-300 underline cursor-pointer"
                    onClick={() =>
                      onAddBet({
                        sport: 'NCAAM',
                        modelTicketId: r.locked_model_version ? r.prediction_id : null,
                        market: formatMarketLabel(r),
                        game: formatMatchup(r),
                        pick: formatPickLabel(r),
                        odds: getEffectivePrice(r),
                        book: r.book,
                        status: outcome || 'PENDING',
                        placed_at: dayStr,
                      })
                    }
                  >
                    Log bet
                  </button>
                )}
              </div>
            </li>
          );
        })}
        {rows.length > limit && (
          <li>
            <button className="p-3 text-sm font-medium text-indigo-300 cursor-pointer" onClick={() => setLimit((n) => n + 30)}>
              Show more picks
            </button>
          </li>
        )}
      </ul>
    );
  }

  const historyTabs = [
    { id: 'all', label: `All (${allRecommended.length})` },
    { id: 'main', label: `Main (${historyCore.length})` },
    ...(historyRisk.length > 0 ? [{ id: 'risk', label: `Higher-Risk (${historyRisk.length})` }] : []),
    ...(historyParlays?.total > 0 ? [{ id: 'parlays', label: `Parlays (${historyParlays.total})` }] : []),
  ];

  return (
    <main className="space-y-5 pb-12">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1>Model Performance</h1>
          <p className="text-sm text-slate-400">
            Men’s college basketball{updated ? ` · Updated ${tipTime.format(updated)} ET` : ''}
          </p>
        </div>
        <div className="flex gap-2">
          <button className="btn-secondary" disabled={loading || isGrading} onClick={load}>
            Refresh
          </button>
          <button className="btn-secondary" disabled={loading || isGrading} onClick={gradeNow}>
            {isGrading ? 'Checking…' : 'Check scores'}
          </button>
        </div>
      </header>

      {err && (
        <p role="alert" className="text-rose-300">
          {err}
        </p>
      )}
      {gradeMessage && <p role="status">{gradeMessage}</p>}

      {!updated ? (
        !err && <p role="status">Loading performance…</p>
      ) : (
        <>
          {/* Current Model Hero */}
          <section className="ui-card p-5 space-y-4" aria-labelledby="results-title">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 id="results-title" className="text-lg font-semibold">
                  Current Model · Main Picks
                </h2>
                <p className="text-xs text-slate-400">
                  Live since {shortDate(updateStartDay)} · Simulated results at $10 per bet.
                </p>
                {walkforward?.available && (
                  <p className="text-[11px] text-slate-400 mt-1">
                    Weekly weight check ({walkforward.n_games ?? 0} games):{' '}
                    {walkforward.recommended_weights ? (
                      <span className="text-emerald-300 font-medium">
                        suggests Torvik {Math.round(Number(walkforward.recommended_weights.NCAAM_W_BASE || 0) * 100)}% / KenPom {Math.round(Number(walkforward.recommended_weights.NCAAM_W_KENPOM || 0) * 100)}% / Hasla {Math.round(Number(walkforward.recommended_weights.NCAAM_W_HASLA || 0) * 100)}%
                      </span>
                    ) : walkforward.status === 'keep_defaults' ? (
                      <span className="text-slate-300">current Torvik/KenPom/Hasla weights outperforming alternatives</span>
                    ) : (
                      <span>collecting {walkforward.n_games ?? 0}/{walkforward.min_bets ?? 75} games</span>
                    )}
                  </p>
                )}
              </div>
              {recentForm.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                  <span>Last {last10Stats.settled}: {last10Stats.wins}–{last10Stats.losses}{last10Stats.pushes > 0 ? `–${last10Stats.pushes}` : ''}</span>
                  <div className="flex items-center gap-1" aria-label="Recent pick results">
                    {recentForm.map((r, idx) => {
                      const out = normalizeOutcome(getRawOutcome(r));
                      return (
                        <span
                          key={r.prediction_id || r.id || idx}
                          title={`${shortDate(getPerformanceDay(r))} · ${formatPickLabel(r)} · ${gradeLabel[out] || 'Settled'}`}
                          className={`inline-block h-2.5 w-2.5 rounded-full ${formDotColor[out] || 'bg-slate-500'}`}
                        />
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            <div className={`grid gap-5 grid-cols-2 ${clvStats.tracked > 0 ? 'sm:grid-cols-4' : 'sm:grid-cols-3'}`}>
              <div>
                <p className="text-xs text-slate-400">Total Profit</p>
                <p className={`text-3xl font-bold ${moneyColor(stats.profitUnits)}`}>{dollars(stats.profitUnits)}</p>
                <p className="text-xs text-slate-400">At $10 per bet</p>
              </div>
              <div>
                <p className="text-xs text-slate-400">Win Rate</p>
                <p className="text-3xl font-bold">{stats.decided ? `${stats.winRate.toFixed(1)}%` : '—'}</p>
                <p className="text-xs text-slate-400">{recordLine(stats)}</p>
              </div>
              <div>
                <p className="text-xs text-slate-400">Return</p>
                <p className={`text-3xl font-bold ${moneyColor(stats.profitUnits)}`}>
                  {stats.settled ? `${stats.roiPct.toFixed(1)}%` : '—'}
                </p>
                <p className="text-xs text-slate-400">{stats.settled} finished</p>
              </div>
              {clvStats.tracked > 0 && (
                <div title="How often our locked line was better than the final line before tip-off">
                  <p className="text-xs text-slate-400">Beat Closing Line</p>
                  <p className={`text-3xl font-bold ${clvStats.beatPct >= 50 ? 'text-emerald-300' : 'text-rose-300'}`}>
                    {`${clvStats.beatPct.toFixed(0)}%`}
                  </p>
                  <p className="text-xs text-slate-400">
                    {`Avg ${clvStats.avgClv >= 0 ? '+' : '−'}${Math.abs(clvStats.avgClv).toFixed(2)} pts · ${clvStats.tracked} tracked`}
                  </p>
                </div>
              )}
            </div>

            {fullSeasonMainStats.settled > stats.settled && (
              <p className="border-t border-slate-800/80 pt-3 text-xs text-slate-400">
                Full season (including earlier model versions): {fullSeasonMainStats.wins}–{fullSeasonMainStats.losses}
                {fullSeasonMainStats.pushes > 0 ? `–${fullSeasonMainStats.pushes}` : ''} · {dollars(fullSeasonMainStats.profitUnits)} ({fullSeasonMainStats.roiPct.toFixed(1)}% return)
              </p>
            )}
          </section>

          {/* Main Picks vs Parlays vs Higher-Risk Comparison */}
          <section className="space-y-2.5" aria-labelledby="compare-heading">
            <div>
              <h2 id="compare-heading" className="text-base font-semibold">
                Main Picks vs. Parlays (Current Model)
              </h2>
              <p className="text-xs text-slate-400">
                How our daily single picks compare to 2-leg parlays and higher-risk plays since {shortDate(updateStartDay)}.
              </p>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              {[
                { label: 'Main Picks', sub: 'Core single bets', data: stats },
                {
                  label: 'Parlays',
                  sub: activeParlays?.threeLeg?.total > 0 ? 'Locked daily parlays' : 'Locked 2-leg parlays',
                  data: activeParlays,
                },
                { label: 'Higher-Risk', sub: 'Longer-odds plays', data: riskStats },
              ].map(({ label, sub, data }) => (
                <div key={label} className="ui-card p-4 space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <span className="text-sm font-semibold text-slate-100">{label}</span>
                      <p className="text-xs text-slate-400">{sub}</p>
                    </div>
                    {data ? (
                      <strong className={`text-xl font-bold font-mono ${moneyColor(data.profitUnits)}`}>{dollars(data.profitUnits)}</strong>
                    ) : (
                      <span className="text-xs text-slate-400">{parlayError ? 'Unavailable' : 'Loading…'}</span>
                    )}
                  </div>
                  {data && (
                    <div className="grid grid-cols-3 gap-2 border-t border-slate-800/80 pt-2 text-xs">
                      <div>
                        <span className="text-slate-500 block">Record</span>
                        <span className="text-slate-200 font-medium">
                          {data.wins}–{data.losses}{data.pushes > 0 ? `–${data.pushes}` : ''}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-500 block">Win Rate</span>
                        <span className="text-slate-200 font-medium">
                          {data.decided > 0 ? `${((100 * data.wins) / data.decided).toFixed(0)}%` : '—'}
                        </span>
                      </div>
                      <div className="text-right">
                        <span className="text-slate-500 block">Return</span>
                        <span className={`font-medium ${moneyColor(data.profitUnits)}`}>
                          {data.settled > 0 ? `${data.roiPct.toFixed(1)}%` : '—'}
                        </span>
                      </div>
                    </div>
                  )}
                  {label === 'Parlays' && (data?.twoLeg?.total > 0 || data?.threeLeg?.total > 0) && (
                    <p className="text-[11px] text-slate-400">
                      {data?.threeLeg?.total > 0
                        ? `2-Leg: ${data.twoLeg?.wins ?? 0}–${data.twoLeg?.losses ?? 0} · 3-Leg: ${data.threeLeg?.wins ?? 0}–${data.threeLeg?.losses ?? 0}`
                        : `2-Leg: ${data.twoLeg?.wins ?? 0}–${data.twoLeg?.losses ?? 0}`}
                    </p>
                  )}
                  {label === 'Parlays' && (data?.legDecided > 0 || data?.settled > 0) && (
                    <p className="text-[11px] text-slate-400">
                      {data.legDecided > 0
                        ? `Legs: ${data.legWins}–${data.legLosses}${data.legPushes > 0 ? `–${data.legPushes}` : ''} (${data.legWinRate.toFixed(0)}% hit)`
                        : ''}
                      {data.legDecided > 0 && data.settled > 0 ? ' · ' : ''}
                      {data.settled > 0 && (
                        <>
                          At 0.5u ($5):{' '}
                          <span className={`font-mono font-semibold ${moneyColor(data.profitUnits)}`}>
                            {dollars(data.profitUnits * 0.5)}
                          </span>
                        </>
                      )}
                    </p>
                  )}
                  {data?.pending > 0 && (
                    <p className="text-[11px] text-sky-300">{data.pending} pending</p>
                  )}
                </div>
              ))}
            </div>
          </section>

          {/* Two Charts: Season Main Picks vs Parlays & Current Model Daily P/L */}
          <div className="grid gap-4 lg:grid-cols-2">
            <section className="ui-card p-5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold">Running Profit: Main Picks vs. Parlays</h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Full-season profit at $10 per bet. Dashed line shows when the current model started.
                  </p>
                </div>
                <div className="flex items-center gap-3 text-xs text-slate-300 shrink-0">
                  <span className="inline-flex items-center gap-1.5">
                    <i className="inline-block h-2 w-2 rounded-full bg-emerald-400" />
                    Main Picks
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <i className="inline-block h-2 w-2 rounded-full bg-violet-400" />
                    Parlays
                  </span>
                </div>
              </div>
              {seasonCompareSeries.length > 0 ? (() => {
                const updateMarkerIdx = updateMarkerDay
                  ? seasonCompareSeries.findIndex((p) => p.day === updateMarkerDay)
                  : -1;
                const markerNearYAxis = updateMarkerIdx >= 0 && updateMarkerIdx <= 2;
                return (
                  <div className="mt-4 h-52" aria-label="Full season running profit comparing Main Picks and Parlays at $10 per bet">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={seasonCompareSeries} margin={{ top: 28, right: 16, left: 4, bottom: 0 }}>
                        <CartesianGrid vertical={false} stroke="#334155" />
                        <XAxis dataKey="day" tickFormatter={shortDate} stroke="#94a3b8" fontSize={11} />
                        <YAxis width={58} tickFormatter={(v) => formatSignedDollars(v)} stroke="#94a3b8" fontSize={11} />
                        <ReferenceLine y={0} stroke="#64748b" />
                        {updateMarkerDay && (
                          <ReferenceLine
                            x={updateMarkerDay}
                            stroke="#818cf8"
                            strokeDasharray="4 4"
                            label={{
                              value: 'Current Model',
                              position: markerNearYAxis ? 'insideTopLeft' : 'top',
                              fill: '#a5b4fc',
                              fontSize: 11,
                              dx: markerNearYAxis ? 6 : 0,
                              dy: markerNearYAxis ? 2 : -4,
                            }}
                          />
                        )}
                        <Tooltip content={<CompareProfitTooltip />} />
                        <Line type="linear" dataKey="mainDollars" stroke="#34d399" strokeWidth={2.5} dot={false} />
                        <Line type="linear" dataKey="parlayDollars" stroke="#a78bfa" strokeWidth={2.5} dot={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                );
              })() : (
                <p className="mt-6 text-sm text-slate-400">No finished games yet.</p>
              )}
            </section>

            <section className="ui-card p-5">
              <div>
                <h2 className="text-base font-semibold">Daily Results (Current Model)</h2>
                <p className="text-xs text-slate-400 mt-0.5">
                  Each bar shows one day’s profit (green) or loss (red) from current model main picks at $10 per bet.
                </p>
              </div>
              {dailySeries.length > 0 ? (
                <div className="mt-4 h-52" aria-label="Daily profit and loss from current model main picks at $10 per bet">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={dailySeries} margin={{ top: 14, right: 12, left: 0, bottom: 0 }}>
                      <CartesianGrid vertical={false} stroke="#334155" />
                      <XAxis dataKey="day" tickFormatter={shortDate} stroke="#94a3b8" fontSize={11} />
                      <YAxis width={52} tickFormatter={(v) => formatSignedDollars(v)} stroke="#94a3b8" fontSize={11} />
                      <ReferenceLine y={0} stroke="#64748b" />
                      <Tooltip content={<DailyChartTooltip />} />
                      <Bar dataKey="dayDollars" radius={[4, 4, 0, 0]}>
                        {dailySeries.map((entry) => (
                          <Cell key={entry.day} fill={entry.dayDollars >= 0 ? '#34d399' : '#fb7185'} />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <p className="mt-6 text-sm text-slate-400">No finished games on the current model yet.</p>
              )}
            </section>
          </div>

          {/* Profit by Bet Type */}
          {betTypeChartData.length > 0 && (
            <section className="ui-card p-5 space-y-4" aria-labelledby="bet-types-heading">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 id="bet-types-heading" className="text-base font-semibold">
                    Profit by Bet Type (Current Model)
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Which types of bets are making money (green) or losing money (red) since {shortDate(updateStartDay)} at $10 per bet.
                  </p>
                </div>
                <div className="inline-flex flex-wrap gap-1 p-1 rounded-xl bg-slate-900/80 border border-slate-800" role="group" aria-label="Profit breakdown grouping">
                  {[
                    { id: 'market', label: 'By Market' },
                    { id: 'side', label: 'By Side' },
                  ].map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      aria-pressed={betTypeBreakdownMode === opt.id}
                      onClick={() => setBetTypeBreakdownMode(opt.id)}
                      className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition cursor-pointer ${
                        betTypeBreakdownMode === opt.id ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              <div style={{ height: Math.max(140, betTypeChartData.length * 46) }} aria-label="Profit breakdown by bet type in dollars">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={betTypeChartData}
                    layout="vertical"
                    margin={{ top: 4, right: 20, left: 8, bottom: 4 }}
                  >
                    <CartesianGrid horizontal={false} stroke="#334155" />
                    <XAxis type="number" tickFormatter={(v) => formatSignedDollars(v)} stroke="#94a3b8" fontSize={11} />
                    <YAxis type="category" dataKey="name" width={118} stroke="#cbd5e1" fontSize={12} />
                    <ReferenceLine x={0} stroke="#64748b" />
                    <Tooltip content={<BetTypeTooltip />} cursor={{ fill: 'rgba(148, 163, 184, 0.08)' }} />
                    <Bar dataKey="profitDollars" barSize={20} radius={[4, 4, 4, 4]}>
                      {betTypeChartData.map((entry) => (
                        <Cell key={entry.name} fill={entry.profitDollars >= 0 ? '#34d399' : '#fb7185'} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="divide-y divide-slate-800/70 border-t border-slate-800 pt-2">
                {betTypeChartData.map((g) => (
                  <div key={g.name} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
                    <span className="font-semibold text-slate-200">{g.name}</span>
                    <div className="flex flex-wrap items-center gap-3">
                      {g.clv?.tracked > 0 && (
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                            g.clv.avgClv > 0
                              ? 'bg-emerald-500/15 text-emerald-300'
                              : g.clv.avgClv < 0
                                ? 'bg-amber-500/15 text-amber-300'
                                : 'bg-slate-800 text-slate-300'
                          }`}
                          title="How often our line beat the closing line for this bet type"
                        >
                          {`Beat close ${g.clv.beatPct.toFixed(0)}% (${g.clv.avgClv >= 0 ? '+' : '−'}${Math.abs(g.clv.avgClv).toFixed(1)} pts)`}
                        </span>
                      )}
                      <span className="text-slate-400">
                        {recordLine(g)}
                        {g.decided > 0 ? ` · ${((100 * g.wins) / g.decided).toFixed(0)}% won` : ''}
                      </span>
                      <strong className={`min-w-[60px] text-right font-mono ${moneyColor(g.profitUnits)}`}>
                        {dollars(g.profitUnits)}
                      </strong>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Closing Line Value (CLV) & Sizing Guide */}
          {core.length + risk.length > 0 && (() => {
            const activeClvRows =
              clvDim === 'conviction'
                ? clvBreakdown.byConviction
                : clvDim === 'timing'
                  ? clvBreakdown.byTiming
                  : clvBreakdown.byMarket;
            const sizingPillCls = (action) => {
              if (action === 'SCALE_UP') return 'bg-emerald-500/15 border-emerald-400/40 text-emerald-200';
              if (action === 'TIGHTEN') return 'bg-rose-500/15 border-rose-400/40 text-rose-200';
              return 'bg-slate-800/80 border-slate-700 text-slate-300';
            };
            return (
              <section className="ui-card p-5 space-y-4" aria-labelledby="clv-breakdown-heading">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 id="clv-breakdown-heading" className="text-base font-semibold">
                      Closing Line Value (CLV) &amp; Sizing Guide
                    </h2>
                    <p className="text-xs text-slate-400 mt-0.5">
                      Tracks whether picks consistently beat DraftKings/FanDuel closing prices across markets, conviction tiers, and timing signals.
                    </p>
                  </div>
                  <div className="inline-flex flex-wrap gap-1 p-1 rounded-xl bg-slate-900/80 border border-slate-800" role="group" aria-label="CLV breakdown dimension">
                    {[
                      { id: 'market', label: 'By Market' },
                      { id: 'conviction', label: 'By Conviction' },
                      { id: 'timing', label: 'By Bet Timing' },
                    ].map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        aria-pressed={clvDim === opt.id}
                        onClick={() => setClvDim(opt.id)}
                        className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition cursor-pointer ${
                          clvDim === opt.id ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                {activeClvRows.length === 0 ? (
                  <p className="text-xs text-slate-400">No tracked picks in this view yet.</p>
                ) : (
                  <div role="region" aria-labelledby="clv-breakdown-heading" tabIndex={0} className="overflow-x-auto max-w-full">
                    <table className="w-full text-left border-collapse text-xs">
                      <thead>
                        <tr className="border-b border-slate-800 text-slate-400">
                          <th scope="col" className="sticky left-0 z-10 bg-slate-900/95 py-2 pr-3 font-medium whitespace-nowrap">Bucket</th>
                          <th scope="col" className="py-2 px-2 sm:px-3 text-right font-medium whitespace-nowrap">Tracked</th>
                          <th scope="col" className="py-2 px-2 sm:px-3 text-right font-medium whitespace-nowrap">Beat Close</th>
                          <th scope="col" className="py-2 px-2 sm:px-3 text-right font-medium whitespace-nowrap">Avg CLV</th>
                          <th scope="col" className="py-2 px-2 sm:px-3 text-right font-medium whitespace-nowrap">Edge (¢)</th>
                          <th scope="col" className="py-2 px-2 sm:px-3 text-right font-medium whitespace-nowrap">Record / ROI</th>
                          <th scope="col" className="py-2 pl-2 sm:pl-3 text-right font-medium whitespace-nowrap">Sizing Signal</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {activeClvRows.map((row) => {
                          const hasPts = row.tracked > 0 && row.avgClv !== null;
                          const hasCents = row.centsTracked > 0 && row.avgClvCents !== null;
                          return (
                            <tr key={row.label} className="hover:bg-slate-800/30">
                              <th scope="row" className="sticky left-0 z-10 bg-slate-900/95 py-2.5 pr-3 font-semibold text-slate-100 whitespace-nowrap">{row.label}</th>
                              <td className="py-2.5 px-2 sm:px-3 text-right font-mono text-slate-300 whitespace-nowrap">
                                {row.tracked > 0 ? row.tracked : row.centsTracked}
                              </td>
                              <td className="py-2.5 px-2 sm:px-3 text-right font-mono whitespace-nowrap">
                                {hasPts ? (
                                  <span className={row.beatPct >= 50 ? 'text-emerald-300 font-semibold' : 'text-amber-300'}>
                                    {row.beatPct.toFixed(0)}%
                                  </span>
                                ) : (
                                  <span className="text-slate-500">—</span>
                                )}
                              </td>
                              <td className="py-2.5 px-2 sm:px-3 text-right font-mono whitespace-nowrap">
                                {hasPts ? (
                                  <span className={row.avgClv >= 0 ? 'text-emerald-300 font-semibold' : 'text-rose-300'}>
                                    {`${row.avgClv >= 0 ? '+' : '−'}${Math.abs(row.avgClv).toFixed(2)} pts`}
                                  </span>
                                ) : (
                                  <span className="text-slate-500">—</span>
                                )}
                              </td>
                              <td className="py-2.5 px-2 sm:px-3 text-right font-mono whitespace-nowrap">
                                {hasCents ? (
                                  <span className={row.avgClvCents >= 0 ? 'text-emerald-300 font-semibold' : 'text-rose-300'}>
                                    {`${row.avgClvCents >= 0 ? '+' : '−'}${Math.abs(row.avgClvCents).toFixed(1)}¢`}
                                  </span>
                                ) : (
                                  <span className="text-slate-500">—</span>
                                )}
                              </td>
                              <td className="py-2.5 px-2 sm:px-3 text-right font-mono text-slate-300 whitespace-nowrap">
                                {`${row.wins}–${row.losses}${row.pushes > 0 ? `–${row.pushes}` : ''}`}
                                {row.settled > 0 && (
                                  <span className={`ml-1.5 ${moneyColor(row.profitUnits)}`}>
                                    ({row.roiPct >= 0 ? '+' : ''}{row.roiPct.toFixed(0)}%)
                                  </span>
                                )}
                              </td>
                              <td className="py-2.5 pl-2 sm:pl-3 text-right whitespace-nowrap">
                                <span className={`inline-block rounded-full border px-2 py-0.5 text-[11px] font-semibold ${sizingPillCls(row.sizingAction)}`}>
                                  {row.sizingLabel}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            );
          })()}

          {/* Unified Pick History */}
          <section className="ui-card p-5 space-y-3" aria-labelledby="pick-history-heading">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-3">
                <h2 id="pick-history-heading" className="text-base font-semibold">
                  Pick History
                </h2>
                {fullSeasonMainStats.settled > stats.settled && (
                  <button
                    type="button"
                    aria-pressed={showEarlier}
                    onClick={() => {
                      setShowEarlier((v) => !v);
                      setLimit(30);
                    }}
                    className={`px-2.5 py-1 rounded-lg border text-xs font-medium transition cursor-pointer ${
                      showEarlier
                        ? 'border-indigo-400/50 bg-indigo-500/15 text-indigo-200'
                        : 'border-slate-700 text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                    }`}
                  >
                    {showEarlier ? 'Showing full season' : 'Show earlier versions'}
                  </button>
                )}
              </div>
              <div role="group" aria-label="Filter pick history" className="flex flex-wrap gap-1">
                {historyTabs.map((t) => {
                  const active = historyTab === t.id;
                  return (
                    <button
                      key={t.id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => {
                        setHistoryTab(t.id);
                        setLimit(30);
                      }}
                      className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition cursor-pointer ${
                        active ? 'bg-slate-700 text-white' : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                      }`}
                    >
                      {t.label}
                    </button>
                  );
                })}
              </div>
            </div>
            {ledger(resultsFirst)}
          </section>
        </>
      )}
    </main>
  );
}
