"""
Index Desk
==========
Trend read-out for Nifty 50 and Sensex: a handful of simple, independent
"votes" (price vs open, opening range, 5-min EMAs, Supertrend, pivot and —
for Nifty — the option chain's put/call ratio). Strong agreement gives a
BULLISH/BEARISH bias; anything else is SIDEWAYS, which means *no trade*.

When there is a bias, the desk shows the at-the-money option for that
direction with its premium, lot size and worst-case loss, plus the index
level that would prove the view wrong.
"""

from __future__ import annotations

from datetime import datetime

from .indicators import bars_from_points, ema, supertrend


def pivots(prev: dict | None) -> dict | None:
    if not prev:
        return None
    h, l, c = prev["high"], prev["low"], prev["close"]
    p = (h + l + c) / 3
    return {
        "P": round(p, 2),
        "R1": round(2 * p - l, 2), "R2": round(p + (h - l), 2),
        "S1": round(2 * p - h, 2), "S2": round(p - (h - l), 2),
    }


def parse_option_chain(oc: dict, spot: float, step: int) -> dict | None:
    rows = oc.get("rows") or []
    if not rows or not spot:
        return None
    strikes = []
    for r in rows:
        k = r.get("strikePrice")
        ce, pe = r.get("CE") or {}, r.get("PE") or {}
        if k is None:
            continue
        strikes.append({
            "k": float(k),
            "ce_oi": ce.get("openInterest") or 0, "pe_oi": pe.get("openInterest") or 0,
            "ce_chg": ce.get("changeinOpenInterest") or 0, "pe_chg": pe.get("changeinOpenInterest") or 0,
            "ce_ltp": ce.get("lastPrice"), "pe_ltp": pe.get("lastPrice"),
            "ce_iv": ce.get("impliedVolatility"), "pe_iv": pe.get("impliedVolatility"),
        })
    if not strikes:
        return None
    # Walls / max pain only from strikes within ±4% of spot: far OTM strikes
    # pile up OI over weeks and say little about today's range.
    near = [s for s in strikes if abs(s["k"] - spot) <= spot * 0.04] or strikes
    tot_ce = sum(s["ce_oi"] for s in near)
    tot_pe = sum(s["pe_oi"] for s in near)
    pcr = tot_pe / tot_ce if tot_ce else None
    call_wall = max((s for s in near if s["k"] >= spot), key=lambda s: s["ce_oi"], default=None)
    put_wall = max((s for s in near if s["k"] <= spot), key=lambda s: s["pe_oi"], default=None)

    def pain(k: float) -> float:
        return sum(s["ce_oi"] * max(0.0, k - s["k"]) + s["pe_oi"] * max(0.0, s["k"] - k) for s in near)
    max_pain = min(near, key=lambda s: pain(s["k"]))["k"]

    atm_k = round(spot / step) * step
    atm = min(strikes, key=lambda s: abs(s["k"] - atm_k))
    return {
        "expiry": oc.get("expiry"),
        "timestamp": oc.get("timestamp"),
        "pcr": round(pcr, 2) if pcr else None,
        "call_wall": call_wall["k"] if call_wall else None,
        "put_wall": put_wall["k"] if put_wall else None,
        "max_pain": max_pain,
        "atm": atm["k"],
        "atm_ce": {"ltp": atm["ce_ltp"], "iv": atm["ce_iv"]},
        "atm_pe": {"ltp": atm["pe_ltp"], "iv": atm["pe_iv"]},
    }


