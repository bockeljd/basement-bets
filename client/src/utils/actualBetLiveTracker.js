import { normalizeActualStatus } from './actualBetStatus';
import {
  getLiveGameStatus,
  liveTeamCandidateKeys,
  normLiveTeamKey,
} from '../components/today/todayHelpers';

const NCAAM_SPORTS = new Set([
  '',
  'NCAAM',
  'NCAAB',
  'CBB',
  'NCAA BASKETBALL',
  'COLLEGE BASKETBALL',
  'MENS COLLEGE BASKETBALL',
  "MEN'S COLLEGE BASKETBALL",
]);

const dateWindowSet = (rawDate) => {
  const s = String(rawDate || '').trim().slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return null;
  const base = new Date(`${s}T12:00:00Z`);
  if (!Number.isFinite(base.getTime())) return null;
  const prev = new Date(base.getTime() - 86400000).toISOString().slice(0, 10);
  const next = new Date(base.getTime() + 86400000).toISOString().slice(0, 10);
  return new Set([prev, s, next]);
};

export const indexLiveScoreGames = (liveGames = []) => {
  const list = Array.isArray(liveGames) ? liveGames.filter((g) => g && typeof g === 'object') : [];
  return list.map((g) => {
    const homeKeys = new Set([
      ...(Array.isArray(g.home_variants) ? g.home_variants : []),
      ...liveTeamCandidateKeys(g.home_team || ''),
    ].filter(Boolean));
    const awayKeys = new Set([
      ...(Array.isArray(g.away_variants) ? g.away_variants : []),
      ...liveTeamCandidateKeys(g.away_team || ''),
    ].filter(Boolean));
    return {
      ...g,
      _homeKeys: homeKeys,
      _awayKeys: awayKeys,
    };
  });
};

const parseMatchupTeams = (text) => {
  const raw = String(text || '').trim();
  if (!raw) return null;
  const m = raw.match(/(.+?)\s*(?:@|vs\.?|versus)\s*(.+)/i);
  if (!m) return null;
  const clean = (part) =>
    String(part || '')
      .split('|')[0]
      .replace(/^(?:Spread|ML|Moneyline|Total|Over\s*\/\s*Under|1H Spread|1H Total)\s*:\s*/i, '')
      .replace(/\s+[+\-−–]\d+(?:\.\d+)?\b.*$/, '')
      .replace(/\s+(?:over|under)\s+\d+(?:\.\d+)?\b.*$/i, '')
      .trim();
  const away = clean(m[1]);
  const home = clean(m[2]);
  return away && home ? { away, home } : null;
};

const parseLegMarket = (selectionText) => {
  const raw = String(selectionText || '').trim();
  const is1H = /\b(1H|1st\s*Half|First\s*Half)\b/i.test(raw);
  const cleaned = raw.replace(/\s*\([^)]*\)\s*$/g, '').trim();

  const totalMatch = cleaned.match(/\b(OVER|UNDER)\s+(\d+(?:\.\d+)?)\b/i);
  if (totalMatch) {
    const side = totalMatch[1].toUpperCase();
    const line = Number(totalMatch[2]);
    return {
      betType: is1H ? 'TOTAL_1H' : 'TOTAL',
      marketLine: Number.isFinite(line) ? line : null,
      side,
      selection: cleaned,
      teamHint: '',
    };
  }

  const mlMatch = cleaned.match(/^(.+?)\s+\b(?:ML|MONEYLINE)\b/i);
  if (mlMatch) {
    return {
      betType: 'ML',
      marketLine: null,
      side: null,
      selection: cleaned,
      teamHint: mlMatch[1].replace(/\b(1H|1st\s*Half|First\s*Half)\b/gi, '').trim(),
    };
  }

  const spreadMatch = cleaned.match(/^(.+?)\s+([+\-−–]\d+(?:\.\d+)?)\b/);
  if (spreadMatch) {
    const num = Number(spreadMatch[2].replace(/[−–]/g, '-'));
    return {
      betType: is1H ? 'SPREAD_1H' : 'SPREAD',
      marketLine: Number.isFinite(num) ? num : null,
      side: null,
      selection: cleaned,
      teamHint: spreadMatch[1].replace(/\b(1H|1st\s*Half|First\s*Half)\b/gi, '').trim(),
    };
  }

  return {
    betType: 'ML',
    marketLine: null,
    side: null,
    selection: cleaned,
    teamHint: cleaned.replace(/\b(1H|1st\s*Half|First\s*Half)\b/gi, '').trim(),
  };
};

