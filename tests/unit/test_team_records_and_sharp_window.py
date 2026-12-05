from datetime import datetime, timedelta, timezone

from src.services.edge_engine_ncaab import build_team_mapper
from src.services.ncaam_price_edge_backtest import _build_benchmarks_at_cutoff


class _FakeCur:
    def __init__(self):
        self._rows = []

    def execute(self, sql, params=None):
        if "bt_team_features_daily" in sql:
            self._rows = [("Tennessee",), ("Tennessee St.",), ("Kansas St.",), ("Brown",)]
        elif "bt_team_metrics_daily" in sql:
            self._rows = [("Tennessee St.",), ("New Haven",), ("LSU",), ("New Orleans",)]
        else:
            self._rows = []

    def fetchall(self):
        return self._rows


class _FakeConn:
    def cursor(self):
        return _FakeCur()


def test_build_team_mapper_handles_state_abbreviation_and_longest_prefix():
    mapper = build_team_mapper(_FakeConn())
    assert mapper("Tennessee State Tigers") == "Tennessee St."
    assert mapper("Tennessee Volunteers") == "Tennessee"
    assert mapper("Kansas State Wildcats") == "Kansas St."
    assert mapper("Brown Bears") == "Brown"
    assert mapper("New Haven Chargers") == "New Haven"
    assert mapper("LSU New Orleans Privateers") == "New Orleans"
    assert mapper("New Orleans Privateers") == "New Orleans"
    assert mapper("LSU Tigers") == "LSU"


def test_build_benchmarks_at_cutoff_respects_sharp_window_minutes():
    cutoff = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    stale_time = cutoff - timedelta(minutes=120)
    fresh_time = cutoff - timedelta(minutes=20)

    snaps = [
        {"book": "pinnacle", "market_type": "SPREAD", "side": "HOME", "line_value": -3.5, "price": -108, "captured_at": stale_time},
        {"book": "pinnacle", "market_type": "SPREAD", "side": "AWAY", "line_value": 3.5, "price": -108, "captured_at": stale_time},
        {"book": "DraftKings", "market_type": "SPREAD", "side": "HOME", "line_value": -3.5, "price": -110, "captured_at": stale_time},
        {"book": "DraftKings", "market_type": "SPREAD", "side": "AWAY", "line_value": 3.5, "price": -110, "captured_at": stale_time},
        {"book": "FanDuel", "market_type": "TOTAL", "side": "OVER", "line_value": 140.5, "price": -110, "captured_at": fresh_time},
        {"book": "FanDuel", "market_type": "TOTAL", "side": "UNDER", "line_value": 140.5, "price": -110, "captured_at": fresh_time},
    ]

    strict_only = _build_benchmarks_at_cutoff(snaps, cutoff, window_minutes=90, sharp_window_minutes=None)
    assert strict_only[("SPREAD", "HOME")]["sharp"] is None
    assert strict_only[("SPREAD", "HOME")]["retail"] == []
    assert len(strict_only[("TOTAL", "OVER")]["retail"]) == 1

    extended_sharp = _build_benchmarks_at_cutoff(snaps, cutoff, window_minutes=90, sharp_window_minutes=360)
    assert extended_sharp[("SPREAD", "HOME")]["sharp"] is not None
    assert extended_sharp[("SPREAD", "HOME")]["sharp"]["books"] == ["pinnacle"]
    assert extended_sharp[("SPREAD", "AWAY")]["sharp"]["books"] == ["pinnacle"]
    # 120m-old DraftKings must still be excluded from retail quotes
    assert extended_sharp[("SPREAD", "HOME")]["retail"] == []
