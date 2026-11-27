import time
from datetime import datetime, timezone

import pytest

from sentinel.brokers.alpaca import AlpacaBroker
from sentinel.brokers.binance import BinanceBroker, _floor_step


class FakeResp:
    def __init__(self, status=200, data=None):
        self.status_code, self._d = status, data
        self.content = b"x" if data is not None else b""
        self.text = str(data)

    def json(self):
        return self._d


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls, self.headers = routes, [], {}

    def request(self, method, url, timeout=None, **kw):
        self.calls.append((method, url, kw))
        for (m, frag), fn in self.routes.items():
            if m == method and frag in url:
                return fn(url, kw) if callable(fn) else fn
        return FakeResp(404, {"message": "not found"})


def test_alpaca_stock_entry_is_whole_shares_with_attached_stop():
    s = FakeSession({("POST", "/v2/orders"): FakeResp(200, {"id": "o1"})})
    br = AlpacaBroker(session=s, key="k", secret="s")
    assert br.base.startswith("https://paper-api")
    assert br.round_qty("SPY", 12.9, 500, 1) == 12
    br.enter("SPY", 1, 12, 480.123)
    body = s.calls[-1][2]["json"]
    assert body["qty"] == "12" and body["order_class"] == "oto" and body["stop_loss"]["stop_price"] == "480.12"


def test_alpaca_drops_todays_bar_while_market_open():
    bars = [{"t": f"2026-11-{d:02d}T05:00:00Z", "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10} for d in range(2, 28)]
    s = FakeSession({
        ("GET", "/v2/stocks/SPY/bars"): FakeResp(200, {"bars": bars, "next_page_token": None}),
        ("GET", "/v2/clock"): FakeResp(200, {"is_open": True, "timestamp": "2026-11-27T11:00:00-05:00"}),
    })
    out = AlpacaBroker(session=s, key="k", secret="s").daily_bars("SPY", 300)
    assert datetime.fromtimestamp(out[-1].t, timezone.utc).day == 26


def test_alpaca_trailing_stop_only_moves_up_for_longs():
    stop_order = {"id": "s1", "type": "stop", "symbol": "SPY", "status": "new", "stop_price": "100.00", "legs": None}
    s = FakeSession({("GET", "/v2/orders"): FakeResp(200, [stop_order]), ("PATCH", "/v2/orders/s1"): FakeResp(200, {})})
    br = AlpacaBroker(session=s, key="k", secret="s")
    br.set_stop("SPY", 1, 10, 99.0)
    assert not any(c[0] == "PATCH" for c in s.calls)
    br.set_stop("SPY", 1, 10, 101.5)
    assert s.calls[-1][0] == "PATCH" and s.calls[-1][2]["json"]["stop_price"] == "101.50"


def test_binance_rounding_and_testnet_default():
    assert _floor_step(0.123456789, 0.0001) == pytest.approx(0.1234)
    s = FakeSession({})
    br = BinanceBroker(["BTCUSDT"], session=s, key="k", secret="s")
    assert br.base == "https://testnet.binance.vision" and not br.supports_short
    br._info["BTCUSDT"] = {"base": "BTC", "quote": "USDT", "step": 0.00001, "min_qty": 0.00001, "tick": 0.01, "min_notional": 5}
    assert br.round_qty("BTCUSDT", 0.0123456, 60000, 1) == pytest.approx(0.01234)
    assert br.round_qty("BTCUSDT", 0.00005, 60000, 1) == 0.0  # below $5 minimum notional


def test_binance_drops_unfinished_kline():
    now = int(time.time() * 1000)
    rows = [[now - 86400000 * (k + 1), "1", "2", "0.5", "1.5", "10", now - 86400000 * k - 1] for k in range(5, 0, -1)]
    rows.append([now - 3600000, "1", "2", "0.5", "1.5", "10", now + 3600000])
    s = FakeSession({("GET", "/api/v3/klines"): FakeResp(200, rows)})
    out = BinanceBroker(["BTCUSDT"], session=s, key="k", secret="s").daily_bars("BTCUSDT", 300)
    assert len(out) == 5
