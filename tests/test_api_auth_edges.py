"""Auth route edge cases: bad tokens, revoked sessions, deleted users, database outages."""

import pytest
from bson import ObjectId
from pymongo.errors import PyMongoError

from auth import db as mongo
from auth.security import create_token

GOOD = {"name": "  Asha  ", "email": "Asha@Example.com", "password": "Correct-horse-9battery"}


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_signup_trims_the_name(client, fake_db):
    assert client.post("/api/auth/signup", json=GOOD).json()["user"]["name"] == "Asha"


def test_blank_name_is_rejected(client):
    assert client.post("/api/auth/signup", json={**GOOD, "name": ""}).status_code == 422


def test_non_bearer_authorization_header_is_rejected(client):
    assert client.get("/api/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_token_whose_user_was_deleted_is_rejected(client, fake_db):
    token = client.post("/api/auth/signup", json=GOOD).json()["token"]
    fake_db.users.docs.clear()
    r = client.get("/api/auth/me", headers=auth(token))
    assert r.status_code == 401
    assert "no longer exists" in r.json()["detail"]


def test_token_with_a_malformed_subject_is_rejected(client, fake_db):
    token, jti, _ = create_token("not-an-object-id")
    fake_db.sessions.docs.append({"_id": jti})
    r = client.get("/api/auth/me", headers=auth(token))
    assert r.status_code == 401
    assert "subject" in r.json()["detail"]


def test_token_without_a_session_row_is_signed_out(client, fake_db):
    token, _, _ = create_token(str(ObjectId()))
    r = client.get("/api/auth/me", headers=auth(token))
    assert r.status_code == 401
    assert "signed out" in r.json()["detail"]


class _Down:
    async def find_one(self, *a, **k):
        raise PyMongoError("down")

    insert_one = delete_one = find_one


@pytest.fixture
def db_down(monkeypatch, fake_db):
    monkeypatch.setattr(mongo, "users", lambda: _Down())
    monkeypatch.setattr(mongo, "sessions", lambda: _Down())


def test_signup_login_and_me_report_503_when_database_is_down(client, db_down):
    assert client.post("/api/auth/signup", json=GOOD).status_code == 503
    login = {"email": "asha@example.com", "password": GOOD["password"]}
    assert client.post("/api/auth/login", json=login).status_code == 503
    token, _, _ = create_token(str(ObjectId()))
    assert client.get("/api/auth/me", headers=auth(token)).status_code == 503


def test_oversized_password_is_rejected_before_hashing(client, fake_db):
    body = {"email": "a@b.co", "password": "x" * 5000}
    assert client.post("/api/auth/login", json=body).status_code == 422
    assert client.post("/api/auth/signup", json={**body, "name": "A"}).status_code == 422


def test_login_reports_503_when_the_session_cannot_be_stored(client, fake_db, monkeypatch):
    client.post("/api/auth/signup", json=GOOD)

    async def down(*a, **k):
        raise PyMongoError("down")
    monkeypatch.setattr(fake_db.sessions, "insert_one", down)
    r = client.post("/api/auth/login", json={"email": GOOD["email"], "password": GOOD["password"]})
    assert r.status_code == 503


def test_logout_reports_503_when_the_session_cannot_be_revoked(client, fake_db, monkeypatch):
    token = client.post("/api/auth/signup", json=GOOD).json()["token"]

    async def down(*a, **k):
        raise PyMongoError("down")
    monkeypatch.setattr(fake_db.sessions, "delete_one", down)
    assert client.post("/api/auth/logout", headers=auth(token)).status_code == 503


def test_logout_revokes_the_token_for_good(client, fake_db):
    token = client.post("/api/auth/signup", json=GOOD).json()["token"]
    assert client.post("/api/auth/logout", headers=auth(token)).json() == {"ok": True}
    assert client.get("/api/auth/me", headers=auth(token)).status_code == 401
