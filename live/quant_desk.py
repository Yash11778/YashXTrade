"""
Quant pick construction
=======================
Turns scored stocks into tradable long/short picks:

1. Candidates: positive expected return *after* that stock's own cost,
   best first (``exp_long`` / ``exp_short`` from the scorer). Stocks under
   ASM/GSM surveillance, or costing over 1.5% to trade, are dropped.
2. Live checks from each candidate's quote:
     * circuit band ≤ 2%  → dropped (barely moves, can lock)
     * shorts with band ≤ 5% → dropped (upper circuit can trap a short)
     * during market hours the real bid/ask replaces the spread estimate,
       and the pick is dropped if the edge no longer covers it
3. Plan (as backtested): enter at the open, exit at 3:15 PM. A wide 3 σ
   "disaster" stop guards against freak days; there is no profit target —
   tight stops/targets cut the backtested edge from ~0.5%/day to ~0.03%.
4. "Why": the model's own per-feature contributions (LightGBM SHAP values),
   translated into words.
"""

from __future__ import annotations

import math
from datetime import date, datetime

import pandas as pd

from quant.research_v2 import FIXED_COST, MKT_FEATURES as MARKET_FEATURES
from .sources import IST

PER_SIDE = 10
CANDIDATES_PER_SIDE = 16
FEES_AND_IMPACT = FIXED_COST            # spread is added on top
MAX_COST = 0.015    # picks costing more than 1.5% round trip did worst in 2018–24 (quant/risk_v2.py)
DISASTER_SIGMA = 3.0

LABELS = {
    "gap": "Opening gap", "gap_z": "Gap relative to its usual volatility", "gap_idio": "Gap vs the market's gap",
    "r1": "Yesterday's return", "r1_intra": "Yesterday's open→close move", "r1_idio": "Yesterday's stock-specific move",
    "r5": "Last 5 days' return", "mom1m": "Last month's return", "mom12": "12-month momentum",
    "vol_shock": "Yesterday's volume vs normal", "yz_vol": "Volatility", "amihud": "Illiquidity",
    "hi52": "Closeness to 52-week high", "range_pos": "Where yesterday closed in its range", "beta": "Market beta",
    "liq_size": "Liquidity / size", "intra20": "Its usual intraday drift", "night20": "Its usual overnight drift",
    "max20": "Biggest up-day in the last month", "ivol": "Stock-specific volatility", "cs_spread": "Estimated bid-ask spread",
    "mkt_gap": "Whole market's gap today", "gap_disp": "How differently stocks gapped", "mkt_r1": "Market yesterday",
    "mkt_r5": "Market last week", "mkt_intra1": "Market's intraday move yesterday", "weekday": "Day of week",
}


def _level(z: float) -> str:
    if z >= 1.5:
        return "very high"
    if z >= 0.5:
        return "high"
    if z <= -1.5:
        return "very low"
    if z <= -0.5:
        return "low"
    return "average"


def explain(row: pd.Series, feats: list[str], side: str, calib: dict, market_exp: float,
            sigma_median: float, n: int = 3) -> list[str]:
    """Market context first, then the stock-specific factors that pushed this
    stock's forecast in the pick's direction. SHAP values are scaled by the
    same calibration slopes as the forecast, so the numbers add up."""
    out = [f"Market-wide setup: the average stock is expected to move {market_exp * 100:+.2f}% open→close today"]
    ratio = row["sigma"] / sigma_median if sigma_median else 1.0
    if ratio >= 1.3:
        out.append(f"Volatile: moves about {ratio:.1f}× as much as the typical stock "
                   f"(σ {row['sigma'] * 100:.1f}%/day), so the market-wide move counts more")
    stock = [f for f in feats if f not in MARKET_FEATURES]
    contrib = pd.Series({f: row[f"c_{f}"] * calib["relative_slope"] for f in stock})
    contrib = contrib.sort_values(ascending=(side == "short"))
    for f, c in contrib.items():
        if (c <= 0 and side == "long") or (c >= 0 and side == "short") or len(out) > n + 1:
            break
        effect = abs(c) * row["sigma"] * 100
        if f == "gap":
            desc = f"Opened {row['gap_raw'] * 100:+.1f}% vs yesterday's close"
        else:
            desc = f"{LABELS.get(f, f)}: {_level(row[f])} vs other stocks"
        out.append(f"{desc} → {'+' if side == 'long' else '−'}{effect:.2f}% vs the average stock")
    return out


