import { describe, expect, it } from 'vitest';
import { cacheKey, isCacheFresh, loadCache, saveCache } from '../../utils/httpCache';
import { buildLiveSweatItems } from './LiveSweatStrip';
import { summarizeDataHealth } from './TodayDataHealthStrip';
import { evaluateActualBetLive } from '../../utils/actualBetLiveTracker';
import {
  buildCachedAnalysisResult,
  buildKenpomBookmarklet,
  dedupeMovementTags,
  dedupeBoardGames,
  explainPickPlainly,
  fetchWithRetry,
  formatTeamWithRecord,
  getBetTimingGuidance,
  getCloseCallTargetText,
  getConfidenceMeta,
  getLiveGameStatus,
  getOutcomeOutlineClasses,
  getParlayTimingGuidance,
  getRecEv,
  getRecQualityScore,
  hasTop6RiskFlag,
  lookupTopPickForGame,
  makeMatchupKey,
  mapTopPicksPayload,
  mergeLiveScoresIntoBoard,
  normLiveTeamKey,
  officialSlatePlays,
  getPlayCardWhySignals,
  getSimulatedBetPayout,
  sortPlaysByLivePriority,
  summarizeParlayLiveStatus,
  normalizeBoardTeamKey,
  normalizeMovementTag,
  resolveMatchupRecords,
} from './todayHelpers';

