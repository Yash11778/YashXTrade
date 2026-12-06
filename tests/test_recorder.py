"""MinuteRecorder writes one gzip CSV snapshot per minute."""

import gzip
from datetime import datetime

from live import recorder
from live.recorder import MinuteRecorder

ROWS = [
    {"series": "EQ", "symbol": "AAA", "lastPrice": 10.5, "pchange": 1.2, "totalTradedVolume": 5, "totalTradedValue": 7},
    {"series": "BE", "symbol": "BBB", "lastPrice": 3, "pchange": 0, "totalTradedVolume": 1, "totalTradedValue": 1},
]
INDICES = {"NIFTY 50": {"last": 20000, "percentChange": 0.4}, "OTHER": {"last": 1}}


def read(path):
    with gzip.open(path, "rt") as f:
        return f.read().splitlines()


def test_writes_header_equities_and_indices(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "ROOT", tmp_path)
    assert MinuteRecorder().record(datetime(2026, 1, 5, 9, 16, 30), ROWS, INDICES) is True
    lines = read(tmp_path / "2026-01-05.csv.gz")
    assert lines[0] == "time,symbol,ltp,pchange,volume_lakh,value_cr"
    assert "2026-01-05 09:16,AAA,10.5,1.2,5,7" in lines
    assert not any("BBB" in l for l in lines)          # non-EQ series skipped
    assert "2026-01-05 09:16,^NIFTY 50,20000,0.4,," in lines
    assert not any("OTHER" in l for l in lines)        # only tracked indices


def test_same_minute_is_written_once_and_header_not_repeated(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "ROOT", tmp_path)
    rec = MinuteRecorder()
    assert rec.record(datetime(2026, 1, 5, 9, 16, 5), ROWS, INDICES)
    assert not rec.record(datetime(2026, 1, 5, 9, 16, 50), ROWS, INDICES)
    assert rec.record(datetime(2026, 1, 5, 9, 17, 0), ROWS, INDICES)
    lines = read(tmp_path / "2026-01-05.csv.gz")
    assert sum(l.startswith("time,") for l in lines) == 1
    assert sum("AAA" in l for l in lines) == 2
