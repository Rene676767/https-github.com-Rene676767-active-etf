"""中國信託投信:官網 ETF「投資組合」頁所用的 JSON 介面(etf/ETFHoldingWeight),可查歷史。"""
from datetime import date

from .sources import Source, Snapshot, _num, TIMEOUT


class CTBC(Source):
    name, keyword, supports_history = "ctbc", "中信", True
    BASE = "https://www.ctbcinvestments.com.tw/API/"
    SEED = "www.ctbcinvestments.com"   # 前端換取 token 時帶的固定字串

    def __init__(self):
        super().__init__()
        self._token = None
        self._ids = None

    def _post(self, path, body=None, retry=True):
        if self._token is None:
            self._token = self._raw("home/AuthToken", self.SEED)["token"]
        try:
            return self._raw(path, self._token, body)
        except RuntimeError:
            if not retry:
                raise
            self._token = None   # token 可能過期,重取一次
            return self._post(path, body, retry=False)

    def _raw(self, path, token, body=None):
        payload = {"token": token}
        payload.update(body or {})
        r = self.s.post(self.BASE + path, params={"token": token}, json=payload, timeout=TIMEOUT)
        r.raise_for_status()
        j = r.json()
        if j.get("ResultCode") != 0:
            raise RuntimeError(f"中信 {path}: {j.get('ResultMsg')}")
        return j.get("Data") or {}

    def _fid(self, code):
        # 股票代號 -> 內部基金代碼(例 00995A -> E0036)
        if self._ids is None:
            rows = self._post("etf/ETFINav").get("Data") or []
            self._ids = {str(x.get("ETF_ID", "")).strip(): x["FID"] for x in rows if x.get("FID")}
        if code not in self._ids:
            raise RuntimeError(f"中信網站找不到 {code} 的基金代碼")
        return self._ids[code]

    def fetch(self, code, query_date=None):
        # StartDate 必填;介面回傳「該日(含)以前最近一個有資料的日子」
        start = query_date or date.today().isoformat()
        data = self._post("etf/ETFHoldingWeight", {"FID": self._fid(code), "StartDate": start})
        fa = (data.get("FundAssets") or [None])[0]
        if not fa or not fa.get("資料日期"):
            return None
        d = fa["資料日期"].replace("/", "-")
        if query_date and d != query_date:   # 非營業日會退回前一日,視為無資料
            return None
        rows = []
        for g in data.get("FundAssetsDetail") or []:
            if g.get("Code") != "STOCK":     # 期貨/選擇權/保證金/現金不收
                continue
            for x in g.get("Data") or []:
                rows.append((x["code_"].strip(), (x.get("name_") or "").strip(),
                             _num(x["qty_"]), _num(x["weights_"])))
        if not rows:
            return None
        return Snapshot(d, _num(fa["基金在外流通單位數"]), _num(fa["基金淨資產"]),
                        _num(fa["基金每單位淨值"]), rows)
