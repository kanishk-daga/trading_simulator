"""Portfolio state management — positions, P&L, trade execution."""

import math
import uuid
from datetime import date, datetime

from config import (
    EQUITY_CAPITAL, OPTIONS_CAPITAL, TOTAL_CAPITAL,
    EQUITY_SL_PCT, EQUITY_TP_PCT,
    OPTIONS_SL_PCT, OPTIONS_TP_PCT,
    MAX_EQUITY_POSITIONS, MAX_OPTIONS_POSITIONS,
    MAX_EQUITY_POSITION_PCT, SLIPPAGE_PCT, OPT_SPREAD_PCT, RISK_FREE_RATE, BANKNIFTY_LOT_SIZE,
    AVG_DOWN_SIZE_RATIO,
    QUOTE_MAX_AGE_MIN,
)
from utils import get_next_thursday, time_to_expiry_years
from black_scholes import black_scholes
from strategies import get_equity_exit_signal, get_options_exit_signal


# ─── Close reasons ─────────────────────────────────────────────────────────────

CLOSE_MANUAL      = "manual_sell"
CLOSE_STOP_LOSS   = "stop_loss"      # same strings as strategies.get_*_exit_signal
CLOSE_TAKE_PROFIT = "take_profit"
CLOSE_TIME_LIMIT  = "time_limit"
CLOSE_MA_SIGNAL   = "ma_signal"
CLOSE_SELL_ALL    = "sell_all"
CLOSE_KILL_SWITCH = "kill_switch"

# ─── Price provenance ──────────────────────────────────────────────────────────
# Where the price behind a fill came from. Option premiums are always model
# (Black-Scholes) estimates; for options the source describes the Bank Nifty spot.

PRICE_LIVE       = "live"         # fresh market-data bar
PRICE_LAST_KNOWN = "last_known"   # old bar, or no quote at all
PRICE_SIMULATED  = "simulated"    # synthetic random-walk bar
BANKNIFTY_KEY    = "BANKNIFTY"


def price_source(portfolio: dict, key: str) -> str:
    """Never claims "live" unless the caller recorded it in price_sources."""
    return portfolio.get("price_sources", {}).get(key, PRICE_LAST_KNOWN)


def carried_source(pos: dict) -> str:
    """Source of a position's saved mark, used when there is no quote for it now."""
    return PRICE_SIMULATED if pos.get("mark_source") == PRICE_SIMULATED else PRICE_LAST_KNOWN


def fill_source(portfolio: dict, key: str, pos: dict) -> str:
    """Source behind a fill: this run's quote, else the saved mark's."""
    return portfolio.get("price_sources", {}).get(key) or carried_source(pos)


def has_quote(df) -> bool:
    if df is None or df.empty:
        return False
    price = float(df["Close"].iloc[-1])
    return math.isfinite(price) and price > 0


def automatic_exit_allowed(portfolio: dict, key: str, allow_simulated: bool) -> bool:
    """A current quote; or a simulated one if asked for. A stale quote never."""
    source = price_source(portfolio, key)
    return source == PRICE_LIVE or (allow_simulated and source == PRICE_SIMULATED)


def _why_not_current(portfolio: dict, key: str) -> str:
    return ("simulated price" if price_source(portfolio, key) == PRICE_SIMULATED
            else "stale quote")


def waiting_for_exit_price(portfolio: dict, market_data: dict, bnf_price: float | None,
                           allow_simulated: bool) -> list[str]:
    """Open positions whose protective exits are not being checked right now."""
    waiting = []
    for ticker in portfolio["equity_positions"]:
        if not has_quote(market_data.get(ticker)):
            waiting.append(f"{ticker} (no price quote)")
        elif not automatic_exit_allowed(portfolio, ticker, allow_simulated):
            waiting.append(f"{ticker} ({_why_not_current(portfolio, ticker)})")
    for p in portfolio["options_positions"]:
        name = f"BANKNIFTY {p['option_type'].upper()} {p['strike']}"
        if p.get("expiry") is None:
            continue                      # reported by unknown_expiry_positions
        if bnf_price is None or not math.isfinite(bnf_price):
            waiting.append(f"{name} (no price quote)")
        elif not automatic_exit_allowed(portfolio, BANKNIFTY_KEY, allow_simulated):
            waiting.append(f"{name} ({_why_not_current(portfolio, BANKNIFTY_KEY)})")
    return waiting


