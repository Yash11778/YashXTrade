"""quant/calibrate_v2.py and quant/evaluate_v2.py: slope fit, stop simulation, decile calibration."""

import numpy as np
import pandas as pd
import pytest

from quant import calibrate_v2 as cal
from quant import evaluate_v2 as ev
from quant import research_v2 as r2


def make(dates, n, **cols):
    idx = pd.MultiIndex.from_product([pd.to_datetime(dates), [f"S{i:02d}" for i in range(n)]],
                                     names=["date", "sym"])
    base = dict(raw=0.0, sigma=0.01, spread=0.0005, up=0.0, dn=0.0, pred=0.0)
    base.update(cols)
    return pd.DataFrame({k: (v if hasattr(v, "__len__") else [v] * len(idx)) for k, v in base.items()},
                        index=idx)


def test_fit_recovers_slopes_from_development_dates_only():
    rng = np.random.default_rng(1)
    dates = pd.bdate_range("2023-01-02", periods=60).tolist() + [pd.Timestamp("2025-02-03")]
    d = make(dates, 20)
    d["mk"] = np.repeat(rng.normal(0, 0.01, len(dates)), 20)
    d["rel"] = rng.normal(0, 0.01, len(d))
    d["raw"] = 0.0002 + 0.4 * d["mk"] + 0.9 * d["rel"]
    d.loc[d.index.get_level_values("date") >= r2.HOLDOUT_START, "raw"] = 99.0   # must be ignored
    a, bm, br = cal.fit(d)
    assert (a, bm, br) == pytest.approx((0.0002, 0.4, 0.9), abs=1e-6)


def test_simulate_takes_only_positive_edge_names_and_applies_the_disaster_stop():
    d = make(["2024-05-06"], 3, sigma=0.01, spread=0.0)
    d["cost"] = 0.001
    d["exp"] = [0.02, 0.0005, -0.02]          # long, below-cost, short
    d["raw"] = [-0.05, 0.01, 0.01]
    d["dn"] = [-0.05, 0.0, 0.0]               # long name crashes through a 2σ stop
    d["up"] = [0.0, 0.0, 0.03]                # short name spikes through its stop
    held = cal.simulate(d, "exp", None)
    assert held.iloc[0][["nl", "ns"]].tolist() == [1, 1]
    assert held.iloc[0]["r"] == pytest.approx(((-0.05 - 0.001) + (-0.01 - 0.001)) / 2)
    stopped = cal.simulate(d, "exp", 2)
    assert stopped.iloc[0]["r"] == pytest.approx(((-0.02 - 0.001) + (-0.02 - 0.001)) / 2)


def test_evaluate_simulate_rank_rule_ignores_edge_and_net_rule_requires_it():
    n = 4 * r2.K
    d = make(["2024-05-06"], n, pred=np.linspace(-1, 1, n), raw=np.linspace(-0.01, 0.01, n), sigma=0.0001)
    rank = ev.simulate(d, "rank", "flat")
    assert rank.iloc[0][["n_long", "n_short"]].tolist() == [r2.K, r2.K]
    net = ev.simulate(d, "net", "flat")        # tiny sigma -> expected edge never beats cost
    assert net.iloc[0][["n_long", "n_short"]].tolist() == [0, 0]
    assert net.iloc[0]["both"] == 0.0


def test_calibration_returns_ten_ordered_deciles_with_barrier_hits():
    rng = np.random.default_rng(3)
    d = make(pd.bdate_range("2024-01-01", periods=5), 50)
    d["pred"] = rng.normal(size=len(d))
    d["raw"] = d["pred"] * 0.002
    d["up"] = np.where(d["pred"] > 0, 0.02, 0.0)       # barrier = 0.75 * 0.01 = 0.0075
    d["dn"] = np.where(d["pred"] <= 0, -0.02, 0.0)
    rows = ev.calibration(d)
    assert [r["dec"] for r in rows] == list(range(10))
    assert [r["pred_mean"] for r in rows] == sorted(r["pred_mean"] for r in rows)
    assert rows[-1]["p_long_target_first"] == 1.0 and rows[0]["p_short_target_first"] == 1.0
    assert sum(r["n"] for r in rows) == len(d)
