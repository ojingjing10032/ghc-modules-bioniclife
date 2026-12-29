from __future__ import annotations

import json
import os
from pathlib import Path

import aiohttp

from .fish_paths import fish_chronicle_media_dir_of

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
MAX_IMAGES = 3
IDENTIFY_TIMEOUT = 10.0


def _media_url() -> str:
    return str(os.environ.get("GHC_MEDIA_URL") or "http://127.0.0.1:7301").rstrip("/")


def _local_image_file(attachment: dict, media_root: str) -> dict | None:
    if not isinstance(attachment, dict):
        return None
    candidates = [str(attachment.get(name) or "").strip() for name in ("media", "uri")]
    candidates = [value for value in candidates if value]
    root = Path(media_root).resolve()
    for value in candidates:
        lower = value.lower()
        if lower.startswith(("http://", "https://", "data:", "base64:")):
            continue
        if Path(value).suffix.lower() not in IMAGE_EXTS:
            continue
        full = (root / value).resolve()
        try:
            relative = full.relative_to(root)
        except ValueError:
            continue
        if not str(relative) or not full.is_file():
            continue
        return {"path": str(full), "media": str(attachment.get("media") or attachment.get("uri") or full.name).strip()}
    return None


def _clean_list(value, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item or "").strip() for item in value if str(item or "").strip()][:limit]


def _result_of(ocr, tags) -> dict | None:
    result = {}
    if ocr:
        result["ocr"] = ocr
    if tags:
        result["tags"] = tags
    return result or None


async def _identify_file(path: str) -> dict | None:
    timeout = aiohttp.ClientTimeout(total=IDENTIFY_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(_media_url() + "/identify", json={"path": path}) as response:
                if response.status != 200:
                    return None
                data = await response.json(content_type=None)
    except Exception:
        return None
    if not isinstance(data, dict) or not data.get("ok"):
        return None
    ocr = " ".join(str(data.get("ocr") or "").split())[:2000]
    return _result_of(ocr, _clean_list(data.get("tags"), 10))


async def enrich_event_identify_body(fish_root: str, raw: bytes) -> bytes:
    if not fish_root or not raw:
        return raw
    try:
        event = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return raw
    if not isinstance(event, dict):
        return raw
    attachments = event.get("attachments") if isinstance(event.get("attachments"), list) else []
    if not attachments:
        return raw
    root = Path(fish_root)
    config_dir = root / "config"
    media_root = fish_chronicle_media_dir_of(config_dir, root)
    entries = []
    processed = 0
    changed = False
    for attachment in attachments:
        if processed >= MAX_IMAGES:
            break
        file = _local_image_file(attachment, media_root)
        if not file:
            continue
        processed += 1
        existing = attachment.get("identify") if isinstance(attachment.get("identify"), dict) else None
        result = None
        if isinstance(existing, dict):
            ocr = " ".join(str(existing.get("ocr") or "").split())[:2000]
            result = _result_of(ocr, _clean_list(existing.get("tags"), 10))
        if not result:
            result = await _identify_file(file["path"])
            if not result:
                continue
            attachment["identify"] = dict(result)
            changed = True
        elif "labels" in existing:
            attachment["identify"] = dict(result)
            changed = True
        entries.append({**({"media": file["media"]} if file["media"] else {}), **result})
    if not entries:
        return json.dumps(event, ensure_ascii=False).encode("utf-8") if changed else raw
    data = event.get("data")
    if data is None:
        data = {}
        event["data"] = data
    if not isinstance(data, dict):
        return json.dumps(event, ensure_ascii=False).encode("utf-8") if changed else raw
    identify = data.get("identify")
    if identify is None:
        data["identify"] = entries
        changed = True
    elif isinstance(identify, list):
        seen = {json.dumps(item, ensure_ascii=False, sort_keys=True) for item in identify}
        for entry in entries:
            key = json.dumps(entry, ensure_ascii=False, sort_keys=True)
            if key not in seen:
                identify.append(entry)
                seen.add(key)
                changed = True
    return json.dumps(event, ensure_ascii=False).encode("utf-8") if changed else raw
