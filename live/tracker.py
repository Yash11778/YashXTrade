"""
Pick Tracker / Scorecard
========================
Every pick is frozen when first published and then graded against live
prices as if entered at the published price (the open):

* **stop**    – price reached the (wide, 3σ) disaster stop
* **timeout** – the normal exit: closed at the 3:15 PM price
* **target**  – only for picks that carry a profit target (the model's don't)

Longs and shorts are both supported (a short's stop is above entry).

Entry-time study: the backtest buys at the opening auction price, which
can't be proven tradable from daily data. So for every pick the tracker
also records the price at 9:15, 9:20, 9:30 and 3:15 PM (``marks``) and the
scorecard reports the open-to-3:15 result for each possible entry time.

Prices are checked on every market snapshot (~20 s), so a very brief spike
between checks can be missed. One pick per stock per day. Picks live in
memory and are mirrored to MongoDB (``intraday_picks``) when reachable.
"""

from __future__ import annotations

import logging
import statistics
from datetime import datetime, timedelta

from pymongo.errors import PyMongoError

from auth import db as mongo

log = logging.getLogger("yashxtrade.live")

MARKS = (("0915", 9 * 60 + 15), ("0920", 9 * 60 + 20), ("0930", 9 * 60 + 30), ("close", 15 * 60 + 14))
COST = 0.0013   # Dhan fees + small slippage, for the entry-time study


def _coll():
    return mongo.get_db()["intraday_picks"]


def signed(side: str, entry: float, exit_: float) -> float:
    """Return of a long or short from entry to exit, as a fraction."""
    r = (exit_ - entry) / entry
    return -r if side == "short" else r


class Tracker:
    def __init__(self) -> None:
        self.day: str | None = None
        self.picks: dict[str, dict] = {}   # today's, keyed by symbol
        self.db_ok = True

    async def load_day(self, day: str) -> None:
        if self.day == day:
            return
        self.day, self.picks = day, {}
        try:
            async for doc in _coll().find({"date": day}):
                doc.pop("_id", None)
                self.picks[doc["symbol"]] = doc
            await _coll().create_index("date", name="by_date")
            self.db_ok = True
        except PyMongoError as e:
            self.db_ok = False
            log.warning("tracker: MongoDB unavailable (%s); keeping picks in memory", e)

    async def _save(self, pick: dict) -> None:
        if not self.db_ok:
            return
        key = f"{pick['date']}:{pick['symbol']}"
        try:
            await _coll().replace_one({"_id": key}, {"_id": key, **pick}, upsert=True)
        except PyMongoError as e:
            self.db_ok = False
            log.warning("tracker: save failed (%s)", e)

    async def publish(self, pick: dict, now: datetime) -> bool:
        if pick["symbol"] in self.picks:
            return False
        rec = {
            **pick,
            "side": pick.get("side", "long"),
            "date": self.day,
            "published_at": now.isoformat(),
            "status": "open",
            "last": pick["entry"],
            "best": pick["entry"],
            "worst": pick["entry"],
            "marks": {"open": pick["entry"]},
        }
        self.picks[pick["symbol"]] = rec
        await self._save(rec)
        return True

    async def evaluate(self, prices: dict[str, float], now: datetime) -> None:
        hm = now.hour * 60 + now.minute
        for sym, p in self.picks.items():
            ltp = prices.get(sym)
            if ltp is None:
                continue
            dirty = False
            for key, at in MARKS:
                if hm >= at and key not in p["marks"]:
                    p["marks"][key] = ltp
                    dirty = True
            if p["status"] == "open":
                short = p["side"] == "short"
                p["last"] = ltp
                p["best"] = min(p["best"], ltp) if short else max(p["best"], ltp)
                p["worst"] = max(p["worst"], ltp) if short else min(p["worst"], ltp)
                exit_price = None
                if (ltp >= p["stop"]) if short else (ltp <= p["stop"]):
                    p["status"], exit_price = "stop", p["stop"]
                elif p.get("target") is not None and ((ltp <= p["target"]) if short else (ltp >= p["target"])):
                    p["status"], exit_price = "target", p["target"]
                elif now >= datetime.fromisoformat(p["exit_by"]):
                    p["status"], exit_price = "timeout", ltp
                if exit_price is not None:
                    risk = abs(p["entry"] - p["stop"])
                    ret = signed(p["side"], p["entry"], exit_price)
                    p["exit_price"] = exit_price
                    p["exit_at"] = now.isoformat()
                    p["r"] = round(ret * p["entry"] / risk, 2) if risk else 0.0
                    p["return_pct"] = round(ret * 100, 2)
                    p["minutes"] = round((now - datetime.fromisoformat(p["published_at"])).total_seconds() / 60)
                    dirty = True
            if dirty:
                await self._save(p)

    async def record_replay(self, picks: list[dict], day) -> int:
        """Grade a day the server missed from its end-of-day high/low/close
        (each pick carries ``actual``) and store it with source='replay'.
        The model only uses pre-open data, so this is a fair out-of-sample
        day; news tiers are not stored because tonight's headlines are
        hindsight. Exit is the official 3:30 close."""
        n = 0
        for p in picks:
            a = p.get("actual")
            if not a or p["symbol"] in self.picks:
                continue
            short = p["side"] == "short"
            worst = a["high"] if short else a["low"]
            stopped = (worst >= p["stop"]) if short else (worst <= p["stop"])
            exit_price = p["stop"] if stopped else a["close"]
            ret = signed(p["side"], p["entry"], exit_price)
            risk = abs(p["entry"] - p["stop"])
            rec = {**{k: v for k, v in p.items() if k not in ("actual", "news", "why")},
                   "source": "replay", "tier": "unknown", "news_verdict": None,
                   "date": str(day), "published_at": f"{day}T09:15:00+05:30",
                   "status": "stop" if stopped else "timeout",
                   "entry": p["entry"], "last": a["close"], "worst": worst, "best": a["low"] if short else a["high"],
                   "marks": {"open": p["entry"], "close": a["close"]},
                   "exit_price": exit_price, "exit_at": f"{day}T15:30:00+05:30",
                   "return_pct": round(ret * 100, 2), "r": round(ret * p["entry"] / risk, 2) if risk else 0.0}
            self.picks[p["symbol"]] = rec
            await self._save(rec)
            n += 1
        return n

    def today(self) -> list[dict]:
        rows = []
        for p in self.picks.values():
            risk = abs(p["entry"] - p["stop"])
            live_r = round(signed(p["side"], p["entry"], p["last"]) * p["entry"] / risk, 2) if risk else 0.0
            rows.append({**p, "live_r": p.get("r", live_r)})
        rows.sort(key=lambda x: (x["side"], -abs(x.get("exp_ret") or 0)))
        return rows

    async def history(self, days: int = 30) -> list[dict]:
        since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        if self.db_ok:
            try:
                rows = [d async for d in _coll().find({"date": {"$gte": since}}).sort("published_at", -1).limit(3000)]
                for r in rows:
                    r.pop("_id", None)
                return rows
            except PyMongoError as e:
                log.warning("tracker: history failed (%s)", e)
        return self.today()


