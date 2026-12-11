"""App start-up: the database must never block boot, and the engine can be switched off."""

import pytest
from fastapi.testclient import TestClient

from api import app as app_mod
from auth import db as mongo


@pytest.fixture
def engine_calls(monkeypatch):
    calls = []

    async def stop():
        calls.append("stop")

    monkeypatch.setattr(app_mod.live_engine, "start", lambda: calls.append("start"))
    monkeypatch.setattr(app_mod.live_engine, "stop", stop)

    async def close():
        calls.append("close")

    monkeypatch.setattr(mongo, "close", close)
    return calls


def test_boots_and_serves_health_when_database_is_down(monkeypatch, engine_calls):
    async def down():
        return False

    async def boom():
        raise AssertionError("indexes must not be built without a database")

    monkeypatch.setattr(mongo, "ping", down)
    monkeypatch.setattr(mongo, "ensure_indexes", boom)
    monkeypatch.delenv("LIVE_ENGINE", raising=False)
    with TestClient(app_mod.app) as c:
        assert c.get("/api/health").json() == {"status": "ok", "app": "YashXTrade"}
    assert engine_calls == ["start", "stop", "close"]


def test_index_setup_failure_does_not_stop_boot(monkeypatch, engine_calls):
    async def up():
        return True

    async def bad():
        raise RuntimeError("index build failed")

    monkeypatch.setattr(mongo, "ping", up)
    monkeypatch.setattr(mongo, "ensure_indexes", bad)
    with TestClient(app_mod.app) as c:
        assert c.get("/api/health").status_code == 200


def test_live_engine_can_be_disabled(monkeypatch, engine_calls):
    async def up():
        return True

    async def noop():
        return None

    monkeypatch.setattr(mongo, "ping", up)
    monkeypatch.setattr(mongo, "ensure_indexes", noop)
    monkeypatch.setenv("LIVE_ENGINE", "0")
    with TestClient(app_mod.app):
        pass
    assert "start" not in engine_calls and "stop" in engine_calls


def test_cors_origins_default_open_and_configurable(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert app_mod.cors_origins() == ["*"]
    monkeypatch.setenv("CORS_ORIGINS", " https://a.example ,https://b.example,, ")
    assert app_mod.cors_origins() == ["https://a.example", "https://b.example"]
    monkeypatch.setenv("CORS_ORIGINS", " , ")
    assert app_mod.cors_origins() == ["*"]
