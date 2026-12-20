"""Point-in-time share-basis validation and independent TDCC concentration."""
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

def number(value):
    try:
        x = Decimal(str(value).strip().replace(",", ""))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return x if x.is_finite() else None

def whole(value):
    x = number(value)
    return int(x) if x is not None and x == x.to_integral_value() else None

def parse_date(value):
    s = str(value).strip().replace("/", "-")
    if s.isdigit() and len(s) in (7, 8):
        return date(int(s[:-4]) + (1911 if len(s) == 7 else 0), int(s[-4:-2]), int(s[-2:]))
    return date.fromisoformat(s)

def concentration(rows):
    """Use same-date custody share counts; subtotal 16 is not a holding bucket."""
    dates = {parse_date(r["資料日期"]) for r in rows}
    if len(dates) != 1:
        raise ValueError("集保資料須為同一統計日")
    levels = {}
    for r in rows:
        level = whole(r["持股分級"])
        qty = whole(r["股數"])
        if level in levels or level is None or qty is None or (level != 16 and qty < 0):
            raise ValueError("集保級距重複或股數格式有誤")
        levels[level] = qty
    if not {12, 13, 14, 15, 17} <= levels.keys() or levels[17] <= 0:
        raise ValueError("集保資料缺 400 張級距或總股數")
    large = sum(levels[i] for i in range(12, 16))
    if large > levels[17]:
        raise ValueError("級距股數超過集保庫存總股數")
    return dates.pop(), 100 * large / levels[17]

def verified_row(row, stock, market_date, today, current_issued=None):
    upstream = urlsplit(str(row["source_url"]).strip())
    if upstream.scheme != "https" or not upstream.netloc or upstream.username or upstream.password:
        raise ValueError("自由流通股須附可追溯的 HTTPS 資料來源")
    if str(row["stock"]).strip() != stock or parse_date(row["date"]) != market_date:
        raise ValueError("自由流通股與行情須為同代號、同交易日")
    if market_date > today or parse_date(row["observed_date"]) > market_date:
        raise ValueError("資料公開日須不晚於行情交易日")
    effective = parse_date(row["effective_date"])
    if effective > market_date:
        raise ValueError("自由流通股資料尚未生效")
    issued, free = whole(row["issued_shares"]), whole(row["free_float_shares"])
    if issued is None or free is None or not 0 < free <= issued:
        raise ValueError("自由流通股須小於或等於已發行股數")
    if current_issued is not None and current_issued != issued:
        raise ValueError("已發行股數基準不同，可能遇到面額變更、分割或增減資")
    return free, issued

def metrics(close, volume, net, free):
    """Inputs are unadjusted same-session NT$/share and raw share counts."""
    p, v, k = number(close), whole(volume), whole(net)
    if p is None or p <= 0 or v is None or v < 0 or free <= 0:
        raise ValueError("收盤價、成交股數或自由流通股數無效")
    return {"float_cap": p*free, "turnover_pct": 100*v/free, "net_pct": None if k is None else 100*k/free}
