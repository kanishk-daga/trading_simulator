# India Paper Trading Simulator

A Streamlit dashboard for practising trades in NSE equities and Bank Nifty options with
pretend money. It exists to learn how signals, exits, risk limits and trade records
behave, without any money at stake.

**No real orders are ever placed.** There is no order-placement code in this project.
It is not investment advice, and its results say nothing about real trading performance.

## Features

- Starting capital of ₹25,00,000 (₹20L equity, ₹5L options), all simulated
- Manual buy and sell for a 10-stock NSE watchlist and Bank Nifty calls and puts
- An optional rule-based strategy (moving-average and RSI signals) that starts paused
- Stop-loss, take-profit and time-limit exits, a daily-loss halt and an emergency exit
- Candlestick charts, trade history with close reasons, and an equity curve
- State kept in a local SQLite database, with verified backups before destructive steps
- Every price labelled as live, stale, saved or simulated

## Installation

Python 3.11 or newer.

```bash
git clone https://github.com/kanishk-daga/trading_simulator.git
cd trading_simulator
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
```

## Running

```bash
streamlit run app.py --server.address 127.0.0.1
```

Open `http://localhost:8501`. The app has no login, so keep it bound to `127.0.0.1`
unless you want others on your network to be able to use it. Use one browser tab: a
second tab cannot overwrite newer state, but it has to reload before it can act.

Market data comes from Yahoo Finance through `yfinance` and needs no account.

### Optional: Kotak Neo market data

With your own Kotak Neo API credentials the app can also show a live Bank Nifty option
chain and equity quotes, read only. See [KOTAK_NEO_SETUP.md](KOTAK_NEO_SETUP.md).
`KOTAK_ENABLED` in `config.py` is on by default and does nothing without the SDK and a
credentials file; if you have that file at the default path, the app logs in with it.
Set it to `False` to turn the integration off.

## Manual trading

1. **Equity:** on the equity tab pick a stock, enter a quantity and press **Buy** or
   **Sell**. Selling less than you hold leaves the rest open.
2. **Options:** on the options tab choose call or put, a strike and the number of lots,
   then press **Buy Option**. Close a position from its row.
3. **Adjust exits:** each open position has stop-loss and take-profit controls.
4. **Close everything:** **Sell All Equity** closes the stocks. **Emergency Exit** closes
   stocks and options and halts trading. Both ask for confirmation.

Manual positions get the same stop-loss, take-profit and time limit as strategy ones, so
they can close on their own (see below). While the strategy is running, its
moving-average exit can also close a manual stock position.

Every fill includes 0.05% slippage; options also pay a 0.3% spread on each side.

## Paused by default

Each new session starts **paused**: nothing is bought until you press **Resume**.
Stop-loss, take-profit and time limits still apply to open positions while paused or
halted.

## Which prices count

| Label | Meaning | Automatic exits | Strategy entries |
|---|---|---|---|
| Live | Market quote at most 5 minutes old | Yes | Yes |
| Stale | Market quote older than 5 minutes | No | No |
| Saved | Price stored earlier, no quote now | No | No |
| Simulated | Random-walk price used when the market is closed | Only with the opt-in | No |

An option with no recorded expiry is never priced as current and gets no automatic exit.
Manual **Sell**, **Close**, **Sell All Equity** and **Emergency Exit** work on stale and
simulated prices, and warn when they do.

### Simulated-exit opt-in

**Allow automatic exits at simulated prices** is off in every new session. Turned on, it
lets stop-loss, take-profit, time limits and (while running) the strategy's exit act on
simulated prices and record the result. It is there for trying the mechanics outside
market hours. It never allows stale or saved prices.

## Risk limits

- **Daily loss:** new entries halt when equity falls 5% below the day's opening equity,
  `(opening - current) / opening`, counting open positions at current value. The day
  follows Asia/Kolkata time; weekends count as Friday, and exchange holidays are not
  modelled. The check needs a current quote for every open position. Otherwise it shows
  as unavailable and raises no new halt, and it stays unavailable for the rest of a day
  in which a trade filled without a current quote. An existing halt stays until you lift it.
