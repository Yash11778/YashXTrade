"""Scorecard maths in live/tracker.py: signed returns, summaries, entry-time study."""

import pytest

from live.tracker import COST, entry_study, signed, summarize


def pick(status="timeout", side="long", ret=0.0, r=None, tier=None, marks=None, source="live"):
    return {"status": status, "side": side, "return_pct": ret, "r": ret if r is None else r,
            "tier": tier, "marks": marks or {}, "source": source}


def test_signed_return_long_and_short():
    assert signed("long", 100, 110) == pytest.approx(0.10)
    assert signed("short", 100, 110) == pytest.approx(-0.10)
    assert signed("short", 100, 90) == pytest.approx(0.10)


def test_summarize_empty():
    s = summarize([])
    assert s["total"] == 0 and s["resolved"] == 0
    assert s["win_rate"] is None and s["avg_return_pct"] is None
    assert s["by_side"] == {} and s["by_news"] == {}


def test_summarize_counts_and_rates():
    rows = [
        pick("timeout", "long", 1.0, tier="confirmed"),
        pick("stop", "short", -2.0),
        pick("timeout", "short", 0.5, tier="conflict"),
        pick("open", "long", 0.0),
    ]
    s = summarize(rows)
    assert (s["total"], s["open"], s["resolved"]) == (4, 1, 3)
    assert (s["stops"], s["timeouts"], s["targets"]) == (1, 2, 0)
    assert s["win_rate"] == pytest.approx(66.7)
    assert s["avg_return_pct"] == pytest.approx(-0.167)
    assert s["avg_win_pct"] == 0.75 and s["avg_loss_pct"] == -2.0


def test_summarize_groups_by_side_and_news_tier():
    rows = [pick("timeout", "long", 1.0), pick("timeout", "long", -1.0, tier="confirmed"),
            pick("stop", "short", -3.0, tier="confirmed")]
    s = summarize(rows)
    assert s["by_side"]["long"] == {"n": 2, "wins": 1, "win_rate": 50.0, "avg_return_pct": 0.0}
    assert s["by_side"]["short"] == {"n": 1, "wins": 0, "win_rate": 0.0, "avg_return_pct": -3.0}
    # picks without a tier count as model-only
    assert s["by_news"]["model_only"]["n"] == 1
    assert s["by_news"]["confirmed"] == {"n": 2, "wins": 0, "win_rate": 0.0, "avg_return_pct": -2.0}


def test_summarize_treats_missing_r_as_a_loss():
    s = summarize([{"status": "timeout", "side": "long", "return_pct": None, "r": None}])
    assert s["win_rate"] == 0.0 and s["by_side"]["long"]["wins"] == 0


def test_entry_study_charges_cost_and_skips_replays():
    marks = {"open": 100, "0915": 101, "close": 102}
    rows = [pick(side="long", marks=marks), pick(side="long", marks=marks, source="replay")]
    out = entry_study(rows)
    assert out["open"]["n"] == 1
    assert out["open"]["mean_pct"] == pytest.approx(round((0.02 - COST) * 100, 3))
    assert out["0915"]["mean_pct"] == pytest.approx(round((1 / 101 - COST) * 100, 3))
    assert out["0920"] == {"n": 0, "mean_pct": None, "win_rate": None}


def test_entry_study_short_side():
    out = entry_study([pick(side="short", marks={"open": 100, "close": 98})])
    assert out["open"]["win_rate"] == 100.0
