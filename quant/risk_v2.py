"""
Risk-control study for the live plan (top-N picks per day)
=========================================================
Same picks as the live site (calibrated forecast, positive expected return
after cost, top N across both sides by expected edge), entered at the open
and exited at the close, with different risk controls:

    stop k σ          stop-loss at k × the stock's daily volatility
    cap X%            stop never further than X% from entry
    σ ≤ Y%            skip stocks more volatile than Y% a day
    inverse-vol       position size ∝ 1/σ (equal risk per position)
                      instead of equal rupees per position

Everything is measured on the *portfolio*: average day, worst day, worst
single position's hit to the portfolio, and maximum drawdown. Stop-only
rules are exact with daily data (no target, so only "was the stop touched"
matters). Controls are chosen on 2018–24 and reported on 2025–26.

Run after research_v2 --save-preds:  python -m quant.risk_v2
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .calibrate_v2 import fit, load
from .research_v2 import HOLDOUT_START

N = 5


def picks(d: pd.DataFrame, max_sigma: float | None) -> pd.DataFrame:
    x = d if max_sigma is None else d[d["sigma"] <= max_sigma]
    out = []
    for date, g in x.groupby(level="date"):
        c = pd.concat([g[g.el > 0].assign(side="long", e=lambda t: t.el),
                       g[g.es > 0].assign(side="short", e=lambda t: t.es)]).nlargest(N, "e")
        out.append(c)
    return pd.concat(out)


def run(p: pd.DataFrame, k: float, cap: float | None, inv_vol: bool, fixed_slot: bool = False) -> pd.DataFrame:
    dist = k * p["sigma"]
    if cap is not None:
        dist = np.minimum(dist, cap)
    long = p["side"] == "long"
    hit = np.where(long, p["dn"] <= -dist, p["up"] >= dist)
    r = np.where(hit, -dist, np.where(long, p["raw"], -p["raw"])) - p["cost"]
    x = p.assign(r=r)
    w = (1 / x["sigma"]) if inv_vol else pd.Series(1.0, index=x.index)
    # fixed_slot: every position is 1/N of capital; on days with fewer picks
    # the rest stays in cash instead of piling into one or two stocks.
    x["w"] = (1.0 / N) if fixed_slot else w / w.groupby(level="date").transform("sum")
    x["contrib"] = x["w"] * x["r"]
    return x


def stats(x: pd.DataFrame) -> dict:
    day = x.groupby(level="date")["contrib"].sum()
    eq = day.cumsum()
    return {"avg_day": day.mean() * 100, "worst_day": day.min() * 100, "losing_days": (day < 0).mean() * 100,
            "worst_pos_hit": x["contrib"].min() * 100, "max_dd": (eq - eq.cummax()).min() * 100,
            "sharpe": day.mean() / day.std() * 250 ** 0.5}


def main() -> None:
    d = load()
    a, bm, br = fit(d)
    d["cal"] = a + bm * d["mk"] + br * d["rel"]
    d["el"], d["es"] = d["cal"] - d["cost"], -d["cal"] - d["cost"]
    variants = [
        ("current: 1.5σ stop, equal ₹", 1.5, None, None, False),
        ("1σ stop", 1.0, None, None, False),
        ("1.5σ stop, cap 3%", 1.5, 0.03, None, False),
        ("1.5σ stop, cap 2%", 1.5, 0.02, None, False),
        ("1.5σ stop, skip σ>4%", 1.5, None, 0.04, False),
        ("1.5σ stop, inverse-vol size", 1.5, None, None, True),
        ("1.5σ, cap 3%, inverse-vol", 1.5, 0.03, None, True),
        ("1.5σ, cap 3%, skip σ>4%, inverse-vol", 1.5, 0.03, 0.04, True),
        ("1.5σ, cap 3%, max 1/N per stock", 1.5, 0.03, None, False, True),
        ("1.5σ, cap 2%, max 1/N per stock", 1.5, 0.02, None, False, True),
        ("1.5σ, no cap, max 1/N per stock", 1.5, None, None, False, True),
    ]
    cache = {}
    print(f"top {N} picks/day — portfolio metrics (% of capital)")
    print(f"{'variant':38} {'period':8} {'avg/day':>8} {'worst day':>9} {'losing':>7} {'worst pos':>9} {'max DD':>8} {'Sharpe':>6}")
    for name, k, cap, ms, iv, *rest in variants:
        if ms not in cache:
            cache[ms] = picks(d, ms)
        x = run(cache[ms], k, cap, iv, *rest)
        dates = x.index.get_level_values("date")
        for per, mask in (("dev", dates < HOLDOUT_START), ("holdout", dates >= HOLDOUT_START)):
            s = stats(x[mask])
            print(f"{name:38} {per:8} {s['avg_day']:+7.3f}% {s['worst_day']:+8.2f}% {s['losing_days']:6.0f}% "
                  f"{s['worst_pos_hit']:+8.2f}% {s['max_dd']:+7.1f}% {s['sharpe']:6.2f}")


if __name__ == "__main__":
    main()