def unknown_expiry_positions(portfolio: dict) -> list[str]:
    return [f"BANKNIFTY {p['option_type'].upper()} {p['strike']}"
            for p in portfolio["options_positions"] if p.get("expiry") is None]


def non_live_positions(portfolio: dict) -> list[str]:
    """Open positions whose next fill would not use a live price."""
    found = [f"{ticker}: {fill_source(portfolio, ticker, pos)}"
             for ticker, pos in portfolio["equity_positions"].items()
             if fill_source(portfolio, ticker, pos) != PRICE_LIVE]
    spot = price_source(portfolio, BANKNIFTY_KEY)
    for p in portfolio["options_positions"]:
        name = f"BANKNIFTY {p['option_type'].upper()} {p['strike']}"
        if p.get("expiry") is None:
            found.append(f"{name}: {carried_source(p)} (expiry unknown)")
        elif spot != PRICE_LIVE:
            found.append(f"{name}: {spot}")
    return found


# ─── Entry / strategy gates ────────────────────────────────────────────────────
# Protective exits ignore this gate; their own rule is automatic_exit_allowed.

def strategy_active(portfolio: dict) -> bool:
    """May the algo act on its own signals (entries, avg-down, MA exit)?"""
    return portfolio["algo_running"] and not portfolio["trading_halted"]


# ─── Position identity / quantity checks ──────────────────────────────────────

def position_uid(pos: dict) -> str:
    """Stable id for one position, used to key UI controls and trade records."""
    return pos.setdefault("uid", uuid.uuid4().hex)


def parse_quantity(value, available: int | None = None,
                   unit: str = "shares") -> tuple[int | None, str]:
    """Return (quantity, "") if *value* is a usable whole quantity, else (None, error)."""
    if isinstance(value, bool):
        return None, "Quantity must be a number."
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None, "Quantity must be a number."
    if not math.isfinite(number):
        return None, "Quantity must be a number."
    if number <= 0:
        return None, "Quantity must be greater than zero."
    if not number.is_integer():
        return None, f"Quantity must be a whole number of {unit}."
    if available is not None and number > available:
        return None, f"Quantity {int(number)} is more than the {available} {unit} you hold."
    return int(number), ""


def _record_close(portfolio: dict, pos: dict, trade: dict) -> None:
    """Append a closed trade and stamp its identity and timing."""
    # One uid per (position, close number): replaying the same close cannot
    # create a second database row.
    seq = pos.get("close_seq", 0)
    trade["trade_uid"] = f"{position_uid(pos)}:{seq}"
    pos["close_seq"] = seq + 1
    held_sec = (trade["time"] - trade["entry_time"]).total_seconds()
    trade["hold_duration"] = f"{int(held_sec // 60)}m {int(held_sec % 60)}s"
    portfolio["trade_history"].append(trade)
    _note_fill(portfolio, trade["price_source"])


def _note_fill(portfolio: dict, source: str) -> None:
    """A fill without a current quote leaves cash the daily loss must not be judged on."""
    if source != PRICE_LIVE:
        portfolio["simulated_fill"] = True


def _notify_change(portfolio: dict) -> None:
    """Call after positions and cash are updated, so the saved state is consistent."""
    on_change = portfolio.get("on_change")
    if on_change:
        on_change(portfolio)


# ─── Initialise ────────────────────────────────────────────────────────────────

def make_portfolio() -> dict:
    return {
        "equity_cash":       float(EQUITY_CAPITAL),
        "options_cash":      float(OPTIONS_CAPITAL),
        "equity_positions":  {},    # {ticker: position_dict}
        "options_positions": [],    # [position_dict, …]
        "trade_history":     [],
        "portfolio_history": [],    # [{time, value}, …]
        "start_of_day_value": float(TOTAL_CAPITAL),
        "day_open_date":     None,    # set by ensure_day_baseline
        "simulated_fill":    False,   # a fill since then had no current quote
        "trading_halted":    False,
        "algo_running":      False,   # paused until the user resumes
    }


