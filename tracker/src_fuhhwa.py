"""復華投信:官網 /api/assets(基金資產頁的 JSON),可指定日期查歷史。"""
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT


class FuhHwa(Source):
    name, keyword, supports_history = "fuhhwa", "復華", True
    BASE = "https://www.fhtrust.com.tw/api/"

    def __init__(self):
        super().__init__()
        self._funds = None

    def _fund(self, code):
        """股票代號 -> (站內基金編號, 最新淨值日);清單只抓一次。"""
        if self._funds is None:
            r = self.s.get(self.BASE + "fundList", timeout=TIMEOUT)
            r.raise_for_status()
            self._funds = {str(f["etf002"]).strip(): (f["fundID"], f.get("navDate"))
                           for f in r.json().get("result") or [] if f.get("etf002")}
        if code not in self._funds:
            raise RuntimeError(f"復華網站找不到 {code} 的基金編號")
        return self._funds[code]

    def fetch(self, code, query_date=None):
        fund_id, nav_date = self._fund(code)
        if query_date is not None:
            return self._one(fund_id, query_date)
        # 介面必須帶日期:先試清單上的最新淨值日,再從今天往回找
        if nav_date:
            snap = self._one(fund_id, nav_date.replace("/", "-"))
            if snap:
                return snap
        for back in range(8):
            snap = self._one(fund_id, (date.today() - timedelta(days=back)).isoformat())
            if snap:
                return snap
        return None

    def _one(self, fund_id, d):
        # qDate 只接受 YYYY/MM/DD
        r = self.s.get(self.BASE + "assets",
                       params={"fundID": fund_id, "qDate": d.replace("-", "/")}, timeout=TIMEOUT)
        r.raise_for_status()
        result = r.json().get("result") or []
        a = result[0] if result else None
        if not a or not a.get("dDate"):
            return None  # 非營業日:欄位全為 null
        rows = [(x["stockid"].strip(), (x.get("stockname") or "").strip(), _num(x["qshare"]),
                 _num(str(x["prate_addaccint"]).rstrip("%")))
                for x in a.get("detail") or [] if x.get("ftype") == "股票"]
        if not rows:
            return None
        return Snapshot(a["dDate"].replace("/", "-"), _num(a["pcf_FundQissue"]),
                        _num(a["pcf_FundNav"]), _num(a["pcf_Fundpnav"]), rows)
