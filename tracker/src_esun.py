"""玉山投信:ETF 專區的申購買回清單 API(GetFundTradeInfo),可指定清單日查歷史。"""
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT


class ESun(Source):
    name, keyword, supports_history = "esun", "玉山", True
    BASE = "https://www.esunam.com/ETFAPI/"

    def __init__(self):
        super().__init__()
        self._ids = {}       # 股票代號 -> 站內 FundNo
        self._pending = None  # 尚未查過代號的 FundNo

    def _post(self, api, payload):
        r = self.s.post(self.BASE + api, json=payload, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json().get("Entries")

    def _fund_no(self, code):
        # 清單沒有股票代號,需逐檔查基本資料比對(新基金優先,查過即快取)
        if self._pending is None:
            funds = self._post("GetETFFundSelectList", {"TypeID": -1}) or []
            self._pending = [f["FundNo"] for f in funds if f.get("FundNo")][::-1]
        while code not in self._ids and self._pending:
            no = self._pending.pop(0)
            detail = self._post("GetETFFundDetail", {"FundNo": no}) or {}
            sec = (detail.get("CSecuritiesCode") or "").strip()
            if sec:
                self._ids[sec] = no
        if code not in self._ids:
            raise RuntimeError(f"玉山網站找不到 {code} 的基金編號")
        return self._ids[code]

    def fetch(self, code, query_date=None):
        fund_no = self._fund_no(code)
        if query_date is None:
            return self._one(fund_no, None)
        # 介面以清單日查詢;持股資料日是清單日的前一營業日,故從隔天起往後找
        q = date.fromisoformat(query_date)
        for i in range(1, 13):
            d = q + timedelta(days=i)
            if d > date.today():
                break
            if d.weekday() >= 5:
                continue
            snap = self._one(fund_no, d.isoformat())
            if snap is None:
                continue  # 假日無清單
            if snap.date == query_date:
                return snap
            if snap.date > query_date:
                return None
        return None

    def _one(self, fund_no, pcf_date):
        e = self._post("GetFundTradeInfo", {"FundNo": fund_no, "Date": pcf_date})
        if not e or not e.get("CNavDt"):
            return None
        rows = []
        for t in e.get("DynamicTableData") or []:
            if t.get("TableTitle") != "股票":
                continue
            cols = [c["Name"] for c in t["Columns"]]
            ic, iname, ish, iw = (cols.index("股票代號"), cols.index("股票名稱"),
                                  cols.index("股數"), cols.index("權重(%)"))
            for row in t["Rows"]:
                rows.append((row[ic].strip(), row[iname].strip(), _num(row[ish]), _num(row[iw])))
        if not rows:
            return None
        # CPcfdate 是清單日,CNavDt 才是持股資料日
        return Snapshot(e["CNavDt"][:10], _num(e["CAnceTotalIssues"]),
                        _num(e["CAnceTotalAv"]), _num(e["CAnceNav"]), rows)
