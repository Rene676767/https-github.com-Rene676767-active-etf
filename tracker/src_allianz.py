"""安聯投信:ETF 官網「申購買回清單」API,可指定清單日查歷史。"""
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT


class Allianz(Source):
    name, keyword, supports_history = "allianz", "安聯", True
    BASE = "https://etf.allianzgi.com.tw/webapi/api"
    MAX_GAP = 12  # 持股日到下一個清單日最多相隔幾天(連假)

    def __init__(self):
        super().__init__()
        self._token = None
        self._ids = None

    def _post(self, path, body):
        """網站的 POST 都要帶防偽 token(先 GET 一次,cookie 值放進標頭)"""
        for attempt in range(2):
            if self._token is None:
                r = self.s.get(self.BASE + "/AntiForgery/GetAntiForgeryToken", timeout=TIMEOUT)
                r.raise_for_status()
                self._token = self.s.cookies.get("X-XSRF-TOKEN") or r.json().get("token")
            r = self.s.post(self.BASE + path, json=body,
                            headers={"X-XSRF-TOKEN": self._token}, timeout=TIMEOUT)
            if r.status_code == 400 and attempt == 0:  # token 過期:重拿一次
                self._token = None
                continue
            r.raise_for_status()
            return r.json()

    def _fund_ids(self):
        """ETF 總覽:股票代號 -> 網站內部基金編號(如 E0001)"""
        if self._ids is None:
            body = self._post("/Fund/GetFundOverview", {"Keyword": "", "FundNo": "", "FundType": -1,
                                                        "PageSize": 999, "PageIndex": 1})
            self._ids = {str(e["CSecuritiesCode"]).strip(): e["CFundNo"]
                         for e in body.get("Entries") or []}
        return self._ids

    def _pcf(self, fund_no, pcf_date):
        """查某清單日(ISO 字串或 None=最新) -> Snapshot 或 None"""
        e = self._post("/Fund/GetFundTradeInfo", {"FundNo": fund_no, "Date": pcf_date}).get("Entries")
        if not e or not e.get("CNavDt"):
            return None
        rows = []
        for t in e.get("DynamicTableData") or []:
            if not (t.get("TableTitle") or "").startswith("股票"):  # 期貨等其他表格不取
                continue
            cols = [c["Name"] for c in t["Columns"]]
            ic, iname, ish, iw = (cols.index("股票代號"), cols.index("股票名稱"),
                                  cols.index("股數"), cols.index("權重(%)"))
            for row in t["Rows"]:
                rows.append((row[ic].strip(), row[iname].strip(), _num(row[ish]),
                             _num(row[iw].replace("%", ""))))
        if not rows:
            return None
        # CPcfdate 是清單日,CNavDt 才是持股/淨值資料日(前一營業日)
        return Snapshot(e["CNavDt"][:10], _num(e.get("CAnceTotalIssues")),
                        _num(e.get("CAnceTotalAv")), _num(e.get("CAnceNav")), rows)

    def fetch(self, code, query_date=None):
        fund_no = self._fund_ids().get(code)
        if not fund_no:
            raise RuntimeError(f"安聯網站找不到 {code} 的基金編號")
        if query_date is None:
            return self._pcf(fund_no, None)
        # 持股日 D 的資料登在下一個營業日的清單:從 D+1 往後找第一張有資料的清單
        d = date.fromisoformat(query_date)
        for step in range(1, self.MAX_GAP + 1):
            day = d + timedelta(days=step)
            if day > date.today():
                return None
            snap = self._pcf(fund_no, day.isoformat())
            if snap:
                return snap if snap.date == query_date else None
        return None