# ─── Valuation ─────────────────────────────────────────────────────────────────

def equity_positions_value(positions: dict, market_data: dict) -> float:
    total = 0.0
    for ticker, pos in positions.items():
        df    = market_data.get(ticker)
        price = (float(df["Close"].iloc[-1]) if (df is not None and not df.empty)
                 else pos.get("current_price", pos["entry_price"]))
        total += price * pos["quantity"]
    return total


def option_premium(pos: dict, bnf_price: float | None, iv: float) -> float | None:
    """Model premium, or None when it cannot be priced (no spot, or unknown expiry)."""
    if bnf_price is None or pos.get("expiry") is None:
        return None
    T = time_to_expiry_years(pos["expiry"])
    return black_scholes(bnf_price, pos["strike"], T, RISK_FREE_RATE, iv, pos["option_type"])


def _last_premium(pos: dict) -> float:
    return pos.get("current_premium", pos["entry_premium"])


def options_positions_value(options: list, bnf_price: float | None, iv: float) -> float:
    total = 0.0
    for pos in options:
        prem = option_premium(pos, bnf_price, iv)
        if prem is None:
            prem = _last_premium(pos)   # carry at the last known value, never zero
        total += prem * pos["lots"] * BANKNIFTY_LOT_SIZE
    return total


def total_portfolio_value(portfolio: dict, market_data: dict,
                           bnf_price: float | None, iv: float) -> float:
    return (
        portfolio["equity_cash"]
        + portfolio["options_cash"]
        + equity_positions_value(portfolio["equity_positions"], market_data)
        + options_positions_value(portfolio["options_positions"], bnf_price, iv)
    )


def open_positions_exposure(portfolio: dict, market_data: dict,
                             bnf_price: float | None, iv: float) -> float:
    return (
        equity_positions_value(portfolio["equity_positions"], market_data)
        + options_positions_value(portfolio["options_positions"], bnf_price, iv)
    )


# ─── Unrealised P&L refresh ───────────────────────────────────────────────────

def refresh_unrealised(portfolio: dict, market_data: dict,
                        bnf_price: float | None, iv: float) -> None:
    """Update current_price and unrealised_pnl on every open position."""
    for ticker, pos in portfolio["equity_positions"].items():
        df = market_data.get(ticker)
        if df is not None and not df.empty:
            cp = float(df["Close"].iloc[-1])
            pos["current_price"]  = cp
            pos["mark_source"]    = price_source(portfolio, ticker)
            avg_ep = pos.get("avg_entry_price", pos["entry_price"])
            pos["unrealised_pnl"] = (cp - avg_ep) * pos["quantity"]

    for pos in portfolio["options_positions"]:
        prem = option_premium(pos, bnf_price, iv)
        if prem is None:
            prem = _last_premium(pos)
        else:
            pos["mark_source"] = price_source(portfolio, BANKNIFTY_KEY)
        pos["prev_premium"]    = pos.get("current_premium", prem)
        pos["current_premium"] = prem
        pos["unrealised_pnl"]  = (prem - pos["entry_premium"]) * pos["lots"] * BANKNIFTY_LOT_SIZE


# ─── Daily-loss baseline ──────────────────────────────────────────────────────
#
# equity    = equity cash + options cash + open positions at current value
# day P&L   = equity now - equity at the first mark of the trading day
# It therefore covers realised AND unrealised changes since that mark.
#
# It is only judged on current quotes (live, at most QUOTE_MAX_AGE_MIN old). While
# any open position lacks one (stale, simulated, none this run, or unknown expiry),
# or after a fill today without one, it is unavailable: no mark is taken and no new
# halt is raised. An existing halt stays.

def daily_loss_blockers(portfolio: dict, market_data: dict,
                        bnf_price: float | None) -> list[str]:
    """Open positions that cannot be valued from a current quote right now."""
    return (waiting_for_exit_price(portfolio, market_data, bnf_price, allow_simulated=False)
            + [f"{name} (expiry unknown)" for name in unknown_expiry_positions(portfolio)])


