import { normalizeActualStatus as normalizeStatus } from '../utils/actualBetStatus';
import { evaluateActualBetLive } from '../utils/actualBetLiveTracker';
import { useMemo, useState } from 'react';
import { Activity, TrendingUp } from 'lucide-react';
import ActualsModelReconciliationCard from './ActualsModelReconciliationCard';

export default function PerformanceView({
  timeSeries,
  financials: _financials,
  periodStats,
  bets,
  liveGames = [],
  onOpenTransactions,
  onOpenModelPerformance,
  onOpenSync,
  formatCurrency,
}) {
  // Performance tab is focused on actual DraftKings & FanDuel betting performance + breakdowns.
  const [minSegmentBets] = useState(1);
  const [segmentWindow, setSegmentWindow] = useState('30d'); // 30d | 90d | all

  const parseBetDate = (b) => {
    const s = b?.date_et || b?.settled_at || b?.placed_at || b?.sort_date || b?.date || b?.created_at;
    if (!s) return null;
    let iso = String(s).trim().replace(' ', 'T');
    if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) {
      iso = `${iso}T12:00:00Z`;
    } else if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(iso) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(iso)) {
      iso = `${iso}Z`;
    }
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d;
  };

  const normalizeBook = (b) => {
    const raw = String(b?.provider || b?.sportsbook || '').toLowerCase();
    if (raw.includes('draftkings') || raw === 'dk') return 'DraftKings';
    if (raw.includes('fanduel') || raw === 'fd') return 'FanDuel';
    return null;
  };

  const dkFdBets = useMemo(() => {
    return (bets || [])
      .filter((b) => {
        if (!normalizeBook(b)) return false;
        if (b.category && String(b.category).toLowerCase() === 'transaction') return false;
        const bt = String(b.bet_type || '').toLowerCase();
        if (bt === 'deposit' || bt === 'withdrawal' || bt === 'other') return false;
        return true;
      })
      .sort((a, b) => {
        const da = parseBetDate(a)?.getTime() || 0;
        const db = parseBetDate(b)?.getTime() || 0;
        return db - da;
      });
  }, [bets]);

  const settledBets = useMemo(() => {
    return dkFdBets.filter((b) => {
      const st = normalizeStatus(b.status);
      return ['WON', 'LOST', 'PUSH', 'CASHED_OUT'].includes(st);
    });
  }, [dkFdBets]);

  const livePeriodStats = useMemo(() => {
    if (!settledBets.length) return periodStats || {};
    const now = new Date();
    const msDay = 24 * 60 * 60 * 1000;
    const ytdStart = new Date(now.getFullYear(), 0, 1);

    const summarize = (list) => {
      let wins = 0;
      let losses = 0;
      let pushes = 0;
      let wager = 0;
      let net_profit = 0;
      list.forEach((b) => {
        const st = normalizeStatus(b.status);
        const w = Number(b.wager ?? b.stake ?? 0) || 0;
        const p = Number(b.profit ?? 0) || 0;
        wager += w;
        net_profit += p;
        if (st === 'WON' || (st === 'CASHED_OUT' && p > 0)) wins += 1;
        else if (st === 'LOST' || (st === 'CASHED_OUT' && p < 0)) losses += 1;
        else pushes += 1;
      });
      const decided = wins + losses;
      return {
        bets: list.length,
        wins,
        losses,
        pushes,
        wager,
        net_profit,
        roi: wager > 0 ? (net_profit / wager) * 100 : 0,
        actual_win_rate: decided > 0 ? (wins / decided) * 100 : 0,
      };
    };

    return {
      '7d': summarize(settledBets.filter((b) => { const d = parseBetDate(b); return d && d >= new Date(now.getTime() - 7 * msDay); })),
      '30d': summarize(settledBets.filter((b) => { const d = parseBetDate(b); return d && d >= new Date(now.getTime() - 30 * msDay); })),
      'ytd': summarize(settledBets.filter((b) => { const d = parseBetDate(b); return d && d >= ytdStart; })),
      'all': summarize(settledBets),
    };
  }, [settledBets, periodStats]);

  const bookSummary = useMemo(() => {
    return ['DraftKings', 'FanDuel'].map((bookName) => {
      const bookAll = dkFdBets.filter((b) => normalizeBook(b) === bookName);
      const bookSettled = settledBets.filter((b) => normalizeBook(b) === bookName);
      const bookOpen = bookAll.filter((b) => normalizeStatus(b.status) === 'OPEN');
      let wins = 0;
      let losses = 0;
      let wager = 0;
      let profit = 0;
      bookSettled.forEach((b) => {
        const st = normalizeStatus(b.status);
        const w = Number(b.wager ?? b.stake ?? 0) || 0;
        const p = Number(b.profit ?? 0) || 0;
        wager += w;
        profit += p;
        if (st === 'WON' || (st === 'CASHED_OUT' && p > 0)) wins += 1;
        else if (st === 'LOST' || (st === 'CASHED_OUT' && p < 0)) losses += 1;
      });
      const latestDate = bookAll.length > 0 ? parseBetDate(bookAll[0]) : null;
      return {
        book: bookName,
        wins,
        losses,
        openCount: bookOpen.length,
        wager,
        profit,
        roi: wager > 0 ? (profit / wager) * 100 : 0,
        latestDateStr: latestDate ? latestDate.toLocaleDateString('en-US', { timeZone: 'America/New_York', month: 'short', day: 'numeric' }) : '—',
      };
    });
  }, [dkFdBets, settledBets]);

  const recentDkFdBets = useMemo(() => dkFdBets.slice(0, 10), [dkFdBets]);

  const liveOpenSweats = useMemo(() => {
    if (!Array.isArray(liveGames) || liveGames.length === 0) return [];
    const list = [];
    for (const b of dkFdBets) {
      const live = evaluateActualBetLive(b, liveGames);
      if (live && (live.isLive || live.isFinal)) {
        list.push({ bet: b, live });
      }
    }
    return list;
  }, [dkFdBets, liveGames]);

  const liveByBetId = useMemo(() => {
    const map = new Map();
    for (const item of liveOpenSweats) {
      if (item.bet?.id != null) map.set(String(item.bet.id), item.live);
    }
    return map;
  }, [liveOpenSweats]);

  const segmentAgg = useMemo(() => {
    const now = new Date();
    const msDay = 24 * 60 * 60 * 1000;
    const cutoff =
      segmentWindow === '30d'
        ? new Date(now.getTime() - 30 * msDay)
        : segmentWindow === '90d'
          ? new Date(now.getTime() - 90 * msDay)
          : null;

    const inWindow = (b) => {
      if (!cutoff) return true;
      const d = parseBetDate(b);
      if (!d) return false;
      return d >= cutoff;
    };

    const add = (map, b) => {
      const sport = (b.sport || 'Unknown').toUpperCase();
      const bt = b.bet_type || 'Unknown';
      const key = `${sport}|||${bt}`;
      if (!map[key]) {
        map[key] = { sport, bet_type: bt, bets: 0, wins: 0, losses: 0, push: 0, wager: 0, profit: 0, odds_sum: 0, odds_n: 0 };
      }
      const r = map[key];
      const st = normalizeStatus(b.status);
      const w = Number(b.wager ?? b.stake ?? 0) || 0;
      const p = Number(b.profit ?? 0) || 0;
      r.bets += 1;
      if (st === 'WON' || (st === 'CASHED_OUT' && p > 0)) r.wins += 1;
      else if (st === 'LOST' || (st === 'CASHED_OUT' && p < 0)) r.losses += 1;
      else r.push += 1;
      r.wager += w;
      r.profit += p;

      const o = b.odds === null || b.odds === undefined || b.odds === '' ? null : Number(b.odds);
      if (o !== null && Number.isFinite(o)) {
        r.odds_sum += o;
        r.odds_n += 1;
      }
    };

    const all = {};
    settledBets.filter(inWindow).forEach((b) => add(all, b));

    const toRows = (map) =>
      Object.values(map).map((r) => {
        const decided = r.wins + r.losses;
        const winp = decided > 0 ? (r.wins / decided) * 100 : 0;
        const roi = r.wager > 0 ? (r.profit / r.wager) * 100 : 0;
        const avgStake = r.bets > 0 ? r.wager / r.bets : 0;
        const profitPerBet = r.bets > 0 ? r.profit / r.bets : 0;
        const avgOdds = r.odds_n > 0 ? r.odds_sum / r.odds_n : null;
        return {
          ...r,
          actual_win_rate: Number(winp.toFixed(1)),
          roi: Number(roi.toFixed(1)),
          profit: Number(r.profit.toFixed(2)),
          wager: Number(r.wager.toFixed(2)),
          avg_stake: Number(avgStake.toFixed(2)),
          profit_per_bet: Number(profitPerBet.toFixed(2)),
          avg_odds: avgOdds === null ? null : Number(avgOdds.toFixed(0)),
        };
      });

    return {
      rows: toRows(all).filter((r) => r.bets >= minSegmentBets),
    };
  }, [settledBets, minSegmentBets, segmentWindow]);

  if ((!timeSeries || timeSeries.length === 0) && settledBets.length === 0 && dkFdBets.length === 0) {
    return (
      <div className="space-y-6">
        <ActualsModelReconciliationCard
          onOpenModelPerformance={onOpenModelPerformance}
          onOpenSync={onOpenSync}
        />
        <div className="bg-slate-900 border border-slate-800 p-10 rounded-xl text-center">
          <p className="text-gray-400">
            No DraftKings or FanDuel bets synced yet.{' '}
            {onOpenSync ? (
              <button
                type="button"
                onClick={onOpenSync}
                className="font-semibold text-emerald-300 hover:text-emerald-200 underline cursor-pointer"
              >
                Sync DK / FanDuel
              </button>
            ) : (
              'Use Sync DK / FanDuel'
            )}{' '}
            to pull your latest slips.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6 animate-in fade-in slide-in-from-bottom-4 duration-500">
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {bookSummary.map((bs) => {
          const isDk = bs.book === 'DraftKings';
          return (
            <div
              key={bs.book}
              className={`rounded-xl border p-4 bg-slate-900/80 ${isDk ? 'border-emerald-500/35' : 'border-blue-500/35'}`}
            >
              <div className="flex items-center justify-between gap-2 mb-3">
                <span className={`text-sm font-bold ${isDk ? 'text-emerald-300' : 'text-blue-300'}`}>
                  {bs.book}
                </span>
                <span className="text-[11px] text-slate-400">
                  Latest bet: <strong className="text-slate-200">{bs.latestDateStr}</strong>
                  {bs.openCount > 0 ? ` · ${bs.openCount} open` : ''}
                </span>
              </div>
              <div className="grid grid-cols-3 gap-3 text-xs">
                <div>
                  <div className="text-slate-400">Net Profit</div>
                  <div className={`font-mono font-bold text-base ${bs.profit >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {bs.profit >= 0 ? '+' : ''}
                    {formatCurrency(bs.profit)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-400">ROI</div>
                  <div className={`font-mono font-bold text-base ${bs.roi >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {bs.roi >= 0 ? '+' : ''}
                    {bs.roi.toFixed(1)}%
                  </div>
                </div>
                <div>
                  <div className="text-slate-400">Record</div>
                  <div className="font-mono font-bold text-base text-white">
                    {bs.wins}–{bs.losses}
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      <div className="bg-slate-900 border border-slate-800 p-6 rounded-xl backdrop-blur-sm">
        <h3 className="text-lg font-bold mb-4 flex items-center gap-2">
          <TrendingUp className="text-blue-400" size={18} /> Betting Performance (DraftKings &amp; FanDuel)
        </h3>

        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          {['7d', '30d', 'ytd', 'all'].map((k) => {
            const w = livePeriodStats?.[k];
            if (!w) return null;
            const profit = Number(w.net_profit || 0);
            const roi = Number(w.roi || 0);
            return (
              <div key={k} className="bg-slate-800/40 border border-slate-700/80 rounded-xl p-3.5">
                <div className="text-[10px] uppercase tracking-widest text-slate-400 font-bold mb-2">
                  {k === '7d' ? 'Last 7 days' : k === '30d' ? 'Last 30 days' : k === 'ytd' ? 'YTD' : 'All-time'}
                </div>
                <div className="space-y-1 text-xs">
                  <div className="flex items-baseline justify-between">
                    <span className="text-slate-400">Profit</span>
                    <span className={`font-mono font-bold text-sm ${profit >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {profit >= 0 ? '+' : ''}
                      {formatCurrency(profit)}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-slate-400">ROI</span>
                    <span className={`font-mono font-bold ${roi >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {roi >= 0 ? '+' : ''}
                      {roi.toFixed(1)}%
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-slate-400">Record</span>
                    <span className="font-mono font-bold text-white">
                      {w.wins}–{w.losses} ({Number(w.actual_win_rate || 0).toFixed(0)}%)
                    </span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <ActualsModelReconciliationCard
        onOpenModelPerformance={onOpenModelPerformance}
        onOpenSync={onOpenSync}
      />

      {liveOpenSweats.length > 0 && (
        <div className="bg-slate-900 border border-rose-500/35 p-5 rounded-xl space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold uppercase tracking-wider text-rose-300 flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
              Open Bets Live Sweat ({liveOpenSweats.length})
            </h3>
            <span className="text-[11px] text-slate-400">Live scoreboard &amp; pace vs your ticket</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {liveOpenSweats.map(({ bet, live }) => {
              const book = normalizeBook(bet);
              const stake = Number(bet.wager ?? bet.stake ?? 0) || 0;
              const pillCls =
                live.coverTone === 'win'
                  ? 'bg-emerald-500/20 border-emerald-400/45 text-emerald-200'
                  : live.coverTone === 'loss'
                    ? 'bg-rose-500/20 border-rose-400/45 text-rose-200'
                    : live.coverTone === 'tossup'
                      ? 'bg-amber-500/15 border-amber-400/40 text-amber-200'
                      : 'bg-slate-800 border-slate-700 text-slate-200';
              return (
                <div key={bet.id || bet.selection} className="rounded-xl border border-slate-800 bg-slate-950/50 p-3 space-y-1.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-slate-100 truncate">{bet.selection || bet.description || 'Bet'}</span>
                    <span className="font-mono text-slate-300 shrink-0">{book === 'DraftKings' ? 'DK' : 'FD'} · {formatCurrency(stake)}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-[11px] text-slate-300">
                    <span className="font-mono truncate">{live.scoreText}</span>
                    <span className="text-rose-300 font-semibold shrink-0">{live.clockText}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="text-slate-400 truncate">{live.paceText}</span>
                    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] font-bold shrink-0 ${pillCls}`}>
                      <Activity size={10} aria-hidden="true" />
                      <span>
                        {live.trendLabel}
                        {live.liveWinProb != null && !live.isFinal ? ` (${Math.round(live.liveWinProb * 100)}%)` : ''}
                      </span>
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {recentDkFdBets.length > 0 && (
        <div className="bg-slate-900 border border-slate-800 p-5 rounded-xl">
          <div className="flex items-center justify-between gap-2 mb-3">
            <h3 className="text-sm font-bold uppercase tracking-wider text-slate-200">
              Latest DraftKings &amp; FanDuel Bets
            </h3>
            <button
              type="button"
              onClick={() => onOpenTransactions?.({})}
              className="text-xs font-semibold text-indigo-300 hover:text-indigo-200 underline cursor-pointer"
            >
              View all bets
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400">
                  <th className="py-2 pr-3 font-medium">Date</th>
                  <th className="py-2 pr-3 font-medium">Book</th>
                  <th className="py-2 pr-3 font-medium">Pick</th>
                  <th className="py-2 pr-3 font-medium text-right">Stake</th>
                  <th className="py-2 pr-3 font-medium text-right">Result</th>
                  <th className="py-2 font-medium text-right">P/L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {recentDkFdBets.map((b, idx) => {
                  const book = normalizeBook(b);
                  const st = normalizeStatus(b.status);
                  const dt = parseBetDate(b);
                  const stake = Number(b.wager ?? b.stake ?? 0) || 0;
                  const profit = Number(b.profit ?? 0) || 0;
                  const liveStatus = st === 'OPEN' && b.id != null ? liveByBetId.get(String(b.id)) : null;
                  return (
                    <tr key={b.id || idx} className="hover:bg-slate-800/30">
                      <td className="py-2 pr-3 font-mono text-slate-400 whitespace-nowrap">
                        {dt ? dt.toLocaleDateString('en-US', { timeZone: 'America/New_York', month: 'short', day: 'numeric' }) : '—'}
                      </td>
                      <td className="py-2 pr-3 whitespace-nowrap">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                            book === 'DraftKings' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-blue-500/15 text-blue-300'
                          }`}
                        >
                          {book === 'DraftKings' ? 'DK' : 'FD'}
                        </span>
                      </td>
                      <td
                        className="py-2 pr-3 text-slate-100 max-w-[260px]"
                        title={b.description || b.selection || b.event_name || ''}
                      >
                        <div className="truncate">{b.selection || b.description || b.event_name || 'Bet'}</div>
                        {liveStatus && (
                          <div className="mt-0.5 text-[10px] font-mono text-slate-400 truncate">
                            {liveStatus.scoreText} · {liveStatus.clockText}
                            {liveStatus.paceText ? ` · ${liveStatus.paceText}` : ''}
                          </div>
                        )}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-slate-300 whitespace-nowrap">
                        {formatCurrency(stake)}
                      </td>
                      <td className="py-2 pr-3 text-right whitespace-nowrap">
                        {liveStatus ? (
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                              liveStatus.coverTone === 'win'
                                ? 'bg-emerald-500/20 text-emerald-300'
                                : liveStatus.coverTone === 'loss'
                                  ? 'bg-rose-500/20 text-rose-300'
                                  : liveStatus.coverTone === 'tossup'
                                    ? 'bg-amber-500/20 text-amber-200'
                                    : 'bg-sky-500/15 text-sky-300'
                            }`}
                          >
                            {liveStatus.trendLabel}
                          </span>
                        ) : (
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                              st === 'WON'
                                ? 'bg-emerald-500/15 text-emerald-300'
                                : st === 'LOST'
                                  ? 'bg-rose-500/15 text-rose-300'
                                  : st === 'OPEN'
                                    ? 'bg-sky-500/15 text-sky-300'
                                    : 'bg-slate-800 text-slate-300'
                            }`}
                          >
                            {st}
                          </span>
                        )}
                      </td>
                      <td
                        className={`py-2 text-right font-mono font-bold whitespace-nowrap ${
                          st === 'OPEN' ? 'text-slate-400' : profit >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {st === 'OPEN' ? '—' : `${profit >= 0 ? '+' : ''}${formatCurrency(profit)}`}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="bg-slate-900 border border-slate-800 p-5 rounded-xl space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-bold uppercase tracking-wider text-slate-200">
            Performance by Sport &amp; Bet Type
          </h3>
          <div className="inline-flex gap-1 p-0.5 rounded-lg bg-slate-950 border border-slate-800">
            {[
              { id: '30d', label: '30d' },
              { id: '90d', label: '90d' },
              { id: 'all', label: 'All-time' },
            ].map((w) => (
              <button
                key={w.id}
                type="button"
                onClick={() => setSegmentWindow(w.id)}
                className={`px-2.5 py-1 rounded-md text-xs font-semibold cursor-pointer ${
                  segmentWindow === w.id ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {w.label}
              </button>
            ))}
          </div>
        </div>

        {(segmentAgg.rows || []).length === 0 ? (
          <div className="text-slate-500 text-xs py-3">No settled bets in this window yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400">
                  <th className="py-2 pr-3 font-medium">Sport · Type</th>
                  <th className="py-2 pr-3 text-right font-medium">W–L</th>
                  <th className="py-2 pr-3 text-right font-medium">Win%</th>
                  <th className="py-2 pr-3 text-right font-medium">Wagered</th>
                  <th className="py-2 pr-3 text-right font-medium">ROI</th>
                  <th className="py-2 text-right font-medium">Realized P/L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {(segmentAgg.rows || [])
                  .slice()
                  .sort((a, b) => Number(b.profit || 0) - Number(a.profit || 0))
                  .slice(0, 15)
                  .map((r, i) => (
                    <tr
                      key={i}
                      onClick={() => onOpenTransactions?.({ sport: r.sport, type: r.bet_type })}
                      className="hover:bg-slate-800/35 cursor-pointer"
                    >
                      <td className="py-2 pr-3 text-slate-100 font-semibold">
                        {r.sport} <span className="text-slate-400 font-normal">· {r.bet_type}</span>
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-slate-200">
                        {r.wins}–{r.losses}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-slate-300">
                        {Number(r.actual_win_rate || 0).toFixed(1)}%
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-slate-400">
                        {formatCurrency(r.wager || 0)}
                      </td>
                      <td className={`py-2 pr-3 text-right font-mono font-bold ${Number(r.roi || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {Number(r.roi || 0) >= 0 ? '+' : ''}
                        {Number(r.roi || 0).toFixed(1)}%
                      </td>
                      <td className={`py-2 text-right font-mono font-bold ${Number(r.profit || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {Number(r.profit || 0) >= 0 ? '+' : ''}
                        {formatCurrency(r.profit || 0)}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
