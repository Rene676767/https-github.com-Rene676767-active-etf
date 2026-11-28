"""摩根投信:官網 ETF 產品頁(FundsMarketingHandler)。

最新一日取 product-data JSON;歷史取「下載歷史紀錄」的申購買回清單 Excel
(網站只保留約最近 31 天)。
"""
import html
import io
import re
import zipfile

from .sources import Source, Snapshot, _num, TIMEOUT


def _xlsx_sheets(content):
    """極簡 xlsx 讀取(不依賴 openpyxl)-> 每個工作表的 [[儲存格文字,...],...]"""
    z = zipfile.ZipFile(io.BytesIO(content))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        x = z.read("xl/sharedStrings.xml").decode("utf-8")
        shared = [html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S)))
                  for si in re.findall(r"<si>(.*?)</si>", x, re.S)]
    names = sorted((n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                   key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    sheets = []
    for n in names:
        rows = []
        for r in re.findall(r"<row[^>]*>(.*?)</row>", z.read(n).decode("utf-8"), re.S):
            cells = []
            for attrs, body in re.findall(r"<c\b([^>]*?)(?:/>|>(.*?)</c>)", r, re.S):
                v = re.search(r"<v>(.*?)</v>", body or "", re.S)
                t = re.search(r"<t[^>]*>(.*?)</t>", body or "", re.S)
                if 't="s"' in attrs and v:
                    cells.append(shared[int(v.group(1))])
                else:
                    cells.append(html.unescape((v or t).group(1)) if (v or t) else "")
            rows.append(cells)
        sheets.append(rows)
    return sheets


class JPMorgan(Source):
    name, keyword, supports_history = "jpmorgan", "摩根", True
    BASE = "https://am.jpmorgan.com/FundsMarketingHandler/"
    Q = {"country": "tw", "role": "twetf"}

    def __init__(self):
        super().__init__()
        self._ids = None

    def _cusip(self, code):
        # 股票代號 -> ISIN(例 00401A -> TW00000401A1)
        if self._ids is None:
            r = self.s.get(self.BASE + "fund-explorer",
                           params={**self.Q, "language": "zh", "fundType": "etf"}, timeout=TIMEOUT)
            r.raise_for_status()
            self._ids = {(f.get("ticker") or "").strip(): f["identifier"] for f in r.json()}
        if code not in self._ids:
            raise RuntimeError(f"摩根網站找不到 {code} 的 ISIN")
        return self._ids[code]

    def fetch(self, code, query_date=None):
        cusip = self._cusip(code)
        r = self.s.get(self.BASE + "product-data",
                       params={**self.Q, "cusip": cusip, "language": "zh"}, timeout=TIMEOUT)
        r.raise_for_status()
        fd = r.json().get("fundData") or {}
        eq = (fd.get("holdings") or {}).get("pcfEquityHoldings") or {}
        latest = eq.get("effectiveDate")           # 持股資料日
        if query_date is None or query_date == latest:
            return self._from_json(fd, eq)
        if latest and query_date > latest:
            return None
        # m12AvailableDates 是申購買回清單公告日;資料日為其前一營業日
        avail = sorted(d for d in (fd.get("stringValueWrapper") or {}).get("m12AvailableDates") or []
                       if d > query_date)
        if not avail:
            return None
        return self._from_excel(cusip, avail[0], query_date)

    @staticmethod
    def _from_json(fd, eq):
        d = eq.get("effectiveDate")
        rows = [(h["securityTicker"].strip(), (h.get("securityDescription") or "").strip(),
                 _num(h["shares"]), _num(h["marketValuePercent"]))
                for h in eq.get("data") or [] if h.get("securityTicker")]
        if not d or not rows:
            return None
        sc = fd.get("shareClass") or {}
        nav = sc.get("nav") or {}
        # 淨資產/單位數/淨值的日期必須與持股資料日一致才採用
        same = sc.get("grossAssetClassEffectiveDate") == d
        return Snapshot(d, _num(sc.get("sharesOutstanding")) if same else None,
                        _num(sc.get("netGrossAssetClass")) if same else None,
                        _num(nav.get("price")) if nav.get("date") == d else None, rows)

    def _from_excel(self, cusip, pcf_date, query_date):
        r = self.s.get(self.BASE + "excel",
                       params={**self.Q, "type": "m12_pcf", "cusip": cusip,
                               "locale": "zh-TW", "date": pcf_date}, timeout=TIMEOUT)
        if r.status_code == 404:      # 該日無檔案
            return None
        r.raise_for_status()
        units = aum = nav = None
        rows, d = [], None
        for sheet in _xlsx_sheets(r.content):
            title = sheet[0][0] if sheet and sheet[0] else ""
            if "申購買回清單" in title:
                for row in sheet:
                    if len(row) < 2:
                        continue
                    if "基金淨資產價值" in row[0]:
                        aum = _num(row[1])
                    elif "已發行受益權單位總數" in row[0]:
                        units = _num(row[1])
                    elif "每受益權單位淨資產價值" in row[0]:
                        nav = _num(row[1])
            elif "股票" in title:
                m = re.search(r"\((\d{4}-\d{2}-\d{2})\)", title)
                d = m.group(1) if m else None
                head = next((i for i, row in enumerate(sheet) if row and row[0] == "股票代碼"), None)
                # 欄位:股票代碼、股票名稱、股數、金額、權重(%)
                for row in sheet[head + 1:] if head is not None else []:
                    if len(row) >= 5 and row[0].strip():
                        rows.append((row[0].strip(), row[1].strip(), _num(row[2]),
                                     _num(row[3]), _num(row[4].rstrip("%"))))
        # 非營業日:下一份清單的資料日不會等於查詢日
        if d != query_date or not rows:
            return None
        # Excel 權重只有兩位小數;有淨資產時改用 金額÷淨資產(與最新一日 JSON 的四位小數一致)
        out = [(c, n, sh, round(amt / aum * 100, 4) if aum and amt is not None else w)
               for c, n, sh, amt, w in rows]
        return Snapshot(d, units, aum, nav, out)
