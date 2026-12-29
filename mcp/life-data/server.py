"""life-data：人生数据面 MCP（stdio）→ 公共核心服务工具注册表。"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

MODULE_ROOT = Path(__file__).resolve().parents[2]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import context
from core.tools import ToolContext, call_tool, tool_specs
from registry import ToolRegistry, schema
from stdio_server import run_stdio

SERVER_INFO = {"name": "life-data", "version": "0.2.0"}

REGISTRY = ToolRegistry()
CTX = ToolContext(
    base_url=os.environ.get("GHC_LIFE_URL", "http://127.0.0.1:7300"),
    fish_resolver=context.resolve_fish_id,
    root_resolver=context.fish_root,
)


def make_handler(name: str):
    async def handler(arguments: dict[str, Any]) -> dict[str, Any]:
        return await call_tool(name, arguments, CTX)

    return handler


for _spec in tool_specs(mcp_only=True):
    REGISTRY.register(
        _spec["name"],
        _spec["group"],
        _spec["description"],
        schema(_spec.get("properties"), _spec.get("required"), _spec.get("additional", False)),
        make_handler(_spec["name"]),
    )


if __name__ == "__main__":
    run_stdio(REGISTRY, SERVER_INFO)
