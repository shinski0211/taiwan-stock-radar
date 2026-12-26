#!/usr/bin/env python3
"""抓取真實 TWSE/TPEx 盤後資料，寫入 data/snapshot/*.json。不捏造數字。"""
from __future__ import annotations

import json
import pickle
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import _alerts_payload, _home_payload, _quadrant_payload, _radar_payload
from money_flow import collect_tide_bundle
from snapshot_store import SNAPSHOT_DIR
from turnover_quadrant import collect_quadrant_snapshot

LIVE_DIR = Path("/tmp/radar-live-fetch")


def _load_live(name: str):
    path = LIVE_DIR / name
    if path.exists():
        return pickle.loads(path.read_bytes())
    return None


def _write(name: str, payload: dict):
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SNAPSHOT_DIR / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main() -> int:
    theme = _load_live("theme.pkl") or collect_tide_bundle(25, "theme")
    industry = _load_live("industry.pkl") or collect_tide_bundle(25, "industry")
    quad_industry = _load_live("quad_industry.pkl") or collect_quadrant_snapshot("industry")
    quad_theme = _load_live("quad_theme.pkl") or collect_quadrant_snapshot("theme")

    if not theme.get("dates") or theme.get("sector") is None or theme["sector"].empty:
        raise SystemExit("主題板塊資料不足，停止打包")
    if not industry.get("dates") or industry.get("sector") is None or industry["sector"].empty:
        raise SystemExit("官方產業資料不足，停止打包")
    if quad_industry.get("frame") is None or quad_industry["frame"].empty:
        raise SystemExit("官方產業四象限資料不足，停止打包")
    if quad_theme.get("frame") is None or quad_theme["frame"].empty:
        raise SystemExit("主題四象限資料不足，停止打包")

    home = _home_payload(theme)
    radar_theme = _radar_payload(theme, "theme")
    radar_industry = _radar_payload(industry, "industry")
    quadrant_industry = _quadrant_payload(quad_industry, "industry")
    quadrant_theme = _quadrant_payload(quad_theme, "theme")
    alerts = _alerts_payload(theme)
    alerts["dry_run"] = True
    alerts["send_enabled"] = False

    generated_at = datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M 台北時間")
    meta = {
        "generated_at": generated_at,
        "as_of": theme.get("as_of"),
        "industry_as_of": industry.get("as_of"),
        "quadrant_as_of": quad_industry.get("as_of"),
        "quadrant_prev_date": quad_industry.get("prev_date"),
        "theme_sectors": len(radar_theme.get("sectors") or []),
        "industry_sectors": len(radar_industry.get("sectors") or []),
        "theme_stocks": int(theme.get("stock_count") or 0),
        "industry_stocks": int(industry.get("stock_count") or 0),
        "quadrant_industry_rows": len(quadrant_industry.get("rows") or []),
        "quadrant_theme_rows": len(quadrant_theme.get("rows") or []),
        "alerts": len(alerts.get("alerts") or []),
        "sources": [
            "TWSE T86 / BFI82U",
            "TPEx 三大法人與收盤行情",
            "證交所／櫃買公開產業分類",
        ],
        "note": "全部數字來自公開盤後資料彙整，不是即時交易訊號。",
    }

    _write("home.json", home)
    _write("radar_theme.json", radar_theme)
    _write("radar_industry.json", radar_industry)
    _write("quadrant_industry.json", quadrant_industry)
    _write("quadrant_theme.json", quadrant_theme)
    _write("alerts.json", alerts)
    _write("meta.json", meta)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
