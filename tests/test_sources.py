"""NSE and Yahoo clients with recorded-style fixtures; no network is touched."""

import io
import zipfile
from datetime import date

import pytest
import requests

from live import sources
from live.sources import IST, NSEClient, SourceError, YahooClient, _nse_ts


class Resp:
    def __init__(self, payload=None, status=200, text="", content=b""):
        self.payload, self.status_code, self.text, self.content = payload, status, text, content

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        if self.payload is None:
            raise ValueError("not json")
        return self.payload


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0
        self.headers = {}

    def get(self, url, timeout=None):
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def nse(monkeypatch):
    c = NSEClient()
    c.MIN_GAP = 0
    return c


def test_nse_timestamp_is_ist_wall_clock():
    # NSE sends 09:15 IST wall clock as if it were a UTC epoch
    t = _nse_ts(1_767_604_500_000)   # 2026-01-05 09:15:00 "UTC"
    assert (t.hour, t.minute) == (9, 15) and t.utcoffset() == IST.utcoffset(None)


def test_throttle_response_starts_cooldown(nse):
    nse.session = FakeSession(Resp({}, 429), Resp({}))
    with pytest.raises(SourceError, match="429"):
        nse._get("https://x/y?z=1")
    with pytest.raises(SourceError, match="cooling down"):
        nse._get("https://x/y")
    assert nse.session.calls == 1          # second call never left the machine


def test_timeout_is_retried_once_then_reported(nse):
    nse.session = FakeSession(requests.Timeout("slow"), Resp({"ok": 1}))
    assert nse._get("https://x").payload == {"ok": 1}
    nse.session = FakeSession(requests.Timeout("slow"), requests.Timeout("slower"))
    with pytest.raises(SourceError, match="failed"):
        nse._get("https://x")


def test_non_json_body_is_a_source_error(nse):
    nse.session = FakeSession(Resp(None))
    with pytest.raises(SourceError, match="non-JSON"):
        nse._json("marketStatus")


def test_market_status_parsing(nse):
    nse.session = FakeSession(Resp({
        "marketState": [
            {"market": "Capital Market", "marketStatus": "Open", "tradeDate": "05-Jan-2026"},
            {"market": "currencyfuture", "last": 90.1, "updated_time": "t"},
        ],
        "giftnifty": {"LASTPRICE": 25000, "DAYCHANGE": 10, "PERCHANGE": 0.04, "TIMESTMP": "x"},
    }))
    s = nse.market_status()
    assert s["open"] is True and s["trade_date"] == "05-Jan-2026"
    assert s["gift_nifty"]["last"] == 25000 and s["usdinr"]["last"] == 90.1


def test_market_status_missing_sections(nse):
    nse.session = FakeSession(Resp({}))
    s = nse.market_status()
    assert s["open"] is False and s["status"] == "Unknown"
    assert s["gift_nifty"] is None and s["usdinr"] is None


def test_symbol_quote_parses_circuit_band(nse):
    nse.session = FakeSession(Resp({"equityResponse": [{
        "metaData": {"open": 10, "dayHigh": 12, "dayLow": 9, "previousClose": 10, "averagePrice": 10.5,
                     "companyName": "Acme Ltd", "closePrice": 11},
        "tradeInfo": {"lastPrice": 0, "totalTradedVolume": 100},
        "priceInfo": {"priceBand": "8.00-12.00", "tickSize": 0.05},
        "secInfo": {"basicIndustry": "Paints"},
    }]}))
    q = nse.symbol_quote("ACME")
    assert (q["lower_circuit"], q["upper_circuit"]) == (8.0, 12.0)
    assert q["ltp"] == 11                       # falls back to close when last price is 0
    assert q["industry"] == "Paints" and q["bid"] is None


def test_symbol_quote_unknown_symbol(nse):
    nse.session = FakeSession(Resp({"equityResponse": []}))
    with pytest.raises(SourceError, match="No quote"):
        nse.symbol_quote("NOPE")


def test_chart_keeps_only_normal_market_points(nse):
    nse.session = FakeSession(Resp({"grapthData": [
        [1_767_604_500_000, 100.5, "NM"], [1_767_604_560_000, 101, "PO"], [1_767_604_620_000]]}))
    pts = nse.symbol_chart("ACME")
    assert len(pts) == 1 and pts[0][1] == 100.5


