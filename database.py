"""
SQLite persistence for trading simulator state.

Safety rules:
  * Every failure raises StorageError. Nothing is swallowed or defaulted.
  * A database is created only when no file exists at DB_PATH.
  * Schema upgrades are backed up first and applied in one transaction.
  * Every write checks a revision number, so a stale session cannot
    overwrite newer data.
"""

import math
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from config import (
    BACKUP_DIR, DB_PATH, EQUITY_CAPITAL, OPTIONS_CAPITAL, TOTAL_CAPITAL,
)


class StorageError(Exception):
    """The database could not be read, upgraded or written."""


class StaleStateError(StorageError):
    """Another session saved after this one loaded its state."""


# ─── Schema ───────────────────────────────────────────────────────────────────

SCHEMA_VERSION = 5   # stored in PRAGMA user_version; 0 = the unversioned original

_BASE_TABLES = {
    "portfolio_state": {
        "id": "INTEGER PRIMARY KEY", "cash_equity": "REAL", "cash_options": "REAL",
        "total_pnl": "REAL", "daily_pnl": "REAL", "last_updated": "TEXT",
        "algo_halted": "INTEGER",
    },
    "open_positions": {
        "position_id": "TEXT PRIMARY KEY", "asset_type": "TEXT", "ticker": "TEXT",
        "entry_price": "REAL", "avg_entry_price": "REAL", "current_price": "REAL",
        "quantity": "INTEGER", "original_quantity": "INTEGER", "stop_loss": "REAL",
        "take_profit": "REAL", "entry_time": "TEXT", "avg_down_done": "INTEGER",
        "option_type": "TEXT", "strike": "REAL", "lots": "INTEGER",
        "entry_premium": "REAL", "stop_loss_pct": "REAL", "take_profit_pct": "REAL",
        "reason": "TEXT",
    },
    "trade_history": {
        "trade_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "timestamp": "TEXT",
        "asset_type": "TEXT", "ticker": "TEXT", "trade_type": "TEXT",
        "entry_price": "REAL", "exit_price": "REAL", "quantity": "INTEGER",
        "pnl": "REAL", "pnl_pct": "REAL", "hold_duration_seconds": "INTEGER",
        "reason": "TEXT", "is_manual": "INTEGER",
    },
    "portfolio_analytics": {
        "timestamp": "TEXT", "portfolio_value": "REAL", "equity_value": "REAL",
        "options_value": "REAL", "cash": "REAL",
    },
}

# Columns added since the original schema. Additive only.
_ADDED_COLUMNS = {
    "day_baseline": {"simulated_fill": "INTEGER"},   # a fill today had no current quote
    "open_positions": {
        "position_uid": "TEXT", "close_seq": "INTEGER", "expiry": "TEXT",
        "mark_source": "TEXT",
    },
    "trade_history": {
        "trade_uid": "TEXT", "entry_time": "TEXT", "close_reason": "TEXT",
        "slippage_cost": "REAL", "expiry": "TEXT", "price_source": "TEXT",
    },
}

# Tables added since the original schema.
_ADDED_TABLES = {
    "db_revision": "(id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL)",
    # Day-opening equity for the current trading day (single row).
    "day_baseline": ("(id INTEGER PRIMARY KEY CHECK (id = 1), "
                     "trading_date TEXT NOT NULL, equity REAL NOT NULL)"),
}

_UID_INDEX = "ux_trade_history_uid"


# ─── Connections ──────────────────────────────────────────────────────────────

def _uri(path: str, mode: str) -> str:
    return f"{Path(path).resolve().as_uri()}?mode={mode}"


@contextmanager
def _transaction(write: bool = False):
    """
    One transaction on the EXISTING database (mode=rw never creates a file).
    Commits on success, rolls back on any exception, always closes.
    """
    conn = None
    try:
        conn = sqlite3.connect(_uri(DB_PATH, "rw"), uri=True, timeout=5,
                               isolation_level=None)
        conn.row_factory = sqlite3.Row
        # IMMEDIATE takes the write lock up front, so check-then-write is atomic.
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except (sqlite3.Error, OSError) as e:
        raise StorageError(f"Database error at {DB_PATH}: {e}") from e
    finally:
        if conn is not None:
            if conn.in_transaction:
                conn.rollback()
            conn.close()


