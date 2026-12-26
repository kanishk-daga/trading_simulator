import math

import pytest

import portfolio as pf
from config import BANKNIFTY_LOT_SIZE, SLIPPAGE_PCT

from conftest import BNF, IV, open_equity

TICKER = "RELIANCE.NS"


def test_partial_sell_leaves_the_rest_open():
    p = open_equity(qty=20)
    entry = p["equity_positions"][TICKER]["avg_entry_price"]
    cash = p["equity_cash"]

    ok, msg = pf.sell_equity(p, TICKER, 110.0, quantity=5)

    assert ok, msg
    exit_price = 110.0 * (1 - SLIPPAGE_PCT)
    position = p["equity_positions"][TICKER]
    assert position["quantity"] == 15
    assert position["avg_entry_price"] == entry
    assert p["equity_cash"] == pytest.approx(cash + 5 * exit_price)
    [trade] = p["trade_history"]
    assert trade["quantity"] == 5
    assert trade["pnl"] == pytest.approx(5 * (exit_price - entry))
    assert trade["close_reason"] == pf.CLOSE_MANUAL


def test_full_quantity_closes_the_position():
    p = open_equity(qty=20)
    ok, _ = pf.sell_equity(p, TICKER, 110.0, quantity=20)
    assert ok
    assert TICKER not in p["equity_positions"]
    assert p["trade_history"][0]["quantity"] == 20


def test_pnl_and_cash_reconcile_across_partial_exits():
    p = open_equity(qty=20)
    start_cash = pf.make_portfolio()["equity_cash"]

    for price, qty in [(101.0, 3), (99.0, 7), (105.0, 10)]:
        assert pf.sell_equity(p, TICKER, price, quantity=qty)[0]

    assert TICKER not in p["equity_positions"]
    assert [t["quantity"] for t in p["trade_history"]] == [3, 7, 10]
    total_pnl = sum(t["pnl"] for t in p["trade_history"])
    assert p["equity_cash"] - start_cash == pytest.approx(total_pnl)
    assert len({t["trade_uid"] for t in p["trade_history"]}) == 3


@pytest.mark.parametrize("quantity, message", [
    (0, "greater than zero"),
    (-1, "greater than zero"),
    (21, "more than the 20"),
    (2.5, "whole number"),
    ("abc", "must be a number"),
    ("", "must be a number"),
    (math.nan, "must be a number"),
    (math.inf, "must be a number"),
    (True, "must be a number"),
])
def test_invalid_quantity_is_rejected_and_nothing_changes(quantity, message):
    p = open_equity(qty=20)
    cash = p["equity_cash"]

    ok, msg = pf.sell_equity(p, TICKER, 110.0, quantity=quantity)

    assert not ok
    assert message in msg
    assert p["equity_positions"][TICKER]["quantity"] == 20
    assert p["equity_cash"] == cash
    assert p["trade_history"] == []


def test_selling_twice_records_one_trade():
    p = open_equity(qty=20)
    assert pf.sell_equity(p, TICKER, 110.0)[0]
    ok, msg = pf.sell_equity(p, TICKER, 110.0)
    assert not ok and "No open position" in msg
    assert len(p["trade_history"]) == 1


@pytest.mark.parametrize("quantity", [0, -5, "abc"])
def test_manual_buy_rejects_bad_quantity_instead_of_auto_sizing(quantity):
    p = pf.make_portfolio()
    ok, _ = pf.buy_equity(p, TICKER, 100.0, manual=True, quantity=quantity)
    assert not ok
    assert p["equity_positions"] == {}


def test_option_partial_close_uses_lots():
    p = pf.make_portfolio()
    pf.buy_option(p, "call", 54_000, BNF, IV, lots=3)
    entry = p["options_positions"][0]["entry_premium"]

    ok, msg = pf.close_option(p, 0, BNF, IV, lots=1)

    assert ok, msg
    assert p["options_positions"][0]["lots"] == 2
    [trade] = p["trade_history"]
    assert trade["quantity"] == BANKNIFTY_LOT_SIZE
    assert trade["pnl"] == pytest.approx(BANKNIFTY_LOT_SIZE * (trade["exit_price"] - entry))


@pytest.mark.parametrize("lots", [0, -1, 4, 1.5])
def test_option_invalid_lots_rejected(lots):
    p = pf.make_portfolio()
    pf.buy_option(p, "call", 54_000, BNF, IV, lots=3)
    assert not pf.close_option(p, 0, BNF, IV, lots=lots)[0]
    assert p["options_positions"][0]["lots"] == 3
    assert p["trade_history"] == []
