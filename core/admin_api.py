from __future__ import annotations

import math
from pathlib import Path
from urllib.parse import urlparse

import aiohttp
from aiohttp import web

from .admin_paths import PathsAdmin
from .antiba import is_valid_rule, load_antiba_config, save_antiba_config
from .config import load_json, load_plugin_id, save_json
from .memory_organizer import (
    ORGANIZER_ROOM_NAME,
    ORGANIZER_SCHEDULES,
    load_organizer_schedule,
    organizer_prompt,
    post_local_room_event,
    save_organizer_schedule,
)


def _same_origin(request: web.Request) -> bool:
    if request.headers.get("sec-fetch-site") == "cross-site":
        return False
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return True
    try:
        return urlparse(origin).netloc.lower() == request.host.lower()
    except Exception:
        return False


def _read_model_center(config_dir: Path) -> dict:
    path = Path(config_dir) / "model-center.json"
    data = load_json(path, {})
    return data if isinstance(data, dict) else {}


def _write_model_center(config_dir: Path, data: dict) -> None:
    save_json(Path(config_dir) / "model-center.json", data)


def _normalize_chain(chain) -> list[dict]:
    if not isinstance(chain, list) or not chain:
        raise ValueError("档位表至少保留一行")
    rows = []
    for index, raw in enumerate(chain):
        raw = raw if isinstance(raw, dict) else {}
        provider = str(raw.get("provider") or "").strip()
        model = str(raw.get("model") or "").strip()
        if not provider or not model:
            raise ValueError(f"第 {index + 1} 行需要 provider 和 model 都填写")
        def number(key, default, minimum):
            try:
                value = float(raw.get(key) if raw.get(key) is not None else default)
            except (TypeError, ValueError):
                value = default
            return max(minimum, int(round(value)))
        rows.append({
            "provider": provider,
            "model": model,
            "antigravityModel": str(raw.get("antigravityModel") or "").strip(),
            "enabled": raw.get("enabled") is not False,
            "reasoningEffort": str(raw.get("reasoningEffort") or "").strip(),
            "timeoutSeconds": number("timeoutSeconds", 30, 5),
            "rebuildThresholdTokens": number("rebuildThresholdTokens", 400000, 1000),
            "contextWindow": number("contextWindow", 1000000, 1000),
        })
    return rows


