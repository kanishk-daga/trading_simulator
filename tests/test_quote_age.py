"""
Protection needs a quote no more than five minutes old. Older quotes stay usable
for display and manual trades only. These tests use the real age check.
"""

from datetime import datetime, timedelta

import pandas as pd
import pytest

import data_fetcher
import database as db
import portfolio as pf

from conftest import (
    BNF, IV, REAL_IS_DATA_STALE, TICKER, button, frame, open_equity, quantity_box,
    query, seed, start, stored_trades, warnings_shown,
)

FRESH_TICKER = "TCS.NS"   # one current quote keeps the app out of simulation mode


def aged(price: float, minutes: float) -> pd.DataFrame:
    df = frame(price)
    end = pd.Timestamp.now(tz="Asia/Kolkata") - timedelta(minutes=minutes)
    df.index = pd.date_range(end=end, periods=len(df), freq="min")
    return df


@pytest.fixture
def quotes(price, monkeypatch):
    """Set quotes["age"] (minutes) for RELIANCE and Bank Nifty; price["equity"] moves it."""
    current = {"age": 0.0, "price": price}

    def equities():
        return {
            TICKER: data_fetcher._add_indicators(aged(price["equity"], current["age"])),
            FRESH_TICKER: data_fetcher._add_indicators(aged(100.0, 0)),
        }

    def banknifty():
        df = aged(BNF, current["age"])
        df["RSI"] = float("nan")
        return df

    monkeypatch.setattr(data_fetcher, "fetch_equity_data", equities)
    monkeypatch.setattr(data_fetcher, "fetch_banknifty_data", banknifty)
    monkeypatch.setattr(data_fetcher, "is_data_stale", REAL_IS_DATA_STALE)
    return current


@pytest.mark.parametrize("minutes, stale", [
    (0, False), (4.9, False), (5.1, True), (60, True), (24 * 60, True),
    (-0.5, False),          # small clock difference
    (-330, True),           # e.g. local time read as UTC: age cannot be trusted
])
def test_five_minute_limit(minutes, stale):
    assert REAL_IS_DATA_STALE(aged(100.0, minutes)) is stale


def holding(low_stop: bool = False) -> None:
    """5,000 shares and today's mark: a fall to 70 is a 6% day."""
    p = open_equity(qty=5_000)
    if low_stop:
        p["equity_positions"][TICKER]["stop_loss"] = 1.0
    seed(p, halted=False)


def stored() -> dict:
    return db.load_state()["portfolio"]


@pytest.mark.parametrize("age, exits", [(4, True), (6, False)])
def test_stop_loss_needs_a_quote_within_five_minutes(quotes, age, exits):
    holding()
    quotes["age"], quotes["price"]["equity"] = age, 90.0

    at = start()

    assert at.session_state.sim_mode is False
    assert (stored_trades() != []) is exits
    assert (f"{TICKER} (stale quote)" in warnings_shown(at)) is not exits


@pytest.mark.parametrize("age, halts", [(4, True), (6, False)])
def test_daily_loss_needs_a_quote_within_five_minutes(quotes, age, halts):
    holding(low_stop=True)
    start()                                      # today's mark, from current quotes
    quotes["age"], quotes["price"]["equity"] = age, 70.0

    at = start()

    assert stored()["trading_halted"] is halts
    text = warnings_shown(at)
    assert ("Daily-loss protection is waiting for a current quote" in text) is not halts
    assert ("no more than 5 minutes old" in text) is not halts


def test_opening_equity_is_not_taken_from_a_stale_quote(quotes):
    holding(low_stop=True)
    quotes["age"] = 30
    start()
    assert query("SELECT * FROM day_baseline") == []


def test_existing_halt_stays_when_quotes_go_stale(quotes):
    holding(low_stop=True)
    start()
    quotes["price"]["equity"] = 70.0
    start()
    assert stored()["trading_halted"]
    quotes["age"], quotes["price"]["equity"] = 30, 100.0

    at = start()
    at.run()

    assert stored()["trading_halted"] and at.session_state.portfolio["trading_halted"]


# ── manual actions still work on a stale quote, with a warning ────────────────

def confirm(at, opener: str, checkbox: str, execute: str) -> None:
    button(at, opener).click()
    at.run()
    at.checkbox(key=checkbox).check()
    at.button(key=execute).click()
    at.run()


def manual_sell(at) -> None:
    quantity_box(at).set_value(5_000)
    button(at, "Sell").click()
    at.run()


def option_close(at) -> None:
    next(n for n in at.number_input if n.label == "Close lots").set_value(1)
    button(at, "Close").click()
    at.run()


@pytest.mark.parametrize("action, label, closed", [
    pytest.param(manual_sell, "Manual Sell", [TICKER], id="sell"),
    pytest.param(option_close, "Manual close", ["BANKNIFTY_CALL"], id="close"),
    pytest.param(lambda at: confirm(at, "📤 Sell All Equity", "sell_all_chk", "sell_all_exec"),
                 "Sell All Equity", [TICKER], id="sell-all"),
    pytest.param(lambda at: confirm(at, "🚨 Emergency Exit", "emergency_chk", "emergency_exec"),
                 "Emergency Exit", [TICKER, "BANKNIFTY_CALL"], id="emergency"),
])
def test_manual_action_on_a_stale_quote_warns_and_protection_stays_off(
        quotes, action, label, closed):
    p = open_equity(qty=5_000)
    p["equity_positions"][TICKER]["stop_loss"] = 1.0
    ok, msg = pf.buy_option(p, "call", 54_000, BNF, IV)
    assert ok, msg
    seed(p, halted=False)
    start()                                      # today's mark, from current quotes
    quotes["age"], quotes["price"]["equity"] = 30, 70.0
    at = start()

    action(at)

    assert not at.exception, at.exception
    assert f"{label} did not use live prices" in warnings_shown(at)
    trades = stored_trades()
    assert len(trades) == len(closed)
    assert {t["price_source"] for t in trades} == {pf.PRICE_LAST_KNOWN}
    # Cash now includes a stale fill, so it cannot raise a halt, even once
    # quotes are current again.
    assert stored()["simulated_fill"]
    quotes["age"] = 0
    again = start()
    if label != "Emergency Exit":                # which halts by itself
        assert not stored()["trading_halted"]
    assert "a trade filled without a current quote" in warnings_shown(again)


def test_aged_helper_is_recent():
    assert datetime.now().astimezone() - aged(1.0, 0).index[-1] < timedelta(seconds=5)
