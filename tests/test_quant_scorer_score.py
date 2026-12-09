"""QuantScorer.score: calibration, cost and decile mapping with a stub model."""

import numpy as np
import pandas as pd
import pytest

from live import quant_scorer
from live.quant_scorer import QuantScorer
from quant.research_v2 import FIXED_COST


class StubModel:
    def predict(self, X, pred_contrib=False):
        if pred_contrib:
            return np.column_stack([X["f1"].to_numpy() * 0.1, X["f2"].to_numpy() * 0.0, np.zeros(len(X))])
        return X["f1"].to_numpy()


N = 20


def make_scorer(monkeypatch):
    syms = [f"S{i}" for i in range(N)]
    idx = pd.to_datetime(["2026-01-01", "2026-01-02"])
    panel = {k: pd.DataFrame(100.0, index=idx, columns=syms) for k in "OHLCV"}

    def fake_live_rows(P2):
        # the scorer must append today's row to every panel
        assert P2["O"].index[-1] == pd.Timestamp("2026-01-05")
        assert all(len(v) == 3 for v in P2.values())
        return pd.DataFrame({"open": 100.0, "sigma": 0.02, "spread": 0.001,
                             "f1": np.arange(N, dtype=float), "f2": 1.0, "f3": 0.0}, index=syms)

    monkeypatch.setattr(quant_scorer, "live_rows", fake_live_rows)
    s = QuantScorer()
    s.model = StubModel()
    s.panel = panel
    s.day = pd.Timestamp("2026-01-05").date()
    s.meta = {
        "features": ["f1", "f2", "f3"],
        "calib": {"intercept": 0.001, "market_slope": 0.5, "relative_slope": 0.25},
        "calibration": [{"dec": d, "ret_mean": d / 100, "p_up": 0.5, "p_long_target_first": 0.1,
                         "p_short_target_first": 0.2, "n": 50} for d in range(10)],
    }
    return s


def test_score_calibrates_expected_return_and_costs(monkeypatch):
    s = make_scorer(monkeypatch)
    out = s.score({f"S{i}": 100.0 for i in range(N)})
    raw = out["pred"] * out["sigma"]
    mkt = raw.mean()
    expected = 0.001 + 0.5 * mkt + 0.25 * (raw - mkt)
    assert np.allclose(out["exp_ret"], expected)
    assert np.allclose(out["cost"], FIXED_COST + 0.001)
    assert np.allclose(out["exp_long"], out["exp_ret"] - out["cost"])
    assert np.allclose(out["exp_short"], -out["exp_ret"] - out["cost"])


def test_score_assigns_ten_equal_deciles_with_history(monkeypatch):
    s = make_scorer(monkeypatch)
    out = s.score({f"S{i}": 100.0 for i in range(N)})
    assert sorted(out["decile"].unique()) == list(range(10))
    assert (out["decile"].value_counts() == 2).all()
    assert out.loc["S19", "decile"] == 9 and out.loc["S0", "decile"] == 0
    assert out.loc["S19", "hist_ret_mean"] == pytest.approx(0.09)
    assert "c_f1" in out.columns


def test_score_returns_empty_when_no_stock_has_an_open(monkeypatch):
    s = make_scorer(monkeypatch)
    monkeypatch.setattr(quant_scorer, "live_rows", lambda P2: pd.DataFrame({'open': [np.nan], 'sigma': 0.02, 'spread': 0.0, 'f1': 0.0, 'f2': 0.0, 'f3': 0.0}, index=['S0']))
    assert s.score({}).empty
