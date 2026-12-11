"""Tracker lifecycle (live/tracker.py) with MongoDB switched off: publish, stops, timeouts, replay."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from live.tracker import Tracker

IST = timezone(timedelta(hours=5, minutes=30))


def run(coro):
    return asyncio.run(coro)


def at(h, m):
    return datetime(2026, 1, 5, h, m, tzinfo=IST)


def new_pick(sym="ABC", side="long", entry=100.0, stop=95.0, **kw):
    return {"symbol": sym, "side": side, "entry": entry, "stop": stop, "target": None,
            "exit_by": at(15, 15).isoformat(), "exp_ret": 0.01, **kw}


@pytest.fixture
def tr():
    t = Tracker()
    t.day, t.db_ok = "2026-01-05", False
    return t


def test_publish_once_per_symbol(tr):
    assert run(tr.publish(new_pick(), at(9, 15))) is True
    assert run(tr.publish(new_pick(entry=1), at(9, 16))) is False
    assert tr.picks["ABC"]["entry"] == 100.0
    assert tr.picks["ABC"]["status"] == "open"


def test_marks_are_recorded_once_each(tr):
    run(tr.publish(new_pick(), at(9, 15)))
    run(tr.evaluate({"ABC": 101.0}, at(9, 16)))
    assert tr.picks["ABC"]["marks"].keys() == {"open", "0915"}
    run(tr.evaluate({"ABC": 102.0}, at(9, 21)))
    assert tr.picks["ABC"]["marks"]["0920"] == 102.0
    run(tr.evaluate({"ABC": 103.0}, at(9, 22)))
    assert tr.picks["ABC"]["marks"]["0920"] == 102.0


def test_long_stop_exits_at_stop_price(tr):
    run(tr.publish(new_pick(), at(9, 15)))
    run(tr.evaluate({"ABC": 90.0}, at(10, 0)))
    p = tr.picks["ABC"]
    assert p["status"] == "stop" and p["exit_price"] == 95.0
    assert p["return_pct"] == -5.0 and p["r"] == -1.0
    assert p["minutes"] == 45


def test_short_tracks_best_worst_and_stops_upward(tr):
    run(tr.publish(new_pick(side="short", stop=105.0), at(9, 15)))
    run(tr.evaluate({"ABC": 98.0}, at(9, 30)))
    assert tr.picks["ABC"]["best"] == 98.0
    run(tr.evaluate({"ABC": 106.0}, at(9, 40)))
    p = tr.picks["ABC"]
    assert p["status"] == "stop" and p["exit_price"] == 105.0 and p["worst"] == 106.0


def test_timeout_exits_at_last_price_and_closed_picks_are_frozen(tr):
    run(tr.publish(new_pick(), at(9, 15)))
    run(tr.evaluate({"ABC": 103.0}, at(15, 15)))
    p = tr.picks["ABC"]
    assert p["status"] == "timeout" and p["exit_price"] == 103.0 and p["return_pct"] == 3.0
    run(tr.evaluate({"ABC": 50.0}, at(15, 20)))
    assert tr.picks["ABC"]["exit_price"] == 103.0


def test_missing_price_is_skipped(tr):
    run(tr.publish(new_pick(), at(9, 15)))
    run(tr.evaluate({}, at(9, 30)))
    assert tr.picks["ABC"]["status"] == "open"


def test_today_reports_live_r(tr):
    run(tr.publish(new_pick(), at(9, 15)))
    run(tr.evaluate({"ABC": 102.5}, at(9, 30)))
    assert tr.today()[0]["live_r"] == 0.5


def test_replay_grades_stop_and_close(tr):
    picks = [
        {**new_pick("WIN"), "actual": {"high": 104, "low": 99, "close": 102}},
        {**new_pick("LOSS"), "actual": {"high": 101, "low": 94, "close": 98}},
        {**new_pick("SHORT", side="short", stop=105.0), "actual": {"high": 103, "low": 97, "close": 98}},
        new_pick("NODATA"),
    ]
    assert run(tr.record_replay(picks, "2026-01-02")) == 3
    assert tr.picks["WIN"]["status"] == "timeout" and tr.picks["WIN"]["return_pct"] == 2.0
    assert tr.picks["LOSS"]["status"] == "stop" and tr.picks["LOSS"]["return_pct"] == -5.0
    assert tr.picks["SHORT"]["return_pct"] == 2.0
    assert tr.picks["WIN"]["source"] == "replay" and "actual" not in tr.picks["WIN"]
    assert run(tr.record_replay(picks, "2026-01-02")) == 0   # already stored


def test_target_exit_for_long_and_short(tr):
    run(tr.publish(new_pick("LNG", target=110.0), at(9, 15)))
    run(tr.publish(new_pick("SHT", side="short", stop=105.0, target=90.0), at(9, 15)))
    run(tr.evaluate({"LNG": 111.0, "SHT": 89.0}, at(10, 0)))
    lng, sht = tr.picks["LNG"], tr.picks["SHT"]
    assert lng["status"] == "target" and lng["exit_price"] == 110.0 and lng["return_pct"] == 10.0
    assert sht["status"] == "target" and sht["exit_price"] == 90.0 and sht["return_pct"] == 10.0