def _columns(c, table: str) -> set[str]:
    return {row[1] for row in c.execute(f"PRAGMA table_info({table})")}


def _row_counts(c) -> dict[str, int]:
    tables = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


def _check_integrity(c) -> None:
    result = [row[0] for row in c.execute("PRAGMA integrity_check")]
    if result != ["ok"]:
        raise StorageError(f"Integrity check failed for {DB_PATH}: {result[:3]}")


# ─── Backup ───────────────────────────────────────────────────────────────────

def backup_database(label: str) -> str:
    """Copy the database to BACKUP_DIR, verify the copy, return its path."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = os.path.join(BACKUP_DIR, f"trading_data_{label}_{stamp}.db")
    source = target = None
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        if os.path.exists(dest):
            raise StorageError(f"Backup already exists: {dest}")
        source = sqlite3.connect(_uri(DB_PATH, "ro"), uri=True, timeout=5)
        target = sqlite3.connect(dest)
        source.backup(target)
        _check_integrity(target)
        if _row_counts(target) != _row_counts(source):
            raise StorageError("Backup row counts differ from the original.")
    except (sqlite3.Error, OSError, StorageError) as e:
        if target is not None:
            target.close()
            os.remove(dest)   # never leave an unverified file that looks like a backup
            target = None
        raise StorageError(f"Could not create a verified backup at {dest}: {e}") from e
    finally:
        for conn in (source, target):
            if conn is not None:
                conn.close()
    return dest


# ─── Create / upgrade ─────────────────────────────────────────────────────────

def init_db() -> None:
    """Create a new database, or verify and if needed upgrade the existing one."""
    if not os.path.exists(DB_PATH):
        _create_database()
        return
    if os.path.getsize(DB_PATH) == 0:
        raise StorageError(
            f"{DB_PATH} exists but is empty. Restore a backup, or move the file "
            "away to start a new simulation."
        )
    with _transaction() as c:
        _check_integrity(c)
        version = c.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise StorageError(
            f"{DB_PATH} has schema version {version}, newer than this app "
            f"supports ({SCHEMA_VERSION})."
        )
    if version < SCHEMA_VERSION:
        _upgrade()
    with _transaction() as c:
        _validate_schema(c)


def _create_database() -> None:
    """Build the new file under a temporary name so it appears complete or not at all."""
    temp = f"{DB_PATH}.new-{uuid.uuid4().hex}"
    conn = None
    try:
        conn = sqlite3.connect(temp, isolation_level=None)
        conn.execute("BEGIN")
        for table, columns in _BASE_TABLES.items():
            body = ", ".join(f"{name} {kind}" for name, kind in columns.items())
            conn.execute(f"CREATE TABLE {table} ({body})")
        _apply_upgrade(conn)
        conn.execute("COMMIT")
        conn.close()
        conn = None
        if not os.path.exists(DB_PATH):   # another session may have created it
            os.rename(temp, DB_PATH)
    except (sqlite3.Error, OSError) as e:
        raise StorageError(f"Could not create a database at {DB_PATH}: {e}") from e
    finally:
        if conn is not None:
            conn.close()
        if os.path.exists(temp):
            os.remove(temp)


def _upgrade() -> None:
    """Back up, then upgrade in a single transaction: all of it or none of it."""
    with _transaction(write=True) as c:
        if c.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
            return   # another session upgraded while we waited for the lock
        for table, columns in _BASE_TABLES.items():
            missing = set(columns) - _columns(c, table)
            if missing:
                raise StorageError(
                    f"{DB_PATH} is not a recognised simulator database: "
                    f"table {table} lacks {sorted(missing)}."
                )
        # We hold the write lock, so the backup is exactly the pre-upgrade state.
        backup_database("pre-upgrade")
        before = _row_counts(c)
        _apply_upgrade(c)
        after = _row_counts(c)
        if any(after.get(table) != count for table, count in before.items()):
            raise StorageError("Upgrade would change row counts; rolled back.")


def _apply_upgrade(c) -> None:
    """Idempotent DDL. The caller owns the transaction."""
    for table, definition in _ADDED_TABLES.items():
        c.execute(f"CREATE TABLE IF NOT EXISTS {table} {definition}")
    for table, columns in _ADDED_COLUMNS.items():
        existing = _columns(c, table)
        for name, kind in columns.items():
            if name not in existing:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
    # Legacy rows have NULL trade_uid, which a unique index permits.
    c.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {_UID_INDEX} ON trade_history(trade_uid)")
    c.execute("INSERT OR IGNORE INTO db_revision VALUES (1, 0)")
    c.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _validate_schema(c) -> None:
    """A current-version database must be complete; it is never silently repaired."""
    for table, columns in _BASE_TABLES.items():
        expected = set(columns) | set(_ADDED_COLUMNS.get(table, {}))
        missing = expected - _columns(c, table)
        if missing:
            raise StorageError(f"{DB_PATH}: table {table} lacks {sorted(missing)}.")
    for table in _ADDED_TABLES:
        columns = _columns(c, table)
        if not columns:
            raise StorageError(f"{DB_PATH}: table {table} is missing.")
        missing = set(_ADDED_COLUMNS.get(table, {})) - columns
        if missing:
            raise StorageError(f"{DB_PATH}: table {table} lacks {sorted(missing)}.")
    index = c.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                      (_UID_INDEX,)).fetchone()
    if index is None:
        raise StorageError(f"{DB_PATH}: the unique trade index is missing.")
    _read_revision(c)


# ─── Revision ─────────────────────────────────────────────────────────────────

def _read_revision(c) -> int:
    try:
        row = c.execute("SELECT revision FROM db_revision WHERE id=1").fetchone()
    except sqlite3.Error as e:
        raise StorageError(f"{DB_PATH}: cannot read the revision: {e}") from e
    if row is None or not isinstance(row[0], int):
        raise StorageError(f"{DB_PATH}: the revision record is missing or invalid.")
    return row[0]


def _require_current(c, revision: int | None) -> None:
    current = _read_revision(c)
    if revision != current:
        raise StaleStateError(
            "Another tab or session saved newer data "
            f"(this one is at revision {revision}, the database is at {current})."
        )


def check_current(revision: int | None) -> None:
    """Raise unless *revision* is still the newest. Never creates a database."""
    with _transaction() as c:
        _require_current(c, revision)


def _bump_revision(c, revision: int) -> None:
    c.execute("UPDATE db_revision SET revision=? WHERE id=1", (revision + 1,))


# ─── Save ─────────────────────────────────────────────────────────────────────

def save_portfolio(portfolio: dict, total_value: float, daily_pnl: float) -> None:
    """
    Write cash, open positions and any not-yet-saved closed trades in ONE
    transaction. Rejected with StaleStateError if portfolio["revision"] is old.
    """
    unsaved = [t for t in portfolio["trade_history"] if not t.get("persisted")]
    revision = portfolio.get("revision")
    with _transaction(write=True) as c:
        _require_current(c, revision)
        for trade in unsaved:
            _insert_trade(c, trade)
        _write_positions(c, portfolio)
        _write_state(c, portfolio["equity_cash"], portfolio["options_cash"],
                     total_value - TOTAL_CAPITAL, daily_pnl, portfolio["trading_halted"])
        if portfolio.get("day_open_date"):
            c.execute("INSERT OR REPLACE INTO day_baseline "
                      "(id, trading_date, equity, simulated_fill) VALUES (1,?,?,?)",
                      (portfolio["day_open_date"].isoformat(), portfolio["start_of_day_value"],
                       int(portfolio.get("simulated_fill", False))))
        _bump_revision(c, revision)
    # Only reached after a successful commit.
    portfolio["revision"] = revision + 1
    for trade in unsaved:
        trade["persisted"] = True


def reset_simulation(revision: int | None) -> str:
    """
    Discard open positions and restore starting cash. Closed trades and
    analytics are kept. Backs up first; returns the backup path.
    """
    with _transaction(write=True) as c:
        _require_current(c, revision)
        backup = backup_database("pre-reset")
        c.execute("DELETE FROM open_positions")
        c.execute("DELETE FROM day_baseline")   # re-marked from the reset capital
        _write_state(c, float(EQUITY_CAPITAL), float(OPTIONS_CAPITAL), 0.0, 0.0, False)
        _bump_revision(c, revision)
    return backup


def _write_state(c, cash_equity: float, cash_options: float, total_pnl: float,
                 daily_pnl: float, halted: bool) -> None:
    c.execute("DELETE FROM portfolio_state")
    c.execute(
        "INSERT INTO portfolio_state (id, cash_equity, cash_options, total_pnl, "
        "daily_pnl, last_updated, algo_halted) VALUES (1,?,?,?,?,?,?)",
        (cash_equity, cash_options, total_pnl, daily_pnl,
         datetime.now().isoformat(), int(halted)),
    )


_POSITION_COLUMNS = (
    "position_id, asset_type, ticker, entry_price, avg_entry_price, current_price, "
    "quantity, original_quantity, stop_loss, take_profit, entry_time, avg_down_done, "
    "option_type, strike, lots, entry_premium, stop_loss_pct, take_profit_pct, reason, "
    "position_uid, close_seq, expiry, mark_source"
)
_INSERT_POSITION = (f"INSERT INTO open_positions ({_POSITION_COLUMNS}) "
                    f"VALUES ({','.join('?' * 23)})")


def _write_positions(c, portfolio: dict) -> None:
    c.execute("DELETE FROM open_positions")
    # Equity positions
    for ticker, p in portfolio["equity_positions"].items():
        c.execute(
            _INSERT_POSITION,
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
                p.setdefault("uid", uuid.uuid4().hex),
                p.get("close_seq", 0),
                None,
                p.get("mark_source"),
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
            _INSERT_POSITION,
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
                p.setdefault("uid", uuid.uuid4().hex),
                p.get("close_seq", 0),
                p["expiry"].isoformat() if p.get("expiry") else None,
                p.get("mark_source"),
            ),
        )


def _insert_trade(c, trade: dict) -> None:
    entry_time = trade.get("entry_time")
    held_sec = int((trade["time"] - entry_time).total_seconds()) if entry_time else 0
    close_reason = trade.get("close_reason")
    is_manual = int(close_reason in ("manual_sell", "sell_all", "kill_switch"))
    expiry = trade.get("expiry")
    # A duplicate trade_uid violates the unique index and fails the whole save.
    c.execute(
        """INSERT INTO trade_history
           (timestamp,asset_type,ticker,trade_type,entry_price,exit_price,
            quantity,pnl,pnl_pct,hold_duration_seconds,reason,is_manual,
            trade_uid,entry_time,close_reason,slippage_cost,expiry,price_source)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            trade["time"].isoformat(),
            trade.get("asset_type", "equity"),
            trade.get("asset", ""),
            trade.get("trade_type", ""),
            trade["entry_price"],
            trade["exit_price"],
            trade["quantity"],
            trade["pnl"],
            trade["pnl_pct"],
            held_sec,
            trade.get("reason", ""),
            is_manual,
            trade.setdefault("trade_uid", uuid.uuid4().hex),
            entry_time.isoformat() if entry_time else None,
            close_reason,
            trade.get("slippage_cost"),
            expiry.isoformat() if expiry else None,
            trade.get("price_source"),
        ),
    )


