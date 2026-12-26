"""Schema upgrades: idempotent, backed up first, all-or-nothing."""

import sqlite3
from pathlib import Path

import pytest

import database as db

from conftest import execute, query

# The schema as first released, written out so the test does not depend on database.py.
ORIGINAL_SCHEMA = """
CREATE TABLE portfolio_state (id INTEGER PRIMARY KEY, cash_equity REAL, cash_options REAL,
    total_pnl REAL, daily_pnl REAL, last_updated TEXT, algo_halted INTEGER);
CREATE TABLE open_positions (position_id TEXT PRIMARY KEY, asset_type TEXT, ticker TEXT,
    entry_price REAL, avg_entry_price REAL, current_price REAL, quantity INTEGER,
    original_quantity INTEGER, stop_loss REAL, take_profit REAL, entry_time TEXT,
    avg_down_done INTEGER, option_type TEXT, strike REAL, lots INTEGER, entry_premium REAL,
    stop_loss_pct REAL, take_profit_pct REAL, reason TEXT);
CREATE TABLE trade_history (trade_id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT,
    asset_type TEXT, ticker TEXT, trade_type TEXT, entry_price REAL, exit_price REAL,
    quantity INTEGER, pnl REAL, pnl_pct REAL, hold_duration_seconds INTEGER, reason TEXT,
    is_manual INTEGER);
CREATE TABLE portfolio_analytics (timestamp TEXT, portfolio_value REAL, equity_value REAL,
    options_value REAL, cash REAL);
"""

ROWS = """
INSERT INTO portfolio_state VALUES (1, 1000, 2000, 5, 0, '2026-09-04T10:00:00', 0);
INSERT INTO open_positions (position_id, asset_type, ticker, entry_price, quantity,
    stop_loss, take_profit, entry_time)
    VALUES ('eq_X', 'equity', 'X', 100, 10, 98, 104, '2026-09-04T09:30:00');
INSERT INTO trade_history (timestamp, asset_type, ticker, trade_type, entry_price,
    exit_price, quantity, pnl, pnl_pct, hold_duration_seconds, reason, is_manual)
    VALUES ('2026-09-04T09:45:00', 'equity', 'Y', 'long', 10, 11, 1, 1, 10, 60, 'old', 0);
INSERT INTO portfolio_analytics VALUES ('2026-09-04T09:50:00', 1, 2, 3, 4);
"""

TABLES = ["portfolio_state", "open_positions", "trade_history", "portfolio_analytics"]


@pytest.fixture
def legacy():
    execute(ORIGINAL_SCHEMA + ROWS)


def dump(path=None) -> list[str]:
    conn = sqlite3.connect(path or db.DB_PATH)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        return [f"version={version}", *conn.iterdump()]
    finally:
        conn.close()


def backups() -> list[Path]:
    return sorted(Path(db.BACKUP_DIR).glob("*.db"))


def original_values(path=None) -> dict:
    """Every original column of every table: what an upgrade must not change."""
    columns = {t: ", ".join(db._BASE_TABLES[t]) for t in TABLES}
    return {t: query(f"SELECT {columns[t]} FROM {t}", path) for t in TABLES}


def version() -> int:
    return query("PRAGMA user_version")[0]["user_version"]


def test_upgrade_preserves_everything_and_backs_up_first(legacy):
    before_dump, before_values = dump(), original_values()

    db.init_db()

    assert version() == db.SCHEMA_VERSION
    assert original_values() == before_values
    [backup] = backups()
    assert dump(str(backup)) == before_dump          # pre-upgrade state exactly
    assert query("PRAGMA integrity_check", str(backup)) == [{"integrity_check": "ok"}]

    restored = db.load_state()["portfolio"]
    assert restored["equity_cash"] == 1000 and restored["options_cash"] == 2000
    assert restored["equity_positions"]["X"]["quantity"] == 10
    assert restored["trade_history"][0]["asset"] == "Y"
    assert restored["trade_history"][0]["price_source"] is None


def test_repeated_upgrades_change_nothing(legacy):
    db.init_db()
    upgraded = dump()

    for _ in range(3):
        db.init_db()
    db._upgrade()   # even a direct second call is a no-op

    assert dump() == upgraded
    assert len(backups()) == 1


def test_partially_upgraded_database_is_completed(legacy):
    execute("ALTER TABLE trade_history ADD COLUMN trade_uid TEXT;"
            "ALTER TABLE open_positions ADD COLUMN position_uid TEXT;")
    before = original_values()

    db.init_db()

    assert version() == db.SCHEMA_VERSION
    assert original_values() == before


def test_failed_upgrade_leaves_the_database_exactly_as_it_was(legacy):
    # Two rows sharing a uid make the unique index fail, after columns were added.
    execute("ALTER TABLE trade_history ADD COLUMN trade_uid TEXT;"
            "UPDATE trade_history SET trade_uid = 'dup';"
            "INSERT INTO trade_history (timestamp, trade_uid) VALUES ('x', 'dup');")
    before = dump()

    with pytest.raises(db.StorageError):
        db.init_db()

    assert dump() == before


def test_failure_midway_through_ddl_rolls_back(legacy, monkeypatch):
    broken = {table: dict(columns) for table, columns in db._ADDED_COLUMNS.items()}
    broken["trade_history"]["impossible"] = "TEXT NOT NULL"   # SQLite refuses this
    monkeypatch.setattr(db, "_ADDED_COLUMNS", broken)
    before = dump()

    with pytest.raises(db.StorageError):
        db.init_db()

    assert dump() == before


def test_no_upgrade_without_a_backup(legacy, monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    monkeypatch.setattr(db, "BACKUP_DIR", str(blocker))
    before = dump()

    with pytest.raises(db.StorageError, match="verified backup"):
        db.init_db()

    assert dump() == before


def test_new_database_starts_at_the_current_version():
    db.init_db()
    assert version() == db.SCHEMA_VERSION
    assert backups() == []
    assert db.load_state()["portfolio"] is None


def test_version_2_database_gains_the_day_baseline(legacy):
    db.init_db()
    execute("DROP TABLE day_baseline; PRAGMA user_version = 2;")
    before = original_values()

    db.init_db()

    assert version() == db.SCHEMA_VERSION
    assert original_values() == before
    assert query("SELECT * FROM day_baseline") == []
    assert len(backups()) == 2


def test_version_3_database_gains_the_mark_source_column(legacy):
    db.init_db()
    execute("ALTER TABLE open_positions DROP COLUMN mark_source; PRAGMA user_version = 3;")
    before = original_values()

    db.init_db()

    assert version() == db.SCHEMA_VERSION
    assert original_values() == before
    assert {r["mark_source"] for r in query("SELECT mark_source FROM open_positions")} == {None}
    assert len(backups()) == 2


def test_version_4_baseline_gains_the_simulated_fill_column(legacy):
    db.init_db()
    execute("ALTER TABLE day_baseline DROP COLUMN simulated_fill; "
            "INSERT INTO day_baseline VALUES (1, '2026-12-21', 123.0); PRAGMA user_version = 4;")

    db.init_db()

    assert version() == 5
    assert query("SELECT * FROM day_baseline") == [
        {"id": 1, "trading_date": "2026-12-21", "equity": 123.0, "simulated_fill": None}]
    assert db.load_state()["portfolio"]["simulated_fill"] is False
