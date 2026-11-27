"""Walk-forward backtest. Orders decided on a bar's close fill at the next bar's open."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .indicators import Bar, compute
from .strategy import Rules, analyze, trail_stop


@dataclass
class Trade:
    side: int
    entry_t: int
    exit_t: int | None
    entry: float
    exit: float
    pnl: float
    r: float
    reason: str


@dataclass
class Result:
    equity: list[float]
    trades: list[Trade] = field(default_factory=list)

    def summary(self, capital: float, bars: list[Bar], periods_per_year: int = 252) -> dict:
        eq = self.equity
        closed = [t for t in self.trades if t.exit_t is not None]
        wins = [t for t in closed if t.pnl > 0]
        gw = sum(t.pnl for t in wins)
        gl = -sum(t.pnl for t in closed if t.pnl <= 0)
        peak, dd = -math.inf, 0.0
        for v in eq:
            peak = max(peak, v)
            dd = max(dd, (peak - v) / peak)
        rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq))]
        mean = sum(rets) / len(rets) if rets else 0.0
        sd = math.sqrt(sum((x - mean) ** 2 for x in rets) / len(rets)) if rets else 0.0
        return {
            "net_profit": eq[-1] - capital,
            "return_pct": (eq[-1] / capital - 1) * 100,
            "buy_hold_pct": (bars[-1].c / bars[0].c - 1) * 100,
            "trades": len(closed),
            "win_rate_pct": len(wins) / len(closed) * 100 if closed else 0.0,
            "profit_factor": gw / gl if gl > 0 else (math.inf if gw > 0 else float("nan")),
            "avg_r": sum(t.r for t in closed) / len(closed) if closed else 0.0,
            "max_drawdown_pct": dd * 100,
            "sharpe": mean / sd * math.sqrt(periods_per_year) if sd > 0 else float("nan"),
        }


def run(bars: list[Bar], capital: float = 10_000, risk_pct: float = 1.0, shorts: bool = True,
        rules: Rules = Rules(), max_leverage: float = 1.0) -> Result:
    ind = compute(bars)
    cost = rules.cost_pct / 100
    cash, pos, pending = capital, None, None
    res = Result([])

    def close(i: int, px: float, reason: str) -> None:
        nonlocal cash, pos
        pnl = pos["side"] * pos["qty"] * (px - pos["entry"]) - pos["qty"] * px * cost
        cash += pnl
        net = pnl - pos["entry_cost"]
        res.trades.append(Trade(pos["side"], pos["t"], bars[i].t, pos["entry"], px, net, net / pos["risk"], reason))
        pos = None

    for i, bar in enumerate(bars):
        if pending and i > 0:
            if pending[0] == "exit" and pos:
                close(i, bar.o, pending[1])
            elif pending[0] == "enter" and not pos:
                side, dist = pending[1], rules.atr_stop * ind.atr[i - 1]
                qty = min(cash * risk_pct / 100 / dist, cash * max_leverage / bar.o)
                entry_cost = qty * bar.o * cost
                cash -= entry_cost
                pos = dict(side=side, qty=qty, entry=bar.o, stop=bar.o - side * dist, t=bar.t,
                           entry_cost=entry_cost, risk=qty * dist, ext=bar.o)
            pending = None
        if pos:
            if pos["side"] > 0 and bar.l <= pos["stop"]:
                close(i, min(bar.o, pos["stop"]), "Stop / trail hit")
            elif pos["side"] < 0 and bar.h >= pos["stop"]:
                close(i, max(bar.o, pos["stop"]), "Stop / trail hit")
        if pos:
            pos["ext"] = max(pos["ext"], bar.h) if pos["side"] > 0 else min(pos["ext"], bar.l)
            pos["stop"] = trail_stop(pos["side"], pos["stop"], pos["ext"], ind.atr[i], rules)
        sig = analyze(bars, ind, i, rules)
        if sig.ready:
            if not pos:
                if sig.score >= rules.entry:
                    pending = ("enter", 1)
                elif shorts and sig.score <= -rules.entry:
                    pending = ("enter", -1)
            elif (pos["side"] > 0 and sig.score <= -rules.exit_flip) or (pos["side"] < 0 and sig.score >= rules.exit_flip):
                pending = ("exit", "Chart turned against trade")
        res.equity.append(cash + (pos["side"] * pos["qty"] * (bar.c - pos["entry"]) if pos else 0.0))
    if pos:
        last = bars[-1]
        net = pos["side"] * pos["qty"] * (last.c - pos["entry"]) - pos["entry_cost"]
        res.trades.append(Trade(pos["side"], pos["t"], None, pos["entry"], last.c, net, net / pos["risk"], "Still open"))
    return res
