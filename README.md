# Sentinel trading bot

Sentinel trades your broker account once a day. It reads each daily chart, scores it from −100 (strong sell) to +100 (strong buy), places orders with a protective stop, moves the stop up as a trade gains, and records the account's profit and loss every day.

It uses the same rules as the Sentinel Desk dashboard, so you can test a market there first and then trade it here.

**It starts in practice mode.** Real-money trading has to be switched on in two separate places (see [Going live](#going-live)). No trading system wins every trade or every month, and this one has losing trades and losing stretches. The risk limits below keep each loss small, but they don't make losses impossible.

## How it trades

Each run, for every symbol in your config:

1. **Reads the chart.** It looks at trend (moving averages over 20, 50 and 200 days), trend strength (ADX), momentum (MACD, RSI) and 20-day breakouts. Every part of the score comes with a reason in plain English, and those reasons go in the daily report.
2. **Opens trades** when the score reaches +40 (buy) or −40 (short, if enabled). The order fills at the next market open.
3. **Sizes each trade** so that hitting the stop loses 1% of the account (you can change this), with no single position above 25% of the account.
4. **Protects each trade.** A stop order sits at the broker 2.5× the average daily range (ATR) away from the price. It only ever moves in the trade's favour, and it works even when the bot isn't running.
5. **Exits** when the stop is hit, or when the chart turns against the trade (score −10 or lower for a long, +10 or higher for a short).
6. **Stops opening new trades** for the day after a 3% daily loss, and stops entirely once the account is 15% below its peak, so you can review what happened.

## Setup

You need Python 3.11 or newer.

```bash
git clone https://github.com/DejiA123/sentinel-trading
cd sentinel-trading
pip install -r requirements.txt
cp config.example.toml config.toml
cp .env.example .env
```

1. Get practice keys:
   - **Alpaca:** sign up at alpaca.markets, open the Paper Trading dashboard and generate API keys.
   - **Binance:** log in to testnet.binance.vision with GitHub and generate keys.
2. Put the keys in `.env`. Choose your broker and symbols in `config.toml`.
3. Check the connection. This reads your account and charts without trading:

```bash
python -m sentinel check
```

4. See what it would do today without sending orders:

```bash
python -m sentinel run --dry-run
```

5. Run it for real on the practice account:

```bash
python -m sentinel run
```

## Run it every day

Run it once a day at about 06:15 UTC. By then the US market has closed and crypto's daily candle has finished. Stock orders sent then wait for the next open.

- **Your own computer or a server:** use `deploy/crontab.txt`.
- **GitHub Actions** (nothing to keep running): follow the steps at the top of `deploy/github-actions-daily.yml`.

Running it twice in one day is safe. It won't send a second order for the same trade.

## See the money

```bash
python -m sentinel status
```

This shows account equity, open positions with their stops, the profit or loss for each day, and the total since the start. Everything is also saved in `data/`:

| File | Contents |
|---|---|
| `data/reports/YYYY-MM-DD.md` | That day's report: profit or loss, and every decision with its reasons |
| `data/equity.csv` | Equity, daily P&L and total P&L for each day |
| `data/trades.csv` | Every closed trade (exit prices are estimates; your broker statement is the official record) |
| `data/journal.csv` | Every symbol's score and action on every run |

## Test before trading

```bash
python -m sentinel backtest --csv SPY_1D.csv --trades
```

This backtests the rules on a TradingView export. In TradingView, open the chart, choose **Export chart data**, and use daily candles with at least a year of history.

```bash
python -m sentinel demo -v
```

This runs the full bot offline on two practice markets for 250 days.

```bash
python -m pytest -q
```

This runs the test suite. It covers the trading engine, risk limits, the live-trading lock, duplicate-order protection, and both broker connections (with simulated responses).

## Going live

Trade on the practice account for at least a few months first, and compare its results with the backtest. When you decide to use real money:

1. Generate **live** keys at your broker and put them in `.env`.
2. Set `mode = "live"` in `config.toml`.
3. Add this line to `.env`, word for word:

```
SENTINEL_LIVE_CONFIRM=I understand real money is at risk
```

If either step 2 or step 3 is missing, the bot refuses to connect to a live account. Start with an amount you can afford to lose, and keep `risk_pct` at 1 or lower.

## Files

| Path | Contents |
|---|---|
| `dashboard/index.html` | Sentinel Desk dashboard: open it in a browser to see the AI's daily call and profit and loss |
| `HANDOFF.md` | Project status and next steps |
| `config.testnet.toml` | Practice-account settings with budget mode, used by the daily GitHub Actions run |
| `.github/workflows/sentinel-practice.yml` | Runs the bot every day on the Binance practice account |
| `netlify.toml` | Tells Netlify to publish the `dashboard` folder as a website |
| `sentinel/strategy.py` | Chart reading and scoring |
| `sentinel/indicators.py` | EMA, RSI, ATR, ADX, MACD, 20-day channel (each value uses only past bars) |
| `sentinel/risk.py` | Position sizing and account limits |
| `sentinel/bot.py` | The daily run |
| `sentinel/brokers/` | Alpaca, Binance, and the offline practice broker |
| `sentinel/backtest.py` | Backtester (orders fill at the next open, with 0.10% cost per side) |
