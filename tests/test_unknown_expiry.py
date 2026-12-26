"""An expiry that was never recorded stays unknown. It is not guessed."""

import sys
from datetime import date

import pytest

import database as db
import portfolio as pf
import remediate_expiry
from config import OPT_SPREAD_PCT

from conftest import (
    BNF, IV, age, digest, execute, query, save, seed, start, stored_trades,
    warnings_shown, with_autosave,
)


def make_legacy_option() -> None:
    """A saved option as the original schema left it: no expiry, no id."""
    p = pf.make_portfolio()
    pf.buy_option(p, "put", 54_000, BNF, IV)
    p["options_positions"][0]["current_premium"] = 123.0
    seed(p)
    execute("UPDATE open_positions SET expiry = NULL, position_uid = NULL")


def stored_expiries() -> list:
    return [r["expiry"] for r in query("SELECT expiry FROM open_positions")]


def test_unknown_expiry_is_loaded_and_saved_as_unknown():
    make_legacy_option()

    p = db.load_state()["portfolio"]
    assert p["options_positions"][0]["expiry"] is None
    db.save_portfolio(p, 2_500_000, 0.0)

    assert stored_expiries() == [None]


def test_no_automatic_exit_or_repricing_without_an_expiry():
    make_legacy_option()
    p = db.load_state()["portfolio"]
    age(p["options_positions"][0], minutes=60)

    assert pf.run_protective_exits(p, {}, BNF + 5_000, IV) == []   # far past its stop

    [position] = p["options_positions"]
    assert position["current_premium"] == 123.0
    assert pf.options_positions_value([position], BNF + 5_000, IV) == pytest.approx(123.0 * 15)
    assert pf.unknown_expiry_positions(p) == ["BANKNIFTY PUT 54000"]


@pytest.mark.parametrize("close", [
    lambda p: pf.close_option(p, 0, BNF, IV),
    lambda p: pf.kill_all(p, {}, BNF, IV),
], ids=["manual", "kill-switch"])
def test_closing_uses_the_last_known_premium_and_records_no_expiry(close):
    make_legacy_option()
    p = with_autosave(db.load_state()["portfolio"])
    p["price_sources"] = {pf.BANKNIFTY_KEY: pf.PRICE_LIVE}

    close(p)

    [trade] = stored_trades()
    assert trade["exit_price"] == pytest.approx(123.0 * (1 - OPT_SPREAD_PCT))
    assert trade["price_source"] == pf.PRICE_LAST_KNOWN
    assert trade["expiry"] is None


def test_app_warns_and_keeps_the_position(price):
    make_legacy_option()

    at = start()

    assert "Unknown option expiry" in warnings_shown(at)
    assert any("Exp unknown" in c.value for c in at.caption)
    assert stored_trades() == [] and stored_expiries() == [None]


# ── remediation of expiries an earlier loader invented ────────────────────────

def fabricated_records() -> None:
    """One legacy close and one normal close, both carrying an expiry."""
    p = pf.make_portfolio()
    pf.buy_option(p, "put", 54_000, BNF, IV)
    pf.buy_option(p, "call", 54_500, BNF, IV)
    p["options_positions"][0]["uid"] = "legacy:BANKNIFTY_PUT_54000:2026-09-04T10:00:00"
    p["options_positions"][0]["expiry"] = date(2026, 12, 31)
    pf.close_option(p, 0, BNF, IV)
    pf.close_option(p, 0, BNF, IV)
    save(p)


def test_dry_run_lists_the_change_and_writes_nothing():
    fabricated_records()
    before = digest(db.DB_PATH)

    result = db.clear_fabricated_expiry()

    assert [(c["table"], c["expiry"]) for c in result["changes"]] == [
        ("trade_history", "2026-12-31")]
    assert not result["applied"] and result["backup"] is None
    assert digest(db.DB_PATH) == before


def test_apply_clears_only_the_invented_expiry():
    fabricated_records()
    before = stored_trades()
    cash = query("SELECT cash_equity, cash_options FROM portfolio_state")

    result = db.clear_fabricated_expiry(apply=True)

    after = stored_trades()
    assert after[0]["expiry"] is None and after[1]["expiry"] == before[1]["expiry"]
    assert [{**t, "expiry": None} for t in after] == [{**t, "expiry": None} for t in before]
    assert query("SELECT cash_equity, cash_options FROM portfolio_state") == cash
    assert query("SELECT expiry FROM trade_history", result["backup"])[0]["expiry"] == "2026-12-31"
    assert db.clear_fabricated_expiry(apply=True)["changes"] == []


def test_command_line_defaults_to_a_dry_run(monkeypatch, capsys):
    fabricated_records()
    before = digest(db.DB_PATH)
    monkeypatch.setattr(sys, "argv", ["remediate_expiry.py", "--db", db.DB_PATH])

    assert remediate_expiry.main() == 0

    assert "Dry run: nothing was changed" in capsys.readouterr().out
    assert digest(db.DB_PATH) == before
