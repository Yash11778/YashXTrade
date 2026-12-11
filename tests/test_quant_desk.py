"""Pick construction in live/quant_desk.py: candidate filters, tick rounding, stops and checks."""

from datetime import date

import pandas as pd
import pytest

from live.quant_desk import MAX_COST, _level, _tick_round, build_pick, candidates, explain

CALIB = {"relative_slope": 1.0}


def make_row(**kw):
    base = {"open": 100.0, "sigma": 0.02, "prev_close": 100.0, "spread": 0.001, "exp_ret": 0.01,
            "decile": 9, "hist_p_up": 0.6, "hist_n": 120, "gap_raw": 0.005,
            "gap": 1.0, "c_gap": 0.5, "c_r1": 0.2, "r1": 1.0}
    base.update(kw)
    return pd.Series(base)


def pick(row=None, side="long", quote=None, live=False):
    return build_pick("ABC", row if row is not None else make_row(), side, quote, ["gap", "r1"],
                      date(2026, 1, 5), live, CALIB, 0.001, 0.02)


def test_level_bands():
    assert [_level(z) for z in (2, 1, 0, -1, -2)] == ["very high", "high", "average", "low", "very low"]


def test_tick_round_directions():
    assert _tick_round(100.03, 0.05, up=True) == 100.05
    assert _tick_round(100.03, 0.05, up=False) == 100.0
    assert _tick_round(100.05, 0.05, up=True) == 100.05   # already on a tick
    assert _tick_round(100.03, 0, up=True) == 100.05      # zero tick falls back to 0.05


def test_candidates_filters_and_ranks():
    scored = pd.DataFrame({
        "cost": [0.002, 0.002, 0.02, 0.002, 0.002],
        "exp_long": [0.01, 0.03, 0.05, 0.02, -0.01],
        "exp_short": [-0.01, -0.03, 0.05, -0.02, 0.04],
    }, index=["A", "B", "C", "D", "E"])
    longs, shorts = candidates(scored, surveillance={"D"})
    assert list(longs.index) == ["B", "A"]      # C too costly, D under surveillance, E negative
    assert list(shorts.index) == ["E"]
    assert (scored.loc[longs.index, "cost"] <= MAX_COST).all()


def test_long_pick_basics():
    p, why = pick()
    assert why == "" and p["side"] == "long"
    assert p["entry"] == 100.0
    assert p["stop"] == pytest.approx(94.0)                # 3 sigma below the open
    assert p["target"] is None
    assert p["exit_by"].startswith("2026-01-05T15:15")
    assert p["p_win"] == 0.6 and p["decile"] == 10
    assert p["exp_net_pct"] == pytest.approx(p["exp_ret_pct"] - p["cost_pct"], abs=0.01)


def test_short_pick_flips_direction():
    p, _ = pick(make_row(exp_ret=-0.01), side="short")
    assert p["stop"] == pytest.approx(106.0)
    assert p["exp_ret"] == pytest.approx(0.01)
    assert p["p_win"] == pytest.approx(0.4)


def test_circuit_band_rules():
    assert pick(quote={"upper_circuit": 102.0})[0] is None
    assert pick(quote={"upper_circuit": 105.0}, side="short",
                row=make_row(exp_ret=-0.01))[1] == "short in a 5% circuit band"
    assert pick(quote={"upper_circuit": 105.0})[0] is not None   # long is fine at 5%


def test_stop_clamped_to_lower_circuit():
    p, _ = pick(quote={"lower_circuit": 95.0, "upper_circuit": 120.0})
    assert p["stop"] == 95.0


def test_live_spread_replaces_estimate_and_can_reject():
    p, _ = pick(quote={"bid": 99.9, "ask": 100.1}, live=True)
    assert p["spread_src"] == "live order book"
    wide, why = pick(quote={"bid": 95.0, "ask": 105.0}, live=True)
    assert wide is None and "spread" in why
    p2, _ = pick(quote={"bid": 95.0, "ask": 105.0}, live=False)   # quotes ignored before the open
    assert p2["spread_src"] == "estimate"


def test_edge_must_cover_cost():
    assert pick(make_row(exp_ret=0.001))[1] == "edge doesn't cover the spread"


def test_explain_leads_with_market_context_and_flags_volatile():
    out = explain(make_row(sigma=0.04), ["gap", "r1"], "long", CALIB, 0.002, 0.02)
    assert out[0].startswith("Market-wide setup")
    assert any(s.startswith("Volatile") for s in out)
    assert any(s.startswith("Opened +0.5%") for s in out)


def test_short_stop_clamped_to_upper_circuit():
    p, _ = pick(make_row(exp_ret=-0.01), side="short", quote={"upper_circuit": 105.6, "lower_circuit": 80.0})
    assert p["stop"] == 105.6


def test_pick_rejected_when_circuit_leaves_no_room_for_the_stop():
    p, why = pick(quote={"lower_circuit": 99.5, "upper_circuit": 120.0})
    assert p is None and why == "circuit band tighter than its volatility"
