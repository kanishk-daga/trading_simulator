import pytest

import portfolio as pf

from conftest import BNF, IV, age, market, open_equity

TICKER = "RELIANCE.NS"

STATES = [
    pytest.param({"algo_running": False}, id="paused"),
    pytest.param({"algo_running": True, "trading_halted": True}, id="halted"),
    pytest.param({"algo_running": False, "trading_halted": True}, id="paused-and-halted"),
]


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("price, reason", [
    (97.0, pf.CLOSE_STOP_LOSS),
    (106.0, pf.CLOSE_TAKE_PROFIT),
])
def test_price_exits_fire_while_entries_are_disabled(state, price, reason):
    p = open_equity()
    p.update(state)

    [trade] = pf.run_protective_exits(p, market(price), None, IV)

    assert trade["close_reason"] == reason
    assert p["equity_positions"] == {}


@pytest.mark.parametrize("state", STATES)
def test_time_limit_fires_while_entries_are_disabled(state):
    p = open_equity()
    p.update(state)
    age(p["equity_positions"][TICKER], minutes=31)

    [trade] = pf.run_protective_exits(p, market(100.0), None, IV)

    assert trade["close_reason"] == pf.CLOSE_TIME_LIMIT


@pytest.mark.parametrize("state", STATES)
def test_option_stop_loss_fires_while_entries_are_disabled(state):
    p = pf.make_portfolio()
    p["price_sources"] = {pf.BANKNIFTY_KEY: pf.PRICE_LIVE}
    pf.buy_option(p, "call", 54_000, BNF, IV)
    p.update(state)

    [trade] = pf.run_protective_exits(p, {}, BNF - 3_000, IV)

    assert trade["close_reason"] == pf.CLOSE_STOP_LOSS
    assert p["options_positions"] == []


def test_exit_is_not_repeated_on_the_next_refresh():
    p = open_equity()
    p["trading_halted"] = True
    pf.run_protective_exits(p, market(97.0), None, IV)
    assert pf.run_protective_exits(p, market(97.0), None, IV) == []
    assert len(p["trade_history"]) == 1


def test_position_inside_its_limits_is_repriced_and_kept():
    p = open_equity()
    p["trading_halted"] = True
    assert pf.run_protective_exits(p, market(101.0), None, IV) == []
    assert p["equity_positions"][TICKER]["current_price"] == 101.0


def test_option_stays_open_without_a_bank_nifty_price():
    p = pf.make_portfolio()
    pf.buy_option(p, "call", 54_000, BNF, IV)
    age(p["options_positions"][0], minutes=10)
    assert pf.run_protective_exits(p, {}, None, IV) == []
    assert len(p["options_positions"]) == 1


def test_halt_blocks_every_way_of_adding_exposure():
    p = open_equity()
    p["trading_halted"] = True

    assert not pf.strategy_active(p)
    assert not pf.buy_equity(p, "TCS.NS", 100.0)[0]
    assert not pf.avg_down_equity(p, TICKER, 98.5)[0]
    assert not pf.buy_option(p, "call", 54_000, BNF, IV)[0]
    assert pf.sell_equity(p, TICKER, 100.0, quantity=1)[0]   # reducing is allowed


@pytest.mark.parametrize("bnf_price", [BNF, None])
def test_kill_switch_closes_everything_and_stays_halted(bnf_price):
    p = open_equity()
    pf.buy_option(p, "call", 54_000, BNF, IV)
    p["algo_running"] = False

    messages = pf.kill_all(p, market(100.0), bnf_price, IV)

    assert len(messages) == 2
    assert p["equity_positions"] == {} and p["options_positions"] == []
    assert p["trading_halted"]
    assert {t["close_reason"] for t in p["trade_history"]} == {pf.CLOSE_KILL_SWITCH}


def test_sell_all_keeps_the_halt_state():
    p = open_equity()
    p["trading_halted"] = True
    pf.sell_all_equity(p, market(100.0))
    assert p["trading_halted"]
    assert p["trade_history"][0]["close_reason"] == pf.CLOSE_SELL_ALL
