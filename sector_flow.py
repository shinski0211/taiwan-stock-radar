"""板塊資金雷達資料層。

彙整上市（TWSE T86）與上櫃（TPEX dailyTrade）近 20 個交易日的
三大法人買賣超股數，依官方產業別分類，估算各板塊資金流向。

金額為估算值：三大法人買賣超股數 × 最新收盤價（非逐日成交價），
單位為新台幣億元。僅納入 4 碼普通股（排除 ETF、存託憑證等）。
"""
from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from themes import CODE_TO_THEME, theme_label

HEADERS = {"User-Agent": "Mozilla/5.0 (taiwan-stock-radar local preview)"}
TIMEOUT = 25
TIMEOUT_BY_HOST = {
    "openapi.twse.com.tw": 30,
    "www.twse.com.tw": 30,
    "www.tpex.org.tw": 45,
}
INDUSTRY_TIMEOUT = 45
INDUSTRY_RETRIES = 3

TWSE_T86_URL = "https://www.twse.com.tw/rwd/zh/fund/T86"
TPEX_DAILY_TRADE_URL = "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade"
TWSE_INDUSTRY_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_INDUSTRY_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"
TWSE_PRICE_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_PRICE_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"

# 官方產業別代碼對照（上市/上櫃共用同一套代碼）。
# 35~38 為 2023-07-03 起新增之綠能環保、數位雲端、運動休閒、居家生活，
# 已以即時公司基本資料的成員公司核對；未知代碼顯示為「產業代碼XX」。
INDUSTRY_NAMES = {
    "01": "水泥工業",
    "02": "食品工業",
    "03": "塑膠工業",
    "04": "紡織纖維",
    "05": "電機機械",
    "06": "電器電纜",
    "08": "玻璃陶瓷",
    "09": "造紙工業",
    "10": "鋼鐵工業",
    "11": "橡膠工業",
    "12": "汽車工業",
    "14": "建材營造",
    "15": "航運業",
    "16": "觀光餐旅",
    "17": "金融保險",
    "18": "貿易百貨",
    "20": "其他",
    "21": "化學工業",
    "22": "生技醫療業",
    "23": "油電燃氣業",
    "24": "半導體業",
    "25": "電腦及週邊設備業",
    "26": "光電業",
    "27": "通信網路業",
    "28": "電子零組件業",
    "29": "電子通路業",
    "30": "資訊服務業",
    "31": "其他電子業",
    "32": "文化創意業",
    "33": "農業科技業",
    "35": "綠能環保",
    "36": "數位雲端",
    "37": "運動休閒",
    "38": "居家生活",
    "91": "存託憑證",
}

_ORDINARY = re.compile(r"^[1-9][0-9]{3}$")


def industry_name(code) -> str:
    code = str(code).strip().zfill(2)
    return INDUSTRY_NAMES.get(code, f"產業代碼{code}")


def is_ordinary_stock(code) -> bool:
    return bool(_ORDINARY.match(str(code).strip()))


def _num(value) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return float("nan")


def _field_index(fields, name):
    try:
        return list(fields).index(name)
    except ValueError:
        return None


def timeout_for(url: str, override: float | None = None) -> float:
    if override is not None:
        wait = float(override)
    else:
        wait = float(TIMEOUT)
        for host, seconds in TIMEOUT_BY_HOST.items():
            if host in str(url):
                wait = float(seconds)
                break
    cap = os.environ.get("RADAR_HTTP_TIMEOUT")
    if cap and override is None:
        try:
            wait = min(wait, float(cap))
        except ValueError:
            pass
    return wait


