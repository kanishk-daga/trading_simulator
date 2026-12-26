"""Market data fetching via yfinance with caching and error handling."""

import warnings
warnings.filterwarnings("ignore")

import logging
import time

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
    SIM_DRIFT_PCT, MISSES_BEFORE_DISABLING, DISABLED_RETRY_S,
    QUOTE_MAX_AGE_MIN,
    KOTAK_ENABLED, KOTAK_UNDERLYING, KOTAK_OPTION_CHAIN_N,
    KOTAK_CHAIN_TTL_S, KOTAK_EQUITY_TTL_S, KOTAK_ENV_PATH,
)

# Make the Kotak credentials path discoverable by kotak_data.py without
# duplicating it. An explicit KOTAK_ENV_PATH env var still wins.
import os as _os
_os.environ.setdefault("KOTAK_ENV_PATH", KOTAK_ENV_PATH)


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


# ─── Symbols with no data ──────────────────────────────────────────────────────

_log = logging.getLogger(__name__)
_misses: dict[str, int] = {}            # ticker -> consecutive fetches with no data
_disabled_until: dict[str, float] = {}  # ticker -> time.monotonic() to retry at


def disabled_tickers() -> list[str]:
    now = time.monotonic()
    return [t for t, until in _disabled_until.items() if until > now]


def _track_missing(requested: list[str], received: dict) -> None:
    """Count misses only while the feed works; an outage disables nothing."""
    if not received:
        return
    for ticker in requested:
        if ticker in received:
            _misses.pop(ticker, None)
            _disabled_until.pop(ticker, None)
            continue
        _misses[ticker] = _misses.get(ticker, 0) + 1
        if _misses[ticker] >= MISSES_BEFORE_DISABLING:
            if ticker not in _disabled_until:
                _log.warning("No data for %s after %d attempts; pausing requests for it. "
                             "Check the symbol in config.py.", ticker, _misses[ticker])
            _disabled_until[ticker] = time.monotonic() + DISABLED_RETRY_S


# ─── Cached fetchers ────────────────────────────────────────────────────────
# TTL is deliberately longer than REFRESH_SECONDS: a yfinance batch call here
# can itself take several seconds (e.g. a delisted ticker in EQUITY_TICKERS
# adds ~5s). If the cache TTL matched the 5s autorefresh exactly, the fetch
# and the next rerun would race forever and the page would never finish
# rendering. A 15s TTL lets a slow fetch win a race before it's invalidated.

@st.cache_data(ttl=15, show_spinner=False)
def fetch_equity_data() -> dict[str, pd.DataFrame]:
    """Return {ticker: OHLCV+indicators DataFrame} for all equity tickers."""
    results: dict[str, pd.DataFrame] = {}
    skipped = set(disabled_tickers())
    tickers = [t for t in EQUITY_TICKERS if t not in skipped]
    if not tickers:
        return results

    try:
        raw = yf.download(
            tickers,
            period="5d",
            interval="1m",
            group_by="ticker",
            auto_adjust=True,
            progress=False,
            threads=True,
            repair=False,
        )

        for ticker in tickers:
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
        for ticker in tickers:
            df = _download_one(ticker)
            if df is not None:
                results[ticker] = _add_indicators(df)

    _track_missing(tickers, results)
    return results


@st.cache_data(ttl=15, show_spinner=False)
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


# ─── Kotak Neo live F&O data (READ ONLY) ──────────────────────────────────────
# These layer real premiums / OI / bid-ask on top of the simulator. They never
# raise into the app: any failure returns None / {} and the caller falls back
# to Black-Scholes. yfinance stays the sole source for the historical window
# the MA/RSI indicators are computed on.

_kotak_last_error: str | None = None

# Kotak's first login (TOTP + scrip-master download) takes several seconds —
# longer than REFRESH_SECONDS. Calling it inline would stall the Streamlit
# script run past the next st_autorefresh tick, which cancels it before it
# ever renders. So every Kotak call runs in this single background worker
# with a short wait: if it's not done in time we fall back to BSM for this
# run, but the call keeps running and warms kotak_data's session/scrip cache
# for the next one.
import concurrent.futures as _futures

_KOTAK_CALL_TIMEOUT_S = 3.0
_kotak_executor = _futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="kotak")


def kotak_last_error() -> str | None:
    """Human-readable reason the most recent Kotak fetch fell back, or None."""
    return _kotak_last_error


def _kotak():
    """Lazy import so a missing SDK never breaks app startup."""
    import kotak_data
    return kotak_data


def _run_with_timeout(fn, *args, **kwargs):
    """Run fn in the shared worker, waiting at most _KOTAK_CALL_TIMEOUT_S."""
    future = _kotak_executor.submit(fn, *args, **kwargs)
    return future.result(timeout=_KOTAK_CALL_TIMEOUT_S)


@st.cache_data(ttl=KOTAK_CHAIN_TTL_S, show_spinner=False)
def fetch_kotak_option_chain(spot: float | None) -> dict | None:
    """
    Live option chain for KOTAK_UNDERLYING around *spot*, or None if Kotak is
    disabled / unreachable / still warming up. Shape is documented in
    kotak_data.fetch_option_chain.
    """
    global _kotak_last_error
    if not KOTAK_ENABLED:
        return None
    try:
        chain = _run_with_timeout(
            _kotak().fetch_option_chain,
            underlying=KOTAK_UNDERLYING, spot=spot, n_strikes=KOTAK_OPTION_CHAIN_N,
        )
        _kotak_last_error = None
        return chain
    except _futures.TimeoutError:
        _kotak_last_error = "still connecting to Kotak (warming up)"
        return None
    except Exception as e:  # KotakDataError or anything unexpected
        _kotak_last_error = str(e)
        return None


@st.cache_data(ttl=KOTAK_EQUITY_TTL_S, show_spinner=False)
def fetch_kotak_equity_quotes() -> dict[str, dict]:
    """{ticker: normalised-quote} for EQUITY_TICKERS, or {} on any failure."""
    global _kotak_last_error
    if not KOTAK_ENABLED:
        return {}
    try:
        q = _run_with_timeout(_kotak().fetch_equity_quotes, list(EQUITY_TICKERS))
        _kotak_last_error = None
        return q
    except _futures.TimeoutError:
        _kotak_last_error = "still connecting to Kotak (warming up)"
        return {}
    except Exception as e:
        _kotak_last_error = str(e)
        return {}


def kotak_option_lookup(chain: dict | None, strike: float, option_type: str) -> dict | None:
    """
    Pull one leg out of a chain dict. option_type accepts 'call'/'put' or 'CE'/'PE'.
    Returns the normalised-quote dict (ltp/bid/ask/oi/...) or None if absent.
    """
    if not chain:
        return None
    leg = "call" if option_type.lower() in ("call", "ce", "c") else "put"
    nearest = None
    best_gap = None
    for row in chain.get("strikes", []):
        gap = abs(row["strike"] - strike)
        if best_gap is None or gap < best_gap:
            best_gap, nearest = gap, row
    if nearest is None or best_gap > 1e-6:
        return None
    return nearest.get(leg)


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


def is_data_stale(df: pd.DataFrame | None, max_minutes: int = QUOTE_MAX_AGE_MIN) -> bool:
    """
    True if the last bar is older than *max_minutes*, or dated that far ahead
    (its age cannot be trusted then).
    """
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
        return abs((now - last_ts).total_seconds()) > max_minutes * 60
    except Exception:
        return True
