"""各投信的持股抓取模組。

每個模組輸出同一種 Snapshot。要新增一家投信:繼承 Source、實作 fetch(),
放在 sources.py 或新的 tracker/src_xxx.py 即可,registry.py 會自動載入。
"""
import html
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
TIMEOUT = 30

TWSE_LIST_URL = "https://www.twse.com.tw/rwd/zh/ETF/activeList?response=json"


@dataclass
class Snapshot:
    date: str        # 持股資料日 YYYY-MM-DD
    units: float     # 流通在外受益權單位數
    aum: float       # 淨資產
    nav: float       # 每單位淨值
    holdings: list   # [(股票代號, 名稱, 股數, 權重%)]


def _num(v):
    if v is None or v == "":
        return None
    return float(str(v).replace(",", "").strip())


def fetch_active_list():
    """證交所主動式 ETF 清單 -> [(代號, 簡稱, 分類)]"""
    r = requests.get(TWSE_LIST_URL, headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    body = r.json()
    f = body["fields"]
    i_code, i_name, i_cat = f.index("證券代號"), f.index("證券簡稱"), f.index("ETF分類")
    return [(row[i_code].strip(), row[i_name].strip(), row[i_cat].strip()) for row in body["data"]]


class Source:
    name = ""
    keyword = ""             # ETF 簡稱含此字串即由本模組負責
    supports_history = False

    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA

    def fetch(self, code, query_date=None):
        """回傳 Snapshot;該日無資料回傳 None。query_date=None 表示取最新。"""
        raise NotImplementedError


class Nomura(Source):
    name, keyword, supports_history = "nomura", "野村", True
    URL = "https://www.nomurafunds.com.tw/API/ETFAPI/api/Fund/GetFundAssets"

    def fetch(self, code, query_date=None):
        if query_date is None:  # 介面必須帶日期:從今天往回找最近一個有資料的日子
            for back in range(8):
                snap = self._one(code, (date.today() - timedelta(days=back)).isoformat())
                if snap:
                    return snap
            return None
        return self._one(code, query_date)

    def _one(self, code, d):
        r = self.s.post(self.URL, json={"FundID": code, "SearchDate": d}, timeout=TIMEOUT)
        r.raise_for_status()
        data = (r.json().get("Entries") or {}).get("Data") or {}
        fa = data.get("FundAsset")
        if not fa:
            return None
        rows = []
        for t in data.get("Table") or []:
            if t.get("TableTitle") != "股票":
                continue
            cols = [c["Name"] for c in t["Columns"]]
            ic, iname, ish, iw = (cols.index("股票代號"), cols.index("股票名稱"),
                                  cols.index("股數"), cols.index("權重(%)"))
            for row in t["Rows"]:
                rows.append((row[ic].strip(), row[iname].strip(), _num(row[ish]), _num(row[iw])))
        if not rows:
            return None
        return Snapshot(fa["NavDate"].replace("/", "-"), _num(fa["Units"]),
                        _num(fa["Aum"]), _num(fa["Nav"]), rows)


class Capital(Source):
    name, keyword, supports_history = "capital", "群益", True
    BASE = "https://www.capitalfund.com.tw/CFWeb/api/etf/"

    def __init__(self):
        super().__init__()
        self._ids = None

    def _fund_ids(self):
        if self._ids is None:
            r = self.s.post(self.BASE + "items", json={}, timeout=TIMEOUT)
            r.raise_for_status()
            ids = {}

            def walk(o):
                if isinstance(o, dict):
                    if o.get("stockNo") and o.get("fundNo"):
                        ids[str(o["stockNo"]).strip()] = str(o["fundNo"])
                    for v in o.values():
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)

            walk(r.json())
            self._ids = ids
        return self._ids

    def fetch(self, code, query_date=None):
        fund_id = self._fund_ids().get(code)
        if not fund_id:
            raise RuntimeError(f"群益網站找不到 {code} 的基金編號")
        r = self.s.post(self.BASE + "buyback", json={"fundId": fund_id, "date": query_date},
                        timeout=TIMEOUT)
        body = r.json()
        data = body.get("data")
        if body.get("code") != 200 or not data or not data.get("pcf"):
            return None
        pcf = data["pcf"]
        rows = [(s["stocNo"].strip(), (s.get("stocName") or "").strip(), _num(s["share"]),
                 _num(s["weight"])) for s in data.get("stocks") or []]
        if not rows:
            return None
        # date1 是申購買回清單日,date2 才是持股資料日(前一營業日)
        return Snapshot(pcf["date2"], _num(pcf["totUnit"]), _num(pcf["nav"]),
                        _num(pcf["pUnit"]), rows)


