"""Broker interface. Every broker adapter implements these methods."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..indicators import Bar


class BrokerError(RuntimeError):
    pass


@dataclass
class Account:
    equity: float
    last_equity: float   # equity at the previous daily close
    cash: float


@dataclass
class Position:
    symbol: str
    qty: float           # positive = long, negative = short
    avg_entry: float

    @property
    def side(self) -> int:
        return 1 if self.qty > 0 else -1


class Broker(ABC):
    name = "base"
    supports_short = False
    is_live = False      # True only when orders move real money

    @abstractmethod
    def daily_bars(self, symbol: str, limit: int = 300) -> list[Bar]:
        """Completed daily bars, oldest first. Must not include a bar still in progress."""

    @abstractmethod
    def account(self) -> Account: ...

    @abstractmethod
    def position(self, symbol: str) -> Position | None: ...

    @abstractmethod
    def open_positions(self) -> list[Position]: ...

    @abstractmethod
    def round_qty(self, symbol: str, qty: float, price: float, side: int) -> float:
        """Round an order size to what the broker accepts (lot size, fractional rules)."""

    @abstractmethod
    def enter(self, symbol: str, side: int, qty: float, stop_price: float) -> str:
        """Market order to open a position plus a resting protective stop. Returns an order id."""

    @abstractmethod
    def set_stop(self, symbol: str, side: int, qty: float, stop_price: float) -> None:
        """Create or move the resting protective stop for an open position."""

    @abstractmethod
    def has_pending_entry(self, symbol: str) -> bool:
        """True if an entry order for the symbol was sent but has not filled yet."""

    @abstractmethod
    def has_open_stop(self, symbol: str) -> bool:
        """True if the bot's protective stop for the symbol is still resting at the broker."""

    @abstractmethod
    def close(self, symbol: str, qty: float | None = None) -> None:
        """Cancel the symbol's stop and close the position at market (only `qty` of it, if given)."""
