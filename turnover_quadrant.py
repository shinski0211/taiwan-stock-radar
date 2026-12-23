"""成交比重增減 × 當日漲跌幅四象限。

這是市場熱度代理：各板塊成交金額占上市＋上櫃普通股總成交金額的比重，
相對前一交易日的變化（百分點）。不是三大法人買賣超金額，也不是估算淨流入。

漲跌幅口徑：
- 官方產業：優先使用證交所當日上市類指數漲跌百分比；指數缺漏時，
  改用該產業上市＋上櫃普通股、依當日成交金額加權的漲跌幅。
- 主題子板塊：沒有官方主題指數，一律用成份普通股成交金額加權漲跌幅。
"""
from __future__ import annotations

import pickle
import re
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from money_flow import expected_session_date, taipei_now
from sector_flow import _get_json, _num, fetch_industry_mapping, is_ordinary_stock
from themes import theme_label

TWSE_MI_INDEX = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
TPEX_QUOTES = "https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes"
CACHE_PATH = Path(__file__).resolve().parent / ".cache" / "turnover_quadrant.pkl"
QUOTE_CACHE_PATH = Path(__file__).resolve().parent / ".cache" / "turnover_quotes.pkl"
MAPPING_CACHE_PATH = Path(__file__).resolve().parent / ".cache" / "industry_mapping.pkl"
TIDE_CACHE_PATH = Path(__file__).resolve().parent / ".cache" / "tide_bundle.pkl"
CACHE_TTL_SECONDS = 30 * 60
QUOTE_CACHE_TTL_SECONDS = 6 * 60 * 60
MAPPING_CACHE_TTL_SECONDS = 12 * 60 * 60

Q1 = "價量齊揚"
Q2 = "逆勢抗跌"
Q3 = "資金撤出／修正"
Q4 = "資金進場／股價未漲"
FLAT = "近軸／持平"
SCOPE_NOTE = "成交比重變化（市場熱度代理，非三大法人買賣超金額）"

INDUSTRY_TO_INDEX = {
    "水泥工業": "水泥類指數",
    "食品工業": "食品類指數",
    "塑膠工業": "塑膠類指數",
    "紡織纖維": "紡織纖維類指數",
    "電機機械": "電機機械類指數",
    "電器電纜": "電器電纜類指數",
    "玻璃陶瓷": "玻璃陶瓷類指數",
    "造紙工業": "造紙類指數",
    "鋼鐵工業": "鋼鐵類指數",
    "橡膠工業": "橡膠類指數",
    "汽車工業": "汽車類指數",
    "建材營造": "建材營造類指數",
    "航運業": "航運類指數",
    "觀光餐旅": "觀光餐旅類指數",
    "金融保險": "金融保險類指數",
    "貿易百貨": "貿易百貨類指數",
    "其他": "其他類指數",
    "化學工業": "化學類指數",
    "生技醫療業": "生技醫療類指數",
    "油電燃氣業": "油電燃氣類指數",
    "半導體業": "半導體類指數",
    "電腦及週邊設備業": "電腦及週邊設備類指數",
    "光電業": "光電類指數",
    "通信網路業": "通信網路類指數",
    "電子零組件業": "電子零組件類指數",
    "電子通路業": "電子通路類指數",
    "資訊服務業": "資訊服務類指數",
    "其他電子業": "其他電子類指數",
    "綠能環保": "綠能環保類指數",
    "數位雲端": "數位雲端類指數",
    "運動休閒": "運動休閒類指數",
    "居家生活": "居家生活類指數",
}

_HTML = re.compile(r"<[^>]+>")


def classify_quadrant(share_delta, daily_return) -> str:
    """依成交比重增減與當日漲跌幅分到四象限；剛好落在軸上標為近軸／持平。"""
    try:
        x = float(share_delta)
        y = float(daily_return)
    except (TypeError, ValueError):
        return "資料不足"
    if x != x or y != y:
        return "資料不足"
    if x == 0 or y == 0:
        return FLAT
    if x > 0 and y > 0:
        return Q1
    if x < 0 and y > 0:
        return Q2
    if x < 0 and y < 0:
        return Q3
    return Q4


def quadrant_code(label: str) -> str:
    return {
        Q1: "第一象限",
        Q2: "第二象限",
        Q3: "第三象限",
        Q4: "第四象限",
        FLAT: "近軸",
    }.get(label, "資料不足")


