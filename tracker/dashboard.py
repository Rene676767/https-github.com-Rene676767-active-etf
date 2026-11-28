"""把資料庫內容輸出成單一檔案的靜態儀表板 (site/index.html)。"""
import json
import re
from datetime import datetime
from pathlib import Path

from . import diff, prices

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).resolve().parent / "template.html"
OUT = ROOT / "site" / "index.html"


def _name(names, stock, name):
    """各投信對同一檔股票的稱呼不同,統一採用最短的那個(通常是慣用簡稱)。"""
    name = re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", name or "")  # 「新  代」->「新代」
    if name and (stock not in names or len(name) < len(names[stock])):
        names[stock] = name


def collect(conn):
    conn.executescript(prices.SCHEMA)
    etfs, names = {}, {}
    # 全市場報價的最新日期(筆數夠多的那天;單獨補進來的 ETF 當日價不算)
    row = conn.execute("SELECT date FROM prices GROUP BY date HAVING COUNT(*) > 500 "
                       "ORDER BY date DESC LIMIT 1").fetchone()
    last_px = row[0] if row else None
    for e in conn.execute("SELECT * FROM etfs WHERE source IS NOT NULL ORDER BY code"):
        code = e["code"]
        snaps = conn.execute("SELECT date, nav, aum, units FROM snapshots WHERE etf=? "
                             "ORDER BY date", (code,)).fetchall()
        if not snaps:
            continue
        dates = [r["date"] for r in snaps]
        px = {r["date"]: r for r in conn.execute(
            "SELECT date, close, change, volume, value FROM prices WHERE code=?", (code,))}
        by_date = {r["date"]: r for r in snaps}
        # 每日序列:[日期, 淨值, 淨資產, 收盤價],涵蓋有淨值或有收盤價的日子
        series = [[d, by_date[d]["nav"] if d in by_date else None,
                   by_date[d]["aum"] if d in by_date else None,
                   px[d]["close"] if d in px else None]
                  for d in sorted(set(by_date) | {d for d in px if d >= dates[0]})]
        s = snaps[-1]
        hold = []
        for h in conn.execute("SELECT stock, name, shares, weight FROM holdings WHERE etf=? "
                              "AND date=? ORDER BY weight DESC", (code, dates[-1])):
            hold.append([h["stock"], h["shares"], h["weight"]])
            _name(names, h["stock"], h["name"])
        q = px[max(px)] if px else None
        etfs[code] = {"name": e["name"], "issuer": e["source"], "dates": dates,
                      "latest": dates[-1], "units": s["units"], "aum": s["aum"], "nav": s["nav"],
                      "holdings": hold, "series": series,
                      "quote": [max(px), q["close"], q["change"], q["volume"], q["value"]]
                      if q else None}
    trades = {}
    all_trades, scales = diff.compute_all(conn)
    for d, rows in all_trades.items():
        out = []
        for t in rows:
            _name(names, t["stock"], t["name"])
            out.append([t["etf"], t["stock"], t["kind"], t["adj"], t["value"],
                        t["prev_weight"], t["weight"], t["flag"], t["gap"], t["ratio"]])
        trades[d] = out
    # 成分股最新收盤與漲跌:{股票: [收盤, 漲跌元]}
    held = {h[0] for e in etfs.values() for h in e["holdings"]}
    quotes = {r["code"]: [r["close"], r["change"]] for r in conn.execute(
        "SELECT code, close, change FROM prices WHERE date=?", (last_px,))
        if r["code"] in held} if last_px else {}
    unsupported = [[r["code"], r["name"]] for r in conn.execute(
        "SELECT code, name FROM etfs WHERE category='domestic' AND source IS NULL ORDER BY code")]
    pending = [[r["code"], r["name"]] for r in conn.execute(
        "SELECT code, name FROM etfs WHERE source IS NOT NULL AND code NOT IN "
        "(SELECT etf FROM snapshots) ORDER BY code")]
    all_dates = sorted({d for e in etfs.values() for d in e["dates"]})
    return {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"), "dates": all_dates,
            "etfs": etfs, "names": names, "trades": trades, "scales": scales,
            "quotes": quotes, "quote_date": last_px, "unsupported": unsupported,
            "pending": pending}


def build(conn):
    data = json.dumps(collect(conn), ensure_ascii=False, separators=(",", ":"))
    page = TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/null", data.replace("</", "<\\/"))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    return OUT


def build_artifact(conn):
    """產生分享頁面用的檔案:site/share/index.html(不含 html/head/body 外框)與 data.json。"""
    out = ROOT / "site" / "share"
    out.mkdir(parents=True, exist_ok=True)
    page = TEMPLATE.read_text(encoding="utf-8").replace("/*MODE*/'live'", "'artifact'")
    title = re.search(r"<title>.*?</title>", page, re.S).group(0)
    style = re.search(r"<style>.*?</style>", page, re.S).group(0)
    body = re.search(r"<body>(.*)</body>", page, re.S).group(1)
    (out / "index.html").write_text(title + style + body, encoding="utf-8")
    (out / "data.json").write_text(
        json.dumps(collect(conn), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return out