- **Exposure:** a warning when more than 40% of capital is in open positions.

## Strategy reference

The strategy is a demonstration, not a tested edge. Parameters live in `config.py`.

| | Equity | Bank Nifty options |
|---|---|---|
| Entry | 5/13 moving-average crossover; RSI below 40 if no recent crossover | Call if RSI > 55, put if RSI < 45, else 3-bar momentum |
| Stop-loss | 2% | 40% of premium |
| Take-profit | 4% | 80% of premium |
| Time limit | 30 minutes | 3 minutes |
| Open positions | 3 | 2 |
| Size | 20% of equity cash | 1 lot |

To give a demo something to show, the strategy can also force an entry early in a session
when it has not traded, and it can average down once on a losing stock position.

## Your data, backups and upgrades

- State is stored in `trading_data.db` in the project folder. It is git-ignored.
- Backups are written to `trading_simulator_backups` in your home folder and verified by
  reading them back. One is made before a schema upgrade, before **Start Fresh** and
  before expiry remediation. They are never deleted automatically.
- An older database is upgraded on first load, in one transaction: either all of it
  applies or none of it. No trades or positions are removed.
- A database that is empty, damaged, unrecognised or from a newer version stops the app
  with an error. It is not replaced.
- **Start Fresh** discards open positions and restores starting cash after you confirm.
  Trade history is kept.
- To restore a backup, stop the app and copy the backup file over `trading_data.db`.
- Older versions could invent an expiry for saved options. `python remediate_expiry.py`
  lists them; add `--apply` (with the app stopped) to clear them.

## Demo walkthrough

A fresh clone has no database, so this starts from clean capital.

1. Start the app. It loads paused, with ₹25,00,000 in cash.
2. On the equity tab, buy 10 shares. Outside market hours the fill is at a simulated
   price and is marked as such.
3. Sell 4, and see 6 remain and one closed trade in the history.
4. Change the stop-loss on the remaining shares.
5. Outside market hours, turn on the simulated-exit switch and watch the warning appear.
   Turn it off again.
6. Press **Emergency Exit**, confirm, and see the position closed and trading halted.
7. Restart the app. The history is still there and the strategy is paused.

No screenshots are included yet.

## Known limitations

- **Market data:** Yahoo Finance is a free, unofficial source. It can be delayed, missing
  or changed without notice. Exchange holidays are not modelled.
- **Protection needs the app open:** exits run only when the page refreshes (about every
  20 seconds) in an open browser session. Close the tab or stop the app and nothing
  protects the positions. Exits fill at the price seen then, which can be well past the
  stop level.
- **Simulated prices** are random noise and mean nothing about the market.
- **Option contracts are assumptions:** premiums come from Black-Scholes with an IV you
  choose, the lot size is a fixed 15, and expiry is assumed to be weekly on Thursday.
  Current NSE Bank Nifty lot sizes and expiries differ. Kotak quotes, when configured, are
  displayed but not used to value positions.
- **Greeks:** the displayed put theta is calculated incorrectly. It does not affect
  prices, fills or P&L.
- **Costs:** brokerage, taxes, margin and liquidity are not modelled.
- **Single user:** there are no accounts or authentication.

## Tests and lint

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
ruff check .
```

Tests use temporary databases and fake market data. They need no credentials or network
and cannot open your `trading_data.db`. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Project layout

| File | Contents |
|---|---|
| `app.py` | Streamlit dashboard (entry point) |
| `config.py` | Constants and parameters |
| `portfolio.py` | Orders against the simulated account, exits, P&L |
| `strategies.py` | Entry and exit signals |
| `data_fetcher.py` | Market data, indicators, simulated prices |
| `kotak_data.py` | Optional read-only Kotak Neo data |
| `database.py` | SQLite storage, backups and upgrades |
| `black_scholes.py` | Option pricing and Greeks |
| `utils.py` | Formatting, market hours, dates |
| `remediate_expiry.py` | Clears invented option expiries |
| `generate_pdf.py` | Builds a PDF write-up (needs `pip install reportlab`; parts predate the current rules) |
| `tests/` | Test suite |

## License

[MIT](LICENSE)