const keysOverlap = (candKeys, targetSet) => {
  for (const k of candKeys) {
    if (k && targetSet.has(k)) return true;
  }
  return false;
};

const matchLiveGameForLeg = (indexedGames, matchupText, teamHint, dayWindow) => {
  if (!indexedGames.length) return null;
  const scoped =
    dayWindow && indexedGames.some((g) => dayWindow.has(String(g.day_et || '').slice(0, 10)))
      ? indexedGames.filter((g) => dayWindow.has(String(g.day_et || '').slice(0, 10)))
      : indexedGames;

  const pair = parseMatchupTeams(matchupText);
  if (pair) {
    const aKeys = liveTeamCandidateKeys(pair.away);
    const hKeys = liveTeamCandidateKeys(pair.home);
    const direct = scoped.filter((g) => keysOverlap(aKeys, g._awayKeys) && keysOverlap(hKeys, g._homeKeys));
    if (direct.length === 1) return { game: direct[0], swapped: false };
    const reverse = scoped.filter((g) => keysOverlap(aKeys, g._homeKeys) && keysOverlap(hKeys, g._awayKeys));
    if (reverse.length === 1) return { game: reverse[0], swapped: true };
  }

  if (teamHint) {
    const tKeys = liveTeamCandidateKeys(teamHint);
    const directKey = normLiveTeamKey(teamHint);
    const matches = scoped.filter((g) => {
      const homeHit = (directKey && g._homeKeys.has(directKey)) || keysOverlap(tKeys, g._homeKeys);
      const awayHit = (directKey && g._awayKeys.has(directKey)) || keysOverlap(tKeys, g._awayKeys);
      return homeHit || awayHit;
    });
    if (matches.length === 1) {
      return { game: matches[0], swapped: false };
    }
  }

  return null;
};

const buildGameAndRec = (matchedGame, swapped, parsedLeg) => {
  const homeTeam = swapped ? (matchedGame.away_team || 'Home') : (matchedGame.home_team || 'Home');
  const awayTeam = swapped ? (matchedGame.home_team || 'Away') : (matchedGame.away_team || 'Away');
  const homeScore = swapped ? matchedGame.away_score : matchedGame.home_score;
  const awayScore = swapped ? matchedGame.home_score : matchedGame.away_score;
  const home1H = swapped ? matchedGame.away_score_1h : matchedGame.home_score_1h;
  const away1H = swapped ? matchedGame.home_score_1h : matchedGame.away_score_1h;

  const gameObj = {
    id: matchedGame.espn_id ? `espn:ncaam:${matchedGame.espn_id}` : `${awayTeam}@${homeTeam}`,
    home_team: homeTeam,
    away_team: awayTeam,
    live_status: matchedGame.live_status,
    final: Boolean(matchedGame.final),
    home_score: homeScore,
    away_score: awayScore,
    home_score_1h: home1H,
    away_score_1h: away1H,
    period: matchedGame.period,
    clock: matchedGame.clock,
    status_detail: matchedGame.status_detail || '',
  };

  let side = parsedLeg.side;
  if (!side && parsedLeg.teamHint) {
    const tKeys = liveTeamCandidateKeys(parsedLeg.teamHint);
    const hKeys = matchedGame._homeKeys;
    const aKeys = matchedGame._awayKeys;
    const isH = swapped ? keysOverlap(tKeys, aKeys) : keysOverlap(tKeys, hKeys);
    const isA = swapped ? keysOverlap(tKeys, hKeys) : keysOverlap(tKeys, aKeys);
    if (isH && !isA) side = 'HOME';
    else if (isA && !isH) side = 'AWAY';
  }

  const recObj = {
    bet_type: parsedLeg.betType,
    market_type: parsedLeg.betType,
    selection: parsedLeg.selection,
    pick: parsedLeg.selection,
    market_line: parsedLeg.marketLine,
    side,
  };

  return { gameObj, recObj };
};