def save_analytics(portfolio_value: float, equity_value: float,
                   options_value: float, cash: float, revision: int | None) -> None:
    with _transaction(write=True) as c:
        _require_current(c, revision)
        c.execute(
            "INSERT INTO portfolio_analytics (timestamp, portfolio_value, equity_value, "
            "options_value, cash) VALUES (?,?,?,?,?)",
            (datetime.now().isoformat(), portfolio_value, equity_value, options_value, cash),
        )


# ─── Load ─────────────────────────────────────────────────────────────────────

def load_state() -> dict:
    """
    Return {"portfolio", "revision", "last_updated", "total_pnl"}, read as one
    snapshot. "portfolio" is None only for a valid database holding no state.
    Anything unreadable raises StorageError.
    """
    init_db()
    with _transaction() as c:
        revision = _read_revision(c)
        rows = c.execute("SELECT * FROM portfolio_state").fetchall()
        positions = c.execute("SELECT * FROM open_positions").fetchall()
        trades = c.execute("SELECT * FROM trade_history ORDER BY trade_id").fetchall()
        baseline = c.execute("SELECT * FROM day_baseline WHERE id=1").fetchone()

        if not rows:
            if positions or trades:
                raise StorageError(
                    f"{DB_PATH} has positions or trades but no cash record; "
                    "refusing to start over it."
                )
            return {"portfolio": None, "revision": revision,
                    "last_updated": "", "total_pnl": 0.0}
        try:
            portfolio = _build_portfolio(rows, positions, trades)
            if baseline is not None:
                portfolio["start_of_day_value"] = _number(baseline, "equity", positive=True)
                portfolio["day_open_date"] = date.fromisoformat(baseline["trading_date"])
                portfolio["simulated_fill"] = bool(baseline["simulated_fill"])
        except (ValueError, TypeError, KeyError, OverflowError) as e:
            raise StorageError(f"{DB_PATH} contains unreadable data: {e}") from e
        portfolio["revision"] = revision
        return {"portfolio": portfolio, "revision": revision,
                "last_updated": rows[0]["last_updated"],
                "total_pnl": rows[0]["total_pnl"] or 0.0}


