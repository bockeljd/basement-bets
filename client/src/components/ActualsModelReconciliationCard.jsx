import { useCallback, useEffect, useRef, useState } from 'react';
import { RefreshCw, Target } from 'lucide-react';
import api from '../api/axios';
import { loadCache } from '../utils/httpCache';

const fmtOdds = (o) => {
  if (o === null || o === undefined || o === '') return '—';
  const n = Number(o);
  if (!Number.isFinite(n)) return '—';
  return n > 0 ? `+${n}` : `${n}`;
};

const fmtCurrency = (val) =>
  new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(val || 0));

export default function ActualsModelReconciliationCard({
  onOpenModelPerformance = null,
  onOpenSync = null,
}) {
  const cachedInit = loadCache('/api/actuals/model-reconciliation', { lookback_days: 120, league: 'NCAAM' })?.payload || null;
  const hasDataRef = useRef(Boolean(cachedInit));
  const [data, setData] = useState(cachedInit);
  const [loading, setLoading] = useState(!cachedInit);
  const [error, setError] = useState(null);

  const loadReconciliation = useCallback(async () => {
    setLoading((prev) => (hasDataRef.current ? prev : true));
    setError(null);
    try {
      const res = await api.get('/api/actuals/model-reconciliation', {
        params: { lookback_days: 120, league: 'NCAAM' },
      });
      hasDataRef.current = Boolean(res.data);
      setData(res.data || null);
    } catch (err) {
      setError(err.response?.data?.detail || 'Could not load model reconciliation.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadReconciliation();
  }, [loadReconciliation]);

  const summary = data?.summary || {};
  const matches = Array.isArray(data?.matches) ? data.matches : [];
  const alignedTotal = (Number(summary.aligned_count) || 0) + (Number(summary.faded_count) || 0);
  const priceEdgePct = summary.avg_price_edge_vs_model_pct != null ? Number(summary.avg_price_edge_vs_model_pct) : null;
  const priceEdgeDesc =
    priceEdgePct === null
      ? 'Not enough odds data yet'
      : priceEdgePct > 0.05
        ? 'Better odds on average'
        : priceEdgePct < -0.05
          ? 'Worse odds on average'
          : 'Same odds on average';

  return (
    <div className="bg-slate-900 border border-slate-800 p-6 rounded-xl backdrop-blur-sm space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-xl font-bold flex items-center gap-2 text-white">
            <Target className="text-indigo-400" size={20} aria-hidden="true" />
            <span>Your Bets vs. Model Picks</span>
          </h3>
          <p className="text-xs text-slate-400 mt-0.5">
            Compares the odds you got at DraftKings and FanDuel against the model’s locked lines (last 120 days).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {onOpenModelPerformance && (
            <button
              type="button"
              onClick={onOpenModelPerformance}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-indigo-500/15 hover:bg-indigo-500/25 border border-indigo-400/35 text-xs font-semibold text-indigo-200 cursor-pointer"
            >
              <span>View Model Performance →</span>
            </button>
          )}
          <button
            type="button"
            onClick={loadReconciliation}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-200 disabled:opacity-60 cursor-pointer"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
            <span>{loading ? 'Refreshing...' : 'Refresh'}</span>
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-red-950/40 border border-red-500/40 text-xs text-red-200">
          {error}
        </div>
      )}

      {!loading && !error && matches.length === 0 && (
        <div className="p-4 rounded-xl bg-slate-950/50 border border-slate-800 text-xs text-slate-400">
          No recent DraftKings or FanDuel bets matched graded model picks yet. Sync your slips in{' '}
          {onOpenSync ? (
            <button
              type="button"
              onClick={onOpenSync}
              className="font-semibold text-emerald-300 hover:text-emerald-200 underline cursor-pointer"
            >
              Sync DK / FanDuel
            </button>
          ) : (
            <strong className="text-slate-200">Sync DK / FanDuel</strong>
          )}{' '}
          to compare your placed odds and profit against the model.
        </div>
      )}

      {matches.length > 0 && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <div className="bg-slate-800/40 border border-slate-700 rounded-xl p-4">
              <div className="text-[10px] uppercase tracking-widest text-slate-400 font-black">Followed Model</div>
              <div className="text-2xl font-black text-white mt-1">
                {summary.follow_rate_pct != null ? `${Number(summary.follow_rate_pct).toFixed(0)}%` : '—'}
              </div>
              <div className="text-xs text-slate-400 mt-1">
                {summary.aligned_count ?? 0} matched &bull; {summary.faded_count ?? 0} went against
              </div>
            </div>

            <div className="bg-slate-800/40 border border-slate-700 rounded-xl p-4">
              <div className="text-[10px] uppercase tracking-widest text-slate-400 font-black">Odds vs. Model</div>
              <div
                className={`text-2xl font-black mt-1 ${
                  (priceEdgePct ?? 0) >= 0 ? 'text-emerald-400' : 'text-amber-400'
                }`}
              >
                {priceEdgePct != null
                  ? `${priceEdgePct >= 0 ? '+' : '−'}${Math.abs(priceEdgePct).toFixed(2)}%`
                  : '—'}
              </div>
              <div className="text-xs text-slate-400 mt-1">
                {priceEdgeDesc}
              </div>
            </div>

            <div className="bg-slate-800/40 border border-slate-700 rounded-xl p-4">
              <div className="text-[10px] uppercase tracking-widest text-slate-400 font-black">Your Return</div>
              <div
                className={`text-2xl font-black mt-1 ${
                  (summary.actual_roi_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-red-400'
                }`}
              >
                {summary.actual_roi_pct != null ? `${Number(summary.actual_roi_pct).toFixed(1)}%` : '—'}
              </div>
              <div className="text-xs text-slate-400 mt-1">
                {alignedTotal > 0 ? `On ${summary.aligned_count ?? 0} shared picks · ` : ''}
                {summary.aligned_record || '0-0'} ({fmtCurrency(summary.aligned_profit)})
              </div>
            </div>

            <div className="bg-slate-800/40 border border-slate-700 rounded-xl p-4">
              <div className="text-[10px] uppercase tracking-widest text-slate-400 font-black">Model Return</div>
              <div
                className={`text-2xl font-black mt-1 ${
                  (summary.model_roi_on_same_picks_pct ?? 0) >= 0 ? 'text-emerald-400' : 'text-red-400'
                }`}
              >
                {summary.model_roi_on_same_picks_pct != null
                  ? `${Number(summary.model_roi_on_same_picks_pct).toFixed(1)}%`
                  : '—'}
              </div>
              <div className="text-xs text-slate-400 mt-1">
                {summary.execution_gap_roi_pct != null
                  ? `Your difference: ${summary.execution_gap_roi_pct >= 0 ? '+' : '−'}${Math.abs(Number(summary.execution_gap_roi_pct)).toFixed(1)}%`
                  : 'Waiting on finished games'}
              </div>
            </div>
          </div>

          <div
            className="overflow-x-auto border border-slate-800 rounded-xl"
            role="region"
            aria-label="Placed bets matched against model picks"
            tabIndex={0}
          >
            <table className="min-w-full text-left text-xs">
              <caption className="sr-only">
                Comparison of your placed sportsbook bets versus model picks, odds, and profit
              </caption>
              <thead className="bg-slate-950/60 border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th scope="col" className="py-2.5 px-3">Date</th>
                  <th scope="col" className="py-2.5 px-3">Matchup</th>
                  <th scope="col" className="py-2.5 px-3">Your Bet</th>
                  <th scope="col" className="py-2.5 px-3">Model Pick</th>
                  <th scope="col" className="py-2.5 px-3 text-right">Odds Diff</th>
                  <th scope="col" className="py-2.5 px-3 text-right">Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {matches.slice(0, 15).map((m, idx) => {
                  const rowEdge = m.price_edge_vs_model_pct != null ? Number(m.price_edge_vs_model_pct) : null;
                  const rowEdgeBadge =
                    rowEdge === null
                      ? '—'
                      : rowEdge > 0.05
                        ? 'Better odds'
                        : rowEdge < -0.05
                          ? 'Worse odds'
                          : 'Same odds';
                  return (
                    <tr key={`${m.bet_id || idx}`} className="hover:bg-slate-800/30">
                      <td className="py-2.5 px-3 text-slate-400 whitespace-nowrap">{m.date}</td>
                      <td className="py-2.5 px-3 text-slate-200 font-medium">{m.matchup}</td>
                      <td className="py-2.5 px-3">
                        <div className="text-slate-100 font-semibold">{m.bet_selection}</div>
                        <div className="text-[11px] text-slate-400">
                          {m.provider} &bull; {fmtOdds(m.bet_odds)} &bull;{' '}
                          <span className={m.aligned ? 'text-emerald-400' : 'text-amber-400'}>
                            {m.aligned ? 'Matched' : 'Faded'}
                          </span>
                        </div>
                      </td>
                      <td className="py-2.5 px-3">
                        <div className="text-slate-200">{m.model_selection}</div>
                        <div className="text-[11px] text-slate-400">
                          Locked at {fmtOdds(m.model_odds)}
                        </div>
                      </td>
                      <td
                        className={`py-2.5 px-3 text-right font-medium ${
                          rowEdge === null
                            ? 'text-slate-500'
                            : rowEdge > 0.05
                              ? 'text-emerald-400'
                              : rowEdge < -0.05
                                ? 'text-amber-400'
                                : 'text-slate-300'
                        }`}
                      >
                        <div>{rowEdgeBadge}</div>
                        {rowEdge !== null && (
                          <div className="text-[11px] font-mono opacity-80">
                            {`${rowEdge >= 0 ? '+' : '−'}${Math.abs(rowEdge).toFixed(2)}%`}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-3 text-right font-mono whitespace-nowrap">
                        <div className="text-slate-300">{fmtCurrency(m.wager)}</div>
                        <div
                          className={`text-[11px] font-bold ${
                            m.status === 'PENDING'
                              ? 'text-amber-300'
                              : m.profit >= 0
                                ? 'text-emerald-400'
                                : 'text-red-400'
                          }`}
                        >
                          {m.status === 'PENDING' ? 'Open' : fmtCurrency(m.profit)}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
