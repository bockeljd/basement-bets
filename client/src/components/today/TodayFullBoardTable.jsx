import React, { useEffect, useMemo, useState } from 'react';
import { ArrowUpDown, ChevronUp, ChevronDown, BarChart2, PlusCircle, Search, Filter, Zap, Clock, Eye } from 'lucide-react';
import {
  fmtTimeEt,
  fmtOdds,
  fmtSigned,
  getConfidenceMeta,
  getRecEv,
  lookupTopPickForGame,
  safeReasonText,
  getProjectedScore,
  getLiveGameStatus,
  getRecommendedBetSize,
  getBetTimingGuidance,
  getOutcomeOutlineClasses,
  formatTeamWithRecord,
  resolveMatchupRecords,
} from './todayHelpers';

const formatFavSpread = (homeSpread, homeTeam, awayTeam) => {
  if (homeSpread === null || homeSpread === undefined || homeSpread === '') return null;
  const val = Number(homeSpread);
  if (!Number.isFinite(val)) return null;
  if (Math.abs(val) < 0.05) return 'Pick’em';
  return val < 0
    ? `${homeTeam || 'Home'} ${fmtSigned(val, 1)}`
    : `${awayTeam || 'Away'} ${fmtSigned(-val, 1)}`;
};

const TABLE_TIMING_STYLES = {
  BET_NOW: {
    badgeCls: 'bg-emerald-500/15 border-emerald-400/45 text-emerald-200',
    Icon: Zap,
  },
  WAIT_LINEUPS: {
    badgeCls: 'bg-amber-500/15 border-amber-400/45 text-amber-200',
    Icon: Clock,
  },
  MONITOR: {
    badgeCls: 'bg-sky-500/15 border-sky-400/45 text-sky-200',
    Icon: Eye,
  },
};

const SortHeaderButton = ({ label, column, sortConfig, onSort, align = 'left' }) => {
  const isActive = sortConfig.key === column;
  const Icon = !isActive ? ArrowUpDown : sortConfig.direction === 'asc' ? ChevronUp : ChevronDown;
  return (
    <button
      type="button"
      onClick={() => onSort(column)}
      className={`inline-flex items-center gap-1 text-[11px] font-bold uppercase tracking-wider text-slate-400 hover:text-white cursor-pointer ${
        align === 'right' ? 'justify-end w-full' : ''
      }`}
    >
      <span>{label}</span>
      <Icon size={12} className={isActive ? 'text-indigo-400' : 'opacity-40'} aria-hidden="true" />
    </button>
  );
};

