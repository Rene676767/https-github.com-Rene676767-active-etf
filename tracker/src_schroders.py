"""施羅德投信:官網基金中心(ETF 專區)的申購買回清單/持股 API,只提供最新一日。

注意:撰寫時(2026-11-25)00419A 尚未開始揭露,API 回傳 null,
回應欄位是依官網前端程式推得,尚未用真實資料驗證;解析以欄位名稱關鍵字比對。
"""
import html
import re
from datetime import date

from .sources import Source, Snapshot, _num, TIMEOUT

LOC = {"location": "tw", "channel": "etf", "language": "zh-tw"}


def _txt(v):
    """去掉 HTML 標籤與實體編碼"""
    return html.unescape(re.sub(r"<[^>]+>", "", str(v if v is not None else ""))).strip()


def _number(v):
    s = re.sub(r"[^\d.\-]", "", _txt(v))
    return _num(s) if s not in ("", "-", ".") else None


def _dates(text):
    """抓出字串中的日期(YYYY/MM/DD 或 DD.MM.YYYY)"""
    out = []
    for y, m, d in re.findall(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text):
        out.append(date(int(y), int(m), int(d)))
    for d, m, y in re.findall(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", text):
        out.append(date(int(y), int(m), int(d)))
    return out


def _col(cols, *keys):
    for i, c in enumerate(cols):
        if any(k in c for k in keys):
            return i
    return None


class Schroders(Source):
    name, keyword, supports_history = "schroders", "施羅德", False
    API = "https://fev2-vite.schdr.eu-central-1.isgdigital.com/api/v1/"

    def __init__(self):
        super().__init__()
        self._funds = None

    def _get(self, path, **params):
        r = self.s.get(self.API + path, params={**LOC, **params}, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()

    def _fund(self, code):
        """股票代號 -> (externalId, isin, 昨收淨值資訊)"""
        if self._funds is None:
            isin = {i["externalId"]: i.get("isin")
                    for i in self._get("getShareClasses").get("items") or []}
            quotes = self._get("getEtfQuotes", pageIndex="0", pageSize="100").get("data") or []
            self._funds = {}
            for q in quotes:
                ticker = str(q.get("id", "")).split(":")[-1].strip()  # 例 "XTAI:00419A"
                ext = q.get("externalId")
                close = (q.get("attributes") or {}).get("closeNav") or {}
                self._funds[ticker] = (ext, isin.get(ext), close)
        return self._funds.get(code)

    def fetch(self, code, query_date=None):
        if query_date is not None:  # 網站沒有歷史查詢
            return None
        fund = self._fund(code)
        if not fund or not fund[1]:
            raise RuntimeError(f"施羅德網站找不到 {code} 的基金代碼")
        ext, isin, close = fund
        body = self._get("getEtfPcfAndFundHoldings", isin=isin, externalId=ext)
        sec = (body or {}).get("fxPcfSubscriptionRedemptionSection")
        if not sec:  # 尚未揭露時回傳 null
            return None

        # 持股:只取股票表(標題含「股票」或欄位有「股數」),排除期貨
        rows = []
        for g in (sec.get("holdings") or {}).get("groups") or []:
            title = _txt(g.get("title"))
            cols = [_txt(c) for c in g.get("columns") or []]
            if "期貨" in title or not ("股票" in title or _col(cols, "股數") is not None):
                continue
            ic, iname = _col(cols, "代號", "代碼"), _col(cols, "名稱")
            ish, iw = _col(cols, "股數"), _col(cols, "權重", "比重", "比例", "%")
            if None in (ic, ish, iw):
                raise RuntimeError(f"施羅德持股表欄位無法辨識:{cols}")
            for row in g.get("rows") or []:
                rows.append((_txt(row[ic]), _txt(row[iname]) if iname is not None else "",
                             _number(row[ish]), _number(row[iw])))
        if not rows:
            return None

        # 淨資產/單位數/淨值:依欄位名稱關鍵字比對
        sub = sec.get("subscriptionRedemption") or {}
        units = aum = nav = None
        found = _dates(_txt(sub.get("heading")) + " " + _txt(sec.get("heading")))
        for it in sub.get("items") or []:
            label, value = _txt(it.get("label")), it.get("value")
            found += _dates(_txt(it.get("asOfDate")) + " " + label)
            if "每" in label and ("淨資產" in label or "淨值" in label) and "基數" not in label:
                nav = nav if nav is not None else _number(value)
            elif "淨資產" in label and "每" not in label:
                aum = aum if aum is not None else _number(value)
            elif "單位" in label and "差異" not in label and "每" not in label:
                units = units if units is not None else _number(value)
        if not found:
            raise RuntimeError("施羅德申購買回清單找不到資料日期")
        # 同時出現清單日與資料日時,較早者為持股資料日(前一營業日)
        asof = min(found).isoformat()
        if nav is None and str(close.get("publishedAt", ""))[:10] == asof:
            nav = _num(close.get("value"))
        return Snapshot(asof, units, aum, nav, rows)
