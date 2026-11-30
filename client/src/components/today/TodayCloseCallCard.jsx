import React from 'react';
import { BarChart2, PlusCircle, Target } from 'lucide-react';
import ModelVisualComparison from './ModelVisualComparison';
import {
  buildVisualModelData,
  dedupeMovementTags,
  explainPickPlainly,
  fmtOdds,
  fmtPct,
  fmtSigned,
  fmtTimeEt,
  getCloseCallTargetText,
  getConfidenceMeta,
  getLiveGameStatus,
  getOutcomeOutlineClasses,
  getProjectedScore,
  getRecEv,
  normalizeMovementTag,
  safeReasonText,
} from './todayHelpers';

const TONE_BADGES = {
  emerald: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25',
  amber: 'bg-amber-500/10 text-amber-300 border-amber-500/25',
  rose: 'bg-rose-500/10 text-rose-300 border-rose-500/25',
  indigo: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25',
  blue: 'bg-sky-500/10 text-sky-300 border-sky-500/25',
  slate: 'bg-slate-900/70 text-slate-300 border-slate-700/80',
};

const TodayCloseCallCard = ({
  game,
  lean,
  meta = null,
  ctx = null,
  onOpenDetails,
  onAddBet,
}) => {
  const conf = getConfidenceMeta(lean);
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
  const evDecimal = getRecEv(lean);
  const evPct =
    lean?.ev_pct != null && Number.isFinite(Number(lean.ev_pct))
      ? Number(lean.ev_pct)
      : evDecimal !== null
        ? evDecimal * 100
        : null;
  const edgePts = lean?.edge_points != null ? Number(lean.edge_points) : null;

  const fairDisplay = isMoneyline
    ? fmtPct(winProb, 1)
    : lean?.fair_line !== null && lean?.fair_line !== undefined
      ? `${isSpreadType ? fmtSigned(lean.fair_line, 1) : Number(lean.fair_line).toFixed(1)}`
      : '—';

  const analysisLike = ctx ? { context: ctx } : null;
  const projScore = getProjectedScore(game, analysisLike, lean);
  const visualData = buildVisualModelData(lean, game, analysisLike);
  const liveInfo = getLiveGameStatus(game, lean, ctx);
  const leanSurface = getOutcomeOutlineClasses(liveInfo.trendVerdict, 'lean');
  const isLeanSettled = Boolean(leanSurface.outcome);
  const leanCoverDisplay = (liveInfo.coverText || '')
    .replace(/^Bet Won\b/i, 'Lean Hit')
    .replace(/^Bet Lost\b/i, 'Lean Missed');
  const plainBet = explainPickPlainly(lean, game);
  const reasonTxt = safeReasonText(lean?.reason || meta?.reason);
  const targetText =
    !liveInfo.isLive && !liveInfo.isFinal && !isLeanSettled ? getCloseCallTargetText(lean) : null;
  const movTags = dedupeMovementTags(lean?.movement_tags, { maxTags: 2 });
  const convAgree = lean?.conviction_sources ?? ctx?.conviction_sources;
  const convTotal = lean?.conviction_sources_total ?? ctx?.conviction_sources_total;
  const sourceCount = visualData?.sources?.length || 0;
  const bookName = lean?.book || 'Consensus';
  const matchupLabel = `${game?.away_team || 'Away'} ${game?.neutral_site ? 'vs' : '@'} ${game?.home_team || 'Home'}`;

  const summaryMetaParts = [
    sourceCount > 0 ? `${sourceCount} ${sourceCount === 1 ? 'source' : 'sources'}` : null,
    conf.score !== null ? `Conf ${conf.score}` : null,
  ].filter(Boolean);
  const hasBreakdown = Boolean(reasonTxt || visualData || movTags.length > 0);

  return (
    <article
      className={`today-play-card today-close-call-card rounded-2xl p-4 shadow-lg flex flex-col justify-between gap-3 transition-colors ${leanSurface.cardCls}`}
      aria-label={`Close Call: ${lean?.selection || matchupLabel}`}
    >
      {/* 1. Header: Market + time/live status + Confidence / settled badge + matchup */}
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

          {leanSurface.outcome ? (
            <span className={`px-2.5 py-0.5 rounded-full border font-bold text-[11px] ${leanSurface.badgeCls}`}>
              {leanSurface.outcome === 'WON'
                ? 'Close Call · Lean Hit'
                : leanSurface.outcome === 'LOST'
                  ? 'Close Call · Lean Miss'
                  : 'Close Call · Push'}
            </span>
          ) : (
            <span
              className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-[11px] font-semibold ${conf.badgeCls}`}
              title={`How much we trust this pick${conf.score !== null ? ` (${conf.score} out of 100)` : ''}. Based on edge size, how many models agree, and risk. It is not the chance of winning.`}
            >
              <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${conf.dotCls}`} aria-hidden="true" />
              <span>
                {conf.label} confidence
              </span>
            </span>
          )}
        </div>

        <p className="text-xs font-medium text-slate-400 leading-snug break-words">
          {matchupLabel}
        </p>
      </header>

      {/* 2. Primary Content Region */}
      <div className="space-y-3 min-w-0">
        {/* Typographic Hero Lean Callout */}
        <div className="space-y-1 min-w-0">
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
            <span className="font-semibold text-slate-200">{bookName}</span>
            <span aria-hidden="true">·</span>
            <span className="text-indigo-300 font-medium">Close Call</span>
            {convAgree != null && convTotal != null && Number(convTotal) > 0 && (
              <>
                <span aria-hidden="true">·</span>
                <span>
                  {convAgree}/{convTotal} models agree
                </span>
              </>
            )}
          </div>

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

          {plainBet?.shortRule && !/spread/i.test(String(lean?.bet_type || lean?.market_type || '')) && (
            <p className="today-play-body text-xs text-slate-400 leading-snug">
              {plainBet.shortRule}
            </p>
          )}
        </div>

        {/* Live / Final Lean Pace Pill */}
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

        {/* Unified Hairline-Divided 3-Column Metrics Strip */}
        <div className="today-play-metrics border-y border-slate-800/80 py-2.5">
          <div className="today-play-metric min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              {isMoneyline ? 'Fair Prob' : 'Our Line'}
            </div>
            <div className="mt-0.5 text-sm font-mono font-bold text-sky-300 leading-snug">
              {fairDisplay}
            </div>
            <div className="text-[11px] text-indigo-300 leading-snug">
              {edgePts != null && Number.isFinite(edgePts) ? `${Math.abs(edgePts).toFixed(1)} pt gap` : 'Model fair'}
            </div>
          </div>

          <div className="today-play-metric min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Win Chance
            </div>
            <div className="mt-0.5 text-sm font-mono font-bold text-emerald-300 leading-snug">
              {winProb != null ? fmtPct(winProb, 1) : '—'}
            </div>
            <div className="text-[11px] text-slate-400 leading-snug">
              {evPct != null ? `${fmtSigned(evPct, 1)}% EV` : 'Near gate'}
            </div>
          </div>

          <div className="today-play-metric min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Proj. Score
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

        {/* Calm Inline Watch Target */}
        {targetText && (
          <div className="flex items-center gap-1.5 text-xs text-amber-200/90 leading-snug">
            <Target size={13} className="text-amber-300 shrink-0" aria-hidden="true" />
            <span>{targetText}</span>
          </div>
        )}

        {/* On-Demand Breakdown */}
        {hasBreakdown && (
          <details className="today-card-details text-xs text-slate-400">
            <summary className="text-[11px] font-semibold text-slate-300 hover:text-white transition-colors py-1">
              <span>Why it missed &amp; model view</span>
              {summaryMetaParts.length > 0 && (
                <span className="ml-auto font-normal text-slate-500">{summaryMetaParts.join(' · ')}</span>
              )}
            </summary>

            <div className="today-card-details-body pt-2.5 space-y-2.5 border-t border-slate-800/70 mt-1">
              {reasonTxt && (
                <p className="text-[11px] text-slate-300 leading-relaxed">{reasonTxt}</p>
              )}

              {movTags.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  {movTags.map((rawTag) => {
                    const norm = normalizeMovementTag(rawTag);
                    return (
                      <span
                        key={rawTag}
                        className={`inline-flex items-center px-2 py-0.5 rounded-full border text-[11px] font-medium ${TONE_BADGES[norm.tone] || TONE_BADGES.slate}`}
                      >
                        {norm.label}
                      </span>
                    );
                  })}
                </div>
              )}

              {visualData && (
                <ModelVisualComparison
                  visualData={visualData}
                  projectedScore={projScore}
                  compact
                  embedded
                />
              )}
            </div>
          </details>
        )}
      </div>

      {/* 3. Footer Actions */}
      <footer className="grid grid-cols-2 sm:flex sm:items-center sm:justify-between gap-2 pt-2.5 border-t border-slate-800/80">
        <button
          type="button"
          onClick={() => onOpenDetails(game)}
          aria-label={`Details for ${matchupLabel}`}
          className="inline-flex items-center justify-center gap-1.5 min-h-[44px] sm:min-h-[34px] px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-100 cursor-pointer"
        >
          <BarChart2 size={12} aria-hidden="true" />
          <span>Details</span>
        </button>

        {onAddBet && (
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
