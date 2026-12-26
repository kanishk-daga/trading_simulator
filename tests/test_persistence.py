import sqlite3
from datetime import datetime

import pytest

import database as db
import portfolio as pf

from conftest import BNF, IV, TICKER, open_equity, save, stored_trades, with_autosave


def test_close_is_durable_immediately_and_survives_reload_once():
    p = with_autosave(open_equity(qty=20))
    save(p)

    pf.sell_equity(p, TICKER, 97.0, reason="auto", close_reason=pf.CLOSE_STOP_LOSS)
    # no explicit save here: the close itself must have written everything

    restored = db.load_state()["portfolio"]
    [trade] = restored["trade_history"]
    original = p["trade_history"][0]
    for field in ("asset", "trade_type", "quantity", "entry_price", "exit_price",
                  "entry_time", "time", "pnl", "slippage_cost", "close_reason", "trade_uid"):
        assert trade[field] == original[field], field
    assert restored["equity_positions"] == {}
    assert restored["equity_cash"] == pytest.approx(p["equity_cash"])

    # saving again, before or after a restart, adds nothing
    db.save_portfolio(p, 2_500_000, 0.0)
    db.save_portfolio(db.load_state()["portfolio"], 2_500_000, 0.0)
    assert len(stored_trades()) == 1


def test_opening_a_position_is_saved_at_once():
    p = with_autosave(pf.make_portfolio())
    save(p)
    pf.buy_equity(p, TICKER, 100.0, manual=True, quantity=3)
    pf.buy_option(p, "call", 54_000, BNF, IV)

    restored = db.load_state()["portfolio"]
    assert restored["equity_positions"][TICKER]["quantity"] == 3
    assert len(restored["options_positions"]) == 1


def test_partial_exit_state_is_restored():
    p = with_autosave(open_equity(qty=20))
    save(p)
    pf.sell_equity(p, TICKER, 101.0, quantity=5)

    restored = db.load_state()["portfolio"]
    assert restored["equity_positions"][TICKER]["quantity"] == 15
    assert restored["trade_history"][0]["quantity"] == 5
    assert restored["trade_history"][0]["pnl"] == pytest.approx(p["trade_history"][0]["pnl"])

    pf.sell_equity(with_autosave(restored), TICKER, 102.0, quantity=15)
    again = db.load_state()["portfolio"]
    assert again["equity_positions"] == {}
    assert [t["quantity"] for t in again["trade_history"]] == [5, 15]


def test_same_close_from_two_sessions_is_stored_once():
    save(open_equity(qty=20))
    first = with_autosave(db.load_state()["portfolio"])
    second = with_autosave(db.load_state()["portfolio"])

    pf.sell_equity(first, TICKER, 101.0)
    with pytest.raises(db.StaleStateError):
        pf.sell_equity(second, TICKER, 101.0)

    assert len(stored_trades()) == 1


def test_option_expiry_is_kept_for_positions_and_trades():
    p = pf.make_portfolio()
    pf.buy_option(p, "put", 54_000, BNF, IV, lots=2)
    expiry = datetime(2027, 1, 26).date()
    p["options_positions"][0]["expiry"] = expiry
    save(p)

    restored = with_autosave(db.load_state()["portfolio"])
    assert restored["options_positions"][0]["expiry"] == expiry
    pf.close_option(restored, 0, BNF, IV, lots=1)

    reloaded = db.load_state()["portfolio"]
    assert reloaded["options_positions"][0]["lots"] == 1
    assert reloaded["trade_history"][0]["expiry"] == expiry


def test_failed_write_is_atomic_and_retried(monkeypatch):
    p = open_equity(qty=20)
    save(p)

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as m:
        m.setattr(db, "_write_state", fail)
        pf.sell_equity(p, TICKER, 101.0)
        with pytest.raises(db.StorageError, match="disk full"):
            db.save_portfolio(p, 2_500_000, 0.0)

    assert stored_trades() == []
    assert TICKER in db.load_state()["portfolio"]["equity_positions"]

    db.save_portfolio(p, 2_500_000, 0.0)
    assert len(stored_trades()) == 1
