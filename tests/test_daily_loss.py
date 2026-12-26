"""The daily loss is measured from the trading day's first mark, in Asia/Kolkata."""

from datetime import date, datetime, timezone

import pytest

import database as db
import portfolio as pf
import utils

from conftest import (
    BNF, IV, TICKER, button, execute, market, open_equity, quantity_box, query,
    seed, start, stored_trades, warnings_shown,
)
from test_simulated_exits import stale_feed

MONDAY = date(2026, 12, 21)
TUESDAY = date(2026, 12, 22)


@pytest.fixture
def today(monkeypatch):
    current = {"date": MONDAY}
    monkeypatch.setattr(utils, "trading_date", lambda now=None: current["date"])
    return current


def baseline() -> dict:
    [row] = query("SELECT trading_date, equity FROM day_baseline")
    return row


def lose(amount: float) -> None:
    execute(f"UPDATE portfolio_state SET cash_equity = cash_equity - {amount}")


@pytest.mark.parametrize("utc, expected", [
    (datetime(2026, 12, 21, 20, 0), date(2026, 12, 22)),   # already Tuesday in India
    (datetime(2026, 12, 21, 18, 0), date(2026, 12, 21)),
    (datetime(2026, 12, 26, 6, 0), date(2026, 12, 25)),    # Saturday -> Friday
    (datetime(2026, 12, 27, 6, 0), date(2026, 12, 25)),    # Sunday -> Friday
    (datetime(2026, 12, 28, 6, 0), date(2026, 12, 28)),
])
def test_trading_date_is_the_indian_weekday(utc, expected):
    assert utils.trading_date(utc.replace(tzinfo=timezone.utc)) == expected


def test_baseline_is_set_once_per_day_and_covers_open_positions():
    p = open_equity(qty=1000)                       # bought near 100
    assert pf.ensure_day_baseline(p, market(120.0), None, IV, MONDAY)
    opening = p["equity_cash"] + p["options_cash"] + 120_000
    assert p["start_of_day_value"] == pytest.approx(opening)

    assert not pf.ensure_day_baseline(p, market(80.0), None, IV, MONDAY)
    assert p["start_of_day_value"] == pytest.approx(opening)
    # unrealised fall of 40 per share counts against the day
    assert pf.daily_loss_fraction(p, opening - 40_000) == pytest.approx(40_000 / opening)

    assert pf.ensure_day_baseline(p, market(80.0), None, IV, TUESDAY)
    assert p["start_of_day_value"] == pytest.approx(opening - 40_000)


def test_option_without_a_spot_price_is_not_valued_at_zero():
    p = pf.make_portfolio()
    pf.buy_option(p, "call", 54_000, BNF, IV)
    position = p["options_positions"][0]
    assert pf.options_positions_value([position], None, IV) == pytest.approx(
        position["current_premium"] * 15)


def test_first_launch_of_the_day_marks_current_equity(price, today):
    p = open_equity()
    p["equity_cash"] -= 200_000          # far below starting capital, from earlier days
    seed(p, halted=False)

    at = start()

    equity = db.load_state()["portfolio"]["equity_cash"] + 500_000 + 20 * 100.0
    assert baseline()["trading_date"] == MONDAY.isoformat()
    assert baseline()["equity"] == pytest.approx(equity)
    assert not at.session_state.portfolio["trading_halted"]


def test_restart_on_the_same_day_keeps_the_baseline_and_halts(price, today):
    seed(open_equity(), halted=False)
    start()
    opening = baseline()
    lose(200_000)                        # more than 5% during the day

    at = start()                         # restart

    assert baseline() == opening
    assert at.session_state.portfolio["trading_halted"]
    assert db.load_state()["portfolio"]["trading_halted"]
    assert TICKER in at.session_state.portfolio["equity_positions"]   # closes nothing
    assert stored_trades() == []


