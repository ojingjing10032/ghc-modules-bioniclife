"""life-media：图库面 MCP（stdio）→ 7301 图库引擎（路径入参，索引随目录）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))  # 模块根：公共 core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # mcp/ 根：共享 registry/upstream

from registry import ToolRegistry
import tools_media
from stdio_server import run_stdio
from upstream import request

SERVER_INFO = {"name": "life-media", "version": "0.1.0"}
UNAVAILABLE_PAYLOAD = {
    "ok": False,
    "available": False,
    "code": "MEDIA_ENGINE_NOT_DEPLOYED",
    "message": "本机未部署图库引擎（7301，可选组件），直接跳过找图即可；不影响发图、人生数据和编年史附件。",
}

REGISTRY = ToolRegistry()
tools_media.register(REGISTRY)


def engine_available() -> bool:
    try:
        data = request("media", "GET", "/health", timeout=1.5)
    except Exception:
        return False
    return isinstance(data, dict) and data.get("ok") is not False


if __name__ == "__main__":
    run_stdio(REGISTRY, SERVER_INFO, tools_available=engine_available, unavailable=UNAVAILABLE_PAYLOAD)
