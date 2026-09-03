"""SQLite persistence for trading simulator state."""

import sqlite3
import os
import json
from datetime import datetime

from config import DB_PATH, TOTAL_CAPITAL, EQUITY_CAPITAL, OPTIONS_CAPITAL


# ─── Schema ───────────────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS portfolio_state (
    id            INTEGER PRIMARY KEY,
    cash_equity   REAL,
    cash_options  REAL,
    total_pnl     REAL,
    daily_pnl     REAL,
    last_updated  TEXT,
    algo_halted   INTEGER
);

CREATE TABLE IF NOT EXISTS open_positions (
    position_id       TEXT PRIMARY KEY,
    asset_type        TEXT,
    ticker            TEXT,
    entry_price       REAL,
    avg_entry_price   REAL,
    current_price     REAL,
    quantity          INTEGER,
    original_quantity INTEGER,
    stop_loss         REAL,
    take_profit       REAL,
    entry_time        TEXT,
    avg_down_done     INTEGER,
    option_type       TEXT,
    strike            REAL,
    lots              INTEGER,
    entry_premium     REAL,
    stop_loss_pct     REAL,
    take_profit_pct   REAL,
    reason            TEXT
);

CREATE TABLE IF NOT EXISTS trade_history (
    trade_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp            TEXT,
    asset_type           TEXT,
    ticker               TEXT,
    trade_type           TEXT,
    entry_price          REAL,
    exit_price           REAL,
    quantity             INTEGER,
    pnl                  REAL,
    pnl_pct              REAL,
    hold_duration_seconds INTEGER,
    reason               TEXT,
    is_manual            INTEGER
);

CREATE TABLE IF NOT EXISTS portfolio_analytics (
    timestamp       TEXT,
    portfolio_value REAL,
    equity_value    REAL,
    options_value   REAL,
    cash            REAL
);
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_db() -> None:
    with _conn() as c:
        c.executescript(_DDL)


def db_exists() -> bool:
    return os.path.exists(DB_PATH)


def wipe_db() -> None:
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)


# ─── Save ─────────────────────────────────────────────────────────────────────

def save_portfolio_state(portfolio: dict, total_value: float, daily_pnl: float) -> None:
    now = datetime.now().isoformat()
    with _conn() as c:
        c.execute("DELETE FROM portfolio_state")
        c.execute(
            "INSERT INTO portfolio_state VALUES (1,?,?,?,?,?,?)",
            (
                portfolio["equity_cash"],
                portfolio["options_cash"],
                total_value - TOTAL_CAPITAL,
                daily_pnl,
                now,
                int(portfolio["trading_halted"]),
            ),
        )


def save_open_positions(portfolio: dict) -> None:
    with _conn() as c:
        c.execute("DELETE FROM open_positions")
        # Equity positions
        for ticker, p in portfolio["equity_positions"].items():
            c.execute(
                """INSERT OR REPLACE INTO open_positions VALUES
                   (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    f"eq_{ticker}",
                    "equity",
                    ticker,
                    p["entry_price"],
                    p.get("avg_entry_price", p["entry_price"]),
                    p.get("current_price", p["entry_price"]),
                    p["quantity"],
                    p.get("original_quantity", p["quantity"]),
                    p["stop_loss"],
                    p["take_profit"],
                    p["entry_time"].isoformat(),
                    int(p.get("avg_down_done", False)),
                    None, None, None, None, None, None,
                    p.get("reason", ""),
                ),
            )
        # Options positions
        for i, p in enumerate(portfolio["options_positions"]):
            ep  = p["entry_premium"]
            sl  = p["stop_loss_premium"]
            tp  = p["take_profit_premium"]
            sl_pct = (1 - sl / ep) * 100 if ep else 0
            tp_pct = (tp / ep - 1) * 100 if ep else 0
            c.execute(
                """INSERT OR REPLACE INTO open_positions VALUES
                   (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    f"opt_{i}_{p['strike']}_{p['option_type']}",
                    "option",
                    f"BANKNIFTY_{p['option_type'].upper()}_{p['strike']}",
                    ep,
                    ep,
                    p.get("current_premium", ep),
                    p["lots"] * 15,
                    p["lots"],
                    sl,
                    tp,
                    p["entry_time"].isoformat(),
                    0,
                    p["option_type"],
                    float(p["strike"]),
                    p["lots"],
                    ep,
                    sl_pct,
                    tp_pct,
                    p.get("reason", ""),
                ),
            )


