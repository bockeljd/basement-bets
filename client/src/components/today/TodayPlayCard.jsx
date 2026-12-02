import React from 'react';
import {
  PlusCircle,
  BarChart2,
  TrendingUp,
  TrendingDown,
  Activity,
  Zap,
  Clock,
  Eye,
  Lock,
  CheckCircle2,
  AlertTriangle,
} from 'lucide-react';
import ModelVisualComparison from './ModelVisualComparison';
import { impliedBreakEvenPctFromAmericanOdds } from '../../utils/odds';
import {
  fmtTimeEt,
  fmtOdds,
  fmtSigned,
  fmtPct,
  getConfidenceMeta,
  getRecEv,
  normalizeMovementTag,
  dedupeMovementTags,
  getProjectedScore,
  buildVisualModelData,
  getLiveGameStatus,
  getModelSignalData,
  getRecommendedBetSize,
  getBetTimingGuidance,
  getOutcomeOutlineClasses,
  formatTeamWithRecord,
  resolveMatchupRecords,
} from './todayHelpers';

const TONE_BADGES = {
  emerald: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25',
  amber: 'bg-amber-500/10 text-amber-300 border-amber-500/25',
  rose: 'bg-rose-500/10 text-rose-300 border-rose-500/25',
  indigo: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25',
  blue: 'bg-sky-500/10 text-sky-300 border-sky-500/25',
  slate: 'bg-slate-900/70 text-slate-300 border-slate-700/80',
};

const TIMING_STYLE = {
  BET_NOW: {
    badgeCls: 'bg-emerald-500/15 border-emerald-400/40 text-emerald-200',
    Icon: Zap,
  },
  WAIT_LINEUPS: {
    badgeCls: 'bg-amber-500/15 border-amber-400/40 text-amber-200',
    Icon: Clock,
  },
  MONITOR: {
    badgeCls: 'bg-sky-500/15 border-sky-400/40 text-sky-200',
    Icon: Eye,
  },
};

