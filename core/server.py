from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

from aiohttp import web

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "core"

from .admin_api import make_admin_handler
from .fish_paths import fish_paths_of
from .prompt import (
    INTERNAL,
    BondLookup,
    _fill,
    build_briefing,
    build_system_prompt,
    load_templates,
    notice_of,
    preload_images_of,
    read_recall_view,
    read_unread_view,
    recall_minimal_block,
    render_notification,
    with_turn_rule,
    work_prefix,
)
from .proxy import antiba_check_payload
from .runtime import CoreRuntime

MODULE_ROOT = Path(__file__).resolve().parents[1]


def _norm_path(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return os.path.normcase(os.path.abspath(text)).rstrip("\\/")


def _fish_from_cwd(runtime: CoreRuntime, cwd: str) -> str:
    wanted = _norm_path(cwd)
    if not wanted:
        return ""
    for item in runtime.fish_contexts_payload().get("fishes", []):
        root = _norm_path(item.get("dataRoot") or "")
        if root and (wanted == root or wanted.startswith(root + os.sep)):
            return str(item.get("uuid") or "")
    return ""


def _text_at(texts: dict, section: str, key: str) -> str:
    if section:
        value = (texts.get(section) or {}).get(key)
        return str(value or "")
    node = texts
    for part in str(key or "").split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return str(node or "")


def _room_audience(notice) -> str:
    if not isinstance(notice, dict):
        return "owner"
    channel = str(notice.get("channel") or "").strip()
    if channel.startswith("local:"):
        return "owner"
    actor_kind = str(notice.get("actor_kind") or "").strip()
    actor_id = str(notice.get("actor_id") or "").strip()
    room_id = str(notice.get("room_id") or "").strip()
    raw_actor = actor_id.rsplit(":", 1)[-1] if ":" in actor_id else actor_id
    is_owner = "[owner]" in actor_kind or actor_kind == "owner"
    one_to_one = bool(room_id and raw_actor and (room_id == raw_actor or room_id.endswith("_" + raw_actor)))
    return "owner" if (is_owner and one_to_one) else "group"


def _session_title(texts: dict, room_id: str, room_name: str) -> str:
    rid = str(room_id or "").strip()
    name = str(room_name or "").strip()
    if not any(ch.isalpha() for ch in name):
        name = ""
    if not rid:
        return name
    if not name or name == rid:
        return rid
    template = str((texts.get("turn") or {}).get("sessionTitle") or "{id}-{name}")
    return _fill(template, {"id": rid, "name": name})


def _read_failed_block(runtime: CoreRuntime, templates: dict, fish_id: str, notice: dict, limit: int, base_days: int) -> str:
    channel = str(notice.get("channel") or "(unknown)")
    base = runtime.cloud_base().rstrip("/")
    query = urlencode({
        "actorId": str(notice.get("actor_id") or ""),
        "limit": limit,
        "days": base_days,
    })
    url = f"{base}/f/{fish_id}/v1/rooms/{quote(channel, safe='')}/unread?{query}"
    template = str((templates.get("unread") or {}).get("readFailed") or "{url}")
    return template.replace("{url}", url)


def make_app(runtime: CoreRuntime, asset_root: Path) -> web.Application:
    templates = load_templates(asset_root)
    ui_path = asset_root / "core" / "index.html"
    admin_handler = make_admin_handler(runtime)
    try:
        version = str(json.loads((asset_root / "package.json").read_text(encoding="utf-8")).get("version") or "")
    except (OSError, ValueError):
        version = ""

    async def ui(request: web.Request) -> web.Response:
        if request.method not in ("GET", "HEAD"):
            return web.Response(status=405, text="method not allowed")
        try:
            body = ui_path.read_bytes()
        except OSError:
            return web.Response(status=500, text="ui unavailable")
        return web.Response(body=body, content_type="text/html", charset="utf-8", headers={"cache-control": "no-store"})

    async def health(request: web.Request) -> web.Response:
        return web.json_response({
            "ok": True,
            "service": "bionic-core",
            "version": version,
            "home": str(runtime.home),
            "assetRoot": str(asset_root),
            "fishes": sorted(runtime.fishes.keys()),
        })

    async def fish_context(request: web.Request) -> web.Response:
        return web.json_response(runtime.fish_contexts_payload())

    async def read_prompt(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("请求体必须是对象")
            raw_text = str(body.get("rawText") or body.get("text") or "")
            notice = body.get("notice") if isinstance(body.get("notice"), dict) else None
            if notice is None and raw_text:
                notice = notice_of(raw_text)
            notice_fish_id = str(notice.get("fish_id") or "").strip() if isinstance(notice, dict) else ""
            if not notice:
                if INTERNAL in raw_text:
                    return web.json_response({"ok": True, "kind": "skip", "block": "", "channelId": "", "nextSince": "", "data": {}})
                if raw_text:
                    console = str((templates.get("source") or {}).get("console") or "")
                    return web.json_response({"ok": True, "kind": "plain", "block": console, "channelId": "", "nextSince": "", "data": {}})
                raise ValueError("notice 或 rawText 必填")
            if notice.get("auto") is False:
                return web.json_response({"ok": True, "kind": "skip", "block": "", "channelId": "", "nextSince": "", "data": {}})
            fish_id = str(notice_fish_id or body.get("fishId") or _fish_from_cwd(runtime, str(body.get("cwd") or "")) or runtime.cloud_selected_uuid()).strip()
            if not fish_id:
                raise ValueError("fishId required")
            fish = runtime.fish_context(fish_id)
            client = runtime.client_for(fish_id)
            media_root = fish_paths_of(Path(fish["dataRoot"]))["chronicle-media"]
            limit = max(1, int(body.get("limit") or 40))
            base_days = max(1, min(14, int(body.get("baseDays") or 3)))
            timeout_ms = max(200.0, float(body.get("timeoutMs") or 3000))
            try:
                view = await read_unread_view(client, {
                    "sessionId": str(body.get("sessionId") or ""),
                    "notice": notice,
                    "limit": limit,
                    "baseDays": base_days,
                    "timeoutMs": timeout_ms,
                    "mediaRoot": media_root,
                }, templates)
            except Exception as error:
                runtime.log("read failed: " + str(error))
                return web.json_response({
                    "ok": True,
                    "kind": "failed",
                    "fishId": fish_id,
                    "block": _read_failed_block(runtime, templates, fish_id, notice, limit, base_days),
                    "error": str(error),
                    "channelId": "",
                    "nextSince": "",
                    "data": {},
                })
            if view.get("disabled"):
                return web.json_response({
                    "ok": True,
                    "kind": "notice",
                    "fishId": fish_id,
                    "disabled": True,
                    "block": "",
                    "unreadBlock": "",
                    "recallBlock": "",
                    "preloadImages": [],
                    "channelId": view.get("channelId") or "",
                    "nextSince": view.get("nextSince") or "",
                    "data": view.get("data") or {},
                })
            unread_block = str(view.get("block") or "")
            other_block = str(view.get("otherBlock") or "")
            recall_block = ""
            try:
                recall = await read_recall_view(client, {
                    "notice": notice,
                    "view": view,
                    "root": Path(fish["dataRoot"]),
                    "bondLookup": BondLookup(Path(fish["dataRoot"])),
                    "timeoutMs": max(timeout_ms, 2500),
                    "otherBlock": other_block,
                }, templates)
                recall_block = str((recall or {}).get("block") or "")
            except Exception as error:
                runtime.log("recall failed: " + str(error))
                recall_block = recall_minimal_block(templates, other_block)
            return web.json_response({
                "ok": True,
                "kind": "notice",
                "fishId": fish_id,
                "disabled": False,
                "block": unread_block + recall_block,
                "unreadBlock": unread_block,
                "recallBlock": recall_block,
                "preloadImages": preload_images_of((view.get("data") or {}).get("events"), media_root, str(view.get("channelId") or "")),
                "channelId": str(view.get("channelId") or ""),
                "nextSince": str(view.get("nextSince") or ""),
                "data": view.get("data") or {},
            })
        except Exception as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)

    async def render(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("请求体必须是对象")
            action = str(body.get("action") or "")
            if action == "session-title":
                return web.json_response({"ok": True, "text": _session_title(templates, str(body.get("roomId") or ""), str(body.get("roomName") or ""))})
            raw_text = str(body.get("rawText") or "")
            raw_notice = notice_of(raw_text) if raw_text else None
            notice_fish_id = str((raw_notice or {}).get("fish_id") or "").strip() if isinstance(raw_notice, dict) else ""
            fish_id = str(notice_fish_id or body.get("fishId") or runtime.cloud_selected_uuid()).strip()
            if action == "text":
                text = _text_at(templates, str(body.get("section") or ""), str(body.get("key") or ""))
                values = body.get("values") if isinstance(body.get("values"), dict) else {}
                return web.json_response({"ok": True, "text": _fill(text, values)})
            if not fish_id:
                raise ValueError("fishId required")
            fish = runtime.fish_context(fish_id)
            root = Path(fish["dataRoot"])
            media_root = fish_paths_of(root)["chronicle-media"]
            if action == "notification":
                notification = body.get("notification") if isinstance(body.get("notification"), dict) else {}
                prefix = "" if body.get("includePrefix") is False else work_prefix(root, fish["uuid"], templates)
                text = prefix + render_notification(notification, templates, fish["uuid"], media_root=media_root)
                return web.json_response({"ok": True, "text": text})
            if action == "work-prefix":
                return web.json_response({"ok": True, "text": work_prefix(root, fish["uuid"], templates)})
            if action == "briefing":
                text = build_briefing(
                    str(body.get("platformId") or "unknown"),
                    BondLookup(root),
                    str(body.get("sessionId") or ""),
                    str(body.get("actorId") or ""),
                    str(body.get("chatId") or ""),
                    bool(body.get("auto", True)),
                    str(body.get("roomKind") or ""),
                    str(body.get("room") or ""),
                    templates=templates,
                    fish_id=fish["uuid"],
                )
                if body.get("stripMarker") is True:
                    text = re.sub(r"^<!--GHC_LIFE [\s\S]*?-->\r?\n?", "", text, count=1)
                return web.json_response({"ok": True, "text": text})
            if action == "turn-rule":
                return web.json_response({"ok": True, "text": with_turn_rule(str(body.get("text") or ""), templates)})
            if action == "system-prompt":
                audience = _room_audience(raw_notice) if raw_text else str(body.get("audience") or "")
                text = build_system_prompt(root, asset_root, audience)
                return web.json_response({"ok": True, "text": text})
            raise ValueError("未知 render action：" + action)
        except Exception as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)

    async def room(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("请求体必须是对象")
            action = str(body.get("action") or "")
            fish_id = str(body.get("fishId") or runtime.cloud_selected_uuid()).strip()
            if not fish_id:
                raise ValueError("fishId required")
            runtime.fish_context(fish_id)
            client = runtime.client_for(fish_id)
            channel = str(body.get("channel") or body.get("room") or "").strip()
            if action == "info":
                try:
                    info = await client.room_info(channel, timeout=5)
                except Exception:
                    info = None
                return web.json_response({"ok": True, "room": info})
            if action == "rewind":
                await client.rewind_read_since(channel)
                return web.json_response({"ok": True})
            if action == "mark":
                await client.mark_read(channel, str(body.get("since") or ""), str(body.get("mode") or "max"))
                return web.json_response({"ok": True})
            if action == "persist-host":
                host_id = str(body.get("hostId") or "").strip()
                persisted = False
                if channel and host_id:
                    for index in range(5):
                        try:
                            if await client.persist_host(channel, host_id, timeout=5):
                                persisted = True
                                break
                        except Exception:
                            pass
                        if index < 4:
                            await asyncio.sleep(1.0 * (index + 1))
                return web.json_response({"ok": True, "persisted": persisted})
            raise ValueError("未知 room action：" + action)
        except Exception as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)

    async def antiba_check(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("请求体必须是对象")
            fish_id = str(body.get("fishId") or body.get("fish_id") or runtime.cloud_selected_uuid()).strip()
            if not fish_id:
                raise ValueError("fishId required")
            return web.json_response(antiba_check_payload(runtime, fish_id, body))
        except Exception as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)

    app = web.Application(client_max_size=1024 * 1024)
    app.router.add_get("/", ui)
    app.router.add_get("/ui", ui)
    app.router.add_route("GET", "/api/ghc-life-admin", admin_handler)
    app.router.add_route("POST", "/api/ghc-life-admin", admin_handler)
    app.router.add_get("/api/core/fish-context", fish_context)
    app.router.add_post("/api/core/read", read_prompt)
    app.router.add_post("/api/core/render", render)
    app.router.add_post("/api/core/room", room)
    app.router.add_post("/api/core/antiba/check", antiba_check)
    app.router.add_get("/health", health)
    return app


async def serve(args) -> None:
    asset_root = Path(args.asset_root).resolve() if args.asset_root else MODULE_ROOT
    home = Path(args.home).expanduser().resolve()
    runtime = CoreRuntime(
        home=home,
        asset_root=asset_root,
        bridge_port=args.bridge_port,
        proxy_port=args.proxy_port,
        log=lambda message: print(message, flush=True),
    )
    await runtime.start()
    app = make_app(runtime, asset_root)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", args.port)
    await site.start()
    runtime.log(f"core listening on 127.0.0.1:{args.port} home={home}")
    stop = asyncio.Event()
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        await stop.wait()
    finally:
        await runner.cleanup()
        await runtime.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="GhcBionicPerson local core service")
    parser.add_argument("--home", default=os.environ.get("GHC_HOME") or str(Path.home() / ".dsh" / "ghc-modules-bioniclife"))
    parser.add_argument("--asset-root", default=os.environ.get("GHC_ASSET_ROOT") or "")
    parser.add_argument("--port", type=int, default=int(os.environ.get("GHC_CORE_PORT") or 6196))
    parser.add_argument("--bridge-port", type=int, default=int(os.environ.get("GHC_BRIDGE_PORT") or 6197))
    parser.add_argument("--proxy-port", type=int, default=int(os.environ.get("GHC_LIFE_PROXY_PORT") or 7300))
    args = parser.parse_args()
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