describe('Today recommendations', () => {
  it('preserves a zero EV and reads a percentage when EV is absent', () => {
    expect(getRecEv({ ev: 0, edge: '8%' })).toBe(0);
    expect(getRecEv({ edge: '8%' })).toBeCloseTo(.08);
  });

  it('honors a publisher exclusion and flags reverse steam', () => {
    expect(hasTop6RiskFlag({ top6_eligible: false })).toBe(true);
    expect(hasTop6RiskFlag({ movement_tags: ['reverse_steam=2'] })).toBe(true);
    expect(hasTop6RiskFlag({ movement_tags: [] })).toBe(false);
  });

  it('matches neutral-site games across providers with reversed team ordering', () => {
    const game = { day_et: '2026-11-20', home_team: 'Temple', away_team: 'Penn' };
    const key = makeMatchupKey(game.day_et, game.home_team, game.away_team);
    expect(lookupTopPickForGame(game, {}, { [key]: { id: 'pick' } })).toEqual({ id: 'pick' });
  });

  it('labels Smart Risk picks and sharp-line tags in plain language', () => {
    const conf = getConfidenceMeta({ is_smart_risk: true, confidence_0_100: 46 });
    expect(conf.tier).toBe('SMART_RISK');
    expect(conf.label).toBe('Higher risk');
    expect(normalizeMovementTag('sharp_price_edge').label).toBe('Beats sharp books');
    expect(normalizeMovementTag('smart_risk_high_return').label).toBe('Higher risk · 0.5u');
  });

  it('ranks competitive spreads and 3-of-3 consensus ahead of blowouts', () => {
    const comp = getRecQualityScore({ bet_type: 'SPREAD', side: 'home', market_line: -8.5, ev: 0.045, win_prob_lb10: 0.53, conviction_sources: 3 });
    const blowout = getRecQualityScore({ bet_type: 'SPREAD', side: 'home', market_line: -23.5, ev: 0.045, win_prob_lb10: 0.53, conviction_sources: 1 });
    expect(comp).toBeGreaterThan(blowout);

    const coreConsensus = getRecQualityScore({
      bet_type: 'SPREAD',
      side: 'away',
      market_line: 1.5,
      ev: 0.05,
      win_prob_lb10: 0.523,
      conviction_sources: 3,
      is_smart_risk: false,
      risk_tier: 'CORE',
    });
    const smartRiskLow = getRecQualityScore({
      bet_type: 'SPREAD',
      side: 'home',
      market_line: -1.5,
      ev: 0.0736,
      win_prob_lb10: 0.513,
      conviction_sources: 0,
      is_smart_risk: true,
      risk_tier: 'SMART_RISK',
      movement_tags: ['smart_risk_high_return', 'sharp_price_edge'],
    });
    expect(coreConsensus).toBeGreaterThan(smartRiskLow);
  });

  it('tracks 1H bets against the 20-minute first half clock instead of 40-minute full game', () => {
    const game = {
      sport: 'NCAAM',
      status: 'LIVE',
      period: 1,
      clock: '2:36',
      away_team: 'Charlotte 49ers',
      home_team: 'Florida Gulf Coast Eagles',
      away_score: 32,
      home_score: 25,
    };
    const rec = {
      bet_type: 'TOTAL_1H',
      selection: '1H OVER 66.5',
      side: 'over',
      market_line: 66.5,
      fair_line: 69.0,
    };
    const live = getLiveGameStatus(game, rec, { fair_total: 147.0 });
    expect(live.progressPct).toBeGreaterThanOrEqual(85);
    expect(live.liveProjTotal).toBeGreaterThan(60);
    expect(live.liveProjTotal).toBeLessThan(72);
    expect(live.trendDetail).toContain('2.6 min in 1H');
    expect(live.liveWinProb).toBeLessThan(0.75);
  });

  it('applies learned 47/53 CBB curve, late fouling surge, blowout drag, and OT bump dynamically', () => {
    // 1. Halftime 47/53 curve projects higher than naive 50/50
    const half47 = getLiveGameStatus(
      {
        sport: 'NCAAM',
        status: 'HALFTIME',
        home_team: 'Duke',
        away_team: 'UNC',
        home_score: 35,
        away_score: 33,
        live_trend: { first_half_share: 0.47 },
      },
      { bet_type: 'TOTAL', selection: 'OVER 143.5', side: 'over', market_line: 143.5 },
      { fair_total: 144.0 }
    );
    const half50 = getLiveGameStatus(
      {
        sport: 'NCAAM',
        status: 'HALFTIME',
        home_team: 'Duke',
        away_team: 'UNC',
        home_score: 35,
        away_score: 33,
        live_trend: { first_half_share: 0.5 },
      },
      { bet_type: 'TOTAL', selection: 'OVER 143.5', side: 'over', market_line: 143.5 },
      { fair_total: 144.0 }
    );
    expect(half47.liveProjTotal).toBeGreaterThan(half50.liveProjTotal + 3);

    // 2. Tight game with 2:00 left gets late-foul surge + OT chance; blowout gets negative drag
    const tightLate = getLiveGameStatus(
      {
        sport: 'NCAAM',
        status: 'LIVE',
        period: 2,
        clock: '2:00',
        home_team: 'Duke',
        away_team: 'UNC',
        home_score: 70,
        away_score: 68,
        live_trend: { late_foul_boost_pts: 4.0, ot_prob_scale: 1.0, ot_extra_pts: 15.5 },
      },
      { bet_type: 'TOTAL', selection: 'OVER 144.5', side: 'over', market_line: 144.5 },
      { fair_total: 144.0 }
    );
    const blowoutLate = getLiveGameStatus(
      {
        sport: 'NCAAM',
        status: 'LIVE',
        period: 2,
        clock: '2:00',
        home_team: 'Duke',
        away_team: 'UNC',
        home_score: 82,
        away_score: 56,
        live_trend: { late_blowout_drag_pts: 3.0, ot_prob_scale: 1.0 },
      },
      { bet_type: 'TOTAL', selection: 'OVER 144.5', side: 'over', market_line: 144.5 },
      { fair_total: 144.0 }
    );
    expect(tightLate.latePaceAdj).toBeGreaterThan(0.5);
    expect(tightLate.otProb).toBeGreaterThan(0.05);
    expect(blowoutLate.latePaceAdj).toBeLessThan(-0.5);
    expect(tightLate.liveProjTotal).toBeGreaterThan(blowoutLate.liveProjTotal + 3);

    // 3. 1H bet automatically grades as WON at Halftime
    const half1H = getLiveGameStatus(
      {
        sport: 'NCAAM',
        status: 'HALFTIME',
        home_team: 'FGCU',
        away_team: 'Charlotte',
        home_score: 30,
        away_score: 38,
      },
      { bet_type: 'TOTAL_1H', selection: '1H OVER 66.5', side: 'over', market_line: 66.5 }
    );
    expect(half1H.trendVerdict).toBe('WON');
    expect(half1H.liveWinProb).toBe(1);

    // 4. 1H bet in 2nd half settles immediately when home_score_1h/away_score_1h exist (LOST case -> 34+28=62 < 66.5)
    const half1HIn2HLoss = getLiveGameStatus(
      {
        sport: 'NCAAM',
        status: 'IN_PROGRESS',
        period: 2,
        clock: '19:39',
        home_team: 'Florida Gulf Coast Eagles',
        away_team: 'Charlotte 49ers',
        home_score: 31,
        away_score: 37,
        home_score_1h: 28,
        away_score_1h: 34,
      },
      { bet_type: 'TOTAL_1H', selection: '1H OVER 66.5', side: 'over', market_line: 66.5 }
    );
    expect(half1HIn2HLoss.trendVerdict).toBe('LOST');
    expect(half1HIn2HLoss.isBetSettled).toBe(true);
    expect(half1HIn2HLoss.coverTone).toBe('loss');

    // 5. 1H bet in 2nd half WITHOUT 1H scores enters PENDING_1H and never renders "null"
    const half1HNo1HScores = getLiveGameStatus(
      {
        sport: 'NCAAM',
        status: 'IN_PROGRESS',
        period: 2,
        clock: '19:39',
        home_team: 'Florida Gulf Coast Eagles',
        away_team: 'Charlotte 49ers',
        home_score: 31,
        away_score: 37,
      },
      { bet_type: 'TOTAL_1H', selection: '1H OVER 66.5', side: 'over', market_line: 66.5 }
    );
    expect(half1HNo1HScores.trendVerdict).toBe('PENDING_1H');
    expect(half1HNo1HScores.trendDetail).not.toContain('null');
  });

  it('computes pre-game When to Bet guidance from sharp-book edge, injuries, public splits, and clock', () => {
    const nowMs = Date.parse('2026-11-23T17:00:00Z');
    const tipIn = (mins) => new Date(nowMs + mins * 60000).toISOString();

    // 1. Sharp-book advantage -> Bet Now
    const sharpTiming = getBetTimingGuidance(
      {
        bet_type: 'TOTAL',
        selection: 'UNDER 154.5',
        side: 'under',
        book: 'DraftKings',
        sharp_edge_pts: 1.5,
        movement_tags: ['sharp_price_edge'],
      },
      { start_time: tipIn(180), status: 'SCHEDULED' },
      null,
      nowMs
    );
    expect(sharpTiming.action).toBe('BET_NOW');
    expect(sharpTiming.label).toBe('Bet Now');
    expect(sharpTiming.reason).toContain('1.5 pts');

    // 2. Questionable injury > 60m out -> Wait · Check Lineups (OUT does not block)
    const waitTiming = getBetTimingGuidance(
      {
        bet_type: 'SPREAD',
        selection: 'Duke -4.5',
        side: 'home',
        sharp_edge_pts: 1.0,
        signals: { injuries: [{ player: 'Caleb Foster', status: 'Questionable' }] },
      },
      { start_time: tipIn(180), status: 'SCHEDULED' },
      null,
      nowMs
    );
    expect(waitTiming.action).toBe('WAIT_LINEUPS');
    expect(waitTiming.reason).toContain('Caleb Foster');

    const outTiming = getBetTimingGuidance(
      {
        bet_type: 'SPREAD',
        selection: 'Duke -4.5',
        side: 'home',
        sharp_edge_pts: 1.0,
        signals: { injuries: [{ player: 'Bench Guard', status: 'Out' }] },
      },
      { start_time: tipIn(180), status: 'SCHEDULED' },
      null,
      nowMs
    );
    expect(outTiming.action).toBe('BET_NOW');

    // 3. Auto-flips backend MONITOR / WAIT_LINEUPS to BET_NOW when tipoff <= 60m
    const flippedTiming = getBetTimingGuidance(
      {
        bet_type: 'TOTAL',
        selection: 'OVER 141.5',
        side: 'over',
        bet_timing: {
          action: 'MONITOR',
          label: 'Monitor · May Improve',
          short_label: 'Monitor',
          tone: 'blue',
          reason: 'Early no rush',
        },
      },
      { start_time: tipIn(35), status: 'SCHEDULED' },
      null,
      nowMs
    );
    expect(flippedTiming.action).toBe('BET_NOW');
    expect(flippedTiming.drivers).toContain('tipoff_imminent');

    // 4. Opposite public ticket wave -> Monitor
    const monitorTiming = getBetTimingGuidance(
      {
        bet_type: 'SPREAD',
        selection: 'Seton Hall +6.5',
        signals: {
          public_splits: { SPREAD: { HOME: { bet_pct: 70 }, AWAY: { bet_pct: 30 } } },
        },
      },
      { start_time: tipIn(150), home_team: 'Villanova', away_team: 'Seton Hall', status: 'SCHEDULED' },
      null,
      nowMs
    );
    expect(monitorTiming.action).toBe('MONITOR');
    expect(monitorTiming.reason).toContain('70%');

    // 5. 3-of-3 conviction -> MONITOR when >3h out, Bet Now inside 3h; live / final / started -> null
    const earlyConvTiming = getBetTimingGuidance(
      { bet_type: 'TOTAL', selection: 'UNDER 144.5', side: 'under', conviction_sources_total: 3 },
      { start_time: tipIn(260), status: 'SCHEDULED' },
      null,
      nowMs
    );
    expect(earlyConvTiming.action).toBe('MONITOR');
    const convTiming = getBetTimingGuidance(
      { bet_type: 'TOTAL', selection: 'UNDER 144.5', side: 'under', conviction_sources_total: 3 },
      { start_time: tipIn(150), status: 'SCHEDULED' },
      null,
      nowMs
    );
    expect(convTiming.action).toBe('BET_NOW');
    expect(getBetTimingGuidance({ bet_type: 'TOTAL' }, { start_time: tipIn(30), status: 'LIVE' }, null, nowMs)).toBeNull();
    expect(getBetTimingGuidance({ bet_type: 'TOTAL' }, { start_time: tipIn(-5), status: 'SCHEDULED' }, null, nowMs)).toBeNull();
  });

  it('builds consistent red/green/push outline classes across official bets and Close Call leans', () => {
    const betWin = getOutcomeOutlineClasses('WON', 'bet');
    expect(betWin.outcome).toBe('WON');
    expect(betWin.cardCls).toContain('border-emerald-500/80');
    expect(betWin.cardCls).not.toContain('border-dashed');
    expect(betWin.rowCls).toContain('bg-emerald-950/40');
    expect(betWin.stripeCls).toContain('border-l-emerald-400');

    expect(getOutcomeOutlineClasses('WIN', 'bet').outcome).toBe('WON');
    expect(getOutcomeOutlineClasses('WON (partial)', 'bet').outcome).toBe('WON');

    const betLoss = getOutcomeOutlineClasses('LOST', 'bet');
    expect(betLoss.outcome).toBe('LOST');
    expect(betLoss.cardCls).toContain('border-rose-500/80');
    expect(betLoss.stripeCls).toContain('border-l-rose-400');
    expect(getOutcomeOutlineClasses('LOSE', 'bet').outcome).toBe('LOST');

    const betPush = getOutcomeOutlineClasses('PUSH', 'bet');
    expect(betPush.outcome).toBe('PUSH');
    expect(betPush.cardCls).toContain('border-slate-500/75');

    const betPending = getOutcomeOutlineClasses('PENDING', 'bet');
    expect(betPending.outcome).toBeNull();
    expect(betPending.stripeCls).toBe('');

    const leanWin = getOutcomeOutlineClasses('WON', 'lean');
    expect(leanWin.outcome).toBe('WON');
    expect(leanWin.cardCls).toContain('border-dashed');
    expect(leanWin.cardCls).toContain('border-emerald-400/75');
    expect(leanWin.badgeCls).toContain('border-dashed');

    const leanLoss = getOutcomeOutlineClasses('LOST', 'lean');
    expect(leanLoss.outcome).toBe('LOST');
    expect(leanLoss.cardCls).toContain('border-dashed');
    expect(leanLoss.cardCls).toContain('border-rose-400/75');

    const leanPending = getOutcomeOutlineClasses(null, 'lean');
    expect(leanPending.outcome).toBeNull();
    expect(leanPending.cardCls).toContain('border-slate-800');
  });

  it('resolves When-to-Bet guidance for multi-leg parlays', () => {
    const nowMs = Date.parse('2026-11-24T17:00:00Z');
    const tipIn = (mins) => new Date(nowMs + mins * 60000).toISOString();

    // 1. Honors backend MONITOR outside imminent window, escalates <= 60m to BET_NOW
    const backendMon = getParlayTimingGuidance(
      {
        outcome: 'PENDING',
        bet_timing: {
          action: 'MONITOR',
          label: 'Monitor · May Improve',
          short_label: 'Monitor',
          tone: 'blue',
          reason: 'No rush yet.',
          drivers: ['early_no_rush'],
        },
        legs: [{ start_time: tipIn(240) }, { start_time: tipIn(300) }],
      },
      nowMs
    );
    expect(backendMon.action).toBe('MONITOR');

    const flippedSoon = getParlayTimingGuidance(
      {
        outcome: 'PENDING',
        bet_timing: {
          action: 'MONITOR',
          label: 'Monitor · May Improve',
          reason: 'Old monitor reason',
        },
        legs: [{ start_time: tipIn(40) }, { start_time: tipIn(180) }],
      },
      nowMs
    );
    expect(flippedSoon.action).toBe('BET_NOW');
    expect(flippedSoon.drivers).toContain('tipoff_imminent');

    // 2. Fallback leg aggregation follows WAIT_LINEUPS > BET_NOW > MONITOR precedence
    const aggWait = getParlayTimingGuidance(
      {
        outcome: 'PENDING',
        legs: [
          {
            team_pick: 'Duke -4.5',
            bet_type: 'SPREAD',
            start_time: tipIn(200),
            sharp_edge_pts: 1.0,
            movement_tags: ['sharp_price_edge'],
          },
          {
            team_pick: 'UNC ML',
            bet_type: 'MONEYLINE',
            start_time: tipIn(250),
            signals: { injuries: [{ player: 'Center', status: 'Questionable' }] },
          },
        ],
      },
      nowMs
    );
    expect(aggWait.action).toBe('WAIT_LINEUPS');
    expect(aggWait.reason).toContain('UNC ML');

    const aggNow = getParlayTimingGuidance(
      {
        outcome: 'PENDING',
        legs: [
          { team_pick: 'UConn ML', bet_type: 'MONEYLINE', start_time: tipIn(300) },
          {
            team_pick: 'Kansas ML',
            bet_type: 'MONEYLINE',
            start_time: tipIn(300),
            sharp_edge_pts: 0.8,
            movement_tags: ['sharp_price_edge'],
          },
        ],
      },
      nowMs
    );
    expect(aggNow.action).toBe('BET_NOW');
    expect(aggNow.reason).toContain('Kansas ML');

    // 3. Returns null when any leg already started or parlay is decided
    expect(
      getParlayTimingGuidance(
        { outcome: 'PENDING', legs: [{ start_time: tipIn(-5) }, { start_time: tipIn(120) }] },
        nowMs
      )
    ).toBeNull();
    expect(
      getParlayTimingGuidance(
        { outcome: 'LOST', legs: [{ start_time: tipIn(120) }, { start_time: tipIn(180) }] },
        nowMs
      )
    ).toBeNull();
  });

  it('deduplicates Action Network vs ESPN NCAAM team variants and preserves richer priced rows', () => {
    expect(normalizeBoardTeamKey("St. Peter's")).toBe(normalizeBoardTeamKey("Saint Peter's"));
    expect(normalizeBoardTeamKey('SE Louisiana')).toBe(normalizeBoardTeamKey('Southeastern Louisiana'));
    expect(normalizeBoardTeamKey('Grambling State')).toBe(normalizeBoardTeamKey('Grambling'));
    expect(normalizeBoardTeamKey('Warner Southern')).toBe(normalizeBoardTeamKey('Warner Royals'));
    expect(normalizeBoardTeamKey("Michigan St.")).not.toBe(normalizeBoardTeamKey("Michigan Saint"));

    const deduped = dedupeBoardGames([
      { id: 'espn:ncaam:1', sport: 'NCAAM', day_et: '2026-11-25', away_team: "Saint Peter's", home_team: 'SE Louisiana' },
      { id: 'action:ncaam:1', sport: 'NCAAM', day_et: '2026-11-25', away_team: "St. Peter's", home_team: 'Southeastern Louisiana', home_spread: -4.5 },
      { id: 'espn:ncaam:2', sport: 'NCAAM', day_et: '2026-11-25', away_team: 'Warner Southern', home_team: 'Grambling State' },
      { id: 'action:ncaam:2', sport: 'NCAAM', day_et: '2026-11-25', away_team: 'Warner Royals', home_team: 'Grambling', total_line: 141.5 },
    ]);
    expect(deduped).toHaveLength(2);
    expect(deduped.map((g) => g.id)).toEqual(['action:ncaam:1', 'action:ncaam:2']);
  });

  it('builds a cached Details snapshot immediately from daily_top_picks metadata', () => {
    const game = {
      id: 'action:ncaam:99',
      home_team: 'Colorado',
      away_team: 'Grand Canyon',
      neutral_site: false,
      venue: 'CU Events Center',
    };
    const actionSnap = buildCachedAnalysisResult(game, {
      isActionable: true,
      rec: { selection: 'Colorado -4.5', bet_type: 'SPREAD', price: -110 },
      context: { fair_spread_home: -6.5, fair_total: 144.0 },
      analyzedAt: '2026-11-25T15:00:00Z',
    });
    expect(actionSnap._fromCache).toBe(true);
    expect(actionSnap.recommendations).toHaveLength(1);
    expect(actionSnap.outputs.mu_spread).toBe(-6.5);
    expect(actionSnap.venue).toBe('CU Events Center');

    const passSnap = buildCachedAnalysisResult(game, {
      isActionable: false,
      reason: 'Line matches fair value',
      context: { fair_spread_home: -4.5 },
    });
    expect(passSnap._fromCache).toBe(true);
    expect(passSnap.recommendations).toEqual([]);
    expect(passSnap.block_reason).toBe('Line matches fair value');
  });

  it('retries transient 504/network failures once and does not retry 403 or aborted requests', async () => {
    let calls = 0;
    const recovered = await fetchWithRetry(
      async () => {
        calls += 1;
        if (calls === 1) {
          const err = new Error('Gateway Timeout');
          err.response = { status: 504 };
          throw err;
        }
        return { data: { ok: true } };
      },
      { retries: 1, delayMs: 0 }
    );
    expect(calls).toBe(2);
    expect(recovered.data.ok).toBe(true);

    let netCalls = 0;
    const recoveredNet = await fetchWithRetry(
      async () => {
        netCalls += 1;
        if (netCalls === 1) {
          throw new Error('Network Error');
        }
        return 'ok';
      },
      { retries: 1, delayMs: 0 }
    );
    expect(netCalls).toBe(2);
    expect(recoveredNet).toBe('ok');

    let forbiddenCalls = 0;
    await expect(
      fetchWithRetry(
        async () => {
          forbiddenCalls += 1;
          const err = new Error('Forbidden');
          err.response = { status: 403 };
          throw err;
        },
        { retries: 1, delayMs: 0 }
      )
    ).rejects.toThrow('Forbidden');
    expect(forbiddenCalls).toBe(1);

    let abortCalls = 0;
    await expect(
      fetchWithRetry(
        async () => {
          abortCalls += 1;
          const err = new Error('Canceled');
          err.name = 'CanceledError';
          err.code = 'ERR_CANCELED';
          throw err;
        },
        { retries: 1, delayMs: 0 }
      )
    ).rejects.toThrow('Canceled');
    expect(abortCalls).toBe(1);
  });

  it('maps top-picks payloads by event_id and neutral/reversed matchup key', () => {
    const { mapped, mappedByKey } = mapTopPicksPayload({
      'action:ncaam:123': {
        is_actionable: false,
        reason: 'Line matches fair value',
        analyzed_at: '2026-11-26T16:44:00Z',
        model_version: '2.4.3-november-spread',
        event: {
          day_et: '2026-11-26',
          home_team: 'Texas Longhorns',
          away_team: 'Georgetown Hoyas',
        },
        context: {
          closest_lean: { selection: 'OVER 154.5', ev: 0.012, edge_points: 1.1 },
        },
      },
      'action:ncaam:999': {
        is_actionable: true,
        locked: true,
        locked_at: '2026-11-30T14:00:00Z',
        locked_rank: 1,
        live_quote: { book: 'Caesars', line: 26.5, price: -110, status: 'MOVED_PAST' },
        rec: { selection: 'West Florida +28.5', market_line: 28.5, price: -110, book: 'Caesars' },
        event: {
          day_et: '2026-11-30',
          home_team: 'Florida State',
          away_team: 'West Florida',
        },
      },
    });
    expect(mapped['action:ncaam:123'].context.closest_lean.selection).toBe('OVER 154.5');
    expect(mapped['action:ncaam:999'].locked).toBe(true);
    expect(mapped['action:ncaam:999'].lockedAt).toBe('2026-11-30T14:00:00Z');
    expect(mapped['action:ncaam:999'].lockedRank).toBe(1);
    expect(mapped['action:ncaam:999'].liveQuote.status).toBe('MOVED_PAST');
    const directKey = makeMatchupKey('2026-11-26', 'Georgetown Hoyas', 'Texas Longhorns');
    expect(mappedByKey[directKey]).toBe(mapped['action:ncaam:123']);
    const swappedBoardRow = {
      id: 'espn:ncaam:999',
      day_et: '2026-11-26',
      home_team: 'Georgetown Hoyas',
      away_team: 'Texas Longhorns',
    };
    expect(lookupTopPickForGame(swappedBoardRow, mapped, mappedByKey)).toBe(mapped['action:ncaam:123']);
  });

  it('explains full-game and 1st-half spreads and totals in plain English', () => {
    const fgSpread = explainPickPlainly(
      {
        bet_type: 'SPREAD',
        selection: 'Purdue Fort Wayne Mastodons -3.5',
        market_line: -3.5,
        price: -104,
      },
      { home_team: 'Purdue Fort Wayne Mastodons', away_team: 'IU Indy Jaguars' }
    );
    expect(fgSpread.headline).toBe('Bet on Purdue Fort Wayne Mastodons to win by 4+ points');
    expect(fgSpread.howItWins).toContain('wins by 4 or more points');
    expect(fgSpread.shortRule).toBe('Must win by 4+ pts');

    const fgTotal = explainPickPlainly(
      {
        bet_type: 'TOTAL',
        selection: 'UNDER 144.5',
        side: 'under',
        market_line: 144.5,
        price: -110,
      },
      { home_team: 'Colorado Buffaloes', away_team: 'Washington Huskies' }
    );
    expect(fgTotal.headline).toBe('Combined Score UNDER 144.5 points');
    expect(fgTotal.howItWins).toContain('144 or fewer total points');
    expect(fgTotal.shortRule).toBe('Needs 144 or fewer total pts');

    const fhSpread = explainPickPlainly(
      {
        bet_type: 'SPREAD_1H',
        selection: '1H Colorado Buffaloes +4.5',
        market_line: 4.5,
        price: -105,
      },
      { home_team: 'Washington Huskies', away_team: 'Colorado Buffaloes' }
    );
    expect(fhSpread.headline).toContain('1st Half:');
    expect(fhSpread.headline).not.toContain('1H 1H');
    expect(fhSpread.howItWins).toContain('1st Half:');
    expect(fhSpread.howItWins).toContain('leads or trails at halftime by 4 points or fewer');
    expect(fhSpread.shortRule).toBe('1st Half: Can trail at halftime by up to 4 pts');

    const fhTotal = explainPickPlainly(
      {
        bet_type: 'TOTAL_1H',
        selection: '1H OVER 66.5',
        side: 'over',
        market_line: 66.5,
        price: -108,
      },
      { home_team: 'Duke Blue Devils', away_team: 'UNC Tar Heels' }
    );
    expect(fhTotal.headline).toBe('1st Half Combined Score OVER 66.5 points');
    expect(fhTotal.howItWins).toContain('1st Half:');
    expect(fhTotal.howItWins).toContain('67+ first-half points');
    expect(fhTotal.shortRule).toBe('1st Half: Needs 67+ combined pts');
  });

  it('deduplicates overlapping price-edge tags and filters raw diagnostic tags', () => {
    expect(
      dedupeMovementTags(['lagging_book_edge', 'top_down_spread_edge', 'disagree=1.0'], {
        isSmartRisk: false,
        maxTags: 2,
      })
    ).toEqual(['top_down_spread_edge']);

    expect(
      dedupeMovementTags(['lagging_book_edge', 'sharp_price_edge', 'rlm_confirmed', 'smart_risk_high_return'], {
        isSmartRisk: true,
        maxTags: 2,
      })
    ).toEqual(['sharp_price_edge', 'rlm_confirmed']);
  });

  it('derives fallback 0-100 confidence scores for Close Call leans and formats watch targets', () => {
    const med = getConfidenceMeta({ bet_type: 'SPREAD', win_prob: 0.542, ev: 0.014 });
    expect(med.tier).toBe('MEDIUM');
    expect(med.label).toBe('Medium');
    expect(med.score).toBe(67);
    expect(med.dotCls).toBe('bg-amber-400');

    const high = getConfidenceMeta({ bet_type: 'SPREAD', win_prob: 0.58, ev: 0.03 });
    expect(high.tier).toBe('HIGH');
    expect(high.label).toBe('High');
    expect(high.score).toBe(82);

    const low = getConfidenceMeta({ bet_type: 'SPREAD', win_prob: 0.54, ev: -0.01 });
    expect(low.tier).toBe('LOW');
    expect(low.label).toBe('Low');
    expect(low.score).toBe(49);

    expect(
      getCloseCallTargetText({
        bet_type: 'SPREAD',
        selection: 'Hampton Pirates +9.5',
        market_line: 9.5,
        fair_line: 8.0,
        edge_points: 1.5,
      })
    ).toBe('Watch for +10.5 or better (+1.0 pt)');

    expect(
      getCloseCallTargetText({
        bet_type: 'TOTAL',
        selection: 'OVER 145.5',
        market_line: 145.5,
        fair_line: 148.5,
        edge_points: 3.0,
      })
    ).toBe('Watch for 144.5 or lower (1.0 pt better)');
  });

  it('normalizes cache keys across param order and preserves SWR payloads + ETags', () => {
    const store = {};
    globalThis.localStorage = {
      getItem: (k) => (Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null),
      setItem: (k, v) => {
        store[k] = String(v);
      },
    };
    const keyA = cacheKey('/api/ncaam/publication-status', { date: '2026-11-29', days: 1 });
    const keyB = cacheKey('/api/ncaam/publication-status', { days: 1, date: '2026-11-29' });
    expect(keyA).toBe(keyB);
    saveCache('/api/ncaam/publication-status', { date: '2026-11-29' }, { status: 'rolling' }, 'W/"etag-1"');
    const loaded = loadCache('/api/ncaam/publication-status', { date: '2026-11-29' });
    expect(loaded.etag).toBe('W/"etag-1"');
    expect(loaded.payload).toEqual({ status: 'rolling' });

    // Second read uses MEM_CACHE (no JSON.parse needed) unless localStorage string changed
    const origParse = JSON.parse;
    JSON.parse = () => {
      throw new Error('should not re-parse unchanged localStorage payload');
    };
    try {
      const memHit = loadCache('/api/ncaam/publication-status', { date: '2026-11-29' });
      expect(memHit.payload).toEqual({ status: 'rolling' });
    } finally {
      JSON.parse = origParse;
    }

    expect(isCacheFresh({ at: new Date().toISOString() }, 60000)).toBe(true);
    expect(isCacheFresh({ at: new Date(Date.now() - 120000).toISOString() }, 60000)).toBe(false);
    expect(isCacheFresh(null, 60000)).toBe(false);
  });

  it('formats team W-L records cleanly and resolves from matchupProfile with team_stats fallback', () => {
    expect(formatTeamWithRecord('Duke Blue Devils', '7-1')).toBe('Duke Blue Devils (7-1)');
    expect(formatTeamWithRecord('Champion Christian', null)).toBe('Champion Christian');
    expect(formatTeamWithRecord('Champion Christian', '')).toBe('Champion Christian');
    expect(formatTeamWithRecord('Champion Christian', 'N/A')).toBe('Champion Christian');
    expect(formatTeamWithRecord('', '7-1')).toBe('');

    const fromProf = resolveMatchupRecords(
      { away_record: '1-5', home_record: '2-4' },
      { away_kenpom: { record: '4-4' }, home_kenpom: { record: '6-2' } },
      { team_stats: { away: { record: '3-3' }, home: { record: '5-1' } } }
    );
    expect(fromProf).toEqual({ awayRecord: '4-4', homeRecord: '6-2' });

    const fromCtx = resolveMatchupRecords(
      { away_record: '1-5', home_record: '2-4' },
      null,
      { team_stats: { away: { record: '3-3' }, home: { record: '5-1' } } }
    );
    expect(fromCtx).toEqual({ awayRecord: '3-3', homeRecord: '5-1' });

    const fromTopOrTorvik = resolveMatchupRecords(
      { away_record: '1-5', home_record: '2-4' },
      { away_record: '7-1', home_kenpom: {}, home_torvik: { record: '5-3' } },
      null
    );
    expect(fromTopOrTorvik).toEqual({ awayRecord: '7-1', homeRecord: '5-3' });
  });
});