def _get_json(url, params=None, retries=0, timeout=None):
    last_exc = None
    wait = timeout_for(url, timeout)
    retry_cap = os.environ.get("RADAR_HTTP_RETRIES")
    if retry_cap is not None and timeout is None:
        try:
            retries = min(int(retries), max(int(retry_cap), 0))
        except ValueError:
            pass
    headers = dict(HEADERS)
    if "tpex.org.tw" in str(url):
        headers["Referer"] = "https://www.tpex.org.tw/"
    elif "twse.com.tw" in str(url):
        headers["Referer"] = "https://www.twse.com.tw/"
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=wait)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # noqa: BLE001 - 重試後交由呼叫端呈現
            last_exc = exc
            if attempt < retries:
                time.sleep(1.5 * (2 ** attempt))
    raise last_exc


def fetch_twse_day(day: date):
    """回傳 (DataFrame 或 None, 錯誤訊息或 None)。無資料（假日）回傳 (None, None)。"""
    try:
        obj = _get_json(
            TWSE_T86_URL,
            {"date": day.strftime("%Y%m%d"), "selectType": "ALLBUT0999", "response": "json"},
            retries=2,
        )
    except Exception as exc:  # noqa: BLE001 - 彙整層統一呈現警告
        return None, f"上市法人 {day.isoformat()} 取得失敗：{exc}"
    rows = obj.get("data") or []
    fields = obj.get("fields") or []
    if not rows:
        return None, None
    if "三大法人買賣超股數" not in fields:
        return None, f"上市法人 {day.isoformat()} 欄位格式異常，已略過"
    net_idx = fields.index("三大法人買賣超股數")
    foreign_idx = _field_index(fields, "外陸資買賣超股數(不含外資自營商)")
    foreign_dealer_idx = _field_index(fields, "外資自營商買賣超股數")
    trust_idx = _field_index(fields, "投信買賣超股數")
    dealer_idx = _field_index(fields, "自營商買賣超股數")
    out = []
    for row in rows:
        code = str(row[0]).strip()
        if not is_ordinary_stock(code):
            continue
        foreign = _num(row[foreign_idx]) if foreign_idx is not None else float("nan")
        foreign_dealer = _num(row[foreign_dealer_idx]) if foreign_dealer_idx is not None else 0.0
        if foreign == foreign:
            foreign = foreign + (foreign_dealer if foreign_dealer == foreign_dealer else 0.0)
        out.append(
            {
                "date": day.isoformat(),
                "code": code,
                "name": str(row[1]).strip(),
                "market": "上市",
                "net_shares": _num(row[net_idx]),
                "foreign_shares": foreign,
                "trust_shares": _num(row[trust_idx]) if trust_idx is not None else float("nan"),
                "dealer_shares": _num(row[dealer_idx]) if dealer_idx is not None else float("nan"),
            }
        )
    return pd.DataFrame(out), None


def fetch_tpex_day(day: date):
    """回傳 (DataFrame 或 None, 錯誤訊息或 None)。無資料（假日）回傳 (None, None)。"""
    try:
        obj = _get_json(
            TPEX_DAILY_TRADE_URL,
            {"date": day.strftime("%Y/%m/%d"), "type": "Daily", "sect": "EW", "response": "json"},
            retries=2,
        )
    except Exception as exc:  # noqa: BLE001
        return None, f"上櫃法人 {day.isoformat()} 取得失敗：{exc}"
    tables = obj.get("tables") or []
    if not tables:
        return None, f"上櫃法人 {day.isoformat()} 回應格式異常，已略過"
    table = tables[0]
    rows = table.get("data") or []
    fields = table.get("fields") or []
    if not rows:
        return None, None
    if not fields or "三大法人買賣超股數合計" not in fields[-1]:
        return None, f"上櫃法人 {day.isoformat()} 欄位格式異常，已略過"
    # TPEx 欄名重複，改以固定欄位位置讀取：外資合計買賣超=10、投信=13、自營商合計=22、三大法人=23。
    out = []
    for row in rows:
        code = str(row[0]).strip()
        if not is_ordinary_stock(code):
            continue
        foreign = _num(row[10]) if len(row) > 10 else float("nan")
        trust = _num(row[13]) if len(row) > 13 else float("nan")
        dealer = _num(row[22]) if len(row) > 22 else float("nan")
        out.append(
            {
                "date": day.isoformat(),
                "code": code,
                "name": str(row[1]).strip(),
                "market": "上櫃",
                "net_shares": _num(row[-1]),
                "foreign_shares": foreign,
                "trust_shares": trust,
                "dealer_shares": dealer,
            }
        )
    return pd.DataFrame(out), None


