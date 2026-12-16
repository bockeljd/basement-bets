import { normalizeActualStatus, isSettledBet } from './utils/actualBetStatus';
import React, { useState, useEffect, useRef, Suspense } from 'react';
import api from './api/axios';
import { loadCache, isCacheFresh } from './utils/httpCache';
import { lazyWithRetry, isChunkLoadError, reloadOnceForChunkError } from './utils/lazyWithRetry';
import { TrendingUp, BarChart3, LayoutDashboard, X, PlusCircle, RefreshCw, AlertCircle } from 'lucide-react';

import Research from './pages/Research';
const PasteSlipContainer = lazyWithRetry(() => import('./components/PasteSlipContainer').then(module => ({ default: module.PasteSlipContainer })));
const ManualAddBetModal = lazyWithRetry(() => import('./components/ManualAddBetModal'));
const PerformanceView = lazyWithRetry(() => import('./components/ActualsPerformanceView'));
import { decodeSportsbookHashImport } from './utils/sportsbookBookmarklets';
import { getCurrentNcaamSeasonShort } from './utils/ncaamSeason';

const Picks = lazyWithRetry(() => import('./pages/Picks'));
const Bankroll = lazyWithRetry(() => import('./pages/Bankroll'));
const MarchMadness = lazyWithRetry(() => import('./pages/MarchMadness'));
const MLB = lazyWithRetry(() => import('./pages/MLB'));
const TransactionView = lazyWithRetry(() => import('./components/TransactionView'));
const SportsbookSyncHub = lazyWithRetry(() => import('./components/SportsbookSyncHub'));

const prefetchModelTab = () => {
    import('./pages/Picks').catch(() => {});
    const season = getCurrentNcaamSeasonShort();
    const historyParams = { sport: 'NCAAM', season, limit: 20000, lookback_days: 400 };
    const cached = loadCache('/api/research/history', historyParams);
    if (!isCacheFresh(cached, 60000)) {
        api.get('/api/research/history', { params: historyParams, timeout: 15000 }).catch(() => {});
    }
    const parlayParams = { days: 400, season };
    const cachedParlays = loadCache('/api/ncaam/parlays/performance-report', parlayParams);
    if (!isCacheFresh(cachedParlays, 60000)) {
        api.get('/api/ncaam/parlays/performance-report', { params: parlayParams, timeout: 15000 }).catch(() => {});
    }
};
const prefetchActualsTab = () => {
    import('./components/TransactionView').catch(() => {});
    import('./components/ActualsPerformanceView').catch(() => {});
    const cachedDash = loadCache('/api/dashboard');
    if (!isCacheFresh(cachedDash, 60000)) {
        api.get('/api/dashboard', { timeout: 25000 }).catch(() => {});
    }
};

console.log("Basement Bets Frontend v1.6.5 Loaded at " + new Date().toISOString());

// --- Login Modal Component ---
const LoginModal = ({ onSubmit, errorMessage }) => {
    const [pass, setPass] = useState('');
    return (
        <div className="fixed inset-0 bg-slate-950/95 flex items-center justify-center z-[9999] p-4">
            <div className="bg-slate-900 border border-slate-700 p-8 rounded-xl max-w-md w-full shadow-2xl">
                <h2 className="text-2xl font-bold text-white mb-4">Authentication</h2>
                <p className="text-slate-400 mb-6">Enter the Basement Password to access this server.</p>
                {errorMessage && (
                    <p className="text-sm text-red-400 bg-red-950/50 border border-red-800/60 rounded p-2.5 mb-4">
                        {errorMessage}
                    </p>
                )}
                <form onSubmit={(e) => { e.preventDefault(); if (pass.trim()) onSubmit(pass); }}>
                    <input
                        type="password"
                        value={pass}
                        onChange={(e) => setPass(e.target.value)}
                        className="w-full bg-slate-800 border border-slate-600 text-white rounded p-3 mb-4 focus:ring-2 focus:ring-blue-500 outline-none"
                        placeholder="Password..."
                        autoFocus
                    />
                    <button
                        type="submit"
                        disabled={!pass.trim()}
                        className="w-full bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed text-white font-bold py-3 rounded transition-colors"
                    >
                        Login
                    </button>
                </form>
            </div>
        </div>
    );
};

// Helpers
const _usdFormatter = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const formatCurrency = (val) => (typeof val === 'number' && Number.isFinite(val) ? _usdFormatter.format(val) : (val ?? '—'));

// Always show dates as MM/DD/YYYY (ET)
const formatDateMDY = (s) => {
    if (!s) return '';
    try {
        const str = String(s).trim();
        // handle YYYY-MM-DD
        const m = str.match(/^(\d{4})-(\d{2})-(\d{2})/);
        if (m) {
            const [, yy, mm, dd] = m;
            return `${mm}/${dd}/${yy}`;
        }
        const d = new Date(str);
        if (!isNaN(d.getTime())) {
            return d.toLocaleDateString('en-US', {
                month: '2-digit',
                day: '2-digit',
                year: 'numeric',
                timeZone: 'America/New_York'
            });
        }
    } catch (e) { }
    return String(s);
};

class ErrorBoundary extends React.Component {
    constructor(props) {
        super(props);
        this.state = { hasError: false, error: null };
    }

    static getDerivedStateFromError(error) {
        return { hasError: true, error };
    }

    componentDidCatch(error, errorInfo) {
        console.error("UI Error:", error, errorInfo);
        if (isChunkLoadError(error)) {
            reloadOnceForChunkError();
        }
    }

