from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from .config import load_json, save_json

ORGANIZER_ROOM_NAME = "记忆整理"
ORGANIZER_SCHEDULES = [
    {"id": "off", "label": "关闭", "times": []},
    {"id": "daily_0400", "label": "每天 04:00", "times": ["04:00"]},
    {"id": "daily_0400_1600", "label": "每天 04:00、16:00", "times": ["04:00", "16:00"]},
    {"id": "daily_four", "label": "每天 4 次（04:00/10:00/16:00/22:00）", "times": ["04:00", "10:00", "16:00", "22:00"]},
]
DEFAULT_ORGANIZER_SCHEDULE = "daily_0400"
_MODULE_ROOT = Path(__file__).resolve().parents[1]


def organizer_prompt() -> str:
    try:
        data = json.loads((_MODULE_ROOT / "core" / "texts.json").read_text(encoding="utf-8"))
        return str((data.get("organizer") or {}).get("prompt") or "")
    except (OSError, ValueError):
        return ""


def organizer_schedule_of(schedule_id: str) -> dict | None:
    wanted = str(schedule_id or "").strip()
    return next((item for item in ORGANIZER_SCHEDULES if item["id"] == wanted), None)


def load_organizer_schedule(config_dir: Path) -> str:
    data = load_json(Path(config_dir) / "memory-organizer.json", None)
    option = organizer_schedule_of((data or {}).get("schedule") if isinstance(data, dict) else "")
    return option["id"] if option else DEFAULT_ORGANIZER_SCHEDULE


def save_organizer_schedule(config_dir: Path, schedule_id: str) -> dict:
    option = organizer_schedule_of(schedule_id)
    if option is None:
        raise ValueError("未知的记忆整理自动档位：" + str(schedule_id or ""))
    save_json(Path(config_dir) / "memory-organizer.json", {"schedule": option["id"]})
    return option


def organizer_schedule_slot(schedule_id: str, now: float | None = None) -> str:
    option = organizer_schedule_of(schedule_id)
    if not option or not option["times"]:
        return ""
    stamp = time.localtime(now)
    hm = f"{stamp.tm_hour:02d}:{stamp.tm_min:02d}"
    if hm not in option["times"]:
        return ""
    return time.strftime("%Y-%m-%d ", stamp) + hm


def make_local_room_event(name: str, text: str) -> dict:
    room_name = str(name or "").strip()
    if not room_name:
        raise ValueError("房名不能为空")
    if any(ch.isspace() for ch in room_name) or ":" in room_name:
        raise ValueError("房名不能包含空格或冒号")
    if len(room_name) > 64:
        raise ValueError("房名不能超过 64 个字符")
    now = time.time()
    millis = int((now % 1) * 1000)
    stamp = time.localtime(now)
    at = time.strftime("%Y-%m-%dT%H:%M:%S", stamp) + f".{millis:03d}"
    token = format(int(now * 1000), "x")
    return {
        "at": at,
        "event_type": "聊天消息",
        "origin_organ": "local",
        "origin_platform": "local",
        "organ_key": f"local-open-{token}",
        "room_id": room_name,
        "room_kind": "本机",
        "room_name": room_name,
        "actor_id": "person:local:me",
        "actor_kind": "[owner] 主人",
        "actor_name": "本机",
        "target_id": "person:local:self",
        "target_kind": "[self] 我自己",
        "target_name": "",
        "text": str(text or "").strip() or "在吗",
    }


async def post_local_room_event(client, name: str, text: str) -> dict:
    event = make_local_room_event(name, text)
    result = await client.ingest(event)
    return {"ok": True, "room": "local:" + event["room_id"], "roomId": event["room_id"], "name": str(name or "").strip(), "result": result}


async def organizer_loop(config_dir: Path, client_getter, state_file: Path, log=lambda msg: None, interval: float = 20.0) -> None:
    while True:
        try:
            schedule_id = load_organizer_schedule(config_dir)
            slot = organizer_schedule_slot(schedule_id)
            if slot:
                state = load_json(state_file, {}) or {}
                if state.get("lastSlot") != slot:
                    await post_local_room_event(client_getter(), ORGANIZER_ROOM_NAME, organizer_prompt())
                    save_json(state_file, {**state, "lastSlot": slot, "lastTriggeredAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                    log(f"memory organize auto triggered: {slot} ({schedule_id})")
        except Exception as error:
            log("memory organize auto trigger failed: " + str(error))
        await asyncio.sleep(interval)
