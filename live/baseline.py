"""Previous-session index levels from NSE's daily index archive."""

from __future__ import annotations

import logging
from datetime import date, timedelta

from .sources import NSEClient, SourceError

log = logging.getLogger("yashxtrade.live")


def index_prev_day(nse: NSEClient, session_day: date, name: str = "Nifty 50") -> dict | None:
    d = session_day - timedelta(days=1)
    for _ in range(10):
        if d.weekday() < 5:
            try:
                rows = nse.index_close(d)
            except SourceError:
                rows = None
            if rows and name in rows:
                r = rows[name]
                return {
                    "date": d.isoformat(),
                    "open": float(r["Open Index Value"]), "high": float(r["High Index Value"]),
                    "low": float(r["Low Index Value"]), "close": float(r["Closing Index Value"]),
                }
        d -= timedelta(days=1)
    return None
