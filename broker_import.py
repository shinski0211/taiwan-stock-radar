"""Parse official TWSE / TPEx broker daily-report files the user downloaded.

The official sites require a graphic captcha or a robot check. This module
never talks to those sites. It only reads files the user already has.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from engine import branch

SCHEMA = ['date', 'stock', 'broker', 'buy_qty', 'sell_qty', 'buy_price', 'sell_price', 'available_date']
MAX_FILES = 40
MAX_FILE_BYTES = 12 * 1024 * 1024
MAX_ZIP_MEMBERS = 80

SOURCE_NOTE = (
    '目前沒有可合法自動下載的免費分點成交來源。'
    '證交所買賣日報表查詢要圖形驗證碼，櫃買中心每一檔下載前要驗證非機器人，'
    '兩邊使用條款都禁止未經同意的自動化擷取。'
    '請在自己的瀏覽器完成官方查詢後，把下載的原始 CSV（可一次多檔）放到本頁。'
    '資料只供你自己使用，官方也寫明不得逕自散布或販售。'
)

DOWNLOAD_STEPS = [
    '上市：開啟 https://bsr.twse.com.tw/bshtm/ ，輸入證券代號與圖形驗證碼，下載「代號.CSV」。頁面上的「資料日期」請填到下方日期欄。',
    '上櫃：開啟櫃買中心「券商買賣證券日報表查詢系統」，通過非機器人驗證後下載 CSV（BIG5 或 UTF-8 都可以）。',
    '可一次選多個原始檔，不必先改編碼或欄位。若檔名只有股票代號、檔內沒有日期，就用你填的交易日。',
    '本程式不會破解驗證碼、不會代你查詢官方網站，也不使用付費 FinMind 分點資料。',
]

STORAGE_NOTE = (
    '網頁預覽跑在無狀態環境，伺服器不會長期保存你上傳的分點資料。'
    '匯入結果會留在這個瀏覽器的 IndexedDB；請另外下載轉換後的 CSV，換裝置或清掉瀏覽器資料後再上傳即可還原。'
    '請勿把真實分點資料提交到 git。'
)

HEADER_ALIASES = {
    'date': ('交易日期', '日期', '成交日期', '資料日期', 'date'),
    'stock': ('證券代號', '股票代號', '股票代碼', '代號', 'stock', 'stock_id'),
    'broker_id': ('券商代號', '證券商代號', '證券商代碼', 'broker_id', 'securities_trader_id'),
    'broker': ('券商名稱', '證券商名稱', '證券商', '券商', 'broker', 'securities_trader'),
    'price': ('成交單價', '單價', '成交價格', '價格', 'price'),
    'buy': ('買進股數', '買進數量', '買進', '買股數', 'buy_qty', 'buy'),
    'sell': ('賣出股數', '賣出數量', '賣出', '賣股數', 'sell_qty', 'sell'),
    'buy_price': ('buy_price', '買進均價', '買進價格'),
    'sell_price': ('sell_price', '賣出均價', '賣出價格'),
}

STOCK_RE = re.compile(r'(?<!\d)(\d{4,6}[A-Z]?)(?!\d)', re.I)
DATE_RE = re.compile(
    r'(?:'
    r'(?P<y1>20\d{2})[/\-](?P<m1>\d{1,2})[/\-](?P<d1>\d{1,2})'
    r'|(?P<y2>20\d{2})(?P<m2>\d{2})(?P<d2>\d{2})'
    r'|(?P<roc>1[0-2]\d)[/\-年](?P<m3>\d{1,2})[/\-月](?P<d3>\d{1,2})'
    r'|(?P<roc2>1[0-2]\d)(?P<m4>\d{2})(?P<d4>\d{2})'
    r')'
)


class BrokerImportError(ValueError):
    pass


def latest_session_date(today=None):
    anchor = today or datetime.now(ZoneInfo('Asia/Taipei')).date()
    cursor = anchor
    while cursor.weekday() >= 5:
        cursor -= timedelta(days=1)
    return cursor.isoformat()


def empty_frame():
    return pd.DataFrame(columns=SCHEMA)


def decode_bytes(raw: bytes) -> str:
    if raw.startswith(b'\xff\xfe') or raw.startswith(b'\xfe\xff'):
        return raw.decode('utf-16')
    for encoding in ('utf-8-sig', 'utf-8', 'cp950', 'big5', 'big5hkscs'):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode('cp950', errors='replace')


def _clean_cell(value) -> str:
    text = str(value or '').strip().replace('\ufeff', '').replace('\u3000', ' ')
    if text.startswith('="') and text.endswith('"'):
        text = text[2:-1]
    return text.strip().strip('"').strip()


def _norm(value) -> str:
    return ''.join(_clean_cell(value).split())


def _parse_number(value) -> float:
    text = _clean_cell(value).replace(',', '').replace('，', '')
    if text in {'', '-', '--', '---', '－', 'None', 'nan', 'NaN'}:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def parse_date(value) -> str | None:
    text = _clean_cell(value)
    if not text:
        return None
    match = DATE_RE.search(text.replace('.', '/'))
    if not match:
        return None
    if match.group('y1'):
        year, month, day = int(match.group('y1')), int(match.group('m1')), int(match.group('d1'))
    elif match.group('y2'):
        year, month, day = int(match.group('y2')), int(match.group('m2')), int(match.group('d2'))
    elif match.group('roc'):
        year, month, day = int(match.group('roc')) + 1911, int(match.group('m3')), int(match.group('d3'))
    else:
        year, month, day = int(match.group('roc2')) + 1911, int(match.group('m4')), int(match.group('d4'))
    try:
        return datetime(year, month, day).date().isoformat()
    except ValueError:
        return None


def parse_stock(value) -> str | None:
    text = _clean_cell(value).upper().replace('.TW', '').replace('.TWO', '')
    match = STOCK_RE.search(text)
    return match.group(1) if match else None


def _looks_like_html(text: str) -> bool:
    head = text.lstrip()[:400].lower()
    return '<html' in head or '<!doctype' in head or 'captcha' in head or '驗證碼' in text[:400]


def _split_broker(value: str) -> tuple[str, str]:
    text = _clean_cell(value)
    match = re.match(r'^([0-9A-Za-z]{3,5})\s*(.+)$', text)
    if match and match.group(2).strip():
        return match.group(1).upper(), match.group(2).strip()
    return '', text


def _broker_label(broker_id: str, broker_name: str) -> str:
    broker_id = _clean_cell(broker_id)
    broker_name = _clean_cell(broker_name)
    if broker_id and broker_name:
        if broker_name.startswith(broker_id):
            return broker_name
        return f'{broker_id} {broker_name}'
    return broker_name or broker_id


def _alias_map(header: list[str]) -> dict[str, int]:
    found = {}
    normalized = [_norm(cell) for cell in header]
    for field, aliases in HEADER_ALIASES.items():
        alias_set = {_norm(alias) for alias in aliases}
        for idx, name in enumerate(normalized):
            if name in alias_set and field not in found:
                found[field] = idx
                break
    return found


def _header_index(rows: list[list[str]]) -> int | None:
    buy_aliases = {_norm(alias) for alias in HEADER_ALIASES['buy']}
    sell_aliases = {_norm(alias) for alias in HEADER_ALIASES['sell']}
    price_aliases = {_norm(alias) for alias in HEADER_ALIASES['price'] + HEADER_ALIASES['buy_price']}
    broker_aliases = {_norm(alias) for alias in HEADER_ALIASES['broker'] + HEADER_ALIASES['broker_id']}
    schema_needed = {'date', 'stock', 'broker', 'buy_qty', 'sell_qty'}
    for idx, row in enumerate(rows[:40]):
        names = {_norm(cell) for cell in row if _norm(cell)}
        if schema_needed.issubset({_clean_cell(cell).lower() for cell in row} | names):
            return idx
        if (names & buy_aliases) and (names & sell_aliases) and ((names & price_aliases) or (names & broker_aliases)):
            return idx
    return None


def _scan_meta(rows: list[list[str]], filename: str, fallback_date: str | None, fallback_stock: str | None):
    stock = parse_stock(Path(filename).stem) or fallback_stock
    date = parse_date(Path(filename).stem) or fallback_date
    stock_name = ''
    for row in rows[:12]:
        joined = ' '.join(_clean_cell(cell) for cell in row)
        if not date:
            date = parse_date(joined) or date
        cells = [_clean_cell(cell) for cell in row]
        for i, cell in enumerate(cells):
            key = _norm(cell)
            nxt = cells[i + 1] if i + 1 < len(cells) else ''
            if key in {'股票代碼', '股票代號', '證券代號', '代號'} and parse_stock(nxt):
                stock = parse_stock(nxt)
            if key in {'股票名稱', '證券名稱', '名稱'} and nxt:
                stock_name = nxt
            if key in {'交易日期', '資料日期', '日期'} and parse_date(nxt or cell):
                date = parse_date(nxt or cell)
        if not stock:
            maybe = parse_stock(joined)
            if maybe and ('股票' in joined or '證券' in joined or '代號' in joined):
                stock = maybe
    return date, stock, stock_name


def _read_rows(text: str) -> list[list[str]]:
    sample = text[:4096]
    dialect = csv.excel
    if sample.count('|') > sample.count(',') and sample.count('|') > sample.count('\t'):
        dialect = csv.excel
        reader = csv.reader(io.StringIO(text), delimiter='|')
    elif sample.count('\t') > sample.count(','):
        reader = csv.reader(io.StringIO(text), delimiter='\t')
    else:
        reader = csv.reader(io.StringIO(text), dialect=dialect)
    return [[_clean_cell(cell) for cell in row] for row in reader]


def _is_schema_header(header: list[str]) -> bool:
    names = {_clean_cell(cell).lower() for cell in header}
    return {'date', 'stock', 'broker', 'buy_qty', 'sell_qty'}.issubset(names)


def _price_groups(header: list[str]) -> list[tuple[int | None, int, int, int, int | None]]:
    names = [_norm(cell) for cell in header]
    broker_aliases = {_norm(alias) for alias in HEADER_ALIASES['broker']}
    id_aliases = {_norm(alias) for alias in HEADER_ALIASES['broker_id']}
    price_aliases = {_norm(alias) for alias in HEADER_ALIASES['price']}
    buy_aliases = {_norm(alias) for alias in HEADER_ALIASES['buy']}
    sell_aliases = {_norm(alias) for alias in HEADER_ALIASES['sell']}
    groups = []
    idx = 0
    while idx < len(names):
        name = names[idx]
        if name in broker_aliases or name in id_aliases:
            window = names[idx:idx + 6]
            price_off = next((offset for offset, item in enumerate(window) if item in price_aliases), None)
            buy_off = next((offset for offset, item in enumerate(window) if item in buy_aliases), None)
            sell_off = next((offset for offset, item in enumerate(window) if item in sell_aliases), None)
            if price_off is not None and buy_off is not None and sell_off is not None:
                id_idx = idx if name in id_aliases else None
                broker_idx = idx if name in broker_aliases else None
                if name in id_aliases and idx + 1 < len(names) and names[idx + 1] in broker_aliases:
                    broker_idx = idx + 1
                groups.append((id_idx, broker_idx if broker_idx is not None else idx, idx + price_off, idx + buy_off, idx + sell_off))
                idx += max(price_off, buy_off, sell_off) + 1
                continue
        idx += 1
    return groups


def _rows_from_schema(header, data_rows, filename, fallback_date, fallback_stock):
    index = {_clean_cell(name).lower(): i for i, name in enumerate(header)}
    records = []
    for row in data_rows:
        def cell(key, default=''):
            pos = index.get(key)
            if pos is None or pos >= len(row):
                return default
            return row[pos]

        stock = parse_stock(cell('stock')) or fallback_stock or parse_stock(Path(filename).stem)
        date = parse_date(cell('date')) or fallback_date
        broker = _clean_cell(cell('broker'))
        if not stock or not date or not broker:
            continue
        buy_qty = _parse_number(cell('buy_qty'))
        sell_qty = _parse_number(cell('sell_qty'))
        buy_price = _parse_number(cell('buy_price'))
        sell_price = _parse_number(cell('sell_price'))
        records.append({
            'date': date,
            'stock': stock,
            'broker': broker,
            'buy_qty': buy_qty,
            'sell_qty': sell_qty,
            'buy_price': buy_price,
            'sell_price': sell_price,
            'price': 0.0,
            'level': False,
        })
    return records


def _rows_from_official(header, data_rows, date, stock):
    groups = _price_groups(header)
    aliases = _alias_map(header)
    records = []
    stock_idx = aliases.get('stock')
    date_idx = aliases.get('date')
    if not groups and 'broker' in aliases and 'buy' in aliases and 'sell' in aliases:
        groups = [(
            aliases.get('broker_id'),
            aliases['broker'],
            aliases.get('price', aliases['buy']),
            aliases['buy'],
            aliases['sell'],
        )]
    if not groups:
        raise BrokerImportError('找不到官方日報的券商／價格／買賣股數欄位。')
    aggregated = 'buy_qty' in {_clean_cell(cell).lower() for cell in header}
    for row in data_rows:
        row_stock = parse_stock(row[stock_idx]) if stock_idx is not None and stock_idx < len(row) else stock
        row_date = parse_date(row[date_idx]) if date_idx is not None and date_idx < len(row) else date
        if not row_stock or not row_date:
            continue
        for id_idx, broker_idx, price_idx, buy_idx, sell_idx in groups:
            broker_id = row[id_idx] if id_idx is not None and id_idx < len(row) else ''
            broker_name = row[broker_idx] if broker_idx < len(row) else ''
            if not broker_id and broker_name:
                split_id, split_name = _split_broker(broker_name)
                broker_id, broker_name = split_id or broker_id, split_name or broker_name
            label = _broker_label(broker_id, broker_name)
            if not label or _norm(label) in {'券商', '證券商', '合計', '總計'}:
                continue
            buy_qty = _parse_number(row[buy_idx] if buy_idx < len(row) else 0)
            sell_qty = _parse_number(row[sell_idx] if sell_idx < len(row) else 0)
            price = _parse_number(row[price_idx] if price_idx < len(row) else 0)
            if buy_qty <= 0 and sell_qty <= 0:
                continue
            buy_price = price
            sell_price = price
            if aggregated:
                buy_price = _parse_number(row[aliases['buy_price']]) if 'buy_price' in aliases and aliases['buy_price'] < len(row) else price
                sell_price = _parse_number(row[aliases['sell_price']]) if 'sell_price' in aliases and aliases['sell_price'] < len(row) else price
            records.append({
                'date': row_date,
                'stock': row_stock,
                'broker': label,
                'buy_qty': buy_qty,
                'sell_qty': sell_qty,
                'buy_price': buy_price,
                'sell_price': sell_price,
                'price': price,
                'level': not aggregated,
            })
    return records


def _aggregate(records: list[dict]) -> pd.DataFrame:
    if not records:
        return empty_frame()
    frame = pd.DataFrame(records)
    rows = []
    for (date, stock, broker), part in frame.groupby(['date', 'stock', 'broker'], sort=False):
        buy_qty = float(part['buy_qty'].sum())
        sell_qty = float(part['sell_qty'].sum())
        if part['level'].any():
            buy_price = _weighted(part, 'buy_qty')
            sell_price = _weighted(part, 'sell_qty')
        else:
            buy_price = float(part['buy_price'].iloc[-1] or 0)
            sell_price = float(part['sell_price'].iloc[-1] or 0)
        rows.append({
            'date': date,
            'stock': stock,
            'broker': broker,
            'buy_qty': buy_qty,
            'sell_qty': sell_qty,
            'buy_price': buy_price,
            'sell_price': sell_price,
            'available_date': date,
        })
    out = pd.DataFrame(rows)
    return out[SCHEMA].sort_values(['date', 'stock', 'broker']).reset_index(drop=True)


def _weighted(part: pd.DataFrame, qty_col: str) -> float:
    traded = part[part[qty_col] > 0]
    priced = traded[traded['price'] > 0] if 'price' in traded else traded
    qty = priced[qty_col].sum() if not priced.empty else 0
    if qty <= 0:
        fallback = traded[qty_col].sum()
        if fallback <= 0:
            return 0.0
        prices = traded['buy_price'] if qty_col == 'buy_qty' else traded['sell_price']
        return float((prices * traded[qty_col]).sum() / fallback)
    return float((priced['price'] * priced[qty_col]).sum() / qty)


def parse_report_bytes(raw: bytes, filename: str = '', fallback_date: str | None = None, fallback_stock: str | None = None) -> dict:
    if not raw:
        raise BrokerImportError(f'{filename or "檔案"} 是空的。')
    if len(raw) > MAX_FILE_BYTES:
        raise BrokerImportError(f'{filename or "檔案"} 超過 {MAX_FILE_BYTES // (1024 * 1024)} MB。')
    text = decode_bytes(raw)
    if _looks_like_html(text):
        raise BrokerImportError(f'{filename or "檔案"} 看起來是網頁而不是日報 CSV。請在官方網站完成驗證後重新下載原始檔。')
    rows = [row for row in _read_rows(text) if any(_clean_cell(cell) for cell in row)]
    if not rows:
        raise BrokerImportError(f'{filename or "檔案"} 沒有可讀的資料列。')
    header_idx = _header_index(rows)
    if header_idx is None:
        # Paid shop / some TPEx dumps start with a date stamp instead of a header.
        first = rows[0]
        if first and parse_date(first[0]) and len(rows) > 1:
            date = parse_date(first[0])
            body = rows[1:]
            width = max(len(row) for row in body)
            if width >= 6:
                header = ['證券代號', '證券商代號', '證券商名稱', '成交價格', '買進股數', '賣出股數'][:width]
                records = _rows_from_official(header, body, date or fallback_date, fallback_stock)
                frame = _aggregate(records)
                if frame.empty:
                    raise BrokerImportError(f'{filename or "檔案"} 解析後沒有有效分點資料。')
                return _result(filename, frame, date, None, '')
        raise BrokerImportError(f'{filename or "檔案"} 不是可辨識的券商買賣日報或轉換後 CSV。')

    header = rows[header_idx]
    data_rows = rows[header_idx + 1:]
    date, stock, stock_name = _scan_meta(rows, filename, fallback_date, fallback_stock)
    if _is_schema_header(header):
        records = _rows_from_schema(header, data_rows, filename, fallback_date or date, fallback_stock or stock)
    else:
        if not stock:
            raise BrokerImportError(f'{filename or "檔案"} 無法判斷股票代號。請使用官方原始檔名（例如 2330.csv），或確認檔內有證券代號。')
        if not date:
            raise BrokerImportError(f'{filename or "檔案"} 沒有交易日。證交所 CSV 通常不含日期，請填寫官方頁面上的資料日期。')
        records = _rows_from_official(header, data_rows, date, stock)
    frame = _aggregate(records)
    if frame.empty:
        raise BrokerImportError(f'{filename or "檔案"} 解析後沒有有效分點資料。')
    stocks = sorted(frame['stock'].astype(str).unique())
    dates = sorted(frame['date'].astype(str).unique())
    return _result(filename, frame, dates[0] if dates else date, stocks[0] if len(stocks) == 1 else None, stock_name)


def _result(filename, frame, date, stock, stock_name):
    return {
        'filename': filename,
        'date': date,
        'stock': stock,
        'stock_name': stock_name,
        'rows': frame,
        'row_count': int(len(frame)),
        'branch_count': int(frame['broker'].nunique()) if not frame.empty else 0,
    }


def _zip_members(raw: bytes) -> list[tuple[str, bytes]]:
    members = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = Path(info.filename).name
            if name.startswith('.') or name.startswith('__'):
                continue
            if not name.lower().endswith(('.csv', '.txt')):
                continue
            members.append((name, archive.read(info)))
            if len(members) > MAX_ZIP_MEMBERS:
                raise BrokerImportError(f'ZIP 內超過 {MAX_ZIP_MEMBERS} 個 CSV。')
    if not members:
        raise BrokerImportError('ZIP 裡沒有 CSV。')
    return members


def parse_uploads(files: list[tuple[str, bytes]], fallback_date: str | None = None) -> dict:
    if not files:
        raise BrokerImportError('請選擇至少一個官方日報 CSV。')
    if len(files) > MAX_FILES:
        raise BrokerImportError(f'一次最多 {MAX_FILES} 個檔案。')
    fallback_date = parse_date(fallback_date) if fallback_date else None
    parsed = []
    errors = []
    expanded = []
    for name, raw in files:
        lower = name.lower()
        try:
            if lower.endswith('.zip'):
                expanded.extend(_zip_members(raw))
            else:
                expanded.append((name, raw))
        except BrokerImportError as exc:
            errors.append(str(exc))
        except zipfile.BadZipFile:
            errors.append(f'{name} 不是有效的 ZIP。')
    if len(expanded) > MAX_FILES:
        raise BrokerImportError(f'一次最多 {MAX_FILES} 個 CSV。')
    frames = []
    for name, raw in expanded:
        try:
            item = parse_report_bytes(raw, name, fallback_date=fallback_date)
            frames.append(item['rows'])
            parsed.append({
                'filename': item['filename'],
                'date': item['date'],
                'stock': item['stock'],
                'stock_name': item['stock_name'],
                'row_count': item['row_count'],
                'branch_count': item['branch_count'],
            })
        except BrokerImportError as exc:
            errors.append(str(exc))
    if not frames:
        raise BrokerImportError('；'.join(errors) or '沒有成功匯入的檔案。')
    frame = merge_frames(frames)
    return {
        'ok': True,
        'files': parsed,
        'errors': errors,
        'inventory': inventory(frame),
        'rows': frame_records(frame),
        'frame': frame,
    }


def merge_frames(frames: list[pd.DataFrame]) -> pd.DataFrame:
    valid = [frame for frame in frames if frame is not None and not frame.empty]
    if not valid:
        return empty_frame()
    merged = pd.concat(valid, ignore_index=True)
    merged = merged.drop_duplicates(['date', 'stock', 'broker'], keep='last')
    return merged[SCHEMA].sort_values(['date', 'stock', 'broker']).reset_index(drop=True)


def frame_from_records(rows) -> pd.DataFrame:
    if not rows:
        return empty_frame()
    frame = pd.DataFrame(rows)
    for column in SCHEMA:
        if column not in frame.columns:
            frame[column] = '' if column in {'date', 'stock', 'broker', 'available_date'} else 0
    for column in ('buy_qty', 'sell_qty', 'buy_price', 'sell_price'):
        frame[column] = pd.to_numeric(frame[column], errors='coerce').fillna(0)
    frame['date'] = frame['date'].astype(str).str.slice(0, 10)
    frame['stock'] = frame['stock'].astype(str).str.strip()
    frame['broker'] = frame['broker'].astype(str).str.strip()
    frame['available_date'] = frame['available_date'].replace('', pd.NA).fillna(frame['date']).astype(str).str.slice(0, 10)
    frame = frame[(frame['stock'] != '') & (frame['broker'] != '') & (frame['date'] != '')]
    return merge_frames([frame[SCHEMA]])


def frame_records(frame: pd.DataFrame) -> list[dict]:
    if frame is None or frame.empty:
        return []
    rows = []
    for item in frame[SCHEMA].to_dict(orient='records'):
        rows.append({
            'date': str(item['date'])[:10],
            'stock': str(item['stock']),
            'broker': str(item['broker']),
            'buy_qty': float(item['buy_qty']),
            'sell_qty': float(item['sell_qty']),
            'buy_price': float(item['buy_price']),
            'sell_price': float(item['sell_price']),
            'available_date': str(item.get('available_date') or item['date'])[:10],
        })
    return rows


def inventory(frame: pd.DataFrame) -> dict:
    if frame is None or frame.empty:
        return {
            'stocks': [],
            'dates': [],
            'brokers': [],
            'row_count': 0,
            'stock_count': 0,
            'date_count': 0,
            'branch_count': 0,
        }
    stocks = sorted(frame['stock'].astype(str).unique())
    dates = sorted(frame['date'].astype(str).str.slice(0, 10).unique())
    brokers = sorted(frame['broker'].astype(str).unique())
    return {
        'stocks': stocks,
        'dates': dates,
        'brokers': brokers,
        'row_count': int(len(frame)),
        'stock_count': len(stocks),
        'date_count': len(dates),
        'branch_count': len(brokers),
    }


def ranking(frame: pd.DataFrame, stock: str | None = None, date: str | None = None, limit: int = 20) -> dict:
    if frame is None or frame.empty:
        return {'stock': stock, 'date': date, 'buy': [], 'sell': [], 'rows': []}
    view = frame.copy()
    if stock:
        view = view[view['stock'].astype(str) == str(stock)]
    if date:
        view = view[view['date'].astype(str).str.slice(0, 10) == str(date)[:10]]
    if view.empty:
        return {'stock': stock, 'date': date, 'buy': [], 'sell': [], 'rows': []}
    view = view.copy()
    view['buy_amount'] = view['buy_price'] * view['buy_qty']
    view['sell_amount'] = view['sell_price'] * view['sell_qty']
    grouped = view.groupby('broker', as_index=False)[['buy_qty', 'sell_qty', 'buy_amount', 'sell_amount']].sum()
    grouped['buy_price'] = grouped.apply(lambda row: float(row['buy_amount'] / row['buy_qty']) if row['buy_qty'] else 0.0, axis=1)
    grouped['sell_price'] = grouped.apply(lambda row: float(row['sell_amount'] / row['sell_qty']) if row['sell_qty'] else 0.0, axis=1)
    grouped['net_qty'] = grouped['buy_qty'] - grouped['sell_qty']
    grouped['net_lots'] = grouped['net_qty'] / 1000
    grouped = grouped.sort_values(['net_qty', 'broker'], ascending=[False, True])
    records = grouped.to_dict(orient='records')
    buy = [row for row in records if row['net_qty'] > 0][:limit]
    sell = [row for row in records if row['net_qty'] < 0]
    sell = sorted(sell, key=lambda row: row['net_qty'])[:limit]
    return {
        'stock': stock or (view['stock'].iloc[0] if view['stock'].nunique() == 1 else None),
        'date': date or (str(view['date'].iloc[0])[:10] if view['date'].nunique() == 1 else None),
        'buy': buy,
        'sell': sell,
        'rows': records,
    }


def branch_estimate(frame: pd.DataFrame, broker: str, fee: float = 0.001425, tax: float = 0.003) -> pd.DataFrame:
    if frame is None or frame.empty or not broker:
        return pd.DataFrame()
    return branch(frame, broker, fee, tax)


def analyze(frame: pd.DataFrame, stock: str | None = None, date: str | None = None, broker: str | None = None, fee: float = 0.001425, tax: float = 0.003) -> dict:
    inv = inventory(frame)
    chosen_stock = stock or (inv['stocks'][0] if inv['stocks'] else None)
    chosen_date = date or (inv['dates'][-1] if inv['dates'] else None)
    ranks = ranking(frame, chosen_stock, chosen_date)
    brokers_for_stock = []
    if frame is not None and not frame.empty and chosen_stock:
        brokers_for_stock = sorted(frame.loc[frame['stock'].astype(str) == str(chosen_stock), 'broker'].astype(str).unique())
    chosen_broker = broker or (ranks['buy'][0]['broker'] if ranks['buy'] else (brokers_for_stock[0] if brokers_for_stock else None))
    estimate = branch_estimate(frame, chosen_broker, fee, tax) if chosen_broker else pd.DataFrame()
    if chosen_stock and not estimate.empty and '股票' in estimate.columns:
        estimate = estimate[estimate['股票'].astype(str) == str(chosen_stock)]
    return {
        'ok': True,
        'inventory': inv,
        'stock': chosen_stock,
        'date': chosen_date,
        'broker': chosen_broker,
        'brokers': brokers_for_stock or inv['brokers'],
        'ranking': ranks,
        'estimate': estimate.to_dict(orient='records') if estimate is not None and not estimate.empty else [],
        'storage_note': STORAGE_NOTE,
        'source_note': SOURCE_NOTE,
    }


def to_csv_bytes(frame: pd.DataFrame) -> bytes:
    out = empty_frame() if frame is None or frame.empty else frame[SCHEMA]
    return out.to_csv(index=False).encode('utf-8-sig')
