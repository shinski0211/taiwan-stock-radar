"""各導覽頁。策略頁沿用既有計算，只改入口與呈現。"""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from cache_paths import candidate_files, write_text
from alerts import build_digest, digest_markdown, evaluate_alerts, load_rules
from backtest import chips, run
from broker_import import (
    DOWNLOAD_STEPS,
    SOURCE_NOTE as BROKER_SOURCE_NOTE,
    STORAGE_NOTE,
    BrokerImportError,
    analyze,
    latest_session_date,
    merge_frames,
    parse_uploads,
    to_csv_bytes,
)
from broker_profile import profile_signals, profiles
from combined import confluence, vcp_events
from data_access import institutional, load_quote_board, stock_choices, tdcc
from engine import branch, scan
from market_history import history
from money_flow import collect_tide_bundle, consecutive_streaks, joint_rankings, muted_gain_candidates, sector_snapshot
from podcasts import render_podcasts
from robot_supply import render_robots
from digest_text import digest_headline_block
from turnover_quadrant import SCOPE_NOTE, collect_quadrant_snapshot
from ui import bubble_chart, coverage_banner, fmt_yi, freshness_banner, quadrant_chart, show_table, signed_metric

WATCHLIST_NAME = "watchlist.json"

SUPPLY_SOURCES = [
    ("2026-10-29", "https://www.taiwannews.com.tw/news/6467688"),
    ("2025-11", "https://money.udn.com/money/story/11162/9163631"),
    ("2025-12-03", "https://english.cw.com.tw/article/article.action?id=4491"),
    ("2026-07-06", "https://www.investing.com/news/stock-market-news/aws-trainium-3-demand-drives-taiwan-supplier-shipment-hike--digitimes-93CH-4776838"),
]
SUPPLY_CHAINS = {
    "Google TPU": [
        ("2454", "聯發科", "ASIC設計", 0), ("2330", "台積電", "晶圓代工", 1), ("2368", "金像電", "PCB", 1),
        ("2383", "台光電", "CCL", 1), ("3037", "欣興", "載板", 1), ("6510", "精測", "測試", 1),
        ("6223", "旺矽", "測試", 1), ("6442", "光聖", "高速傳輸", 1), ("3081", "聯亞", "光通訊驗證", 1),
        ("2356", "英業達", "伺服器", 0), ("2382", "廣達", "伺服器", 0), ("2317", "鴻海", "伺服器", 0),
    ],
    "Amazon Trainium": [
        ("3661", "世芯-KY", "ASIC設計", 2), ("2330", "台積電", "代工與封裝", 2), ("6669", "緯穎", "AWS客製伺服器", 2),
        ("2345", "智邦", "AWS網通", 2), ("2317", "鴻海", "AWS伺服器", 0), ("2382", "廣達", "AWS伺服器", 0),
        ("3017", "奇鋐", "散熱", 3), ("2059", "川湖", "滑軌", 3), ("8210", "勤誠", "機殼", 3),
    ],
}


@st.cache_data(ttl=3600, show_spinner=False)
def _cached_bundle(classification: str = "theme"):
    return collect_tide_bundle(25, classification)


def cached_bundle(classification: str = "theme"):
    bundle = _cached_bundle(classification)
    if bundle.get("degraded"):
        # 缺漏結果不留在一小時快取裡，下次重新抓取。
        _cached_bundle.clear()
    return bundle


def load_watchlist():
    for path in candidate_files(WATCHLIST_NAME):
        if not path.exists():
            continue
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
    return []


def save_watchlist(items):
    write_text(WATCHLIST_NAME, json.dumps(list(items), ensure_ascii=False, indent=2))


def _bundle_or_stop(classification="theme"):
    try:
        with st.spinner("正在彙整近 25 個交易日的上市／上櫃三大法人資料，首次載入較久…"):
            bundle = cached_bundle(classification)
    except Exception as error:
        st.error(f"資金流資料取得失敗：{error}")
        return None
    if not bundle.get("dates"):
        st.warning("目前沒有可用的法人交易日資料，請稍後重新抓取。")
        return None
    return bundle


def _official_metrics(bundle):
    official = (bundle.get("official") or {}).get("combined")
    cols = st.columns(4)
    labels = [("外資", "foreign_net"), ("投信", "trust_net"), ("自營商", "dealer_net"), ("合計", "total_net")]
    if not official:
        for col, (label, _) in zip(cols, labels):
            col.metric(label, "官方金額暫缺")
        st.caption("上市 BFI82U 或上櫃彙總暫時無法取得。下方板塊金額仍是估算值。")
        return
    for col, (label, key) in zip(cols, labels):
        value = official.get(key, 0) / 1e8
        if value > 0:
            direction = "買超"
        elif value < 0:
            direction = "賣超"
        else:
            direction = "持平"
        signed_metric(col, label + "（官方，億元）", fmt_yi(value), direction, polarity=value)
    st.caption("上方為證交所 BFI82U 與櫃買中心彙總的官方買賣金額；板塊與個股仍用股數 × 收盤價估算。")