    render() {
        if (this.state.hasError) {
            const chunkErr = isChunkLoadError(this.state.error);
            return (
                <div className="p-8 text-slate-100 bg-slate-900 border border-red-900/70 m-8 rounded-xl max-w-2xl">
                    <h2 className="text-xl font-bold mb-2 text-red-400">
                        {chunkErr ? 'App updated — reload needed' : 'Something went wrong.'}
                    </h2>
                    {chunkErr ? (
                        <p className="text-sm text-slate-300 mb-4">
                            A newer version of Basement Bets was just deployed. Reload this page to load the latest files.
                        </p>
                    ) : (
                        <pre className="text-sm text-red-400 bg-black p-4 rounded overflow-auto mb-4">
                            {this.state.error?.toString()}
                        </pre>
                    )}
                    <button
                        type="button"
                        onClick={() => window.location.reload()}
                        className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-semibold cursor-pointer"
                    >
                        <RefreshCw size={14} aria-hidden="true" />
                        <span>Reload Page</span>
                    </button>
                </div>
            );
        }

        return this.props.children;
    }
}

// --- Logo Icon Component ---
const LogoIcon = ({ className }) => (
    <svg viewBox="0 0 100 80" className={className} fill="none" xmlns="http://www.w3.org/2000/svg">
        {/* House Roof */}
        <path d="M10 40L50 10L90 40" stroke="white" strokeWidth="6" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M75 30V15H82V35" stroke="white" strokeWidth="6" strokeLinecap="round" />
        {/* BB Initials as the house body */}
        <text x="50" y="70" textAnchor="middle" fontSize="45" fontWeight="900" fill="white" fontFamily="sans-serif" style={{ letterSpacing: '-2px' }}>BB</text>
        {/* Door */}
        <rect x="44" y="55" width="12" height="20" stroke="white" strokeWidth="2" fill="none" />
        <circle cx="53" cy="65" r="1" fill="white" />
    </svg>
);