def fetch_industry_mapping(getter=None):
    """回傳 (mapping DataFrame, warnings list)。單一來源失敗時降級為另一市場。

    上櫃 mopsfin_t187ap03_O 偶爾超過 15 秒，必須用較長 timeout 與重試，
    否則上櫃股票會在產業對照階段被整批略過。
    """
    getter = getter or _get_json
    frames, warnings = [], []
    sources = [
        ("上市", TWSE_INDUSTRY_URL, "公司代號", "產業別"),
        ("上櫃", TPEX_INDUSTRY_URL, "SecuritiesCompanyCode", "SecuritiesIndustryCode"),
    ]
    for market, url, code_field, industry_field in sources:
        try:
            data = getter(url, retries=INDUSTRY_RETRIES, timeout=INDUSTRY_TIMEOUT)
            rows = []
            for item in data:
                code = str(item.get(code_field, "")).strip()
                industry_code = str(item.get(industry_field, "")).strip().zfill(2)
                if not is_ordinary_stock(code) or industry_code == "91":
                    continue
                rows.append(
                    {
                        "code": code,
                        "market": market,
                        "industry_code": industry_code,
                        "sector": industry_name(industry_code),
                    }
                )
            if rows:
                frames.append(pd.DataFrame(rows))
            else:
                warnings.append(f"{market}產業分類無有效資料，該市場個股無法納入板塊雷達")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{market}產業分類取得失敗：{exc}。該市場個股不會靜默消失，畫面會列出未對照檔數")
    mapping = (
        pd.concat(frames, ignore_index=True).drop_duplicates(["code", "market"])
        if frames
        else pd.DataFrame(columns=["code", "market", "industry_code", "sector"])
    )
    return mapping, warnings


def mapping_coverage(daily: pd.DataFrame, mapping: pd.DataFrame) -> dict:
    """統計因產業分類缺漏而未納入雷達的上市／上櫃檔數。"""
    empty = {
        "listed_stocks": 0, "otc_stocks": 0,
        "listed_unmapped": 0, "otc_unmapped": 0,
        "listed_mapped": 0, "otc_mapped": 0,
    }
    if daily is None or daily.empty:
        return empty
    stocks = daily[["code", "market"]].drop_duplicates()
    if mapping is None or mapping.empty:
        listed = int((stocks.market == "上市").sum())
        otc = int((stocks.market == "上櫃").sum())
        empty.update({
            "listed_stocks": listed, "otc_stocks": otc,
            "listed_unmapped": listed, "otc_unmapped": otc,
        })
        return empty
    merged = stocks.merge(mapping[["code", "market"]], on=["code", "market"], how="left", indicator=True)
    listed = merged[merged.market == "上市"]
    otc = merged[merged.market == "上櫃"]
    return {
        "listed_stocks": int(len(listed)),
        "otc_stocks": int(len(otc)),
        "listed_mapped": int((listed["_merge"] == "both").sum()),
        "otc_mapped": int((otc["_merge"] == "both").sum()),
        "listed_unmapped": int((listed["_merge"] == "left_only").sum()),
        "otc_unmapped": int((otc["_merge"] == "left_only").sum()),
    }


