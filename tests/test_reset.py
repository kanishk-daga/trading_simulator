"""Start Fresh resets positions and cash; it never erases trade history."""

from pathlib import Path

import pytest

import database as db
import portfolio as pf
from config import EQUITY_CAPITAL, OPTIONS_CAPITAL

from conftest import (
    TICKER, button, open_equity, query, save, seed, start, stored_trades,
)


def traded_portfolio() -> dict:
    p = open_equity(qty=20)
    pf.sell_equity(p, TICKER, 101.0, quantity=5)
    return p


def test_reset_keeps_history_and_backs_up_first():
    p = traded_portfolio()
    save(p)
    db.save_analytics(1, 2, 3, 4, p["revision"])
    history, analytics = stored_trades(), query("SELECT * FROM portfolio_analytics")

    backup = db.reset_simulation(p["revision"])

    assert stored_trades() == history
    assert query("SELECT * FROM portfolio_analytics") == analytics
    restored = db.load_state()["portfolio"]
    assert restored["equity_positions"] == {} and restored["options_positions"] == []
    assert restored["equity_cash"] == EQUITY_CAPITAL
    assert restored["options_cash"] == OPTIONS_CAPITAL
    assert len(restored["trade_history"]) == 1
    assert query("PRAGMA integrity_check", backup) == [{"integrity_check": "ok"}]
    assert query("SELECT quantity FROM open_positions", backup) == [{"quantity": 15}]


def test_reset_does_nothing_if_the_backup_fails(monkeypatch):
    p = traded_portfolio()
    save(p)

    def fail(label):
        raise db.StorageError("no space")

    monkeypatch.setattr(db, "backup_database", fail)
    with pytest.raises(db.StorageError):
        db.reset_simulation(p["revision"])

    assert query("SELECT quantity FROM open_positions") == [{"quantity": 15}]


def test_start_fresh_needs_explicit_confirmation(price):
    seed(traded_portfolio())
    history = stored_trades()
    at = start()

    button(at, "🗑 Start Fresh").click()
    at.run()
    button(at, "Reset").click()          # box not ticked
    at.run()
    assert query("SELECT quantity FROM open_positions") == [{"quantity": 15}]

    button(at, "Cancel").click()
    at.run()
    assert "Reset" not in [b.label for b in at.button]
    assert not Path(db.BACKUP_DIR).exists()

    button(at, "🗑 Start Fresh").click()
    at.run()
    at.checkbox(key="reset_chk").check()
    button(at, "Reset").click()
    at.run()

    assert not at.exception
    assert query("SELECT * FROM open_positions") == []
    assert stored_trades() == history
    assert len(at.session_state.portfolio["trade_history"]) == 1
    assert len(list(Path(db.BACKUP_DIR).glob("*pre-reset*.db"))) == 1
