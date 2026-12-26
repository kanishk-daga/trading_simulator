"""A session holding old state must not overwrite newer data."""

import pytest

import database as db
import portfolio as pf

from conftest import (
    TICKER, button, errors, open_equity, query, quantity_box, save, seed, start,
    stored_trades, with_autosave,
)


def snapshot() -> dict:
    return {table: query(f"SELECT * FROM {table}")
            for table in ("portfolio_state", "open_positions", "trade_history",
                          "portfolio_analytics", "db_revision")}


def test_second_session_cannot_write_stale_state():
    save(open_equity(qty=20))
    first = with_autosave(db.load_state()["portfolio"])
    second = db.load_state()["portfolio"]

    pf.sell_equity(first, TICKER, 110.0, quantity=5)
    newer = snapshot()

    second["equity_cash"] = 1.0
    second["equity_positions"] = {}
    with pytest.raises(db.StaleStateError):
        db.save_portfolio(second, 1.0, 0.0)
    with pytest.raises(db.StaleStateError):
        db.save_analytics(1, 0, 0, 1, second["revision"])
    with pytest.raises(db.StaleStateError):
        db.reset_simulation(second["revision"])

    assert snapshot() == newer

    reloaded = db.load_state()["portfolio"]     # recovery: load, then write
    db.save_portfolio(reloaded, 2_500_000, 0.0)
    assert reloaded["equity_positions"][TICKER]["quantity"] == 15


def test_state_without_a_revision_is_rejected():
    save(open_equity())
    with pytest.raises(db.StaleStateError):
        db.save_portfolio(pf.make_portfolio(), 2_500_000, 0.0)


def test_stale_tab_is_stopped_before_it_can_trade(price):
    uid = seed(open_equity(qty=20))["equity_positions"][TICKER]["uid"]
    tab_a, tab_b = start(), start()

    quantity_box(tab_a).set_value(5)
    tab_a.button(key=f"manual_sell_{uid}_0").click()
    tab_a.run()
    newer = snapshot()

    quantity_box(tab_b).set_value(20)   # tab B still shows 20 shares
    tab_b.button(key=f"manual_sell_{uid}_0").click()
    tab_b.run()

    assert "out of date" in errors(tab_b)
    assert snapshot() == newer
    assert [t["quantity"] for t in stored_trades()] == [5]

    button(tab_b, "🔄 Reload from database").click()
    tab_b.run()
    assert tab_b.session_state.portfolio["equity_positions"][TICKER]["quantity"] == 15


def test_idle_stale_tab_is_stopped_on_its_next_refresh(price):
    seed(open_equity(qty=20))
    tab = start()

    other = db.load_state()["portfolio"]
    db.save_portfolio(other, 2_500_000, 0.0)   # another session saves
    tab.run()                                  # no click, nothing to write

    assert "out of date" in errors(tab)
    assert [b.label for b in tab.button] == ["🔄 Reload from database"]
