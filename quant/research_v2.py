"""
Intraday Model v2
=================
Extends v1 (``research.py``) in four ways, without letting the test data
influence any choice:

1. **Hold-out.**  2018–2024 is the development period. 2025-01-01 onward is
   locked and evaluated once, with the settings fixed beforehand.

2. **More features** (all known at 9:15 on day t):
      gap_z       gap ÷ the stock's own volatility
      gap_idio    gap minus the market-wide average gap
      intra20     mean open→close return, last 20 days   (Lou, Polk & Skouras 2019,
      night20     mean close→open return, last 20 days    "A tug of war")
      max20       largest daily return, last 20 days      (Bali, Cakici & Whitelaw 2011)
      ivol        60-day idiosyncratic volatility          (Ang, Hodrick, Xing & Zhang 2006)
      cs_spread   Corwin–Schultz (2012) bid-ask spread estimate
   plus market-wide context: average gap, gap dispersion, market return
   yesterday / last week, weekday.

3. **Non-linear model.** LightGBM, retrained every quarter on the previous
   three years only, with a one-day embargo before each test block
   (López de Prado 2018, ch. 7). Hyper-parameters are fixed up front and
   deliberately conservative (large leaves, L2 penalty) — not tuned.

4. **Per-stock costs.** Dhan intraday charges (≈0.11%) + the stock's
   estimated full bid-ask spread (half paid on entry, half on exit) + 0.02%
   impact. Illiquid stocks therefore have to earn more to be worth trading.

Portfolios are equal-weight, K stocks per side per day, entered at the open
and exited at the close. Results are reported for long, short and
long+short, with Sharpe, Probabilistic Sharpe and the Deflated Sharpe Ratio
(Bailey & López de Prado 2014) adjusted for every variant tried.

Run:  python -m quant.research_v2
"""

from __future__ import annotations

import json
import math
import sys
import time
from statistics import NormalDist

import lightgbm as lgb
import numpy as np
import pandas as pd

from . import research as v1

HOLDOUT_START = pd.Timestamp("2025-01-01")
TRAIN_DAYS = 750
RETRAIN_EVERY = 63
K = 10
FIXED_COST = 0.0011 + 0.0002

XS_FEATURES = v1.FEATURES + ["gap_z", "gap_idio", "intra20", "night20", "max20", "ivol", "cs_spread"]
MKT_FEATURES = ["mkt_gap", "gap_disp", "mkt_r1", "mkt_r5", "mkt_intra1", "weekday"]

LGB_PARAMS = dict(
    objective="regression", learning_rate=0.05, num_leaves=31, min_data_in_leaf=2000,
    feature_fraction=0.8, bagging_fraction=0.7, bagging_freq=1, lambda_l2=10.0,
    verbose=-1, num_threads=0, seed=7,
)
N_TREES = 300


def corwin_schultz(H: pd.DataFrame, L: pd.DataFrame) -> pd.DataFrame:
    """Two-day high/low spread estimator; negative estimates set to 0."""
    hl = np.log(H / L) ** 2
    beta = hl + hl.shift(1)
    gamma = np.log(np.maximum(H, H.shift(1)) / np.minimum(L, L.shift(1))) ** 2
    k = 3 - 2 * math.sqrt(2)
    alpha = (np.sqrt(2 * beta) - np.sqrt(beta)) / k - np.sqrt(gamma / k)
    s = 2 * (np.exp(alpha) - 1) / (1 + np.exp(alpha))
    return s.clip(lower=0)


