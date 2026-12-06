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
