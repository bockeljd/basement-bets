import React, { useEffect, useMemo, useRef, useState } from 'react';
import api from '../api/axios';
import { loadCache } from '../utils/httpCache';
import {
  RefreshCw,
  ArrowUpDown,
  ChevronUp,
  ChevronDown,
  HelpCircle,
  Search,
} from 'lucide-react';
import SpreadDisagreementTracker from '../components/SpreadDisagreementTracker';
import ParlayPerformanceSection from '../components/ParlayPerformanceSection';
import {
  normalizeOutcome,
  isGradedOutcome,
  toEtDay,
  getPerformanceDay,
  getConfidenceBucket,
  getRawOutcome,
  getEffectivePrice,
  normalizeMarketType,
  performanceGroup,
  formatMarketLabel,
  formatMatchup,
  formatPickLabel,
  formatLineAndOdds,
  getNumericEdge,
  dedupeDayRowsByEvent,
  selectTopPicksPerDay,
  computeRecordStats,
  normalizeSport,
  computeRowProfitUnits,
  getRowSeason,
} from '../utils/modelPerformance';
import { computeParlayAnalytics } from '../utils/parlayPerformance';
import { getCurrentNcaamSeasonShort, formatSeasonLabel } from '../utils/ncaamSeason';
import { getOutcomeOutlineClasses } from '../components/today/todayHelpers';

const isPublishedTicket = row => row.source_type === 'canonical_slate' && ['cached', 'full'].includes(row.source);

const formatUnits = (u) => {
  const val = Number(u || 0);
  if (Math.abs(val) < 0.005) return '0.00u';
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}u`;
};

const formatSignedPct = (p, digits = 1) => {
  const val = Number(p || 0);
  if (Math.abs(val) < 0.05) return '0.0%';
  return `${val > 0 ? '+' : ''}${val.toFixed(digits)}%`;
};

const formatOutcomeBadge = (rawOutcome) => {
  const norm = normalizeOutcome(rawOutcome);
  if (norm === 'WON') return { key: 'WON', label: 'Won', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' };
  if (norm === 'LOST') return { key: 'LOST', label: 'Lost', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/30' };
  if (norm === 'PUSH') return { key: 'PUSH', label: 'Push', cls: 'bg-slate-600/25 text-slate-300 border-slate-500/40' };
  if (norm === 'VOID') return { key: 'VOID', label: 'Void', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30' };
  return { key: 'PENDING', label: 'Pending', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/30' };
};

const etDaysAgoIso = (days) => {
  const todayEt = toEtDay(new Date()) || new Date().toISOString().slice(0, 10);
  const dt = new Date(`${todayEt}T12:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() - days);
  return dt.toISOString().slice(0, 10);
};

function PriorReleaseHistory() {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!open) return;
    let active = true;
    setFailed(false);
    api.get('/api/ncaam/release-history')
      .then(({ data }) => { if (active) setRows(data); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [open]);

  return (
    <details className="rounded-xl border border-slate-700 p-3 text-sm"
      onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-semibold">Prior model releases</summary>
      {open && (failed ? <p>Couldn’t load prior tickets. Reopen to retry.</p>
        : rows === null ? <p>Loading tickets…</p>
        : rows.length === 0 ? <p>No tickets have been replaced by a newer release.</p>
        : <ul className="mt-2 divide-y divide-slate-800">
            {rows.map(row => (
              <li key={row.prediction_id} className="py-2">
                <div>{row.away_team} @ {row.home_team} · {row.selection} · {formatLineAndOdds(row)} · {row.book}</div>
                <div className="text-xs text-slate-400">{row.date_et} · v{row.model_version} · Rank {row.rank} · {formatOutcomeBadge(row.outcome).label}</div>
              </li>
            ))}
          </ul>)}
    </details>
  );
}