def frames(P: dict) -> dict:
    """Every wide (date × stock) frame the model needs. Shared by research
    and the live scorer so both compute features identically."""
    f, aux = v1.build_features(P)
    O, H, L, C = P["O"], P["H"], P["L"], P["C"]
    lag = lambda x, k=1: x.shift(k)
    ret = C / lag(C) - 1
    mkt = aux["mkt_ret"]
    intra = C / O - 1
    night = O / lag(C) - 1

    sigma = aux["sigma"]
    f["gap_z"] = f["gap"] / sigma
    mkt_gap = f["gap"].mean(axis=1)
    f["gap_idio"] = f["gap"].sub(mkt_gap, axis=0)
    f["intra20"] = lag(intra).rolling(20).mean()
    f["night20"] = lag(night).rolling(20).mean()
    f["max20"] = lag(ret).rolling(20).max()
    resid = ret - f["beta"].fillna(1.0).mul(mkt, axis=0)     # beta known at t, so no look-ahead
    f["ivol"] = lag(resid).rolling(60).std()
    spread = lag(corwin_schultz(H, L)).rolling(20).mean()
    f["cs_spread"] = spread
    f = {k: v.replace([np.inf, -np.inf], np.nan) for k, v in f.items()}

    tradable = ((aux["price"] >= v1.MIN_PRICE) & (aux["price"] <= v1.MAX_PRICE)
                & (aux["turn20"] >= v1.MIN_TURNOVER) & sigma.gt(0) & f["gap"].notna())
    traded = tradable & intra.notna()
    m = pd.DataFrame({
        "mkt_gap": mkt_gap,
        "gap_disp": f["gap"].where(tradable).std(axis=1),
        "mkt_r1": lag(mkt),
        "mkt_r5": lag(mkt).rolling(5).sum(),
        "mkt_intra1": lag(intra.where(traded).mean(axis=1)),
        "weekday": pd.Series(O.index.weekday, index=O.index),
    })
    return {"f": f, "aux": aux, "sigma": sigma, "spread": spread, "intra": intra,
            "tradable": tradable, "traded": traded, "m": m}


def build(P: dict) -> tuple[pd.DataFrame, list[str]]:
    """Long-format panel (one row per stock-day in the tradable universe)."""
    F = frames(P)
    O, H, L = P["O"], P["H"], P["L"]
    f, universe = F["f"], F["traded"]

    # Pull only tradable stock-days out of the wide matrices (memory-light).
    ri, ci = np.nonzero(universe.to_numpy())
    index = pd.MultiIndex.from_arrays([O.index[ri], O.columns[ci]], names=["date", "sym"])
    take = lambda wide: wide.to_numpy()[ri, ci]
    cols = {k: take(v1.robust_z(f[k].where(universe))).astype("float32") for k in XS_FEATURES}
    cols.update({
        "raw": take(F["intra"]), "sigma": take(F["sigma"]),
        "spread": np.clip(np.nan_to_num(take(F["spread"])), 0, 0.05),
        "turn20": take(F["aux"]["turn20"]), "up": take(H / O - 1), "dn": take(L / O - 1),
    })
    df = pd.DataFrame(cols, index=index)
    df = df[np.isfinite(df["raw"]) & np.isfinite(df["sigma"])]
    df = df.join(F["m"], on="date")
    for k in XS_FEATURES:
        df[k] = df[k].fillna(0).astype("float32")
    df["y"] = (df["raw"] / df["sigma"]).clip(-5, 5)
    return df, XS_FEATURES + MKT_FEATURES


def live_rows(P: dict) -> pd.DataFrame:
    """Model inputs for the panel's *last* day, whose only known price is
    the open (pre-open auction price). One row per tradable stock."""
    F = frames(P)
    d = P["O"].index[-1]
    mask = F["tradable"].loc[d]
    syms = mask[mask].index
    # z-score over the same universe the model was trained on that day
    row = {k: v1.robust_z(F["f"][k].where(F["tradable"]).loc[[d]]).loc[d, syms] for k in XS_FEATURES}
    out = pd.DataFrame(row).fillna(0).astype("float32")
    for k in MKT_FEATURES:
        out[k] = F["m"].loc[d, k]
    out["sigma"] = F["sigma"].loc[d, syms]
    out["spread"] = F["spread"].loc[d, syms].fillna(0).clip(0, 0.05)
    out["turn20"] = F["aux"]["turn20"].loc[d, syms]
    out["prev_close"] = F["aux"]["price"].loc[d, syms]
    out["open"] = P["O"].loc[d, syms]
    out["gap_raw"] = F["f"]["gap"].loc[d, syms]
    return out


