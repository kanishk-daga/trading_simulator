"""
India Paper Trading Simulator — Streamlit dashboard
Run: streamlit run app.py
"""

import warnings
warnings.filterwarnings("ignore")

import sys
# Windows console/redirected stdout defaults to cp1252, which can't encode ₹
# or other non-ASCII characters in the debug print()s below — that raises
# UnicodeEncodeError and crashes the whole Streamlit script run. Force UTF-8.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime, date

try:
    from streamlit_autorefresh import st_autorefresh
    _HAS_AUTOREFRESH = True
except ImportError:
    _HAS_AUTOREFRESH = False

from config import (
    TOTAL_CAPITAL, EQUITY_TICKERS, BANKNIFTY_LOT_SIZE,
    REFRESH_SECONDS, DEFAULT_IV, IV_MIN, IV_MAX,
    IV_FLOOR, IV_CEIL, IV_JITTER_MIN, IV_JITTER_MAX,
    IV_SPIKE_THRESHOLD, IV_SPIKE_MIN, IV_SPIKE_MAX, IV_SPIKE_DECAY,
    RISK_FREE_RATE, MAX_OPTIONS_POSITIONS,
    DAILY_LOSS_LIMIT_PCT, MAX_TOTAL_EXPOSURE_PCT, QUOTE_MAX_AGE_MIN,
    RSI_CALL_THRESHOLD, RSI_PUT_THRESHOLD,
    RSI_EQUITY_OVERSOLD, RSI_EQUITY_OVERBOUGHT,
    FORCE_TRADE_MINUTES, OPT_SPREAD_PCT,
    DB_SAVE_INTERVAL_S, DB_ANALYTICS_INTERVAL_S,
)
from utils import (
    format_inr, format_pct, is_market_open,
    get_next_thursday, time_to_expiry_years,
    fmt_duration, trading_date,
)
from black_scholes import black_scholes, get_atm_strike, get_nearby_strikes, get_greeks
from data_fetcher import (
    fetch_equity_data, fetch_banknifty_data,
    get_latest_price, get_latest_rsi, get_price_change_pct, is_data_stale,
    apply_simulation_bars, apply_simulation_bar_bnf,
    fetch_kotak_option_chain, kotak_option_lookup, kotak_last_error,
)
from config import KOTAK_ENABLED
from strategies import (
    get_equity_entry_signal, get_ma_sell_signal, get_options_entry_signal,
    should_avg_down,
)
from portfolio import (
    make_portfolio,
    total_portfolio_value, equity_positions_value, options_positions_value,
    buy_equity, sell_equity, avg_down_equity, sell_all_equity,
    buy_option, close_option, kill_all,
    run_protective_exits, strategy_active, position_uid,
    non_live_positions, unknown_expiry_positions, price_source,
    refresh_unrealised, ensure_day_baseline, daily_loss_fraction,
    waiting_for_exit_price, daily_loss_unavailable,
    CLOSE_MANUAL, CLOSE_MA_SIGNAL,
    PRICE_LIVE, PRICE_LAST_KNOWN, PRICE_SIMULATED, BANKNIFTY_KEY,
)
import database as db