def test_next_trading_day_gets_a_new_baseline(price, today):
    seed(open_equity(), halted=False)
    start()
    opening = baseline()["equity"]
    lose(200_000)
    start()                              # halted on Monday

    today["date"] = TUESDAY
    at = start()

    assert baseline()["trading_date"] == TUESDAY.isoformat()
    assert baseline()["equity"] == pytest.approx(opening - 200_000)
    assert at.session_state.portfolio["trading_halted"]     # lifting a halt stays manual
    button(at, "▶ Resume Trading").click()
    at.run()
    assert not at.session_state.portfolio["trading_halted"]  # Monday's loss no longer counts


def test_reset_clears_the_baseline(price, today):
    seed(open_equity(), halted=False)
    start()
    revision = db.load_state()["revision"]

    db.reset_simulation(revision)

    assert query("SELECT * FROM day_baseline") == []
    start()
    assert baseline()["equity"] == pytest.approx(2_500_000)


# ── only real prices can raise a halt ─────────────────────────────────────────
# 5,000 shares bought at 100 of ~2,500,000: a fall to 70 is a 6% day.

WAITING = "waiting for a current quote"


def opened_at_100(price, ticker=TICKER, stop=1.0) -> None:
    """A large position and today's mark taken at 100. The low stop keeps it open."""
    p = open_equity(qty=5_000, ticker=ticker)
    p["equity_positions"][ticker]["stop_loss"] = stop
    seed(p, halted=False)
    if ticker == TICKER:
        start()
    else:   # the offline feed has no quote for it, so take the mark by hand
        p = db.load_state()["portfolio"]
        p["start_of_day_value"], p["day_open_date"] = 2_499_750.0, MONDAY
        db.save_portfolio(p, 2_499_750.0, 0.0)
    assert baseline()["equity"] == pytest.approx(2_499_750)


def halted(at) -> bool:
    stored = db.load_state()["portfolio"]["trading_halted"]
    assert at.session_state.portfolio["trading_halted"] == stored
    return stored


def today_pnl(at) -> str:
    return next(m for m in at.metric if m.label == "Today P&L").value


def test_simulated_price_raises_no_halt(price, today):
    opened_at_100(price)
    price.update(open=False, equity=70.0)

    at = start()

    assert not halted(at)
    assert WAITING in warnings_shown(at) and TICKER in warnings_shown(at)
    assert today_pnl(at) == "Unavailable"


def test_live_price_raises_the_halt(price, today):
    opened_at_100(price)
    price["equity"] = 70.0

    at = start()

    assert halted(at)
    assert WAITING not in warnings_shown(at)
    assert TICKER in at.session_state.portfolio["equity_positions"]


def test_stale_quote_raises_no_halt(price, today, monkeypatch):
    opened_at_100(price)
    price["equity"] = 70.0
    stale_feed(monkeypatch, price)

    at = start()

    assert at.session_state.portfolio["price_sources"][TICKER] == pf.PRICE_LAST_KNOWN
    assert not halted(at)
    assert f"{TICKER} (stale quote)" in warnings_shown(at)
    assert today_pnl(at) == "Unavailable"


def test_a_saved_price_without_a_quote_is_not_enough(price, today):
    opened_at_100(price, ticker="TCS.NS")
    lose(200_000)

    at = start()

    assert not halted(at)
    assert "TCS.NS (no price quote)" in warnings_shown(at)


def test_one_unpriced_position_makes_the_whole_day_unavailable(price, today):
    opened_at_100(price)
    p = db.load_state()["portfolio"]
    pf.buy_equity(p, "TCS.NS", 100.0, manual=True, quantity=10)   # no quote for it
    db.save_portfolio(p, 2_499_750.0, 0.0)
    price["equity"] = 70.0                                        # live, and 6% down

    at = start()

    assert not halted(at)
    assert "TCS.NS" in warnings_shown(at) and TICKER not in warnings_shown(at)
    assert today_pnl(at) == "Unavailable"


def test_mixed_live_and_simulated_is_unavailable():
    p = open_equity()
    pf.buy_option(p, "call", 54_000, BNF, IV)
    p["price_sources"] = {TICKER: pf.PRICE_LIVE, pf.BANKNIFTY_KEY: pf.PRICE_SIMULATED}

    assert not pf.ensure_day_baseline(p, market(100.0), BNF, IV, MONDAY)
    reason = pf.daily_loss_unavailable(p, market(100.0), BNF, MONDAY)

    assert WAITING in reason and "BANKNIFTY CALL 54000" in reason and TICKER not in reason


