"""A renamed or delisted symbol goes quiet and is never traded or simulated."""

import logging
import socket

import numpy as np
import pandas as pd
import pytest
import yfinance

import config
import data_fetcher

from conftest import TICKER, resume, start

GOOD, GONE = "GOOD.NS", "GONE.NS"


@pytest.fixture
def feed(monkeypatch):
    """Fake Yahoo batch download. feed["dead"] symbols come back empty."""
    state = {"dead": {GONE}, "requests": []}

    def download(tickers, **kwargs):
        state["requests"].append(list(tickers))
        fields = ["Open", "High", "Low", "Close", "Volume"]
        index = pd.date_range("2026-12-21 09:15", periods=30, freq="min", tz="Asia/Kolkata")
        data = pd.DataFrame(100.0, index=index,
                            columns=pd.MultiIndex.from_product([tickers, fields]))
        for ticker in tickers:
            if ticker in state["dead"]:
                data[ticker] = np.nan
        return data

    monkeypatch.setattr(yfinance, "download", download)
    monkeypatch.setattr(data_fetcher, "EQUITY_TICKERS", [GOOD, GONE])
    return state


def fetch(times: int = 1) -> dict:
    for _ in range(times):
        data_fetcher.fetch_equity_data.clear()   # bypass Streamlit's cache
        result = data_fetcher.fetch_equity_data()
    return result


def test_dead_symbol_is_dropped_after_repeated_misses_with_one_warning(feed, caplog):
    with caplog.at_level(logging.WARNING, logger="data_fetcher"):
        result = fetch(times=8)

    assert list(result) == [GOOD]
    assert feed["requests"] == [[GOOD, GONE]] * 3 + [[GOOD]] * 5
    assert data_fetcher.disabled_tickers() == [GONE]
    assert [r for r in caplog.records if GONE in r.getMessage()].__len__() == 1


def test_dead_symbol_is_never_simulated(feed):
    simulated = data_fetcher.apply_simulation_bars(fetch())
    assert list(simulated) == [GOOD]


def test_symbol_is_retried_later_and_can_recover(feed, monkeypatch):
    fetch(times=3)
    now = data_fetcher.time.monotonic()
    monkeypatch.setattr(data_fetcher.time, "monotonic",
                        lambda: now + config.DISABLED_RETRY_S + 1)
    feed["dead"] = set()

    assert set(fetch()) == {GOOD, GONE}
    assert data_fetcher.disabled_tickers() == []


def test_a_feed_outage_disables_nothing(feed):
    feed["dead"] = {GOOD, GONE}
    assert fetch(times=6) == {}
    assert data_fetcher.disabled_tickers() == []


def test_watchlist_uses_the_renamed_symbol():
    assert "TATAMOTORS.NS" not in config.EQUITY_TICKERS
    assert "TMPV.NS" in config.EQUITY_TICKERS


def test_symbols_without_quotes_are_never_bought(price):
    price["signal"] = "buy"      # the offline feed quotes only one symbol
    at = start()
    resume(at)
    assert list(at.session_state.portfolio["equity_positions"]) == [TICKER]


def test_tests_cannot_reach_a_broker_or_the_network():
    assert config.KOTAK_ENABLED is False and data_fetcher.KOTAK_ENABLED is False
    assert data_fetcher.fetch_kotak_option_chain(54_000.0) is None
    with socket.socket() as sock:
        with pytest.raises(AssertionError, match="network"):
            sock.connect(("192.0.2.1", 443))   # reserved documentation address
