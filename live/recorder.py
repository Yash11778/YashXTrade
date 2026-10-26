"""
Intraday recorder
=================
Saves one NSE full-market snapshot per minute (price, cumulative volume and
turnover for every EQ stock, plus the main indices) to
``live_cache/minutes/YYYY-MM-DD.csv.gz``. Free intraday history doesn't go
back far enough for a minute-level model, so this builds our own, one
session at a time.
"""

from __future__ import annotations

import csv
import gzip
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "live_cache" / "minutes"
INDICES = ("NIFTY 50", "NIFTY BANK", "INDIA VIX", "NIFTY MIDCAP 100", "NIFTY SMALLCAP 100")


class MinuteRecorder:
    def __init__(self) -> None:
        self.last_minute: str | None = None

    def record(self, when: datetime, rows: list[dict], indices: dict[str, dict]) -> bool:
        minute = when.strftime("%Y-%m-%d %H:%M")
        if minute == self.last_minute:
            return False
        self.last_minute = minute
        ROOT.mkdir(parents=True, exist_ok=True)
        path = ROOT / f"{when:%Y-%m-%d}.csv.gz"
        new = not path.exists()
        with gzip.open(path, "at", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "symbol", "ltp", "pchange", "volume_lakh", "value_cr"])
            for r in rows:
                if r.get("series") == "EQ":
                    w.writerow([minute, r["symbol"], r.get("lastPrice"), r.get("pchange"),
                                r.get("totalTradedVolume"), r.get("totalTradedValue")])
            for name in INDICES:
                if name in indices:
                    w.writerow([minute, f"^{name}", indices[name].get("last"), indices[name].get("percentChange"), "", ""])
        return True