it('uses the published ticket when a forecast for the same game has changed', () => {
  const ticket = { event_id: 'game', prediction_id: 'new', rank: 3, selection: 'Under 140',
    market_type: 'TOTAL', bet_line: 140, bet_price: -105, book: 'DraftKings' };
  const forecasts = { game: { rec: { prediction_id: 'old', selection: 'Over 141', ev: 0.2 } } };
  const plays = officialSlatePlays([ticket], [], forecasts);
  expect(plays[0].lockedRank).toBe(3);
  expect(plays[0].rec).toMatchObject({ selection: 'Under 140', price: -105 });
  expect(plays[0].rec.ev).toBeUndefined();
  expect(officialSlatePlays([], [], forecasts)).toEqual([]);
});


it('shows a live score delay until the Maryland feed supplies both scores', () => {
  const game = { sport: 'NCAAM', status: 'inprogress', home_team: 'Maryland Terrapins', away_team: 'American Eagles' };
  const pick = { bet_type: 'TOTAL', selection: 'UNDER 144.5', market_line: 144.5 };
  expect(getLiveGameStatus(game, pick)).toMatchObject({
    isLive: true, trendLabel: 'Waiting for live score', liveWinProb: null,
  });
  const live = getLiveGameStatus({ ...game, home_score: 58, away_score: 47, clock: '13:14', period: 2 }, pick);
  expect(live.trendLabel).toBe('Trending to Lose');
});

