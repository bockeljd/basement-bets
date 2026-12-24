import { useEffect, useRef, useState } from 'react';
import {
  X,
  PlusCircle,
  Loader2,
  AlertTriangle,
  CheckCircle2,
  TrendingUp,
  TrendingDown,
  Activity,
  Users,
  RefreshCw,
} from 'lucide-react';
import api from '../../api/axios';
import ModelVisualComparison from './ModelVisualComparison';
import {
  fmtTimeEt,
  fmtOdds,
  fmtPct,
  fmtSigned,
  getBetTimingGuidance,
  getConfidenceMeta,
  getRecEv,
  safeReasonText,
  getProjectedScore,
  buildVisualModelData,
  getLiveGameStatus,
  getModelSignalData,
  getRecommendedBetSize,
  getOutcomeOutlineClasses,
  formatTeamWithRecord,
  resolveMatchupRecords,
} from './todayHelpers';

const TodayMatchupModal = ({
  game,
  analysisResult,
  correlationResult: _correlationResult,
  matchupProfile,
  cachedMeta = null,
  bankroll = null,
  isAnalyzing,
  isRefreshingLive = false,
  onClose,
  onAddBet,
  onAnalysisUpdated,
}) => {
  const dialogRef = useRef(null);
  const [ref1, setRef1] = useState('');
  const [ref2, setRef2] = useState('');
  const [ref3, setRef3] = useState('');
  const [refsSaving, setRefsSaving] = useState(false);
  const [refsMessage, setRefsMessage] = useState(null);
  const [outPlayers, setOutPlayers] = useState({});
  const [modalTab, setModalTab] = useState('overview'); // 'overview' | 'stats' | 'lineup'

  useEffect(() => {
    setOutPlayers({});
    setModalTab('overview');
  }, [game?.id]);

  const togglePlayerOut = (side, name) => {
    const key = `${side}:${name}`;
    setOutPlayers((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (game) {
      if (!dialog.open && typeof dialog.showModal === 'function') {
        dialog.showModal();
      }
      setRefsMessage(null);
    } else if (dialog.open) {
      dialog.close();
    }
  }, [game]);

  useEffect(() => {
    const refs = analysisResult?.referees?.crew || analysisResult?.recommendations?.[0]?.signals?.referees?.crew;
    if (Array.isArray(refs) && refs.length > 0) {
      setRef1(refs[0] || '');
      setRef2(refs[1] || '');
      setRef3(refs[2] || '');
    } else {
      setRef1('');
      setRef2('');
      setRef3('');
    }
  }, [analysisResult]);

  // Native backdrop pointer-position test (never event.target check)
  const handleBackdropClick = (event) => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside =
      rect.left <= event.clientX &&
      event.clientX <= rect.right &&
      rect.top <= event.clientY &&
      event.clientY <= rect.bottom;
    if (!inside) {
      onClose?.();
    }
  };

  const handleSaveRefs = async (e) => {
    e.preventDefault();
    if (!game?.id) return;
    setRefsSaving(true);
    setRefsMessage(null);
    try {
      await api.post('/api/ncaam/referees', {
        event_id: game.id,
        referee_1: ref1.trim() || null,
        referee_2: ref2.trim() || null,
        referee_3: ref3.trim() || null,
      });
      const res = await api.post('/api/ncaam/analyze', { event_id: game.id });
      onAnalysisUpdated?.(res.data);
      setRefsMessage({ type: 'ok', text: 'Referee crew saved and matchup re-analyzed.' });
    } catch (err) {
      setRefsMessage({
        type: 'err',
        text: err?.response?.data?.detail || err?.message || 'Failed to save referees.',
      });
    } finally {
      setRefsSaving(false);
    }
  };

  const topRec = (analysisResult?.recommendations || [])[0] || null;
  const conf = getConfidenceMeta(topRec);
  const topEv = getRecEv(topRec);
  const sizeInfo = getRecommendedBetSize(topRec, bankroll);
  const sig = topRec?.signals || analysisResult?.signals || {};
  const dbg = analysisResult?.debug || {};
  const torvikStats = analysisResult?.torvik_team_stats || {};
  const homeStats = torvikStats.home || matchupProfile?.home_torvik || {};
  const awayStats = torvikStats.away || matchupProfile?.away_torvik || {};
  const netSig = sig.ncaa_net || {};
  const awayNet = netSig.away || matchupProfile?.away_net || null;
  const homeNet = netSig.home || matchupProfile?.home_net || null;
  const showNetCard = Boolean(awayNet?.rank || homeNet?.rank);
  const injImpact =
    sig.injuries_impact ||
    dbg.injuries_impact ||
    null;
  const rawInjuries = sig.injuries || analysisResult?.injuries || [];
  const splits = sig.public_splits || analysisResult?.action_splits || null;
  const projectedScore = getProjectedScore(game, analysisResult, topRec);
  const visualData = buildVisualModelData(topRec, game, analysisResult);
  const effectiveContext = analysisResult?.context || cachedMeta?.context || null;
  const { awayRecord, homeRecord } = resolveMatchupRecords(game, matchupProfile, effectiveContext);
  const awayLabelWithRecord = formatTeamWithRecord(game?.away_team, awayRecord);
  const homeLabelWithRecord = formatTeamWithRecord(game?.home_team, homeRecord);
  const isOfficialBet = Boolean(topRec || (cachedMeta?.isActionable && cachedMeta?.rec));
  const liveTargetPick = topRec || cachedMeta?.rec || effectiveContext?.closest_lean || null;
  const liveInfo = getLiveGameStatus(game, liveTargetPick, effectiveContext);
  const modalSurface = getOutcomeOutlineClasses(liveInfo.trendVerdict, isOfficialBet ? 'bet' : 'lean');
  const modalBorderCls = modalSurface.outcome ? modalSurface.borderCls : 'border border-slate-700/80';
  const modalHeaderBgCls =
    modalSurface.outcome === 'WON'
      ? 'bg-emerald-950/45 border-emerald-500/35'
      : modalSurface.outcome === 'LOST'
        ? 'bg-rose-950/45 border-rose-500/35'
        : modalSurface.outcome === 'PUSH'
          ? 'bg-slate-900/90 border-slate-600/60'
          : 'bg-slate-950/90 border-slate-800';
  const modelSignals = getModelSignalData(topRec, analysisResult?.context, dbg, game);
  const fmtStat = (v) => (v != null && Number.isFinite(Number(v)) ? Number(v).toFixed(1) : '—');
  const topBetType = String(topRec?.bet_type || topRec?.market_type || '').toUpperCase();
  const topIsMoneyline = topBetType === 'ML' || topBetType === 'MONEYLINE' || topBetType === 'H2H';
  const topIsTotal = topBetType === 'TOTAL' || topBetType === 'TOTAL_1H';
  const fromBookPrices = ['top_down_spread_edge', 'top_down_total_edge'].some((t) =>
    topRec?.movement_tags?.includes(t)
  );
  const topWinProb = topRec
    ? fromBookPrices
      ? topRec.win_prob
      : topRec.calibrated_win_prob ?? topRec.win_prob
    : null;
  const topTiming =
    topRec && !liveInfo.isLive && !liveInfo.isFinal ? getBetTimingGuidance(topRec, game, effectiveContext) : null;

  const whyBetReasons = [];
  if (topRec) {
    const rawTags = [...(topRec.movement_tags || []), ...(topRec.sanity_reasons || [])]
      .map((t) => String(t || '').trim().toLowerCase())
      .filter(Boolean);
    const bookName = topRec.book || 'the sportsbook';

    if (
      rawTags.includes('top_down_spread_edge') ||
      rawTags.includes('sharp_price_edge') ||
      rawTags.includes('lagging_book_edge')
    ) {
      whyBetReasons.push({
        id: 'sharp_price',
        tone: 'emerald',
        title: 'Better price than sharp sportsbooks',
        text: `${bookName} is offering a better line than sharper sportsbooks where pro bettors set the market.`,
      });
    }

    const ep = topRec.edge_points != null ? Number(topRec.edge_points) : null;
    if (!topIsMoneyline && ep != null && Number.isFinite(ep) && Math.abs(ep) > 0) {
      const fairLbl =
        topRec.fair_line != null
          ? topIsTotal
            ? Number(topRec.fair_line).toFixed(1)
            : fmtSigned(topRec.fair_line, 1)
          : null;
      const mktLbl =
        topRec.market_line != null
          ? topIsTotal
            ? Number(topRec.market_line).toFixed(1)
            : fmtSigned(topRec.market_line, 1)
          : null;
      whyBetReasons.push({
        id: 'line_gap',
        tone: 'emerald',
        title: 'Line advantage',
        text:
          fairLbl && mktLbl
            ? `Our projected line is ${fairLbl} vs. ${bookName}’s ${mktLbl} — a ${Math.abs(ep).toFixed(1)}-point advantage${
                projectedScore ? ` (projected score: ${projectedScore.text})` : ''
              }.`
            : `Our model sees a ${Math.abs(ep).toFixed(1)}-point advantage over the book line${
                projectedScore ? ` (projected score: ${projectedScore.text})` : ''
              }.`,
      });
    }

    if (rawTags.includes('sharp_backing')) {
      whyBetReasons.push({
        id: 'sharp_backing',
        tone: 'emerald',
        title: 'Big money backing',
        text: 'A higher share of total dollars than ticket count is backing this side.',
      });
    }

    if (rawTags.includes('rlm_confirmed')) {
      whyBetReasons.push({
        id: 'rlm_confirmed',
        tone: 'emerald',
        title: 'Line moving our way',
        text: 'The line has moved in favor of this pick even with public bets on the other side.',
      });
    }

    if (modelSignals.convCount >= 2) {
      whyBetReasons.push({
        id: 'consensus',
        tone: 'indigo',
        title: 'Rating systems agree',
        text: `${modelSignals.convCount} independent college basketball rating systems back this side.`,
      });
    }

    if (topIsTotal && modelSignals.totalMove) {
      whyBetReasons.push({
        id: 'line_move',
        tone: 'sky',
        title: 'Line movement',
        text: `The game total moved from ${modelSignals.totalMove.text}.`,
      });
    } else if (!topIsTotal && !topIsMoneyline && modelSignals.spreadMove) {
      whyBetReasons.push({
        id: 'line_move',
        tone: 'sky',
        title: 'Line movement',
        text: `The point spread moved from ${modelSignals.spreadMove.text}.`,
      });
    }

    const impactPlayers = injImpact?.impact_players || rawInjuries || [];
    if (impactPlayers.length > 0 || (injImpact && (injImpact.spread_adj || injImpact.total_adj))) {
      const playerList = impactPlayers
        .slice(0, 3)
        .map((p) => `${p.player} (${p.status})`)
        .join(', ');
      whyBetReasons.push({
        id: 'injuries',
        tone: 'amber',
        title: 'Injuries factored in',
        text: playerList
          ? `Includes current injury updates (${playerList}).`
          : `Model line is adjusted for current team injuries (${fmtSigned(injImpact.spread_adj || 0, 1)} pts spread).`,
      });
    }

    if (conf.tier === 'SMART_RISK') {
      whyBetReasons.push({
        id: 'smart_risk',
        tone: 'amber',
        title: 'Higher-risk play',
        text: 'Higher-variance spot — a smaller 0.5u bet is recommended.',
      });
    }

    if (modelSignals.blowoutSigmaAdd) {
      whyBetReasons.push({
        id: 'blowout',
        tone: 'amber',
        title: 'Watch out',
        text: 'Larger spread games can have bigger late score swings.',
      });
    }

    if (
      rawTags.includes('contra_sharp_money') ||
      rawTags.includes('contra_sharp_line') ||
      rawTags.some((t) => t.startsWith('reverse_steam='))
    ) {
      whyBetReasons.push({
        id: 'contra_sharp',
        tone: 'rose',
        title: 'Caution',
        text: 'Sharp money or recent line movement is leaning the other way.',
      });
    }

    if (whyBetReasons.length === 0) {
      whyBetReasons.push({
        id: 'edge_fallback',
        tone: 'emerald',
        title: 'Positive value vs. odds',
        text: `Estimated win chance (${fmtPct(topWinProb, 1)}) beats what ${bookName}’s ${fmtOdds(
          topRec.price
        )} odds require (+${Number((topEv || 0) * 100).toFixed(1)}% edge).`,
      });
    }
  }
  const rotationHome = analysisResult?.rotation_players?.home || [];
  const rotationAway = analysisResult?.rotation_players?.away || [];
  const ffDetail = analysisResult?.kenpom_data?.four_factors_detail || null;
  const homeOutPts = rotationHome.reduce(
    (acc, p) => acc + (outPlayers[`home:${p.name}`] ? Number(p.est_impact_pts || 0) : 0),
    0
  );
  const awayOutPts = rotationAway.reduce(
    (acc, p) => acc + (outPlayers[`away:${p.name}`] ? Number(p.est_impact_pts || 0) : 0),
    0
  );
  // Positive netOutShift hurts home (moves home spread higher / less negative); negative hurts away
  const netOutShiftHome = Number((homeOutPts - awayOutPts).toFixed(1));
  const baseFairHome =
    dbg.mu_spread_final ?? dbg.mu_spread_power ?? effectiveContext?.fair_spread_home ?? null;
  const adjustedFairHome =
    baseFairHome != null && Number.isFinite(Number(baseFairHome))
      ? Number((Number(baseFairHome) + netOutShiftHome).toFixed(1))
      : null;

  return (
    <dialog
      ref={dialogRef}
      closedby="any"
      aria-labelledby="matchup-dialog-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose?.();
      }}
      onClick={handleBackdropClick}
      className={`today-modal w-[94dvw] bg-slate-900 text-slate-100 rounded-2xl shadow-2xl p-0 overflow-hidden m-auto ${modalBorderCls}`}
    >
      {game && (
        <div className="flex flex-col min-h-0 max-h-[90dvh]">
          {/* Header */}
          <div className={`flex items-start justify-between gap-4 px-5 py-4 border-b shrink-0 ${modalHeaderBgCls}`}>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                <span className="px-2 py-0.5 rounded bg-indigo-500/20 border border-indigo-400/30 text-indigo-300 font-bold uppercase">
                  {game.sport || 'NCAAM'}
                </span>
                {liveInfo.isLive ? (
                  <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-rose-500/20 border border-rose-500/45 text-rose-200 font-bold text-[11px]">
                    <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                    LIVE {liveInfo.statusDetail ? `· ${liveInfo.statusDetail}` : ''}
                  </span>
                ) : liveInfo.isFinal ? (
                  <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-200 font-bold text-[11px]">
                    FINAL
                  </span>
                ) : (
                  <time dateTime={game.start_time || ''}>{fmtTimeEt(game.start_time)} ET</time>
                )}
                {liveInfo.hasScore && (
                  <span className="font-mono font-bold text-white">
                    {game.away_team} {liveInfo.awayScore} – {game.home_team} {liveInfo.homeScore}
                  </span>
                )}
                {(liveInfo.trendLabel || liveInfo.coverText) && (
                  <span
                    className={`px-2 py-0.5 rounded-full text-[11px] font-bold border ${
                      liveInfo.coverTone === 'win'
                        ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                        : liveInfo.coverTone === 'loss'
                          ? 'bg-rose-500/15 border-rose-500/40 text-rose-300'
                          : liveInfo.coverTone === 'tossup'
                            ? 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                            : 'bg-slate-800 border-slate-700 text-slate-200'
                    }`}
                  >
                    {liveInfo.trendLabel
                      ? `${liveInfo.trendLabel}${liveInfo.liveWinProb != null ? ` (${fmtPct(liveInfo.liveWinProb, 0)})` : ''}`
                      : liveInfo.coverText}
                  </span>
                )}
              </div>
              <h2 id="matchup-dialog-title" className="mt-1 text-lg sm:text-xl font-bold text-white truncate">
                {awayLabelWithRecord} {(game?.neutral_site || analysisResult?.neutral_site) ? 'vs' : '@'} {homeLabelWithRecord}
              </h2>
              {Boolean(game?.neutral_site || analysisResult?.neutral_site || game?.venue || analysisResult?.venue) && (
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-400">
                  {Boolean(game?.neutral_site || analysisResult?.neutral_site) && (
                    <span className="px-2 py-0.5 rounded-full bg-sky-500/15 border border-sky-400/35 text-sky-200 font-semibold text-[11px]">
                      Neutral Court (No Home-Court Edge)
                    </span>
                  )}
                  {(game?.venue || analysisResult?.venue) && (
                    <span>
                      {[
                        game?.venue || analysisResult?.venue,
                        game?.venue_city || analysisResult?.venue_city,
                        game?.venue_state || analysisResult?.venue_state,
                      ]
                        .filter(Boolean)
                        .join(', ')}
                    </span>
                  )}
                </div>
              )}
            </div>

            <form method="dialog">
              <button
                type="submit"
                onClick={onClose}
                aria-label="Close matchup details"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-200 cursor-pointer"
              >
                <X size={14} aria-hidden="true" />
                <span>Close</span>
              </button>
            </form>
          </div>

          {/* Scrollable Body */}
          <div className="p-5 overflow-y-auto space-y-5 text-sm">
            {/* 0. Live In-Game Bet Trend & Pace Tracker (always visible immediately when score exists) */}
            {liveInfo.hasScore && (
              <section
                className={`rounded-xl border p-4 space-y-3 ${
                  liveInfo.coverTone === 'win'
                    ? 'border-emerald-500/40 bg-emerald-950/20'
                    : liveInfo.coverTone === 'loss'
                      ? 'border-rose-500/40 bg-rose-950/20'
                      : liveInfo.coverTone === 'tossup'
                        ? 'border-amber-500/40 bg-amber-950/20'
                        : 'border-slate-700/80 bg-slate-950/75'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-[10px] font-bold uppercase tracking-widest text-slate-400">
                      {liveInfo.isFinal ? 'Final Score & Result' : 'Live Score & Bet Trend'}
                    </span>
                    <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[11px] font-mono text-slate-200">
                      {liveInfo.periodLabel} · {liveInfo.progressPct}% played
                    </span>
                  </div>

                  {liveInfo.trendLabel && (
                    <span
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-bold ${
                        liveInfo.coverTone === 'win'
                          ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                          : liveInfo.coverTone === 'loss'
                            ? 'bg-rose-500/15 border-rose-500/40 text-rose-300'
                            : liveInfo.coverTone === 'tossup'
                              ? 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                              : 'bg-slate-800 border-slate-700 text-slate-200'
                      }`}
                    >
                      {liveInfo.coverTone === 'win' ? (
                        <TrendingUp size={13} aria-hidden="true" />
                      ) : liveInfo.coverTone === 'loss' ? (
                        <TrendingDown size={13} aria-hidden="true" />
                      ) : (
                        <Activity size={13} aria-hidden="true" />
                      )}
                      <span>
                        {liveInfo.trendLabel}
                        {liveInfo.liveWinProb != null ? ` (${fmtPct(liveInfo.liveWinProb, 0)} Live Win Chance)` : ''}
                      </span>
                    </span>
                  )}
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-xs">
                  <div className="rounded-lg bg-slate-900/90 border border-slate-800 px-3 py-2">
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-bold">
                      Current Score
                    </div>
                    <div className="mt-0.5 font-mono font-bold text-white text-sm">
                      {game.away_team} {liveInfo.awayScore} – {game.home_team} {liveInfo.homeScore}
                    </div>
                    <div className="text-[11px] text-slate-400">
                      {liveInfo.pointsPerMinute != null
                        ? `${liveInfo.pointsPerMinute.toFixed(1)} pts/min (${liveInfo.awayScore + liveInfo.homeScore} total)`
                        : `${liveInfo.awayScore + liveInfo.homeScore} combined pts`}
                    </div>
                  </div>

                  <div className="rounded-lg bg-slate-900/90 border border-slate-800 px-3 py-2">
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-bold">
                      Live Projected Final
                    </div>
                    <div className="mt-0.5 font-mono font-bold text-sky-200 text-sm">
                      {liveInfo.liveProjAwayScore != null && liveInfo.liveProjHomeScore != null
                        ? `${game.away_team} ${liveInfo.liveProjAwayScore} – ${game.home_team} ${liveInfo.liveProjHomeScore}`
                        : '—'}
                    </div>
                    <div className="text-[11px] text-slate-400">
                      {liveInfo.liveProjTotal != null ? `Pace ~${liveInfo.liveProjTotal.toFixed(1)} total pts` : ''}
                    </div>
                  </div>

                  <div className="rounded-lg bg-slate-900/90 border border-slate-800 px-3 py-2">
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-bold">
                      Projected vs. Bet Line
                    </div>
                    <div
                      className={`mt-0.5 font-mono font-bold text-sm ${
                        liveInfo.coverTone === 'win'
                          ? 'text-emerald-300'
                          : liveInfo.coverTone === 'loss'
                            ? 'text-rose-300'
                            : liveInfo.coverTone === 'tossup'
                              ? 'text-amber-200'
                              : 'text-slate-200'
                      }`}
                    >
                      {liveInfo.projectedBetMargin != null
                        ? `${fmtSigned(liveInfo.projectedBetMargin, 1)} pts cushion`
                        : liveTargetPick?.selection || liveInfo.trendLabel || 'Track live margin'}
                    </div>
                    <div className="text-[11px] text-slate-400 truncate">
                      {liveTargetPick?.selection || `${game.away_team} @ ${game.home_team}`}
                    </div>
                  </div>
                </div>

                {liveInfo.trendDetail && (
                  <p className="text-xs text-slate-200 leading-relaxed">{liveInfo.trendDetail}</p>
                )}
              </section>
            )}

            {isAnalyzing ? (
              <div className="py-14 flex flex-col items-center justify-center gap-3 text-slate-300">
                <Loader2 size={28} className="animate-spin text-indigo-400" aria-hidden="true" />
                <p className="text-sm font-medium">Running multi-source matchup analysis...</p>
                <p className="text-xs text-slate-500">Combining sportsbook lines, BartTorvik, Haslametrics, KenPom, injuries &amp; betting splits.</p>
              </div>
            ) : !analysisResult ? (
              <div className="rounded-xl border border-rose-500/30 bg-rose-950/30 p-4 text-xs text-rose-200">
                Could not load live matchup analysis for this game.
              </div>
            ) : (
              <>
                {/* Clean visual tab bar inside Details modal (replaces long scroll & dropdowns) */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                  <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Matchup details sections">
                    {[
                      { id: 'overview', label: topRec ? 'Why This Bet' : 'Why We Passed' },
                      { id: 'stats', label: 'Team Stats' },
                      { id: 'lineup', label: 'Injuries & Lineups' },
                    ].map((tab) => {
                      const active = modalTab === tab.id;
                      return (
                        <button
                          key={tab.id}
                          type="button"
                          role="tab"
                          aria-selected={active}
                          onClick={() => setModalTab(tab.id)}
                          className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-colors cursor-pointer ${
                            active
                              ? 'bg-indigo-600 text-white'
                              : 'bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800'
                          }`}
                        >
                          {tab.label}
                        </button>
                      );
                    })}
                  </div>
                  {isRefreshingLive && analysisResult?._fromCache && (
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-indigo-500/15 border border-indigo-400/30 text-[11px] font-medium text-indigo-200">
                      <Loader2 size={11} className="animate-spin" aria-hidden="true" />
                      <span>Refreshing live stats…</span>
                    </span>
                  )}
                </div>

                {/* 1. Primary Recommendation / Pass Status (Overview) */}
                {modalTab === 'overview' && (topRec ? (
                  <section className="rounded-xl border border-indigo-500/35 bg-gradient-to-br from-indigo-950/45 to-slate-950 p-4 space-y-3">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-[10px] font-bold uppercase tracking-widest text-indigo-300">
                            Recommended Bet
                          </span>
                          {conf.tier === 'SMART_RISK' && (
                            <span className="px-2 py-0.5 rounded-full bg-indigo-500/15 border border-indigo-400/35 text-[10px] font-semibold text-indigo-200">
                              Higher risk
                            </span>
                          )}
                        </div>
                        <h3 className="text-lg font-extrabold text-white">
                          {topRec.selection || topRec.pick}{' '}
                          <span className="font-mono text-emerald-300 text-base">({fmtOdds(topRec.price)})</span>
                        </h3>
                        <p className="text-xs text-slate-300">
                          {topRec.book || 'Consensus'} ·{' '}
                          <strong className="text-emerald-300">{fmtPct(topWinProb, 1)} win chance</strong> (+
                          {Number((topEv || 0) * 100).toFixed(1)}% edge)
                        </p>
                        {topTiming?.reason && (
                          <p className="text-xs text-slate-300 pt-0.5">
                            <strong className="text-white">{topTiming.short_label || topTiming.label}:</strong>{' '}
                            {topTiming.reason}
                          </p>
                        )}
                      </div>

                      <button
                        type="button"
                        onClick={() =>
                          onAddBet?.({
                            sport: game.sport || 'NCAAM',
                            game: `${game.away_team} @ ${game.home_team}`,
                            market: topRec.bet_type || topRec.market_type,
                            pick: topRec.selection || topRec.pick,
                            line: topRec.market_line,
                            odds: topRec.price,
                            modelTicketId: topRec.prediction_id,
                            book: topRec.book || 'Consensus',
                            units: sizeInfo?.units,
                            stake: sizeInfo?.dollarStake,
                          })
                        }
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold cursor-pointer"
                      >
                        <PlusCircle size={14} aria-hidden="true" />
                        <span>Add Bet</span>
                      </button>
                    </div>
                  </section>
                ) : (
                  <section className="rounded-xl border border-slate-700/80 bg-slate-950/75 p-4 space-y-1">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                      Why We Passed
                    </h3>
                    <p className="text-xs text-slate-200">
                      {safeReasonText(analysisResult.block_reason || analysisResult.headline) ||
                        'The sportsbook line already matches our projection.'}
                    </p>
                  </section>
                ))}

                {/* 1a. Compact Line Movement Strip (Open -> Now -> Model) */}
                {modalTab === 'overview' && (() => {
                  const openSp = effectiveContext?.open_spread_home;
                  const curSp = effectiveContext?.current_spread_home ?? game?.home_spread ?? null;
                  const fairSp = effectiveContext?.fair_spread_home ?? null;
                  const spMove = effectiveContext?.spread_move_home ?? (openSp != null && curSp != null ? Number((Number(curSp) - Number(openSp)).toFixed(1)) : null);
                  const openTot = effectiveContext?.open_total;
                  const curTot = effectiveContext?.current_total ?? game?.total_line ?? null;
                  const fairTot = effectiveContext?.fair_total ?? null;
                  const totMove = effectiveContext?.total_move ?? (openTot != null && curTot != null ? Number((Number(curTot) - Number(openTot)).toFixed(1)) : null);
                  const showSpread = openSp != null && (curSp != null || fairSp != null);
                  const showTotal = openTot != null && (curTot != null || fairTot != null);
                  if (!showSpread && !showTotal) return null;
                  const fmtLine = (v) => (v != null && Number.isFinite(Number(v)) ? (Number(v) > 0 ? `+${Number(v).toFixed(1)}` : Number(v).toFixed(1)) : '—');
                  const fmtTot = (v) => (v != null && Number.isFinite(Number(v)) ? Number(v).toFixed(1) : '—');
                  return (
                    <section className="rounded-xl border border-slate-800 bg-slate-950/60 px-3.5 py-2.5 flex flex-wrap items-center gap-x-5 gap-y-2 text-[11px]">
                      <span className="font-bold uppercase tracking-wider text-slate-400">Line Move</span>
                      {showSpread && (
                        <div className="flex flex-wrap items-center gap-1.5 font-mono text-slate-200">
                          <span className="text-slate-400 font-sans">Home Spread:</span>
                          <span className="text-slate-300">{fmtLine(openSp)}</span>
                          <span className="text-slate-500">→</span>
                          <span className="font-bold text-white">{fmtLine(curSp)}</span>
                          {spMove != null && Number(spMove) !== 0 && (
                            <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${Math.abs(Number(spMove)) >= 1.5 ? 'bg-amber-500/20 text-amber-200' : 'bg-slate-800 text-slate-300'}`}>
                              {fmtSigned(spMove, 1)}
                            </span>
                          )}
                          {fairSp != null && (
                            <span className="text-sky-300 ml-1">Model {fmtLine(fairSp)}</span>
                          )}
                        </div>
                      )}
                      {showTotal && (
                        <div className="flex flex-wrap items-center gap-1.5 font-mono text-slate-200">
                          <span className="text-slate-400 font-sans">Total:</span>
                          <span className="text-slate-300">{fmtTot(openTot)}</span>
                          <span className="text-slate-500">→</span>
                          <span className="font-bold text-white">{fmtTot(curTot)}</span>
                          {totMove != null && Number(totMove) !== 0 && (
                            <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${Math.abs(Number(totMove)) >= 2 ? 'bg-amber-500/20 text-amber-200' : 'bg-slate-800 text-slate-300'}`}>
                              {fmtSigned(totMove, 1)}
                            </span>
                          )}
                          {fairTot != null && (
                            <span className="text-sky-300 ml-1">Model {fmtTot(fairTot)}</span>
                          )}
                        </div>
                      )}
                    </section>
                  );
                })()}

                {/* 1b. Plain-English Reasons to Make This Bet */}
                {modalTab === 'overview' && topRec && whyBetReasons.length > 0 && (
                  <section className="rounded-xl border border-slate-800 bg-slate-950/65 p-4 space-y-2.5">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-emerald-300">
                      Why Make This Bet
                    </h3>
                    <ul className="space-y-2 text-xs">
                      {whyBetReasons.map((item) => {
                        const isWarn = item.tone === 'amber' || item.tone === 'rose';
                        return (
                          <li key={item.id} className="flex items-start gap-2 text-slate-200 leading-snug">
                            {isWarn ? (
                              <AlertTriangle
                                size={14}
                                className={`shrink-0 mt-0.5 ${item.tone === 'rose' ? 'text-rose-400' : 'text-amber-300'}`}
                                aria-hidden="true"
                              />
                            ) : (
                              <CheckCircle2 size={14} className="shrink-0 mt-0.5 text-emerald-400" aria-hidden="true" />
                            )}
                            <span>
                              <strong className="text-white">{item.title}:</strong> {item.text}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                )}

                {/* Visual Sportsbook vs. Model Comparison + Projected Final Score (Overview) */}
                {modalTab === 'overview' && (
                  <ModelVisualComparison
                    visualData={visualData}
                    projectedScore={projectedScore}
                  />
                )}

                {modalTab === 'stats' && (
                  <section className="rounded-xl border border-slate-800 bg-slate-950/65 p-4 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-xs font-bold uppercase tracking-wider text-emerald-400">
                        Team Efficiency
                      </h3>
                      <span className="text-[11px] text-slate-400">
                        Points per 100 possessions
                      </span>
                    </div>
                    <table className="w-full text-xs border-collapse">
                      <thead>
                        <tr className="border-b border-slate-800 text-slate-400">
                          <th scope="col" className="py-1 text-left font-medium">Stat</th>
                          <th scope="col" className="py-1 text-right font-medium">{game.away_team}</th>
                          <th scope="col" className="py-1 text-right font-medium">{game.home_team}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70 font-mono">
                        <tr>
                          <td className="py-1.5 font-sans text-slate-300">Offense (higher is better)</td>
                          <td className="py-1.5 text-right">{fmtStat(awayStats.adj_off)}</td>
                          <td className="py-1.5 text-right">{fmtStat(homeStats.adj_off)}</td>
                        </tr>
                        <tr>
                          <td className="py-1.5 font-sans text-slate-300">Defense (lower is better)</td>
                          <td className="py-1.5 text-right">{fmtStat(awayStats.adj_def)}</td>
                          <td className="py-1.5 text-right">{fmtStat(homeStats.adj_def)}</td>
                        </tr>
                        <tr>
                          <td className="py-1.5 font-sans text-slate-300">Pace (possessions / game)</td>
                          <td className="py-1.5 text-right">{fmtStat(awayStats.adj_tempo ?? torvikStats.game_tempo)}</td>
                          <td className="py-1.5 text-right">{fmtStat(homeStats.adj_tempo ?? torvikStats.game_tempo)}</td>
                        </tr>
                      </tbody>
                    </table>
                  </section>
                )}

                {modalTab === 'stats' && showNetCard && (
                  <section className="rounded-xl border border-slate-800 bg-slate-950/65 p-4 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-xs font-bold uppercase tracking-wider text-orange-300">
                        NCAA NET &amp; Quadrants
                      </h3>
                      <span className="text-[11px] text-slate-400">
                        Resume &amp; Q1&ndash;Q4 splits{netSig?.asof_date ? ` · ${netSig.asof_date}` : ''}
                      </span>
                    </div>
                    <table className="w-full text-xs border-collapse">
                      <thead>
                        <tr className="border-b border-slate-800 text-slate-400">
                          <th scope="col" className="py-1 text-left font-medium">Metric</th>
                          <th scope="col" className="py-1 text-right font-medium">{game.away_team}</th>
                          <th scope="col" className="py-1 text-right font-medium">{game.home_team}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70 font-mono">
                        <tr>
                          <td className="py-1.5 font-sans text-slate-300">NET Rank</td>
                          <td className="py-1.5 text-right">{awayNet?.rank ? `#${awayNet.rank}` : '—'}</td>
                          <td className="py-1.5 text-right">{homeNet?.rank ? `#${homeNet.rank}` : '—'}</td>
                        </tr>
                        {(awayNet?.game_quad || homeNet?.game_quad) && (
                          <tr>
                            <td className="py-1.5 font-sans text-slate-300">Today&apos;s Game Quad</td>
                            <td className="py-1.5 text-right">
                              {awayNet?.game_quad ? (
                                <span className="px-1.5 py-0.5 rounded bg-orange-500/15 border border-orange-400/35 text-orange-200 text-[11px] font-bold">
                                  {awayNet.game_quad}
                                </span>
                              ) : '—'}
                            </td>
                            <td className="py-1.5 text-right">
                              {homeNet?.game_quad ? (
                                <span className="px-1.5 py-0.5 rounded bg-orange-500/15 border border-orange-400/35 text-orange-200 text-[11px] font-bold">
                                  {homeNet.game_quad}
                                </span>
                              ) : '—'}
                            </td>
                          </tr>
                        )}
                        <tr>
                          <td className="py-1.5 font-sans text-slate-300">Quad 1 / Quad 2</td>
                          <td className="py-1.5 text-right">
                            {awayNet ? `${awayNet.quad1 || '—'} · ${awayNet.quad2 || '—'}` : '—'}
                          </td>
                          <td className="py-1.5 text-right">
                            {homeNet ? `${homeNet.quad1 || '—'} · ${homeNet.quad2 || '—'}` : '—'}
                          </td>
                        </tr>
                        <tr>
                          <td className="py-1.5 font-sans text-slate-300">Home / Road Record</td>
                          <td className="py-1.5 text-right">
                            {awayNet ? `${awayNet.home || '—'} · ${awayNet.road || '—'}` : '—'}
                          </td>
                          <td className="py-1.5 text-right">
                            {homeNet ? `${homeNet.home || '—'} · ${homeNet.road || '—'}` : '—'}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </section>
                )}

                {/* 2c. Style Matchup (Stats tab) */}
                {modalTab === 'stats' && ffDetail?.home && ffDetail?.away && (
                  <section className="rounded-xl border border-slate-800 bg-slate-950/65 p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-xs font-bold uppercase tracking-wider text-sky-300">
                        Style Matchup
                      </h3>
                      <span className="text-[11px] text-slate-400">
                        {game.away_team} (left) vs. {game.home_team} (right)
                      </span>
                    </div>
                    <div className="space-y-2.5 text-xs">
                      {[
                        {
                          label: 'Shooting',
                          tip: 'Effective Field Goal % — overall shooting accuracy factoring in 3-pointers (higher is better).',
                          awayVal: ffDetail.away.off_efg,
                          homeVal: ffDetail.home.off_efg,
                          higherBetter: true,
                          unit: '%',
                        },
                        {
                          label: 'Turnovers',
                          tip: 'Turnover Rate — how often possessions end in a turnover (lower is better).',
                          awayVal: ffDetail.away.off_to,
                          homeVal: ffDetail.home.off_to,
                          higherBetter: false,
                          unit: '%',
                        },
                        {
                          label: 'Offensive Rebounds',
                          tip: 'Offensive Rebound % — how often missed shots lead to second-chance points (higher is better).',
                          awayVal: ffDetail.away.off_or,
                          homeVal: ffDetail.home.off_or,
                          higherBetter: true,
                          unit: '%',
                        },
                        {
                          label: 'Free Throws',
                          tip: 'Free-Throw Rate — how often a team gets to the free-throw line (higher is better).',
                          awayVal: ffDetail.away.off_ftr,
                          homeVal: ffDetail.home.off_ftr,
                          higherBetter: true,
                          unit: '',
                        },
                      ]
                        .filter((r) => r.awayVal != null && r.homeVal != null)
                        .map((row) => {
                          const aNum = Number(row.awayVal);
                          const hNum = Number(row.homeVal);
                          const diff = row.higherBetter ? hNum - aNum : aNum - hNum;
                          const edgeLeader = Math.abs(diff) < 0.4 ? 'Even' : diff > 0 ? game.home_team : game.away_team;
                          const barPct = Math.min(48, Math.max(4, Math.abs(diff) * 4));
                          return (
                            <div key={row.label} className="space-y-1">
                              <div className="flex items-center justify-between text-[11px]">
                                <span className="font-mono text-slate-200">
                                  {aNum.toFixed(1)}{row.unit}
                                </span>
                                <span className="font-semibold text-slate-300">
                                  <span
                                    title={row.tip}
                                    className="cursor-help underline decoration-dotted decoration-slate-500 underline-offset-2"
                                  >
                                    {row.label}
                                  </span>{' '}
                                  <span className="text-[10px] text-slate-400 font-normal">
                                    ({edgeLeader === 'Even' ? 'Even' : `Edge: ${edgeLeader}`})
                                  </span>
                                </span>
                                <span className="font-mono text-slate-200">
                                  {hNum.toFixed(1)}{row.unit}
                                </span>
                              </div>
                              <div className="relative h-2 rounded-full bg-slate-800 overflow-hidden">
                                <div className="absolute inset-y-0 left-1/2 w-px bg-slate-600" aria-hidden="true" />
                                {Math.abs(diff) >= 0.4 && (
                                  <div
                                    className={`absolute inset-y-0 rounded-full ${
                                      diff > 0 ? 'bg-emerald-400/80' : 'bg-sky-400/80'
                                    }`}
                                    style={
                                      diff > 0
                                        ? { left: '50%', width: `${barPct}%` }
                                        : { right: '50%', width: `${barPct}%` }
                                    }
                                  />
                                )}
                              </div>
                            </div>
                          );
                        })}
                    </div>
                  </section>
                )}

                {/* 2d. 1-Click Player Availability Simulator (Lineup tab) */}
                {modalTab === 'lineup' && (rotationAway.length > 0 || rotationHome.length > 0) && (
                  <section className="rounded-xl border border-slate-800 bg-slate-950/65 p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-xs font-bold uppercase tracking-wider text-amber-300">
                          Player Availability Simulator
                        </h3>
                        <p className="text-[11px] text-slate-400">
                          Check any late scratch OUT to recalculate the fair spread live.
                        </p>
                      </div>
                      {(homeOutPts > 0 || awayOutPts > 0) && (
                        <div className="flex items-center gap-2">
                          <span className="px-2.5 py-1 rounded-full bg-amber-500/15 border border-amber-400/35 text-[11px] font-mono font-bold text-amber-200">
                            Adj Fair Home: {adjustedFairHome != null ? fmtSigned(adjustedFairHome, 1) : '—'} (
                            {fmtSigned(netOutShiftHome, 1)} pts)
                          </span>
                          <button
                            type="button"
                            onClick={() => setOutPlayers({})}
                            className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-[11px] font-semibold text-slate-200 cursor-pointer"
                          >
                            Reset
                          </button>
                        </div>
                      )}
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                      {[
                        { side: 'away', team: game.away_team, players: rotationAway },
                        { side: 'home', team: game.home_team, players: rotationHome },
                      ].map((grp) => (
                        <div key={grp.side} className="rounded-lg border border-slate-800/80 bg-slate-900/60 p-2.5 space-y-1">
                          <div className="text-[11px] font-bold text-slate-300 pb-1 border-b border-slate-800">
                            {grp.team}
                          </div>
                          {grp.players.length === 0 ? (
                            <p className="text-[11px] text-slate-500 py-1">No rotation data yet.</p>
                          ) : (
                            grp.players.map((p) => {
                              const checked = Boolean(outPlayers[`${grp.side}:${p.name}`]);
                              return (
                                <label
                                  key={p.name}
                                  className={`flex items-center justify-between gap-2 min-h-[44px] px-2 rounded-lg cursor-pointer transition-colors ${
                                    checked ? 'bg-rose-950/40 text-rose-200 line-through' : 'hover:bg-slate-800/60 text-slate-200'
                                  }`}
                                >
                                  <span className="flex items-center gap-2.5 min-w-0">
                                    <input
                                      type="checkbox"
                                      checked={checked}
                                      onChange={() => togglePlayerOut(grp.side, p.name)}
                                      className="w-4 h-4 accent-rose-500 cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400 shrink-0"
                                    />
                                    <span className="truncate font-medium">{p.name}</span>
                                  </span>
                                  <span className="font-mono text-[11px] text-slate-400 shrink-0">
                                    {p.min_pct != null ? `${p.min_pct}% min · ` : ''}
                                    -{p.est_impact_pts}pt
                                  </span>
                                </label>
                              );
                            })
                          )}
                        </div>
                      ))}
                    </div>
                  </section>
                )}

                {/* 3. Injuries & Public Splits (Lineup tab) */}
                {modalTab === 'lineup' && (injImpact || rawInjuries.length > 0 || splits) && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {(injImpact || rawInjuries.length > 0) && (
                      <section className="rounded-xl border border-amber-500/30 bg-amber-950/15 p-4 space-y-2">
                        <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-amber-300">
                          <AlertTriangle size={13} aria-hidden="true" />
                          <span>Player Injury Pricing</span>
                        </h3>
                        {injImpact && (
                          <p className="text-xs text-slate-200">
                            Model adjustment: <strong className="font-mono">{fmtSigned(injImpact.spread_adj || 0, 1)} pts</strong>{' '}
                            spread · <strong className="font-mono">{fmtSigned(injImpact.total_adj || 0, 1)} pts</strong> total.
                          </p>
                        )}
                        <ul className="space-y-1 text-xs text-slate-300">
                          {(injImpact?.impact_players || rawInjuries).slice(0, 6).map((p, idx) => (
                            <li key={idx} className="flex items-center justify-between gap-2 bg-slate-950/60 rounded px-2 py-1">
                              <span>
                                <strong>{p.player}</strong> ({p.team || p.side}) — {p.status}
                              </span>
                              {p.est_pts != null && (
                                <span className="font-mono text-amber-300">~{Number(p.est_pts).toFixed(1)} pts</span>
                              )}
                            </li>
                          ))}
                        </ul>
                      </section>
                    )}

                    {splits && (
                      <section className="rounded-xl border border-slate-800 bg-slate-950/65 p-4 space-y-2.5">
                        <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-indigo-300">
                          <Users size={13} aria-hidden="true" />
                          <span>Public Bets vs. Big Money</span>
                        </h3>
                        <div className="space-y-2.5 text-xs">
                          {['SPREAD', 'TOTAL'].map((mkt) => {
                            const row = splits[mkt];
                            if (!row) return null;
                            const mktLabel = mkt === 'SPREAD' ? 'Point Spread' : 'Over / Under';
                            return (
                              <div key={mkt} className="rounded-lg bg-slate-900/90 p-2.5 space-y-2">
                                <div className="font-bold text-slate-400 text-[10px] uppercase tracking-wider">{mktLabel}</div>
                                {Object.entries(row).map(([side, vals]) => {
                                  if (!vals || typeof vals !== 'object' || vals.bet_pct == null) return null;
                                  const betPct = Math.max(0, Math.min(100, Number(vals.bet_pct) || 0));
                                  const handlePctRaw = vals.handle_pct != null ? Number(vals.handle_pct) : null;
                                  const handlePct = handlePctRaw != null ? Math.max(0, Math.min(100, handlePctRaw)) : null;
                                  const isSharp = handlePct != null && handlePct - betPct >= 10;
                                  return (
                                    <div key={side} className="space-y-1">
                                      <div className="flex items-center justify-between gap-2 text-slate-200">
                                        <span className="font-semibold">{side}</span>
                                        <span className="font-mono text-[11px]">
                                          {betPct}% bets /{' '}
                                          <strong className={isSharp ? 'text-emerald-300' : 'text-slate-100'}>
                                            {handlePct != null ? `${handlePct}% money` : '—'}
                                          </strong>
                                        </span>
                                      </div>
                                      <div className="space-y-1" aria-hidden="true">
                                        <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                                          <div className="h-full rounded-full bg-indigo-400/75" style={{ width: `${betPct}%` }} />
                                        </div>
                                        {handlePct != null && (
                                          <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                                            <div
                                              className={`h-full rounded-full ${isSharp ? 'bg-emerald-400' : 'bg-amber-400/80'}`}
                                              style={{ width: `${handlePct}%` }}
                                            />
                                          </div>
                                        )}
                                      </div>
                                    </div>
                                  );
                                })}
                              </div>
                            );
                          })}
                        </div>
                      </section>
                    )}
                  </div>
                )}

                {/* 4. Referee Crew Override (Lineup tab, no dropdown) */}
                {modalTab === 'lineup' && (
                  <section className="rounded-xl border border-slate-800 bg-slate-950/65 p-4 space-y-2.5">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                      Referee Crew
                    </h3>
                    <form onSubmit={handleSaveRefs} className="space-y-2">
                      <div className="grid grid-cols-3 gap-2">
                        {[
                          { id: 'ref-input-1', label: 'Ref 1', value: ref1, setter: setRef1 },
                          { id: 'ref-input-2', label: 'Ref 2', value: ref2, setter: setRef2 },
                          { id: 'ref-input-3', label: 'Ref 3', value: ref3, setter: setRef3 },
                        ].map((f) => (
                          <div key={f.id}>
                            <label htmlFor={f.id} className="block text-[10px] text-slate-400 mb-1">
                              {f.label}
                            </label>
                            <input
                              id={f.id}
                              type="text"
                              value={f.value}
                              onChange={(e) => f.setter(e.target.value)}
                              placeholder="Name"
                              className="w-full px-2 py-1 rounded-lg bg-slate-900 border border-slate-700 text-xs text-slate-100"
                            />
                          </div>
                        ))}
                      </div>
                      <div className="flex items-center justify-between gap-2">
                        <button
                          type="submit"
                          disabled={refsSaving}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-100 cursor-pointer disabled:opacity-50"
                        >
                          <RefreshCw size={12} className={refsSaving ? 'animate-spin' : ''} aria-hidden="true" />
                          <span>{refsSaving ? 'Re-running...' : 'Save & Re-run'}</span>
                        </button>
                        {refsMessage && (
                          <span
                            className={`text-xs ${refsMessage.type === 'ok' ? 'text-emerald-300' : 'text-rose-300'}`}
                          >
                            {refsMessage.text}
                          </span>
                        )}
                      </div>
                    </form>
                  </section>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </dialog>
  );
};

export default TodayMatchupModal;
