"""潮汐資金流彙整：法人分項、漲退潮、連買連賣、同買同賣與板塊廣度。

金額預設為估算值：買賣超股數 × 最新收盤價，單位億元。
官方上市／上櫃三大法人買賣金額另以 BFI82U 與櫃買彙總呈現，不與估算值混用。
"""
from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from cache_paths import cache_file, read_pickle, write_pickle
from sector_flow import (
    collect_raw_bundle,
    coverage_warnings,
    fetch_industry_mapping,
    is_ordinary_stock,
    mapping_coverage,
    _num,
)
from themes import CODE_TO_THEME, theme_label, validate_themes

HEADERS = {"User-Agent": "Mozilla/5.0 (taiwan-stock-radar local preview)"}
TWSE_BFI82U = "https://www.twse.com.tw/rwd/zh/fund/BFI82U"
TPEX_SUMMARY = "https://www.tpex.org.tw/www/zh-tw/insti/summary"
TWSE_MI_INDEX = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
TPEX_QUOTES = "https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes"
YI = 1e8


def _safe_num(value) -> float:
    number = _num(value)
    return 0.0 if number != number else float(number)


def taipei_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Taipei"))


def expected_session_date(now: datetime | None = None) -> date:
    """盤後資料通常在交易日傍晚後才齊。18:30 前不把當天當成已公布。"""
    now = now or taipei_now()
    day = now.date()
    if now.hour < 18 or (now.hour == 18 and now.minute < 30):
        day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def freshness_report(data_date: str | None, now: datetime | None = None) -> dict:
    now = now or taipei_now()
    expected = expected_session_date(now)
    parsed = None
    if data_date:
        try:
            parsed = date.fromisoformat(str(data_date)[:10])
        except ValueError:
            parsed = None
    delayed = parsed is None or parsed < expected
    stale_vs_today = parsed is None or parsed < now.date()
    if parsed is None:
        label = "尚無可用交易日資料"
        level = "error"
    elif delayed:
        label = f"資料日期 {parsed.isoformat()}，落後預期交易日 {expected.isoformat()}，請勿當成今日盤後結果"
        level = "warning"
    elif stale_vs_today:
        label = f"最新完整資料為 {parsed.isoformat()}（非今日 {now.date().isoformat()}）。盤後資料尚未更新或今日非交易日"
        level = "info"
    else:
        label = f"資料日期 {parsed.isoformat()}，與今日交易日一致"
        level = "ok"
    return {
        "data_date": parsed.isoformat() if parsed else None,
        "expected_date": expected.isoformat(),
        "today": now.date().isoformat(),
        "delayed": delayed,
        "stale_vs_today": stale_vs_today,
        "label": label,
        "level": level,
        "estimate_note": "個股與板塊金額為估算值：三大法人買賣超股數 × 最新收盤價，不是逐日成交金額，也不是官方公布的分項金額。",
    }