it('includes ready provisional picks with locked=false and lets locked tickets win on duplicate events', () => {
  const lockedTicket = {
    event_id: 'evt_locked',
    prediction_id: 'pred_locked',
    rank: 1,
    selection: 'Duke -4.5',
    market_type: 'SPREAD',
    bet_line: -4.5,
    bet_price: -110,
    book: 'DraftKings',
    locked_at: '2026-12-03T18:00:00Z',
  };
  const provisionalItems = [
    {
      event_id: 'evt_locked',
      prediction_id: 'pred_dup',
      selection: 'Duke -5.5',
      market_type: 'SPREAD',
      bet_line: -5.5,
      bet_price: -115,
      book: 'FanDuel',
    },
    {
      event_id: 'evt_ready',
      prediction_id: 'pred_ready',
      selection: 'UC Davis +5.5',
      market_type: 'SPREAD',
      bet_line: 5.5,
      bet_price: -110,
      book: 'FanDuel',
      computed_at: '2026-12-03T17:22:00Z',
    },
  ];
  const forecasts = {
    evt_ready: {
      rec: { bet_type: 'SPREAD', selection: 'UC Davis +5.5', market_line: 5.5, price: -110, ev: 0.029 },
      context: { fair_spread_home: -3.5 },
      liveQuote: { book: 'FanDuel', line: 5.5, price: -110, status: 'SAME' },
    },
  };
  const plays = officialSlatePlays([lockedTicket], [], forecasts, provisionalItems);
  expect(plays).toHaveLength(2);
  expect(plays[0]).toMatchObject({ id: 'evt_locked', locked: true, lockedRank: 1 });
  expect(plays[0].rec).toMatchObject({ locked: true, selection: 'Duke -4.5', market_line: -4.5 });
  expect(plays[1]).toMatchObject({
    id: 'evt_ready',
    locked: false,
    lockedRank: null,
    lockedAt: null,
    context: { fair_spread_home: -3.5 },
  });
  expect(plays[1].rec).toMatchObject({
    locked: false,
    selection: 'UC Davis +5.5',
    market_line: 5.5,
    price: -110,
    book: 'FanDuel',
    bet_type: 'SPREAD',
  });
});

