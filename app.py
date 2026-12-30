"""FastAPI 網頁入口。純 HTTP + JSON，不使用 WebSocket。

Grok Build / Vercel Serverless 需要頂層 ASGI `app`。
原本的 Streamlit 畫面保留在 `streamlit_app.py`。
"""
from __future__ import annotations

import asyncio
import json
import math
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from alerts import build_digest, digest_markdown, evaluate_alerts, load_rules
from broker_import import (
    DOWNLOAD_STEPS,
    SOURCE_NOTE,
    STORAGE_NOTE,
    BrokerImportError,
    analyze,
    frame_from_records,
    frame_records,
    inventory,
    latest_session_date,
    merge_frames,
    parse_uploads,
    to_csv_bytes,
)
from cache_paths import cache_dir
from digest_text import digest_headline_block
from money_flow import collect_tide_bundle
from notifier import is_dry_run
from snapshot_store import load_snapshot, quadrant_snapshot, radar_snapshot
from turnover_quadrant import SCOPE_NOTE, collect_quadrant_snapshot

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
FETCH_BUDGET_SECONDS = float(os.environ.get("RADAR_FETCH_BUDGET", "18"))
ALLOWED_CLASSIFICATION = {"theme", "industry"}

os.environ.setdefault("ALERT_DRY_RUN", "true")

app = FastAPI(
    title="台股潮汐雷達",
    description="盤後資金流整理。純 HTTP，不含 WebSocket。",
    docs_url=None,
    redoc_url=None,
)
app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))


@contextmanager
def _web_fetch_limits():
    previous_timeout = os.environ.get("RADAR_HTTP_TIMEOUT")
    previous_retries = os.environ.get("RADAR_HTTP_RETRIES")
    os.environ["RADAR_HTTP_TIMEOUT"] = os.environ.get("RADAR_WEB_HTTP_TIMEOUT", "8")
    os.environ["RADAR_HTTP_RETRIES"] = os.environ.get("RADAR_WEB_HTTP_RETRIES", "0")
    try:
        yield
    finally:
        if previous_timeout is None:
            os.environ.pop("RADAR_HTTP_TIMEOUT", None)
        else:
            os.environ["RADAR_HTTP_TIMEOUT"] = previous_timeout
        if previous_retries is None:
            os.environ.pop("RADAR_HTTP_RETRIES", None)
        else:
            os.environ["RADAR_HTTP_RETRIES"] = previous_retries


def _clean_number(value: Any):
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _records(frame: pd.DataFrame | None, columns: list[str] | None = None, limit: int | None = None) -> list[dict]:
    if frame is None or getattr(frame, "empty", True):
        return []
    view = frame if columns is None else frame[[column for column in columns if column in frame.columns]]
    if limit is not None:
        view = view.head(limit)
    rows = []
    for item in view.to_dict(orient="records"):
        clean = {}
        for key, value in item.items():
            if isinstance(value, str) or value is None or isinstance(value, bool):
                clean[key] = value
            else:
                cleaned = _clean_number(value)
                if isinstance(cleaned, (int, float)) or cleaned is None:
                    clean[key] = cleaned
                else:
                    clean[key] = str(value)
        rows.append(clean)
    return rows


def _yi(raw) -> float | None:
    number = _clean_number(raw)
    if number is None:
        return None
    return round(float(number) / 1e8, 2)


def _official_payload(bundle: dict) -> dict | None:
    official = (bundle.get("official") or {}).get("combined")
    if not official:
        return None
    return {
        "foreign_net": _yi(official.get("foreign_net")),
        "trust_net": _yi(official.get("trust_net")),
        "dealer_net": _yi(official.get("dealer_net")),
        "total_net": _yi(official.get("total_net")),
        "unit": "億元",
        "source": "證交所 BFI82U 與櫃買中心彙總",
    }


def _classification(value: str | None, default: str) -> str:
    chosen = (value or default).strip().lower()
    if chosen not in ALLOWED_CLASSIFICATION:
        raise HTTPException(status_code=400, detail="分類方式只能是 theme 或 industry")
    return chosen


async def _run_budgeted(fn, *args):
    def _call():
        with _web_fetch_limits():
            cache_dir()
            return fn(*args)

    try:
        return await asyncio.wait_for(asyncio.to_thread(_call), timeout=FETCH_BUDGET_SECONDS)
    except asyncio.TimeoutError:
        return None
    except Exception:
        return None


