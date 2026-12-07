"""Previous-day index lookup (live/baseline.py) and trade-date parsing (live/engine.py)."""

from datetime import date

from live.baseline import index_prev_day
from live.engine import _parse_trade_date
from live.sources import SourceError


class FakeNSE:
    def __init__(self, by_day):
        self.by_day, self.calls = by_day, []

    def index_close(self, d):
        self.calls.append(d)
        v = self.by_day.get(d)
        if isinstance(v, Exception):
            raise v
        return v


ROW = {"Open Index Value": "100", "High Index Value": "110", "Low Index Value": "90", "Closing Index Value": "105"}


def test_prev_day_skips_weekend():
    nse = FakeNSE({date(2026, 1, 2): {"Nifty 50": ROW}})     # Friday
    out = index_prev_day(nse, date(2026, 1, 5))               # Monday
    assert out == {"date": "2026-01-02", "open": 100.0, "high": 110.0, "low": 90.0, "close": 105.0}
    assert nse.calls == [date(2026, 1, 2)]


def test_prev_day_skips_holiday_and_errors():
    nse = FakeNSE({date(2026, 1, 8): SourceError("boom"), date(2026, 1, 7): {"Nifty Bank": ROW},
                   date(2026, 1, 6): {"Nifty 50": ROW}})
    assert index_prev_day(nse, date(2026, 1, 9))["date"] == "2026-01-06"
    assert index_prev_day(nse, date(2026, 1, 9), name="Nifty Bank")["date"] == "2026-01-07"


def test_prev_day_gives_up_after_ten_days():
    assert index_prev_day(FakeNSE({}), date(2026, 1, 20)) is None


def test_parse_trade_date_formats():
    assert _parse_trade_date("05-Jan-2026 09:15") == date(2026, 1, 5)
    assert _parse_trade_date(" 05-Jan-2026 ") == date(2026, 1, 5)
    assert _parse_trade_date("garbage") is None
    assert _parse_trade_date(None) is None