def make_admin_handler(runtime):
    paths_by_fish: dict[str, PathsAdmin] = {}

    def fish_for(fish_id: str) -> dict:
        return runtime.fish_context(str(fish_id or "").strip() or runtime.cloud_selected_uuid())

    def paths_for(fish: dict) -> PathsAdmin:
        key = fish["uuid"]
        if key not in paths_by_fish:
            paths_by_fish[key] = PathsAdmin(config_dir=Path(fish["configDir"]), data_root=Path(fish["dataRoot"]))
        return paths_by_fish[key]

    async def read_rooms(fish_id: str) -> dict:
        fish = runtime.fish_context(fish_id)
        base = runtime.cloud_base()
        token = runtime.cloud_token()
        if not base or not token:
            raise ValueError("尚未登录云端")
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"{base}/f/{fish['uuid']}/api/channels", headers={"X-Console-Token": token}) as response:
                if response.status != 200:
                    raise RuntimeError(f"一体服务返回 {response.status}")
                data = await response.json(content_type=None)
        plugin_id = runtime.plugin_id or load_plugin_id(runtime.config_dir)
        channels = [item for item in (data or {}).get("channels", []) if isinstance(item, dict)]
        if plugin_id:
            channels = [item for item in channels if str(item.get("pluginId") or "") == plugin_id]
        rooms = []
        for item in channels:
            rooms.append({
                "id": str(item.get("id") or ""),
                "displayName": str(item.get("displayName") or item.get("id") or ""),
                "kind": str(item.get("kind") or ""),
                "channelKind": str(item.get("channelKind") or ""),
                "enabled": item.get("enabled") is not False,
                "modelRow": max(1, int(item.get("modelRow") or 1)),
                "lookIntervalSeconds": item.get("lookIntervalSeconds"),
            })
        return {"ok": True, "fishId": fish["uuid"], "rooms": rooms}

    async def set_room_model(fish_id: str, body: dict) -> dict:
        fish = runtime.fish_context(fish_id)
        room_id = str((body or {}).get("id") or "").strip()
        if not room_id:
            raise ValueError("id 必填")
        model_row = max(1, round(float(body.get("modelRow") or 1)))
        base = runtime.cloud_base().rstrip("/")
        token = runtime.cloud_token()
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{base}/f/{fish['uuid']}/v1/channels/model",
                headers={"X-Console-Token": token},
                json={"id": room_id, "modelRow": model_row},
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"一体服务返回 {response.status}")
                return await response.json(content_type=None)

    async def get_view(request: web.Request, view: str, fish_param: str) -> dict:
        if view == "model":
            data = _read_model_center(runtime.config_dir)
            return {"ok": True, "model": data or {"schemaVersion": 2, "chain": [], "chatRetry": None}}
        if view == "rooms":
            return await read_rooms(fish_param)
        if view == "catalog":
            return {"ok": True, "supported": False, "models": []}
        if view == "presets":
            return {"ok": True, "supported": False, "current": {"agent": "", "permission": ""}, "agent": [], "permission": {"options": [], "defaultPreset": ""}}
        if view == "cloud-status":
            return await runtime.status_payload()
        if view == "work":
            return {**paths_for(fish_for(fish_param)).work_view(), "fishId": fish_for(fish_param)["uuid"]}
        if view == "album":
            fish = fish_for(fish_param)
            return {**paths_for(fish).album_view(), "fishId": fish["uuid"]}
        if view == "chronicle-media":
            fish = fish_for(fish_param)
            return {**paths_for(fish).chronicle_media_view(), "fishId": fish["uuid"]}
        if view == "antiba":
            fish = fish_for(fish_param)
            config = load_antiba_config(Path(fish["configDir"]))
            return {"ok": True, "fishId": fish["uuid"], "enabled": config["enabled"], "phrases": config["phrases"]}
        if view == "memory-organizer":
            fish = fish_for(fish_param)
            return {
                "ok": True,
                "fishId": fish["uuid"],
                "schedule": load_organizer_schedule(Path(fish["configDir"])),
                "options": [{"id": item["id"], "label": item["label"]} for item in ORGANIZER_SCHEDULES],
            }
        raise ValueError("未知 view")

    async def post_action(body: dict) -> dict:
        action = str((body or {}).get("action") or "")
        fish_id = str(body.get("fishId") or "")
        if action == "save-model":
            rows = _normalize_chain(body.get("chain"))
            current_data = _read_model_center(runtime.config_dir)
            next_data = {**current_data, "schemaVersion": 2, "chain": rows}
            retry = body.get("chatRetry")
            if retry is None or str(retry).strip() == "":
                next_data.pop("chatRetry", None)
            else:
                try:
                    value = float(retry)
                except (TypeError, ValueError):
                    value = -1
                if not math.isfinite(value) or value < 0 or value > 5:
                    raise ValueError("chatRetry 只能是 0-5")
                next_data["chatRetry"] = int(round(value))
            _write_model_center(runtime.config_dir, next_data)
            return {"ok": True, "rows": len(rows)}
        if action == "set-room-model":
            return await set_room_model(fish_id, body)
        if action == "save-antiba":
            fish = fish_for(fish_id)
            source = body.get("phrases") if isinstance(body.get("phrases"), list) else []
            phrases = [str(item or "").strip() for item in source if str(item or "").strip()]
            invalid = next((item for item in phrases if not is_valid_rule(item)), "")
            if invalid:
                raise ValueError("正则规则无效：" + invalid)
            count = save_antiba_config(Path(fish["configDir"]), body.get("enabled") is not False, phrases)
            return {"ok": True, "fishId": fish["uuid"], "enabled": body.get("enabled") is not False, "phrases": count}
        if action == "save-memory-organizer":
            fish = fish_for(fish_id)
            option = save_organizer_schedule(Path(fish["configDir"]), body.get("schedule") or "")
            return {"ok": True, "fishId": fish["uuid"], "schedule": option["id"], "label": option["label"]}
        if action == "local-room-open":
            fish = fish_for(fish_id)
            name = str((body or {}).get("name") or "").strip()
            text = str((body or {}).get("text") or "").strip() or "在吗"
            if not name:
                raise ValueError("房名不能为空")
            if len(name) > 64:
                raise ValueError("房名不能超过 64 个字符")
            return await post_local_room_event(runtime.client_for(fish["uuid"]), name, text)
        if action == "memory-organize-run":
            fish = fish_for(fish_id)
            return await post_local_room_event(runtime.client_for(fish["uuid"]), ORGANIZER_ROOM_NAME, organizer_prompt())
        if action == "cloud-login":
            return await runtime.login(body)
        if action == "cloud-refresh":
            return await runtime.refresh_fishes()
        if action == "cloud-logout":
            return await runtime.logout()
        if action == "cloud-select":
            return await runtime.select_fish(str(body.get("uuid") or ""))
        path_actions = {
            "save-work": lambda admin: admin.save_work(body.get("path")),
            "open-work": lambda admin: admin.open_work(),
            "clear-work": lambda admin: admin.clear_work(),
            "save-album": lambda admin: admin.save_album(body.get("path")),
            "open-album": lambda admin: admin.open_album(),
            "save-chronicle-media": lambda admin: admin.save_chronicle_media(body.get("path"), body.get("cleanup")),
            "open-chronicle-media": lambda admin: admin.open_chronicle_media(),
        }
        if action in path_actions:
            fish = fish_for(fish_id)
            return path_actions[action](paths_for(fish))
        raise ValueError("未知 action")

    async def handler(request: web.Request) -> web.Response:
        try:
            if not _same_origin(request):
                return web.json_response({"ok": False, "error": "只接受同源请求"}, status=403)
            if request.method == "GET":
                view = request.query.get("view") or ""
                fish_param = request.query.get("fish") or ""
                return web.json_response(await get_view(request, view, fish_param))
            if request.method == "POST":
                if request.content_length and request.content_length > 65536:
                    return web.json_response({"ok": False, "error": "请求太大"}, status=413)
                try:
                    body = await request.json() if request.can_read_body else {}
                except Exception:
                    return web.json_response({"ok": False, "error": "请求体不是 JSON"}, status=400)
                if not isinstance(body, dict):
                    return web.json_response({"ok": False, "error": "请求体必须是对象"}, status=400)
                return web.json_response(await post_action(body))
            return web.json_response({"ok": False, "error": "method not allowed"}, status=405)
        except Exception as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)

    return handler
