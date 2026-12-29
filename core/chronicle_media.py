from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path

from .config import save_json
from .fish_paths import default_fish_path, fish_chronicle_media_dir_of, read_fish_config

CLEANUP_DEFAULTS = {"enabled": True, "maxBytes": 1024 * 1024 * 1024}
LOW_WATER_RATIO = 0.5
GRACE_SECONDS = 60
START_DELAY_SECONDS = 15
CHECK_INTERVAL_SECONDS = 300
_last_cleanups: dict[str, dict] = {}


def read_chronicle_media_config(config_dir: Path) -> dict:
    return read_fish_config(config_dir, "chronicle-media.json")


def normalize_cleanup_policy(raw) -> dict:
    value = raw if isinstance(raw, dict) else {}
    max_bytes = value.get("maxBytes")
    try:
        number = float(max_bytes)
    except (TypeError, ValueError):
        number = 0
    if number <= 0:
        number = CLEANUP_DEFAULTS["maxBytes"]
    return {"enabled": value.get("enabled") is not False, "maxBytes": max(1, int(round(number)))}


def read_chronicle_media_policy(config_dir: Path) -> dict:
    return normalize_cleanup_policy(read_chronicle_media_config(config_dir).get("cleanup"))


def save_chronicle_media_config(config_dir: Path, patch: dict | None = None) -> dict:
    patch = patch if isinstance(patch, dict) else {}
    current = read_chronicle_media_config(config_dir)
    next_config = dict(current)
    if "path" in patch:
        next_config["path"] = str(patch.get("path") or "").strip().replace("\\", "/")
    next_config["cleanup"] = normalize_cleanup_policy(patch.get("cleanup") if "cleanup" in patch else current.get("cleanup"))
    save_json(Path(config_dir) / "chronicle-media.json", next_config)
    return next_config


def default_chronicle_media_dir(config_dir: Path, data_root: Path) -> str:
    return default_fish_path(config_dir, data_root, "chronicle-media")


def chronicle_media_dir_of(config_dir: Path, data_root: Path) -> str:
    return fish_chronicle_media_dir_of(config_dir, data_root)


def last_chronicle_media_cleanup(media_dir: str) -> dict | None:
    return _last_cleanups.get(str(media_dir or ""))


def _flatten_legacy(root: Path) -> int:
    moved = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.is_dir() or len(entry.name) != 7 or entry.name[4] != "-" or not entry.name[:4].isdigit() or not entry.name[5:].isdigit():
            continue
        try:
            children = list(entry.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_file() or child.name.startswith("."):
                continue
            target = root / child.name
            try:
                if target.exists():
                    child.unlink()
                else:
                    shutil.move(str(child), str(target))
                moved += 1
            except OSError:
                pass
        try:
            entry.rmdir()
        except OSError:
            pass
    return moved


def _cleanup_sync(config_dir: Path, data_root: Path, log, now_ms: float, grace_ms: float) -> dict:
    policy = read_chronicle_media_policy(config_dir)
    media_dir = chronicle_media_dir_of(config_dir, data_root)
    root = Path(media_dir)
    moved = _flatten_legacy(root) if root.is_dir() else 0
    if moved:
        log(f"chronicle-media flattened {moved} legacy month files")
    if not policy["enabled"]:
        return {"ok": True, "mediaDir": media_dir, "policy": policy, "skipped": True, "reason": "disabled"}
    files = []
    try:
        for entry in root.iterdir():
            if not entry.is_file() or entry.name.startswith("."):
                continue
            try:
                info = entry.stat()
                files.append({"path": entry, "size": info.st_size, "mtimeMs": info.st_mtime * 1000})
            except OSError:
                continue
    except OSError:
        files = []
    total_bytes = sum(item["size"] for item in files)
    before = {"files": len(files), "bytes": total_bytes}
    if total_bytes <= policy["maxBytes"]:
        result = {"ok": True, "mediaDir": media_dir, "policy": policy, "skipped": True, "reason": "under_limit", "before": before, "after": before}
        _last_cleanups[media_dir] = result
        return result
    target_bytes = max(1, int(policy["maxBytes"] * LOW_WATER_RATIO))
    cutoff = now_ms - grace_ms
    files.sort(key=lambda item: (item["mtimeMs"], str(item["path"])))
    remaining = total_bytes
    removed_files = 0
    removed_bytes = 0
    for item in files:
        if remaining <= target_bytes:
            break
        if item["mtimeMs"] > cutoff:
            continue
        try:
            item["path"].unlink()
            removed_files += 1
            removed_bytes += item["size"]
            remaining -= item["size"]
        except OSError:
            continue
    result = {
        "ok": True, "mediaDir": media_dir, "policy": policy, "skipped": False, "before": before,
        "after": {"files": len(files) - removed_files, "bytes": total_bytes - removed_bytes},
        "removedFiles": removed_files, "removedBytes": removed_bytes,
        "cleanedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ms / 1000)),
    }
    _last_cleanups[media_dir] = result
    if removed_files:
        log(f"chronicle-media cleanup: removed {removed_files} files ({removed_bytes} bytes), left {result['after']['files']} files ({result['after']['bytes']} bytes)")
    return result


async def cleanup_chronicle_media(config_dir: Path, data_root: Path, log=lambda msg: None, grace_ms: float = GRACE_SECONDS * 1000) -> dict:
    return await asyncio.to_thread(_cleanup_sync, config_dir, data_root, log, time.time() * 1000, grace_ms)


async def cleanup_loop(config_dir: Path, data_root: Path, log, start_delay: float = START_DELAY_SECONDS, interval: float = CHECK_INTERVAL_SECONDS) -> None:
    await asyncio.sleep(start_delay)
    while True:
        try:
            await cleanup_chronicle_media(config_dir, data_root, log)
        except Exception as error:
            log("chronicle-media cleanup failed: " + str(error))
        await asyncio.sleep(interval)
