from datetime import datetime, timezone
import pytest

from src.services.ncaam_spread_study import COHORTS, SpreadStudy, StudyScored, summarize


def test_paired_quotes_and_settlement():
    ticket = dict(event_id='game', side='AWAY', price=-120, line=2.5, opener_prob=.60, v3_prob=.58,
                  final=True, home_score=80, away_score=79, close_line=1.5, cohort=COHORTS[0])
    rejected = {**ticket, 'price':-150, 'opener_prob':.55, 'home_score':90, 'close_line':None}
    v3, opener, *others = summarize([ticket,rejected])
    assert v3['games'] == 1 and v3['bets'] == 2
    assert v3['roi'] == pytest.approx((100/120-1)/2)
    assert opener['win_rate'] == 1 and opener['roi'] == pytest.approx(100/120)
    assert opener['closes'] == 1 and opener['clv'] == 1
    assert all(r['roi'] is None for r in others)


def test_shadow_uses_each_books_own_candidate(monkeypatch):
    model = SpreadStudy()
    model.opener, model.entries = {'spread_home':-4.2}, []
    monkeypatch.setattr(model, '_load_adaptive_learning', lambda: {})
    monkeypatch.setattr(model, '_load_winprob_calibration', lambda: {})
    stamp = datetime.now(timezone.utc)
    quotes = [dict(book=book, side='AWAY', market_type='SPREAD', line_value=line, price=price, captured_at=stamp)
              for book,line,price in [('DraftKings',5.5,-110), ('FanDuel',4,-117)]]
    with pytest.raises(StudyScored):
        model._generate_recommendations(-4.2,10.5,144,13.5,{'spread_home':-4,'_raw_snaps':quotes},
            {'home_team':'Home','away_team':'Away'},torvik_view={'lean':'Away'},
            model_ctx={'agree_count':3,'min_rec_games':15,'game_month':1})
    assert [(t['book'],t['line'],t['price']) for t in model.entries] == [
        ('DraftKings',5.5,-110),('FanDuel',4,-117)]
    assert model.entries[0]['cohort'] == 'Qualifier'
    assert model.entries[1]['cohort'] != 'Qualifier'


def test_skipping_one_gate_keeps_other_failures(monkeypatch):
    model = SpreadStudy()
    monkeypatch.setattr(model, '_get_archetype_stats', lambda *a: {'n':200,'mean':.2,'sd':.1})
    monkeypatch.setattr(model, '_load_adaptive_learning', lambda: {})
    quoted = dict(market='SPREAD',side='away',ev=.019,price=-110,edge_points=1.5,
                  _agree_count=3,win_prob_lb10=.55)
    def passes(skip, **changes):
        model.skip = skip
        return model._passes_publish_gates({**quoted, **changes}, -8, True)
    assert not passes(None) and passes('ev')
    assert not passes('ev',win_prob_lb10=.40)
    assert not passes('sharp',sharp_edge_pts=-1)
    assert passes('sharp',sharp_edge_pts=-1,ev=.05)
