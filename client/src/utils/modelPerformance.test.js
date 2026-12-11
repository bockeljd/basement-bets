import { describe, expect, it } from 'vitest';
import {
  computeClvBreakdown,
  computeClvStats,
  computePerformanceDiagnostics,
  computeRowClvCents,
  formatLineAndOdds,
  formatMarketLabel,
  getModelSeries,
  getQualityRankScore,
  getNumericEdge,
  getSegmentStatusMeta,
  matchesModelSeries,
  normalizeMarketType,
  performanceGroup,
} from './modelPerformance';

describe('modelPerformance helpers', () => {
  it('does not present a point spread difference as expected return', () => {
    expect(getNumericEdge({edge_points: 2.5})).toBeNull();
    expect(getNumericEdge({edge_points: 2.5, ev_per_unit: 0.04})).toBe(0.04);
  });

  it('keeps parlay tickets separate from risk-tiered straight picks', () => {
    expect(performanceGroup({ market_type: 'ML', is_smart_risk: 'false' })).toBe('core');
    expect(performanceGroup({ market_type: 'ML', risk_tier: 'SMART_RISK' })).toBe('smart');
    expect(performanceGroup({ movement_tags: ['smart_risk_high_return'] })).toBe('smart');
    expect(performanceGroup({ market_type: 'Parlay', is_smart_risk: true })).toBe('parlays');
  });

  it('keeps 1H spread and total markets distinct and formats their labels and lines', () => {
    expect(normalizeMarketType('SPREAD_1H')).toBe('SPREAD_1H');
    expect(normalizeMarketType('TOTAL_1H')).toBe('TOTAL_1H');
    expect(normalizeMarketType('spreads')).toBe('SPREAD');
    expect(normalizeMarketType('totals')).toBe('TOTAL');

    expect(formatMarketLabel('SPREAD_1H')).toBe('1H Spread');
    expect(formatMarketLabel('TOTAL_1H')).toBe('1H Over / Under');
    expect(formatMarketLabel('NRFI')).toBe('NRFI');
    expect(formatMarketLabel('nrfi')).toBe('NRFI');
    expect(formatMarketLabel('yrfi')).toBe('YRFI');

    expect(
      formatLineAndOdds({
        market_type: 'SPREAD_1H',
        bet_line: -2.5,
        bet_price: -110,
      })
    ).toBe('-2.5 (-110)');

    expect(
      formatLineAndOdds({
        market_type: 'TOTAL_1H',
        bet_line: 66.5,
        bet_price: -108,
      })
    ).toBe('66.5 (-108)');
  });

  it('honors backend quality_score and applies the -0.015 Smart Risk penalty consistently', () => {
    expect(getQualityRankScore({ quality_score: 0.1234, ev_per_unit: 0.02 })).toBe(0.1234);

    const base = {
      market_type: 'SPREAD',
      side: 'home',
      selection: 'Home -3.5',
      home_team: 'Home',
      away_team: 'Away',
      market_line: -3.5,
      ev_per_unit: 0.05,
      win_prob_lb10: 0.56,
    };
    const coreScore = getQualityRankScore({ ...base, risk_tier: 'CORE' });
    const smartRiskScore = getQualityRankScore({ ...base, is_smart_risk: true, risk_tier: 'SMART_RISK' });

    expect(coreScore - smartRiskScore).toBeCloseTo(0.015, 5);
  });

  it('computes Leak Radar diagnostics, Market-Side Split, Era Comparison, and Feed MAE benchmarks', () => {
    const sampleRows = [
      { day_et: '2026-11-14', market_type: 'TOTAL', selection: 'OVER 144.5', side: 'over', bet_line: 144.5, bet_price: -110, outcome: 'LOST', ev_per_unit: 0.08 },
      { day_et: '2026-11-14', market_type: 'TOTAL', selection: 'OVER 142.5', side: 'over', bet_line: 142.5, bet_price: -110, outcome: 'LOST', ev_per_unit: 0.11 },
      { day_et: '2026-11-15', market_type: 'TOTAL', selection: 'OVER 140.5', side: 'over', bet_line: 140.5, bet_price: -110, outcome: 'LOST', ev_per_unit: 0.06 },
      { day_et: '2026-11-14', market_type: 'TOTAL', selection: 'UNDER 163.5', side: 'under', bet_line: 163.5, bet_price: -105, outcome: 'WON', ev_per_unit: 0.09 },
      { day_et: '2026-11-18', market_type: 'TOTAL', selection: 'UNDER 158.5', side: 'under', bet_line: 158.5, bet_price: -110, outcome: 'WON', ev_per_unit: 0.06 },
      { day_et: '2026-11-25', market_type: 'SPREAD', selection: 'Colorado +9.5', side: 'away', away_team: 'Colorado', home_team: 'Baylor', bet_line: 9.5, bet_price: -105, outcome: 'WON', ev_per_unit: 0.058 },
    ];
    const mockLearning = {
      all_games_summary: {
        n_games: 666,
        feed_accuracy: {
          haslametrics: { n: 521, mae: 10.956, ats_win_rate: 0.474 },
          market: { n: 666, mae: 9.947 },
          kenpom: { n: 575, mae: 10.437, ats_win_rate: 0.4837 },
          torvik: { n: 642, mae: 10.482, ats_win_rate: 0.5035 },
          blended_fair: { n: 642, mae: 10.084, ats_win_rate: 0.5 },
        },
      },
    };

    const diag = computePerformanceDiagnostics(sampleRows, mockLearning);
    expect(diag.settledCount).toBe(6);
    expect(diag.topLeaks[0].key).toBe('total_over');
    expect(diag.topLeaks[0].profitUnits).toBe(-3);
    expect(diag.topLeaks[0].guardrailNote).toContain('v2.4.4');
    expect(diag.topWinners[0].key).toBe('total_under');
    expect(diag.topWinners[0].profitUnits).toBeGreaterThan(1.8);
    expect(diag.headlineSummary).toContain('Totals Over');
    expect(diag.eraComparison).not.toBeNull();
    expect(diag.eraComparison.pre.losses).toBe(3);
    expect(diag.eraComparison.current.wins).toBe(2);
    expect(diag.feedBenchmark.map((f) => f.key)).toEqual([
      'market',
      'blended_fair',
      'kenpom',
      'torvik',
      'haslametrics',
    ]);

    expect(getSegmentStatusMeta(2, 50).key).toBe('small_sample');
    expect(getSegmentStatusMeta(10, -25).label).toBe('Leaking · Guarded');
    expect(getSegmentStatusMeta(10, 15).label).toBe('Outperforming');
  });

  it('groups model releases by major.minor series', () => {
    expect(getModelSeries('3.0.4-dk-fd')).toBe('3.0');
    expect(getModelSeries('3.0.5-dk-fd')).toBe('3.0');
    expect(getModelSeries('v3.0.0-sharp-first')).toBe('3.0');
    expect(getModelSeries(null)).toBeNull();

    expect(matchesModelSeries('3.0.4-dk-fd', '3.0.5-dk-fd')).toBe(true);
    expect(matchesModelSeries('3.0.0-sharp-first', '3.0.5-dk-fd')).toBe(true);
    expect(matchesModelSeries('2.5.1-market-first', '3.0.5-dk-fd')).toBe(false);
    expect(matchesModelSeries('3.1.0-dk-fd', '3.0.5-dk-fd')).toBe(false);
    expect(matchesModelSeries(null, '3.0.5-dk-fd')).toBe(false);
  });

  it('computes closing line value (CLV) beat rate and average points', () => {
    const clv = computeClvStats([
      { market_type: 'SPREAD', clv_points: 1.5 },
      { market_type: 'SPREAD', bet_line: -3.5, close_line: -5.0 },
      { market_type: 'TOTAL', selection: 'OVER 140.5', bet_line: 140.5, close_line: 142.0 },
      { market_type: 'TOTAL', selection: 'UNDER 150.5', bet_line: 150.5, close_line: 152.0 },
      { market_type: 'SPREAD', bet_line: 4.5, close_line: 4.5 },
      { market_type: 'MONEYLINE', bet_price: -120 },
    ]);

    expect(clv.tracked).toBe(5);
    expect(clv.beat).toBe(3);
    expect(clv.missed).toBe(1);
    expect(clv.flat).toBe(1);
    expect(clv.beatPct).toBeCloseTo(60, 1);
    expect(clv.avgClv).toBeCloseTo(0.6, 2);

    const empty = computeClvStats([]);
    expect(empty).toMatchObject({
      tracked: 0,
      beat: 0,
      missed: 0,
      flat: 0,
      beatPct: null,
      avgClv: null,
      centsTracked: 0,
      avgClvCents: null,
      sizingAction: 'HOLD_FLAT',
    });
  });

  it('computes CLV cents and groups breakdown by market, conviction, and bet timing', () => {
    const mlCents = computeRowClvCents({
      market_type: 'MONEYLINE',
      bet_price: 120,
      close_price: -110,
    });
    expect(mlCents).toBeCloseTo(6.93, 1);

    const spreadRows = [
      { market_type: 'SPREAD', clv_points: 1.5, bet_price: -110, close_price: -110, confidence_0_100: 82, bet_timing_action: 'BET_NOW', outcome: 'WON' },
      { market_type: 'SPREAD', clv_points: 1.0, bet_price: -110, close_price: -110, confidence_0_100: 78, bet_timing_action: 'BET_NOW', outcome: 'WON' },
      { market_type: 'SPREAD', clv_points: 0.5, bet_price: -110, close_price: -110, confidence_0_100: 76, bet_timing_action: 'BET_NOW', outcome: 'LOST' },
      { market_type: 'SPREAD', clv_points: 1.0, bet_price: -110, close_price: -110, confidence_0_100: 80, bet_timing_action: 'BET_NOW', outcome: 'WON' },
      { market_type: 'SPREAD', clv_points: 0.5, bet_price: -110, close_price: -110, confidence_0_100: 77, bet_timing_action: 'BET_NOW', outcome: 'WON' },
    ];
    const negativeTotalRows = Array.from({ length: 5 }, () => ({
      market_type: 'TOTAL',
      clv_points: -1.0,
      bet_price: -110,
      close_price: -110,
      confidence_0_100: 62,
      bet_timing_action: 'WAIT_LINEUPS',
      outcome: 'LOST',
    }));

    const breakdown = computeClvBreakdown([...spreadRows, ...negativeTotalRows]);
    expect(breakdown.totalTracked).toBe(10);

    const spreadBucket = breakdown.byMarket.find((b) => b.label === 'Spread');
    const totalBucket = breakdown.byMarket.find((b) => b.label === 'Over / Under');
    expect(spreadBucket.sizingAction).toBe('SCALE_UP');
    expect(totalBucket.sizingAction).toBe('TIGHTEN');

    const highConv = breakdown.byConviction.find((b) => b.label.includes('High Conviction'));
    const betNow = breakdown.byTiming.find((b) => b.label === 'Bet Now');
    expect(highConv.tracked).toBe(5);
    expect(betNow.sizingAction).toBe('SCALE_UP');
  });
});
