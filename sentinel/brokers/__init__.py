from __future__ import annotations

import os

from .base import Account, Broker, BrokerError, Position

LIVE_PHRASE = "I understand real money is at risk"


def make_broker(cfg: dict) -> Broker:
    """Build the broker from config. Live trading needs mode = "live" AND a confirmation env var."""
    name = cfg.get("broker", "alpaca")
    live = cfg.get("mode", "paper") == "live"
    if live and os.environ.get("SENTINEL_LIVE_CONFIRM") != LIVE_PHRASE:
        raise BrokerError(
            'Config asks for LIVE trading. To allow real-money orders, set the environment variable '
            f'SENTINEL_LIVE_CONFIRM="{LIVE_PHRASE}". Until then, use mode = "paper".')
    if name == "alpaca":
        from .alpaca import AlpacaBroker
        return AlpacaBroker(live=live, stock_feed=cfg.get("alpaca_feed", "iex"))
    if name == "binance":
        from .binance import BinanceBroker
        return BinanceBroker(cfg["symbols"], live=live)
    raise BrokerError(f"Unknown broker '{name}'. Use alpaca or binance (or the demo command for offline practice).")


__all__ = ["Account", "Broker", "BrokerError", "Position", "make_broker", "LIVE_PHRASE"]
