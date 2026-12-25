"""畫面共用元件：顏色、格式、泡泡圖與資料狀態。"""
from __future__ import annotations

import pandas as pd
import streamlit as st

try:
    import altair as alt
except Exception:  # noqa: BLE001
    alt = None

UP = "#ff5c61"
DOWN = "#3ecf8e"
FLAT = "#9aabc0"
ZERO_LINE = "#9bb0c7"
INK = "#e6edf3"
MUTED = "#93a5bb"

CSS = """
<style>
.stApp {background: radial-gradient(1200px 600px at 18% -12%, #173154 0%, #0b1220 52%);}
.block-container {max-width: 1380px; padding-top: 1.4rem; padding-bottom: 3rem;}
h1, h2, h3 {letter-spacing: .01em; color: #f2f7fc;}
[data-testid="stCaptionContainer"] {color: #b7c6d6;}
[data-testid="stMetric"] {background: #121c2e; border:1px solid #24344d; border-radius:16px; padding:14px 16px; box-shadow: 0 8px 22px rgba(0,0,0,.22);}
[data-testid="stMetricLabel"] {color: #93a5bb;}
[data-testid="stMetricValue"] {color: #f2f7fc; font-variant-numeric: tabular-nums; font-size: 1.45rem;}
[data-testid="stDataFrame"] {border:1px solid #24344d; border-radius:12px; overflow:hidden;}
[data-testid="stExpander"] {border:1px solid #24344d; border-radius:12px; background:#0f1929;}
.stButton button, .stDownloadButton button {border-radius:10px; border:1px solid #2c425f; background:#16263f; color:#e6edf3;}
.tide-banner {border:1px solid #2c425f; background:#122033; border-radius:14px; padding:12px 14px; margin: 0 0 14px 0; color:#d5e3f2;}
.tide-banner strong {color:#ffffff;}
.tide-chip {display:inline-block; padding:2px 8px; border-radius:999px; font-size:.82rem; margin-right:6px;}
.tide-up {background:rgba(255,92,97,.18); color:#ff8d90;}
.tide-down {background:rgba(62,207,142,.18); color:#7ddeb0;}
[data-testid="stMetricDelta"] svg {display:none;}
.tide-muted {background:rgba(139,155,180,.16); color:#c5d2e3;}
.vega-embed, .vega-embed .chart-wrapper, [data-testid="stAltairChart"] {max-width:100%; overflow-x:hidden;}
@media (max-width: 720px) {
  .block-container {padding-top: 2.4rem; padding-left: .75rem; padding-right: .75rem;}
  h1, h2, h3 {padding-top: .15rem;}
  [data-testid="stMetric"] {padding:10px 12px;}
  [data-testid="stMetricValue"] {font-size: 1.15rem;}
  [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
  [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {min-width: min(100%, 148px); flex: 1 1 148px;}
}
</style>
"""


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def fmt_yi(value, digits=2) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if number != number:
        return "—"
    return f"{number:+,.{digits}f}"


def fmt_int(value) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"