def render_home():
    st.title("潮汐日報")
    st.caption("盤後整理三大法人資金流向｜非即時交易訊號，也不是投資建議")
    bundle = _bundle_or_stop("theme")
    if not bundle:
        return
    freshness_banner(bundle["freshness"])
    coverage_banner(bundle)
    _official_metrics(bundle)
    sector = bundle["sector"]
    flips = bundle["flips"]
    if sector is None or sector.empty:
        st.info("板塊彙整資料不足。")
        return
    digest = digest_headline_block(bundle.get("as_of"), len(bundle.get("dates") or []), sector, flips)
    with st.container(border=True):
        st.markdown(f"**{digest['header']}**")
        st.write(digest["summary"])
    top_in, top_out = sector.iloc[0], sector.iloc[-1]
    c1, c2, c3, c4 = st.columns(4)
    signed_metric(c1, "最大流入板塊", top_in["sector"], f"{fmt_yi(top_in['net_5d'])} 億")
    signed_metric(c2, "最大流出板塊", top_out["sector"], f"{fmt_yi(top_out['net_5d'])} 億")
    c3.metric("漲潮翻轉", int((flips["flip"] == "漲潮").sum()) if flips is not None and not flips.empty else 0)
    c4.metric("退潮翻轉", int((flips["flip"] == "退潮").sum()) if flips is not None and not flips.empty else 0)
    st.subheader("板塊資金雷達")
    st.caption("越右＝近 5 日買越多・越上＝比近 20 日平均更偏買・圈越大＝近 20 日資金規模越大（億元）。金色虛線＝今日漲潮／退潮翻轉。金額為估算值。")
    bubble_chart(sector, flips, height=500)
    st.subheader("今日潮汐翻轉")
    if flips is None or flips.empty:
        st.caption("今日沒有板塊由流入轉流出，或由流出轉流入。")
    else:
        show = flips.rename(columns={"sector": "板塊", "flip": "翻轉", "prev_net_5d": "前次近5日", "net_5d": "近5日"})
        show = show[["板塊", "翻轉", "前次近5日", "近5日"]]
        show_table(show, signed=("前次近5日", "近5日"), formats={"前次近5日": "%+.2f", "近5日": "%+.2f"})
    st.subheader("今日重點訊號")
    rules = load_rules()
    evaluated = evaluate_alerts(bundle, rules)
    alerts = evaluated["alerts"][:8]
    if not alerts:
        st.caption("目前沒有達到預設門檻的通知。")
    else:
        for alert in alerts:
            st.markdown(f"- **{alert['title']}**　{alert['detail']}")
    st.caption(
        f"資料期間 {bundle['dates'][0]} ～ {bundle['as_of']}｜"
        f"已抓取 {'＋'.join(bundle.get('fetched_markets') or []) or '無'}｜"
        f"納入雷達 {'＋'.join(bundle.get('mapped_markets') or []) or '無'}｜"
        f"主題覆蓋 {bundle.get('theme_mapped', 0)}／{bundle.get('stock_count', 0)} 檔"
    )


def render_radar():
    st.header("板塊資金雷達與回放")
    classification = st.radio("分類方式", ["主題子板塊", "官方產業"], horizontal=True, key="radar_class")
    key = "theme" if classification == "主題子板塊" else "industry"
    bundle = _bundle_or_stop(key)
    if not bundle:
        return
    freshness_banner(bundle["freshness"])
    coverage_banner(bundle)
    dates = bundle["dates"]
    min_idx = 9 if len(dates) > 10 else 0
    labels = dates[min_idx:]
    chosen = st.select_slider("回放交易日", options=labels, value=labels[-1], key="radar_replay")
    sector, stocks, meta = sector_snapshot(
        bundle["daily"], bundle["mapping"], bundle["prices"], key, chosen
    )
    prev_date = dates[dates.index(chosen) - 1] if dates.index(chosen) > 0 else None
    prev_sector = pd.DataFrame()
    if prev_date:
        prev_sector, _, _ = sector_snapshot(bundle["daily"], bundle["mapping"], bundle["prices"], key, prev_date)
    from money_flow import detect_tide_flips
    flips = detect_tide_flips(sector, prev_sector)
    watch = load_watchlist()
    options = list(sector["sector"]) if not sector.empty else []
    picked = st.multiselect("自選板塊（空白＝全部）", options, default=[item for item in watch if item in options], key="radar_watch")
    if st.button("儲存自選板塊", key="save_watch"):
        save_watchlist(picked)
        st.success("已儲存自選板塊")
    view = sector[sector.sector.isin(picked)] if picked else sector
    st.caption("橫軸近 5 日估算淨額，縱軸相對近 20 日平均的力道，泡泡大小為近 20 日資金規模（億元）。金色虛線標示相對前一交易日的漲潮／退潮翻轉。")
    bubble_chart(view, flips, height=560)
    if view.empty:
        st.info("目前沒有可顯示的板塊。")
        return
    summary = view[["sector", "tide", "quadrant", "buy_count", "net_5d", "momentum", "net_20d", "size_20d"]].copy()
    summary.columns = ["板塊", "潮汐", "狀態", "幾檔在買", "近5日（億元）", "力道（億元）", "近20日淨額（億元）", "規模（億元）"]
    show_table(summary, signed=("近5日（億元）", "力道（億元）", "近20日淨額（億元）"),
               formats={column: "+,.2f" for column in ["近5日（億元）", "力道（億元）", "近20日淨額（億元）"]} | {"規模（億元）": ",.2f"})
    chosen_sector = st.selectbox("查看板塊成份股", list(view.sector), key="radar_detail")
    detail = stocks[stocks.sector == chosen_sector][
        ["code", "name", "market", "net_1d", "foreign_5d", "trust_5d", "dealer_5d", "net_5d", "net_20d", "close"]
    ].copy()
    detail.columns = ["代號", "公司", "市場", "當日（億元）", "外資5日", "投信5日", "自營商5日", "近5日（億元）", "近20日（億元）", "最新收盤價"]
    show_table(detail, signed=("當日（億元）", "外資5日", "投信5日", "自營商5日", "近5日（億元）", "近20日（億元）"),
               formats={column: "%+.2f" for column in ["當日（億元）", "外資5日", "投信5日", "自營商5日", "近5日（億元）", "近20日（億元）"]} | {"最新收盤價": "%.2f"})
    st.caption("「幾檔在買」用來避免單一大型權值股誤導板塊方向。金額皆為估算值。")


