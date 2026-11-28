"""股價資料(證交所與櫃買中心的公開資料)。

- 全市場最新收盤:上市 STOCK_DAY_ALL + 上櫃 tpex_mainboard_quotes,各一個請求。
- 單一 ETF 的歷史日收盤:證交所 STOCK_DAY,一個月一個請求。
"""
import time
from datetime import date

import requests

from .sources import TIMEOUT, UA

TWSE_ALL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_ALL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes"
TWSE_MONTH = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
PAUSE = 2.5   # 證交所對頻繁查詢會暫時封鎖,歷史查詢放慢

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    code   TEXT NOT NULL,
    date   TEXT NOT NULL,
    close  REAL,
    change REAL,      -- 漲跌(元)
    volume REAL,      -- 成交股數
    value  REAL,      -- 成交金額
    PRIMARY KEY (code, date)
);
"""


def _f(v):
    try:
        return float(str(v).replace(",", "").replace("+", "").replace("X", "").strip())
    except ValueError:
        return None


def _roc(s):
    """'1151124' 或 '115/11/24' -> '2026-11-24'"""
    s = s.replace("/", "")
    return f"{int(s[:-4]) + 1911}-{s[-4:-2]}-{s[-2:]}"


def _save(conn, rows):
    conn.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?)", rows)
    conn.commit()


def update_latest(conn):
    """抓全市場最新一日收盤(上市 + 上櫃)。回傳寫入筆數。"""
    conn.executescript(SCHEMA)
    rows = []
    r = requests.get(TWSE_ALL, headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    for x in r.json():
        close = _f(x.get("ClosingPrice"))
        if close:
            rows.append((x["Code"].strip(), _roc(x["Date"]), close, _f(x.get("Change")),
                         _f(x.get("TradeVolume")), _f(x.get("TradeValue"))))
    r = requests.get(TPEX_ALL, headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    for x in r.json():
        close = _f(x.get("Close"))
        if close:
            rows.append((x["SecuritiesCompanyCode"].strip(), _roc(x["Date"]), close,
                         _f(x.get("Change")), _f(x.get("TradingShares")),
                         _f(x.get("TransactionAmount"))))
    _save(conn, rows)
    return len(rows)


def fetch_month(code, year, month):
    r = requests.get(TWSE_MONTH, headers={"User-Agent": UA}, timeout=TIMEOUT,
                     params={"date": f"{year}{month:02d}01", "stockNo": code, "response": "json"})
    r.raise_for_status()
    body = r.json()
    if body.get("stat") != "OK":
        return []
    # 欄位順序:日期, 成交股數, 成交金額, 開盤, 最高, 最低, 收盤, 漲跌價差, 成交筆數
    return [(code, _roc(d[0]), _f(d[6]), _f(d[7]), _f(d[1]), _f(d[2]))
            for d in body.get("data") or [] if _f(d[6])]


def backfill_etfs(conn, log=print):
    """補齊每一檔 ETF 從第一筆持股資料那個月到現在的日收盤。已完整的月份會略過。"""
    conn.executescript(SCHEMA)
    today = date.today()
    for code, first in conn.execute(
            "SELECT etf, MIN(date) FROM snapshots GROUP BY etf ORDER BY etf").fetchall():
        have = {r[0] for r in conn.execute(
            "SELECT DISTINCT substr(date,1,7) FROM prices WHERE code=?", (code,))}
        y, m = int(first[:4]), int(first[5:7])
        added = 0
        while (y, m) <= (today.year, today.month):
            key = f"{y}-{m:02d}"
            if key not in have or (y, m) == (today.year, today.month):
                try:
                    rows = fetch_month(code, y, m)
                except Exception as e:
                    log(f"  {code} {key} 失敗:{type(e).__name__}: {e}")
                    rows = []
                _save(conn, rows)
                added += len(rows)
                time.sleep(PAUSE)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        log(f"{code}: 新增 {added} 筆日收盤")