describe('KenPom bookmarklet extraction', () => {
  it('collects rows across all tbody elements with polite 2.5s sequential fetches, Retry-After backoff, 429 circuit breaker, and bonus DOM capture', () => {
    const uri = buildKenpomBookmarklet('https://basement-bets.vercel.app');
    expect(uri.startsWith('javascript:')).toBe(true);
    // Ensure minified bookmarklet body is valid JS syntax
    expect(() => new Function(uri.slice('javascript:'.length))).not.toThrow();
    expect(uri).toContain("querySelectorAll('tbody')");
    expect(uri).toContain("querySelectorAll('tbody tr')");
    expect(uri).not.toContain("t.querySelector('tbody')");
    expect(uri).toContain("t.querySelector('thead')");
    expect(uri).not.toContain('Promise.all');
    expect(uri).toContain("Accept:'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'");
    expect(uri).toContain("get('Retry-After')");
    expect(uri).toContain('delay(2500)');
    expect(uri).toContain("r.status==='http_429'");
    expect(uri).toContain("'http_429_skipped'");
    expect(uri).toContain("'/hca.php'");
    expect(uri).not.toContain("'/home.php'");
    expect(uri).toContain("'/refs.php'");
    expect(uri).toContain('stats.php');
    expect(uri).toContain("status:'login_redirect'");
    expect(uri).toContain('var hasRealTable=');
    expect(uri.indexOf('grabTsv(doc,maxRows)')).toBeLessThan(uri.indexOf("status:'login_required'"));
    expect(uri).toContain('resp.status===429');
    expect(uri).toContain('_kp_meta:meta');
    expect(uri).toContain('input[type="password"]');
  });
});

