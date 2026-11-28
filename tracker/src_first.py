"""第一金投信:官網基金頁「申購買回清單」分頁所用的 WebAPI.aspx 介面,可查歷史。

介面以「申購買回清單日」查詢,持股(Get_hd)的 sdate 才是持股資料日(前一營業日)。
"""
import html
import json
import re
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT


class FirstSITC(Source):
    name, keyword, supports_history = "first", "第一金", True
    API = "https://www.fsitc.com.tw/WebAPI.aspx/"
    DETAIL = "https://www.fsitc.com.tw/FundDetail.aspx"
    # 股票代號 -> 網站基金編號(cNo)。查表要下載 5MB 的頁面,故先內建,查不到才上網找
    IDS = {"00994A": "182", "00408A": "183"}

    def __init__(self):
        super().__init__()
        self._ids = dict(self.IDS)
        self._looked_up = False

    def _fund_id(self, code):
        if code not in self._ids and not self._looked_up:
            self._looked_up = True
            r = self.s.get(self.DETAIL, params={"ID": next(iter(self.IDS.values()))}, timeout=120)
            r.raise_for_status()
            r.encoding = "utf-8"
            m = re.search(r'id="ContentPlaceHolder1_HiddenField_FundName" value="([^"]*)"', r.text)
            if m:
                for f in json.loads(html.unescape(m.group(1))):
                    if f.get("cETFStockCode") and f.get("cNo"):
                        self._ids[f["cETFStockCode"].strip()] = f["cNo"]
        if code not in self._ids:
            raise RuntimeError(f"第一金網站找不到 {code} 的基金編號")
        return self._ids[code]

    def _call(self, method, fund_id, pcf_date):
        r = self.s.post(self.API + method, timeout=TIMEOUT,
                        json={"pStrFundID": fund_id, "pStrDate": pcf_date or ""})
        r.raise_for_status()
        d = r.json().get("d")
        return json.loads(d) if d else []

    def _holdings(self, fund_id, pcf_date):
        """-> (持股資料日, rows);該清單日無資料回傳 (None, [])"""
        hd = self._call("Get_hd", fund_id, pcf_date)
        rows = [(x["A"].strip(), x["B"].strip(), _num(x["D"]), _num(x["C"]))
                for x in hd if x.get("group") == "1"]   # group 1=股票,其餘為期貨/現金/比重
        if not rows:
            return None, []
        return hd[0]["sdate"], rows

    def fetch(self, code, query_date=None):
        fund_id = self._fund_id(code)
        if query_date is None:
            pcf, (d, rows) = None, self._holdings(fund_id, None)
        else:
            # 持股資料日 D 的資料公布在下一營業日的清單,往後逐日找
            target, today = date.fromisoformat(query_date), date.today()
            pcf, d, rows = None, None, []
            for i in range(1, 12):
                p = target + timedelta(days=i)
                if p > today:
                    break
                d, rows = self._holdings(fund_id, p.isoformat())
                if d and d >= query_date:
                    pcf = p.isoformat()
                    break
            if d != query_date:
                return None
        if not rows:
            return None
        units = aum = nav = None
        for x in self._call("Get_BuySellA", fund_id, pcf):
            k, v = x.get("A") or "", (x.get("B") or "").replace("TWD", "")
            if k.startswith("基金淨資產價值"):
                aum = _num(v)
            elif k.startswith("每受益權單位淨資產價值"):
                nav = _num(v)
            elif k.startswith("已發行受益權單位總數"):
                units = _num(v)
        return Snapshot(d, units, aum, nav, rows)