class UniPresident(Source):
    """統一投信。最新一日:持股內嵌在基金頁面。歷史:申購買回清單介面 GetPCF,
    以民國年的清單日查詢,資料日 (TranDate) 是清單日的前一營業日。"""
    name, keyword, supports_history = "uni", "統一", True
    URL = "https://www.ezmoney.com.tw/ETF/Fund/Info"
    PCF_PAGE = "https://www.ezmoney.com.tw/ETF/Transaction/PCF"
    PCF_API = "https://www.ezmoney.com.tw/ETF/Transaction/GetPCF"
    ENTRY = "49YTW"

    def __init__(self):
        super().__init__()
        self._codes = None
        self._pcf_ready = False

    def _page(self, fund_code):
        r = self.s.get(self.URL, params={"fundCode": fund_code}, timeout=TIMEOUT)
        r.raise_for_status()
        r.encoding = "utf-8"
        return r.text

    @staticmethod
    def _embedded(page, element_id):
        m = re.search(r'id="%s" data-content="([^"]*)"' % element_id, page)
        if not m:
            raise RuntimeError(f"統一網頁結構改變,找不到 {element_id}")
        return json.loads(html.unescape(m.group(1)))

    @staticmethod
    def _day(v):
        """日期有兩種格式:'2026-11-20T00:00:00' 或 '/Date(毫秒)/'(台灣時間)。"""
        m = re.match(r"/Date\((-?\d+)\)/", str(v))
        if m:
            return (datetime.fromtimestamp(int(m.group(1)) / 1000, timezone.utc)
                    + timedelta(hours=8)).date().isoformat()
        return str(v)[:10]

    def _snapshot(self, asset_list):
        assets = {a["AssetCode"]: a for a in asset_list}
        details = (assets.get("ST") or {}).get("Details") or []
        if not details:
            return None
        rows = [(d["DetailCode"].strip(), d["DetailName"].strip(), _num(d["Share"]),
                 _num(d["NavRate"])) for d in details]

        def val(k):
            return _num(assets[k]["Value"]) if k in assets else None

        return Snapshot(self._day(details[0]["TranDate"]), val("OUT_UNIT"), val("NAV"),
                        val("P_UNIT"), rows)

    def _pcf(self, fund_code, pcf_date):
        if not self._pcf_ready:   # 先開清單頁取得 cookie
            self.s.get(self.PCF_PAGE, params={"fundCode": fund_code}, timeout=TIMEOUT)
            self._pcf_ready = True
        roc = f"{pcf_date.year - 1911}/{pcf_date.month:02d}/{pcf_date.day:02d}"
        r = self.s.post(self.PCF_API, json={"fundCode": fund_code, "date": roc,
                                            "specificDate": True},
                        headers={"X-Requested-With": "XMLHttpRequest"}, timeout=TIMEOUT)
        r.raise_for_status()
        body = r.json()
        snap = self._snapshot(body.get("asset") or [])
        if snap:   # 淨資產、單位數、淨值在清單的摘要欄位裡
            summary = {p["PCFCode"]: _num(p["Amount"]) for p in body.get("pcf") or []}
            snap.aum, snap.units, snap.nav = (summary.get("NAV"), summary.get("OUT_UNIT"),
                                              summary.get("P_UNIT"))
        return snap

    def fetch(self, code, query_date=None):
        if self._codes is None:
            funds = self._embedded(self._page(self.ENTRY), "DataFundList")
            self._codes = {f["sStockNo"].strip(): f["sFundCode"] for f in funds}
        fund_code = self._codes.get(code)
        if not fund_code:
            raise RuntimeError(f"統一網站找不到 {code} 的基金代碼")
        if query_date is None:
            return self._snapshot(self._embedded(self._page(fund_code), "DataAsset"))
        target = date.fromisoformat(query_date)
        if target.weekday() >= 5:
            return None
        limit = date.today() + timedelta(days=5)
        for ahead in range(1, 13):   # 清單日 = 資料日之後的下一個營業日
            pcf_date = target + timedelta(days=ahead)
            if pcf_date > limit:
                break
            if pcf_date.weekday() >= 5:
                continue
            snap = self._pcf(fund_code, pcf_date)
            if snap is None:
                continue
            return snap if snap.date == query_date else None
        return None