def _empty_home(reason: str) -> dict:
    return {
        "ok": False,
        "degraded": True,
        "reason": reason,
        "as_of": None,
        "freshness": {"label": reason, "level": "warning"},
        "official": None,
        "digest": {
            "header": "資料暫時無法完成彙整",
            "summary": "公開行情來源回應較慢或暫時失敗。畫面沒有補假數字，請稍後重新整理。這是資金流向整理，不是買賣建議。",
        },
        "top_in": None,
        "top_out": None,
        "tide_up": 0,
        "tide_down": 0,
        "flips": [],
        "alerts": [],
        "sectors": [],
        "warnings": [reason],
        "fetched_markets": [],
        "mapped_markets": [],
        "theme_mapped": 0,
        "stock_count": 0,
        "dates": [],
    }


def _home_payload(bundle: dict) -> dict:
    sector = bundle.get("sector")
    flips = bundle.get("flips")
    digest = digest_headline_block(bundle.get("as_of"), len(bundle.get("dates") or []), sector, flips)
    rules = load_rules()
    evaluated = evaluate_alerts(bundle, rules)
    top_in = top_out = None
    if sector is not None and not sector.empty:
        first = sector.iloc[0]
        last = sector.iloc[-1]
        top_in = {"sector": first.get("sector"), "net_5d": _clean_number(first.get("net_5d"))}
        top_out = {"sector": last.get("sector"), "net_5d": _clean_number(last.get("net_5d"))}
    return {
        "ok": True,
        "degraded": bool(bundle.get("degraded")),
        "reason": "",
        "as_of": bundle.get("as_of"),
        "freshness": bundle.get("freshness") or {},
        "official": _official_payload(bundle),
        "digest": digest,
        "top_in": top_in,
        "top_out": top_out,
        "tide_up": int((flips["flip"] == "漲潮").sum()) if flips is not None and not flips.empty else 0,
        "tide_down": int((flips["flip"] == "退潮").sum()) if flips is not None and not flips.empty else 0,
        "flips": _records(flips, ["sector", "flip", "prev_net_5d", "net_5d"]),
        "alerts": evaluated.get("alerts") or [],
        "sectors": _records(
            sector,
            ["sector", "tide", "quadrant", "direction", "buy_count", "stock_count", "net_5d", "momentum", "net_20d", "size_20d", "top_name"],
        ),
        "warnings": list(bundle.get("warnings") or [])[:12],
        "fetched_markets": bundle.get("fetched_markets") or [],
        "mapped_markets": bundle.get("mapped_markets") or [],
        "theme_mapped": bundle.get("theme_mapped") or 0,
        "stock_count": bundle.get("stock_count") or 0,
        "dates": bundle.get("dates") or [],
        "estimate_note": "個股與板塊金額為估算值：三大法人買賣超股數 × 最新收盤價。",
    }


def _radar_payload(bundle: dict, classification: str) -> dict:
    sector = bundle.get("sector")
    flips = bundle.get("flips")
    stocks = bundle.get("stocks")
    return {
        "ok": True,
        "degraded": bool(bundle.get("degraded")),
        "classification": classification,
        "as_of": bundle.get("as_of"),
        "freshness": bundle.get("freshness") or {},
        "sectors": _records(
            sector,
            ["sector", "tide", "quadrant", "direction", "buy_count", "stock_count", "net_5d", "momentum", "net_20d", "size_20d", "top_name"],
        ),
        "flips": _records(flips, ["sector", "flip", "prev_net_5d", "net_5d"]),
        "stocks": _records(
            stocks,
            ["code", "name", "sector", "market", "net_1d", "foreign_5d", "trust_5d", "dealer_5d", "net_5d", "net_20d", "close"],
            limit=80,
        ),
        "warnings": list(bundle.get("warnings") or [])[:12],
        "dates": bundle.get("dates") or [],
    }


def _quadrant_payload(snapshot: dict, classification: str) -> dict:
    frame = snapshot.get("frame")
    counts = {}
    if frame is not None and not frame.empty and "quadrant" in frame.columns:
        counts = {str(key): int(value) for key, value in frame["quadrant"].value_counts().items()}
    return {
        "ok": True,
        "degraded": bool(snapshot.get("degraded")),
        "classification": classification,
        "as_of": snapshot.get("as_of"),
        "prev_date": snapshot.get("prev_date"),
        "compare_label": snapshot.get("compare_label") or "",
        "return_note": snapshot.get("return_note") or "",
        "scope_note": snapshot.get("scope_note") or SCOPE_NOTE,
        "markets": snapshot.get("markets") or [],
        "warnings": list(snapshot.get("warnings") or [])[:12],
        "counts": counts,
        "rows": _records(
            frame,
            [
                "sector",
                "quadrant_code",
                "quadrant",
                "share_delta",
                "share_today",
                "share_prev",
                "daily_return",
                "return_basis",
                "stock_count",
                "turnover",
            ],
        ),
    }


