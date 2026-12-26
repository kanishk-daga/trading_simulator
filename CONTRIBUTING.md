# Contributing

Bug reports and pull requests are welcome.

## Setup

Python 3.11 or newer.

```bash
git clone https://github.com/kanishk-daga/trading_simulator.git
cd trading_simulator
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt -r requirements-dev.txt
```

## Tests and lint

```bash
python -m pytest
ruff check .
```

Both run in CI on every push and pull request. Tests use temporary databases and
fake market data. They must not need credentials, a network connection, or your
own `trading_data.db`; `tests/conftest.py` blocks all three.

## Pull requests

- Keep each pull request to one change, and say what behaviour it changes.
- Add a test that fails without your change. Trading, risk and storage changes
  are not accepted without one.
- Make tests deterministic: set prices and quote ages explicitly.
- Update `README.md` when behaviour or configuration changes.
- Never commit databases, backups, `.env` files or credentials.

## The safety model

This is a paper-trading simulator. These rules are not up for trade-off:

1. **No real orders.** Do not add order placement, modification or cancellation,
   or any other code that moves money. Broker integrations are read only.
2. **Paused by default.** Loading the page never opens a position.
3. **Protection needs a current quote.** Automatic exits, the daily-loss halt and
   strategy entries do not act on stale, saved or missing prices. Simulated prices
   can trigger exits only through the per-session opt-in.
4. **Never guess data.** An unknown expiry stays unknown; a price keeps its source.
5. **Fail closed on storage.** A database that cannot be read or written stops the
   app. It is not replaced or silently repaired.
6. **Migrations are additive.** Back up first, upgrade in one transaction, and do
   not delete history.