def walk_forward_lgb(df: pd.DataFrame, feats: list[str]) -> pd.Series:
    dates = df.index.get_level_values("date").unique().sort_values()
    preds = []
    start = TRAIN_DAYS // 2
    for i in range(start, len(dates), RETRAIN_EVERY):
        test_days = dates[i:i + RETRAIN_EVERY]
        train_days = dates[max(0, i - 1 - TRAIN_DAYS):i - 1]           # 1-day embargo
        tr = df.loc[df.index.get_level_values("date").isin(train_days)]
        te = df.loc[df.index.get_level_values("date").isin(test_days)]
        model = lgb.train(LGB_PARAMS, lgb.Dataset(tr[feats], tr["y"]), N_TREES)
        preds.append(pd.Series(model.predict(te[feats]), index=te.index))
        print(f"  trained to {train_days[-1].date()}, predicted {test_days[0].date()}…{test_days[-1].date()}", flush=True)
    return pd.concat(preds)


def walk_forward_linear(df: pd.DataFrame, feats: list[str]) -> pd.Series:
    """Fama–MacBeth baseline on the same features (cross-sectional only)."""
    out, coefs = [], []
    for d, g in df.groupby(level="date"):
        X = g[feats].to_numpy(dtype=float)
        y = (g["y"] - g["y"].mean()).to_numpy()
        past = coefs[-v1.WINDOW:-1] if len(coefs) > 1 else []
        if len(past) >= v1.MIN_TRAIN:
            out.append(pd.Series(X @ np.mean(past, axis=0), index=g.index))
        b, *_ = np.linalg.lstsq(np.column_stack([np.ones(len(y)), X]), y, rcond=None)
        coefs.append(b[1:])
    return pd.concat(out)


# ── evaluation ────────────────────────────────────────────────────────

def portfolio(df: pd.DataFrame, pred: pd.Series) -> pd.DataFrame:
    d = df.loc[pred.index, ["raw", "spread", "turn20", "up", "dn", "sigma"]].copy()
    d["pred"] = pred
    d["cost"] = FIXED_COST + d["spread"]
    rows = []
    for date, g in d.groupby(level="date"):
        if len(g) < 4 * K:
            continue
        g = g.sort_values("pred")
        lo, hi = g.head(K), g.tail(K)
        rows.append({
            "date": date,
            "long": float((hi["raw"] - hi["cost"]).mean()),
            "short": float((-lo["raw"] - lo["cost"]).mean()),
            "ic": float(g["pred"].rank().corr(g["raw"].rank())),
            "long_liq": float(hi["turn20"].median() / 1e7),
            "short_liq": float(lo["turn20"].median() / 1e7),
            "long_cost": float(hi["cost"].mean()),
            "mkt": float(g["raw"].mean()),
        })
    p = pd.DataFrame(rows).set_index("date")
    p["both"] = (p["long"] + p["short"]) / 2
    return p


def sharpe_stats(x: pd.Series) -> dict:
    x = x.dropna()
    sr = x.mean() / x.std()
    g3, g4 = float(x.skew()), float(x.kurt() + 3)
    denom = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr ** 2))
    psr = NormalDist().cdf(sr * math.sqrt(len(x) - 1) / denom)
    return {"mean_pct": round(float(x.mean() * 100), 3), "daily_sr": float(sr),
            "ann_sharpe": round(float(sr * math.sqrt(250)), 2), "win_days": round(float((x > 0).mean()), 3),
            "psr": round(psr, 4), "n": int(len(x)), "skew": g3, "kurt": g4}


