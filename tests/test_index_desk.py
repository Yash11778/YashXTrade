"""Index Desk: pivots, option-chain parsing and the vote/bias read-out."""

from datetime import datetime, timedelta

import pytest

from live import index_desk
from live.index_desk import analyze, parse_option_chain, pivots


def row(k, ce_oi=0, pe_oi=0, ce_ltp=None, pe_ltp=None):
    return {"strikePrice": k,
            "CE": {"openInterest": ce_oi, "lastPrice": ce_ltp, "impliedVolatility": 12},
            "PE": {"openInterest": pe_oi, "lastPrice": pe_ltp, "impliedVolatility": 14}}


def test_pivots_none_without_previous_day():
    assert pivots(None) is None


def test_pivots_levels():
    p = pivots({"high": 110, "low": 90, "close": 100})
    assert p == {"P": 100.0, "R1": 110.0, "R2": 120.0, "S1": 90.0, "S2": 80.0}


def test_option_chain_empty_or_no_spot():
    assert parse_option_chain({"rows": []}, 100, 50) is None
    assert parse_option_chain({"rows": [row(100)]}, 0, 50) is None
    assert parse_option_chain({"rows": [{"CE": {}}]}, 100, 50) is None


def test_option_chain_pcr_walls_and_atm():
    oc = {"expiry": "09-Jan-2026", "rows": [
        row(19900, ce_oi=100, pe_oi=900),
        row(20000, ce_oi=200, pe_oi=300, ce_ltp=105.0, pe_ltp=95.0),
        row(20100, ce_oi=800, pe_oi=100),
    ]}
    r = parse_option_chain(oc, 20010, 50)
    assert r["pcr"] == pytest.approx(round(1300 / 1100, 2))
    assert r["call_wall"] == 20100 and r["put_wall"] == 19900
    assert r["atm"] == 20000
    assert r["atm_ce"]["ltp"] == 105.0 and r["atm_pe"]["ltp"] == 95.0
    assert r["expiry"] == "09-Jan-2026"


def test_option_chain_ignores_far_otm_strikes_for_pcr():
    oc = {"rows": [row(20000, ce_oi=100, pe_oi=200), row(30000, ce_oi=10**6, pe_oi=0)]}
    assert parse_option_chain(oc, 20000, 50)["pcr"] == 2.0


def test_option_chain_max_pain_is_minimum_payout_strike():
    oc = {"rows": [row(100, ce_oi=0, pe_oi=500), row(101, ce_oi=500, pe_oi=500), row(102, ce_oi=500, pe_oi=0)]}
    assert parse_option_chain(oc, 101, 1)["max_pain"] == 101


NOW = datetime(2026, 1, 5, 11, 0)


def pts(prices):
    start = datetime(2026, 1, 5, 9, 15)
    return [(start + timedelta(minutes=i), p) for i, p in enumerate(prices)]


def test_analyze_not_enough_data():
    out = analyze("Nifty 50", pts([100] * 3), {"last": 100}, None, NOW, step=50)
    assert out["bias"] == "SIDEWAYS" and out["idea"]["action"] == "No trade"


def test_analyze_strong_uptrend_is_bullish_with_ce_idea():
    prices = [20000 + 2 * i for i in range(100)]
    spot = {"last": prices[-1], "open": prices[0]}
    prev = {"high": 20010, "low": 19900, "close": 19950}
    oc = {"pcr": 1.4, "expiry": "30-Jan-2026", "atm_ce": {"ltp": 100.0}, "atm_pe": {"ltp": 90.0}}
    now = datetime(2026, 1, 5, 11, 0)
    out = analyze("Nifty 50", pts(prices), spot, prev, now, step=50, oc=oc, lot=75)
    assert out["bias"] == "BULLISH"
    assert out["idea"]["action"] == "Buy CE"
    assert out["idea"]["cost"] == 7500.0


def test_analyze_closed_market_never_suggests_trade():
    prices = [20000 + 2 * i for i in range(100)]
    out = analyze("Nifty 50", pts(prices), {"last": prices[-1], "open": prices[0]},
                  {"high": 20010, "low": 19900, "close": 19950}, NOW, step=50, live=False)
    assert out["idea"]["action"] == "No trade"


def test_analyze_high_vix_warns():
    out = analyze("Nifty 50", pts([100 + i for i in range(30)]), {"last": 130, "open": 100}, None, NOW, step=50, vix=22)
    assert any("VIX" in w for w in out["warnings"])


def _downtrend():
    prices = [20200 - 2 * i for i in range(100)]
    return prices, {"last": prices[-1], "open": prices[0]}, {"high": 20300, "low": 19990, "close": 20150}


def test_analyze_downtrend_is_bearish_with_pe_idea_below_price():
    prices, spot, prev = _downtrend()
    oc = {"pcr": 0.6, "expiry": "30-Jan-2026", "atm_ce": {"ltp": 90.0}, "atm_pe": {"ltp": 110.0}, "put_wall": 19900}
    out = analyze("Nifty 50", pts(prices), spot, prev, datetime(2026, 1, 5, 11, 0), step=50, oc=oc, lot=75)
    idea = out["idea"]
    assert out["bias"] == "BEARISH" and idea["action"] == "Buy PE"
    assert idea["option"].startswith("NIFTY ") and idea["option"].endswith(" PE")
    assert idea["premium"] == 110.0 and idea["cost"] == 8250.0
    assert idea["target_level"] < spot["last"]


@pytest.mark.parametrize("hour,minute,fragment", [(9, 20, "opening range"), (14, 50, "2:45")])
def test_analyze_no_trade_outside_the_trading_window(hour, minute, fragment):
    prices = [20000 + 2 * i for i in range(100)]
    out = analyze("Nifty 50", pts(prices), {"last": prices[-1], "open": prices[0]},
                  {"high": 20010, "low": 19900, "close": 19950}, datetime(2026, 1, 5, hour, minute), step=50)
    assert out["idea"]["action"] == "No trade" and fragment in out["idea"]["note"]


def test_analyze_warns_on_expiry_day_and_ignores_unparseable_expiry():
    prices, spot, prev = _downtrend()
    now = datetime(2026, 1, 5, 11, 0)
    on_expiry = analyze("Nifty 50", pts(prices), spot, prev, now, step=50, oc={"expiry": "05-Jan-2026", "pcr": 0.6,
                        "atm_ce": {}, "atm_pe": {}})
    assert any("Expiry day" in w for w in on_expiry["warnings"])
    garbled = analyze("Nifty 50", pts(prices), spot, prev, now, step=50, oc={"expiry": "soon", "pcr": 0.6,
                      "atm_ce": {}, "atm_pe": {}})
    assert not any("Expiry" in w for w in garbled["warnings"])


def test_analyze_idea_without_option_prices_still_names_the_option():
    prices, spot, prev = _downtrend()
    out = analyze("Nifty 50", pts(prices), spot, prev, datetime(2026, 1, 5, 11, 0), step=50)
    assert out["idea"]["premium"] is None and "cost" not in out["idea"]


def test_analyze_sideways_inside_the_window_advises_staying_out():
    prices = [20000] * 100
    out = analyze("Nifty 50", pts(prices), {"last": prices[-1], "open": prices[0]},
                  {"high": 20010, "low": 19990, "close": 20000}, datetime(2026, 1, 5, 11, 0), step=50)
    assert out["bias"] == "SIDEWAYS"
    assert out["idea"]["action"] == "No trade" and "Sideways" in out["idea"]["note"]
