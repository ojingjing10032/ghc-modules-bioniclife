"""生命服务 HTTP 客户端：7300/7301 统一入口，超时与错误归一。"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class UpstreamError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def base_urls() -> dict[str, str]:
    return {
        "life": os.environ.get("GHC_LIFE_URL", "http://127.0.0.1:7300").rstrip("/"),
        "media": os.environ.get("GHC_MEDIA_URL", "http://127.0.0.1:7301").rstrip("/"),
    }


def request(
    service: str,
    method: str,
    path: str,
    query: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 30.0,
    fish_id: str = "",
) -> dict[str, Any]:
    base = base_urls().get(service)
    if not base:
        raise UpstreamError("UPSTREAM_INVALID", f"未知服务：{service}")
    if service == "life" and fish_id:
        base = base + "/f/" + urllib.parse.quote(str(fish_id), safe="")
    url = base + path
    if query:
        cleaned = {key: value for key, value in query.items() if value is not None and value != ""}
        if cleaned:
            url += "?" + urllib.parse.urlencode(cleaned)
    data = None
    headers: dict[str, str] = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")
        raise UpstreamError("UPSTREAM_HTTP", f"{method} {path} HTTP {error.code}: {detail[:300]}", error.code) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise UpstreamError("UPSTREAM_UNREACHABLE", f"{method} {path} 不可达：{error}") from error
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        return {"ok": True, "text": raw.decode("utf-8", "replace")}