def test_option_chain_uses_nearest_expiry(nse):
    nse.session = FakeSession(
        Resp({"expiryDates": ["06-Jan-2026", "13-Jan-2026"]}),
        Resp({"records": {"underlyingValue": 25000, "timestamp": "t", "data": [{"strikePrice": 25000}]}}))
    oc = nse.option_chain("NIFTY")
    assert oc["expiry"] == "06-Jan-2026" and oc["underlying"] == 25000 and len(oc["rows"]) == 1


def test_option_chain_without_expiries(nse):
    nse.session = FakeSession(Resp({"expiryDates": []}))
    with pytest.raises(SourceError):
        nse.option_chain("NIFTY")


def test_lot_sizes_skip_header_and_bad_rows(nse):
    text = "UNDERLYING,SYMBOL,JAN-26\nNifty,NIFTY ,75\nShort,row\nBad,BANKNIFTY,n/a\nBank,BANKNIFTY,30\n"
    nse.session = FakeSession(Resp(text=text))
    assert nse.lot_sizes() == {"NIFTY": 75, "BANKNIFTY": 30}


def test_bhavcopy_reads_zip_and_returns_none_on_404(nse):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("b.csv", "TckrSymb,ClsPric\nAAA,10\nBBB,20\n")
    nse.session = FakeSession(Resp(content=buf.getvalue()))
    rows = nse.bhavcopy(date(2026, 1, 5))
    assert [r["TckrSymb"] for r in rows] == ["AAA", "BBB"]
    nse.session = FakeSession(Resp(status=404))
    assert nse.bhavcopy(date(2026, 1, 3)) is None


def yahoo_payload():
    return {"chart": {"result": [{
        "meta": {"symbol": "^BSESN"}, "timestamp": [1_767_588_300, 1_767_588_360],
        "indicators": {"quote": [{"open": [1, None], "high": [2, 2], "low": [1, 1], "close": [1.5, None]}]}}]}}


def test_yahoo_chart_skips_bars_without_close():
    y = YahooClient()
    y.session = FakeSession(Resp(yahoo_payload()))
    out = y.chart("^BSESN")
    assert len(out["bars"]) == 1 and out["bars"][0]["c"] == 1.5
    assert out["bars"][0]["t"].utcoffset() == IST.utcoffset(None)


def test_yahoo_non_json_tries_next_host_then_errors():
    y = YahooClient()
    y.session = FakeSession(Resp(None), Resp(None))
    with pytest.raises(SourceError, match="non-JSON"):
        y.chart("^BSESN")
    assert y.session.calls == 2


def test_yahoo_429_sets_cooldown():
    y = YahooClient()
    y.session = FakeSession(Resp({}, 429), Resp({}, 429))
    with pytest.raises(SourceError):
        y.chart("^BSESN")
    with pytest.raises(SourceError, match="rate-limited"):
        y.chart("^BSESN")


def test_market_wide_endpoints_unwrap_nse_payloads(nse):
    nse.session = FakeSession(
        Resp({"total": {"data": [{"symbol": "AAA"}]}, "timestamp": "t1"}),
        Resp({"data": [{"index": "NIFTY 50", "last": 1}, {"index": "NIFTY BANK", "last": 2}], "timestamp": "t2"}),
        Resp({"data": [{"metadata": {"symbol": "AAA"}}, {}], "timestamp": "t3"}),
    )
    assert nse.stocks_traded() == ([{"symbol": "AAA"}], "t1")
    idx, ts = nse.all_indices()
    assert set(idx) == {"NIFTY 50", "NIFTY BANK"} and ts == "t2"
    assert nse.pre_open() == ([{"symbol": "AAA"}, {}], "t3")


def test_market_wide_endpoints_tolerate_empty_payloads(nse):
    nse.session = FakeSession(Resp({}), Resp({}), Resp({}))
    assert nse.stocks_traded() == ([], "")
    assert nse.all_indices() == ({}, "")
    assert nse.pre_open() == ([], "")


def test_announcements_ignore_unexpected_shapes(nse):
    nse.session = FakeSession(Resp([{"symbol": "AAA"}]), Resp({"error": "x"}))
    assert nse.announcements() == [{"symbol": "AAA"}]
    assert nse.announcements() == []


def test_surveillance_merges_asm_and_gsm_lists(nse):
    nse.session = FakeSession(
        Resp({"longterm": {"data": [{"symbol": "AAA"}, {}]}, "shortterm": {"data": [{"symbol": "BBB"}]}}),
        Resp([{"symbol": "CCC"}, {"symbol": ""}]),
    )
    assert nse.surveillance() == {"AAA", "BBB", "CCC"}


