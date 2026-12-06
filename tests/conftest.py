"""Shared fixtures: an in-memory stand-in for MongoDB and a FastAPI test client."""

import itertools

import pytest
from pymongo.errors import DuplicateKeyError


class FakeCollection:
    """Just enough of pymongo's async collection API for the auth routes."""

    def __init__(self, unique=None):
        self.docs: list[dict] = []
        self.unique = unique
        self._ids = itertools.count(1)

    async def find_one(self, query):
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items()):
                return dict(d)
        return None

    async def insert_one(self, doc):
        if self.unique and any(d.get(self.unique) == doc.get(self.unique) for d in self.docs):
            raise DuplicateKeyError("duplicate")
        if "_id" not in doc:
            from bson import ObjectId
            doc["_id"] = ObjectId()
        self.docs.append(dict(doc))
        return type("R", (), {"inserted_id": doc["_id"]})()

    async def delete_one(self, query):
        for i, d in enumerate(self.docs):
            if all(d.get(k) == v for k, v in query.items()):
                del self.docs[i]
                break


@pytest.fixture
def fake_db(monkeypatch):
    from auth import db as mongo
    users, sessions = FakeCollection(unique="email"), FakeCollection()

    async def noop():
        return None

    async def up():
        return True

    monkeypatch.setattr(mongo, "users", lambda: users)
    monkeypatch.setattr(mongo, "sessions", lambda: sessions)
    monkeypatch.setattr(mongo, "ensure_indexes", noop)
    monkeypatch.setattr(mongo, "ping", up)
    return type("DB", (), {"users": users, "sessions": sessions})


@pytest.fixture
def client(fake_db):
    from fastapi.testclient import TestClient
    from api.app import app
    return TestClient(app)  # not used as a context manager: no live engine is started
