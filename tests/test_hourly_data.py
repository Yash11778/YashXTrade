"""quant/hourly_data.py: universe selection from cached bhavcopies and the Yahoo hourly fetch."""

import json

import pytest

from quant import hourly_data as hd
from quant import research as v1


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise hd.requests.HTTPError(str(self.status_code))


def test_universe_keeps_liquid_in_range_names_ranked_by_turnover(tmp_path, monkeypatch):
    monkeypatch.setattr(hd.v1, "ROOT", tmp_path)
    cache = tmp_path / "live_cache"
    cache.mkdir()
    big_vol = int(v1.MIN_TURNOVER) // 100 * 5
    for i in range(10):
        (cache / f"bhavx_2026-01-{i + 1:02d}.json").write_text(json.dumps({
            "BIG": [100, 101, 99, 100, 100, big_vol * 4],
            "MID": [100, 101, 99, 100, 100, big_vol],
            "ILLIQ": [100, 101, 99, 100, 100, 10],
            "CHEAP": [v1.MIN_PRICE / 2] * 5 + [10 ** 9],
        }))
    (cache / "bhavx_2026-02-01.json").write_text(json.dumps({"NEWBIE": [100, 101, 99, 100, 100, 10 ** 9]}))
    assert hd.universe(10) == ["BIG", "MID"]       # NEWBIE has <10 days, ILLIQ/CHEAP filtered
    assert hd.universe(1) == ["BIG"]


def _payload(ts):
    return {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [
        {"open": [1, 2], "high": [2, 3], "low": [0.5, 1], "close": [1.5, None], "volume": [10, 20]}]}}]}}


def test_fetch_builds_ist_frame_and_drops_missing_closes(monkeypatch):
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: Resp(200, _payload([1_700_000_000, 1_700_003_600])))
    df = hd.fetch("TCS")
    assert list(df.columns) == ["o", "h", "l", "c", "v"]
    assert len(df) == 1 and str(df.index.tz) == "Asia/Kolkata"


def test_fetch_returns_none_for_unknown_symbol_or_empty_result(monkeypatch):
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: Resp(404))
    assert hd.fetch("NOPE") is None
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: Resp(200, {"chart": {"result": None}}))
    assert hd.fetch("NOPE") is None


def test_fetch_waits_out_a_429_then_retries(monkeypatch):
    replies = iter([Resp(429), Resp(200, _payload([1_700_000_000, 1_700_003_600]))])
    sleeps = []
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: next(replies))
    monkeypatch.setattr(hd.time, "sleep", sleeps.append)
    assert len(hd.fetch("INFY")) == 1
    assert sleeps == [hd.COOLDOWN]


def test_fetch_raises_on_server_errors(monkeypatch):
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: Resp(500))
    with pytest.raises(hd.requests.HTTPError):
        hd.fetch("X")


def test_main_resumes_skips_failures_and_saves_only_real_frames(tmp_path, monkeypatch):
    import pandas as pd
    out = tmp_path / "hourly"
    monkeypatch.setattr(hd, "OUT", out)
    monkeypatch.setattr(hd, "PAUSE", 0)
    monkeypatch.setattr(hd.time, "sleep", lambda s: None)
    monkeypatch.setattr(hd, "universe", lambda n: ["DONE", "GOOD", "EMPTY", "BROKEN"])
    out.mkdir()
    (out / "DONE.csv.gz").write_text("already downloaded")
    fetched = []

    def fake_fetch(sym):
        fetched.append(sym)
        if sym == "BROKEN":
            raise hd.requests.ConnectionError("reset")
        return pd.DataFrame({"c": [1.0]}) if sym == "GOOD" else None
    monkeypatch.setattr(hd, "fetch", fake_fetch)
    hd.main(10)
    assert fetched == ["GOOD", "EMPTY", "BROKEN"]          # DONE was not fetched again
    assert sorted(p.name for p in out.iterdir()) == ["DONE.csv.gz", "GOOD.csv.gz"]
    assert (out / "DONE.csv.gz").read_text() == "already downloaded"
