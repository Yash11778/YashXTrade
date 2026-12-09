"""Tracker persistence (load_day / save / history) against a fake Mongo collection."""

import asyncio
from datetime import datetime, timedelta, timezone

from pymongo.errors import PyMongoError

from live import tracker as tracker_mod
from live.tracker import Tracker

IST = timezone(timedelta(hours=5, minutes=30))


def run(coro):
    return asyncio.run(coro)


class Cursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, *a):
        return self

    def limit(self, n):
        return self

    def __aiter__(self):
        async def gen():
            for d in self.docs:
                yield d
        return gen()


class Coll:
    def __init__(self, docs=(), fail=False):
        self.docs, self.fail, self.saved, self.queries = list(docs), fail, [], []

    def find(self, query):
        if self.fail:
            raise PyMongoError("down")
        self.queries.append(query)
        want = query["date"]
        if isinstance(want, dict):
            return Cursor(d for d in self.docs if d["date"] >= want["$gte"])
        return Cursor(d for d in self.docs if d["date"] == want)

    async def create_index(self, *a, **k):
        if self.fail:
            raise PyMongoError("down")

    async def replace_one(self, flt, doc, upsert=False):
        if self.fail:
            raise PyMongoError("down")
        self.saved.append((flt, doc))


def pick():
    return {"symbol": "ABC", "side": "long", "entry": 100.0, "stop": 95.0, "target": None,
            "exit_by": "x", "exp_ret": 0.01, "date": "2026-01-05"}


def test_load_day_restores_published_picks_and_strips_ids(monkeypatch):
    coll = Coll([{"_id": "2026-01-05:ABC", **pick()}, {"_id": "2026-01-02:Z", "symbol": "Z", "date": "2026-01-02"}])
    monkeypatch.setattr(tracker_mod, "_coll", lambda: coll)
    t = Tracker()
    run(t.load_day("2026-01-05"))
    assert list(t.picks) == ["ABC"] and "_id" not in t.picks["ABC"] and t.db_ok


def test_load_day_is_a_no_op_for_the_same_day(monkeypatch):
    coll = Coll()
    monkeypatch.setattr(tracker_mod, "_coll", lambda: coll)
    t = Tracker()
    run(t.load_day("2026-01-05"))
    run(t.load_day("2026-01-05"))
    assert len(coll.queries) == 1


def test_load_day_falls_back_to_memory_when_db_is_down(monkeypatch):
    monkeypatch.setattr(tracker_mod, "_coll", lambda: Coll(fail=True))
    t = Tracker()
    run(t.load_day("2026-01-05"))
    assert t.db_ok is False and t.picks == {}


def test_publish_is_saved_with_day_and_symbol_key(monkeypatch):
    coll = Coll()
    monkeypatch.setattr(tracker_mod, "_coll", lambda: coll)
    t = Tracker()
    t.day = "2026-01-05"
    assert run(t.publish(pick(), datetime(2026, 1, 5, 9, 16, tzinfo=IST))) is True
    flt, doc = coll.saved[0]
    assert flt == {"_id": "2026-01-05:ABC"} and doc["_id"] == "2026-01-05:ABC"


def test_failed_save_marks_db_down_but_keeps_the_pick(monkeypatch):
    monkeypatch.setattr(tracker_mod, "_coll", lambda: Coll(fail=True))
    t = Tracker()
    t.day = "2026-01-05"
    assert run(t.publish(pick(), datetime(2026, 1, 5, 9, 16, tzinfo=IST))) is True
    assert t.db_ok is False and "ABC" in t.picks


def test_history_reads_db_and_drops_ids(monkeypatch):
    coll = Coll([{"_id": "k", **pick(), "date": "2999-01-01"}])
    monkeypatch.setattr(tracker_mod, "_coll", lambda: coll)
    t = Tracker()
    rows = run(t.history(30))
    assert rows and "_id" not in rows[0]
    assert "$gte" in coll.queries[0]["date"]


def test_history_falls_back_to_todays_picks_on_db_error(monkeypatch):
    monkeypatch.setattr(tracker_mod, "_coll", lambda: Coll(fail=True))
    t = Tracker()
    t.picks = {"ABC": {**pick(), "last": 101.0}}
    rows = run(t.history(30))
    assert [r["symbol"] for r in rows] == ["ABC"]