def test_a_real_halt_survives_prices_becoming_simulated(price, today):
    opened_at_100(price)
    price["equity"] = 70.0
    assert halted(start())
    price.update(open=False, equity=100.0)

    at = start()
    at.run()

    assert halted(at)


def test_cash_only_day_is_judged_even_when_the_market_is_closed(price, today):
    seed(pf.make_portfolio(), halted=False)
    start()
    lose(200_000)
    price["open"] = False

    at = start()

    assert halted(at)
    assert today_pnl(at) != "Unavailable"


def test_opening_equity_is_not_taken_from_simulated_prices(price, today):
    seed(open_equity(qty=5_000), halted=False)
    price.update(open=False, equity=140.0)
    at = start()
    assert query("SELECT * FROM day_baseline") == []
    assert today_pnl(at) == "Unavailable"

    price.update(open=True, equity=99.0)
    start()

    assert baseline()["equity"] == pytest.approx(2_499_750 - 5_000)


@pytest.mark.parametrize("how", ["manual-sell", "opt-in-stop-loss"])
def test_a_simulated_fill_cannot_raise_a_halt(price, today, how):
    opened_at_100(price, stop=1.0 if how == "manual-sell" else 98.0)
    price.update(open=False, equity=70.0)
    at = start()

    if how == "manual-sell":
        quantity_box(at).set_value(5_000)
        button(at, "Sell").click()
        at.run()
    else:
        at.toggle(key="sim_exits_toggle").set_value(True).run()
    restarted = start()

    assert [t["price_source"] for t in stored_trades()] == [pf.PRICE_SIMULATED]
    for session in (at, restarted):
        assert not halted(session)
        assert "a trade filled without a current quote" in warnings_shown(session)

    today["date"] = TUESDAY                                       # a clean new day
    tomorrow = start()
    assert today_pnl(tomorrow) != "Unavailable"
    assert query("SELECT simulated_fill FROM day_baseline")[0]["simulated_fill"] == 0


@pytest.mark.parametrize("buy", [
    lambda p: pf.buy_equity(p, "TCS.NS", 100.0, manual=True, quantity=1),
    lambda p: pf.avg_down_equity(p, TICKER, 100.0),
    lambda p: pf.buy_option(p, "call", 54_000, BNF, IV),
], ids=["buy", "average-down", "buy-option"])
def test_a_simulated_buy_also_marks_the_day(buy):
    p = open_equity()
    p["price_sources"] = {TICKER: pf.PRICE_SIMULATED, "TCS.NS": pf.PRICE_SIMULATED,
                          pf.BANKNIFTY_KEY: pf.PRICE_SIMULATED}
    assert not p["simulated_fill"]

    ok, msg = buy(p)

    assert ok, msg
    assert p["simulated_fill"]


def test_day_pnl_is_not_stored_when_it_cannot_be_judged(price, today):
    seed(pf.make_portfolio(), halted=False)
    price["open"] = False
    at = start()
    assert query("SELECT daily_pnl FROM portfolio_state")[0]["daily_pnl"] is not None

    quantity_box(at).set_value(1)
    button(at, "Buy").click()                      # a fill, so the state is saved
    at.run()

    assert TICKER in db.load_state()["portfolio"]["equity_positions"]
    assert query("SELECT daily_pnl FROM portfolio_state")[0]["daily_pnl"] is None


def test_an_unknown_expiry_option_makes_the_day_unavailable():
    p = pf.make_portfolio()
    pf.buy_option(p, "put", 54_000, BNF, IV)
    p["options_positions"][0]["expiry"] = None
    p["price_sources"] = {pf.BANKNIFTY_KEY: pf.PRICE_LIVE}

    assert not pf.ensure_day_baseline(p, {}, BNF, IV, MONDAY)

    assert "BANKNIFTY PUT 54000 (expiry unknown)" in pf.daily_loss_unavailable(p, {}, BNF, MONDAY)
