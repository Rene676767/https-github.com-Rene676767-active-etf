"""主動式 ETF 每日買賣追蹤。

  python run.py daily                        同步清單、抓最新持股、重建儀表板(每晚排程跑這個)
  python run.py backfill --start 2025-05-01  回補歷史持股(可中斷,重跑會接續)
  python run.py prices                       更新股價並補齊各 ETF 的歷史收盤價
  python run.py build                        只重建儀表板
  python run.py status                       顯示各 ETF 的資料涵蓋範圍
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from tracker import dashboard, db, prices, registry, sources

PAUSE = 0.4            # 每次請求間隔秒數,避免對投信網站造成負擔
MAX_ERRORS = 5         # 同一家投信連續失敗幾次就先跳過
BLOCKED = ["mega"]     # 會擋雲端主機的投信:由本機抓了再上傳
EXTRA_DAYS = 20        # 上傳最近幾個交易日
EXTRA = Path(__file__).resolve().parent / "extra" / "snapshots.json"
GAP_DAYS = 14         # 每日更新時往回檢查幾天,補齊漏抓的日子
STOP_AFTER = 12       # 回補時連續幾個平日沒資料就停(已早於掛牌日)


def sync_list(conn):
    rows = sources.fetch_active_list()
    for code, name, cat in rows:
        src = registry.source_for(name) if cat == "domestic" else None
        conn.execute(
            "INSERT INTO etfs (code, name, category, source) VALUES (?,?,?,?) "
            "ON CONFLICT(code) DO UPDATE SET name=excluded.name, category=excluded.category, "
            "source=excluded.source", (code, name, cat, src))
    conn.commit()
    print(f"清單同步完成:共 {len(rows)} 檔")


def supported(conn):
    return conn.execute("SELECT code, name, source FROM etfs WHERE source IS NOT NULL "
                        "ORDER BY code").fetchall()


def fetch_one(conn, src, etf, query_date, mode):
    label = query_date or date.today().isoformat()
    try:
        snap = src.fetch(etf, query_date)
    except Exception as e:  # 網路或網站結構問題:記錄後繼續
        db.log_fetch(conn, etf, label, mode, "error", message=f"{type(e).__name__}: {e}"[:300])
        conn.commit()
        return "error"
    if snap is None:
        db.log_fetch(conn, etf, label, mode, "nodata")
        conn.commit()
        return "nodata"
    db.save_snapshot(conn, etf, snap)
    db.log_fetch(conn, etf, label, mode, "ok", data_date=snap.date)
    conn.commit()
    return snap


def cmd_daily(conn, args):
    sync_list(conn)
    insts = {}
    for row in supported(conn):
        src = insts.setdefault(row["source"], registry.SOURCES[row["source"]]())
        res = fetch_one(conn, src, row["code"], None, "daily")
        if isinstance(res, str):
            print(f"  {row['code']} {row['name']}: {res}")
        else:
            print(f"  {row['code']} {row['name']}: {res.date} 共 {len(res.holdings)} 檔持股")
        time.sleep(PAUSE)
    update_prices(conn)
    prices.backfill_etfs(conn, log=lambda m: None)
    # 電腦沒開機而漏掉的日子一併補齊(已抓過的日期會自動略過),最後重建儀表板
    args.start = (date.today() - timedelta(days=GAP_DAYS)).isoformat()
    args.end = args.source = None
    cmd_backfill(conn, args)


def cmd_poll(conn, args):
    """排程每隔一段時間跑這個:只抓還沒拿到最新交易日資料的 ETF,有新資料才重建儀表板。
    全部都到齊時不會發出任何請求。"""
    from datetime import datetime
    now = datetime.now()
    target = now.date()
    if now.hour < 15:                      # 收盤前不可能有當日資料
        target -= timedelta(days=1)
    while target.weekday() >= 5:
        target -= timedelta(days=1)
    target = target.isoformat()
    if not supported(conn):
        sync_list(conn)
    pending = [r for r in supported(conn) if (conn.execute(
        "SELECT MAX(date) FROM snapshots WHERE etf=?", (r["code"],)).fetchone()[0] or "") < target]
    stamp = now.strftime("%H:%M")
    if not pending:
        print(f"{stamp} {target} 的資料已全部到齊")
        return
    insts, got = {}, []
    for row in pending:
        before = conn.execute("SELECT MAX(date) FROM snapshots WHERE etf=?",
                              (row["code"],)).fetchone()[0] or ""
        src = insts.setdefault(row["source"], registry.SOURCES[row["source"]]())
        res = fetch_one(conn, src, row["code"], None, "daily")
        if not isinstance(res, str) and res.date > before:
            got.append(f"{row['code']}({res.date})")
        time.sleep(PAUSE)
    print(f"{stamp} 等待中 {len(pending)} 檔,本次新到 {len(got)} 檔 {' '.join(got)}", flush=True)
    if got:
        sync_list(conn)
        update_prices(conn)
        prices.backfill_etfs(conn, log=lambda m: None)
        args.start = (date.today() - timedelta(days=GAP_DAYS)).isoformat()
        args.end = args.source = None
        cmd_backfill(conn, args)


def backfill_source(src_name, rows, start, end):
    """單一投信的回補(在自己的執行緒與資料庫連線裡跑)。
    從最近的日期往回走;連續 STOP_AFTER 個平日沒資料就視為已早於掛牌日,停止。"""
    conn = db.connect()
    src = registry.SOURCES[src_name]()
    recent = (date.today() - timedelta(days=3)).isoformat()
    errors = 0
    for row in rows:
        code = row["code"]
        logged = {r[0]: r[1] for r in conn.execute(
            "SELECT query_date, status FROM fetch_log WHERE etf=? AND mode='backfill' AND "
            "(status='ok' OR (status='nodata' AND query_date < ?))", (code, recent))}
        ok, empty, d = 0, 0, end
        while d >= start and empty < STOP_AFTER and errors < MAX_ERRORS:
            q = d.isoformat()
            d -= timedelta(days=1)
            if date.fromisoformat(q).weekday() >= 5:
                continue
            status = logged.get(q)
            if status is None:
                res = fetch_one(conn, src, code, q, "backfill")
                time.sleep(PAUSE)
                if res == "error":
                    errors += 1
                    continue
                errors = 0
                status = res if isinstance(res, str) else "ok"
                ok += status == "ok"
            empty = empty + 1 if status == "nodata" else 0
        n = conn.execute("SELECT COUNT(*), MIN(date), MAX(date) FROM snapshots WHERE etf=?",
                         (code,)).fetchone()
        note = f"(連續失敗 {MAX_ERRORS} 次,先停止,重跑可接續)" if errors >= MAX_ERRORS else ""
        print(f"{code} {row['name']}: 本次新增 {ok} 日,累計 {n[0]} 日 ({n[1]} ~ {n[2]}) {note}",
              flush=True)
        if errors >= MAX_ERRORS:
            break
    conn.close()


def cmd_backfill(conn, args):
    if not supported(conn):
        sync_list(conn)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end) if args.end else date.today()
    groups = {}
    for row in supported(conn):
        if args.source and row["source"] != args.source:
            continue
        if registry.SOURCES[row["source"]].supports_history:
            groups.setdefault(row["source"], []).append(dict(row))
        else:
            print(f"{row['code']} {row['name']}: 該投信不提供歷史持股,略過")
    with ThreadPoolExecutor(max_workers=len(groups) or 1) as pool:  # 每家投信一條執行緒
        futures = {pool.submit(backfill_source, name, rows, start, end): name
                   for name, rows in groups.items()}
        for f, name in futures.items():
            try:
                f.result()
            except Exception as e:
                print(f"{name} 回補中斷:{type(e).__name__}: {e}", flush=True)
    cmd_build(conn, args)


def update_prices(conn):
    try:
        print(f"股價更新完成:{prices.update_latest(conn)} 檔")
    except Exception as e:
        print(f"股價更新失敗:{type(e).__name__}: {e}")


def cmd_prices(conn, args):
    update_prices(conn)
    prices.backfill_etfs(conn, log=lambda m: print(m, flush=True))
    cmd_build(conn, args)


def cmd_build(conn, args):
    path = dashboard.build(conn)
    print(f"儀表板已產生:{path}")


def cmd_export(conn, args):
    """把雲端主機抓不到的投信(BLOCKED)最近的持股寫成 extra/snapshots.json,
    由本機上傳後,雲端執行時用 import 補進資料庫。"""
    out = {}
    marks = ",".join("?" * len(BLOCKED))
    for e in conn.execute(f"SELECT code FROM etfs WHERE source IN ({marks})", BLOCKED):
        snaps = conn.execute("SELECT date, units, aum, nav FROM snapshots WHERE etf=? "
                             "ORDER BY date DESC LIMIT ?", (e["code"], EXTRA_DAYS)).fetchall()
        out[e["code"]] = [
            {"date": s["date"], "units": s["units"], "aum": s["aum"], "nav": s["nav"],
             "holdings": [list(h) for h in conn.execute(
                 "SELECT stock, name, shares, weight FROM holdings WHERE etf=? AND date=? "
                 "ORDER BY stock", (e["code"], s["date"]))]}
            for s in reversed(snaps)]
    text = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    EXTRA.parent.mkdir(exist_ok=True)
    if not EXTRA.exists() or EXTRA.read_text(encoding="utf-8") != text:
        EXTRA.write_text(text, encoding="utf-8")
        print(f"已更新 {EXTRA.name}:" + "、".join(f"{k} 至 {v[-1]['date']}" for k, v in out.items() if v))


def cmd_import(conn, args):
    if not EXTRA.exists():
        return
    n = 0
    for etf, snaps in json.loads(EXTRA.read_text(encoding="utf-8")).items():
        have = {r[0] for r in conn.execute("SELECT date FROM snapshots WHERE etf=?", (etf,))}
        for s in snaps:
            if s["date"] not in have:
                db.save_snapshot(conn, etf, sources.Snapshot(
                    s["date"], s["units"], s["aum"], s["nav"], [tuple(h) for h in s["holdings"]]))
                db.log_fetch(conn, etf, s["date"], "import", "ok", data_date=s["date"])
                n += 1
    conn.commit()
    print(f"從 {EXTRA.name} 補進 {n} 筆")


def cmd_status(conn, args):
    for r in conn.execute(
            "SELECT e.code, e.name, e.source, COUNT(s.date) n, MIN(s.date) a, MAX(s.date) b "
            "FROM etfs e LEFT JOIN snapshots s ON s.etf=e.code WHERE e.category='domestic' "
            "GROUP BY e.code ORDER BY e.source IS NULL, e.code"):
        cover = f"{r['n']} 日 ({r['a']} ~ {r['b']})" if r["n"] else "無資料"
        print(f"{r['code']} {r['name']:<12} {r['source'] or '尚未支援':<8} {cover}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("daily")
    sub.add_parser("poll")
    sub.add_parser("export")
    sub.add_parser("import")
    b = sub.add_parser("backfill")
    b.add_argument("--start", default="2025-05-01")
    b.add_argument("--end")
    b.add_argument("--source", help="只回補指定投信模組,例如 uni")
    sub.add_parser("build")
    sub.add_parser("prices")
    sub.add_parser("share")
    sub.add_parser("status")
    args = p.parse_args()
    conn = db.connect()
    {"daily": cmd_daily, "poll": cmd_poll, "export": cmd_export, "import": cmd_import,
     "backfill": cmd_backfill, "build": cmd_build, "prices": cmd_prices,
     "share": lambda c, a: print(f"分享頁面檔案已產生:{dashboard.build_artifact(c)}"),
     "status": cmd_status}[args.cmd](conn, args)


if __name__ == "__main__":
    main()
