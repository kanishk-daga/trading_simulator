"""A database problem must stop the app, never replace or overwrite the data."""

import sqlite3
from pathlib import Path

import pytest

import database as db
import portfolio as pf

from conftest import (
    TICKER, button, digest, errors, execute, open_equity, quantity_box, save, seed,
    start, stored_trades,
)


def seeded() -> None:
    p = open_equity(qty=20)
    pf.sell_equity(p, TICKER, 101.0, quantity=1)
    save(p)


def garbage():
    Path(db.DB_PATH).write_bytes(b"this is not a database" * 100)


def empty():
    Path(db.DB_PATH).write_bytes(b"")


def unrelated():
    execute("CREATE TABLE notes (body TEXT); INSERT INTO notes VALUES ('keep me');")


def newer():
    seeded()
    execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")


def missing_cash_record():
    seeded()
    execute("DELETE FROM portfolio_state")


def null_cash():
    seeded()
    execute("UPDATE portfolio_state SET cash_equity = NULL")


def text_price():
    seeded()
    execute("UPDATE open_positions SET entry_price = 'abc'")


def bad_timestamp():
    seeded()
    execute("UPDATE trade_history SET timestamp = 'yesterday'")


def unknown_asset():
    seeded()
    execute("UPDATE open_positions SET asset_type = 'future'")


def missing_table():
    seeded()
    execute("DROP TABLE trade_history")


def bad_baseline():
    seeded()
    execute("INSERT OR REPLACE INTO day_baseline (id, trading_date, equity) "
            "VALUES (1, 'yesterday', 5)")


DAMAGE = [bad_baseline, garbage, empty, unrelated, newer, missing_cash_record, null_cash, text_price,
          bad_timestamp, unknown_asset, missing_table]


@pytest.mark.parametrize("damage", DAMAGE)
def test_failed_load_cannot_overwrite_the_database(damage):
    damage()
    before = digest(db.DB_PATH)

    with pytest.raises(db.StorageError):
        db.load_state()

    fresh = pf.make_portfolio()   # what a fail-open app would save over it
    fresh["revision"] = 0
    if damage in (garbage, empty, unrelated, missing_table):
        with pytest.raises(db.StorageError):
            db.save_portfolio(fresh, 2_500_000, 0.0)
    assert digest(db.DB_PATH) == before


@pytest.mark.parametrize("damage", [garbage, empty, null_cash, newer])
def test_app_stops_on_a_database_it_cannot_load(damage, price):
    damage()
    before = digest(db.DB_PATH)

    at = start()
    at.run()   # another refresh must not retry its way into a fresh database

    assert "Database problem" in errors(at)
    assert [b.label for b in at.button] == ["🔄 Reload from database"]
    assert "portfolio" not in at.session_state
    assert digest(db.DB_PATH) == before


def test_read_errors_are_raised_not_defaulted():
    garbage()
    for read in (db.get_last_save_time, db.get_all_time_pnl, db.get_analytics_history):
        with pytest.raises(db.StorageError):
            read()


def test_a_database_removed_mid_session_is_not_recreated():
    p = open_equity()
    save(p)
    Path(db.DB_PATH).unlink()

    with pytest.raises(db.StorageError):
        db.check_current(p["revision"])
    with pytest.raises(db.StorageError):
        db.save_portfolio(p, 2_500_000, 0.0)
    assert not Path(db.DB_PATH).exists()


def test_write_failure_stops_the_app(price, monkeypatch):
    uid = seed(open_equity(qty=20))["equity_positions"][TICKER]["uid"]
    at = start()
    before = digest(db.DB_PATH)

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as m:
        m.setattr(db, "_write_state", fail)
        quantity_box(at).set_value(5)
        at.button(key=f"manual_sell_{uid}_0").click()
        at.run()

    assert "Database problem" in errors(at)
    assert "NOT saved" in " ".join(w.value for w in at.warning)
    assert digest(db.DB_PATH) == before

    price["equity"] = 97.0   # the fault is gone, but the session stays stopped
    at.run()
    assert stored_trades() == [] and digest(db.DB_PATH) == before

    button(at, "🔄 Reload from database").click()
    at.run()
    assert not at.exception
    assert [t["close_reason"] for t in stored_trades()] == [pf.CLOSE_STOP_LOSS]