const formatLegPace = (liveInfo, parsedLeg) => {
  const lineStr =
    parsedLeg.marketLine !== null && parsedLeg.marketLine !== undefined
      ? Number(parsedLeg.marketLine).toFixed(1).replace(/\.0$/, '')
      : null;
  if ((parsedLeg.betType === 'TOTAL' || parsedLeg.betType === 'TOTAL_1H') && liveInfo.liveProjTotal != null) {
    return lineStr ? `Pace ${liveInfo.liveProjTotal.toFixed(1)} vs ${lineStr}` : `Pace ${liveInfo.liveProjTotal.toFixed(1)} pts`;
  }
  if (liveInfo.liveProjAwayScore != null && liveInfo.liveProjHomeScore != null) {
    return `Proj ${liveInfo.liveProjAwayScore}–${liveInfo.liveProjHomeScore}`;
  }
  if (liveInfo.pointsPerMinute != null) {
    return `${liveInfo.pointsPerMinute.toFixed(1)} pts/min`;
  }
  return liveInfo.coverText || liveInfo.statusDetail || '';
};

export const evaluateActualBetLive = (bet, liveGames = []) => {
  if (!bet || bet.category === 'Transaction') return null;
  if (normalizeActualStatus(bet.status) !== 'OPEN') return null;

  const sportUp = String(bet.sport || '').trim().toUpperCase();
  if (!NCAAM_SPORTS.has(sportUp)) return null;

  const indexed = indexLiveScoreGames(liveGames);
  if (!indexed.length) return null;

  const dayWindow = dateWindowSet(bet.date_et || bet.sort_date || bet.date || bet.placed_at);
  const rawSel = String(bet.display_selection || bet.selection || bet.description || '').trim();
  const rawEvent = String(bet.event_text || '').trim();
  const isParlay =
    String(bet.bet_type || '').toLowerCase().includes('parlay') || rawSel.includes(' + ');

  const legTexts = isParlay
    ? rawSel.split(/\s+\+\s+/).map((s) => s.trim()).filter(Boolean)
    : [rawSel];
  const eventTexts = rawEvent.includes(' + ')
    ? rawEvent.split(/\s+\+\s+/).map((s) => s.trim())
    : [rawEvent];

  const evaluatedLegs = [];
  for (let i = 0; i < legTexts.length; i += 1) {
    const legSel = legTexts[i];
    const parsedLeg = parseLegMarket(legSel);
    const matchupHint = eventTexts.length === legTexts.length ? eventTexts[i] : rawEvent || bet.description || '';
    const match = matchLiveGameForLeg(indexed, matchupHint, parsedLeg.teamHint, dayWindow);
    if (!match) {
      evaluatedLegs.push({ legSel, parsedLeg, liveInfo: null, gameObj: null });
      continue;
    }
    const { gameObj, recObj } = buildGameAndRec(match.game, match.swapped, parsedLeg);
    const liveInfo = getLiveGameStatus(gameObj, recObj);
    evaluatedLegs.push({ legSel, parsedLeg, liveInfo, gameObj });
  }

  const matched = evaluatedLegs.filter((l) => l.liveInfo && (l.liveInfo.isLive || l.liveInfo.isFinal || l.liveInfo.hasScore));
  if (!matched.length) return null;

  if (!isParlay && evaluatedLegs.length === 1) {
    const leg = matched[0];
    const info = leg.liveInfo;
    const away = leg.gameObj.away_team || 'Away';
    const home = leg.gameObj.home_team || 'Home';
    const scoreText = info.hasScore
      ? `${away} ${info.awayScore} – ${home} ${info.homeScore}`
      : `${away} @ ${home}`;
    return {
      kind: 'single',
      isLive: Boolean(info.isLive),
      isFinal: Boolean(info.isFinal),
      hasScore: Boolean(info.hasScore),
      scoreText,
      clockText: info.statusDetail || (info.isFinal ? 'Final' : info.isLive ? 'Live' : ''),
      paceText: formatLegPace(info, leg.parsedLeg),
      trendLabel: info.trendLabel || (info.isFinal ? 'Final' : 'Live'),
      coverTone: info.coverTone || 'neutral',
      liveWinProb: info.liveWinProb ?? null,
      trendVerdict: info.trendVerdict || null,
    };
  }

  let wonCount = 0;
  let lostCount = 0;
  let liveCount = 0;
  let tossingCount = 0;
  let prod = 1;
  let probUsed = false;

  for (const l of evaluatedLegs) {
    const info = l.liveInfo;
    if (!info) continue;
    const verdict = String(info.trendVerdict || '').toUpperCase();
    if (verdict === 'WON') {
      wonCount += 1;
      probUsed = true;
    } else if (verdict === 'LOST') {
      lostCount += 1;
      prod = 0;
      probUsed = true;
    } else if (verdict === 'PUSH') {
      probUsed = true;
    } else if (info.isLive) {
      liveCount += 1;
      if (info.coverTone === 'win') wonCount += 0; // live leg tracked separately
      else if (info.coverTone === 'tossup') tossingCount += 1;
      if (info.liveWinProb != null && Number.isFinite(Number(info.liveWinProb))) {
        prod *= Math.max(0.01, Math.min(0.99, Number(info.liveWinProb)));
        probUsed = true;
      }
    }
  }

  const anyLive = matched.some((l) => l.liveInfo.isLive);
  const allFinal = matched.length === evaluatedLegs.length && matched.every((l) => l.liveInfo.isFinal);

  let coverTone = 'neutral';
  let trendLabel = 'Live Parlay';
  if (lostCount > 0) {
    coverTone = 'loss';
    trendLabel = 'Parlay Lost';
  } else if (allFinal && wonCount > 0) {
    coverTone = 'win';
    trendLabel = 'Parlay Won';
  } else if (matched.some((l) => l.liveInfo.coverTone === 'loss')) {
    coverTone = 'loss';
    trendLabel = 'Trending Loss';
  } else if (matched.every((l) => l.liveInfo.trendVerdict === 'WON' || l.liveInfo.coverTone === 'win')) {
    coverTone = 'win';
    trendLabel = 'Trending Win';
  } else if (tossingCount > 0 || anyLive) {
    coverTone = 'tossup';
    trendLabel = 'Toss-up';
  }

  const lead = matched.find((l) => l.liveInfo.isLive) || matched[0];
  const scoreText = lead.liveInfo.hasScore
    ? `${lead.gameObj.away_team} ${lead.liveInfo.awayScore} – ${lead.gameObj.home_team} ${lead.liveInfo.homeScore}`
    : `${matched.length}/${evaluatedLegs.length} legs matched`;
  const parts = [];
  if (wonCount > 0) parts.push(`${wonCount} Won`);
  if (liveCount > 0) parts.push(`${liveCount} Live`);
  if (lostCount > 0) parts.push(`${lostCount} Lost`);
  const remUnmatched = evaluatedLegs.length - matched.length;
  if (remUnmatched > 0) parts.push(`${remUnmatched} Upcoming`);

  return {
    kind: 'parlay',
    isLive: anyLive,
    isFinal: allFinal,
    hasScore: matched.some((l) => l.liveInfo.hasScore),
    scoreText,
    clockText: lead.liveInfo.statusDetail || (anyLive ? `${liveCount} live` : 'Final'),
    paceText: parts.join(' · '),
    trendLabel,
    coverTone,
    liveWinProb: probUsed ? Number(Math.max(0, Math.min(1, prod)).toFixed(4)) : null,
    trendVerdict: lostCount > 0 ? 'LOST' : allFinal && wonCount > 0 ? 'WON' : null,
  };
};
