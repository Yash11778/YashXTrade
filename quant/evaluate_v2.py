"""
Evaluate v2 predictions under different selection rules and cost
assumptions, and build the probability calibration used live.

Selection rules
    rank   top/bottom K by model score (what research_v2 reports)
    net    top/bottom K by *expected return after that stock's own cost*
           (score × σ − cost), and only if that expectation is positive

Cost scenarios (per round trip)
    cs     Dhan fees + full Corwin–Schultz spread + 0.02%   (conservative)
    cs/2   Dhan fees + half that spread + 0.02%
    flat   Dhan fees + 0.04% slippage                       (optimistic)

Run after ``python -m quant.research_v2 --save-preds``.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import research as v1
from .research_v2 import FIXED_COST, HOLDOUT_START, K, deflated, sharpe_stats

FEES = 0.0011
COSTS = {
    "cs": lambda s: FIXED_COST + s,
    "cs/2": lambda s: FIXED_COST + s / 2,
    "flat": lambda s: FEES + 0.0004 + 0 * s,
}


def simulate(d: pd.DataFrame, rule: str, cost_name: str) -> pd.DataFrame:
    d = d.assign(cost=COSTS[cost_name](d["spread"]))
    d["exp_long"] = d["pred"] * d["sigma"] - d["cost"]
    d["exp_short"] = -d["pred"] * d["sigma"] - d["cost"]
    rows = []
    for date, g in d.groupby(level="date"):
        if len(g) < 4 * K:
            continue
        if rule == "rank":
            g = g.sort_values("pred")
            lo, hi = g.head(K), g.tail(K)
        else:
            hi = g[g["exp_long"] > 0].nlargest(K, "exp_long")
            lo = g[g["exp_short"] > 0].nlargest(K, "exp_short")
        long_r = float((hi["raw"] - hi["cost"]).mean()) if len(hi) else 0.0
        short_r = float((-lo["raw"] - lo["cost"]).mean()) if len(lo) else 0.0
        n_l, n_s = len(hi), len(lo)
        both = (long_r * n_l + short_r * n_s) / (n_l + n_s) if n_l + n_s else 0.0
        rows.append({"date": date, "long": long_r, "short": short_r, "both": both, "n_long": n_l, "n_short": n_s})
    return pd.DataFrame(rows).set_index("date")


def calibration(d: pd.DataFrame, barrier: float = v1.BARRIER_SIGMA) -> list[dict]:
    """Score decile → what actually happened, from out-of-sample predictions."""
    d = d.copy()
    d["dec"] = d.groupby(level="date")["pred"].transform(
        lambda s: pd.qcut(s.rank(method="first"), 10, labels=False))
    hit_up = d["up"] >= barrier * d["sigma"]
    hit_dn = d["dn"] <= -barrier * d["sigma"]
    d["long_first"] = hit_up & ~hit_dn       # both touched → path unknown → counted against us
    d["short_first"] = hit_dn & ~hit_up
    d["p_up"] = d["raw"] > 0
    g = d.groupby("dec")
    out = pd.DataFrame({
        "pred_lo": g["pred"].quantile(0.0), "pred_hi": g["pred"].quantile(1.0),
        "pred_mean": g["pred"].mean(), "ret_mean": g["raw"].mean(), "ret_median": g["raw"].median(),
        "p_up": g["p_up"].mean(), "p_long_target_first": g["long_first"].mean(),
        "p_short_target_first": g["short_first"].mean(), "n": g.size(),
    }).reset_index()
    return out.round(5).to_dict("records")


def main() -> None:
    preds = pd.read_pickle(v1.OUT_DIR / "v2_preds.pkl")
    df = pd.read_pickle(v1.OUT_DIR / "v2_panel.pkl")
    d = df.loc[preds.index, ["raw", "sigma", "spread", "up", "dn", "turn20"]].assign(pred=preds["lgbm_v2"])
    d = d[d["pred"].notna()]

    prior = json.loads((v1.OUT_DIR / "research_v2_results.json").read_text())
    trial_srs = [prior[m]["dev"][s]["daily_sr"] for m in prior for s in ("long", "short", "both")] + [0.0] * 4

    sims = {}
    for rule in ("rank", "net"):
        for cost in COSTS:
            p = simulate(d, rule, cost)
            sims[(rule, cost)] = p
            dev = p[p.index < HOLDOUT_START]
            for side in ("long", "short", "both"):
                trial_srs.append(sharpe_stats(dev[side])["daily_sr"])

    report = {}
    print(f"{'rule':5} {'cost':5} {'part':8} {'side':5}  mean/day   Sharpe  win   PSR    DSR   avg picks")
    for (rule, cost), p in sims.items():
        for part, q in (("dev", p[p.index < HOLDOUT_START]), ("holdout", p[p.index >= HOLDOUT_START])):
            for side in ("long", "short", "both"):
                s = sharpe_stats(q[side])
                s["dsr"] = deflated(s, trial_srs)
                n = q["n_long"].mean() if side == "long" else q["n_short"].mean() if side == "short" else (q["n_long"] + q["n_short"]).mean()
                report[f"{rule}|{cost}|{part}|{side}"] = {**s, "avg_picks": round(float(n), 1)}
                print(f"{rule:5} {cost:5} {part:8} {side:5}  {s['mean_pct']:+.3f}%  {s['ann_sharpe']:+6.2f}  "
                      f"{s['win_days']:.0%}  {s['psr']:.3f}  {s['dsr']:.3f}  {n:5.1f}")
    cal = calibration(d)
    print(pd.DataFrame(cal).to_string())
    out = {"trials": len(trial_srs), "sims": report, "calibration": cal}
    (v1.OUT_DIR / "evaluate_v2.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
