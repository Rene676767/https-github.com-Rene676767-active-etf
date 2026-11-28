"""兆豐投信:官網「申購買回清單」頁(ASP.NET 表單回傳),可指定日期查歷史。"""
import html
import re
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT

P = "ctl00$ContentPlaceHolder1$"


class Mega(Source):
    name, keyword, supports_history = "mega", "兆豐", True
    INDEX = "https://www.megafunds.com.tw/MEGA/etf/index.aspx"
    URL = "https://www.megafunds.com.tw/MEGA/etf/trade_pcf.aspx"
    MAX_GAP = 12  # 持股日到下一個清單日最多相隔幾天(連假)

    def __init__(self):
        super().__init__()
        self._ids = None
        self._form = None

    def _get(self, url):
        r = self.s.get(url, timeout=TIMEOUT)
        r.raise_for_status()
        r.encoding = "utf-8"
        return r.text

    def _fund_ids(self):
        """ETF 總覽頁:股票代號 -> 網站內部基金 id"""
        if self._ids is None:
            page = self._get(self.INDEX)
            self._ids = dict(re.findall(
                r'class="item-num">\s*(\w+)\s*</div>\s*<a href="etf_product\.aspx\?id=(\d+)"', page))
        return self._ids

    def _hidden(self):
        """表單隱藏欄位(__VIEWSTATE 等),整個 session 取一次即可"""
        if self._form is None:
            page = self._get(self.URL)
            self._form = {m.group(1): html.unescape(m.group(2)) for m in re.finditer(
                r'<input type="hidden" name="([^"]+)"[^>]*?value="([^"]*)"', page)}
        return self._form

    def _pcf(self, fund_id, pcf_date):
        """查某清單日(date 或 None=最新) -> (清單日, 持股資料日, Snapshot) 或 None"""
        data = dict(self._hidden())
        data.update({P + "category_id": "", P + "fund_id": fund_id,
                     P + "qdt": pcf_date.strftime("%Y/%m/%d") if pcf_date else ""})
        # button1=換基金(最新一日),button2=指定日期查詢
        data[P + ("button2" if pcf_date else "button1")] = "查 詢"
        r = self.s.post(self.URL, data=data, timeout=TIMEOUT)
        r.raise_for_status()
        r.encoding = "utf-8"
        page = r.text
        m = re.search(r'announcement-title">\s*(\d{4})/(\d{2})/(\d{2})', page)
        if not m:
            return None
        pcf_day = date(*map(int, m.groups()))
        info = {k.strip(): v.strip() for k, v in re.findall(
            r'ann-title">\s*([^<]*?)\s*</div>\s*<div class="ann-content">\s*([^<]*?)\s*<', page)}

        def val(prefix):
            for k, v in info.items():
                if k.startswith(prefix):
                    return _num(re.sub(r"[^\d.,\-]", "", v))
            return None

        # 清單上的淨資產/持股是前一營業日的資料;前一營業日寫在「YYYY/MM/DD 每基數…」欄位名稱
        asof = None
        for k in info:
            m2 = re.match(r"(\d{4})/(\d{2})/(\d{2})\s*每基數", k)
            if m2:
                asof = date(*map(int, m2.groups()))
                break
        if asof is None:  # 找不到就退回前一個平日
            asof = pcf_day - timedelta(days=1)
            while asof.weekday() >= 5:
                asof -= timedelta(days=1)

        # 只取「股票」表格(期貨、基金另有表格)
        m3 = re.search(r'titel-stock">\s*股票\s*</h2>.*?<tbody[^>]*>(.*?)</tbody>', page, re.S)
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m3.group(1) if m3 else "", re.S):
            td = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                  for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(td) >= 4 and td[0]:
                rows.append((td[0], td[1], _num(td[2]), _num(td[3].replace("%", ""))))
        if not rows:
            return None
        return pcf_day, asof, Snapshot(asof.isoformat(), val("已發行受益權單位總數"),
                                       val("基金淨資產價值"), val("每受益權單位淨資產價值"), rows)

    def fetch(self, code, query_date=None):
        fund_id = self._fund_ids().get(code)
        if not fund_id:
            raise RuntimeError(f"兆豐網站找不到 {code} 的基金編號")
        if query_date is None:
            got = self._pcf(fund_id, None)
            return got[2] if got else None
        # 持股日 D 的資料登在下一個營業日的清單:從 D+1 往後找第一張有資料的清單
        d = date.fromisoformat(query_date)
        for step in range(1, self.MAX_GAP + 1):
            day = d + timedelta(days=step)
            if day > date.today():
                return None
            got = self._pcf(fund_id, day)
            if got:
                return got[2] if got[1] == d else None
        return None
