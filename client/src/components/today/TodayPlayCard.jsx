import React from 'react';
import {
  PlusCircle,
  BarChart2,
  Sparkles,
  AlertTriangle,
  TrendingUp,
  TrendingDown,
  Activity,
  Zap,
  Clock,
  Eye,
} from 'lucide-react';
import ModelVisualComparison from './ModelVisualComparison';
import {
  fmtTimeEt,
  fmtOdds,
  fmtSigned,
  fmtPct,
  getConfidenceMeta,
  getRecEv,
  normalizeMovementTag,
  explainPickPlainly,
  getProjectedScore,
  buildVisualModelData,
  getLiveGameStatus,
  getModelSignalData,
  getRecommendedBetSize,
  getBetTimingGuidance,
  getOutcomeOutlineClasses,
} from './todayHelpers';

const TONE_BADGES = {
  emerald: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35',
  amber: 'bg-amber-500/15 text-amber-300 border-amber-500/35',
  rose: 'bg-rose-500/15 text-rose-300 border-rose-500/35',
  indigo: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/35',
  blue: 'bg-sky-500/15 text-sky-300 border-sky-500/35',
  slate: 'bg-slate-800 text-slate-300 border-slate-700',
};

const TIMING_STYLE = {
  BET_NOW: {
    boxCls: 'border-emerald-500/40 bg-emerald-950/35',
    badgeCls: 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200',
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

const TodayPlayCard = ({
  rank,
  game,
  rec,
  context = null,
  analyzedAt = null,
  bankroll = null,
  onOpenDetails,
  onAddBet,
}) => {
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
  const confTitle =
    conf.tier === 'SMART_RISK'
      ? 'Smart Risk'
      : conf.tier === 'HIGH'
        ? 'High Confidence'
        : conf.tier === 'MEDIUM'
          ? 'Medium Confidence'
          : 'Low Confidence';
  const winProb = rec?.calibrated_win_prob ?? rec?.win_prob;
  const sizeInfo = getRecommendedBetSize(rec, bankroll);
  const sizeText = sizeInfo ? sizeInfo.detailedLabel : conf.tier === 'HIGH' ? '1.5u · 1.5%' : '1u · 1%';
  const tags = Array.isArray(rec?.movement_tags)
    ? rec.movement_tags
        .filter((t) => !(isSmartRisk && String(t || '').toLowerCase() === 'smart_risk_high_return'))
        .slice(0, 2)
    : [];
  const injImpact = rec?.signals?.injuries_impact;

  const analysisLike = context ? { context } : null;
  const projectedScore = getProjectedScore(game, analysisLike, rec);
  const visualData = buildVisualModelData(rec, game, analysisLike);
  const liveInfo = getLiveGameStatus(game, rec, context);
  const modelSignals = getModelSignalData(rec, context, null, game);
  const cardSignals = modelSignals.pills.slice(0, 2);
  const plainBet = explainPickPlainly(rec, game);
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

  const cardSurfaceCls = betSurface.cardCls;

  const pickLabel = rec?.selection || rec?.pick || game?.home_team || 'Pick';
  const matchupLabel = `${game?.away_team || 'Away'} at ${game?.home_team || 'Home'}`;

  const isMoneyline = betType === 'ML' || betType === 'MONEYLINE' || betType === 'H2H';
  const isSpreadType = betType === 'SPREAD' || betType === 'SPREAD_1H';
  const marketDisplay =
    isMoneyline
      ? fmtOdds(rec?.price)
      : rec?.market_line !== null && rec?.market_line !== undefined
        ? `${isSpreadType ? fmtSigned(rec.market_line, 1) : rec.market_line}`
        : '—';

  const fairDisplay =
    isMoneyline
      ? fmtPct(winProb, 1)
      : rec?.fair_line !== null && rec?.fair_line !== undefined
        ? `${isSpreadType ? fmtSigned(rec.fair_line, 1) : Number(rec.fair_line).toFixed(1)}`
        : '—';

  const heroBoxCls = isBetLost
    ? 'border-rose-500/35 bg-gradient-to-br from-rose-950/35 via-slate-950/85 to-slate-950/95'
    : isSmartRisk && !isBetSettled
      ? 'border-indigo-400/40 bg-gradient-to-br from-indigo-950/40 via-slate-950/85 to-slate-950/95'
      : 'border-emerald-500/35 bg-gradient-to-br from-emerald-950/35 via-slate-950/85 to-slate-950/95';
  const heroLabelCls = isBetLost
    ? 'text-rose-300'
    : isSmartRisk && !isBetSettled
      ? 'text-indigo-200'
      : 'text-emerald-300';

  return (
    <article
      className={`today-play-card rounded-2xl p-4 shadow-lg flex flex-col gap-3 transition-colors ${cardSurfaceCls}`}
      aria-label={`Top play ${rank}: ${pickLabel}`}
    >
      {/* Header row */}
      <div className="space-y-1.5 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            <span className="inline-flex items-center justify-center px-2 py-0.5 rounded-md bg-indigo-500/20 text-indigo-300 border border-indigo-400/30 font-extrabold">
              #{rank}
            </span>
            <span className="font-semibold tracking-wide text-slate-300">{marketLabel}</span>
            <span>·</span>
            {isBetSettled ? (
              <span
                className={`px-2.5 py-0.5 rounded-full border font-extrabold text-[11px] uppercase tracking-wider ${betSurface.badgeCls}`}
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
            ) : (
              <time dateTime={game?.start_time || ''}>{fmtTimeEt(game?.start_time)} ET</time>
            )}
            {Boolean(game?.neutral_site) && (
              <span
                className="px-2 py-0.5 rounded-full bg-sky-500/15 border border-sky-400/35 text-sky-200 font-semibold text-[11px]"
                title={[game?.venue, game?.venue_city, game?.venue_state].filter(Boolean).join(', ') || 'Neutral Court'}
              >
                Neutral Court
              </span>
            )}
          </div>

          <span className={`px-2.5 py-0.5 rounded-full border text-[11px] font-semibold tracking-wide ${conf.badgeCls}`}>
            {isSmartRisk ? `${confTitle} · ${sizeInfo?.unitsLabel || '0.5u'}` : `${confTitle}${conf.score !== null ? ` · ${conf.score}` : ''}`}
          </span>
        </div>

        <p className="text-xs font-medium text-slate-300 leading-snug break-words">
          {game?.away_team} {game?.neutral_site ? 'vs' : '@'} {game?.home_team}
        </p>

        {analyzedAt && (
          <div className="text-[11px] text-slate-400 leading-snug break-words">
            <p>
              Updated {fmtTimeEt(analyzedAt)} ET
              {game?.start_time && <> · Locks {fmtTimeEt(new Date(new Date(game.start_time).getTime() - 1800000))} ET</>}
            </p>
            {rec?.signals?.referees?.officials?.length > 0 && (
              <p>Referees: {rec.signals.referees.officials.join(', ')}</p>
            )}
          </div>
        )}
      </div>

      {/* Prominent full-width Bet Callout box */}
      <div className={`rounded-xl border px-3.5 py-3 space-y-1.5 min-w-0 ${heroBoxCls}`}>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className={`text-[10px] font-extrabold uppercase tracking-wider ${heroLabelCls}`}>
            THE BET · {marketLabel}
          </span>
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="bg-slate-900/90 border border-slate-700/80 text-slate-200 font-semibold px-2 py-0.5 rounded-md">
              {bookName}
            </span>
            <span className="bg-indigo-500/15 border border-indigo-400/35 text-indigo-200 font-mono font-bold px-2 py-0.5 rounded-md">
              Bet {sizeInfo?.unitsLabel || sizeText}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
          <h3 className="today-play-bet-heading text-lg font-extrabold text-white leading-snug">
            {pickLabel}
          </h3>
          {rec?.price != null && (
            <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-emerald-500/15 border border-emerald-400/35 font-mono text-sm font-extrabold text-emerald-200">
              {fmtOdds(rec.price)}
            </span>
          )}
        </div>

        {(plainBet?.howItWins || plainBet?.shortRule) && (
          <p className="today-play-body text-xs text-slate-200 leading-snug">
            {plainBet.howItWins || plainBet.shortRule}
          </p>
        )}
      </div>

      {/* Live / Final In-Game Score, Pace & Win/Loss Trend Tracker */}
      {liveInfo.hasScore && (
        <div
          className={`rounded-xl border px-3 py-2.5 space-y-2 text-xs ${
            isBetWon || (liveInfo.isLive && liveInfo.coverTone === 'win')
              ? 'border-emerald-500/50 bg-emerald-950/35'
              : isBetLost || (liveInfo.isLive && liveInfo.coverTone === 'loss')
                ? 'border-rose-500/50 bg-rose-950/35'
                : liveInfo.isLive && liveInfo.coverTone === 'tossup'
                  ? 'border-amber-500/40 bg-amber-950/20'
                  : 'border-slate-700/80 bg-slate-950/90'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 font-mono font-bold text-white">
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

            {liveBadgeText && (
              <span
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-bold border ${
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

      {/* Pre-game When-to-Bet Timing Indicator */}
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

      {/* Streamlined 3-column comparison strip */}
      <div className="today-play-metrics">
        <div className="rounded-xl bg-slate-950/75 border border-slate-800/90 px-3 py-2 min-w-0">
          <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Sportsbook vs. Our Line</div>
          <div className="mt-0.5 text-sm font-mono font-bold text-white leading-snug break-words">
            {marketDisplay} <span className="text-slate-500">→</span>{' '}
            <span className="text-sky-300">{fairDisplay}</span>
          </div>
          <div className="text-[11px] text-slate-400 leading-snug break-words">
            {rec?.edge_points != null ? `${Math.abs(Number(rec.edge_points)).toFixed(1)}-pt cushion` : 'Fair line'} · {bookName}
          </div>
        </div>

        <div className="rounded-xl bg-slate-950/75 border border-slate-800/90 px-3 py-2 min-w-0">
          <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Win Chance &amp; Size</div>
          <div className="mt-0.5 text-sm font-mono font-bold text-emerald-300 leading-snug break-words">
            {winProb != null ? `${fmtPct(winProb, 1)} to win` : evDecimal !== null ? `+${(evDecimal * 100).toFixed(1)}% edge` : '—'}
          </div>
          <div className="text-[11px] text-indigo-200 leading-snug break-words" title={sizeInfo?.tierLabel || 'Suggested stake'}>
            Bet {sizeText}
            {evDecimal !== null ? ` · +${(evDecimal * 100).toFixed(1)}% edge` : ''}
          </div>
        </div>

        <div className="rounded-xl bg-slate-950/75 border border-slate-800/90 px-3 py-2 min-w-0">
          <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Projected Score</div>
          <div className="mt-0.5 text-sm font-mono font-bold text-sky-200 leading-snug break-words">
            {projectedScore ? projectedScore.shortText : '—'}
          </div>
          <div className="text-[11px] text-slate-400 leading-snug break-words">
            {projectedScore
              ? projectedScore.margin === 0
                ? 'Projected toss-up'
                : `${projectedScore.winner} by ~${projectedScore.margin}`
              : 'Model total projection'}
          </div>
        </div>
      </div>

      {/* Key signal tags (max 2–3 short pills, no icon clutter) */}
      {(cardSignals.length > 0 || tags.length > 0 || injImpact) && (
        <div className="flex flex-wrap items-center gap-1.5">
          {cardSignals.map((pill) => (
            <span
              key={pill.id}
              className={`inline-flex items-center px-2 py-0.5 rounded-full border text-[11px] font-semibold ${TONE_BADGES[pill.tone] || TONE_BADGES.slate}`}
            >
              {pill.label}
            </span>
          ))}
          {tags.map((rawTag) => {
            const norm = normalizeMovementTag(rawTag);
            return (
              <span
                key={rawTag}
                className={`inline-flex items-center px-2 py-0.5 rounded-full border text-[11px] font-semibold ${TONE_BADGES[norm.tone] || TONE_BADGES.slate}`}
              >
                {norm.label}
              </span>
            );
          })}
          {injImpact && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border border-amber-500/35 bg-amber-500/10 text-amber-300 text-[11px] font-semibold">
              Injury {fmtSigned(injImpact.spread_adj || 0, 1)} pts
            </span>
          )}
        </div>
      )}

      {/* Inline model comparison chart (no dropdown) */}
      {visualData && (
        <div className="rounded-xl border border-slate-800/80 bg-slate-950/45 px-3 py-2.5">
          <ModelVisualComparison
            visualData={visualData}
            projectedScore={projectedScore}
            compact
          />
        </div>
      )}

      {/* Footer actions */}
      <div className="grid grid-cols-2 sm:flex sm:items-center sm:justify-end gap-2 pt-2 border-t border-slate-800/80">
        <button
          type="button"
          onClick={() => onOpenDetails(game)}
          aria-label={`Details for ${matchupLabel}`}
          className="inline-flex items-center justify-center gap-1.5 min-h-[44px] sm:min-h-[36px] px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-100 transition cursor-pointer"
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
              book: bookName,
              units: sizeInfo?.units,
              stake: sizeInfo?.dollarStake,
            })
          }
          aria-label={`Add Bet ${pickLabel}`}
          className="inline-flex items-center justify-center gap-1.5 min-h-[44px] sm:min-h-[36px] px-3 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/40 text-xs font-bold text-emerald-300 transition cursor-pointer"
        >
          <PlusCircle size={13} aria-hidden="true" />
          <span>Add Bet</span>
        </button>
      </div>
    </article>
  );
};

export default TodayPlayCard;