def test_surveillance_handles_null_buckets(nse):
    nse.session = FakeSession(Resp({"longterm": None}), Resp(None))
    # a non-JSON GSM reply is an error, not a silently empty list
    with pytest.raises(SourceError, match="non-JSON"):
        nse.surveillance()


def test_index_close_keys_rows_by_trimmed_name_and_none_on_404(nse):
    text = "Index Name,Closing Index Value\nNifty 50 ,26000\nNifty Bank,59000\n"
    nse.session = FakeSession(Resp(text=text))
    rows = nse.index_close(date(2026, 1, 5))
    assert rows["Nifty 50"]["Closing Index Value"] == "26000"
    nse.session = FakeSession(Resp(status=404))
    assert nse.index_close(date(2026, 1, 3)) is None


def test_index_close_other_errors_are_raised(nse):
    nse.session = FakeSession(Resp(status=500))
    with pytest.raises(SourceError, match="500"):
        nse.index_close(date(2026, 1, 5))


def test_yahoo_http_error_and_empty_result_fall_through_hosts():
    y = YahooClient()
    y.session = FakeSession(Resp({}, 500), Resp({"chart": {"result": None}}))
    with pytest.raises(SourceError, match="empty result"):
        y.chart("^BSESN")
    assert y.session.calls == 2 and y._blocked_until == 0.0   # no cooldown for non-429 failures


def test_yahoo_second_host_can_rescue_a_failed_first_host():
    y = YahooClient()
    y.session = FakeSession(requests.ConnectionError("boom"), Resp(yahoo_payload()))
    assert len(y.chart("^BSESN")["bars"]) == 1


def test_symbol_quote_ignores_a_malformed_price_band(nse):
    nse.session = FakeSession(Resp({"equityResponse": [{
        "metaData": {}, "tradeInfo": {}, "priceInfo": {"priceBand": "No Band"}}]}))
    q = nse.symbol_quote("ACME")
    assert q["lower_circuit"] is None and q["upper_circuit"] is None
    nse.session = FakeSession(Resp({"equityResponse": [{
        "metaData": {}, "tradeInfo": {}, "priceInfo": {"priceBand": "a-b"}}]}))
    assert nse.symbol_quote("ACME")["upper_circuit"] is None


def test_symbol_quote_reads_best_bid_and_ask_from_the_order_book(nse):
    nse.session = FakeSession(Resp({"equityResponse": [{
        "metaData": {}, "tradeInfo": {}, "priceInfo": {},
        "orderBook": {"buyPrice1": 99.9, "sellPrice1": 100.1}}]}))
    q = nse.symbol_quote("ACME")
    assert (q["bid"], q["ask"]) == (99.9, 100.1)


def test_index_chart_keeps_only_normal_market_points(nse):
    nse.session = FakeSession(Resp({"data": {"grapthData": [
        [1_767_604_500_000, 24000.5, "NM"], [1_767_604_560_000, 24001, "PO"], [1_767_604_620_000]]}}))
    pts = nse.index_chart("NIFTY 50")
    assert [p[1] for p in pts] == [24000.5]


def test_index_chart_with_no_data_is_empty(nse):
    nse.session = FakeSession(Resp({"data": None}))
    assert nse.index_chart("NIFTY 50") == []


def test_other_request_errors_become_source_errors_without_retry(nse):
    nse.session = FakeSession(requests.exceptions.InvalidURL("bad url"))
    with pytest.raises(SourceError, match="NSE request failed"):
        nse.market_status()
    assert nse.session.calls == 1


def test_a_failed_retry_is_reported_as_a_source_error(nse):
    nse.session = FakeSession(requests.Timeout("slow"), requests.ConnectionError("reset"))
    with pytest.raises(SourceError, match="NSE request failed"):
        nse.market_status()
    assert nse.session.calls == 2


def test_requests_are_spaced_by_the_minimum_gap(nse, monkeypatch):
    sleeps = []
    monkeypatch.setattr(sources.time, "sleep", sleeps.append)
    nse.MIN_GAP = 5.0
    nse.session = FakeSession(Resp({}), Resp({}))
    nse._get("https://x/a")
    nse._get("https://x/b")
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 5.0


def test_bhavcopy_reraises_non_404_errors(nse):
    nse.session = FakeSession(Resp({}, 500))
    with pytest.raises(SourceError, match="500"):
        nse.bhavcopy(date(2026, 1, 5))
