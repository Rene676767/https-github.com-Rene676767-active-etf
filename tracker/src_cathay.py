"""國泰投信:官網 ETF 頁「基金投資組合」所用的 cwapi JSON 介面,可查歷史。"""
from .sources import Source, Snapshot, _num, TIMEOUT


class Cathay(Source):
    name, keyword, supports_history = "cathay", "國泰", True
    BASE = "https://cwapi.cathaysite.com.tw/api/ETF/"

    def __init__(self):
        super().__init__()
        self._ids = {}

    def _get(self, path, **params):
        r = self.s.get(self.BASE + path, params=params, timeout=TIMEOUT)
        r.raise_for_status()
        body = r.json()
        # 查無資料時 returnCode=4005、result=null
        return body.get("result") if body.get("success") else None

    def _fund_code(self, code):
        # 股票代號 -> 國泰內部基金代碼(例 00400A -> EA)
        if code not in self._ids:
            for f in self._get("GetETFList", Keyword=code) or []:
                if (f.get("stockCode") or "").strip() == code:
                    self._ids[code] = f["fundCode"]
        if code not in self._ids:
            raise RuntimeError(f"國泰網站找不到 {code} 的基金代碼")
        return self._ids[code]

    def fetch(self, code, query_date=None):
        fund = self._fund_code(code)
        params = {"fundCode": fund}
        if query_date:
            params["searchDate"] = query_date
        assets = self._get("GetETFAssets", **params)
        if not assets or not assets.get("preDate"):
            return None
        d = assets["preDate"].replace("/", "-")   # preDate 即持股資料日
        # 查詢日尚未公布時介面會退回最近一日,日期不符視為無資料
        if query_date and d != query_date:
            return None
        stocks = self._get("GetETFDetailStockList", fundCode=fund, searchDate=d)
        rows = [(s["stockCode"].strip(), (s.get("stockName") or "").strip(),
                 _num(s["volumn"]), _num(s["weights"])) for s in stocks or []]
        if not rows:
            return None
        return Snapshot(d, _num(assets["fundOutstandingShares"]), _num(assets["fundNav"]),
                        _num(assets["fundPerNav"]), rows)
