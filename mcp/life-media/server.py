"""life-media：图库面 MCP（stdio）→ 7301 图库引擎（路径入参，索引随目录）。

工具列表恒定 7 个（不随引擎状态增删，避免提示词前缀变化打掉缓存）；
调用工具时才懒探活/懒拉起引擎，模型缺失时返回不可用提示。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))  # 模块根：公共 core
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # mcp/ 根：共享 registry/upstream
sys.path.insert(0, str(Path(__file__).resolve().parent))  # life-media：engine_guard

from registry import ToolRegistry
import tools_media
from engine_guard import ensure_engine
from stdio_server import run_stdio

SERVER_INFO = {"name": "life-media", "version": "0.1.0"}
UNAVAILABLE_PAYLOAD = {
    "ok": False,
    "available": False,
    "code": "MEDIA_ENGINE_NOT_DEPLOYED",
    "message": "图库引擎（7301）暂不可用或模型未安装，直接跳过找图即可；不影响发图、人生数据和编年史附件。",
}

REGISTRY = ToolRegistry()
tools_media.register(REGISTRY)


if __name__ == "__main__":
    run_stdio(REGISTRY, SERVER_INFO, before_call=ensure_engine, unavailable=UNAVAILABLE_PAYLOAD)
