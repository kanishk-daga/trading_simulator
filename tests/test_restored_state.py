"""After exits on load, everything shown must be the saved post-exit state."""

import pytest

import database as db
import portfolio as pf
from utils import format_inr

from conftest import (
    BNF, IV, TICKER, age, open_equity, save, seed, start, with_autosave,
)


def due_to_exit() -> dict:
    """An equity position below its stop and an option past its time limit."""
    p = open_equity(qty=2000)
    pf.buy_option(p, "call", 54_000, BNF, IV, lots=2)
    age(p["options_positions"][0], minutes=10)
    return p


@pytest.fixture
def reloads(monkeypatch):
    calls = []
    real = db.refresh_from_disk

    def spy(portfolio):
        calls.append(1)
        real(portfolio)

    monkeypatch.setattr(db, "refresh_from_disk", spy)
    return calls


def test_banner_and_metrics_show_the_post_exit_database_state(price, reloads):
    before = seed(due_to_exit())
    old_cash = before["equity_cash"] + before["options_cash"]
    price["equity"] = 90.0

    at = start()

    stored = db.load_state()["portfolio"]
    cash = stored["equity_cash"] + stored["options_cash"]
    assert stored["equity_positions"] == {} and stored["options_positions"] == []
    assert reloads == [1]

    [banner] = [s.value for s in at.success if "Session restored" in s.value]
    assert f"Cash: {format_inr(cash)}" in banner
    assert f"Portfolio: {format_inr(cash)}" in banner
    assert f"Total P&L: ₹{cash - 2_500_000:,.0f}" in banner
    assert "Open: 0 equity, 0 option" in banner and "2 trades" in banner
    assert format_inr(old_cash) not in banner

    assert next(m for m in at.metric if m.label == "Cash").value == format_inr(cash)
    shown = at.session_state.portfolio
    for key in ("equity_cash", "options_cash", "revision"):
        assert shown[key] == stored[key]
    assert [t["pnl"] for t in shown["trade_history"]] == [t["pnl"] for t in stored["trade_history"]]


def test_no_reload_when_nothing_exited(price, reloads):
    seed(open_equity())
    start()
    assert reloads == []


def test_refresh_from_disk_replaces_stale_memory():
    p = with_autosave(open_equity(qty=20))
    save(p)
    p["equity_cash"] = 1.0
    p["equity_positions"] = {}
    p["algo_running"] = True

    db.refresh_from_disk(p)

    assert p["equity_positions"][TICKER]["quantity"] == 20
    assert p["equity_cash"] == pytest.approx(db.load_state()["portfolio"]["equity_cash"])
    assert p["algo_running"] is True and p["on_change"]   # session-only keys survive
