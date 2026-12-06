"""
Data Sources
============
Thin, blocking HTTP clients for the public NSE website API and Yahoo Finance.
The engine calls them from worker threads (``asyncio.to_thread``).

NSE is the primary source: it is the exchange itself, so prices are as fresh
as any free feed gets. Yahoo is used only for Sensex, because BSE's API
rejects non-browser clients.

Timestamps
----------
NSE chart endpoints encode *IST wall-clock time* as if it were a UTC epoch.
Yahoo returns true UTC epochs. Both are normalised to aware IST datetimes
here so nothing downstream has to care.
"""

from __future__ import annotations

import csv
import io
import logging
import threading
import time
import zipfile
from datetime import date, datetime, timedelta, timezone

import requests

log = logging.getLogger("yashxtrade.live")

IST = timezone(timedelta(hours=5, minutes=30))

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def now_ist() -> datetime:
    return datetime.now(IST)


def _nse_ts(ms: int) -> datetime:
    """NSE chart epoch (IST wall clock stored as UTC) -> aware IST datetime."""
    return datetime.fromtimestamp(ms / 1000, timezone.utc).replace(tzinfo=IST)


class SourceError(RuntimeError):
    pass


# ══════════════════════════════════════════════════════════════════════
#  NSE
# ══════════════════════════════════════════════════════════════════════

