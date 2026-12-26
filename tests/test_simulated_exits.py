"""Automatic exits and entries never act on a simulated price unless asked to."""

from datetime import datetime, timedelta

import pytest

import data_fetcher
import database as db
import portfolio as pf
import strategies

from conftest import (
    BNF, IV, TICKER, age, button, errors, frame, market, open_equity, quantity_box,
    resume, save, seed, start, stored_trades, warnings_shown,
)

OTHER = "TCS.NS"
TOGGLE = "sim_exits_toggle"
WAITING = "waiting for a current quote"


def holding(source: str | None = None) -> dict:
    """20 shares at about 100 and one Bank Nifty call."""
    p = open_equity()
    ok, msg = pf.buy_option(p, "call", 54_000, BNF, IV)
    assert ok, msg
    if source:
        p["price_sources"] = {TICKER: source, pf.BANKNIFTY_KEY: source}
    return p


# Each case must close exactly one position when exits are allowed.
TRIGGERS = [
    pytest.param(97.0, BNF, 0, (TICKER, pf.CLOSE_STOP_LOSS), id="equity-stop"),
    pytest.param(106.0, BNF, 0, (TICKER, pf.CLOSE_TAKE_PROFIT), id="equity-target"),
    pytest.param(100.0, BNF - 2_000, 0, ("BANKNIFTY CALL 54000", pf.CLOSE_STOP_LOSS),
                 id="option-stop"),
    pytest.param(100.0, BNF, 10, ("BANKNIFTY CALL 54000", pf.CLOSE_TIME_LIMIT),
                 id="option-time-limit"),
]


def exits(p, price, bnf, minutes, **kwargs) -> list[tuple]:
    age(p["options_positions"][0], minutes=minutes)
    closed = pf.run_protective_exits(p, market(price), bnf, IV, **kwargs)
    return [(t["asset"], t["close_reason"], t["price_source"]) for t in closed]


# ── the rule itself ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("price, bnf, minutes, expected", TRIGGERS)
def test_simulated_price_triggers_nothing_by_default(price, bnf, minutes, expected):
    p = holding(pf.PRICE_SIMULATED)

    assert exits(p, price, bnf, minutes) == []

    assert TICKER in p["equity_positions"] and len(p["options_positions"]) == 1


@pytest.mark.parametrize("price, bnf, minutes, expected", TRIGGERS)
def test_opt_in_lets_a_simulated_price_trigger(price, bnf, minutes, expected):
    p = holding(pf.PRICE_SIMULATED)

    assert exits(p, price, bnf, minutes, allow_simulated=True) == [
        (*expected, pf.PRICE_SIMULATED)]


@pytest.mark.parametrize("price, bnf, minutes, expected", TRIGGERS)
def test_a_live_price_triggers_without_opt_in(price, bnf, minutes, expected):
    assert exits(holding(pf.PRICE_LIVE), price, bnf, minutes) == [(*expected, pf.PRICE_LIVE)]


@pytest.mark.parametrize("opt_in", [False, True], ids=["opt-out", "opt-in"])
@pytest.mark.parametrize("price, bnf, minutes, expected", TRIGGERS)
def test_a_stale_quote_never_triggers(price, bnf, minutes, expected, opt_in):
    p = holding(pf.PRICE_LAST_KNOWN)

    assert exits(p, price, bnf, minutes, allow_simulated=opt_in) == []

    assert TICKER in p["equity_positions"] and len(p["options_positions"]) == 1


def test_a_saved_mark_without_a_quote_triggers_nothing():
    p = open_equity()
    p["equity_positions"][TICKER]["current_price"] = 50.0      # far below the stop

    assert pf.run_protective_exits(p, {}, None, IV, allow_simulated=True) == []

    assert pf.waiting_for_exit_price(p, {}, None, False) == [f"{TICKER} (no price quote)"]


# ── provenance of manual exits ────────────────────────────────────────────────

@pytest.mark.parametrize("close", [
    lambda p: pf.sell_equity(p, TICKER, 100.0, quantity=5),
    lambda p: pf.sell_all_equity(p, market(100.0)),
    lambda p: pf.close_option(p, 0, BNF, IV),
    lambda p: pf.kill_all(p, market(100.0), BNF, IV),
], ids=["sell", "sell-all", "close-option", "kill-switch"])
def test_manual_exit_records_a_simulated_fill(close):
    p = holding(pf.PRICE_SIMULATED)

    close(p)

    assert {t["price_source"] for t in p["trade_history"]} == {pf.PRICE_SIMULATED}


def test_a_simulated_mark_is_still_simulated_after_a_restart():
    p = holding(pf.PRICE_SIMULATED)
    pf.refresh_unrealised(p, market(100.0), BNF, IV)
    save(p)

    restored = db.load_state()["portfolio"]                    # no quotes this time
    pf.sell_all_equity(restored, {})
    pf.close_option(restored, 0, None, IV)

    assert {t["price_source"] for t in restored["trade_history"]} == {pf.PRICE_SIMULATED}


def test_a_later_live_quote_replaces_the_simulated_mark():
    p = holding(pf.PRICE_SIMULATED)
    pf.refresh_unrealised(p, market(100.0), BNF, IV)
    p["price_sources"] = {TICKER: pf.PRICE_LIVE}

    pf.refresh_unrealised(p, market(101.0), BNF, IV)

    assert p["equity_positions"][TICKER]["mark_source"] == pf.PRICE_LIVE


# ── the app: no entries on stale or simulated prices ──────────────────────────