def _get_json(url, params=None, referer=None):
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    timeout = 45 if "tpex.org.tw" in url else 30
    cap = os.environ.get("RADAR_HTTP_TIMEOUT")
    if cap:
        try:
            timeout = min(timeout, float(cap))
        except ValueError:
            pass
    response = requests.get(url, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.json()


def fetch_official_totals(day: date) -> dict:
    """官方三大法人買賣金額（元）。失敗時該市場為 None。"""
    result = {"date": day.isoformat(), "twse": None, "tpex": None, "warnings": []}
    try:
        payload = _get_json(
            TWSE_BFI82U,
            {"response": "json", "type": "day", "dayDate": day.strftime("%Y%m%d")},
            "https://www.twse.com.tw/",
        )
        rows = {str(row[0]).strip(): row for row in payload.get("data") or [] if row}
        if payload.get("stat") == "OK" and rows:
            dealer = _safe_num(rows.get("自營商(自行買賣)", [None, None, None, 0])[3]) + _safe_num(
                rows.get("自營商(避險)", [None, None, None, 0])[3]
            )
            result["twse"] = {
                "foreign_net": int(_safe_num(rows.get("外資及陸資(不含外資自營商)", [None, None, None, 0])[3])),
                "trust_net": int(_safe_num(rows.get("投信", [None, None, None, 0])[3])),
                "dealer_net": int(dealer),
                "total_net": int(_safe_num(rows.get("合計", [None, None, None, 0])[3])),
                "source": "TWSE BFI82U 官方金額",
            }
        else:
            result["warnings"].append("上市官方三大法人金額尚未取得")
    except Exception as exc:  # noqa: BLE001
        result["warnings"].append(f"上市官方三大法人金額取得失敗：{exc}")
    try:
        payload = _get_json(
            TPEX_SUMMARY,
            {"date": day.strftime("%Y/%m/%d"), "response": "json", "type": "Daily"},
            "https://www.tpex.org.tw/",
        )
        tables = payload.get("tables") or []
        data = tables[0].get("data") if tables else []
        rows = {str(row[0]).strip().replace("　", "").replace(" ", ""): row for row in data or [] if row}
        if rows:
            def pick(*names):
                for name in names:
                    row = rows.get(name)
                    if row:
                        return int(_safe_num(row[3]))
                return 0

            result["tpex"] = {
                "foreign_net": pick("外資及陸資合計", "外資及陸資(不含自營商)"),
                "trust_net": pick("投信"),
                "dealer_net": pick("自營商合計"),
                "total_net": pick("三大法人合計*"),
                "source": "TPEx insti/summary 官方金額",
            }
        else:
            result["warnings"].append("上櫃官方三大法人金額尚未取得")
    except Exception as exc:  # noqa: BLE001
        result["warnings"].append(f"上櫃官方三大法人金額取得失敗：{exc}")
    combined = {"foreign_net": 0, "trust_net": 0, "dealer_net": 0, "total_net": 0, "markets": []}
    for market in ("twse", "tpex"):
        part = result[market]
        if not part:
            continue
        combined["markets"].append(market)
        for key in ("foreign_net", "trust_net", "dealer_net", "total_net"):
            combined[key] += part[key]
    result["combined"] = combined if combined["markets"] else None
    return result


def fetch_close_map(day: date) -> tuple[dict, list]:
    """回傳 {(code, market): close}。失敗不補假價格。"""
    closes, warnings = {}, []
    try:
        payload = _get_json(
            TWSE_MI_INDEX,
            {"date": day.strftime("%Y%m%d"), "type": "ALLBUT0999", "response": "json"},
            "https://www.twse.com.tw/",
        )
        found = False
        for table in payload.get("tables") or []:
            fields = table.get("fields") or []
            if "證券代號" not in fields or "收盤價" not in fields:
                continue
            code_i, close_i = fields.index("證券代號"), fields.index("收盤價")
            for row in table.get("data") or []:
                code = str(row[code_i]).strip()
                close = _num(row[close_i])
                if is_ordinary_stock(code) and close == close and close > 0:
                    closes[(code, "上市")] = float(close)
                    found = True
        if not found:
            warnings.append(f"上市 {day.isoformat()} 收盤價無有效資料")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"上市 {day.isoformat()} 收盤價取得失敗：{exc}")
    try:
        payload = _get_json(
            TPEX_QUOTES,
            {"date": day.strftime("%Y/%m/%d"), "response": "json"},
            "https://www.tpex.org.tw/",
        )
        tables = payload.get("tables") or []
        rows = tables[0].get("data") if tables else []
        found = False
        for row in rows or []:
            code = str(row[0]).strip()
            close = _num(row[2]) if len(row) > 2 else float("nan")
            if is_ordinary_stock(code) and close == close and close > 0:
                closes[(code, "上櫃")] = float(close)
                found = True
        if not found:
            warnings.append(f"上櫃 {day.isoformat()} 收盤價無有效資料")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"上櫃 {day.isoformat()} 收盤價取得失敗：{exc}")
    return closes, warnings


def attach_groups(daily: pd.DataFrame, mapping: pd.DataFrame, classification: str = "theme") -> pd.DataFrame:
    if daily is None or daily.empty or mapping is None or mapping.empty:
        return pd.DataFrame()
    merged = daily.merge(mapping, on=["code", "market"], how="left", indicator="_mapped")
    merged = merged[merged["_mapped"] == "both"].drop(columns="_mapped")
    merged["industry"] = merged["sector"]
    if classification == "theme":
        merged["group"] = [theme_label(code, industry) for code, industry in zip(merged["code"], merged["industry"])]
    else:
        merged["group"] = merged["industry"]
    return merged


