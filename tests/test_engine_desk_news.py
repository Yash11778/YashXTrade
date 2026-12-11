"""Sensex desk building, pick-news refresh and the end-of-day replay."""

import asyncio
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

import live.engine as engine_mod
from live.engine import LiveEngine
from live.sources import IST, SourceError


def run(coro):
    return asyncio.run(coro)


def at(h, m, day=8):
    return datetime(2026, 12, day, h, m, tzinfo=IST)


@pytest.fixture
def eng():
    e = LiveEngine()
    e.session_day = date(2026, 12, 8)
    e.tracker.day = "2026-12-08"
    e.tracker.db_ok = False
    return e


def bars(day, start_close, n=5):
    return [{"t": at(9, 15 + i, day=day), "o": start_close + i, "h": start_close + i + 2,
             "l": start_close + i - 2, "c": start_close + i + 1} for i in range(n)]


class FakeYahoo:
    def __init__(self, bars_=None, err=None):
        self.bars, self.err = bars_, err

    def chart(self, *a):
        if self.err:
            raise self.err
        return {"bars": self.bars}


# ── Sensex ────────────────────────────────────────────────────────────
def test_sensex_spot_and_change_use_previous_session_close(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(9, 30))
    eng.yahoo = FakeYahoo(bars(5, 1000) + bars(8, 1100))
    out = run(eng._sensex(live=False, vix=None))
    assert out["spot"] == 1105.0                       # last close of today's bars
    assert out["prev"]["date"] == "2026-12-05"
    assert out["pchange"] == pytest.approx((1105 - 1005) / 1005 * 100, abs=0.01)
    assert "Yahoo" in out["note"]
    assert out["data_age_s"] is None                   # only reported while live


def test_sensex_without_a_prior_session_has_no_change(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(9, 30))
    eng.yahoo = FakeYahoo(bars(8, 1100))
    out = run(eng._sensex(live=False, vix=None))
    assert out["pchange"] is None and out["prev"] is None


def test_sensex_without_todays_bars_is_a_source_error(eng):
    eng.yahoo = FakeYahoo(bars(5, 1000))
    with pytest.raises(SourceError, match="no Sensex bars"):
        run(eng._sensex(live=False, vix=None))


def test_desk_marks_sensex_stale_when_yahoo_fails_after_a_good_read(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(20, 0))
    eng.desk = {"sensex": {"spot": 1, "pchange": 0.1}}
    eng.yahoo = FakeYahoo(err=SourceError("yahoo down"))
    run(eng._refresh_desk())
    assert eng.desk["sensex"]["stale"] is True and eng.desk["sensex"]["spot"] == 1
    assert "yahoo down" in eng.errors["sensex"]["error"]


def test_desk_without_any_sensex_history_just_omits_it(eng, monkeypatch):
    monkeypatch.setattr(engine_mod, "now_ist", lambda: at(20, 0))
    eng.yahoo = FakeYahoo(err=SourceError("yahoo down"))
    run(eng._refresh_desk())
    assert "sensex" not in eng.desk


# ── pick news ─────────────────────────────────────────────────────────
def test_pick_news_fetches_headlines_once_and_asks_gemini_once(eng, monkeypatch):
    eng.picks_state = {"longs": [{"symbol": "TCS", "company": "Tata Consultancy"}], "shorts": []}
    fetched, analysed = [], []
    monkeypatch.setattr(engine_mod.news_mod, "stock_headlines",
                        lambda company, sym: fetched.append(sym) or [{"title": "h"}])
    monkeypatch.setattr(engine_mod.news_mod, "analyze",
                        lambda g, picks, ctx: analysed.append(picks) or {"mood": "calm", "picks": {}})
    run(eng._refresh_pick_news())
    run(eng._refresh_pick_news())
    assert fetched == ["TCS"] and len(analysed) == 1
    assert analysed[0][0]["headlines"] == [{"title": "h"}]
    assert eng.news_view["mood"] == "calm"


def test_pick_news_keeps_going_when_one_headline_fetch_fails(eng, monkeypatch):
    eng.picks_state = {"longs": [{"symbol": "TCS"}, {"symbol": "INFY"}], "shorts": []}

    def heads(company, sym):
        if sym == "TCS":
            raise SourceError("rss down")
        return [{"title": "ok"}]
    monkeypatch.setattr(engine_mod.news_mod, "stock_headlines", heads)
    monkeypatch.setattr(engine_mod.news_mod, "analyze", lambda *a: None)
    run(eng._refresh_pick_news())
    assert "TCS" not in eng.stock_news and "INFY" in eng.stock_news
    assert eng.news_view is None            # a failed read-out is retried next time
    assert eng._news_key == ()


# ── replay ────────────────────────────────────────────────────────────
def test_replay_without_end_of_day_file_says_prices_not_published(eng):
    eng.quant.actual = None
    run(eng._quant_replay())
    assert eng.picks_state["mode"] == "closed"


def test_replay_grades_each_pick_against_the_days_high_low_close(eng):
    eng.quant.actual = pd.DataFrame(
        {"O": [100, 100], "H": [103, 112], "L": [99, 99], "C": [102, 108]}, index=["WIN", "STOPPED"])

    def p(sym, side, stop):
        return {"symbol": sym, "side": side, "entry": 100.0, "stop": stop, "cost_pct": 0.1}

    async def _select(opens, live):
        assert live is False and opens == {"WIN": 100, "STOPPED": 100}
        return {"longs": [p("WIN", "long", 95)], "shorts": [p("STOPPED", "short", 110)]}
    eng._select = _select
    run(eng._quant_replay())
    st = eng.picks_state
    assert st["mode"] == "replay" and st["replay_day"] == "2026-12-08"
    win, stopped = st["longs"][0]["actual"], st["shorts"][0]["actual"]
    assert win["outcome"] == "close" and win["net_pct"] == pytest.approx(1.9)
    assert stopped["outcome"] == "stop" and stopped["net_pct"] == pytest.approx(-10.1)
    assert st["replay_result"]["long_avg_net_pct"] == pytest.approx(1.9)
    assert st["replay_result"]["all_avg_net_pct"] == pytest.approx((1.9 - 10.1) / 2, abs=0.01)
    # picks were recorded for the scorecard (tracker is in-memory here)
    assert set(eng.tracker.picks) == {"WIN", "STOPPED"}
