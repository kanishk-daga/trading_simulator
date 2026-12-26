"""Drive the real Streamlit script with fixed prices, to check the UI wiring."""

import pytest

import config
import database as db
import portfolio as pf

from conftest import (
    BNF, IV, TICKER, errors, open_equity, quantity_box, seed, start,
    stored_trades,
)


def open_quantity() -> int:
    return db.load_state()["portfolio"]["equity_positions"][TICKER]["quantity"]


def test_stop_loss_runs_while_halted_and_history_survives_restart(price):
    seed(open_equity(qty=20))
    price["equity"] = 97.0

    start()
    at = start()   # a new session, as after a restart

    [trade] = stored_trades()
    assert trade["close_reason"] == pf.CLOSE_STOP_LOSS
    assert at.session_state.portfolio["equity_positions"] == {}
    assert len(at.session_state.portfolio["trade_history"]) == 1


def test_stop_loss_runs_while_paused(price):
    seed(open_equity(qty=20), halted=False)
    at = start()
    assert at.session_state.portfolio["algo_running"] is False
    assert stored_trades() == []

    price["equity"] = 97.0
    at.run()

    assert [t["close_reason"] for t in stored_trades()] == [pf.CLOSE_STOP_LOSS]


def test_manual_form_sells_only_the_entered_quantity(price):
    uid = seed(open_equity(qty=20))["equity_positions"][TICKER]["uid"]
    at = start()

    quantity_box(at).set_value(5)
    at.button(key=f"manual_sell_{uid}_0").click()
    at.run()

    assert open_quantity() == 15
    assert [t["quantity"] for t in stored_trades()] == [5]
    # the Sell button was re-keyed, so a repeat of the old click has no target
    assert at.button(key=f"manual_sell_{uid}_1")
    with pytest.raises(KeyError):
        at.button(key=f"manual_sell_{uid}_0")


@pytest.mark.parametrize("quantity, message", [
    (0, "greater than zero"),
    (-3, "greater than zero"),
    (21, "more than the 20"),
])
def test_manual_form_shows_an_error_for_bad_quantity(price, quantity, message):
    uid = seed(open_equity(qty=20))["equity_positions"][TICKER]["uid"]
    at = start()

    quantity_box(at).set_value(quantity)
    at.button(key=f"manual_sell_{uid}_0").click()
    at.run()

    assert message in errors(at)
    assert open_quantity() == 20
    assert stored_trades() == []


def test_position_card_partial_then_full_sell(price):
    uid = seed(open_equity(qty=20))["equity_positions"][TICKER]["uid"]
    at = start()

    at.number_input(key=f"ie_sq_{uid}_0").set_value(8)
    at.button(key=f"ie_sb_{uid}_0").click()
    at.run()
    assert open_quantity() == 12

    at.number_input(key=f"ie_sq_{uid}_1").set_value(13)
    at.button(key=f"ie_sb_{uid}_1").click()
    at.run()
    assert "more than the 12" in errors(at)

    at.number_input(key=f"ie_sq_{uid}_1").set_value(12)
    at.button(key=f"ie_sb_{uid}_1").click()
    at.run()

    assert at.session_state.portfolio["equity_positions"] == {}
    assert [t["quantity"] for t in stored_trades()] == [8, 12]


def test_option_partial_close_from_the_ui(price):
    p = pf.make_portfolio()
    pf.buy_option(p, "call", 54_000, BNF, IV, lots=3)
    uid = seed(p)["options_positions"][0]["uid"]
    at = start()

    at.number_input(key=f"oc_lots_{uid}_0").set_value(1)
    at.button(key=f"oc_btn_{uid}_0").click()
    at.run()

    assert at.session_state.portfolio["options_positions"][0]["lots"] == 2
    assert [t["quantity"] for t in stored_trades()] == [config.BANKNIFTY_LOT_SIZE]
