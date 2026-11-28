"""永豐投信:官網 ETF 專區「現金申購買回清單」頁(HTML),可查歷史。

網站以「申購買回清單日」查詢,頁面上的「資料日期」才是持股資料日(前一營業日)。
"""
import html
import re
from datetime import date, timedelta

from .sources import Source, Snapshot, _num, TIMEOUT


class SinoPac(Source):
    name, keyword, supports_history = "sinopac", "永豐", True
    BASE = "https://sitc.sinopac.com/SinopacEtfs/Etfs/"

    def _one(self, code, pcf_date):
        if pcf_date is None:   # 最新一日:單檔頁面,基金代碼就是股票代號
            r = self.s.get(self.BASE + "SinglePcf/" + code, timeout=TIMEOUT)
        else:
            r = self.s.post(self.BASE + "Pcf", timeout=TIMEOUT,
                            data={"fundId": code, "hDate": pcf_date, "op": ""})
        r.raise_for_status()
        r.encoding = "utf-8"
        page = html.unescape(r.text)
        start = page.find(f"證劵代碼：{code}")
        if start < 0:
            return None   # 該日無清單時回傳空白頁
        page = page[start:]
        m = re.search(r"資料日期：\s*(\d{4}/\d{2}/\d{2})", page)
        if not m:
            return None

        def asset(label):
            v = re.search(re.escape(label) + r"\s*</t[dh]>\s*<td[^>]*>([^<]*)</td>", page)
            return _num(v.group(1).replace("NT$", "")) if v else None

        rows = []
        # 只取標題為「股票」的電腦版表格(tab_sh-w);另有一份行動版重複內容
        t = re.search(r'cash_title-s">\s*股票\s*</div>[\s\S]*?<table[^>]*tab_sh-w[^>]*>([\s\S]*?)</table>',
                      page)
        for tr in re.findall(r"<tr[^>]*>([\s\S]*?)</tr>", t.group(1)) if t else []:
            td = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<td[^>]*>([\s\S]*?)</td>", tr)]
            if len(td) >= 4 and td[0]:
                rows.append((td[0], td[1], _num(td[2]), _num(td[3])))
        if not rows:
            return None
        return Snapshot(m.group(1).replace("/", "-"), asset("基金在外流通單位數"),
                        asset("基金淨資產價值(元)"), asset("基金每單位淨值(元)"), rows)

    def fetch(self, code, query_date=None):
        if query_date is None:
            return self._one(code, None)
        # 持股資料日 D 的資料公布在下一營業日的清單,往後逐日找
        target, today = date.fromisoformat(query_date), date.today()
        for i in range(1, 12):
            p = target + timedelta(days=i)
            if p > today:
                break
            snap = self._one(code, p.isoformat())
            if snap and snap.date >= query_date:
                return snap if snap.date == query_date else None
        return None
