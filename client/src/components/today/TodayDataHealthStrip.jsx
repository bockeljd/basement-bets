import { useState } from 'react';
import { CheckCircle2, AlertTriangle, XCircle, Upload, ClipboardPaste, ChevronDown, ChevronUp, Bell } from 'lucide-react';
import api from '../../api/axios';

const FEED_DEFS = [
  { key: 'torvik', label: 'BartTorvik' },
  { key: 'haslametrics', label: 'Haslametrics' },
  { key: 'ncaa_net', label: 'NCAA NET' },
  { key: 'kenpom', label: 'KenPom' },
  { key: 'odds', label: 'Odds' },
  { key: 'action_splits', label: 'Public Splits' },
  { key: 'injuries', label: 'Injuries' },
];

const MAX_AGE_HOURS_BY_SOURCE = {
  torvik: 36,
  kenpom: 36,
  haslametrics: 36,
  ncaa_net: 48,
  odds: 12,
  action_splits: 12,
  injuries: 18,
};

const isTimestampStale = (row, feedKey) => {
  const ts = row?.last_success_at || row?.updated_at;
  if (!ts) return false;
  const ageMs = Date.now() - new Date(ts).getTime();
  if (!Number.isFinite(ageMs)) return false;
  const maxHours = MAX_AGE_HOURS_BY_SOURCE[feedKey] ?? 36;
  return ageMs > maxHours * 3600000;
};

const FEED_LABEL_MAP = {
  torvik: 'BartTorvik',
  kenpom: 'KenPom',
  haslametrics: 'Haslametrics',
  ncaa_net: 'NCAA NET',
  odds: 'Sportsbook Odds',
  action_splits: 'Public Betting Money',
  injuries: 'ESPN / Rotowire Injuries',
  results: 'Game Results',
};

const formatFeedNotes = (source, item) => {
  if (!item) return 'Not imported yet';
  if (item.human_notes) return item.human_notes;
  const raw = String(item.notes || '').trim();
  if (!raw) return '';
  if (source === 'kenpom' && raw.startsWith('{')) {
    try {
      const parsed = JSON.parse(raw);
      const asof = parsed.asof_date || '';
      const teams = parsed.team ? ` — ${parsed.team} teams loaded` : '';
      if (asof) {
        const prior = asof < '2026-11-01' ? ' (prior season — needs 2026-27 update)' : '';
        return `Latest ratings from ${asof}${prior}${teams}`;
      }
    } catch {
      return raw;
    }
  }
  return raw;
};

