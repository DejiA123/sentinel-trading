"""Offline practice broker. Replays historical or simulated bars one day at a time.

Market orders fill at the next bar's open; stops trigger intrabar (a gap through the
stop fills at the open). Costs match the backtest. No network, no real money.
"""
from __future__ import annotations

from ..indicators import Bar
from .base import Account, Broker, BrokerError, Position


class SimBroker(Broker):
    name = "sim"
    supports_short = True
    is_live = False

    def __init__(self, data: dict[str, list[Bar]], start_index: int, capital: float = 10_000, cost_pct: float = 0.10):
        self.data = data
        self.i = start_index
        self.cash = capital
        self.cost = cost_pct / 100
        self.pos: dict[str, dict] = {}       # symbol -> {qty, entry, stop}
        self.pending: dict[str, dict] = {}   # symbol -> {"enter": (side, qty, stop)} or {"exit": True}
        self.fills: list[dict] = []
        self._last_equity = capital

    def _bar(self, symbol: str, i: int | None = None) -> Bar:
        return self.data[symbol][self.i if i is None else i]

    def _equity(self) -> float:
        return self.cash + sum(p["qty"] * (self._bar(s).c - p["entry"]) for s, p in self.pos.items())

    def daily_bars(self, symbol: str, limit: int = 300) -> list[Bar]:
        return self.data[symbol][max(0, self.i + 1 - limit): self.i + 1]

    def account(self) -> Account:
        return Account(self._equity(), self._last_equity, self.cash)

    def position(self, symbol: str) -> Position | None:
        p = self.pos.get(symbol)
        return Position(symbol, p["qty"], p["entry"]) if p else None

    def open_positions(self) -> list[Position]:
        return [Position(s, p["qty"], p["entry"]) for s, p in self.pos.items()]

    def round_qty(self, symbol: str, qty: float, price: float, side: int) -> float:
        return round(qty, 6)

    def enter(self, symbol: str, side: int, qty: float, stop_price: float) -> str:
        if symbol in self.pos or symbol in self.pending:
            raise BrokerError(f"{symbol} already has a position or order.")
        self.pending[symbol] = {"enter": (side, qty, stop_price)}
        return f"sim-{symbol}-{self.i}"

    def has_pending_entry(self, symbol: str) -> bool:
        return "enter" in self.pending.get(symbol, {})

    def set_stop(self, symbol: str, side: int, qty: float, stop_price: float) -> None:
        if symbol in self.pos:
            self.pos[symbol]["stop"] = stop_price

    def has_open_stop(self, symbol: str) -> bool:
        return symbol in self.pos

    def close(self, symbol: str, qty: float | None = None) -> None:
        if symbol in self.pos:
            self.pending[symbol] = {"exit": True}

    def _fill_exit(self, symbol: str, px: float, why: str) -> None:
        p = self.pos.pop(symbol)
        self.cash += p["qty"] * (px - p["entry"]) - abs(p["qty"]) * px * self.cost
        self.fills.append({"symbol": symbol, "t": self._bar(symbol).t, "price": px, "why": why})

    def advance(self) -> bool:
        """Move to the next day. Returns False when the data runs out."""
        if self.i + 1 >= min(len(b) for b in self.data.values()):
            return False
        self._last_equity = self._equity()
        self.i += 1
        for symbol, order in list(self.pending.items()):
            bar = self._bar(symbol)
            if "exit" in order and symbol in self.pos:
                self._fill_exit(symbol, bar.o, "exit")
            elif "enter" in order:
                side, qty, stop = order["enter"]
                self.cash -= qty * bar.o * self.cost
                self.pos[symbol] = {"qty": side * qty, "entry": bar.o, "stop": stop}
                self.fills.append({"symbol": symbol, "t": bar.t, "price": bar.o, "why": "entry"})
        self.pending.clear()
        for symbol, p in list(self.pos.items()):
            bar = self._bar(symbol)
            if p["qty"] > 0 and bar.l <= p["stop"]:
                self._fill_exit(symbol, min(bar.o, p["stop"]), "stop")
            elif p["qty"] < 0 and bar.h >= p["stop"]:
                self._fill_exit(symbol, max(bar.o, p["stop"]), "stop")
        return True