def _mark_snapshot(payload: dict, *, live: bool = False, refresh_failed: bool = False) -> dict:
    data = dict(payload)
    as_of = data.get("as_of")
    data["snapshot"] = not live
    data["source"] = "live" if live else "bundled_snapshot"
    data["refresh_failed"] = bool(refresh_failed)
    if as_of:
        data["snapshot_label"] = (
            f"即時更新資料日期 {as_of}" if live else f"快取資料日期 {as_of}"
        )
    else:
        data["snapshot_label"] = "快取資料日期未知"
    if refresh_failed:
        warnings = list(data.get("warnings") or [])
        note = "即時更新未完成，畫面仍使用已打包的真實盤後快取。"
        if note not in warnings:
            warnings.append(note)
        data["warnings"] = warnings
    return data


def _bundled_or_empty(payload: dict | None, empty: dict) -> dict:
    if payload:
        return _mark_snapshot(payload)
    return empty


def _alerts_payload(bundle: dict | None) -> dict:
    rules = load_rules()
    dry_run = is_dry_run()
    payload = {
        "ok": True,
        "dry_run": True if dry_run else False,
        "send_enabled": False,
        "channel": "discord",
        "status": "ALERT_DRY_RUN 開啟，本頁只顯示規則與摘要，絕不外發 Discord 訊息。",
        "rules": {
            "tide": rules.get("tide") or {},
            "joint": rules.get("joint") or {},
            "streak": rules.get("streak") or {},
            "muted": rules.get("muted") or {},
            "intraday": {
                "enabled": bool((rules.get("intraday") or {}).get("enabled", False)),
                "watchlist": list((rules.get("intraday") or {}).get("watchlist") or []),
                "rules": list((rules.get("intraday") or {}).get("rules") or []),
                "cooldown_minutes": (rules.get("intraday") or {}).get("cooldown_minutes"),
                "max_quote_age_seconds": (rules.get("intraday") or {}).get("max_quote_age_seconds"),
            },
        },
        "alerts": [],
        "digest_markdown": "",
        "as_of": None,
        "warnings": [],
        "degraded": False,
    }
    if not bundle:
        payload["ok"] = False
        payload["degraded"] = True
        payload["warnings"] = ["資金流資料暫時無法取得，規則摘要仍可閱讀。"]
        return payload
    digest = build_digest(bundle, rules)
    payload["alerts"] = digest.get("alerts") or []
    payload["digest_markdown"] = digest_markdown(digest)
    payload["as_of"] = bundle.get("as_of")
    payload["warnings"] = list(bundle.get("warnings") or [])[:8]
    payload["degraded"] = bool(bundle.get("degraded"))
    return payload


def _page(request: Request, name: str, page: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        name,
        {
            "page": page,
            "title": "台股潮汐雷達",
        },
    )


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "transport": "http",
        "websockets": False,
        "dry_run": True,
        "cache_dir": str(cache_dir()),
        "snapshot": load_snapshot("meta") or {},
    }


@app.get("/api/home")
async def api_home(refresh: int = Query(0)):
    bundled = load_snapshot("home")
    if refresh:
        bundle = await _run_budgeted(collect_tide_bundle, 25, "theme")
        if bundle and bundle.get("dates"):
            return _mark_snapshot(_home_payload(bundle), live=True)
        if bundled:
            return _mark_snapshot(bundled, refresh_failed=True)
        return JSONResponse(_empty_home("公開資料來源逾時或暫時無法取得，已改顯示空白狀態。"))
    return _bundled_or_empty(bundled, _empty_home("尚未打包盤後快取。"))


@app.get("/api/radar")
async def api_radar(classification: str = Query("theme"), refresh: int = Query(0)):
    chosen = _classification(classification, "theme")
    bundled = radar_snapshot(chosen)
    empty = {
        "ok": False,
        "degraded": True,
        "classification": chosen,
        "reason": "板塊資金資料逾時或暫時無法取得。",
        "sectors": [],
        "flips": [],
        "stocks": [],
        "warnings": ["板塊資金資料逾時或暫時無法取得。"],
    }
    if refresh:
        bundle = await _run_budgeted(collect_tide_bundle, 25, chosen)
        if bundle and bundle.get("dates"):
            return _mark_snapshot(_radar_payload(bundle, chosen), live=True)
        if bundled:
            return _mark_snapshot(bundled, refresh_failed=True)
        return empty
    return _bundled_or_empty(bundled, empty)


