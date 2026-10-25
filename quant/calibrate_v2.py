"""
Forecast calibration + exit-rule test for v2 (development period only)
=====================================================================
1. Regress realised open→close returns on the model's out-of-sample
   forecast, split into its market-wide part (the day's average across
   stocks) and the stock-specific part, using 2018–2024 only. The raw model
   is ~3× over-confident on the market part; the fitted slopes shrink it.
2. Compare holding to the close against 2σ / 3σ disaster stops, with
   cost-aware selection (positive expected return after each stock's own
   cost, up to K per side).

Writes quant_models/calibration_v2.json (read by train_final.py).
Run after ``python -m quant.research_v2 --save-preds``:
    python -m quant.calibrate_v2
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import research as v1
from .research_v2 import FIXED_COST, HOLDOUT_START, K, sharpe_stats


def load() -> pd.DataFrame:
    preds = pd.read_pickle(v1.OUT_DIR / "v2_preds.pkl")
    df = pd.read_pickle(v1.OUT_DIR / "v2_panel.pkl")
    d = df.loc[preds.index, ["raw", "sigma", "spread", "up", "dn"]].assign(pred=preds["lgbm_v2"])
    d = d.dropna(subset=["pred"])
    d["cost"] = FIXED_COST + d["spread"]
    d["exp_raw"] = d["pred"] * d["sigma"]
    d["mk"] = d["exp_raw"].groupby(level="date").transform("mean")
    d["rel"] = d["exp_raw"] - d["mk"]
    return d


def fit(d: pd.DataFrame) -> tuple[float, float, float]:
    dev = d.index.get_level_values("date") < HOLDOUT_START
    X = np.column_stack([np.ones(dev.sum()), d.loc[dev, "mk"], d.loc[dev, "rel"]])
    (a, bm, br), *_ = np.linalg.lstsq(X, d.loc[dev, "raw"].to_numpy(), rcond=None)
    return float(a), float(bm), float(br)


def simulate(d: pd.DataFrame, exp_col: str, stop_sigma: float | None) -> pd.DataFrame:
    x = d.assign(el=d[exp_col] - d["cost"], es=-d[exp_col] - d["cost"])
    if stop_sigma:
        s = stop_sigma * x["sigma"]
        x["lr"] = np.where(x["dn"] <= -s, -s, x["raw"])
        x["sr"] = np.where(x["up"] >= s, -s, -x["raw"])
    else:
        x["lr"], x["sr"] = x["raw"], -x["raw"]
    out = []
    for date, g in x.groupby(level="date"):
        hi = g[g.el > 0].nlargest(K, "el")
        lo = g[g.es > 0].nlargest(K, "es")
        r = pd.concat([hi["lr"] - hi["cost"], lo["sr"] - lo["cost"]])
        out.append({"date": date, "r": r.mean() if len(r) else 0.0, "n": len(r), "nl": len(hi), "ns": len(lo)})
    return pd.DataFrame(out).set_index("date")


def main() -> None:
    d = load()
    a, bm, br = fit(d)
    print(f"calibration on dev: intercept {a * 100:+.3f}%  market slope {bm:.3f}  stock-specific slope {br:.3f}")
    d["cal"] = a + bm * d["mk"] + br * d["rel"]

    res = {}
    for name, col, stop in (("raw-model", "exp_raw", None), ("calibrated", "cal", None),
                            ("calibrated+2σ stop", "cal", 2.0), ("calibrated+3σ stop", "cal", 3.0)):
        p = simulate(d, col, stop)
        for part, q in (("dev", p[p.index < HOLDOUT_START]), ("holdout", p[p.index >= HOLDOUT_START])):
            s = sharpe_stats(q["r"])
            res[f"{name}|{part}"] = {**s, "picks": round(q["n"].mean(), 1), "longs": round(q["nl"].mean(), 1),
                                     "shorts": round(q["ns"].mean(), 1), "days_no_trade": int((q["n"] == 0).sum())}
            print(f"{name:20} {part:8} {s['mean_pct']:+.3f}%/day  Sharpe {s['ann_sharpe']:+.2f}  "
                  f"win {s['win_days']:.0%}  picks {q['n'].mean():.1f} (L {q['nl'].mean():.1f} / S {q['ns'].mean():.1f})")

    mk = d["cal"].groupby(level="date").mean()
    real = d["raw"].groupby(level="date").mean()
    q = pd.qcut(mk, 10, labels=False)
    print(pd.DataFrame({"calibrated": mk.groupby(q).mean() * 100, "realised": real.groupby(q).mean() * 100}).round(3).T)

    out = {"intercept": a, "market_slope": bm, "relative_slope": br,
           "fitted_on": "dev 2018-07..2024-12", "results": res}
    (v1.OUT_DIR / "calibration_v2.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
