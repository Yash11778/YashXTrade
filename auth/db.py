"""
MongoDB Connection
===================
Single async client shared across the app, created lazily on first use so
importing the module never blocks or requires a reachable database.

Configure with:
    MONGODB_URI  -- connection string (default: mongodb://localhost:27017)
    MONGODB_DB   -- database name     (default: quantlabs)

Works with a local mongod or a MongoDB Atlas ``mongodb+srv://`` URI.
"""

from __future__ import annotations

import os

from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

_client: AsyncMongoClient | None = None
_indexes_ready = False

DEFAULT_URI = "mongodb://localhost:27017"
DEFAULT_DB = "quantlabs"


def get_uri() -> str:
    return os.environ.get("MONGODB_URI", DEFAULT_URI)


def get_db_name() -> str:
    return os.environ.get("MONGODB_DB", DEFAULT_DB)


def get_client() -> AsyncMongoClient:
    """Return the shared async client, creating it on first call."""
    global _client
    if _client is None:
        _client = AsyncMongoClient(
            get_uri(),
            serverSelectionTimeoutMS=5000,
            uuidRepresentation="standard",
        )
    return _client


def get_db():
    """Return the application database handle."""
    return get_client()[get_db_name()]


def users():
    return get_db()["users"]


def sessions():
    return get_db()["sessions"]


async def ensure_indexes() -> None:
    """Create the indexes the auth flow relies on. Safe to call repeatedly.

    - unique index on ``users.email`` makes duplicate signups a database-level
      error rather than a race between check-then-insert.
    - TTL index on ``sessions.expires_at`` lets MongoDB expire stale sessions.
    """
    global _indexes_ready
    if _indexes_ready:
        return

    await users().create_index("email", unique=True, name="uniq_email")
    await sessions().create_index("expires_at", expireAfterSeconds=0, name="ttl_expiry")
    await sessions().create_index("user_id", name="by_user")
    _indexes_ready = True


async def ping() -> bool:
    """Return True if the database is reachable."""
    try:
        await get_client().admin.command("ping")
        return True
    except PyMongoError:
        return False


async def close() -> None:
    """Close the shared client (called on app shutdown)."""
    global _client, _indexes_ready
    if _client is not None:
        await _client.close()
        _client = None
        _indexes_ready = False
