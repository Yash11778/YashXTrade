"""
Auth API Routes
================
MongoDB-backed signup / login / logout / session lookup.

    POST /api/auth/signup   -> create account, return token + user
    POST /api/auth/login    -> verify credentials, return token + user
    POST /api/auth/logout   -> revoke the current token's session
    GET  /api/auth/me       -> current user for a bearer token
    GET  /api/auth/health   -> whether the database is reachable
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from pymongo.errors import DuplicateKeyError, PyMongoError

from auth import db as mongo
from auth.security import (
    create_token,
    decode_token,
    hash_password,
    password_problem,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


# ── Request / Response models ────────────────────────────────────────

# Hard ceiling on the request body field only, so a huge "password" is turned
# away with a 422 before any hashing work; the 72-byte rule is in password_problem.
MAX_PASSWORD_CHARS = 1024

class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(max_length=MAX_PASSWORD_CHARS)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=MAX_PASSWORD_CHARS)


def _public_user(doc: dict) -> dict:
    """Shape a user document for the client — never leaks password_hash."""
    return {
        "id": str(doc["_id"]),
        "name": doc.get("name", ""),
        "email": doc.get("email", ""),
        "created_at": (
            doc["created_at"].isoformat() if doc.get("created_at") else None
        ),
    }


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        503,
        "Database unavailable. Is MONGODB_URI set and MongoDB running? "
        f"({type(exc).__name__})",
    )


# ── Token plumbing ────────────────────────────────────────────────────

def _bearer_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


async def current_user(request: Request) -> dict:
    """FastAPI dependency: resolve the bearer token to a user document.

    Rejects tokens whose session row is gone (signed out) or expired.
    """
    token = _bearer_token(request)
    if not token:
        raise HTTPException(401, "Not authenticated.")

    payload = decode_token(token)
    if not payload:
        raise HTTPException(401, "Invalid or expired token.")

    try:
        session = await mongo.sessions().find_one({"_id": payload.get("jti")})
        if not session:
            raise HTTPException(401, "Session has been signed out.")

        try:
            oid = ObjectId(payload.get("sub", ""))
        except (InvalidId, TypeError):
            raise HTTPException(401, "Invalid token subject.")

        user = await mongo.users().find_one({"_id": oid})
    except HTTPException:
        raise
    except PyMongoError as e:
        raise _unavailable(e)

    if not user:
        raise HTTPException(401, "User no longer exists.")

    user["_token_jti"] = payload.get("jti")
    return user


# ── Endpoints ─────────────────────────────────────────────────────────

@router.post("/signup")
async def signup(req: SignupRequest):
    """Create an account and sign the user straight in."""
    problem = password_problem(req.password)
    if problem:
        raise HTTPException(400, problem)

    email = req.email.strip().lower()
    name = req.name.strip()

    try:
        await mongo.ensure_indexes()

        now = datetime.now(timezone.utc)
        doc = {
            "name": name,
            "email": email,
            "password_hash": hash_password(req.password),
            "created_at": now,
        }

        try:
            result = await mongo.users().insert_one(doc)
        except DuplicateKeyError:
            # The unique index is the source of truth, so concurrent signups
            # for the same email can't both succeed.
            raise HTTPException(409, "An account with that email already exists.")

        doc["_id"] = result.inserted_id
        token = await _start_session(str(result.inserted_id))
    except HTTPException:
        raise
    except PyMongoError as e:
        raise _unavailable(e)

    return {"token": token, "user": _public_user(doc)}


@router.post("/login")
async def login(req: LoginRequest):
    """Verify credentials and issue a token."""
    email = req.email.strip().lower()

    try:
        await mongo.ensure_indexes()
        user = await mongo.users().find_one({"email": email})
    except PyMongoError as e:
        raise _unavailable(e)

    # Same message either way so the endpoint can't be used to discover
    # which email addresses are registered.
    if not user or not verify_password(req.password, user.get("password_hash", "")):
        raise HTTPException(401, "Incorrect email or password.")

    try:
        token = await _start_session(str(user["_id"]))
    except PyMongoError as e:
        raise _unavailable(e)

    return {"token": token, "user": _public_user(user)}


@router.post("/logout")
async def logout(user: dict = Depends(current_user)):
    """Revoke the current token's session."""
    try:
        await mongo.sessions().delete_one({"_id": user["_token_jti"]})
    except PyMongoError as e:
        raise _unavailable(e)
    return {"ok": True}


@router.get("/me")
async def me(user: dict = Depends(current_user)):
    """Return the signed-in user for the supplied bearer token."""
    return {"user": _public_user(user)}


@router.get("/health")
async def auth_health():
    """Report whether the auth database is reachable."""
    ok = await mongo.ping()
    return {
        "database": "up" if ok else "down",
        "db_name": mongo.get_db_name(),
    }


async def _start_session(user_id: str) -> str:
    """Mint a token and record its session document."""
    token, jti, expires_at = create_token(user_id)
    await mongo.sessions().insert_one({
        "_id": jti,
        "user_id": user_id,
        "created_at": datetime.now(timezone.utc),
        "expires_at": expires_at,   # TTL index reaps this automatically
    })
    return token