def coverage_warnings(coverage: dict) -> list[str]:
    warnings = []
    if coverage.get("otc_unmapped"):
        warnings.append(
            f"上櫃有 {coverage['otc_unmapped']} 檔因產業分類缺漏未納入板塊雷達"
            f"（上櫃共 {coverage.get('otc_stocks', 0)} 檔，已對照 {coverage.get('otc_mapped', 0)} 檔）。"
            "這通常是櫃買產業分類 API 逾時或失敗，不是上櫃沒有法人資料。"
        )
    if coverage.get("listed_unmapped"):
        warnings.append(
            f"上市有 {coverage['listed_unmapped']} 檔因產業分類缺漏未納入板塊雷達"
            f"（上市共 {coverage.get('listed_stocks', 0)} 檔，已對照 {coverage.get('listed_mapped', 0)} 檔）。"
        )
    return warnings


def fetch_latest_prices():
    """回傳 (price DataFrame, warnings list, price_dates dict)。"""
    frames, warnings, price_dates = [], [], {}
    sources = [
        ("上市", TWSE_PRICE_URL, "Code", "ClosingPrice"),
        ("上櫃", TPEX_PRICE_URL, "SecuritiesCompanyCode", "Close"),
    ]
    for market, url, code_field, close_field in sources:
        last_exc = None
        for attempt in range(2):
            try:
                data = _get_json(url, retries=1)
                rows = []
                for item in data:
                    code = str(item.get(code_field, "")).strip()
                    close = _num(item.get(close_field))
                    if is_ordinary_stock(code) and close == close and close > 0:
                        rows.append({"code": code, "market": market, "close": close})
                        if item.get("Date"):
                            price_dates[market] = str(item["Date"])
                if rows:
                    frames.append(pd.DataFrame(rows))
                else:
                    warnings.append(f"{market}最新收盤價無有效資料")
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                time.sleep(1.0)
        if last_exc is not None:
            warnings.append(f"{market}最新收盤價取得失敗：{last_exc}")
    prices = (
        pd.concat(frames, ignore_index=True).drop_duplicates(["code", "market"])
        if frames
        else pd.DataFrame(columns=["code", "market", "close"])
    )
    return prices, warnings, price_dates


def quadrant_label(net_5d: float, momentum: float) -> str:
    if net_5d > 0:
        return "流入加速" if momentum >= 0 else "流入放緩"
    if net_5d < 0:
        return "流出放緩" if momentum >= 0 else "流出加速"
    return "資金平衡"


