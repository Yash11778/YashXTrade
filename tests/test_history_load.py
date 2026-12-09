"""history.load: appending bhavcopy days, seam rescale, split adjustment and jump exclusion."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from quant import history


def base_panel(n=5, syms=("AAA", "BBB", "CCC")):
    idx = pd.bdate_range("2026-01-01", periods=n)   # Thu 1 Jan … Wed 7 Jan
    return {k: pd.DataFrame(100.0, index=idx, columns=list(syms)) for k in "OHLCV"}, idx


def bhav(o, h, l, c, prev, v=1000.0):
    return [o, h, l, c, prev, v]


@pytest.fixture
def setup(monkeypatch):
    P, idx = base_panel()
    monkeypatch.setattr(history.v1, "load_panel", lambda: {k: v.copy() for k, v in P.items()})
    monkeypatch.setattr(history, "corporate_actions", lambda nse, last, until: ([], []))
    return P, idx


def feed(monkeypatch, days):
    monkeypatch.setattr(history, "_bhav_day", lambda nse, d: days.get(d))


def test_no_new_sessions_returns_trimmed_panel_without_exclusions(setup, monkeypatch):
    feed(monkeypatch, {})
    out = history.load(date(2026, 1, 8), nse=object(), days=3)   # nothing after 7 Jan before the 8th
    assert len(out["C"]) == 3 and not out["exclude"].to_numpy().any()
    assert set(out) == {"O", "H", "L", "C", "V", "exclude"}


def test_new_bhavcopy_days_are_appended_and_weekends_skipped(setup, monkeypatch):
    row = {s: bhav(100, 101, 99, 100, 100) for s in ("AAA", "BBB", "CCC")}
    feed(monkeypatch, {date(2026, 1, 8): row, date(2026, 1, 9): row, date(2026, 1, 12): row})
    out = history.load(date(2026, 1, 13), nse=object(), days=100)
    assert [d.date() for d in out["C"].index[-3:]] == [date(2026, 1, 8), date(2026, 1, 9), date(2026, 1, 12)]
    assert out["C"].shape[0] == 8


def test_seam_rescale_when_old_history_is_out_of_line_with_exchange_close(setup, monkeypatch):
    # AAA's stored 7 Jan close is 100 but the exchange says 50 (a split already
    # reflected in the stored data's end) -> older prices are halved, volume doubled.
    rows = {"AAA": bhav(50, 51, 49, 50, 50), "BBB": bhav(100, 101, 99, 100, 100), "CCC": bhav(100, 101, 99, 100, 100)}
    feed(monkeypatch, {date(2026, 1, 8): rows})
    out = history.load(date(2026, 1, 9), nse=object(), days=100)
    assert out["C"]["AAA"].iloc[0] == pytest.approx(50.0)
    assert out["V"]["AAA"].iloc[0] == pytest.approx(200.0)
    assert out["C"]["BBB"].iloc[0] == pytest.approx(100.0)


def test_split_factor_matching_the_price_jump_is_applied_to_earlier_days(setup, monkeypatch):
    # exchange prev-close 100 (unadjusted) -> open 10 on the ex-date: a 1:10 split
    rows = {"AAA": bhav(10, 11, 9, 10, 100), "BBB": bhav(100, 101, 99, 100, 100), "CCC": bhav(100, 101, 99, 100, 100)}
    feed(monkeypatch, {date(2026, 1, 8): rows})
    monkeypatch.setattr(history, "corporate_actions",
                        lambda nse, last, until: ([("AAA", pd.Timestamp("2026-01-08"), 0.1, "split")], []))
    out = history.load(date(2026, 1, 9), nse=object(), days=100)
    assert out["C"]["AAA"].iloc[0] == pytest.approx(10.0) and out["V"]["AAA"].iloc[0] == pytest.approx(1000.0)
    assert not out["exclude"]["AAA"].any() and out["C"]["BBB"].iloc[0] == 100.0


def test_split_that_does_not_match_prices_excludes_the_stock_instead(setup, monkeypatch):
    rows = {s: bhav(100, 101, 99, 100, 100) for s in ("AAA", "BBB", "CCC")}
    feed(monkeypatch, {date(2026, 1, 8): rows})
    monkeypatch.setattr(history, "corporate_actions",
                        lambda nse, last, until: ([("AAA", pd.Timestamp("2026-01-08"), 0.1, "split")], []))
    out = history.load(date(2026, 1, 9), nse=object(), days=100)
    assert out["exclude"]["AAA"].all() and out["C"]["AAA"].iloc[0] == 100.0   # prices left untouched


def test_demerger_excludes_the_stock_for_sixty_sessions_after_the_date(monkeypatch):
    P, idx = base_panel()
    monkeypatch.setattr(history.v1, "load_panel", lambda: {k: v.copy() for k, v in P.items()})
    days = {}
    d = date(2026, 1, 8)
    n = 0
    while n < 70:
        if d.weekday() < 5:
            days[d] = {s: bhav(100, 101, 99, 100, 100) for s in ("AAA", "BBB", "CCC")}
            n += 1
        d = date.fromordinal(d.toordinal() + 1)
    feed(monkeypatch, days)
    monkeypatch.setattr(history, "corporate_actions", lambda nse, last, until: ([], [("AAA", pd.Timestamp("2026-01-12"))]))
    out = history.load(date(2026, 6, 1), nse=object(), days=200)
    ex = out["exclude"]["AAA"]
    assert ex.loc["2026-01-09"] == False and ex.loc["2026-01-12"] == True
    assert ex.sum() == 60 and not out["exclude"]["BBB"].any()


def test_stock_with_unadjusted_45_percent_jump_is_excluded(setup, monkeypatch):
    rows = {"AAA": bhav(40, 41, 39, 40, 40), "BBB": bhav(100, 101, 99, 100, 100), "CCC": bhav(100, 101, 99, 100, 100)}
    rows["AAA"][4] = 100.0   # exchange prev-close matches stored data, so no seam rescale hides the jump
    feed(monkeypatch, {date(2026, 1, 8): rows})
    out = history.load(date(2026, 1, 9), nse=object(), days=100)
    assert out["exclude"]["AAA"].all() and not out["exclude"]["CCC"].any()
