"""SQLite 儲存層:ETF 清單、每日持股快照、抓取紀錄。"""
import sqlite3
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "etf.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS etfs (
    code     TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    category TEXT NOT NULL,          -- 證交所分類: domestic / foreign / bfIncome ...
    source   TEXT                    -- 對應的抓取模組名稱,NULL 表示尚未支援
);
CREATE TABLE IF NOT EXISTS snapshots (
    etf   TEXT NOT NULL,
    date  TEXT NOT NULL,             -- 持股資料日 (YYYY-MM-DD)
    units REAL,                      -- 流通在外受益權單位數
    aum   REAL,                      -- 基金淨資產
    nav   REAL,                      -- 每單位淨值
    PRIMARY KEY (etf, date)
);
CREATE TABLE IF NOT EXISTS holdings (
    etf    TEXT NOT NULL,
    date   TEXT NOT NULL,
    stock  TEXT NOT NULL,
    name   TEXT,
    shares REAL NOT NULL,
    weight REAL,                     -- 佔淨值百分比
    PRIMARY KEY (etf, date, stock)
);
CREATE TABLE IF NOT EXISTS fetch_log (
    etf        TEXT NOT NULL,
    query_date TEXT NOT NULL,        -- 查詢時帶的日期
    mode       TEXT NOT NULL,        -- daily / backfill
    status     TEXT NOT NULL,        -- ok / nodata / error
    data_date  TEXT,                 -- 實際取得的持股資料日
    message    TEXT,
    fetched_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log ON fetch_log (etf, query_date);
"""


def connect(path=DB_PATH):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def save_snapshot(conn, etf, snap):
    conn.execute(
        "INSERT OR REPLACE INTO snapshots (etf, date, units, aum, nav) VALUES (?,?,?,?,?)",
        (etf, snap.date, snap.units, snap.aum, snap.nav),
    )
    conn.execute("DELETE FROM holdings WHERE etf=? AND date=?", (etf, snap.date))
    conn.executemany(
        "INSERT OR REPLACE INTO holdings (etf, date, stock, name, shares, weight) VALUES (?,?,?,?,?,?)",
        [(etf, snap.date, s, n, sh, w) for s, n, sh, w in snap.holdings],
    )


def log_fetch(conn, etf, query_date, mode, status, data_date=None, message=None):
    conn.execute(
        "INSERT INTO fetch_log VALUES (?,?,?,?,?,?,?)",
        (etf, query_date, mode, status, data_date, message,
         datetime.now().isoformat(timespec="seconds")),
    )