def parse_signed_change(direction, magnitude) -> float:
    """把漲跌方向與價差合成帶正負號的漲跌價差。無法判斷時回傳 NaN。"""
    mag = _num(magnitude)
    if mag != mag:
        return float("nan")
    text = _HTML.sub("", str(direction or "")).replace(" ", "")
    if "+" in text or "＋" in text:
        return abs(mag)
    if "-" in text or "－" in text or "−" in text:
        return -abs(mag)
    if mag == 0:
        return 0.0
    # 櫃買漲跌欄常直接給 +1.20 / -0.50
    signed = _num(direction)
    if signed == signed:
        return float(signed)
    return float("nan")


def daily_return_pct(close, change) -> float:
    close_n = _num(close)
    change_n = _num(change)
    if close_n != close_n or change_n != change_n:
        return float("nan")
    prev = close_n - change_n
    if prev <= 0:
        return float("nan")
    return 100.0 * change_n / prev


def turnover_share(sector_turnover: float, market_turnover: float) -> float:
    if market_turnover is None or market_turnover <= 0:
        return float("nan")
    if sector_turnover is None or sector_turnover != sector_turnover:
        return float("nan")
    return 100.0 * float(sector_turnover) / float(market_turnover)


def share_delta(share_today, share_prev) -> float:
    if share_today != share_today or share_prev != share_prev:
        return float("nan")
    return float(share_today) - float(share_prev)


def weighted_return(frame: pd.DataFrame) -> float:
    if frame is None or frame.empty:
        return float("nan")
    valid = frame.dropna(subset=["return_pct", "turnover"])
    valid = valid[valid["turnover"] > 0]
    weight = float(valid["turnover"].sum()) if not valid.empty else 0.0
    if weight <= 0:
        return float("nan")
    return float((valid["return_pct"] * valid["turnover"]).sum() / weight)


def _parse_twse_quotes(payload: dict, day: date) -> tuple[pd.DataFrame, dict, list]:
    warnings = []
    indices = {}
    rows = []
    if not payload or payload.get("stat") not in (None, "OK"):
        warnings.append(f"上市 {day.isoformat()} 行情尚未公布或無資料")
        return pd.DataFrame(), indices, warnings
    for table in payload.get("tables") or []:
        fields = table.get("fields") or []
        if fields and fields[0] == "指數" and "漲跌百分比(%)" in fields:
            name_i = 0
            pct_i = fields.index("漲跌百分比(%)")
            for row in table.get("data") or []:
                name = str(row[name_i]).strip()
                pct = _num(row[pct_i])
                if pct == pct:
                    indices[name] = float(pct)
        if "證券代號" not in fields or "成交金額" not in fields or "收盤價" not in fields:
            continue
        code_i = fields.index("證券代號")
        name_i = fields.index("證券名稱") if "證券名稱" in fields else None
        close_i = fields.index("收盤價")
        value_i = fields.index("成交金額")
        dir_i = fields.index("漲跌(+/-)") if "漲跌(+/-)" in fields else None
        chg_i = fields.index("漲跌價差") if "漲跌價差" in fields else None
        for row in table.get("data") or []:
            code = str(row[code_i]).strip()
            if not is_ordinary_stock(code):
                continue
            close = _num(row[close_i])
            turnover = _num(row[value_i])
            change = float("nan")
            if dir_i is not None and chg_i is not None:
                change = parse_signed_change(row[dir_i], row[chg_i])
            rows.append({
                "date": day.isoformat(),
                "code": code,
                "name": str(row[name_i]).strip() if name_i is not None else code,
                "market": "上市",
                "close": close,
                "change": change,
                "turnover": 0.0 if turnover != turnover else float(turnover),
                "return_pct": daily_return_pct(close, change),
            })
    frame = pd.DataFrame(rows)
    if frame.empty:
        warnings.append(f"上市 {day.isoformat()} 普通股行情無有效資料")
    return frame, indices, warnings


