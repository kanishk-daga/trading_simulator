"""Market data fetching via yfinance with caching and error handling."""

import warnings
warnings.filterwarnings("ignore")

import pandas as pd
import numpy as np
import yfinance as yf
import streamlit as st
from datetime import datetime
import pytz

from config import (
    EQUITY_TICKERS, BANKNIFTY_TICKER,
    SHORT_MA, LONG_MA, VOLUME_MA_PERIOD, RSI_PERIOD,
    RSI_EQUITY_OVERSOLD, RSI_EQUITY_OVERBOUGHT, RSI_FALLBACK_MINUTES,
    SIM_DRIFT_PCT,
)


# ─── Technical indicators ──────────────────────────────────────────────────────

def _sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(window=period, min_periods=1).mean()


def _rsi(prices: pd.Series, period: int = 14) -> pd.Series:
    delta    = prices.diff()
    gain     = delta.clip(lower=0)
    loss     = (-delta).clip(lower=0)
    avg_gain = gain.ewm(com=period - 1, adjust=True, min_periods=period).mean()
    avg_loss = loss.ewm(com=period - 1, adjust=True, min_periods=period).mean()
    rs       = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def _add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Attach MA, Volume-MA, RSI, and crossover signal columns.

    Signal logic (in priority order):
    1. MA crossover — no volume filter (yfinance free-tier volume is unreliable)
    2. RSI fallback  — if no crossover signal in last RSI_FALLBACK_MINUTES bars,
       oversold (<RSI_EQUITY_OVERSOLD) → buy, overbought (>RSI_EQUITY_OVERBOUGHT) → sell
    """
    df = df.copy()
    df["MA5"]         = _sma(df["Close"], SHORT_MA)
    df["MA13"]        = _sma(df["Close"], LONG_MA)
    # Keep old column names as aliases so chart code still works
    df["MA9"]         = df["MA5"]
    df["MA21"]        = df["MA13"]
    df["Volume_MA20"] = _sma(df["Volume"], VOLUME_MA_PERIOD)
    df["RSI"]         = _rsi(df["Close"], RSI_PERIOD)

    prev_short = df["MA5"].shift(1)
    prev_long  = df["MA13"].shift(1)

    df["signal"] = "hold"

    # Primary: MA crossover (no volume gate)
    df.loc[(prev_short <= prev_long) & (df["MA5"] > df["MA13"]), "signal"] = "buy"
    df.loc[(prev_short >= prev_long) & (df["MA5"] < df["MA13"]), "signal"] = "sell"

    # Fallback: RSI extremes on bars that still show "hold"
    # Only apply if no crossover signal in the last RSI_FALLBACK_MINUTES bars
    for idx in df.index[df["signal"] == "hold"]:
        pos = df.index.get_loc(idx)
        window_start = max(0, pos - RSI_FALLBACK_MINUTES)
        recent_signals = df["signal"].iloc[window_start:pos]
        if not (recent_signals.isin(["buy", "sell"])).any():
            rsi_val = df.at[idx, "RSI"]
            if not pd.isna(rsi_val):
                if rsi_val < RSI_EQUITY_OVERSOLD:
                    df.at[idx, "signal"] = "buy"
                elif rsi_val > RSI_EQUITY_OVERBOUGHT:
                    df.at[idx, "signal"] = "sell"

    return df


# ─── Simulation mode: random-walk price extension ──────────────────────────────

def _simulate_bar(df: pd.DataFrame) -> pd.DataFrame:
    """Append a synthetic 1-min bar with a ±SIM_DRIFT_PCT random move."""
    last      = df.iloc[-1].copy()
    drift     = np.random.uniform(-SIM_DRIFT_PCT, SIM_DRIFT_PCT)
    new_close = float(last["Close"]) * (1 + drift)
    new_open  = float(last["Close"])
    hi        = max(new_open, new_close) * (1 + abs(drift) * 0.3)
    lo        = min(new_open, new_close) * (1 - abs(drift) * 0.3)

    new_idx = df.index[-1] + pd.Timedelta(minutes=1)
    new_row = last.copy()
    new_row["Open"]   = new_open
    new_row["High"]   = hi
    new_row["Low"]    = lo
    new_row["Close"]  = new_close
    new_row["Volume"] = float(last["Volume"]) * np.random.uniform(0.5, 1.5)

    new_df = pd.DataFrame([new_row], index=[new_idx])
    return pd.concat([df, new_df])


# ─── Single-ticker download helper ─────────────────────────────────────────────

def _download_one(ticker: str) -> pd.DataFrame | None:
    try:
        df = yf.download(
            ticker,
            period="5d",
            interval="1m",
            auto_adjust=True,
            progress=False,
            repair=False,
        )
        if df is None or df.empty:
            return None
        df.columns = [c if isinstance(c, str) else c[0] for c in df.columns]
        df = df.dropna(subset=["Close", "Open", "High", "Low"])
        return df if len(df) >= LONG_MA else None
    except Exception:
        return None


# ─── Cached fetchers (TTL = 5 s) ───────────────────────────────────────────────

@st.cache_data(ttl=5, show_spinner=False)
def fetch_equity_data() -> dict[str, pd.DataFrame]:
    """Return {ticker: OHLCV+indicators DataFrame} for all equity tickers."""
    results: dict[str, pd.DataFrame] = {}

    try:
        raw = yf.download(
            EQUITY_TICKERS,
            period="5d",
            interval="1m",
            group_by="ticker",
            auto_adjust=True,
            progress=False,
            threads=True,
            repair=False,
        )

        for ticker in EQUITY_TICKERS:
            try:
                if isinstance(raw.columns, pd.MultiIndex):
                    df = raw[ticker].copy()
                else:
                    df = raw.copy()

                df.columns = [c if isinstance(c, str) else str(c) for c in df.columns]
                df = df.dropna(subset=["Close", "Open", "High", "Low"])

                if len(df) < LONG_MA:
                    continue

                results[ticker] = _add_indicators(df)

            except Exception:
                df_single = _download_one(ticker)
                if df_single is not None:
                    results[ticker] = _add_indicators(df_single)

    except Exception:
        for ticker in EQUITY_TICKERS:
            df = _download_one(ticker)
            if df is not None:
                results[ticker] = _add_indicators(df)

    return results


@st.cache_data(ttl=5, show_spinner=False)
def fetch_banknifty_data() -> pd.DataFrame | None:
    """Return 1-min OHLCV+RSI DataFrame for ^NSEBANK, or None on error."""
    try:
        df = yf.download(
            BANKNIFTY_TICKER,
            period="2d",
            interval="1m",
            auto_adjust=True,
            progress=False,
            repair=False,
        )
        if df is None or df.empty:
            return None
        df.columns = [c if isinstance(c, str) else c[0] for c in df.columns]
        df = df.dropna(subset=["Close"])
        df["RSI"] = _rsi(df["Close"], RSI_PERIOD)
        return df
    except Exception:
        return None


def apply_simulation_bars(market_data: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """
    When market is closed / data is stale, extend every ticker's DataFrame
    with one synthetic bar so the algo keeps seeing fresh price action.
    Re-runs indicators after appending.
    """
    out = {}
    for ticker, df in market_data.items():
        if df is None or df.empty:
            out[ticker] = df
            continue
        extended = _simulate_bar(df)
        out[ticker] = _add_indicators(extended)
    return out


def apply_simulation_bar_bnf(df: pd.DataFrame | None) -> pd.DataFrame | None:
    """Same as above but for the Bank Nifty DataFrame."""
    if df is None or df.empty:
        return df
    from config import RSI_PERIOD as _RSI_PERIOD
    extended = _simulate_bar(df)
    extended["RSI"] = _rsi(extended["Close"], _RSI_PERIOD)
    return extended


# ─── Convenience accessors ─────────────────────────────────────────────────────

def get_latest_price(df: pd.DataFrame | None) -> float | None:
    if df is None or df.empty:
        return None
    try:
        return float(df["Close"].iloc[-1])
    except Exception:
        return None


def get_latest_rsi(df: pd.DataFrame | None) -> float | None:
    if df is None or df.empty or "RSI" not in df.columns:
        return None
    val = df["RSI"].iloc[-1]
    return None if pd.isna(val) else float(val)


def get_price_change_pct(df: pd.DataFrame | None) -> float:
    if df is None or len(df) < 2:
        return 0.0
    try:
        first = float(df["Open"].iloc[0])
        last  = float(df["Close"].iloc[-1])
        return (last - first) / first * 100 if first != 0 else 0.0
    except Exception:
        return 0.0


def is_data_stale(df: pd.DataFrame | None, max_minutes: int = 5) -> bool:
    """True if the last bar is older than *max_minutes*."""
    if df is None or df.empty:
        return True
    try:
        last_ts = df.index[-1]
        if hasattr(last_ts, "tzinfo") and last_ts.tzinfo is not None:
            now     = datetime.now(pytz.UTC)
            last_ts = last_ts.tz_convert(pytz.UTC).to_pydatetime()
        else:
            now     = datetime.utcnow()
            last_ts = last_ts.to_pydatetime()
        return (now - last_ts).total_seconds() > max_minutes * 60
    except Exception:
        return True
