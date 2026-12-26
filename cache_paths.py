"""Writable cache locations for local disks and serverless read-only filesystems."""
from __future__ import annotations

import os
import pickle
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOCAL_CACHE = ROOT / ".cache"
TMP_CACHE = Path("/tmp") / "taiwan-stock-radar-cache"


def _probe_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def cache_dir() -> Path:
    override = str(os.environ.get("RADAR_CACHE_DIR") or "").strip()
    if override:
        path = Path(override)
        if _probe_writable(path):
            return path
    if _probe_writable(LOCAL_CACHE):
        return LOCAL_CACHE
    TMP_CACHE.mkdir(parents=True, exist_ok=True)
    return TMP_CACHE


def cache_file(name: str) -> Path:
    return cache_dir() / name


def candidate_files(name: str) -> list[Path]:
    seen: list[Path] = []
    for path in (cache_file(name), LOCAL_CACHE / name, TMP_CACHE / name):
        if path not in seen:
            seen.append(path)
    return seen


def read_pickle(name: str):
    for path in candidate_files(name):
        if not path.exists():
            continue
        try:
            return pickle.loads(path.read_bytes())
        except Exception:
            continue
    return None


def write_pickle(name: str, payload) -> Path | None:
    data = pickle.dumps(payload)
    targets = [cache_file(name)]
    tmp_path = TMP_CACHE / name
    if tmp_path not in targets:
        targets.append(tmp_path)
    last_error = None
    for path in targets:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            return path
        except OSError as exc:
            last_error = exc
            continue
    if last_error:
        return None
    return None


def write_text(name: str, text: str) -> Path | None:
    targets = [cache_file(name)]
    tmp_path = TMP_CACHE / name
    if tmp_path not in targets:
        targets.append(tmp_path)
    for path in targets:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            return path
        except OSError:
            continue
    return None