def _parse_tpex_quotes(payload: dict, day: date) -> tuple[pd.DataFrame, list]:
    warnings = []
    tables = (payload or {}).get("tables") or []
    table = tables[0] if tables else {}
    fields = table.get("fields") or []
    data = table.get("data") or []
    if not data:
        warnings.append(f"上櫃 {day.isoformat()} 行情尚未公布或無資料")
        return pd.DataFrame(), warnings
    code_i = fields.index("代號") if "代號" in fields else 0
    name_i = fields.index("名稱") if "名稱" in fields else 1
    close_i = fields.index("收盤") if "收盤" in fields else 2
    chg_i = fields.index("漲跌") if "漲跌" in fields else 3
    value_i = fields.index("成交金額(元)") if "成交金額(元)" in fields else 9
    rows = []
    for row in data:
        if len(row) <= max(code_i, close_i, chg_i, value_i):
            continue
        code = str(row[code_i]).strip()
        if not is_ordinary_stock(code):
            continue
        close = _num(row[close_i])
        change = _num(row[chg_i])
        turnover = _num(row[value_i])
        rows.append({
            "date": day.isoformat(),
            "code": code,
            "name": str(row[name_i]).strip(),
            "market": "上櫃",
            "close": close,
            "change": change,
            "turnover": 0.0 if turnover != turnover else float(turnover),
            "return_pct": daily_return_pct(close, change),
        })
    frame = pd.DataFrame(rows)
    if frame.empty:
        warnings.append(f"上櫃 {day.isoformat()} 普通股行情無有效資料")
    return frame, warnings


def _load_pickle(path: Path):
    if not path.exists():
        return None
    try:
        return pickle.loads(path.read_bytes())
    except Exception:
        return None


def _save_pickle(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps(payload))


def _cached_quotes(market: str, day: date):
    payload = _load_pickle(QUOTE_CACHE_PATH) or {}
    item = (payload.get(market) or {}).get(day.isoformat())
    if not item:
        return None
    if time.time() - item.get("saved_at", 0) > QUOTE_CACHE_TTL_SECONDS:
        return None
    frame = item.get("frame")
    if frame is None or getattr(frame, "empty", True):
        return None
    return frame, item.get("indices") or {}, item.get("warnings") or []


def _store_quotes(market: str, day: date, frame, indices=None, warnings=None):
    if frame is None or frame.empty:
        return
    payload = _load_pickle(QUOTE_CACHE_PATH) or {}
    payload.setdefault(market, {})[day.isoformat()] = {
        "saved_at": time.time(),
        "frame": frame,
        "indices": indices or {},
        "warnings": warnings or [],
    }
    _save_pickle(QUOTE_CACHE_PATH, payload)


def fetch_twse_quotes(day: date) -> tuple[pd.DataFrame, dict, list]:
    cached = _cached_quotes("上市", day)
    if cached is not None:
        return cached
    try:
        payload = _get_json(
            TWSE_MI_INDEX,
            {"date": day.strftime("%Y%m%d"), "type": "ALLBUT0999", "response": "json"},
            retries=2,
        )
    except Exception as exc:  # noqa: BLE001
        return pd.DataFrame(), {}, [f"上市 {day.isoformat()} 行情取得失敗：{exc}"]
    frame, indices, warnings = _parse_twse_quotes(payload, day)
    _store_quotes("上市", day, frame, indices, warnings)
    return frame, indices, warnings


def fetch_tpex_quotes(day: date) -> tuple[pd.DataFrame, list]:
    cached = _cached_quotes("上櫃", day)
    if cached is not None:
        frame, _, warnings = cached
        return frame, warnings
    try:
        payload = _get_json(
            TPEX_QUOTES,
            {"date": day.strftime("%Y/%m/%d"), "response": "json"},
            retries=4,
            timeout=50,
        )
    except Exception as exc:  # noqa: BLE001
        return pd.DataFrame(), [f"上櫃 {day.isoformat()} 行情取得失敗：{exc}"]
    frame, warnings = _parse_tpex_quotes(payload, day)
    _store_quotes("上櫃", day, frame, {}, warnings)
    return frame, warnings


def load_industry_mapping():
    cached = _load_pickle(MAPPING_CACHE_PATH)
    if cached and time.time() - cached.get("saved_at", 0) <= MAPPING_CACHE_TTL_SECONDS:
        mapping = cached.get("mapping")
        if mapping is not None and not mapping.empty:
            return mapping, cached.get("warnings") or []
    tide = _load_pickle(TIDE_CACHE_PATH) or {}
    mapping = ((tide.get("bundle") or {}).get("mapping"))
    if mapping is not None and not mapping.empty and {"上市", "上櫃"}.issubset(set(mapping["market"])):
        _save_pickle(MAPPING_CACHE_PATH, {"saved_at": time.time(), "mapping": mapping, "warnings": []})
        return mapping, []
    mapping, warnings = fetch_industry_mapping()
    if mapping is not None and not mapping.empty:
        _save_pickle(MAPPING_CACHE_PATH, {"saved_at": time.time(), "mapping": mapping, "warnings": warnings})
    return mapping, warnings


