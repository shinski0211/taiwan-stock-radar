import streamlit as st

from data_access import stock_choices
from ui import inject_css
from views import (
    render_alerts,
    render_backtest,
    render_broker,
    render_holders,
    render_home,
    render_links,
    render_market,
    render_podcast_page,
    render_profile,
    render_quadrant,
    render_radar,
    render_rankings,
    render_robot_page,
    render_supply,
    render_themes,
    render_vcp,
)

st.set_page_config(page_title="台股潮汐雷達", layout="wide", initial_sidebar_state="auto", page_icon="🌊")
inject_css()

choices = stock_choices()
st.sidebar.markdown("### 台股潮汐雷達")
st.sidebar.caption("V0.14｜盤後資金流整理｜非即時交易訊號")
if st.sidebar.button("立即重新抓取", use_container_width=True):
    st.cache_data.clear()
    st.rerun()
if not choices:
    st.sidebar.warning("市場名單暫時無法下載")
fallback = {"2313": "華通", "2383": "台光電"}
stock = st.sidebar.selectbox(
    "個股快速瀏覽",
    list(choices) or ["2313", "2383"],
    format_func=lambda code: f"{choices.get(code, fallback.get(code, code))} · {code}",
    index=None,
    placeholder="選擇公司，不必輸入代號",
    key="quick_stock",
)
st.session_state["selected_stock"] = stock or ""

pages = {
    "總覽": [
        st.Page(render_home, title="潮汐日報", url_path="overview", default=True),
        st.Page(render_radar, title="板塊資金雷達與回放", url_path="radar"),
        st.Page(render_quadrant, title="價量四象限", url_path="quadrant"),
        st.Page(render_rankings, title="法人籌碼榜單", url_path="rankings"),
        st.Page(render_themes, title="題材輪動", url_path="themes"),
    ],
    "題材與供應鏈": [
        st.Page(render_robot_page, title="機器人供應鏈", url_path="robots"),
        st.Page(render_supply, title="雲端供應鏈", url_path="supply"),
        st.Page(render_podcast_page, title="Podcast 重點", url_path="podcasts"),
    ],
    "策略與既有分頁": [
        st.Page(render_market, title="每日行情與法人", url_path="market"),
        st.Page(render_holders, title="集保大戶", url_path="holders"),
        st.Page(render_vcp, title="VCP 全市場", url_path="vcp"),
        st.Page(render_broker, title="券商分點", url_path="brokers"),
        st.Page(render_backtest, title="籌碼回測", url_path="backtest"),
        st.Page(render_profile, title="主力屬性", url_path="profile"),
    ],
    "外部報告與通知設定": [
        st.Page(render_alerts, title="資金異常通知規則", url_path="alerts"),
        st.Page(render_links, title="外部研究連結", url_path="links"),
    ],
}

st.navigation(pages, expanded=True).run()
