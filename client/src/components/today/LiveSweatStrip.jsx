import { useState } from 'react';
import {
  Activity,
  ChevronDown,
  ChevronUp,
  Flame,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import {
  getLiveGameStatus,
  makeMatchupKey,
  summarizeParlayLiveStatus,
} from './todayHelpers';
import { toEtDay } from '../../utils/modelPerformance';

const PARLAY_KIND_LABEL = {
  ML2: 'Official 2-Leg Parlay',
  VALUE2: 'Best Payout Value 2-Leg',
  ML3: '3-Leg High-Payout',
};

const TONE_BADGE = {
  win: 'bg-emerald-500/20 border-emerald-400/45 text-emerald-200',
  loss: 'bg-rose-500/20 border-rose-400/45 text-rose-200',
  tossup: 'bg-amber-500/15 border-amber-400/40 text-amber-200',
  neutral: 'bg-slate-800 border-slate-700 text-slate-200',
};

const buildGameIndexes = (games = []) => {
  const gamesById = new Map();
  const gamesByMatchup = new Map();
  for (const g of games || []) {
    if (!g || typeof g !== 'object') continue;
    if (g.id != null) gamesById.set(String(g.id), g);
    const dayEt = toEtDay(g.start_time) || (g.day_et ? String(g.day_et).slice(0, 10) : '');
    if (dayEt && g.away_team && g.home_team) {
      const k1 = makeMatchupKey(dayEt, g.away_team, g.home_team);
      const k2 = makeMatchupKey(dayEt, g.home_team, g.away_team);
      if (k1) gamesByMatchup.set(k1, g);
      if (k2) gamesByMatchup.set(k2, g);
    }
  }
  return { gamesById, gamesByMatchup };
};

const buildSinglePaceText = (liveInfo, rec) => {
  const mkt = String(rec?.bet_type || rec?.market_type || '').toUpperCase();
  const isTotal = mkt === 'TOTAL' || mkt === 'TOTAL_1H' || /\b(OVER|UNDER)\b/i.test(String(rec?.selection || ''));
  const lineVal = rec?.market_line ?? rec?.bet_line ?? rec?.line;
  const lineStr =
    lineVal !== null && lineVal !== undefined && lineVal !== ''
      ? Number(lineVal).toFixed(1).replace(/\.0$/, '')
      : null;

  if (isTotal && liveInfo?.liveProjTotal != null) {
    return lineStr
      ? `Pace ${liveInfo.liveProjTotal.toFixed(1)} vs ${lineStr}`
      : `Pace ${liveInfo.liveProjTotal.toFixed(1)} pts`;
  }
  if (liveInfo?.liveProjAwayScore != null && liveInfo?.liveProjHomeScore != null) {
    return `Proj ${liveInfo.liveProjAwayScore}–${liveInfo.liveProjHomeScore}`;
  }
  if (liveInfo?.pointsPerMinute != null) {
    return `${liveInfo.pointsPerMinute.toFixed(1)} pts/min`;
  }
  return liveInfo?.statusDetail || 'Live';
};

// eslint-disable-next-line react-refresh/only-export-components
export const buildLiveSweatItems = ({ topPlays = [], trackedParlays = [], games = [] } = {}) => {
  const items = [];

  for (const play of topPlays || []) {
    const game = play?.game;
    const rec = play?.rec;
    if (!game || !rec) continue;
    const liveInfo = getLiveGameStatus(game, rec, play?.context || null);
    if (!liveInfo.isLive || liveInfo.isBetSettled) continue;

    const remMins = Number.isFinite(Number(liveInfo.remainingMinutes))
      ? Number(liveInfo.remainingMinutes)
      : 40;
    const isCrunchTime = remMins <= 5.0;
    const away = game.away_team || 'Away';
    const home = game.home_team || 'Home';
    const scoreText = liveInfo.hasScore
      ? `${away} ${liveInfo.awayScore} – ${home} ${liveInfo.homeScore}`
      : `${away} @ ${home}`;

    items.push({
      id: `single:${play.id || game.id || rec.event_id}`,
      kind: 'single',
      slateRank: play.slateRank || rec.rank || 99,
      locked: Boolean(play.locked || rec.locked),
      title: rec.selection || rec.pick || 'Pick',
      badgeLabel: play.slateRank ? `#${play.slateRank}` : 'Play',
      book: rec.book || '',
      scoreText,
      clockText: liveInfo.statusDetail || 'Live',
      paceText: buildSinglePaceText(liveInfo, rec),
      trendLabel: liveInfo.trendLabel || 'In Progress',
      coverTone: liveInfo.coverTone || 'neutral',
      liveWinProb: liveInfo.liveWinProb,
      remainingMinutes: remMins,
      isCrunchTime,
      game,
    });
  }

  const validParlays = (trackedParlays || []).filter((c) => c && Array.isArray(c.legs) && c.legs.length > 0);
  if (validParlays.length > 0) {
    const { gamesById, gamesByMatchup } = buildGameIndexes(games);
    for (const combo of validParlays) {
      const summary = summarizeParlayLiveStatus(combo.legs, gamesById, gamesByMatchup, combo);
      if (!summary.hasLive || summary.settledOutcome) continue;

      const activeLegs = (summary.legs || []).filter((l) => l.liveInfo?.isLive);
      const minRem = activeLegs.reduce((best, l) => {
        const rm = Number(l.liveInfo?.remainingMinutes);
        return Number.isFinite(rm) ? Math.min(best, rm) : best;
      }, 40);
      const leadLeg = activeLegs.slice().sort(
        (a, b) => (Number(a.liveInfo?.remainingMinutes) || 40) - (Number(b.liveInfo?.remainingMinutes) || 40)
      )[0];
      const leadGame = leadLeg?.liveGame;
      const leadInfo = leadLeg?.liveInfo;
      const scoreText =
        leadGame && leadInfo?.hasScore
          ? `${leadGame.away_team || 'Away'} ${leadInfo.awayScore} – ${leadGame.home_team || 'Home'} ${leadInfo.homeScore}`
          : `${summary.wonCount} Won · ${summary.liveCount} Live`;
      const kindKey = String(combo.kind || '').toUpperCase();
      const oddsVal = combo.american_odds;
      const oddsLabel =
        oddsVal !== null && oddsVal !== undefined && oddsVal !== ''
          ? ` (${Number(oddsVal) > 0 ? '+' : ''}${Number(oddsVal)})`
          : '';

      items.push({
        id: `parlay:${combo.id || kindKey || items.length}`,
        kind: 'parlay',
        slateRank: 90,
        locked: Boolean(combo.is_locked),
        title: `${PARLAY_KIND_LABEL[kindKey] || 'Tracked Parlay'}${oddsLabel}`,
        badgeLabel: 'Parlay',
        book: combo.parlay_book || '',
        scoreText,
        clockText: leadInfo?.statusDetail || `${summary.liveCount} live`,
        paceText: `${summary.wonCount} Won · ${summary.liveCount} Live${summary.upcomingCount > 0 ? ` · ${summary.upcomingCount} Upcoming` : ''}`,
        trendLabel: summary.trendLabel || 'Live Parlay',
        coverTone: summary.trendTone || 'neutral',
        liveWinProb: summary.liveParlayWinProb,
        remainingMinutes: minRem,
        isCrunchTime: minRem <= 5.0,
        game: leadGame || null,
      });
    }
  }

  return items.sort((a, b) => {
    if (a.isCrunchTime !== b.isCrunchTime) return a.isCrunchTime ? -1 : 1;
    if (a.remainingMinutes !== b.remainingMinutes) return a.remainingMinutes - b.remainingMinutes;
    if (a.locked !== b.locked) return a.locked ? -1 : 1;
    return (a.slateRank || 99) - (b.slateRank || 99);
  });
};

const LiveSweatStrip = ({ items = [], onSelectGame = null, onOpenParlays = null }) => {
  const [collapsed, setCollapsed] = useState(false);

  if (!Array.isArray(items) || items.length === 0) return null;

  const winningCount = items.filter((i) => i.coverTone === 'win').length;
  const crunchCount = items.filter((i) => i.isCrunchTime).length;

  return (
    <section
      aria-label="Live Sweat active picks"
      className="sticky top-2 z-30 rounded-2xl border border-rose-500/35 bg-slate-950/92 backdrop-blur-md shadow-xl px-3.5 py-2.5 space-y-2.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 font-black uppercase tracking-wider text-rose-300">
            <span className="w-2 h-2 rounded-full bg-rose-400 animate-pulse" aria-hidden="true" />
            Live Sweat ({items.length})
          </span>
          <span className="text-slate-400">
            {winningCount} trending win
            {crunchCount > 0 ? ` · ${crunchCount} in crunch time (<5m)` : ''}
          </span>
        </div>

        <button
          type="button"
          aria-expanded={!collapsed}
          onClick={() => setCollapsed((v) => !v)}
          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700/80 text-[11px] font-semibold text-slate-300 cursor-pointer transition"
        >
          <span>{collapsed ? 'Show Live Cards' : 'Minimize'}</span>
          {collapsed ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronUp size={13} aria-hidden="true" />}
        </button>
      </div>

      {!collapsed && (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5">
          {items.map((item) => {
            const badgeCls = TONE_BADGE[item.coverTone] || TONE_BADGE.neutral;
            const pctStr =
              item.liveWinProb != null && Number.isFinite(Number(item.liveWinProb))
                ? ` ${Math.round(Number(item.liveWinProb) * 100)}%`
                : '';
            const handleClick = () => {
              if (item.kind === 'parlay') onOpenParlays?.();
              else if (item.game) onSelectGame?.(item.game);
            };
            return (
              <button
                key={item.id}
                type="button"
                onClick={handleClick}
                className="text-left rounded-xl border border-slate-800 hover:border-slate-600 bg-slate-900/85 hover:bg-slate-900 p-2.5 transition cursor-pointer space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-300 font-mono font-bold shrink-0">
                      {item.badgeLabel}
                    </span>
                    <span className="font-bold text-white truncate">{item.title}</span>
                  </div>
                  {item.isCrunchTime && (
                    <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full bg-amber-500/20 border border-amber-400/45 text-[10px] font-extrabold text-amber-200 shrink-0">
                      <Flame size={10} aria-hidden="true" />
                      CRUNCH
                    </span>
                  )}
                </div>

                <div className="flex items-center justify-between gap-2 text-[11px] text-slate-300">
                  <span className="truncate font-mono">{item.scoreText}</span>
                  <span className="text-rose-300 font-semibold shrink-0">{item.clockText}</span>
                </div>

                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span className="text-slate-400 truncate">{item.paceText}</span>
                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] font-bold shrink-0 ${badgeCls}`}>
                    {item.coverTone === 'win' ? (
                      <TrendingUp size={10} aria-hidden="true" />
                    ) : item.coverTone === 'loss' ? (
                      <TrendingDown size={10} aria-hidden="true" />
                    ) : (
                      <Activity size={10} aria-hidden="true" />
                    )}
                    <span>{`${item.trendLabel}${pctStr}`}</span>
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
};

export default LiveSweatStrip;
