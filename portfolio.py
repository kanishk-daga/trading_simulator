"""Portfolio state management — positions, P&L, trade execution."""

from datetime import datetime

from config import (
    EQUITY_CAPITAL, OPTIONS_CAPITAL, TOTAL_CAPITAL,
    EQUITY_SL_PCT, EQUITY_TP_PCT,
    OPTIONS_SL_PCT, OPTIONS_TP_PCT,
    MAX_EQUITY_POSITIONS, MAX_OPTIONS_POSITIONS,
    MAX_EQUITY_POSITION_PCT, MAX_TOTAL_EXPOSURE_PCT,
    SLIPPAGE_PCT, OPT_SPREAD_PCT, RISK_FREE_RATE, BANKNIFTY_LOT_SIZE,
    AVG_DOWN_SIZE_RATIO,
)
from utils import get_next_thursday, time_to_expiry_years
from black_scholes import black_scholes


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
        "trading_halted":    False,
        "algo_running":      True,
    }


# ─── Valuation ─────────────────────────────────────────────────────────────────

def equity_positions_value(positions: dict, market_data: dict) -> float:
    total = 0.0
    for ticker, pos in positions.items():
        df    = market_data.get(ticker)
        price = float(df["Close"].iloc[-1]) if (df is not None and not df.empty) else pos["entry_price"]
        total += price * pos["quantity"]
    return total


def options_positions_value(options: list, bnf_price: float | None, iv: float) -> float:
    if bnf_price is None:
        return 0.0
    expiry = get_next_thursday()
    T      = time_to_expiry_years(expiry)
    total  = 0.0
    for pos in options:
        prem   = black_scholes(bnf_price, pos["strike"], T, RISK_FREE_RATE, iv, pos["option_type"])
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
            avg_ep = pos.get("avg_entry_price", pos["entry_price"])
            pos["unrealised_pnl"] = (cp - avg_ep) * pos["quantity"]

    if bnf_price is not None:
        expiry = get_next_thursday()
        T      = time_to_expiry_years(expiry)
        for pos in portfolio["options_positions"]:
            prem = black_scholes(bnf_price, pos["strike"], T, RISK_FREE_RATE, iv, pos["option_type"])
            pos["prev_premium"]    = pos.get("current_premium", prem)
            pos["current_premium"] = prem
            pos["unrealised_pnl"]  = (prem - pos["entry_premium"]) * pos["lots"] * BANKNIFTY_LOT_SIZE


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

    if manual and quantity > 0:
        qty  = quantity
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
        "quantity":          qty,
        "original_quantity": qty,
        "entry_time":        datetime.now(),
        "stop_loss":         entry_price * (1 - EQUITY_SL_PCT),
        "take_profit":       entry_price * (1 + EQUITY_TP_PCT),
        "unrealised_pnl":    0.0,
        "reason":            reason,
        "avg_down_done":     False,
    }
    return True, f"Bought {qty} × {ticker} @ ₹{entry_price:,.2f}"


def sell_equity(portfolio: dict, ticker: str, market_price: float,
                reason: str = "algo") -> tuple[bool, str]:
    if ticker not in portfolio["equity_positions"]:
        return False, f"No open position in {ticker}."

    pos        = portfolio["equity_positions"][ticker]
    exit_price = market_price * (1 - SLIPPAGE_PCT)
    proceeds   = exit_price * pos["quantity"]
    avg_ep     = pos.get("avg_entry_price", pos["entry_price"])
    pnl        = (exit_price - avg_ep) * pos["quantity"]
    pnl_pct    = (exit_price - avg_ep) / avg_ep * 100 if avg_ep > 0 else 0
    held_sec   = (datetime.now() - pos["entry_time"]).total_seconds()

    portfolio["equity_cash"] += proceeds
    portfolio["trade_history"].append({
        "time":          datetime.now(),
        "asset":         ticker,
        "asset_type":    "equity",
        "trade_type":    "long",
        "entry_price":   avg_ep,
        "exit_price":    exit_price,
        "quantity":      pos["quantity"],
        "pnl":           pnl,
        "pnl_pct":       pnl_pct,
        "hold_duration": f"{int(held_sec // 60)}m {int(held_sec % 60)}s",
        "reason":        reason,
    })
    del portfolio["equity_positions"][ticker]
    return True, f"Sold {pos['quantity']} × {ticker} @ ₹{exit_price:,.2f}  P&L ₹{pnl:+,.0f}"