const TodayPlayCard = ({
  rank,
  game,
  rec,
  locked = false,
  lockedAt = null,
  currentModelVersion = null,
  liveQuote = null,
  context = null,
  matchupProfile = null,
  analyzedAt = null,
  bankroll = null,
  onOpenDetails,
  onAddBet,
}) => {
  const isLocked = Boolean(locked || rec?.locked);
  const effLockedAt = lockedAt || rec?.locked_at || null;
  const effLiveQuote = liveQuote || rec?.live_quote || null;
  const conf = getConfidenceMeta(rec);
  const evDecimal = getRecEv(rec);
  const betType = String(rec?.bet_type || rec?.market_type || 'BET').toUpperCase();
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
  const isSmartRisk = conf.tier === 'SMART_RISK';
  const fromBookPrices = ['top_down_spread_edge', 'top_down_total_edge'].some(tag => rec?.movement_tags?.includes(tag));
  const winProb = fromBookPrices ? rec.win_prob : rec?.calibrated_win_prob ?? rec?.win_prob;
  const breakEven = impliedBreakEvenPctFromAmericanOdds(rec?.price);
  const sizeInfo = getRecommendedBetSize(rec, bankroll);
  const sizeSummary = sizeInfo ? sizeInfo.summary : conf.tier === 'HIGH' ? '1.5u' : '1u';
  const movTags = dedupeMovementTags(rec?.movement_tags, { isSmartRisk, maxTags: 1 });
  const injImpact = rec?.signals?.injuries_impact;

  const analysisLike = context ? { context } : null;
  const projectedScore = getProjectedScore(game, analysisLike, rec);
  const visualData = buildVisualModelData(rec, game, analysisLike);
  const liveInfo = getLiveGameStatus(game, rec, context);
  const modelSignals = getModelSignalData(rec, context, null, game);
  const cardSignals = modelSignals.pills.slice(0, movTags.length > 0 ? 1 : 2);
  const bookName = rec?.book || 'Consensus';
  const isBetWon = liveInfo.trendVerdict === 'WON';
  const isBetLost = liveInfo.trendVerdict === 'LOST';
  const isBetPush = liveInfo.trendVerdict === 'PUSH';
  const isBetSettled = isBetWon || isBetLost || isBetPush;
  const betSurface = getOutcomeOutlineClasses(liveInfo.trendVerdict, 'bet');
  const timing = !liveInfo.isLive && !liveInfo.isFinal && !isBetSettled ? getBetTimingGuidance(rec, game, context) : null;
  const timingUi = timing ? TIMING_STYLE[timing.action] || TIMING_STYLE.BET_NOW : null;
  const liveBadgeText = isBetSettled
    ? liveInfo.coverText || (isBetWon ? 'Bet Won' : isBetLost ? 'Bet Lost' : 'Push')
    : liveInfo.isLive && liveInfo.trendLabel
      ? `${liveInfo.trendLabel}${liveInfo.liveWinProb != null ? ` (${Math.round(liveInfo.liveWinProb * 100)}%)` : ''}`
      : liveInfo.coverText;
  const liveProjLine =
    liveInfo.liveProjAwayScore != null && liveInfo.liveProjHomeScore != null
      ? `${liveInfo.isBetSettled ? (liveInfo.isFirstHalfBet ? '1H Final' : 'Final') : (liveInfo.isFirstHalfBet ? 'Proj. 1H Finish' : 'Proj. Finish')}: ${game?.away_team} ${liveInfo.liveProjAwayScore} – ${game?.home_team} ${liveInfo.liveProjHomeScore}`
      : liveInfo.gameTrendText;

  const pickLabel = rec?.selection || rec?.pick || game?.home_team || 'Pick';
  const { awayRecord, homeRecord } = resolveMatchupRecords(game, matchupProfile, context);
  const awayLabel = formatTeamWithRecord(game?.away_team || 'Away', awayRecord);
  const homeLabel = formatTeamWithRecord(game?.home_team || 'Home', homeRecord);
  const matchupLabel = `${awayLabel} ${game?.neutral_site ? 'vs' : '@'} ${homeLabel}`;

  const isMoneyline = betType === 'ML' || betType === 'MONEYLINE' || betType === 'H2H';
  const isSpreadType = betType === 'SPREAD' || betType === 'SPREAD_1H';
  const formatLineVal = (val) => {
    if (isMoneyline || val === null || val === undefined) return '';
    return isSpreadType ? fmtSigned(val, 1) : Number(val).toFixed(1);
  };
  const liveLineDisplay = effLiveQuote ? formatLineVal(effLiveQuote.line) : '';
  const lockedLineDisplay = formatLineVal(rec?.market_line);
  const fairDisplay =
    isMoneyline
      ? fmtPct(winProb, 1)
      : rec?.fair_line !== null && rec?.fair_line !== undefined
        ? `${isSpreadType ? fmtSigned(rec.fair_line, 1) : Number(rec.fair_line).toFixed(1)}`
        : '—';

  const sourceCount = visualData?.sources?.length || 0;
  const summaryMetaParts = [
    sourceCount > 0 ? `${sourceCount} ${sourceCount === 1 ? 'source' : 'sources'}` : null,
  ].filter(Boolean);
  const hasBreakdown = Boolean(visualData || timing?.reason || analyzedAt);

  return (
    <article
      className={`today-play-card rounded-2xl p-4 sm:p-5 shadow-lg flex flex-col gap-3.5 transition-colors ${betSurface.cardCls}`}
      aria-label={`Top play ${rank}: ${pickLabel}`}
    >
      {/* 1. Quiet Header: rank, market, status/timing chip, matchup */}
      <header className="space-y-1 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            <span className="font-mono font-bold text-indigo-300">#{rank}</span>
            <span className="font-semibold text-slate-300">{marketLabel}</span>
            {((isBetSettled || liveInfo.isLive || liveInfo.isFinal)) && <span aria-hidden="true">·</span>}
            {isBetSettled ? (
              <span
                className={`px-2 py-0.5 rounded-full border font-extrabold text-[11px] uppercase tracking-wider ${betSurface.badgeCls}`}
              >
                {liveInfo.isFirstHalfBet ? '1H ' : ''}
                {isBetWon ? 'BET WON' : isBetLost ? 'BET LOST' : 'PUSH'}
              </span>
            ) : liveInfo.isLive ? (
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-rose-500/20 border border-rose-500/45 text-rose-200 font-bold text-[11px]">
                <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                LIVE {liveInfo.statusDetail ? `· ${liveInfo.statusDetail}` : ''}
              </span>
            ) : liveInfo.isFinal ? (
              <span className="px-2 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-slate-200 font-bold text-[11px]">
                FINAL
              </span>
            ) : null}
            {isLocked && currentModelVersion && rec?.model_version && rec.model_version !== currentModelVersion && (
              <span>· Locked under v{rec.model_version.split('-')[0]}</span>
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

          {liveBadgeText && (liveInfo.isLive || isBetSettled) ? (
            <span
              className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${
                liveInfo.coverTone === 'win'
                  ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                  : liveInfo.coverTone === 'loss'
                    ? 'bg-rose-500/20 border-rose-400/50 text-rose-200'
                    : liveInfo.coverTone === 'tossup'
                      ? 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                      : 'bg-slate-800 border-slate-700 text-slate-200'
              }`}
            >
              {liveInfo.coverTone === 'win' ? (
                <TrendingUp size={11} aria-hidden="true" />
              ) : liveInfo.coverTone === 'loss' ? (
                <TrendingDown size={11} aria-hidden="true" />
              ) : (
                <Activity size={11} aria-hidden="true" />
              )}
              <span>{liveBadgeText}</span>
            </span>
          ) : isLocked ? (
            <span
              title={
                effLockedAt
                  ? `Official Pick locked at ${fmtTimeEt(effLockedAt)} ET — graded at this exact locked line`
                  : 'Official Pick locked — graded at this exact locked line'
              }
              className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full border border-emerald-400/45 bg-emerald-500/15 text-emerald-200 text-[11px] font-bold"
            >
              <Lock size={11} aria-hidden="true" />
              <span>Locked</span>
            </span>
          ) : timing && timingUi ? (
            <span
              title={timing.reason}
              className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${timingUi.badgeCls}`}
            >
              <timingUi.Icon size={11} aria-hidden="true" />
              <span>{timing.shortLabel || timing.label}</span>
            </span>
          ) : null}
        </div>

        <p className="text-xs font-medium text-slate-400 leading-snug break-words">
          {matchupLabel}
        </p>
      </header>

      {/* 2. Primary Content Region */}
      <div className="space-y-3.5 min-w-0">
        {/* Typographic Hero Bet Callout (borderless focal point) */}
        <div className="space-y-1.5 min-w-0">
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-400">
            <span className="font-semibold text-slate-200">{bookName}</span>
            {game?.start_time && <time dateTime={game.start_time}>· Tip {fmtTimeEt(game.start_time)} ET</time>}
            <span aria-hidden="true">·</span>
            <span className="font-mono font-semibold text-indigo-300">Bet {sizeSummary}</span>
            <span aria-hidden="true">·</span>
            <span
              className="inline-flex items-center gap-1 text-slate-300 font-medium"
              title={`How much we trust this pick${conf.score !== null ? ` (${conf.score} out of 100)` : ''}. Based on edge size, how many models agree, and risk. It is not the chance of winning.`}
            >
              <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${conf.dotCls}`} aria-hidden="true" />
              <span>
                {conf.tier === 'SMART_RISK' ? conf.label : `${conf.label} confidence`}
              </span>
            </span>
            {!isLocked && !liveInfo.isLive && !liveInfo.isFinal && !isBetSettled && (
              <>
                <span aria-hidden="true">·</span>
                <span className="text-slate-400">Not locked yet</span>
              </>
            )}
          </div>

          <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
            <h3 className="today-play-bet-heading text-xl font-extrabold tracking-tight text-white leading-snug">
              {pickLabel}
            </h3>
            {rec?.price != null && (
              <span
                className={`inline-flex items-center px-2 py-0.5 rounded-md border font-mono text-sm font-extrabold ${
                  isBetLost
                    ? 'bg-rose-500/15 border-rose-400/35 text-rose-200'
                    : 'bg-emerald-500/15 border-emerald-400/35 text-emerald-200'
                }`}
              >
                {fmtOdds(rec.price)}
              </span>
            )}
          </div>

          {!liveInfo.isLive && !liveInfo.isFinal && !isBetSettled && isLocked && effLiveQuote && (
            <div
              className={`flex items-start gap-1.5 text-xs leading-snug pt-0.5 ${
                effLiveQuote.status === 'MOVED_PAST' || effLiveQuote.status === 'MOVED_SLIGHT'
                  ? 'text-amber-300'
                  : 'text-emerald-300'
              }`}
            >
              {effLiveQuote.status === 'MOVED_PAST' || effLiveQuote.status === 'MOVED_SLIGHT' ? (
                <AlertTriangle size={13} className="shrink-0 mt-0.5" aria-hidden="true" />
              ) : (
                <CheckCircle2 size={13} className="shrink-0 mt-0.5" aria-hidden="true" />
              )}
              <span>
                {effLiveQuote.status === 'MOVED_PAST'
                  ? `Line moved to ${liveLineDisplay ? `${liveLineDisplay} ` : ''}(${fmtOdds(effLiveQuote.price)}) at ${effLiveQuote.book} — skip if you missed ${lockedLineDisplay || fmtOdds(rec?.price)}`
                  : effLiveQuote.status === 'MOVED_SLIGHT'
                    ? `Moved slightly to ${liveLineDisplay ? `${liveLineDisplay} ` : ''}(${fmtOdds(effLiveQuote.price)}) at ${effLiveQuote.book}`
                    : effLiveQuote.status === 'BETTER'
                      ? `Better line now: ${liveLineDisplay ? `${liveLineDisplay} ` : ''}(${fmtOdds(effLiveQuote.price)}) at ${effLiveQuote.book}`
                      : `Still at ${effLiveQuote.book} (${liveLineDisplay ? `${liveLineDisplay} ` : ''}${fmtOdds(effLiveQuote.price)})`}
              </span>
            </div>
          )}
        </div>

        {/* Live / Final Score & Pace Tracker (shown only when game has started/finished) */}
        {liveInfo.hasScore && (
          <div
            className={`rounded-xl border px-3 py-2.5 space-y-1.5 text-xs ${
              isBetWon || (liveInfo.isLive && liveInfo.coverTone === 'win')
                ? 'border-emerald-500/50 bg-emerald-950/35'
                : isBetLost || (liveInfo.isLive && liveInfo.coverTone === 'loss')
                  ? 'border-rose-500/50 bg-rose-950/35'
                  : liveInfo.isLive && liveInfo.coverTone === 'tossup'
                    ? 'border-amber-500/40 bg-amber-950/20'
                    : 'border-slate-700/80 bg-slate-950/90'
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono font-bold text-white">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[10px] uppercase tracking-wider font-sans text-slate-400">
                  {liveInfo.isFirstHalfBet && liveInfo.homeScore1H != null && liveInfo.awayScore1H != null && isBetSettled
                    ? '1H Final'
                    : liveInfo.isFinal
                      ? 'Final Score'
                      : 'Live Score'}
                </span>
                <span>
                  {liveInfo.isFirstHalfBet && liveInfo.homeScore1H != null && liveInfo.awayScore1H != null && isBetSettled
                    ? `${game?.away_team} ${liveInfo.awayScore1H} – ${game?.home_team} ${liveInfo.homeScore1H}`
                    : `${game?.away_team} ${liveInfo.awayScore} – ${game?.home_team} ${liveInfo.homeScore}`}
                </span>
              </div>
              {!isBetSettled && liveInfo.isLive && liveInfo.progressPct > 0 && (
                <span className="px-1.5 py-0.5 rounded bg-slate-800/90 border border-slate-700 text-[10px] font-sans font-semibold text-slate-300">
                  {liveInfo.periodLabel} · {liveInfo.progressPct}% played
                </span>
              )}
              {isBetSettled && liveInfo.isFirstHalfBet && liveInfo.isLive && (
                <span className="px-1.5 py-0.5 rounded bg-slate-800/90 border border-slate-700 text-[10px] font-sans font-semibold text-slate-300">
                  Game Live: {liveInfo.awayScore}–{liveInfo.homeScore} ({liveInfo.periodLabel})
                </span>
              )}
            </div>

            {isBetSettled ? (
              liveInfo.trendDetail && (
                <p className="text-[11px] text-slate-200 leading-snug">{liveInfo.trendDetail}</p>
              )
            ) : liveInfo.isLive && (
              <div className="space-y-1.5">
                {liveInfo.trendDetail && (
                  <p className="text-[11px] text-slate-200 leading-snug">{liveInfo.trendDetail}</p>
                )}
                <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400">
                  <span>{liveProjLine}</span>
                  {liveInfo.pointsPerMinute != null && (
                    <span className="font-mono text-slate-300">
                      {liveInfo.pointsPerMinute.toFixed(1)} pts/min
                    </span>
                  )}
                </div>
                <div
                  className="w-full h-1.5 rounded-full bg-slate-800 overflow-hidden"
                  role="progressbar"
                  aria-label="Live game progress"
                  aria-valuenow={liveInfo.progressPct || 0}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div
                    className={`h-full transition-all ${
                      liveInfo.coverTone === 'win'
                        ? 'bg-emerald-400'
                        : liveInfo.coverTone === 'loss'
                          ? 'bg-rose-400'
                          : liveInfo.coverTone === 'tossup'
                            ? 'bg-amber-400'
                            : 'bg-sky-400'
                    }`}
                    style={{ width: `${Math.min(100, Math.max(4, liveInfo.progressPct || 0))}%` }}
                  />
                </div>
              </div>
            )}
          </div>
        )}

        {/* Unified Hairline-Divided 3-Column Metrics Strip */}
        <div className="today-play-metrics border-y border-slate-800/80 py-2.5">
          <div className="today-play-metric min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              {isMoneyline ? 'Fair Prob' : 'Projected line'}
            </div>
            <div className="mt-0.5 text-sm font-mono font-bold text-sky-300 leading-snug">
              {fairDisplay}
            </div>
            <div className="text-[11px] text-emerald-400/90 leading-snug">
              {!isMoneyline && rec?.edge_points != null && `${fmtSigned(rec.edge_points, 1)} pts vs book`}
            </div>
          </div>

          <div className="today-play-metric min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              {fromBookPrices ? 'Market-implied chance' : isSpreadType ? 'Cover chance' : 'Win chance'}
            </div>
            <div className="mt-0.5 text-sm font-mono font-bold text-emerald-300 leading-snug">
              {winProb != null ? fmtPct(winProb, 1) : '—'}
            </div>
            <div className="text-[11px] text-slate-400 leading-snug">
              {evDecimal !== null && `${fmtSigned(evDecimal * 100, 1)}% EV`}
              {breakEven != null && ` · Break-even ${breakEven.toFixed(1)}%`}
            </div>
          </div>

          <div className="today-play-metric min-w-0">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Proj. Score
            </div>
            <div className="mt-0.5 text-sm font-mono font-bold text-slate-100 leading-snug">
              {projectedScore ? projectedScore.shortText : '—'}
            </div>
            <div className="text-[11px] text-slate-400 leading-snug break-words">
              {projectedScore
                ? projectedScore.margin === 0
                  ? 'Toss-up'
                  : `${projectedScore.winner} by ~${projectedScore.margin}`
                : '—'}
            </div>
          </div>
        </div>

        {/* Concise Signal Chips (max 2 + optional injury) */}
        {(cardSignals.length > 0 || movTags.length > 0 || injImpact) && (
          <div className="flex flex-wrap items-center gap-1.5">
            {cardSignals.map((pill) => (
              <span
                key={pill.id}
                className={`inline-flex items-center px-2 py-0.5 rounded-full border text-[11px] font-medium ${TONE_BADGES[pill.tone] || TONE_BADGES.slate}`}
              >
                {pill.label}
              </span>
            ))}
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
            {injImpact && (
              <span className="inline-flex items-center px-2 py-0.5 rounded-full border border-amber-500/25 bg-amber-500/10 text-amber-300 text-[11px] font-medium">
                Injury {fmtSigned(injImpact.spread_adj || 0, 1)} pts
              </span>
            )}
          </div>
        )}

        {/* On-Demand Disclosure for Model Breakdown & Metadata */}
        {hasBreakdown && (
          <details className="today-card-details text-xs text-slate-400">
            <summary className="text-[11px] font-semibold text-slate-300 hover:text-white transition-colors py-1">
              <span>Why this pick</span>
              {summaryMetaParts.length > 0 && (
                <span className="ml-auto font-normal text-slate-500">{summaryMetaParts.join(' · ')}</span>
              )}
            </summary>

            <div className="today-card-details-body pt-2.5 space-y-3 border-t border-slate-800/70 mt-1">
              {timing?.reason && timingUi && (
                <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-300">
                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border font-bold ${timingUi.badgeCls}`}>
                    <timingUi.Icon size={11} aria-hidden="true" />
                    <span>{timing.label}</span>
                  </span>
                  <span className="leading-snug">{timing.reason}</span>
                </div>
              )}

              {visualData && (
                <ModelVisualComparison
                  visualData={visualData}
                  projectedScore={projectedScore}
                  compact
                  embedded
                />
              )}

              <div className="text-[11px] text-slate-400 leading-snug space-y-0.5">
                <p>
                  {isLocked && effLockedAt ? (
                    <>Locked {fmtTimeEt(effLockedAt)} ET</>
                  ) : analyzedAt && (
                    <>
                      Updated {fmtTimeEt(analyzedAt)} ET
                      {game?.start_time && (
                        <> · Locks {fmtTimeEt(new Date(new Date(game.start_time).getTime() - 1800000))} ET</>
                      )}
                    </>
                  )}
                </p>
                {rec?.signals?.referees?.officials?.length > 0 && (
                  <p>Referees: {rec.signals.referees.officials.join(', ')}</p>
                )}
              </div>
            </div>
          </details>
        )}
      </div>

      {/* 3. Footer Actions */}
      <footer className="grid grid-cols-2 sm:flex sm:items-center sm:justify-end gap-2 pt-2.5 border-t border-slate-800/80">
        <button
          type="button"
          onClick={() => onOpenDetails(game)}
          aria-label={`Details for ${matchupLabel}`}
          className="inline-flex items-center justify-center gap-1.5 min-h-[44px] sm:min-h-[36px] px-3 py-1.5 rounded-lg bg-slate-800/80 hover:bg-slate-700 border border-slate-700/80 text-xs font-semibold text-slate-200 transition cursor-pointer"
        >
          <BarChart2 size={13} aria-hidden="true" />
          <span>Details</span>
        </button>

        <button
          type="button"
          onClick={() =>
            onAddBet?.({
              sport: game?.sport || 'NCAAM',
              game: `${game?.away_team} @ ${game?.home_team}`,
              market: rec?.bet_type || rec?.market_type,
              pick: rec?.selection || rec?.pick,
              line: rec?.market_line,
              odds: rec?.price,
              modelTicketId: isLocked ? rec?.prediction_id : null,
              book: bookName,
              units: sizeInfo?.units,
              stake: sizeInfo?.dollarStake,
            })
          }
          aria-label={`Add Bet ${pickLabel}`}
          className="inline-flex items-center justify-center gap-1.5 min-h-[44px] sm:min-h-[36px] px-3.5 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/45 text-xs font-bold text-emerald-300 transition cursor-pointer"
        >
          <PlusCircle size={13} aria-hidden="true" />
          <span>Add Bet</span>
        </button>
      </footer>
    </article>
  );
};

export default TodayPlayCard;
