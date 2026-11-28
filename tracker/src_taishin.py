"""台新投信:ETF 專區申購買回清單頁(HTML),可指定清單日查歷史。"""
import html
import re
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT

_TAG = re.compile(r"<[^>]+>")


def _text(s):
    return html.unescape(_TAG.sub("", s)).strip()


class Taishin(Source):
    name, keyword, supports_history = "taishin", "台新", True
    URL = "https://www.tsit.com.tw/ETF/Home/Pcf/"

    def fetch(self, code, query_date=None):
        if query_date is None:
            return self._one(code, None)
        # 網頁以清單日查詢;持股資料日是清單日的前一營業日,故從隔天起往後找
        q = date.fromisoformat(query_date)
        for i in range(1, 13):
            d = q + timedelta(days=i)
            if d > date.today():
                break
            if d.weekday() >= 5:
                continue
            snap = self._one(code, d.isoformat())
            if snap is None:
                continue  # 假日無清單
            if snap.date == query_date:
                return snap
            if snap.date > query_date:
                return None
        return None

    def _one(self, code, pcf_date):
        params = {"FundType": "ALL"}
        if pcf_date:
            params["DataDate"] = pcf_date
        r = self.s.get(self.URL + code, params=params, timeout=TIMEOUT)
        r.raise_for_status()
        r.encoding = "utf-8"
        page = r.text
        i = page.find('id="page-wrap"')
        if i < 0:
            raise RuntimeError("台新網頁結構改變,找不到 page-wrap")
        page = page[i:]
        if f"({code})" not in page[:600]:
            raise RuntimeError(f"台新網站找不到 {code}")
        # 「YYYY/MM/DD每基數實際申購總價金」的日期即持股資料日;無資料時為 0001/1/1
        m = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})每基數實際申購總價金", page)
        if not m or m.group(1) == "0001":
            return None
        data_date = "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))

        info = {_text(k): _text(v) for k, v in
                re.findall(r"<th>(.*?)</th>\s*<td>(.*?)</td>", page, re.S)}

        def val(label):
            v = info.get(label, "").replace("TWD", "").strip()
            return _num(v) if v else None

        # 股票表:表頭為 代號/名稱/股數/持股權重(期貨表是「期貨代號」開頭)
        m = re.search(r"<th>代號</th>\s*<th>名稱</th>\s*<th>股數</th>.*?<tbody>(.*?)</tbody>",
                      page, re.S)
        rows = []
        for tr in re.findall(r"<tr>(.*?)</tr>", m.group(1) if m else "", re.S):
            td = [_text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(td) != 4 or not td[0]:
                continue  # 合計列
            # 代號形如「2330 TT」;名稱「貿聯 -KY」去掉多餘空白
            rows.append((td[0].split()[0], td[1].replace(" -", "-"), _num(td[2]),
                         _num(td[3].rstrip("%"))))
        if not rows:
            return None
        return Snapshot(data_date, val("已發行受益權單位總數"), val("基金淨資產價值(元)"),
                        val("每受益權單位淨資產價值(元)"), rows)
