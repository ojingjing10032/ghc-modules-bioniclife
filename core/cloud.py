from __future__ import annotations

import json
from urllib.parse import quote, urlencode

import aiohttp


class CloudError(RuntimeError):
    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


def _error_text(data, status: int) -> str:
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or f"HTTP {status}")
        if isinstance(error, str) and error:
            return error
        if data.get("message"):
            return str(data.get("message"))
    return f"HTTP {status}"


class CloudClient:
    def __init__(self, base_url: str, token: str = ""):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.token = str(token or "").strip()

    async def login(self, username: str, password: str) -> dict:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout, cookie_jar=aiohttp.DummyCookieJar()) as session:
            async with session.post(
                self.base_url + "/console/api/login",
                json={"username": username, "password": password},
            ) as response:
                data = await response.json(content_type=None)
                if response.status != 200:
                    raise CloudError(_error_text(data, response.status), response.status)
                account = str((data or {}).get("username") or username)
                cookie_parts = [item.split(";")[0].strip() for item in response.headers.getall("Set-Cookie", [])]
                cookie_parts = [item for item in cookie_parts if item]
                if not cookie_parts:
                    cookie_parts = [f"{key}={cookie.value}" for key, cookie in response.cookies.items()]
                cookie_header = "; ".join(cookie_parts)
                if not cookie_header:
                    raise CloudError("登录成功但未返回会话 Cookie", response.status)
            async with session.get(
                self.base_url + "/console/api/token",
                headers={"Cookie": cookie_header},
            ) as response:
                data = await response.json(content_type=None)
                if response.status != 200 or not (data or {}).get("token"):
                    raise CloudError(_error_text(data, response.status), response.status)
                return {"token": str(data["token"]), "username": account}

    async def fishes(self) -> list[dict]:
        data = await self._request("GET", "/console/api/fishes", timeout=15)
        items = (data or {}).get("fishes") if isinstance(data, dict) else []
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    async def _request(self, method: str, path: str, *, body=None, timeout: float = 15):
        headers = {}
        if self.token:
            headers["X-Console-Token"] = self.token
        if body is not None:
            headers["content-type"] = "application/json"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            kwargs = {"headers": headers}
            if body is not None:
                kwargs["json"] = body
            async with session.request(method, self.base_url + path, **kwargs) as response:
                data = await response.json(content_type=None)
                if response.status < 200 or response.status >= 300:
                    raise CloudError(_error_text(data, response.status), response.status)
                return data


class LifeClient:
    def __init__(self, base_url: str, token: str, uuid: str, plugin_id: str = "", session: aiohttp.ClientSession | None = None):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.token = str(token or "").strip()
        self.uuid = str(uuid or "").strip()
        self.plugin_id = str(plugin_id or "").strip()
        self.session = session

    def _url(self, path: str, query: dict | None = None) -> str:
        url = f"{self.base_url}/f/{self.uuid}{path}"
        params = {k: v for k, v in (query or {}).items() if v is not None and str(v) != ""}
        if self.plugin_id and path.rstrip("/") == "/v1/events":
            params["plugin"] = self.plugin_id
        if params:
            url += "?" + urlencode(params)
        return url

    async def request(self, method: str, path: str, *, query=None, body=None, timeout: float = 30):
        headers = {
            "X-Console-Token": self.token,
        }
        if body is not None:
            headers["content-type"] = "application/json"
        url = self._url(path, query)
        session = self.session
        owned = session is None or session.closed
        if owned:
            session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout))
        try:
            kwargs = {"headers": headers, "timeout": aiohttp.ClientTimeout(total=timeout)}
            if body is not None:
                kwargs["json"] = body
            async with session.request(method, url, **kwargs) as response:
                text = await response.text()
                try:
                    data = json.loads(text) if text else None
                except ValueError:
                    data = None
                if response.status < 200 or response.status >= 300:
                    raise CloudError(_error_text(data, response.status), response.status)
                return data
        finally:
            if owned:
                await session.close()

    async def get(self, path: str, *, query=None, timeout: float = 1500 / 1000):
        return await self.request("GET", path, query=query, timeout=timeout)

    async def post(self, path: str, *, body=None, query=None, timeout: float = 5000 / 1000):
        return await self.request("POST", path, query=query, body=body, timeout=timeout)

    async def channels(self, timeout: float = 1.5) -> list[dict]:
        data = await self.get("/v1/channels", timeout=timeout)
        items = (data or {}).get("channels") if isinstance(data, dict) else []
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    async def unread(self, room_id: str, query: dict | None = None, timeout: float = 1.5) -> dict:
        data = await self.get(f"/v1/rooms/{quote(str(room_id), safe='')}/unread", query=query, timeout=timeout)
        return data if isinstance(data, dict) else {}

    async def person(self, actor_id: str, timeout: float = 1.5) -> dict:
        data = await self.get("/v1/people/" + quote(str(actor_id), safe=""), timeout=timeout)
        return data if isinstance(data, dict) else {}

    async def chronicle_search(self, body: dict, timeout: float = 1.5) -> dict:
        data = await self.post("/api/chronicle/search", body=body, timeout=timeout)
        return data if isinstance(data, dict) else {}

    async def chronicle_probe(self, terms: list[str], timeout: float = 1.5) -> dict:
        data = await self.post("/api/chronicle/probe", body={"terms": list(terms)}, timeout=timeout)
        return data if isinstance(data, dict) else {}

    async def mark_read(self, channel_id: str, since: str, mode: str = "max") -> None:
        if not channel_id or not since:
            return
        await self.post("/v1/channels/read-since", body={"id": channel_id, "since": since, "mode": mode}, timeout=5)

    async def rewind_read_since(self, channel_id: str) -> None:
        if not channel_id:
            return
        await self.post("/v1/channels/read-since", body={"id": channel_id, "mode": "rewind"}, timeout=5)

    async def room_info(self, room: str, timeout: float = 5):
        data = await self.get("/v1/rooms/" + quote(str(room or ""), safe=""), timeout=timeout)
        return data.get("room") if isinstance(data, dict) else None

    async def persist_host(self, room: str, host_id: str, timeout: float = 5) -> bool:
        if not room or not host_id:
            return False
        data = await self.post("/v1/channels/host", body={"id": room, "hostSessionId": host_id}, timeout=timeout)
        return bool(isinstance(data, dict) and data.get("ok") is not False)

    async def ingest(self, event: dict) -> dict:
        data = await self.post("/v1/events", body=event, timeout=5)
        return data if isinstance(data, dict) else {"ok": True}
