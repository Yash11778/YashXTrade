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