class NSEClient:
    """Rate-limited client for nseindia.com's JSON endpoints.

    NSE sits behind Akamai and blocks clients that hammer it, so every call
    goes through one lock with a minimum gap, and a 401/403/429 response
    pauses all calls for a cool-down period instead of retrying blindly.
    """

    BASE = "https://www.nseindia.com/api"
    ARCHIVES = "https://nsearchives.nseindia.com"
    MIN_GAP = 0.25        # seconds between requests
    COOLDOWN = 45.0       # seconds to back off after being throttled

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": _UA,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.nseindia.com/",
        })
        self._lock = threading.Lock()
        self._last = 0.0
        self._blocked_until = 0.0

    # ── transport ─────────────────────────────────────────────────────
    def _get(self, url: str, timeout: float = 12.0) -> requests.Response:
        with self._lock:
            now = time.monotonic()
            if now < self._blocked_until:
                raise SourceError(
                    f"NSE throttled us; cooling down {self._blocked_until - now:.0f}s"
                )
            wait = self.MIN_GAP - (now - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
        try:
            r = self.session.get(url, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError):
            # NSE is often slow around the open; one patient retry.
            try:
                r = self.session.get(url, timeout=timeout * 2)
            except requests.RequestException as e:
                raise SourceError(f"NSE request failed: {e}") from e
        except requests.RequestException as e:
            raise SourceError(f"NSE request failed: {e}") from e
        if r.status_code in (401, 403, 429):
            self._blocked_until = time.monotonic() + self.COOLDOWN
            raise SourceError(f"NSE returned {r.status_code} for {url.split('?')[0]}")
        if not r.ok:
            raise SourceError(f"NSE returned {r.status_code} for {url.split('?')[0]}")
        return r

    def _json(self, path: str):
        r = self._get(f"{self.BASE}/{path}")
        try:
            return r.json()
        except ValueError as e:
            raise SourceError(f"NSE sent non-JSON for {path.split('?')[0]}") from e

    # ── market-wide ───────────────────────────────────────────────────
    def market_status(self) -> dict:
        """{'open': bool, 'status': 'Open'|'Close'|..., 'trade_date': str}"""
        d = self._json("marketStatus")
        cm = next((m for m in d.get("marketState", []) if m.get("market") == "Capital Market"), {})
        status = cm.get("marketStatus", "Unknown")
        gift = d.get("giftnifty") or {}
        fx = next((m for m in d.get("marketState", []) if m.get("market") == "currencyfuture"), {})
        return {
            "open": status.lower() == "open",
            "status": status,
            "message": cm.get("marketStatusMessage", ""),
            "trade_date": cm.get("tradeDate", ""),
            # GIFT Nifty trades overnight on NSE IX: the first read on how
            # world markets will hit the Indian open.
            "gift_nifty": {"last": gift.get("LASTPRICE"), "change": gift.get("DAYCHANGE"),
                           "pchange": gift.get("PERCHANGE"), "time": gift.get("TIMESTMP")} if gift else None,
            "usdinr": {"last": fx.get("last"), "time": fx.get("updated_time")} if fx.get("last") else None,
        }

    def stocks_traded(self) -> tuple[list[dict], str]:
        """Every security traded today, in one call (~3,700 rows).

        Rows: symbol, series, lastPrice, pchange, previousClose,
        totalTradedVolume (lakh shares), totalTradedValue (₹ crore).
        """
        d = self._json("live-analysis-stocksTraded")
        total = d.get("total", {})
        return total.get("data", []), d.get("timestamp", "")

    def all_indices(self) -> tuple[dict[str, dict], str]:
        d = self._json("allIndices")
        return {row["index"]: row for row in d.get("data", [])}, d.get("timestamp", "")

    def pre_open(self) -> tuple[list[dict], str]:
        d = self._json("market-data-pre-open?key=ALL")
        return [row.get("metadata", {}) for row in d.get("data", [])], d.get("timestamp", "")

    def announcements(self) -> list[dict]:
        d = self._json("corporate-announcements?index=equities")
        return d if isinstance(d, list) else []

    def surveillance(self) -> set[str]:
        """Symbols under ASM (short/long term) or GSM surveillance."""
        out: set[str] = set()
        asm = self._json("reportASM")
        for bucket in ("longterm", "shortterm"):
            for row in (asm.get(bucket) or {}).get("data", []):
                if row.get("symbol"):
                    out.add(row["symbol"])
        for row in self._json("reportGSM") or []:
            if row.get("symbol"):
                out.add(row["symbol"])
        return out

    # ── per-symbol ────────────────────────────────────────────────────
    def symbol_quote(self, symbol: str) -> dict:
        """Live quote incl. VWAP (``averagePrice``) and circuit band."""
        d = self._json(
            "NextApi/apiClient/GetQuoteApi?functionName=getSymbolData"
            f"&marketType=N&series=EQ&symbol={requests.utils.quote(symbol)}"
        )
        rows = d.get("equityResponse") or []
        if not rows:
            raise SourceError(f"No quote for {symbol}")
        q = rows[0]
        meta, trade, price = q.get("metaData", {}), q.get("tradeInfo", {}), q.get("priceInfo", {})
        book = q.get("orderBook") or {}
        lower = upper = None
        band = price.get("priceBand") or ""
        if "-" in band:
            try:
                lower, upper = (float(x) for x in band.split("-", 1))
            except ValueError:
                pass
        return {
            "symbol": symbol,
            "open": meta.get("open"),
            "high": meta.get("dayHigh"),
            "low": meta.get("dayLow"),
            "prev_close": meta.get("previousClose"),
            "vwap": meta.get("averagePrice"),
            "ltp": trade.get("lastPrice") or meta.get("closePrice"),
            "pchange": meta.get("pChange"),
            "volume": trade.get("totalTradedVolume"),
            "lower_circuit": lower,
            "upper_circuit": upper,
            "tick": price.get("tickSize"),
            "bid": book.get("buyPrice1") or None,
            "ask": book.get("sellPrice1") or None,
            "industry": (q.get("secInfo") or {}).get("basicIndustry"),
            "company": meta.get("companyName"),
            "updated": q.get("lastUpdateTime"),
        }

    def symbol_chart(self, symbol: str) -> list[tuple[datetime, float]]:
        """Today's 1-minute price points during normal market hours."""
        d = self._json(
            "NextApi/apiClient/GetQuoteApi?functionName=getSymbolChartData"
            f"&symbol={requests.utils.quote(symbol)}EQN&days=1D"
        )
        pts = d.get("grapthData") or []
        return [(_nse_ts(p[0]), float(p[1])) for p in pts if len(p) > 2 and p[2] == "NM"]

    def index_chart(self, index: str) -> list[tuple[datetime, float]]:
        """Today's 1-minute points for an NSE index, e.g. 'NIFTY 50'."""
        d = self._json(
            "NextApi/apiClient?functionName=getGraphChart"
            f"&&type={requests.utils.quote(index)}&flag=1D"
        )
        pts = (d.get("data") or {}).get("grapthData") or []
        return [(_nse_ts(p[0]), float(p[1])) for p in pts if len(p) > 2 and p[2] == "NM"]

    def option_chain(self, symbol: str = "NIFTY") -> dict:
        """Nearest-expiry option chain for an index."""
        info = self._json(f"option-chain-contract-info?symbol={symbol}")
        expiries = info.get("expiryDates") or []
        if not expiries:
            raise SourceError(f"No expiries for {symbol}")
        expiry = expiries[0]
        d = self._json(f"option-chain-v3?type=Indices&symbol={symbol}&expiry={expiry}")
        rec = d.get("records", {})
        return {
            "expiry": expiry,
            "expiries": expiries[:4],
            "underlying": rec.get("underlyingValue"),
            "timestamp": rec.get("timestamp"),
            "rows": rec.get("data", []),
        }

    # ── archives (end-of-day files) ───────────────────────────────────
    def bhavcopy(self, day: date) -> list[dict] | None:
        """Cash-market bhavcopy for *day*, or None if there was no session."""
        url = (f"{self.ARCHIVES}/content/cm/BhavCopy_NSE_CM_0_0_0_"
               f"{day:%Y%m%d}_F_0000.csv.zip")
        try:
            r = self._get(url, timeout=20)
        except SourceError as e:
            if "404" in str(e):
                return None
            raise
        z = zipfile.ZipFile(io.BytesIO(r.content))
        text = z.read(z.namelist()[0]).decode("utf-8", "replace")
        return list(csv.DictReader(io.StringIO(text)))

    def index_close(self, day: date) -> dict[str, dict] | None:
        url = f"{self.ARCHIVES}/content/indices/ind_close_all_{day:%d%m%Y}.csv"
        try:
            r = self._get(url)
        except SourceError as e:
            if "404" in str(e):
                return None
            raise
        rows = csv.DictReader(io.StringIO(r.text))
        return {row["Index Name"].strip(): row for row in rows}

    def lot_sizes(self) -> dict[str, int]:
        """Current-month F&O lot sizes keyed by symbol (NIFTY, BANKNIFTY…)."""
        r = self._get(f"{self.ARCHIVES}/content/fo/fo_mktlots.csv")
        out: dict[str, int] = {}
        reader = csv.reader(io.StringIO(r.text))
        next(reader, None)
        for row in reader:
            if len(row) < 3:
                continue
            sym, lot = row[1].strip(), row[2].strip()
            if sym and lot.isdigit():
                out[sym] = int(lot)
        return out


# ══════════════════════════════════════════════════════════════════════
#  Yahoo (Sensex only)
# ══════════════════════════════════════════════════════════════════════

class YahooClient:
    """Minimal Yahoo chart client. Yahoo rate-limits aggressively (429), so
    the engine calls this at most about once a minute."""

    HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
    COOLDOWN = 300.0   # back off this long after a 429

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": _UA})
        self._blocked_until = 0.0

    def chart(self, symbol: str, interval: str = "1m", rng: str = "1d") -> dict:
        if time.monotonic() < self._blocked_until:
            raise SourceError(f"Yahoo rate-limited us; retrying in "
                              f"{self._blocked_until - time.monotonic():.0f}s")
        last_err = ""
        for host in self.HOSTS:
            url = f"https://{host}/v8/finance/chart/{symbol}?interval={interval}&range={rng}"
            try:
                r = self.session.get(url, timeout=10)
            except requests.RequestException as e:
                last_err = str(e)
                continue
            if r.status_code == 429:
                last_err = "rate limited"
                continue
            if not r.ok:
                last_err = f"HTTP {r.status_code}"
                continue
            try:
                res = (r.json().get("chart") or {}).get("result") or []
            except (ValueError, AttributeError):
                last_err = "non-JSON response"
                continue
            if not res:
                last_err = "empty result"
                continue
            res = res[0]
            ts = res.get("timestamp") or []
            q = (res.get("indicators") or {}).get("quote", [{}])[0]
            def col(name: str, i: int):
                vals = q.get(name) or []
                return vals[i] if i < len(vals) else None

            bars = []
            for i, t in enumerate(ts):
                c = col("close", i)
                if c is None:
                    continue
                bars.append({
                    "t": datetime.fromtimestamp(t, timezone.utc).astimezone(IST),
                    "o": col("open", i) or c, "h": col("high", i) or c,
                    "l": col("low", i) or c, "c": c,
                })
            return {"meta": res.get("meta", {}), "bars": bars}
        if last_err == "rate limited":
            self._blocked_until = time.monotonic() + self.COOLDOWN
        raise SourceError(f"Yahoo {symbol}: {last_err}")
