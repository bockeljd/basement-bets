import React, { useEffect, useState } from 'react';
import api from '../../api/axios';
import { loadCache } from '../../utils/httpCache';
import { fmtOdds, fmtTimeEt, formatTeamWithRecord, getTodayEtStr } from './todayHelpers';

export default function SlatePublication({ day, initialData = null, matchupProfiles = null }) {
  const [result, setResult] = useState(
    () => (initialData?.day === day ? initialData : null) || loadCache('/api/ncaam/publication-status', { date: day })?.payload || null
  );
  useEffect(() => {
    if (initialData?.day === day) {
      setResult(initialData);
    }
  }, [initialData, day]);

  useEffect(() => {
    const cached = (initialData?.day === day ? initialData : null) || loadCache('/api/ncaam/publication-status', { date: day })?.payload;
    if (cached) setResult(cached);
    let active = true;
    let timer;
    const isFinishedStatus = (d) => ['locked', 'no_eligible_picks'].includes(d?.status);

    async function refresh() {
      let finished = false;
      try {
        const { data } = await api.get('/api/ncaam/publication-status', { params: { date: day } });
        if (active) setResult(data);
        finished = isFinishedStatus(data);
      } catch {
        if (active && !cached) setResult({ day, status: 'unavailable' });
      }
      if (active && !finished && day === getTodayEtStr()) {
        timer = setTimeout(() => {
          if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
            timer = setTimeout(refresh, 60000);
          } else {
            refresh();
          }
        }, 60000);
      }
    }

    if (initialData?.day === day) {
      if (!isFinishedStatus(initialData) && day === getTodayEtStr()) {
        timer = setTimeout(() => {
          if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
            timer = setTimeout(refresh, 60000);
          } else {
            refresh();
          }
        }, 60000);
      }
    } else {
      refresh();
    }
    return () => { active = false; clearTimeout(timer); };
  }, [day, initialData]);

  const slate = result?.day === day ? result : null;
  const time = slate?.locked_at ? fmtTimeEt(slate.locked_at) + ' ET' : '';
  const hasProvisional = (slate?.provisional?.length || 0) > 0;
  const hasLockedPicks = (slate?.picks?.length || 0) > 0;
  const labels = {
    rolling: hasLockedPicks
      ? `${slate.picks.length} pick${slate.picks.length === 1 ? '' : 's'} locked · Still checking later games`
      : hasProvisional
        ? `${slate.provisional.length} pick${slate.provisional.length === 1 ? '' : 's'} ready · Locking soon`
        : "No picks yet · Checking live odds until 30 min before tip",
    locked: `Locked at ${time}`,
    stale_odds: "Refreshing odds before locking picks",
    no_eligible_picks: `All games checked${time ? ` (${time})` : ''} · No bets today`,
    unpublished: day < getTodayEtStr() ? 'No picks recorded for this day' : 'Waiting for today’s first check',
    locking: 'Locking picks',
    unconfirmed: 'Status not confirmed yet',
    unavailable: 'Status unavailable',
  };
  const isStale = Boolean(slate?.evaluation?.is_odds_feed_stale);
  const linedEvaluated =
    Number(slate?.evaluation?.actionable_games || 0) + Number(slate?.evaluation?.true_no_bet_games || 0);
  const unlinedGames = Number(slate?.evaluation?.unlined_games ?? slate?.evaluation?.stale_or_missing_odds_games ?? 0);
  const staleGames = Number(slate?.evaluation?.stale_odds_games || 0);
  const actionableCount = Number(slate?.evaluation?.actionable_games || 0);
  const betWord = actionableCount === 1 ? 'bet' : 'bets';
  return (
    <div
      className={`min-w-0 break-words rounded-xl border p-3 text-sm text-slate-200 ${
        isStale ? 'border-amber-500/45 bg-amber-950/20' : 'border-slate-700 bg-slate-900'
      }`}
      aria-live="polite"
    >
      <strong>Today&apos;s Picks</strong> · {labels[slate?.status] || 'Checking today’s games'}
      {slate?.evaluation && (
        <p className="mt-1 text-xs text-slate-400">
          {linedEvaluated > 0
            ? `${linedEvaluated} games checked (${actionableCount} ${betWord} · ${slate.evaluation.true_no_bet_games} passed)`
            : `${slate.evaluation.cached_games} games checked · ${actionableCount} ${betWord}`}
          {unlinedGames > 0 && ` · ${unlinedGames} no line yet`}
          {staleGames > 0 && (
            <span className="text-amber-300 font-semibold">
              { ` · ${staleGames} stale at check` }
            </span>
          )}
          {isStale && <span> · Waiting for fresh odds</span>}
          {slate.evaluation.latest_computed_at && ` · Updated ${fmtTimeEt(slate.evaluation.latest_computed_at)} ET`}
          {slate.evaluation.latest_odds_at && ` · Odds ${fmtTimeEt(slate.evaluation.latest_odds_at)} ET`}
        </p>
      )}
      {Object.entries(slate?.stale_holds || {}).map(([event, reason]) => (
        <p key={event} className="text-amber-300 text-xs mt-1">Held at last publication · {reason}</p>
      ))}
      {Object.entries(slate?.passes || {}).map(([event, reason]) => (
        <p key={event} className="text-xs text-slate-400 mt-1">Skipped · {reason}</p>
      ))}
      {slate?.picks?.length > 0 && (
        <ol className="mt-2 list-decimal pl-5 space-y-0.5 text-xs text-slate-300">
          {slate.picks.map((p) => {
            const prof = matchupProfiles?.[p.event_id];
            const awayStr = formatTeamWithRecord(p.away_team, prof?.away_kenpom?.record);
            const homeStr = formatTeamWithRecord(p.home_team, prof?.home_kenpom?.record);
            return (
              <li key={p.rank} value={p.rank}>{awayStr} @ {homeStr} · {p.selection}
                {p.bet_line != null && !String(p.selection).includes(String(p.bet_line)) ? ` · Line ${p.bet_line}` : ''}
                {p.bet_price != null ? ` (${fmtOdds(p.bet_price)})` : ''}
                {p.locked_at && ` · Locked ${fmtTimeEt(p.locked_at)} ET`}
                {p.referees?.officials?.length > 0 && ` · Refs ${p.referees.officials.join(', ')}`}</li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
