from __future__ import annotations

import json

import aiohttp

DEFAULT_CORE_URL = "http://127.0.0.1:6196"


class CoreApiError(RuntimeError):
    pass


class CoreApi:
    def __init__(self, base_url: str = DEFAULT_CORE_URL, timeout_ms: int = 30000):
        self.base_url = str(base_url or DEFAULT_CORE_URL).strip().rstrip("/")
        self.timeout_ms = max(500, int(timeout_ms or 30000))

    async def health(self, timeout_ms: int = 1500):
        timeout = aiohttp.ClientTimeout(total=max(0.2, float(timeout_ms) / 1000.0))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(self.base_url + "/health") as response:
                    if response.status != 200:
                        return None
                    data = await response.json(content_type=None)
                    return data if isinstance(data, dict) and data.get("ok") else None
        except Exception:
            return None

    async def request(self, method: str, path: str, *, query: dict | None = None, body: dict | None = None, timeout_ms: int | None = None):
        params = {key: str(value) for key, value in (query or {}).items() if value is not None and str(value) != ""}
        timeout = aiohttp.ClientTimeout(total=max(0.5, float(timeout_ms or self.timeout_ms) / 1000.0))
        headers = {"content-type": "application/json"} if body is not None else None
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(method.upper(), self.base_url + path, params=params or None, json=body, headers=headers) as response:
                    raw = await response.read()
                    try:
                        data = json.loads(raw.decode("utf-8")) if raw else {}
                    except ValueError:
                        data = {"ok": False, "error": "核心服务返回非 JSON"}
                    if response.status < 200 or response.status >= 300 or (isinstance(data, dict) and data.get("ok") is False):
                        detail = data.get("error") if isinstance(data, dict) else None
                        raise CoreApiError(str(detail or ("核心服务 HTTP " + str(response.status))))
                    return data if isinstance(data, dict) else {"ok": True, "data": data}
        except aiohttp.ClientError as error:
            raise CoreApiError("核心服务不可达：" + str(error)) from error

    async def get(self, path: str, query: dict | None = None, timeout_ms: int | None = None):
        return await self.request("GET", path, query=query, timeout_ms=timeout_ms)

    async def post(self, path: str, body: dict | None = None, timeout_ms: int | None = None):
        return await self.request("POST", path, body=body or {}, timeout_ms=timeout_ms)

    async def read(self, payload: dict, timeout_ms: int = 40000):
        return await self.post("/api/core/read", payload, timeout_ms=timeout_ms)

    async def render(self, payload: dict, timeout_ms: int = 30000) -> str:
        data = await self.post("/api/core/render", payload, timeout_ms=timeout_ms)
        return str(data.get("text") or "")

    async def room(self, payload: dict, timeout_ms: int = 30000):
        return await self.post("/api/core/room", payload, timeout_ms=timeout_ms)

    async def antiba(self, payload: dict, timeout_ms: int = 10000):
        return await self.post("/api/core/antiba/check", payload, timeout_ms=timeout_ms)

    async def admin_get(self, view: str, fish_id: str = ""):
        return await self.get("/api/ghc-life-admin", {"view": view, "fish": fish_id})