def aggregate_flow(daily: pd.DataFrame, mapping: pd.DataFrame, prices: pd.DataFrame,
                   classification: str = "industry"):
    """純彙整邏輯（可單元測試）。

    daily: date, code, name, market, net_shares
    mapping: code, market, industry_code, sector（官方產業）
    prices: code, market, close
    classification: "industry" 依官方產業；"theme" 依 themes.py 主題子板塊
    （未對照個股歸回官方產業，部分拆分產業加註「未分類」）。
    回傳 (sector_df, stock_df, stats dict)，金額單位：億元。
    sector_df.sector 為分組標籤；stock_df 另含 industry 官方產業欄。
    stats 含主題覆蓋率（檔數與近20日絕對流量占比，兩種模式皆計算）。
    """
    if classification not in ("industry", "theme"):
        raise ValueError(f"未知分類方式：{classification}")
    stats = {"unmapped_stocks": 0, "missing_price_stocks": 0, "dates": [],
             "total_stocks": 0, "theme_mapped_stocks": 0,
             "theme_stock_coverage_pct": 0.0, "theme_flow_coverage_pct": 0.0,
             "listed_unmapped": 0, "otc_unmapped": 0,
             "mapped_markets": [], "fetched_markets": []}
    empty_sector = pd.DataFrame(
        columns=["sector", "industry_code", "net_5d", "prev_5d", "momentum",
                 "size_20d", "net_20d", "stock_count", "quadrant", "direction"]
    )
    empty_stock = pd.DataFrame(
        columns=["code", "name", "market", "sector", "industry",
                 "net_5d", "net_20d", "close"]
    )
    if daily is None or daily.empty or mapping.empty or prices.empty:
        return empty_sector, empty_stock, stats

    df = daily.copy()
    df["net_shares"] = pd.to_numeric(df["net_shares"], errors="coerce")
    df = df.dropna(subset=["net_shares"])
    stats["fetched_markets"] = sorted(df["market"].dropna().unique())
    coverage = mapping_coverage(df, mapping)
    stats["listed_unmapped"] = coverage["listed_unmapped"]
    stats["otc_unmapped"] = coverage["otc_unmapped"]
    merged = df.merge(mapping, on=["code", "market"], how="left", indicator="_mapped")
    stats["unmapped_stocks"] = int(
        merged.loc[merged["_mapped"] == "left_only", ["code", "market"]]
        .drop_duplicates()
        .shape[0]
    )
    merged = merged[merged["_mapped"] == "both"].drop(columns="_mapped")
    stats["mapped_markets"] = sorted(merged["market"].dropna().unique()) if not merged.empty else []
    merged = merged.merge(prices, on=["code", "market"], how="left")
    stats["missing_price_stocks"] = int(
        merged.loc[merged["close"].isna(), ["code", "market"]].drop_duplicates().shape[0]
    )
    merged = merged.dropna(subset=["close"])
    if merged.empty:
        return empty_sector, empty_stock, stats

    merged["amount"] = merged["net_shares"] * merged["close"] / 1e8  # 億元
    merged["industry"] = merged["sector"]
    if classification == "theme":
        merged["group"] = [theme_label(c, ind) for c, ind
                           in zip(merged["code"], merged["industry"])]
        merged["group_code"] = ""
    else:
        merged["group"] = merged["industry"]
        merged["group_code"] = merged["industry_code"]
    # 主題覆蓋率：以實際納入彙整的個股為分母
    included = merged.drop_duplicates(["code", "market"])
    stats["total_stocks"] = int(len(included))
    stats["theme_mapped_stocks"] = int(included["code"].isin(CODE_TO_THEME).sum())
    if stats["total_stocks"]:
        stats["theme_stock_coverage_pct"] = (
            100.0 * stats["theme_mapped_stocks"] / stats["total_stocks"])
    abs_flow = merged.assign(abs_amount=merged["amount"].abs())
    total_abs = float(abs_flow["abs_amount"].sum())
    if total_abs > 0:
        mapped_abs = float(
            abs_flow.loc[abs_flow["code"].isin(CODE_TO_THEME), "abs_amount"].sum())
        stats["theme_flow_coverage_pct"] = 100.0 * mapped_abs / total_abs
    dates = sorted(merged["date"].unique())
    stats["dates"] = dates
    recent = dates[-5:]
    previous = dates[-10:-5]

    def window_sum(frame, window, keys):
        part = frame[frame["date"].isin(window)]
        return part.groupby(keys, as_index=False)["amount"].sum()

    # 個股彙整
    stock_keys = ["code", "market", "group", "industry"]
    latest_names = (
        merged.sort_values("date").drop_duplicates(["code", "market"], keep="last")
        [["code", "market", "name", "close"]]
    )
    stock = window_sum(merged, dates, stock_keys).rename(columns={"amount": "net_20d"})
    stock = stock.merge(
        window_sum(merged, recent, stock_keys).rename(columns={"amount": "net_5d"}),
        on=stock_keys, how="left",
    )
    stock["net_5d"] = stock["net_5d"].fillna(0.0)
    stock = stock.merge(latest_names, on=["code", "market"], how="left")
    stock = stock.rename(columns={"group": "sector"})
    stock = stock[["code", "name", "market", "sector", "industry",
                   "net_5d", "net_20d", "close"]]
    stock = stock.sort_values("net_5d", ascending=False).reset_index(drop=True)

    # 板塊彙整
    sector_keys = ["group", "group_code"]
    sector = window_sum(merged, recent, sector_keys).rename(columns={"amount": "net_5d"})
    sector = sector.merge(
        window_sum(merged, previous, sector_keys).rename(columns={"amount": "prev_5d"}),
        on=sector_keys, how="left",
    )
    sector = sector.merge(
        window_sum(merged, dates, sector_keys).rename(columns={"amount": "net_20d"}),
        on=sector_keys, how="left",
    )
    sector["prev_5d"] = sector["prev_5d"].fillna(0.0)
    sector["net_20d"] = sector["net_20d"].fillna(0.0)
    daily_sector = merged.groupby(["date"] + sector_keys, as_index=False)["amount"].sum()
    size = (
        daily_sector.assign(abs_amount=daily_sector["amount"].abs())
        .groupby(sector_keys, as_index=False)["abs_amount"]
        .sum()
        .rename(columns={"abs_amount": "size_20d"})
    )
    sector = sector.merge(size, on=sector_keys, how="left")
    counts = (
        merged.drop_duplicates(["code", "market"])
        .groupby(sector_keys, as_index=False)
        .size()
        .rename(columns={"size": "stock_count"})
    )
    sector = sector.merge(counts, on=sector_keys, how="left")
    sector["momentum"] = sector["net_5d"] - sector["prev_5d"]
    sector["quadrant"] = [
        quadrant_label(x, y) for x, y in zip(sector["net_5d"], sector["momentum"])
    ]
    sector["direction"] = sector["net_5d"].apply(
        lambda v: "流入" if v > 0 else ("流出" if v < 0 else "平衡")
    )
    sector = sector.sort_values("net_5d", ascending=False).reset_index(drop=True)
    sector = sector.rename(columns={"group": "sector", "group_code": "industry_code"})
    sector = sector[["sector", "industry_code", "net_5d", "prev_5d", "momentum",
                     "size_20d", "net_20d", "stock_count", "quadrant", "direction"]]
    return sector, stock, stats