def stale_feed(monkeypatch, price: dict) -> None:
    """TICKER and Bank Nifty are stale; one other quote is fresh, so no simulation."""
    def quote(value, stale, signal=None):
        df = data_fetcher._add_indicators(frame(value))
        if signal:
            df["signal"] = signal
        df.attrs["stale"] = stale
        return df

    def banknifty():
        df = frame(BNF)
        df["RSI"] = price["rsi"]
        df.attrs["stale"] = True
        return df

    monkeypatch.setattr(data_fetcher, "fetch_equity_data", lambda: {
        TICKER: quote(price["equity"], True, price["signal"]),
        OTHER: quote(100.0, False),
    })
    monkeypatch.setattr(data_fetcher, "fetch_banknifty_data", banknifty)
    monkeypatch.setattr(data_fetcher, "is_data_stale",
                        lambda df, max_minutes=5: df.attrs.get("stale", False))


def arrange(kind: str, price: dict, monkeypatch) -> None:
    if kind == "simulated":
        price["open"] = False
    else:
        stale_feed(monkeypatch, price)


def overdue(at) -> None:
    at.session_state.app_start_time = datetime.now() - timedelta(minutes=30)


@pytest.mark.parametrize("opt_in", [False, True], ids=["opt-out", "opt-in"])
@pytest.mark.parametrize("kind", ["stale", "simulated"])
def test_no_new_entries(price, monkeypatch, kind, opt_in):
    price.update(signal="buy", rsi=70.0)
    arrange(kind, price, monkeypatch)
    at = start()
    at.toggle(key=TOGGLE).set_value(opt_in).run()
    resume(at)
    overdue(at)
    at.run()

    p = at.session_state.portfolio
    assert p["equity_positions"] == {} and p["options_positions"] == []
    assert stored_trades() == []


@pytest.mark.parametrize("kind", ["live", "stale", "simulated"])
def test_averaging_down_only_on_a_live_price(price, monkeypatch, kind):
    seed(open_equity(), halted=False)
    monkeypatch.setattr(strategies, "should_avg_down", lambda pos, df: True)
    if kind != "live":
        arrange(kind, price, monkeypatch)

    at = start()
    resume(at)

    quantity = at.session_state.portfolio["equity_positions"][TICKER]["quantity"]
    assert (quantity > 20) if kind == "live" else (quantity == 20)


# ── the app: the switch ───────────────────────────────────────────────────────

def test_switch_is_off_by_default_and_exits_wait(price):
    seed(open_equity())
    price.update(open=False, equity=90.0)                      # far below the stop

    at = start()
    at.run()

    assert at.toggle(key=TOGGLE).value is False
    assert WAITING in warnings_shown(at) and TICKER in warnings_shown(at)
    assert "are ON" not in errors(at)
    assert TICKER in at.session_state.portfolio["equity_positions"]
    assert stored_trades() == []


def test_switching_on_warns_and_allows_the_exit_for_that_session_only(price):
    seed(open_equity())
    price.update(open=False, equity=90.0)
    at = start()

    at.toggle(key=TOGGLE).set_value(True).run()

    assert "Automatic exits at simulated prices are ON" in errors(at)
    assert WAITING not in warnings_shown(at)
    [trade] = stored_trades()
    assert (trade["close_reason"], trade["price_source"]) == (
        pf.CLOSE_STOP_LOSS, pf.PRICE_SIMULATED)

    at.run()
    assert at.toggle(key=TOGGLE).value is True                 # survives a refresh
    fresh = start()
    assert fresh.toggle(key=TOGGLE).value is False
    assert WAITING in warnings_shown(fresh)


def test_stale_quote_does_not_exit_even_with_the_switch_on(price, monkeypatch):
    seed(open_equity())
    price["equity"] = 90.0
    stale_feed(monkeypatch, price)

    at = start()
    at.toggle(key=TOGGLE).set_value(True).run()

    assert at.session_state.sim_mode is False
    assert stored_trades() == []
    assert f"{TICKER} (stale quote)" in warnings_shown(at)


@pytest.mark.parametrize("opt_in", [False, True], ids=["opt-out", "opt-in"])
def test_strategy_exit_signal_follows_the_switch(price, opt_in):
    seed(open_equity(), halted=False)
    price.update(open=False, signal="sell")
    at = start()
    at.toggle(key=TOGGLE).set_value(opt_in).run()

    resume(at)

    assert [t["close_reason"] for t in stored_trades()] == (
        [pf.CLOSE_MA_SIGNAL] if opt_in else [])


# ── the app: manual exits still work and say what they used ───────────────────

def test_manual_sell_at_a_simulated_price_warns(price):
    seed(open_equity())
    price["open"] = False
    at = start()

    quantity_box(at).set_value(5)
    button(at, "Sell").click()
    at.run()

    assert not at.exception, at.exception
    assert "Manual Sell did not use live prices for: RELIANCE.NS (simulated price)" in (
        warnings_shown(at))
    assert [t["price_source"] for t in stored_trades()] == [pf.PRICE_SIMULATED]


def test_manual_option_close_at_a_simulated_price_warns(price):
    p = pf.make_portfolio()
    pf.buy_option(p, "call", 54_000, BNF, IV)
    seed(p)
    price["open"] = False
    at = start()

    next(n for n in at.number_input if n.label == "Close lots").set_value(1)
    button(at, "Close").click()
    at.run()

    assert "Manual close did not use live prices" in warnings_shown(at)
    assert [t["price_source"] for t in stored_trades()] == [pf.PRICE_SIMULATED]


def test_manual_sell_at_a_live_price_does_not_warn(price):
    seed(open_equity())
    at = start()

    quantity_box(at).set_value(5)
    button(at, "Sell").click()
    at.run()

    assert "did not use live prices" not in warnings_shown(at)
    assert [t["price_source"] for t in stored_trades()] == [pf.PRICE_LIVE]
