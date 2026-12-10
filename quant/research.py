"""
Intraday Cross-Sectional Research
=================================
Question: using only information available at 9:15 AM on day t, can we
predict a stock's open-to-close return on day t — the move an intraday
trader actually captures?

Method (standard empirical-asset-pricing toolkit):

* Features, all known at the open (sources in brackets):
    gap         open_t / close_{t-1} − 1                     overnight gap
    r1          close-to-close return of t−1                 short-term reversal (Lehmann 1990, Jegadeesh 1990)
    r1_intra    open-to-close return of t−1                  intraday persistence
    r1_idio     r1 minus beta × market r1                    residual reversal (Avellaneda & Lee 2010)
    r5          5-day return                                 weekly reversal (Lo & MacKinlay 1990)
    mom1m       return t−22 … t−2                            1-month momentum/reversal
    mom12       return t−253 … t−22                          12-1 momentum (Jegadeesh & Titman 1993)
    vol_shock   log(volume_{t−1} / 20-day average)           high-volume premium (Gervais, Kaniel & Mingelgrin 2001)
    yz_vol      20-day Yang–Zhang volatility                 low-vol anomaly (Ang et al. 2006)
    amihud      20-day Amihud illiquidity (log)              illiquidity premium (Amihud 2002)
    hi52        close / 52-week high                         52-week-high effect (George & Hwang 2004)
    range_pos   where t−1 closed inside its high–low range   closing-location value
    beta        60-day beta to the equal-weight market       betting-against-beta (Frazzini & Pedersen 2014)
    liq_size    log(20-day average turnover)                 size/liquidity

* Each day the features are robust-z-scored across stocks.
* Target: open-to-close return, cross-sectionally demeaned and divided by
  the stock's own Rogers–Satchell intraday volatility (risk-adjusted).
* Walk-forward Fama–MacBeth (1973): every day, regress target on features;
  the forecast for day t uses the average coefficients from the previous
  ``WINDOW`` days only, skipping t−1 (an embargo, per López de Prado 2018).
* Out-of-sample scoring: daily Spearman rank IC, decile returns, top-decile
  long-only returns after Dhan intraday costs, and a calibration table
  (P(up), P(+0.75σ before −0.75σ)) used live to turn scores into
  probabilities.

Caveat: ``data_daily`` only contains stocks listed today (survivorship
bias), which flatters long-horizon results more than intraday ones.

Run:  python -m quant.research        (writes quant_models/intraday_v1.json)
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data_daily"
OUT_DIR = ROOT / "quant_models"

FEATURES = ["gap", "r1", "r1_intra", "r1_idio", "r5", "mom1m", "mom12", "vol_shock",
            "yz_vol", "amihud", "hi52", "range_pos", "beta", "liq_size"]

MIN_PRICE, MAX_PRICE = 10.0, 1000.0
MIN_TURNOVER = 2e7          # ₹2 crore average daily turnover
WINDOW = 500                # Fama–MacBeth look-back (trading days)
MIN_TRAIN = 250
BARRIER_SIGMA = 0.75        # target/stop at ±0.75 × intraday σ (fixed in advance, not tuned)
COST = 0.0015               # round-trip cost: Dhan charges (~0.11%) + slippage (~0.04%)


# ══════════════════════════════════════════════════════════════════════
#  Panel
# ══════════════════════════════════════════════════════════════════════

def load_panel(data_dir: Path = DATA_DIR) -> dict[str, pd.DataFrame]:
    frames = {}
    for f in sorted(data_dir.glob("*.csv")):
        try:
            df = pd.read_csv(f, usecols=["Timestamp", "Open", "High", "Low", "Close", "Volume"])
        except (ValueError, pd.errors.ParserError):
            continue
        if len(df) < 120:
            continue
        df["Timestamp"] = pd.to_datetime(df["Timestamp"].str.slice(0, 10))
        frames[f.stem] = df.drop_duplicates("Timestamp", keep="last").set_index("Timestamp")
    panel = {}
    for col, key in [("Open", "O"), ("High", "H"), ("Low", "L"), ("Close", "C"), ("Volume", "V")]:
        panel[key] = pd.DataFrame({s: d[col] for s, d in frames.items()}).sort_index()
    # Bad prints: non-positive prices or inverted ranges become missing.
    bad = (panel["O"] <= 0) | (panel["C"] <= 0) | (panel["H"] < panel["L"])
    for k in "OHLC":
        panel[k] = panel[k].mask(bad)
    return panel


def robust_z(df: pd.DataFrame) -> pd.DataFrame:
    """Per-day cross-sectional z-score using median/MAD, clipped at ±3."""
    med = df.median(axis=1)
    mad = df.sub(med, axis=0).abs().median(axis=1) * 1.4826
    z = df.sub(med, axis=0).div(mad.replace(0, np.nan), axis=0)
    return z.clip(-3, 3)


def build_features(P: dict[str, pd.DataFrame]) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    """All features indexed by the *prediction* day t (known at t's open)."""
    O, H, L, C, V = P["O"], P["H"], P["L"], P["C"], P["V"]
    lag = lambda x, k=1: x.shift(k)
    C1, O1, H1, L1, V1 = lag(C), lag(O), lag(H), lag(L), lag(V)

    ret = C / lag(C) - 1                      # close-to-close, day t
    mkt = ret.mean(axis=1)                    # equal-weight market
    turnover = C * V

    # Rogers–Satchell (drift-free intraday variance) and Yang–Zhang.
    lo, lc = np.log(O / lag(C)), np.log(C / O)
    rs = np.log(H / C) * np.log(H / O) + np.log(L / C) * np.log(L / O)
    n = 20
    k = 0.34 / (1.34 + (n + 1) / (n - 1))
    yz = np.sqrt(lo.rolling(n).var() + k * lc.rolling(n).var() + (1 - k) * rs.rolling(n).mean())
    rs_vol = np.sqrt(rs.rolling(n).mean())

    # 60-day beta, vectorised: cov(r, m) / var(m)
    m60 = mkt.rolling(60).mean()
    cov = ret.mul(mkt, axis=0).rolling(60).mean().sub(ret.rolling(60).mean().mul(m60, axis=0))
    beta = cov.div(mkt.rolling(60).var(ddof=0), axis=0)

    f = {
        "gap": O / C1 - 1,
        "r1": lag(ret),
        "r1_intra": C1 / O1 - 1,
        "r5": C1 / lag(C, 6) - 1,
        "mom1m": lag(C, 2) / lag(C, 22) - 1,
        "mom12": lag(C, 22) / lag(C, 253) - 1,
        "vol_shock": np.log(V1 / lag(V, 2).rolling(20).mean()),
        "yz_vol": lag(yz),
        "amihud": np.log((ret.abs() / turnover).rolling(20).mean() * 1e9).shift(1),
        "hi52": C1 / lag(H).rolling(252, min_periods=120).max(),
        "range_pos": (C1 - L1) / (H1 - L1).replace(0, np.nan),
        "beta": lag(beta),
        "liq_size": np.log(lag(turnover).rolling(20).mean()),
    }
    f["r1_idio"] = f["r1"] - f["beta"].mul(lag(mkt), axis=0)
    f = {k: v.replace([np.inf, -np.inf], np.nan) for k, v in f.items()}

    aux = {
        "sigma": lag(rs_vol),                 # expected intraday σ for day t
        "turn20": lag(turnover).rolling(20).mean(),
        "price": C1,
        "mkt_ret": mkt,
    }
    return f, aux


# ══════════════════════════════════════════════════════════════════════
#  Walk-forward evaluation
# ══════════════════════════════════════════════════════════════════════

def spearman(a: np.ndarray, b: np.ndarray) -> float:
    ra = pd.Series(a).rank().to_numpy()
    rb = pd.Series(b).rank().to_numpy()
    if ra.std() == 0 or rb.std() == 0:
        return np.nan
    return float(np.corrcoef(ra, rb)[0, 1])


def tstat(x) -> float:
    x = np.asarray([v for v in x if np.isfinite(v)])
    # A constant series has float-noise std (~1e-17), not exactly 0 - treat it as no spread.
    if len(x) <= 2 or x.std(ddof=1) <= 1e-12 * max(1.0, abs(x.mean())):
        return float("nan")
    return float(x.mean() / x.std(ddof=1) * math.sqrt(len(x)))


def run(verbose: bool = True, features: list[str] | None = None,
        min_turnover: float = MIN_TURNOVER, save: bool = True, panel=None) -> dict:
    features = features or FEATURES
    t0 = time.time()
    P = panel or load_panel()
    f, aux = build_features(P)
    O, H, L, C = P["O"], P["H"], P["L"], P["C"]
    y_raw = C / O - 1
    up_move = H / O - 1
    dn_move = L / O - 1
    if verbose:
        print(f"panel: {C.shape[1]} stocks × {C.shape[0]} days ({time.time() - t0:.0f}s)")

    universe = ((aux["price"] >= MIN_PRICE) & (aux["price"] <= MAX_PRICE) & (aux["turn20"] >= min_turnover)
                & aux["sigma"].gt(0) & y_raw.notna() & f["gap"].notna())

    Z = {k: robust_z(v.where(universe)) for k, v in f.items()}
    sigma = aux["sigma"].where(universe)
    y_dm = y_raw.where(universe)
    y_dm = y_dm.sub(y_dm.mean(axis=1), axis=0)
    y_n = (y_dm / sigma).clip(-6, 6)

    dates = C.index
    coefs, rows = [], []
    feat_ic = {k: [] for k in features}
    calib_rows = []
    for i, d in enumerate(dates):
        mask = universe.loc[d]
        if mask.sum() < 100:
            coefs.append(None)
            continue
        X = np.column_stack([Z[k].loc[d, mask].fillna(0).to_numpy() for k in features])
        yv = y_n.loc[d, mask].to_numpy()
        ok = np.isfinite(yv)
        X, yv = X[ok], yv[ok]
        b, *_ = np.linalg.lstsq(np.column_stack([np.ones(len(yv)), X]), yv, rcond=None)
        coefs.append(b[1:])

        for j, k in enumerate(features):
            feat_ic[k].append(spearman(X[:, j], yv))

        # Forecast for day d from coefficients of days [i-WINDOW, i-2] only.
        past = [c for c in coefs[max(0, i - WINDOW):max(0, i - 1)] if c is not None]
        if len(past) < MIN_TRAIN:
            continue
        bbar = np.mean(past, axis=0)
        pred = X @ bbar
        syms = mask[mask].index[ok]
        sig = sigma.loc[d, syms].to_numpy()
        raw = y_raw.loc[d, syms].to_numpy()
        up = up_move.loc[d, syms].to_numpy()
        dn = dn_move.loc[d, syms].to_numpy()
        ic = spearman(pred, yv)
        q = pd.qcut(pd.Series(pred).rank(method="first"), 10, labels=False).to_numpy()
        dec = [float(np.nanmean(raw[q == k])) for k in range(10)]
        hit_t = up >= BARRIER_SIGMA * sig
        hit_s = dn <= -BARRIER_SIGMA * sig
        first_t = hit_t & ~hit_s                 # both touched: path unknown → counted as stop
        rows.append({"date": d, "ic": ic, "dec": dec, "n": len(yv),
                     "top_raw": dec[9], "bot_raw": dec[0], "mkt": float(np.nanmean(raw))})
        for k in range(10):
            sel = q == k
            calib_rows.append((k, float(np.nanmean(pred[sel])), float(np.nanmean(raw[sel])),
                               float(np.mean(raw[sel] > 0)), float(np.mean(first_t[sel])),
                               float(np.mean(hit_s[sel])), int(sel.sum())))
        if verbose and i % 250 == 0:
            print(f"  {d.date()}  IC so far {np.nanmean([r['ic'] for r in rows]):+.4f}")

    R = pd.DataFrame(rows).set_index("date")
    D = np.vstack(R["dec"].to_numpy())
    cal = pd.DataFrame(calib_rows, columns=["decile", "pred", "ret", "p_up", "p_target_first", "p_stop", "n"])
    cal = cal.groupby("decile").agg(pred=("pred", "mean"), ret=("ret", "mean"), p_up=("p_up", "mean"),
                                    p_target_first=("p_target_first", "mean"), p_stop=("p_stop", "mean"),
                                    n=("n", "sum")).reset_index()

    top_net = R["top_raw"] - COST
    ann = math.sqrt(250)
    sr = float(top_net.mean() / top_net.std() * ann)
    skew, kurt = float(top_net.skew()), float(top_net.kurt() + 3)
    srd = top_net.mean() / top_net.std()
    psr = 0.5 * (1 + math.erf(srd * math.sqrt(len(top_net) - 1)
                              / math.sqrt(1 - skew * srd + (kurt - 1) / 4 * srd ** 2) / math.sqrt(2)))

    years = {}
    for yr, g in R.groupby(R.index.year):
        years[int(yr)] = {"ic": round(float(g["ic"].mean()), 4),
                          "top_minus_cost_pct": round(float((g["top_raw"] - COST).mean() * 100), 3),
                          "market_pct": round(float(g["mkt"].mean() * 100), 3), "days": len(g)}

    latest = np.mean([c for c in coefs[-WINDOW:] if c is not None], axis=0)
    result = {
        "version": "intraday_v1",
        "built_at": pd.Timestamp.now().isoformat(),
        "data": {"stocks": int(C.shape[1]), "first_day": str(dates[0].date()), "last_day": str(dates[-1].date()),
                 "oos_days": len(R), "avg_universe": int(R["n"].mean())},
        "features": features,
        "min_turnover": min_turnover,
        "coefficients": {k: round(float(v), 5) for k, v in zip(features, latest)},
        "feature_ic": {k: {"mean": round(float(np.nanmean(v)), 4), "t": round(tstat(v), 1)} for k, v in feat_ic.items()},
        "oos": {
            "ic_mean": round(float(R["ic"].mean()), 4),
            "ic_t": round(tstat(R["ic"]), 1),
            "ic_hit_rate": round(float((R["ic"] > 0).mean()), 3),
            "decile_ret_pct": [round(float(x) * 100, 3) for x in np.nanmean(D, axis=0)],
            "top_decile_gross_pct": round(float(R["top_raw"].mean() * 100), 3),
            "top_decile_net_pct": round(float(top_net.mean() * 100), 3),
            "top_decile_net_sharpe": round(sr, 2),
            "top_decile_net_psr": round(psr, 3),
            "top_decile_day_win_rate": round(float((top_net > 0).mean()), 3),
            "long_short_pct": round(float((R["top_raw"] - R["bot_raw"]).mean() * 100), 3),
            "market_intraday_pct": round(float(R["mkt"].mean() * 100), 3),
            "cost_assumed_pct": COST * 100,
        },
        "by_year": years,
        "calibration": cal.round(5).to_dict("records"),
        "barrier_sigma": BARRIER_SIGMA,
    }
    if save:
        OUT_DIR.mkdir(exist_ok=True)
        (OUT_DIR / "intraday_v1.json").write_text(json.dumps(result, indent=1))
    if verbose:
        print(f"done in {time.time() - t0:.0f}s")
    return result


if __name__ == "__main__":
    res = run(verbose="-q" not in sys.argv)
    print(json.dumps({k: res[k] for k in ("data", "feature_ic", "oos", "by_year", "coefficients")}, indent=1))
    print(pd.DataFrame(res["calibration"]).to_string())