def _collect_raw(target_days: int = 20, today: date | None = None):
    """抓取原始資料。回傳 (daily, mapping, prices, warnings, markets, price_dates)。"""
    if today is None:
        today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    warnings = []

    # 由近往遠找交易日：上市或上櫃任一有資料即視為交易日，
    # 直到湊滿 target_days 或回溯 45 個日曆日。
    candidates = []
    day = today
    # 多抓幾個平日候選，避免「今天尚未公布」時少算一個交易日。
    while len(candidates) < target_days + 8 and (today - day).days <= 45:
        if day.weekday() < 5:
            candidates.append(day)
        day -= timedelta(days=1)

    def fetch_one(task):
        d, market = task
        frame, err = fetch_twse_day(d) if market == "上市" else fetch_tpex_day(d)
        return d, market, frame, err

    results = {}
    # 低並行（6，兩市場合計）依序分批，兼顧速度與對官方 API 的禮貌；湊滿即停。
    batch = 10
    idx = 0
    trading_days = []
    while idx < len(candidates) and len(trading_days) < target_days:
        chunk = candidates[idx:idx + batch]
        idx += batch
        tasks = [(d, market) for d in chunk for market in ("上市", "上櫃")]
        fetched = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            for d, market, frame, err in pool.map(fetch_one, tasks):
                fetched[(d, market)] = (frame, err)
        for d in chunk:
            twse, twse_err = fetched[(d, "上市")]
            tpex, tpex_err = fetched[(d, "上櫃")]
            results[d] = (twse, twse_err, tpex, tpex_err)
        for d in chunk:
            twse, _, tpex, _ = results[d]
            if (twse is not None and not twse.empty) or (tpex is not None and not tpex.empty):
                trading_days.append(d)
                if len(trading_days) >= target_days:
                    break

    frames = []
    markets_seen = set()
    missing = {"上市": 0, "上櫃": 0}
    for d in trading_days:
        twse, twse_err, tpex, tpex_err = results[d]
        for market, frame, err in (("上市", twse, twse_err), ("上櫃", tpex, tpex_err)):
            if frame is not None and not frame.empty:
                frames.append(frame)
                markets_seen.add(market)
            else:
                missing[market] += 1
                if err:
                    warnings.append(err)
    for market, count in missing.items():
        if count and market in markets_seen:
            warnings.append(f"{market}法人資料缺 {count} 個交易日，該市場彙整不完整")
        elif count and trading_days:
            warnings.append(f"{market}法人資料全部取得失敗，以下僅含另一市場")

    mapping, map_warnings = fetch_industry_mapping()
    warnings.extend(map_warnings)
    prices, price_warnings, price_dates = fetch_latest_prices()
    warnings.extend(price_warnings)

    daily = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    coverage = mapping_coverage(daily, mapping)
    warnings.extend(coverage_warnings(coverage))
    return daily, mapping, prices, warnings, markets_seen, price_dates


