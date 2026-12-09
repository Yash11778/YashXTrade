"""auth/db.py configuration helpers and lazy client creation (no database contacted)."""

import pytest

from auth import db


def test_defaults_when_env_missing(monkeypatch):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    monkeypatch.delenv("MONGODB_DB", raising=False)
    assert db.get_uri() == db.DEFAULT_URI and db.get_db_name() == db.DEFAULT_DB


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://example:1/")
    monkeypatch.setenv("MONGODB_DB", "other")
    assert db.get_uri() == "mongodb://example:1/" and db.get_db_name() == "other"


@pytest.mark.anyio
async def test_ping_false_when_unreachable(monkeypatch):
    class Boom:
        class admin:
            @staticmethod
            async def command(*a, **k):
                from pymongo.errors import PyMongoError
                raise PyMongoError("down")
    monkeypatch.setattr(db, "get_client", lambda: Boom)
    assert await db.ping() is False


class FakeColl:
    def __init__(self):
        self.calls = []

    async def create_index(self, field, **kw):
        self.calls.append((field, kw))


@pytest.mark.anyio
async def test_ensure_indexes_creates_unique_email_and_ttl_once(monkeypatch):
    users, sessions = FakeColl(), FakeColl()
    monkeypatch.setattr(db, "users", lambda: users)
    monkeypatch.setattr(db, "sessions", lambda: sessions)
    monkeypatch.setattr(db, "_indexes_ready", False)
    await db.ensure_indexes()
    await db.ensure_indexes()   # second call is a no-op
    assert users.calls == [("email", {"unique": True, "name": "uniq_email"})]
    assert ("expires_at", {"expireAfterSeconds": 0, "name": "ttl_expiry"}) in sessions.calls
    assert len(sessions.calls) == 2


@pytest.mark.anyio
async def test_close_drops_the_shared_client_and_index_flag(monkeypatch):
    closed = []

    class C:
        async def close(self):
            closed.append(True)

    monkeypatch.setattr(db, "_client", C())
    monkeypatch.setattr(db, "_indexes_ready", True)
    await db.close()
    assert closed == [True] and db._client is None and db._indexes_ready is False
    await db.close()   # closing twice is harmless
    assert closed == [True]


@pytest.mark.anyio
async def test_ping_true_when_server_answers(monkeypatch):
    class Ok:
        class admin:
            @staticmethod
            async def command(name):
                assert name == "ping"
    monkeypatch.setattr(db, "get_client", lambda: Ok)
    assert await db.ping() is True
