"""凱基投信:官網「申購買回清單」頁載入的 HTML 片段(/Fund/RedemptionVC),可查歷史。

網站以「申購買回清單日」查詢,持股資料日是清單上淨值標示的日期(前一營業日)。
"""
import html
import json
import re
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT


def _cells(fragment):
    """HTML 片段 -> 依序的文字節點"""
    text = re.sub(r"<(script|style)[\s\S]*?</\1>", "", fragment)
    return [t for t in (html.unescape(x).strip() for x in re.split(r"<[^>]+>", text)) if t]


class KGI(Source):
    name, keyword, supports_history = "kgi", "凱基", True
    BASE = "https://www.kgifund.com.tw/Fund/"
    # 股票代號 -> 網站基金代碼;網站沒有對照表,查不到時才逐檔比對清單標題
    IDS = {"00407A": "J024"}

    def __init__(self):
        super().__init__()
        self._ids = dict(self.IDS)

    def _vc(self, fund_id, pcf_date):
        r = self.s.post(self.BASE + "RedemptionVC", timeout=TIMEOUT,
                        data={"fundID": fund_id, "queryDate": pcf_date or ""})
        r.raise_for_status()
        r.encoding = "utf-8"
        return r.text

    def _fund_id(self, code):
        if code not in self._ids:
            r = self.s.get(self.BASE + "RedemptionList", timeout=TIMEOUT)
            r.raise_for_status()
            r.encoding = "utf-8"
            # 第一個分頁是股票型 ETF
            m = re.search(r'id="js-redemption-tab-data-0"[^>]*value="([^"]*)"', r.text)
            for f in json.loads(html.unescape(m.group(1))) if m else []:
                if f["FundId"] in self._ids.values():
                    continue
                if f"({code})" in html.unescape(self._vc(f["FundId"], None)[:3000]):
                    self._ids[code] = f["FundId"]
                    break
        if code not in self._ids:
            raise RuntimeError(f"凱基網站找不到 {code} 的基金代碼")
        return self._ids[code]

    def _one(self, code, fund_id, pcf_date):
        page = self._vc(fund_id, pcf_date)
        cells = _cells(page)
        if f"({code})" not in "".join(cells[:5]):
            raise RuntimeError(f"凱基回傳的不是 {code} 的清單")
        # 持股資料日:「(2026/11/24)每受益權單位淨資產價值(元)」
        m = re.search(r"\((\d{4}/\d{2}/\d{2})\)\s*每受益權單位淨資產價值", html.unescape(page))
        if not m:
            return None   # 此搜尋條件查無資料

        def after(label):
            for i, c in enumerate(cells[:-1]):
                if c.endswith(label):
                    return _num(cells[i + 1].replace("TWD$", ""))
            return None

        rows = []
        # 只取標題為「股票」的表格
        for title, table in re.findall(
                r'redemption-rest__sub-title">([^<]*)</h4>[\s\S]*?<tbody>([\s\S]*?)</tbody>', page):
            if html.unescape(title).strip() != "股票":
                continue
            for tr in re.findall(r"<tr[^>]*>([\s\S]*?)</tr>", table):
                td = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip()
                      for x in re.findall(r"<td[^>]*>([\s\S]*?)</td>", tr)]
                if len(td) >= 4 and td[0]:
                    rows.append((td[0], td[1], _num(td[2]), _num(td[3])))
        if not rows:
            return None
        return Snapshot(m.group(1).replace("/", "-"), after("已發行受益權單位總數"),
                        after("基金淨資產價值(元)"), after("每受益權單位淨資產價值(元)"), rows)

    def fetch(self, code, query_date=None):
        fund_id = self._fund_id(code)
        if query_date is None:
            return self._one(code, fund_id, None)
        # 持股資料日 D 的資料公布在下一營業日的清單,往後逐日找
        target, today = date.fromisoformat(query_date), date.today()
        for i in range(1, 12):
            p = target + timedelta(days=i)
            if p > today:
                break
            snap = self._one(code, fund_id, p.isoformat())
            if snap and snap.date >= query_date:
                return snap if snap.date == query_date else None
        return None
