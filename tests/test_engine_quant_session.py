"""The 9:00-9:30 pick flow of the live engine and the live pick view."""

import asyncio
from datetime import date, datetime

import pytest

import live.engine as engine_mod
from live.engine import LiveEngine
from live.sources import IST


def run(coro):
    return asyncio.run(coro)


def at(h, m, day=8):
    return datetime(2026, 12, day, h, m, tzinfo=IST)


def pick(sym, side="long", entry=100.0):
    return {"symbol": sym, "side": side, "entry": entry, "stop": entry * (0.95 if side == "long" else 1.05),
            "exp_ret": 0.01, "cost_pct": 0.1, "exit_by": at(15, 15).isoformat(), "last": entry}


@pytest.fixture
def eng():
    e = LiveEngine()
    e.session_day = date(2026, 12, 8)
    e.tracker.day = "2026-12-08"
    e.tracker.db_ok = False          # keep everything in memory
    return e


class PreOpenNSE:
    def __init__(self, rows, ts):
        self.reply = (rows, ts)

    def pre_open(self):
        return self.reply


def stub_select(eng, longs, shorts, calls):
    async def _select(opens, live):
        calls.append((opens, live))
        return {"longs": longs, "shorts": shorts, "rejected": {}, "universe": 1}
    eng._select = _select


def test_late_start_publishes_nothing_and_says_so(eng):
    eng.market["open"] = True
    run(eng._quant_session(at(9, 31)))
    assert eng.picks_state["mode"] == "missed"
    assert eng.tracker.picks == {}


def test_waits_when_pre_open_data_is_not_from_today(eng):
    eng.nse = PreOpenNSE([], "05-Dec-2026 09:08:00")
    run(eng._quant_session(at(9, 5)))
    assert eng.picks_state["mode"] == "waiting"


def test_waits_when_pre_open_has_no_timestamp(eng):
    eng.nse = PreOpenNSE([], "")
    run(eng._quant_session(at(9, 5)))
    assert eng.picks_state["mode"] == "waiting"


def test_pre_open_gives_indicative_auction_picks_without_publishing(eng):
    rows = [{"symbol": "TCS", "series": "EQ", "iep": 4000},
            {"symbol": "ZERO", "series": "EQ", "iep": 0, "lastPrice": 0},
            {"symbol": "BEES", "series": "BE", "iep": 5},
            {"symbol": "INFY", "series": "EQ", "lastPrice": 1500}]      # no iep -> last price
    eng.nse = PreOpenNSE(rows, "08-Dec-2026 09:08:00")
    calls = []
    stub_select(eng, [pick("TCS")], [], calls)
    run(eng._quant_session(at(9, 8)))
    assert calls == [({"TCS": 4000.0, "INFY": 1500.0}, False)]
    assert eng.picks_state["mode"] == "auction"
    assert eng.tracker.picks == {}


def test_open_market_freezes_and_publishes_every_pick(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(9, 16))
    eng.market["open"] = True
    eng.nse = PreOpenNSE([{"symbol": "TCS", "series": "EQ", "iep": 4000}], "08-Dec-2026 09:08:00")
    stub_select(eng, [pick("TCS")], [pick("INFY", "short")], [])
    run(eng._quant_session(at(9, 16)))
    assert set(eng.tracker.picks) == {"TCS", "INFY"}
    assert eng.picks_state["mode"] == "live"
    assert "frozen" in eng.picks_state["note"]


def test_publishing_after_9_20_adds_the_late_note(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(9, 25))
    eng.market["open"] = True
    eng.nse = PreOpenNSE([{"symbol": "TCS", "series": "EQ", "iep": 4000}], "08-Dec-2026 09:08:00")
    stub_select(eng, [pick("TCS")], [], [])
    run(eng._quant_session(at(9, 25)))
    assert "published late" in eng.picks_state["note"]


# ── live view ─────────────────────────────────────────────────────────
def published(eng, p):
    run(eng.tracker.publish(p, at(9, 16)))


def test_live_view_uses_live_price_and_signs_by_side(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(11, 0))
    published(eng, pick("TCS", "long", 100))
    published(eng, pick("INFY", "short", 100))
    eng.prices = {"TCS": 102.0, "INFY": 102.0}
    eng._live_view()
    long_ = eng.picks_state["longs"][0]
    short = eng.picks_state["shorts"][0]
    assert long_["since_open_pct"] == 2.0 and short["since_open_pct"] == -2.0
    assert long_["ltp"] == 102.0
    # price 102 vs expected close 101: -0.98%, minus 0.1% cost
    assert long_["edge_left_pct"] == pytest.approx(-1.08, abs=0.01)


def test_live_view_falls_back_to_last_known_price(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(11, 0))
    published(eng, pick("TCS", "long", 100))
    eng._live_view()
    assert eng.picks_state["longs"][0]["ltp"] == 100.0


def test_live_view_flags_end_of_session(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(15, 20))
    eng._live_view()
    assert "squared off" in eng.picks_state["note"]