def refresh_from_disk(portfolio: dict) -> None:
    """Replace the persisted parts of *portfolio* with what the database holds."""
    stored = load_state()["portfolio"]
    if stored is None:
        raise StorageError(f"{DB_PATH} no longer holds a portfolio.")
    for key in ("equity_cash", "options_cash", "equity_positions", "options_positions",
                "trade_history", "trading_halted", "start_of_day_value",
                "day_open_date", "simulated_fill", "revision"):
        portfolio[key] = stored[key]


def _number(row, column: str, positive: bool = False) -> float:
    value = row[column]
    if value is None:
        raise ValueError(f"{column} is missing")
    value = float(value)
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"{column} is invalid: {value}")
    return value


def _count(row, column: str) -> int:
    value = _number(row, column, positive=True)
    if not value.is_integer():
        raise ValueError(f"{column} is not a whole number: {value}")
    return int(value)


def _optional_date(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


def _build_portfolio(state_rows, positions, trades) -> dict:
    if len(state_rows) != 1:
        raise ValueError("expected exactly one portfolio_state row")
    state = state_rows[0]
    portfolio = {
        "equity_cash":       _number(state, "cash_equity"),
        "options_cash":      _number(state, "cash_options"),
        "equity_positions":  {},
        "options_positions": [],
        "trade_history":     [],
        "portfolio_history": [],
        "start_of_day_value": float(TOTAL_CAPITAL),
        "day_open_date":     None,
        "simulated_fill":    False,
        "trading_halted":    bool(_number(state, "algo_halted")),
        "algo_running":      False,   # every session opens paused
    }

    for p in positions:
        uid = p["position_uid"] or f"legacy:{p['ticker']}:{p['entry_time']}"
        entry_time = datetime.fromisoformat(p["entry_time"])
        if p["asset_type"] == "equity":
            entry = _number(p, "entry_price", positive=True)
            quantity = _count(p, "quantity")
            portfolio["equity_positions"][p["ticker"]] = {
                "ticker":            p["ticker"],
                "entry_price":       entry,
                "avg_entry_price":   p["avg_entry_price"] or entry,
                "current_price":     p["current_price"] or entry,
                "mark_source":       p["mark_source"],
                "quantity":          quantity,
                "original_quantity": p["original_quantity"] or quantity,
                "entry_time":        entry_time,
                "stop_loss":         _number(p, "stop_loss"),
                "take_profit":       _number(p, "take_profit"),
                "unrealised_pnl":    0.0,
                "reason":            p["reason"] or "",
                "avg_down_done":     bool(p["avg_down_done"]),
                "uid":               uid,
                "close_seq":         p["close_seq"] or 0,
            }
        elif p["asset_type"] == "option":
            premium = _number(p, "entry_premium", positive=True)
            sl_pct = (40 if p["stop_loss_pct"] is None else float(p["stop_loss_pct"])) / 100
            tp_pct = (80 if p["take_profit_pct"] is None else float(p["take_profit_pct"])) / 100
            if p["option_type"] not in ("call", "put"):
                raise ValueError(f"unknown option type: {p['option_type']}")
            last_premium = p["current_price"] or premium
            portfolio["options_positions"].append({
                "option_type":         p["option_type"],
                "strike":              int(_number(p, "strike", positive=True)),
                "entry_premium":       premium,
                "current_premium":     last_premium,
                "mark_source":         p["mark_source"],
                "prev_premium":        last_premium,
                "lots":                _count(p, "lots"),
                # None = unknown (saved before expiry was stored). Never guessed.
                "expiry":              _optional_date(p["expiry"]),
                "entry_time":          entry_time,
                "stop_loss_premium":   premium * (1 - sl_pct),
                "take_profit_premium": premium * (1 + tp_pct),
                "unrealised_pnl":      0.0,
                "reason":              p["reason"] or "",
                "entry_bnf":           0.0,
                "avg_down_done":       False,
                "uid":                 uid,
                "close_seq":           p["close_seq"] or 0,
            })
        else:
            # Dropping it would delete it at the next save.
            raise ValueError(f"unknown asset type: {p['asset_type']}")

    for t in trades:
        held = int(t["hold_duration_seconds"] or 0)
        portfolio["trade_history"].append({
            "time":          datetime.fromisoformat(t["timestamp"]),
            "asset":         t["ticker"],
            "asset_type":    t["asset_type"],
            "trade_type":    t["trade_type"],
            "entry_price":   _number(t, "entry_price"),
            "exit_price":    _number(t, "exit_price"),
            "quantity":      _count(t, "quantity"),
            "pnl":           _number(t, "pnl"),
            "pnl_pct":       _number(t, "pnl_pct"),
            "hold_duration": f"{held // 60}m {held % 60}s",
            "reason":        t["reason"],
            "trade_uid":     t["trade_uid"],
            "entry_time":    datetime.fromisoformat(t["entry_time"]) if t["entry_time"] else None,
            "close_reason":  t["close_reason"],
            "slippage_cost": t["slippage_cost"],
            "expiry":        _optional_date(t["expiry"]),
            "price_source":  t["price_source"],
            "persisted":     True,
        })

    return portfolio


# ─── Remediation ──────────────────────────────────────────────────────────────

# A "legacy:" id marks a position first saved without an expiry column, so any
# expiry now on such a row was filled in by an earlier loader, not recorded.
_FABRICATED_EXPIRY = (
    ("trade_history",  "trade_uid",    "asset_type='option'"),
    ("open_positions", "position_uid", "asset_type='option'"),
)


def clear_fabricated_expiry(apply: bool = False) -> dict:
    """
    List (and with apply=True, set to NULL) invented option expiries. Prices,
    P&L and cash are left as recorded. Does not upgrade the schema.
    """
    changes, backup = [], None
    with _transaction(write=apply) as c:
        for table, uid, only_options in _FABRICATED_EXPIRY:
            where = f"{only_options} AND expiry IS NOT NULL AND {uid} LIKE 'legacy:%'"
            for row in c.execute(f"SELECT {uid} AS uid, expiry FROM {table} WHERE {where}"):
                changes.append({"table": table, "uid": row["uid"], "expiry": row["expiry"]})
        if apply and changes:
            revision = _read_revision(c)
            backup = backup_database("pre-remediation")
            for table, uid, only_options in _FABRICATED_EXPIRY:
                c.execute(f"UPDATE {table} SET expiry=NULL WHERE {only_options} "
                          f"AND {uid} LIKE 'legacy:%'")
            _bump_revision(c, revision)
    return {"changes": changes, "applied": bool(apply and changes), "backup": backup}


def get_last_save_time() -> str:
    """ISO timestamp of the last portfolio_state save, or '' if never saved."""
    with _transaction() as c:
        row = c.execute("SELECT last_updated FROM portfolio_state WHERE id=1").fetchone()
        return row["last_updated"] if row else ""


def get_all_time_pnl() -> float:
    """Sum of all pnl from trade_history."""
    with _transaction() as c:
        row = c.execute("SELECT SUM(pnl) AS total FROM trade_history").fetchone()
        return float(row["total"] or 0)


def get_analytics_history() -> list[dict]:
    with _transaction() as c:
        rows = c.execute("SELECT * FROM portfolio_analytics ORDER BY timestamp").fetchall()
        return [dict(r) for r in rows]