const TodayFullBoardTable = ({
  edges = [],
  leagueFilter = 'NCAAM',
  rowTopPicks = {},
  rowTopPicksByKey = {},
  matchupProfiles = {},
  bankroll = null,
  initialStatusFilter = 'all',
  filterSignal = 0,
  onOpenDetails,
  onAddBet,
}) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState(initialStatusFilter || 'all'); // all | picks | live | nobet | final
  const [sortConfig, setSortConfig] = useState({ key: 'edge', direction: 'desc' });

  useEffect(() => {
    if (initialStatusFilter) {
      setStatusFilter(initialStatusFilter);
    }
  }, [initialStatusFilter, filterSignal]);

  const handleSort = (key) => {
    setSortConfig((prev) => ({
      key,
      direction: prev.key === key && prev.direction === 'desc' ? 'asc' : 'desc',
    }));
  };

  const { rows, counts } = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const mapped = (edges || [])
      .filter((g) => !leagueFilter || g.sport === leagueFilter)
      .map((game) => {
        const meta = lookupTopPickForGame(game, rowTopPicks, rowTopPicksByKey);
        const rec = meta?.rec || null;
        const recEv = getRecEv(rec);
        const conf = getConfidenceMeta(rec);
        const ctx = meta?.context || {};
        const lean = ctx?.closest_lean || null;
        const isActionable = Boolean(meta?.isActionable && rec);
        const liveInfo = getLiveGameStatus(game, rec || lean, ctx);
        const isFinal = liveInfo.isFinal;
        const projScore = getProjectedScore(game, { context: ctx }, rec);
        const evVal =
          recEv !== null
            ? recEv
            : (lean?.ev !== null && lean?.ev !== undefined ? Number(lean.ev) - 100 : -999);
        const confVal = conf.sortScore ?? -1;
        return {
          game,
          meta,
          rec,
          recEv,
          conf,
          ctx,
          lean,
          isActionable,
          isFinal,
          liveInfo,
          projScore,
          evVal: Number.isFinite(evVal) ? evVal : -999,
          confVal: Number.isFinite(confVal) ? confVal : -1,
        };
      });

    const boardCounts = {
      all: mapped.length,
      picks: mapped.filter((r) => r.isActionable).length,
      live: mapped.filter((r) => r.liveInfo.isLive).length,
      nobet: mapped.filter((r) => !r.isActionable).length,
      final: mapped.filter((r) => r.isFinal).length,
    };

    const list = mapped.filter((row) => {
        if (q) {
          const hay = `${row.game.away_team || ''} ${row.game.home_team || ''} ${row.rec?.selection || ''} ${row.lean?.selection || ''}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        if (statusFilter === 'picks') return row.isActionable;
        if (statusFilter === 'live') return row.liveInfo.isLive;
        if (statusFilter === 'nobet') return !row.isActionable;
        if (statusFilter === 'final') return row.isFinal;
        return true;
      });

    list.sort((a, b) => {
      const dir = sortConfig.direction === 'asc' ? 1 : -1;
      if (sortConfig.key === 'time') {
        const ta = new Date(a.game.start_time || 0).getTime();
        const tb = new Date(b.game.start_time || 0).getTime();
        return (ta - tb) * dir;
      }
      if (sortConfig.key === 'team') {
        return String(a.game.away_team || '').localeCompare(String(b.game.away_team || '')) * dir;
      }
      if (sortConfig.key === 'conf') {
        return (a.confVal - b.confVal) * dir;
      }
      if (a.isActionable !== b.isActionable) return a.isActionable ? -1 : 1;
      if (a.evVal !== b.evVal) return (a.evVal - b.evVal) * dir;
      return new Date(a.game.start_time || 0).getTime() - new Date(b.game.start_time || 0).getTime();
    });

    return { rows: list, counts: boardCounts };
  }, [edges, leagueFilter, rowTopPicks, rowTopPicksByKey, searchQuery, statusFilter, sortConfig]);

  return (
    <div className="space-y-3">
      {/* Search & Status Filter Toolbar */}
      <search aria-label="Search and filter all games" className="flex flex-col md:flex-row md:items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/75 p-3">
        <div className="relative flex-1 max-w-md">
          <label htmlFor="board-team-search" className="sr-only">
            Filter board by team or pick
          </label>
          <Search
            size={15}
            className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 pointer-events-none"
            aria-hidden="true"
          />
          <input
            id="board-team-search"
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search team or pick (e.g., Duke, Kansas, Over)..."
            className="w-full pl-9 pr-3 py-1.5 rounded-xl bg-slate-950/90 border border-slate-700/80 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/50"
          />
        </div>

        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter games by pick status">
          {[
            { id: 'all', label: `All (${counts.all})` },
            { id: 'picks', label: `Best Bets (${counts.picks})` },
            ...(counts.live > 0 ? [{ id: 'live', label: `Live Now (${counts.live})` }] : []),
            { id: 'nobet', label: `Passed (${counts.nobet})` },
            ...(counts.final > 0 ? [{ id: 'final', label: `Final (${counts.final})` }] : []),
          ].map((opt) => {
            const active = statusFilter === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                aria-pressed={active}
                onClick={() => setStatusFilter(opt.id)}
                className={`px-3 py-1 rounded-lg text-xs font-semibold border transition cursor-pointer ${
                  active
                    ? 'bg-indigo-500/20 border-indigo-400/50 text-indigo-200'
                    : 'bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200 hover:border-slate-700'
                }`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </search>

      {/* Responsive Container-Query Table */}
      <div
        className="today-board-container rounded-2xl border border-slate-800 bg-slate-900/65 p-2 sm:p-0 focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
        tabIndex={0}
        role="region"
        aria-labelledby="today-board-caption"
      >
        <table className="today-board-table text-left text-xs">
          <caption id="today-board-caption" className="sr-only">
            Full daily odds, model fair lines, and picks
          </caption>
          <thead>
            <tr className="border-b border-slate-800">
              <th
                scope="col"
                className="py-2.5 pl-3 pr-2 w-16 whitespace-nowrap"
                aria-sort={sortConfig.key === 'time' ? (sortConfig.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <SortHeaderButton label="Time" column="time" sortConfig={sortConfig} onSort={handleSort} />
              </th>
              <th
                scope="col"
                className="py-2.5 px-2.5 min-w-[190px]"
                aria-sort={sortConfig.key === 'team' ? (sortConfig.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <SortHeaderButton label="Game" column="team" sortConfig={sortConfig} onSort={handleSort} />
              </th>
              <th scope="col" className="py-2.5 px-2.5 whitespace-nowrap">
                <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400">
                  Book vs. Model
                </span>
              </th>
              <th
                scope="col"
                className="py-2.5 px-2.5 min-w-[190px]"
                aria-sort={sortConfig.key === 'edge' ? (sortConfig.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <SortHeaderButton label="Pick" column="edge" sortConfig={sortConfig} onSort={handleSort} />
              </th>
              <th
                scope="col"
                className="py-2.5 px-2.5 text-right w-20 whitespace-nowrap"
                aria-sort={sortConfig.key === 'conf' ? (sortConfig.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <SortHeaderButton label="Edge" column="conf" sortConfig={sortConfig} onSort={handleSort} align="right" />
              </th>
              <th scope="col" className="py-2.5 pl-2 pr-4 text-right w-28 whitespace-nowrap">
                <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Action</span>
              </th>
            </tr>
          </thead>

          <tbody className="divide-y divide-slate-800/75">
            {rows.length === 0 ? (
              <tr>
                <td colSpan={6} className="py-12 text-center text-slate-400">
                  <div className="flex flex-col items-center gap-2">
                    <Filter size={26} className="opacity-30" aria-hidden="true" />
                    <p className="text-sm font-medium text-slate-300">No games match this filter.</p>
                    <p className="text-xs text-slate-500">Try clearing search text or switching the status pill above.</p>
                  </div>
                </td>
              </tr>
            ) : (
              rows.map(({ game, meta, rec, recEv, conf, ctx, lean, isActionable, isFinal, liveInfo, projScore }) => {
                const cleanReason = safeReasonText(meta?.reason);
                const profile = matchupProfiles?.[game.id] || null;
                const shortAway = profile?.away_torvik?.team_name || profile?.away_kenpom?.team_name || game.away_team;
                const shortHome = profile?.home_torvik?.team_name || profile?.home_kenpom?.team_name || game.home_team;
                const homeSpread = game.home_spread ?? game.spread_home;
                const totalLine = game.total_line ?? game.total;
                const bookFav = formatFavSpread(homeSpread, shortHome, shortAway);
                const ourFav = formatFavSpread(ctx?.fair_spread_home, shortHome, shortAway);
                const activeMarket = String(rec?.bet_type || rec?.market_type || lean?.market || lean?.bet_type || '').toUpperCase();
                const activeSel = String(rec?.selection || rec?.pick || lean?.selection || '').trim().toUpperCase();
                const isTotalFocus =
                  activeMarket.includes('TOTAL') ||
                  activeSel.startsWith('OVER ') ||
                  activeSel.startsWith('UNDER ') ||
                  activeSel === 'OVER' ||
                  activeSel === 'UNDER';
                const matchupLabel = `${game.away_team || 'Away'} at ${game.home_team || 'Home'}`;
                const sizeInfo = isActionable && rec ? getRecommendedBetSize(rec, bankroll) : null;
                const isBetWon = isActionable && rec && liveInfo.trendVerdict === 'WON';
                const isBetLost = isActionable && rec && liveInfo.trendVerdict === 'LOST';
                const isBetPush = isActionable && rec && liveInfo.trendVerdict === 'PUSH';
                const isBetSettled = isBetWon || isBetLost || isBetPush;
                const { awayRecord, homeRecord } = resolveMatchupRecords(game, profile, ctx);
                const awayHasRec = formatTeamWithRecord(game.away_team, awayRecord) !== (game.away_team || '').trim();
                const homeHasRec = formatTeamWithRecord(game.home_team, homeRecord) !== (game.home_team || '').trim();
                const isLeanHit = !isActionable && Boolean(lean) && liveInfo.trendVerdict === 'WON';
                const isLeanMiss = !isActionable && Boolean(lean) && liveInfo.trendVerdict === 'LOST';
                const isLeanPush = !isActionable && Boolean(lean) && liveInfo.trendVerdict === 'PUSH';
                const isLeanSettled = isLeanHit || isLeanMiss || isLeanPush;
                const timing =
                  isActionable && rec && !liveInfo.isLive && !isFinal && !isBetSettled
                    ? getBetTimingGuidance(rec, game, ctx)
                    : null;
                const timingStyle = timing ? TABLE_TIMING_STYLES[timing.action] || TABLE_TIMING_STYLES.BET_NOW : null;
                const leanCoverDisplay = (liveInfo.coverText || liveInfo.gameTrendText || '')
                  .replace(/^Bet Won\b/i, 'Lean Hit')
                  .replace(/^Bet Lost\b/i, 'Lean Missed');
                const gameColShowsLivePace = Boolean(
                  liveInfo.isLive &&
                    !isBetSettled &&
                    liveInfo.liveProjTotal != null &&
                    liveInfo.liveProjAwayScore != null &&
                    liveInfo.liveProjHomeScore != null
                );
                const leanCoverIsDupPace =
                  gameColShowsLivePace && /^(?:Live|1H) Pace:/i.test(leanCoverDisplay);
                const passTrendDetail =
                  gameColShowsLivePace && liveInfo.trendDetail
                    ? liveInfo.trendDetail.replace(/\s*·\s*Proj Final:.*$/i, '')
                    : liveInfo.trendDetail;
                const rowSurface = isBetSettled
                  ? getOutcomeOutlineClasses(liveInfo.trendVerdict, 'bet')
                  : isLeanSettled
                    ? getOutcomeOutlineClasses(liveInfo.trendVerdict, 'lean')
                    : getOutcomeOutlineClasses(null, 'bet');
                const rowHighlightCls = rowSurface.rowCls;
                const leftStripeCls = rowSurface.stripeCls;

                return (
                  <tr
                    key={game.id}
                    className={`${rowHighlightCls} transition-colors`}
                  >
                    <td data-label="Time" className={`py-3.5 pl-3 pr-2 align-top font-mono text-slate-300 whitespace-nowrap w-16 ${leftStripeCls}`}>
                      {isBetSettled && (
                        <div className="mb-1">
                          <span
                            className={`inline-flex px-1.5 py-0.5 rounded border text-[9px] font-sans font-extrabold uppercase tracking-wider ${rowSurface.badgeCls}`}
                          >
                            {liveInfo.isFirstHalfBet ? '1H ' : ''}
                            {isBetWon ? 'WON' : isBetLost ? 'LOST' : 'PUSH'}
                          </span>
                        </div>
                      )}
                      {isLeanSettled && (
                        <div className="mb-1">
                          <span
                            className={`inline-flex px-1.5 py-0.5 rounded border border-dashed text-[9px] font-sans font-bold uppercase tracking-wider ${rowSurface.badgeCls}`}
                          >
                            {isLeanHit ? 'Lean Hit' : isLeanMiss ? 'Lean Miss' : 'Lean Push'}
                          </span>
                        </div>
                      )}
                      {liveInfo.isLive ? (
                        <div className="flex flex-col gap-0.5">
                          <span className="inline-flex items-center gap-1 w-fit px-1.5 py-0.5 rounded bg-rose-500/20 border border-rose-500/45 text-rose-200 text-[10px] font-bold">
                            <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
                            LIVE
                          </span>
                          {liveInfo.statusDetail && (
                            <span className="text-[10px] text-rose-200/90 font-sans truncate max-w-[78px]">
                              {liveInfo.statusDetail}
                            </span>
                          )}
                        </div>
                      ) : isFinal ? (
                        <span className="inline-flex px-2 py-0.5 rounded bg-slate-800 text-slate-300 text-[10px] font-bold">
                          FINAL
                        </span>
                      ) : (
                        fmtTimeEt(game.start_time)
                      )}
                    </td>

                    <th scope="row" data-primary="true" className="py-3.5 px-2.5 align-top min-w-[190px] font-normal text-left">
                      <button
                        type="button"
                        onClick={() => onOpenDetails(game)}
                        aria-label={`Details for ${matchupLabel}`}
                        className="w-full text-left cursor-pointer group rounded-lg p-1 -m-1 hover:bg-slate-800/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 transition-colors"
                      >
                        <div className="flex flex-col gap-1 min-w-0">
                          <div className="flex items-start justify-between gap-2 min-w-0">
                            <span className="font-semibold text-slate-100 group-hover:text-indigo-300 transition-colors leading-snug">
                              {game.away_team}
                              {awayHasRec && (
                                <span className="text-slate-400 font-normal whitespace-nowrap"> ({awayRecord})</span>
                              )}
                            </span>
                            {game.away_score != null && (
                              <span className={`font-mono font-bold shrink-0 ${liveInfo.isLive ? 'text-amber-300' : 'text-slate-200'}`}>
                                {game.away_score}
                              </span>
                            )}
                          </div>
                          <div className="flex items-start justify-between gap-2 min-w-0 text-slate-300">
                            <span className="font-semibold text-slate-200 group-hover:text-indigo-300 transition-colors leading-snug">
                              <span className="text-[10px] font-normal uppercase tracking-wide text-slate-500 mr-1.5">
                                {game?.neutral_site ? 'vs' : '@'}
                              </span>
                              {game.home_team}
                              {homeHasRec && (
                                <span className="text-slate-400 font-normal whitespace-nowrap"> ({homeRecord})</span>
                              )}
                            </span>
                            {game.home_score != null && (
                              <span className={`font-mono font-bold shrink-0 ${liveInfo.isLive ? 'text-amber-300' : 'text-white'}`}>
                                {game.home_score}
                              </span>
                            )}
                          </div>
                          {(Boolean(game?.neutral_site) || projScore || (liveInfo.isLive && !isBetSettled && liveInfo.liveProjTotal != null)) && (
                            <div className="flex flex-wrap items-center gap-1.5">
                              {Boolean(game?.neutral_site) && (
                                <span
                                  className="inline-flex px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-400/35 text-sky-200 text-[9px] font-bold uppercase whitespace-nowrap"
                                  title={[game?.venue, game?.venue_city, game?.venue_state].filter(Boolean).join(', ') || 'Neutral Court'}
                                >
                                  Neutral
                                </span>
                              )}
                              {liveInfo.isLive && !isBetSettled && liveInfo.liveProjTotal != null && liveInfo.liveProjAwayScore != null && liveInfo.liveProjHomeScore != null ? (
                                <span className="text-[11px] text-amber-300/95 font-medium leading-snug">
                                  {liveInfo.isFirstHalfBet ? '1H Pace' : 'Live Pace'}: {liveInfo.liveProjAwayScore}–{liveInfo.liveProjHomeScore} (~{Math.round(liveInfo.liveProjTotal)} pts)
                                </span>
                              ) : projScore ? (
                                <span className="text-[11px] text-sky-300/90 font-mono leading-snug">
                                  Proj: {projScore.awayScore}–{projScore.homeScore}
                                </span>
                              ) : null}
                            </div>
                          )}
                        </div>
                      </button>
                    </th>

                    <td data-label="Book vs. Model" className="py-3.5 px-2.5 align-top whitespace-nowrap text-slate-300">
                      <div className="flex flex-col gap-1 text-xs leading-snug">
                        {isTotalFocus ? (
                          <>
                            <span>
                              <span className="text-slate-400">Book:</span>{' '}
                              <strong className="font-mono text-slate-100">
                                {totalLine != null ? `O/U ${Number(totalLine).toFixed(1)}` : 'No line'}
                              </strong>
                            </span>
                            {ctx?.fair_total != null && (
                              <span className="text-indigo-300">
                                Model: <span className="font-mono font-medium">{`O/U ${Number(ctx.fair_total).toFixed(1)}`}</span>
                              </span>
                            )}
                          </>
                        ) : (
                          <>
                            <span>
                              <span className="text-slate-400">Book:</span>{' '}
                              <strong className="font-mono text-slate-100">
                                {bookFav || (totalLine != null ? `O/U ${Number(totalLine).toFixed(1)}` : 'No line')}
                              </strong>
                            </span>
                            {ctx?.fair_spread_home != null && (
                              <span className="text-indigo-300">
                                Model: <span className="font-mono font-medium">{ourFav || '—'}</span>
                              </span>
                            )}
                          </>
                        )}
                      </div>
                    </td>

                    <td data-label="Pick" className="py-3.5 px-2.5 align-top min-w-[190px]">
                      {isActionable && rec ? (
                        <div className="flex flex-col gap-1 min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                            <span className="shrink-0 px-1.5 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 text-[10px] font-bold uppercase">
                              {rec.bet_type || rec.market_type || 'BET'}
                            </span>
                            {(rec.is_smart_risk || String(rec.risk_tier || '').toUpperCase() === 'SMART_RISK') && (
                              <span className="shrink-0 px-1.5 py-0.5 rounded bg-indigo-500/15 border border-indigo-400/35 text-indigo-200 text-[10px] font-bold uppercase">
                                Higher risk
                              </span>
                            )}
                            <span className="font-bold text-white leading-snug">
                              {rec.selection || rec.pick}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-mono text-slate-400">
                            <span>{fmtOdds(rec.price)} · {rec.book || 'Consensus'}</span>
                            {timing && timingStyle && (
                              <span
                                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full border font-sans text-[10px] font-semibold ${timingStyle.badgeCls}`}
                              >
                                <timingStyle.Icon size={10} aria-hidden="true" />
                                <span>{timing.short_label || timing.label}</span>
                              </span>
                            )}
                            {liveInfo.coverText && (
                              <span
                                className={`font-sans font-bold ${
                                  liveInfo.coverTone === 'win'
                                    ? 'text-emerald-300'
                                    : liveInfo.coverTone === 'loss'
                                      ? 'text-rose-300'
                                      : liveInfo.coverTone === 'tossup'
                                        ? 'text-amber-300'
                                        : 'text-slate-300'
                                }`}
                              >
                                · {liveInfo.coverText}
                              </span>
                            )}
                          </div>
                          {(isBetSettled || liveInfo.isLive) && liveInfo.trendDetail && (
                            <span className="text-[11px] text-slate-300 leading-snug">
                              {liveInfo.trendDetail}
                            </span>
                          )}
                        </div>
                      ) : (
                        <div className="flex flex-col gap-1 min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                            <span className="shrink-0 inline-flex w-fit px-2 py-0.5 rounded bg-slate-800/90 border border-slate-700 text-slate-400 text-[10px] font-bold uppercase">
                              Pass
                            </span>
                            {lean?.selection && (
                              <span className="text-[11px] font-mono text-slate-200 leading-snug">
                                Lean: {lean.selection}
                                {lean.edge_points != null ? ` (${fmtSigned(lean.edge_points, 1)} pts)` : ''}
                              </span>
                            )}
                          </div>
                          {(liveInfo.isLive || isLeanSettled) && leanCoverDisplay && !leanCoverIsDupPace && (
                            <span
                              className={`text-[11px] font-semibold leading-snug ${
                                liveInfo.coverTone === 'win'
                                  ? 'text-emerald-300'
                                  : liveInfo.coverTone === 'loss'
                                    ? 'text-rose-300'
                                    : liveInfo.coverTone === 'tossup'
                                      ? 'text-amber-300'
                                      : 'text-sky-300'
                              }`}
                            >
                              {leanCoverDisplay}
                            </span>
                          )}
                          {(liveInfo.isLive || isLeanSettled) && passTrendDetail && (
                            <span className="text-[11px] text-slate-300 leading-snug">
                              {passTrendDetail}
                            </span>
                          )}
                          {!isActionable && cleanReason && (
                            <span className="text-[11px] text-slate-400 leading-snug">{cleanReason}</span>
                          )}
                        </div>
                      )}
                    </td>

                    <td data-label="Edge" className="py-3.5 px-2.5 align-top text-right whitespace-nowrap w-20">
                      {isActionable && rec ? (
                        <div className="flex flex-col items-end gap-1">
                          <span className="font-mono font-bold text-emerald-300">
                            {recEv !== null ? `+${(recEv * 100).toFixed(1)}%` : '—'}
                          </span>
                        </div>
                      ) : lean?.ev_pct != null ? (
                        <div className="flex flex-col items-end gap-1">
                          <span className="font-mono text-[11px] text-slate-300">
                            {fmtSigned(lean.ev_pct, 1)}%
                          </span>
                          <span className="text-[10px] uppercase tracking-wide text-slate-500">Lean</span>
                        </div>
                      ) : (
                        <span className="text-slate-600">—</span>
                      )}
                    </td>

                    <td data-label="Action" className="py-3.5 pl-2 pr-4 align-top text-right whitespace-nowrap w-28">
                      <div className="inline-flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => onOpenDetails(game)}
                          aria-label={`Details for ${matchupLabel}`}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-100 transition cursor-pointer"
                        >
                          <BarChart2 size={12} aria-hidden="true" />
                          <span>Details</span>
                        </button>
                        {isActionable && rec && (
                          <button
                            type="button"
                            onClick={() =>
                              onAddBet?.({
                                sport: game.sport || leagueFilter,
                                game: `${game.away_team} @ ${game.home_team}`,
                                market: rec.bet_type || rec.market_type,
                                pick: rec.selection || rec.pick,
                                line: rec.market_line,
                                odds: rec.price,
                                modelTicketId: rec.prediction_id,
                                book: rec.book || 'Consensus',
                                units: sizeInfo?.units,
                                stake: sizeInfo?.dollarStake,
                              })
                            }
                            aria-label={`Add Bet ${rec.selection || rec.pick}`}
                            className="inline-flex items-center justify-center p-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/40 text-emerald-300 transition cursor-pointer"
                          >
                            <PlusCircle size={14} aria-hidden="true" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default TodayFullBoardTable;
