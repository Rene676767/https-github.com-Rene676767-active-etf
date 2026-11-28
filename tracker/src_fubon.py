"""富邦投信:ETF 投資網「基金資產」頁(ASP.NET WebForms),HTML 內含完整持股,可用表單回傳查歷史。"""
import html
import re

from .sources import Source, Snapshot, _num, TIMEOUT


class Fubon(Source):
    name, keyword, supports_history = "fubon", "富邦", True
    URL = "https://websys.fsit.com.tw/FubonETF/Trade/Assets.aspx"
    PREFIX = "ctl00$ctl00$mainContent$subMainContent$"

    def _get(self, code):
        r = self.s.get(self.URL, params={"stkId": code, "lan": "TW"}, timeout=TIMEOUT)
        r.raise_for_status()
        r.encoding = "utf-8"
        return r.text

    def _post(self, code, page, query_date):
        # 帶回 __VIEWSTATE 等隱藏欄位,模擬按下「查詢」
        form = {}
        for tag in re.findall(r'<input[^>]*type="(?:hidden|text)"[^>]*>', page):
            n = re.search(r'name="([^"]*)"', tag)
            v = re.search(r'value="([^"]*)"', tag)
            if n:
                form[n.group(1)] = html.unescape(v.group(1)) if v else ""
        form[self.PREFIX + "sDate"] = query_date.replace("-", "/")
        form[self.PREFIX + "btnSearch"] = "查 詢"
        r = self.s.post(self.URL, params={"stkId": code, "lan": "TW"}, data=form, timeout=TIMEOUT)
        r.raise_for_status()
        r.encoding = "utf-8"
        return r.text

    @staticmethod
    def _field(page, label):
        m = re.search(r"<p>\s*%s[^<]*</p>\s*<p>\s*([\d,.]+)\s*</p>" % label, page)
        return _num(m.group(1)) if m else None

    def fetch(self, code, query_date=None):
        page = self._get(code)
        # 網址帶錯代號時網站會默默顯示別檔 ETF,必須核對
        m = re.search(r'id="mainContent_subMainContent_hidStkId" value="([^"]*)"', page)
        if not m or m.group(1).strip() != code:
            raise RuntimeError(f"富邦網站找不到 {code}")
        if query_date:
            page = self._post(code, page, query_date)
        m = re.search(r"資料日期[:：]\s*(\d{4})/(\d{2})/(\d{2})", page)
        if not m:
            return None
        d = "-".join(m.groups())
        # 非營業日會退回前一個有資料的日子,日期不符視為無資料
        if query_date and d != query_date:
            return None
        m = re.search(r"<h6[^>]*>\s*股票\s*</h6>.*?<table[^>]*>(.*?)</table>", page, re.S)
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1) if m else "", re.S):
            td = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                  for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            # 跳過表頭與最後一列「股票合計」
            if len(td) < 5 or td[0] == "股票代碼" or "合計" in td[0] or not td[2]:
                continue
            # 欄位:股票代碼、股票名稱、股數、金額、權重(%)
            rows.append((td[0], td[1], _num(td[2]), _num(td[4])))
        if not rows:
            return None
        return Snapshot(d, self._field(page, "基金在外流通單位數"),
                        self._field(page, "基金淨資產"), self._field(page, "基金每單位淨值"), rows)
