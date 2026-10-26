"""
Hourly price history (Yahoo, 60-minute bars, ~2 years)
=====================================================
Raw material for the intraday re-ranking model. NSE hourly bars start at
9:15, 10:15 … 15:15, so the 15:15 bar's open is the 3:15 PM exit price.

Downloads politely — one stock every few seconds, a long pause on HTTP 429 —
and caches each stock under ``live_cache/hourly/`` so it can be stopped and
resumed. Universe: the most liquid NSE equities in the model's price range
(₹10–₹1,000) from the latest cached bhavcopies.

Run:  python -m quant.hourly_data [max_stocks]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests

from . import research as v1

OUT = v1.ROOT / "live_cache" / "hourly"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
PAUSE = 2.5
COOLDOWN = 300


def universe(n: int) -> list[str]:
    files = sorted((v1.ROOT / "live_cache").glob("bhavx_*.json"))[-20:]
    turnover: dict[str, list[float]] = {}
    price: dict[str, float] = {}
    for f in files:
        for sym, (o, h, l, c, pc, vol) in json.loads(f.read_text()).items():
            turnover.setdefault(sym, []).append(c * vol)
            price[sym] = c
    avg = {s: sum(v) / len(v) for s, v in turnover.items() if len(v) >= 10}
    ok = [s for s, t in avg.items() if t >= v1.MIN_TURNOVER and v1.MIN_PRICE <= price[s] <= v1.MAX_PRICE]
    return sorted(ok, key=lambda s: avg[s], reverse=True)[:n]


def fetch(sym: str) -> pd.DataFrame | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym)}.NS?interval=60m&range=730d"
    while True:
        r = requests.get(url, headers=UA, timeout=20)
        if r.status_code == 429:
            print(f"  429 from Yahoo — pausing {COOLDOWN}s", flush=True)
            time.sleep(COOLDOWN)
            continue
        if r.status_code == 404:
            return None
        r.raise_for_status()
        res = (r.json().get("chart") or {}).get("result") or []
        if not res or not res[0].get("timestamp"):
            return None
        q = res[0]["indicators"]["quote"][0]
        df = pd.DataFrame({"o": q["open"], "h": q["high"], "l": q["low"], "c": q["close"], "v": q["volume"]},
                          index=pd.to_datetime(res[0]["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata"))
        return df.dropna(subset=["c"])


def main(n: int = 800) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    syms = universe(n)
    print(f"{len(syms)} stocks to fetch", flush=True)
    for i, s in enumerate(syms):
        path = OUT / f"{s}.csv.gz"
        if path.exists():
            continue
        try:
            df = fetch(s)
        except requests.RequestException as e:
            print(f"  {s}: {e}", flush=True)
            time.sleep(PAUSE)
            continue
        if df is not None and len(df):
            df.to_csv(path)
        if i % 50 == 0:
            print(f"{i}/{len(syms)} done", flush=True)
        time.sleep(PAUSE)
    print("finished", flush=True)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 800)
