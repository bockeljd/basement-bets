import { Suspense, useEffect, useMemo, useRef, useState } from 'react';
import {
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  Info,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Award,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import api from '../api/axios';
import { loadCache } from '../utils/httpCache';
import { lazyWithRetry } from '../utils/lazyWithRetry';
import TodayDataHealthStrip, { summarizeDataHealth } from '../components/today/TodayDataHealthStrip';
import SlatePublication from '../components/today/SlatePublication';
import TodayPlayCard from '../components/today/TodayPlayCard';
import TodayCloseCallCard from '../components/today/TodayCloseCallCard';

const ParlayRecommendations = lazyWithRetry(() => import('../components/ParlayRecommendations'));
const TodayFullBoardTable = lazyWithRetry(() => import('../components/today/TodayFullBoardTable'));
const TodayMatchupModal = lazyWithRetry(() => import('../components/today/TodayMatchupModal'));
const ModelLogicDialog = lazyWithRetry(() => import('../components/today/ModelLogicDialog'));

const prefetchBoardTab = () => {
  import('../components/today/TodayFullBoardTable').catch(() => {});
};
const prefetchParlaysTab = () => {
  import('../components/ParlayRecommendations').catch(() => {});
};
import {
  getTodayEtStr,
  shiftEtDateStr,
  makeMatchupKey,
  lookupTopPickForGame,
  getConfidenceMeta,
  getRecEv,
  getRecQualityScore,
  hasTop6RiskFlag,
  decodeKenpomHashImport,
  getLiveGameStatus,
  dedupeBoardGames,
  mergeLiveScoresIntoBoard,
  buildCachedAnalysisResult,
  fetchWithRetry,
  mapTopPicksPayload,
  officialSlatePlays,
  sortPlaysByLivePriority,
} from '../components/today/todayHelpers';
import '../styles/todayDashboard.css';

const IS_MLB_SEASON = [2, 3, 4, 5, 6, 7, 8, 9].includes(new Date().getMonth());
const LEAGUES = IS_MLB_SEASON ? ['NCAAM', 'MLB'] : ['NCAAM'];

const lastRefreshFmt = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
});

const formatLastRefreshEt = (isoOrDate) => {
  if (!isoOrDate) return null;
  const raw =
    typeof isoOrDate === 'string' &&
    /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(isoOrDate) &&
    !/(Z|[+-]\d{2}:?\d{2})$/i.test(isoOrDate)
      ? `${isoOrDate.replace(' ', 'T')}Z`
      : isoOrDate;
  const dt = new Date(raw);
  return Number.isFinite(dt.getTime()) ? `${lastRefreshFmt.format(dt)} ET` : null;
};

