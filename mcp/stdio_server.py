from __future__ import annotations

import asyncio
import json
import sys
from typing import Any


def run_stdio(registry, server_info: dict, *, protocol_version: str = "2025-06-18", tools_available=None, unavailable=None, before_call=None) -> None:
    def send(message: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def send_result(request_id: Any, payload: dict[str, Any]) -> None:
        send({"jsonrpc": "2.0", "id": request_id, "result": payload})

    def send_error(request_id: Any, code: int, message: str) -> None:
        send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})

    def is_available() -> bool:
        if callable(tools_available):
            return bool(tools_available())
        return True

    def handle_tools_call(request_id: Any, params: dict[str, Any]) -> None:
        if callable(before_call):
            ready = False
            try:
                ready = bool(before_call())
            except Exception:
                ready = False
            if not ready and unavailable is not None:
                payload = unavailable() if callable(unavailable) else unavailable
                send_result(request_id, {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]})
                return
        if unavailable is not None and not is_available():
            payload = unavailable() if callable(unavailable) else unavailable
            send_result(request_id, {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]})
            return
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        try:
            data = asyncio.run(registry.call(name, arguments))
            text = json.dumps(data, ensure_ascii=False, default=str)
            send_result(request_id, {"content": [{"type": "text", "text": text}]})
        except Exception as error:
            text = json.dumps({"ok": False, "error": {"code": type(error).__name__, "message": str(error)}}, ensure_ascii=False)
            send_result(request_id, {"content": [{"type": "text", "text": text}], "isError": True})

    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except ValueError:
            send_error(None, -32700, "JSON 解析失败")
            continue
        if not isinstance(message, dict):
            send_error(None, -32600, "请求必须是对象")
            continue
        method = str(message.get("method") or "")
        request_id = message.get("id")
        params = message.get("params") or {}
        if method == "initialize":
            requested = str(params.get("protocolVersion") or "").strip()
            send_result(
                request_id,
                {
                    "protocolVersion": requested or protocol_version,
                    "capabilities": {"tools": {}},
                    "serverInfo": server_info,
                },
            )
        elif method in ("notifications/initialized", "initialized"):
            continue
        elif method == "ping":
            send_result(request_id, {})
        elif method == "tools/list":
            tools = registry.list_tools() if unavailable is None or is_available() else []
            send_result(request_id, {"tools": tools})
        elif method == "tools/call":
            handle_tools_call(request_id, params)
        elif request_id is not None:
            send_error(request_id, -32601, f"未知方法：{method}")