def analyze(
    name: str,
    points: list[tuple[datetime, float]],
    spot: dict,
    prev: dict | None,
    now: datetime,
    *,
    step: int,
    oc: dict | None = None,
    lot: int | None = None,
    vix: float | None = None,
    live: bool = True,
) -> dict:
    last = spot.get("last")
    out: dict = {
        "name": name, "spot": last, "change": spot.get("change"), "pchange": spot.get("pchange"),
        "open": spot.get("open"), "high": spot.get("high"), "low": spot.get("low"),
        "prev": prev, "pivots": pivots(prev), "vix": vix, "lot": lot, "votes": [],
        "warnings": [], "bias": "SIDEWAYS", "idea": None, "updated": spot.get("updated"),
    }
    if not last or len(points) < 10:
        out["idea"] = {"action": "No trade", "note": "Not enough intraday data yet."}
        return out

    or_end = now.replace(hour=9, minute=30, second=0, microsecond=0)
    or_pts = [p for t, p in points if t < or_end]
    orh, orl = (max(or_pts), min(or_pts)) if or_pts else (None, None)
    bars5 = bars_from_points(points, 5)
    closes5 = [b["c"] for b in bars5]
    e9 = ema(closes5, 9)[-1] if len(closes5) >= 6 else None
    e21 = ema(closes5, 21)[-1] if len(closes5) >= 6 else None
    st = supertrend(bars5, 10, 3.0)
    out.update({"orh": orh, "orl": orl, "ema9": e9, "ema21": e21,
                "supertrend": {"line": round(st[0], 2), "dir": st[1]} if st else None})

    votes = out["votes"]

    def vote(label: str, v: int, detail: str) -> None:
        votes.append({"label": label, "vote": v, "detail": detail})

    o = spot.get("open")
    if o:
        vote("Price vs open", 1 if last > o else -1, f"{last:,.2f} vs open {o:,.2f}")
    if orh is not None and now >= or_end:
        v = 1 if last > orh else -1 if last < orl else 0
        vote("Opening range", v, f"range {orl:,.2f} – {orh:,.2f}")
    if e9 is not None and e21 is not None:
        vote("5-min EMA 9/21", 1 if e9 > e21 else -1, f"EMA9 {e9:,.1f} / EMA21 {e21:,.1f}")
    if st:
        vote("5-min Supertrend", st[1], f"line {st[0]:,.2f}")
    pv = out["pivots"]
    if pv:
        vote("Pivot", 1 if last > pv["P"] else -1, f"pivot {pv['P']:,.2f}")
    if oc and oc.get("pcr"):
        p = oc["pcr"]
        vote("Put/Call ratio", 1 if p > 1.2 else -1 if p < 0.7 else 0, f"PCR {p:.2f}")
    out["oc"] = oc

    total = sum(v["vote"] for v in votes)
    out["score"] = total
    out["bias"] = "BULLISH" if total >= 3 else "BEARISH" if total <= -3 else "SIDEWAYS"

    # ── Warnings ─────────────────────────────────────────────────────
    if vix and vix >= 20:
        out["warnings"].append(f"India VIX {vix:.1f}: swings are bigger than usual — size down")
    if oc and oc.get("expiry"):
        try:
            if datetime.strptime(oc["expiry"], "%d-%b-%Y").date() == now.date():
                out["warnings"].append("Expiry day: option premiums lose value very fast after noon")
        except ValueError:
            pass

    # ── Idea ─────────────────────────────────────────────────────────
    hm = now.hour * 60 + now.minute
    if not live:
        out["idea"] = {"action": "No trade", "note": "Market is closed — this is the last session's read-out."}
        return out
    if hm < 9 * 60 + 30:
        out["idea"] = {"action": "No trade", "note": "Wait for the 9:15–9:30 opening range to form."}
        return out
    if hm >= 14 * 60 + 45:
        out["idea"] = {"action": "No trade", "note": "No fresh index trades after 2:45 PM."}
        return out
    if out["bias"] == "SIDEWAYS":
        out["idea"] = {"action": "No trade",
                       "note": "Signals disagree. Sideways markets eat option premium — staying out is a position."}
        return out

    bull = out["bias"] == "BULLISH"
    atm = round(last / step) * step
    # Invalidation = the nearest of Supertrend / opening-range edge on the
    # wrong side of price; target = the nearest pivot, prior extreme or OI wall.
    if bull:
        stops = [x for x in [st[0] if st and st[1] == 1 else None, orl] if x and x < last]
        inval = max(stops) if stops else None
        levels = [x for x in [pv and pv["R1"], pv and pv["R2"], prev and prev["high"],
                              oc and oc.get("call_wall")] if x and x > last * 1.001]
        target = min(levels) if levels else None
    else:
        stops = [x for x in [st[0] if st and st[1] == -1 else None, orh] if x and x > last]
        inval = min(stops) if stops else None
        levels = [x for x in [pv and pv["S1"], pv and pv["S2"], prev and prev["low"],
                              oc and oc.get("put_wall")] if x and x < last * 0.999]
        target = max(levels) if levels else None

    premium = None
    if oc:
        premium = (oc["atm_ce"] if bull else oc["atm_pe"]).get("ltp")
    idea = {
        "action": "Buy CE" if bull else "Buy PE",
        "strike": atm,
        "option": f"{name.split()[0].upper()} {int(atm)} {'CE' if bull else 'PE'}",
        "expiry": oc.get("expiry") if oc else None,
        "premium": premium,
        "lot": lot,
        "invalidation": round(inval, 2) if inval else None,
        "target_level": round(target, 2) if target else None,
        "note": ("Exit if the index closes a 5-min bar beyond the invalidation level. "
                 "An ATM option moves roughly half as many points as the index."),
    }
    if premium and lot:
        idea["cost"] = round(premium * lot, 2)
        idea["max_loss"] = round(premium * lot, 2)
        if inval:
            idea["approx_loss_at_invalidation"] = round(0.5 * abs(last - inval) * lot, 2)
        if target:
            idea["approx_gain_at_target"] = round(0.5 * abs(target - last) * lot, 2)
    out["idea"] = idea
    return out