def daily_loss_unavailable(portfolio: dict, market_data: dict, bnf_price: float | None,
                           today: date) -> str | None:
    """Why the day's loss cannot be judged, or None if it can."""
    blockers = daily_loss_blockers(portfolio, market_data, bnf_price)
    if blockers:
        return ("Daily-loss protection is waiting for a current quote (no more than "
                f"{QUOTE_MAX_AGE_MIN} minutes old): " + "; ".join(blockers) + ".")
    marked = portfolio.get("day_open_date")
    if marked is None or marked < today:
        return "Daily-loss protection has no day-opening equity yet."
    if portfolio.get("simulated_fill"):
        return ("Daily-loss protection is off for the rest of this trading day: a trade "
                "filled without a current quote (stale or simulated price). It restarts "
                "on the next trading day.")
    return None

def ensure_day_baseline(portfolio: dict, market_data: dict, bnf_price: float | None,
                        iv: float, today: date) -> bool:
    """
    Set the day-opening equity once per trading day, on the first run where every
    open position has a current quote. True if it was just set.
    """
    marked = portfolio.get("day_open_date")
    if marked is not None and marked >= today:
        return False
    if daily_loss_blockers(portfolio, market_data, bnf_price):
        return False
    portfolio["start_of_day_value"] = total_portfolio_value(portfolio, market_data, bnf_price, iv)
    portfolio["day_open_date"] = today
    portfolio["simulated_fill"] = False   # anything earlier is already in this mark
    return True


def daily_loss_fraction(portfolio: dict, equity: float) -> float:
    opening = portfolio["start_of_day_value"]
    return (opening - equity) / opening if opening > 0 else 0.0


# ─── Equity execution ─────────────────────────────────────────────────────────

def buy_equity(portfolio: dict, ticker: str, market_price: float,
               reason: str = "algo", manual: bool = False,
               quantity: int = 0) -> tuple[bool, str]:
    """
    Buy an equity position.

    manual=True  → skip the 20% position-size cap; use *quantity* if provided.
    manual=False → algo path: auto-size to MAX_EQUITY_POSITION_PCT of equity cash.
    """
    if portfolio["trading_halted"]:
        return False, "Trading halted."
    if ticker in portfolio["equity_positions"]:
        return False, f"Already holding {ticker}."
    if len(portfolio["equity_positions"]) >= MAX_EQUITY_POSITIONS:
        return False, "Max equity positions reached."

    entry_price = market_price * (1 + SLIPPAGE_PCT)

    if manual:
        qty, error = parse_quantity(quantity)
        if qty is None:
            return False, error
        cost = entry_price * qty
        if cost > portfolio["equity_cash"]:
            return False, f"Insufficient capital. Need ₹{cost:,.0f}, have ₹{portfolio['equity_cash']:,.0f}."
    else:
        # Algo auto-sizing
        max_spend = portfolio["equity_cash"] * MAX_EQUITY_POSITION_PCT
        qty       = int(max_spend / entry_price)
        if qty == 0:
            return False, "Insufficient equity capital."
        cost = entry_price * qty
        if cost > portfolio["equity_cash"]:
            qty  = int(portfolio["equity_cash"] / entry_price)
            if qty == 0:
                return False, "Insufficient equity capital."
            cost = entry_price * qty

    portfolio["equity_cash"] -= cost
    portfolio["equity_positions"][ticker] = {
        "ticker":            ticker,
        "entry_price":       entry_price,
        "avg_entry_price":   entry_price,
        "current_price":     entry_price,
        "mark_source":       price_source(portfolio, ticker),
        "quantity":          qty,
        "original_quantity": qty,
        "entry_time":        datetime.now(),
        "stop_loss":         entry_price * (1 - EQUITY_SL_PCT),
        "take_profit":       entry_price * (1 + EQUITY_TP_PCT),
        "unrealised_pnl":    0.0,
        "reason":            reason,
        "avg_down_done":     False,
        "uid":               uuid.uuid4().hex,
        "close_seq":         0,
    }
    _note_fill(portfolio, price_source(portfolio, ticker))
    _notify_change(portfolio)
    return True, f"Bought {qty} × {ticker} @ ₹{entry_price:,.2f}"