def avg_down_equity(portfolio: dict, ticker: str, market_price: float) -> tuple[bool, str]:
    """
    Average down an existing equity position.
    Buys AVG_DOWN_SIZE_RATIO × original_quantity additional shares.
    """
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

    return (True,
            f"Avg down: bought {add_qty} more × {ticker} @ ₹{entry_price:,.2f} | "
            f"New avg: ₹{new_avg:,.2f}")


def sell_all_equity(portfolio: dict, market_data: dict) -> list[str]:
    """Close every open equity position at market. Does NOT halt algo."""
    msgs: list[str] = []
    halted_before = portfolio["trading_halted"]
    portfolio["trading_halted"] = False   # temporarily allow
    for ticker in list(portfolio["equity_positions"].keys()):
        df    = market_data.get(ticker)
        price = (float(df["Close"].iloc[-1]) if (df is not None and not df.empty)
                 else portfolio["equity_positions"][ticker]["entry_price"])
        _, m = sell_equity(portfolio, ticker, price, reason="sell_all_equity")
        msgs.append(m)
    portfolio["trading_halted"] = halted_before  # restore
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
    })
    return True, (f"Bought {lots}L BANKNIFTY {option_type.upper()} {strike} "
                  f"exp {expiry} @ ₹{entry_prem:.2f}")


def close_option(portfolio: dict, idx: int, bnf_price: float, iv: float,
                 reason: str = "algo") -> tuple[bool, str]:
    if idx >= len(portfolio["options_positions"]):
        return False, "Invalid position index."

    pos       = portfolio["options_positions"][idx]
    expiry    = pos["expiry"]
    T         = time_to_expiry_years(expiry)
    mid       = black_scholes(bnf_price, pos["strike"], T, RISK_FREE_RATE, iv, pos["option_type"])

    exit_prem  = mid * (1 - OPT_SPREAD_PCT)   # get the bid
    proceeds   = exit_prem * pos["lots"] * BANKNIFTY_LOT_SIZE
    entry_cost = pos["entry_premium"] * pos["lots"] * BANKNIFTY_LOT_SIZE
    pnl        = proceeds - entry_cost
    pnl_pct    = (exit_prem - pos["entry_premium"]) / pos["entry_premium"] * 100
    held_sec   = (datetime.now() - pos["entry_time"]).total_seconds()

    portfolio["options_cash"] += proceeds
    portfolio["trade_history"].append({
        "time":          datetime.now(),
        "asset":         f"BANKNIFTY {pos['option_type'].upper()} {pos['strike']}",
        "asset_type":    "option",
        "trade_type":    pos["option_type"],
        "entry_price":   pos["entry_premium"],
        "exit_price":    exit_prem,
        "quantity":      pos["lots"] * BANKNIFTY_LOT_SIZE,
        "pnl":           pnl,
        "pnl_pct":       pnl_pct,
        "hold_duration": f"{int(held_sec // 60)}m {int(held_sec % 60)}s",
        "reason":        reason,
    })
    portfolio["options_positions"].pop(idx)
    return True, (f"Closed BANKNIFTY {pos['option_type'].upper()} {pos['strike']} "
                  f"@ ₹{exit_prem:.2f}  P&L ₹{pnl:+,.0f}")


# ─── Emergency exit (all positions) ──────────────────────────────────────────

def kill_all(portfolio: dict, market_data: dict,
             bnf_price: float | None, iv: float) -> list[str]:
    msgs: list[str] = []
    portfolio["trading_halted"] = False
    for ticker in list(portfolio["equity_positions"].keys()):
        df    = market_data.get(ticker)
        price = (float(df["Close"].iloc[-1]) if (df is not None and not df.empty)
                 else portfolio["equity_positions"][ticker]["entry_price"])
        _, m = sell_equity(portfolio, ticker, price, reason="emergency_exit")
        msgs.append(m)
    if bnf_price is not None:
        while portfolio["options_positions"]:
            _, m = close_option(portfolio, 0, bnf_price, iv, reason="emergency_exit")
            msgs.append(m)
    portfolio["trading_halted"] = True
    return msgs