def render_rankings():
    st.header("法人籌碼榜單")
    bundle = _bundle_or_stop("theme")
    if not bundle:
        return
    freshness_banner(bundle["freshness"])
    coverage_banner(bundle)
    stocks = bundle["stocks"]
    window = st.radio("觀察期間", ["當日", "近5日", "近20日"], horizontal=True, key="rank_window")
    suffix = {"當日": "1d", "近5日": "5d", "近20日": "20d"}[window]
    threshold = st.number_input("同買／同賣門檻（億元，估算值）", min_value=0.1, max_value=50.0, value=0.5, step=0.1)
    if stocks is None or stocks.empty:
        st.info("個股法人資料不足。")
        return
    cols = {
        "當日": ["code", "name", "sector", "foreign_1d", "trust_1d", "dealer_1d", "net_1d"],
        "近5日": ["code", "name", "sector", "foreign_5d", "trust_5d", "dealer_5d", "net_5d"],
        "近20日": ["code", "name", "sector", "foreign_20d", "trust_20d", "dealer_20d", "net_20d"],
    }[window]
    rename = {
        "code": "代號", "name": "公司", "sector": "板塊",
        f"foreign_{suffix}": "外資", f"trust_{suffix}": "投信", f"dealer_{suffix}": "自營商",
        f"net_{suffix}": "三大法人",
    }
    ranked = stocks[cols].rename(columns=rename)
    compact = ["代號", "公司", "三大法人", "外資", "投信", "自營商"]
    st.subheader(f"{window}買超前 15")
    show_table(ranked.nlargest(15, "三大法人")[compact], signed=("外資", "投信", "自營商", "三大法人"),
               formats={column: "%+.2f" for column in ["外資", "投信", "自營商", "三大法人"]})
    st.subheader(f"{window}賣超前 15")
    show_table(ranked.nsmallest(15, "三大法人")[compact], signed=("外資", "投信", "自營商", "三大法人"),
               formats={column: "%+.2f" for column in ["外資", "投信", "自營商", "三大法人"]})
    joint = joint_rankings(stocks, threshold_yi=float(threshold), window="5d")
    st.subheader("外資與投信同買／同賣（近5日）")
    st.caption("同買")
    show_table(joint["同買"][["code", "name", "foreign_5d", "trust_5d", "net_5d"]].rename(
        columns={"code": "代號", "name": "公司", "foreign_5d": "外資", "trust_5d": "投信", "net_5d": "三大法人"}
    ) if not joint["同買"].empty else joint["同買"], signed=("外資", "投信", "三大法人"))
    st.caption("同賣")
    show_table(joint["同賣"][["code", "name", "foreign_5d", "trust_5d", "net_5d"]].rename(
        columns={"code": "代號", "name": "公司", "foreign_5d": "外資", "trust_5d": "投信", "net_5d": "三大法人"}
    ) if not joint["同賣"].empty else joint["同賣"], signed=("外資", "投信", "三大法人"))
    st.subheader("連買／連賣")
    min_days = st.slider("最少連續交易日", 3, 10, 3, key="streak_days")
    streaks = consecutive_streaks(bundle["daily"], min_days=min_days)
    show_table(streaks.rename(columns={"code": "代號", "name": "公司", "market": "市場", "streak": "連續日數", "direction": "方向", "last_date": "資料日"}))
    st.subheader("買多漲少")
    muted = muted_gain_candidates(stocks, bundle.get("returns"), min_buy_yi=1.0, max_return_pct=2.0)
    if bundle.get("returns") is None or bundle.get("returns").empty:
        st.warning("近5日報酬缺少歷史收盤價，暫不計算買多漲少。")
    else:
        show = muted[["code", "name", "sector", "net_5d", "return_5d"]].rename(
            columns={"code": "代號", "name": "公司", "sector": "板塊", "net_5d": "近5日（億元）", "return_5d": "近5日漲幅%"}
        ) if not muted.empty else muted
        show_table(show, signed=("近5日（億元）", "近5日漲幅%"), formats={"近5日（億元）": "%+.2f", "近5日漲幅%": "%+.2f"})
        st.caption("條件：近5日三大法人估算淨買超 ≥ 1 億，且近5日收盤漲幅 ≤ 2%。報酬用真實收盤價計算。")


