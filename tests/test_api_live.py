"""Live routes: scorecard grouping and the days parameter limits (engine mocked)."""

import pytest

from api import routes_auth
from api.routes_live import engine


@pytest.fixture
def signed_in(client, monkeypatch):
    async def fake_user():
        return {"_id": "u1"}
    from api.app import app
    app.dependency_overrides[routes_auth.current_user] = fake_user
    yield client
    app.dependency_overrides.clear()


def test_scorecard_groups_picks_by_day(signed_in, monkeypatch):
    rows = [
        {"date": "2026-01-05", "status": "timeout", "side": "long", "return_pct": 1.0, "r": 1.0, "marks": {}},
        {"date": "2026-01-05", "status": "stop", "side": "short", "return_pct": -2.0, "r": -2.0, "marks": {}},
        {"date": "2026-01-02", "status": "timeout", "side": "long", "return_pct": 0.5, "r": 0.5, "marks": {}},
    ]
    seen = {}

    async def history(days):
        seen["days"] = days
        return rows
    monkeypatch.setattr(engine.tracker, "history", history)
    body = signed_in.get("/api/live/scorecard?days=7").json()
    assert seen["days"] == 7
    assert [d["date"] for d in body["days"]] == ["2026-01-05", "2026-01-02"]   # newest first
    assert body["days"][0]["total"] == 2 and body["summary"]["total"] == 3
    assert len(body["picks"]) == 3


@pytest.mark.parametrize("days", [0, 366, "abc"])
def test_scorecard_rejects_bad_days(signed_in, days):
    assert signed_in.get(f"/api/live/scorecard?days={days}").status_code == 422
