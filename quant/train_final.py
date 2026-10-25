"""
Train the deployable intraday model
===================================
Fits the v2 LightGBM (same features, parameters and target as the
walk-forward study) on the most recent ``TRAIN_DAYS`` sessions — history
extended to the last trading day with NSE bhavcopies — and saves it with
the out-of-sample calibration table for the live site.

Run:  python -m quant.train_final
"""

from __future__ import annotations

import json
import time
from datetime import date

import lightgbm as lgb
import numpy as np
import pandas as pd

from live.sources import NSEClient
from . import history, research as v1
from .research_v2 import LGB_PARAMS, N_TREES, TRAIN_DAYS, build

MODEL_PATH = v1.OUT_DIR / "lgbm_v2.txt"
DISASTER_STOP_SIGMA = 3.0   # chosen on the development period (2σ and 3σ tested)
META_PATH = v1.OUT_DIR / "lgbm_v2.json"


def clean_panel(P: dict, equities: set[str]) -> dict:
    """Equity shares only, with untrustworthy stock-days blanked out."""
    keep = [c for c in P["C"].columns if c in equities]
    ex = P["exclude"][keep]
    out = {k: P[k][keep].mask(ex) for k in "OHLC"}
    out["V"] = P["V"][keep].mask(ex)
    return out


def main() -> None:
    t0 = time.time()
    nse = NSEClient()
    P = history.load(date.today(), nse, days=100_000)
    P = clean_panel(P, history.equity_symbols(nse))
    df, feats = build(P)
    dates = df.index.get_level_values("date").unique().sort_values()
    train_days = dates[-TRAIN_DAYS:]
    tr = df[df.index.get_level_values("date").isin(train_days)]
    print(f"training on {len(tr):,} stock-days, {train_days[0].date()} → {train_days[-1].date()}")
    model = lgb.train(LGB_PARAMS, lgb.Dataset(tr[feats], tr["y"]), N_TREES)
    v1.OUT_DIR.mkdir(exist_ok=True)
    model.save_model(str(MODEL_PATH))

    ev = json.loads((v1.OUT_DIR / "evaluate_v2.json").read_text())
    cal = json.loads((v1.OUT_DIR / "calibration_v2.json").read_text())
    imp = pd.Series(model.feature_importance("gain"), index=feats)
    meta = {
        "version": "lgbm_v2",
        "trained_at": pd.Timestamp.now().isoformat(),
        "trained_from": str(train_days[0].date()),
        "trained_to": str(train_days[-1].date()),
        "rows": int(len(tr)),
        "features": feats,
        "importance": (imp / imp.sum()).round(4).sort_values(ascending=False).to_dict(),
        "barrier_sigma": v1.BARRIER_SIGMA,
        "calibration": ev["calibration"],
        "backtest": {k: ev["sims"][k] for k in ev["sims"] if k.startswith(("net|", "rank|cs|"))},
        # Out-of-sample forecast calibration fitted on the development period:
        # expected return = a + market_slope × market part + relative_slope × stock part
        "calib": {k: cal[k] for k in ("intercept", "market_slope", "relative_slope", "fitted_on")},
        "plan_backtest": {k: v for k, v in cal["results"].items() if k.startswith(("calibrated+3σ", "raw-model"))},
        "disaster_stop_sigma": DISASTER_STOP_SIGMA,
        "trials": ev["trials"] + 8,
    }
    META_PATH.write_text(json.dumps(meta, indent=1, default=float))
    print(f"saved {MODEL_PATH.name} ({time.time() - t0:.0f}s)")
    print("top features:", list(meta["importance"].items())[:8])


if __name__ == "__main__":
    main()