def sell_equity(portfolio: dict, ticker: str, market_price: float,
                reason: str = "algo", quantity: int | None = None,
                close_reason: str = CLOSE_MANUAL) -> tuple[bool, str]:
    """
    Sell *quantity* shares of an open position (all of it when None).
    Allowed while paused or halted: it only reduces risk.
    """
    pos = portfolio["equity_positions"].get(ticker)
    if pos is None:
        return False, f"No open position in {ticker}."

    if quantity is None:
        qty = pos["quantity"]
    else:
        qty, error = parse_quantity(quantity, pos["quantity"])
        if qty is None:
            return False, error

    exit_price = market_price * (1 - SLIPPAGE_PCT)
    avg_ep     = pos.get("avg_entry_price", pos["entry_price"])
    pnl        = (exit_price - avg_ep) * qty
    pnl_pct    = (exit_price - avg_ep) / avg_ep * 100 if avg_ep > 0 else 0
    # Already reflected in pnl; recorded so the fill can be reconstructed.
    slippage   = (avg_ep - avg_ep / (1 + SLIPPAGE_PCT) + market_price * SLIPPAGE_PCT) * qty

    portfolio["equity_cash"] += exit_price * qty
    _record_close(portfolio, pos, {
        "time":          datetime.now(),
        "entry_time":    pos["entry_time"],
        "asset":         ticker,
        "asset_type":    "equity",
        "trade_type":    "long",
        "entry_price":   avg_ep,
        "exit_price":    exit_price,
        "quantity":      qty,
        "pnl":           pnl,
        "pnl_pct":       pnl_pct,
        "slippage_cost": slippage,
        "expiry":        None,
        "reason":        reason,
        "close_reason":  close_reason,
        "price_source":  fill_source(portfolio, ticker, pos),
    })

    remaining = pos["quantity"] - qty
    if remaining:
        pos["quantity"]       = remaining
        pos["unrealised_pnl"] = (pos.get("current_price", avg_ep) - avg_ep) * remaining
    else:
        del portfolio["equity_positions"][ticker]
    _notify_change(portfolio)

    message = f"Sold {qty} × {ticker} @ ₹{exit_price:,.2f}  P&L ₹{pnl:+,.0f}"
    if remaining:
        message += f"  ({remaining} still open)"
    return True, message


def avg_down_equity(portfolio: dict, ticker: str, market_price: float) -> tuple[bool, str]:
    """
    Average down an existing equity position.
    Buys AVG_DOWN_SIZE_RATIO × original_quantity additional shares.
    """
    if portfolio["trading_halted"]:
        return False, "Trading halted."
    pos = portfolio["equity_positions"].get(ticker)
    if pos is None:
        return False, "No position found."
    if pos.get("avg_down_done", False):
        return False, "Already averaged down."

    orig_qty    = pos.get("original_quantity", pos["quantity"])
    add_qty     = max(1, int(orig_qty * AVG_DOWN_SIZE_RATIO))
    entry_price = market_price * (1 + SLIPPAGE_PCT)
    cost        = entry_price * add_qty

    if cost > portfolio["equity_cash"]:
        return False, f"Insufficient capital for avg-down (need ₹{cost:,.0f})."

    portfolio["equity_cash"] -= cost

    old_value = pos.get("avg_entry_price", pos["entry_price"]) * pos["quantity"]
    new_qty   = pos["quantity"] + add_qty
    new_avg   = (old_value + entry_price * add_qty) / new_qty

    pos["quantity"]          = new_qty
    pos["avg_entry_price"]   = new_avg
    pos["avg_down_done"]     = True
    pos["stop_loss"]         = new_avg * (1 - EQUITY_SL_PCT)
    pos["take_profit"]       = new_avg * (1 + EQUITY_TP_PCT)
    _note_fill(portfolio, fill_source(portfolio, ticker, pos))
    _notify_change(portfolio)

    return (True,
            f"Avg down: bought {add_qty} more × {ticker} @ ₹{entry_price:,.2f} | "
            f"New avg: ₹{new_avg:,.2f}")