def deflated(stats: dict, trial_srs: list[float]) -> float:
    """Deflated Sharpe Ratio: PSR against the best SR expected from noise."""
    n = len(trial_srs)
    var = float(np.var(trial_srs, ddof=1)) if n > 1 else 0.0
    e = 0.5772156649
    z = NormalDist().inv_cdf
    sr0 = math.sqrt(var) * ((1 - e) * z(1 - 1 / n) + e * z(1 - 1 / (n * math.e))) if n > 1 else 0.0
    sr, g3, g4, T = stats["daily_sr"], stats["skew"], stats["kurt"], stats["n"]
    denom = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr ** 2))
    return round(NormalDist().cdf((sr - sr0) * math.sqrt(T - 1) / denom), 4)


def summarize(p: pd.DataFrame, label: str) -> dict:
    out = {"label": label, "ic": round(float(p["ic"].mean()), 4)}
    for side in ("long", "short", "both"):
        out[side] = sharpe_stats(p[side])
    out["median_turnover_cr"] = {"long": round(float(p["long_liq"].median()), 1),
                                 "short": round(float(p["short_liq"].median()), 1)}
    out["avg_cost_pct"] = round(float(p["long_cost"].mean() * 100), 3)
    out["by_year"] = {int(y): {s: round(float(g[s].mean() * 100), 3) for s in ("long", "short", "both")}
                      for y, g in p.groupby(p.index.year)}
    return out


def run() -> dict:
    t0 = time.time()
    P = v1.load_panel()
    df, feats = build(P)
    print(f"panel {len(df):,} stock-days, {len(feats)} features ({time.time() - t0:.0f}s)", flush=True)

    preds = {
        "linear_v2": walk_forward_linear(df, XS_FEATURES),
        "lgbm_v2": walk_forward_lgb(df, feats),
    }
    # v1 baseline features through the same portfolio/cost machinery
    preds["linear_v1"] = walk_forward_linear(df, v1.FEATURES)

    results, trial_srs = {}, []
    for name, pr in preds.items():
        p = portfolio(df, pr)
        dev, hold = p[p.index < HOLDOUT_START], p[p.index >= HOLDOUT_START]
        results[name] = {"dev": summarize(dev, f"{name} dev"), "holdout": summarize(hold, f"{name} holdout"),
                         "_p": p}
        for side in ("long", "short", "both"):
            trial_srs.append(results[name]["dev"][side]["daily_sr"])
    # every v1 variant reported earlier also counts as a trial
    trial_srs += [0.0] * 4

    for name, r in results.items():
        for part in ("dev", "holdout"):
            for side in ("long", "short", "both"):
                r[part][side]["dsr"] = deflated(r[part][side], trial_srs)
    print(f"done in {time.time() - t0:.0f}s")
    return {"results": results, "df": df, "preds": preds, "feats": feats, "trials": len(trial_srs)}


def report(out: dict) -> None:
    def fmt(s):
        return (f"{s['mean_pct']:+.3f}%/day  Sharpe {s['ann_sharpe']:+.2f}  win {s['win_days']:.0%}  "
                f"PSR {s['psr']:.3f}  DSR {s['dsr']:.3f}")
    for name, r in out["results"].items():
        for part in ("dev", "holdout"):
            s = r[part]
            print(f"\n{name:10} {part:8} IC {s['ic']:+.4f}  cost {s['avg_cost_pct']}%  median ₹cr L/S {s['median_turnover_cr']}")
            for side in ("long", "short", "both"):
                print(f"   {side:5} {fmt(s[side])}")
            print("   by year:", s["by_year"])


if __name__ == "__main__":
    out = run()
    report(out)
    keep = {n: {k: v for k, v in r.items() if k != "_p"} for n, r in out["results"].items()}
    v1.OUT_DIR.mkdir(exist_ok=True)
    (v1.OUT_DIR / "research_v2_results.json").write_text(json.dumps(keep, indent=1, default=float))
    if "--save-preds" in sys.argv:
        pd.concat(out["preds"], axis=1).to_pickle(v1.OUT_DIR / "v2_preds.pkl")
        out["df"].to_pickle(v1.OUT_DIR / "v2_panel.pkl")
