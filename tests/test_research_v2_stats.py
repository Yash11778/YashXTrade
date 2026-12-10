"""quant/research_v2.py: spread estimator, daily long/short portfolio and Sharpe statistics."""

import math

import numpy as np
import pandas as pd
import pytest

from quant import research_v2 as r2


def test_corwin_schultz_is_zero_for_flat_ranges_and_positive_for_wide_ones():
    days = pd.bdate_range("2025-01-01", periods=5)
    H = pd.DataFrame({"flat": 100.0, "wide": 104.0}, index=days)
    L = pd.DataFrame({"flat": 100.0, "wide": 100.0}, index=days)
    s = r2.corwin_schultz(H, L)
    assert s["flat"].dropna().eq(0).all()
    assert s["wide"].dropna().ge(0).all()
    assert s.iloc[0].isna().all()                      # needs two days of data


def _panel(day, n, raw_of):
    idx = pd.MultiIndex.from_product([[pd.Timestamp(day)], [f"S{i:02d}" for i in range(n)]],
                                     names=["date", "sym"])
    df = pd.DataFrame({"raw": [raw_of(i) for i in range(n)], "spread": 0.001, "turn20": 5e7,
                       "up": 0.0, "dn": 0.0, "sigma": 0.01}, index=idx)
    return df


def test_portfolio_goes_long_top_and_short_bottom_scores_and_skips_thin_days():
    big = _panel("2025-03-03", 4 * r2.K, lambda i: 0.001 * i)
    thin = _panel("2025-03-04", 4 * r2.K - 1, lambda i: 0.0)
    df = pd.concat([big, thin])
    pred = pd.Series(np.arange(len(big)).tolist() + [0] * len(thin), index=df.index, dtype=float)
    p = r2.portfolio(df, pred)
    assert list(p.index) == [pd.Timestamp("2025-03-03")]   # thin day dropped
    cost = r2.FIXED_COST + 0.001
    top = np.mean([0.001 * i for i in range(3 * r2.K, 4 * r2.K)])
    bottom = np.mean([0.001 * i for i in range(r2.K)])
    assert p["long"].iloc[0] == pytest.approx(top - cost)
    assert p["short"].iloc[0] == pytest.approx(-bottom - cost)
    assert p["both"].iloc[0] == pytest.approx((p["long"].iloc[0] + p["short"].iloc[0]) / 2)
    assert p["ic"].iloc[0] == pytest.approx(1.0)
    assert p["long_liq"].iloc[0] == pytest.approx(5.0)     # ₹5 crore


def test_sharpe_stats_basic_numbers():
    x = pd.Series([0.01, -0.005, 0.02, 0.0, 0.015, np.nan])
    s = r2.sharpe_stats(x)
    assert s["n"] == 5
    assert s["win_days"] == 0.6
    assert s["mean_pct"] == round(x.mean() * 100, 3)
    assert s["ann_sharpe"] == round(x.mean() / x.std() * math.sqrt(250), 2)
    assert 0.5 < s["psr"] < 1


def test_deflated_sharpe_shrinks_as_more_trials_are_tried():
    s = r2.sharpe_stats(pd.Series(np.random.default_rng(0).normal(0.002, 0.01, 500)))
    few = r2.deflated(s, [0.0, 0.1])
    many = r2.deflated(s, list(np.linspace(-0.1, 0.2, 40)))
    assert 0 <= many < few <= 1
