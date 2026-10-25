"""
News Layer
==========
World/market headlines and per-stock headlines from Google News RSS
(keyless, ~1 s per query), plus an optional Gemini read-out.

The model's picks are *not* changed by news — news isn't in the backtest.
Instead every pick gets a news verdict (supports / against / neutral /
none) that is shown as a flag and logged with the pick, so the Scorecard
can later measure whether "against" picks really do worse.
"""

from __future__ import annotations

import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

import requests

from .sources import IST, SourceError

log = logging.getLogger("yashxtrade.live")

RSS = "https://news.google.com/rss/search"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

# Themes that move Indian markets from outside India, plus the home market.
GLOBAL_TOPICS = {
    "India market": "Sensex Nifty stock market",
    "US markets": "Wall Street Dow Nasdaq S&P 500",
    "Fed & rates": "Federal Reserve interest rates",
    "Crude oil": "crude oil prices Brent",
    "Rupee & dollar": "rupee dollar forex",
    "FII flows": "FII DII flows India",
    "Asia & China": "Asian markets China economy",
    "Geopolitics": "war sanctions geopolitical markets",
}


def _clean_title(t: str) -> tuple[str, str]:
    """Google News titles end in ' - Source'; split it off."""
    if " - " in t:
        head, src = t.rsplit(" - ", 1)
        return head.strip(), src.strip()
    return t.strip(), ""


def search(query: str, window: str = "1d", limit: int = 8) -> list[dict]:
    try:
        r = requests.get(RSS, params={"q": f"{query} when:{window}", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"},
                         headers=UA, timeout=10)
    except requests.RequestException as e:
        raise SourceError(f"news search failed: {e}") from e
    if not r.ok:
        raise SourceError(f"news search HTTP {r.status_code}")
    out = []
    for it in ET.fromstring(r.content).findall(".//item")[:limit * 2]:
        title, src = _clean_title(it.findtext("title") or "")
        try:
            when = parsedate_to_datetime(it.findtext("pubDate")).astimezone(IST)
        except (TypeError, ValueError):
            continue
        out.append({"title": title, "source": src or (it.findtext("source") or ""),
                    "url": it.findtext("link"), "time": when.isoformat()})
    out.sort(key=lambda x: x["time"], reverse=True)
    return out[:limit]


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower())[:70]


def global_headlines() -> list[dict]:
    seen, out = set(), []
    for theme, q in GLOBAL_TOPICS.items():
        try:
            items = search(q, "1d", 6)
        except SourceError as e:
            log.warning("news %s: %s", theme, e)
            continue
        for h in items:
            k = _key(h["title"])
            if k in seen:
                continue
            seen.add(k)
            out.append({**h, "theme": theme})
    out.sort(key=lambda x: x["time"], reverse=True)
    return out[:40]


def stock_headlines(company: str, symbol: str) -> list[dict]:
    name = re.sub(r"\b(limited|ltd\.?)\b", "", company or symbol, flags=re.I).strip()
    return search(f'"{name}"', "2d", 4)


# ── Gemini read-out ───────────────────────────────────────────────────

def analyze(global_news: list[dict], picks: list[dict], context: dict | None = None) -> dict | None:
    """One Gemini call: overall mood + for each pick (a) its own news and
    (b) how today's world/Indian news hits its industry, combined into a
    score from -2 (news strongly against the pick) to +2 (strongly for it).
    Returns None when no key is configured or the call fails."""
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        return None
    ctx = context or {}
    lines = "\n".join(f"- [{h['theme']}] {h['title']} ({h['source']})" for h in global_news[:35])
    stocks = "\n".join(
        f"{p['symbol']} | {p.get('company') or ''} | industry: {p.get('industry') or 'unknown'} | "
        f"{'LONG (profits if it rises)' if p['side'] == 'long' else 'SHORT (profits if it falls)'} | headlines: "
        + ("; ".join(h["title"] for h in p.get("headlines", [])) or "none")
        + (f" | NSE filing today: {p['news']['title']}" if p.get("news") else "")
        for p in picks)
    prompt = f"""You are a sell-side analyst for Indian equities (NSE), judging today's intraday session.
Market context: GIFT Nifty {ctx.get('gift', 'n/a')}, USD/INR {ctx.get('usdinr', 'n/a')}, India VIX {ctx.get('vix', 'n/a')}.

Today's global and Indian headlines:
{lines}

Intraday picks from a quantitative model:
{stocks}

For each pick judge two things from the headlines only (do not invent facts):
1. stock_news: does the stock's OWN news point the same way as its side?
2. sector_impact: does today's world/Indian news (crude, rates, rupee, US/China, geopolitics, policy…) help or hurt
   this INDUSTRY today, in the direction of the side? (e.g. a crude spike hurts paints/airlines/OMCs, helps upstream oil.)
Then give score: -2 (news clearly against the pick) … 0 (no edge) … +2 (news clearly supports the pick).

Return ONLY JSON:
{{"mood": "risk-on" | "risk-off" | "mixed",
  "mood_score": number -1..1 for Indian stocks today,
  "drivers": [up to 3 short strings: today's main drivers],
  "picks": {{"SYMBOL": {{"stock_news": "supports"|"against"|"neutral"|"none",
                        "sector_impact": "supports"|"against"|"neutral",
                        "score": integer -2..2,
                        "reason": "one short sentence"}}}}}}"""
    try:
        r = requests.post(GEMINI, headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                          json={"contents": [{"parts": [{"text": prompt}]}],
                                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}},
                          timeout=90)
        r.raise_for_status()
        data = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
    except (requests.RequestException, KeyError, IndexError, ValueError) as e:
        log.warning("gemini news analysis failed: %s", e)
        return None
    for v in (data.get("picks") or {}).values():
        v["tier"] = tier(v)
    data["generated_at"] = datetime.now(IST).isoformat()
    return data


def tier(v: dict | None) -> str:
    """confirmed = news actively agrees and nothing disagrees;
    conflict = anything disagrees; model_only = news says nothing either way."""
    if not v:
        return "model_only"
    against = v.get("stock_news") == "against" or v.get("sector_impact") == "against" or (v.get("score") or 0) < 0
    if against:
        return "conflict"
    agrees = (v.get("score") or 0) >= 1 and "supports" in (v.get("stock_news"), v.get("sector_impact"))
    return "confirmed" if agrees else "model_only"
