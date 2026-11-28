"""由相鄰兩日的持股快照推算經理人買賣。

校正一:申購買回。有人申購或買回時,經理人會把所有持股等比例加減,這不代表看法改變。
        等比例的幅度取「續抱個股的股數變動比例中位數」,而不是受益權單位數的變動:
        申購款常常隔日才佈局,用單位數會在還沒佈局的那天誤判成全面減碼。
        預期股數 = 前日股數 x 中位數比例,只把超出預期的部分算成買賣。
校正二:除權/分割。股數大幅變動但權重幾乎沒變,標記為疑似公司行動,不列入彙整。
"""
from datetime import date
from statistics import median

MIN_SHARES = 1000     # 以下兩個門檻只用在有等比例調整的日子:小於一張視為雜訊
MIN_RATIO = 0.01      # 小於原部位 1% 視為雜訊
SPLIT_SHARE_RATIO = 0.15
SPLIT_WEIGHT_RATIO = 0.05


def _price(shares, weight, aum):
    if shares and weight and aum:
        return weight / 100 * aum / shares
    return None


def diff_pair(prev, cur):
    """prev / cur: {'units','aum','holdings': {stock: (name, shares, weight)}} -> (買賣清單, 等比例幅度)"""
    both = [cur["holdings"][k][1] / v[1] for k, v in prev["holdings"].items()
            if v[1] and cur["holdings"].get(k, (None, 0, 0))[1]]
    ratio = median(both) if both else 1.0
    scaled = abs(ratio - 1) >= 0.0005   # 沒有等比例調整時,任何股數變動都是真實買賣
    if not scaled:
        ratio = 1.0
    out = []
    for stock in sorted(set(prev["holdings"]) | set(cur["holdings"])):
        pn, ps, pw = prev["holdings"].get(stock, (None, 0, 0))
        cn, cs, cw = cur["holdings"].get(stock, (None, 0, 0))
        ps, cs, pw, cw = ps or 0, cs or 0, pw or 0, cw or 0
        expected = ps * ratio
        flag = ""
        if ps == 0 and cs > 0:
            kind, adj = "new", cs
        elif cs == 0 and ps > 0:
            kind, adj = "exit", -ps
        else:
            adj = cs - expected
            if adj == 0:
                continue
            if scaled and (abs(adj) < MIN_SHARES or abs(adj) / expected < MIN_RATIO):
                continue   # 等比例調整日的零股進位誤差
            kind = "buy" if adj > 0 else "sell"
            if (abs(adj) / expected > SPLIT_SHARE_RATIO and pw > 0
                    and abs(cw / pw - 1) < SPLIT_WEIGHT_RATIO):
                flag = "split"
        price = _price(cs, cw, cur["aum"]) or _price(ps, pw, prev["aum"])
        out.append({
            "stock": stock, "name": cn or pn or "", "kind": kind, "adj": round(adj),
            "value": round(adj * price) if price else None,
            "ratio": round(adj / expected, 4) if expected else None,   # 變動幅度
            "prev_shares": ps, "shares": cs, "prev_weight": pw, "weight": cw, "flag": flag,
        })
    return out, ratio


def compute_all(conn):
    """回傳 (買賣, 整體調整)。買賣: {日期: [紀錄 + etf/prev_date/gap]};
    整體調整: {日期: {etf: [持股等比例幅度, 受益權單位數變動比例]}}。"""
    result, scales = {}, {}
    for (etf,) in conn.execute("SELECT DISTINCT etf FROM snapshots").fetchall():
        snaps = {}
        for r in conn.execute("SELECT * FROM snapshots WHERE etf=? ORDER BY date", (etf,)):
            snaps[r["date"]] = {"units": r["units"], "aum": r["aum"], "holdings": {}}
        for r in conn.execute("SELECT * FROM holdings WHERE etf=?", (etf,)):
            snaps[r["date"]]["holdings"][r["stock"]] = (r["name"], r["shares"], r["weight"])
        dates = sorted(snaps)
        for prev_d, cur_d in zip(dates, dates[1:]):
            gap = (date.fromisoformat(cur_d) - date.fromisoformat(prev_d)).days
            trades, ratio = diff_pair(snaps[prev_d], snaps[cur_d])
            pu, cu = snaps[prev_d]["units"], snaps[cur_d]["units"]
            scales.setdefault(cur_d, {})[etf] = [round(ratio - 1, 5),
                                                 round(cu / pu - 1, 5) if pu and cu else None]
            for t in trades:
                t.update(etf=etf, prev_date=prev_d, gap=gap)
                result.setdefault(cur_d, []).append(t)
    return result, scales
