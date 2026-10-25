"""
Live Intraday Desk routes
=========================
All routes require a signed-in user: buy/sell setups must stay private
(publishing recommendations to others needs SEBI Research Analyst
registration).

    GET /api/live/state       – full current picture (one-shot)
    GET /api/live/stream      – the same, pushed as Server-Sent Events
    GET /api/live/scorecard   – graded history of every published pick
"""

import asyncio
import json
from collections import defaultdict

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from live.engine import engine
from live.tracker import summarize
from .routes_auth import current_user

router = APIRouter(prefix="/api/live", tags=["live"])


@router.get("/state")
async def live_state(user: dict = Depends(current_user)):
    return engine.snapshot()


@router.get("/stream")
async def live_stream(request: Request, user: dict = Depends(current_user)):
    async def events():
        seen = -1
        while not await request.is_disconnected():
            if engine.version != seen:
                seen = engine.version
                yield f"data: {json.dumps(engine.snapshot(), default=str)}\n\n"
            else:
                yield ": ping\n\n"  # keeps proxies from closing an idle stream
            await engine.wait_for_change(seen, timeout=15)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/scorecard")
async def scorecard(days: int = Query(30, ge=1, le=365), user: dict = Depends(current_user)):
    rows = await engine.tracker.history(days)
    per_day = defaultdict(list)
    for r in rows:
        per_day[r["date"]].append(r)
    return {
        "summary": summarize(rows),
        "days": [{"date": d, **summarize(v)} for d, v in sorted(per_day.items(), reverse=True)],
        "picks": rows,
        "db_ok": engine.tracker.db_ok,
    }
