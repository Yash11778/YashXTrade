"""
Password hashing + JWT issuing/verification
============================================
Passwords are hashed with bcrypt. Tokens are JWTs carrying a ``jti`` that
maps to a row in the ``sessions`` collection, so signing out actually
revokes the token server-side instead of only clearing it in the browser.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

ALGORITHM = "HS256"
TOKEN_TTL_HOURS = 24 * 7  # one week

# bcrypt truncates silently past 72 bytes; reject rather than accept a
# password whose tail never gets hashed.
MAX_PASSWORD_BYTES = 72


def get_secret() -> str:
    """Return the JWT signing secret.

    Falls back to a fixed development secret so local dev works out of the
    box; production must set JWT_SECRET (see ``verify_config``).
    """
    return os.environ.get("JWT_SECRET", "dev-only-insecure-secret-change-me")


def is_using_default_secret() -> bool:
    return not os.environ.get("JWT_SECRET")


def hash_password(password: str) -> str:
    """Return a bcrypt hash of *password*."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    """Constant-time check of *password* against a stored bcrypt *hashed*."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> str | None:
    """Return a human-readable complaint about *password*, or None if fine."""
    if len(password) < 6:
        return "Password must be at least 6 characters."
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return "Password must be at most 72 bytes."
    return None


def create_token(user_id: str) -> tuple[str, str, datetime]:
    """Mint a JWT for *user_id*.

    Returns ``(token, jti, expires_at)`` -- the caller stores the ``jti`` as a
    session document so the token can be revoked on sign-out.
    """
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=TOKEN_TTL_HOURS)
    jti = uuid.uuid4().hex

    token = jwt.encode(
        {"sub": user_id, "jti": jti, "iat": now, "exp": expires_at},
        get_secret(),
        algorithm=ALGORITHM,
    )
    return token, jti, expires_at


def decode_token(token: str) -> dict | None:
    """Return the token payload, or None if invalid/expired."""
    try:
        return jwt.decode(token, get_secret(), algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
