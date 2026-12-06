"""Helpers in live/indicators.py: EMA, RSI, 5-minute bars, ATR, Supertrend."""

from datetime import datetime

import pytest

from live.indicators import atr, bars_from_points, ema, rsi, supertrend


def t(h, m):
    return datetime(2026, 1, 5, h, m)


def test_ema_empty_and_seed():
    assert ema([], 9) == []
    assert ema([5.0], 9) == [5.0]


def test_ema_weights_recent_values():
    out = ema([10, 20], 3)  # k = 0.5
    assert out == [10, 15]


def test_ema_constant_series_is_constant():
    assert ema([7.0] * 20, 5) == pytest.approx([7.0] * 20)


def test_rsi_needs_enough_data():
    assert rsi([1.0] * 14, 14) is None


def test_rsi_all_gains_is_100():
    assert rsi([float(i) for i in range(30)], 14) == 100.0


def test_rsi_all_losses_is_0():
    assert rsi([float(30 - i) for i in range(30)], 14) == pytest.approx(0.0)


def test_rsi_alternating_is_near_50():
    vals = [100 + (i % 2) for i in range(60)]
    assert rsi(vals, 14) == pytest.approx(50, abs=3)


def test_bars_bucket_by_minutes_from_open():
    pts = [(t(9, 15), 100), (t(9, 17), 103), (t(9, 19), 99), (t(9, 20), 101)]
    bars = bars_from_points(pts, 5)
    assert len(bars) == 2
    first = bars[0]
    assert (first["o"], first["h"], first["l"], first["c"]) == (100, 103, 99, 99)
    assert bars[1]["o"] == bars[1]["c"] == 101


def test_bars_before_open_go_in_first_bucket():
    bars = bars_from_points([(t(9, 10), 50), (t(9, 16), 51)], 5)
    assert len(bars) == 1 and bars[0]["h"] == 51 and bars[0]["l"] == 50


def make_bars(closes, spread=1.0):
    return [{"h": c + spread, "l": c - spread, "c": c} for c in closes]


def test_atr_needs_two_bars():
    assert atr(make_bars([100])) is None


def test_atr_constant_range():
    assert atr(make_bars([100] * 6, spread=1.0)) == pytest.approx(2.0)


def test_atr_uses_gap_from_previous_close():
    bars = [{"h": 101, "l": 99, "c": 100}, {"h": 111, "l": 109, "c": 110}]
    assert atr(bars) == pytest.approx(11.0)  # |high - prev close| beats the bar range


def test_supertrend_too_few_bars():
    assert supertrend(make_bars([100] * 5), period=10) is None


def test_supertrend_direction_follows_trend():
    up = supertrend(make_bars([100 + 2 * i for i in range(40)]))
    down = supertrend(make_bars([200 - 2 * i for i in range(40)]))
    assert up[1] == 1 and up[0] < 100 + 2 * 39
    assert down[1] == -1 and down[0] > 200 - 2 * 39