def candidates(scored: pd.DataFrame, surveillance: set[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    s = scored[~scored.index.isin(surveillance)]
    s = s[s["cost"] <= MAX_COST]
    longs = s[s["exp_long"] > 0].nlargest(CANDIDATES_PER_SIDE, "exp_long")
    shorts = s[s["exp_short"] > 0].nlargest(CANDIDATES_PER_SIDE, "exp_short")
    return longs, shorts


def _tick_round(x: float, tick: float, up: bool) -> float:
    tick = tick or 0.05
    n = x / tick
    return round((math.ceil(n - 1e-9) if up else math.floor(n + 1e-9)) * tick, 2)


def build_pick(sym: str, row: pd.Series, side: str, quote: dict | None, feats: list[str],
               day: date, live: bool, calib: dict, market_exp: float,
               sigma_median: float) -> tuple[dict | None, str]:
    entry = float(row["open"])
    sigma = float(row["sigma"])
    q = quote or {}
    prev = float(row["prev_close"])
    upper, lower = q.get("upper_circuit"), q.get("lower_circuit")
    band = (upper - prev) / prev * 100 if upper and prev else None
    if band is not None and band <= 2.5:
        return None, "2% circuit band"
    if side == "short" and band is not None and band <= 5.5:
        return None, "short in a 5% circuit band"

    spread, spread_src = float(row["spread"]), "estimate"
    bid, ask = q.get("bid"), q.get("ask")
    if live and bid and ask and ask > bid:
        spread, spread_src = (ask - bid) / ((ask + bid) / 2), "live order book"
    cost = FEES_AND_IMPACT + spread
    exp = float(row["exp_ret"]) if side == "long" else -float(row["exp_ret"])
    net = exp - cost
    if cost > MAX_COST:
        return None, "costs over 1.5% (spread too wide)"
    if net <= 0:
        return None, "edge doesn't cover the spread"

    tick = q.get("tick") or 0.05
    move = DISASTER_SIGMA * sigma * entry
    if side == "long":
        stop = _tick_round(entry - move, tick, False)
        if lower and stop < lower:
            stop = lower
        p_win = row.get("hist_p_up")
    else:
        stop = _tick_round(entry + move, tick, True)
        if upper and stop > upper:
            stop = upper
        p_win = 1 - row["hist_p_up"] if row.get("hist_p_up") is not None else None
    if abs(entry - stop) < sigma * entry:
        return None, "circuit band tighter than its volatility"

    exit_by = datetime(day.year, day.month, day.day, 15, 15, tzinfo=IST)
    return {
        "symbol": sym,
        "side": side,
        "entry": round(entry, 2),
        "stop": stop,
        "target": None,
        "exit_by": exit_by.isoformat(),
        "sigma_pct": round(sigma * 100, 2),
        "exp_ret": round(exp, 5),
        "exp_ret_pct": round(exp * 100, 3),
        "cost_pct": round(cost * 100, 3),
        "exp_net_pct": round(net * 100, 3),
        "spread_src": spread_src,
        "decile": int(row["decile"]) + 1,
        "p_win": round(float(p_win), 3) if p_win is not None else None,
        "hist_n": int(row["hist_n"]) if row.get("hist_n") is not None else None,
        "gap_pct": round(float(row["gap_raw"]) * 100, 2),
        "band_pct": round(band, 1) if band else None,
        "industry": q.get("industry"),
        "company": q.get("company"),
        "why": explain(row, feats, side, calib, market_exp, sigma_median),
        "stop_pct": round(abs(entry - stop) / entry * 100, 2),
    }, ""
