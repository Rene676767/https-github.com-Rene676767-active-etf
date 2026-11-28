"""聯博投信:官網基金頁「投資組合 / 申購買回清單」所用的 webapi JSON 介面,可查歷史。"""
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT


class AB(Source):
    name, keyword, supports_history = "ab", "聯博", True
    BASE = "https://webapi.alliancebernstein.com/v2/funds/tw/zh-tw/investor/"

    def __init__(self):
        super().__init__()
        self._isins = None
        self._names = {}   # 股票代號 -> 正常的中文名稱

    def _get(self, path, **params):
        r = self.s.get(self.BASE + path, params=params, timeout=TIMEOUT)
        r.raise_for_status()
        r.encoding = "utf-8"
        return r.json()

    def _isin(self, code):
        # 股票代號 -> ISIN(例 00404A -> TW00000404A5)
        if self._isins is None:
            self._isins = {e["fundInfo"]["fundNumber"].strip(): e["fundInfo"]["isin"]
                           for e in self._get("etf").get("etfs") or []}
        if code not in self._isins:
            raise RuntimeError(f"聯博網站找不到 {code} 的 ISIN")
        return self._isins[code]

    @staticmethod
    def _bad(name):
        # 較舊日期的名稱在伺服器端已是亂碼(嚙…)
        return "嚙" in name or "�" in name

    def _basket(self, isin, d):
        """取資料日為 d 的申購買回清單(公告日是下一營業日,最多往後找 5 天)。"""
        day = date.fromisoformat(d)
        for i in range(1, 6):
            b = self._get(isin + "/basket", date=(day + timedelta(days=i)).isoformat())
            got = (b.get("asOfDate") or "")[:10]
            if got == d:
                return b
            if got > d:
                break
        return None

    def fetch(self, code, query_date=None):
        isin = self._isin(code)
        data = self._get(isin + "/holdings", **({"date": query_date} if query_date else {}))
        eq = next((c for c in data.get("domesticHoldings") or []
                   if c.get("holdingCategory") == "holdings-section-equity"), None)
        if not eq or not eq.get("holdings"):
            return None
        mm, dd, yy = eq["asOfDate"].split("/")       # 持股資料日,格式 MM/DD/YYYY
        d = f"{yy}-{mm}-{dd}"
        if query_date and d != query_date:
            return None
        rows = []
        for h in eq["holdings"]:
            c, n = (h.get("holdingCode") or "").strip(), (h.get("holding") or "").strip()
            if not c:
                continue
            if self._bad(n):
                n = self._names.get(c, "")
            else:
                self._names[c] = n
            rows.append((c, n, _num(h["holdingShares"]), _num(h["holdingPerc"])))
        if not rows:
            return None
        rows.sort(key=lambda r: -(r[3] or 0))

        # 淨資產:股票市值 ÷ 股票占淨資產比重(與申購買回清單的 aum 一致)
        aum = None
        for a in (data.get("fundAssetTotal") or {}).get("allocationObjSecType") or []:
            pct = _num(a.get("percentageUnderlyingSecurities"))
            if a.get("allocationObjSecType") == "holdings-section-equity" and pct:
                aum = round(_num(a["underlyingSecuritiesValue"]) / pct * 100)
        # 單位數、淨值在申購買回清單;最新一筆不帶日期即可
        b = self._get(isin + "/basket") if not query_date else None
        if not b or (b.get("asOfDate") or "")[:10] != d:
            b = self._basket(isin, d)
        units = nav = None
        if b:
            units, nav, aum = _num(b.get("shares")), _num(b.get("nav")), _num(b.get("aum")) or aum

        # 2026-11-17 以前的歷史資料不完整(缺約兩成股票且名稱亂碼):
        # 股票+現金+保證金等合計遠低於淨資產時視為無資料,避免產生假的買賣
        if aum:
            total = sum(h.get("holdingValue") or 0 for h in eq["holdings"])
            total += sum(o.get("allocationObjValue") or 0 for o in
                         (data.get("otherAsset") or {}).get("allocationObjSecType") or [])
            if total / aum < 0.9:
                return None
        return Snapshot(d, units, aum, nav, rows)
