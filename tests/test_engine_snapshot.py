"""The JSON picture the engine serves to the browser, built from in-memory state."""

from datetime import date, datetime

import pytest

from live.engine import LiveEngine
from live.sources import IST


@pytest.fixture
def eng():
    return LiveEngine()


def test_empty_snapshot_has_every_section(eng):
    s = eng.snapshot()
    assert set(s) >= {"market", "data", "indices", "breadth", "ticker", "picks", "news", "model", "desk", "today"}
    assert s["market"]["session_day"] is None
    assert s["ticker"] == []
    assert s["breadth"] == {"advances": 0, "declines": 0}
    assert s["data"]["snapshot_age_s"] is None
    assert s["news"]["updated"] is None and s["news"]["view"] is None


def test_snapshot_counts_breadth_from_equity_rows_only(eng):
    eng.rows = [
        {"symbol": "A", "series": "EQ", "pchange": 1.0, "lastPrice": 10},
        {"symbol": "B", "series": "EQ", "pchange": -2.0, "lastPrice": 20},
        {"symbol": "C", "series": "EQ", "pchange": 0, "lastPrice": 30},
        {"symbol": "D", "series": "BE", "pchange": 5.0, "lastPrice": 40},
    ]
    assert eng.snapshot()["breadth"] == {"advances": 1, "declines": 1}


def test_ticker_lists_only_known_symbols_in_ticker_order(eng):
    eng.rows = [
        {"symbol": "TCS", "series": "EQ", "pchange": 0.5, "lastPrice": 4000},
        {"symbol": "RELIANCE", "series": "EQ", "pchange": -0.5, "lastPrice": 2900},
        {"symbol": "NOTINLIST", "series": "EQ", "pchange": 9, "lastPrice": 1},
    ]
    assert [t["symbol"] for t in eng.snapshot()["ticker"]] == ["RELIANCE", "TCS"]


def test_snapshot_reports_session_day_and_index_changes(eng):
    eng.session_day = date(2026, 12, 8)
    eng.indices = {"NIFTY 50": {"last": 24000.5, "percentChange": 0.4}}
    s = eng.snapshot()
    assert s["market"]["session_day"] == "2026-12-08"
    assert s["indices"]["nifty"] == {"last": 24000.5, "pchange": 0.4}
    assert s["indices"]["banknifty"] is None


def test_snapshot_age_is_rounded_seconds(eng):
    eng.snapshot_at = datetime.now(IST)
    assert eng.snapshot()["data"]["snapshot_age_s"] in (0, 1)


def test_news_view_hides_per_pick_detail(eng):
    eng.news_view = {"mood": "mixed", "picks": {"TCS": {"score": 1}}}
    assert eng.snapshot()["news"]["view"] == {"mood": "mixed"}
