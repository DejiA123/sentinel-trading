"""Position sizing and account-level safety limits."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RiskLimits:
    risk_pct: float = 1.0            # % of equity lost if the stop is hit
    max_position_pct: float = 25.0   # max notional of one position, % of equity
    max_open_positions: int = 4
    max_daily_loss_pct: float = 3.0  # no new entries after the account drops this much in a day (0 = off)
    max_drawdown_pct: float = 15.0   # stop opening trades below this drop from peak equity


def position_size(equity: float, price: float, stop_dist: float, limits: RiskLimits) -> float:
    if equity <= 0 or price <= 0 or stop_dist <= 0:
        return 0.0
    by_risk = equity * limits.risk_pct / 100 / stop_dist
    by_notional = equity * limits.max_position_pct / 100 / price
    return max(0.0, min(by_risk, by_notional))


def entry_block_reason(equity: float, last_equity: float, peak_equity: float, open_positions: int,
                       limits: RiskLimits) -> str | None:
    """Return why new entries are blocked today, or None if they are allowed."""
    if limits.max_daily_loss_pct > 0 and last_equity > 0 and (last_equity - equity) / last_equity * 100 >= limits.max_daily_loss_pct:
        return f"daily loss limit hit ({limits.max_daily_loss_pct}%)"
    if peak_equity > 0 and (peak_equity - equity) / peak_equity * 100 >= limits.max_drawdown_pct:
        return f"drawdown limit hit ({limits.max_drawdown_pct}% below peak); review before resuming"
    if open_positions >= limits.max_open_positions:
        return f"already holding the maximum {limits.max_open_positions} positions"
    return None
