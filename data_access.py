"""公開行情、法人與集保下載。失敗時回傳空表，由畫面顯示中文狀態。"""

import io
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

HEADERS = {"User-Agent": "Mozilla/5.0 (taiwan-stock-radar local preview)"}


@st.cache_data(ttl=300)
def get(url):
    response = requests.get(url, headers=HEADERS, timeout=40)
    response.raise_for_status()
    return pd.DataFrame(response.json())


@st.cache_data(ttl=300)
def institutional():
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    for offset in range(10):
        day = today - timedelta(days=offset)
        if day.weekday() > 4:
            continue
        response = requests.get(
            "https://www.twse.com.tw/rwd/zh/fund/T86",
            params={"date": day.strftime("%Y%m%d"), "selectType": "ALLBUT0999", "response": "json"},
            headers=HEADERS,
            timeout=25,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("data") and payload.get("fields"):
            return pd.DataFrame(payload["data"], columns=payload["fields"]), day.isoformat()
    raise ValueError("最近十日無法人資料")


def load(url):
    try:
        return get(url)
    except Exception as error:
        st.warning(f"資料取得失敗：{error}")
        return pd.DataFrame()


@st.cache_data(ttl=3600)
def stock_choices():
    options = {}
    sources = [
        ("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", "Code", "Name"),
        ("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", "SecuritiesCompanyCode", "CompanyName"),
    ]
    for url, code_column, name_column in sources:
        try:
            quotes = get(url)
        except Exception:
            continue
        for _, row in quotes.iterrows():
            code = str(row[code_column]).strip()
            if len(code) == 4 and code.isdigit():
                options[code] = str(row.get(name_column, code))
    return options


@st.cache_data(ttl=300)
def tdcc():
    response = requests.get(
        "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5",
        headers=HEADERS,
        timeout=40,
    )
    response.raise_for_status()
    frame = pd.read_csv(io.BytesIO(response.content), encoding="utf-8-sig", dtype=str)
    if "證券代號" in frame.columns:
        frame["證券代號"] = frame["證券代號"].astype(str).str.strip()
    return frame


def load_quote_board():
    """回傳上市＋上櫃有效普通股行情。缺漏市場會留下警告字串。"""
    frames, notes = [], []
    sources = [
        ("上市", "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", {}),
        (
            "上櫃",
            "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
            {
                "SecuritiesCompanyCode": "Code",
                "CompanyName": "Name",
                "Close": "ClosingPrice",
                "TradingShares": "TradeVolume",
            },
        ),
    ]
    for market, url, rename in sources:
        part = load(url).rename(columns=rename)
        if part.empty or not {"Code", "Name", "ClosingPrice", "Change", "TradeVolume"}.issubset(part.columns):
            notes.append(f"{market}行情缺漏，以下統計不含該市場")
            continue
        part = part.copy()
        part["市場"] = market
        part["Code"] = part["Code"].astype(str).str.strip()
        frames.append(part)
    if not frames:
        return pd.DataFrame(), notes
    quotes = pd.concat(frames, ignore_index=True)
    quotes = quotes[quotes.Code.astype(str).str.fullmatch(r"[1-9][0-9]{3}")].copy()
    for column in ["ClosingPrice", "Change", "TradeVolume"]:
        quotes[column] = pd.to_numeric(quotes[column].astype(str).str.replace(",", "", regex=False), errors="coerce")
    quotes = quotes.dropna(subset=["ClosingPrice", "Change", "TradeVolume"])
    quotes = quotes[quotes.ClosingPrice - quotes.Change > 0].copy()
    quotes["漲幅%"] = 100 * quotes.Change / (quotes.ClosingPrice - quotes.Change)
    quotes["成交張數"] = quotes.TradeVolume / 1000
    quotes["公司"] = quotes.Name + " " + quotes.Code.astype(str)
    return quotes, notes
