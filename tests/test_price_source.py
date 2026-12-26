"""Every exit records whether it used a live, last-known or simulated price."""

import pytest

import database as db
import portfolio as pf

from conftest import (
    BNF, IV, TICKER, button, market, open_equity, save, seed, start, stored_trades,
    warnings_shown, with_autosave,
)


def both_open() -> dict:
    p = open_equity()
    pf.buy_option(p, "call", 54_000, BNF, IV)
    return p


@pytest.mark.parametrize("source", [pf.PRICE_LIVE, pf.PRICE_LAST_KNOWN, pf.PRICE_SIMULATED])
def test_source_is_stored_with_the_trade(source):
    p = with_autosave(both_open())
    p["price_sources"] = {TICKER: source, pf.BANKNIFTY_KEY: source}
    save(p)

    pf.kill_all(p, market(100.0), BNF, IV)

    assert [t["price_source"] for t in stored_trades()] == [source, source]
    reloaded = db.load_state()["portfolio"]["trade_history"]
    assert {t["price_source"] for t in reloaded} == {source}


def test_source_is_never_assumed_live():
    p = both_open()
    del p["price_sources"]          # nothing recorded this run
    assert pf.non_live_positions(p) == [
        f"{TICKER}: last_known", "BANKNIFTY CALL 54000: last_known"]
    pf.kill_all(p, market(100.0), BNF, IV)
    assert {t["price_source"] for t in p["trade_history"]} == {pf.PRICE_LAST_KNOWN}


def test_kill_switch_without_a_spot_price_is_last_known():
    p = both_open()
    p["price_sources"] = {TICKER: pf.PRICE_LIVE, pf.BANKNIFTY_KEY: pf.PRICE_LIVE}
    pf.kill_all(p, market(100.0), None, IV)
    assert {t["asset_type"]: t["price_source"] for t in p["trade_history"]} == {
        "equity": pf.PRICE_LIVE, "option": pf.PRICE_LAST_KNOWN}


def emergency_exit(at):
    button(at, "🚨 Emergency Exit").click()
    at.run()
    shown_before = warnings_shown(at)
    at.checkbox(key="emergency_chk").check()
    at.button(key="emergency_exec").click()
    at.run()
    assert not at.exception
    return shown_before


def test_emergency_exit_warns_on_simulated_prices(price):
    price["open"] = False
    seed(both_open())
    at = start()

    shown_before = emergency_exit(at)

    assert "No live price" in shown_before and "simulated" in shown_before
    assert "did not use live prices" in warnings_shown(at)
    assert {t["price_source"] for t in stored_trades()} == {pf.PRICE_SIMULATED}


def test_emergency_exit_warns_when_a_quote_is_missing(price):
    seed(open_equity(ticker="TCS.NS"))     # the offline feed has no TCS quote
    at = start()

    shown_before = emergency_exit(at)

    assert "TCS.NS: last_known" in shown_before
    assert "last known price" in warnings_shown(at)
    assert [t["price_source"] for t in stored_trades()] == [pf.PRICE_LAST_KNOWN]


def test_no_price_warning_with_live_prices(price):
    seed(both_open())
    at = start()

    shown_before = emergency_exit(at)

    assert "No live price" not in shown_before
    assert "did not use live prices" not in warnings_shown(at)
    assert {t["price_source"] for t in stored_trades()} == {pf.PRICE_LIVE}


def test_disclaimer_is_shown(price):
    at = start()
    assert any("Paper trading only" in i.value for i in at.info)