def latest_quote_pair(today: date | None = None, fetch_twse=None, lookback: int = 12) -> tuple[date | None, date | None, list]:
    """找出最近兩個有上市普通股行情的交易日。盤中不把當天當成已完成收盤。"""
    warnings = []
    now = taipei_now()
    cursor = today or expected_session_date(now)
    found = []
    fetch = fetch_twse or fetch_twse_quotes
    for _ in range(lookback + 6):
        if cursor.weekday() < 5:
            try:
                frame, _, day_warnings = fetch(cursor)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"上市 {cursor.isoformat()} 行情取得失敗：{exc}")
                frame = pd.DataFrame()
                day_warnings = []
            if frame is not None and not frame.empty:
                found.append(cursor)
                if len(found) == 2:
                    return found[0], found[1], warnings
            elif day_warnings and any("取得失敗" in str(item) for item in day_warnings):
                warnings.extend(day_warnings)
        cursor -= timedelta(days=1)
    if len(found) == 1:
        warnings.append("只找到一個完整行情交易日，無法計算成交比重增減")
        return found[0], None, warnings
    warnings.append("找不到可用的上市收盤行情，無法繪製價量四象限")
    return None, None, warnings


def attach_sector(quotes: pd.DataFrame, mapping: pd.DataFrame, classification: str) -> pd.DataFrame:
    if quotes is None or quotes.empty or mapping is None or mapping.empty:
        return pd.DataFrame()
    merged = quotes.merge(mapping, on=["code", "market"], how="left", indicator="_mapped")
    merged = merged[merged["_mapped"] == "both"].drop(columns="_mapped")
    if merged.empty:
        return merged
    merged["industry"] = merged["sector"]
    if classification == "theme":
        merged["group"] = [theme_label(code, industry) for code, industry in zip(merged["code"], merged["industry"])]
    else:
        merged["group"] = merged["industry"]
    return merged


def build_quadrant_frame(
    today_quotes: pd.DataFrame,
    prev_quotes: pd.DataFrame,
    mapping: pd.DataFrame,
    classification: str = "industry",
    index_returns: dict | None = None,
) -> tuple[pd.DataFrame, list]:
    """用兩日官方行情計算板塊成交比重增減與當日漲跌幅。缺前日成交則略過該列並警告。"""
    warnings = []
    today = attach_sector(today_quotes, mapping, classification)
    prev = attach_sector(prev_quotes, mapping, classification)
    if today.empty:
        warnings.append("當日沒有可對照產業的普通股行情")
        return pd.DataFrame(), warnings
    market_today = float(today_quotes["turnover"].sum()) if today_quotes is not None and not today_quotes.empty else 0.0
    market_prev = float(prev_quotes["turnover"].sum()) if prev_quotes is not None and not prev_quotes.empty else 0.0
    if market_today <= 0:
        warnings.append("當日市場總成交金額為 0 或缺失，無法計算成交比重")
        return pd.DataFrame(), warnings
    if market_prev <= 0:
        warnings.append("前一交易日市場總成交金額為 0 或缺失，無法計算成交比重增減")
        return pd.DataFrame(), warnings

    today_g = today.groupby("group", as_index=False).agg(
        turnover=("turnover", "sum"),
        stock_count=("code", "nunique"),
        name_sample=("name", "first"),
    )
    prev_g = prev.groupby("group", as_index=False).agg(prev_turnover=("turnover", "sum")) if not prev.empty else pd.DataFrame(columns=["group", "prev_turnover"])
    merged = today_g.merge(prev_g, on="group", how="left")
    rows = []
    index_returns = index_returns or {}
    for item in merged.itertuples(index=False):
        prev_turnover = item.prev_turnover
        if prev_turnover != prev_turnover:
            warnings.append(f"{item.group} 缺少前一交易日成交金額，未列入四象限")
            continue
        share_today = turnover_share(item.turnover, market_today)
        share_prev = turnover_share(prev_turnover, market_prev)
        delta = share_delta(share_today, share_prev)
        members = today[today["group"] == item.group]
        weighted = weighted_return(members)
        basis = "成份普通股成交金額加權漲跌幅"
        daily_return = weighted
        index_name = INDUSTRY_TO_INDEX.get(item.group) if classification != "theme" else None
        official = index_returns.get(index_name) if index_name else None
        if classification != "theme" and official is not None and official == official:
            daily_return = float(official)
            basis = f"證交所上市{index_name}漲跌百分比"
        if delta != delta or daily_return != daily_return:
            warnings.append(f"{item.group} 漲跌幅或比重增減不足，未列入四象限")
            continue
        label = classify_quadrant(delta, daily_return)
        rows.append({
            "sector": item.group,
            "share_today": share_today,
            "share_prev": share_prev,
            "share_delta": delta,
            "daily_return": daily_return,
            "weighted_return": weighted,
            "return_basis": basis,
            "turnover": float(item.turnover),
            "prev_turnover": float(prev_turnover),
            "stock_count": int(item.stock_count),
            "quadrant": label,
            "quadrant_code": quadrant_code(label),
        })
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = frame.sort_values(["share_delta", "daily_return"], ascending=[False, False]).reset_index(drop=True)
    return frame, warnings


