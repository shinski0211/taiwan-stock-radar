"""Streamlit stock panel. Never substitute the TDCC remainder for free float."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from float_metrics import concentration, metrics, parse_date, verified_row, whole

QUOTE_SOURCES = [
    ("上市", "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
     "Code", "ClosingPrice", "TradeVolume"),
    ("上櫃", "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
     "SecuritiesCompanyCode", "Close", "TradingShares"),
]
COMPANY = {
    "上市": "https://openapi.twse.com.tw/v1/opendata/t187ap03_L",
    "上櫃": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O",
}
REQUIRED = {"stock", "date", "issued_shares", "free_float_shares",
            "effective_date", "observed_date", "source_url"}
TDCC_URL = "https://www.tdcc.com.tw/portal/zh/smWeb/qryStock"

def _row(df, field, stock):
    if field not in df:
        return None
    selected = df.loc[df[field].astype(str).str.strip().eq(stock)]
    return selected.iloc[0] if len(selected)==1 else None

def _quote(get, stock):
    matches=[]
    for name, url, field, p, v in QUOTE_SOURCES:
        try:
            r = _row(get(url), field, stock)
            if r is not None:
                matches.append((name, parse_date(r["Date"]), r[p], r[v], whole(r.get("Capitals"))))
        except (KeyError, ValueError, OSError):
            continue
    return matches[0] if len(matches)==1 else None

def _issued(get, market, stock, day, quote_issued):
    field, date_field, issued_field = (
        ("公司代號", "出表日期", "已發行普通股數或TDR原股發行股數") if market == "上市"
        else ("SecuritiesCompanyCode", "Date", "IssueShares")
    )
    r = _row(get(COMPANY[market]), field, stock)
    if r is None or parse_date(r[date_field]) != day:
        return None
    listed = whole(r[issued_field])
    if market == "上櫃" and (quote_issued is None or quote_issued != listed):
        raise ValueError("上櫃行情與公司基本資料的發行股數不一致，暫不計算自由流通指標")
    return listed

def _institutional(get, recent_twse, market, stock, day):
    if market == "上市":
        df, report_day = recent_twse()
        r = _row(df, "證券代號", stock)
        return None if r is None or parse_date(report_day) != day else r.get("三大法人買賣超股數")
    df = get("https://www.tpex.org.tw/openapi/v1/tpex_3insti_daily_trading")
    r = _row(df, "SecuritiesCompanyCode", stock)
    return None if r is None or parse_date(r["Date"]) != day else r.get("TotalDifference")

def render(stock, custody, get, recent_twse):
    st.subheader("自由流通籌碼")
    if not stock:
        st.caption("先從上方選一家公司。")
        return
    if not custody.empty:
        try:
            day, pct = concentration(custody.to_dict("records"))
            st.metric("逾 400 張級距持股占集保庫存", f"{pct:.2f}%")
            st.caption(f"集保統計日：{day}。這是籌碼集中度，不是自由流通比率。")
        except (KeyError, ValueError):
            st.caption("集保級距資料不完整，暫不顯示集中度。")
    else:
        st.caption("目前無此股票的集保級距資料。")

    registry = Path(__file__).with_name("verified_free_float.csv")
    with st.expander("自由流通股資料來源"):
        st.caption("需有當時已公開、且與交易日股數基準一致的自由流通股資料；沒有就留白，不用大戶持股反推。")
        upload = st.file_uploader("選用：已核對的自由流通股 CSV", type=["csv"], key="verified_float_float_csv")
        st.code("stock,date,issued_shares,free_float_shares,effective_date,observed_date,source_url", language=None)
    if upload is None and not registry.exists():
        st.info("尚無可查證的自由流通股數；自由流通市值、換手率及法人買賣超占比暫不顯示。")
        return
    try:
        df = pd.read_csv(upload if upload is not None else registry, dtype=str, encoding="utf-8-sig")
        if not REQUIRED <= set(df.columns):
            raise ValueError("自由流通股 CSV 欄位不完整")
        q = _quote(get, stock)
        if q is None:
            raise ValueError("缺少可對齊的同日官方行情")
        market, day, close, volume, quote_issued = q
        pool = df.loc[df.stock.str.strip().eq(stock)].copy()
        pool = pool.loc[pool.date.map(parse_date).eq(day)]
        if len(pool) != 1:
            raise ValueError("自由流通股 CSV 必須有一筆符合交易日的資料")
        row = pool.iloc[0]
        issued = _issued(get, market, stock, day, quote_issued)
        if issued is None:
            raise ValueError("缺少同日官方已發行股數，無法檢查分割前後的計算基準")
        free, _ = verified_row(row, stock, day, datetime.now(ZoneInfo("Asia/Taipei")).date(), issued)
        try:
            net = _institutional(get, recent_twse, market, stock, day)
        except (KeyError, ValueError, OSError):
            net = None
        result = metrics(close, volume, net, free)
    except (KeyError, ValueError, OSError) as e:
        st.info(str(e))
        return
    a, b, c = st.columns(3)
    a.metric("自由流通市值", f"NT$ {result['float_cap']/100_000_000:,.2f} 億")
    b.metric("自由流通股換手率", f"{result['turnover_pct']:.2f}%")
    c.metric("法人買賣超／流通股", "無同日資料" if result["net_pct"] is None else f"{result['net_pct']:+.2f}%")
    st.caption(f"交易日：{day}｜自由流通股：{free:,} 股｜來源公開日：{row['observed_date']}")
    st.link_button("查閱自由流通股來源", str(row["source_url"]).strip())
