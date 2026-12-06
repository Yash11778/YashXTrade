"""quant/risk_v2.py: pick selection and stop/size mechanics on a tiny synthetic panel."""

import numpy as np
import pandas as pd
import pytest

from quant import risk_v2


def panel(rows):
    idx = pd.MultiIndex.from_tuples([(pd.Timestamp(d), s) for d, s, *_ in rows], names=["date", "sym"])
    cols = ["el", "es", "sigma", "raw", "up", "dn", "cost"]
    return pd.DataFrame([r[2:] for r in rows], index=idx, columns=cols)


D1, D2 = "2026-01-05", "2026-01-06"


def test_picks_take_positive_edge_only_and_cap_at_n():
    rows = [(D1, f"S{i}", 0.001 * (i + 1), -1, 0.02, 0.0, 0.0, 0.0, 0.001) for i in range(8)]
    rows.append((D1, "NEG", -0.01, -0.01, 0.02, 0.0, 0.0, 0.0, 0.001))
    out = risk_v2.picks(panel(rows), None)
    assert len(out) == risk_v2.N
    assert "NEG" not in out.index.get_level_values("sym")
    assert (out["side"] == "long").all()
    assert out["e"].is_monotonic_decreasing


def test_picks_choose_short_when_short_edge_is_larger_and_skip_volatile_when_asked():
    rows = [(D1, "SHORTME", -1, 0.01, 0.02, 0.0, 0.0, 0.0, 0.001),
            (D1, "WILD", -1, 0.05, 0.09, 0.0, 0.0, 0.0, 0.001)]
    out = risk_v2.picks(panel(rows), 0.04)
    assert list(out.index.get_level_values("sym")) == ["SHORTME"] and out["side"].iloc[0] == "short"


def trade(side, raw, up, dn, sigma=0.02, cost=0.001, day=D1, sym="A"):
    p = panel([(day, sym, 0, 0, sigma, raw, up, dn, cost)])
    p["side"] = side
    return p


def test_stop_hit_loses_the_stop_distance_plus_cost():
    x = risk_v2.run(trade("long", raw=0.03, up=0.04, dn=-0.05), k=1.5, cap=None, inv_vol=False)
    assert x["r"].iloc[0] == pytest.approx(-0.03 - 0.001)          # 1.5 × 2% stop


def test_cap_tightens_the_stop():
    x = risk_v2.run(trade("long", raw=0.03, up=0.04, dn=-0.05), k=1.5, cap=0.02, inv_vol=False)
    assert x["r"].iloc[0] == pytest.approx(-0.02 - 0.001)


def test_no_stop_short_profits_when_price_falls():
    x = risk_v2.run(trade("short", raw=-0.01, up=0.005, dn=-0.012), k=1.5, cap=None, inv_vol=False)
    assert x["r"].iloc[0] == pytest.approx(0.01 - 0.001)


def test_fixed_slot_leaves_cash_when_few_picks():
    x = risk_v2.run(trade("long", 0.01, 0.0, 0.0), k=1.5, cap=None, inv_vol=False, fixed_slot=True)
    assert x["w"].iloc[0] == pytest.approx(1 / risk_v2.N)
    full = risk_v2.run(trade("long", 0.01, 0.0, 0.0), k=1.5, cap=None, inv_vol=False)
    assert full["w"].iloc[0] == 1.0


def test_inverse_vol_weights_sum_to_one_per_day_and_favour_calm_stocks():
    p = pd.concat([trade("long", 0.01, 0, 0, sigma=0.01, sym="CALM"), trade("long", 0.01, 0, 0, sigma=0.04, sym="WILD")])
    x = risk_v2.run(p, 1.5, None, True)
    assert x["w"].sum() == pytest.approx(1.0)
    assert x.loc[(pd.Timestamp(D1), "CALM"), "w"] == pytest.approx(0.8)


def test_stats_on_two_days():
    p = pd.concat([trade("long", 0.02, 0, 0, day=D1), trade("long", -0.02, 0, 0, day=D2)])
    s = risk_v2.stats(risk_v2.run(p, 1.5, None, False))
    assert s["avg_day"] == pytest.approx(-0.1)        # +2% and -2% days, minus 0.1% cost each
    assert s["worst_day"] < 0 and s["losing_days"] == 50
    assert np.isfinite(s["max_dd"])