def _read_cache(classification: str):
    if not CACHE_PATH.exists():
        return None
    try:
        payload = pickle.loads(CACHE_PATH.read_bytes())
    except Exception:
        return None
    if time.time() - payload.get("saved_at", 0) > CACHE_TTL_SECONDS:
        return None
    snapshots = payload.get("snapshots") or {}
    snapshot = snapshots.get(classification) or payload.get("snapshot")
    if payload.get("classification") not in (None, classification) and classification not in snapshots:
        return None
    if not snapshot or snapshot.get("degraded") or snapshot.get("classification") != classification:
        return None
    return snapshot


def _write_cache(snapshot: dict, classification: str):
    if snapshot.get("degraded"):
        return
    snapshots = {}
    if CACHE_PATH.exists():
        try:
            payload = pickle.loads(CACHE_PATH.read_bytes())
            if time.time() - payload.get("saved_at", 0) <= CACHE_TTL_SECONDS:
                snapshots = dict(payload.get("snapshots") or {})
                old = payload.get("snapshot")
                if old and old.get("classification"):
                    snapshots.setdefault(old["classification"], old)
        except Exception:
            snapshots = {}
    snapshots[classification] = snapshot
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_bytes(pickle.dumps({
        "saved_at": time.time(),
        "snapshots": snapshots,
    }))


