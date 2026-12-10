"""quant/research.py: cross-sectional z-scores, rank correlation, t-stat and panel loading."""

import math

import numpy as np
import pandas as pd
import pytest

from quant import research


def test_spearman_is_rank_based_and_handles_constant_input():
    a = np.array([1.0, 2.0, 3.0, 4.0])
    assert research.spearman(a, a ** 3) == 1.0          # monotone, not linear
    assert research.spearman(a, -a) == -1.0
    assert math.isnan(research.spearman(a, np.ones(4)))


def test_tstat_ignores_non_finite_values_and_needs_three_points():
    x = [0.01, 0.02, 0.03, float("nan"), float("inf")]
    expected = np.mean([0.01, 0.02, 0.03]) / np.std([0.01, 0.02, 0.03], ddof=1) * math.sqrt(3)
    assert research.tstat(x) == pytest.approx(expected)
    assert math.isnan(research.tstat([0.1, 0.2]))
    assert math.isnan(research.tstat([0.1, 0.1, 0.1]))


def test_robust_z_is_centred_clipped_and_nan_on_zero_spread():
    df = pd.DataFrame({"a": [0.0, 5.0], "b": [1.0, 5.0], "c": [2.0, 5.0], "d": [3.0, 5.0], "e": [1000.0, 5.0]},
                      index=["spread_day", "flat_day"])
    z = research.robust_z(df)
    assert z.loc["spread_day", "c"] == 0.0               # the median stock sits at zero
    assert z.loc["spread_day", "e"] == 3.0               # outlier clipped at +3
    assert z.loc["flat_day"].isna().all()                # MAD of zero -> no score


def _csv(path, rows, header="Timestamp,Open,High,Low,Close,Volume"):
    path.write_text(header + "\n" + "\n".join(rows) + "\n")


def test_load_panel_skips_short_or_malformed_files_and_masks_bad_prints(tmp_path):
    days = pd.bdate_range("2024-01-01", periods=130)
    good = [f"{d:%Y-%m-%d} 00:00:00,10,12,9,11,1000" for d in days]
    good[5] = f"{days[5]:%Y-%m-%d} 00:00:00,10,8,9,11,1000"          # high < low
    good[6] = f"{days[6]:%Y-%m-%d} 00:00:00,10,12,9,0,1000"          # zero close
    good.append(good[-1].replace("11,1000", "13,2000"))              # duplicate day: last wins
    _csv(tmp_path / "GOOD.csv", good)
    _csv(tmp_path / "SHORT.csv", good[:50])
    _csv(tmp_path / "BROKEN.csv", ["x,y"], header="a,b")

    panel = research.load_panel(tmp_path)
    assert list(panel["C"].columns) == ["GOOD"]
    assert panel["C"]["GOOD"].isna().iloc[[5, 6]].all()
    assert panel["V"]["GOOD"].iloc[5] == 1000                         # volume is not masked
    assert panel["C"]["GOOD"].iloc[-1] == 13
