"""Small, dependency-free indicator helpers for live price series."""

from __future__ import annotations

from datetime import datetime


def ema(values: list[float], n: int) -> list[float]:
    if not values:
        return []
    k = 2 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi(values: list[float], n: int = 14) -> float | None:
    """Wilder RSI of the last value; None until there is enough data."""
    if len(values) <= n:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = values[i] - values[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    avg_g, avg_l = gains / n, losses / n
    for i in range(n + 1, len(values)):
        d = values[i] - values[i - 1]
        avg_g = (avg_g * (n - 1) + max(d, 0)) / n
        avg_l = (avg_l * (n - 1) + max(-d, 0)) / n
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


def bars_from_points(points: list[tuple[datetime, float]], minutes: int = 5) -> list[dict]:
    """Bucket (time, price) points into OHLC bars aligned to the 9:15 open."""
    bars: list[dict] = []
    for t, p in points:
        mins = (t.hour * 60 + t.minute) - (9 * 60 + 15)
        bucket = max(mins, 0) // minutes
        if bars and bars[-1]["k"] == bucket:
            b = bars[-1]
            b["h"] = max(b["h"], p)
            b["l"] = min(b["l"], p)
            b["c"] = p
        else:
            bars.append({"k": bucket, "t": t, "o": p, "h": p, "l": p, "c": p})
    return bars


def atr(bars: list[dict], n: int = 14) -> float | None:
    if len(bars) < 2:
        return None
    trs = []
    for prev, b in zip(bars, bars[1:]):
        trs.append(max(b["h"] - b["l"], abs(b["h"] - prev["c"]), abs(b["l"] - prev["c"])))
    trs = trs[-n:]
    return sum(trs) / len(trs)


def supertrend(bars: list[dict], period: int = 10, mult: float = 3.0) -> tuple[float, int] | None:
    """Return (line, direction) for the last bar; direction 1 = up, -1 = down."""
    if len(bars) < period + 1:
        return None
    trs = [bars[0]["h"] - bars[0]["l"]]
    for prev, b in zip(bars, bars[1:]):
        trs.append(max(b["h"] - b["l"], abs(b["h"] - prev["c"]), abs(b["l"] - prev["c"])))
    atr_v = sum(trs[:period]) / period
    upper = lower = None
    direction = 1
    line = 0.0
    for i, b in enumerate(bars):
        if i >= period:
            atr_v = (atr_v * (period - 1) + trs[i]) / period
        mid = (b["h"] + b["l"]) / 2
        bu, bl = mid + mult * atr_v, mid - mult * atr_v
        if upper is None:
            upper, lower = bu, bl
        else:
            prev_c = bars[i - 1]["c"]
            upper = bu if (bu < upper or prev_c > upper) else upper
            lower = bl if (bl > lower or prev_c < lower) else lower
        if b["c"] > upper:
            direction = 1
        elif b["c"] < lower:
            direction = -1
        line = lower if direction == 1 else upper
    return line, direction
