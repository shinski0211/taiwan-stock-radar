import pandas as pd
import streamlit as st
import yfinance as yf
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
CLOSE_HOUR = 13
CLOSE_MINUTE = 35


def session_incomplete(now=None) -> bool:
    now = now or datetime.now(TAIPEI)
    if now.weekday() >= 5:
        return False
    return (now.hour, now.minute) < (CLOSE_HOUR, CLOSE_MINUTE)


def drop_incomplete_intraday(frame: pd.DataFrame, now=None) -> pd.DataFrame:
    """收盤前去掉當日未完成的 Yahoo 日線，避免半根 K 棒進入掃描或走勢。"""
    if frame is None or frame.empty or "date" not in frame.columns:
        return frame
    now = now or datetime.now(TAIPEI)
    if not session_incomplete(now):
        return frame
    dates = pd.to_datetime(frame["date"]).dt.tz_localize(None).dt.normalize()
    today = pd.Timestamp(now.date())
    return frame.loc[dates < today].copy()


def _clean_ohlc(frame: pd.DataFrame) -> pd.DataFrame:
    cleaned = frame.copy()
    for column in ("Open", "High", "Low", "Close", "Volume"):
        if column in cleaned.columns:
            cleaned[column] = pd.to_numeric(cleaned[column], errors="coerce")
    cleaned = cleaned.dropna(subset=["Close", "High", "Low"])
    cleaned = cleaned[cleaned["Close"] > 0]
    return cleaned


def _download_history(symbols, days=550, min_rows=251, now=None):
    frames = []
    failures = []
    now = now or datetime.now(TAIPEI)
    end = now.date() + timedelta(days=1)
    for i in range(0, len(symbols), 25):
        batch = symbols[i:i + 25]
        try:
            data = yf.download(
                batch,
                start=end - timedelta(days=days),
                end=end,
                auto_adjust=True,
                group_by="ticker",
                threads=4,
                progress=False,
                timeout=20,
            )
        except Exception:
            failures.extend(batch)
            continue
        for ticker in batch:
            try:
                group = data[ticker].copy() if isinstance(data.columns, pd.MultiIndex) else data.copy()
                group = _clean_ohlc(group)
                group = group.rename(columns=str.lower).reset_index()
                group = group.rename(columns={group.columns[0]: "date"})
                group["stock"] = "TSE" if ticker == "^TWII" else ticker.split(".")[0]
                group["volume"] = group["volume"] / 1000
                group = drop_incomplete_intraday(group[["stock", "date", "open", "high", "low", "close", "volume"]], now)
                if len(group) < min_rows:
                    failures.append(ticker)
                    continue
                frames.append(group)
            except Exception:
                failures.append(ticker)
    history_frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if not history_frame.empty and "TSE" in set(history_frame["stock"]):
        history_frame = history_frame.dropna(subset=["close", "high", "low"])
    return history_frame, failures


@st.cache_data(ttl=86400, show_spinner=False)
def _history_closed(symbols, days=550, min_rows=251):
    return _download_history(tuple(symbols), days, min_rows)


@st.cache_data(ttl=180, show_spinner=False)
def _history_intraday(symbols, days=550, min_rows=251):
    return _download_history(tuple(symbols), days, min_rows)


def history(symbols, days=550, min_rows=251):
    symbols = list(symbols)
    if session_incomplete():
        return _history_intraday(tuple(symbols), days, min_rows)
    return _history_closed(tuple(symbols), days, min_rows)