@st.cache_data(ttl=1800, show_spinner=False)
def _cached_quadrant(classification: str = "industry"):
    return collect_quadrant_snapshot(classification)


def _quadrant_or_stop(classification: str):
    try:
        with st.spinner("正在抓取最近兩個交易日的上市／上櫃收盤行情…"):
            snapshot = _cached_quadrant(classification)
    except Exception as error:
        st.error(f"價量四象限資料取得失敗：{error}")
        return None
    if snapshot.get("degraded"):
        _cached_quadrant.clear()
    return snapshot


def render_quadrant_panel(default_classification: str = "官方產業"):
    st.markdown(f"**{SCOPE_NOTE}**")
    st.caption("橫軸是各板塊成交金額占上市＋上櫃普通股總成交的比重，相對前一交易日增減幾個百分點。這不是法人買賣超，也不能直接解讀成資金淨流入。")
    classification_label = st.radio(
        "分類方式",
        ["官方產業", "主題子板塊"],
        horizontal=True,
        index=0 if default_classification == "官方產業" else 1,
        key=f"quad_class_{default_classification}",
    )
    classification = "theme" if classification_label == "主題子板塊" else "industry"
    snapshot = _quadrant_or_stop(classification)
    if not snapshot:
        return
    as_of = snapshot.get("as_of") or "無資料"
    prev = snapshot.get("prev_date") or "無資料"
    st.markdown(
        f'<div class="tide-banner"><strong>比較日期</strong>　當日 {as_of}　vs　前日 {prev}<br>'
        f'{snapshot.get("compare_label") or ""}　納入市場：{"＋".join(snapshot.get("markets") or []) or "無"}</div>',
        unsafe_allow_html=True,
    )
    st.caption(snapshot.get("return_note") or "")
    st.caption("目前只提供已核對的「當日 vs 前日」兩日比較；沒有把盤中或不完整行情混進圖裡。")
    for warning in snapshot.get("warnings") or []:
        st.warning(warning)
    frame = snapshot.get("frame")
    if frame is None or frame.empty:
        st.info("兩日行情不足，暫時無法分類四象限。")
        return
    st.caption("四角標示：右上價量齊揚、左上逆勢抗跌、左下資金撤出／修正、右下資金進場／股價未漲。未標名的點可把游標移上去查看。")
    quadrant_chart(frame, height=540)
    show = frame[[
        "sector", "quadrant_code", "quadrant", "share_delta", "share_today", "share_prev",
        "daily_return", "return_basis", "stock_count",
    ]].copy()
    show.columns = [
        "板塊", "象限", "分類", "成交比重增減（百分點）", "當日成交比重（%）", "前日成交比重（%）",
        "當日漲跌幅（%）", "漲跌幅口徑", "成份股數",
    ]
    show_table(
        show,
        signed=("成交比重增減（百分點）", "當日漲跌幅（%）"),
        formats={
            "成交比重增減（百分點）": "%+.2f",
            "當日成交比重（%）": "%.2f",
            "前日成交比重（%）": "%.2f",
            "當日漲跌幅（%）": "%+.2f",
        },
    )
    counts = frame["quadrant"].value_counts()
    st.caption(
        "｜".join(
            f"{name} {int(counts.get(name, 0))}"
            for name in ["價量齊揚", "逆勢抗跌", "資金撤出／修正", "資金進場／股價未漲", "近軸／持平"]
        )
    )


def render_quadrant():
    st.header("價量四象限")
    st.caption("用官方盤後成交金額看板塊熱度變化，並對照當日漲跌。請與法人資金雷達分開閱讀。")
    render_quadrant_panel("官方產業")


def render_themes():
    st.header("題材輪動")
    flow_tab, quad_tab = st.tabs(["法人流向", "價量四象限"])
    with flow_tab:
        st.caption("顏色代表法人淨流入／流出：紅＝流入、綠＝流出。力道只描述近5日相對近20日平均的加速或放緩，不用另一套漲跌顏色。這不是成交熱度代理，也不是投資建議。")
        bundle = _bundle_or_stop("theme")
        if bundle:
            freshness_banner(bundle["freshness"])
            coverage_banner(bundle)
            sector = bundle["sector"]
            if sector is None or sector.empty:
                st.info("主題資料不足。")
            else:
                view = sector[["sector", "tide", "net_5d", "prev_5d", "momentum", "foreign_5d", "trust_5d", "dealer_5d", "buy_count", "stock_count", "top_name"]].copy()
                view.columns = ["主題", "潮汐", "近5日（億元）", "前5日（億元）", "力道（億元）", "外資5日", "投信5日", "自營商5日", "幾檔在買", "成份股數", "最大貢獻"]
                show_table(view, signed=("近5日（億元）", "前5日（億元）", "力道（億元）", "外資5日", "投信5日", "自營商5日"),
                           formats={column: "%+.2f" for column in ["近5日（億元）", "前5日（億元）", "力道（億元）", "外資5日", "投信5日", "自營商5日"]})
                st.caption("法人流向與成交熱度分開呈現。成交比重四象限請切到「價量四象限」分頁，避免把成交熱度誤當成淨流入。")
    with quad_tab:
        render_quadrant_panel("主題子板塊")