def _last_price(market_data: dict, ticker: str, pos: dict) -> float:
    df = market_data.get(ticker)
    if df is not None and not df.empty:
        return float(df["Close"].iloc[-1])
    return pos.get("current_price", pos["entry_price"])


def sell_all_equity(portfolio: dict, market_data: dict) -> list[str]:
    """Close every open equity position at market. Does NOT halt algo."""
    msgs: list[str] = []
    for ticker, pos in list(portfolio["equity_positions"].items()):
        _, m = sell_equity(portfolio, ticker, _last_price(market_data, ticker, pos),
                           reason="sell_all_equity", close_reason=CLOSE_SELL_ALL)
        msgs.append(m)
    return msgs


# ─── Options execution ────────────────────────────────────────────────────────

def buy_option(portfolio: dict, option_type: str, strike: int,
               bnf_price: float, iv: float, lots: int = 1,
               reason: str = "algo") -> tuple[bool, str]:
    if portfolio["trading_halted"]:
        return False, "Trading halted."
    if len(portfolio["options_positions"]) >= MAX_OPTIONS_POSITIONS:
        return False, "Max options positions reached."

    expiry = get_next_thursday()
    T      = time_to_expiry_years(expiry)
    mid    = black_scholes(bnf_price, strike, T, RISK_FREE_RATE, iv, option_type)

    entry_prem = mid * (1 + OPT_SPREAD_PCT)   # pay the ask
    cost       = entry_prem * lots * BANKNIFTY_LOT_SIZE

    if cost > portfolio["options_cash"]:
        return False, f"Insufficient options capital. Need ₹{cost:,.0f}, have ₹{portfolio['options_cash']:,.0f}."

    portfolio["options_cash"] -= cost
    portfolio["options_positions"].append({
        "option_type":         option_type,
        "strike":              strike,
        "entry_premium":       entry_prem,
        "current_premium":     entry_prem,
        "prev_premium":        entry_prem,
        "lots":                lots,
        "expiry":              expiry,
        "entry_time":          datetime.now(),
        "stop_loss_premium":   entry_prem * (1 - OPTIONS_SL_PCT),
        "take_profit_premium": entry_prem * (1 + OPTIONS_TP_PCT),
        "unrealised_pnl":      0.0,
        "reason":              reason,
        "entry_bnf":           bnf_price,
        "mark_source":         price_source(portfolio, BANKNIFTY_KEY),
        "uid":                 uuid.uuid4().hex,
        "close_seq":           0,
    })
    _note_fill(portfolio, price_source(portfolio, BANKNIFTY_KEY))
    _notify_change(portfolio)
    return True, (f"Bought {lots}L BANKNIFTY {option_type.upper()} {strike} "
                  f"exp {expiry} @ ₹{entry_prem:.2f}")