def save_trade(trade: dict) -> None:
    held = trade.get("hold_duration", "0m 0s")
    try:
        parts    = held.replace("m", "").replace("s", "").split()
        held_sec = int(parts[0]) * 60 + int(parts[1]) if len(parts) == 2 else 0
    except Exception:
        held_sec = 0

    is_manual = 1 if "manual" in trade.get("reason", "").lower() else 0
    with _conn() as c:
        c.execute(
            """INSERT INTO trade_history
               (timestamp,asset_type,ticker,trade_type,entry_price,exit_price,
                quantity,pnl,pnl_pct,hold_duration_seconds,reason,is_manual)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                trade["time"].isoformat(),
                trade.get("asset_type", "equity"),
                trade.get("asset", trade.get("ticker", "")),
                trade.get("trade_type", ""),
                trade["entry_price"],
                trade["exit_price"],
                trade["quantity"],
                trade["pnl"],
                trade["pnl_pct"],
                held_sec,
                trade.get("reason", ""),
                is_manual,
            ),
        )


def save_analytics(portfolio_value: float, equity_value: float,
                   options_value: float, cash: float) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO portfolio_analytics VALUES (?,?,?,?,?)",
            (datetime.now().isoformat(), portfolio_value, equity_value, options_value, cash),
        )


# ─── Load ─────────────────────────────────────────────────────────────────────

def load_state() -> dict | None:
    """
    Return a dict with keys: portfolio, trade_history, last_updated, total_pnl.
    Returns None if database has no saved state.
    """
    if not db_exists():
        return None
    try:
        init_db()
        with _conn() as c:
            row = c.execute("SELECT * FROM portfolio_state WHERE id=1").fetchone()
            if row is None:
                return None

            portfolio = {
                "equity_cash":       row["cash_equity"],
                "options_cash":      row["cash_options"],
                "equity_positions":  {},
                "options_positions": [],
                "trade_history":     [],
                "portfolio_history": [],
                "start_of_day_value": float(TOTAL_CAPITAL),
                "trading_halted":    bool(row["algo_halted"]),
                "algo_running":      True,
            }

            # Restore open positions
            positions = c.execute("SELECT * FROM open_positions").fetchall()
            for p in positions:
                if p["asset_type"] == "equity":
                    portfolio["equity_positions"][p["ticker"]] = {
                        "ticker":            p["ticker"],
                        "entry_price":       p["entry_price"],
                        "avg_entry_price":   p["avg_entry_price"] or p["entry_price"],
                        "current_price":     p["current_price"] or p["entry_price"],
                        "quantity":          p["quantity"],
                        "original_quantity": p["original_quantity"] or p["quantity"],
                        "entry_time":        datetime.fromisoformat(p["entry_time"]),
                        "stop_loss":         p["stop_loss"],
                        "take_profit":       p["take_profit"],
                        "unrealised_pnl":    0.0,
                        "reason":            p["reason"] or "",
                        "avg_down_done":     bool(p["avg_down_done"]),
                    }
                elif p["asset_type"] == "option":
                    ep     = p["entry_premium"]
                    sl_pct = (p["stop_loss_pct"] or 40) / 100
                    tp_pct = (p["take_profit_pct"] or 80) / 100
                    portfolio["options_positions"].append({
                        "option_type":         p["option_type"],
                        "strike":              int(p["strike"]),
                        "entry_premium":       ep,
                        "current_premium":     ep,
                        "prev_premium":        ep,
                        "lots":                p["lots"],
                        "expiry":              None,   # will be re-set to next Thursday on load
                        "entry_time":          datetime.fromisoformat(p["entry_time"]),
                        "stop_loss_premium":   ep * (1 - sl_pct),
                        "take_profit_premium": ep * (1 + tp_pct),
                        "unrealised_pnl":      0.0,
                        "reason":              p["reason"] or "",
                        "entry_bnf":           0.0,
                        "avg_down_done":       False,
                    })

            # Re-assign expiry on loaded options
            from utils import get_next_thursday
            expiry = get_next_thursday()
            for op in portfolio["options_positions"]:
                if op["expiry"] is None:
                    op["expiry"] = expiry

            # Restore trade history
            trades = c.execute(
                "SELECT * FROM trade_history ORDER BY trade_id"
            ).fetchall()
            for t in trades:
                portfolio["trade_history"].append({
                    "time":          datetime.fromisoformat(t["timestamp"]),
                    "asset":         t["ticker"],
                    "asset_type":    t["asset_type"],
                    "trade_type":    t["trade_type"],
                    "entry_price":   t["entry_price"],
                    "exit_price":    t["exit_price"],
                    "quantity":      t["quantity"],
                    "pnl":           t["pnl"],
                    "pnl_pct":       t["pnl_pct"],
                    "hold_duration": f"{t['hold_duration_seconds'] // 60}m {t['hold_duration_seconds'] % 60}s",
                    "reason":        t["reason"],
                })

            return {
                "portfolio":    portfolio,
                "last_updated": row["last_updated"],
                "total_pnl":    row["total_pnl"],
            }
    except Exception as e:
        return None


def get_last_save_time() -> str:
    """Return ISO timestamp of last portfolio_state save, or ''."""
    if not db_exists():
        return ""
    try:
        with _conn() as c:
            row = c.execute("SELECT last_updated FROM portfolio_state WHERE id=1").fetchone()
            return row["last_updated"] if row else ""
    except Exception:
        return ""


def get_all_time_pnl() -> float:
    """Sum of all pnl from trade_history table."""
    if not db_exists():
        return 0.0
    try:
        with _conn() as c:
            row = c.execute("SELECT SUM(pnl) as total FROM trade_history").fetchone()
            return float(row["total"] or 0)
    except Exception:
        return 0.0


def get_analytics_history():
    """Return portfolio_analytics rows as list of dicts."""
    if not db_exists():
        return []
    try:
        with _conn() as c:
            rows = c.execute(
                "SELECT * FROM portfolio_analytics ORDER BY timestamp"
            ).fetchall()
            return [dict(r) for r in rows]
    except Exception:
        return []