def render_podcast_page():
    render_podcasts()


def render_robot_page():
    render_robots()


def render_market():
    st.header("每日行情與法人")
    board, notes = load_quote_board()
    for note in notes:
        st.warning(note)
    if board.empty:
        st.info("行情暫時無法下載。")
        return
    for col, label, value in zip(st.columns(4), ["上漲", "下跌", "平盤", "行情統計家數"],
                                 [(board.Change > 0).sum(), (board.Change < 0).sum(), (board.Change == 0).sum(), len(board)]):
        col.metric(label, int(value))
    left, mid, right = st.columns(3)
    with left:
        st.subheader("漲幅前 8 名")
        show_table(board[board["漲幅%"] > 0].nlargest(8, "漲幅%")[["公司", "ClosingPrice", "漲幅%"]].rename(
            columns={"ClosingPrice": "收盤", "漲幅%": "漲幅%"}), signed=("漲幅%",), formats={"收盤": "%.2f", "漲幅%": "%+.2f"})
    with mid:
        st.subheader("跌幅前 8 名")
        show_table(board[board["漲幅%"] < 0].nsmallest(8, "漲幅%")[["公司", "ClosingPrice", "漲幅%"]].rename(
            columns={"ClosingPrice": "收盤", "漲幅%": "漲幅%"}), signed=("漲幅%",), formats={"收盤": "%.2f", "漲幅%": "%+.2f"})
    with right:
        st.subheader("成交量前 8 名")
        show_table(board.nlargest(8, "成交張數")[["公司", "ClosingPrice", "成交張數"]].rename(
            columns={"ClosingPrice": "收盤", "成交張數": "成交張數"}), formats={"收盤": "%.2f", "成交張數": "%,.0f"})
    stock = st.session_state.get("selected_stock") or ""
    if stock:
        suffix = ".TW"
        try:
            listed = board[(board.Code.astype(str) == stock) & (board["市場"] == "上市")]
            if listed.empty:
                suffix = ".TWO"
        except Exception:
            suffix = ".TW"
        try:
            prices, failed = history([stock + suffix], 500, min_rows=30)
            st.subheader(stock + " 歷史行情")
            if prices.empty:
                st.warning("歷史行情無資料（下載失敗或上市未滿 30 個交易日）：" + ("、".join(failed) if failed else stock))
            else:
                prices = prices.sort_values("date")
                cutoff = prices["date"].max() - pd.Timedelta(days=365)
                recent = prices[prices["date"] >= cutoff]
                chart = (recent if not recent.empty else prices).set_index("date")
                st.caption(f"近一年共 {len(chart)} 個交易日（{chart.index.min().date()}～{chart.index.max().date()}），還原權息收盤價。盤中未完成的當日 K 棒已排除。")
                st.line_chart(chart[["close"]])
                st.bar_chart(chart[["volume"]])
        except Exception as error:
            st.warning(f"歷史行情取得失敗：{error}")
        st.subheader("上市三大法人")
        try:
            frame, day = institutional()
            st.caption("資料日期：" + day)
            matched = frame[frame.iloc[:, 0].astype(str).str.strip() == stock]
            st.dataframe(matched, hide_index=True, use_container_width=True)
            if matched.empty:
                st.info("此代號無上市法人資料")
        except Exception as error:
            st.warning(f"法人資料取得失敗：{error}")


def render_holders():
    st.header("集保大戶")
    stock = st.session_state.get("selected_stock") or ""
    if not stock:
        st.caption("請先在左側選擇個股。")
        return
    try:
        frame = tdcc()
        matched = frame[frame["證券代號"].astype(str).str.strip() == stock]
        st.dataframe(matched, hide_index=True, use_container_width=True)
        for level, label in ((12, "400張級距以上"), (15, "1000張以上級距")):
            grades = pd.to_numeric(matched["持股分級"], errors="coerce")
            values = pd.to_numeric(matched.loc[grades.between(level, 15), "占集保庫存數比例%"], errors="coerce")
            st.metric(label, f"{values.sum():.2f}%" if len(values) else "無資料")
    except Exception as error:
        st.warning(f"集保資料無法解析：{error}")
    st.caption("歷史變化需另存每週快照。")