def color_signed(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if number > 0:
        return f"color: {UP}"
    if number < 0:
        return f"color: {DOWN}"
    return f"color: {FLAT}"


def show_table(frame: pd.DataFrame, signed=(), formats=None):
    if frame is None or frame.empty:
        st.info("目前沒有可顯示的資料。")
        return
    styled = frame.copy()
    config = {}
    for column, fmt in (formats or {}).items():
        if column not in styled.columns:
            continue
        # Streamlit NumberColumn 不支援千分位格式，會把「,.2f」原樣畫出來。
        if "," in str(fmt):
            styled[column] = styled[column].map(
                lambda value, spec=fmt: "—" if pd.isna(value) else format(float(value), spec)
            )
        else:
            config[column] = st.column_config.NumberColumn(column, format=fmt)
    # 不用 pandas Styler，避免部署環境缺少 jinja2 時整頁中斷。
    # 正負號仍保留，顏色由指標卡與圖表的台股紅漲綠跌負責。
    st.dataframe(styled, hide_index=True, use_container_width=True, column_config=config or None)


def signed_metric(container, label, value, delta=None, polarity=None):
    """台股慣例：上漲／流入為紅，下跌／流出為綠，零為中性。"""
    if delta is None:
        container.metric(label, value)
        return
    number = polarity
    if number is None:
        try:
            number = float(str(delta).replace("億", "").replace(",", "").replace("%", "").strip())
        except (TypeError, ValueError):
            container.metric(label, value, delta)
            return
    try:
        number = float(number)
    except (TypeError, ValueError):
        container.metric(label, value, delta)
        return
    if number == 0:
        container.metric(label, value, delta, delta_color="off")
    else:
        container.metric(label, value, delta, delta_color="inverse")


def coverage_banner(bundle: dict):
    coverage = (bundle or {}).get("coverage") or {}
    fetched = "＋".join((bundle or {}).get("fetched_markets") or []) or "無"
    mapped = "＋".join((bundle or {}).get("mapped_markets") or (bundle or {}).get("markets") or []) or "無"
    price_dates = (bundle or {}).get("price_dates") or {}
    price_text = "、".join(f"{market} {day}" for market, day in price_dates.items()) or "未取得"
    st.caption(f"已抓取市場：{fetched}｜實際納入雷達：{mapped}｜收盤價日期：{price_text}")
    problems = []
    mapped = (bundle or {}).get("mapped_markets") or []
    fetched = (bundle or {}).get("fetched_markets") or []
    if "上櫃" in fetched and "上櫃" not in mapped:
        problems.append("上櫃法人資料已抓到，但上櫃產業分類失敗，雷達目前不含上櫃")
    if coverage.get("otc_unmapped"):
        problems.append(
            f"上櫃 {coverage['otc_unmapped']} 檔未對照產業分類（上櫃共 {coverage.get('otc_stocks', 0)} 檔）"
        )
    if coverage.get("listed_unmapped", 0) >= 20:
        problems.append(
            f"上市 {coverage['listed_unmapped']} 檔未對照產業分類（上市共 {coverage.get('listed_stocks', 0)} 檔）"
        )
    if problems:
        st.warning("部分市場未完整納入雷達：" + "；".join(problems) + "。不會把缺漏市場假裝成已涵蓋。")
    elif coverage.get("listed_unmapped"):
        st.caption(f"上市另有 {coverage['listed_unmapped']} 檔沒有產業分類，未納入板塊加總。")
    for warning in (bundle or {}).get("warnings") or []:
        if "不含上櫃" in warning or "不含上市" in warning:
            st.warning(warning)
        elif "取得失敗" in warning or "Read timed out" in warning or "525" in warning:
            clean = warning.split("：")[0] if "：" in warning else warning
            st.warning(clean + "。畫面其餘數字仍來自已成功取得的公開資料。")


def freshness_banner(freshness: dict, extra: str = ""):
    level = (freshness or {}).get("level", "info")
    label = (freshness or {}).get("label", "資料狀態未知")
    note = (freshness or {}).get("estimate_note", "")
    st.markdown(
        f'<div class="tide-banner"><strong>資料狀態</strong>　{label}<br>{note} {extra}</div>',
        unsafe_allow_html=True,
    )
    if level == "warning":
        st.warning("資料可能延遲，畫面數字不是即時行情，也不代表今日已收盤完成。")
    elif level == "error":
        st.error("目前無法確認資料日期。")


def _text_layers(plot: pd.DataFrame, x_enc, y_enc, text_field: str = "label"):
    """Altair 6 不接受 encode(dx=...)，改依偏移量拆成多層文字。"""
    layers = []
    visible = plot[plot[text_field].astype(str) != ""]
    if visible.empty:
        return layers
    group_cols = [column for column in ["label_dx", "label_dy", "label_align"] if column in visible.columns]
    if not group_cols:
        layers.append(
            alt.Chart(visible).mark_text(color="#e6edf3", fontSize=11, dy=-12).encode(
                x=x_enc, y=y_enc, text=f"{text_field}:N"
            )
        )
        return layers
    for keys, part in visible.groupby(group_cols, dropna=False):
        if not isinstance(keys, tuple):
            keys = (keys,)
        mapping = dict(zip(group_cols, keys))
        layers.append(
            alt.Chart(part).mark_text(
                color="#e6edf3",
                fontSize=11,
                dx=int(mapping.get("label_dx", 0) or 0),
                dy=int(mapping.get("label_dy", -12) or -12),
                align=str(mapping.get("label_align", "center") or "center"),
            ).encode(x=x_enc, y=y_enc, text=f"{text_field}:N")
        )
    return layers


def _spread_bubble_labels(plot: pd.DataFrame, limit: int = 8) -> pd.DataFrame:
    labeled = plot.copy()
    labeled["label"] = ""
    labeled["label_dx"] = 0
    labeled["label_dy"] = -12
    labeled["label_align"] = "center"
    if labeled.empty:
        return labeled
    top = labeled.nlargest(min(limit, len(labeled)), "size_20d")
    placed = []
    x_span = max(float(labeled.net_5d.max() - labeled.net_5d.min()), 1.0)
    y_span = max(float(labeled.momentum.max() - labeled.momentum.min()), 1.0)
    for idx, row in top.iterrows():
        dx, dy = 0, -14
        for prev_x, prev_y in placed:
            close_x = abs(float(row.net_5d) - prev_x) < x_span * 0.08
            close_y = abs(float(row.momentum) - prev_y) < y_span * 0.10
            if close_x and close_y:
                dy = 16 if dy < 0 else -26
                dx = 22 if float(row.net_5d) >= prev_x else -22
        labeled.at[idx, "label"] = row.sector
        labeled.at[idx, "label_dx"] = dx
        labeled.at[idx, "label_dy"] = dy
        placed.append((float(row.net_5d), float(row.momentum)))
    return labeled


def bubble_chart(sector: pd.DataFrame, flips: pd.DataFrame | None = None, height: int = 540):
    if sector is None or sector.empty:
        st.info("目前無足夠資料繪製板塊泡泡圖。")
        return
    plot = sector.copy()
    flip_names = set()
    if flips is not None and not flips.empty and "sector" in flips.columns:
        flip_names = set(flips["sector"])
    plot["flip"] = plot["sector"].apply(lambda name: "翻轉" if name in flip_names else "一般")
    plot = _spread_bubble_labels(plot)
    if alt is None:
        st.scatter_chart(plot, x="net_5d", y="momentum", size="size_20d", color="direction")
        return
    x_min, x_max = float(plot.net_5d.min()), float(plot.net_5d.max())
    y_min, y_max = float(plot.momentum.min()), float(plot.momentum.max())
    pad_x = max((x_max - x_min) * 0.08, 1)
    pad_y = max((y_max - y_min) * 0.08, 1)
    base = alt.Chart(plot).encode(
        x=alt.X("net_5d:Q", title="近5日法人淨買超估算金額（億元）",
                scale=alt.Scale(type="symlog", constant=10, domain=[x_min - pad_x, x_max + pad_x])),
        y=alt.Y("momentum:Q", title="力道：近5日 − 近20日平均換算5日（億元）",
                scale=alt.Scale(type="symlog", constant=10, domain=[y_min - pad_y, y_max + pad_y])),
    )
    zero_x = alt.Chart(pd.DataFrame({"v": [0]})).mark_rule(color=ZERO_LINE, strokeDash=[4, 4], strokeWidth=1.4).encode(x="v:Q")
    zero_y = alt.Chart(pd.DataFrame({"v": [0]})).mark_rule(color=ZERO_LINE, strokeDash=[4, 4], strokeWidth=1.4).encode(y="v:Q")
    bubbles = base.mark_circle(opacity=0.74).encode(
        size=alt.Size(
            "size_20d:Q",
            title="近20日規模（億元）",
            scale=alt.Scale(range=[70, 1400]),
            legend=None,
        ),
        color=alt.Color("direction:N", title="方向",
                        scale=alt.Scale(domain=["流入", "流出", "平衡"], range=[UP, DOWN, FLAT]),
                        legend=alt.Legend(orient="bottom")),
        stroke=alt.condition(alt.datum.flip == "翻轉", alt.value("#f5d76e"), alt.value("#e6edf3")),
        strokeWidth=alt.condition(alt.datum.flip == "翻轉", alt.value(2.4), alt.value(0.6)),
        strokeDash=alt.condition(alt.datum.flip == "翻轉", alt.value([5, 3]), alt.value([0, 0])),
        tooltip=[
            alt.Tooltip("sector:N", title="板塊"),
            alt.Tooltip("tide:N", title="潮汐"),
            alt.Tooltip("quadrant:N", title="狀態"),
            alt.Tooltip("net_5d:Q", title="近5日（億元）", format="+.1f"),
            alt.Tooltip("momentum:Q", title="力道（億元）", format="+.1f"),
            alt.Tooltip("net_20d:Q", title="近20日淨額（億元）", format="+.1f"),
            alt.Tooltip("size_20d:Q", title="近20日規模（億元）", format=",.2f"),
            alt.Tooltip("buy_count:Q", title="近5日買超家數"),
            alt.Tooltip("stock_count:Q", title="成份股數"),
            alt.Tooltip("top_name:N", title="最大貢獻"),
        ],
    )
    label_layers = _text_layers(
        plot,
        alt.X("net_5d:Q", title="近5日法人淨買超估算金額（億元）",
              scale=alt.Scale(type="symlog", constant=10, domain=[x_min - pad_x, x_max + pad_x])),
        alt.Y("momentum:Q", title="力道：近5日 − 近20日平均換算5日（億元）",
              scale=alt.Scale(type="symlog", constant=10, domain=[y_min - pad_y, y_max + pad_y])),
    )
    chart = alt.layer(zero_x, zero_y, bubbles, *label_layers).properties(height=height).configure_view(stroke=None).configure_axis(
        gridColor="#1d2c42", labelColor="#c5d2e0", titleColor="#d5e2ef", domainColor="#2c425f"
    ).configure_legend(labelColor="#d5e2ef", titleColor="#d5e2ef", orient="bottom", columns=3)
    st.altair_chart(chart, use_container_width=True)


Q_COLORS = {
    "價量齊揚": UP,
    "逆勢抗跌": "#f0b429",
    "資金撤出／修正": DOWN,
    "資金進場／股價未漲": "#5aa7ff",
    "近軸／持平": FLAT,
}


def _spread_quadrant_labels(plot: pd.DataFrame) -> pd.DataFrame:
    labeled = plot.copy()
    labeled["label_dx"] = 8
    labeled["label_dy"] = -10
    labeled["label_align"] = "left"
    visible = labeled[labeled["label"] != ""]
    placed = []
    x_span = max(float(labeled.share_delta.max() - labeled.share_delta.min()), 0.4)
    y_span = max(float(labeled.daily_return.max() - labeled.daily_return.min()), 0.4)
    for idx, row in visible.iterrows():
        dx = 10 if float(row.share_delta) >= 0 else -10
        dy = -12
        align = "left" if dx > 0 else "right"
        for prev_x, prev_y in placed:
            if abs(float(row.share_delta) - prev_x) < x_span * 0.14 and abs(float(row.daily_return) - prev_y) < y_span * 0.12:
                dy = 14 if dy < 0 else -22
                dx = -dx
                align = "left" if dx > 0 else "right"
        labeled.at[idx, "label_dx"] = dx
        labeled.at[idx, "label_dy"] = dy
        labeled.at[idx, "label_align"] = align
        placed.append((float(row.share_delta), float(row.daily_return)))
    # 偏移後仍太近的標籤，拿掉變動較小的那個，避免手機版疊字。
    visible = labeled[labeled["label"] != ""].copy()
    visible["_score"] = visible["share_delta"].abs() + visible["daily_return"].abs()
    drop = set()
    rows = list(visible.sort_values("_score", ascending=False).itertuples())
    kept = []
    for row in rows:
        if any(
            abs(float(row.share_delta) - px) < x_span * 0.12 and abs(float(row.daily_return) - py) < y_span * 0.10
            for px, py in kept
        ):
            drop.add(row.Index)
        else:
            kept.append((float(row.share_delta), float(row.daily_return)))
    if drop:
        labeled.loc[list(drop), "label"] = ""
    return labeled


def quadrant_chart(frame: pd.DataFrame, height: int = 520):
    if frame is None or frame.empty:
        st.info("目前沒有足夠的兩日成交資料可繪製四象限圖。")
        return
    if alt is None:
        st.scatter_chart(frame, x="share_delta", y="daily_return", color="quadrant")
        return
    from turnover_quadrant import pick_label_mask

    plot = frame.copy()
    mask = pick_label_mask(plot)
    plot["label"] = plot["sector"].where(mask, "")
    plot = _spread_quadrant_labels(plot)
    x_min, x_max = float(plot.share_delta.min()), float(plot.share_delta.max())
    y_min, y_max = float(plot.daily_return.min()), float(plot.daily_return.max())
    pad_x = max((x_max - x_min) * 0.18, 0.45)
    pad_y = max((y_max - y_min) * 0.22, 0.8)
    x_domain = [min(x_min - pad_x, -0.2), max(x_max + pad_x, 0.2)]
    y_domain = [min(y_min - pad_y, -0.2), max(y_max + pad_y, 0.2)]
    base = alt.Chart(plot).encode(
        x=alt.X("share_delta:Q", title="成交比重增減（百分點，當日−前日）", scale=alt.Scale(domain=x_domain)),
        y=alt.Y("daily_return:Q", title="當日漲跌幅（%）", scale=alt.Scale(domain=y_domain)),
    )
    zero_x = alt.Chart(pd.DataFrame({"v": [0]})).mark_rule(color=ZERO_LINE, strokeDash=[4, 4], strokeWidth=1.4).encode(x="v:Q")
    zero_y = alt.Chart(pd.DataFrame({"v": [0]})).mark_rule(color=ZERO_LINE, strokeDash=[4, 4], strokeWidth=1.4).encode(y="v:Q")
    corners_right = pd.DataFrame([
        {"x": x_domain[1], "y": y_domain[1], "text": "價量齊揚"},
        {"x": x_domain[1], "y": y_domain[0], "text": "資金進場／股價未漲"},
    ])
    corners_left = pd.DataFrame([
        {"x": x_domain[0], "y": y_domain[1], "text": "逆勢抗跌"},
        {"x": x_domain[0], "y": y_domain[0], "text": "資金撤出／修正"},
    ])
    corner_right = alt.Chart(corners_right).mark_text(
        fontSize=12, fontWeight=600, align="right", dx=-6, dy=10, color="#d5e2ef"
    ).encode(x="x:Q", y="y:Q", text="text:N")
    corner_left = alt.Chart(corners_left).mark_text(
        fontSize=12, fontWeight=600, align="left", dx=6, dy=10, color="#d5e2ef"
    ).encode(x="x:Q", y="y:Q", text="text:N")
    dots = base.mark_circle(opacity=0.82, size=140).encode(
        color=alt.Color(
            "quadrant:N",
            title="象限",
            scale=alt.Scale(domain=list(Q_COLORS), range=list(Q_COLORS.values())),
            legend=alt.Legend(orient="bottom", columns=2),
        ),
        tooltip=[
            alt.Tooltip("sector:N", title="板塊"),
            alt.Tooltip("quadrant_code:N", title="象限"),
            alt.Tooltip("quadrant:N", title="分類"),
            alt.Tooltip("share_delta:Q", title="成交比重增減（百分點）", format="+.2f"),
            alt.Tooltip("share_today:Q", title="當日成交比重（%）", format=".2f"),
            alt.Tooltip("share_prev:Q", title="前日成交比重（%）", format=".2f"),
            alt.Tooltip("daily_return:Q", title="當日漲跌幅（%）", format="+.2f"),
            alt.Tooltip("return_basis:N", title="漲跌幅口徑"),
            alt.Tooltip("turnover:Q", title="當日成交金額（元）", format=",.0f"),
            alt.Tooltip("stock_count:Q", title="成份股數"),
        ],
    )
    label_layers = _text_layers(
        plot,
        alt.X("share_delta:Q", title="成交比重增減（百分點，當日−前日）", scale=alt.Scale(domain=x_domain)),
        alt.Y("daily_return:Q", title="當日漲跌幅（%）", scale=alt.Scale(domain=y_domain)),
    )
    chart = alt.layer(zero_x, zero_y, dots, *label_layers, corner_left, corner_right).properties(height=height).configure_view(stroke=None).configure_axis(
        gridColor="#1d2c42", labelColor="#c5d2e0", titleColor="#d5e2ef", domainColor="#2c425f"
    ).configure_legend(labelColor="#d5e2ef", titleColor="#d5e2ef", orient="bottom")
    st.altair_chart(chart, use_container_width=True)
