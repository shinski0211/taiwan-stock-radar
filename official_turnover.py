"""Official closing turnover in TWD from TWSE and TPEx (no estimated values)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import re
from time import sleep
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TWSE_CALENDAR = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
TWSE_DAILY = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
TWSE_DAILY_ALT = "https://www.twse.com.tw/exchangeReport/MI_INDEX"
TPEX_DAILY = "https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes"
SOURCE = "TWSE/TPEx official turnover TWD"

def request_json(url, **params):
    query = Request(url + "?" + urlencode({**params, "response": "json"}),
                    headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"})
    for attempt in range(2):
        try:
            with urlopen(query, timeout=9) as response:
                return json.load(response)
        except (OSError, URLError, ValueError):
            if attempt:
                raise
            sleep(.5)

def calendar(close_date, fetch=request_json):
    month = close_date.replace(day=1)
    dates = set()
    for _ in range(5):
        doc = fetch(TWSE_CALENDAR, date=month.strftime("%Y%m%d"))
        if doc.get("stat") != "OK" or not str(doc.get("date", "")).startswith(month.strftime("%Y%m")):
            raise ValueError(f"TWSE {month:%Y-%m} 交易日曆未就緒")
        for row in doc["data"]:
            year, m, d = map(int, row[doc["fields"].index("日期")].split("/"))
            day = date(year + 1911 if year < 1911 else year, m, d)
            if (day.year, day.month) != (month.year, month.month):
                raise ValueError(f"TWSE 日曆月份不符：{day}")
            if day <= close_date:
                dates.add(day)
        if close_date not in dates:
            raise ValueError(f"交易日 {close_date} 尚無完整盤後資料；保留上一版")
        if len(dates) >= 49:
            return sorted(dates)[-49:]
        month = (month - timedelta(days=1)).replace(day=1)
    raise ValueError("TWSE 交易日曆不足 49 日；保留上一版")

def parse_daily(doc, day, venue, codes):
    if str(doc.get("stat", "")).lower() != "ok" or doc.get("date") != day.strftime("%Y%m%d"):
        raise ValueError(f"{venue} {day} 盤後資料未就緒或日期不符")
    code_field, amount_field = ("證券代號", "成交金額") if venue == "TWSE" else ("代號", "成交金額(元)")
    tables = [t for t in doc.get("tables", []) if code_field in t.get("fields", []) and amount_field in t["fields"]]
    if not tables or not any(t.get("data") for t in tables):
        raise ValueError(f"{venue} {day} 缺行情表")
    found = {}
    for t in tables:
        i, j = t["fields"].index(code_field), t["fields"].index(amount_field)
        for row in t["data"]:
            code = str(row[i]).strip()
            if code not in codes:
                continue
            raw = str(row[j]).strip().replace(",", "")
            if not re.fullmatch(r"[0-9]+", raw) or code in found:
                raise ValueError(f"{venue} {day} {code} 成交金額缺漏或重複")
            # A numeric exchange-reported 0 is distinct from a blank or absent row.
            found[code] = int(raw)
    return found

def day_rows(day, codes, fetch=request_json):
    for endpoint, report in ((TWSE_DAILY, "ALLBUT0999"), (TWSE_DAILY, "ALL"),
                             (TWSE_DAILY_ALT, "ALLBUT0999")):
        try:
            main = parse_daily(fetch(endpoint, date=day.strftime("%Y%m%d"), type=report), day, "TWSE", codes)
            break
        except (OSError, ValueError) as exc:
            error = exc
    else:
        raise ValueError(f"TWSE {day} 盤後資料無法取得；保留上一版") from error
    try:
        otc = parse_daily(fetch(TPEX_DAILY, date=day.strftime("%Y/%m/%d")), day, "TPEx", codes)
    except (OSError, ValueError) as error:
        raise ValueError(f"TPEx {day} 盤後資料無法取得；保留上一版") from error
    overlap = main.keys() & otc.keys()
    missing = codes - (main.keys() | otc.keys())
    if overlap or missing:
        raise ValueError(f"{day} 官方成交金額缺漏 {sorted(missing)}／重複 {sorted(overlap)}；保留上一版")
    return [{"date": day, "stock": "TSE", "turnover_twd": 0}] + [
        {"date": day, "stock": code, "turnover_twd": amount}
        for code, amount in sorted({**main, **otc}.items())
    ]

def official_rows(as_of, codes, fetch=request_json):
    days = calendar(as_of, fetch)
    # Verify latest first, before requesting any older per-day tables.
    latest = day_rows(days[-1], codes, fetch)
    with ThreadPoolExecutor(max_workers=4) as pool:
        historical = pool.map(lambda day: day_rows(day, codes, fetch), days[:-1])
        return [row for rows in historical for row in rows] + latest
