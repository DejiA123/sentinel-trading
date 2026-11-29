"""Alpaca adapter (US stocks/ETFs and crypto). Paper and live accounts.

Keys come from the environment: ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY.
Paper keys only work against the paper endpoint, so practice keys can never move real money.
"""
from __future__ import annotations

import math
import os
import time
from datetime import datetime, timedelta, timezone

import requests

from ..indicators import Bar
from .base import Account, Broker, BrokerError, Position

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"


def _is_crypto(symbol: str) -> bool:
    return "/" in symbol


def _ts(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


class AlpacaBroker(Broker):
    name = "alpaca"
    supports_short = True  # stocks only; crypto shorts are rejected in enter()

    def __init__(self, live: bool = False, session: requests.Session | None = None,
                 key: str | None = None, secret: str | None = None, stock_feed: str = "iex"):
        key = key or os.environ.get("ALPACA_API_KEY_ID", "")
        secret = secret or os.environ.get("ALPACA_API_SECRET_KEY", "")
        if not key or not secret:
            raise BrokerError("Set ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY (see .env.example).")
        self.is_live = live
        self.base = LIVE_URL if live else PAPER_URL
        self.feed = stock_feed
        self.s = session or requests.Session()
        self.s.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    # ---- HTTP ----
    def _req(self, method: str, url: str, ok404: bool = False, **kw):
        for attempt in range(4):
            r = self.s.request(method, url, timeout=20, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(1.5 * (attempt + 1))
                continue
            if ok404 and r.status_code == 404:
                return None
            if r.status_code >= 400:
                raise BrokerError(f"Alpaca {method} {url.split('.markets')[-1]} -> {r.status_code}: {r.text[:300]}")
            return r.json() if r.content else {}
        raise BrokerError(f"Alpaca {method} {url} kept failing (rate limit or server error).")

    def _api(self, method: str, path: str, **kw):
        return self._req(method, self.base + path, **kw)

    # ---- Data ----
    def daily_bars(self, symbol: str, limit: int = 300) -> list[Bar]:
        start = (datetime.now(timezone.utc) - timedelta(days=int(limit * 1.6) + 10)).strftime("%Y-%m-%dT00:00:00Z")
        out: list[Bar] = []
        token = None
        while True:
            if _is_crypto(symbol):
                params = {"symbols": symbol, "timeframe": "1Day", "start": start, "limit": 1000}
                if token:
                    params["page_token"] = token
                j = self._req("GET", f"{DATA_URL}/v1beta3/crypto/us/bars", params=params)
                rows = (j.get("bars") or {}).get(symbol, [])
            else:
                params = {"timeframe": "1Day", "start": start, "limit": 1000, "adjustment": "all", "feed": self.feed}
                if token:
                    params["page_token"] = token
                j = self._req("GET", f"{DATA_URL}/v2/stocks/{symbol}/bars", params=params)
                rows = j.get("bars") or []
            out += [Bar(_ts(x["t"]), float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"]), float(x.get("v", 0))) for x in rows]
            token = j.get("next_page_token")
            if not token:
                break
        out.sort(key=lambda b: b.t)
        out = self._drop_incomplete(symbol, out)
        return out[-limit:]

    def _drop_incomplete(self, symbol: str, bars: list[Bar]) -> list[Bar]:
        if not bars:
            return bars
        if _is_crypto(symbol):
            now = time.time()
            return [b for b in bars if b.t + 86400 <= now]
        clock = self._api("GET", "/v2/clock")
        if clock.get("is_open"):
            today_et = clock["timestamp"][:10]
            last_day = datetime.fromtimestamp(bars[-1].t + 12 * 3600, timezone.utc).strftime("%Y-%m-%d")
            if last_day == today_et:
                return bars[:-1]
        return bars

    # ---- Account ----
    def account(self) -> Account:
        a = self._api("GET", "/v2/account")
        if a.get("trading_blocked") or a.get("account_blocked"):
            raise BrokerError("Alpaca reports this account is blocked from trading.")
        return Account(float(a["equity"]), float(a.get("last_equity") or 0), float(a["cash"]))

    def _pos(self, p: dict) -> Position:
        q = abs(float(p["qty"]))
        return Position(p["symbol"], q if p.get("side", "long") == "long" else -q, float(p["avg_entry_price"]))

    def position(self, symbol: str) -> Position | None:
        p = self._api("GET", f"/v2/positions/{symbol.replace('/', '')}", ok404=True)
        return self._pos(p) if p else None

    def open_positions(self) -> list[Position]:
        return [self._pos(p) for p in self._api("GET", "/v2/positions")]

    # ---- Orders ----
    def round_qty(self, symbol: str, qty: float, price: float, side: int) -> float:
        if _is_crypto(symbol):
            q = math.floor(qty * 1e6) / 1e6
            return q if q * price >= 10 else 0.0
        return float(math.floor(qty))  # whole shares: required for shorts and attached stop orders

    def _stop_body(self, symbol: str, side: int, qty: float, stop: float) -> dict:
        exit_side = "sell" if side > 0 else "buy"
        if _is_crypto(symbol):
            limit = stop * (0.99 if side > 0 else 1.01)  # crypto has no plain stop orders
            return {"symbol": symbol, "qty": f"{qty:.6f}", "side": exit_side, "type": "stop_limit",
                    "stop_price": f"{stop:.2f}", "limit_price": f"{limit:.2f}", "time_in_force": "gtc"}
        return {"symbol": symbol, "qty": str(int(qty)), "side": exit_side, "type": "stop",
                "stop_price": f"{stop:.2f}", "time_in_force": "gtc"}

    def enter(self, symbol: str, side: int, qty: float, stop_price: float) -> str:
        if _is_crypto(symbol):
            if side < 0:
                raise BrokerError("Alpaca does not allow shorting crypto.")
            o = self._api("POST", "/v2/orders", json={"symbol": symbol, "qty": f"{qty:.6f}", "side": "buy",
                                                      "type": "market", "time_in_force": "gtc"})
            filled = self._wait_fill(o["id"])
            self._api("POST", "/v2/orders", json=self._stop_body(symbol, 1, filled, stop_price))
            return o["id"]
        # Stocks: market order (queues for the next open if sent after the close) with an attached stop.
        o = self._api("POST", "/v2/orders", json={
            "symbol": symbol, "qty": str(int(qty)), "side": "buy" if side > 0 else "sell", "type": "market",
            "time_in_force": "day", "order_class": "oto", "stop_loss": {"stop_price": f"{stop_price:.2f}"}})
        return o["id"]

    def _wait_fill(self, order_id: str, timeout: float = 30) -> float:
        end = time.time() + timeout
        while time.time() < end:
            o = self._api("GET", f"/v2/orders/{order_id}")
            if o["status"] == "filled":
                return float(o["filled_qty"])
            if o["status"] in ("canceled", "expired", "rejected"):
                raise BrokerError(f"Entry order {order_id} was {o['status']}.")
            time.sleep(1)
        raise BrokerError(f"Entry order {order_id} not filled after {timeout}s; place the stop manually.")

    def _open_stops(self, symbol: str) -> list[dict]:
        orders = self._api("GET", "/v2/orders", params={"status": "open", "symbols": symbol, "nested": "true", "limit": 500})
        flat = []
        for o in orders:
            flat.append(o)
            flat += o.get("legs") or []
        want = symbol.replace("/", "")
        return [o for o in flat if o.get("type") in ("stop", "stop_limit") and o.get("symbol", "").replace("/", "") == want
                and o.get("status") in ("new", "accepted", "held", "pending_new", "partially_filled", "pending_replace")]

    def has_pending_entry(self, symbol: str) -> bool:
        orders = self._api("GET", "/v2/orders", params={"status": "open", "symbols": symbol, "limit": 500})
        return any(o.get("type") == "market" for o in orders)

    def set_stop(self, symbol: str, side: int, qty: float, stop_price: float) -> None:
        stops = self._open_stops(symbol)
        body = self._stop_body(symbol, side, abs(qty), stop_price)
        if not stops:
            self._api("POST", "/v2/orders", json=body)
            return
        o = stops[0]
        cur = float(o.get("stop_price") or 0)
        if (side > 0 and stop_price > cur + 1e-9) or (side < 0 and stop_price < cur - 1e-9):
            patch = {"stop_price": body["stop_price"]}
            if "limit_price" in body:
                patch["limit_price"] = body["limit_price"]
            self._api("PATCH", f"/v2/orders/{o['id']}", json=patch)

    def has_open_stop(self, symbol: str) -> bool:
        return bool(self._open_stops(symbol))

    def close(self, symbol: str, qty: float | None = None) -> None:
        for o in self._open_stops(symbol):
            self._api("DELETE", f"/v2/orders/{o['id']}", ok404=True)
        params = {"qty": f"{qty:.6f}" if _is_crypto(symbol) else str(int(qty))} if qty else None
        self._api("DELETE", f"/v2/positions/{symbol.replace('/', '')}", ok404=True, params=params)
