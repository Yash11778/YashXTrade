"""Market-hours, throttling and error-isolation logic of the live engine."""

import asyncio
import time
from datetime import datetime

import pytest

from live.engine import LiveEngine
from live.sources import IST, SourceError


@pytest.fixture
def eng():
    return LiveEngine()


def at(h, m, day=8):
    """A weekday (Mon 2026-12-07 + offset) at h:m IST; day=12 is a Saturday."""
    return datetime(2026, 12, day, h, m, tzinfo=IST)


def test_status_is_stale_until_nse_answers(eng):
    assert eng._status_stale()
    eng.status_ok_at = time.monotonic()
    assert not eng._status_stale()
    eng.status_ok_at = time.monotonic() - 181
    assert eng._status_stale()


def test_market_open_trusts_nse_when_it_says_open(eng):
    eng.market["open"] = True
    assert eng._market_open(at(20, 0))


def test_market_open_falls_back_to_clock_when_nse_is_silent(eng):
    assert eng._market_open(at(10, 0))
    assert eng._market_open(at(9, 15))
    assert not eng._market_open(at(9, 14))
    assert not eng._market_open(at(15, 30))
    assert not eng._market_open(at(10, 0, day=12))  # Saturday


def test_clock_fallback_is_ignored_while_nse_is_answering(eng):
    eng.status_ok_at = time.monotonic()
    assert not eng._market_open(at(10, 0))


def test_in_session_includes_pre_open(eng):
    assert eng._in_session(at(9, 0))
    assert eng._in_session(at(9, 14))
    assert not eng._in_session(at(8, 59))
    assert not eng._in_session(at(9, 5, day=12))


def test_due_throttles_a_job(eng):
    assert eng._due("x", 60)
    assert not eng._due("x", 60)
    assert eng._due("y", 60)
    eng._last["x"] -= 61
    assert eng._due("x", 60)


def test_job_success_clears_a_previous_error(eng):
    eng.errors["j"] = {"error": "old"}

    async def ok():
        return None

    assert asyncio.run(eng._job("j", ok())) is True
    assert "j" not in eng.errors
    assert eng._dirty


def test_job_records_expected_and_unexpected_errors(eng):
    async def source_down():
        raise SourceError("nse down")

    async def boom():
        raise RuntimeError("bug")

    assert asyncio.run(eng._job("a", source_down())) is False
    assert eng.errors["a"]["error"] == "nse down"
    assert asyncio.run(eng._job("b", boom())) is False
    assert eng.errors["b"]["error"].startswith("RuntimeError")


def test_bump_wakes_waiters_and_bumps_version(eng):
    async def run():
        seen = eng.version
        waiter = asyncio.create_task(eng.wait_for_change(seen, timeout=5))
        await asyncio.sleep(0)
        eng._bump()
        await asyncio.wait_for(waiter, 1)
        return eng.version - seen

    assert asyncio.run(run()) == 1


def test_wait_for_change_returns_at_once_when_already_stale(eng):
    eng._bump()
    asyncio.run(asyncio.wait_for(eng.wait_for_change(0, timeout=5), 1))
