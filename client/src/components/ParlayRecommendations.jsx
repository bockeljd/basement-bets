import React, { useEffect, useMemo, useRef, useState } from 'react';
import api from '../api/axios';
import { loadCache } from '../utils/httpCache';
import { Zap, Target, Home, TrendingUp, TrendingDown, Activity, Percent, RefreshCw, PlusCircle, Lock, Clock, Eye, ChevronDown } from 'lucide-react';
import { toEtDay } from '../utils/modelPerformance';
import {
  formatTeamWithRecord,
  resolveMatchupRecords,
  getRecommendedBetSize,
  getOutcomeOutlineClasses,
  getParlayTimingGuidance,
  makeMatchupKey,
  summarizeParlayLiveStatus,
} from './today/todayHelpers';

const fmtPct = (x) => {
  const n = Number(x);
  if (!Number.isFinite(n)) return '—';
  return `${(n * 100).toFixed(1)}%`;
};

const fmtOdds = (a) => {
  const n = Number(a);
  if (!Number.isFinite(n) || n === 0) return '—';
  return n > 0 ? `+${n}` : `${n}`;
};

const fmtTime = (ts) => {
  if (!ts) return '';
  try {
    return new Date(ts).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/New_York' });
  } catch { return ''; }
};

const ACCENT = {
  amber: { text: 'text-amber-400', bg: 'bg-amber-500/10', border: 'border-amber-500/20', head: 'border-amber-500/30 text-amber-300' },
  purple: { text: 'text-purple-400', bg: 'bg-purple-500/10', border: 'border-purple-500/20', head: 'border-purple-500/30 text-purple-300' },
  orange: { text: 'text-orange-400', bg: 'bg-orange-500/10', border: 'border-orange-500/20', head: 'border-orange-500/30 text-orange-300' },
};

const PARLAY_TIMING_STYLE = {
  BET_NOW: {
    boxCls: 'border-emerald-500/40 bg-emerald-950/35',
    badgeCls: 'text-emerald-300/90',
    Icon: Zap,
  },
  WAIT_LINEUPS: {
    boxCls: 'border-amber-500/40 bg-amber-950/35',
    badgeCls: 'bg-amber-500/20 border-amber-400/50 text-amber-200',
    Icon: Clock,
  },
  MONITOR: {
    boxCls: 'border-sky-500/40 bg-sky-950/35',
    badgeCls: 'bg-sky-500/20 border-sky-400/50 text-sky-200',
    Icon: Eye,
  },
};

