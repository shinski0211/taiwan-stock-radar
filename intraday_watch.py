#!/usr/bin/env python3
"""盤中監看骨架。

[intraday] 預設關閉；觀察名單與進場規則尚未定案，本檔不內建任何股票代號。
Architecture A 使用 GitHub Actions 無狀態 runner，動態 cache 只能盡力保存
去重狀態。正式環境較穩的做法是 radar-data 分支或 Architecture B 常駐行程。
遇到 HTTP 封鎖、429、驗證碼或機器人檢查時立即停止，不破解、不登入。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import tomllib
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import requests

from notifier import DISCLAIMER, send_alert, taipei_stamp

LOGGER = logging.getLogger("intraday_watch")
ROOT = Path(__file__).resolve().parent
DEFAULT_RULES = ROOT / "config" / "alert_rules.toml"


def _default_state() -> Path:
    from cache_paths import cache_file
    return cache_file("intraday_state.json")


TAIPEI = ZoneInfo("Asia/Taipei")
HEADERS = {"User-Agent": "Mozilla/5.0 (taiwan-stock-radar local preview)"}
QUOTE_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
BLOCK_MARKERS = (
    "captcha",
    "recaptcha",
    "驗證碼",
    "機器人",
    "robot",
    "just a moment",
    "access denied",
    "cf-browser-verification",
)


class QuoteFetchBlocked(Exception):
    """公開報價被封鎖、限流或要求驗證。"""


def now_taipei(moment: datetime | None = None) -> datetime:
    current = moment or datetime.now(TAIPEI)
    if current.tzinfo is None:
        return current.replace(tzinfo=TAIPEI)
    return current.astimezone(TAIPEI)


def load_intraday_config(path: Path | None = None) -> dict:
    source = Path(path) if path else DEFAULT_RULES
    payload = tomllib.loads(source.read_text(encoding="utf-8")) if source.exists() else {}
    section = dict(payload.get("intraday") or {})
    section.setdefault("enabled", False)
    section.setdefault("cooldown_minutes", 60)
    section.setdefault("max_quote_age_seconds", 900)
    section.setdefault("market_open", "09:00")
    section.setdefault("market_close", "13:30")
    section.setdefault("watchlist", [])
    section.setdefault("rules", [])
    return section


def parse_hhmm(value: str) -> time:
    hour, minute = str(value).split(":")[:2]
    return time(int(hour), int(minute))


def session_bounds(config: dict) -> tuple[time, time]:
    return parse_hhmm(config.get("market_open") or "09:00"), parse_hhmm(config.get("market_close") or "13:30")


def in_weekday_session(moment: datetime, config: dict) -> tuple[bool, str]:
    current = now_taipei(moment)
    if current.weekday() >= 5:
        return False, "非台股交易日（週末），略過盤中監看"
    open_at, close_at = session_bounds(config)
    clock = current.time().replace(second=0, microsecond=0)
    # 13:30 整仍算盤中；之後提早結束。秒數不影響「超過 13:30」的判斷。
    if current.time() > close_at:
        return False, f"已過 {config.get('market_close', '13:30')} 台北時間，盤中監看結束"
    if clock < open_at:
        return False, f"尚未到 {config.get('market_open', '09:00')} 台北時間，略過盤中監看"
    return True, "盤中時段"


def parse_quote_timestamp(value: Any, fallback_date: str | None = None) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"-", "—", "null", "None"}:
        return None
    candidates = [text]
    if fallback_date and " " not in text and "T" not in text:
        candidates.append(f"{fallback_date} {text}")
    for item in candidates:
        normalized = item.replace("/", "-")
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y%m%d %H:%M:%S",
            "%H:%M:%S",
            "%H:%M",
        ):
            try:
                parsed = datetime.strptime(normalized, fmt)
            except ValueError:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=TAIPEI)
            return parsed.astimezone(TAIPEI)
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=TAIPEI)
        return parsed.astimezone(TAIPEI)
    return None


def quote_gate(quote: dict, moment: datetime, config: dict) -> tuple[bool, str]:
    """檢查報價時間。缺失、無法解析、過期或不在盤中時段都略過推播。"""
    current = now_taipei(moment)
    raw = quote.get("quote_timestamp", quote.get("timestamp"))
    parsed = parse_quote_timestamp(raw, fallback_date=current.date().isoformat())
    if raw in (None, "") or (isinstance(raw, str) and not raw.strip()):
        return False, "報價時間缺失，略過推播"
    if parsed is None:
        return False, "報價時間無法解析，略過推播"
    open_at, close_at = session_bounds(config)
    if parsed.time() < open_at or parsed.time() > close_at:
        return False, "報價時間不在盤中時段，略過推播"
    age = (current - parsed).total_seconds()
    max_age = int(config.get("max_quote_age_seconds") or 900)
    if age > max_age:
        delay_min = age / 60.0
        return False, f"報價延遲（約 {delay_min:.1f} 分鐘），略過推播"
    if age < -60:
        return False, "報價時間晚於目前時間，略過推播"
    return True, "報價時間有效"


def _looks_blocked(response: requests.Response) -> bool:
    if response.status_code in {401, 403, 429, 503}:
        return True
    sample = (response.text or "")[:1200].lower()
    return any(marker in sample for marker in BLOCK_MARKERS)


def fetch_public_quotes(watchlist: list, getter: Callable | None = None) -> list[dict]:
    """抓取觀察名單的公開延遲報價。封鎖時立即停止。"""
    codes = []
    for item in watchlist or []:
        if isinstance(item, dict):
            code = str(item.get("code") or "").strip()
            market = str(item.get("market") or "上市")
        else:
            code = str(item).strip()
            market = "上市"
        if code:
            prefix = "otc" if market in {"上櫃", "tpex", "otc"} else "tse"
            suffix = "tw" if prefix == "tse" else "tw"
            codes.append((code, f"{prefix}_{code}.{suffix}"))
    if not codes:
        return []
    http_get = getter or requests.get
    query = "|".join(channel for _, channel in codes)
    response = http_get(
        QUOTE_URL,
        params={"ex_ch": query, "json": "1", "delay": "0"},
        headers=HEADERS,
        timeout=10,
    )
    if _looks_blocked(response):
        raise QuoteFetchBlocked(f"公開報價來源拒絕或要求驗證（HTTP {response.status_code}），停止抓取")
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        sample = (response.text or "")[:400].lower()
        if any(marker in sample for marker in BLOCK_MARKERS):
            raise QuoteFetchBlocked("公開報價來源要求驗證，停止抓取") from exc
        raise
    rows = payload.get("msgArray") or []
    quotes = []
    for row in rows:
        date_text = str(row.get("d") or "").strip()
        time_text = str(row.get("t") or "").strip()
        stamp = f"{date_text} {time_text}".strip()
        quotes.append({
            "code": str(row.get("c") or "").strip(),
            "name": str(row.get("n") or "").strip(),
            "price": row.get("z") or row.get("y"),
            "quote_timestamp": stamp,
            "source": "TWSE MIS 公開揭示",
        })
    return quotes


def state_path_from(cli_value: str | None = None) -> Path:
    raw = cli_value or os.environ.get("INTRADAY_STATE_PATH") or str(_default_state())
    return Path(raw)


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"alerts": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"alerts": {}}
    alerts = payload.get("alerts") if isinstance(payload, dict) else {}
    if not isinstance(alerts, dict):
        alerts = {}
    return {"alerts": alerts}


def save_state(path: Path, state: dict) -> None:
    safe = {"alerts": dict(state.get("alerts") or {})}
    text = json.dumps(safe, ensure_ascii=False, indent=2)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError:
        fallback = Path("/tmp") / "taiwan-stock-radar-cache" / path.name
        fallback.parent.mkdir(parents=True, exist_ok=True)
        fallback.write_text(text, encoding="utf-8")


def state_key(taipei_date: str, code: str, rule: str) -> str:
    return f"{taipei_date}|{code}|{rule}"


def prune_state(state: dict, taipei_date: str) -> dict:
    alerts = {}
    for key, value in (state.get("alerts") or {}).items():
        if str(key).startswith(f"{taipei_date}|"):
            alerts[key] = value
    return {"alerts": alerts}


def cooldown_allows(state: dict, key: str, moment: datetime, cooldown_minutes: int) -> bool:
    previous = (state.get("alerts") or {}).get(key)
    if not previous:
        return True
    stamped = parse_quote_timestamp(previous)
    if stamped is None:
        return True
    elapsed = now_taipei(moment) - stamped
    return elapsed >= timedelta(minutes=int(cooldown_minutes))


def mark_alert(state: dict, key: str, moment: datetime) -> None:
    state.setdefault("alerts", {})[key] = now_taipei(moment).isoformat()


def evaluate_configured_rules(quotes: list[dict], rules: list) -> list[dict]:
    """規則尚未定案。空規則不產生任何訊號，也不臆造條件。"""
    if not rules:
        return []
    hits = []
    quote_by_code = {str(item.get("code")): item for item in quotes}
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        name = str(rule.get("name") or rule.get("id") or "").strip()
        code = str(rule.get("code") or "").strip()
        if not name or not code:
            continue
        quote = quote_by_code.get(code)
        if not quote:
            continue
        hits.append({
            "code": code,
            "rule": name,
            "quote": quote,
            "title": f"{quote.get('name') or code} {code} {name}",
        })
    return hits


def run_watch(
    *,
    moment: datetime | None = None,
    rules_path: Path | None = None,
    state_file: Path | None = None,
    fetch_quotes: Callable | None = None,
    send: Callable | None = None,
) -> dict:
    current = now_taipei(moment)
    config = load_intraday_config(rules_path)
    report = {
        "ok": True,
        "skipped": False,
        "status": "",
        "delayed": [],
        "sent": [],
        "suppressed": [],
        "blocked": False,
    }

    if not config.get("enabled", False):
        report.update(skipped=True, status="[intraday] enabled = false，略過盤中監看")
        LOGGER.info(report["status"])
        return report

    allowed, reason = in_weekday_session(current, config)
    if not allowed:
        report.update(skipped=True, status=reason)
        LOGGER.info(reason)
        return report

    watchlist = list(config.get("watchlist") or [])
    rules = list(config.get("rules") or [])
    if not watchlist:
        report.update(skipped=True, status="觀察名單尚未設定，略過盤中監看")
        LOGGER.info(report["status"])
        return report
    if not rules:
        report.update(skipped=True, status="盤中規則尚未定案，略過盤中監看")
        LOGGER.info(report["status"])
        return report

    fetcher = fetch_quotes or fetch_public_quotes
    try:
        quotes = fetcher(watchlist)
    except QuoteFetchBlocked as exc:
        report.update(ok=False, skipped=True, blocked=True, status=str(exc))
        LOGGER.error(report["status"])
        return report

    path = Path(state_file) if state_file else state_path_from()
    taipei_date = current.date().isoformat()
    # Architecture A runner 無狀態；此 JSON 僅供同日去重，跨日會重設。
    state = prune_state(load_state(path), taipei_date)
    sender = send or send_alert
    cooldown = int(config.get("cooldown_minutes") or 60)

    fresh_quotes = []
    for quote in quotes:
        ok, status = quote_gate(quote, current, config)
        if not ok:
            label = {
                "code": quote.get("code"),
                "status": status,
                "delayed": "延遲" in status or "缺失" in status or "無法解析" in status,
            }
            report["delayed"].append(label)
            LOGGER.info("%s %s", quote.get("code") or "?", status)
            continue
        fresh_quotes.append(quote)

    hits = evaluate_configured_rules(fresh_quotes, rules)
    for hit in hits:
        key = state_key(taipei_date, hit["code"], hit["rule"])
        if not cooldown_allows(state, key, current, cooldown):
            report["suppressed"].append(key)
            LOGGER.info("冷卻中，略過重複通知 %s", key)
            continue
        quote = hit["quote"]
        stamp = quote.get("quote_timestamp") or taipei_stamp(current)
        body = f"{hit['title']}\n{DISCLAIMER}"
        result = sender(
            body,
            quote_timestamp=str(stamp),
            data_source=str(quote.get("source") or "公開報價"),
        )
        report["sent"].append({"key": key, "result": result})
        if result.get("ok") or result.get("dry_run") or result.get("skipped"):
            mark_alert(state, key, current)

    save_state(path, state)
    report["status"] = "盤中監看完成"
    if report["delayed"]:
        report["status"] = "盤中監看完成（含延遲或無效報價，已略過推播）"
    LOGGER.info(report["status"])
    return report


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="盤中監看（預設關閉，dry-run）")
    parser.add_argument("--rules", default=str(DEFAULT_RULES))
    parser.add_argument("--state-path", default="")
    args = parser.parse_args(argv)
    state_file = state_path_from(args.state_path or None)
    report = run_watch(rules_path=Path(args.rules), state_file=state_file)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report.get("ok") or report.get("skipped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
