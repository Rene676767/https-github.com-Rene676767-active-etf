"""主動式 ETF 買賣追蹤 - 本機介面。

  python app.py              啟動並自動開啟瀏覽器 (http://127.0.0.1:8765)
  python app.py --no-browser 只啟動伺服器
"""
import json
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import run
from tracker import dashboard, db, prices, registry

PORT = 8765
_cache = {"key": None, "body": b""}
_cache_lock = threading.Lock()
_job = {"running": False, "done": 0, "total": 0, "message": "", "finished_at": None, "errors": []}


def data_json():
    """儀表板資料;資料庫沒變就用快取。"""
    stat = db.DB_PATH.stat() if db.DB_PATH.exists() else None
    key = (stat.st_mtime_ns, stat.st_size) if stat else None
    with _cache_lock:
        if key is None or key != _cache["key"]:
            conn = db.connect()
            try:
                _cache["body"] = json.dumps(dashboard.collect(conn), ensure_ascii=False,
                                            separators=(",", ":")).encode("utf-8")
            finally:
                conn.close()
            stat = db.DB_PATH.stat()
            _cache["key"] = (stat.st_mtime_ns, stat.st_size)
        return _cache["body"]


def refresh_job():
    """同步清單並抓取每一檔的最新持股(等同 python run.py daily)。"""
    conn = db.connect()
    try:
        _job.update(message="同步證交所清單…", done=0, total=0, errors=[])
        run.sync_list(conn)
        rows = run.supported(conn)
        _job["total"] = len(rows)
        insts = {}
        for i, row in enumerate(rows):
            _job.update(done=i, message=f"抓取 {row['code']} {row['name']}…")
            src = insts.setdefault(row["source"], registry.SOURCES[row["source"]]())
            res = run.fetch_one(conn, src, row["code"], None, "daily")
            if res == "error":
                _job["errors"].append(row["code"])
            time.sleep(run.PAUSE)
        _job.update(done=len(rows), message="更新股價…")
        try:
            prices.update_latest(conn)
            prices.backfill_etfs(conn, log=lambda m: None)   # 只會補當月與缺漏的月份
        except Exception as e:
            _job["errors"].append(f"股價({type(e).__name__})")
        _job.update(message="完成")
    except Exception as e:
        _job["message"] = f"更新失敗:{type(e).__name__}: {e}"
    finally:
        conn.close()
        _job.update(running=False, finished_at=time.strftime("%Y-%m-%d %H:%M"))


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self._send(200, dashboard.TEMPLATE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/data":
            self._send(200, data_json(), "application/json; charset=utf-8")
        elif path == "/api/status":
            self._json(_job)
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path != "/api/refresh":
            return self._send(404, b"not found", "text/plain")
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._json({"error": "forbidden"}, 403)   # 只接受本頁面發出的請求
        if not _job["running"]:
            _job["running"] = True
            threading.Thread(target=refresh_job, daemon=True).start()
        self._json(_job)

    def log_message(self, *args):
        pass


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)   # 只開放本機連線
    url = f"http://127.0.0.1:{PORT}"
    print(f"介面已啟動:{url}  (按 Ctrl+C 結束)", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