function ComboCard({
  c,
  color = 'amber',
  bankroll = null,
  matchupProfiles = null,
  gamesById = null,
  gamesByMatchup = null,
  onAddBet = null,
}) {
  const legs = c?.legs || [];
  const ac = ACCENT[color] || ACCENT.amber;
  const sizeInfo = getRecommendedBetSize(
    {
      suggested_units: c?.suggested_units ?? 0.5,
      bankroll_pct: c?.bankroll_pct ?? c?.suggested_units ?? 0.5,
      sizing_tier: c?.sizing_tier,
      kelly: c?.kelly,
      ev: c?.ev,
      confidence_tier: Number(c?.ev) >= 0.08 ? 'MEDIUM' : 'LOW',
    },
    bankroll
  );

  const parlayLive = summarizeParlayLiveStatus(legs, gamesById, gamesByMatchup, c);
  const storedOut = c?.outcome && String(c.outcome).toUpperCase() !== 'PENDING' ? String(c.outcome).toUpperCase() : null;
  const out = storedOut || parlayLive.settledOutcome;
  const surface = getOutcomeOutlineClasses(out, 'bet');
  const timing = !out && !c?.is_locked && !parlayLive.hasLive && !parlayLive.hasAnyScore ? getParlayTimingGuidance(c) : null;
  const timingUi = timing ? PARLAY_TIMING_STYLE[timing.action] || PARLAY_TIMING_STYLE.BET_NOW : null;

  const legStatusParts = [];
  if (parlayLive.wonCount > 0) legStatusParts.push(`${parlayLive.wonCount} won`);
  if (parlayLive.lostCount > 0) legStatusParts.push(`${parlayLive.lostCount} lost`);
  if (parlayLive.liveCount > 0) legStatusParts.push(`${parlayLive.liveCount} live`);
  if (parlayLive.upcomingCount > 0 && (parlayLive.hasLive || parlayLive.hasAnyScore)) {
    legStatusParts.push(`${parlayLive.upcomingCount} upcoming`);
  }
  const liveProbText =
    parlayLive.liveParlayWinProb != null ? ` (${Math.round(parlayLive.liveParlayWinProb * 100)}%)` : '';

  return (
    <div className={`relative overflow-hidden h-full p-4 rounded-xl shadow-lg flex flex-col gap-3 transition-colors ${surface.cardCls}`}>
      {c?.is_tracked_daily && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {c.is_locked ? (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/20 border border-emerald-400/40 text-emerald-200 text-[10px] font-bold">
              <Lock size={10} aria-hidden="true" />
              <span>
                LOCKED{c.locked_at ? ` · ${fmtTime(c.locked_at)} ET` : ''}
                {c.lock_reason === 'bet_now'
                  ? ' · Bet Now'
                  : c.lock_reason === 'pre_tip_cutoff'
                    ? ' · 30m cutoff'
                    : ' · Tracked Pick'}
              </span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-500/15 border border-amber-400/35 text-amber-200 text-[10px] font-bold">
              <Clock size={10} aria-hidden="true" />
              <span>
                Locks on Bet Now or {c.locks_at ? `${fmtTime(c.locks_at)} ET` : '30m before tip'}
              </span>
            </span>
          )}
          {legStatusParts.length > 0 && (
            <span className="text-[10px] font-semibold text-slate-300">
              {legStatusParts.join(' · ')}
            </span>
          )}
        </div>
      )}
      {/* Header row */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/60 pb-3">
        <div className="flex items-baseline gap-2 flex-wrap">
          <span className="text-2xl font-black text-white">{fmtOdds(c?.american_odds)}</span>
          <span className="text-xs font-bold text-slate-500">Parlay Odds</span>
          {c?.parlay_book ? (
            <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-slate-800/90 border border-slate-700 text-slate-300">
              {c.parlay_book}
            </span>
          ) : c?.same_book === false ? (
            <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-900/90 border border-slate-700/80 text-slate-400">
              Mixed Books
            </span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {out && out !== 'PENDING' ? (
            <div className={`flex items-center gap-1 px-2 py-1 rounded-md border font-black text-[10px] uppercase tracking-wider ${surface.badgeCls}`}>
              {out}
            </div>
          ) : (parlayLive.hasLive || parlayLive.hasAnyScore || parlayLive.wonCount > 0 || parlayLive.lostCount > 0) ? (() => {
            const isBusted = parlayLive.lostCount > 0;
            const isAllCashed = legs.length > 0 && parlayLive.wonCount === legs.length;
            const sweatTone = isBusted ? 'loss' : isAllCashed ? 'win' : parlayLive.trendTone;
            const sweatLabel = isBusted
              ? `Parlay Busted · ${parlayLive.lostCount} leg missed`
              : isAllCashed
                ? `All ${legs.length} Legs Cashed`
                : parlayLive.wonCount > 0 && parlayLive.liveCount > 0
                  ? `${parlayLive.wonCount}/${legs.length} Cashed · ${parlayLive.liveCount} Live${liveProbText}`
                  : parlayLive.wonCount > 0
                    ? `${parlayLive.wonCount}/${legs.length} Cashed · ${parlayLive.upcomingCount} Upcoming${liveProbText}`
                    : parlayLive.liveCount > 0
                      ? `LIVE · ${parlayLive.liveCount}/${legs.length} Active${liveProbText}${parlayLive.trendLabel ? ` · ${parlayLive.trendLabel}` : ''}`
                      : `${parlayLive.trendLabel || 'In Progress'}${liveProbText}`;
            return (
              <div
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-[11px] font-bold ${
                  sweatTone === 'win'
                    ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                    : sweatTone === 'loss'
                      ? 'bg-rose-500/20 border-rose-400/50 text-rose-200'
                      : 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                }`}
              >
                {parlayLive.hasLive && !isBusted && (
                  <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                )}
                {sweatTone === 'win' ? (
                  <TrendingUp size={12} aria-hidden="true" />
                ) : sweatTone === 'loss' ? (
                  <TrendingDown size={12} aria-hidden="true" />
                ) : (
                  <Activity size={12} aria-hidden="true" />
                )}
                <span>{sweatLabel}</span>
              </div>
            );
          })() : null}
          <div className={`flex items-center gap-1 px-2 py-1 rounded-md border ${ac.bg} ${ac.border}`}>
            <TrendingUp size={13} className={ac.text} />
            <span className={`text-xs font-bold ${ac.text}`}>+{fmtPct(c?.ev)} Edge</span>
          </div>
          <div className="flex items-center gap-1 bg-blue-500/10 px-2 py-1 rounded-md border border-blue-500/20 hidden sm:flex">
            <Percent size={13} className="text-blue-400" />
            <span className="text-xs font-bold text-blue-400">{fmtPct(c?.p_win)} Win Chance</span>
          </div>
        </div>
      </div>

      {/* Pre-game When-to-Bet strip */}
      {timing && timingUi && (
        <div className={`rounded-xl border px-3 py-2 flex flex-wrap items-center gap-2 text-xs ${timingUi.boxCls}`}>
          <span className="text-[10px] font-bold uppercase tracking-wider text-slate-300">
            When to Bet
          </span>
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-bold ${timingUi.badgeCls}`}
          >
            <timingUi.Icon size={12} aria-hidden="true" />
            <span>{timing.label}</span>
          </span>
          <span className="text-[11px] text-slate-200 leading-snug">
            {timing.reason}
          </span>
        </div>
      )}

      {/* Legs */}
      <div className="flex flex-col gap-3">
        {legs.map((leg, li) => {
          const legLive = parlayLive.legs[li] || {};
          const liveGame = legLive.liveGame || null;
          const liveInfo = legLive.liveInfo || { state: 'UPCOMING', hasScore: false };
          const storedLegOut = leg.outcome && String(leg.outcome).toUpperCase() !== 'PENDING'
            ? String(leg.outcome).toUpperCase()
            : null;
          const lOut = storedLegOut || legLive.effectiveOutcome || 'PENDING';
          const price = Number(leg.price);
          const legEv = leg.win_prob != null && Math.abs(price) >= 100
            ? Number(leg.win_prob) * (1 + (price > 0 ? price / 100 : -100 / price)) - 1
            : null;
          const legSurface = getOutcomeOutlineClasses(lOut, 'bet');
          const lWon = legSurface.outcome === 'WON';
          const lLoss = legSurface.outcome === 'LOST';
          const legAct = !legSurface.outcome && !liveInfo.isLive && !liveInfo.hasScore && leg?.bet_timing?.action
            ? String(leg.bet_timing.action).toUpperCase()
            : '';
          const legTimingUi = legAct ? PARLAY_TIMING_STYLE[legAct] : null;

          const legProf = matchupProfiles?.[leg.event_id];
          const { awayRecord: legAwayRec, homeRecord: legHomeRec } = resolveMatchupRecords(leg, legProf);
          const isNeutralLeg = Boolean(leg.neutral_site || liveGame?.neutral_site);
          const legMatchupDisplay =
            leg.away_team && leg.home_team
              ? `${formatTeamWithRecord(leg.away_team, legAwayRec)} ${isNeutralLeg ? 'vs' : '@'} ${formatTeamWithRecord(leg.home_team, legHomeRec)}`
              : isNeutralLeg && typeof leg.matchup === 'string'
                ? leg.matchup.replace(' @ ', ' vs ')
                : leg.matchup;

          const awayShort = leg.away_team || liveGame?.away_team || 'Away';
          const homeShort = leg.home_team || liveGame?.home_team || 'Home';
          const legLiveBadgeText = legSurface.outcome
            ? liveInfo.coverText || (lWon ? 'Leg Won' : lLoss ? 'Leg Lost' : 'Push')
            : liveInfo.isLive && liveInfo.trendLabel
              ? `${liveInfo.trendLabel}${liveInfo.liveWinProb != null ? ` (${Math.round(liveInfo.liveWinProb * 100)}%)` : ''}`
              : liveInfo.coverText;
          const legProjLine =
            liveInfo.liveProjAwayScore != null && liveInfo.liveProjHomeScore != null
              ? `${liveInfo.isFinal ? 'Final' : (liveInfo.isFirstHalfBet ? 'Proj. 1H Finish' : 'Proj. Finish')}: ${awayShort} ${liveInfo.liveProjAwayScore} – ${homeShort} ${liveInfo.liveProjHomeScore}`
              : liveInfo.gameTrendText;

          return (
            <div
              key={li}
              className={`flex flex-col gap-2 ${legSurface.outcome ? `${legSurface.stripeCls} pl-2` : ''}`}
            >
              <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-1.5 sm:gap-3">
                <div className="flex flex-col min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-[10px] text-slate-500 font-bold uppercase">{fmtTime(leg.start_time)}</span>
                    <span className="text-xs text-slate-400 font-medium break-words">{legMatchupDisplay}</span>
                    {leg.home_spread != null && (
                      <span className="text-[9px] font-mono font-bold text-sky-300 bg-sky-500/10 border border-sky-400/25 px-1.5 py-0.5 rounded-full">
                        Home Spread {Number(leg.home_spread) > 0 ? `+${Number(leg.home_spread).toFixed(1)}` : Number(leg.home_spread).toFixed(1)}
                      </span>
                    )}
                    {(leg.is_sweet_spot_7pt || (color === 'orange' && leg.is_home_pick)) && (
                      <span className="text-[9px] font-bold text-orange-300 bg-orange-400/10 border border-orange-400/25 px-1.5 py-0.5 rounded-full uppercase tracking-wider">
                        {leg.is_sweet_spot_7pt ? 'Strong home favorite' : 'Home Favorite'}
                      </span>
                    )}
                    {(leg.is_smart_risk || String(leg.risk_tier || '').toUpperCase() === 'SMART_RISK') && (
                      <span className="text-[9px] font-bold text-indigo-200 bg-indigo-500/15 border border-indigo-400/35 px-1.5 py-0.5 rounded-full uppercase tracking-wider">
                        Higher risk
                      </span>
                    )}
                    {leg.is_value_underdog && (
                      <span className="text-[9px] font-bold text-emerald-200 bg-emerald-500/15 border border-emerald-400/35 px-1.5 py-0.5 rounded-full uppercase tracking-wider">
                        Value underdog
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    {Number.isFinite(legEv) && <span className="text-xs text-slate-400">{(legEv * 100).toFixed(1)}% edge</span>}
                    <span className={`text-sm font-bold leading-snug break-words ${lWon ? 'text-emerald-300' : lLoss ? 'text-rose-300' : 'text-slate-200'}`}>
                      {String(leg.market_type || 'MONEYLINE').toUpperCase() === 'MONEYLINE' && !/\bML\b/i.test(String(leg.team_pick || ''))
                        ? `${leg.team_pick} ML`
                        : leg.team_pick}
                    </span>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 sm:shrink-0">
                  {legTimingUi && (
                    <span
                      title={leg.bet_timing.reason || leg.bet_timing.label}
                      className={`inline-flex items-center gap-1 px-1 py-0.5 text-[10px] font-semibold ${legTimingUi.badgeCls}`}
                    >
                      <legTimingUi.Icon size={10} aria-hidden="true" />
                      <span>{leg.bet_timing.short_label || leg.bet_timing.label}</span>
                    </span>
                  )}
                  {legSurface.outcome && (
                    <span className={`px-1.5 py-0.5 rounded border text-[9px] font-black uppercase tracking-wider ${legSurface.badgeCls}`}>
                      {legSurface.outcome}
                    </span>
                  )}
                  {!c?.parlay_book && leg.book && String(leg.book).toLowerCase() !== 'consensus' && (
                    <span className="text-[10px] font-semibold text-slate-400">
                      {leg.book}
                    </span>
                  )}
                  <span className="text-sm font-mono font-bold text-slate-400">{fmtOdds(leg.price)}</span>
                </div>
              </div>

              {liveInfo.hasScore && (
                <div
                  className={`rounded-lg border px-2.5 py-2 space-y-1.5 text-xs ${
                    lWon || (liveInfo.isLive && liveInfo.coverTone === 'win')
                      ? 'border-emerald-500/45 bg-emerald-950/30'
                      : lLoss || (liveInfo.isLive && liveInfo.coverTone === 'loss')
                        ? 'border-rose-500/45 bg-rose-950/30'
                        : liveInfo.isLive && liveInfo.coverTone === 'tossup'
                          ? 'border-amber-500/40 bg-amber-950/20'
                          : 'border-slate-800 bg-slate-950/80'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 font-mono font-bold text-white text-[11px]">
                      {liveInfo.isLive ? (
                        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-rose-500/20 border border-rose-500/40 text-rose-200 text-[9px] font-sans uppercase tracking-wider">
                          <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                          LIVE
                        </span>
                      ) : liveInfo.isFinal ? (
                        <span className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-300 text-[9px] font-sans uppercase tracking-wider">
                          FINAL
                        </span>
                      ) : null}
                      <span>
                        {awayShort} {liveInfo.awayScore} – {homeShort} {liveInfo.homeScore}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {liveInfo.isLive && liveInfo.progressPct > 0 && (
                        <span className="px-1.5 py-0.5 rounded bg-slate-800/90 border border-slate-700 text-[10px] font-semibold text-slate-300">
                          {liveInfo.periodLabel} · {liveInfo.progressPct}%
                        </span>
                      )}
                      {legLiveBadgeText && (liveInfo.isLive || Boolean(legSurface.outcome)) && (
                        <span
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                            liveInfo.coverTone === 'win' || lWon
                              ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                              : liveInfo.coverTone === 'loss' || lLoss
                                ? 'bg-rose-500/20 border-rose-400/50 text-rose-200'
                                : liveInfo.coverTone === 'tossup'
                                  ? 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                                  : 'bg-slate-800 border-slate-700 text-slate-200'
                          }`}
                        >
                          {liveInfo.coverTone === 'win' || lWon ? (
                            <TrendingUp size={10} aria-hidden="true" />
                          ) : liveInfo.coverTone === 'loss' || lLoss ? (
                            <TrendingDown size={10} aria-hidden="true" />
                          ) : (
                            <Activity size={10} aria-hidden="true" />
                          )}
                          <span>{legLiveBadgeText}</span>
                        </span>
                      )}
                    </div>
                  </div>

                  {!liveInfo.isLive && liveInfo.trendDetail && (
                    <p className="text-[11px] text-slate-200 leading-snug">{liveInfo.trendDetail}</p>
                  )}

                  {liveInfo.isLive && (
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400">
                        <span>{legProjLine}</span>
                        {liveInfo.pointsPerMinute != null && (
                          <span className="font-mono text-slate-300">
                            {liveInfo.pointsPerMinute.toFixed(1)} pts/min
                          </span>
                        )}
                      </div>
                      <div
                        className="relative w-full h-1.5 rounded-full bg-slate-800 overflow-hidden"
                        role="progressbar"
                        aria-label={`Live progress for ${legMatchupDisplay || 'parlay leg'}`}
                        aria-valuenow={liveInfo.progressPct || 0}
                        aria-valuemin={0}
                        aria-valuemax={100}
                      >
                        {!liveInfo.isFirstHalfBet && (
                          <span aria-hidden="true" className="absolute top-0 bottom-0 left-1/2 w-px bg-slate-500/80 z-10" />
                        )}
                        <div
                          className={`h-full transition-all ${
                            liveInfo.coverTone === 'win'
                              ? 'bg-emerald-400'
                              : liveInfo.coverTone === 'loss'
                                ? 'bg-rose-400'
                                : liveInfo.coverTone === 'tossup'
                                  ? 'bg-amber-400'
                                  : 'bg-indigo-400'
                          }`}
                          style={{ width: `${Math.min(100, Math.max(4, liveInfo.progressPct || 0))}%` }}
                        />
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Add Bet footer */}
      {onAddBet && legs.length >= 2 && !out && !parlayLive.hasLive && parlayLive.wonCount === 0 && parlayLive.lostCount === 0 && (
        <div className="mt-auto flex flex-wrap items-center justify-end gap-2 pt-2.5 border-t border-slate-800/70">
          <button
            type="button"
            onClick={() =>
              onAddBet({
                sport: 'NCAAM',
                market: 'Parlay',
                game: legs.map((l) => l.matchup).filter(Boolean).join(' + '),
                pick: legs.map((l) => l.team_pick).filter(Boolean).join(' + '),
                modelTicketId: c?.is_locked ? c.id : null,
                book: c?.parlay_book,
                odds: c?.american_odds,
                units: sizeInfo?.units,
                stake: sizeInfo?.dollarStake,
              })
            }
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/40 text-xs font-bold text-emerald-300 cursor-pointer transition"
          >
            <PlusCircle size={12} aria-hidden="true" />
            <span>Add Bet</span>
          </button>
        </div>
      )}
    </div>
  );
}

function ParlayColumn({
  title,
  icon: Icon,
  color,
  combos,
  loading,
  bankroll = null,
  matchupProfiles = null,
  gamesById = null,
  gamesByMatchup = null,
  onAddBet = null,
}) {
  const ac = ACCENT[color] || ACCENT.amber;
  return (
    <div className="flex flex-col gap-3">
      {/* Column header */}
      <div className={`flex items-center gap-2 px-1 pb-2 border-b ${ac.head}`}>
        <Icon size={14} className={ac.text} />
        <span className={`text-xs font-black uppercase tracking-wider ${ac.text}`}>{title}</span>
      </div>
      {/* Cards */}
      {loading ? (
        <div className="text-xs text-slate-500 p-4 text-center">Loading…</div>
      ) : combos.length === 0 ? (
        <div className="text-xs text-slate-500 bg-slate-950/50 rounded-xl p-4 text-center border border-slate-800/50 font-medium">
          No matching parlays right now
        </div>
      ) : (
        combos.map((c, i) => (
          <ComboCard
            key={i}
            c={c}
            color={color}
            bankroll={bankroll}
            matchupProfiles={matchupProfiles}
            gamesById={gamesById}
            gamesByMatchup={gamesByMatchup}
            onAddBet={onAddBet}
          />
        ))
      )}
    </div>
  );
}

export default function ParlayRecommendations({
  date,
  games = [],
  onSelectDate,
  bankroll = null,
  matchupProfiles = null,
  onAddBet = null,
  showRefresh = true,
}) {
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState(null);
  const [allData, setAllData] = useState(null);
  const [homeFavData, setHomeFavData] = useState(null);
  const abortRef = useRef(null);
  const reqSeqRef = useRef(0);
  const loadedDateRef = useRef(null);

  const load = async (targetDate = date) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const reqSeq = ++reqSeqRef.current;

    const dateParams = targetDate ? { date: targetDate } : {};
    const mainParams = { ...dateParams, min_ev_per_unit: 0.02, parlay_odds_lo: -120, parlay_odds_hi: 500 };
    const homeFavParams = { ...dateParams, strategy: 'home_fav', parlay_odds_lo: -165, parlay_odds_hi: 140 };

    const cachedMain = loadCache('/api/ncaam/parlays/today', mainParams)?.payload || null;
    const cachedHomeFav = loadCache('/api/ncaam/parlays/today', homeFavParams)?.payload || null;

    if (cachedMain) {
      loadedDateRef.current = targetDate;
      setAllData(cachedMain);
      setHomeFavData(cachedHomeFav);
      setLoading(false);
    } else {
      if (loadedDateRef.current !== targetDate) {
        setAllData(null);
        setHomeFavData(null);
      }
      setLoading(true);
    }
    setErr(null);

    try {
      const [main, homeFav] = await Promise.all([
        api.get('/api/ncaam/parlays/today', {
          params: mainParams,
          signal: controller.signal,
        }),
        api.get('/api/ncaam/parlays/today', {
          params: homeFavParams,
          signal: controller.signal,
        }).catch((e) => {
          if (controller.signal.aborted || e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError' || e?.name === 'AbortError') {
            throw e;
          }
          return { data: null };
        }),
      ]);
      if (controller.signal.aborted || reqSeqRef.current !== reqSeq) return;
      loadedDateRef.current = targetDate;
      setAllData(main.data);
      setHomeFavData(homeFav?.data || null);
    } catch (e) {
      if (controller.signal.aborted || e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError' || e?.name === 'AbortError' || reqSeqRef.current !== reqSeq) {
        return;
      }
      setErr(e?.response?.data?.detail || e?.message || 'Failed to load parlays');
    } finally {
      if (reqSeqRef.current === reqSeq) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    load(date);
    return () => {
      abortRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date]);

  const officialParlay = allData?.official_daily_parlay || null;
  const officialValue = allData?.official_value_parlay || null;
  const officialThreeLeg = allData?.official_three_leg_parlay || null;
  const displayDate = allData?.date_et || date || '';
  const todayEt = toEtDay(new Date()) || new Date().toISOString().slice(0, 10);
  const isPastDate = Boolean(displayDate && displayDate < todayEt);

  const rawTrackedSlots = [
    {
      key: 'ML2',
      title: 'Official 2-Leg',
      subtitle: 'Highest Win Chance',
      color: 'amber',
      icon: Zap,
      combo: officialParlay,
    },
    {
      key: 'VALUE2',
      title: 'Best Payout Value 2-Leg',
      subtitle: 'Highest EV Plus-Money',
      color: 'purple',
      icon: Target,
      combo: officialValue?.is_locked ? officialValue : null,
    },
    {
      key: 'ML3',
      title: '3-Leg High-Payout',
      subtitle: '+300 to +1000 Upside',
      color: 'purple',
      icon: TrendingUp,
      combo: officialThreeLeg?.is_locked ? officialThreeLeg : null,
    },
  ];
  const trackedSlots = rawTrackedSlots.filter(
    (s) => Boolean(s.combo) && (!isPastDate || Boolean(s.combo?.is_locked))
  );

  const pairKeyOf = (c) =>
    (c?.legs || [])
      .map((l) => String(l?.event_id || ''))
      .filter(Boolean)
      .sort()
      .join('|');
  const trackedPairKeys = new Set(trackedSlots.map((s) => pairKeyOf(s.combo)).filter(Boolean));
  const isAltCombo = (c) => Boolean(c) && !c.is_tracked_daily && !trackedPairKeys.has(pairKeyOf(c));

  const { gamesById, gamesByMatchup } = useMemo(() => {
    const byId = new Map();
    const byMatchup = new Map();
    for (const g of games || []) {
      if (!g || typeof g !== 'object') continue;
      if (g.id) byId.set(String(g.id), g);
      const dayEt = (g.day_et ? String(g.day_et).slice(0, 10) : '') || (g.start_time ? toEtDay(g.start_time) : '');
      if (dayEt && g.away_team && g.home_team) {
        const k1 = makeMatchupKey(dayEt, g.away_team, g.home_team);
        const k2 = makeMatchupKey(dayEt, g.home_team, g.away_team);
        if (k1 && !byMatchup.has(k1)) byMatchup.set(k1, g);
        if (k2 && !byMatchup.has(k2)) byMatchup.set(k2, g);
      }
    }
    return { gamesById: byId, gamesByMatchup: byMatchup };
  }, [games]);

  const highConf = (allData?.high_confidence || []).filter(isAltCombo).slice(0, 5);
  const valuePick = (allData?.payout_band || []).filter(isAltCombo).slice(0, 5);
  const threeLeg = (allData?.three_leg_high_payout || []).filter(isAltCombo).slice(0, 3);
  const homeFav = (homeFavData?.high_confidence || []).filter(isAltCombo).slice(0, 5);
  const altCount = highConf.length + valuePick.length + threeLeg.length + homeFav.length;
  const legsConsidered = Number(allData?.legs_considered ?? 0);
  const hasAnyCombos = trackedSlots.length > 0 || altCount > 0;

  return (
    <div className="mb-6 space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-base font-bold text-slate-100">
            Recommended Parlays{displayDate ? ` (${displayDate})` : ''}
          </h3>
          <p className="text-xs text-slate-400">
            Combines our strongest DraftKings &amp; FanDuel picks — including home favorites around -4.5 to -9.5 on the moneyline so late fouls don’t ruin a spread cover.
          </p>
        </div>
        {showRefresh && (
          <button
            type="button"
            onClick={() => load(date)}
            disabled={loading}
            className="flex items-center gap-2 text-xs font-semibold px-3 py-1.5 rounded-lg border border-slate-700 text-slate-200 bg-slate-800/40 hover:bg-slate-700/60 disabled:opacity-50 transition cursor-pointer"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
            <span>{loading ? 'Loading…' : 'Refresh'}</span>
          </button>
        )}
      </div>

      {err && (
        <div className="text-xs text-red-400 bg-red-900/20 border border-red-900/50 p-3 rounded-xl">
          {err}
        </div>
      )}

      {!loading && !err && !hasAnyCombos ? (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <div className="space-y-1">
            <h4 className="text-sm font-bold text-white">
              No Parlays Qualified for {displayDate || 'Today'}
            </h4>
            <p className="text-xs text-slate-300 leading-relaxed">
              {legsConsidered === 0
                ? 'No picks met our parlay rules today.'
                : `Only ${legsConsidered} pick qualified — at least 2 from separate games are needed to build a parlay.`}
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            <div className="rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5 space-y-1">
              <div className="font-semibold text-indigo-300">Why we require strict Moneyline legs</div>
              <p className="text-slate-400 leading-relaxed">
                Each leg must have <strong className="text-slate-200">52%+ win probability</strong>,{' '}
                <strong className="text-slate-200">+5.0%+ profit edge</strong>, and odds between{' '}
                <strong className="text-slate-200">-250 and +105</strong> (longshot underdogs are filtered out).
              </p>
            </div>
            <div className="rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5 space-y-1">
              <div className="font-semibold text-emerald-300">~7-Point Home Favorite ML Parlays</div>
              <p className="text-slate-400 leading-relaxed">
                Non-neutral home favorites in the <strong className="text-slate-200">-4.5 to -9.5 spread band</strong> win outright at high rates even when late fouls spoil ATS covers. Qualifying pairs combine into <strong className="text-slate-200">-165 to +140</strong> parlays automatically.
              </p>
            </div>
          </div>

          {onSelectDate && displayDate && (
            <div className="pt-1 flex flex-wrap items-center gap-3 text-xs">
              <button
                type="button"
                onClick={() => {
                  const dt = new Date(`${displayDate}T12:00:00Z`);
                  dt.setUTCDate(dt.getUTCDate() - 1);
                  onSelectDate(dt.toISOString().slice(0, 10));
                }}
                className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 font-semibold text-indigo-200 cursor-pointer"
              >
                Check Previous Day&apos;s Parlays
              </button>
              <span className="text-slate-500">Use the date switcher above to inspect earlier days&apos; parlays.</span>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-5">
          {trackedSlots.length > 0 ? (
            <section className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Lock size={13} className="text-emerald-400" aria-hidden="true" />
                  <span className="text-xs font-black uppercase tracking-wider text-emerald-300">
                    Tracked Daily Parlays ({trackedSlots.length})
                  </span>
                </div>
                <span className="text-[11px] text-slate-400">
                  Locked pre-tip (sharp trigger or 30m cutoff) and graded 1:1 in Model Performance
                </span>
              </div>
              <div className={`grid grid-cols-1 gap-5 ${trackedSlots.length >= 3 ? 'lg:grid-cols-3' : trackedSlots.length === 2 ? 'lg:grid-cols-2' : 'lg:grid-cols-1 max-w-2xl'}`}>
                {trackedSlots.map((slot) => {
                  const SlotIcon = slot.icon;
                  const ac = ACCENT[slot.color] || ACCENT.amber;
                  return (
                    <div key={slot.key} className="flex flex-col gap-2.5">
                      <div className={`flex items-center justify-between gap-2 px-1 pb-1.5 border-b ${ac.head}`}>
                        <div className="flex items-center gap-1.5">
                          <SlotIcon size={13} className={ac.text} aria-hidden="true" />
                          <span className={`text-xs font-black uppercase tracking-wider ${ac.text}`}>
                            {slot.title}
                          </span>
                        </div>
                        <span className="text-[10px] text-slate-400 font-medium">{slot.subtitle}</span>
                      </div>
                      <ComboCard
                        c={slot.combo}
                        color={slot.color}
                        bankroll={bankroll}
                        matchupProfiles={matchupProfiles}
                        gamesById={gamesById}
                        gamesByMatchup={gamesByMatchup}
                        onAddBet={onAddBet}
                      />
                    </div>
                  );
                })}
              </div>
            </section>
          ) : (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-1.5">
              <h4 className="text-sm font-bold text-white">
                {isPastDate
                  ? `No Tracked Parlays Locked for ${displayDate}`
                  : `No Tracked Parlays Qualified Yet for ${displayDate || 'Today'}`}
              </h4>
              <p className="text-xs text-slate-400 leading-relaxed">
                {isPastDate
                  ? 'None of the candidate combos on this date met the strict pre-tip lock requirements, matching Model Performance (0 graded parlays).'
                  : 'Tracked daily 2-leg parlays focus on Moneyline-anchored pairs (36%+ win chance, -150 to +235) on DraftKings/FanDuel locking pre-tip; Value 2-Leg spread parlays are paused while spreads build positive CLV.'}
              </p>
            </div>
          )}

          {altCount > 0 && (
            <details className="group rounded-2xl border border-slate-800/90 bg-slate-950/50">
              <summary className="flex items-center justify-between gap-3 px-4 py-3 cursor-pointer list-none select-none text-xs font-semibold text-slate-300 hover:text-white">
                <span>
                  More Parlay Ideas ({altCount} unlocked alternate{altCount === 1 ? '' : 's'} — not graded in Model Performance)
                </span>
                <ChevronDown size={15} className="text-slate-400 transition-transform group-open:rotate-180 shrink-0" aria-hidden="true" />
              </summary>
              <div className="px-4 pb-4 pt-2 border-t border-slate-800/80 space-y-4">
                <p className="text-[11px] text-slate-400">
                  Exploration ideas only (includes Close-Call leans and extra combinations). Not locked before tip and excluded from Model Performance.
                </p>
                {(highConf.length > 0 || valuePick.length > 0 || homeFav.length > 0) && (
                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
                    <ParlayColumn
                      title="Highest Win Chance"
                      icon={Zap}
                      color="amber"
                      combos={highConf}
                      loading={loading}
                      bankroll={bankroll}
                      matchupProfiles={matchupProfiles}
                      gamesById={gamesById}
                      gamesByMatchup={gamesByMatchup}
                      onAddBet={onAddBet}
                    />
                    <ParlayColumn
                      title="Best Payout Value"
                      icon={Target}
                      color="purple"
                      combos={valuePick}
                      loading={loading}
                      bankroll={bankroll}
                      matchupProfiles={matchupProfiles}
                      gamesById={gamesById}
                      gamesByMatchup={gamesByMatchup}
                      onAddBet={onAddBet}
                    />
                    <ParlayColumn
                      title="Home Favorites (~7pt ML)"
                      icon={Home}
                      color="orange"
                      combos={homeFav}
                      loading={loading}
                      bankroll={bankroll}
                      matchupProfiles={matchupProfiles}
                      gamesById={gamesById}
                      gamesByMatchup={gamesByMatchup}
                      onAddBet={onAddBet}
                    />
                  </div>
                )}
                {threeLeg.length > 0 && (
                  <section className="rounded-xl border border-purple-500/25 bg-purple-950/10 p-3.5 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <TrendingUp size={13} className="text-purple-300" aria-hidden="true" />
                        <span className="text-xs font-black uppercase tracking-wider text-purple-300">
                          Alternate 3-Leg High-Payouts (+300 to +1000)
                        </span>
                      </div>
                      <span className="text-[11px] text-slate-400">Unlocked alternates · Sized smaller (0.25u–0.5u)</span>
                    </div>
                    <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                      {threeLeg.map((c, i) => (
                        <ComboCard
                          key={`3leg-${i}`}
                          c={c}
                          color="purple"
                          bankroll={bankroll}
                          matchupProfiles={matchupProfiles}
                          gamesById={gamesById}
                          gamesByMatchup={gamesByMatchup}
                          onAddBet={onAddBet}
                        />
                      ))}
                    </div>
                  </section>
                )}
              </div>
            </details>
          )}
        </div>
      )}
    </div>
  );
}
