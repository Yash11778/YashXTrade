"""
Daily history up to the last session
====================================
``data_daily/`` ends in March 2026. The live model needs every stock's
history up to *yesterday*, so this appends NSE bhavcopies after the last
CSV date and back-adjusts for corporate actions.

Adjustment: the bhavcopy's previous close is *not* adjusted for splits or
bonuses, so ratios come from NSE's corporate-actions feed ("Face Value
Split … From Rs 10 To Re 1" → ×0.1, "Bonus 1:1" → ×0.5). Each ratio is
checked against the actual overnight price jump before it is applied;
every earlier price is multiplied by it (volume divided). Demergers have no
clean ratio, so those stocks are excluded for 60 sessions afterwards.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from live.sources import NSEClient, SourceError
from . import research as v1

log = logging.getLogger("yashxtrade.quant")
CACHE = v1.ROOT / "live_cache"


def _bhav_day(nse: NSEClient, day: date) -> dict | None:
    """{sym: [open, high, low, close, prev_close, volume]} (EQ only), {} for
    a non-trading day, None if it couldn't be fetched."""
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"bhavx_{day:%Y%m%d}.json"
    if path.exists():
        return json.loads(path.read_text())
    try:
        rows = nse.bhavcopy(day)
    except SourceError as e:
        log.warning("bhavcopy %s: %s", day, e)
        return None
    out = {}
    for r in rows or []:
        if r.get("SctySrs") != "EQ" or r.get("FinInstrmTp") != "STK":
            continue
        try:
            out[r["TckrSymb"]] = [float(r["OpnPric"]), float(r["HghPric"]), float(r["LwPric"]),
                                  float(r["ClsPric"]), float(r["PrvsClsgPric"]), float(r["TtlTradgVol"])]
        except (KeyError, ValueError):
            continue
    if day < date.today():
        path.write_text(json.dumps(out))
    return out


_SPLIT = re.compile(r"from\s+r[se]\.?\s*([\d.]+).*?to\s+r[se]\.?\s*([\d.]+)", re.I)
_BONUS = re.compile(r"bonus\s+(\d+)\s*:\s*(\d+)", re.I)


def corporate_actions(nse: NSEClient, start: date, end: date) -> tuple[list[tuple], list[tuple]]:
    """([(symbol, ex_date, price_factor, subject)], [(symbol, ex_date)] demergers)."""
    rows = nse._json("corporates-corporateActions?index=equities"
                     f"&from_date={start:%d-%m-%Y}&to_date={end:%d-%m-%Y}")
    factors, demergers = [], []
    for r in rows or []:
        subj = r.get("subject") or ""
        try:
            ex = pd.Timestamp(pd.to_datetime(r.get("exDate"), format="%d-%b-%Y"))
        except (ValueError, TypeError):
            continue
        low = subj.lower()
        if "split" in low or "consolidat" in low:
            m = _SPLIT.search(subj)
            if m and float(m.group(1)) > 0:
                factors.append((r["symbol"], ex, float(m.group(2)) / float(m.group(1)), subj))
        elif "bonus" in low:
            m = _BONUS.search(subj)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                factors.append((r["symbol"], ex, b / (a + b), subj))
        elif "demerger" in low:
            demergers.append((r["symbol"], ex))
    return factors, demergers


def load(until: date, nse: NSEClient | None = None, days: int = 320) -> dict[str, pd.DataFrame]:
    """Adjusted O/H/L/C/V panels for the last *days* sessions before *until*.
    ``P["exclude"]`` is a boolean frame of stock-days to keep out of the model."""
    nse = nse or NSEClient()
    P = v1.load_panel()
    last = P["C"].index[-1].date()

    d = last + timedelta(days=1)
    new_days = []
    while d < until:
        if d.weekday() < 5:
            data = _bhav_day(nse, d)
            if data:
                new_days.append((d, data))
        d += timedelta(days=1)

    exclude = None
    if new_days:
        idx = pd.DatetimeIndex([pd.Timestamp(d) for d, _ in new_days])
        frame = lambda j: pd.DataFrame([{s: v[j] for s, v in data.items()} for _, data in new_days], index=idx)
        new = {"O": frame(0), "H": frame(1), "L": frame(2), "C": frame(3), "V": frame(5)}

        # Seam: data_daily may already be adjusted for events after it ends.
        # Rescale it to the exchange's actual close on its last day.
        actual_last = frame(4).iloc[0]
        r = (P["C"].iloc[-1] / actual_last.reindex(P["C"].columns)).replace([np.inf, -np.inf], np.nan)
        r = r[(r - 1).abs() > 0.005].dropna()
        for k in "OHLC":
            P[k].loc[:, r.index] = P[k][r.index].div(r, axis=1)
        P["V"].loc[:, r.index] = P["V"][r.index].mul(r, axis=1)

        P = {k: pd.concat([P[k], new[k]]) for k in "OHLCV"}
        cols, dates = P["C"].columns, P["C"].index
        exclude = pd.DataFrame(False, index=dates, columns=cols)

        factors, demergers = corporate_actions(nse, last, until)
        applied = skipped = 0
        for sym, ex, fac, subj in factors:
            if sym not in cols or ex not in dates or ex <= dates[0]:
                continue
            i = dates.get_loc(ex)
            jump = P["O"].iloc[i][sym] / P["C"].iloc[i - 1][sym]
            if not np.isfinite(jump) or abs(jump / fac - 1) > 0.3:
                skipped += 1                       # ratio doesn't match prices: don't trust either
                exclude.loc[dates[max(0, i - 260):i + 60], sym] = True
                continue
            before = dates < ex
            for k in "OHLC":
                P[k].loc[before, sym] *= fac
            P["V"].loc[before, sym] /= fac
            applied += 1
        for sym, ex in demergers:
            if sym in cols:
                after = (dates >= ex)
                exclude.loc[after, sym] = exclude.loc[after, sym] | (np.cumsum(after) <= 60)[after]
        log.info("history: seam-rescaled %d, %d splits/bonuses applied, %d skipped, %d demergers excluded",
                 len(r), applied, skipped, len(demergers))

    # Anything still showing a >45% one-day move is most likely an event we
    # couldn't adjust (older demergers etc.). Keep those stocks out entirely.
    window = P["C"].iloc[-days:]
    jumps = (window / window.shift(1) - 1).abs().gt(0.45).any()
    if exclude is None:
        exclude = pd.DataFrame(False, index=P["C"].index, columns=P["C"].columns)
    exclude.loc[:, jumps[jumps].index] = True

    out = {k: v.iloc[-days:] for k, v in P.items()}
    out["exclude"] = exclude.iloc[-days:]
    return out


def equity_symbols(nse: NSEClient) -> set[str]:
    """NSE's list of listed equity shares (excludes ETFs, bonds, REITs…)."""
    r = nse._get(f"{nse.ARCHIVES}/content/equities/EQUITY_L.csv")
    lines = r.text.splitlines()[1:]
    return {ln.split(",")[0].strip() for ln in lines if ln.strip()}
