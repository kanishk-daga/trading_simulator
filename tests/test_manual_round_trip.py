"""Buy, partly sell, then close through the real UI, on a disposable database."""

from pathlib import Path

import pytest

import conftest
import database as db
import portfolio as pf
from config import EQUITY_CAPITAL, OPTIONS_CAPITAL, SLIPPAGE_PCT
from utils import format_inr

from conftest import TICKER, button, quantity_box, start, stored_trades


def trade(at, side: str, quantity: int) -> None:
    quantity_box(at).set_value(quantity)
    button(at, side).click()
    at.run()
    assert not at.exception, at.exception


def saved() -> dict:
    return db.load_state()["portfolio"]


def test_buy_partial_sell_and_close(price):
    assert Path(db.DB_PATH) != conftest.LIVE_DB                # disposable database
    at = start()

    # Buy 10 at 100
    trade(at, "Buy", 10)
    entry = 100.0 * (1 + SLIPPAGE_PCT)
    cash = EQUITY_CAPITAL - entry * 10
    position = saved()["equity_positions"][TICKER]
    assert position["quantity"] == 10
    assert position["entry_price"] == pytest.approx(entry)
    assert saved()["equity_cash"] == pytest.approx(cash)
    assert saved()["options_cash"] == pytest.approx(OPTIONS_CAPITAL)
    assert stored_trades() == []

    # Sell 4 at 101
    price["equity"] = 101.0
    at.run()
    trade(at, "Sell", 4)
    first_exit = 101.0 * (1 - SLIPPAGE_PCT)
    cash += first_exit * 4
    assert saved()["equity_positions"][TICKER]["quantity"] == 6
    assert saved()["equity_cash"] == pytest.approx(cash)

    # Sell the other 6 at 99.5
    price["equity"] = 99.5
    at.run()
    trade(at, "Sell", 6)
    second_exit = 99.5 * (1 - SLIPPAGE_PCT)
    cash += second_exit * 6
    assert saved()["equity_positions"] == {}
    assert saved()["equity_cash"] == pytest.approx(cash)

    records = stored_trades()
    assert [(t["ticker"], t["quantity"], t["close_reason"], t["price_source"])
            for t in records] == [
        (TICKER, 4, pf.CLOSE_MANUAL, pf.PRICE_LIVE),
        (TICKER, 6, pf.CLOSE_MANUAL, pf.PRICE_LIVE),
    ]
    assert [t["exit_price"] for t in records] == pytest.approx([first_exit, second_exit])
    pnl = [(first_exit - entry) * 4, (second_exit - entry) * 6]
    assert [t["pnl"] for t in records] == pytest.approx(pnl)
    assert records[0]["trade_uid"] != records[1]["trade_uid"]
    # realised P&L is exactly the cash that moved
    assert sum(pnl) == pytest.approx(saved()["equity_cash"] - EQUITY_CAPITAL)
    realised = next(m for m in at.metric if m.label == "Realised P&L")
    assert realised.value == format_inr(sum(pnl))


def test_the_guard_blocks_a_protected_file(tmp_path, monkeypatch):
    decoy = tmp_path / "decoy.db"
    monkeypatch.setattr(conftest, "PROTECTED", [decoy])
    monkeypatch.setattr(conftest, "blocked_access", [])

    with pytest.raises(PermissionError):
        open(decoy, "wb")
    with pytest.raises(PermissionError):
        db.sqlite3.connect(decoy)
    with pytest.raises(PermissionError):
        db.sqlite3.connect(decoy.as_uri() + "?mode=rwc", uri=True)

    assert not decoy.exists() and len(conftest.blocked_access) == 3
