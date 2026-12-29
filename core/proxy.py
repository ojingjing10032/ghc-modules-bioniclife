from __future__ import annotations

from pathlib import Path
from urllib.parse import quote, unquote

import aiohttp
from aiohttp import web

from .antiba import check_antiba, load_antiba_config, normalize_texts
from .media_identify import enrich_event_identify_body


def antiba_check_payload(runtime, fish_id: str, body: dict) -> dict:
    texts = normalize_texts(body.get("texts"), body.get("text") if isinstance(body.get("text"), str) else "")
    fish = runtime.fish_context(fish_id)
    result = check_antiba(load_antiba_config(Path(fish["configDir"])), texts, force=body.get("force") is True)
    tool = str(body.get("tool") or "")[:80]
    if result.get("allow") and not result.get("forced"):
        return {"allow": True, "hits": result.get("hits") or []}
    if result.get("forced"):
        reason = str(body.get("reason") or body.get("force_reason") or "").strip()[:200]
        runtime.log(f"[antiba] force tool={tool} reason={reason} hits={'|'.join(result.get('phrases') or [])}")
        return {"allow": True, "forced": True, "hits": result.get("hits") or []}
    runtime.log(f"[antiba] block tool={tool} hits={'|'.join(result.get('phrases') or [])}")
    return {"allow": False, "message": result.get("message", ""), "hits": result.get("hits") or []}


def create_proxy_app(runtime):
    async def handle(request: web.Request) -> web.Response:
        fish_id = ""
        path = request.path_qs or "/"
        if path.startswith("/f/"):
            rest = path[3:]
            cut = min([index for index in (rest.find("/"), rest.find("?")) if index >= 0] or [-1])
            raw_id = rest if cut < 0 else rest[:cut]
            try:
                fish_id = unquote(raw_id)
            except Exception:
                fish_id = raw_id
            tail = "" if cut < 0 else rest[cut:]
            path = ("/" + tail) if tail.startswith("?") else (tail or "/")
        if not fish_id:
            fish_id = str(request.headers.get("X-GHC-Fish") or "").strip()
        attached = runtime.attached_fish_ids()
        if not fish_id:
            if len(attached) == 1:
                fish_id = next(iter(attached))
            else:
                code = "FISH_REQUIRED" if attached else "NO_FISH_ATTACHED"
                message = "多鱼接入：请使用 /f/<fishId>/... 或 X-GHC-Fish 指定鱼" if attached else "尚未接入任何鱼"
                return web.json_response({"ok": False, "error": {"code": code, "message": message}}, status=400 if attached else 503)
        if fish_id not in attached:
            return web.json_response({"ok": False, "error": {"code": "FISH_NOT_ATTACHED", "message": "鱼未接入本身体：" + fish_id}}, status=404)
        clean_path = path.split("?", 1)[0]
        if clean_path == "/antiba/check" and request.method == "POST":
            try:
                body = await request.json()
            except Exception:
                return web.json_response({"ok": False, "error": {"code": "BAD_JSON", "message": "请求体不是 JSON"}}, status=400)
            if not isinstance(body, dict):
                return web.json_response({"ok": False, "error": {"code": "BAD_JSON", "message": "请求体必须是对象"}}, status=400)
            return web.json_response(antiba_check_payload(runtime, fish_id, body))
        raw_body = await request.read() if request.method not in ("GET", "HEAD") else None
        if request.method == "POST" and clean_path == "/v1/events" and raw_body:
            fish = runtime.fish_context(fish_id)
            raw_body = await enrich_event_identify_body(fish["dataRoot"], raw_body)
            request_path = path
        else:
            request_path = path
        if runtime.plugin_id and clean_path.startswith("/v1/events"):
            request_path += ("&" if "?" in request_path else "?") + "plugin=" + quote(runtime.plugin_id, safe="")
        target_url = runtime.cloud_base().rstrip("/") + "/f/" + quote(fish_id, safe="") + request_path
        headers = {"X-Console-Token": runtime.cloud_token()}
        content_type = request.headers.get("content-type")
        if content_type:
            headers["content-type"] = content_type
        timeout = aiohttp.ClientTimeout(total=120)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(
                    request.method,
                    target_url,
                    headers=headers,
                    data=raw_body if request.method not in ("GET", "HEAD") else None,
                    allow_redirects=False,
                ) as upstream:
                    body = await upstream.read()
                    response_headers = {}
                    if upstream.headers.get("content-type"):
                        response_headers["content-type"] = upstream.headers["content-type"]
                    return web.Response(status=upstream.status, body=body, headers=response_headers)
        except Exception as error:
            return web.json_response({"ok": False, "error": {"code": "CLOUD_UNREACHABLE", "message": "云端不可达：" + str(error)[:200]}}, status=502)

    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.router.add_route("*", "/{tail:.*}", handle)
    return app