def collect_quadrant_snapshot(
    classification: str = "industry",
    today: date | None = None,
    fetch_twse=None,
    fetch_tpex=None,
    fetch_mapping=None,
    use_cache: bool = True,
) -> dict:
    """抓取最近兩個完整交易日行情並計算四象限。失敗只警告，不補假數字。"""
    if use_cache and fetch_twse is None and fetch_tpex is None:
        cached = _read_cache(classification)
        if cached is not None:
            return cached
    raw_twse = fetch_twse or fetch_twse_quotes
    raw_tpex = fetch_tpex or fetch_tpex_quotes
    twse_memo, tpex_memo = {}, {}

    def fetch_twse_memo(day):
        key = day.isoformat()
        if key not in twse_memo:
            twse_memo[key] = raw_twse(day)
        return twse_memo[key]

    def fetch_tpex_memo(day):
        key = day.isoformat()
        if key not in tpex_memo:
            tpex_memo[key] = raw_tpex(day)
        return tpex_memo[key]

    fetch_twse = fetch_twse_memo
    fetch_tpex = fetch_tpex_memo
    warnings = []
    as_of, prev, date_warnings = latest_quote_pair(today=today, fetch_twse=fetch_twse)
    warnings.extend(date_warnings)
    empty = {
        "as_of": as_of.isoformat() if as_of else None,
        "prev_date": prev.isoformat() if prev else None,
        "classification": classification,
        "frame": pd.DataFrame(),
        "warnings": warnings,
        "markets": [],
        "degraded": True,
        "scope_note": SCOPE_NOTE,
        "compare_label": "",
        "return_note": "",
        "market_turnover": None,
        "prev_market_turnover": None,
    }
    if as_of is None or prev is None:
        return empty

    today_twse, indices, w1 = fetch_twse(as_of)
    prev_twse, _, w2 = fetch_twse(prev)
    today_tpex, w3 = fetch_tpex(as_of)
    prev_tpex, w4 = fetch_tpex(prev)
    warnings.extend(w1 + w2 + w3 + w4)

    markets = []
    today_parts, prev_parts = [], []
    if today_twse is not None and not today_twse.empty and prev_twse is not None and not prev_twse.empty:
        markets.append("上市")
        today_parts.append(today_twse)
        prev_parts.append(prev_twse)
    elif today_twse is None or today_twse.empty:
        warnings.append(f"上市 {as_of.isoformat()} 行情缺失")
    else:
        warnings.append(f"上市 {prev.isoformat()} 行情缺失，無法做兩日比較")

    if today_tpex is not None and not today_tpex.empty and prev_tpex is not None and not prev_tpex.empty:
        markets.append("上櫃")
        today_parts.append(today_tpex)
        prev_parts.append(prev_tpex)
    else:
        warnings.append("上櫃兩日行情未齊，成交比重目前只含已成功取得的市場，不會假裝已涵蓋上櫃")

    if not today_parts or not prev_parts or "上市" not in markets:
        empty["warnings"] = warnings
        empty["markets"] = markets
        return empty

    today_quotes = pd.concat(today_parts, ignore_index=True)
    prev_quotes = pd.concat(prev_parts, ignore_index=True)
    mapping, map_warnings = (fetch_mapping or load_industry_mapping)()
    warnings.extend(map_warnings or [])
    if mapping is None or mapping.empty:
        warnings.append("產業分類暫時無法取得，無法把成交金額歸到板塊")
        empty["warnings"] = warnings
        empty["markets"] = markets
        return empty

    frame, calc_warnings = build_quadrant_frame(
        today_quotes, prev_quotes, mapping, classification, indices
    )
    warnings.extend(calc_warnings)
    if classification == "theme":
        return_note = "主題子板塊沒有官方指數，當日漲跌幅＝成份普通股依當日成交金額加權。"
    else:
        return_note = (
            "官方產業當日漲跌幅優先採用證交所上市類指數漲跌百分比；"
            "指數缺漏時改用該產業上市＋上櫃普通股、依當日成交金額加權的漲跌幅。"
        )
    compare_label = f"比較 {as_of.isoformat()} 與前一交易日 {prev.isoformat()} 的盤後收盤行情"
    degraded = frame.empty or "上櫃" not in markets
    snapshot = {
        "as_of": as_of.isoformat(),
        "prev_date": prev.isoformat(),
        "classification": classification,
        "frame": frame,
        "warnings": warnings,
        "markets": markets,
        "degraded": degraded,
        "scope_note": SCOPE_NOTE,
        "compare_label": compare_label,
        "return_note": return_note,
        "market_turnover": float(today_quotes["turnover"].sum()),
        "prev_market_turnover": float(prev_quotes["turnover"].sum()),
        "generated_at": taipei_now().strftime("%Y-%m-%d %H:%M 台北時間"),
    }
    if fetch_mapping is None and not degraded:
        _write_cache(snapshot, classification)
    return snapshot


def pick_label_mask(frame: pd.DataFrame, limit: int = 9) -> pd.Series:
    """只標成交比重變化或成交金額較大的板塊，其餘靠 hover。"""
    if frame is None or frame.empty:
        return pd.Series(dtype=bool)
    score = frame["share_delta"].abs().rank(ascending=False) + frame["turnover"].rank(ascending=False)
    chosen = set(score.nsmallest(min(limit, len(frame))).index)
    extra = set(frame["daily_return"].abs().nlargest(min(4, len(frame))).index)
    chosen.update(extra)
    # 靠近原點的點最容易疊字，只保留其中變動最大的兩個。
    near_origin = frame[(frame["share_delta"].abs() < 0.25) & (frame["daily_return"].abs() < 1.2)]
    if len(near_origin) > 2:
        keep_near = set(near_origin.assign(_s=near_origin["share_delta"].abs() + near_origin["daily_return"].abs()).nlargest(2, "_s").index)
        chosen -= set(near_origin.index) - keep_near
    return frame.index.to_series().isin(chosen)
