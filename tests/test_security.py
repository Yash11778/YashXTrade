"""Password hashing and JWT session-token checks for auth/security.py."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from auth import security

SECRET = "test-secret-that-is-at-least-32-bytes"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)


def test_hash_and_verify_round_trip():
    hashed = security.hash_password("correct horse")
    assert hashed != "correct horse"
    assert security.verify_password("correct horse", hashed)
    assert not security.verify_password("wrong horse", hashed)


def test_verify_password_rejects_garbage_hash():
    assert not security.verify_password("anything", "not-a-bcrypt-hash")


@pytest.mark.parametrize(
    "password, ok",
    [("12345", False), ("123456", True), ("a" * 72, True), ("a" * 73, False), ("é" * 37, False)],
)
def test_password_problem(password, ok):
    assert (security.password_problem(password) is None) is ok


def test_token_round_trip_carries_user_and_session_id():
    token, jti, expires_at = security.create_token("user-1")
    payload = security.decode_token(token)
    assert payload["sub"] == "user-1"
    assert payload["jti"] == jti
    assert expires_at - datetime.now(timezone.utc) > timedelta(days=6)


def test_each_token_gets_its_own_session_id():
    assert security.create_token("u")[1] != security.create_token("u")[1]


def test_token_signed_with_another_secret_is_rejected(monkeypatch):
    token, _, _ = security.create_token("user-1")
    monkeypatch.setenv("JWT_SECRET", "another-secret-that-is-long-enough-32b")
    assert security.decode_token(token) is None


def test_expired_token_is_rejected():
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    token = jwt.encode({"sub": "u", "jti": "x", "exp": past}, SECRET, algorithm=security.ALGORITHM)
    assert security.decode_token(token) is None


def test_default_secret_detection(monkeypatch):
    assert not security.is_using_default_secret()
    monkeypatch.delenv("JWT_SECRET")
    assert security.is_using_default_secret()
