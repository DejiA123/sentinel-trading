# Sentinel trading platform: handoff

Where the project stands, for picking it up in a new chat.

## What's in this branch (`sentinel-trading`)

| Path | What it is |
|---|---|
| `sentinel-bot/dashboard/index.html` | **Sentinel Desk** dashboard. Open it in a browser (it needs internet for the chart library). It reads the chart, makes the daily buy, sell or wait call, and shows profit and loss in euros. It uses practice money on a made-up market, or on a TradingView CSV you load. |
| `sentinel-bot/sentinel/` | The trading bot (Python). It places real orders through **Alpaca** (US stocks and crypto, in USD) or **Binance** (crypto, including euro pairs like `BTCEUR`). |
| `sentinel-bot/config.100eur.toml` | Ready-made setup for a €100 account: Binance `BTCEUR`, practice mode, about €1 risk per trade, no daily stop, pause at €5 below the peak. |
| `sentinel-bot/README.md` | Full setup and usage instructions. |
| `sentinel-bot/tests/` | 15 tests. Run them with `python -m pytest -q` (all pass). |

The published dashboard (private to the owner) is at https://claude.ai/artifact/Jg9zMWWSUVDtc6duC8Je9v. `dashboard/index.html` is the same page.

## Status

**Done and tested:**
- Chart reading, scoring and the daily decision (same rules in the dashboard and the bot)
- Risk sizing, account limits and the live-money lock
- Protection against duplicate orders
- Backtester and an offline demo
- Broker code for Alpaca and Binance, tested against simulated broker responses

**Not tested yet:**
- **The bot has never connected to a real broker.** The build environment had no internet. The first `python -m sentinel check` on a real practice account is its first real contact. Expect to fix small issues there.

**Owner's decisions so far:**
- Start with €100, in euros
- Losses around 1% per trade
- No daily stop after a losing day

## Results so far (practice data only)

The dashboard's rules were tested on 40 random practice markets per market type:

| Market type | Markets that ended in profit | Average return | Average largest drop |
|---|---|---|---|
| Crypto-style | 23 of 40 | +2.0% | −5.0% |
| Stock-index-style | 23 of 40 | +0.8% | −5.1% |
| FX-style | 19 of 40 | −0.3% | −5.6% |

The offline bot demo went from €10,000 to €10,547 over 250 days. These are practice results, not a forecast. The system has losing trades, losing days and losing months. No setting removes that.

## Next steps

1. Create free practice keys at testnet.binance.vision.
2. Set up the bot:

```bash
cd sentinel-bot
pip install -r requirements.txt
cp config.100eur.toml config.toml
cp .env.example .env
```

3. Put the keys in `.env`.
4. Check the connection. If the testnet has no `BTCEUR`, switch the symbol to `BTCUSDT` for practice.

```bash
python -m sentinel check
```

5. See what it would do today without sending orders:

```bash
python -m sentinel run --dry-run
```

6. Run it once a day (see `deploy/`) for a few weeks, and watch the results:

```bash
python -m sentinel status
```

7. Switch to real money only after the practice results hold up (see "Going live" in `README.md`).