def render_supply():
    st.header("雲端大廠產品供應鏈")
    st.caption("媒體報導，非原廠確認；AWS客戶關係不等於特定Trainium世代供貨。")
    selected = st.radio("產品平台", list(SUPPLY_CHAINS), horizontal=True, key="supply_theme")
    table = pd.DataFrame([
        {"代號": code, "公司": name, "環節": stage, "證據": "媒體報導", "來源日期": SUPPLY_SOURCES[source][0], "來源": SUPPLY_SOURCES[source][1]}
        for code, name, stage, source in SUPPLY_CHAINS[selected]
    ])
    st.dataframe(table, hide_index=True, use_container_width=True, column_config={"來源": st.column_config.LinkColumn("來源")})


def _csv(label, key):
    uploaded = st.file_uploader(label, type="csv", key=key)
    return pd.read_csv(uploaded, dtype={"stock": str, "broker": str}) if uploaded else None


def render_vcp():
    st.header("VCP 全市場")
    with st.expander("VCP 三年回測｜初步結果", expanded=True):
        st.caption("2023-11-15 起，20 檔人工選股試跑；非全市場，存在選股偏誤。已扣交易成本，VCP 樣本不足。")
        validation = pd.DataFrame(
            [["單純突破", 5, 257, 0.629907, 50.583658, -0.249038], ["單純突破", 10, 257, 2.495773, 57.198444, 0.540741],
             ["單純突破", 20, 257, 8.413159, 64.980545, 3.99365], ["VCP突破", 5, 2, -0.435713, 50, -0.239084],
             ["VCP突破", 10, 2, -1.031407, 50, -1.346763], ["VCP突破", 20, 2, -0.699714, 50, -2.001223],
             ["VCP前期", 5, 7, -2.748743, 0, -2.702461], ["VCP前期", 10, 7, -1.679284, 42.857143, -3.071645],
             ["VCP前期", 20, 7, -2.203317, 57.142857, -3.067454]],
            columns=["策略", "持有交易日", "樣本數", "平均淨報酬%", "勝率%", "超額報酬%"],
        )
        horizon = st.radio("持有期間", [5, 10, 20], index=2, horizontal=True, key="validation_horizon")
        st.dataframe(validation[validation["持有交易日"] == horizon].round(2), hide_index=True)
        st.markdown("[回測執行紀錄與原始資料](https://github.com/shinski0211/taiwan-stock-radar/actions/runs/43701627229)")
    st.write("自動下載上市及上櫃還原權息日線，不需自行準備 CSV。")
    with st.expander("進階：手動上傳 CSV（備用）"):
        uploaded = _csv("日線歷史資料", "vcp_csv")
    seg = st.number_input("每段天數", 5, 60, 25)
    require_rs = st.checkbox("要求相對大盤強度", True)
    universe = st.selectbox("自動下載範圍", ["指定股票", "上市全部普通股", "上櫃全部普通股", "上市及上櫃普通股"], index=3)
    years = st.selectbox("歷史資料期間", ["約一年半（掃描）", "約六年（五年回測含暖機）"])
    codes = st.text_input("指定股票（逗號分隔，上市 .TW／上櫃 .TWO）", "2313.TW,2383.TW") if universe == "指定股票" else ""
    if st.button("下載歷史資料並掃描"):
        try:
            symbols = []
            if universe == "指定股票":
                symbols = [item.strip().upper() for item in codes.split(",") if item.strip()]
            else:
                from data_access import get
                if universe in ["上市全部普通股", "上市及上櫃普通股"]:
                    quotes = get("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
                    symbols.extend(str(code) + ".TW" for code in quotes["Code"] if str(code).isdigit() and len(str(code)) == 4 and not str(code).startswith("0"))
                if universe in ["上櫃全部普通股", "上市及上櫃普通股"]:
                    quotes = get("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes")
                    symbols.extend(str(code) + ".TWO" for code in quotes["SecuritiesCompanyCode"] if str(code).isdigit() and len(str(code)) == 4 and not str(code).startswith("0"))
            symbols = list(dict.fromkeys(symbols + ["^TWII"]))
            with st.spinner("下載歷史行情，請保持頁面開啟"):
                data, failed = history(symbols, 550 if years.startswith("約一年") else 2250)
            st.session_state["history_data"] = data
            st.session_state["history_status"] = (len(symbols), failed)
        except Exception as error:
            st.error(f"自動下載失敗：{error}")
    frame = uploaded
    if frame is None and "history_data" in st.session_state:
        frame = st.session_state["history_data"]
        total, failed = st.session_state["history_status"]
        st.caption(f"成功 {total - len(failed)} / {total} 個代號（含指數）")
        if failed:
            st.warning("缺漏代號：" + ", ".join(failed))
        if frame.empty:
            frame = None
    if frame is not None:
        try:
            st.dataframe(scan(frame, int(seg), require_rs), hide_index=True)
        except Exception as error:
            st.error(str(error))


def render_broker():
    st.header("券商分點")
    st.info(BROKER_SOURCE_NOTE)
    with st.expander("如何取得官方日報", expanded=True):
        for step in DOWNLOAD_STEPS:
            st.write("• " + step)
        st.caption(STORAGE_NOTE + " Streamlit 本機執行時，資料留在這個工作階段；請下載轉換後 CSV 以便下次還原。")
    fallback = st.date_input("官方頁面上的資料日期（檔內沒有日期時使用）", value=pd.to_datetime(latest_session_date()).date())
    uploaded = st.file_uploader("上傳 TWSE／TPEx 原始 CSV 或 ZIP（可多選）", type=["csv", "txt", "zip"], accept_multiple_files=True, key="broker_official")
    converted = st.file_uploader("或上傳先前下載的轉換後 CSV", type="csv", key="broker_converted")
    if st.button("匯入並累積"):
        files = []
        for item in uploaded or []:
            files.append((item.name, item.getvalue()))
        if converted is not None:
            files.append((converted.name, converted.getvalue()))
        try:
            parsed = parse_uploads(files, fallback_date=str(fallback))
            previous = st.session_state.get("broker_frame")
            frame = merge_frames([previous, parsed["frame"]]) if previous is not None else parsed["frame"]
            st.session_state["broker_frame"] = frame
            if parsed["errors"]:
                st.warning("部分檔案未匯入：" + "；".join(parsed["errors"]))
        except BrokerImportError as error:
            st.error(str(error))
    frame = st.session_state.get("broker_frame")
    if frame is None or getattr(frame, "empty", True):
        st.caption("尚未載入分點資料。")
        return
    payload = analyze(frame)
    inv = payload["inventory"]
    cols = st.columns(4)
    cols[0].metric("股票", inv["stock_count"])
    cols[1].metric("交易日", inv["date_count"])
    cols[2].metric("分點", inv["branch_count"])
    cols[3].metric("彙總列", inv["row_count"])
    st.caption("股票：" + "、".join(inv["stocks"]) + "｜日期：" + "、".join(inv["dates"]))
    stock = st.selectbox("股票", inv["stocks"])
    dates = sorted(frame.loc[frame.stock.astype(str) == str(stock), "date"].astype(str).str.slice(0, 10).unique())
    day = st.selectbox("日期", dates, index=len(dates) - 1)
    brokers = sorted(frame.loc[frame.stock.astype(str) == str(stock), "broker"].astype(str).unique())
    broker = st.selectbox("分點", brokers)
    fee = st.number_input("估算單邊手續費率 %", 0.0, 1.0, 0.1425, format="%.4f")
    tax = st.number_input("賣出稅率 %", 0.0, 1.0, 0.3)
    result = analyze(frame, stock=stock, date=day, broker=broker, fee=fee / 100, tax=tax / 100)
    buy = pd.DataFrame(result["ranking"]["buy"])
    sell = pd.DataFrame(result["ranking"]["sell"])
    left, right = st.columns(2)
    with left:
        st.subheader("買超前段")
        if buy.empty:
            st.caption("沒有買超分點")
        else:
            show = buy[["broker", "buy_qty", "sell_qty", "net_qty", "buy_price"]].copy()
            show["買進（張）"] = show["buy_qty"] / 1000
            show["賣出（張）"] = show["sell_qty"] / 1000
            show["買賣超（張）"] = show["net_qty"] / 1000
            st.dataframe(show[["broker", "買進（張）", "賣出（張）", "買賣超（張）", "buy_price"]].rename(columns={"broker": "分點", "buy_price": "買進均價"}), hide_index=True)
    with right:
        st.subheader("賣超前段")
        if sell.empty:
            st.caption("沒有賣超分點")
        else:
            show = sell[["broker", "buy_qty", "sell_qty", "net_qty", "sell_price"]].copy()
            show["買進（張）"] = show["buy_qty"] / 1000
            show["賣出（張）"] = show["sell_qty"] / 1000
            show["買賣超（張）"] = show["net_qty"] / 1000
            st.dataframe(show[["broker", "買進（張）", "賣出（張）", "買賣超（張）", "sell_price"]].rename(columns={"broker": "分點", "sell_price": "賣出均價"}), hide_index=True)
    st.subheader("分點成本推估")
    try:
        st.dataframe(branch(frame, broker, fee / 100, tax / 100), hide_index=True)
    except Exception as error:
        st.error(str(error))
    st.download_button("下載轉換後 CSV", to_csv_bytes(frame), "broker_branches.csv", "text/csv")
    if st.button("清除這個工作階段的分點資料"):
        st.session_state.pop("broker_frame", None)
        st.rerun()
    st.caption("以可觀察期間加權成本推估；未知期初庫存、跨分點、當日成交順序都可能造成誤差。")


def render_profile():
    st.header("主力屬性")
    st.caption("分點包含多位客戶，無法確認公司派、市場派或實際隔日沖。以下為未校準行為指標，不是身分機率。")
    frame = _csv("主力行為歷史 CSV（date,stock,broker,buy_qty,sell_qty）", "profile_csv")
    window = st.selectbox("觀察日曆天數", [30, 60, 90, 180], index=1)
    if frame is not None and st.button("分析主力行為"):
        try:
            result = profiles(frame, window)
            if result.empty:
                st.warning("至少需要15個有分點資料的日期")
            else:
                latest = result.sort_values("date").drop_duplicates(["broker", "stock"], keep="last")
                st.dataframe(latest.sort_values("accumulation_score", ascending=False), hide_index=True)
        except Exception as error:
            st.error(str(error))


def render_backtest():
    st.header("籌碼回測")
    st.caption("訊號公布日後的下一交易日開盤進場，第 N 個交易日收盤出場；包含手續費與交易稅。")
    prices = _csv("回測股價 CSV", "bt_prices")
    brokers = _csv("回測分點 CSV", "bt_brokers")
    holders = _csv("回測大戶 CSV", "bt_holders")
    lots = st.number_input("分點淨買賣超門檻（張）", 1, 100000, 500)
    change = st.number_input("大戶持股變化門檻（百分點）", 0.01, 100.0, 0.5)
    include_vcp = st.checkbox("加入歷史 VCP 突破（價格需含 high,low,volume 張）", False)
    relative = st.checkbox("VCP 要求相對大盤強度（需 TSE 指數）", True)
    lookback = st.number_input("籌碼交叉訊號有效日曆天數", 1, 60, 14)
    if st.button("開始籌碼回測"):
        try:
            if prices is None or (brokers is None and holders is None and not include_vcp):
                st.warning("必須先提供真實歷史股價及至少一種籌碼資料。")
            else:
                signals = chips(brokers, holders, lots, change)
                if brokers is not None and "date" in brokers.columns:
                    signals = pd.concat([signals, profile_signals(brokers, lots)], ignore_index=True)
                if include_vcp:
                    if relative and not prices.stock.eq("TSE").any():
                        raise ValueError("相對強度需要 TSE 指數資料")
                    signals = pd.concat([signals, vcp_events(prices, relative)], ignore_index=True)
                signals = pd.concat([signals, confluence(signals, lookback)], ignore_index=True)
                summary, trades = run(prices, signals)
                if summary.empty:
                    st.warning("沒有足夠可配對的歷史樣本")
                else:
                    st.dataframe(summary.sort_values(["days", "mean"], ascending=[True, False]), hide_index=True)
                    st.download_button("下載逐筆回測結果", trades.to_csv(index=False).encode("utf-8-sig"), "backtest.csv", "text/csv")
        except Exception as error:
            st.error(str(error))


def render_alerts():
    st.header("資金異常通知規則")
    st.caption("這裡只調整門檻並預覽摘要，不會寫回 `config/alert_rules.toml`。程式不會讀取權杖，也不會對外發送訊息。排程請用 `python alerts.py`。")
    rules = load_rules()
    tide_on = st.checkbox("板塊漲潮／退潮翻轉", value=bool((rules.get("tide") or {}).get("enabled", True)))
    joint_on = st.checkbox("外資與投信同買／同賣", value=bool((rules.get("joint") or {}).get("enabled", True)))
    threshold = st.number_input("同買／同賣門檻（億元）", 0.1, 50.0, float((rules.get("joint") or {}).get("threshold_yi", 0.5)))
    streak_on = st.checkbox("連買／連賣", value=bool((rules.get("streak") or {}).get("enabled", True)))
    min_days = st.number_input("連續日數門檻", 2, 15, int((rules.get("streak") or {}).get("min_days", 3)))
    muted_on = st.checkbox("買多漲少", value=bool((rules.get("muted") or {}).get("enabled", True)))
    preview_rules = {
        "tide": {"enabled": tide_on},
        "joint": {"enabled": joint_on, "threshold_yi": float(threshold), "window": "5d"},
        "streak": {"enabled": streak_on, "min_days": int(min_days), "column": "net_shares"},
        "muted": {"enabled": muted_on, "min_buy_yi": 1.0, "max_return_pct": 2.0},
    }
    bundle = _bundle_or_stop("theme")
    if not bundle:
        return
    digest = build_digest(bundle, preview_rules)
    st.subheader("今日摘要預覽")
    st.markdown(digest_markdown(digest))
    st.download_button("下載 JSON 摘要", json.dumps(digest, ensure_ascii=False, indent=2).encode("utf-8"), "tide_digest.json", "application/json")
    st.download_button("下載 Markdown 摘要", digest_markdown(digest).encode("utf-8"), "tide_digest.md", "text/markdown")
    st.code("python alerts.py --format both --output-dir ./out", language="bash")


def render_links():
    st.header("外部研究連結")
    st.caption("這裡只放已確認的公開來源。沒有網址的項目不會虛構連結。")
    st.markdown("- 證交所三大法人：https://www.twse.com.tw/zh/trading/foreign/t86.html")
    st.markdown("- 證交所三大法人買賣金額：https://www.twse.com.tw/zh/trading/foreign/bfi82u.html")
    st.markdown("- 櫃買中心三大法人：https://www.tpex.org.tw/zh-tw/mainboard/trading/major-institutional/detail/day.html")
    st.markdown("- 集保結算所：https://www.tdcc.com.tw/")
    st.info("美股 13F 與機構研究報告放在獨立的私人頁面或 repo `us-stock-radar`。此專案不提供該處網址。")
    st.caption("Tide 潮汐（https://tide-tw.app/）是本次視覺與盤後閱讀節奏的參考，本站分類與數字各自獨立計算。")
