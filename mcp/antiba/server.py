"""antiba：发送前口癖/八股自检 MCP（stdio）→ 公共核心服务。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parents[2]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.core_api import CoreApi
from registry import ToolRegistry, schema
from stdio_server import run_stdio

SERVER_INFO = {"name": "antiba", "version": "0.2.0"}
CORE_URL = str(os.environ.get("GHC_CORE_URL") or ("http://127.0.0.1:" + str(os.environ.get("GHC_CORE_PORT") or 6196))).rstrip("/")
API = CoreApi(CORE_URL)
REGISTRY = ToolRegistry()


async def _check(arguments: dict) -> dict:
    payload = {
        "fishId": str(arguments.get("fish_id") or arguments.get("fishId") or "").strip(),
        "texts": arguments.get("texts"),
        "text": arguments.get("text") if isinstance(arguments.get("text"), str) else "",
        "tool": str(arguments.get("tool") or "")[:80],
        "force": arguments.get("force") is True,
        "reason": str(arguments.get("force_reason") or arguments.get("reason") or "").strip()[:200],
    }
    data = await API.antiba(payload, timeout_ms=10000)
    if data.get("allow") and not data.get("forced"):
        return {"ok": True, "allow": True}
    if data.get("forced"):
        return {"ok": True, "allow": True, "forced": True, "hits": data.get("hits") or []}
    if not data.get("allow"):
        return {"ok": True, "allow": False, "message": data.get("message") or "", "hits": data.get("hits") or []}
    raise RuntimeError("核心服务返回无效口癖结果")


REGISTRY.register(
    "antiba_check",
    "antiba",
    "发送前口癖/八股自检（公共核心口癖规则）。仅用于说明未注明内置口癖拦截的发送工具：发送前把要发出去的文字传进来一次；发送工具说明已注明“内置口癖/八股拦截”（命中返回 antiba_blocked）的，直接调用发送工具，不要先调本工具；被拦后按命中片段改写或用 force+force_reason 直接重发。",
    schema({
        "texts": {"type": "array", "description": "要检查的文本列表；每项可为字符串，或 {field,text} 对象"},
        "text": {"type": "string", "description": "单条文本快捷写法（与 texts 合并检查）"},
        "tool": {"type": "string", "description": "即将调用的发送工具名（仅日志记录用）"},
        "force": {"type": "boolean", "description": "确认正常词义/引用时放行并记录理由"},
        "force_reason": {"type": "string", "description": "force 的理由"},
    }),
    _check,
)


if __name__ == "__main__":
    run_stdio(REGISTRY, SERVER_INFO)