describe('Cover-probability quality weighting & retail-lag timing copy', () => {
  it('weights calibrated cover probability higher at equal EV', () => {
    const lowCov = { bet_type: 'SPREAD', side: 'home', market_line: -4.5, ev: 0.04, win_prob: 0.535, win_prob_lb10: 0.521 };
    const highCov = { bet_type: 'SPREAD', side: 'home', market_line: -4.5, ev: 0.04, win_prob: 0.575, win_prob_lb10: 0.545 };
    expect(getRecQualityScore(highCov)).toBeGreaterThan(getRecQualityScore(lowCov));
  });

  it('distinguishes retail consensus lag from sharp-book pricing in Bet Now timing copy', () => {
    const retailLag = getBetTimingGuidance(
      { bet_type: 'SPREAD', book: 'DraftKings', selection: 'Queens -7.5', movement_tags: ['lagging_book_edge'] },
      null,
      null
    );
    expect(retailLag.action).toBe('BET_NOW');
    expect(retailLag.reason).toContain('lagging behind market consensus');
    expect(retailLag.reason).not.toContain('sharp books');
  });
});

describe('Live scoreboard merging and alias normalization', () => {
  it('merges live scores across ESPN aliases and preserves identity when unchanged', () => {
    expect(normLiveTeamKey('Long Beach State 49ers')).toBe(normLiveTeamKey('Long Beach State Beach'));
    expect(normLiveTeamKey('Loyola (IL) Ramblers')).toBe(normLiveTeamKey('Loyola Chicago Ramblers'));

    const board = [
      {
        id: 'action:ncaam:10',
        day_et: '2026-12-10',
        home_team: 'Illinois State Redbirds',
        away_team: 'Long Beach State 49ers',
        status: 'inprogress',
        home_score: null,
        away_score: null,
        final: null,
      },
      {
        id: 'action:ncaam:11',
        day_et: '2026-12-10',
        home_team: 'Howard Bison',
        away_team: 'Loyola (IL) Ramblers',
        status: 'scheduled',
        home_score: null,
        away_score: null,
        final: null,
      },
    ];

    const liveGames = [
      {
        espn_id: '401001',
        day_et: '2026-12-10',
        home_variants: ['illinoisstateredbirds', 'illinoisstate'],
        away_variants: ['longbeachstatebeach', 'longbeachstate'],
        live_status: 'IN_PROGRESS',
        final: false,
        home_score: 48,
        away_score: 44,
        period: 2,
        clock: '11:05',
        status_detail: '11:05 - 2nd',
      },
      {
        espn_id: '401002',
        day_et: '2026-12-10',
        home_variants: ['loyolachicagoramblers', 'loyolachicago'],
        away_variants: ['howardbison', 'howard'],
        live_status: 'HALFTIME',
        final: false,
        home_score: 36,
        away_score: 29,
        period: 1,
        clock: '0:00',
        status_detail: 'Halftime',
      },
    ];

    const merged = mergeLiveScoresIntoBoard(board, liveGames);
    expect(merged[0].home_score).toBe(48);
    expect(merged[0].away_score).toBe(44);
    expect(merged[0].status).toBe('IN_PROGRESS');
    expect(merged[0].clock).toBe('11:05');

    // Neutral-site orientation flip: Howard is home on board, away in ESPN -> scores flipped cleanly
    expect(merged[1].home_score).toBe(29);
    expect(merged[1].away_score).toBe(36);
    expect(merged[1].status).toBe('HALFTIME');

    // Repeating with identical payload returns the exact same reference
    const repeat = mergeLiveScoresIntoBoard(merged, liveGames);
    expect(repeat).toBe(merged);
  });
});

