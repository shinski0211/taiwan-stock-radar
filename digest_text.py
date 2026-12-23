"""盤後資金流摘要文句。只根據已彙整的真實數字撰寫，不補假資料。"""
from __future__ import annotations

import pandas as pd

ESTIMATE_CAVEAT = "三大法人買賣超股數 × 最新收盤價的估算"
DISCLAIMER = "這是資金流向整理，不是買賣建議。"


def _pace(momentum) -> str:
    try:
        value = float(momentum)
    except (TypeError, ValueError):
        return "力道不明"
    if value > 0:
        return "加速"
    if value < 0:
        return "放緩"
    return "持平"


def _yi(value) -> str:
    try:
        return f"{float(value):+.1f} 億"
    except (TypeError, ValueError):
        return "—"


def header_line(as_of: str | None, trading_days: int) -> str:
    date_text = as_of or "無資料"
    return f"資料日期 {date_text}｜近 {int(trading_days or 0)} 個交易日｜金額為{ESTIMATE_CAVEAT}"


def notable_reversal(flips: pd.DataFrame | None) -> str:
    if flips is None or flips.empty:
        return ""
    frame = flips.copy()
    frame["swing"] = (frame["net_5d"] - frame["prev_net_5d"]).abs()
    # 優先挑「前5日流出、本次轉入」的大幅翻轉。
    inflow_flips = frame[(frame["flip"] == "漲潮") & (frame["prev_net_5d"] < 0)]
    chosen = inflow_flips.sort_values("swing", ascending=False) if not inflow_flips.empty else frame.sort_values("swing", ascending=False)
    row = chosen.iloc[0]
    return (
        f"值得注意的翻轉是{row.sector}：前次近5日 {_yi(row.prev_net_5d)}，"
        f"本次轉為 {_yi(row.net_5d)}（{row.flip}）。"
    )


def summary_paragraph(sector: pd.DataFrame | None, flips: pd.DataFrame | None) -> str:
    if sector is None or sector.empty:
        return f"目前沒有足夠的板塊資金資料可整理。{DISCLAIMER}"
    inflow = sector[sector["net_5d"] > 0].sort_values("net_5d", ascending=False).head(3)
    outflow = sector[sector["net_5d"] < 0].sort_values("net_5d", ascending=True).head(3)
    parts = []
    if not inflow.empty:
        bits = [
            f"{row.sector} {_yi(row.net_5d)}（流入{_pace(row.momentum)}）"
            for row in inflow.itertuples(index=False)
        ]
        parts.append("近5日流入前段：" + "、".join(bits) + "。")
    else:
        parts.append("近5日沒有淨流入板塊。")
    reversal = notable_reversal(flips)
    if reversal:
        parts.append(reversal)
    if not outflow.empty:
        bits = [
            f"{row.sector} {_yi(row.net_5d)}（流出{_pace(-row.momentum)}）"
            for row in outflow.itertuples(index=False)
        ]
        parts.append("流出方面：" + "、".join(bits) + "。")
    parts.append(DISCLAIMER)
    return "".join(parts)


def digest_headline_block(as_of: str | None, trading_days: int, sector, flips) -> dict:
    return {
        "header": header_line(as_of, trading_days),
        "summary": summary_paragraph(sector, flips),
        "estimate_caveat": ESTIMATE_CAVEAT,
        "disclaimer": DISCLAIMER,
    }
