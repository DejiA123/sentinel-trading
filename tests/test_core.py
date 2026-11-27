import math
import os
import tempfile
from datetime import datetime, timezone

import pytest

from sentinel import backtest as bt
from sentinel.bot import Bot
from sentinel.brokers import LIVE_PHRASE, BrokerError, make_broker
from sentinel.brokers.sim import SimBroker
from sentinel.indicators import Bar, compute, ema
from sentinel.market import load_csv, simulate
from sentinel.risk import RiskLimits, entry_block_reason, position_size
from sentinel.state import Store
from sentinel.strategy import analyze


def test_ema_of_constant_is_constant():
    out = ema([5.0] * 30, 10)
    assert math.isnan(out[8]) and out[9] == 5.0 and out[-1] == pytest.approx(5.0)


def test_indicators_have_no_lookahead():
    bars = simulate("crypto", 11)
    full = compute(bars)
    for k in (90, 200, 400):
        part = compute(bars[: k + 1])
        a, b = analyze(bars, full, k), analyze(bars[: k + 1], part, k)
        assert a.score == b.score and a.reasons == b.reasons


def test_scores_stay_in_range():
    bars = simulate("index", 5)
    ind = compute(bars)
    scores = [analyze(bars, ind, i).score for i in range(len(bars))]
    assert all(-100 <= s <= 100 for s in scores) and max(scores) >= 40 and min(scores) <= -40


def test_position_size_risk_and_cap():
    lim = RiskLimits(risk_pct=1, max_position_pct=25)
    assert position_size(10_000, 100, 5, lim) == pytest.approx(20)       # $100 risk / $5 stop
    assert position_size(10_000, 100, 0.5, lim) == pytest.approx(25)     # capped at 25% notional
    assert position_size(10_000, 100, 0, lim) == 0


def test_entry_blocks():
    lim = RiskLimits(max_daily_loss_pct=3, max_drawdown_pct=15, max_open_positions=2)
    assert entry_block_reason(9_600, 10_000, 10_000, 0, lim).startswith("daily loss")
    assert entry_block_reason(8_400, 8_500, 10_000, 0, lim).startswith("drawdown")
    assert entry_block_reason(10_000, 10_000, 10_000, 2, lim).startswith("already")
    assert entry_block_reason(10_000, 10_000, 10_000, 1, lim) is None
    off = RiskLimits(max_daily_loss_pct=0)
    assert entry_block_reason(9_000, 10_000, 10_000, 0, off) is None  # daily stop switched off


def test_live_needs_explicit_confirmation(monkeypatch):
    monkeypatch.delenv("SENTINEL_LIVE_CONFIRM", raising=False)
    with pytest.raises(BrokerError, match="LIVE"):
        make_broker({"broker": "alpaca", "mode": "live", "symbols": ["SPY"]})
    monkeypatch.setenv("SENTINEL_LIVE_CONFIRM", "yes")
    with pytest.raises(BrokerError, match="LIVE"):
        make_broker({"broker": "alpaca", "mode": "live", "symbols": ["SPY"]})


def _first_signal_index(bars, start):
    ind = compute(bars)
    for i in range(start, len(bars)):
        if abs(analyze(bars, ind, i).score) >= 40:
            return i
    raise AssertionError("no signal")


def test_bot_enters_once_and_does_not_double_order():
    bars = simulate("index", 3)
    i = _first_signal_index(bars, 260)
    broker = SimBroker({"X": bars}, i)
    with tempfile.TemporaryDirectory() as d:
        bot = Bot(broker, Store(d), ["X"], allow_shorts=True, log=lambda *_: None)
        now = datetime.fromtimestamp(bars[i].t, timezone.utc)
        bot.run_once(now)
        assert broker.has_pending_entry("X")
        bot.run_once(now)  # second run on the same day must not send another order
        assert len(broker.pending) == 1
        broker.advance()
        assert broker.position("X") is not None
        assert bot.st.state["positions"]["X"]["side"] == broker.position("X").side


def test_bot_matches_backtest_first_entry_and_logs_stopouts():
    bars = simulate("crypto", 21)
    res = bt.run(bars, 10_000, 1.0, True)
    # start the bot on a day the backtest is flat, so both begin from the same position
    start = next(i for i in range(220, len(bars)) if not any(
        t.entry_t <= bars[i].t and (t.exit_t is None or t.exit_t > bars[i].t) for t in res.trades))
    first_bt = next(t for t in res.trades if t.entry_t > bars[start].t)
    broker = SimBroker({"X": bars}, start)
    with tempfile.TemporaryDirectory() as d:
        store = Store(d)
        bot = Bot(broker, store, ["X"], allow_shorts=True, log=lambda *_: None)
        while True:
            bot.run_once(datetime.fromtimestamp(bars[broker.i].t, timezone.utc))
            if not broker.advance():
                break
        entries = [f for f in broker.fills if f["why"] == "entry"]
        stops = [f for f in broker.fills if f["why"] == "stop"]
        trades = store.read("trades.csv")
        assert entries[0]["t"] == first_bt.entry_t   # same chart reading, same day
        assert len(trades) >= len(stops) > 0         # every stop-out reached the trade log
        assert len(store.read("equity.csv")) == len(bars) - start


def test_dry_run_sends_nothing():
    bars = simulate("index", 3)
    i = _first_signal_index(bars, 260)
    broker = SimBroker({"X": bars}, i)
    with tempfile.TemporaryDirectory() as d:
        bot = Bot(broker, Store(d), ["X"], allow_shorts=True, dry_run=True, log=lambda *_: None)
        report = bot.run_once(datetime.fromtimestamp(bars[i].t, timezone.utc))
        assert not broker.pending and "[dry run] would" in report
        assert not os.path.exists(os.path.join(d, "state.json"))


def test_load_tradingview_csv(tmp_path):
    rows = ["time,open,high,low,close,Volume,EMA"]
    for k, b in enumerate(simulate("index", 2, n=120)):
        t = b.t if k % 2 else datetime.fromtimestamp(b.t, timezone.utc).isoformat().replace("+00:00", "Z")
        rows.append(f"{t},{b.o},{b.h},{b.l},{b.c},{b.v},1")
    rows.append(rows[5])  # duplicate row is ignored
    p = tmp_path / "SPY_1D.csv"
    p.write_text("\n".join(rows))
    bars = load_csv(str(p))
    assert len(bars) == 120 and all(bars[i].t < bars[i + 1].t for i in range(119))
