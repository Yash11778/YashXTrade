"""The SSE stream route: first event is a snapshot, idle ticks are pings, it stops on disconnect."""

import asyncio
import json

from api import routes_live
from api.routes_live import engine


class FakeRequest:
    def __init__(self, disconnect_after):
        self.calls = 0
        self.disconnect_after = disconnect_after

    async def is_disconnected(self):
        self.calls += 1
        return self.calls > self.disconnect_after


def _collect(request):
    async def run():
        resp = await routes_live.live_stream(request, user={})
        return resp, [chunk async for chunk in resp.body_iterator]

    return asyncio.run(run())


def test_stream_sends_snapshot_then_ping_and_stops_on_disconnect(monkeypatch):
    monkeypatch.setattr(engine, "snapshot", lambda: {"market": {"open": True}})

    async def no_wait(seen, timeout):
        return None

    monkeypatch.setattr(engine, "wait_for_change", no_wait)
    resp, chunks = _collect(FakeRequest(disconnect_after=2))

    assert resp.media_type == "text/event-stream"
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"
    assert chunks[0].startswith("data: ")
    assert json.loads(chunks[0][len("data: "):]) == {"market": {"open": True}}
    assert chunks[1] == ": ping\n\n"          # nothing changed since the snapshot
    assert len(chunks) == 2


def test_stream_resends_when_the_engine_version_changes(monkeypatch):
    monkeypatch.setattr(engine, "snapshot", lambda: {"v": engine.version})

    async def bump(seen, timeout):
        engine.version += 1

    monkeypatch.setattr(engine, "wait_for_change", bump)
    monkeypatch.setattr(engine, "version", 5)
    _, chunks = _collect(FakeRequest(disconnect_after=2))
    assert [c.startswith("data: ") for c in chunks] == [True, True]
    assert json.loads(chunks[1][6:]) == {"v": 6}
