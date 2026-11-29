"""Command line: python -m sentinel <command>.

  check      connect to the broker and read data, without trading
  run        the daily run (use --dry-run to see orders without sending them)
  status     account equity, open positions and P&L history
  backtest   test the rules on a TradingView CSV or a practice market
  demo       offline: the full bot trading a practice market day by day
"""
from __future__ import annotations

import argparse
import math
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from . import backtest as bt
from .bot import Bot
from .brokers import BrokerError, make_broker
from .market import load_csv, simulate
from .risk import RiskLimits
from .state import Store


def load_config(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        sys.exit(f"Config file {path} not found. Copy config.example.toml to config.toml and edit it.")
    cfg = tomllib.loads(p.read_text())
    if not cfg.get("symbols"):
        sys.exit("Config needs a symbols list, for example symbols = [\"SPY\", \"QQQ\"].")
    return cfg


def limits_from(cfg: dict) -> RiskLimits:
    return RiskLimits(**{k: v for k, v in cfg.get("risk", {}).items() if k in RiskLimits.__dataclass_fields__})


def load_env(path: str = ".env") -> None:
    import os
    p = Path(path)
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def fmt_summary(s: dict) -> str:
    pf = s["profit_factor"]
    sharpe = "-" if math.isnan(s["sharpe"]) else f"{s['sharpe']:.2f}"
    return (f"Net profit      {s['net_profit']:+,.2f}\n"
            f"Return          {s['return_pct']:+.2f}%   (buy & hold {s['buy_hold_pct']:+.2f}%)\n"
            f"Closed trades   {s['trades']}   win rate {s['win_rate_pct']:.0f}%   avg {s['avg_r']:+.2f}R\n"
            f"Profit factor   {'-' if math.isnan(pf) else ('inf' if math.isinf(pf) else f'{pf:.2f}')}\n"
            f"Max drawdown    -{s['max_drawdown_pct']:.1f}%\n"
            f"Sharpe          {sharpe}")


def cmd_backtest(a) -> None:
    bars = load_csv(a.csv) if a.csv else simulate(a.sim, a.seed)
    res = bt.run(bars, a.capital, a.risk, not a.no_shorts)
    src = a.csv or f"practice market '{a.sim}' seed {a.seed}"
    print(f"Backtest on {src}: {len(bars)} bars, ${a.capital:,.0f} start, {a.risk}% risk per trade\n")
    print(fmt_summary(res.summary(a.capital, bars)))
    if a.trades:
        print("\nside   entry       exit        entry px     exit px        P&L      R   reason")
        for t in res.trades:
            d = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d") if ts else "open      "
            print(f"{'long ' if t.side > 0 else 'short'}  {d(t.entry_t)}  {d(t.exit_t)}  {t.entry:11.4f}  {t.exit:11.4f}  {t.pnl:+10.2f}  {t.r:+5.2f}  {t.reason}")


def cmd_demo(a) -> None:
    from .brokers.sim import SimBroker
    import tempfile
    symbols = ["SIM-INDEX", "SIM-CRYPTO"]
    data = {"SIM-INDEX": simulate("index", a.seed), "SIM-CRYPTO": simulate("crypto", a.seed + 1, n=540)}
    n = min(len(v) for v in data.values())
    start = n - a.days - 1
    broker = SimBroker(data, start, a.capital)
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(tmp)
        bot = Bot(broker, store, symbols, RiskLimits(risk_pct=a.risk), allow_shorts=True, log=lambda *_: None)
        while True:
            now = datetime.fromtimestamp(data[symbols[0]][broker.i].t, timezone.utc)
            report = bot.run_once(now)
            if a.verbose:
                print(report.split("\n\n")[0], "\n")
            if not broker.advance():
                break
        eq = store.read("equity.csv")
        trades = store.read("trades.csv")
    first = float(eq[0]["equity"])
    last = float(eq[-1]["equity"])
    print(f"Offline demo: the full bot traded {len(symbols)} practice markets for {len(eq)} days (seed {a.seed}).")
    print(f"Start {first:,.2f} -> end {last:,.2f}   P&L {last - first:+,.2f} ({(last / first - 1) * 100:+.2f}%)")
    print(f"Fills: {len(broker.fills)}   closed trades logged: {len(trades)}   still open: {len(broker.pos)}")
    print("\nLast 5 sessions:")
    for row in eq[-5:]:
        print(f"  {row['date']}  equity {float(row['equity']):>12,.2f}   day {float(row['day_pnl']):+10,.2f}")
    print("\nPractice data only. This shows the bot's mechanics, not a promise of future returns.")


def cmd_run(a, cfg) -> None:
    broker = make_broker(cfg)
    store = Store(cfg.get("data_dir", "data"))
    bot = Bot(broker, store, cfg["symbols"], limits_from(cfg), allow_shorts=cfg.get("allow_shorts", False),
              dry_run=a.dry_run, budget=cfg.get("budget"))
    bot.run_once()


def cmd_check(cfg) -> None:
    broker = make_broker(cfg)
    acct = broker.account()
    print(f"Connected to {broker.name} ({'LIVE' if broker.is_live else 'PAPER/TESTNET'}). Equity ${acct.equity:,.2f}, cash ${acct.cash:,.2f}.")
    for sym in cfg["symbols"]:
        bars = broker.daily_bars(sym, 320)
        ok = "ok" if len(bars) >= 80 else "TOO FEW BARS"
        last = datetime.fromtimestamp(bars[-1].t, timezone.utc).strftime("%Y-%m-%d") if bars else "-"
        print(f"  {sym:<10} {len(bars):>4} daily bars, last {last}  [{ok}]")
    if broker.is_live:
        print("WARNING: live mode. The run command will place real-money orders.")


def cmd_status(cfg) -> None:
    store = Store(cfg.get("data_dir", "data"))
    eq = store.read("equity.csv")
    try:
        broker = make_broker(cfg)
        acct = broker.account()
        print(f"{broker.name} {'LIVE' if broker.is_live else 'PAPER'} · equity ${acct.equity:,.2f}")
        if cfg.get("budget"):
            print(f"Budget mode: the bot trades its own {cfg['budget']:,} and ignores other coins in the account.")
            for sym, m in store.state["positions"].items():
                print(f"  {sym:<10} {'LONG ' if m['side'] > 0 else 'SHORT'} {m['qty']:g} @ {m['entry']:.6g}   stop {m['stop']:.6g}   ({m.get('status')})")
        for p in ([] if cfg.get("budget") else broker.open_positions()):
            mem = store.state["positions"].get(p.symbol) or store.state["positions"].get(p.symbol.replace("USD", "/USD"), {})
            print(f"  {p.symbol:<10} {'LONG ' if p.qty > 0 else 'SHORT'} {abs(p.qty):g} @ {p.avg_entry or mem.get('entry', 0):.6g}   stop {mem.get('stop', float('nan')):.6g}")
    except BrokerError as e:
        print(f"(broker not reachable: {e})")
    if eq:
        print("\nDaily P&L:")
        for row in eq[-15:]:
            print(f"  {row['date']}  equity {float(row['equity']):>12,.2f}   day {float(row['day_pnl']):+10,.2f}   total {float(row['total_pnl']):+10,.2f}")
    trades = store.read("trades.csv")
    if trades:
        wins = sum(1 for t in trades if float(t["pnl_est"]) > 0)
        print(f"\nClosed trades: {len(trades)}, winners {wins} ({wins / len(trades) * 100:.0f}%). Exit prices are estimates; the broker statement is the record.")


def main(argv: list[str] | None = None) -> None:
    load_env()
    ap = argparse.ArgumentParser(prog="sentinel", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--dry-run", action="store_true")
    sub.add_parser("check")
    sub.add_parser("status")
    b = sub.add_parser("backtest")
    b.add_argument("--csv"); b.add_argument("--sim", default="index", choices=["index", "crypto", "fx"])
    b.add_argument("--seed", type=int, default=1); b.add_argument("--capital", type=float, default=10_000)
    b.add_argument("--risk", type=float, default=1.0); b.add_argument("--no-shorts", action="store_true")
    b.add_argument("--trades", action="store_true", help="list every trade")
    d = sub.add_parser("demo")
    d.add_argument("--days", type=int, default=250); d.add_argument("--seed", type=int, default=7)
    d.add_argument("--capital", type=float, default=10_000); d.add_argument("--risk", type=float, default=1.0)
    d.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "backtest":
            cmd_backtest(a)
        elif a.cmd == "demo":
            cmd_demo(a)
        else:
            cfg = load_config(a.config)
            {"run": lambda: cmd_run(a, cfg), "check": lambda: cmd_check(cfg), "status": lambda: cmd_status(cfg)}[a.cmd]()
    except (BrokerError, ValueError) as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
