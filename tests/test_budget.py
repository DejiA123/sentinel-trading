"""Budget mode: practice accounts come pre-filled with coins; the bot must only trade its own budget."""
import tempfile
from datetime import datetime, timezone

from sentinel.bot import Bot
from sentinel.brokers.base import Account, Position
from sentinel.brokers.binance import BinanceBroker
from sentinel.brokers.sim import SimBroker
from sentinel.market import simulate
from sentinel.risk import RiskLimits
from sentinel.state import Store
from tests.test_brokers import FakeResp, FakeSession


class PrefilledSim(SimBroker):
    """A practice account holding 5 coins and 70,000 in cash that the bot never bought."""
    def position(self, symbol):
        own = super().position(symbol)
        return Position(symbol, 5 + (own.qty if own else 0), 1.0)

    def account(self):
        return Account(70_000 + super().account().equity, 0.0, 70_000)


def test_budget_mode_ignores_prefilled_coins_and_sizes_on_budget():
    bars = simulate("crypto", 21)
    broker = PrefilledSim({"X": bars}, 220, capital=500)
    with tempfile.TemporaryDirectory() as d:
        store = Store(d)
        bot = Bot(broker, store, ["X"], RiskLimits(risk_pct=1, max_position_pct=100), allow_shorts=False,
                  log=lambda *_: None, budget=500)
        while True:
            bot.run_once(datetime.fromtimestamp(bars[broker.i].t, timezone.utc))
            if not broker.advance():
                break
        journal = store.read("journal.csv")
        equity = store.read("equity.csv")
        trades = store.read("trades.csv")
        assert not any("adopted" in r["action"] for r in journal)       # pre-filled coins never treated as its trade
        assert float(equity[0]["equity"]) == 500                         # starts from the budget, not 70,000
        assert trades, "expected some trades"
        for t in trades:                                                 # every loss stays near 1% of the budget
            assert float(t["pnl_est"]) > -500 * 0.03
        entries = [f for f in broker.fills if f["why"] == "entry"]
        stops = [f for f in broker.fills if f["why"] == "stop"]
        assert entries and len(trades) >= len(stops)                     # stop-outs detected despite the coin balance
        final = float(equity[-1]["equity"])
        assert 350 < final < 700                                         # value tracks the budget, not the account


def _binance(session, held_btc):
    br = BinanceBroker(["BTCUSDT"], session=session, key="k", secret="s")
    br._info["BTCUSDT"] = {"base": "BTC", "quote": "USDT", "step": 0.00001, "min_qty": 0.00001, "tick": 0.01, "min_notional": 5}
    return br


def test_binance_close_sells_only_the_bots_coins():
    acct = {"canTrade": True, "balances": [{"asset": "BTC", "free": "1.0", "locked": "0.0"}, {"asset": "USDT", "free": "10000", "locked": "0"}]}
    s = FakeSession({("GET", "/api/v3/openOrders"): FakeResp(200, []), ("GET", "/api/v3/account"): FakeResp(200, acct),
                     ("POST", "/api/v3/order"): FakeResp(200, {"orderId": 1})})
    _binance(s, 1.0).close("BTCUSDT", 0.002)
    post = [c for c in s.calls if c[0] == "POST"][-1][1]
    assert "quantity=0.002" in post and "side=SELL" in post and "type=MARKET" in post


def test_binance_stop_covers_only_the_bots_coins():
    acct = {"canTrade": True, "balances": [{"asset": "BTC", "free": "1.0", "locked": "0.0"}]}
    s = FakeSession({("GET", "/api/v3/openOrders"): FakeResp(200, []), ("GET", "/api/v3/account"): FakeResp(200, acct),
                     ("POST", "/api/v3/order"): FakeResp(200, {"orderId": 2})})
    br = _binance(s, 1.0)
    assert br.has_open_stop("BTCUSDT") is False
    br.set_stop("BTCUSDT", 1, 0.003, 55000)
    post = [c for c in s.calls if c[0] == "POST"][-1][1]
    assert "quantity=0.003" in post and "type=STOP_LOSS_LIMIT" in post and "stopPrice=55000" in post


def test_binance_decisions_use_real_market_prices_not_testnet():
    s = FakeSession({("GET", "data-api.binance.vision/api/v3/klines"): FakeResp(200, [])})
    _binance(s, 0).daily_bars("BTCUSDT", 10)
    assert s.calls[-1][1].startswith("https://data-api.binance.vision/api/v3/klines")