def _meta_from_stats(stats, warnings, markets_seen, price_dates):
    dates = stats.get("dates", [])
    warnings = list(warnings)
    if dates and len(dates) < 10:
        warnings.append(
            f"僅取得 {len(dates)} 個交易日，力道變化（近5日－前5日）的前5日資料不完整"
        )
    mapped_markets = list(stats.get("mapped_markets") or [])
    fetched_markets = sorted(markets_seen)
    if "上櫃" in fetched_markets and "上櫃" not in mapped_markets:
        warnings.append("已抓到上櫃法人資料，但上櫃產業分類未完成，雷達目前不含上櫃個股")
    if "上市" in fetched_markets and "上市" not in mapped_markets:
        warnings.append("已抓到上市法人資料，但上市產業分類未完成，雷達目前不含上市個股")
    return {
        "dates": dates,
        "trading_days": len(dates),
        "date_start": dates[0] if dates else None,
        "date_end": dates[-1] if dates else None,
        "fetched_markets": fetched_markets,
        "mapped_markets": mapped_markets,
        "markets": mapped_markets,
        "price_dates": price_dates,
        "listed_unmapped": stats.get("listed_unmapped", 0),
        "otc_unmapped": stats.get("otc_unmapped", 0),
        "warnings": warnings,
        "unmapped_stocks": stats.get("unmapped_stocks", 0),
        "missing_price_stocks": stats.get("missing_price_stocks", 0),
        "total_stocks": stats.get("total_stocks", 0),
        "theme_mapped_stocks": stats.get("theme_mapped_stocks", 0),
        "theme_stock_coverage_pct": stats.get("theme_stock_coverage_pct", 0.0),
        "theme_flow_coverage_pct": stats.get("theme_flow_coverage_pct", 0.0),
    }


def collect_sector_flow(target_days: int = 20, today: date | None = None,
                        classification: str = "industry"):
    """抓取近 target_days 個交易日並彙整。回傳 (sector_df, stock_df, meta)。"""
    daily, mapping, prices, warnings, markets_seen, price_dates = _collect_raw(
        target_days, today)
    sector, stock, stats = aggregate_flow(daily, mapping, prices, classification)
    return sector, stock, _meta_from_stats(stats, warnings, markets_seen, price_dates)


def collect_raw_bundle(target_days: int = 25, today: date | None = None):
    """公開原始資料包，供潮汐彙整與回放使用。"""
    return _collect_raw(target_days, today)


def collect_sector_views(target_days: int = 20, today: date | None = None):
    """一次抓取、兩種分類檢視。回傳 (views dict, meta)。

    views = {"industry": (sector_df, stock_df), "theme": (sector_df, stock_df)}
    """
    daily, mapping, prices, warnings, markets_seen, price_dates = _collect_raw(
        target_days, today)
    views, stats = {}, None
    for classification in ("industry", "theme"):
        sector, stock, stats = aggregate_flow(daily, mapping, prices, classification)
        views[classification] = (sector, stock)
    meta = _meta_from_stats(stats, warnings, markets_seen, price_dates)
    return views, meta