def entry_study(rows: list[dict]) -> dict:
    """Average side-adjusted return to 3:15 PM, after costs, by entry time."""
    out = {}
    for key in ("open", "0915", "0920", "0930"):
        rets = [signed(r.get("side", "long"), r["marks"][key], r["marks"]["close"]) - COST
                for r in rows if r.get("source") != "replay"
                and r.get("marks", {}).get(key) and r.get("marks", {}).get("close")]
        out[key] = {"n": len(rets),
                    "mean_pct": round(statistics.mean(rets) * 100, 3) if rets else None,
                    "win_rate": round(sum(x > 0 for x in rets) / len(rets) * 100, 1) if rets else None}
    return out


def summarize(rows: list[dict]) -> dict:
    done = [r for r in rows if r.get("status") in ("target", "stop", "timeout")]
    wins = [r for r in done if (r.get("r") or 0) > 0]
    losses = [r for r in done if (r.get("r") or 0) <= 0]
    rs = [r.get("r") or 0 for r in done]
    by_side: dict[str, dict] = {}
    for r in done:
        s = by_side.setdefault(r.get("side", "long"), {"n": 0, "wins": 0, "ret": 0.0})
        s["n"] += 1
        s["wins"] += 1 if (r.get("r") or 0) > 0 else 0
        s["ret"] += r.get("return_pct") or 0
    for s in by_side.values():
        s["win_rate"] = round(s["wins"] / s["n"] * 100, 1)
        s["avg_return_pct"] = round(s["ret"] / s["n"], 3)
        s.pop("ret")
    by_news: dict[str, dict] = {}
    for r in done:
        v = r.get("tier") or "model_only"
        s = by_news.setdefault(v, {"n": 0, "wins": 0, "ret": 0.0})
        s["n"] += 1
        s["wins"] += 1 if (r.get("r") or 0) > 0 else 0
        s["ret"] += r.get("return_pct") or 0
    for s in by_news.values():
        s["win_rate"] = round(s["wins"] / s["n"] * 100, 1)
        s["avg_return_pct"] = round(s["ret"] / s["n"], 3)
        s.pop("ret")
    return {
        "by_news": by_news,
        "total": len(rows),
        "open": len([r for r in rows if r.get("status") == "open"]),
        "resolved": len(done),
        "targets": len([r for r in done if r["status"] == "target"]),
        "stops": len([r for r in done if r["status"] == "stop"]),
        "timeouts": len([r for r in done if r["status"] == "timeout"]),
        "win_rate": round(len(wins) / len(done) * 100, 1) if done else None,
        "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
        "avg_return_pct": round(statistics.mean(r.get("return_pct") or 0 for r in done), 3) if done else None,
        "avg_win_pct": round(statistics.mean(r["return_pct"] for r in wins), 2) if wins else None,
        "avg_loss_pct": round(statistics.mean(r["return_pct"] for r in losses), 2) if losses else None,
        "by_side": by_side,
        "entry_study": entry_study(rows),
    }