def estimate_amounts(frame: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty or prices is None or prices.empty:
        return pd.DataFrame()
    merged = frame.merge(prices, on=["code", "market"], how="left")
    merged = merged.dropna(subset=["close"])
    if merged.empty:
        return merged
    for src, dest in (
        ("net_shares", "amount"),
        ("foreign_shares", "foreign_amount"),
        ("trust_shares", "trust_amount"),
        ("dealer_shares", "dealer_amount"),
    ):
        if src not in merged.columns:
            merged[src] = 0.0
        merged[src] = pd.to_numeric(merged[src], errors="coerce").fillna(0.0)
        merged[dest] = merged[src] * merged["close"] / YI
    return merged


def _window_dates(dates: list[str], as_of: str | None, length: int) -> list[str]:
    usable = [day for day in dates if as_of is None or day <= as_of]
    return usable[-length:]


def sector_snapshot(daily: pd.DataFrame, mapping: pd.DataFrame, prices: pd.DataFrame,
                    classification: str = "theme", as_of: str | None = None):
    """單一回放時點的板塊泡泡資料。"""
    empty = pd.DataFrame(columns=[
        "sector", "net_5d", "prev_5d", "momentum", "avg20", "net_20d", "size_20d",
        "stock_count", "buy_count", "top_code", "top_name", "top_net_5d",
        "foreign_5d", "trust_5d", "dealer_5d", "quadrant", "direction", "tide",
    ])
    grouped = attach_groups(daily, mapping, classification)
    valued = estimate_amounts(grouped, prices)
    if valued.empty:
        return empty, empty, {"dates": []}
    dates = sorted(valued["date"].unique())
    as_of = as_of or dates[-1]
    recent = _window_dates(dates, as_of, 5)
    previous = _window_dates([day for day in dates if day < (recent[0] if recent else as_of)], None, 5)
    last20 = _window_dates(dates, as_of, 20)
    if not recent:
        return empty, empty, {"dates": dates, "as_of": as_of}

    def agg(window, keys, column="amount"):
        part = valued[valued["date"].isin(window)]
        if part.empty:
            return pd.DataFrame(columns=keys + [column])
        return part.groupby(keys, as_index=False)[column].sum()

    stock_keys = ["code", "market", "group", "industry", "name"]
    latest_names = (
        valued.sort_values("date").drop_duplicates(["code", "market"], keep="last")
        [["code", "market", "name", "close"]]
    )
    stocks = agg(recent, ["code", "market", "group"]).rename(columns={"amount": "net_5d"})
    stocks = stocks.merge(agg(last20, ["code", "market", "group"]).rename(columns={"amount": "net_20d"}),
                          on=["code", "market", "group"], how="left")
    for src, dest in (("foreign_amount", "foreign_5d"), ("trust_amount", "trust_5d"), ("dealer_amount", "dealer_5d")):
        stocks = stocks.merge(agg(recent, ["code", "market", "group"], src).rename(columns={src: dest}),
                              on=["code", "market", "group"], how="left")
        stocks = stocks.merge(agg(last20, ["code", "market", "group"], src).rename(columns={src: dest.replace("_5d", "_20d")}),
                              on=["code", "market", "group"], how="left")
    day_part = valued[valued["date"] == as_of][["code", "market", "amount", "foreign_amount", "trust_amount", "dealer_amount"]]
    stocks = stocks.merge(
        day_part.rename(columns={
            "amount": "net_1d", "foreign_amount": "foreign_1d",
            "trust_amount": "trust_1d", "dealer_amount": "dealer_1d",
        }),
        on=["code", "market"], how="left",
    )
    stocks = stocks.merge(latest_names, on=["code", "market"], how="left")
    stocks = stocks.rename(columns={"group": "sector"})
    fill_cols = [c for c in stocks.columns if c.endswith(("_5d", "_20d", "_1d"))]
    stocks[fill_cols] = stocks[fill_cols].fillna(0.0)
    stocks = stocks.sort_values("net_5d", ascending=False).reset_index(drop=True)

    sector = agg(recent, ["group"]).rename(columns={"amount": "net_5d"})
    sector = sector.merge(agg(previous, ["group"]).rename(columns={"amount": "prev_5d"}), on="group", how="left")
    sector = sector.merge(agg(last20, ["group"]).rename(columns={"amount": "net_20d"}), on="group", how="left")
    for src, dest in (("foreign_amount", "foreign_5d"), ("trust_amount", "trust_5d"), ("dealer_amount", "dealer_5d")):
        sector = sector.merge(agg(recent, ["group"], src).rename(columns={src: dest}), on="group", how="left")
        sector = sector.merge(agg(last20, ["group"], src).rename(columns={src: dest.replace("_5d", "_20d")}), on="group", how="left")
    daily_sector = valued[valued["date"].isin(last20)].groupby(["date", "group"], as_index=False)["amount"].sum()
    size = (
        daily_sector.assign(abs_amount=daily_sector["amount"].abs())
        .groupby("group", as_index=False)["abs_amount"].sum()
        .rename(columns={"abs_amount": "size_20d"})
    )
    sector = sector.merge(size, on="group", how="left")
    counts = valued.drop_duplicates(["code", "market"]).groupby("group", as_index=False).size().rename(columns={"size": "stock_count"})
    sector = sector.merge(counts, on="group", how="left")
    buy_count = (
        stocks.assign(bought=stocks["net_5d"] > 0)
        .groupby("sector", as_index=False)["bought"].sum()
        .rename(columns={"sector": "group", "bought": "buy_count"})
    )
    sector = sector.merge(buy_count, on="group", how="left")
    top = stocks.sort_values("net_5d", ascending=False).drop_duplicates("sector")
    sector = sector.merge(
        top[["sector", "code", "name", "net_5d"]].rename(
            columns={"sector": "group", "code": "top_code", "name": "top_name", "net_5d": "top_net_5d"}
        ),
        on="group", how="left",
    )
    for column in ["prev_5d", "net_20d", "size_20d", "foreign_5d", "trust_5d", "dealer_5d",
                   "foreign_20d", "trust_20d", "dealer_20d", "buy_count"]:
        if column not in sector.columns:
            sector[column] = 0.0
        sector[column] = sector[column].fillna(0.0)
    sector["avg20"] = sector["net_20d"] / 20.0 * 5.0
    # 縱軸：近5日相對「把近20日平均換算成5日」的偏離，呼應 Tide 的力道定義。
    sector["momentum"] = sector["net_5d"] - sector["avg20"]
    sector["quadrant"] = [quadrant_label(x, y) for x, y in zip(sector["net_5d"], sector["momentum"])]
    sector["direction"] = sector["net_5d"].apply(lambda v: "流入" if v > 0 else ("流出" if v < 0 else "平衡"))
    sector["tide"] = [tide_label(x, y) for x, y in zip(sector["net_5d"], sector["momentum"])]
    sector = sector.rename(columns={"group": "sector"}).sort_values("net_5d", ascending=False).reset_index(drop=True)
    meta = {"dates": dates, "as_of": as_of, "recent": recent, "previous": previous, "last20": last20}
    return sector, stocks, meta


def quadrant_label(net_5d: float, momentum: float) -> str:
    if net_5d > 0:
        return "流入加速" if momentum >= 0 else "流入放緩"
    if net_5d < 0:
        return "流出放緩" if momentum >= 0 else "流出加速"
    return "資金平衡"


def tide_label(net_5d: float, momentum: float) -> str:
    if net_5d > 0 and momentum >= 0:
        return "漲潮"
    if net_5d < 0 and momentum < 0:
        return "退潮"
    return "輪動／觀望"


def detect_tide_flips(current: pd.DataFrame, previous: pd.DataFrame) -> pd.DataFrame:
    """比較兩個回放時點：5 日淨額由負轉正為漲潮翻轉，由正轉負為退潮翻轉。"""
    columns = ["sector", "flip", "prev_net_5d", "net_5d", "momentum"]
    if current is None or previous is None or current.empty or previous.empty:
        return pd.DataFrame(columns=columns)
    left = current[["sector", "net_5d", "momentum"]].copy()
    right = previous[["sector", "net_5d"]].rename(columns={"net_5d": "prev_net_5d"})
    merged = left.merge(right, on="sector", how="inner")
    rows = []
    for row in merged.itertuples(index=False):
        if row.prev_net_5d <= 0 < row.net_5d:
            flip = "漲潮"
        elif row.prev_net_5d >= 0 > row.net_5d:
            flip = "退潮"
        else:
            continue
        rows.append({
            "sector": row.sector,
            "flip": flip,
            "prev_net_5d": float(row.prev_net_5d),
            "net_5d": float(row.net_5d),
            "momentum": float(row.momentum),
        })
    return pd.DataFrame(rows, columns=columns).sort_values(["flip", "net_5d"], ascending=[True, False]).reset_index(drop=True)


def consecutive_streaks(daily: pd.DataFrame, column: str = "net_shares", min_days: int = 3) -> pd.DataFrame:
    """由最新交易日往回計算連買／連賣天數。缺日會中斷。"""
    empty = pd.DataFrame(columns=["code", "market", "name", "streak", "direction", "last_date"])
    if daily is None or daily.empty or column not in daily.columns:
        return empty
    frame = daily.copy()
    frame[column] = pd.to_numeric(frame[column], errors="coerce")
    dates = sorted(frame["date"].unique())
    rows = []
    for (code, market), group in frame.groupby(["code", "market"]):
        series = group.drop_duplicates("date").set_index("date")[column]
        streak = 0
        direction = None
        last_date = dates[-1]
        for day in reversed(dates):
            if day not in series.index or pd.isna(series.loc[day]) or series.loc[day] == 0:
                break
            sign = "連買" if series.loc[day] > 0 else "連賣"
            if direction is None:
                direction = sign
            if sign != direction:
                break
            streak += 1
        if streak >= min_days and direction:
            name = str(group.sort_values("date")["name"].iloc[-1]) if "name" in group.columns else ""
            rows.append({
                "code": code, "market": market, "name": name,
                "streak": streak, "direction": direction, "last_date": last_date,
            })
    if not rows:
        return empty
    return pd.DataFrame(rows).sort_values(["direction", "streak"], ascending=[True, False]).reset_index(drop=True)


def joint_rankings(stocks: pd.DataFrame, threshold_yi: float = 0.5, window: str = "5d") -> dict:
    """外資與投信同買／同賣。金額為估算值。"""
    foreign = f"foreign_{window}"
    trust = f"trust_{window}"
    empty = pd.DataFrame()
    if stocks is None or stocks.empty or foreign not in stocks.columns or trust not in stocks.columns:
        return {"同買": empty, "同賣": empty}
    buy = stocks[(stocks[foreign] >= threshold_yi) & (stocks[trust] >= threshold_yi)].copy()
    sell = stocks[(stocks[foreign] <= -threshold_yi) & (stocks[trust] <= -threshold_yi)].copy()
    buy["joint"] = buy[foreign] + buy[trust]
    sell["joint"] = sell[foreign] + sell[trust]
    return {
        "同買": buy.sort_values("joint", ascending=False).reset_index(drop=True),
        "同賣": sell.sort_values("joint", ascending=True).reset_index(drop=True),
    }


def muted_gain_candidates(stocks: pd.DataFrame, returns: pd.DataFrame,
                          min_buy_yi: float = 1.0, max_return_pct: float = 2.0) -> pd.DataFrame:
    """買多漲少：近5日法人估算買超高，但近5日漲幅偏低。缺報酬則不列入。"""
    empty = pd.DataFrame()
    if stocks is None or stocks.empty or returns is None or returns.empty:
        return empty
    merged = stocks.merge(returns, on=["code", "market"], how="inner")
    picked = merged[(merged["net_5d"] >= min_buy_yi) & (merged["return_5d"] <= max_return_pct)].copy()
    return picked.sort_values(["net_5d", "return_5d"], ascending=[False, True]).reset_index(drop=True)


def five_day_returns(latest_prices: pd.DataFrame, past_closes: dict, past_date: str | None) -> pd.DataFrame:
    rows = []
    if latest_prices is None or latest_prices.empty or not past_closes:
        return pd.DataFrame(columns=["code", "market", "return_5d", "past_date"])
    for row in latest_prices.itertuples(index=False):
        past = past_closes.get((row.code, row.market))
        if past and past > 0 and row.close > 0:
            rows.append({
                "code": row.code,
                "market": row.market,
                "return_5d": (float(row.close) / float(past) - 1.0) * 100.0,
                "past_date": past_date,
            })
    return pd.DataFrame(rows)


def theme_uniqueness_ok() -> bool:
    return not validate_themes()


CACHE_NAME = "tide_bundle.pkl"
CACHE_TTL_SECONDS = 1800


def _cache_path():
    return cache_file(CACHE_NAME)


def _bundle_cache_key(classification: str, target_days: int) -> str:
    return f"{classification}:{int(target_days)}"


def _read_bundle_cache(classification: str, target_days: int):
    payload = read_pickle(CACHE_NAME)
    if not payload:
        return None
    if time.time() - payload.get("saved_at", 0) > CACHE_TTL_SECONDS:
        return None
    bundles = payload.get("bundles") or {}
    bundle = bundles.get(_bundle_cache_key(classification, target_days))
    if bundle is None and payload.get("classification") == classification and payload.get("target_days") == target_days:
        bundle = payload.get("bundle")
    if not bundle or bundle.get("degraded"):
        return None
    return bundle


def _write_bundle_cache(bundle: dict, classification: str, target_days: int):
    if bundle.get("degraded"):
        return
    bundles = {}
    payload = read_pickle(CACHE_NAME) or {}
    if time.time() - payload.get("saved_at", 0) <= CACHE_TTL_SECONDS:
        bundles = dict(payload.get("bundles") or {})
        old = payload.get("bundle")
        if old and payload.get("classification") and payload.get("target_days"):
            bundles.setdefault(_bundle_cache_key(payload["classification"], payload["target_days"]), old)
    bundles[_bundle_cache_key(classification, target_days)] = bundle
    write_pickle(CACHE_NAME, {
        "saved_at": time.time(),
        "classification": classification,
        "target_days": target_days,
        "bundle": bundle,
        "bundles": bundles,
    })


def collect_tide_bundle(target_days: int = 25, classification: str = "theme", today: date | None = None) -> dict:
    """抓取並彙整潮汐所需資料。任何來源失敗都寫入 warnings，不捏造數字。"""
    cached = _read_bundle_cache(classification, target_days)
    if cached is not None:
        return cached
    daily, mapping, prices, warnings, markets, price_dates = collect_raw_bundle(target_days, today)
    if mapping is None or mapping.empty:
        mapping, map_warnings = fetch_industry_mapping()
        warnings.extend(map_warnings)
    coverage = mapping_coverage(daily, mapping)
    for warning in coverage_warnings(coverage):
        if warning not in warnings:
            warnings.append(warning)
    dates = sorted(daily["date"].unique()) if daily is not None and not daily.empty else []
    as_of = dates[-1] if dates else None
    sector, stocks, snap_meta = sector_snapshot(daily, mapping, prices, classification, as_of)
    prev_as_of = dates[-2] if len(dates) >= 2 else None
    prev_sector, _, _ = sector_snapshot(daily, mapping, prices, classification, prev_as_of) if prev_as_of else (pd.DataFrame(), pd.DataFrame(), {})
    flips = detect_tide_flips(sector, prev_sector)
    official = fetch_official_totals(date.fromisoformat(as_of)) if as_of else {"warnings": ["無交易日可查官方金額"], "combined": None}
    warnings.extend(official.get("warnings") or [])
    past_date = dates[-6] if len(dates) >= 6 else None
    returns = pd.DataFrame()
    if past_date:
        past_closes, close_warnings = fetch_close_map(date.fromisoformat(past_date))
        warnings.extend(close_warnings)
        returns = five_day_returns(prices, past_closes, past_date)
    freshness = freshness_report(as_of)
    fetched_markets = sorted(markets) if markets else []
    mapped_markets = []
    if coverage.get("listed_mapped"):
        mapped_markets.append("上市")
    if coverage.get("otc_mapped"):
        mapped_markets.append("上櫃")
    if "上櫃" in fetched_markets and "上櫃" not in mapped_markets:
        warnings.append("已抓到上櫃法人資料，但上櫃產業分類未完成，雷達目前不含上櫃個股")
    degraded = bool(
        not dates
        or ("上櫃" in fetched_markets and "上櫃" not in mapped_markets)
        or ("上市" in fetched_markets and "上市" not in mapped_markets)
        or (coverage.get("otc_stocks") and not coverage.get("otc_mapped"))
        or (coverage.get("listed_stocks") and not coverage.get("listed_mapped"))
    )
    bundle = {
        "daily": daily,
        "mapping": mapping,
        "prices": prices,
        "sector": sector,
        "stocks": stocks,
        "prev_sector": prev_sector,
        "flips": flips,
        "official": official,
        "returns": returns,
        "warnings": warnings,
        "fetched_markets": fetched_markets,
        "mapped_markets": mapped_markets,
        "markets": mapped_markets,
        "degraded": degraded,
        "price_dates": price_dates,
        "dates": dates,
        "as_of": as_of,
        "freshness": freshness,
        "classification": classification,
        "theme_mapped": int(stocks["code"].isin(CODE_TO_THEME).sum()) if not stocks.empty else 0,
        "stock_count": int(len(stocks)),
        "coverage": coverage,
        "snap_meta": snap_meta,
    }
    _write_bundle_cache(bundle, classification, target_days)
    return bundle
