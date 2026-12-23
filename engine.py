"""VCP 掃描與分點估算。

算術與 main V0.13.1 的 app.py 相同。請勿改突破條件或成本配對。
"""

import numpy as np
import pandas as pd


def scan(f, seg, rs):
    f = f.copy()
    f["date"] = pd.to_datetime(f.date)
    f = f.sort_values("date")
    idx = f[f.stock == "TSE"].set_index("date").close
    out = []
    for s, g in f.groupby("stock"):
        if s == "TSE" or len(g) < max(251, 3 * seg + 1):
            continue
        g = g.sort_values("date")
        x = g.iloc[-1]
        p = g.iloc[:-1]
        c = g.close
        ma = lambda n: c.iloc[-n:].mean()
        lo = g.low.iloc[-250:].min()
        hi = g.high.iloc[-250:].max()
        trend = x.close > ma(50) > ma(150) > ma(200) and ma(200) > c.iloc[-220:-20].mean() and x.close >= lo * 1.3 and x.close >= hi * 0.75
        chunks = [p.iloc[-3 * seg : -2 * seg], p.iloc[-2 * seg : -seg], p.iloc[-seg:]]
        depths = [100 * (q.high.max() - q.low.min()) / q.high.max() for q in chunks]
        pivot = chunks[-1].high.max()
        v = p.volume.tail(50).mean()
        dry = p.volume.tail(10).mean() / v if v > 0 else np.nan
        vr = x.volume / v if v > 0 else np.nan
        roc = c.iloc[-1] / c.iloc[-251] - 1
        ix = idx.reindex([g.date.iloc[-251], x.date])
        ir = ix.iloc[1] / ix.iloc[0] - 1 if len(ix) == 2 else np.nan
        if not trend or (rs and not (roc >= ir)):
            continue
        contract = depths[0] >= 10 and depths[0] > depths[1] > depths[2] and depths[2] <= 10
        setup = contract and dry < 0.7
        breakout = setup and c.iloc[-2] <= pivot < x.close and vr > 1.5 and x.volume >= 500
        status = "突破確認" if breakout else "突破預警" if setup and 0.95 * pivot <= x.close <= pivot else "潛伏觀察" if setup else "強勢股"
        out.append(
            {
                "代號": s,
                "日期": str(x.date.date()),
                "階段": status,
                "樞紐價": pivot,
                "末段收縮%": round(depths[-1], 2),
                "量縮比": round(dry, 2),
                "突破量比": round(vr, 2),
                "排序": {"突破確認": 0, "突破預警": 1, "潛伏觀察": 2, "強勢股": 3}[status],
            }
        )
    return pd.DataFrame(out).sort_values("排序") if out else pd.DataFrame(columns=["代號", "階段"])


def branch(f, broker, fee, tax):
    f = f[f.broker == broker].sort_values("date")
    out = []
    for s, g in f.groupby("stock"):
        qty = cost = 0.0
        prev = 0.0
        for _, r in g.iterrows():
            sold = min(qty, r.sell_qty)
            avg = cost / qty if qty else 0.0
            pnl = sold * (r.sell_price * (1 - fee - tax) - avg)
            qty -= sold
            cost -= sold * avg
            unknown = r.sell_qty - sold
            qty += r.buy_qty
            cost += r.buy_qty * r.buy_price * (1 + fee)
            out.append(
                {
                    "日期": r.date,
                    "股票": s,
                    "估算剩餘股數": qty,
                    "估算均價": cost / qty if qty else 0,
                    "已配對估算損益": pnl,
                    "未配對賣出股數": unknown,
                    "前筆買量對應賣出比例": min(sold / prev, 1) if prev else None,
                }
            )
            prev = r.buy_qty
    return pd.DataFrame(out)
