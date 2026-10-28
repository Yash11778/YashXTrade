"""
Live Engine
===========
One background task that keeps a fresh picture of the market in memory and
notifies connected browsers whenever it changes.

Schedule while NSE is open (closed-market cadence in brackets):

    market status ........ 60 s
    full-market snapshot . 20 s   (10 min)   → ticker, breadth, pick grading
    index desk ........... 60 s   (15 min)
    announcements ........ 90 s   (15 min)
    quant model .......... 30 s from 9:00 (pre-open auction prices), picks
                           frozen and published at 9:15, then graded live
    daily history ........ once per session day (model inputs up to yesterday)

When the market is closed the model is run once on the last session as a
*replay* — using that day's real open — and its picks are graded against the
day's real close, so you can see how it actually did. Replays are never
published to the scorecard.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from datetime import date, datetime

from . import baseline as baseline_mod, news as news_mod
from .index_desk import analyze, parse_option_chain
from .quant_desk import PER_SIDE, build_pick, candidates
from .quant_scorer import QuantScorer
from .recorder import MinuteRecorder
from .sources import IST, NSEClient, SourceError, YahooClient, now_ist
from .tracker import Tracker, signed, summarize

log = logging.getLogger("yashxtrade.live")

TICKER = [
    "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN", "BHARTIARTL", "ITC",
    "LT", "AXISBANK", "KOTAKBANK", "HINDUNILVR", "BAJFINANCE", "MARUTI", "SUNPHARMA",
    "TMPV", "TATASTEEL", "NTPC", "POWERGRID", "ONGC", "COALINDIA", "WIPRO",
    "HCLTECH", "ADANIENT", "ADANIPORTS", "M&M", "TITAN", "ETERNAL", "JIOFIN", "BEL",
]


def _hm(t: datetime) -> int:
    return t.hour * 60 + t.minute


def _parse_trade_date(s: str) -> date | None:
    for fmt in ("%d-%b-%Y %H:%M", "%d-%b-%Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except (ValueError, AttributeError):
            continue
    return None


class LiveEngine:
    def __init__(self) -> None:
        self.nse = NSEClient()
        self.yahoo = YahooClient()
        self.tracker = Tracker()
        self.quant = QuantScorer()
        self.recorder = MinuteRecorder()

        self.market = {"open": False, "status": "Unknown", "message": "", "trade_date": ""}
        self.status_ok_at: float | None = None
        self.session_day: date | None = None
        self.prepared_day: date | None = None
        self.replayed_day: date | None = None
        self.surveillance: set[str] = set()
        self.lots: dict[str, int] = {}
        self.nifty_prev: dict | None = None

        self.rows: list[dict] = []
        self.prices: dict[str, float] = {}
        self.indices: dict[str, dict] = {}
        self.announcements: dict[str, list[dict]] = {}
        self.snapshot_at: datetime | None = None
        self.snapshot_ts = ""

        self.picks_state: dict = {"mode": "starting", "longs": [], "shorts": [], "note": "Loading the model…"}
        self.global_news: list[dict] = []
        self.global_news_at: datetime | None = None
        self.stock_news: dict[str, tuple[float, list[dict]]] = {}   # symbol -> (fetched, headlines)
        self.news_view: dict | None = None                           # Gemini read-out
        self._news_key: tuple = ()
        self.desk: dict = {}
        self.errors: dict[str, dict] = {}

        self.version = 0
        self._dirty = False
        self._event = asyncio.Event()
        self._last: dict[str, float] = {}
        self._task: asyncio.Task | None = None

    # ── lifecycle ─────────────────────────────────────────────────────
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="live-engine")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _bump(self) -> None:
        self.version += 1
        ev, self._event = self._event, asyncio.Event()
        ev.set()

    async def wait_for_change(self, seen: int, timeout: float) -> None:
        if self.version != seen:
            return
        ev = self._event
        try:
            await asyncio.wait_for(ev.wait(), timeout)
        except asyncio.TimeoutError:
            pass

    def _due(self, job: str, every: float) -> bool:
        now = time.monotonic()
        if now - self._last.get(job, -1e9) >= every:
            self._last[job] = now
            return True
        return False

    async def _job(self, name: str, coro) -> bool:
        self._dirty = True
        try:
            await coro
            self.errors.pop(name, None)
            return True
        except (SourceError, ValueError, KeyError, TypeError) as e:
            self.errors[name] = {"error": str(e)[:200], "at": now_ist().isoformat()}
            log.warning("live %s: %s", name, e)
        except Exception as e:  # never let one job kill the loop
            self.errors[name] = {"error": f"{type(e).__name__}: {e}"[:200], "at": now_ist().isoformat()}
            log.exception("live %s crashed", name)
        return False

    async def _loop(self) -> None:
        while True:
            await self._tick()
            await asyncio.sleep(5)

    def _status_stale(self) -> bool:
        """True when NSE's market-status call hasn't succeeded for 3 minutes."""
        return self.status_ok_at is None or time.monotonic() - self.status_ok_at > 180

    def _market_open(self, now: datetime) -> bool:
        """NSE says open — or NSE isn't answering and the clock says it's a
        weekday between 9:15 and 15:30 (holidays are caught by the pre-open
        data's date, which won't be today)."""
        if self.market["open"]:
            return True
        hm = _hm(now)
        return self._status_stale() and now.weekday() < 5 and 9 * 60 + 15 <= hm < 15 * 60 + 30

    def _in_session(self, now: datetime) -> bool:
        """Pre-open (9:00–9:15) or normal market hours today."""
        return self._market_open(now) or (now.weekday() < 5 and 9 * 60 <= _hm(now) < 9 * 60 + 15)

    async def _tick(self) -> None:
        if self._due("status", 60):
            await self._job("status", self._refresh_status())
        clock = now_ist()
        if clock.weekday() < 5 and 8 * 60 + 30 <= _hm(clock) < 9 * 60 + 15 and self.session_day != clock.date():
            # Don't wait for NSE to confirm the new day: load the model's
            # history from 8:30 so it's ready for the 9:00 auction.
            self.session_day = clock.date()
        if self.session_day and self.prepared_day != self.session_day and self._due("daily", 120):
            await self._job("daily", self._refresh_daily())

        now = now_ist()
        is_open = self._market_open(now)
        if self._due("snapshot", 20 if is_open else 600):
            await self._job("snapshot", self._refresh_snapshot())
        if self._due("desk", 60 if is_open else 900):
            await self._job("desk", self._refresh_desk())
        if self._due("announcements", 90 if is_open else 900):
            await self._job("announcements", self._refresh_announcements())
        in_session = self._in_session(now)
        if self._due("news", 300 if in_session else 1800):
            await self._job("news", self._refresh_global_news())
        if self._picks() and self._due("pick_news", 60):
            await self._job("pick_news", self._refresh_pick_news())

        after_close = self.session_day and (now.date() > self.session_day or _hm(now) >= 15 * 60 + 30)
        if (after_close and not self._in_session(now) and self.quant.ready() and self.quant.actual is None
                and self.prepared_day == self.session_day and self._due("reprepare", 1800)):
            self.prepared_day = None      # end-of-day file not out yet — reload later

        if self.quant.ready() and self.prepared_day == self.session_day:
            if self._in_session(now):
                if not self.tracker.picks and self._due("quant", 30):
                    await self._job("quant", self._quant_session(now))
            elif self.replayed_day != self.session_day:
                if await self._job("quant", self._quant_replay()):
                    self.replayed_day = self.session_day

        if self._dirty:
            self._dirty = False
            self._bump()

    # ── jobs ──────────────────────────────────────────────────────────
    async def _refresh_status(self) -> None:
        st = await asyncio.to_thread(self.nse.market_status)
        self.market = st
        self.status_ok_at = time.monotonic()
        now = now_ist()
        if self._in_session(now):
            day = now.date()
        else:
            day = _parse_trade_date(st["trade_date"]) or now.date()
        self.session_day = day

    async def _refresh_daily(self) -> None:
        day = self.session_day
        self.picks_state = {"mode": "starting", "longs": [], "shorts": [],
                            "note": "Loading daily history for the model (first run of the day can take a minute)…"}
        self._bump()
        await asyncio.to_thread(self.quant.prepare, self.nse, day)
        if not self.quant.ready():
            raise SourceError(self.quant.error or "model history not ready")
        try:
            self.surveillance = await asyncio.to_thread(self.nse.surveillance)
        except SourceError as e:
            log.warning("surveillance list: %s", e)
        try:
            self.lots = await asyncio.to_thread(self.nse.lot_sizes)
        except SourceError as e:
            log.warning("lot sizes: %s", e)
        self.nifty_prev = await asyncio.to_thread(baseline_mod.index_prev_day, self.nse, day, "Nifty 50")
        await self.tracker.load_day(day.isoformat())
        self.replayed_day = None
        self.prepared_day = day
        log.info("live: model ready for %s (%d under surveillance)", day, len(self.surveillance))

    async def _refresh_snapshot(self) -> None:
        rows, ts = await asyncio.to_thread(self.nse.stocks_traded)
        indices, _ = await asyncio.to_thread(self.nse.all_indices)
        self.rows, self.snapshot_ts, self.indices = rows, ts, indices
        self.snapshot_at = now_ist()
        self.prices = {r["symbol"]: r["lastPrice"] for r in rows if r.get("series") == "EQ"}
        if self._market_open(self.snapshot_at):
            try:
                if 9 * 60 + 15 <= _hm(self.snapshot_at) <= 15 * 60 + 30:
                    await asyncio.to_thread(self.recorder.record, self.snapshot_at, rows, indices)
            except OSError as e:
                log.warning("minute recorder: %s", e)
            await self.tracker.evaluate(self.prices, self.snapshot_at)
            if self.tracker.picks:
                self._live_view()

    async def _refresh_announcements(self) -> None:
        rows = await asyncio.to_thread(self.nse.announcements)
        today = self.session_day
        out: dict[str, list[dict]] = {}
        for a in rows:
            try:
                when = datetime.strptime(a.get("an_dt", ""), "%d-%b-%Y %H:%M:%S")
            except ValueError:
                continue
            if today and when.date() != today:
                continue
            out.setdefault(a.get("symbol"), []).append({
                "time": when.strftime("%H:%M"),
                "title": a.get("desc"),
                "text": (a.get("attchmntText") or "")[:240],
                "url": a.get("attchmntFile"),
            })
        self.announcements = out

    # ── news ──────────────────────────────────────────────────────────
    def _picks(self) -> list[dict]:
        return list(self.picks_state.get("longs") or []) + list(self.picks_state.get("shorts") or [])

    async def _refresh_global_news(self) -> None:
        self.global_news = await asyncio.to_thread(news_mod.global_headlines)
        self.global_news_at = now_ist()

    async def _refresh_pick_news(self) -> None:
        """Headlines for every current pick (cached 10 min), then one Gemini
        read-out whenever the set of picks or headlines changes (≤ every 10 min)."""
        picks = self._picks()
        now = time.monotonic()
        sem = asyncio.Semaphore(4)

        async def fetch(p):
            cached = self.stock_news.get(p["symbol"])
            if cached and now - cached[0] < 600:
                return
            async with sem:
                try:
                    heads = await asyncio.to_thread(news_mod.stock_headlines, p.get("company"), p["symbol"])
                except SourceError:
                    return
            self.stock_news[p["symbol"]] = (now, heads)

        await asyncio.gather(*(fetch(p) for p in picks))
        key = (tuple(sorted(p["symbol"] for p in picks)), int(now // 600))
        if key != self._news_key:
            enriched = [{**p, "headlines": self.stock_news.get(p["symbol"], (0, []))[1]} for p in picks]
            vix = (self.indices.get("INDIA VIX") or {}).get("last")
            gift = self.market.get("gift_nifty") or {}
            ctx = {"gift": f"{gift.get('last')} ({gift.get('pchange')}%)" if gift else None,
                   "usdinr": (self.market.get("usdinr") or {}).get("last"), "vix": vix}
            view = await asyncio.to_thread(news_mod.analyze, self.global_news, enriched, ctx)
            if view:
                self.news_view = view
                self._news_key = key

    def _with_news(self, p: dict) -> dict:
        v = ((self.news_view or {}).get("picks") or {}).get(p["symbol"]) or p.get("news_verdict")
        return {**p, "headlines": self.stock_news.get(p["symbol"], (0, []))[1],
                "news_verdict": v, "tier": news_mod.tier(v) if v else p.get("tier", "model_only")}

    def _replay_now(self) -> datetime:
        d = self.session_day or now_ist().date()
        return datetime(d.year, d.month, d.day, 15, 29, tzinfo=IST)

    # ── quant model ───────────────────────────────────────────────────
    async def _select(self, opens: dict[str, float], live: bool) -> dict:
        """Score every stock at its open and build up to 10 longs + 10 shorts."""
        scored = await asyncio.to_thread(self.quant.score, opens)
        if scored.empty:
            raise SourceError("no stocks could be scored (no opening prices?)")
        longs, shorts = candidates(scored, self.surveillance)
        syms = list(dict.fromkeys(list(longs.index) + list(shorts.index)))
        sem = asyncio.Semaphore(3)

        async def quote(sym):
            async with sem:
                try:
                    return sym, await asyncio.to_thread(self.nse.symbol_quote, sym)
                except SourceError:
                    return sym, None

        quotes = dict(await asyncio.gather(*(quote(s) for s in syms)))
        feats = self.quant.meta["features"]
        market_exp = float(scored["exp_ret"].mean())
        sigma_median = float(scored["sigma"].median())
        day = self.session_day
        rejected = Counter()
        out = {"long": [], "short": []}
        for side, frame in (("long", longs), ("short", shorts)):
            for sym, row in frame.iterrows():
                if len(out[side]) >= PER_SIDE:
                    break
                pick, why = build_pick(sym, row, side, quotes.get(sym), feats, day, live,
                                       self.quant.meta["calib"], market_exp, sigma_median)
                if pick:
                    pick["news"] = (self.announcements.get(sym) or [None])[0]
                    out[side].append(pick)
                else:
                    rejected[why] += 1
        return {
            "longs": out["long"], "shorts": out["short"], "rejected": dict(rejected),
            "universe": int(len(scored)),
            "positive_long": int((scored["exp_long"] > 0).sum()),
            "positive_short": int((scored["exp_short"] > 0).sum()),
            "market_exp_pct": round(market_exp * 100, 3),
        }

    async def _quant_session(self, now: datetime) -> None:
        """9:00–9:15: indicative picks from the auction; from 9:15: freeze + publish."""
        if self._market_open(now) and _hm(now) > 9 * 60 + 30:
            # Picks are entered at the open; publishing them later would put
            # untradable entries into the Scorecard. Tonight's end-of-day
            # grading (replay) covers the day instead.
            self.picks_state = {"mode": "missed", "longs": [], "shorts": [],
                                "note": ("The server wasn't running at 9:15, so there are no live picks today. "
                                         "They'll be graded from NSE's end-of-day file after the close.")}
            return
        rows, ts = await asyncio.to_thread(self.nse.pre_open)
        stamp = _parse_trade_date(ts.split(" ")[0]) if ts else None
        if stamp != now.date():
            self.picks_state = {"mode": "waiting", "longs": [], "shorts": [],
                                "note": "Waiting for today's pre-open auction (9:00–9:08)."}
            return
        opens = {m["symbol"]: float(m.get("iep") or m.get("lastPrice") or 0)
                 for m in rows if m.get("series") == "EQ"}
        opens = {k: v for k, v in opens.items() if v > 0}
        is_open = self._market_open(now)
        sel = await self._select(opens, live=is_open)
        if is_open:
            late = _hm(now) > 9 * 60 + 20
            for p in sel["longs"] + sel["shorts"]:
                await self.tracker.publish(self._with_news(p), now)
            self._live_view(late_note=late)
            return
        self.picks_state = {
            "mode": "auction", "generated_at": now.isoformat(), "auction_time": ts, **sel,
            "note": ("Indicative picks from the pre-open auction. Prices settle at ~9:08 and the list is frozen "
                     "at 9:15. The backtest entered at the opening auction price."),
        }

    def _live_view(self, late_note: bool = False) -> None:
        now = now_ist()
        out = {"long": [], "short": []}
        for p in self.tracker.today():
            ltp = self.prices.get(p["symbol"], p["last"])
            short = p["side"] == "short"
            exp_close = p["entry"] * (1 - p["exp_ret"] if short else 1 + p["exp_ret"])
            left = signed(p["side"], ltp, exp_close) - p["cost_pct"] / 100
            out[p["side"]].append({**p, "ltp": ltp, "edge_left_pct": round(left * 100, 3),
                                   "since_open_pct": round(signed(p["side"], p["entry"], ltp) * 100, 2)})
        note = "Picks frozen at 9:15. Grading runs until 3:15 PM."
        if late_note:
            note = "The server started after the open, so these were published late — entry prices are the open."
        if _hm(now) >= 15 * 60 + 15:
            note = "Session over for intraday — everything should be squared off."
        self.picks_state = {"mode": "live", "generated_at": now.isoformat(), "longs": out["long"],
                            "shorts": out["short"], "note": note}

    async def _quant_replay(self) -> None:
        """Market closed: run the model on the last session's real open and
        grade it against that day's real high/low/close."""
        actual = self.quant.actual
        if actual is None:
            self.picks_state = {"mode": "closed", "longs": [], "shorts": [],
                                "note": "Market closed. The last session's prices aren't published yet."}
            return
        opens = actual["O"].dropna().to_dict()
        sel = await self._select(opens, live=False)
        res = {"long": [], "short": []}
        for side in ("long", "short"):
            for p in sel[side + "s"]:
                s = p["symbol"]
                o, h, l, c = (float(actual[k].get(s, float("nan"))) for k in "OHLC")
                hit_s = (l <= p["stop"]) if side == "long" else (h >= p["stop"])
                exit_ = p["stop"] if hit_s else c
                ret = signed(side, p["entry"], exit_) - p["cost_pct"] / 100
                p["actual"] = {"open": o, "high": h, "low": l, "close": c, "net_pct": round(ret * 100, 2),
                               "outcome": "stop" if hit_s else "close"}
                res[side].append(ret)
        if not self.tracker.picks and self.tracker.day == self.session_day.isoformat():
            n = await self.tracker.record_replay(sel["longs"] + sel["shorts"], self.session_day)
            log.info("live: graded %d picks for %s from end-of-day data", n, self.session_day)
        mean = lambda xs: round(sum(xs) / len(xs) * 100, 3) if xs else None
        self.picks_state = {
            "mode": "replay", "generated_at": now_ist().isoformat(), **sel,
            "replay_day": self.session_day.isoformat(),
            "replay_result": {"long_avg_net_pct": mean(res["long"]), "short_avg_net_pct": mean(res["short"]),
                              "all_avg_net_pct": mean(res["long"] + res["short"]),
                              "note": "Open→close after estimated costs; the 3σ disaster stop is checked against the day's high/low."},
            "note": (f"Market closed. Replay of {self.session_day:%a %d %b}: what the model would have picked at "
                     "that day's open, and how each pick actually finished. Not for trading."),
        }

    async def _refresh_desk(self) -> None:
        live = self._market_open(now_ist())
        vix = (self.indices.get("INDIA VIX") or {}).get("last")
        desk: dict = {}

        n = self.indices.get("NIFTY 50")
        if n:
            pts = await asyncio.to_thread(self.nse.index_chart, "NIFTY 50")
            spot = {"last": n.get("last"), "change": n.get("variation"), "pchange": n.get("percentChange"),
                    "open": n.get("open"), "high": n.get("high"), "low": n.get("low"),
                    "updated": self.snapshot_ts}
            oc = None
            try:
                raw = await asyncio.to_thread(self.nse.option_chain, "NIFTY")
                oc = parse_option_chain(raw, n.get("last"), 50)
                self.errors.pop("option_chain", None)
            except SourceError as e:
                self.errors["option_chain"] = {"error": str(e)[:200], "at": now_ist().isoformat()}
            now = now_ist() if live else (pts[-1][0] if pts else self._replay_now())
            desk["nifty"] = analyze("Nifty 50", pts, spot, self.nifty_prev, now, step=50,
                                    oc=oc, lot=self.lots.get("NIFTY"), vix=vix, live=live)
            desk["nifty"]["data_age_s"] = round((now_ist() - pts[-1][0]).total_seconds()) if pts and live else None

        if self._due("sensex", 120 if live else 1800) or "sensex" not in self.desk:
            try:
                desk["sensex"] = await self._sensex(live, vix)
                self.errors.pop("sensex", None)
            except SourceError as e:
                self.errors["sensex"] = {"error": str(e)[:200], "at": now_ist().isoformat()}
                if "sensex" in self.desk:
                    desk["sensex"] = {**self.desk["sensex"], "stale": True}
        elif "sensex" in self.desk:
            desk["sensex"] = self.desk["sensex"]
        self.desk = desk

    async def _sensex(self, live: bool, vix: float | None) -> dict:
        """Sensex from one Yahoo call: 5 days of 1-minute bars gives both
        today's path and the previous session's high/low/close."""
        y = await asyncio.to_thread(self.yahoo.chart, "^BSESN", "1m", "5d")
        day = self.session_day or now_ist().date()
        bars = [b for b in y["bars"] if b["t"].date() == day]
        prior_days = sorted({b["t"].date() for b in y["bars"] if b["t"].date() < day})
        prev = None
        if prior_days:
            pb = [b for b in y["bars"] if b["t"].date() == prior_days[-1]]
            prev = {"date": prior_days[-1].isoformat(), "open": pb[0]["o"],
                    "high": max(b["h"] for b in pb), "low": min(b["l"] for b in pb), "close": pb[-1]["c"]}
        if not bars:
            raise SourceError("Yahoo has no Sensex bars for this session yet")
        last = bars[-1]["c"]
        prev_close = prev["close"] if prev else None
        spot = {"last": round(last, 2), "open": bars[0]["o"],
                "high": max(b["h"] for b in bars), "low": min(b["l"] for b in bars),
                "change": round(last - prev_close, 2) if prev_close else None,
                "pchange": round((last - prev_close) / prev_close * 100, 2) if prev_close else None,
                "updated": bars[-1]["t"].strftime("%d-%b-%Y %H:%M")}
        pts = [(b["t"], b["c"]) for b in bars]
        now = now_ist() if live else pts[-1][0]
        s = analyze("Sensex", pts, spot, prev, now, step=100, vix=vix, live=live)
        s["note"] = ("Sensex comes from Yahoo (BSE blocks free API access), so it can lag a little "
                     "and has no option chain here. Check the premium and lot size in Dhan.")
        s["data_age_s"] = round((now_ist() - bars[-1]["t"]).total_seconds()) if live else None
        return s

    # ── read-out ──────────────────────────────────────────────────────
    def snapshot(self) -> dict:
        now = now_ist()
        idx = self.indices
        pick = lambda name: ({"last": idx[name].get("last"), "pchange": idx[name].get("percentChange")}
                             if name in idx else None)
        bysym = {r["symbol"]: r for r in self.rows if r.get("series") == "EQ"}
        eq = list(bysym.values())
        return {
            "server_time": now.isoformat(),
            "market": {**self.market, "session_day": self.session_day.isoformat() if self.session_day else None},
            "data": {
                "snapshot_exchange_time": self.snapshot_ts,
                "snapshot_age_s": round((now - self.snapshot_at).total_seconds()) if self.snapshot_at else None,
                "model_ready": self.quant.ready(),
                "errors": self.errors,
            },
            "indices": {"nifty": pick("NIFTY 50"), "banknifty": pick("NIFTY BANK"), "vix": pick("INDIA VIX"),
                        "sensex": ({"last": self.desk["sensex"]["spot"], "pchange": self.desk["sensex"]["pchange"]}
                                   if self.desk.get("sensex") else None)},
            "breadth": {"advances": sum(1 for r in eq if (r.get("pchange") or 0) > 0),
                        "declines": sum(1 for r in eq if (r.get("pchange") or 0) < 0)},
            "ticker": [{"symbol": s, "ltp": bysym[s]["lastPrice"], "pchange": bysym[s]["pchange"]}
                       for s in TICKER if s in bysym],
            "picks": {**self.picks_state,
                      "longs": [self._with_news(p) for p in self.picks_state.get("longs") or []],
                      "shorts": [self._with_news(p) for p in self.picks_state.get("shorts") or []]},
            "news": {
                "global": self.global_news,
                "updated": self.global_news_at.isoformat() if self.global_news_at else None,
                "view": {k: v for k, v in (self.news_view or {}).items() if k != "picks"} or None,
                "gift_nifty": self.market.get("gift_nifty"),
                "usdinr": self.market.get("usdinr"),
            },
            "model": self.quant.info(),
            "desk": self.desk,
            "today": summarize(self.tracker.today()),
        }


engine = LiveEngine()
