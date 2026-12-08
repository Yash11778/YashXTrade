"""News layer: title cleaning, RSS parsing (network mocked), dedupe keys and verdict tiers."""

import pytest
import requests

from live import news
from live.sources import SourceError

RSS_XML = b"""<?xml version="1.0"?><rss><channel>
<item><title>Nifty rallies on FII buying - Mint</title><link>http://a</link>
<pubDate>Mon, 05 Jan 2026 04:00:00 GMT</pubDate></item>
<item><title>Older story - ET</title><link>http://b</link>
<pubDate>Sun, 04 Jan 2026 04:00:00 GMT</pubDate></item>
<item><title>Broken date</title><link>http://c</link><pubDate>not a date</pubDate></item>
</channel></rss>"""


class Resp:
    def __init__(self, content=b"", ok=True, status=200):
        self.content, self.ok, self.status_code = content, ok, status


def test_clean_title_splits_source():
    assert news._clean_title("Big news - A - Reuters") == ("Big news - A", "Reuters")
    assert news._clean_title("  No source  ") == ("No source", "")


def test_search_parses_sorts_and_skips_bad_dates(monkeypatch):
    monkeypatch.setattr(news.requests, "get", lambda *a, **k: Resp(RSS_XML))
    out = news.search("nifty")
    assert [h["title"] for h in out] == ["Nifty rallies on FII buying", "Older story"]
    assert out[0]["source"] == "Mint"
    assert out[0]["time"].endswith("+05:30")      # converted to IST


def test_search_respects_limit(monkeypatch):
    monkeypatch.setattr(news.requests, "get", lambda *a, **k: Resp(RSS_XML))
    assert len(news.search("nifty", limit=1)) == 1


def test_search_http_error_becomes_source_error(monkeypatch):
    monkeypatch.setattr(news.requests, "get", lambda *a, **k: Resp(ok=False, status=503))
    with pytest.raises(SourceError, match="503"):
        news.search("x")


def test_search_network_error_becomes_source_error(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(news.requests, "get", boom)
    with pytest.raises(SourceError):
        news.search("x")


def test_global_headlines_dedupes_and_survives_failed_theme(monkeypatch):
    calls = []

    def fake(q, window, limit):
        calls.append(q)
        if len(calls) == 1:
            raise SourceError("boom")
        return [{"title": "Same Story!", "time": "2026-01-05T09:00:00+05:30"}]
    monkeypatch.setattr(news, "search", fake)
    out = news.global_headlines()
    assert len(out) == 1 and out[0]["theme"] == list(news.GLOBAL_TOPICS)[1]


def test_stock_headlines_strips_company_suffix(monkeypatch):
    seen = {}
    monkeypatch.setattr(news, "search", lambda q, w, n: seen.setdefault("q", q) and [])
    news.stock_headlines("Tata Motors Limited", "TATAMOTORS")
    assert seen["q"] == '"Tata Motors"'


def test_analyze_without_key_returns_none(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert news.analyze([], []) is None


@pytest.mark.parametrize("verdict,expected", [
    (None, "model_only"),
    ({"stock_news": "supports", "sector_impact": "neutral", "score": 1}, "confirmed"),
    ({"stock_news": "supports", "sector_impact": "against", "score": 1}, "conflict"),
    ({"stock_news": "neutral", "sector_impact": "neutral", "score": -1}, "conflict"),
    ({"stock_news": "neutral", "sector_impact": "supports", "score": 0}, "model_only"),
    ({"stock_news": "none", "sector_impact": "neutral", "score": 2}, "model_only"),
])
def test_tier(verdict, expected):
    assert news.tier(verdict) == expected


class _Resp:
    def __init__(self, payload=None, exc=None):
        self.payload, self.exc = payload, exc

    def raise_for_status(self):
        if self.exc:
            raise self.exc

    def json(self):
        return self.payload


def _gemini_reply(text):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


PICK = {"symbol": "TCS", "company": "TCS", "industry": "IT", "side": "long", "headlines": []}


def test_analyze_adds_tier_to_each_pick(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    text = ('{"mood": "risk-on", "picks": {"TCS": {"stock_news": "supports", '
            '"sector_impact": "neutral", "score": 2}, "INFY": {"score": -1}}}')
    monkeypatch.setattr(news.requests, "post", lambda *a, **k: _Resp(_gemini_reply(text)))
    out = news.analyze([{"theme": "t", "title": "x", "source": "s"}], [PICK])
    assert out["picks"]["TCS"]["tier"] == "confirmed"
    assert out["picks"]["INFY"]["tier"] == "conflict"
    assert "generated_at" in out


@pytest.mark.parametrize("resp", [
    _Resp(exc=requests.HTTPError("500")),
    _Resp({"candidates": []}),
    _Resp(_gemini_reply("not json")),
])
def test_analyze_returns_none_when_gemini_fails(monkeypatch, resp):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(news.requests, "post", lambda *a, **k: resp)
    assert news.analyze([], [PICK]) is None
