#!/usr/bin/env python3
"""Discord Webhook 發送。

只使用環境變數與 requests.post，不引入額外 SDK。
預設 dry-run：不發出任何 HTTP 請求。完整 Webhook URL（含 ID 與 token）
不得出現在日誌、預覽、回傳值或例外訊息。
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

import requests

LOGGER = logging.getLogger("notifier")
TAIPEI = ZoneInfo("Asia/Taipei")
CONTENT_LIMIT = 2000
HTTP_TIMEOUT = 10
MAX_RETRIES = 3  # 首次失敗後最多再試 3 次（合計最多 4 次請求）
MASK = "[已遮蔽 Discord Webhook]"
DISCLAIMER = "這是盤中觀察整理，非投資建議。"
WEBHOOK_PATH_RE = re.compile(
    r"(?:https?://)?(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/webhooks/[^\s\"'<>]+",
    re.IGNORECASE,
)
WEBHOOK_ID_TOKEN_RE = re.compile(r"/api/webhooks/[^/\s\"'<>]+/[^/\s\"'<>]+", re.IGNORECASE)


class NotifyError(Exception):
    """發送失敗。訊息已遮蔽 Webhook。"""


def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name, default) or "").strip()


def alert_channel() -> str:
    value = _env("ALERT_CHANNEL", "discord").lower()
    return value or "discord"


def is_dry_run() -> bool:
    # 只有明確寫成 false 才允許真正送出。
    return _env("ALERT_DRY_RUN", "true").lower() != "false"


def webhook_url() -> str:
    return _env("DISCORD_WEBHOOK_URL")


def thread_id() -> str:
    return _env("DISCORD_THREAD_ID")


def _secret_fragments(url: str) -> list[str]:
    fragments: list[str] = []
    if not url:
        return fragments
    fragments.append(url)
    parsed = urlparse(url)
    if parsed.path:
        fragments.append(parsed.path)
    queryless = urlunparse(parsed._replace(query="", fragment=""))
    if queryless:
        fragments.append(queryless)
    parts = [part for part in parsed.path.split("/") if part]
    if "webhooks" in parts:
        index = parts.index("webhooks")
        webhook_id = parts[index + 1] if index + 1 < len(parts) else ""
        token = parts[index + 2] if index + 2 < len(parts) else ""
        if webhook_id:
            fragments.append(webhook_id)
        if token:
            fragments.append(token)
        if webhook_id and token:
            fragments.append(f"/api/webhooks/{webhook_id}/{token}")
            fragments.append(f"{webhook_id}/{token}")
    thread = thread_id()
    if thread:
        fragments.append(f"thread_id={thread}")
    # 長字串先替換，避免短片段先被換掉後殘留。
    unique = []
    for item in fragments:
        text = str(item).strip()
        if text and text not in unique:
            unique.append(text)
    unique.sort(key=len, reverse=True)
    return unique


def mask_secrets(text: Any, url: str | None = None) -> str:
    """把完整 Webhook URL、ID、token 與 thread_id 查詢字串換成遮蔽標記。"""
    masked = "" if text is None else str(text)
    target = webhook_url() if url is None else str(url or "")
    for fragment in _secret_fragments(target):
        if fragment:
            masked = masked.replace(fragment, MASK)
    masked = WEBHOOK_PATH_RE.sub(MASK, masked)
    masked = WEBHOOK_ID_TOKEN_RE.sub("/api/webhooks/" + MASK, masked)
    return masked


def taipei_stamp(moment: datetime | None = None) -> str:
    current = moment or datetime.now(TAIPEI)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TAIPEI)
    else:
        current = current.astimezone(TAIPEI)
    return current.strftime("%Y-%m-%d %H:%M 台北時間")


def format_alert_content(
    body: str,
    *,
    quote_timestamp: str | None = None,
    data_source: str | None = None,
    disclaimer: str | None = None,
) -> str:
    """組成 Discord content，超過 2000 字時保留報價時間、資料來源與結尾聲明。"""
    footer = (disclaimer or DISCLAIMER).strip()
    if "非投資建議" not in footer:
        footer = f"{footer}非投資建議。"
    header_lines = []
    if quote_timestamp:
        header_lines.append(f"報價時間：{quote_timestamp}")
    if data_source:
        header_lines.append(f"資料來源：{data_source}")
    header = "\n".join(header_lines)
    core = (body or "").strip()
    pieces = [part for part in (header, core, footer) if part]
    assembled = "\n".join(pieces)
    if len(assembled) <= CONTENT_LIMIT:
        return assembled

    reserved = len(footer)
    if header:
        reserved += len(header) + 1
    reserved += 1  # 正文與聲明之間的換行
    budget = CONTENT_LIMIT - reserved
    if budget < 1:
        clipped = ((header + "\n") if header else "") + footer
        return clipped[-CONTENT_LIMIT:] if len(clipped) > CONTENT_LIMIT else clipped
    trimmed = (core[: max(0, budget - 1)].rstrip() + "…") if core else ""
    pieces = [part for part in (header, trimmed, footer) if part]
    result = "\n".join(pieces)
    if len(result) > CONTENT_LIMIT:
        head = result[: CONTENT_LIMIT - len(footer)].rstrip()
        result = f"{head}\n{footer}" if head else footer
        result = result[-CONTENT_LIMIT:] if len(result) > CONTENT_LIMIT else result
    return result


def build_webhook_url(base_url: str, discord_thread_id: str | None = None) -> str:
    """可選 thread_id 只在有值時附加。回傳值僅供實際請求，呼叫端不得記錄。"""
    thread = (discord_thread_id if discord_thread_id is not None else thread_id()).strip()
    if not thread:
        return base_url
    parsed = urlparse(base_url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["thread_id"] = thread
    return urlunparse(parsed._replace(query=urlencode(query)))


def prepare_multipart(files: list[Any] | None = None) -> dict:
    """預留盤後圖檔（例如 sector_radar.png）的 multipart 上傳介面。

    目前不送出附件，只回傳待附加檔名，避免盤中通知誤傳圖檔。
    """
    names = []
    for item in files or []:
        names.append(getattr(item, "name", None) or str(item))
    return {"files": None, "pending_files": names, "multipart": bool(names)}


def _retry_after_seconds(response: requests.Response) -> float:
    retry_after = None
    try:
        payload = response.json()
        if isinstance(payload, dict) and payload.get("retry_after") is not None:
            retry_after = float(payload["retry_after"])
    except (ValueError, TypeError, json.JSONDecodeError):
        retry_after = None
    headers = response.headers or {}
    if retry_after is None:
        for key in ("Retry-After", "X-RateLimit-Reset-After"):
            raw = headers.get(key)
            if raw is None:
                continue
            try:
                retry_after = float(raw)
                break
            except (TypeError, ValueError):
                continue
    remaining = headers.get("X-RateLimit-Remaining")
    reset_after = headers.get("X-RateLimit-Reset-After")
    if remaining is not None:
        try:
            if float(remaining) <= 0 and reset_after is not None:
                retry_after = max(float(retry_after or 0), float(reset_after))
        except (TypeError, ValueError):
            pass
    if retry_after is None:
        retry_after = 1.0
    return max(0.0, float(retry_after))


def _result(**kwargs) -> dict:
    payload = {
        "ok": False,
        "skipped": False,
        "dry_run": is_dry_run(),
        "channel": alert_channel(),
        "status": "",
        "preview": "",
        "http_status": None,
        "attempts": 0,
        "pending_files": [],
    }
    payload.update(kwargs)
    if payload.get("preview"):
        payload["preview"] = mask_secrets(payload["preview"])
    if payload.get("status"):
        payload["status"] = mask_secrets(payload["status"])
    return payload


def send_alert(
    content: str,
    *,
    quote_timestamp: str | None = None,
    data_source: str | None = None,
    files: list[Any] | None = None,
    session: Any = None,
) -> dict:
    """送出或預覽一則 Discord 訊息。dry-run 絕不呼叫 HTTP。"""
    formatted = format_alert_content(
        content,
        quote_timestamp=quote_timestamp,
        data_source=data_source,
    )
    preview = mask_secrets(formatted)
    multipart = prepare_multipart(files)
    channel = alert_channel()
    url = webhook_url()

    if channel == "none":
        status = "ALERT_CHANNEL=none，略過發送"
        LOGGER.info(status)
        return _result(ok=True, skipped=True, status=status, preview=preview, pending_files=multipart["pending_files"])

    if channel != "discord":
        status = f"不支援的 ALERT_CHANNEL={channel}，略過發送"
        LOGGER.info(status)
        return _result(ok=True, skipped=True, status=status, preview=preview, pending_files=multipart["pending_files"])

    if is_dry_run():
        status = "ALERT_DRY_RUN 預設開啟，只輸出遮蔽預覽，不發送 HTTP"
        LOGGER.info("%s：%s", status, preview)
        return _result(
            ok=True,
            skipped=True,
            dry_run=True,
            status=status,
            preview=preview,
            pending_files=multipart["pending_files"],
        )

    if not url:
        status = "未設定 DISCORD_WEBHOOK_URL，略過發送"
        LOGGER.warning(status)
        return _result(ok=False, skipped=True, dry_run=False, status=status, preview=preview, pending_files=multipart["pending_files"])

    target = build_webhook_url(url)
    poster = session.post if session is not None else requests.post
    attempts = 0
    last_status = None
    last_error = ""

    while attempts <= MAX_RETRIES:
        attempts += 1
        try:
            response = poster(
                target,
                json={"content": formatted},
                timeout=HTTP_TIMEOUT,
            )
        except requests.RequestException as exc:
            safe = mask_secrets(str(exc), url=target)
            last_error = safe
            LOGGER.warning("Discord 請求失敗（第 %s 次）：%s", attempts, safe)
            if attempts > MAX_RETRIES:
                raise NotifyError(f"Discord 請求失敗：{safe}") from None
            time.sleep(2 ** (attempts - 1))
            continue

        last_status = int(response.status_code)
        if last_status == 404:
            status = "Discord Webhook 無效或已刪除（HTTP 404），不重試"
            LOGGER.error(status)
            return _result(
                ok=False,
                dry_run=False,
                status=status,
                preview=preview,
                http_status=404,
                attempts=attempts,
                pending_files=multipart["pending_files"],
            )
        if last_status == 429:
            wait = _retry_after_seconds(response)
            LOGGER.warning("Discord 速率限制 HTTP 429，等待 %.3f 秒後重試", wait)
            if attempts > MAX_RETRIES:
                status = "Discord HTTP 429 已達重試上限"
                LOGGER.error(status)
                return _result(
                    ok=False,
                    dry_run=False,
                    status=status,
                    preview=preview,
                    http_status=429,
                    attempts=attempts,
                    pending_files=multipart["pending_files"],
                )
            time.sleep(wait)
            continue
        if 500 <= last_status <= 599:
            LOGGER.warning("Discord HTTP %s，指數退避後重試", last_status)
            if attempts > MAX_RETRIES:
                status = f"Discord HTTP {last_status} 已達重試上限"
                LOGGER.error(status)
                return _result(
                    ok=False,
                    dry_run=False,
                    status=status,
                    preview=preview,
                    http_status=last_status,
                    attempts=attempts,
                    pending_files=multipart["pending_files"],
                )
            time.sleep(2 ** (attempts - 1))
            continue
        if 200 <= last_status < 300:
            status = "Discord 已送出"
            LOGGER.info(status)
            return _result(
                ok=True,
                dry_run=False,
                status=status,
                preview=preview,
                http_status=last_status,
                attempts=attempts,
                pending_files=multipart["pending_files"],
            )

        body = mask_secrets(getattr(response, "text", "") or "", url=target)
        status = f"Discord HTTP {last_status}，不重試"
        LOGGER.error("%s：%s", status, body)
        return _result(
            ok=False,
            dry_run=False,
            status=status,
            preview=preview,
            http_status=last_status,
            attempts=attempts,
            pending_files=multipart["pending_files"],
        )

    status = mask_secrets(last_error or "Discord 發送失敗")
    raise NotifyError(status)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sample = "盤中通知通道測試（dry-run 預覽）。"
    result = send_alert(sample, quote_timestamp=taipei_stamp(), data_source="notifier.py")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") or result.get("skipped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
