import React, { useEffect } from 'react';
import api from '../../api/axios';
import { loadCache } from '../../utils/httpCache';
import { fmtTimeEt, getTodayEtStr } from './todayHelpers';

export default function SlatePublication({ day, initialData, onUpdate }) {
  useEffect(() => {
    const initial = initialData?.day === day ? initialData : null;
    const cached = initial || loadCache('/api/ncaam/publication-status', { date: day })?.payload;
    if (!initial && cached) onUpdate(cached);
    let active = true;
    let fetching = false;
    let timer;
    const today = day === getTodayEtStr();

    function schedule(data) {
      clearTimeout(timer);
      if (today && !['locked', 'no_eligible_picks'].includes(data?.status)) {
        timer = setTimeout(onVisible, 60000);
      }
    }
    function onVisible() {
      if (document.visibilityState !== 'hidden') refresh();
    }
    async function refresh() {
      if (fetching) return;
      fetching = true;
      try {
        const { data } = await api.get('/api/ncaam/publication-status', { params: { date: day } });
        if (active) { onUpdate(data); schedule(data); }
      } catch {
        if (active) {
          if (!cached) onUpdate(prev => prev?.day === day ? prev : { day, status: 'unavailable' });
          schedule(null);
        }
      } finally {
        fetching = false;
      }
    }
    if (initial) schedule(initial);
    else refresh();
    if (today) document.addEventListener('visibilitychange', onVisible);
    return () => {
      active = false;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [day, initialData, onUpdate]);

  const slate = initialData?.day === day ? initialData : null;
  const time = slate?.locked_at ? fmtTimeEt(slate.locked_at) + ' ET' : '';
  const hasProvisional = (slate?.provisional?.length || 0) > 0;
  const hasLockedPicks = (slate?.picks?.length || 0) > 0;
  const labels = {
    rolling: hasLockedPicks
      ? hasProvisional
        ? `${slate.picks.length} locked · ${slate.provisional.length} ready`
        : `${slate.picks.length} ${slate.picks.length === 1 ? 'pick' : 'picks'} locked`
      : hasProvisional
        ? `${slate.provisional.length} ${slate.provisional.length === 1 ? 'pick' : 'picks'} ready`
        : 'No picks yet',
    locked: `Locked at ${time}`,
    stale_odds: 'Updating odds',
    no_eligible_picks: 'No picks today',
    unpublished: day < getTodayEtStr() ? 'No picks recorded' : 'Waiting for odds',
    locking: 'Locking picks',
    unconfirmed: 'Status unavailable',
    unavailable: 'Status unavailable',
  };
  const isStale = Boolean(slate?.evaluation?.is_odds_feed_stale);
  const linedEvaluated =
    Number(slate?.evaluation?.actionable_games || 0) + Number(slate?.evaluation?.true_no_bet_games || 0);
  const unlinedGames = Number(slate?.evaluation?.unlined_games ?? slate?.evaluation?.stale_or_missing_odds_games ?? 0);
  const staleGames = Number(slate?.evaluation?.stale_odds_games || 0);
  const totalGamesChecked = linedEvaluated + unlinedGames + staleGames;
  const isToday = day === getTodayEtStr();

  const contextNote =
    slate?.status === 'rolling' && !hasLockedPicks && !hasProvisional
      ? 'Checking DraftKings & FanDuel until 30 min before tip'
      : slate?.status === 'rolling' && hasProvisional
        ? 'Locks before tipoff · DraftKings & FanDuel'
        : isToday
          ? 'DraftKings & FanDuel'
          : null;

  const secondaryParts = [
    contextNote,
    slate?.evaluation && totalGamesChecked > 0
      ? `${linedEvaluated} of ${totalGamesChecked} games checked`
      : null,
    slate?.evaluation?.latest_computed_at
      ? `Updated ${fmtTimeEt(slate.evaluation.latest_computed_at)} ET`
      : null,
    isStale ? 'Waiting for fresh odds' : null,
  ].filter(Boolean);

  return (
    <div
      className={`min-w-0 break-words rounded-xl border p-3 text-sm text-slate-200 ${
        isStale ? 'border-amber-500/45 bg-amber-950/20' : 'border-slate-700 bg-slate-900'
      }`}
      aria-live="polite"
    >
      <strong>{labels[slate?.status] || 'Checking today’s games'}</strong>
      {secondaryParts.length > 0 && (
        <p className="mt-1 text-xs text-slate-400">
          {secondaryParts.join(' · ')}
        </p>
      )}
      {Object.entries(slate?.stale_holds || {}).map(([event, reason]) => (
        <p key={event} className="text-amber-300 text-xs mt-1">Waiting to lock · {reason}</p>
      ))}
    </div>
  );
}