function App() {
    const [page, setPage] = useState('today'); // today | model | actuals | council | march | mlb

    // Actuals sub-tabs
    const [actualsTab, setActualsTab] = useState('transactions'); // transactions | performance | bankroll

    const [stats, setStats] = useState(null);
    const [bets, setBets] = useState([]);
    const [sportBreakdown, setSportBreakdown] = useState([]);
    const [playerBreakdown, setPlayerBreakdown] = useState([]);
    const [monthlyBreakdown, setMonthlyBreakdown] = useState([]);
    const [betTypeBreakdown, setBetTypeBreakdown] = useState([]);
    const [balances, setBalances] = useState({});
    const [error, setError] = useState(null);
    const [timeSeries, setTimeSeries] = useState([]);
    const [inPlaySeries, setInPlaySeries] = useState([]);
    const [drawdown, setDrawdown] = useState(null);
    const [financials, setFinancials] = useState(
        () => loadCache('/api/financials')?.payload || { total_in_play: 0, total_deposited: 0, total_withdrawn: 0, realized_profit: 0 }
    );
    const [reconciliation, setReconciliation] = useState(null);
    const [periodStats, setPeriodStats] = useState({ '7d': null, '30d': null, 'ytd': null, 'all': null });
    const [edgeBreakdown, setEdgeBreakdown] = useState([]);
    const [showAddBet, setShowAddBet] = useState(false);
    const [addBetMode, setAddBetMode] = useState('slip'); // slip | manual
    const addBetDialogRef = useRef(null);
    const addBetPressedOutsideRef = useRef(false);

    useEffect(() => {
        const dialog = addBetDialogRef.current;
        if (!dialog) return;
        if (showAddBet) {
            if (!dialog.open && typeof dialog.showModal === 'function') {
                dialog.showModal();
            }
        } else if (dialog.open) {
            dialog.close();
        }
    }, [showAddBet]);
    const [manualBet, setManualBet] = useState({
        sportsbook: "DraftKings",
        account_id: "Main",
        sport: "NCAAM",
        market_type: "Straight",
        event_name: "",
        selection: "",
        odds: "",
        stake: "",
        status: "PENDING",
        placed_at: new Date().toISOString().slice(0, 10)
    });
    const [isManualSaving, setIsManualSaving] = useState(false);
    const [isSyncing, setIsSyncing] = useState(false);
    const [loading, setLoading] = useState(true);

    // Auth State
    const [showLogin, setShowLogin] = useState(() => {
        try {
            return !localStorage.getItem('basement_password');
        } catch (e) {
            return true;
        }
    });

    const handleLogin = (pass) => {
        const cleaned = (pass || '').trim();
        if (!cleaned) return;
        try {
            localStorage.setItem('basement_password', cleaned);
            sessionStorage.removeItem('basement_password_prompted');
        } catch (e) { }
        window.location.reload();
    };

    const formatPrefillMarket = (raw) => {
        const up = String(raw || '').trim().toUpperCase();
        if (up === 'SPREAD') return 'Spread';
        if (up === 'SPREAD_1H') return '1H Spread';
        if (up === 'TOTAL') return 'Total';
        if (up === 'TOTAL_1H') return '1H Total';
        if (up === 'ML' || up === 'MONEYLINE' || up === 'H2H') return 'Moneyline';
        if (up === 'PARLAY') return 'Parlay';
        return raw || '';
    };

    const formatPrefillSelection = (prefill, formattedMarket) => {
        const basePick = String(prefill?.pick || '').trim();
        const rawLine = prefill?.line;
        if (!basePick || rawLine === null || rawLine === undefined || rawLine === '') return basePick;
        const mUp = String(formattedMarket || '').toUpperCase();
        if (mUp === 'MONEYLINE' || mUp === 'PARLAY') return basePick;
        if (/[+\-−]?\d+(?:\.\d+)?\s*$/.test(basePick)) return basePick;
        const n = Number(rawLine);
        if (!Number.isFinite(n)) return basePick;
        const lineStr = mUp.includes('SPREAD')
            ? `${n > 0 ? '+' : ''}${n}`
            : String(n);
        return `${basePick} ${lineStr}`;
    };

    const openBet = (prefill) => {
        // If a pick row is passed, open manual add-bet prefilled.
        if (prefill && typeof prefill === 'object') {
            setAddBetMode('manual');
            const br = Number(financials?.total_in_play || 0);
            const preStake =
                prefill.stake != null && Number.isFinite(Number(prefill.stake)) && Number(prefill.stake) > 0
                    ? String(Number(prefill.stake).toFixed(2).replace(/\.00$/, ''))
                    : (prefill.units != null && Number(prefill.units) > 0
                        ? String(Math.max(1, br > 0 ? Math.round((Number(prefill.units) * 0.01) * br) : Number((Number(prefill.units) * 10).toFixed(2))))
                        : null);
            const SUPPORTED_BOOKS = ['DraftKings', 'FanDuel', 'BetMGM', 'Caesars', 'bet365', 'BetRivers'];
            const matchedBook = SUPPORTED_BOOKS.includes(prefill.book)
                ? prefill.book
                : null;
            const formattedMarket = formatPrefillMarket(prefill.market || prefill.market_type);
            setManualBet(prev => ({
                ...prev,
                modelTicketId: prefill.modelTicketId || null,
                sport: prefill.sport || prev.sport,
                sportsbook: matchedBook || prev.sportsbook,
                market_type: formattedMarket || prev.market_type,
                event_name: prefill.game || prev.event_name,
                selection: formatPrefillSelection(prefill, formattedMarket) || prev.selection,
                odds: (prefill.odds !== null && prefill.odds !== undefined) ? String(prefill.odds) : '',
                stake: preStake !== null ? preStake : '',
                status: ['WON', 'LOST', 'PUSH', 'PENDING'].includes(prefill.status) ? prefill.status : 'PENDING',
                placed_at: prefill.placed_at || prev.placed_at || new Date().toISOString().slice(0, 10),
            }));
        } else {
            // Default Add Bet button opens the slip flow.
            setAddBetMode('slip');
        }
        setShowAddBet(true);
    };

    const submitManualBet = async () => {
        setIsManualSaving(true);
        try {
            const american = manualBet.odds ? parseInt(manualBet.odds, 10) : null;
            const stake = manualBet.stake ? parseFloat(manualBet.stake) : 0;

            await api.post('/api/bets/manual', {
                sportsbook: manualBet.sportsbook,
                account_id: manualBet.account_id,
                sport: manualBet.sport,
                market_type: manualBet.market_type,
                event_name: manualBet.event_name,
                selection: manualBet.selection,
                model_ticket_id: manualBet.modelTicketId,
                price: { american },
                stake,
                status: manualBet.status,
                placed_at: manualBet.placed_at,
                raw_text: 'manual-ui'
            });

            setShowAddBet(false);
            setAddBetMode('slip');
            try { localStorage.setItem('nav_after_save', 'today'); } catch (e) { }
            window.location.reload();
        } catch (err) {
            console.error('Manual bet save failed', err);
            alert('Failed to add bet. Check required fields.');
        } finally {
            setIsManualSaving(false);
        }
    };

    const handleSyncResults = async () => {
        setIsSyncing(true);
        try {
            // Sync active modeled league
            const leagues = ['NCAAM'];
            for (const league of leagues) {
                await api.post(`/api/jobs/ingest_results/${league}`);
            }
            // Add reconciliation and grading
            await api.post('/api/jobs/reconcile');
            await api.post('/api/jobs/grade_predictions');

            alert("Results synced and bets settled successfully!");
            window.location.reload();
        } catch (err) {
            console.error("Sync Error", err);
            alert("Failed to sync results. Check backend logs.");
        } finally {
            setIsSyncing(false);
        }
    };

    // If we reloaded after saving a bet/transaction, respect the requested landing tab.
    useEffect(() => {
        try {
            const nav = localStorage.getItem('nav_after_save');
            if (nav === 'transactions') {
                setPage('actuals');
                setActualsTab('transactions');
            } else if (nav === 'today') {
                setPage('today');
            } else if (nav === 'bankroll') {
                // Back-compat: bankroll is now a sub-tab within Actuals.
                setPage('actuals');
                setActualsTab('bankroll');
            }
            if (nav) localStorage.removeItem('nav_after_save');
        } catch (e) { }
    }, []);

    // StrictMode guard - prevents double initial fetch in development
    const didLoad = useRef(false);
    const didLoadFinancials = useRef(false);
    const [actualsLiveGames, setActualsLiveGames] = useState([]);

    const hasOpenActualBets = bets.some((b) => normalizeActualStatus(b.status) === 'OPEN');

    useEffect(() => {
        if (showLogin || page !== 'actuals' || !hasOpenActualBets) {
            return undefined;
        }
        let active = true;
        const pollActualsLive = () => {
            if (typeof document !== 'undefined' && document.hidden) return;
            api.get('/api/ncaam/live-scores', { params: { days: 1, _t: Date.now() }, timeout: 8000 })
                .then(({ data }) => {
                    if (active && Array.isArray(data?.games)) {
                        setActualsLiveGames(data.games);
                    }
                })
                .catch(() => {});
        };
        pollActualsLive();
        const timer = window.setInterval(pollActualsLive, 45000);
        return () => {
            active = false;
            window.clearInterval(timer);
        };
    }, [showLogin, page, hasOpenActualBets]);

    // Today uses the bankroll for stake sizing. The full Actuals dashboard can wait.
    useEffect(() => {
        if (showLogin || page !== 'today' || didLoad.current || didLoadFinancials.current) return;
        if (isCacheFresh(loadCache('/api/financials'), 60000)) {
            didLoadFinancials.current = true;
            return;
        }
        didLoadFinancials.current = true;
        const controller = new AbortController();
        api.get('/api/financials', { signal: controller.signal, timeout: 8000 })
            .then(({ data }) => { if (!controller.signal.aborted && data) setFinancials(data); })
            .catch(() => {});
        return () => controller.abort();
    }, [showLogin, page]);

    useEffect(() => {
        // If user is not authenticated, don't fetch dashboard yet.
        if (showLogin || page !== 'actuals') return;
        if (didLoad.current) return;
        didLoad.current = true;

        const applyDashboardPayload = (d, inplay) => {
            if (!d || typeof d !== 'object') return false;
            setStats(d.stats || { total_bets: 0, total_profit: 0, win_rate: 0, roi: 0 });
            setBets(d.bets || []);
            setSportBreakdown(d.sport_breakdown || []);
            setPlayerBreakdown(d.player_breakdown || []);
            setMonthlyBreakdown(d.monthly_breakdown || []);

            const rawBets = d.bets || [];
            const apiBetBreakdown = d.bet_type_breakdown || [];

            if (rawBets.length > 0) {
                const freshBreakdown = {};
                rawBets.forEach(bet => {
                    const type = bet.bet_type || 'Unknown';
                    if (!freshBreakdown[type]) {
                        freshBreakdown[type] = { bet_type: type, bets: 0, wins: 0, profit: 0, wager: 0 };
                    }
                    freshBreakdown[type].bets += 1;
                    freshBreakdown[type].profit += bet.profit;
                    freshBreakdown[type].wager += bet.wager;
                    if (bet.status && bet.status.toUpperCase() === 'WON') {
                        freshBreakdown[type].wins += 1;
                    }
                });

                const finalBreakdown = Object.values(freshBreakdown)
                    .filter(item => item.bet_type !== 'Deposit' && item.bet_type !== 'Withdrawal' && item.bet_type !== 'Other')
                    .map(item => ({
                        ...item,
                        win_rate: item.bets > 0 ? (item.wins / item.bets * 100) : 0,
                        roi: item.wager > 0 ? (item.profit / item.wager * 100) : 0
                    })).sort((a, b) => b.profit - a.profit);

                setBetTypeBreakdown(finalBreakdown);
            } else {
                setBetTypeBreakdown(apiBetBreakdown);
            }

            const rawSnaps = d.balance_snapshots || {};
            const mapped = {};
            try {
                Object.entries(rawSnaps).forEach(([provider, snap]) => {
                    if (!provider) return;
                    mapped[provider] = {
                        balance: snap?.balance ?? 0,
                        captured_at: snap?.captured_at || snap?.capturedAt || null,
                        source: snap?.source || 'manual'
                    };
                });
            } catch (e) { }
            setBalances(mapped);
            setFinancials(d.financials || { total_in_play: 0, total_deposited: 0, total_withdrawn: 0, realized_profit: 0 });
            setReconciliation(d.reconciliation || null);
            setTimeSeries(d.time_series || []);
            if (Array.isArray(inplay?.series)) {
                setInPlaySeries(inplay.series);
            } else if (!inplay) {
                setInPlaySeries((prev) => prev || []);
            }
            setDrawdown(d.drawdown || { max_drawdown: 0.0, current_drawdown: 0.0, peak_profit: 0.0 });
            setEdgeBreakdown(d.edge_breakdown || []);

            const ps = d.period_stats || {};
            const defaultPeriod = { net_profit: 0, roi: 0, wins: 0, losses: 0, total_bets: 0, actual_win_rate: 0, implied_win_rate: 0 };
            setPeriodStats({
                '7d': ps['7d'] || defaultPeriod,
                '30d': ps['30d'] || defaultPeriod,
                'ytd': ps['ytd'] || defaultPeriod,
                'all': ps.all || defaultPeriod
            });
            return true;
        };

        // Single batch fetch - replaces 16 parallel API calls, hydrated immediately from SWR cache
        const reloadDashboard = async () => {
            const cachedDash = loadCache('/api/dashboard')?.payload;
            const cachedInplay = loadCache('/api/financials/inplay/series', { days: 120 })?.payload;
            const hydrated = applyDashboardPayload(cachedDash, cachedInplay);
            setLoading(!hydrated);
            try {
                const [{ data: d }, { data: inplay }] = await Promise.all([
                    api.get('/api/dashboard', { timeout: 25000 }),
                    api.get('/api/financials/inplay/series', { params: { days: 120 }, timeout: 25000 }),
                ]);
                applyDashboardPayload(d, inplay);
            } catch (err) {
                console.error("API Error", err);
                if (err?.response?.status === 403) {
                    try { localStorage.removeItem('basement_password'); } catch (e) { }
                    setShowLogin(true);
                    setError('Wrong password. Please log in again.');
                } else if (!hydrated) {
                    setError(err?.response?.data?.message || err?.message || 'Failed to load dashboard.');
                }
            } finally {
                setLoading(false);
            }
        };
        reloadDashboard();

        // expose for child components (Transactions edit) without prop drilling
        window.__BB_RELOAD_DASHBOARD__ = reloadDashboard;
    }, [showLogin, page]);

    const [sbImportBanner, setSbImportBanner] = useState(null);

    // Auto-import FanDuel/DraftKings browser bookmarklet payloads (#sb_import=...)
    useEffect(() => {
        if (typeof window === 'undefined') return;
        let cancelled = false;

        const processSbImport = async () => {
            let payloadObj = null;
            try {
                if (window.location.hash && window.location.hash.includes('sb_import=')) {
                    payloadObj = decodeSportsbookHashImport(window.location.hash);
                    if (payloadObj) {
                        sessionStorage.setItem('pending_sb_import', JSON.stringify(payloadObj));
                        window.history.replaceState(null, '', window.location.pathname + window.location.search);
                    }
                } else {
                    const cached = sessionStorage.getItem('pending_sb_import');
                    if (cached) payloadObj = JSON.parse(cached);
                }
            } catch (err) {
                setSbImportBanner({ tone: 'err', text: `Could not read browser sync payload: ${err?.message || 'invalid data'}` });
                try { window.history.replaceState(null, '', window.location.pathname + window.location.search); } catch { }
                return;
            }

            if (!payloadObj || showLogin || cancelled) return;

            setSbImportBanner({ tone: 'info', text: `Importing ${payloadObj.provider || 'sportsbook'} bets from Chrome...` });
            try {
                const res = await api.post('/api/sync/browser-payload', payloadObj);
                sessionStorage.removeItem('pending_sb_import');
                const d = res.data || {};
                const accLabel = d.account_id === 'User2' ? 'Secondary' : 'Primary';
                const txnPart = d.transactions_saved > 0 ? ` • ${d.transactions_saved} deposits/withdrawals saved` : '';
                const balPart = d.balance_snapshot_saved ? ' • wallet balance saved' : '';
                setSbImportBanner({
                    tone: 'ok',
                    text: `${d.provider || 'Sportsbook'} (${accLabel}) synced: ${d.bets_saved ?? 0} bets saved (${d.bets_inserted ?? 0} new, ${d.bets_updated ?? 0} updated)${txnPart}${balPart}.`,
                });
                setPage('actuals');
                setActualsTab('transactions');
                if (typeof window.__BB_RELOAD_DASHBOARD__ === 'function') {
                    window.__BB_RELOAD_DASHBOARD__();
                }
            } catch (err) {
                setSbImportBanner({
                    tone: 'err',
                    text: `Browser sync failed: ${err?.response?.data?.detail || err?.message || 'Request failed'}`,
                });
            }
        };

        processSbImport();
        window.addEventListener('hashchange', processSbImport);
        return () => {
            cancelled = true;
            window.removeEventListener('hashchange', processSbImport);
        };
    }, [showLogin]);

    if (showLogin) {
        return (
            <ErrorBoundary>
                <LoginModal onSubmit={handleLogin} errorMessage={error} />
            </ErrorBoundary>
        );
    }

    if (error && page === 'actuals') return (
        <div className="flex flex-col items-center justify-center min-h-screen text-red-500 bg-slate-950 p-6 text-center">
            <AlertCircle size={48} className="mb-4" />
            <h2 className="text-2xl font-bold mb-2">Connection Error</h2>
            <p className="text-gray-400 mb-6">{error}</p>
            <p className="text-sm text-gray-500 mb-6">
                Most common cause: Database not initialized.<br />
            </p>
            <div className="flex flex-wrap gap-4 justify-center">
                <button
                    onClick={() => {
                        const pass = prompt("Enter Basement Password:");
                        if (pass && pass.trim()) {
                            try { localStorage.setItem('basement_password', pass.trim()); } catch (e) { }
                            window.location.reload();
                        }
                    }}
                    className="px-6 py-2 bg-slate-100 hover:bg-white text-slate-950 rounded-lg font-bold transition"
                >
                    Update Password
                </button>
                <button
                    onClick={() => {
                        api.get('/api/admin/init-db')
                            .then(() => alert("Database Initialized!"))
                            .catch(e => alert("Error: " + (e.response?.data?.message || e.message)));
                    }}
                    className="px-6 py-2 bg-blue-600 hover:bg-blue-500 rounded-lg text-white font-bold transition"
                >
                    Initialize Database
                </button>
                <button
                    onClick={() => window.location.reload()}
                    className="px-6 py-2 bg-slate-800 hover:bg-slate-700 rounded-lg text-white font-bold transition"
                >
                    Retry
                </button>
            </div>
        </div>
    );

    // Actuals sub-tab state moved above (before any conditional returns) to avoid hook-order issues.

    return (
        <ErrorBoundary>
            <div className="min-h-screen bg-slate-950 text-white p-3 sm:p-4 md:p-8 font-sans selection:bg-brand-blue/30">
                <div className="max-w-7xl mx-auto min-w-0">
                    {sbImportBanner && (
                        <div
                            role="status"
                            aria-live="polite"
                            className={`mb-4 flex items-center justify-between gap-3 px-4 py-3 rounded-xl border text-xs font-semibold ${
                                sbImportBanner.tone === 'ok'
                                    ? 'bg-emerald-950/60 border-emerald-500/40 text-emerald-200'
                                    : sbImportBanner.tone === 'err'
                                    ? 'bg-red-950/60 border-red-500/40 text-red-200'
                                    : 'bg-blue-950/60 border-blue-500/40 text-blue-200'
                            }`}
                        >
                            <span>{sbImportBanner.text}</span>
                            <button
                                type="button"
                                onClick={() => setSbImportBanner(null)}
                                className="px-2 py-1 rounded bg-slate-900/60 hover:bg-slate-800 text-slate-300"
                            >
                                Dismiss
                            </button>
                        </div>
                    )}
                    {/* Header */}
                    <header className="mb-6 md:mb-8 flex flex-col md:flex-row md:justify-between md:items-center gap-4 min-w-0">
                        <div>
                            <div className="flex items-center gap-3 sm:gap-4 min-w-0">
                                <LogoIcon className="h-11 sm:h-16 md:h-20 w-auto shrink-0" />
                                <h1 className="text-2xl sm:text-3xl md:text-4xl font-semibold tracking-tight leading-none text-gradient from-blue-400 to-green-400">
                                    Basement Bets
                                </h1>
                            </div>
                        </div>
                        <div className="flex flex-wrap gap-2 items-center min-w-0">
                            {/* Primary nav (segmented control) */}
                            <div className="inline-flex flex-wrap max-w-full gap-1 p-1 rounded-2xl bg-slate-900/40 border border-slate-700/40">
                                <button
                                    onClick={() => setPage('today')}
                                    className={`px-3 md:px-4 py-2 rounded-xl flex items-center gap-2 text-sm font-semibold transition ${page === 'today' ? 'bg-slate-800/70 text-slate-100 shadow-sm ring-1 ring-white/10' : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'}`}
                                >
                                    <TrendingUp size={18} />
                                    <span className="hidden sm:inline">Today</span>
                                    <span className="sm:hidden">Today</span>
                                </button>
                                <button
                                    onClick={() => setPage('model')}
                                    onMouseEnter={prefetchModelTab}
                                    onFocus={prefetchModelTab}
                                    className={`px-3 md:px-4 py-2 rounded-xl flex items-center gap-2 text-sm font-semibold transition ${page === 'model' ? 'bg-slate-800/70 text-slate-100 shadow-sm ring-1 ring-white/10' : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'}`}
                                >
                                    <BarChart3 size={18} />
                                    <span className="hidden sm:inline">Model Performance</span>
                                    <span className="sm:hidden">Model</span>
                                </button>
                                <button
                                    onClick={() => { setPage('actuals'); setActualsTab('transactions'); }}
                                    onMouseEnter={prefetchActualsTab}
                                    onFocus={prefetchActualsTab}
                                    className={`px-3 md:px-4 py-2 rounded-xl flex items-center gap-2 text-sm font-semibold transition ${page === 'actuals' ? 'bg-slate-800/70 text-slate-100 shadow-sm ring-1 ring-white/10' : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'}`}
                                >
                                    <LayoutDashboard size={18} />
                                    <span className="hidden sm:inline">Actuals</span>
                                    <span className="sm:hidden">Actuals</span>
                                </button>
                                {/* Seasonal top-nav tabs: only show March Madness (Feb–Apr) and MLB (Mar–Oct) in season */}
                                {[1, 2, 3].includes(new Date().getMonth()) && (
                                    <button
                                        onClick={() => setPage('march')}
                                        className={`px-3 md:px-4 py-2 rounded-xl flex items-center gap-2 text-sm font-semibold transition ${page === 'march' ? 'bg-orange-600/80 text-white shadow-sm ring-1 ring-orange-400/30' : 'text-orange-400/70 hover:text-orange-200 hover:bg-orange-900/20'}`}
                                    >
                                        <span className="text-[16px]">🏀</span>
                                        <span className="hidden sm:inline">March Madness</span>
                                        <span className="sm:hidden">March Madness</span>
                                    </button>
                                )}
                                {[2, 3, 4, 5, 6, 7, 8, 9].includes(new Date().getMonth()) && (
                                    <button
                                        onClick={() => setPage('mlb')}
                                        className={`px-3 md:px-4 py-2 rounded-xl flex items-center gap-2 text-sm font-semibold transition ${page === 'mlb' ? 'bg-teal-700/60 text-white shadow-sm ring-1 ring-teal-400/30' : 'text-teal-400/70 hover:text-teal-200 hover:bg-teal-900/20'}`}
                                    >
                                        <span className="text-[16px]">⚾</span>
                                        <span className="hidden sm:inline">MLB</span>
                                        <span className="sm:hidden">MLB</span>
                                    </button>
                                )}
                            </div>

                            <button
                                onClick={handleSyncResults}
                                disabled={isSyncing}
                                className={`px-4 py-2 rounded-2xl flex items-center gap-2 font-semibold transition ${isSyncing ? 'bg-slate-900/40 text-slate-500 animate-pulse border border-slate-700/40' : 'bg-slate-900/40 hover:bg-slate-800/40 text-slate-200 border border-slate-700/40'}`}
                            >
                                <RefreshCw size={18} className={isSyncing ? 'animate-spin' : ''} />
                                {isSyncing ? 'Syncing…' : 'Sync Scores'}
                            </button>
                            {/* Sync DK temporarily removed (rate limits / unreliable) */}
                            <button
                                onClick={() => { setAddBetMode('slip'); setShowAddBet(true); }}
                                className="px-4 py-2 bg-emerald-500/15 hover:bg-emerald-500/20 rounded-2xl flex items-center gap-2 font-semibold transition border border-emerald-500/25 text-emerald-200"
                            >
                                <PlusCircle size={18} /> Add Bet
                            </button>
                        </div>
                    </header>

                    {page === 'actuals' && !stats && (
                        loading ? (
                            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-8 mb-6 flex items-center justify-center text-slate-300 font-mono text-sm animate-pulse">
                                Loading Actuals &amp; Transactions...
                            </div>
                        ) : (
                            <div className="rounded-2xl border border-rose-500/35 bg-rose-950/25 p-8 mb-6 flex flex-col items-center justify-center text-center">
                                <AlertCircle size={36} className="mb-3 text-rose-400" />
                                <h2 className="text-xl font-bold text-white mb-1">Unable to load actuals dashboard</h2>
                                <p className="text-xs text-slate-400 mb-5">Most common cause: wrong Basement password saved in your browser.</p>
                                <div className="flex flex-wrap gap-3 justify-center">
                                    <button
                                        type="button"
                                        onClick={() => {
                                            try { localStorage.removeItem('basement_password'); } catch (e) { }
                                            window.location.reload();
                                        }}
                                        className="px-4 py-2 bg-slate-100 hover:bg-white text-slate-950 rounded-lg text-xs font-bold transition cursor-pointer"
                                    >
                                        Clear Password &amp; Retry
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => window.location.reload()}
                                        className="px-4 py-2 bg-slate-800 hover:bg-slate-700 rounded-lg text-xs text-white font-bold transition cursor-pointer"
                                    >
                                        Retry
                                    </button>
                                </div>
                            </div>
                        )
                    )}

                    {page === 'actuals' && stats && (() => {
                        const allRows = Array.isArray(bets) ? bets : [];
                        const actualBets = allRows.filter((b) => !['Deposit', 'Withdrawal', 'Other'].includes(b.bet_type) && String(b.category || '').toLowerCase() !== 'transaction');
                        const settledBetsAll = actualBets.filter(isSettledBet);
                        let wonCnt = 0, lostCnt = 0, pushCnt = 0, settledWager = 0, settledProfit = 0;
                        settledBetsAll.forEach((b) => {
                            const st = normalizeActualStatus(b.status);
                            const w = Number(b.wager ?? b.stake ?? 0) || 0;
                            const p = Number(b.profit ?? 0) || 0;
                            settledWager += w;
                            settledProfit += p;
                            if (st === 'WON' || (st === 'CASHED_OUT' && p > 0)) wonCnt += 1;
                            else if (st === 'LOST' || (st === 'CASHED_OUT' && p < 0)) lostCnt += 1;
                            else pushCnt += 1;
                        });
                        const openBets = actualBets.filter((b) => normalizeActualStatus(b.status) === 'OPEN');
                        const openStake = openBets.reduce((acc, b) => acc + (Number(b.wager ?? b.stake ?? 0) || 0), 0);
                        const realizedProfit = settledProfit;
                        const roiPct = settledWager > 0 ? ((settledProfit / settledWager) * 100).toFixed(1) : null;
                        const totalBankroll = Number(financials?.ledger_total_in_play ?? financials?.total_in_play ?? 0);

                        return (
                            <div className="mb-6 space-y-4">
                                {/* Always-Visible Core Actuals KPI Strip */}
                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                                    <div className="rounded-xl border border-slate-800 bg-slate-900/75 px-3.5 py-3">
                                        <div
                                            title="Settled betting P/L across all graded bets (matches Performance All-Time & ROI)."
                                            className="text-[10px] font-bold uppercase tracking-wider text-slate-400 cursor-help"
                                        >
                                            Profit on bets placed
                                        </div>
                                        <div className={`mt-0.5 text-lg font-mono font-bold ${realizedProfit >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                            {realizedProfit >= 0 ? '+' : ''}{formatCurrency(realizedProfit)}
                                        </div>
                                        <div className="text-[11px] font-mono text-slate-400">
                                            {roiPct != null ? `${Number(roiPct) >= 0 ? '+' : ''}${roiPct}% ROI` : 'ROI —'} · {wonCnt} won · {lostCnt} lost{pushCnt > 0 && ' · '+pushCnt+' tied'}
                                        </div>
                                    </div>
                                    <div className="rounded-xl border border-slate-800 bg-slate-900/75 px-3.5 py-3">
                                        <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Money on open bets</div>
                                        <div className="mt-0.5 text-lg font-mono font-bold">{formatCurrency(openStake)}</div>
                                        <div className="text-xs text-slate-400">{openBets.length} open</div>
                                    </div>
                                    <div className="rounded-xl border border-slate-800 bg-slate-900/75 px-3.5 py-3">
                                        <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Available cash</div>
                                        <div className="mt-0.5 text-lg font-mono font-bold text-white">
                                            {Object.keys(balances).length ? formatCurrency(totalBankroll) : 'Not synced yet'}
                                        </div>
                                        <div className="text-[11px] font-mono text-slate-400 truncate">
                                            {Object.keys(balances).length ? 'Across tracked accounts' : 'Sync DK / FanDuel to track cash'}
                                        </div>
                                    </div>
                                </div>

                                {/* Clean Single-Row Actuals Tabs + Quick Sync CTA */}
                                <div className="flex flex-wrap items-center justify-between gap-3">
                                    <div className="inline-flex flex-wrap gap-1 p-1 rounded-2xl bg-slate-900/60 border border-slate-700/50" role="tablist" aria-label="Actuals sections">
                                        {[
                                            { id: 'transactions', label: 'My Bets' },
                                            { id: 'performance', label: 'Performance' },
                                            { id: 'bankroll', label: 'Bankroll' },
                                        ].map((t) => (
                                            <button
                                                key={t.id}
                                                type="button"
                                                role="tab"
                                                aria-selected={actualsTab === t.id}
                                                onClick={() => setActualsTab(t.id)}
                                                className={`px-3.5 py-2 rounded-xl text-sm font-semibold transition cursor-pointer ${
                                                    actualsTab === t.id
                                                        ? 'bg-slate-800 text-white shadow-sm ring-1 ring-white/10'
                                                        : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
                                                }`}
                                            >
                                                {t.label}
                                            </button>
                                        ))}
                                    </div>

                                    <div className="flex items-center gap-2">
                                        {actualsTab !== 'sync' && (
                                            <button
                                                type="button"
                                                onClick={() => setActualsTab('sync')}
                                                className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold transition cursor-pointer"
                                            >
                                                Sync DK / FanDuel
                                            </button>
                                        )}
                                        <button
                                            type="button"
                                            onClick={() => { setAddBetMode('slip'); setShowAddBet(true); }}
                                            className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-xs font-semibold transition cursor-pointer"
                                        >
                                            + Paste Slip
                                        </button>
                                    </div>
                                </div>
                            </div>
                        );
                    })()}


                    {/* Content */}
                    <dialog
                        ref={addBetDialogRef}
                        closedby="any"
                        aria-labelledby={addBetMode === 'manual' ? 'manual-add-bet-title' : undefined}
                        aria-label={addBetMode === 'slip' ? 'Add Bet — Paste Slip' : undefined}
                        onCancel={(e) => {
                            e.preventDefault();
                            setShowAddBet(false);
                        }}
                        onPointerDown={(e) => {
                            const d = addBetDialogRef.current;
                            if (d) {
                                const r = d.getBoundingClientRect();
                                addBetPressedOutsideRef.current =
                                    e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
                            }
                        }}
                        onPointerUp={(e) => {
                            const d = addBetDialogRef.current;
                            if (!('closedBy' in HTMLDialogElement.prototype) && addBetPressedOutsideRef.current && d) {
                                const r = d.getBoundingClientRect();
                                const outside =
                                    e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
                                if (outside) setShowAddBet(false);
                            }
                            addBetPressedOutsideRef.current = false;
                        }}
                        className="w-[94dvw] max-w-2xl bg-transparent p-0 m-auto backdrop:bg-black/80 backdrop:backdrop-blur-sm overflow-visible"
                    >
                        {showAddBet && (
                            <div className="w-full relative max-h-[90dvh] overflow-y-auto p-1">
                                <div className="mb-3 inline-flex gap-1 p-1 rounded-2xl bg-slate-900/60 border border-slate-700/50">
                                    <button
                                        type="button"
                                        onClick={() => setAddBetMode('slip')}
                                        className={`px-3 py-2 rounded-xl text-sm font-semibold transition cursor-pointer ${addBetMode === 'slip' ? 'bg-slate-800/70 text-slate-100 shadow-sm ring-1 ring-white/10' : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'}`}
                                    >
                                        Paste Slip
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => setAddBetMode('manual')}
                                        className={`px-3 py-2 rounded-xl text-sm font-semibold transition cursor-pointer ${addBetMode === 'manual' ? 'bg-slate-800/70 text-slate-100 shadow-sm ring-1 ring-white/10' : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'}`}
                                    >
                                        Manual
                                    </button>
                                </div>

                                <Suspense fallback={<p>Loading bet form…</p>}>
                                {addBetMode === 'slip' ? (
                                    <PasteSlipContainer
                                        onSaveSuccess={() => {
                                            setShowAddBet(false);
                                            setAddBetMode('slip');
                                            try { localStorage.setItem('nav_after_save', 'today'); } catch (e) { }
                                            window.location.reload();
                                        }}
                                        onClose={() => setShowAddBet(false)}
                                    />
                                ) : (
                                    <ManualAddBetModal
                                        show={true}
                                        embedded={true}
                                        manualBet={manualBet}
                                        setManualBet={setManualBet}
                                        isUpdating={isManualSaving}
                                        onSave={submitManualBet}
                                        onClose={() => setShowAddBet(false)}
                                    />
                                )}
                                </Suspense>
                            </div>
                        )}
                    </dialog>

                    {page === 'today' ? (
                        <Research
                            bankroll={Number(financials?.total_in_play || 0) > 0 ? Number(financials.total_in_play) : null}
                            onAddBet={openBet}
                            showModelPerformanceTab={false}
                            formatCurrency={formatCurrency}
                            formatDateMDY={formatDateMDY}
                        />
                    ) : page === 'model' ? (
                        <Suspense fallback={<div className="p-8 text-center text-sm text-slate-400">Loading model performance...</div>}>
                            <Picks onAddBet={openBet} />
                        </Suspense>
                    ) : page === 'march' ? (
                        <Suspense fallback={<div className="p-8 text-center text-sm text-slate-400">Loading March Madness...</div>}>
                            <MarchMadness />
                        </Suspense>
                    ) : page === 'mlb' ? (
                        <Suspense fallback={<div className="p-8 text-center text-sm text-slate-400">Loading MLB...</div>}>
                            <MLB />
                        </Suspense>
                    ) : page === 'actuals' && !stats ? null : (
                        <Suspense fallback={<div className="p-8 text-center text-sm text-slate-400">Loading view...</div>}>
                            {actualsTab === 'sync' ? (
                                <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5 shadow-lg">
                                    <SportsbookSyncHub
                                        financials={financials}
                                        bets={bets}
                                        onSyncComplete={() => {
                                            window.location.reload();
                                        }}
                                    />
                                </div>
                            ) : actualsTab === 'transactions' ? (
                                <TransactionView
                                    bets={bets}
                                    setBets={setBets}
                                    financials={financials}
                                    reconciliation={reconciliation}
                                    loading={loading}
                                    liveGames={actualsLiveGames}
                                    formatCurrency={formatCurrency}
                                    formatDateMDY={formatDateMDY}
                                    showOpenBets={false}
                                    showFinancials={false}
                                    hidePrimaryActions
                                />
                            ) : actualsTab === 'bankroll' ? (
                                <Bankroll financials={financials} bets={bets} formatCurrency={formatCurrency} />
                            ) : (
                                <PerformanceView
                                    timeSeries={timeSeries}
                                    financials={financials}
                                    periodStats={periodStats}
                                    bets={bets}
                                    liveGames={actualsLiveGames}
                                    formatCurrency={formatCurrency}
                                    onOpenModelPerformance={() => setPage('model')}
                                    onOpenSync={() => setActualsTab('sync')}
                                    onOpenTransactions={(prefill) => {
                                        try { localStorage.setItem('txn_prefill', JSON.stringify(prefill || {})); } catch (e) { }
                                        setPage('actuals');
                                        setActualsTab('transactions');
                                    }}
                                />
                            )}
                        </Suspense>
                    )}
                </div>
            </div>
        </ErrorBoundary>
    );
}

export default App;