@app.get("/api/quadrant")
async def api_quadrant(classification: str = Query("industry"), refresh: int = Query(0)):
    chosen = _classification(classification, "industry")
    bundled = quadrant_snapshot(chosen)
    empty = {
        "ok": False,
        "degraded": True,
        "classification": chosen,
        "reason": "價量四象限資料逾時或暫時無法取得。",
        "rows": [],
        "warnings": ["價量四象限資料逾時或暫時無法取得。"],
        "counts": {},
        "scope_note": SCOPE_NOTE,
    }
    if refresh:
        snapshot = await _run_budgeted(collect_quadrant_snapshot, chosen)
        if snapshot and snapshot.get("as_of") and snapshot.get("frame") is not None and not snapshot.get("frame").empty:
            return _mark_snapshot(_quadrant_payload(snapshot, chosen), live=True)
        if bundled:
            return _mark_snapshot(bundled, refresh_failed=True)
        return empty
    return _bundled_or_empty(bundled, empty)


@app.get("/api/alerts")
async def api_alerts(refresh: int = Query(0)):
    bundled = load_snapshot("alerts")
    if refresh:
        bundle = await _run_budgeted(collect_tide_bundle, 25, "theme")
        if bundle:
            payload = _alerts_payload(bundle)
            payload["send_enabled"] = False
            payload["dry_run"] = True
            return _mark_snapshot(payload, live=True)
        if bundled:
            failed = _mark_snapshot(bundled, refresh_failed=True)
            failed["send_enabled"] = False
            failed["dry_run"] = True
            return failed
        return _alerts_payload(None)
    if bundled:
        payload = _mark_snapshot(bundled)
        payload["send_enabled"] = False
        payload["dry_run"] = True
        return payload
    return _alerts_payload(None)


@app.get("/", response_class=HTMLResponse)
def page_home(request: Request):
    return _page(request, "home.html", "home")


@app.get("/radar", response_class=HTMLResponse)
def page_radar(request: Request):
    return _page(request, "radar.html", "radar")


@app.get("/alerts", response_class=HTMLResponse)
def page_alerts(request: Request):
    return _page(request, "alerts.html", "alerts")


@app.get("/brokers", response_class=HTMLResponse)
def page_brokers(request: Request):
    return templates.TemplateResponse(
        request,
        "brokers.html",
        {
            "page": "brokers",
            "title": "台股潮汐雷達",
            "source_note": SOURCE_NOTE,
            "storage_note": STORAGE_NOTE,
            "download_steps": DOWNLOAD_STEPS,
            "default_date": latest_session_date(),
        },
    )


@app.get("/api/brokers/meta")
def api_brokers_meta():
    return {
        "ok": True,
        "automatic_source": False,
        "source_note": SOURCE_NOTE,
        "storage_note": STORAGE_NOTE,
        "download_steps": DOWNLOAD_STEPS,
        "default_date": latest_session_date(),
        "schema": ["date", "stock", "broker", "buy_qty", "sell_qty", "buy_price", "sell_price"],
    }


@app.post("/api/brokers/import")
async def api_brokers_import(
    files: list[UploadFile] = File(...),
    fallback_date: str = Form(""),
    existing_rows: str = Form(""),
):
    payload_files = []
    for item in files:
        raw = await item.read()
        payload_files.append((item.filename or "upload.csv", raw))
    try:
        parsed = parse_uploads(payload_files, fallback_date=fallback_date or None)
    except BrokerImportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    frame = parsed["frame"]
    if existing_rows.strip():
        try:
            previous = frame_from_records(json.loads(existing_rows))
            frame = merge_frames([previous, frame])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="先前保存的分點資料無法合併。") from exc
    result = analyze(frame)
    result["files"] = parsed["files"]
    result["errors"] = parsed["errors"]
    result["rows"] = frame_records(frame)
    result["inventory"] = inventory(frame)
    return result


@app.post("/api/brokers/analyze")
async def api_brokers_analyze(request: Request):
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="請提供 JSON。") from exc
    frame = frame_from_records(body.get("rows") or [])
    if frame.empty:
        raise HTTPException(status_code=400, detail="尚未載入分點資料。")
    fee = float(body.get("fee") or 0.001425)
    tax = float(body.get("tax") or 0.003)
    result = analyze(
        frame,
        stock=(body.get("stock") or None),
        date=(body.get("date") or None),
        broker=(body.get("broker") or None),
        fee=fee,
        tax=tax,
    )
    result["rows"] = frame_records(frame)
    return result


@app.post("/api/brokers/export")
async def api_brokers_export(request: Request):
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="請提供 JSON。") from exc
    frame = frame_from_records(body.get("rows") or [])
    if frame.empty:
        raise HTTPException(status_code=400, detail="尚未載入分點資料。")
    data = to_csv_bytes(frame)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=broker_branches.csv"},
    )
