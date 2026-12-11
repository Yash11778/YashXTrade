"""Data-refresh jobs of the live engine: market status, snapshot and announcements."""

import asyncio
from datetime import date, datetime

import pytest

import live.engine as engine_mod
from live.engine import LiveEngine
from live.sources import IST, SourceError


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def eng():
    return LiveEngine()


def at(h, m, day=8):
    return datetime(2026, 12, day, h, m, tzinfo=IST)


class FakeNSE:
    def __init__(self, **kw):
        self.kw = kw

    def __getattr__(self, name):
        val = self.kw[name]

        def call(*a, **k):
            if isinstance(val, Exception):
                raise val
            return val
        return call


# ── market status ─────────────────────────────────────────────────────
def test_status_in_session_uses_todays_date(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(10, 0))
    eng.nse = FakeNSE(market_status={"open": True, "trade_date": "01-Jan-2020"})
    run(eng._refresh_status())
    assert eng.session_day == date(2026, 12, 8)
    assert eng.market["open"] is True
    assert not eng._status_stale()


def test_status_out_of_session_uses_nse_trade_date(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(20, 0))
    eng.nse = FakeNSE(market_status={"open": False, "trade_date": "07-Dec-2026 15:30"})
    run(eng._refresh_status())
    assert eng.session_day == date(2026, 12, 7)


def test_status_with_unparseable_trade_date_falls_back_to_today(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(20, 0))
    eng.nse = FakeNSE(market_status={"open": False, "trade_date": ""})
    run(eng._refresh_status())
    assert eng.session_day == date(2026, 12, 8)


# ── snapshot ──────────────────────────────────────────────────────────
def test_snapshot_job_builds_price_map_from_equity_rows_only(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(20, 0))
    rows = [{"symbol": "TCS", "series": "EQ", "lastPrice": 4000.0},
            {"symbol": "XYZ", "series": "BE", "lastPrice": 5.0}]
    eng.nse = FakeNSE(stocks_traded=(rows, "08-Dec-2026 15:30"), all_indices=({"NIFTY 50": {"last": 1}}, "ts"))
    run(eng._refresh_snapshot())
    assert eng.prices == {"TCS": 4000.0}
    assert eng.snapshot_ts == "08-Dec-2026 15:30"
    assert eng.indices == {"NIFTY 50": {"last": 1}}
    assert eng.snapshot_at is not None


def test_snapshot_job_records_minutes_and_grades_picks_only_while_open(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(11, 0))
    eng.market["open"] = True
    rows = [{"symbol": "TCS", "series": "EQ", "lastPrice": 4000.0}]
    eng.nse = FakeNSE(stocks_traded=(rows, "ts"), all_indices=({}, "ts"))
    recorded, graded = [], []
    eng.recorder.record = lambda *a: recorded.append(a)

    async def evaluate(prices, now):
        graded.append(prices)
    eng.tracker.evaluate = evaluate
    run(eng._refresh_snapshot())
    assert len(recorded) == 1 and graded == [{"TCS": 4000.0}]


def test_snapshot_job_survives_a_recorder_disk_error(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(11, 0))
    eng.market["open"] = True
    eng.nse = FakeNSE(stocks_traded=([], "ts"), all_indices=({}, "ts"))

    def boom(*a):
        raise OSError("disk full")
    eng.recorder.record = boom
    run(eng._refresh_snapshot())          # must not raise
    assert eng.snapshot_at is not None


def test_snapshot_job_does_not_record_when_closed(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(20, 0))
    eng.nse = FakeNSE(stocks_traded=([], "ts"), all_indices=({}, "ts"))
    eng.recorder.record = lambda *a: pytest.fail("recorded while closed")
    run(eng._refresh_snapshot())


# ── announcements ─────────────────────────────────────────────────────
def test_announcements_keep_only_today_and_group_by_symbol(eng):
    eng.session_day = date(2026, 12, 8)
    eng.nse = FakeNSE(announcements=[
        {"symbol": "TCS", "an_dt": "08-Dec-2026 09:30:00", "desc": "Results", "attchmntText": "x" * 500, "attchmntFile": "u"},
        {"symbol": "TCS", "an_dt": "07-Dec-2026 09:30:00", "desc": "Old"},
        {"symbol": "INFY", "an_dt": "not a date", "desc": "Bad"},
        {"symbol": "INFY", "an_dt": "08-Dec-2026 14:05:00", "desc": "Buyback"},
    ])
    run(eng._refresh_announcements())
    assert set(eng.announcements) == {"TCS", "INFY"}
    tcs = eng.announcements["TCS"][0]
    assert tcs["time"] == "09:30" and tcs["title"] == "Results" and len(tcs["text"]) == 240
    assert eng.announcements["INFY"][0]["text"] == ""


def test_announcement_failure_is_recorded_not_raised(eng):
    eng.nse = FakeNSE(announcements=SourceError("NSE down"))
    assert run(eng._job("announcements", eng._refresh_announcements())) is False
    assert "NSE down" in eng.errors["announcements"]["error"]
