"""讀取 repo 內已打包的真實盤後 JSON 快取。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SNAPSHOT_DIR = ROOT / "data" / "snapshot"
SNAPSHOT_FILES = {
    "home": "home.json",
    "radar_theme": "radar_theme.json",
    "radar_industry": "radar_industry.json",
    "quadrant_industry": "quadrant_industry.json",
    "quadrant_theme": "quadrant_theme.json",
    "alerts": "alerts.json",
    "meta": "meta.json",
}


def snapshot_path(name: str) -> Path:
    filename = SNAPSHOT_FILES.get(name)
    if not filename:
        raise KeyError(name)
    return SNAPSHOT_DIR / filename


def load_snapshot(name: str) -> dict | None:
    path = snapshot_path(name)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def radar_snapshot(classification: str) -> dict | None:
    return load_snapshot("radar_theme" if classification == "theme" else "radar_industry")


def quadrant_snapshot(classification: str) -> dict | None:
    return load_snapshot("quadrant_theme" if classification == "theme" else "quadrant_industry")
