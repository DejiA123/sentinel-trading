"""Binance Spot adapter (crypto, long only). Testnet and live.

Keys come from the environment: BINANCE_API_KEY and BINANCE_API_SECRET.
Testnet keys (testnet.binance.vision) cannot touch a real Binance account.
Spot accounts cannot short, so short signals are skipped.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import time
from decimal import Decimal
from urllib.parse import urlencode

import requests

from ..indicators import Bar
from .base import Account, Broker, BrokerError, Position

LIVE_URL = "https://api.binance.com"
TESTNET_URL = "https://testnet.binance.vision"
MARKET_DATA_URL = "https://data-api.binance.vision"  # real market prices, public, no key needed


def _floor_step(x: float, step: float) -> float:
    if step <= 0:
        return x
    return float(Decimal(str(math.floor(x / step + 1e-9))) * Decimal(str(step)))


class BinanceBroker(Broker):
    name = "binance"
    supports_short = False

    def __init__(self, symbols: list[str], live: bool = False, session: requests.Session | None = None,
                 key: str | None = None, secret: str | None = None):
        self.key = key or os.environ.get("BINANCE_API_KEY", "")
        self.secret = (secret or os.environ.get("BINANCE_API_SECRET", "")).encode()
        if not self.key or not self.secret:
            raise BrokerError("Set BINANCE_API_KEY and BINANCE_API_SECRET (see .env.example).")
        self.is_live = live
        self.base = LIVE_URL if live else TESTNET_URL
        self.s = session or requests.Session()
        self.s.headers.update({"X-MBX-APIKEY": self.key})
        self.symbols = symbols
        self._info: dict[str, dict] = {}

    def _req(self, method: str, path: str, params: dict | None = None, signed: bool = False):
        params = dict(params or {})
        for attempt in range(4):
            p = dict(params)
            if signed:
                p["timestamp"] = int(time.time() * 1000)
                p["recvWindow"] = 10000
                q = urlencode(p)
                q += "&signature=" + hmac.new(self.secret, q.encode(), hashlib.sha256).hexdigest()
            else:
                q = urlencode(p)
            r = self.s.request(method, f"{self.base}{path}?{q}", timeout=20)
            if r.status_code in (418, 429) or r.status_code >= 500:
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise BrokerError(f"Binance {method} {path} -> {r.status_code}: {r.text[:300]}")
            return r.json()
        raise BrokerError(f"Binance {method} {path} kept failing (rate limit or server error).")

    def info(self, symbol: str) -> dict:
        if symbol not in self._info:
            j = self._req("GET", "/api/v3/exchangeInfo", {"symbol": symbol})
            s = j["symbols"][0]
            f = {x["filterType"]: x for x in s["filters"]}
            self._info[symbol] = {
                "base": s["baseAsset"], "quote": s["quoteAsset"],
                "step": float(f["LOT_SIZE"]["stepSize"]), "min_qty": float(f["LOT_SIZE"]["minQty"]),
                "tick": float(f["PRICE_FILTER"]["tickSize"]),
                "min_notional": float((f.get("NOTIONAL") or f.get("MIN_NOTIONAL") or {}).get("minNotional", 5)),
            }
        return self._info[symbol]

    def daily_bars(self, symbol: str, limit: int = 300) -> list[Bar]:
        # Decisions always use real market prices. On the practice exchange only the orders are placed there,
        # because its own prices can drift away from the real market.
        params = urlencode({"symbol": symbol, "interval": "1d", "limit": min(1000, limit + 1)})
        r = self.s.request("GET", f"{MARKET_DATA_URL}/api/v3/klines?{params}", timeout=20)
        if r.status_code >= 400:
            raise BrokerError(f"Binance market data -> {r.status_code}: {r.text[:200]}")
        rows = r.json()
        now_ms = time.time() * 1000
        bars = [Bar(int(r[0] // 1000), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
                for r in rows if r[6] < now_ms]  # drop the bar still in progress
        return bars[-limit:]

    def _price(self, symbol: str) -> float:
        return float(self._req("GET", "/api/v3/ticker/price", {"symbol": symbol})["price"])

    def _balances(self) -> dict[str, float]:
        acct = self._req("GET", "/api/v3/account", signed=True)
        if not acct.get("canTrade", True):
            raise BrokerError("Binance reports this account cannot trade.")
        return {b["asset"]: float(b["free"]) + float(b["locked"]) for b in acct["balances"]}

    def account(self) -> Account:
        bal = self._balances()
        quotes = {self.info(s)["quote"] for s in self.symbols}
        if len(quotes) != 1:
            raise BrokerError("Use one quote currency for all Binance symbols (for example all ...USDT).")
        quote = quotes.pop()
        equity = bal.get(quote, 0.0)
        for s in self.symbols:
            q = bal.get(self.info(s)["base"], 0.0)
            if q > 0:
                equity += q * self._price(s)
        return Account(equity, 0.0, bal.get(quote, 0.0))  # last_equity 0: the bot keeps its own record

    def position(self, symbol: str) -> Position | None:
        inf = self.info(symbol)
        q = self._balances().get(inf["base"], 0.0)
        price = self._price(symbol) if q > 0 else 0.0
        if q < inf["min_qty"] or q * price < inf["min_notional"]:
            return None  # dust, not a position
        return Position(symbol, q, 0.0)  # Binance has no average entry; the bot tracks it

    def open_positions(self) -> list[Position]:
        return [p for p in (self.position(s) for s in self.symbols) if p]

    def round_qty(self, symbol: str, qty: float, price: float, side: int) -> float:
        inf = self.info(symbol)
        q = _floor_step(qty, inf["step"])
        return q if q >= inf["min_qty"] and q * price >= inf["min_notional"] else 0.0

    def _place_stop(self, symbol: str, qty: float, stop: float) -> None:
        inf = self.info(symbol)
        self._req("POST", "/api/v3/order", {
            "symbol": symbol, "side": "SELL", "type": "STOP_LOSS_LIMIT", "timeInForce": "GTC",
            "quantity": f"{_floor_step(qty, inf['step']):.8f}".rstrip("0").rstrip("."),
            "stopPrice": f"{_floor_step(stop, inf['tick']):.8f}".rstrip("0").rstrip("."),
            "price": f"{_floor_step(stop * 0.99, inf['tick']):.8f}".rstrip("0").rstrip("."),
        }, signed=True)

    def enter(self, symbol: str, side: int, qty: float, stop_price: float) -> str:
        if side < 0:
            raise BrokerError("Binance Spot cannot short.")
        o = self._req("POST", "/api/v3/order", {"symbol": symbol, "side": "BUY", "type": "MARKET",
                                                "quantity": f"{qty:.8f}".rstrip("0").rstrip(".")}, signed=True)
        held = self._balances().get(self.info(symbol)["base"], 0.0)  # after fees taken in the base asset
        self._place_stop(symbol, min(held, float(o.get("executedQty", qty))), stop_price)
        return str(o["orderId"])

    def _stops(self, symbol: str) -> list[dict]:
        return [o for o in self._req("GET", "/api/v3/openOrders", {"symbol": symbol}, signed=True)
                if o["type"] == "STOP_LOSS_LIMIT" and o["side"] == "SELL"]

    def has_pending_entry(self, symbol: str) -> bool:
        return False  # market orders on Binance fill immediately

    def has_open_stop(self, symbol: str) -> bool:
        return bool(self._stops(symbol))

    def set_stop(self, symbol: str, side: int, qty: float, stop_price: float) -> None:
        stops = self._stops(symbol)
        if stops and float(stops[0]["stopPrice"]) >= stop_price - 1e-12:
            return
        for o in stops:
            self._req("DELETE", "/api/v3/order", {"symbol": symbol, "orderId": o["orderId"]}, signed=True)
        held = self._balances().get(self.info(symbol)["base"], 0.0)
        self._place_stop(symbol, min(held, qty) if qty else held, stop_price)

    def close(self, symbol: str, qty: float | None = None) -> None:
        for o in self._stops(symbol):
            self._req("DELETE", "/api/v3/order", {"symbol": symbol, "orderId": o["orderId"]}, signed=True)
        held = self._balances().get(self.info(symbol)["base"], 0.0)
        q = _floor_step(min(held, qty) if qty else held, self.info(symbol)["step"])
        if q > 0:
            self._req("POST", "/api/v3/order", {"symbol": symbol, "side": "SELL", "type": "MARKET",
                                                "quantity": f"{q:.8f}".rstrip("0").rstrip(".")}, signed=True)
