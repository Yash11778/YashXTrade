"""QuantScorer.info and model-loading guards (no model is trained or loaded)."""

import pandas as pd

from live import quant_scorer
from live.quant_scorer import QuantScorer


def test_info_before_model_is_loaded_reports_error():
    s = QuantScorer()
    s.error = "Model file missing"
    assert s.info() == {"ready": False, "error": "Model file missing"}


def test_load_model_reports_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(quant_scorer, "MODEL_PATH", tmp_path / "nope.txt")
    s = QuantScorer()
    assert s.load_model() is False and "train_final" in s.error
    assert not s.ready()


def test_info_extracts_backtest_summary_and_top_features():
    s = QuantScorer()
    s.meta = {"version": "v2", "importance": {f"f{i}": i for i in range(12)},
              "plan_backtest": {"calibrated+3σ stop|holdout": {"mean_pct": 0.5, "picks": 13, "extra": 1}}}
    s.panel = {"C": pd.DataFrame({"A": [1, 2]}, index=pd.to_datetime(["2026-01-01", "2026-01-02"]))}
    info = s.info()
    assert info["history_through"] == "2026-01-02"
    assert len(info["top_features"]) == 8
    assert info["holdout"]["mean_pct"] == 0.5 and info["holdout"]["picks"] == 13
    assert "extra" not in info["holdout"] and info["dev"]["mean_pct"] is None


# ── load_model with the shipped files, and prepare() ──────────────────
def test_shipped_model_loads_and_is_cached():
    s = QuantScorer()
    assert s.load_model() is True
    first = s.model
    assert s.meta["features"] and "calib" in s.meta
    assert s.load_model() is True and s.model is first   # second call reuses the booster


def test_prepare_stops_early_when_the_model_is_missing(tmp_path, monkeypatch):
    from datetime import date
    from live import quant_scorer
    monkeypatch.setattr(quant_scorer, "MODEL_PATH", tmp_path / "missing.txt")
    s = QuantScorer()
    s.prepare(object(), date(2026, 12, 8))
    assert not s.ready() and "Model file missing" in s.error


def _panel(days):
    import pandas as pd
    idx = pd.to_datetime(days)
    return {k: pd.DataFrame({"AAA": range(len(idx))}, index=idx, dtype=float) for k in "OHLCV"}


def _prepared(monkeypatch, days, day):
    from live import quant_scorer
    s = QuantScorer()
    s.model = object()
    monkeypatch.setattr(quant_scorer.history, "load", lambda *a, **k: _panel(days))
    monkeypatch.setattr(quant_scorer.history, "equity_symbols", lambda nse: {"AAA"})
    monkeypatch.setattr(quant_scorer, "clean_panel", lambda P, syms: P)
    s.prepare(object(), day)
    return s


def test_prepare_keeps_the_model_blind_to_the_day_itself(monkeypatch):
    from datetime import date
    s = _prepared(monkeypatch, ["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"], date(2026, 12, 8))
    assert str(s.panel["C"].index[-1].date()) == "2026-12-07"
    assert s.actual is not None and s.actual["C"]["AAA"] == 3.0    # kept only for grading replays
    assert s.ready() and s.day == date(2026, 12, 8)


def test_prepare_has_no_grading_data_before_the_end_of_day_file(monkeypatch):
    from datetime import date
    s = _prepared(monkeypatch, ["2026-12-03", "2026-12-04", "2026-12-07"], date(2026, 12, 8))
    assert s.actual is None
    assert str(s.panel["C"].index[-1].date()) == "2026-12-07"
