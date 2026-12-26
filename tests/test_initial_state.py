"""A session opens paused: loading a page can never open a position."""

from datetime import datetime, timedelta

import pytest

import data_fetcher
import database as db
import portfolio as pf

from conftest import (
    TICKER, button, frame, open_equity, query, resume, seed, start, stored_trades,
)


@pytest.fixture
def bullish(price):
    """Every entry signal the strategy knows is firing."""
    price["signal"] = "buy"
    price["rsi"] = 70.0
    return price


def open_positions(at) -> int:
    p = at.session_state.portfolio
    return len(p["equity_positions"]) + len(p["options_positions"])


def overdue_forced_entries(at) -> None:
    at.session_state.app_start_time = datetime.now() - timedelta(minutes=30)


def test_fresh_session_cannot_create_a_position(bullish):
    at = start()
    overdue_forced_entries(at)
    at.run()
    at.run()

    assert at.session_state.portfolio["algo_running"] is False
    assert open_positions(at) == 0
    assert query("SELECT * FROM open_positions") == [] and stored_trades() == []
    assert any("Strategy paused" in c.value for c in at.caption)


def test_resume_is_what_allows_entries(bullish):
    at = start()
    resume(at)
    assert open_positions(at) > 0


def test_restored_session_is_paused_even_if_the_last_one_was_running(bullish):
    seed(open_equity(ticker="TCS.NS"), halted=False)
    first = start()
    resume(first)

    second = start()

    assert second.session_state.portfolio["algo_running"] is False


def test_pause_takes_effect_before_the_strategy_runs_again(price):
    at = start()
    resume(at)
    price["signal"] = "buy"          # would be bought on the next run
    price["rsi"] = 70.0

    button(at, "⏸ Pause").click()
    at.run()

    assert open_positions(at) == 0


def test_resume_does_not_immediately_force_a_trade(price):
    at = start()
    overdue_forced_entries(at)       # the page has been open for half an hour
    resume(at)
    assert open_positions(at) == 0


def test_no_entry_on_a_stale_quote_and_one_stale_symbol_is_not_a_simulation(
        price, monkeypatch):
    def equities():
        frames = {}
        for ticker, stale in ((TICKER, False), ("TCS.NS", True)):
            df = data_fetcher._add_indicators(frame(100.0))
            df["signal"] = "buy"
            df.attrs["stale"] = stale
            frames[ticker] = df
        return frames

    monkeypatch.setattr(data_fetcher, "fetch_equity_data", equities)
    monkeypatch.setattr(data_fetcher, "is_data_stale",
                        lambda df, max_minutes=5: df.attrs.get("stale", False))
    at = start()
    resume(at)

    assert at.session_state.sim_mode is False
    assert list(at.session_state.portfolio["equity_positions"]) == [TICKER]
    assert at.session_state.portfolio["price_sources"]["TCS.NS"] == pf.PRICE_LAST_KNOWN
    assert db.load_state()["portfolio"]["equity_positions"].keys() == {TICKER}