# ══════════════════════════════════════════════════════════════════════════════
# PAGE CONFIG + CSS
# ══════════════════════════════════════════════════════════════════════════════
st.set_page_config(
    page_title="India Paper Trading Simulator",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown("""
<style>
  .block-container{padding-top:.8rem;padding-bottom:.5rem}
  .stTabs [data-baseweb="tab-list"]{gap:8px}
  .stTabs [data-baseweb="tab"]{padding:8px 18px;border-radius:6px 6px 0 0}
  div[data-testid="metric-container"]{
    background:#1a1a2e;border:1px solid #2d2d4e;border-radius:8px;padding:10px 14px}
  div[data-testid="metric-container"] label{font-size:.72rem;color:#9e9e9e}
  .pos-card{
    background:#1a1a2e;border:1px solid #2d2d4e;border-radius:10px;
    padding:10px 12px;margin-bottom:8px}
  .avg-badge{
    display:inline-block;background:#e65100;color:#fff;
    font-size:.65rem;font-weight:700;padding:1px 6px;
    border-radius:3px;margin-left:6px;vertical-align:middle}
  .sim-badge{
    display:inline-block;background:#1565c0;color:#fff;
    font-size:.65rem;font-weight:700;padding:1px 6px;border-radius:3px;margin-left:6px}
  .iv-spike{color:#ff6f00;font-size:.75rem;font-weight:700;margin-left:6px}
  .kill-btn>button{
    background:#c62828!important;color:#fff!important;
    font-weight:700!important;border-radius:8px!important;height:3rem!important}
  .sell-all-btn>button{
    background:#e65100!important;color:#fff!important;
    font-weight:700!important;border-radius:8px!important;height:3rem!important}
  .stDataFrame{border:1px solid #2d2d4e;border-radius:6px}
</style>
""", unsafe_allow_html=True)

DISCLAIMER = ("📄 **Paper trading only — not financial advice.** No real orders are placed. "
              "Prices may be delayed or simulated, and option premiums are model estimates.")

# ══════════════════════════════════════════════════════════════════════════════
# STORAGE SAFETY — after any database problem, nothing trades or saves
# ══════════════════════════════════════════════════════════════════════════════
def _halt_on_storage_error(error: db.StorageError) -> None:
    """Latch the error for this session and redraw as a stop screen."""
    held = st.session_state.get("portfolio") or {}
    st.session_state.storage_error = {
        "message":  str(error),
        "conflict": isinstance(error, db.StaleStateError),
        "unsaved":  [f"{t['asset']} × {t['quantity']} @ ₹{t['exit_price']:,.2f}"
                     for t in held.get("trade_history", []) if not t.get("persisted")],
    }
    st.rerun()


def _db(operation, *args):
    """Run a database call; stop the app if it fails."""
    try:
        return operation(*args)
    except db.StorageError as e:
        _halt_on_storage_error(e)


if "storage_error" in st.session_state:
    _err = st.session_state.storage_error
    st.info(DISCLAIMER)
    if _err["conflict"]:
        st.error("🛑 **This tab is out of date.** Its changes were not saved, so newer "
                 "data is safe. Close any other tabs running the simulator, then reload.")
    else:
        st.error("🛑 **Database problem — trading is stopped and nothing is being saved.** "
                 "Do not delete the database. Fix the cause or restore a backup from "
                 f"`{db.BACKUP_DIR}`, then reload.")
    st.code(_err["message"])
    if _err["unsaved"]:
        st.warning("These closes were NOT saved and will be discarded on reload: "
                   + "; ".join(_err["unsaved"]))
    if st.button("🔄 Reload from database"):
        st.session_state.clear()
        st.rerun()
    st.stop()

# ── Auto-refresh ──────────────────────────────────────────────────────────────
if _HAS_AUTOREFRESH:
    st_autorefresh(interval=REFRESH_SECONDS * 1000, key="main_refresh")

# ══════════════════════════════════════════════════════════════════════════════
# DATABASE INIT + SESSION RESTORE
# ══════════════════════════════════════════════════════════════════════════════
if "portfolio" not in st.session_state:
    saved = _db(db.load_state)
    if saved["portfolio"] is not None:
        st.session_state.portfolio       = saved["portfolio"]
        st.session_state._restored       = True
    else:
        _new = make_portfolio()
        _new["revision"] = saved["revision"]
        st.session_state.portfolio       = _new
        st.session_state._restored       = False

    st.session_state.iv                  = DEFAULT_IV
    st.session_state.effective_iv        = DEFAULT_IV
    st.session_state.iv_spike_remaining  = 0
    st.session_state.iv_spike_amount     = 0.0
    st.session_state.selected_ticker     = EQUITY_TICKERS[0]
    st.session_state.last_trade_bar      = {}
    st.session_state.last_option_bar     = None
    st.session_state.options_ever_traded = False
    st.session_state.notifications       = []
    st.session_state.toast_queue         = []
    st.session_state.app_start_time      = datetime.now()
    st.session_state.first_trade_time    = None
    st.session_state.sim_mode            = False
    st.session_state.last_db_save        = datetime.now()
    st.session_state.last_analytics_save = datetime.now()
    st.session_state.prev_bnf_price      = None
    st.session_state.iv_spike_active     = False
    # Confirmation states
    st.session_state.confirm_emergency   = False
    st.session_state.confirm_sell_all    = False
    # Opt-in for this session only; never saved.
    st.session_state.allow_sim_exits     = False

else:
    # A stale tab is stopped here, before it can trade on old positions.
    _db(db.check_current, st.session_state.portfolio.get("revision"))

if not hasattr(st.session_state, "toast_queue"):
    st.session_state.toast_queue = []

portfolio = st.session_state.portfolio

# ── Toast helpers ─────────────────────────────────────────────────────────────

def _qt(msg: str, icon: str = "ℹ️") -> None:
    st.session_state.toast_queue.append((msg, icon))

def push_notif(msg: str) -> None:
    st.session_state.notifications.append({"time": datetime.now(), "msg": msg})
    if len(st.session_state.notifications) > 40:
        st.session_state.notifications = st.session_state.notifications[-40:]

def toast_buy(ticker: str, qty: int, price: float) -> None:
    _qt(f"✅ BUY — {ticker.replace('.NS','')}  {qty} shares @ ₹{price:,.2f}", "✅")
    push_notif(f"✅ BUY {ticker} {qty}×₹{price:,.2f}")

def toast_sell(ticker: str, qty: int, price: float, pnl: float) -> None:
    sign = "+" if pnl >= 0 else ""
    _qt(f"🔴 SELL — {ticker.replace('.NS','')}  {qty} shares @ ₹{price:,.2f} | P&L: ₹{sign}{pnl:,.0f}", "🔴")
    push_notif(f"🔴 SELL {ticker} {qty}×₹{price:,.2f} P&L ₹{sign}{pnl:,.0f}")

def toast_option(action: str, opt_type: str, strike: int, premium: float) -> None:
    _qt(f"🟡 OPTIONS — {opt_type.upper()} {strike} | {action.upper()} @ ₹{premium:.2f}", "🟡")
    push_notif(f"🟡 OPT {opt_type.upper()} {strike} {action} @ ₹{premium:.2f}")

def toast_avg_down(ticker: str, qty: int, price: float, new_avg: float) -> None:
    _qt(f"📉 AVG DOWN — {ticker.replace('.NS','')} bought {qty} more @ ₹{price:,.2f} | New avg: ₹{new_avg:,.2f}", "📉")
    push_notif(f"📉 AVG DOWN {ticker} +{qty} @ ₹{price:,.2f} → avg ₹{new_avg:,.2f}")

def flag_fills(first_new: int, action: str) -> None:
    """Warn after a manual close whose fill did not come from a live price."""
    bad = [f"{t['asset']} ({t['price_source'].replace('_', ' ')} price)"
           for t in portfolio["trade_history"][first_new:]
           if t["price_source"] != PRICE_LIVE]
    if bad:
        st.session_state.exit_warning = (
            f"⚠️ {action} did not use live prices for: " + "; ".join(bad)
            + ". Simulated prices are synthetic, not market results.")

def toast_kill() -> None:
    _qt("🚨 EMERGENCY EXIT — All positions closed", "🚨")
    push_notif("🚨 EMERGENCY EXIT — all positions closed")

# ══════════════════════════════════════════════════════════════════════════════
# DATA FETCH + SIMULATION MODE
# ══════════════════════════════════════════════════════════════════════════════
_raw_mkt  = fetch_equity_data()
_raw_bnf  = fetch_banknifty_data()
mkt_open  = is_market_open()

_stale = (
    not mkt_open
    or not _raw_mkt
    or all(is_data_stale(df) for df in _raw_mkt.values() if df is not None)
)

if _stale and _raw_mkt:
    market_data = apply_simulation_bars(_raw_mkt)
    bnf_df      = apply_simulation_bar_bnf(_raw_bnf) if _raw_bnf is not None else _raw_bnf
    st.session_state.sim_mode = True
else:
    market_data = _raw_mkt
    bnf_df      = _raw_bnf
    st.session_state.sim_mode = False

sim_mode  = st.session_state.sim_mode
bnf_price = get_latest_price(bnf_df)
user_iv   = st.session_state.iv   # slider value

# ══════════════════════════════════════════════════════════════════════════════
# EFFECTIVE IV — jitter + spike
# ══════════════════════════════════════════════════════════════════════════════
minute_seed = int(datetime.now().strftime("%Y%m%d%H%M"))
rng = np.random.default_rng(minute_seed)
iv_jitter = rng.uniform(IV_JITTER_MIN, IV_JITTER_MAX) * rng.choice([-1, 1])

# IV spike detection
iv_spike_bump = 0.0
iv_spike_active = False
prev_bnf = st.session_state.prev_bnf_price
if bnf_price and prev_bnf and prev_bnf > 0:
    bnf_move_pct = abs((bnf_price - prev_bnf) / prev_bnf)
    if bnf_move_pct > IV_SPIKE_THRESHOLD:
        spike = rng.uniform(IV_SPIKE_MIN, IV_SPIKE_MAX)
        st.session_state.iv_spike_amount    = spike
        st.session_state.iv_spike_remaining = IV_SPIKE_DECAY
        iv_spike_active = True

if st.session_state.iv_spike_remaining > 0:
    decay_factor = st.session_state.iv_spike_remaining / IV_SPIKE_DECAY
    iv_spike_bump = st.session_state.iv_spike_amount * decay_factor
    iv_spike_active = True
    st.session_state.iv_spike_remaining -= 1
    st.session_state.iv_spike_active = iv_spike_active

effective_iv = float(np.clip(user_iv + iv_jitter + iv_spike_bump, IV_FLOOR, IV_CEIL))
st.session_state.effective_iv = effective_iv
st.session_state.prev_bnf_price = bnf_price

iv = effective_iv   # used everywhere below

# ══════════════════════════════════════════════════════════════════════════════
# PERSISTENCE + PROTECTIVE EXITS
# Protective exits run on every refresh, even while paused or halted.
# ══════════════════════════════════════════════════════════════════════════════
def _source_of(raw_df) -> str:
    if sim_mode:
        return PRICE_SIMULATED
    return PRICE_LAST_KNOWN if is_data_stale(raw_df) else PRICE_LIVE


_sources = {t: _source_of(df) for t, df in _raw_mkt.items() if df is not None and not df.empty}
if _raw_bnf is not None and not _raw_bnf.empty:
    _sources[BANKNIFTY_KEY] = _source_of(_raw_bnf)
portfolio["price_sources"] = _sources   # anything missing counts as last known


def _persist_portfolio(p: dict) -> None:
    tv = total_portfolio_value(p, market_data, bnf_price, iv)
    day_pnl = (None if daily_loss_unavailable(p, market_data, bnf_price, today)
               else tv - p["start_of_day_value"])
    _db(db.save_portfolio, p, tv, day_pnl)


portfolio["on_change"] = _persist_portfolio   # buys and closes are saved immediately
today = trading_date()

# Marked before anything can trade, so today's loss includes today's exits.
if ensure_day_baseline(portfolio, market_data, bnf_price, iv, today):
    _persist_portfolio(portfolio)

allow_sim_exits = bool(st.session_state.get("allow_sim_exits", False))
_protective_closes = run_protective_exits(portfolio, market_data, bnf_price, iv,
                                          allow_simulated=allow_sim_exits)
for _t in _protective_closes:
    if _t["asset_type"] == "equity":
        toast_sell(_t["asset"], _t["quantity"], _t["exit_price"], _t["pnl"])
    else:
        toast_option("closed", _t["trade_type"], _t["strike"], _t["exit_price"])
# Not re-entered in the same run that a protective exit closed them.
_exited_equity = {t["asset"] for t in _protective_closes if t["asset_type"] == "equity"}
_exited_option = any(t["asset_type"] == "option" for t in _protective_closes)

# Everything shown below comes from what was actually saved.
if _protective_closes:
    _db(db.refresh_from_disk, portfolio)
    refresh_unrealised(portfolio, market_data, bnf_price, iv)


def _quote_allows_entry(key: str) -> bool:
    """The strategy never adds to a position on a stale or simulated quote."""
    return price_source(portfolio, key) == PRICE_LIVE


def _quote_allows_signal_exit(key: str) -> bool:
    source = price_source(portfolio, key)
    return source == PRICE_LIVE or (source == PRICE_SIMULATED and allow_sim_exits)

# ══════════════════════════════════════════════════════════════════════════════
# ALGORITHM ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def _best_rsi_ticker() -> tuple[str, str] | None:
    best = None
    best_score = 0.0
    for ticker, df in market_data.items():
        if df is None or df.empty or ticker in portfolio["equity_positions"]:
            continue
        if not _quote_allows_entry(ticker):
            continue
        rsi_val = df["RSI"].iloc[-1]
        if pd.isna(rsi_val):
            continue
        rsi = float(rsi_val)
        if rsi < RSI_EQUITY_OVERSOLD:
            score = 50 - rsi
            if score > best_score:
                best_score, best = score, (ticker, "buy")
        elif rsi > RSI_EQUITY_OVERBOUGHT:
            score = rsi - 50
            if score > best_score:
                best_score, best = score, (ticker, "sell")
    return best


def run_equity_algo() -> None:
    if not strategy_active(portfolio):
        return

    n_open = len(portfolio["equity_positions"])

    for ticker, df in market_data.items():
        if df is None or df.empty or ticker in _exited_equity:
            continue
        bar_key = str(df.index[-1])

        # Entry
        if (_quote_allows_entry(ticker)
                and get_equity_entry_signal(df, ticker, portfolio["equity_positions"]) == "buy"):
            if bar_key != st.session_state.last_trade_bar.get(ticker):
                price = float(df["Close"].iloc[-1])
                ok, _ = buy_equity(portfolio, ticker, price, reason="algo — MA/RSI signal")
                if ok:
                    st.session_state.last_trade_bar[ticker] = bar_key
                    pos = portfolio["equity_positions"][ticker]
                    toast_buy(ticker, pos["quantity"], pos["entry_price"])
                    if st.session_state.first_trade_time is None:
                        st.session_state.first_trade_time = datetime.now()

        # MA-based exit
        if (_quote_allows_signal_exit(ticker)
                and get_ma_sell_signal(df, ticker, portfolio["equity_positions"])):
            if bar_key != st.session_state.last_trade_bar.get(f"{ticker}_sell"):
                price = float(df["Close"].iloc[-1])
                ok, _ = sell_equity(portfolio, ticker, price, reason="algo — MA crossover exit",
                                    close_reason=CLOSE_MA_SIGNAL)
                if ok:
                    st.session_state.last_trade_bar[f"{ticker}_sell"] = bar_key
                    trade = portfolio["trade_history"][-1]
                    toast_sell(ticker, trade["quantity"], trade["exit_price"], trade["pnl"])

    # Averaging down
    for ticker in list(portfolio["equity_positions"].keys()):
        pos = portfolio["equity_positions"][ticker]
        df  = market_data.get(ticker)
        if _quote_allows_entry(ticker) and should_avg_down(pos, df):
            cp = pos.get("current_price", pos["entry_price"])
            ok, msg = avg_down_equity(portfolio, ticker, cp)
            if ok:
                pos2    = portfolio["equity_positions"][ticker]
                new_avg = pos2.get("avg_entry_price", pos2["entry_price"])
                orig_q  = pos2.get("original_quantity", pos2["quantity"])
                add_qty = max(1, int(orig_q * 0.5))
                toast_avg_down(ticker, add_qty, cp * 1.0005, new_avg)

    # Force trade: if nothing opened after FORCE_TRADE_MINUTES
    if (n_open == 0
            and len(portfolio["equity_positions"]) == 0
            and len(portfolio["trade_history"]) == 0):
        app_start = st.session_state.get("app_start_time", datetime.now())
        elapsed   = (datetime.now() - app_start).total_seconds() / 60
        if elapsed >= FORCE_TRADE_MINUTES:
            candidate = _best_rsi_ticker()
            if candidate:
                ticker, signal = candidate
                if signal == "buy":
                    df_c  = market_data.get(ticker)
                    price = float(df_c["Close"].iloc[-1]) if df_c is not None and not df_c.empty else None
                    if price:
                        ok, _ = buy_equity(portfolio, ticker, price, reason="algo — forced RSI entry")
                        if ok:
                            pos = portfolio["equity_positions"][ticker]
                            toast_buy(ticker, pos["quantity"], pos["entry_price"])
                            st.session_state.first_trade_time = datetime.now()
                            st.session_state.app_start_time   = datetime.now()


def run_options_algo() -> None:
    if not strategy_active(portfolio) or bnf_price is None:
        print(f"[OPT] Skipped — algo_running={portfolio['algo_running']} halted={portfolio['trading_halted']} bnf={bnf_price}")
        return
    if bnf_df is None or bnf_df.empty or not _quote_allows_entry(BANKNIFTY_KEY):
        print("[OPT] Skipped — no live Bank Nifty price")
        return

    n_open  = len(portfolio["options_positions"])
    bnf_rsi = get_latest_rsi(bnf_df)
    signal, reason = get_options_entry_signal(bnf_df, portfolio["options_positions"])
    bar_key = str(bnf_df.index[-1])

    rsi_str = f"{bnf_rsi:.1f}" if bnf_rsi is not None else "N/A"
    print(f"[OPT] BNF={bnf_price:,.0f}  RSI={rsi_str}  "
          f"signal={signal}  reason={reason}  open={n_open}  bar={bar_key}")

    # ── Force trade on startup if nothing opened in first 60 s ──────────────
    app_start  = st.session_state.get("app_start_time", datetime.now())
    elapsed_s  = (datetime.now() - app_start).total_seconds()
    never_traded = not st.session_state.get("options_ever_traded", False)
    if never_traded and elapsed_s >= 60 and n_open == 0:
        forced_signal = "call" if (bnf_rsi or 50) >= 50 else "put"
        rsi_display   = f"{bnf_rsi:.1f}" if bnf_rsi is not None else "?"
        signal  = forced_signal
        reason  = f"force-entry after {elapsed_s:.0f}s — RSI {rsi_display} → {forced_signal}"
        print(f"[OPT] FORCE ENTRY: {reason}")

    # ── Enter if signal and no duplicate bar (no cooldown required) ──────────
    if _exited_option:
        print("[OPT] No entry on the refresh that closed an option")
    elif signal and (n_open == 0 or bar_key != st.session_state.last_option_bar):
        strike = get_atm_strike(bnf_price, step=100)
        ok, _  = buy_option(portfolio, signal, strike, bnf_price, iv, lots=1,
                             reason=f"algo — {reason}")
        if ok:
            st.session_state.last_option_bar     = bar_key
            st.session_state.options_ever_traded = True
            pos = portfolio["options_positions"][-1]
            toast_option("bought", signal, strike, pos["entry_premium"])
            print(f"[OPT] BOUGHT {signal.upper()} {strike} @ ₹{pos['entry_premium']:.2f}")
        else:
            print(f"[OPT] Buy FAILED for {signal} — likely capital issue")
    elif signal:
        print(f"[OPT] Signal exists but bar already processed (bar_key={bar_key})")

def check_daily_loss_limit() -> None:
    if portfolio["trading_halted"]:
        return   # an existing halt is only lifted by the user
    if daily_loss_unavailable(portfolio, market_data, bnf_price, today):
        return
    tv     = total_portfolio_value(portfolio, market_data, bnf_price, iv)
    if daily_loss_fraction(portfolio, tv) >= DAILY_LOSS_LIMIT_PCT:
        portfolio["trading_halted"] = True
        _persist_portfolio(portfolio)
        _qt(f"🚨 TRADING HALTED — daily loss {DAILY_LOSS_LIMIT_PCT*100:.0f}% reached!", "🚨")
        push_notif("🚨 TRADING HALTED — daily loss limit reached")


def record_snapshot() -> None:
    tv = total_portfolio_value(portfolio, market_data, bnf_price, iv)
    portfolio["portfolio_history"].append({"time": datetime.now(), "value": tv})
    if len(portfolio["portfolio_history"]) > 2000:
        portfolio["portfolio_history"] = portfolio["portfolio_history"][-2000:]


check_daily_loss_limit()   # after protective exits, before any new entry
run_equity_algo()
run_options_algo()
record_snapshot()

# ══════════════════════════════════════════════════════════════════════════════
# DATABASE AUTO-SAVE
# ══════════════════════════════════════════════════════════════════════════════
_now = datetime.now()
tv_now   = total_portfolio_value(portfolio, market_data, bnf_price, iv)
pnl_now  = tv_now - portfolio["start_of_day_value"]
eq_val   = equity_positions_value(portfolio["equity_positions"], market_data)
opt_val  = options_positions_value(portfolio["options_positions"], bnf_price, iv)
cash_now = portfolio["equity_cash"] + portfolio["options_cash"]

if (_now - st.session_state.last_db_save).total_seconds() >= DB_SAVE_INTERVAL_S:
    _persist_portfolio(portfolio)
    st.session_state.last_db_save = _now

if (_now - st.session_state.last_analytics_save).total_seconds() >= DB_ANALYTICS_INTERVAL_S:
    _db(db.save_analytics, tv_now, eq_val, opt_val, cash_now, portfolio.get("revision"))
    st.session_state.last_analytics_save = _now

# ══════════════════════════════════════════════════════════════════════════════
# FIRE QUEUED TOASTS
# ══════════════════════════════════════════════════════════════════════════════
for _msg, _icon in st.session_state.toast_queue:
    st.toast(_msg, icon=_icon)
st.session_state.toast_queue = []

# ══════════════════════════════════════════════════════════════════════════════
# CHART HELPERS
# ══════════════════════════════════════════════════════════════════════════════
DARK_LAYOUT = dict(
    paper_bgcolor="#0e1117", plot_bgcolor="#12121f",
    font=dict(color="#e8eaed", size=11),
    margin=dict(l=8, r=8, t=32, b=8),
)


def _mini_candle_chart(df: pd.DataFrame, ticker: str, height: int = 210) -> go.Figure:
    """Compact 30-candle chart for position cards — no volume subplot."""
    df_p = df.tail(30).copy()
    pos  = portfolio["equity_positions"].get(ticker)

    fig = go.Figure()
    fig.add_trace(go.Candlestick(
        x=df_p.index,
        open=df_p["Open"], high=df_p["High"],
        low=df_p["Low"],   close=df_p["Close"],
        name="",
        increasing_line_color="#00c853", increasing_fillcolor="#00c853",
        decreasing_line_color="#ff1744", decreasing_fillcolor="#ff1744",
        showlegend=False,
    ))
    fig.add_trace(go.Scatter(
        x=df_p.index, y=df_p["MA9"],
        line=dict(color="#ff9800", width=1), name="MA5", showlegend=False,
    ))
    fig.add_trace(go.Scatter(
        x=df_p.index, y=df_p["MA21"],
        line=dict(color="#42a5f5", width=1), name="MA13", showlegend=False,
    ))
    if pos:
        avg_ep = pos.get("avg_entry_price", pos["entry_price"])
        fig.add_hline(y=avg_ep,          line_color="#00c853", line_dash="dot",  line_width=1)
        fig.add_hline(y=pos["stop_loss"],  line_color="#ff1744", line_dash="dash", line_width=1)
        fig.add_hline(y=pos["take_profit"],line_color="#69f0ae", line_dash="dash", line_width=1)

    fig.update_layout(
        **DARK_LAYOUT, height=height,
        xaxis_rangeslider_visible=False,
        xaxis=dict(showticklabels=False, gridcolor="#1e1e3a"),
        yaxis=dict(gridcolor="#1e1e3a"),
    )
    return fig


def build_main_equity_chart(df: pd.DataFrame, ticker: str) -> go.Figure:
    df_p = df.tail(80).copy()
    fig  = make_subplots(
        rows=2, cols=1, shared_xaxes=True,
        row_heights=[0.72, 0.28], vertical_spacing=0.02,
        subplot_titles=[f"{ticker}  ·  1 min{'  🔵 SIM' if sim_mode else ''}", "Volume"],
    )
    fig.add_trace(go.Candlestick(
        x=df_p.index,
        open=df_p["Open"], high=df_p["High"],
        low=df_p["Low"],   close=df_p["Close"],
        name="Price",
        increasing_line_color="#00c853", increasing_fillcolor="#00c853",
        decreasing_line_color="#ff1744", decreasing_fillcolor="#ff1744",
    ), row=1, col=1)
    fig.add_trace(go.Scatter(x=df_p.index, y=df_p["MA9"],
        name="MA5",  line=dict(color="#ff9800", width=1.5)), row=1, col=1)
    fig.add_trace(go.Scatter(x=df_p.index, y=df_p["MA21"],
        name="MA13", line=dict(color="#42a5f5", width=1.5)), row=1, col=1)
    buys  = df_p[df_p["signal"] == "buy"]
    sells = df_p[df_p["signal"] == "sell"]
    if not buys.empty:
        fig.add_trace(go.Scatter(x=buys.index, y=buys["Low"] * 0.997,
            mode="markers", marker=dict(symbol="triangle-up", size=13, color="#00e676"),
            name="Buy"), row=1, col=1)
    if not sells.empty:
        fig.add_trace(go.Scatter(x=sells.index, y=sells["High"] * 1.003,
            mode="markers", marker=dict(symbol="triangle-down", size=13, color="#ff5252"),
            name="Sell"), row=1, col=1)
    pos = portfolio["equity_positions"].get(ticker)
    if pos:
        avg_ep = pos.get("avg_entry_price", pos["entry_price"])
        fig.add_hline(y=avg_ep,            line_color="#00c853", line_dash="dot",
                      annotation_text="Avg Entry", row=1, col=1)
        fig.add_hline(y=pos["stop_loss"],  line_color="#ff1744", line_dash="dash",
                      annotation_text="SL",        row=1, col=1)
        fig.add_hline(y=pos["take_profit"],line_color="#69f0ae", line_dash="dash",
                      annotation_text="TP",        row=1, col=1)
    bar_colors = ["#00c853" if c >= o else "#ff1744"
                  for c, o in zip(df_p["Close"], df_p["Open"])]
    fig.add_trace(go.Bar(x=df_p.index, y=df_p["Volume"],
        name="Volume", marker_color=bar_colors, opacity=0.65), row=2, col=1)
    fig.update_layout(
        **DARK_LAYOUT, height=460,
        xaxis_rangeslider_visible=False,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    fig.update_xaxes(gridcolor="#1e1e3a", showgrid=True)
    fig.update_yaxes(gridcolor="#1e1e3a", showgrid=True)
    return fig


def build_bnf_chart(df: pd.DataFrame) -> go.Figure:
    df_p = df.tail(60).copy()
    fig  = make_subplots(rows=2, cols=1, shared_xaxes=True,
                         row_heights=[0.65, 0.35], vertical_spacing=0.03,
                         subplot_titles=["BANK NIFTY  ·  1 min", "RSI (14)"])
    fig.add_trace(go.Scatter(x=df_p.index, y=df_p["Close"],
        name="BNF", line=dict(color="#ce93d8", width=2)), row=1, col=1)
    fig.add_trace(go.Scatter(x=df_p.index, y=df_p["RSI"],
        name="RSI", line=dict(color="#ff9800", width=1.5)), row=2, col=1)
    fig.add_hline(y=RSI_CALL_THRESHOLD, line_color="#00c853", line_dash="dot",
                  annotation_text=f"Call >{RSI_CALL_THRESHOLD}", row=2, col=1)
    fig.add_hline(y=RSI_PUT_THRESHOLD,  line_color="#ff5252", line_dash="dot",
                  annotation_text=f"Put <{RSI_PUT_THRESHOLD}",  row=2, col=1)
    fig.update_layout(**DARK_LAYOUT, height=400, xaxis_rangeslider_visible=False)
    fig.update_xaxes(gridcolor="#1e1e3a")
    fig.update_yaxes(gridcolor="#1e1e3a")
    return fig


def build_equity_curve() -> go.Figure:
    history = portfolio["portfolio_history"]
    if len(history) < 2:
        return go.Figure()
    df_h = pd.DataFrame(history)
    col  = "#00c853" if df_h["value"].iloc[-1] >= TOTAL_CAPITAL else "#ff1744"
    fig  = go.Figure(go.Scatter(x=df_h["time"], y=df_h["value"],
        fill="tozeroy", line=dict(color=col, width=2), name="Portfolio"))
    fig.add_hline(y=TOTAL_CAPITAL, line_color="#9e9e9e", line_dash="dot",
                  annotation_text="Start")
    fig.update_layout(**DARK_LAYOUT, height=280,
                      yaxis_title="₹", xaxis_title="Time",
                      title="Portfolio Equity Curve")
    fig.update_xaxes(gridcolor="#1e1e3a")
    fig.update_yaxes(gridcolor="#1e1e3a")
    return fig


def build_allocation_pie(eq_v: float, opt_v: float, cash: float) -> go.Figure:
    fig = go.Figure(go.Pie(
        labels=["Equity", "Options", "Cash"],
        values=[max(eq_v, 0), max(opt_v, 0), max(cash, 0)],
        hole=0.55,
        marker=dict(colors=["#00c853", "#ff9800", "#42a5f5"],
                    line=dict(color="#0e1117", width=2)),
    ))
    fig.update_layout(**DARK_LAYOUT, height=260,
                      title="Capital Allocation",
                      legend=dict(orientation="h", yanchor="bottom", y=-0.2))
    return fig


# ══════════════════════════════════════════════════════════════════════════════
# RESTORED-SESSION BANNER  (after exits, so it shows current state)
# ══════════════════════════════════════════════════════════════════════════════
if st.session_state.get("_restored"):
    _total_pnl = tv_now - TOTAL_CAPITAL
    st.success(
        f"✅ **Session restored** — Portfolio: {format_inr(tv_now)} | "
        f"Cash: {format_inr(cash_now)} | "
        f"Total P&L: ₹{'+' if _total_pnl >= 0 else ''}{_total_pnl:,.0f} | "
        f"Open: {len(portfolio['equity_positions'])} equity, "
        f"{len(portfolio['options_positions'])} option | "
        f"{len(portfolio['trade_history'])} trades"
    )
    col_r1, col_r2 = st.columns([5, 1])
    if col_r2.button("🗑 Start Fresh"):
        st.session_state.confirm_reset = True
    if st.session_state.get("confirm_reset"):
        st.warning("**Start Fresh** discards all open positions (without selling them) and "
                   "restores starting cash. Trade history is kept. A backup is made first.")
        rc1, rc2, rc3 = st.columns([3, 1, 1])
        reset_ok = rc1.checkbox("I want to clear my positions and cash", key="reset_chk")
        if rc2.button("Reset", key="reset_exec") and reset_ok:
            backup_path = _db(db.reset_simulation, portfolio.get("revision"))
            st.session_state.clear()   # the next run loads the reset state
            st.session_state.reset_backup = backup_path
            st.rerun()
        if rc3.button("Cancel", key="reset_cancel"):
            st.session_state.confirm_reset = False
            st.rerun()

if st.session_state.get("reset_backup"):
    st.info(f"Positions and cash were reset. Backup: `{st.session_state.reset_backup}`")

# ══════════════════════════════════════════════════════════════════════════════
# TOP BAR
# ══════════════════════════════════════════════════════════════════════════════
tv        = tv_now
loss_unavailable = daily_loss_unavailable(portfolio, market_data, bnf_price, today)
today_pnl = None if loss_unavailable else tv - portfolio["start_of_day_value"]
today_pct = None if loss_unavailable else today_pnl / portfolio["start_of_day_value"] * 100
unreal    = (sum(p.get("unrealised_pnl", 0) for p in portfolio["equity_positions"].values())
             + sum(p.get("unrealised_pnl", 0) for p in portfolio["options_positions"]))
cash      = cash_now
stale_raw = any(is_data_stale(df) for df in _raw_mkt.values()) if _raw_mkt else True

title_html = "📈 India Paper Trading Simulator"
if sim_mode:
    title_html += ' &nbsp;<span class="sim-badge">⚡ SIM</span>'
st.markdown(f"### {title_html}", unsafe_allow_html=True)
st.info(DISCLAIMER)

if not portfolio["algo_running"]:
    st.caption("⏸ **Strategy paused.** It opens nothing until you press ▶ Resume. "
               "Stop-loss, take-profit and time limits still apply to open positions.")

def _set_sim_exits() -> None:
    st.session_state.allow_sim_exits = st.session_state.sim_exits_toggle


st.session_state.sim_exits_toggle = allow_sim_exits
st.toggle("Allow automatic exits at simulated prices", key="sim_exits_toggle",
          on_change=_set_sim_exits,
          help="Off in every new session. Manual Sell and Emergency Exit work either way.")
if allow_sim_exits:
    st.error("⚠️ **Automatic exits at simulated prices are ON.** Stop-loss, take-profit, "
             "time limits and the strategy's exit signal can close positions at synthetic "
             "prices and record the result. This switch is off again in a new session.")

_waiting = waiting_for_exit_price(portfolio, market_data, bnf_price, allow_sim_exits)
if _waiting or (sim_mode and not allow_sim_exits):
    st.warning(
        "⏳ **Protective exits are waiting for a current quote** (no more than "
        f"{QUOTE_MAX_AGE_MIN} minutes old). Stale prices never trigger them."
        + (" Not being checked: " + "; ".join(_waiting) + "." if _waiting
           else " No open positions are affected."))

_unknown = unknown_expiry_positions(portfolio)
if _unknown:
    st.warning("⚠️ **Unknown option expiry:** " + "; ".join(_unknown) + ". It is carried at "
               "its last known premium and has **no automatic stop-loss, target or time "
               "limit**. Close it from the Bank Nifty Options tab.")

if loss_unavailable:
    st.warning(f"⏳ **{loss_unavailable}** No new daily-loss halt can trigger.")

if st.session_state.get("exit_warning"):
    st.warning(st.session_state.exit_warning)
    if st.button("Dismiss", key="dismiss_exit_warning"):
        del st.session_state.exit_warning
        st.rerun()

hc1, hc2, hc3, hc4, hc5, hc6, hc7, hc8 = st.columns([2, 1.4, 1.4, 1.4, 0.9, 0.8, 1, 1])
with hc1:
    st.metric("💼 Portfolio", format_inr(tv),
              None if loss_unavailable
              else f"{format_inr(today_pnl)} ({format_pct(today_pct)})")
with hc2:
    if loss_unavailable:
        st.metric("Today P&L", "Unavailable")
    else:
        st.metric("Today P&L", format_inr(today_pnl), format_pct(today_pct),
                  delta_color="normal" if today_pnl >= 0 else "inverse")
with hc3:
    st.metric("Unrealised", format_inr(unreal),
              delta_color="normal" if unreal >= 0 else "inverse")
with hc4:
    st.metric("Cash", format_inr(cash))
with hc5:
    mkt_icon = "🟢" if mkt_open else "🔴"
    st.markdown(f"**NSE**<br>{mkt_icon} {'Open' if mkt_open else 'Closed'}",
                unsafe_allow_html=True)
    if sim_mode:
        st.caption("🔵 Simulated")
def _toggle_algo() -> None:
    p = st.session_state.portfolio
    p["algo_running"] = not p["algo_running"]
    if p["algo_running"]:   # forced-entry timers count from Resume, not page load
        st.session_state.app_start_time = datetime.now()


with hc6:
    algo_lbl = "⏸ Pause" if portfolio["algo_running"] else "▶ Resume"
    st.button(algo_lbl, on_click=_toggle_algo, width="stretch")

# ── Sell All Equity (orange, confirmation) ────────────────────────────────────
with hc7:
    st.markdown('<div class="sell-all-btn">', unsafe_allow_html=True)
    if st.button("📤 Sell All Equity", width="stretch"):
        st.session_state.confirm_sell_all    = True
        st.session_state.confirm_emergency   = False
    st.markdown("</div>", unsafe_allow_html=True)

# ── Emergency Exit (red, confirmation) ───────────────────────────────────────
with hc8:
    st.markdown('<div class="kill-btn">', unsafe_allow_html=True)
    if st.button("🚨 Emergency Exit", width="stretch"):
        st.session_state.confirm_emergency   = True
        st.session_state.confirm_sell_all    = False
    st.markdown("</div>", unsafe_allow_html=True)

# ── Confirmation dialogs ──────────────────────────────────────────────────────
if st.session_state.confirm_sell_all:
    cf1, cf2, cf3 = st.columns([3, 1, 1])
    cf1.warning("⚠️ **Sell All Equity** — closes every equity position at market price. Options stay open. Algo continues.")
    confirmed = cf2.checkbox("Confirm", key="sell_all_chk")
    if cf3.button("Execute", key="sell_all_exec") and confirmed:
        _first_new = len(portfolio["trade_history"])
        msgs = sell_all_equity(portfolio, market_data)
        flag_fills(_first_new, "Sell All Equity")
        for m in msgs:
            push_notif(f"📤 {m}")
            _qt(f"📤 {m}", "📤")
        _persist_portfolio(portfolio)
        st.session_state.confirm_sell_all = False
        st.rerun()

if st.session_state.confirm_emergency:
    cf1, cf2, cf3 = st.columns([3, 1, 1])
    cf1.error("🚨 **Emergency Exit** — closes ALL positions (equity + options) and halts the algo.")
    _not_live = non_live_positions(portfolio)
    if _not_live:
        cf1.warning("⚠️ No live price for these; they would fill at a simulated or "
                    "last-known price: " + "; ".join(_not_live))
    confirmed = cf2.checkbox("Confirm", key="emergency_chk")
    if cf3.button("Execute", key="emergency_exec") and confirmed:
        _first_new = len(portfolio["trade_history"])
        msgs = kill_all(portfolio, market_data, bnf_price, iv)
        flag_fills(_first_new, "Emergency Exit")
        toast_kill()
        for m in msgs:
            push_notif(f"❌ {m}")
        _persist_portfolio(portfolio)
        st.session_state.confirm_emergency = False
        st.rerun()

if portfolio["trading_halted"]:
    c1, c2 = st.columns([5, 1])
    c1.error("🚨 TRADING HALTED — daily loss limit reached.")
    if c2.button("▶ Resume Trading"):
        portfolio["trading_halted"] = False
        _persist_portfolio(portfolio)
        st.rerun()

if sim_mode:
    st.warning(
        "⚡ **Simulation Mode** — Market closed/stale. Prices randomly walked ±0.1% per refresh. "
        "Manual Buy, Sell and Emergency Exit fill at these **simulated** prices. "
        "The strategy opens no positions."
    )

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# MAIN TABS
# ══════════════════════════════════════════════════════════════════════════════
tab_eq, tab_opt, tab_hist, tab_analytics = st.tabs([
    "📈 Equity", "⚡ Bank Nifty Options", "📋 Trade History", "📊 Analytics",
])


# ══════════════════════════════════════════════════════════════════════════════
# HELPER — position card inline-edit controls (6-col horizontal row)
# ══════════════════════════════════════════════════════════════════════════════
def _equity_inline_edit(ticker: str, pos: dict, df) -> None:
    """Render inline SL/TP/partial-sell controls in a tight 6-column row."""
    c1, c2, c3, c4, c5, c6 = st.columns([2, 1, 2, 1, 2, 1])
    # Keys change after each close, so a repeated click on the old button is ignored.
    version = f"{position_uid(pos)}_{pos.get('close_seq', 0)}"
    # No min/max: out-of-range values reach sell_equity, which explains the rejection.
    sell_qty = c1.number_input(
        "Sell qty", value=0, step=1,
        key=f"ie_sq_{version}", label_visibility="collapsed",
    )
    do_sell = c2.button("Sell", key=f"ie_sb_{version}", width="stretch")
    new_sl  = c3.number_input(
        "SL ₹", value=float(pos["stop_loss"]), step=0.5, format="%.2f",
        key=f"ie_sl_{ticker}", label_visibility="collapsed",
    )
    do_sl   = c4.button("SL✓", key=f"ie_slb_{ticker}", width="stretch")
    new_tp  = c5.number_input(
        "TP ₹", value=float(pos["take_profit"]), step=0.5, format="%.2f",
        key=f"ie_tp_{ticker}", label_visibility="collapsed",
    )
    do_tp   = c6.button("TP✓", key=f"ie_tpb_{ticker}", width="stretch")

    if do_sell:
        mp = pos.get("current_price", pos["entry_price"])
        ok, msg = sell_equity(portfolio, ticker, mp, reason="manual — inline sell",
                              quantity=sell_qty, close_reason=CLOSE_MANUAL)
        if ok:
            flag_fills(len(portfolio["trade_history"]) - 1, "Manual Sell")
            trade = portfolio["trade_history"][-1]
            toast_sell(ticker, trade["quantity"], trade["exit_price"], trade["pnl"])
            st.rerun()
        else:
            st.error(msg)
    if do_sl:
        pos["stop_loss"] = float(new_sl)
        _persist_portfolio(portfolio)
        st.toast(f"✅ SL → ₹{new_sl:,.2f}", icon="✅")
        st.rerun()
    if do_tp:
        pos["take_profit"] = float(new_tp)
        _persist_portfolio(portfolio)
        st.toast(f"✅ TP → ₹{new_tp:,.2f}", icon="✅")
        st.rerun()


# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — EQUITY
# ══════════════════════════════════════════════════════════════════════════════
with tab_eq:
    # ── Top row: chart (70%) + manual trade panel (30%) ──────────────────────
    col_chart, col_manual = st.columns([7, 3])

    with col_chart:
        ticker_sel = st.selectbox(
            "Select stock", EQUITY_TICKERS,
            index=EQUITY_TICKERS.index(st.session_state.selected_ticker),
            key="ticker_select",
        )
        st.session_state.selected_ticker = ticker_sel
        df_sel = market_data.get(ticker_sel)

        if df_sel is not None and not df_sel.empty:
            price_now = float(df_sel["Close"].iloc[-1])
            chg_pct   = get_price_change_pct(df_sel)
            rsi_now   = df_sel["RSI"].iloc[-1]
            sig_now   = str(df_sel["signal"].iloc[-1])
            sig_icon  = "🟢" if sig_now == "buy" else ("🔴" if sig_now == "sell" else "🟡")

            sm1, sm2, sm3, sm4 = st.columns(4)
            sm1.metric("Price",   f"₹{price_now:,.2f}", format_pct(chg_pct))
            sm2.metric("MA 5",    f"₹{df_sel['MA9'].iloc[-1]:,.2f}")
            sm3.metric("MA 13",   f"₹{df_sel['MA21'].iloc[-1]:,.2f}")
            sm4.metric(f"Signal {sig_icon}", sig_now.upper())

            st.plotly_chart(build_main_equity_chart(df_sel, ticker_sel),
                            width="stretch", key="main_eq_chart")
        else:
            st.warning(f"⚠️ No data for {ticker_sel}")

    with col_manual:
        st.markdown("#### Manual Trade")
        st.caption(f"Stock: **{ticker_sel.replace('.NS', '')}**")
        held = portfolio["equity_positions"].get(ticker_sel)
        sell_version = f"{position_uid(held)}_{held.get('close_seq', 0)}" if held else "none"
        with st.form("manual_equity_form", clear_on_submit=False):
            m_qty    = st.number_input("Quantity", value=10, step=1)
            m_reason = st.text_input("Reason", placeholder="e.g. breakout setup")
            mb, ms   = st.columns(2)
            do_buy   = mb.form_submit_button("Buy",  type="primary",   width="stretch")
            do_sell  = ms.form_submit_button("Sell", type="secondary", width="stretch",
                                             key=f"manual_sell_{sell_version}")

        if do_buy or do_sell:
            df_m = market_data.get(ticker_sel)
            if df_m is not None and not df_m.empty:
                mp = float(df_m["Close"].iloc[-1])
                if do_buy:
                    ok, msg = buy_equity(
                        portfolio, ticker_sel, mp,
                        reason=f"manual — {m_reason or 'no reason given'}",
                        manual=True, quantity=int(m_qty),
                    )
                    if ok:
                        pos = portfolio["equity_positions"][ticker_sel]
                        toast_buy(ticker_sel, pos["quantity"], pos["entry_price"])
                        st.rerun()   # re-key the Sell button for the new position
                    else:
                        st.error(msg)
                else:
                    ok, msg = sell_equity(
                        portfolio, ticker_sel, mp,
                        reason=f"manual — {m_reason or 'no reason given'}",
                        quantity=m_qty, close_reason=CLOSE_MANUAL,
                    )
                    if ok:
                        flag_fills(len(portfolio["trade_history"]) - 1, "Manual Sell")
                        trade = portfolio["trade_history"][-1]
                        toast_sell(ticker_sel, trade["quantity"], trade["exit_price"], trade["pnl"])
                        st.rerun()
                    else:
                        st.error(msg)
            else:
                st.error(f"No price data for {ticker_sel}.")

        # Quick stats for the selected ticker
        df_q = market_data.get(ticker_sel)
        if df_q is not None and not df_q.empty:
            st.divider()
            rsi_q = df_q["RSI"].iloc[-1]
            st.caption(
                f"RSI: **{rsi_q:.1f}**  "
                f"Vol: **{df_q['Volume'].iloc[-1]:,.0f}**  "
                f"Vol MA20: **{df_q['Volume_MA20'].iloc[-1]:,.0f}**"
            )
            pos_q = portfolio["equity_positions"].get(ticker_sel)
            if pos_q:
                avg_e = pos_q.get("avg_entry_price", pos_q["entry_price"])
                upnl  = pos_q.get("unrealised_pnl", 0)
                clr   = "#00c853" if upnl >= 0 else "#ff1744"
                st.markdown(
                    f"**Open position:** {pos_q['quantity']} shares &nbsp; "
                    f"avg ₹{avg_e:,.2f} &nbsp; "
                    f"<span style='color:{clr}'>P&L ₹{upnl:+,.0f}</span>",
                    unsafe_allow_html=True,
                )

    # ── Below chart: position cards (full width) ──────────────────────────────
    n_pos = len(portfolio["equity_positions"])
    if n_pos > 0:
        st.divider()
        st.markdown("#### Open Positions")

        positions_list = list(portfolio["equity_positions"].items())
        # Determine grid columns
        if n_pos == 1:
            ncols = 1
        elif n_pos == 2:
            ncols = 2
        elif n_pos == 3:
            ncols = 3
        else:
            ncols = 2   # 4+ → 2-col grid

        # Render cards row by row
        for row_start in range(0, n_pos, ncols):
            row_tickers = positions_list[row_start: row_start + ncols]
            cols        = st.columns(ncols)
            for col_idx, (t, pos) in enumerate(row_tickers):
                with cols[col_idx]:
                    cp    = pos.get("current_price", pos["entry_price"])
                    avg_e = pos.get("avg_entry_price", pos["entry_price"])
                    upnl  = pos.get("unrealised_pnl", 0)
                    pnl_c = "#00c853" if upnl >= 0 else "#ff1744"
                    aname = t.replace(".NS", "")
                    avg_badge = (
                        '<span class="avg-badge">Averaged</span>'
                        if pos.get("avg_down_done") else ""
                    )

                    # a) Heading
                    st.markdown(
                        f"**{aname}** &nbsp; `{t}` {avg_badge}",
                        unsafe_allow_html=True,
                    )

                    # b) Mini chart
                    df_t = market_data.get(t)
                    if df_t is not None and not df_t.empty:
                        st.plotly_chart(
                            _mini_candle_chart(df_t, t, height=210),
                            width="stretch",
                            key=f"mini_{t}_{row_start}_{col_idx}",
                        )

                    # c) Position details one-liner
                    st.markdown(
                        f"<small>"
                        f"Entry <b>₹{avg_e:,.2f}</b> &nbsp;|&nbsp; "
                        f"CMP <b>₹{cp:,.2f}</b> &nbsp;|&nbsp; "
                        f"<span style='color:{pnl_c}'><b>₹{upnl:+,.0f}</b></span> &nbsp;|&nbsp; "
                        f"SL <b>₹{pos['stop_loss']:,.2f}</b> &nbsp;|&nbsp; "
                        f"TP <b>₹{pos['take_profit']:,.2f}</b> &nbsp;|&nbsp; "
                        f"⏱ {fmt_duration(pos['entry_time'])}"
                        f"</small>",
                        unsafe_allow_html=True,
                    )

                    # d) Inline edit controls — tight 6-col horizontal row
                    _equity_inline_edit(t, pos, df_t)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — BANK NIFTY OPTIONS
# ══════════════════════════════════════════════════════════════════════════════
with tab_opt:
    bnf_chg   = get_price_change_pct(bnf_df)
    bnf_rsi   = get_latest_rsi(bnf_df)
    expiry_dt = get_next_thursday()
    tte_yr    = time_to_expiry_years(expiry_dt)
    tte_days  = tte_yr * 365.25
    is_expiry_day = (date.today() == expiry_dt)

    iv_spike_label = " ⚡ IV Spike" if iv_spike_active else ""

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric(
        "BANK NIFTY" + ("  ⚡" if iv_spike_active else ""),
        f"₹{bnf_price:,.0f}" if bnf_price else "N/A",
        format_pct(bnf_chg) if bnf_price else "",
    )
    m2.metric("RSI (1 min)",
              f"{bnf_rsi:.1f}" if bnf_rsi is not None else "N/A",
              "🟢 Bull" if (bnf_rsi or 50) > RSI_CALL_THRESHOLD
              else ("🔴 Bear" if (bnf_rsi or 50) < RSI_PUT_THRESHOLD else "🟡"))
    m3.metric("Next Expiry", str(expiry_dt),
              "⚠️ Expiry Day!" if is_expiry_day else f"{tte_days:.1f} days")
    m4.metric("Options Cash", format_inr(portfolio["options_cash"]))
    m5.metric("Open Pos", len(portfolio["options_positions"]),
              f"/ {MAX_OPTIONS_POSITIONS} max")
    m6.metric("Effective IV", f"{effective_iv*100:.1f}%",
              iv_spike_label if iv_spike_label else f"Slider: {user_iv*100:.0f}%")

    # IV Slider
    new_iv = st.slider(
        "Base IV % (effective IV shown above)",
        min_value=int(IV_MIN * 100), max_value=int(IV_MAX * 100),
        value=int(user_iv * 100), step=1, format="%d%%", key="iv_slider",
    )
    st.session_state.iv = new_iv / 100.0

    if is_expiry_day:
        st.warning("⚠️ **Expiry Day** — Theta decay is 3× accelerated. Options are decaying fast!")

    col_chart, col_panel = st.columns([2.2, 1])

    with col_chart:
        if bnf_df is not None and not bnf_df.empty:
            st.plotly_chart(build_bnf_chart(bnf_df), width="stretch", key="bnf_chart")
        else:
            st.warning("⚠️ BANK NIFTY data unavailable.")

    with col_panel:
        st.markdown("#### Open Options Positions")
        if portfolio["options_positions"]:
            for i, p in enumerate(portfolio["options_positions"]):
                cp        = p.get("current_premium", p["entry_premium"])
                prev_prem = p.get("prev_premium", cp)
                upnl      = p.get("unrealised_pnl", 0)
                pnl_c     = "#00c853" if upnl >= 0 else "#ff1744"
                dp        = cp - prev_prem
                dp_arrow  = (f"<span style='color:#00c853'>▲₹{dp:.2f}</span>"
                             if dp >= 0 else
                             f"<span style='color:#ff5252'>▼₹{abs(dp):.2f}</span>")

                st.markdown(
                    f"**{p['option_type'].upper()} {p['strike']}** &nbsp; "
                    f"`{p['lots']}L` &nbsp; "
                    f"<span style='color:{pnl_c}'>₹{upnl:+,.0f}</span> &nbsp; "
                    f"{dp_arrow} &nbsp; ⏱ {fmt_duration(p['entry_time'])}",
                    unsafe_allow_html=True,
                )
                st.caption(
                    f"Entry ₹{p['entry_premium']:.2f} · "
                    f"CMP ₹{cp:.2f} · "
                    f"SL ₹{p['stop_loss_premium']:.2f} · "
                    f"TP ₹{p['take_profit_premium']:.2f} · "
                    f"Exp {p['expiry'] or 'unknown'}"
                )

                # Options inline edit — 6-column horizontal row
                oc1, oc2, oc3, oc4, oc5, oc6 = st.columns([2, 1, 2, 1, 2, 1])
                uid = position_uid(p)
                version = f"{uid}_{p.get('close_seq', 0)}"
                close_lots = oc1.number_input(
                    "Close lots", value=0, step=1,
                    key=f"oc_lots_{version}", label_visibility="collapsed",
                )
                do_close = oc2.button("Close", key=f"oc_btn_{version}", width="stretch")
                sl_pct_cur = round((1 - p["stop_loss_premium"] / p["entry_premium"]) * 100)
                tp_pct_cur = round((p["take_profit_premium"] / p["entry_premium"] - 1) * 100)
                new_sl_pct = oc3.number_input(
                    "SL%", min_value=5, max_value=95, value=int(sl_pct_cur), step=5,
                    key=f"oc_sl_{uid}", label_visibility="collapsed",
                )
                do_sl = oc4.button("SL✓", key=f"oc_slb_{uid}", width="stretch")
                new_tp_pct = oc5.number_input(
                    "TP%", min_value=10, max_value=500, value=int(tp_pct_cur), step=10,
                    key=f"oc_tp_{uid}", label_visibility="collapsed",
                )
                do_tp = oc6.button("TP✓", key=f"oc_tpb_{uid}", width="stretch")

                if do_close and not bnf_price:
                    st.error("BANK NIFTY price unavailable.")
                elif do_close:
                    ok, msg = close_option(portfolio, i, bnf_price, iv,
                                           reason="manual — inline close",
                                           lots=close_lots, close_reason=CLOSE_MANUAL)
                    if ok:
                        flag_fills(len(portfolio["trade_history"]) - 1, "Manual close")
                        trade = portfolio["trade_history"][-1]
                        toast_option("closed", trade["trade_type"], trade["strike"],
                                     trade["exit_price"])
                        st.rerun()
                    else:
                        st.error(msg)

                if do_sl:
                    p["stop_loss_premium"] = p["entry_premium"] * (1 - new_sl_pct / 100)
                    _persist_portfolio(portfolio)
                    st.toast(f"✅ SL → {new_sl_pct}% drop", icon="✅")
                    st.rerun()
                if do_tp:
                    p["take_profit_premium"] = p["entry_premium"] * (1 + new_tp_pct / 100)
                    _persist_portfolio(portfolio)
                    st.toast(f"✅ TP → {new_tp_pct}% gain", icon="✅")
                    st.rerun()

                st.markdown("---")
        else:
            st.caption("No open options positions.")

        st.markdown("#### Manual Options Trade")
        atm_strike = get_atm_strike(bnf_price or 45000, step=100)
        with st.form("manual_opt_form", clear_on_submit=False):
            o_type   = st.radio("Type", ["call", "put"], horizontal=True)
            o_strike = st.number_input("Strike", value=atm_strike,
                                       min_value=10000, max_value=100000, step=100)
            o_lots   = st.number_input("Lots", min_value=1, max_value=10, value=1, step=1)
            o_reason = st.text_input("Reason", placeholder="hedge / directional")

            if bnf_price:
                mid_p = black_scholes(bnf_price, int(o_strike), tte_yr, RISK_FREE_RATE, iv, o_type)
                ask_p = mid_p * (1 + OPT_SPREAD_PCT)
                bid_p = mid_p * (1 - OPT_SPREAD_PCT)
                st.caption(
                    f"BSM Mid ₹{mid_p:.2f} · Ask ₹{ask_p:.2f} · Bid ₹{bid_p:.2f} · "
                    f"Cost: ₹{ask_p * o_lots * BANKNIFTY_LOT_SIZE:,.0f}"
                )
                _kq = kotak_option_lookup(
                    fetch_kotak_option_chain(bnf_price) if KOTAK_ENABLED else None,
                    float(o_strike), o_type,
                )
                if _kq and _kq.get("ltp"):
                    _lb, _la = _kq.get("bid"), _kq.get("ask")
                    _bidask = (f" · Bid ₹{_lb:.2f}" if _lb else "") + (f" · Ask ₹{_la:.2f}" if _la else "")
                    _oi = _kq.get("oi")
                    st.caption(
                        f"🟢 Kotak LIVE  LTP ₹{_kq['ltp']:.2f}{_bidask}"
                        + (f" · OI {int(_oi):,}" if _oi else "")
                    )
                g = get_greeks(bnf_price, int(o_strike), tte_yr, RISK_FREE_RATE, iv, o_type)
                theta_mult = 3.0 if is_expiry_day else 1.0
                st.caption(
                    f"Δ {g['delta']:+.3f}  Γ {g['gamma']:.5f}  "
                    f"θ {g['theta']*theta_mult:+.2f}/day{'  ⚡3×decay' if is_expiry_day else ''}  "
                    f"ν {g['vega']:+.2f}/1%"
                )

            do_buy_opt = st.form_submit_button("Buy Option", type="primary", width="stretch")

        if do_buy_opt:
            if bnf_price:
                ok, msg = buy_option(portfolio, o_type, int(o_strike), bnf_price, iv,
                                     lots=int(o_lots),
                                     reason=f"manual — {o_reason or 'no reason'}")
                if ok:
                    pos_new = portfolio["options_positions"][-1]
                    toast_option("bought", o_type, int(o_strike), pos_new["entry_premium"])
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
            else:
                st.error("BANK NIFTY price unavailable.")

    # Options chain preview — real Kotak Neo premiums/OI when available,
    # Black-Scholes otherwise.
    if bnf_price:
        kchain = fetch_kotak_option_chain(bnf_price) if KOTAK_ENABLED else None

        if kchain and kchain.get("strikes"):
            title = f"Options Chain — LIVE (Kotak Neo, exp {kchain['expiry']})"
            with st.expander(title):
                st.caption(
                    f"Real traded premiums & open interest · {len(kchain['strikes'])} strikes "
                    f"· fetched {kchain['fetched_at']} · read-only feed"
                )
                chain_rows = []
                for row in kchain["strikes"]:
                    s = row["strike"]
                    c, p = row.get("call") or {}, row.get("put") or {}
                    def _px(v):
                        return f"₹{v:.2f}" if isinstance(v, (int, float)) else "—"
                    def _oi(v):
                        return f"{int(v):,}" if isinstance(v, (int, float)) else "—"
                    chain_rows.append({
                        "Call OI":  _oi(c.get("oi")),
                        "Call Bid": _px(c.get("bid")),
                        "Call LTP": _px(c.get("ltp")),
                        "Call Ask": _px(c.get("ask")),
                        "Strike":   int(s),
                        "Put Bid":  _px(p.get("bid")),
                        "Put LTP":  _px(p.get("ltp")),
                        "Put Ask":  _px(p.get("ask")),
                        "Put OI":   _oi(p.get("oi")),
                        "Moneyness": "🎯 ATM" if abs(s - bnf_price) < 50 else ("ITM" if s < bnf_price else "OTM"),
                    })
                st.dataframe(pd.DataFrame(chain_rows), width="stretch", hide_index=True)
        else:
            label = "Options Chain — Bid / Ask (BSM)"
            if KOTAK_ENABLED and kotak_last_error():
                label += "  ·  live feed unavailable"
            with st.expander(label):
                if KOTAK_ENABLED and kotak_last_error():
                    st.caption(f"Kotak live feed fell back to Black-Scholes: {kotak_last_error()}")
                strikes = get_nearby_strikes(bnf_price, n=6, step=100)
                chain_rows = []
                for s in strikes:
                    mid_c = black_scholes(bnf_price, s, tte_yr, RISK_FREE_RATE, iv, "call")
                    mid_p = black_scholes(bnf_price, s, tte_yr, RISK_FREE_RATE, iv, "put")
                    cg    = get_greeks(bnf_price, s, tte_yr, RISK_FREE_RATE, iv, "call")
                    chain_rows.append({
                        "Strike":    s,
                        "Call Bid":  f"₹{mid_c * (1-OPT_SPREAD_PCT):.2f}",
                        "Call Ask":  f"₹{mid_c * (1+OPT_SPREAD_PCT):.2f}",
                        "C Δ":       f"{cg['delta']:+.3f}",
                        "Put Bid":   f"₹{mid_p * (1-OPT_SPREAD_PCT):.2f}",
                        "Put Ask":   f"₹{mid_p * (1+OPT_SPREAD_PCT):.2f}",
                        "Moneyness": "🎯 ATM" if abs(s - bnf_price) < 50 else ("ITM" if s < bnf_price else "OTM"),
                    })
                st.dataframe(pd.DataFrame(chain_rows), width="stretch", hide_index=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — TRADE HISTORY
# ══════════════════════════════════════════════════════════════════════════════
with tab_hist:
    history = portfolio["trade_history"]
    if history:
        df_hist = pd.DataFrame(history)
        df_hist["time"] = df_hist["time"].apply(lambda x: x.strftime("%Y-%m-%d %H:%M:%S"))
        display = df_hist[["time","asset","asset_type","trade_type",
                            "entry_price","exit_price","quantity",
                            "pnl","pnl_pct","hold_duration","reason"]].copy()
        display["price"] = [(t.get("price_source") or "unknown").replace("_", " ")
                            for t in history]
        display.columns = ["Time","Asset","Type","Side",
                           "Entry ₹","Exit ₹","Qty","P&L ₹","P&L %","Duration","Reason",
                           "Price"]
        display["Entry ₹"] = display["Entry ₹"].apply(lambda x: f"₹{x:,.2f}")
        display["Exit ₹"]  = display["Exit ₹"].apply(lambda x: f"₹{x:,.2f}")
        display["P&L ₹"]   = display["P&L ₹"].apply(lambda x: f"₹{x:+,.0f}")
        display["P&L %"]   = display["P&L %"].apply(lambda x: f"{x:+.2f}%")
        st.dataframe(display[::-1], width="stretch", hide_index=True)

        pnls     = df_hist["pnl"].values
        win_rate = len(pnls[pnls > 0]) / len(pnls) * 100 if len(pnls) else 0
        st.divider()
        s1, s2, s3, s4, s5, s6 = st.columns(6)
        s1.metric("Total Trades",  len(pnls))
        s2.metric("Win Rate",      f"{win_rate:.1f}%")
        s3.metric("Realised P&L",  format_inr(sum(pnls)))
        s4.metric("Avg/Trade",     format_inr(float(np.mean(pnls))))
        s5.metric("Best",          format_inr(float(np.max(pnls))))
        s6.metric("Worst",         format_inr(float(np.min(pnls))))
    else:
        st.info("No closed trades yet.")

    if st.session_state.notifications:
        st.divider()
        st.markdown("#### Activity Log")
        for n in reversed(st.session_state.notifications[-20:]):
            st.caption(f"`{n['time'].strftime('%H:%M:%S')}` {n['msg']}")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 4 — ANALYTICS
# ══════════════════════════════════════════════════════════════════════════════
with tab_analytics:
    c_left, c_right = st.columns([3, 2])
    with c_left:
        st.plotly_chart(build_equity_curve(), width="stretch", key="eq_curve")
    with c_right:
        st.plotly_chart(
            build_allocation_pie(eq_val, opt_val, cash_now),
            width="stretch", key="alloc_pie",
        )

    st.divider()
    history_vals = [h["value"] for h in portfolio["portfolio_history"]] if portfolio["portfolio_history"] else [TOTAL_CAPITAL]
    peak         = max(history_vals)
    trough_idx   = history_vals.index(peak)
    trough       = min(history_vals[trough_idx:]) if trough_idx < len(history_vals) else peak
    max_dd       = (peak - trough) / peak * 100 if peak > 0 else 0
    total_ret    = (tv - TOTAL_CAPITAL) / TOTAL_CAPITAL * 100
    sharpe       = 0.0
    if len(history_vals) > 10:
        rets   = pd.Series(history_vals).pct_change().dropna()
        rf_per = 0.065 / (252 * 78)
        sharpe = (rets.mean() - rf_per) / (rets.std() + 1e-12) * np.sqrt(252 * 78)

    exposure_pct = (eq_val + opt_val) / tv * 100 if tv > 0 else 0
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Total Return",    format_pct(total_ret))
    m2.metric("Today P&L",
              "Unavailable" if loss_unavailable else format_inr(today_pnl))
    m3.metric("Max Drawdown",    f"-{max_dd:.2f}%")
    m4.metric("Sharpe (approx)", f"{sharpe:.2f}")
    m5.metric("Exposure",        f"{exposure_pct:.1f}%",
              "🔴 High" if exposure_pct > MAX_TOTAL_EXPOSURE_PCT * 100 else "🟢 OK")
    m6.metric("Open Positions",  f"{len(portfolio['equity_positions'])} eq  "
                                 f"{len(portfolio['options_positions'])} opt")

    # Watchlist
    st.divider()
    st.markdown("#### Watchlist Snapshot")
    watch_rows = []
    for t in EQUITY_TICKERS:
        df_w = market_data.get(t)
        if df_w is not None and not df_w.empty:
            cp_w  = float(df_w["Close"].iloc[-1])
            chg_w = get_price_change_pct(df_w)
            rsi_w = df_w["RSI"].iloc[-1]
            sig_w = str(df_w["signal"].iloc[-1])
            in_p  = t in portfolio["equity_positions"]
            watch_rows.append({
                "Ticker": t.replace(".NS",""), "CMP ₹": f"₹{cp_w:,.2f}",
                "Day %": f"{chg_w:+.2f}%",
                "RSI": f"{rsi_w:.1f}" if not pd.isna(rsi_w) else "-",
                "Signal": sig_w.upper(), "MA5 ₹": f"₹{df_w['MA9'].iloc[-1]:,.2f}",
                "MA13 ₹": f"₹{df_w['MA21'].iloc[-1]:,.2f}",
                "Open": "✅" if in_p else "",
            })
        else:
            watch_rows.append({"Ticker": t.replace(".NS",""), "CMP ₹": "N/A",
                               "Day %": "-", "RSI": "-", "Signal": "-",
                               "MA5 ₹": "-", "MA13 ₹": "-", "Open": ""})
    if watch_rows:
        st.dataframe(pd.DataFrame(watch_rows), width="stretch", hide_index=True)

    # All-time P&L from DB
    st.divider()
    st.markdown("#### Session History (from database)")
    alltime_pnl   = _db(db.get_all_time_pnl)
    analytics_hist = _db(db.get_analytics_history)
    at1, at2 = st.columns(2)
    at1.metric("All-Time P&L (DB)", format_inr(alltime_pnl),
               delta_color="normal" if alltime_pnl >= 0 else "inverse")
    at2.metric("Analytics Snapshots", len(analytics_hist))

    if len(analytics_hist) > 1:
        df_ah = pd.DataFrame(analytics_hist)
        df_ah["timestamp"] = pd.to_datetime(df_ah["timestamp"])
        fig_ah = go.Figure(go.Scatter(
            x=df_ah["timestamp"], y=df_ah["portfolio_value"],
            line=dict(color="#42a5f5", width=2), fill="tozeroy", name="Portfolio (DB)",
        ))
        fig_ah.update_layout(**DARK_LAYOUT, height=220,
                             title="Historical Portfolio Value (DB snapshots)",
                             xaxis_title="Time", yaxis_title="₹")
        fig_ah.update_xaxes(gridcolor="#1e1e3a")
        fig_ah.update_yaxes(gridcolor="#1e1e3a")
        st.plotly_chart(fig_ah, width="stretch", key="hist_curve")

    st.divider()
    st.markdown("#### Capital Breakdown")
    bd1, bd2, bd3, bd4, bd5 = st.columns(5)
    bd1.metric("Starting Capital",  format_inr(TOTAL_CAPITAL))
    bd2.metric("Equity Cash",       format_inr(portfolio["equity_cash"]))
    bd3.metric("Options Cash",      format_inr(portfolio["options_cash"]))
    bd4.metric("Equity Positions",  format_inr(eq_val))
    bd5.metric("Options Positions", format_inr(opt_val))


# ══════════════════════════════════════════════════════════════════════════════
# FOOTER
# ══════════════════════════════════════════════════════════════════════════════
last_save = _db(db.get_last_save_time)
last_save_fmt = (
    datetime.fromisoformat(last_save).strftime("%H:%M:%S")
    if last_save else "not yet saved"
)
sim_tag = "  ·  ⚡ Simulation Mode" if sim_mode else ""
st.divider()
st.caption(
    f"⏱ {datetime.now().strftime('%H:%M:%S IST')}  ·  "
    f"Refresh every {REFRESH_SECONDS}s  ·  "
    f"IV effective {effective_iv*100:.1f}%{sim_tag}  ·  "
    f"💾 Last saved: {last_save_fmt}  ·  "
    f"Paper trading only — not financial advice."
)
