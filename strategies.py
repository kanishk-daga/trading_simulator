"""Trading strategy signal logic (stateless — takes DataFrames, returns signals)."""

import pandas as pd
from datetime import datetime

from config import (
    LONG_MA, MAX_EQUITY_POSITIONS, MAX_OPTIONS_POSITIONS,
    EQUITY_SL_PCT, EQUITY_TP_PCT,
    OPTIONS_SL_PCT, OPTIONS_TP_PCT,
    EQUITY_MAX_HOLD_MINUTES, OPTIONS_MAX_HOLD_MINUTES,
    RSI_CALL_THRESHOLD, RSI_PUT_THRESHOLD,
    AVG_DOWN_LOSS_MIN, AVG_DOWN_LOSS_MAX, AVG_DOWN_RSI_MAX,
)


# ─── Equity ────────────────────────────────────────────────────────────────────

def get_equity_entry_signal(df: pd.DataFrame, ticker: str,
                             open_positions: dict) -> str | None:
    """
    Return 'buy' if MA crossover buy signal on the latest bar and no open
    position exists, otherwise None.
    """
    if df is None or df.empty or len(df) < LONG_MA:
        return None
    if ticker in open_positions:
        return None
    if len(open_positions) >= MAX_EQUITY_POSITIONS:
        return None

    if str(df["signal"].iloc[-1]) == "buy":
        return "buy"
    return None


def get_equity_exit_signal(position: dict, current_price: float) -> str | None:
    """
    Return a close reason string or None if position should stay open.
    Possible values: 'stop_loss', 'take_profit', 'time_limit', 'ma_sell'.
    """
    if current_price <= position["stop_loss"]:
        return "stop_loss"
    if current_price >= position["take_profit"]:
        return "take_profit"
    held_min = (datetime.now() - position["entry_time"]).total_seconds() / 60
    if held_min >= EQUITY_MAX_HOLD_MINUTES:
        return "time_limit"
    return None


def get_ma_sell_signal(df: pd.DataFrame, ticker: str,
                        open_positions: dict) -> bool:
    """True if latest bar has a 'sell' signal and we hold the position."""
    if df is None or df.empty or ticker not in open_positions:
        return False
    return str(df["signal"].iloc[-1]) == "sell"


# ─── Options ───────────────────────────────────────────────────────────────────

def get_options_entry_signal(banknifty_df: pd.DataFrame | None,
                              open_positions: list) -> tuple[str, str] | tuple[None, None]:
    """
    Return (signal, reason) where signal is 'call', 'put', or None.
    Priority 1: RSI > RSI_CALL_THRESHOLD → call, RSI < RSI_PUT_THRESHOLD → put.
    Priority 2: Momentum fallback — if RSI is neutral (45-55), check 3-candle price move.
    """
    if banknifty_df is None or banknifty_df.empty:
        return None, "no BNF data"
    if len(open_positions) >= MAX_OPTIONS_POSITIONS:
        return None, f"max positions ({MAX_OPTIONS_POSITIONS}) reached"

    rsi_val = banknifty_df["RSI"].iloc[-1]
    if pd.isna(rsi_val):
        return None, "RSI is NaN"

    rsi = float(rsi_val)

    # Priority 1: RSI signal
    if rsi > RSI_CALL_THRESHOLD:
        return "call", f"RSI {rsi:.1f} > {RSI_CALL_THRESHOLD} (call threshold)"
    if rsi < RSI_PUT_THRESHOLD:
        return "put", f"RSI {rsi:.1f} < {RSI_PUT_THRESHOLD} (put threshold)"

    # Priority 2: Momentum fallback in neutral zone
    if len(banknifty_df) >= 4:
        close_now  = float(banknifty_df["Close"].iloc[-1])
        close_3ago = float(banknifty_df["Close"].iloc[-4])
        if close_3ago > 0:
            move_pct = (close_now - close_3ago) / close_3ago * 100
            if move_pct > 0.1:
                return "call", f"RSI neutral ({rsi:.1f}), 3-candle momentum +{move_pct:.2f}%"
            if move_pct < -0.1:
                return "put",  f"RSI neutral ({rsi:.1f}), 3-candle momentum {move_pct:.2f}%"
            return None, f"RSI neutral ({rsi:.1f}), momentum flat ({move_pct:+.3f}%)"

    return None, f"RSI neutral ({rsi:.1f}), insufficient candles for momentum"


def should_avg_down(position: dict, df: pd.DataFrame | None) -> bool:
    """
    Return True when all conditions are met to average down an equity position:
    - Loss is between AVG_DOWN_LOSS_MIN% and AVG_DOWN_LOSS_MAX%
    - RSI < AVG_DOWN_RSI_MAX (algo still bullish)
    - Has not already averaged down (avg_down_done flag)
    """
    if position.get("avg_down_done", False):
        return False
    cp       = position.get("current_price", position["entry_price"])
    ep       = position.get("avg_entry_price", position["entry_price"])
    loss_pct = (ep - cp) / ep * 100 if ep > 0 else 0
    if not (AVG_DOWN_LOSS_MIN <= loss_pct <= AVG_DOWN_LOSS_MAX):
        return False
    if df is None or df.empty or "RSI" not in df.columns:
        return False
    rsi_val = df["RSI"].iloc[-1]
    if pd.isna(rsi_val) or float(rsi_val) >= AVG_DOWN_RSI_MAX:
        return False
    return True


def get_options_exit_signal(position: dict, current_premium: float) -> str | None:
    """
    Return close reason or None.
    Possible values: 'stop_loss', 'take_profit', 'time_limit'.
    """
    if current_premium <= position["stop_loss_premium"]:
        return "stop_loss"
    if current_premium >= position["take_profit_premium"]:
        return "take_profit"
    held_min = (datetime.now() - position["entry_time"]).total_seconds() / 60
    if held_min >= OPTIONS_MAX_HOLD_MINUTES:
        return "time_limit"
    return None
