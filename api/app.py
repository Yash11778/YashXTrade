"""
YashXTrade API
==============
Auth (MongoDB users + sessions) and the live intraday quant desk.

Run:
    uvicorn api.app:app --reload --port 8000
"""

from dotenv import load_dotenv
load_dotenv()

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from auth import db as mongo
from auth.security import is_using_default_secret
from .routes_auth import router as auth_router
from .routes_live import router as live_router
from live.engine import engine as live_engine

log = logging.getLogger("yashxtrade")


def cors_origins() -> list[str]:
    """Browser origins allowed to call the API: ``CORS_ORIGINS`` (comma
    separated) or, when unset, any origin. Sessions use bearer tokens rather
    than cookies, so an open default is safe; set it to lock the API down to
    your frontend's URL."""
    raw = os.environ.get("CORS_ORIGINS", "")
    return [o.strip() for o in raw.split(",") if o.strip()] or ["*"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Prepare Mongo indexes at boot, but never block startup on the DB.

    An unreachable database degrades to "auth is down" rather than keeping
    the live engine from starting.
    """
    if await mongo.ping():
        try:
            await mongo.ensure_indexes()
            log.info("MongoDB connected (db=%s)", mongo.get_db_name())
        except Exception as e:  # index creation is best-effort at boot
            log.warning("MongoDB index setup failed: %s", e)
    else:
        log.warning(
            "MongoDB unreachable at %s — auth endpoints will return 503.",
            mongo.get_uri().split("@")[-1],  # keep credentials out of logs
        )

    if is_using_default_secret():
        log.warning("JWT_SECRET is not set — using the insecure dev default.")

    # Live intraday desk: background market-data loop (LIVE_ENGINE=0 disables).
    if os.environ.get("LIVE_ENGINE", "1") != "0":
        live_engine.start()

    yield
    await live_engine.stop()
    await mongo.close()


app = FastAPI(
    title="YashXTrade",
    description="Live NSE intraday quant desk",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(live_router)


@app.get("/api/health")
async def health():
    return {"status": "ok", "app": "YashXTrade"}