describe('summarizeParlayLiveStatus', () => {
  it('computes parlay trending win/loss, live scores, win prob, settled outcomes, and matchup fallback', () => {
    const gamesById = new Map([
      [
        'g1',
        {
          id: 'g1',
          day_et: '2026-12-10',
          home_team: 'Fordham Rams',
          away_team: 'Bryant Bulldogs',
          status: 'IN_PROGRESS',
          home_score: 62,
          away_score: 48,
          period: 2,
          clock: '8:00',
          total_line: 138.5,
          home_spread: -12.5,
        },
      ],
      [
        'g2',
        {
          id: 'g2',
          day_et: '2026-12-10',
          home_team: 'Iowa Hawkeyes',
          away_team: 'Iowa State Cyclones',
          status: 'IN_PROGRESS',
          home_score: 45,
          away_score: 52,
          period: 2,
          clock: '10:00',
          total_line: 146.5,
          home_spread: 4.5,
        },
      ],
      [
        'g3',
        {
          id: 'g3',
          day_et: '2026-12-10',
          home_team: 'Portland Pilots',
          away_team: 'Lamar Cardinals',
          status: 'FINAL',
          final: true,
          home_score: 88,
          away_score: 79,
        },
      ],
    ]);

    const gamesByMatchup = new Map([
      [
        makeMatchupKey('2026-12-10', 'Virginia Tech Hokies', 'Maryland-Eastern Shore Hawks'),
        {
          id: 'g4',
          day_et: '2026-12-10',
          home_team: 'Virginia Tech Hokies',
          away_team: 'Maryland-Eastern Shore Hawks',
          status: 'IN_PROGRESS',
          home_score: 30,
          away_score: 52,
          period: 2,
          clock: '6:00',
          total_line: 142.5,
          home_spread: -22.5,
        },
      ],
    ]);

    // 1. Both live legs ahead -> Trending Win
    const winParlay = summarizeParlayLiveStatus(
      [
        {
          event_id: 'g1',
          away_team: 'Bryant Bulldogs',
          home_team: 'Fordham Rams',
          team_pick: 'Fordham Rams -12.5',
          market_type: 'SPREAD',
          side: 'HOME',
          market_line: -12.5,
          win_prob: 0.56,
        },
        {
          event_id: 'g2',
          away_team: 'Iowa State Cyclones',
          home_team: 'Iowa Hawkeyes',
          team_pick: 'Iowa State Cyclones ML',
          market_type: 'MONEYLINE',
          side: 'AWAY',
          win_prob: 0.65,
        },
      ],
      gamesById,
      gamesByMatchup
    );
    expect(winParlay.hasLive).toBe(true);
    expect(winParlay.settledOutcome).toBeNull();
    expect(winParlay.trendTone).toBe('win');
    expect(winParlay.trendLabel).toBe('Trending Win');
    expect(winParlay.liveParlayWinProb).toBeGreaterThan(0.3);
    expect(winParlay.legs[0].liveInfo.pointsPerMinute).toBeGreaterThan(2);

    // 2. Matchup fallback + one leg losing -> Trending Loss
    const lossParlay = summarizeParlayLiveStatus(
      [
        {
          event_id: 'different-id',
          away_team: 'Maryland-Eastern Shore Hawks',
          home_team: 'Virginia Tech Hokies',
          start_time: '2026-12-11T00:00:00+00:00',
          team_pick: 'UNDER 142.5',
          market_type: 'TOTAL',
          side: 'UNDER',
          market_line: 142.5,
          win_prob: 0.55,
        },
        {
          event_id: 'g1',
          away_team: 'Bryant Bulldogs',
          home_team: 'Fordham Rams',
          team_pick: 'Bryant Bulldogs +12.5',
          market_type: 'SPREAD',
          side: 'AWAY',
          market_line: 12.5,
          win_prob: 0.52,
        },
      ],
      gamesById,
      gamesByMatchup
    );
    expect(lossParlay.legs[0].liveGame?.id).toBe('g4');
    expect(lossParlay.trendTone).toBe('loss');
    expect(lossParlay.trendLabel).toBe('Trending Loss');

    // 3. Settled WON leg + live leg -> 1 won · 1 live, combined prob reflects settled 1st leg
    const partialWon = summarizeParlayLiveStatus(
      [
        {
          event_id: 'g3',
          away_team: 'Lamar Cardinals',
          home_team: 'Portland Pilots',
          team_pick: 'Portland Pilots ML',
          market_type: 'MONEYLINE',
          side: 'HOME',
          win_prob: 0.6,
        },
        {
          event_id: 'g2',
          away_team: 'Iowa State Cyclones',
          home_team: 'Iowa Hawkeyes',
          team_pick: 'Iowa State Cyclones ML',
          market_type: 'MONEYLINE',
          side: 'AWAY',
          win_prob: 0.65,
        },
      ],
      gamesById,
      gamesByMatchup
    );
    expect(partialWon.wonCount).toBe(1);
    expect(partialWon.liveCount).toBe(1);
    expect(partialWon.settledOutcome).toBeNull();
    expect(partialWon.trendLabel).toBe('Trending Win');

    // 4. Settled LOST leg immediately settles the parlay as LOST
    const settledLoss = summarizeParlayLiveStatus(
      [
        {
          event_id: 'g3',
          away_team: 'Lamar Cardinals',
          home_team: 'Portland Pilots',
          team_pick: 'Lamar Cardinals ML',
          market_type: 'MONEYLINE',
          side: 'AWAY',
          win_prob: 0.45,
        },
        {
          event_id: 'g1',
          away_team: 'Bryant Bulldogs',
          home_team: 'Fordham Rams',
          team_pick: 'Fordham Rams -12.5',
          market_type: 'SPREAD',
          side: 'HOME',
          market_line: -12.5,
          win_prob: 0.56,
        },
      ],
      gamesById,
      gamesByMatchup
    );
    expect(settledLoss.settledOutcome).toBe('LOST');
    expect(settledLoss.liveParlayWinProb).toBe(0);
    expect(settledLoss.lostCount).toBe(1);
  });

  it('builds pinned Live Sweat items for active picks/parlays and sorts crunch-time (<5m) first', () => {
    const games = [
      {
        id: 'live-early',
        day_et: '2026-12-10',
        home_team: 'Duke Blue Devils',
        away_team: 'Virginia Cavaliers',
        status: 'IN_PROGRESS',
        home_score: 48,
        away_score: 40,
        period: 2,
        clock: '12:30',
      },
      {
        id: 'live-crunch',
        day_et: '2026-12-10',
        home_team: 'Kansas Jayhawks',
        away_team: 'Baylor Bears',
        status: 'IN_PROGRESS',
        home_score: 71,
        away_score: 70,
        period: 2,
        clock: '2:15',
      },
      {
        id: 'final-game',
        day_et: '2026-12-10',
        home_team: 'Gonzaga Bulldogs',
        away_team: 'Saint Marys Gaels',
        status: 'FINAL',
        final: true,
        home_score: 80,
        away_score: 72,
      },
    ];

    const topPlays = [
      {
        id: 'live-early',
        slateRank: 1,
        locked: true,
        game: games[0],
        rec: { selection: 'Duke Blue Devils -4.5', bet_type: 'SPREAD', side: 'HOME', market_line: -4.5, book: 'FanDuel' },
      },
      {
        id: 'live-crunch',
        slateRank: 2,
        locked: true,
        game: games[1],
        rec: { selection: 'OVER 138.5', bet_type: 'TOTAL', side: 'OVER', market_line: 138.5, book: 'DraftKings' },
      },
      {
        id: 'final-game',
        slateRank: 3,
        locked: true,
        game: games[2],
        rec: { selection: 'Gonzaga Bulldogs -3.5', bet_type: 'SPREAD', side: 'HOME', market_line: -3.5, book: 'DraftKings' },
      },
    ];

    const trackedParlays = [
      {
        id: 10,
        kind: 'ML2',
        is_locked: true,
        american_odds: 210,
        legs: [
          { event_id: 'live-early', team_pick: 'Duke Blue Devils -4.5', market_type: 'SPREAD', side: 'HOME', market_line: -4.5 },
          { event_id: 'final-game', team_pick: 'Gonzaga Bulldogs -3.5', market_type: 'SPREAD', side: 'HOME', market_line: -3.5 },
        ],
      },
    ];

    const sweat = buildLiveSweatItems({ topPlays, trackedParlays, games });
    expect(sweat).toHaveLength(3);
    expect(sweat[0].id).toContain('live-crunch');
    expect(sweat[0].isCrunchTime).toBe(true);
    expect(sweat[1].kind).toBe('single');
    expect(sweat[2].kind).toBe('parlay');
  });

  it('evaluates live score, pace, and trending status for open bets in Actuals', () => {
    const liveFeed = [
      {
        espn_id: '4018001',
        day_et: '2026-12-10',
        home_team: 'Portland Pilots',
        away_team: 'Lamar Cardinals',
        home_variants: ['portland pilots', 'portland'],
        away_variants: ['lamar cardinals', 'lamar'],
        live_status: 'IN_PROGRESS',
        final: false,
        home_score: 48,
        away_score: 56,
        period: 2,
        clock: '6:00',
        status_detail: '6:00 - 2nd Half',
      },
    ];

    const spreadBet = evaluateActualBetLive(
      {
        id: 1,
        status: 'PENDING',
        sport: 'NCAAM',
        bet_type: 'Spread',
        date: '2026-12-10',
        event_text: 'Lamar Cardinals @ Portland Pilots',
        selection: 'Lamar Cardinals -1.5',
      },
      liveFeed
    );
    expect(spreadBet).not.toBeNull();
    expect(spreadBet.isLive).toBe(true);
    expect(spreadBet.scoreText).toContain('Lamar Cardinals 56');
    expect(spreadBet.coverTone).toBe('win');

    const parlayBet = evaluateActualBetLive(
      {
        id: 2,
        status: 'OPEN',
        sport: 'NCAAM',
        bet_type: 'Parlay',
        date: '2026-12-10',
        selection: 'Lamar Cardinals -1.5 + Portland Pilots +15.5',
      },
      liveFeed
    );
    expect(parlayBet?.kind).toBe('parlay');
    expect(parlayBet?.isLive).toBe(true);
  });

  it('summarizes injury feed freshness fallback and missing-odds count in TodayDataHealthStrip', () => {
    const nowIso = new Date().toISOString();
    const healthRows = [
      { source: 'torvik', status: 'ok', last_success_at: nowIso },
      { source: 'haslametrics', status: 'ok', last_success_at: nowIso },
      { source: 'ncaa_net', status: 'ok', last_success_at: nowIso },
      { source: 'kenpom', status: 'ok', last_success_at: nowIso },
      { source: 'odds', status: 'ok', last_success_at: nowIso },
      {
        source: 'action_splits',
        status: 'ok',
        last_success_at: nowIso,
        notes: 'games=20 splits=40 refs=5 injuries=14',
      },
    ];
    const edges = [
      { id: 'g1', sport: 'NCAAM', home_spread: -3.5, total_line: 144.5, ml_home_odds: null, moneyline_home: null },
      { id: 'g2', sport: 'NCAAM', home_spread: null, total_line: null, ml_home_odds: null, moneyline_home: null },
    ];
    const summary = summarizeDataHealth(healthRows, edges, 'NCAAM');
    expect(summary.totalFeeds).toBe(7);
    expect(summary.activeFeedCount).toBe(7);
    expect(summary.bySource.injuries?.last_row_count).toBe(14);
    expect(summary.withOdds).toBe(1);
    expect(summary.missingOddsCount).toBe(1);
  });

  it('extracts up to 2 plain-English why signals for Best Bets cards', () => {
    const spreadSig = getPlayCardWhySignals(
      {
        bet_type: 'SPREAD',
        conviction_sources: 3,
        sharp_book: 'Pinnacle',
        sharp_edge_pts: 1.0,
        movement_tags: ['rlm_confirmed'],
      },
      null
    );
    expect(spreadSig).toEqual(['3/3 models agree', 'Beats Pinnacle +1.0']);

    const totalSig = getPlayCardWhySignals(
      {
        bet_type: 'TOTAL',
        movement_tags: ['sharp_backing', 'top_down_total_edge'],
      },
      { conviction_sources_total: 2 }
    );
    expect(totalSig).toEqual(['2/3 models agree', 'Sharp money aligned']);
  });

  it('computes simulated payout and prioritizes live -> upcoming -> final plays', () => {
    expect(getSimulatedBetPayout(-110, 'WON', 10)).toBeCloseTo(9.09, 2);
    expect(getSimulatedBetPayout(135, 'WON', 10)).toBeCloseTo(13.5, 2);
    expect(getSimulatedBetPayout(-110, 'LOST', 10)).toBe(-10);
    expect(getSimulatedBetPayout(-110, 'PUSH', 10)).toBe(0);
    expect(getSimulatedBetPayout(-110, null, 10)).toBeNull();

    const ordered = sortPlaysByLivePriority([
      {
        id: 'final',
        slateRank: 1,
        game: { sport: 'NCAAM', status: 'FINAL', home_score: 80, away_score: 70, home_team: 'Duke', away_team: 'UNC' },
        rec: { bet_type: 'SPREAD', selection: 'Duke -4.5', market_line: -4.5 },
      },
      {
        id: 'upcoming',
        slateRank: 2,
        game: { sport: 'NCAAM', status: 'PRE', home_team: 'Kansas', away_team: 'Baylor' },
        rec: { bet_type: 'SPREAD', selection: 'Kansas -3.5', market_line: -3.5 },
      },
      {
        id: 'live',
        slateRank: 3,
        game: { sport: 'NCAAM', status: 'LIVE', period: 2, clock: '10:00', home_score: 50, away_score: 48, home_team: 'UConn', away_team: 'Xavier' },
        rec: { bet_type: 'SPREAD', selection: 'UConn -2.5', market_line: -2.5 },
      },
    ]);
    expect(ordered.map((x) => x.id)).toEqual(['live', 'upcoming', 'final']);
  });
});
