"""Shared fixtures. No test touches the network, a broker or the real trading_data.db."""

import hashlib
import os
import socket
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import pandas as pd
import pytest
import streamlit_autorefresh
import yfinance
from streamlit.testing.v1 import AppTest

import config
import data_fetcher
import database as db
import portfolio as pf
import utils

REAL_IS_DATA_STALE = data_fetcher.is_data_stale   # before any fixture replaces it
IV = 0.15
BNF = 54_000.0
ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "app.py")
TICKER = "RELIANCE.NS"   # first in the watchlist, so selected by default


def digest(path) -> str | None:
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


# ── the live database is never opened, not even to check it ───────────────────

LIVE_DB = ROOT / "trading_data.db"
PROTECTED = [LIVE_DB]
blocked_access: list[str] = []


def _guard(event: str, args: tuple) -> None:
    """Audit hook: refuse to open or connect to a protected file."""
    if event not in ("open", "sqlite3.connect") or not args:
        return
    if not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    target = unquote(os.fsdecode(args[0]))
    if not target.startswith("file:"):
        target = os.path.abspath(target)
    target = target.replace("\\", "/").lower()
    if any(path.as_posix().lower() in target for path in PROTECTED):
        blocked_access.append(f"{event}: {target}")
        raise PermissionError(f"tests must not open {target}")


sys.addaudithook(_guard)


def _metadata(path: Path):
    """Size and modification time, read without opening the file."""
    return (path.stat().st_size, path.stat().st_mtime_ns) if path.exists() else None


@pytest.fixture(autouse=True, scope="session")
def live_database_never_opened():
    before = _metadata(LIVE_DB)
    yield
    assert not blocked_access, f"a test tried to open the live database: {blocked_access}"
    assert _metadata(LIVE_DB) == before, "the live database changed during the tests"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def no_network(*args, **kwargs):
        raise AssertionError("tests must not call Yahoo Finance")

    monkeypatch.setattr(yfinance, "download", no_network)
    # Never log in to a broker, even on a machine that has real credentials.
    monkeypatch.setattr(config, "KOTAK_ENABLED", False)
    monkeypatch.setattr(data_fetcher, "KOTAK_ENABLED", False)
    connect = socket.socket.connect

    def loopback_only(sock, address):   # asyncio uses a local socket pair on Windows
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"tests must not open network connections: {address}")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", loopback_only)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "BACKUP_DIR", str(tmp_path / "backups"))
    data_fetcher._misses.clear()
    data_fetcher._disabled_until.clear()


def frame(price: float, bars: int = 30) -> pd.DataFrame:
    """Flat OHLCV bars: no crossover, RSI undefined, so no strategy signal."""
    index = pd.date_range("2026-01-05 09:15", periods=bars, freq="min", tz="Asia/Kolkata")
    return pd.DataFrame(
        {"Open": price, "High": price, "Low": price, "Close": price, "Volume": 1000.0},
        index=index,
    )


def market(price: float, ticker: str = "RELIANCE.NS") -> dict:
    return {ticker: frame(price)}


def open_equity(qty: int = 20, price: float = 100.0, ticker: str = "RELIANCE.NS") -> dict:
    portfolio = pf.make_portfolio()
    # Current quotes, as the app records them on a live refresh.
    portfolio["price_sources"] = {ticker: pf.PRICE_LIVE, pf.BANKNIFTY_KEY: pf.PRICE_LIVE}
    ok, msg = pf.buy_equity(portfolio, ticker, price, manual=True, quantity=qty)
    assert ok, msg
    return portfolio


def age(position: dict, minutes: int) -> None:
    position["entry_time"] = datetime.now() - timedelta(minutes=minutes)


def save(portfolio: dict) -> None:
    """Seed the database with *portfolio*, adopting the current revision."""
    portfolio["revision"] = db.load_state()["revision"]
    db.save_portfolio(portfolio, 2_500_000, 0.0)


def with_autosave(portfolio: dict) -> dict:
    portfolio["on_change"] = lambda p: db.save_portfolio(p, 2_500_000, 0.0)
    return portfolio


def query(sql: str, path: str | None = None) -> list[dict]:
    conn = sqlite3.connect(path or db.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def execute(sql: str, path: str | None = None) -> None:
    conn = sqlite3.connect(path or db.DB_PATH)
    try:
        conn.executescript(sql)
    finally:
        conn.close()


def stored_trades() -> list[dict]:
    return query("SELECT * FROM trade_history ORDER BY trade_id")


# ── driving the real Streamlit script (in-process: no server, no browser) ─────

@pytest.fixture
def price(monkeypatch):
    """
    Offline market that is open and fresh. Set price["equity"] to move it,
    price["signal"] to force a strategy signal, price["open"] to close the market,
    price["rsi"] to set the Bank Nifty RSI (undefined by default: no option signal).
    """
    current = {"equity": 100.0, "signal": None, "open": True, "rsi": float("nan")}

    def equities():
        df = data_fetcher._add_indicators(frame(current["equity"]))
        if current["signal"]:
            df["signal"] = current["signal"]
        return {TICKER: df}

    def banknifty():
        df = frame(BNF)
        df["RSI"] = current["rsi"]
        return df

    monkeypatch.setattr(data_fetcher, "fetch_equity_data", equities)
    monkeypatch.setattr(data_fetcher, "fetch_banknifty_data", banknifty)
    monkeypatch.setattr(data_fetcher, "is_data_stale", lambda df, max_minutes=5: False)
    # "Simulated" prices stay at the value the test set (no random walk).
    monkeypatch.setattr(data_fetcher, "apply_simulation_bars", lambda data: data)
    monkeypatch.setattr(data_fetcher, "apply_simulation_bar_bnf", lambda df: df)
    monkeypatch.setattr(utils, "is_market_open", lambda: current["open"])
    monkeypatch.setattr(streamlit_autorefresh, "st_autorefresh", lambda **kwargs: 0)
    return current


def start() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    return at


def seed(portfolio: dict, halted: bool = True) -> dict:
    """Save a portfolio; halted by default so the algo adds no trades of its own."""
    portfolio["trading_halted"] = halted
    save(portfolio)
    return portfolio


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


def resume(at: AppTest) -> None:
    button(at, "▶ Resume").click()
    at.run()
    assert not at.exception, at.exception


def quantity_box(at: AppTest):
    return next(n for n in at.number_input if n.label == "Quantity")


def errors(at: AppTest) -> str:
    return " ".join(e.value for e in at.error)


def warnings_shown(at: AppTest) -> str:
    return " ".join(w.value for w in at.warning)