export default function Picks({ onAddBet }) {
  const cachedInitHistory = loadCache('/api/research/history', { limit: 20000, lookback_days: 400 })?.payload;
  const [history, setHistory] = useState(() => (Array.isArray(cachedInitHistory) ? cachedInitHistory : []));
  const [loading, setLoading] = useState(() => !Array.isArray(cachedInitHistory));
  const [err, setErr] = useState(null);
  const [isGrading, setIsGrading] = useState(false);
  const [gradeMessage, setGradeMessage] = useState(null);
  const [parlayError, setParlayError] = useState(false);
  const parlayRequest = useRef(0);
  const [parlayReport, setParlayReport] = useState(
    () => loadCache('/api/ncaam/parlays/performance-report', { days: 400 })?.payload || null
  );
  const [lastRefreshedAt, setLastRefreshedAt] = useState(null);

  const defaultNcaamSeason = useMemo(() => getCurrentNcaamSeasonShort(), []);

  // Filters & interactive UI state (default to current NCAAM 2026-2027 season)
  const [selectedSport, setSelectedSport] = useState('NCAAM');
  const [selectedSeason, setSelectedSeason] = useState(() => getCurrentNcaamSeasonShort());
  const [windowFilter, setWindowFilter] = useState('ALL');
  const [release, setRelease] = useState('ALL');
  const [marketFilter, setMarketFilter] = useState('ALL');
  const [confFilter, setConfFilter] = useState('ALL');
  const [historyScope, setHistoryScope] = useState('all');
  const [outcomeFilter, setOutcomeFilter] = useState('ALL');
  const [searchQuery, setSearchQuery] = useState('');
  const [historyRowLimit, setHistoryRowLimit] = useState(100);
  const [showExplainer, setShowExplainer] = useState(false);
  const [activeSection, setActiveSection] = useState('core');
  const selectSection = (section) => {
    setActiveSection(section);
    if (section === 'parlays' || section === 'disagreements') setSelectedSport('NCAAM');
    setHistoryScope('all');
    setRelease('ALL');
    setMarketFilter('ALL');
    setConfFilter('ALL');
    setOutcomeFilter('ALL');
    setSearchQuery('');
  };
  const focusTabRefs = useRef({});
  const [sortConfig, setSortConfig] = useState({ key: 'created_at', direction: 'desc' });

  const loadParlays = async () => {
    const request = ++parlayRequest.current;
    setParlayError(false);
    try {
      const { data } = await api.get('/api/ncaam/parlays/performance-report', {
        params: { days: 400 },
      });
      if (request === parlayRequest.current) setParlayReport(data);
    } catch {
      if (request === parlayRequest.current) setParlayError(true);
    }
  };

  const load = async () => {
    const hasCachedRows = Array.isArray(loadCache('/api/research/history', { limit: 20000, lookback_days: 400 })?.payload);
    setLoading(!hasCachedRows && history.length === 0);
    setErr(null);
    void loadParlays();
    try {
      const res = await api.get('/api/research/history', { params: { limit: 20000, lookback_days: 400 } });
      let rows = res.data || [];

      if (!(Array.isArray(rows) && rows.length > 0)) {
        const n = await api
          .get('/api/ncaam/history', { params: { limit: 2000 } })
          .catch(() => ({ data: [] }));
        rows = n.data || [];
      }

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
        if (needsGrade && (!lastAttemptMs || nowMs - lastAttemptMs > 15 * 60 * 1000)) {
          sessionStorage.setItem(cooldownKey, String(nowMs));
          await api.post('/api/research/grade', null, {
            params: { backfill_pending: true, backfill_days: 7, max_grade_rows: 1000 },
          });
          void loadParlays();
          const res2 = await api.get('/api/research/history', { params: { limit: 20000, lookback_days: 400 } });
          rows = res2.data || rows;
        }
      } catch (e) {
        // non-blocking
      }

      setHistory(rows);
      setLastRefreshedAt(new Date());
    } catch (e) {
      if (e?.response?.status === 403) {
        const pass = prompt('Authentication failed. Please enter the Basement Password:');
        if (pass) {
          try {
            localStorage.setItem('basement_password', pass);
          } catch (storageErr) {
            // ignore storage errors
          }
          window.location.reload();
          return;
        }
      }
      setErr(e?.response?.data?.detail || e?.response?.data?.message || e?.message || 'Failed to load model performance');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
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

  // Canonical recommended rows (keeps all actionable bets across every sport)
  const recommendedHistory = useMemo(() => {
    const base = Array.isArray(history) ? history : [];
    const usable = base.filter((h) => {
      if (!h) return false;
      const mt = String(h.market_type || '').toUpperCase();
      if (mt === 'AUTO') return false;
      const pk = formatPickLabel(h);
      const ev = getNumericEdge(h);
      return Boolean((h.id || h.prediction_id || h.event_id) && (pk !== '—' || (ev !== null && ev >= 0.02)));
    });
    return usable.length > 0 ? usable : base;
  }, [history]);

  const sectionHistory = useMemo(() => {
    if (activeSection === 'parlays') return [];
    return recommendedHistory.filter((h) => performanceGroup(h) === activeSection);
  }, [recommendedHistory, activeSection]);

  // Dynamic sport options with counts (scoped to the active core/smart section)
  const availableSports = useMemo(() => {
    const counts = {};
    for (const h of sectionHistory) {
      const sp = normalizeSport(h);
      counts[sp] = (counts[sp] || 0) + 1;
    }
    if (selectedSport !== 'ALL' && counts[selectedSport] === undefined) {
      counts[selectedSport] = 0;
    }
    return Object.entries(counts)
      .map(([sport, count]) => ({ sport, count }))
      .sort((a, b) => b.count - a.count);
  }, [sectionHistory, selectedSport]);

  // Dynamic season options scoped to the active section & sport (descending, newest first)
  const availableSeasons = useMemo(() => {
    const counts = {};
    if (activeSection === 'parlays') {
      for (const item of Array.isArray(parlayReport?.items) ? parlayReport.items : []) {
        const se = String(item?.season || '').trim();
        if (!se) continue;
        counts[se] = (counts[se] || 0) + 1;
      }
      if (counts[defaultNcaamSeason] === undefined) {
        counts[defaultNcaamSeason] = 0;
      }
    } else {
      for (const h of sectionHistory) {
        if (selectedSport !== 'ALL' && normalizeSport(h) !== selectedSport) continue;
        const se = getRowSeason(h);
        if (!se) continue;
        counts[se] = (counts[se] || 0) + 1;
      }
      if (selectedSport === 'NCAAM' && counts[defaultNcaamSeason] === undefined) {
        counts[defaultNcaamSeason] = 0;
      }
    }
    return Object.entries(counts)
      .map(([season, count]) => ({ season, count }))
      .sort((a, b) => b.season.localeCompare(a.season));
  }, [activeSection, parlayReport, sectionHistory, selectedSport, defaultNcaamSeason]);

  const handleSportChange = (nextSport) => {
    setSelectedSport(nextSport);
    setRelease('ALL');
    if (nextSport === 'ALL') {
      setSelectedSeason('ALL');
      return;
    }
    if (selectedSeason === 'ALL') return;
    const sportSeasons = Array.from(
      new Set(
        sectionHistory
          .filter((h) => normalizeSport(h) === nextSport)
          .map((h) => getRowSeason(h))
          .filter(Boolean)
      )
    ).sort((a, b) => b.localeCompare(a));
    if (nextSport === 'NCAAM' && !sportSeasons.includes(defaultNcaamSeason)) {
      sportSeasons.unshift(defaultNcaamSeason);
    }
    if (sportSeasons.length > 0 && !sportSeasons.includes(selectedSeason)) {
      setSelectedSeason(sportSeasons[0]);
    }
  };

  // Dynamic bet type options within active section, sport & season
  const availableMarkets = useMemo(() => {
    const set = new Set();
    for (const h of sectionHistory) {
      if (selectedSport !== 'ALL' && normalizeSport(h) !== selectedSport) continue;
      if (selectedSeason !== 'ALL' && getRowSeason(h) !== selectedSeason) continue;
      set.add(normalizeMarketType(h));
    }
    return Array.from(set).sort();
  }, [sectionHistory, selectedSport, selectedSeason]);

  useEffect(() => {
    if (marketFilter !== 'ALL' && availableMarkets.length > 0 && !availableMarkets.includes(marketFilter)) {
      setMarketFilter('ALL');
    }
  }, [availableMarkets, marketFilter]);

  // 1. Filter by Time Window across all sports first (keeps "By Sport" comparison aligned)
  const windowAllHistory = useMemo(() => {
    const cutoff =
      windowFilter === 'ERA'
        ? '2026-11-16'
        : windowFilter === '90'
          ? etDaysAgoIso(90)
          : windowFilter === '30'
            ? etDaysAgoIso(30)
            : windowFilter === '7'
              ? etDaysAgoIso(7)
              : null;

    if (!cutoff) return recommendedHistory;
    return recommendedHistory.filter((h) => {
      const day = getPerformanceDay(h);
      return Boolean(day && day >= cutoff);
    });
  }, [recommendedHistory, windowFilter]);

  // 2. Filter by selected Sport + Season (still before Top 6, Bet Type, and Confidence)
  const sportSeasonWindowHistory = useMemo(() => {
    return windowAllHistory.filter((h) => {
      if (performanceGroup(h) === 'parlays') return false;
      if (selectedSport !== 'ALL' && normalizeSport(h) !== selectedSport) return false;
      if (selectedSeason !== 'ALL' && getRowSeason(h) !== selectedSeason) return false;
      return true;
    });
  }, [windowAllHistory, selectedSport, selectedSeason]);

  const matchesConfFilter = (row, filterKey) => {
    if (!filterKey || filterKey === 'ALL') return true;
    const tier = String(getConfidenceBucket(row) || '').toUpperCase();
    return tier === filterKey;
  };

  const matchesMarketFilter = (row, mktKey) => {
    if (!mktKey || mktKey === 'ALL') return true;
    return normalizeMarketType(row) === mktKey;
  };

  // 3. Apply Pick Scope (All Recommended vs Top 6 / Day) BEFORE Bet Type & Confidence
  // so Spread + Over / Under + ML === All and High + Medium + Low === All under Top 6 / Day.
  const scopeBaseAllMarketsHistory = useMemo(() => {
    let rows = sportSeasonWindowHistory;
    if (historyScope === 'published') {
      rows = rows.filter(isPublishedTicket);
    } else if (historyScope === 'top6') {
      rows = selectTopPicksPerDay(rows, 6);
    }
    return rows.filter(row => performanceGroup(row) === activeSection);
  }, [activeSection, historyScope, sportSeasonWindowHistory]);

  const scopePreConfHistory = useMemo(() => {
    if (marketFilter === 'ALL') return scopeBaseAllMarketsHistory;
    return scopeBaseAllMarketsHistory.filter((h) => matchesMarketFilter(h, marketFilter));
  }, [scopeBaseAllMarketsHistory, marketFilter]);

  const scopedHistory = useMemo(() => {
    return scopePreConfHistory.filter(row => matchesConfFilter(row, confFilter)
      && (release === 'ALL' || row.model_version === release));
  }, [scopePreConfHistory, confFilter, release]);

  const releases = useMemo(() => [...new Set(scopeBaseAllMarketsHistory.map(r => r.model_version).filter(Boolean))]
    .sort((a,b) => b.localeCompare(a, undefined, { numeric: true })), [scopeBaseAllMarketsHistory]);

  // Precompute true daily rank (#1-#6 per day across all bet types & confidence levels)
  const rankByRowKey = useMemo(() => {
    const byDay = {};
    for (const h of sportSeasonWindowHistory) {
      const day = getPerformanceDay(h) || 'unknown';
      if (!byDay[day]) byDay[day] = [];
      byDay[day].push(h);
    }
    const map = new WeakMap();
    for (const day of Object.keys(byDay)) {
      const uniqueDay = dedupeDayRowsByEvent(byDay[day]);
      uniqueDay.forEach((row, idx) => {
        map.set(row, idx + 1);
      });
    }
    return map;
  }, [sportSeasonWindowHistory]);

  const scopedStats = useMemo(() => computeRecordStats(scopedHistory), [scopedHistory]);

  // Confidence-weighted staking comparison & quick takeaway metrics
  const marketResults = useMemo(() => {
    const grouped = new Map();
    for (const row of scopedHistory) {
      const market = formatMarketLabel(row);
      if (!grouped.has(market)) grouped.set(market, []);
      grouped.get(market).push(row);
    }
    return [...grouped].map(([market, rows]) => ({ market, ...computeRecordStats(rows) }))
      .sort((a, b) => b.settled - a.settled);
  }, [scopedHistory]);

  const parlayAnalytics = useMemo(
    () => computeParlayAnalytics(parlayReport, { selectedSeason, windowFilter: windowFilter === 'ERA' ? 'ALL' : windowFilter }),
    [parlayReport, selectedSeason, windowFilter]
  );

  const pastPendingCount = useMemo(() => {
    const todayEt = toEtDay(new Date());
    return (recommendedHistory || []).filter((h) => {
      const day = getPerformanceDay(h);
      if (!day || day >= todayEt) return false;
      const norm = normalizeOutcome(getRawOutcome(h));
      return !isGradedOutcome(norm) && norm !== 'VOID';
    }).length;
  }, [recommendedHistory]);

  // Yesterday / Latest Graded Slate Recap (preserving canonical slate markers)
  const handleSort = (key) => {
    setSortConfig((prev) => ({
      key,
      direction: prev.key === key && prev.direction === 'desc' ? 'asc' : 'desc',
    }));
  };

  // Outcome + Search + Sort for Bottom Pick History Table
  const filteredAndSortedTableRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();

    const filtered = scopedHistory.filter((h) => {
      const norm = normalizeOutcome(getRawOutcome(h));
      if (outcomeFilter === 'SETTLED') {
        if (norm !== 'WON' && norm !== 'LOST' && norm !== 'PUSH') return false;
      } else if (outcomeFilter === 'WON' && norm !== 'WON') {
        return false;
      } else if (outcomeFilter === 'LOST' && norm !== 'LOST') {
        return false;
      } else if (outcomeFilter === 'PUSH' && norm !== 'PUSH') {
        return false;
      } else if (outcomeFilter === 'VOID' && norm !== 'VOID') {
        return false;
      } else if (outcomeFilter === 'PENDING' && norm !== null) {
        return false;
      }

      if (q) {
        const hay = [
          formatMatchup(h),
          formatPickLabel(h),
          normalizeSport(h),
          formatMarketLabel(h),
          getPerformanceDay(h),
        ]
          .join(' ')
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const { key, direction } = sortConfig;
    return filtered.slice().sort((a, b) => {
      let valA;
      let valB;

      if (key === 'created_at') {
        valA = getPerformanceDay(a) || String(a.analyzed_at || a.start_time || '');
        valB = getPerformanceDay(b) || String(b.analyzed_at || b.start_time || '');
        const cmpDay = direction === 'asc' ? valA.localeCompare(valB) : valB.localeCompare(valA);
        if (cmpDay !== 0) return cmpDay;
        return (rankByRowKey.get(a) ?? 999) - (rankByRowKey.get(b) ?? 999);
      } else if (key === 'sport') {
        valA = normalizeSport(a);
        valB = normalizeSport(b);
      } else if (key === 'matchup') {
        valA = formatMatchup(a);
        valB = formatMatchup(b);
      } else if (key === 'pick') {
        valA = formatPickLabel(a);
        valB = formatPickLabel(b);
      } else if (key === 'edge') {
        valA = getNumericEdge(a) ?? -999;
        valB = getNumericEdge(b) ?? -999;
      } else if (key === 'result') {
        const order = { WON: 4, PUSH: 3, VOID: 2, PENDING: 1, LOST: 0 };
        valA = order[normalizeOutcome(getRawOutcome(a)) || 'PENDING'] ?? 1;
        valB = order[normalizeOutcome(getRawOutcome(b)) || 'PENDING'] ?? 1;
      } else if (key === 'pl') {
        valA = computeRowProfitUnits(a);
        valB = computeRowProfitUnits(b);
      }

      if (typeof valA === 'string' && typeof valB === 'string') {
        return direction === 'asc' ? valA.localeCompare(valB) : valB.localeCompare(valA);
      }
      const numA = Number(valA ?? 0);
      const numB = Number(valB ?? 0);
      return direction === 'asc' ? numA - numB : numB - numA;
    });
  }, [scopedHistory, outcomeFilter, searchQuery, sortConfig, rankByRowKey]);

  const visibleTableRows = useMemo(() => {
    if (historyRowLimit === 'ALL') return filteredAndSortedTableRows;
    return filteredAndSortedTableRows.slice(0, Number(historyRowLimit) || 100);
  }, [filteredAndSortedTableRows, historyRowLimit]);

  const hasNonDefaultFilters =
    selectedSport !== 'NCAAM' ||
    selectedSeason !== defaultNcaamSeason ||
    windowFilter !== 'ALL' ||
    release !== 'ALL' ||
    marketFilter !== 'ALL' ||
    confFilter !== 'ALL' ||
    historyScope !== 'all' ||
    outcomeFilter !== 'ALL' ||
    searchQuery.trim() !== '';

  const resetAllFilters = () => {
    setSelectedSport('NCAAM');
    setSelectedSeason(defaultNcaamSeason);
    setWindowFilter('ALL');
    setRelease('ALL');
    setMarketFilter('ALL');
    setConfFilter('ALL');
    setHistoryScope('all');
    setOutcomeFilter('ALL');
    setSearchQuery('');
  };

  const windowLabel =
    windowFilter === 'ALL'
      ? 'Full season'
      : windowFilter === 'ERA'
        ? 'Nov 16+ Guarded Era'
        : `Last ${windowFilter} Days`;
  const sportLabel = selectedSport === 'ALL' ? 'All Sports' : selectedSport;
  const seasonLabel = formatSeasonLabel(selectedSeason);
  const confLabelMap = {
    HIGH: 'High Conf (80+)',
    MEDIUM: 'Medium Conf (50–79)',
    LOW: 'Low Conf (<50)',
  };
  const filterSummaryText = `${sportLabel} • ${seasonLabel} • ${windowLabel}${marketFilter !== 'ALL' ? ` • ${formatMarketLabel(marketFilter)}` : ''}${confFilter !== 'ALL' ? ` • ${confLabelMap[confFilter] || confFilter}` : ''}`;

  const renderSortIcon = (colKey) => {
    if (sortConfig.key !== colKey) return <ArrowUpDown className="w-3.5 h-3.5 opacity-45 shrink-0" aria-hidden="true" />;
    return sortConfig.direction === 'asc' ? (
      <ChevronUp className="w-3.5 h-3.5 text-indigo-400 shrink-0" aria-hidden="true" />
    ) : (
      <ChevronDown className="w-3.5 h-3.5 text-indigo-400 shrink-0" aria-hidden="true" />
    );
  };

  const renderSortableHeader = (colKey, label, align = 'left') => {
    const isActive = sortConfig.key === colKey;
    const ariaSort = isActive ? (sortConfig.direction === 'asc' ? 'ascending' : 'descending') : undefined;
    return (
      <th scope="col" aria-sort={ariaSort} className={`py-2.5 px-2.5 font-semibold text-xs uppercase tracking-wider text-slate-400 ${align === 'right' ? 'text-right' : 'text-left'}`}>
        <button
          type="button"
          onClick={() => handleSort(colKey)}
          className={`w-full min-h-[26px] inline-flex items-center gap-1.5 rounded px-1 -mx-1 hover:text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400 transition-colors cursor-pointer ${
            align === 'right' ? 'justify-end' : 'justify-start'
          }`}
        >
          <span>{label}</span>
          {renderSortIcon(colKey)}
        </button>
      </th>
    );
  };

  return (
    <div className="space-y-6 pb-12">
      {/* Executive Hero Header */}
      <header className="perf-hero-surface p-5 sm:p-6 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            {lastRefreshedAt && (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border border-slate-700/80 bg-slate-900/75 text-slate-300 text-[11px] font-mono">
                Updated{' '}
                {lastRefreshedAt.toLocaleTimeString('en-US', {
                  timeZone: 'America/New_York',
                  hour: 'numeric',
                  minute: '2-digit',
                })}{' '}
                ET
              </span>
            )}
          </div>
          <h1>Model Performance</h1>
          <p className="text-sm text-slate-300/90 max-w-2xl">
            Review results by pick type, or log a personal bet from its history row.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          <button
            type="button"
            aria-expanded={showExplainer}
            aria-controls="grading-explainer-panel"
            onClick={() => setShowExplainer((prev) => !prev)}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-slate-700/80 bg-slate-950/70 hover:bg-slate-800 text-slate-200 text-sm font-medium focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400 transition-colors cursor-pointer"
          >
            <HelpCircle className="w-4 h-4 text-indigo-400" aria-hidden="true" />
            <span>How Grading Works</span>
          </button>

          <button
            type="button"
            onClick={gradeNow}
            disabled={isGrading || loading}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-indigo-500/45 bg-indigo-500/20 hover:bg-indigo-500/30 disabled:opacity-50 text-indigo-100 text-sm font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400 transition-colors cursor-pointer"
          >
            <RefreshCw className={`w-4 h-4 ${isGrading ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>{isGrading ? 'Grading...' : 'Grade Pending'}</span>
            {pastPendingCount > 0 && (
              <span className="px-1.5 py-0.5 rounded-full bg-amber-500/25 text-amber-200 text-xs font-mono">
                {pastPendingCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={load}
            disabled={loading}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-slate-700 bg-slate-900 hover:bg-slate-800 disabled:opacity-50 text-slate-200 text-sm font-medium focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400 transition-colors cursor-pointer"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>Refresh</span>
          </button>
        </div>
      </header>

      {/* Collapsible Plain-Language Grading Explainer */}
      {showExplainer && (
        <section
          id="grading-explainer-panel"
          aria-labelledby="grading-explainer-heading"
          className="ui-card p-5 sm:p-6 border-indigo-500/30 bg-slate-900/70 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 id="grading-explainer-heading" className="text-base font-bold text-slate-100">
              How Pick Tracking Works
            </h2>
            <button
              type="button"
              onClick={() => setShowExplainer(false)}
              className="text-xs font-medium text-slate-400 hover:text-slate-200 cursor-pointer"
            >
              Hide guide
            </button>
          </div>
          <p>Straight picks risk one unit at the recorded price. Win rate uses wins and losses. ROI divides net units by settled stakes, including pushes. Pending and void tickets contribute no profit.</p>
        </section>
      )}

      {/* Alerts */}
      {gradeMessage && (
        <div role="status" className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">
          {gradeMessage}
        </div>
      )}
      {err && (
        <div role="alert" className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
          {err}
        </div>
      )}

      {/* Section Focus Switcher with Live Portfolio Summary Pills */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-1">
        <div
          role="tablist"
          aria-label="Model performance section view"
          className="perf-tablist border-slate-800/90"
        >
          {[
            { id: 'core', label: 'Core Picks' },
            { id: 'smart', label: 'Smart Risk' },
            { id: 'parlays', label: 'Official Parlays' },
            { id: 'disagreements', label: 'Spread research' },
          ].map((tab, idx, arr) => {
            const active = activeSection === tab.id;
            const onKeyDown = (e) => {
              let nextIdx = null;
              if (e.key === 'ArrowRight') nextIdx = (idx + 1) % arr.length;
              else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + arr.length) % arr.length;
              else if (e.key === 'Home') nextIdx = 0;
              else if (e.key === 'End') nextIdx = arr.length - 1;
              if (nextIdx !== null) {
                e.preventDefault();
                const targetTab = arr[nextIdx];
                selectSection(targetTab.id);
                const el = focusTabRefs.current[targetTab.id];
                el?.focus();
                el?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
              }
            };
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  focusTabRefs.current[tab.id] = el;
                }}
                id={`perf-focus-tab-${tab.id}`}
                role="tab"
                type="button"
                aria-selected={active}
                tabIndex={active ? 0 : -1}
                onKeyDown={onKeyDown}
                onClick={(e) => {
                  selectSection(tab.id);
                  e.currentTarget.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
                }}
                className="perf-tab text-xs sm:text-sm"
              >
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {activeSection !== 'disagreements' && (
        <div className="flex flex-wrap items-end gap-3" aria-label="Performance filters">
          {[
            ...(activeSection === 'parlays' ? [] : [
              ['Sport', selectedSport, handleSportChange, [['ALL','All sports'], ...availableSports.map(s => [s.sport,s.sport])]],
              ['Pick scope', historyScope, setHistoryScope, [['all','All tracked picks'],['published','Published tickets only'],['top6','Historical top 6 per day']]],
            ]),
            ['Season', selectedSeason, setSelectedSeason, [['ALL','All seasons'], ...availableSeasons.map(s => [s.season,formatSeasonLabel(s.season)])]],
            ['Period', windowFilter, setWindowFilter, [['ALL','Full season'],['30','Last 30 days'],['7','Last 7 days']]],
            ...(activeSection === 'parlays' ? [] : [
              ['Model release', release, setRelease, [['ALL','All releases'], ...[...new Set([...releases, ...(release === 'ALL' ? [] : [release])])].map(v => [v,v])]],
              ['Bet type', marketFilter, setMarketFilter, [['ALL','All types'], ...availableMarkets.map(m => [m,formatMarketLabel(m)])]],
              ['Confidence', confFilter, setConfFilter, [['ALL','All levels'],['HIGH','High'],['MEDIUM','Medium'],['LOW','Low']]],
            ]),
          ].map(([label,value,change,options]) => (
            <label key={label} className="grid gap-1 text-xs text-slate-400">{label}
              <select className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-sm text-slate-100" value={value} onChange={e => change(e.target.value)}>
                {options.map(([key,text]) => <option key={key} value={key}>{text}</option>)}
              </select>
            </label>
          ))}
          {hasNonDefaultFilters && <button type="button" onClick={resetAllFilters} className="p-2 text-sm text-indigo-300">Reset filters</button>}
        </div>
      )}

      <div
        id="perf-focus-panel"
        role="tabpanel"
        aria-labelledby={`perf-focus-tab-${activeSection}`}
        className="space-y-10"
      >
        {activeSection === 'disagreements' && <SpreadDisagreementTracker refreshedAt={lastRefreshedAt} />}
        {/* GROUP 1: CORE MODEL DATA & INSIGHTS */}
        {['core','smart'].includes(activeSection) && (
          <section aria-label="Straight pick results" className="space-y-5">
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {[
                ['Net units', scopedStats.settled ? formatUnits(scopedStats.profitUnits) : '—'],
                ['ROI', scopedStats.settled ? formatSignedPct(scopedStats.roiPct) : '—'],
                ['Win rate', scopedStats.decided ? scopedStats.winRate.toFixed(1) + '%' : '—'],
                ['Wins–losses–pushes', scopedStats.wins + '–' + scopedStats.losses + '–' + scopedStats.pushes],
              ].map(([label,value]) => <div key={label} className="ui-card p-4"><dt className="text-sm text-slate-400">{label}</dt><dd className="mt-1 font-mono text-2xl font-semibold">{value}</dd></div>)}
            </dl>
            <p className="text-sm text-slate-400">{scopedStats.settled} settled · {scopedStats.pending} pending · {scopedStats.voids} void · 1 unit per pick</p>
            {marketResults.length > 1 && <section className="ui-card p-4 overflow-x-auto">
              <h2 className="mb-3 font-semibold">Results by bet type</h2>
              <table className="w-full text-left text-sm"><thead><tr>{['Bet type','W–L–P','Pending','Net units','ROI'].map(label => <th key={label} className="p-2 text-slate-400">{label}</th>)}</tr></thead>
                <tbody>{marketResults.map(m => <tr key={m.market} className="border-t border-slate-800"><th className="p-2">{m.market}</th><td>{m.wins}–{m.losses}–{m.pushes}</td><td>{m.pending}</td><td>{m.settled ? formatUnits(m.profitUnits) : '—'}</td><td>{m.settled ? formatSignedPct(m.roiPct) : '—'}</td></tr>)}</tbody>
              </table>
            </section>}
      <article className="ui-card p-5 sm:p-6 space-y-4" aria-labelledby="pick-history-heading">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div>
            <h3 id="pick-history-heading" className="text-lg font-bold text-slate-100">
              Pick History &amp; Results
            </h3>
            <p className="text-xs text-slate-400">
              Showing {visibleTableRows.length.toLocaleString()} of {filteredAndSortedTableRows.length.toLocaleString()} matching picks ({filterSummaryText}).
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Search Box */}
            <search aria-label="Search pick history" className="relative">
              <label htmlFor="pick-search-input" className="sr-only">
                Search matchup or pick
              </label>
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" aria-hidden="true" />
              <input
                id="pick-search-input"
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search team or pick..."
                className="min-h-[38px] w-56 rounded-xl border border-slate-700 bg-slate-950 pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </search>

            {/* Row Limit Pills */}
            <div role="group" aria-label="Rows to display" className="inline-flex items-center gap-1 rounded-xl border border-slate-800 bg-slate-950 p-1">
              {[
                { val: 50, label: '50' },
                { val: 100, label: '100' },
                { val: 'ALL', label: `All (${filteredAndSortedTableRows.length})` },
              ].map((opt) => {
                const active = historyRowLimit === opt.val;
                return (
                  <button
                    key={String(opt.val)}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setHistoryRowLimit(opt.val)}
                    className={`min-h-[30px] px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer transition-colors ${
                      active ? 'bg-indigo-500 text-white' : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Outcome Filter Pills */}
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter picks by outcome">
          {[
            { key: 'ALL', label: 'All' },
            { key: 'SETTLED', label: 'Finished' },
            { key: 'WON', label: 'Won' },
            { key: 'LOST', label: 'Lost' },
            { key: 'PUSH', label: 'Push' },
            { key: 'VOID', label: 'Void' },
            { key: 'PENDING', label: 'Open' },
          ].map((pill) => {
            const active = outcomeFilter === pill.key;
            return (
              <button
                key={pill.key}
                type="button"
                aria-pressed={active}
                onClick={() => setOutcomeFilter(pill.key)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400 transition-colors cursor-pointer ${
                  active
                    ? 'border-indigo-400 bg-indigo-500/20 text-indigo-200'
                    : 'border-slate-800 bg-slate-950/60 text-slate-400 hover:text-slate-200 hover:border-slate-700'
                }`}
              >
                {pill.label}
              </button>
            );
          })}
        </div>

        {/* Sortable Responsive Table */}
        <div
          role="region"
          aria-labelledby="pick-history-heading"
          tabIndex={0}
          className="perf-table-wrapper max-h-[560px] overflow-y-auto rounded-xl border border-slate-800/80"
        >
          <table className="perf-sticky-table perf-pick-table w-full text-left border-collapse text-sm">
            <caption className="sr-only">Pick History and Results ({filterSummaryText})</caption>
            <thead className="bg-slate-950/90 border-b border-slate-800">
              <tr>
                {renderSortableHeader('created_at', 'Date')}
                {renderSortableHeader('sport', 'Sport')}
                {renderSortableHeader('matchup', 'Matchup')}
                {renderSortableHeader('pick', 'Pick & Odds')}
                {renderSortableHeader('edge', 'Edge & Confidence', 'right')}
                {renderSortableHeader('result', 'Result & Score')}
                {renderSortableHeader('pl', 'Profit', 'right')}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {loading && visibleTableRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-sm text-slate-400">
                    Loading model performance history...
                  </td>
                </tr>
              ) : visibleTableRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-sm text-slate-400">
                    No picks match your current filters.
                  </td>
                </tr>
              ) : (
                visibleTableRows.map((h, idx) => {
                  const day = getPerformanceDay(h) || '—';
                  const sp = normalizeSport(h);
                  const matchup = formatMatchup(h);
                  const pickLabel = formatPickLabel(h);
                  const lineOdds = formatLineAndOdds(h);
                  const market = formatMarketLabel(h);
                  const evDec = getNumericEdge(h);
                  const evPct = evDec != null ? evDec * 100 : null;
                  const confTier = getConfidenceBucket(h);
                  const badge = formatOutcomeBadge(getRawOutcome(h));
                  const rowSurface = getOutcomeOutlineClasses(badge.key, 'bet');
                  const profitUnits = computeRowProfitUnits(h);
                  const rankNum = isPublishedTicket(h) ? h.rank : historyScope === 'top6' ? rankByRowKey.get(h) : null;

                  const tierCls =
                    confTier === 'High'
                      ? 'text-emerald-300 bg-emerald-500/10 border-emerald-500/30'
                      : confTier === 'Medium'
                        ? 'text-amber-300 bg-amber-500/10 border-amber-500/30'
                        : 'text-slate-300 bg-slate-800/80 border-slate-700';

                  return (
                    <tr key={h.id || h.prediction_id || `${h.event_id}-${idx}`} className="hover:bg-slate-900/55 transition-colors">
                      <th scope="row" className={`py-2.5 px-2.5 font-mono text-xs text-slate-300 whitespace-nowrap ${rowSurface.stripeCls}`}>{day}</th>
                      <td data-label="Sport" className="py-2.5 px-2.5 whitespace-nowrap">
                        <span className="px-2 py-0.5 rounded-md bg-slate-800 text-slate-200 text-xs font-bold">
                          {sp}
                        </span>
                      </td>
                      <td data-label="Matchup" className="py-2.5 px-2.5 font-medium text-slate-100 max-w-[190px]">
                        <div className="truncate" title={matchup}>
                          {matchup}
                        </div>
                      </td>
                      <td data-label="Pick & Odds" className="py-2.5 px-2.5 max-w-[200px]">
                        <div className="flex items-center gap-1.5">
                          {rankNum && rankNum <= 6 && (
                            <span className="px-1.5 py-0.5 rounded bg-indigo-500/20 text-indigo-300 text-[10px] font-mono font-bold shrink-0">
                              #{rankNum}
                            </span>
                          )}
                          <span className="font-semibold text-indigo-300 truncate" title={`${pickLabel} ${lineOdds}`}>
                            {pickLabel}
                          </span>
                        </div>
                        <div className="text-xs text-slate-400 truncate" title={`${lineOdds} • ${market}`}>
                          {lineOdds} • {market}{h.model_version && ` · v${h.model_version}`}
                        </div>
                        <div className="text-xs text-slate-400">{isPublishedTicket(h) ? 'Published ticket' : 'Model history'}</div>
                      </td>
                      <td data-label="Edge" className="py-2.5 px-2.5 text-right whitespace-nowrap">
                        <div className="font-mono text-xs font-semibold text-slate-200">
                          {evPct != null ? `${evPct >= 0 ? '+' : ''}${evPct.toFixed(1)}% Edge` : '—'}
                        </div>
                        <span className={`inline-block mt-0.5 px-1.5 py-0.5 rounded border text-[10px] font-semibold ${tierCls}`}>
                          {confTier}
                        </span>
                      </td>
                      <td data-label="Result" className="py-2.5 px-2.5 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className={`px-2 py-0.5 rounded-full border text-xs font-semibold ${badge.cls}`}>
                            {badge.label}
                          </span>
                          {h.score && (sp === 'EPL' || String(h.score).trim() !== '0-0') && (
                            <span className="font-mono text-xs text-slate-400">{h.score}</span>
                          )}
                        </div>
                      </td>
                      <td
                        data-label="Profit"
                        className={`py-2.5 px-2.5 text-right font-mono text-xs font-bold whitespace-nowrap ${
                          badge.key === 'WON'
                            ? 'text-emerald-400'
                            : badge.key === 'LOST'
                              ? 'text-rose-400'
                              : 'text-slate-400'
                        }`}
                      >
                        {badge.key === 'PENDING' ? '—' : formatUnits(profitUnits)}
                        {onAddBet && badge.key !== 'VOID' && <button type="button" className="block ml-auto text-xs text-indigo-300 underline" onClick={() => onAddBet({
                          sport: sp, market, game: matchup, pick: pickLabel, odds: getEffectivePrice(h),
                          book: h.book, status: badge.key, placed_at: getPerformanceDay(h),
                        })}>Log bet</button>}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {historyRowLimit !== 'ALL' && visibleTableRows.length < filteredAndSortedTableRows.length && (
          <div className="flex justify-center pt-1">
            <button
              type="button"
              onClick={() =>
                setHistoryRowLimit((prev) =>
                  typeof prev === 'number' ? prev + 100 : 'ALL'
                )
              }
              className="px-4 py-2 rounded-xl border border-slate-700 bg-slate-900 hover:bg-slate-800 text-xs font-semibold text-indigo-200 cursor-pointer transition-colors"
            >
              Show More Rows ({(filteredAndSortedTableRows.length - visibleTableRows.length).toLocaleString()} remaining)
            </button>
          </div>
        )}
      </article>
            {selectedSport === 'NCAAM' && activeSection === 'core' && <PriorReleaseHistory />}
          </section>
        )}

        {/* GROUP 2: PARLAY DATA & INSIGHTS */}
        {activeSection === 'parlays' && (
          <section aria-label="Official parlay results" className="space-y-6">
            {parlayError && <p role="alert">Couldn’t refresh parlay results. Use Refresh to retry.</p>}
            {!parlayReport && !parlayError && <p role="status">Loading parlay results…</p>}
            {parlayReport && <ParlayPerformanceSection
              onAddBet={onAddBet}
              parlayAnalytics={parlayAnalytics}
              selectedSport={selectedSport}
              onSwitchToNcaam={() => handleSportChange('NCAAM')}
              filterSummary={`${sportLabel} • ${seasonLabel} • ${windowLabel}`}
            />}
            {(selectedSport === 'NCAAM' || selectedSport === 'ALL') &&
              parlayReport?.audit_items?.length > 0 && (
              <details className="rounded-xl border border-slate-700 p-4">
                <summary className="cursor-pointer">Publication audit · excluded from official results (all dates)</summary>
                <ul>{parlayReport.audit_items.map(item => (
                  <li key={item.id} className="mt-2 text-sm">
                    {item.date_et} · {item.outcome} · {{
                      after_tip: 'Saved after tipoff',
                      late_pregame: 'Saved less than 30 minutes before tipoff',
                      unverified: 'Publication time could not be verified',
                    }[item.publication_timing]}
                  </li>
                ))}</ul>
              </details>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
