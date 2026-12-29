"""life-mcp 工具注册表：名称 -> 分组 -> JSON Schema -> handler，零业务分发。"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def schema(
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
    additional: bool = False,
    with_fish: bool = True,
) -> dict[str, Any]:
    props = dict(properties or {})
    if with_fish and "fish_id" not in props:
        props["fish_id"] = {
            "type": "string",
            "description": "鱼 UUID；多鱼接入时必填，单鱼可省略（当前鱼编号见会话开头【当前鱼】）",
        }
    result: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        result["required"] = list(required)
    result["additionalProperties"] = additional
    return result


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, dict[str, Any]] = {}

    def register(
        self,
        name: str,
        group: str,
        description: str,
        input_schema: dict[str, Any],
        handler: Handler,
    ) -> None:
        if name in self._tools:
            raise RuntimeError(f"工具重复注册：{name}")
        self._tools[name] = {
            "name": name,
            "group": group,
            "description": description,
            "schema": input_schema,
            "handler": handler,
        }

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": item["name"], "description": item["description"], "inputSchema": item["schema"]}
            for item in self._tools.values()
        ]

    async def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        item = self._tools.get(name)
        if item is None:
            raise RuntimeError(f"未知工具：{name}")
        return await item["handler"](dict(arguments or {}))
