import React, { useEffect, useRef, useState } from 'react';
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
import {
  fmtTimeEt,
  fmtOdds,
  fmtSigned,
  fmtPct,
  getConfidenceMeta,
  getRecEv,
  getProjectedScore,
  getLiveGameStatus,
  getRecommendedBetSize,
  getBetTimingGuidance,
  getOutcomeOutlineClasses,
  getPlayCardWhySignals,
  getSimulatedBetPayout,
  formatTeamWithRecord,
  resolveMatchupRecords,
} from './todayHelpers';

const TIMING_STYLE = {
  BET_NOW: {
    textCls: 'text-emerald-300/90',
    Icon: Zap,
  },
  WAIT_LINEUPS: {
    textCls: 'text-amber-300/90',
    Icon: Clock,
  },
  MONITOR: {
    textCls: 'text-sky-300/90',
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
  const fromBookPrices = ['top_down_spread_edge', 'top_down_total_edge'].some(tag => rec?.movement_tags?.includes(tag));
  const winProb = fromBookPrices ? rec.win_prob : rec?.calibrated_win_prob ?? rec?.win_prob;
  const sizeInfo = getRecommendedBetSize(rec, bankroll);

  const analysisLike = context ? { context } : null;
  const projectedScore = getProjectedScore(game, analysisLike, rec);
  const liveInfo = getLiveGameStatus(game, rec, context);
  const bookName = rec?.book || 'Consensus';
  const isBetWon = liveInfo.trendVerdict === 'WON';
  const isBetLost = liveInfo.trendVerdict === 'LOST';
  const isBetPush = liveInfo.trendVerdict === 'PUSH';
  const isBetSettled = isBetWon || isBetLost || isBetPush;
  const betSurface = getOutcomeOutlineClasses(liveInfo.trendVerdict, 'bet');
  const timing = !liveInfo.isLive && !liveInfo.isFinal && !isBetSettled ? getBetTimingGuidance(rec, game, context) : null;
  const timingUi = timing ? TIMING_STYLE[timing.action] || TIMING_STYLE.BET_NOW : null;
  const liveTrendText = liveInfo.trendLabel || 'In Progress';
  const finalCoverText = liveInfo.coverText || (isBetWon ? 'Bet Won' : isBetLost ? 'Bet Lost' : isBetPush ? 'Push' : 'Final');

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

  const scoreKey = liveInfo.hasScore ? `${liveInfo.awayScore}-${liveInfo.homeScore}` : null;
  const prevScoreRef = useRef(scoreKey);
  const [scoreFlashing, setScoreFlashing] = useState(false);

  useEffect(() => {
    if (!liveInfo.isLive || !scoreKey) {
      prevScoreRef.current = scoreKey;
      return undefined;
    }
    if (prevScoreRef.current && prevScoreRef.current !== scoreKey) {
      setScoreFlashing(true);
      const t = setTimeout(() => setScoreFlashing(false), 1400);
      prevScoreRef.current = scoreKey;
      return () => clearTimeout(t);
    }
    prevScoreRef.current = scoreKey;
    return undefined;
  }, [liveInfo.isLive, scoreKey]);

  const isSettledView = isBetSettled || liveInfo.isFinal;
  const whySignals = !liveInfo.isLive && !isSettledView ? getPlayCardWhySignals(rec, context) : [];
  const simPayout = isSettledView ? getSimulatedBetPayout(rec?.price, liveInfo.trendVerdict, 10) : null;
  const liveWinPct = liveInfo.liveWinProb != null ? Math.round(liveInfo.liveWinProb * 100) : null;
  const preWinPct = winProb != null ? Math.round(Number(winProb) * 100) : null;
  const winDeltaPp = liveWinPct != null && preWinPct != null ? liveWinPct - preWinPct : null;

  return (
    <article
      className={`today-play-card h-full rounded-2xl ${isSettledView ? 'p-3.5 sm:p-4 gap-2.5' : 'p-4 sm:p-5 gap-3.5'} shadow-lg flex flex-col transition-colors ${betSurface.cardCls}`}
      aria-label={`Top play ${rank}: ${pickLabel}`}
    >
      {/* 1. Quiet Header: rank, market, status/timing chip, matchup */}
      <header className="space-y-1 min-w-0">
        <div className="flex items-center justify-between gap-2 text-xs text-slate-400">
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

          <div className="flex items-center gap-1.5 shrink-0">
            {!liveInfo.isLive && !isBetSettled && !liveInfo.isFinal && (
              isLocked ? (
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
                  className={`inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-semibold ${timingUi.textCls}`}
                >
                  <timingUi.Icon size={11} aria-hidden="true" />
                  <span>{timing.short_label || timing.label}</span>
                </span>
              ) : null
            )}

            <button
              type="button"
              onClick={() => onOpenDetails(game)}
              aria-label={`Details for ${matchupLabel}`}
              className="inline-flex items-center justify-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800/80 hover:bg-slate-700 border border-slate-700/80 text-[11px] font-semibold text-slate-200 transition cursor-pointer"
            >
              <BarChart2 size={11} aria-hidden="true" />
              <span>Details</span>
            </button>

            {!liveInfo.isLive && !isBetSettled && !liveInfo.isFinal && (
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
                className="inline-flex items-center justify-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/45 text-[11px] font-bold text-emerald-300 transition cursor-pointer"
              >
                <PlusCircle size={11} aria-hidden="true" />
                <span>Add Bet</span>
              </button>
            )}
          </div>
        </div>

        <p className="text-xs font-medium text-slate-400 leading-snug break-words">
          {matchupLabel}
        </p>
      </header>

      {/* 2. Primary Content Region */}
      <div className={`${isSettledView ? 'space-y-2.5' : 'space-y-3.5'} min-w-0`}>
        {/* Typographic Hero Bet Callout (borderless focal point) */}
        <div className="space-y-1.5 min-w-0">
          {!liveInfo.isLive && !isSettledView && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-400">
              <span className="font-semibold text-slate-300">{bookName}</span>
              {game?.start_time && (
                <>
                  <span aria-hidden="true">·</span>
                  <time dateTime={game.start_time}>{fmtTimeEt(game.start_time)} ET</time>
                </>
              )}
              {sizeInfo?.unitsLabel && (
                <>
                  <span aria-hidden="true">·</span>
                  <span className="font-semibold text-sky-300">
                    Bet {sizeInfo.unitsLabel}{sizeInfo.dollarStake ? ` ($${sizeInfo.dollarStake})` : ''}
                  </span>
                </>
              )}
              {!isLocked && (
                <>
                  <span aria-hidden="true">·</span>
                  <span className="text-slate-400">Not locked yet</span>
                </>
              )}
            </div>
          )}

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

          {whySignals.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
              {whySignals.map((sig) => (
                <span
                  key={sig}
                  className="inline-flex items-center rounded-full bg-slate-800/80 border border-slate-700/70 px-2 py-0.5 text-[11px] font-medium text-slate-300"
                >
                  {sig}
                </span>
              ))}
            </div>
          )}

          {!liveInfo.isLive && !liveInfo.isFinal && !isBetSettled && isLocked && effLiveQuote && (
            <div
              className={`mt-1.5 rounded-lg border px-2.5 py-1.5 flex items-start gap-2 text-xs font-medium leading-snug ${
                effLiveQuote.status === 'MOVED_PAST'
                  ? 'bg-rose-500/15 border-rose-400/35 text-rose-200'
                  : effLiveQuote.status === 'MOVED_SLIGHT'
                    ? 'bg-amber-500/12 border-amber-400/30 text-amber-200'
                    : effLiveQuote.status === 'BETTER'
                      ? 'bg-emerald-500/15 border-emerald-400/35 text-emerald-200'
                      : 'bg-emerald-500/10 border-emerald-500/25 text-emerald-200'
              }`}
            >
              {effLiveQuote.status === 'MOVED_PAST' || effLiveQuote.status === 'MOVED_SLIGHT' ? (
                <AlertTriangle size={14} className="shrink-0 mt-0.5" aria-hidden="true" />
              ) : (
                <CheckCircle2 size={14} className="shrink-0 mt-0.5" aria-hidden="true" />
              )}
              <span>
                {effLiveQuote.status === 'MOVED_PAST'
                  ? `Line moved — skip if you missed ${lockedLineDisplay || fmtOdds(rec?.price)} (now ${liveLineDisplay ? `${liveLineDisplay} ` : ''}${fmtOdds(effLiveQuote.price)})`
                  : effLiveQuote.status === 'MOVED_SLIGHT'
                    ? `Line shifted slightly to ${liveLineDisplay ? `${liveLineDisplay} ` : ''}${fmtOdds(effLiveQuote.price)}`
                    : effLiveQuote.status === 'BETTER'
                      ? `Better line available now (${liveLineDisplay ? `${liveLineDisplay} ` : ''}${fmtOdds(effLiveQuote.price)})`
                      : `Still available (${liveLineDisplay ? `${liveLineDisplay} ` : ''}${fmtOdds(effLiveQuote.price)})`}
              </span>
            </div>
          )}
        </div>

        {/* State-specific lower card body: Settled Panel | Live Panel | Pre-Game Metrics */}
        {isSettledView ? (
          <div
            className={`rounded-xl border px-3.5 py-2.5 space-y-2 text-xs ${
              isBetWon
                ? 'border-emerald-500/45 bg-emerald-950/30'
                : isBetLost
                  ? 'border-rose-500/45 bg-rose-950/30'
                  : 'border-slate-700/80 bg-slate-950/90'
            }`}
          >
            {liveInfo.hasScore && (
              <div className="flex flex-wrap items-center justify-between gap-2 font-mono font-bold text-white">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[10px] uppercase tracking-wider font-sans text-slate-400">
                    {liveInfo.isFirstHalfBet && liveInfo.homeScore1H != null && liveInfo.awayScore1H != null
                      ? '1H Final'
                      : 'Final'}
                  </span>
                  <span className="text-sm font-extrabold">
                    {liveInfo.isFirstHalfBet && liveInfo.homeScore1H != null && liveInfo.awayScore1H != null
                      ? `${game?.away_team} ${liveInfo.awayScore1H} – ${game?.home_team} ${liveInfo.homeScore1H}`
                      : `${game?.away_team} ${liveInfo.awayScore} – ${game?.home_team} ${liveInfo.homeScore}`}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-sans font-bold border ${
                      isBetWon
                        ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                        : isBetLost
                          ? 'bg-rose-500/20 border-rose-400/50 text-rose-200'
                          : 'bg-slate-800 border-slate-700 text-slate-200'
                    }`}
                  >
                    <span>{finalCoverText}</span>
                  </span>
                  {isBetSettled && liveInfo.isFirstHalfBet && liveInfo.isLive && (
                    <span className="px-1.5 py-0.5 rounded bg-slate-800/90 border border-slate-700 text-[10px] font-sans font-semibold text-slate-300">
                      Game Live: {liveInfo.awayScore}–{liveInfo.homeScore} ({liveInfo.periodLabel})
                    </span>
                  )}
                </div>
              </div>
            )}

            <div className={`today-play-metrics ${liveInfo.hasScore ? 'border-t border-white/10 pt-2' : ''}`}>
              <div className="today-play-metric min-w-0">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Sim P/L ($10)
                </div>
                <div
                  className={`mt-0.5 text-sm font-mono font-bold leading-snug ${
                    simPayout != null && simPayout > 0
                      ? 'text-emerald-300'
                      : simPayout != null && simPayout < 0
                        ? 'text-rose-300'
                        : 'text-slate-200'
                  }`}
                >
                  {simPayout != null
                    ? `${simPayout > 0 ? '+' : simPayout < 0 ? '−' : ''}$${Math.abs(simPayout).toFixed(2)}`
                    : '—'}
                </div>
                <div className="text-[11px] text-slate-400 leading-snug">
                  {rec?.price != null ? `Odds ${fmtOdds(rec.price)}` : '1u base'}
                </div>
              </div>

              <div className="today-play-metric min-w-0">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Our line
                </div>
                <div className="mt-0.5 text-sm font-mono font-bold text-slate-200 leading-snug">
                  {fairDisplay}
                </div>
                <div className="text-[11px] text-slate-400 leading-snug">
                  {lockedLineDisplay ? `Took ${lockedLineDisplay}` : evDecimal != null ? `${fmtSigned(evDecimal * 100, 1)}% edge` : '—'}
                </div>
              </div>

              <div className="today-play-metric min-w-0">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  {betType === 'TOTAL' || betType === 'TOTAL_1H' ? 'Final Total' : 'Final Margin'}
                </div>
                {(() => {
                  const use1H = liveInfo.isFirstHalfBet && liveInfo.homeScore1H != null && liveInfo.awayScore1H != null;
                  const fAway = use1H ? liveInfo.awayScore1H : liveInfo.awayScore;
                  const fHome = use1H ? liveInfo.homeScore1H : liveInfo.homeScore;
                  if (!liveInfo.hasScore || fAway == null || fHome == null) {
                    return <div className="mt-0.5 text-sm font-mono font-bold text-slate-200">—</div>;
                  }
                  const diff = fHome - fAway;
                  const winTeam = diff > 0 ? game?.home_team : game?.away_team;
                  return (
                    <>
                      <div className="mt-0.5 text-sm font-mono font-bold text-slate-100 leading-snug">
                        {betType === 'TOTAL' || betType === 'TOTAL_1H'
                          ? `${fAway + fHome} pts`
                          : diff === 0
                            ? 'Tied'
                            : `${Math.abs(diff)} pts`}
                      </div>
                      <div className="text-[11px] text-slate-400 leading-snug break-words">
                        {betType === 'TOTAL' || betType === 'TOTAL_1H'
                          ? `${fAway}–${fHome}`
                          : diff === 0
                            ? `${fAway}–${fHome}`
                            : `${winTeam} won`}
                      </div>
                    </>
                  );
                })()}
              </div>
            </div>
          </div>
        ) : liveInfo.isLive ? (
          <div
            className={`rounded-xl border px-3.5 py-3 space-y-2.5 text-xs ${
              liveInfo.coverTone === 'win'
                ? 'border-emerald-500/45 bg-emerald-950/30'
                : liveInfo.coverTone === 'loss'
                  ? 'border-rose-500/45 bg-rose-950/30'
                  : liveInfo.coverTone === 'tossup'
                    ? 'border-amber-500/40 bg-amber-950/20'
                    : 'border-slate-700/80 bg-slate-950/90'
            }`}
          >
            {!liveInfo.hasScore ? (
              <div className="text-[11px] text-slate-300 font-medium">Waiting for live score…</div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span
                    className={`font-mono text-sm sm:text-base font-extrabold text-white transition-colors ${
                      scoreFlashing ? 'score-flash px-1.5 -mx-1.5' : ''
                    }`}
                  >
                    {`${game?.away_team} ${liveInfo.awayScore} – ${game?.home_team} ${liveInfo.homeScore}`}
                  </span>
                  <span
                    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-sans font-bold border ${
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
                      <TrendingUp size={10} aria-hidden="true" />
                    ) : liveInfo.coverTone === 'loss' ? (
                      <TrendingDown size={10} aria-hidden="true" />
                    ) : (
                      <Activity size={10} aria-hidden="true" />
                    )}
                    <span>{liveTrendText}</span>
                  </span>
                </div>

                <div
                  className="relative w-full h-1.5 rounded-full bg-slate-800 overflow-hidden"
                  role="progressbar"
                  aria-label="Live game progress"
                  aria-valuenow={liveInfo.progressPct || 0}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  {!liveInfo.isFirstHalfBet && (
                    <span
                      aria-hidden="true"
                      className="absolute top-0 bottom-0 left-1/2 w-px bg-slate-500/80 z-10"
                      title="Halftime"
                    />
                  )}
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

                <div className="today-play-metrics border-t border-white/10 pt-2.5">
                  <div className="today-play-metric min-w-0">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                      Live Win %
                    </div>
                    <div
                      className={`mt-0.5 text-sm font-mono font-bold leading-snug ${
                        liveInfo.coverTone === 'win'
                          ? 'text-emerald-300'
                          : liveInfo.coverTone === 'loss'
                            ? 'text-rose-300'
                            : 'text-amber-300'
                      }`}
                    >
                      {liveWinPct != null ? `${liveWinPct}%` : '—'}
                    </div>
                    <div className="text-[11px] text-slate-400 leading-snug">
                      {winDeltaPp != null
                        ? `${winDeltaPp > 0 ? '↑ +' : winDeltaPp < 0 ? '↓ −' : ''}${Math.abs(winDeltaPp)}% vs pre-tip`
                        : 'In progress'}
                    </div>
                    {liveWinPct != null && (
                      <div
                        className="relative w-full h-1 rounded-full bg-slate-800 overflow-hidden mt-1"
                        aria-hidden="true"
                      >
                        <span className="absolute top-0 bottom-0 left-1/2 w-px bg-slate-500/80 z-10" />
                        <div
                          className={`h-full transition-all ${
                            liveInfo.coverTone === 'win'
                              ? 'bg-emerald-400'
                              : liveInfo.coverTone === 'loss'
                                ? 'bg-rose-400'
                                : 'bg-amber-400'
                          }`}
                          style={{ width: `${Math.min(99, Math.max(2, liveWinPct))}%` }}
                        />
                      </div>
                    )}
                  </div>

                  <div className="today-play-metric min-w-0">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                      Cover Pace
                    </div>
                    <div
                      className={`mt-0.5 text-sm font-mono font-bold leading-snug ${
                        liveInfo.projectedBetMargin != null && liveInfo.projectedBetMargin > 0
                          ? 'text-emerald-300'
                          : liveInfo.projectedBetMargin != null && liveInfo.projectedBetMargin < 0
                            ? 'text-rose-300'
                            : 'text-slate-100'
                      }`}
                    >
                      {liveInfo.projectedBetMargin != null ? `${fmtSigned(liveInfo.projectedBetMargin, 1)} pts` : '—'}
                    </div>
                    <div className="text-[11px] text-slate-400 leading-snug">
                      {liveInfo.pointsPerMinute != null ? `${liveInfo.pointsPerMinute.toFixed(1)} pts/min` : 'On pace'}
                    </div>
                  </div>

                  <div className="today-play-metric min-w-0">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                      {liveInfo.isFirstHalfBet ? 'Proj. 1H' : 'Proj. Finish'}
                    </div>
                    <div className="mt-0.5 text-sm font-mono font-bold text-slate-100 leading-snug">
                      {liveInfo.liveProjAwayScore != null && liveInfo.liveProjHomeScore != null
                        ? `${liveInfo.liveProjAwayScore}–${liveInfo.liveProjHomeScore}`
                        : projectedScore
                          ? projectedScore.shortText
                          : '—'}
                    </div>
                    <div className="text-[11px] text-slate-400 leading-snug break-words">
                      {(() => {
                        if (betType === 'TOTAL' || betType === 'TOTAL_1H') {
                          return liveInfo.liveProjTotal != null ? `Total ~${Math.round(liveInfo.liveProjTotal)}` : 'Pace';
                        }
                        if (liveInfo.liveProjAwayScore != null && liveInfo.liveProjHomeScore != null) {
                          const pd = liveInfo.liveProjHomeScore - liveInfo.liveProjAwayScore;
                          if (pd === 0) return 'Toss-up';
                          const pWin = pd > 0 ? game?.home_team : game?.away_team;
                          return `${pWin} by ~${Math.abs(pd)}`;
                        }
                        return 'Live pace';
                      })()}
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        ) : (
          <div className="today-play-metrics border-t border-slate-800/80 pt-2.5">
            <div className="today-play-metric min-w-0">
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                {isMoneyline ? 'Book implied' : 'Our line'}
              </div>
              <div className="mt-0.5 text-sm font-mono font-bold text-sky-300 leading-snug">
                {isMoneyline
                  ? (() => {
                      const pNum = Number(rec?.price);
                      if (!Number.isFinite(pNum) || pNum === 0) return '—';
                      const imp = pNum < 0 ? Math.abs(pNum) / (Math.abs(pNum) + 100) : 100 / (pNum + 100);
                      return fmtPct(imp, 1);
                    })()
                  : fairDisplay}
              </div>
              <div className="text-[11px] text-emerald-400/90 leading-snug">
                {isMoneyline
                  ? (rec?.price != null ? `Odds ${fmtOdds(rec.price)}` : '—')
                  : (rec?.edge_points != null && `${fmtSigned(rec.edge_points, 1)} pts better`)}
              </div>
            </div>

            <div className="today-play-metric min-w-0">
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                Win chance
              </div>
              <div className="mt-0.5 text-sm font-mono font-bold text-emerald-300 leading-snug">
                {winProb != null ? fmtPct(winProb, 1) : '—'}
              </div>
              <div className="text-[11px] text-slate-400 leading-snug">
                {evDecimal !== null && `${fmtSigned(evDecimal * 100, 1)}% edge`}
              </div>
            </div>

            <div className="today-play-metric min-w-0">
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                Projected score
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
        )}
      </div>
    </article>
  );
};

export default TodayPlayCard;
