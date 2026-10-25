"""
Live Quant Scorer
=================
Applies the trained LightGBM intraday model (``quant_models/lgbm_v2.txt``)
to today's opening prices.

* ``prepare(day)`` loads adjusted daily history up to yesterday (once a day).
* ``score(opens)`` appends today's open (the pre-open auction price), builds
  exactly the features used in research, and returns, per stock:

      pred           model score (expected open→close return in σ units)
      exp_ret        calibrated expected open→close return
      cost           Dhan fees + estimated full spread + 0.02% impact
      exp_long/short expected return after cost for a long / short
      decile, p_up, p_target_first …   what happened historically to stocks
                     in the same score decile (out-of-sample calibration)

Nothing here is tuned on live data; it is the walk-forward model as tested.
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta

import lightgbm as lgb
import numpy as np
import pandas as pd

from quant import history, research as v1
from quant.research_v2 import FIXED_COST, live_rows
from quant.train_final import META_PATH, MODEL_PATH, clean_panel
from .sources import NSEClient

log = logging.getLogger("yashxtrade.live")


class QuantScorer:
    def __init__(self) -> None:
        self.model: lgb.Booster | None = None
        self.meta: dict = {}
        self.panel: dict | None = None
        self.day: date | None = None
        self.actual: dict | None = None
        self.error = ""

    def load_model(self) -> bool:
        if self.model is not None:
            return True
        if not MODEL_PATH.exists():
            self.error = "Model file missing — run `python -m quant.train_final`."
            return False
        self.model = lgb.Booster(model_file=str(MODEL_PATH))
        self.meta = json.loads(META_PATH.read_text())
        return True

    def ready(self) -> bool:
        return self.model is not None and self.panel is not None

    def prepare(self, nse: NSEClient, day: date) -> None:
        """Blocking: adjusted history for the sessions before *day*."""
        if not self.load_model():
            return
        P = history.load(day + timedelta(days=1), nse, days=321)
        P = clean_panel(P, history.equity_symbols(nse))
        ts = pd.Timestamp(day)
        # The day's own bars (if already published) are kept apart and used
        # only to grade replays; the model sees sessions strictly before it.
        self.actual = {k: P[k].loc[ts] for k in "OHLC"} if ts in P["C"].index else None
        keep = P["C"].index < ts
        self.panel = {k: v[keep] for k, v in P.items()}
        self.day = day
        last = self.panel["C"].index[-1].date()
        log.info("quant: history ready through %s for %s (%d stocks)", last, day, self.panel["C"].shape[1])

    def score(self, opens: dict[str, float]) -> pd.DataFrame:
        P = self.panel
        today = pd.Timestamp(self.day)
        o = pd.Series(opens, dtype=float).reindex(P["C"].columns)
        nan_row = pd.DataFrame(np.nan, index=[today], columns=P["C"].columns)
        P2 = {k: pd.concat([P[k], nan_row]) for k in "HLCV"}
        P2["O"] = pd.concat([P["O"], pd.DataFrame([o.to_numpy()], index=[today], columns=P["C"].columns)])
        rows = live_rows(P2)
        rows = rows[rows["open"].notna()]
        if rows.empty:
            return rows

        feats = self.meta["features"]
        rows["pred"] = self.model.predict(rows[feats])
        contrib = self.model.predict(rows[feats], pred_contrib=True)   # per-feature SHAP values
        for j, f in enumerate(feats):
            rows[f"c_{f}"] = contrib[:, j]
        # Calibrate: the raw model is ~3× over-confident about market-wide
        # moves and slightly about stock-specific ones (fitted on 2018–2024).
        c = self.meta["calib"]
        raw = rows["pred"] * rows["sigma"]
        mkt = raw.mean()
        rows["exp_ret"] = c["intercept"] + c["market_slope"] * mkt + c["relative_slope"] * (raw - mkt)
        rows["cost"] = FIXED_COST + rows["spread"]
        rows["exp_long"] = rows["exp_ret"] - rows["cost"]
        rows["exp_short"] = -rows["exp_ret"] - rows["cost"]

        # Same cross-sectional decile definition as the research calibration.
        rows["decile"] = pd.qcut(rows["pred"].rank(method="first"), 10, labels=False).astype(int)
        cal = {c["dec"]: c for c in self.meta["calibration"]}
        for col in ("ret_mean", "p_up", "p_long_target_first", "p_short_target_first", "n"):
            rows["hist_" + col] = rows["decile"].map(lambda d, c=col: cal.get(d, {}).get(c))
        return rows

    def info(self) -> dict:
        m = self.meta
        if not m:
            return {"ready": False, "error": self.error}
        bt = m.get("plan_backtest", {})
        pick = lambda k: {x: bt.get(k, {}).get(x) for x in ("mean_pct", "ann_sharpe", "win_days", "psr", "picks", "longs", "shorts")}
        return {
            "ready": self.ready(),
            "error": self.error,
            "version": m.get("version"),
            "trained_from": m.get("trained_from"),
            "trained_to": m.get("trained_to"),
            "history_through": str(self.panel["C"].index[-1].date()) if self.panel else None,
            "top_features": list(m.get("importance", {}).items())[:8],
            "dev": pick("calibrated+3σ stop|dev"),
            "holdout": pick("calibrated+3σ stop|holdout"),
            "calib": m.get("calib"),
            "disaster_stop_sigma": m.get("disaster_stop_sigma"),
            "trials": m.get("trials"),
        }
