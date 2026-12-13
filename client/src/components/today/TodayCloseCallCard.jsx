import React from 'react';
import { BarChart2, PlusCircle, Target } from 'lucide-react';
import {
  fmtOdds,
  fmtPct,
  fmtSigned,
  fmtTimeEt,
  getCloseCallTargetText,
  getLiveGameStatus,
  getOutcomeOutlineClasses,
  getProjectedScore,
  formatTeamWithRecord,
  resolveMatchupRecords,
} from './todayHelpers';

const TodayCloseCallCard = ({
  game,
  lean,
  ctx = null,
  matchupProfile = null,
  onOpenDetails,
  onAddBet,
}) => {
  const betType = String(lean?.bet_type || lean?.market_type || 'SPREAD').toUpperCase();
  const marketLabel =
    betType === 'TOTAL_1H'
      ? '1H Over / Under'
      : betType === 'SPREAD_1H'
        ? '1H Spread'
        : betType === 'TOTAL'
          ? 'Over / Under'
          : betType === 'MONEYLINE' || betType === 'ML' || betType === 'H2H'
            ? 'Moneyline'
            : betType === 'SPREAD'
              ? 'Spread'
              : betType;

  const isMoneyline = betType === 'ML' || betType === 'MONEYLINE' || betType === 'H2H';
  const isSpreadType = betType === 'SPREAD' || betType === 'SPREAD_1H';
  const winProb = lean?.calibrated_win_prob ?? lean?.win_prob;
  const edgePts = lean?.edge_points != null ? Number(lean.edge_points) : null;

  const fairDisplay = isMoneyline
    ? fmtPct(winProb, 1)
    : lean?.fair_line !== null && lean?.fair_line !== undefined
      ? `${isSpreadType ? fmtSigned(lean.fair_line, 1) : Number(lean.fair_line).toFixed(1)}`
      : '—';

  const analysisLike = ctx ? { context: ctx } : null;
  const projScore = getProjectedScore(game, analysisLike, lean);
  const liveInfo = getLiveGameStatus(game, lean, ctx);
  const leanSurface = getOutcomeOutlineClasses(liveInfo.trendVerdict, 'lean');
  const isLeanSettled = Boolean(leanSurface.outcome);
  const leanCoverDisplay = (liveInfo.coverText || '')
    .replace(/^Bet Won\b/i, 'Hit')
    .replace(/^Bet Lost\b/i, 'Missed');
  const targetText =
    !liveInfo.isLive && !liveInfo.isFinal && !isLeanSettled ? getCloseCallTargetText(lean) : null;
  const bookName = lean?.book || 'Consensus';
  const { awayRecord, homeRecord } = resolveMatchupRecords(game, matchupProfile, ctx);
  const awayLabel = formatTeamWithRecord(game?.away_team || 'Away', awayRecord);
  const homeLabel = formatTeamWithRecord(game?.home_team || 'Home', homeRecord);
  const matchupLabel = `${awayLabel} ${game?.neutral_site ? 'vs' : '@'} ${homeLabel}`;

  return (
    <article
      className={`today-play-card today-close-call-card h-full rounded-2xl p-4 shadow-lg flex flex-col gap-3 transition-colors ${leanSurface.cardCls}`}
      aria-label={`Close Call: ${lean?.selection || matchupLabel}`}
    >
      {/* 1. Header: Market + time/live status + book + settled badge */}
      <header className="space-y-1 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            <span className="font-semibold text-slate-300">{marketLabel}</span>
            <span aria-hidden="true">·</span>
            {liveInfo.isLive ? (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-rose-500/20 border border-rose-500/40 text-rose-200 font-bold text-[10px]">
                <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                LIVE {liveInfo.hasScore ? `(${liveInfo.awayScore}-${liveInfo.homeScore})` : ''}
                {liveInfo.periodLabel ? ` · ${liveInfo.periodLabel}` : ''}
              </span>
            ) : liveInfo.isFinal ? (
              <span className="px-1.5 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-slate-200 font-bold text-[10px]">
                FINAL {liveInfo.hasScore ? `(${liveInfo.awayScore}-${liveInfo.homeScore})` : ''}
              </span>
            ) : (
              <time dateTime={game?.start_time || ''}>{fmtTimeEt(game?.start_time)} ET</time>
            )}
            <span aria-hidden="true">·</span>
            <span className="font-medium text-slate-300">{bookName}</span>
            {Boolean(game?.neutral_site) && (
              <>
                <span aria-hidden="true">·</span>
                <span
                  className="text-slate-400"
                  title={[game?.venue, game?.venue_city, game?.venue_state].filter(Boolean).join(', ') || 'Neutral Court'}
                >
                  Neutral
                </span>
              </>
            )}
          </div>

          {leanSurface.outcome && (
            <span className={`px-2.5 py-0.5 rounded-full border font-bold text-[11px] ${leanSurface.badgeCls}`}>
              {leanSurface.outcome === 'WON'
                ? 'Hit'
                : leanSurface.outcome === 'LOST'
                  ? 'Missed'
                  : 'Push'}
            </span>
          )}
        </div>

        <p className="text-xs font-medium text-slate-400 leading-snug break-words">
          {matchupLabel}
        </p>
      </header>

      {/* 2. Primary Content Region */}
      <div className="space-y-3 min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
          <h3 className="today-play-bet-heading text-lg font-extrabold tracking-tight text-white leading-snug">
            {lean?.selection}
          </h3>
          {lean?.price != null && (
            <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-slate-800/90 border border-slate-700/80 font-mono text-xs font-bold text-emerald-300">
              {fmtOdds(lean.price)}
            </span>
          )}
        </div>

        {(liveInfo.isLive || liveInfo.isFinal || isLeanSettled) && leanCoverDisplay && (
          <div className="space-y-1">
            <span
              className={`inline-flex items-center px-2 py-0.5 rounded-full border text-[10px] font-bold ${
                isLeanSettled
                  ? leanSurface.badgeCls
                  : liveInfo.coverTone === 'win'
                    ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                    : liveInfo.coverTone === 'loss'
                      ? 'bg-rose-500/15 border-rose-500/40 text-rose-300'
                      : liveInfo.coverTone === 'tossup'
                        ? 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                        : 'bg-slate-800 border-slate-700 text-slate-200'
              }`}
            >
              {leanCoverDisplay}
            </span>
            {liveInfo.trendDetail && (
              <p className="text-[11px] text-slate-300 leading-snug">{liveInfo.trendDetail}</p>
            )}
          </div>
        )}

        <div className="grid grid-cols-2 gap-3 border-y border-slate-800/80 py-2.5">
          <div className="min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              {isMoneyline ? 'Win chance' : 'Our line'}
            </div>
            <div className="mt-0.5 text-sm font-mono font-bold text-sky-300 leading-snug">
              {fairDisplay}
            </div>
            <div className="text-[11px] text-indigo-300 leading-snug">
              {edgePts != null && Number.isFinite(edgePts) ? `${Math.abs(edgePts).toFixed(1)} pt gap` : 'Close to book'}
            </div>
          </div>

          <div className="min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Projected score
            </div>
            <div className="mt-0.5 text-sm font-mono font-bold text-slate-100 leading-snug">
              {projScore ? projScore.shortText : '—'}
            </div>
            <div className="text-[11px] text-slate-400 leading-snug break-words">
              {projScore
                ? projScore.margin === 0
                  ? 'Toss-up'
                  : `${projScore.winner} by ~${projScore.margin}`
                : '—'}
            </div>
          </div>
        </div>

        {targetText && (
          <div className="flex items-center gap-1.5 text-xs text-amber-200/90 leading-snug">
            <Target size={13} className="text-amber-300 shrink-0" aria-hidden="true" />
            <span>{targetText}</span>
          </div>
        )}
      </div>

      {/* 3. Footer Actions */}
      <footer className="mt-auto grid grid-cols-2 sm:flex sm:items-center sm:justify-between gap-2 pt-2.5 border-t border-slate-800/80">
        <button
          type="button"
          onClick={() => onOpenDetails(game)}
          aria-label={`Details for ${matchupLabel}`}
          className={`inline-flex items-center justify-center gap-1.5 min-h-[44px] sm:min-h-[34px] px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-100 cursor-pointer ${
            !onAddBet || isLeanSettled || liveInfo.isFinal ? 'col-span-2 sm:col-span-1' : ''
          }`}
        >
          <BarChart2 size={12} aria-hidden="true" />
          <span>Details</span>
        </button>

        {onAddBet && !isLeanSettled && !liveInfo.isFinal && (
          <button
            type="button"
            onClick={() =>
              onAddBet({
                sport: game?.sport || 'NCAAM',
                game: `${game?.away_team} @ ${game?.home_team}`,
                market: lean?.bet_type,
                pick: lean?.selection,
                line: lean?.market_line,
                odds: lean?.price,
                book: bookName,
              })
            }
            aria-label={`Add Bet ${lean?.selection || matchupLabel}`}
            className="inline-flex items-center justify-center gap-1 min-h-[44px] sm:min-h-[34px] px-2.5 py-1.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-200 cursor-pointer"
          >
            <PlusCircle size={12} aria-hidden="true" />
            <span>Add Bet</span>
          </button>
        )}
      </footer>
    </article>
  );
};

export default TodayCloseCallCard;
