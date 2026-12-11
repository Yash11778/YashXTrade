"""quant/history.py: corporate-action ratios and bhavcopy parsing (NSE mocked)."""

from datetime import date

import pandas as pd
import pytest

from live.sources import SourceError
from quant import history


class FakeNSE:
    def __init__(self, actions=None, bhav=None, error=None):
        self.actions, self.bhav, self.error, self.bhav_calls = actions, bhav, error, 0

    def _json(self, path):
        return self.actions

    def bhavcopy(self, day):
        self.bhav_calls += 1
        if self.error:
            raise self.error
        return self.bhav


def act(symbol, subject, ex="10-Jan-2026"):
    return {"symbol": symbol, "subject": subject, "exDate": ex}


def run_actions(rows):
    return history.corporate_actions(FakeNSE(actions=rows), date(2026, 1, 1), date(2026, 2, 1))


def test_split_ratio_is_new_over_old_face_value():
    f, d = run_actions([act("AAA", "Face Value Split (Sub-Division) - From Rs 10/- To Re 1/- Per Share")])
    assert d == [] and len(f) == 1
    sym, ex, fac, _ = f[0]
    assert sym == "AAA" and ex == pd.Timestamp("2026-01-10") and fac == pytest.approx(0.1)


def test_bonus_ratio():
    f, _ = run_actions([act("BBB", "Bonus 1:1")])
    assert f[0][2] == pytest.approx(0.5)
    f, _ = run_actions([act("BBB", "Bonus 2:3")])
    assert f[0][2] == pytest.approx(3 / 5)


def test_demerger_listed_separately():
    f, d = run_actions([act("CCC", "Scheme of Arrangement - Demerger")])
    assert f == [] and d == [("CCC", pd.Timestamp("2026-01-10"))]


def test_unparseable_rows_are_skipped():
    f, d = run_actions([act("DDD", "Bonus 1:1", ex="garbage"), act("EEE", "Split ???"),
                        act("FFF", "Dividend - Rs 5 Per Share"), {"symbol": "GGG"}])
    assert f == [] and d == []


def test_no_actions_feed():
    assert run_actions(None) == ([], [])


BHAV = [
    {"SctySrs": "EQ", "FinInstrmTp": "STK", "TckrSymb": "AAA", "OpnPric": "10", "HghPric": "12",
     "LwPric": "9", "ClsPric": "11", "PrvsClsgPric": "10", "TtlTradgVol": "1000"},
    {"SctySrs": "BE", "FinInstrmTp": "STK", "TckrSymb": "BBB", "OpnPric": "1", "HghPric": "1",
     "LwPric": "1", "ClsPric": "1", "PrvsClsgPric": "1", "TtlTradgVol": "1"},
    {"SctySrs": "EQ", "FinInstrmTp": "STK", "TckrSymb": "BAD", "OpnPric": "x"},
]


def test_bhav_day_keeps_only_valid_eq_rows_and_caches(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "CACHE", tmp_path)
    nse = FakeNSE(bhav=BHAV)
    day = date(2020, 1, 6)
    assert history._bhav_day(nse, day) == {"AAA": [10.0, 12.0, 9.0, 11.0, 10.0, 1000.0]}
    assert history._bhav_day(nse, day)               # second call reads the cache file
    assert nse.bhav_calls == 1


def test_bhav_day_holiday_is_empty_and_failure_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "CACHE", tmp_path)
    assert history._bhav_day(FakeNSE(bhav=None), date(2020, 1, 5)) == {}
    assert history._bhav_day(FakeNSE(error=SourceError("down")), date(2020, 1, 7)) is None
    assert not list(tmp_path.glob("*0107*"))         # failures are never cached


def test_bhav_day_does_not_cache_today(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "CACHE", tmp_path)
    history._bhav_day(FakeNSE(bhav=BHAV), date.today())
    assert list(tmp_path.iterdir()) == []


def test_equity_symbols_reads_first_column_and_skips_header_and_blank_lines():
    class Resp:
        text = "SYMBOL,NAME OF COMPANY, SERIES\nTCS,Tata Consultancy,EQ\n\n INFY ,Infosys,EQ\n"

    class NSE:
        ARCHIVES = "https://archives.example"

        def _get(self, url):
            self.url = url
            return Resp()

    nse = NSE()
    assert history.equity_symbols(nse) == {"TCS", "INFY"}
    assert nse.url.endswith("/content/equities/EQUITY_L.csv")