const formatAge = (iso) => {
  if (!iso) return 'Unknown age';
  try {
    const ms = Date.now() - new Date(iso).getTime();
    if (!Number.isFinite(ms) || ms < 0) return 'Just updated';
    const mins = Math.round(ms / 60000);
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.round(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    return `${Math.round(hrs / 24)}d ago`;
  } catch {
    return 'Unknown age';
  }
};

const getFeedState = (row, feedKey) => {
  if (!row) {
    return {
      ok: false,
      statusText: feedKey === 'kenpom' ? 'Off' : 'Missing',
      dotCls: 'bg-slate-500',
      textCls: 'text-slate-400',
      Icon: XCircle,
    };
  }
  const st = String(row.status || '').toLowerCase();
  if (st === 'ok') {
    const syncTs = row.last_success_at || row.updated_at;
    if (isTimestampStale(row, feedKey)) {
      return {
        ok: false,
        statusText: feedKey === 'kenpom' ? 'Needs Update' : 'Stale',
        dotCls: 'bg-amber-400',
        textCls: 'text-amber-300',
        Icon: AlertTriangle,
      };
    }
    return {
      ok: true,
      statusText: formatAge(syncTs),
      dotCls: 'bg-emerald-400',
      textCls: 'text-emerald-300',
      Icon: CheckCircle2,
    };
  }
  if (st === 'alert' || st === 'stale') {
    return {
      ok: false,
      statusText: feedKey === 'kenpom' ? 'Needs Update' : st === 'alert' ? 'Watch' : 'Stale',
      dotCls: 'bg-amber-400',
      textCls: 'text-amber-300',
      Icon: AlertTriangle,
    };
  }
  return {
    ok: false,
    statusText: 'Issue',
    dotCls: 'bg-rose-400',
    textCls: 'text-rose-300',
    Icon: XCircle,
  };
};

// eslint-disable-next-line react-refresh/only-export-components
export const summarizeDataHealth = (dataHealth = [], edges = [], leagueFilter = 'NCAAM') => {
  const bySource = {};
  (dataHealth || []).forEach((item) => {
    if (item?.source) bySource[item.source] = item;
  });

  if (!bySource.injuries && bySource.action_splits) {
    const mInj = String(bySource.action_splits.notes || '').match(/injuries=(\d+)/i);
    if (mInj) {
      bySource.injuries = {
        source: 'injuries',
        status: bySource.action_splits.status,
        last_success_at: bySource.action_splits.last_success_at,
        updated_at: bySource.action_splits.updated_at,
        last_row_count: Number(mInj[1]),
        notes: 'Synced via ESPN + Rotowire enrichment',
      };
    }
  }

  const leagueGames = (edges || []).filter((e) => !leagueFilter || e.sport === leagueFilter);
  const withOdds = leagueGames.filter(
    (e) =>
      e.home_spread !== null ||
      e.total_line !== null ||
      e.ml_home_odds !== null ||
      e.moneyline_home !== null
  ).length;
  const missingOddsCount = Math.max(0, leagueGames.length - withOdds);

  const activeFeedCount = FEED_DEFS.filter((f) => getFeedState(bySource[f.key], f.key).ok).length;
  const feedsHealthy = activeFeedCount >= 5;
  const kenpomOk = getFeedState(bySource.kenpom, 'kenpom').ok;

  return {
    bySource,
    leagueGamesCount: leagueGames.length,
    withOdds,
    missingOddsCount,
    activeFeedCount,
    totalFeeds: FEED_DEFS.length,
    feedsHealthy,
    kenpomOk,
  };
};

const TodayDataHealthStrip = ({
  dataHealth = [],
  alertStatus = null,
  errorSummary = null,
  onErrorsResolved,
  edges = [],
  leagueFilter = 'NCAAM',
  onOpenKenpomUpload,
  onPasteKenpomClipboard,
  embedded = false,
}) => {
  const [detailsOpen, setDetailsOpen] = useState(embedded);
  const [selectedSource, setSelectedSource] = useState(null);
  const [sendingTestAlert, setSendingTestAlert] = useState(false);
  const [testAlertStatus, setTestAlertStatus] = useState(null); // 'sent' | 'failed' | null
  const [clearingErrors, setClearingErrors] = useState(false);

  const handleClearErrors = async () => {
    if (clearingErrors) return;
    setClearingErrors(true);
    try {
      await api.post('/api/admin/errors/resolve');
      onErrorsResolved?.();
    } catch {
      // keep existing error banner visible if resolve call fails
    } finally {
      setClearingErrors(false);
    }
  };

  const handleSendTestAlert = async () => {
    if (sendingTestAlert) return;
    setSendingTestAlert(true);
    setTestAlertStatus(null);
    try {
      const res = await api.post('/api/alerts/test');
      setTestAlertStatus(res?.data?.ok ? 'sent' : 'failed');
    } catch {
      setTestAlertStatus('failed');
    } finally {
      setSendingTestAlert(false);
    }
  };

  const {
    bySource,
    leagueGamesCount,
    withOdds,
    missingOddsCount,
    activeFeedCount,
    totalFeeds,
    feedsHealthy,
    kenpomOk,
  } = summarizeDataHealth(dataHealth, edges, leagueFilter);

  const activeDetail = selectedSource ? bySource[selectedSource] : null;
  const activeNotes = selectedSource ? formatFeedNotes(selectedSource, activeDetail) : '';
  const activeCount = activeDetail?.last_row_count ?? activeDetail?.row_count;

  const containerCls = embedded
    ? 'space-y-2.5'
    : 'rounded-xl border border-slate-800/80 bg-slate-900/60 px-3 py-2 space-y-2';

  return (
    <div className={containerCls}>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border font-semibold ${
              feedsHealthy
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
                : 'bg-amber-500/10 border-amber-500/35 text-amber-300'
            }`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${feedsHealthy ? 'bg-emerald-400' : 'bg-amber-400'}`} aria-hidden="true" />
            <span>Data Sources: {activeFeedCount}/{totalFeeds} Ready</span>
          </span>

          <span className="text-slate-400 text-[11px] px-1">
            Odds loaded on <strong className="font-mono text-slate-200">{withOdds}/{leagueGamesCount}</strong> games
          </span>

          {missingOddsCount > 0 && (
            <span className="px-2 py-0.5 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-200 text-[11px] font-semibold">
              {missingOddsCount} missing odds
            </span>
          )}

          {leagueFilter === 'NCAAM' && !kenpomOk && (
            <span className="px-2 py-0.5 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-200 text-[11px] font-semibold">
              KenPom Needs Update
            </span>
          )}

          {alertStatus && typeof alertStatus === 'object' && (
            <div className="inline-flex flex-wrap items-center gap-1.5">
              <span
                className={`px-2 py-0.5 rounded-full border text-[11px] font-semibold ${
                  alertStatus.configured
                    ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
                    : 'bg-slate-900 border-slate-700 text-slate-400'
                }`}
                title={
                  alertStatus.configured
                    ? `Lock alerts enabled via ${(alertStatus.channels || []).join(', ')}`
                    : 'No ntfy, Discord, Telegram, or generic webhook configured for pick/parlay lock alerts'
                }
              >
                {alertStatus.configured
                  ? `Alerts: ${(alertStatus.channels || []).join(', ')}`
                  : 'Alerts: Off'}
              </span>
              {alertStatus.configured && (
                <button
                  type="button"
                  disabled={sendingTestAlert}
                  onClick={handleSendTestAlert}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border border-slate-700 bg-slate-900 hover:bg-slate-800 text-[11px] font-semibold text-slate-200 transition cursor-pointer disabled:opacity-50"
                >
                  <Bell size={10} aria-hidden="true" />
                  <span>
                    {sendingTestAlert
                      ? 'Sending…'
                      : testAlertStatus === 'sent'
                        ? 'Sent!'
                        : testAlertStatus === 'failed'
                          ? 'Failed'
                          : 'Test Alert'}
                  </span>
                </button>
              )}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {!embedded && (
            <button
              type="button"
              aria-expanded={detailsOpen}
              onClick={() => {
                setDetailsOpen((v) => !v);
                if (detailsOpen) setSelectedSource(null);
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-800 bg-slate-950/70 hover:bg-slate-800 text-[11px] font-semibold text-slate-300 hover:text-white cursor-pointer"
            >
              <span>View Sources</span>
              {detailsOpen ? <ChevronUp size={12} aria-hidden="true" /> : <ChevronDown size={12} aria-hidden="true" />}
            </button>
          )}

          {leagueFilter === 'NCAAM' && (
            <>
              <button
                type="button"
                onClick={onPasteKenpomClipboard}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 text-[11px] font-semibold transition cursor-pointer"
              >
                <ClipboardPaste size={11} aria-hidden="true" />
                <span>Paste KenPom</span>
              </button>
              <button
                type="button"
                onClick={onOpenKenpomUpload}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[11px] font-semibold transition cursor-pointer ${
                  kenpomOk
                    ? 'bg-slate-800 hover:bg-slate-700 border-slate-700 text-slate-200'
                    : 'bg-amber-500/15 hover:bg-amber-500/25 border-amber-500/40 text-amber-200'
                }`}
              >
                <Upload size={11} aria-hidden="true" />
                <span>{kenpomOk ? 'Update KenPom' : 'Enable KenPom'}</span>
              </button>
            </>
          )}
        </div>
      </div>

      {(detailsOpen || embedded) && (
        <div className="rounded-lg border border-slate-800 bg-slate-950/80 p-3 text-xs space-y-2.5">
          <div className={`grid grid-cols-1 sm:grid-cols-2 ${embedded ? '' : 'lg:grid-cols-4'} gap-2`}>
            {FEED_DEFS.map((feed) => {
              const row = bySource[feed.key];
              const state = getFeedState(row, feed.key);
              const Icon = state.Icon;
              const isSelected = selectedSource === feed.key;
              const fullTitle = FEED_LABEL_MAP[feed.key] || feed.label;
              const displayLabel = embedded ? feed.label : fullTitle;
              return (
                <button
                  key={feed.key}
                  type="button"
                  title={fullTitle}
                  onClick={() => setSelectedSource(isSelected ? null : feed.key)}
                  className={`text-left rounded-lg border px-2.5 py-2 transition cursor-pointer ${
                    isSelected
                      ? 'border-indigo-400/50 bg-slate-900'
                      : 'border-slate-800/90 bg-slate-900/50 hover:border-slate-700'
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5 min-w-0">
                    <span className="font-semibold text-slate-100 min-w-0 truncate">{displayLabel}</span>
                    <Icon size={12} className={`${state.textCls} shrink-0`} aria-hidden="true" />
                  </div>
                  <div className={`mt-0.5 text-[11px] ${state.textCls}`}>{state.statusText}</div>
                </button>
              );
            })}
          </div>

          {(errorSummary?.open_24h || 0) > 0 && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-2.5 py-2 space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-rose-200 inline-flex items-center gap-1.5">
                  <XCircle size={12} className="text-rose-400 shrink-0" aria-hidden="true" />
                  <span>
                    Bug Catcher: {errorSummary.open_24h} issue{errorSummary.open_24h === 1 ? '' : 's'} in last 24h
                  </span>
                </span>
                <button
                  type="button"
                  onClick={handleClearErrors}
                  disabled={clearingErrors}
                  className="text-rose-200 hover:text-white underline font-semibold cursor-pointer disabled:opacity-50"
                >
                  {clearingErrors ? 'Clearing...' : 'Clear'}
                </button>
              </div>
              <div className="space-y-1 text-rose-100/90">
                {(errorSummary.items || []).slice(0, 3).map((errItem) => (
                  <div key={errItem.fingerprint} className="flex items-start justify-between gap-2">
                    <span className="min-w-0 break-words">
                      <strong className="text-rose-200">{errItem.source}</strong>
                      {errItem.occurrences > 1 ? ` ×${errItem.occurrences}` : ''}:{' '}
                      {String(errItem.message || '').slice(0, 120)}
                    </span>
                    <span className="text-rose-300/75 whitespace-nowrap shrink-0">
                      {formatAge(errItem.last_seen_at)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {selectedSource && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/80 text-slate-300">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-bold text-white">{FEED_LABEL_MAP[selectedSource] || selectedSource}:</span>
                <span>
                  <strong className="text-slate-100">
                    {getFeedState(activeDetail, selectedSource).ok ? 'Active' : 'Needs Update'}
                  </strong>
                  {activeCount != null ? ` • ${activeCount} records` : ''}
                  {(activeDetail?.last_success_at || activeDetail?.updated_at)
                    ? ` • Synced ${formatAge(activeDetail.last_success_at || activeDetail.updated_at)}`
                    : ''}
                  {activeNotes ? ` • ${activeNotes}` : ''}
                </span>
                {selectedSource === 'kenpom' && !kenpomOk && (
                  <button
                    type="button"
                    onClick={onOpenKenpomUpload}
                    className="text-amber-300 hover:text-amber-200 font-semibold underline cursor-pointer ml-1"
                  >
                    Set up KenPom now →
                  </button>
                )}
              </div>
              <button
                type="button"
                onClick={() => setSelectedSource(null)}
                className="text-slate-400 hover:text-white underline text-[11px] cursor-pointer"
              >
                Clear
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default TodayDataHealthStrip;