def close_option(portfolio: dict, idx: int, bnf_price: float | None, iv: float,
                 reason: str = "algo", lots: int | None = None,
                 close_reason: str = CLOSE_MANUAL) -> tuple[bool, str]:
    """
    Close *lots* of the option position at *idx* (all of it when None).
    With no bnf_price, or an unknown expiry, the last known premium is used.
    """
    if not 0 <= idx < len(portfolio["options_positions"]):
        return False, "Invalid position index."

    pos = portfolio["options_positions"][idx]
    if lots is None:
        n_lots = pos["lots"]
    else:
        n_lots, error = parse_quantity(lots, pos["lots"], unit="lots")
        if n_lots is None:
            return False, error

    mid    = option_premium(pos, bnf_price, iv)
    priced = mid is not None
    if not priced:
        mid = _last_premium(pos)

    exit_prem  = mid * (1 - OPT_SPREAD_PCT)   # get the bid
    units      = n_lots * BANKNIFTY_LOT_SIZE
    proceeds   = exit_prem * units
    pnl        = proceeds - pos["entry_premium"] * units
    pnl_pct    = (exit_prem - pos["entry_premium"]) / pos["entry_premium"] * 100
    entry_mid  = pos["entry_premium"] / (1 + OPT_SPREAD_PCT)
    spread     = (pos["entry_premium"] - entry_mid + mid * OPT_SPREAD_PCT) * units

    portfolio["options_cash"] += proceeds
    _record_close(portfolio, pos, {
        "time":          datetime.now(),
        "entry_time":    pos["entry_time"],
        "asset":         f"BANKNIFTY {pos['option_type'].upper()} {pos['strike']}",
        "asset_type":    "option",
        "trade_type":    pos["option_type"],
        "strike":        pos["strike"],
        "entry_price":   pos["entry_premium"],
        "exit_price":    exit_prem,
        "quantity":      units,
        "pnl":           pnl,
        "pnl_pct":       pnl_pct,
        "slippage_cost": spread,
        "expiry":        pos["expiry"],
        "reason":        reason,
        "close_reason":  close_reason,
        "price_source":  (price_source(portfolio, BANKNIFTY_KEY) if priced
                          else carried_source(pos)),
    })

    remaining = pos["lots"] - n_lots
    if remaining:
        pos["lots"]           = remaining
        pos["unrealised_pnl"] = (mid - pos["entry_premium"]) * remaining * BANKNIFTY_LOT_SIZE
    else:
        portfolio["options_positions"].pop(idx)
    _notify_change(portfolio)

    message = (f"Closed {n_lots}L BANKNIFTY {pos['option_type'].upper()} {pos['strike']} "
               f"@ ₹{exit_prem:.2f}  P&L ₹{pnl:+,.0f}")
    if remaining:
        message += f"  ({remaining}L still open)"
    return True, message


# ─── Protective exits ─────────────────────────────────────────────────────────

def run_protective_exits(portfolio: dict, market_data: dict,
                         bnf_price: float | None, iv: float,
                         allow_simulated: bool = False) -> list[dict]:
    """
    Reprice open positions, then apply stop-loss, take-profit and time-limit.

    Runs regardless of algo_running / trading_halted. Returns the trades closed.
    Needs a quote from this run: a saved mark alone never triggers an exit.
    Only a live quote triggers: a stale one never does, a simulated one only
    with *allow_simulated*.
    Options that cannot be priced (no Bank Nifty spot, or unknown expiry) are
    left open; they can still be closed manually or by the kill switch.
    """
    refresh_unrealised(portfolio, market_data, bnf_price, iv)
    first_new = len(portfolio["trade_history"])

    for ticker, pos in list(portfolio["equity_positions"].items()):
        if not (has_quote(market_data.get(ticker))
                and automatic_exit_allowed(portfolio, ticker, allow_simulated)):
            continue
        price = pos["current_price"]
        hit   = get_equity_exit_signal(pos, price)
        if hit:
            sell_equity(portfolio, ticker, price, reason=f"auto — {hit}", close_reason=hit)

    if bnf_price is not None and automatic_exit_allowed(portfolio, BANKNIFTY_KEY,
                                                        allow_simulated):
        for i in reversed(range(len(portfolio["options_positions"]))):
            pos = portfolio["options_positions"][i]
            if pos.get("expiry") is None:
                continue
            hit = get_options_exit_signal(pos, pos.get("current_premium", pos["entry_premium"]))
            if hit:
                close_option(portfolio, i, bnf_price, iv,
                             reason=f"auto — {hit}", close_reason=hit)

    return portfolio["trade_history"][first_new:]


# ─── Emergency exit (all positions) ──────────────────────────────────────────

def kill_all(portfolio: dict, market_data: dict,
             bnf_price: float | None, iv: float) -> list[str]:
    """Halt new entries, then close every position immediately."""
    msgs: list[str] = []
    portfolio["trading_halted"] = True
    for ticker, pos in list(portfolio["equity_positions"].items()):
        _, m = sell_equity(portfolio, ticker, _last_price(market_data, ticker, pos),
                           reason="emergency_exit", close_reason=CLOSE_KILL_SWITCH)
        msgs.append(m)
    while portfolio["options_positions"]:
        _, m = close_option(portfolio, 0, bnf_price, iv,
                            reason="emergency_exit", close_reason=CLOSE_KILL_SWITCH)
        msgs.append(m)
    return msgs