const Research = ({ onAddBet, bankroll = null, showModelPerformanceTab = true }) => {
  const [edges, setEdges] = useState([]);
  const [boardKey, setBoardKey] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const [toast, setToast] = useState(null); // { tone: 'ok'|'err'|'warn', text }
  const [authPromptOpen, setAuthPromptOpen] = useState(false);
  const [authPassword, setAuthPassword] = useState('');

  const [leagueFilter, setLeagueFilter] = useState('NCAAM');
  const [selectedDate, setSelectedDate] = useState(getTodayEtStr());
  const slateKey = leagueFilter + '/' + selectedDate;
  const boardReady = boardKey === slateKey;
  const [activeSubTab, setActiveSubTab] = useState('top_plays'); // top_plays | board | parlays

  const [rowTopPicks, setRowTopPicks] = useState({});
  const [rowTopPicksByKey, setRowTopPicksByKey] = useState({});
  const [matchupProfiles, setMatchupProfiles] = useState({});
  const [dataHealth, setDataHealth] = useState([]);
  const [dataHealthAlerts, setDataHealthAlerts] = useState(null);
  const [dataHealthErrors, setDataHealthErrors] = useState(null);
  const [publicationStatus, setPublicationStatus] = useState(
    () => loadCache('/api/ncaam/publication-status', { date: getTodayEtStr() })?.payload || null
  );
  const [degradedMode, setDegradedMode] = useState(false);
  const [degradedAsOf, setDegradedAsOf] = useState(null);

  // Top plays controls
  const [pickTypeFilter, setPickTypeFilter] = useState('all'); // all | spread | total | ml | first_half | high_conf | soon
  const [pickViewMode, setPickViewMode] = useState('top6'); // top6 | all
  const [boardInitialFilter, setBoardInitialFilter] = useState('all'); // all | live | picks | nobet | final
  const [boardFilterSignal, setBoardFilterSignal] = useState(0);

  // Modals, popover & rescore state
  const [selectedGame, setSelectedGame] = useState(null);
  const [analysisResult, setAnalysisResult] = useState(null);
  const [correlationResult, setCorrelationResult] = useState(null);
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [isRefreshingDetails, setIsRefreshingDetails] = useState(false);
  const [showModelLogicDialog, setShowModelLogicDialog] = useState(false);
  const [rescoringSlate, setRescoringSlate] = useState(false);
  const [rescoreProgress, setRescoreProgress] = useState('');
  const [toolsFallbackOpen, setToolsFallbackOpen] = useState(false);
  const toolsPopoverRef = useRef(null);
  const tablistRef = useRef(null);
  const scheduleAbortRef = useRef(null);
  const scheduleReqSeqRef = useRef(0);
  const detailsAbortRef = useRef(null);
  const detailsReqSeqRef = useRef(0);
  const lastLiveRefreshRef = useRef(0);

  useEffect(() => {
    return () => {
      scheduleAbortRef.current?.abort();
      detailsAbortRef.current?.abort();
    };
  }, []);

  const supportsPopover =
    typeof HTMLElement !== 'undefined' && Object.hasOwn(HTMLElement.prototype, 'popover');

  const closeToolsPopover = () => {
    try {
      toolsPopoverRef.current?.hidePopover?.();
    } catch {
      // ignore if not open or unsupported
    }
    setToolsFallbackOpen(false);
  };

  const BOARD_DAYS_DEFAULT = leagueFilter === 'NCAAM' ? 1 : (showModelPerformanceTab ? 3 : 1);

  const fetchSchedule = async (opts = {}) => {
    const forceRefresh = Boolean(opts && typeof opts === 'object' && opts.forceRefresh === true);
    scheduleAbortRef.current?.abort();
    const controller = new AbortController();
    scheduleAbortRef.current = controller;
    const reqSeq = ++scheduleReqSeqRef.current;

    const boardParams = { league: leagueFilter, date: selectedDate, days: BOARD_DAYS_DEFAULT };
    const baseTopPicksParams = {
      date: selectedDate,
      days: BOARD_DAYS_DEFAULT,
      limit_games: 250,
    };
    const topPicksParams = forceRefresh ? { ...baseTopPicksParams, refresh: true } : baseTopPicksParams;

    const applyMatchupProfiles = (profilePayload) => {
      const list = profilePayload?.matchups || profilePayload?.profiles;
      if (!Array.isArray(list)) return;
      const mProf = {};
      list.forEach((p) => {
        if (p?.event_id) mProf[p.event_id] = p;
      });
      setMatchupProfiles(mProf);
    };

    // Instant SWR hydration so repeat visits & date/league switches render immediately without skeleton flash.
    let hydratedFromCache = false;
    if (!forceRefresh) {
      const cachedBundle =
        leagueFilter === 'NCAAM'
          ? loadCache('/api/ncaam/today-bundle', baseTopPicksParams)?.payload
          : null;
      if (cachedBundle && Array.isArray(cachedBundle.board)) {
        setEdges(dedupeBoardGames(cachedBundle.board));
        hydratedFromCache = true;
        if (cachedBundle.top_picks?.picks && typeof cachedBundle.top_picks.picks === 'object') {
          const { mapped, mappedByKey } = mapTopPicksPayload(cachedBundle.top_picks.picks);
          setRowTopPicks(mapped);
          setRowTopPicksByKey(mappedByKey);
        }
        if (cachedBundle.publication_status?.day === selectedDate) {
          setPublicationStatus(cachedBundle.publication_status);
        }
        applyMatchupProfiles(cachedBundle.matchup_profiles);
        if (Array.isArray(cachedBundle.data_health?.items)) {
          setDataHealth(cachedBundle.data_health.items);
          if (cachedBundle.data_health.alerts) setDataHealthAlerts(cachedBundle.data_health.alerts);
        }
      } else {
        const cachedBoard = loadCache('/api/board', boardParams);
        if (Array.isArray(cachedBoard?.payload)) {
          setEdges(dedupeBoardGames(cachedBoard.payload));
          hydratedFromCache = true;
        }
        if (leagueFilter === 'NCAAM') {
          const cachedTop =
            loadCache('/api/ncaam/top-picks', baseTopPicksParams) ||
            loadCache('/api/ncaam/top-picks', topPicksParams);
          if (cachedTop?.payload?.picks && typeof cachedTop.payload.picks === 'object') {
            const { mapped, mappedByKey } = mapTopPicksPayload(cachedTop.payload.picks);
            setRowTopPicks(mapped);
            setRowTopPicksByKey(mappedByKey);
          }
          const cachedPub = loadCache('/api/ncaam/publication-status', { date: selectedDate });
          if (cachedPub?.payload?.day === selectedDate) {
            setPublicationStatus(cachedPub.payload);
          } else {
            setPublicationStatus(null);
          }
          const cachedProfiles = loadCache('/api/ncaam/matchup-profiles', { date: selectedDate });
          applyMatchupProfiles(cachedProfiles?.payload);
        }
        const cachedHealth = loadCache('/api/data-health');
        if (Array.isArray(cachedHealth?.payload?.items)) {
          setDataHealth(cachedHealth.payload.items);
          if (cachedHealth.payload.alerts) setDataHealthAlerts(cachedHealth.payload.alerts);
          if (cachedHealth.payload.errors) setDataHealthErrors(cachedHealth.payload.errors);
        }
      }
    }

    if (hydratedFromCache) setBoardKey(slateKey);
    setLoading(!hydratedFromCache);
    setRefreshing(hydratedFromCache || forceRefresh);
    setError(null);
    setDegradedMode(false);
    setDegradedAsOf(null);
    const isCanceledErr = (err) =>
      controller.signal.aborted ||
      err?.code === 'ERR_CANCELED' ||
      err?.name === 'CanceledError' ||
      err?.name === 'AbortError';

    const fetchLegacySchedule = async () => {
      // Secondary metadata fetches run in background so they never block Best Bets / Board paint.
      fetchWithRetry(() => api.get('/api/data-health', { signal: controller.signal }), {
        retries: 1,
        delayMs: 600,
        signal: controller.signal,
      })
        .then((healthRes) => {
          if (controller.signal.aborted || scheduleReqSeqRef.current !== reqSeq) return;
          if (Array.isArray(healthRes?.data?.items)) {
            setDataHealth(healthRes.data.items);
            if (healthRes.data.alerts) setDataHealthAlerts(healthRes.data.alerts);
            if (healthRes.data.errors) setDataHealthErrors(healthRes.data.errors);
          }
        })
        .catch(() => {});

      if (leagueFilter === 'NCAAM') {
        api
          .get('/api/ncaam/matchup-profiles', { params: { date: selectedDate }, signal: controller.signal })
          .then((matchupRes) => {
            if (controller.signal.aborted || scheduleReqSeqRef.current !== reqSeq) return;
            applyMatchupProfiles(matchupRes?.data);
          })
          .catch(() => {});
      }

      const [boardRes, topPicksRes, mlbRes] = await Promise.all([
        fetchWithRetry(() => api.get('/api/board', { params: boardParams, signal: controller.signal }), {
          retries: 1,
          delayMs: 600,
          signal: controller.signal,
        }),
        leagueFilter === 'NCAAM'
          ? fetchWithRetry(
              () => api.get('/api/ncaam/top-picks', { params: topPicksParams, signal: controller.signal }),
              { retries: 1, delayMs: 600, signal: controller.signal }
            ).catch((e) => {
              if (isCanceledErr(e)) throw e;
              return { data: null, _error: e };
            })
          : Promise.resolve({ data: null }),
        leagueFilter === 'MLB'
          ? api.get('/api/mlb/predictions', { params: { lookback_days: BOARD_DAYS_DEFAULT }, signal: controller.signal }).catch(() => ({ data: { predictions: [] } }))
          : Promise.resolve({ data: { predictions: [] } }),
      ]);

      return { boardRes, topPicksRes, mlbRes };
    };

    try {
      let boardRes;
      let topPicksRes;
      let mlbRes = { data: { predictions: [] } };

      if (leagueFilter === 'NCAAM') {
        try {
          const bundleRes = await fetchWithRetry(
            () => api.get('/api/ncaam/today-bundle', { params: topPicksParams, signal: controller.signal }),
            { retries: 1, delayMs: 500, signal: controller.signal }
          );
          if (controller.signal.aborted || scheduleReqSeqRef.current !== reqSeq) return;
          const b = bundleRes?.data;
          if (b && Array.isArray(b.board)) {
            boardRes = { data: b.board };
            topPicksRes = { data: b.top_picks || null };
            if (b.publication_status?.day === selectedDate) {
              setPublicationStatus(b.publication_status);
            }
            applyMatchupProfiles(b.matchup_profiles);
            if (Array.isArray(b.data_health?.items)) {
              setDataHealth(b.data_health.items);
              if (b.data_health.alerts) setDataHealthAlerts(b.data_health.alerts);
            }
          } else {
            ({ boardRes, topPicksRes, mlbRes } = await fetchLegacySchedule());
          }
        } catch (bundleErr) {
          if (isCanceledErr(bundleErr)) throw bundleErr;
          ({ boardRes, topPicksRes, mlbRes } = await fetchLegacySchedule());
        }
      } else {
        ({ boardRes, topPicksRes, mlbRes } = await fetchLegacySchedule());
      }

      if (controller.signal.aborted || scheduleReqSeqRef.current !== reqSeq) return;

      const dedupedBoard = dedupeBoardGames(Array.isArray(boardRes.data) ? boardRes.data : []);
      setEdges(dedupedBoard);
      setBoardKey(slateKey);

      let mapped = {};
      let mappedByKey = {};
      let topPicksNotice = null;

      if (leagueFilter === 'NCAAM') {
        if (topPicksRes?.data?.picks && typeof topPicksRes.data.picks === 'object') {
          ({ mapped, mappedByKey } = mapTopPicksPayload(topPicksRes.data.picks));
          setToast((prev) =>
            prev?.tone === 'warn' && /top-picks|picks cache|saved picks/i.test(prev.text || '') ? null : prev
          );
        } else if (topPicksRes?._error) {
          const cachedTop =
            loadCache('/api/ncaam/top-picks', baseTopPicksParams) ||
            loadCache('/api/ncaam/top-picks', topPicksParams);
          if (cachedTop?.payload?.picks && typeof cachedTop.payload.picks === 'object') {
            ({ mapped, mappedByKey } = mapTopPicksPayload(cachedTop.payload.picks));
            topPicksNotice = { tone: 'warn', text: 'Showing saved picks while live cache reconnects.' };
          } else {
            topPicksNotice = { tone: 'warn', text: 'Board odds loaded, but picks cache is temporarily busy. Click Refresh to retry.' };
          }
        }
      } else if (leagueFilter === 'MLB' && dedupedBoard.length > 0 && Array.isArray(mlbRes?.data?.predictions)) {
        const latestPreds = new Map();
        mlbRes.data.predictions
          .filter((p) => !p.day_et || String(p.day_et).slice(0, 10) === selectedDate)
          .forEach((p) => {
          const key = `${p.away_team || ''}_${p.home_team || ''}_${String(p.market_type || '').toUpperCase()}`;
          const prev = latestPreds.get(key);
          const prevT = prev?.analyzed_at ? new Date(prev.analyzed_at).getTime() : 0;
          const nextT = p?.analyzed_at ? new Date(p.analyzed_at).getTime() : 0;
          if (!prev || nextT > prevT) latestPreds.set(key, p);
        });

        Array.from(latestPreds.values()).forEach((p) => {
          const fakeEid = `mlb-${p.id}`;
          const confVal = Number(p.confidence_0_100 || 0);
          const recObj = {
            rec: {
              bet_type: String(p.market_type || 'ML').toUpperCase(),
              selection: p.selection || p.pick,
              pick: p.pick,
              market_line: p.bet_line,
              fair_line: null,
              price: p.bet_price,
              book: p.book || 'Consensus',
              ev: Number(p.ev_per_unit || 0),
              win_prob: p.win_prob,
              confidence_0_100: confVal,
              confidence_tier: confVal >= 75 ? 'HIGH' : confVal >= 50 ? 'MEDIUM' : 'LOW',
            },
            analyzedAt: p.analyzed_at,
            isActionable: true,
            reason: 'MLB Core Model',
            source: 'MLB Analytics',
            event: {
              home_team: p.home_team || 'Home',
              away_team: p.away_team || 'Away',
              start_time: p.analyzed_at,
              day_et: p.day_et,
              sport: 'MLB',
            },
          };
          mapped[fakeEid] = recObj;
          const k = makeMatchupKey(String(p.day_et || '').slice(0, 10), p.away_team, p.home_team);
          if (k && !mappedByKey[k]) mappedByKey[k] = recObj;
        });
      }

      if (controller.signal.aborted || scheduleReqSeqRef.current !== reqSeq) return;

      setRowTopPicks(mapped);
      setRowTopPicksByKey(mappedByKey);

      if (topPicksNotice) {
        setToast(topPicksNotice);
      }
    } catch (err) {
      if (isCanceledErr(err) || scheduleReqSeqRef.current !== reqSeq) {
        return;
      }
      if (err?.response?.status === 403) {
        setAuthPromptOpen(true);
      }
      try {
        const cachedBoard = loadCache('/api/board', boardParams);
        const cachedTop =
          leagueFilter === 'NCAAM'
            ? loadCache('/api/ncaam/top-picks', baseTopPicksParams) ||
              loadCache('/api/ncaam/top-picks', topPicksParams)
            : null;
        if (cachedBoard?.payload) {
          setEdges(dedupeBoardGames(cachedBoard.payload || []));
          setBoardKey(slateKey);
          setDegradedMode(true);
          setDegradedAsOf(cachedBoard?.at || null);
        }
        if (cachedTop?.payload?.picks) {
          const { mapped, mappedByKey } = mapTopPicksPayload(cachedTop.payload.picks);
          setRowTopPicks(mapped);
          setRowTopPicksByKey(mappedByKey);
        }
        if (!cachedBoard?.payload && !cachedTop?.payload) {
          setError('Failed to load today’s slate. Please try refreshing.');
        }
      } catch {
        setError('Failed to load today’s slate.');
      }
    } finally {
      if (scheduleReqSeqRef.current === reqSeq) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  };

  useEffect(() => {
    fetchSchedule();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leagueFilter, selectedDate]);

  const hasActiveLiveWindow = useMemo(() => {
    if (selectedDate !== getTodayEtStr()) return false;
    const nowMs = Date.now();
    return (edges || []).some((g) => {
      const liveInfo = getLiveGameStatus(g);
      if (liveInfo.isLive) return true;
      if (liveInfo.isFinal) return false;
      const st = g?.start_time ? new Date(g.start_time).getTime() : 0;
      return st > 0 && st <= nowMs + 15 * 60 * 1000 && st >= nowMs - 5 * 3600 * 1000;
    });
  }, [edges, selectedDate]);

  const lastLivePollAtRef = useRef(0);
  const [lastLivePollAt, setLastLivePollAt] = useState(null);
  const [liveNowTick, setLiveNowTick] = useState(() => Date.now());

  useEffect(() => {
    if (!hasActiveLiveWindow || !lastLivePollAt) return undefined;
    const t = setInterval(() => setLiveNowTick(Date.now()), 15000);
    return () => clearInterval(t);
  }, [hasActiveLiveWindow, lastLivePollAt]);

  useEffect(() => {
    if (hasActiveLiveWindow && !lastLivePollAt) {
      setLastLivePollAt(Date.now());
    }
  }, [hasActiveLiveWindow, lastLivePollAt]);

  // Quietly poll live scores (zero-DB ESPN feed every 45s for NCAAM; 3m fallback for other leagues)
  useEffect(() => {
    if (!hasActiveLiveWindow) return undefined;

    let active = true;
    const pollScores = async ({ checkCooldown = false } = {}) => {
      if (typeof document !== 'undefined' && document.hidden) return;
      const nowMs = Date.now();
      if (checkCooldown && nowMs - lastLivePollAtRef.current < 20000) return;
      lastLivePollAtRef.current = nowMs;
      try {
        if (leagueFilter === 'NCAAM') {
          const res = await api.get('/api/ncaam/live-scores', {
            params: { date: selectedDate, days: 1, _t: nowMs },
          });
          if (active && Array.isArray(res?.data?.games)) {
            setEdges((prev) => mergeLiveScoresIntoBoard(prev, res.data.games));
            setLastLivePollAt(Date.now());
          }
        } else {
          const res = await api.get('/api/board', {
            params: { league: leagueFilter, date: selectedDate, days: BOARD_DAYS_DEFAULT, live: true },
          });
          if (active && Array.isArray(res?.data)) {
            setEdges(dedupeBoardGames(res.data));
            setLastLivePollAt(Date.now());
          }
        }
      } catch {
        // Ignore silent live-poll errors
      }
    };

    const intervalMs = leagueFilter === 'NCAAM' ? 45000 : 180000;
    const timer = setInterval(() => {
      void pollScores();
    }, intervalMs);

    const onResume = () => {
      void pollScores({ checkCooldown: true });
    };
    document.addEventListener('visibilitychange', onResume);
    window.addEventListener('focus', onResume);

    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onResume);
      window.removeEventListener('focus', onResume);
    };
  }, [hasActiveLiveWindow, leagueFilter, selectedDate, BOARD_DAYS_DEFAULT]);

  useEffect(() => {
    if (leagueFilter !== 'NCAAM' && activeSubTab === 'parlays') {
      setActiveSubTab('top_plays');
    }
  }, [leagueFilter, activeSubTab]);

  const importKenpomPayload = async (payloadText) => {
    setToast({
      tone: 'warn',
      text: 'Importing KenPom ratings from your browser...',
    });
    try {
      const res = await api.post('/api/admin/kenpom/upload-csv', { csv_text: payloadText });
      try {
        sessionStorage.removeItem('pending_kenpom_import');
      } catch {
        // ignore
      }
      const rows = res?.data?.rows ?? 'all';
      const asof = res?.data?.asof_date ? ` · ${res.data.asof_date}` : '';
      const ds = res?.data?.datasets_synced || {};
      const isPartial =
        Boolean(res?.data?.partial) ||
        (typeof rows === 'number' && rows > 0 && rows < 300 && (ds.ratings > 0 || !Object.keys(ds).length));
      const extras = [
        ds.four_factors > 0 ? 'Four Factors' : null,
        ds.height_experience > 0 ? 'Height/Exp' : null,
        ds.home_court > 0 ? 'HCA' : null,
        ds.player_stats > 0 ? 'Players' : null,
        ds.ref_ratings > 0 ? 'Refs' : null,
        ds.fanmatch_games > 0 ? 'FanMatch' : null,
      ].filter(Boolean);
      const extraMsg = extras.length ? ` + ${extras.join(', ')}` : '';
      const warningsList = Array.isArray(res?.data?.warnings) ? res.data.warnings.filter(Boolean) : [];
      if (isPartial) {
        setToast({
          tone: 'warn',
          text: `Only ${rows} KenPom teams were imported (need 300+ for full D1). Re-drag the updated KenPom bookmarklet or press Cmd+A, Cmd+C on kenpom.com and click Paste KenPom.`,
        });
      } else if (!extras.length && warningsList.length > 0) {
        const hasLoginIssue = warningsList.some((w) => /login_(required|redirect)/i.test(String(w)));
        const hasRateLimit = warningsList.some((w) => /429/i.test(String(w)));
        const whyHint = hasLoginIssue
          ? 'KenPom asked for subscriber login on bonus tabs — log in on kenpom.com first.'
          : hasRateLimit
            ? 'KenPom temporarily rate-limited bonus tabs (429) — wait 2–3 minutes and click the bookmarklet again, or open any bonus tab (e.g. kenpom.com/stats.php) and click it there. Core ratings are already live.'
            : `Bonus tabs skipped (${warningsList.slice(0, 3).join(', ')}).`;
        setToast({
          tone: 'warn',
          text: `KenPom core ratings updated (${rows} teams${asof}), but bonus tables came back empty. ${whyHint}`,
        });
      } else if (ds.ratings === 0 && extras.length > 0) {
        setToast({
          tone: 'ok',
          text: `KenPom bonus tables updated (${extras.join(', ')}${asof}). Refreshing model picks...`,
        });
      } else {
        setToast({
          tone: 'ok',
          text: `KenPom updated (${rows} teams${extraMsg}${asof}). Refreshing model picks...`,
        });
      }
      await fetchSchedule(true);
      return true;
    } catch (err) {
      if (err?.response?.status !== 403) {
        try {
          sessionStorage.removeItem('pending_kenpom_import');
        } catch {
          // ignore
        }
      }
      setToast({
        tone: 'err',
        text: `KenPom import failed: ${err?.response?.data?.detail || err?.message || 'Unknown error'}`,
      });
      return false;
    }
  };

  const handlePasteKenpomClipboard = async () => {
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.readText !== 'function') {
        setShowModelLogicDialog(true);
        setToast({
          tone: 'warn',
          text: 'Clipboard access blocked here — press Cmd+V inside the box to import KenPom.',
        });
        return;
      }
      const text = (await navigator.clipboard.readText()) || '';
      if (text.trim().length < 50 || !/(NetRtg|AdjEM|ORtg|AdjOE|_kp_bundle|\t)/i.test(text)) {
        setShowModelLogicDialog(true);
        setToast({
          tone: 'warn',
          text: 'Copy kenpom.com first (Cmd+A then Cmd+C while viewing kenpom.com), then click Paste Sync.',
        });
        return;
      }
      await importKenpomPayload(text);
    } catch {
      setShowModelLogicDialog(true);
      setToast({
        tone: 'warn',
        text: 'Allow clipboard access or press Cmd+V into the KenPom box below.',
      });
    }
  };

  // Auto-import KenPom ratings when opened via the 1-click browser bookmarklet (#kp_import=...)
  useEffect(() => {
    if (typeof window === 'undefined') return;
    let cancelled = false;

    const runHashImportCheck = () => {
      if (window.location.hash === '#kenpom-bookmarklet') {
        setShowModelLogicDialog(true);
        try {
          window.history.replaceState(null, '', window.location.pathname + window.location.search);
        } catch {
          // ignore
        }
        return;
      }

      let payloadText = null;
      try {
        const fromHash = decodeKenpomHashImport(window.location.hash);
        if (fromHash) {
          payloadText = fromHash;
          sessionStorage.setItem('pending_kenpom_import', fromHash);
          window.history.replaceState(null, '', window.location.pathname + window.location.search);
        } else {
          payloadText = sessionStorage.getItem('pending_kenpom_import');
        }
      } catch (e) {
        setToast({
          tone: 'err',
          text: `Could not read KenPom browser import: ${e?.message || 'invalid payload'}.`,
        });
        try {
          window.history.replaceState(null, '', window.location.pathname + window.location.search);
        } catch {
          // ignore
        }
        return;
      }
      if (!payloadText || cancelled) return;
      importKenpomPayload(payloadText);
    };

    runHashImportCheck();
    window.addEventListener('hashchange', runHashImportCheck);
    return () => {
      cancelled = true;
      window.removeEventListener('hashchange', runHashImportCheck);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleGradeResults = async () => {
    setLoading(true);
    try {
      const res = await api.post('/api/research/grade');
      setToast({
        tone: 'ok',
        text: `Grading complete: ${res?.data?.graded || 0} model predictions updated.`,
      });
      await fetchSchedule({ forceRefresh: true });
    } catch (err) {
      setToast({
        tone: 'err',
        text: `Grading failed: ${err?.response?.data?.detail || err?.message || 'Unknown error'}`,
      });
      setLoading(false);
    }
  };

  const handleRescoreSlate = async () => {
    if (rescoringSlate || leagueFilter !== 'NCAAM') return;
    setRescoringSlate(true);
    setRescoreProgress('Updating odds...');
    setToast(null);
    try {
      let offset = 0;
      let done = false;
      let failedGames = 0;
      let totalOk = 0;
      let eventsTotal = 0;
      if (selectedDate === getTodayEtStr()) {
        const { data } = await api.post('/api/jobs/ingest_odds?scope=ncaam_today');
        if (data?.status !== 'success' && data?.status !== 'skipped') {
          throw new Error('Could not update live sportsbook odds.');
        }
      }
      while (!done) {
        setRescoreProgress(eventsTotal > 0 ? `Scoring ${Math.min(offset, eventsTotal)}/${eventsTotal}...` : 'Updating picks...');
        const res = await api.post('/api/jobs/build_daily_top_picks', null, {
          params: {
            date: selectedDate,
            days: 1,
            offset,
            max_events: 20,
            limit_games: 250,
          },
        });
        const d = res?.data || {};
        eventsTotal = Number(d.events_total || eventsTotal || 0);
        totalOk += Number(d.ok || 0);
        const nextOffset = Number(d.next_offset ?? offset + Number(d.processed || 0));
        failedGames += Number(d.err || 0);
        done = Boolean(d.done);
        if (!done && nextOffset <= offset) throw new Error('Scoring stopped before all games were checked.');
        offset = nextOffset;
        if (eventsTotal > 0) {
          setRescoreProgress(`Scoring ${Math.min(offset, eventsTotal)}/${eventsTotal}...`);
        }
      }
      if (selectedDate === getTodayEtStr()) {
        setRescoreProgress('Updating picks...');
        await api.post('/api/jobs/lock_morning_slate');
      }
      await fetchSchedule({ forceRefresh: true });
      lastLiveRefreshRef.current = Date.now();
      const updatedEt = new Date().toLocaleTimeString('en-US', {
        timeZone: 'America/New_York',
        hour: 'numeric',
        minute: '2-digit',
      });
      setToast({
        tone: failedGames ? 'warn' : 'ok',
        text: `Updated at ${updatedEt} ET — ${totalOk} games checked with fresh odds${failedGames ? ` (${failedGames} skipped)` : ''}.`,
      });
    } catch (err) {
      if (err?.response?.status === 401 || err?.response?.status === 403) {
        setAuthPromptOpen(true);
      }
      setToast({
        tone: 'err',
        text: `Refresh failed: ${err?.response?.data?.detail || err?.message || 'Could not update odds and picks.'}`,
      });
    } finally {
      setRescoringSlate(false);
      setRescoreProgress('');
    }
  };

  const handleSmartRefresh = async () => {
    if (loading || refreshing || rescoringSlate) return;
    if (leagueFilter === 'NCAAM' && selectedDate === getTodayEtStr()) {
      if (Date.now() - lastLiveRefreshRef.current < 120_000) {
        await fetchSchedule({ forceRefresh: true });
        setToast({ tone: 'ok', text: 'Refreshed — odds and picks were just updated.' });
        return;
      }
      await handleRescoreSlate();
      return;
    }
    await fetchSchedule({ forceRefresh: true });
  };

  const handleOpenGameDetails = async (game) => {
    detailsAbortRef.current?.abort();
    const controller = new AbortController();
    detailsAbortRef.current = controller;
    const reqSeq = ++detailsReqSeqRef.current;

    const cachedMeta = lookupTopPickForGame(game, rowTopPicks, rowTopPicksByKey);
    const cachedAnalysis = buildCachedAnalysisResult(game, cachedMeta);

    setSelectedGame(game);
    setCorrelationResult(null);
    setAnalysisResult(cachedAnalysis);
    if (cachedAnalysis) {
      setIsAnalyzing(false);
      setIsRefreshingDetails(true);
    } else {
      setIsAnalyzing(true);
      setIsRefreshingDetails(false);
    }

    const isCanceledErr = (err) =>
      controller.signal.aborted ||
      err?.code === 'ERR_CANCELED' ||
      err?.name === 'CanceledError' ||
      err?.name === 'AbortError';

    try {
      const [analysisRes, corrRes] = await Promise.all([
        api.post(
          '/api/ncaam/analyze',
          { event_id: game.id },
          { signal: controller.signal, timeout: 15000 }
        ),
        api
          .get('/api/ncaam/correlations/game', {
            params: { event_id: game.id },
            signal: controller.signal,
            timeout: 15000,
          })
          .catch(() => ({ data: null })),
      ]);

      if (controller.signal.aborted || detailsReqSeqRef.current !== reqSeq) return;

      const apiData = analysisRes.data;
      const apiTop = (apiData?.recommendations || [])[0] || null;
      const latestCachedMeta = lookupTopPickForGame(game, rowTopPicks, rowTopPicksByKey);
      const cachedTop = latestCachedMeta?.rec || null;
      const merged =
        !apiTop && cachedTop
          ? {
              ...(apiData || {}),
              recommendations: [cachedTop],
              headline: `${apiData?.headline || 'Cached top play'} — using stored snapshot`,
            }
          : apiData;
      setAnalysisResult(merged);
      setCorrelationResult(corrRes?.data || null);

      const freshRec = (merged?.recommendations || [])[0] || null;
      const freshCtx =
        merged?.context ||
        (() => {
          try {
            return typeof merged?.context_json === 'string' ? JSON.parse(merged.context_json) : merged?.context_json || null;
          } catch {
            return null;
          }
        })();
      setRowTopPicks((prev) => ({
        ...prev,
        [game.id]: {
          ...(prev[game.id] || {}),
          rec: freshRec,
          isActionable: Boolean(freshRec),
          reason: freshRec ? null : (merged?.block_reason || merged?.headline || prev[game.id]?.reason || null),
          context: freshCtx || prev[game.id]?.context || null,
          model_version: merged?.model_version || prev[game.id]?.model_version || null,
          analyzedAt: merged?.analyzed_at || prev[game.id]?.analyzedAt || null,
        },
      }));
    } catch (err) {
      if (isCanceledErr(err) || detailsReqSeqRef.current !== reqSeq) return;
      if (!cachedAnalysis) {
        setToast({
          tone: 'err',
          text: `Failed to analyze ${game.away_team} @ ${game.home_team}: ${err?.response?.data?.detail || err?.message || 'timeout'}`,
        });
      }
    } finally {
      if (detailsReqSeqRef.current === reqSeq) {
        setIsAnalyzing(false);
        setIsRefreshingDetails(false);
      }
    }
  };

  // Build deduplicated list of actionable top plays for Today's Top Plays tab
  const { actionablePlays, slateSummary } = useMemo(() => {
    const gamesForLeague = (edges || []).filter((e) => !leagueFilter || e.sport === leagueFilter);
    const seenIds = new Set();
    const plays = [];

    // First match against board events (so start_time & live scores come through cleanly)
    gamesForLeague.forEach((game) => {
      const meta = lookupTopPickForGame(game, rowTopPicks, rowTopPicksByKey);
      if (meta?.isActionable && meta.rec) {
        seenIds.add(game.id);
        plays.push({
          id: game.id,
          game,
          analyzedAt: meta.analyzedAt,
          locked: Boolean(meta.locked),
          lockedAt: meta.lockedAt || null,
          lockedRank: meta.lockedRank ?? null,
          liveQuote: meta.liveQuote || null,
          rec: meta.rec,
          context: meta.context || null,
          conf: getConfidenceMeta(meta.rec),
        });
      }
    });

    // Also surface any actionable stored picks whose event isn't on the active filtered board slice
    Object.entries(rowTopPicks || {}).forEach(([eid, meta]) => {
      if (seenIds.has(eid) || !meta?.isActionable || !meta?.rec) return;
      const ev = meta.event || {};
      const matchBoard = gamesForLeague.find(
        (g) =>
          makeMatchupKey(g.day_et, g.away_team, g.home_team) ===
          makeMatchupKey(ev.day_et, ev.away_team, ev.home_team)
      );
      if (matchBoard && seenIds.has(matchBoard.id)) return;
      const synthGame = matchBoard || {
        id: eid,
        sport: ev.sport || leagueFilter,
        home_team: ev.home_team || 'Home',
        away_team: ev.away_team || 'Away',
        start_time: ev.start_time || null,
        day_et: ev.day_et || selectedDate,
      };
      seenIds.add(eid);
      plays.push({
        id: eid,
        game: synthGame,
        analyzedAt: meta.analyzedAt,
        locked: Boolean(meta.locked),
        lockedAt: meta.lockedAt || null,
        lockedRank: meta.lockedRank ?? null,
        liveQuote: meta.liveQuote || null,
        rec: meta.rec,
        context: meta.context || null,
        conf: getConfidenceMeta(meta.rec),
      });
    });

    plays.sort((a, b) => {
      const lockA = a.locked ? 0 : 1;
      const lockB = b.locked ? 0 : 1;
      if (lockA !== lockB) return lockA - lockB;
      if (a.locked && b.locked && a.lockedRank != null && b.lockedRank != null && a.lockedRank !== b.lockedRank) {
        return Number(a.lockedRank) - Number(b.lockedRank);
      }
      const riskA = hasTop6RiskFlag(a.rec) ? 1 : 0;
      const riskB = hasTop6RiskFlag(b.rec) ? 1 : 0;
      if (riskA !== riskB) return riskA - riskB;
      const qDiff = getRecQualityScore(b.rec) - getRecQualityScore(a.rec);
      if (Math.abs(qDiff) > 1e-6) return qDiff;
      return (getRecEv(b.rec) ?? -999) - (getRecEv(a.rec) ?? -999);
    });

    const highConf = plays.filter((p) => p.conf.tier === 'HIGH').length;
    const liveGamesList = gamesForLeague.filter((g) => getLiveGameStatus(g).isLive);
    const liveCount = liveGamesList.length;
    const liveTrendingWinCount = liveGamesList.filter((g) => {
      const meta = lookupTopPickForGame(g, rowTopPicks, rowTopPicksByKey);
      const targetRec = meta?.rec || meta?.context?.closest_lean || null;
      if (!targetRec) return false;
      const status = getLiveGameStatus(g, targetRec, meta?.context || null);
      return status.trendVerdict === 'TRENDING_WIN';
    }).length;
    const sharpCount = plays.filter((p) => {
      const tags = Array.isArray(p.rec?.movement_tags) ? p.rec.movement_tags : [];
      return tags.includes('sharp_backing') || tags.includes('rlm_confirmed');
    }).length;
    let staleOddsCount = 0;
    let unlinedCount = 0;
    let trueNoBetCount = 0;
    gamesForLeague.forEach((game) => {
      const meta = lookupTopPickForGame(game, rowTopPicks, rowTopPicksByKey);
      if (!meta || meta.isActionable) return;
      const rLow = String(meta.reason || '').toLowerCase();
      if (meta.odds_status === 'stale_odds' || rLow.includes('stale')) {
        staleOddsCount += 1;
      } else if (meta.odds_status === 'unlined' || rLow.includes('no line') || rLow.includes('waiting') || rLow.includes('unlined')) {
        unlinedCount += 1;
      } else {
        trueNoBetCount += 1;
      }
    });

    return {
      actionablePlays: plays,
      slateSummary: {
        totalGames: gamesForLeague.length,
        actionableCount: plays.length,
        highConfCount: highConf,
        sharpCount,
        liveCount,
        liveTrendingWinCount,
        staleOddsCount,
        unlinedCount,
        trueNoBetCount,
      },
    };
  }, [edges, leagueFilter, rowTopPicks, rowTopPicksByKey, selectedDate]);

  const top6SlatePlays = useMemo(
    () => leagueFilter === 'NCAAM'
      ? officialSlatePlays(
          publicationStatus?.day === selectedDate ? publicationStatus.picks : [],
          edges,
          rowTopPicks,
          publicationStatus?.day === selectedDate ? publicationStatus.provisional : []
        )
      : actionablePlays.filter(({ rec }) => !hasTop6RiskFlag(rec)).slice(0, 6),
    [leagueFilter, publicationStatus, selectedDate, edges, rowTopPicks, actionablePlays]
  );

  // Apply Pick Scope (Top 6 vs All Picks) BEFORE sub-filtering by Spread/Total/High Conf/Soon,
  // matching Model Performance so sub-filters inspect the Top 6 slate rather than promoting #7+.
  const scopedTopPlays = useMemo(() => {
    const base = pickViewMode === 'top6' ? top6SlatePlays : actionablePlays;
    return base.map((item, idx) => ({ ...item, slateRank: idx + 1 }));
  }, [pickViewMode, top6SlatePlays, actionablePlays]);

  const filteredTopPlays = useMemo(() => {
    const nowMs = Date.now();
    const filtered = scopedTopPlays.filter(({ game, rec, conf, context }) => {
      const mkt = String(rec?.bet_type || rec?.market_type || '').toUpperCase();
      if (pickTypeFilter === 'live') return getLiveGameStatus(game, rec, context).isLive;
      if (pickTypeFilter === 'spread') return mkt === 'SPREAD' || mkt === 'SPREAD_1H';
      if (pickTypeFilter === 'total') return mkt === 'TOTAL' || mkt === 'TOTAL_1H';
      if (pickTypeFilter === 'ml') return mkt === 'MONEYLINE' || mkt === 'ML';
      if (pickTypeFilter === 'first_half') return mkt === 'SPREAD_1H' || mkt === 'TOTAL_1H';
      if (pickTypeFilter === 'high_conf') return conf.tier === 'HIGH';
      if (pickTypeFilter === 'soon') {
        const st = game?.start_time ? new Date(game.start_time).getTime() : 0;
        return st > nowMs - 30 * 60000 && st <= nowMs + 3 * 3600 * 1000;
      }
      return true;
    });
    return sortPlaysByLivePriority(filtered);
  }, [scopedTopPlays, pickTypeFilter]);

  const pickFilterCounts = useMemo(() => {
    const nowMs = Date.now();
    let live = 0;
    let spread = 0;
    let total = 0;
    let ml = 0;
    let first_half = 0;
    let high_conf = 0;
    let soon = 0;
    scopedTopPlays.forEach(({ game, rec, conf, context }) => {
      if (getLiveGameStatus(game, rec, context).isLive) live += 1;
      const mkt = String(rec?.bet_type || rec?.market_type || '').toUpperCase();
      if (mkt === 'SPREAD' || mkt === 'SPREAD_1H') spread += 1;
      else if (mkt === 'TOTAL' || mkt === 'TOTAL_1H') total += 1;
      else if (mkt === 'MONEYLINE' || mkt === 'ML') ml += 1;
      if (mkt === 'SPREAD_1H' || mkt === 'TOTAL_1H') first_half += 1;
      if (conf.tier === 'HIGH') high_conf += 1;
      const st = game?.start_time ? new Date(game.start_time).getTime() : 0;
      if (st > nowMs - 30 * 60000 && st <= nowMs + 3 * 3600 * 1000) soon += 1;
    });
    return {
      all: scopedTopPlays.length,
      live,
      high_conf,
      spread,
      total,
      ml,
      first_half,
      soon,
    };
  }, [scopedTopPlays]);

  const closestLeans = useMemo(() => {
    const gamesForLeague = (edges || []).filter((e) => !leagueFilter || e.sport === leagueFilter);
    const leans = [];
    gamesForLeague.forEach((game) => {
      const meta = lookupTopPickForGame(game, rowTopPicks, rowTopPicksByKey);
      if (meta?.isActionable || meta?.locked) return;
      const ctx = meta?.context || null;
      const lean = ctx?.closest_lean || null;
      if (!lean || !lean.selection) return;
      const evVal = lean.ev != null ? Number(lean.ev) : null;
      const edgePts = lean.edge_points != null ? Number(lean.edge_points) : 0;
      if ((evVal !== null && evVal > 0) || Math.abs(edgePts) >= 0.8) {
        leans.push({
          id: game.id,
          game,
          meta,
          ctx,
          lean,
          evVal: evVal ?? -999,
          edgePts,
        });
      }
    });
    leans.sort((a, b) => {
      if (a.evVal !== b.evVal) return b.evVal - a.evVal;
      return Math.abs(b.edgePts) - Math.abs(a.edgePts);
    });
    return leans.slice(0, 6);
  }, [edges, leagueFilter, rowTopPicks, rowTopPicksByKey]);

  const healthSummary = useMemo(
    () => summarizeDataHealth(dataHealth, edges, leagueFilter),
    [dataHealth, edges, leagueFilter]
  );
  const showDataHealthAlert =
    !loading &&
    (dataHealthErrors?.open_24h > 0 ||
      (dataHealth.length > 0 &&
        (!healthSummary.feedsHealthy || (leagueFilter === 'NCAAM' && !healthSummary.kenpomOk))));

  const picksReady = leagueFilter === 'NCAAM' && pickViewMode === 'top6'
    ? publicationStatus?.day === selectedDate && (Array.isArray(publicationStatus.picks) || Array.isArray(publicationStatus.provisional))
    : boardReady && !loading;
  const tabs = useMemo(() => {
    const base = [
      { id: 'board', label: boardReady ? `All Games (${slateSummary.totalGames})` : 'All Games' },
      { id: 'top_plays', label: picksReady ? `Best Bets (${scopedTopPlays.length})` : 'Best Bets' },
    ];
    if (leagueFilter === 'NCAAM') {
      base.push({ id: 'parlays', label: 'Parlays' });
    }
    return base;
  }, [boardReady, picksReady, scopedTopPlays.length, slateSummary.totalGames, leagueFilter]);

  useEffect(() => {
    const activeBtn = tablistRef.current?.querySelector(`[data-tab-id="${activeSubTab}"]`);
    if (activeBtn && typeof activeBtn.scrollIntoView === 'function') {
      activeBtn.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }, [activeSubTab]);

  const handleTabListKeyDown = (e) => {
    const keys = ['ArrowRight', 'ArrowLeft', 'Home', 'End'];
    if (!keys.includes(e.key) || tabs.length === 0) return;
    const focusedIndex = tabs.findIndex(
      (t) => t.id === document.activeElement?.getAttribute?.('data-tab-id')
    );
    if (focusedIndex === -1) return;
    e.preventDefault();
    let nextIdx = focusedIndex;
    if (e.key === 'ArrowRight') nextIdx = (focusedIndex + 1) % tabs.length;
    else if (e.key === 'ArrowLeft') nextIdx = (focusedIndex - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = tabs.length - 1;
    const nextBtn = tablistRef.current?.querySelector(`[data-tab-id="${tabs[nextIdx].id}"]`);
    nextBtn?.focus();
  };

  const activeSelectedGame = selectedGame
    ? (edges.find((g) => g.id === selectedGame.id) || selectedGame)
    : null;

  return (
    <div className="space-y-5 pb-12">
      {/* Inline auth banner (replaces window.prompt) */}
      {authPromptOpen && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-950/35 p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
          <span className="text-amber-200 font-medium">
            Session authentication required to load protected research endpoints.
          </span>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!authPassword.trim()) return;
              localStorage.setItem('basement_password', authPassword.trim());
              setAuthPromptOpen(false);
              setAuthPassword('');
              fetchSchedule();
            }}
            className="flex items-center gap-2"
          >
            <label htmlFor="today-auth-input" className="sr-only">
              Basement Password
            </label>
            <input
              id="today-auth-input"
              type="password"
              value={authPassword}
              onChange={(e) => setAuthPassword(e.target.value)}
              placeholder="Password..."
              className="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-slate-100"
            />
            <button
              type="submit"
              className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-white font-semibold cursor-pointer"
            >
              Unlock
            </button>
          </form>
        </div>
      )}

      {/* Dismissible Status Toast (replaces alert()) */}
      {toast && (
        <div
          role="status"
          className={`rounded-xl border px-4 py-2.5 text-xs flex items-center justify-between gap-3 ${
            toast.tone === 'ok'
              ? 'border-emerald-500/35 bg-emerald-950/35 text-emerald-200'
              : toast.tone === 'warn'
                ? 'border-amber-500/35 bg-amber-950/35 text-amber-200'
                : 'border-rose-500/35 bg-rose-950/35 text-rose-200'
          }`}
        >
          <div className="flex items-center gap-2">
            {toast.tone === 'ok' ? (
              <CheckCircle2 size={15} aria-hidden="true" />
            ) : (
              <AlertCircle size={15} aria-hidden="true" />
            )}
            <span>{toast.text}</span>
          </div>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setToast(null)}
            className="text-slate-400 hover:text-white cursor-pointer"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Degraded Cache Notice */}
      {degradedMode && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-950/25 px-4 py-2 text-xs text-amber-200">
          Showing cached slate snapshot{degradedAsOf ? ` from ${new Date(degradedAsOf).toLocaleTimeString()}` : ''}. Live feed refresh will resume automatically.
        </div>
      )}

      {/* Streamlined Single-Row Page Header & Core Controls */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl sm:text-2xl font-bold text-white tracking-tight">
              Today&apos;s Picks
            </h2>
            {slateSummary.liveCount > 0 && (
              <button
                type="button"
                onClick={() => {
                  setBoardInitialFilter('live');
                  setBoardFilterSignal((n) => n + 1);
                  setActiveSubTab('board');
                }}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rose-500/15 hover:bg-rose-500/25 border border-rose-500/35 text-xs text-rose-300 font-semibold cursor-pointer transition-colors"
              >
                <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                <span>
                  {slateSummary.liveCount} live now
                  {slateSummary.liveTrendingWinCount > 0 ? ` (${slateSummary.liveTrendingWinCount} winning pace)` : ''}
                </span>
              </button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {LEAGUES.length > 1 && (
            <div
              role="group"
              aria-label="Select sport"
              className="inline-flex items-center gap-1 rounded-xl bg-slate-900 border border-slate-700 p-0.5 min-h-[36px]"
            >
              {LEAGUES.map((lg) => {
                const active = leagueFilter === lg;
                return (
                  <button
                    key={lg}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setLeagueFilter(lg)}
                    className={`px-2.5 py-1 rounded-lg text-xs font-bold transition-colors cursor-pointer ${
                      active
                        ? 'bg-indigo-600 text-white shadow-sm'
                        : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800/70'
                    }`}
                  >
                    {lg}
                  </button>
                );
              })}
            </div>
          )}

          <div className="flex items-center min-w-0 max-w-full rounded-xl bg-slate-900 border border-slate-700 p-0.5 min-h-[36px]">
            <button
              type="button"
              aria-label="Previous day"
              onClick={() => setSelectedDate((d) => shiftEtDateStr(d, -1))}
              className="p-1.5 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 cursor-pointer"
            >
              <ChevronLeft size={14} aria-hidden="true" />
            </button>
            <label htmlFor="today-date-picker" className="sr-only">
              Select date
            </label>
            <div className="relative flex items-center px-1 min-w-0">
              <Calendar size={13} className="text-slate-400 mr-1.5 pointer-events-none shrink-0" aria-hidden="true" />
              <input
                id="today-date-picker"
                type="date"
                value={selectedDate}
                onChange={(e) => e.target.value && setSelectedDate(e.target.value)}
                className="bg-transparent text-xs font-mono font-semibold text-slate-100 focus:outline-none min-w-0 max-w-[132px] sm:max-w-none"
              />
            </div>
            <button
              type="button"
              aria-label="Next day"
              onClick={() => setSelectedDate((d) => shiftEtDateStr(d, 1))}
              className="p-1.5 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 cursor-pointer"
            >
              <ChevronRight size={14} aria-hidden="true" />
            </button>
          </div>

          {selectedDate !== getTodayEtStr() && (
            <button
              type="button"
              onClick={() => setSelectedDate(getTodayEtStr())}
              className="min-h-[36px] px-2.5 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-indigo-200 cursor-pointer"
            >
              Today
            </button>
          )}

          <div className="flex items-center gap-2">
            {(() => {
              const lastRefreshRaw =
                publicationStatus?.day === selectedDate
                  ? publicationStatus?.evaluation?.latest_computed_at ||
                    publicationStatus?.updated_at ||
                    publicationStatus?.locked_at
                  : null;
              const lastRefreshText = formatLastRefreshEt(lastRefreshRaw);
              return lastRefreshText ? (
                <span className="text-xs text-slate-400 whitespace-nowrap">
                  Updated {lastRefreshText}
                </span>
              ) : null;
            })()}
            <button
              type="button"
              onClick={handleSmartRefresh}
              disabled={loading || refreshing || rescoringSlate}
              title={
                leagueFilter === 'NCAAM' && selectedDate === getTodayEtStr()
                  ? "Pull latest odds and update today's picks"
                  : 'Reload games and results'
              }
              className="min-h-[36px] inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-100 cursor-pointer disabled:opacity-50"
            >
              <RefreshCw size={13} className={loading || refreshing || rescoringSlate ? 'animate-spin' : ''} aria-hidden="true" />
              <span>{rescoringSlate ? (rescoreProgress || 'Updating...') : refreshing ? 'Refreshing...' : 'Refresh'}</span>
            </button>
          </div>

          <div>
            <button
              type="button"
              {...(supportsPopover ? { popovertarget: 'today-tools-popover' } : {})}
              onClick={!supportsPopover ? () => setToolsFallbackOpen((v) => !v) : undefined}
              className={`min-h-[36px] inline-flex items-center gap-2 px-3 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer transition ${
                showDataHealthAlert
                  ? 'border-amber-500/45 bg-amber-500/15 hover:bg-amber-500/25 text-amber-200'
                  : 'border-slate-700 bg-slate-900 hover:bg-slate-800 text-slate-200'
              }`}
            >
              <span
                className={`w-2 h-2 rounded-full ${
                  showDataHealthAlert
                    ? 'bg-amber-400'
                    : 'bg-emerald-400'
                }`}
                aria-hidden="true"
              />
              <SlidersHorizontal size={13} aria-hidden="true" />
              <span>Data &amp; Tools</span>
            </button>

            <div
              id="today-tools-popover"
              ref={toolsPopoverRef}
              popover="auto"
              aria-label="Slate data sources and tools"
              className={`today-tools-popover space-y-3 ${toolsFallbackOpen && !supportsPopover ? ':popover-open' : ''}`}
            >
              <div className="flex items-center justify-between gap-2 pb-2 border-b border-slate-800">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-300">
                  Data &amp; Slate Tools
                </span>
                <button
                  type="button"
                  onClick={closeToolsPopover}
                  aria-label="Close Data & Tools panel"
                  className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 cursor-pointer"
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </div>

              <div className="grid grid-cols-1 gap-2">
                <button
                  type="button"
                  onClick={() => {
                    closeToolsPopover();
                    handleGradeResults();
                  }}
                  disabled={loading}
                  className="w-full min-h-[36px] inline-flex items-center justify-between px-3 py-2 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-500/35 text-xs font-semibold text-emerald-200 cursor-pointer disabled:opacity-50"
                >
                  <span className="inline-flex items-center gap-2">
                    <Award size={13} aria-hidden="true" />
                    <span>Grade Past Results</span>
                  </span>
                  <span className="text-[11px] text-emerald-300/80 font-normal">Score finished games</span>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    closeToolsPopover();
                    setShowModelLogicDialog(true);
                  }}
                  className="w-full min-h-[36px] inline-flex items-center justify-between px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-100 cursor-pointer"
                >
                  <span className="inline-flex items-center gap-2">
                    <Info size={13} className="text-sky-400" aria-hidden="true" />
                    <span>How Our Picks Work</span>
                  </span>
                  <span className="text-[11px] text-slate-400 font-normal">Model rules &amp; help</span>
                </button>
              </div>

              <div className="pt-2 border-t border-slate-800">
                <TodayDataHealthStrip
                  embedded
                  dataHealth={dataHealth}
                  alertStatus={dataHealthAlerts}
                  errorSummary={dataHealthErrors}
                  onErrorsResolved={() => setDataHealthErrors({ open_24h: 0, total_open: 0, items: [] })}
                  edges={edges}
                  leagueFilter={leagueFilter}
                  onOpenKenpomUpload={() => {
                    closeToolsPopover();
                    setShowModelLogicDialog(true);
                  }}
                  onPasteKenpomClipboard={() => {
                    closeToolsPopover();
                    handlePasteKenpomClipboard();
                  }}
                />
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Show a compact alert ONLY when NCAAM KenPom ratings actually loaded and need an update */}
      {leagueFilter === 'NCAAM' && !error && dataHealth.length > 0 && !healthSummary.kenpomOk && !loading && (
        <div className="rounded-xl border border-amber-500/35 bg-amber-950/25 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-xs text-amber-200">
          <span>KenPom ratings need a quick update for full model accuracy today.</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handlePasteKenpomClipboard}
              className="px-2.5 py-1 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 font-semibold text-emerald-200 cursor-pointer"
            >
              Paste KenPom
            </button>
            <button
              type="button"
              onClick={() => setShowModelLogicDialog(true)}
              className="px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 font-semibold text-amber-100 cursor-pointer"
            >
              Update KenPom
            </button>
          </div>
        </div>
      )}

      {/* Single-Row Underline-Indicated Tabs */}
      <div
        ref={tablistRef}
        role="tablist"
        aria-label="Today views"
        onKeyDown={handleTabListKeyDown}
        className="today-tablist"
      >
        {tabs.map((tab) => {
          const selected = activeSubTab === tab.id;
          return (
            <button
              key={tab.id}
              id={`today-tab-${tab.id}`}
              data-tab-id={tab.id}
              type="button"
              role="tab"
              tabIndex={selected ? 0 : -1}
              aria-selected={selected}
              onMouseEnter={tab.id === 'board' ? prefetchBoardTab : tab.id === 'parlays' ? prefetchParlaysTab : undefined}
              onFocus={tab.id === 'board' ? prefetchBoardTab : tab.id === 'parlays' ? prefetchParlaysTab : undefined}
              onClick={(e) => {
                setActiveSubTab(tab.id);
                e.currentTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' });
              }}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* Main Error */}
      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/35 p-4 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Active Tab Panel */}
      {activeSubTab === 'top_plays' && (
        <section role="tabpanel" aria-labelledby="today-tab-top_plays" className="space-y-5">
          {leagueFilter === 'NCAAM' && (
            <SlatePublication
              day={selectedDate}
              initialData={publicationStatus}
              onUpdate={setPublicationStatus}
            />
          )}
          {(scopedTopPlays.length > 1 || actionablePlays.length > top6SlatePlays.length || (hasActiveLiveWindow && slateSummary.liveCount > 0)) && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              {scopedTopPlays.length > 1 ? (
                <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter best bets">
                  {[
                    { id: 'all', label: `All (${pickFilterCounts.all})`, show: true },
                    { id: 'live', label: `Live (${pickFilterCounts.live})`, show: pickFilterCounts.live > 0 || pickTypeFilter === 'live' },
                    { id: 'high_conf', label: `Strongest (${pickFilterCounts.high_conf})`, show: pickFilterCounts.high_conf > 0 || pickTypeFilter === 'high_conf' },
                    { id: 'spread', label: `Spreads (${pickFilterCounts.spread})`, show: pickFilterCounts.spread > 0 || pickTypeFilter === 'spread' },
                    { id: 'total', label: `Over / Under (${pickFilterCounts.total})`, show: pickFilterCounts.total > 0 || pickTypeFilter === 'total' },
                    { id: 'ml', label: `Moneyline (${pickFilterCounts.ml})`, show: pickFilterCounts.ml > 0 || pickTypeFilter === 'ml' },
                    { id: 'first_half', label: `1st Half (${pickFilterCounts.first_half})`, show: pickFilterCounts.first_half > 0 || pickTypeFilter === 'first_half' },
                    { id: 'soon', label: `Starting Soon (${pickFilterCounts.soon})`, show: pickFilterCounts.soon > 0 || pickTypeFilter === 'soon' },
                  ]
                    .filter((pill) => pill.show)
                    .map((pill) => {
                      const active = pickTypeFilter === pill.id;
                      return (
                        <button
                          key={pill.id}
                          type="button"
                          aria-pressed={active}
                          onClick={() => setPickTypeFilter(pill.id)}
                          className={`px-3 py-1 rounded-full border text-xs font-semibold transition cursor-pointer ${
                            active
                              ? 'bg-indigo-500/20 border-indigo-400/50 text-indigo-200'
                              : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          {pill.label}
                        </button>
                      );
                    })}
                </div>
              ) : (
                <span />
              )}

              <div className="flex flex-wrap items-center gap-3">
                {hasActiveLiveWindow && slateSummary.liveCount > 0 && lastLivePollAt && (() => {
                  const ageSecs = Math.max(0, Math.round((liveNowTick - lastLivePollAt) / 1000));
                  const ageText = ageSecs < 60 ? `${ageSecs}s ago` : `${Math.round(ageSecs / 60)}m ago`;
                  return (
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-rose-200/90">
                      <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                      <span>Live scores · {ageText}</span>
                    </span>
                  );
                })()}
                {actionablePlays.length > top6SlatePlays.length && (
                  <button
                    type="button"
                    onClick={() => setPickViewMode((m) => (m === 'top6' ? 'all' : 'top6'))}
                    className="text-xs font-semibold text-indigo-300 hover:text-indigo-200 underline cursor-pointer"
                  >
                    {pickViewMode === 'top6'
                      ? `Show all ${actionablePlays.length} qualified bets`
                      : leagueFilter === 'NCAAM' && top6SlatePlays.length < 6
                        ? 'Show official picks only'
                        : 'Show Top 6 only'}
                  </button>
                )}
              </div>
            </div>
          )}

          {loading ? (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {[1, 2, 3, 4].map((i) => (
                <div key={i} className="h-44 rounded-2xl border border-slate-800 bg-slate-900/50 animate-pulse" />
              ))}
            </div>
          ) : filteredTopPlays.length === 0 ? (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-8 text-center space-y-3">
              <h3 className="text-base font-bold text-slate-200">
                {scopedTopPlays.length ? 'No bets match this filter' : 'No picks right now'}
              </h3>
              <p className="text-xs text-slate-400 max-w-md mx-auto">
                {actionablePlays.length === 0
                  ? 'None of today’s games have a strong enough edge yet.'
                  : scopedTopPlays.length > 0
                    ? 'Try switching back to All bets.'
                    : 'No Top 6 picks yet.'}
              </p>
              <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
                {pickTypeFilter !== 'all' && (
                  <button
                    type="button"
                    onClick={() => setPickTypeFilter('all')}
                    className="inline-flex px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white cursor-pointer"
                  >
                    Show All Bets
                  </button>
                )}
                {scopedTopPlays.length === 0 && actionablePlays.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setPickViewMode('all')}
                    className="inline-flex px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white cursor-pointer"
                  >
                    Show All {actionablePlays.length} Bets
                  </button>
                )}
                {actionablePlays.length === 0 && leagueFilter === 'NCAAM' && (
                  <button
                    type="button"
                    onClick={() => setActiveSubTab('parlays')}
                    className="inline-flex px-4 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/40 text-xs font-semibold text-amber-200 cursor-pointer"
                  >
                    Check Parlays
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setActiveSubTab('board')}
                  className="inline-flex px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-white cursor-pointer"
                >
                  View All Games {boardReady && `(${slateSummary.totalGames})`}
                </button>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {filteredTopPlays.map((item) => (
                <TodayPlayCard
                  key={item.id}
                  rank={item.slateRank}
                  game={item.game}
                  rec={item.rec}
                  locked={Boolean(item.locked)}
                  lockedAt={item.lockedAt}
                  currentModelVersion={leagueFilter === 'NCAAM' && publicationStatus?.day === selectedDate ? publicationStatus.model_version : null}
                  liveQuote={item.liveQuote}
                  analyzedAt={leagueFilter === 'NCAAM' ? item.analyzedAt : null}
                  context={item.context}
                  bankroll={bankroll}
                  matchupProfile={matchupProfiles[item.game?.id || item.id] || null}
                  onOpenDetails={handleOpenGameDetails}
                  onAddBet={onAddBet}
                />
              ))}
            </div>
          )}

          {/* Close Calls Watchlist (Near-Miss Board) */}
          {actionablePlays.length < 4 && closestLeans.length > 0 && (
            <section className="pt-2 space-y-3" aria-labelledby="close-calls-heading">
              <div>
                <div className="flex items-center gap-2">
                  <h3 id="close-calls-heading" className="text-sm font-bold text-indigo-200 tracking-tight">
                    Close Calls
                  </h3>
                  <span className="px-2 py-0.5 rounded-full bg-indigo-500/15 border border-indigo-400/30 text-[11px] font-mono font-bold text-indigo-200">
                    {closestLeans.length}
                  </span>
                </div>
                <p className="text-xs text-slate-400">
                  Almost made the cut. Only bet if the line hits the target below.
                </p>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 today-close-calls-grid">
                {closestLeans.map(({ id, game, lean, meta, ctx }) => (
                  <TodayCloseCallCard
                    key={id}
                    game={game}
                    lean={lean}
                    meta={meta}
                    ctx={ctx}
                    matchupProfile={matchupProfiles[game?.id || id] || null}
                    onOpenDetails={handleOpenGameDetails}
                    onAddBet={onAddBet}
                  />
                ))}
              </div>
            </section>
          )}
        </section>
      )}

      {activeSubTab === 'board' && !boardReady && <p role="status">{error ? 'Schedule unavailable.' : 'Loading games…'}</p>}
      {activeSubTab === 'board' && boardReady && (
        <section role="tabpanel" aria-labelledby="today-tab-board">
          <Suspense fallback={<div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-6 text-center text-xs text-slate-400">Loading all games...</div>}>
            <TodayFullBoardTable
              day={selectedDate}
              edges={edges}
              leagueFilter={leagueFilter}
              rowTopPicks={rowTopPicks}
              rowTopPicksByKey={rowTopPicksByKey}
              matchupProfiles={matchupProfiles}
              bankroll={bankroll}
              initialStatusFilter={boardInitialFilter}
              filterSignal={boardFilterSignal}
              onOpenDetails={handleOpenGameDetails}
              onAddBet={onAddBet}
            />
          </Suspense>
        </section>
      )}

      {activeSubTab === 'parlays' && leagueFilter === 'NCAAM' && (
        <section role="tabpanel" aria-labelledby="today-tab-parlays">
          <Suspense fallback={<div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-6 text-center text-xs text-slate-400">Loading parlays...</div>}>
            <ParlayRecommendations
              date={selectedDate}
              games={edges}
              onSelectDate={setSelectedDate}
              bankroll={bankroll}
              matchupProfiles={matchupProfiles}
              onAddBet={onAddBet}
              showRefresh={false}
            />
          </Suspense>
        </section>
      )}

      {/* Native <dialog> Modals */}
      {activeSelectedGame && (
        <Suspense fallback={null}>
          <TodayMatchupModal
            game={activeSelectedGame}
            analysisResult={analysisResult}
            correlationResult={correlationResult}
            matchupProfile={selectedGame ? matchupProfiles[selectedGame.id] : null}
            cachedMeta={activeSelectedGame ? lookupTopPickForGame(activeSelectedGame, rowTopPicks, rowTopPicksByKey) : null}
            bankroll={bankroll}
            isAnalyzing={isAnalyzing}
            isRefreshingLive={isRefreshingDetails}
            onClose={() => {
              detailsAbortRef.current?.abort();
              detailsReqSeqRef.current += 1;
              setIsAnalyzing(false);
              setIsRefreshingDetails(false);
              setSelectedGame(null);
              setAnalysisResult(null);
              setCorrelationResult(null);
            }}
            onAddBet={onAddBet}
            onAnalysisUpdated={(fresh) => setAnalysisResult(fresh)}
          />
        </Suspense>
      )}

      {showModelLogicDialog && (
        <Suspense fallback={null}>
          <ModelLogicDialog
            open={showModelLogicDialog}
            onClose={() => setShowModelLogicDialog(false)}
            dataHealth={dataHealth}
            onKenpomUploaded={fetchSchedule}
            onPasteKenpomClipboard={handlePasteKenpomClipboard}
          />
        </Suspense>
      )}
    </div>
  );
};

export default Research;
