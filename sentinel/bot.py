"""The daily run: read each chart, manage open trades, open new ones, record the P&L."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .brokers.base import Broker, BrokerError, Position
from .indicators import compute
from .risk import RiskLimits, entry_block_reason, position_size
from .state import Store
from .strategy import Rules, analyze, trail_stop


@dataclass
class Decision:
    symbol: str
    close: float
    score: int
    action: str
    reasons: list[tuple[str, str]]


def _money(v: float, sign: bool = False) -> str:
    s = f"${abs(v):,.2f}"
    return ("+" if sign and v > 0 else "-" if v < 0 else "") + s


class Bot:
    def __init__(self, broker: Broker, store: Store, symbols: list[str], limits: RiskLimits = RiskLimits(),
                 rules: Rules = Rules(), allow_shorts: bool = False, dry_run: bool = False, log=print,
                 budget: float | None = None):
        self.b, self.st, self.symbols = broker, store, symbols
        self.limits, self.rules = limits, rules
        self.allow_shorts = allow_shorts and broker.supports_short
        self.dry = dry_run
        self.log = log
        # Budget mode: the bot trades only this amount and only manages coins it bought itself.
        # Use it on practice accounts that come pre-filled with coins, or to cap what the bot may use.
        self.budget = float(budget) if budget else None
        self._bars: dict = {}

    def _get_bars(self, sym: str):
        if sym not in self._bars:
            self._bars[sym] = self.b.daily_bars(sym, 320)
        return self._bars[sym]

    def _budget_equity(self) -> float:
        s = self.st.state
        eq = self.budget + s.get("budget_realized", 0.0)
        for sym, mem in s["positions"].items():
            if mem.get("status") == "open":
                try:
                    eq += mem["side"] * mem["qty"] * (self._get_bars(sym)[-1].c - mem["entry"])
                except (BrokerError, IndexError):
                    pass
        return eq

    def run_once(self, now: datetime | None = None) -> str:
        now = now or datetime.now(timezone.utc)
        today = now.strftime("%Y-%m-%d")
        s = self.st.state
        self._bars = {}
        if self.budget:
            s.setdefault("budget_realized", 0.0)
            equity, broker_prev = self._budget_equity(), 0.0
            open_count = sum(1 for m in s["positions"].values() if m.get("status") in ("open", "pending"))
        else:
            acct = self.b.account()
            equity, broker_prev = acct.equity, acct.last_equity
            open_count = len(self.b.open_positions())
        # equity at the previous close: the broker's figure if it has one, else the bot's last run on an earlier day
        if s["last_equity_date"] != today:
            s["prev_equity"] = s["last_equity"]
        prev = broker_prev or s.get("prev_equity") or equity
        if s["start_equity"] is None:
            s["start_equity"] = self.budget or equity
        s["peak_equity"] = max(s["peak_equity"] or equity, equity)
        block = entry_block_reason(equity, prev, s["peak_equity"], open_count, self.limits)
        decisions: list[Decision] = []
        for sym in self.symbols:
            try:
                d = self._symbol(sym, equity, block, today)
                if d.action.startswith(("BUY", "SELL SHORT")) and not self.dry:
                    open_count += 1
                    if block is None:
                        block = entry_block_reason(equity, prev, s["peak_equity"], open_count, self.limits)
            except BrokerError as e:
                d = Decision(sym, 0.0, 0, f"ERROR: {e}", [])
            decisions.append(d)
            self.st.append("journal.csv", {"date": today, "symbol": sym, "close": round(d.close, 8), "score": d.score,
                                           "action": d.action, "equity": round(equity, 2)})
        if self.budget:
            equity = self._budget_equity()
        day_pnl = equity - prev
        total = equity - s["start_equity"]
        if s["last_equity_date"] != today and not self.dry:
            self.st.append("equity.csv", {"date": today, "equity": round(equity, 2), "day_pnl": round(day_pnl, 2),
                                          "total_pnl": round(total, 2)})
        s["last_equity"], s["last_equity_date"] = equity, today
        if not self.dry:
            self.st.save()
        report = self._report(today, equity, day_pnl, total, s["start_equity"], decisions, block)
        if not self.dry:
            self.st.write_report(today, report)
        self.log(report)
        return report

    def _symbol(self, sym: str, equity: float, block: str | None, today: str) -> Decision:
        s, r = self.st.state, self.rules
        bars = self._get_bars(sym)
        if len(bars) < 80:
            return Decision(sym, bars[-1].c if bars else 0.0, 0, f"Skipped: only {len(bars)} daily bars available", [])
        ind = compute(bars)
        i = len(bars) - 1
        last = bars[-1]
        sig = analyze(bars, ind, i, r)
        new_bar = last.t > s["last_bar"].get(sym, 0)
        mem = s["positions"].get(sym)
        if self.budget:
            # only the bot's own trade counts; coins already in the account are ignored
            pos = None
            if mem and mem.get("status") == "pending" and not self.b.has_pending_entry(sym) and self.b.has_open_stop(sym):
                mem["status"] = "open"
            if mem and mem.get("status") == "open" and self.b.has_open_stop(sym):
                pos = Position(sym, mem["side"] * mem["qty"], mem["entry"])
        else:
            pos = self.b.position(sym)

        def done(action: str) -> Decision:
            if not self.dry:
                s["last_bar"][sym] = max(last.t, s["last_bar"].get(sym, 0))
            return Decision(sym, last.c, sig.score, action, sig.reasons)

        if pos is None:
            if self.b.has_pending_entry(sym):
                return done("Entry order waiting to fill at the next open")
            if mem:
                if mem.get("status") == "open":
                    est = mem["stop"]
                    pnl = mem["side"] * mem["qty"] * (est - mem["entry"])
                    self._log_trade(sym, mem, today, est, pnl, "Stop / trail hit (or closed outside the bot)")
                    note = f"Position closed by its stop near {est:.6g} (est. P&L {_money(pnl, True)})"
                else:
                    note = "Earlier entry order did not fill"
                if not self.dry:
                    s["positions"].pop(sym, None)
                if not new_bar:
                    return done(note)
            elif not new_bar:
                return done("No new daily bar since last run")
            if not sig.ready:
                return done("Warming up indicators")
            side = 1 if sig.score >= r.entry else -1 if sig.score <= -r.entry else 0
            if side < 0 and not self.allow_shorts:
                return done(f"Short setup (score {sig.score}) skipped: shorts disabled")
            if side == 0:
                return done(f"Stand aside: no setup (score {sig.score:+d}, needs ±{r.entry})")
            if block:
                return done(f"{'Buy' if side > 0 else 'Short'} setup blocked: {block}")
            dist = r.atr_stop * sig.atr
            stop = last.c - side * dist
            qty = self.b.round_qty(sym, position_size(equity, last.c, dist, self.limits), last.c, side)
            if qty <= 0:
                return done("Setup found but the position is below the broker's minimum size")
            verb = "BUY" if side > 0 else "SELL SHORT"
            msg = f"{verb} {qty:g} at the open, stop {stop:.6g}, max loss ≈ {_money(qty * dist)}"
            if self.dry:
                return done("[dry run] would " + msg)
            self.b.enter(sym, side, qty, stop)
            s["positions"][sym] = {"side": side, "qty": qty, "entry": last.c, "stop": stop, "ext": last.c,
                                   "opened": today, "risk": qty * dist, "status": "pending"}
            return done(msg)

        # holding a position
        if mem is None or mem["side"] != pos.side:
            entry = pos.avg_entry or last.c
            mem = {"side": pos.side, "qty": abs(pos.qty), "entry": entry, "stop": entry - pos.side * r.atr_stop * sig.atr,
                   "ext": last.c, "opened": today, "risk": abs(pos.qty) * r.atr_stop * sig.atr, "status": "open"}
            adopted = True
        else:
            adopted = False
            mem = dict(mem, status="open", qty=abs(pos.qty), entry=pos.avg_entry or mem["entry"])
        if sig.ready and ((pos.side > 0 and sig.score <= -r.exit_flip) or (pos.side < 0 and sig.score >= r.exit_flip)):
            pnl = pos.side * abs(pos.qty) * (last.c - mem["entry"])
            if self.dry:
                return done(f"[dry run] would CLOSE (chart turned, score {sig.score:+d})")
            self.b.close(sym, abs(pos.qty) if self.budget else None)
            self._log_trade(sym, mem, today, last.c, pnl, "Chart turned against trade")
            s["positions"].pop(sym, None)
            return done(f"CLOSE at the open: chart turned against the trade (est. P&L {_money(pnl, True)})")
        if new_bar or adopted:
            mem["ext"] = max(mem["ext"], last.h) if pos.side > 0 else min(mem["ext"], last.l)
            mem["stop"] = trail_stop(pos.side, mem["stop"], mem["ext"], sig.atr, r)
        unreal = pos.side * abs(pos.qty) * (last.c - mem["entry"])
        if self.dry:
            return done(f"[dry run] would hold {'long' if pos.side > 0 else 'short'}, stop at {mem['stop']:.6g}")
        self.b.set_stop(sym, pos.side, abs(pos.qty), mem["stop"])
        s["positions"][sym] = mem
        return done(f"HOLD {'LONG' if pos.side > 0 else 'SHORT'}: stop at {mem['stop']:.6g}, open P&L {_money(unreal, True)}"
                    + (" (adopted existing position)" if adopted else ""))

    def _log_trade(self, sym: str, mem: dict, today: str, exit_px: float, pnl: float, why: str) -> None:
        if self.dry:
            return
        if self.budget:
            self.st.state["budget_realized"] = self.st.state.get("budget_realized", 0.0) + pnl
        self.st.append("trades.csv", {"symbol": sym, "side": "long" if mem["side"] > 0 else "short",
                                      "opened": mem["opened"], "closed": today, "entry": round(mem["entry"], 8),
                                      "exit_est": round(exit_px, 8), "pnl_est": round(pnl, 2),
                                      "r": round(pnl / mem["risk"], 2) if mem.get("risk") else "", "reason": why})

    def _report(self, today, equity, day_pnl, total, start, decisions, block) -> str:
        mode = "LIVE" if self.b.is_live else "PAPER"
        lines = [f"# Sentinel daily run · {today} · {self.b.name} {mode}{' · DRY RUN' if self.dry else ''}", "",
                 f"- {'Bot budget value' if self.budget else 'Equity'}: {_money(equity)}",
                 f"- Today: {_money(day_pnl, True)} ({day_pnl / (equity - day_pnl) * 100 if equity - day_pnl else 0:+.2f}%)",
                 f"- Since start: {_money(total, True)} ({total / start * 100 if start else 0:+.2f}%)"]
        if block:
            lines.append(f"- New entries paused: {block}")
        lines.append("")
        for d in decisions:
            lines.append(f"## {d.symbol} · close {d.close:.6g} · score {d.score:+d}")
            lines.append(f"**{d.action}**")
            lines += [f"- {t} {txt}" for t, txt in d.reasons]
            lines.append("")
        return "\n".join(lines)
