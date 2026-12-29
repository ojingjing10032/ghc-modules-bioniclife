from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

from .core_api import CoreApi


class CoreServiceError(RuntimeError):
    pass


class CoreService:
    def __init__(self, *, url: str, owned: bool, proc: subprocess.Popen | None = None):
        self.url = str(url).rstrip("/")
        self.owned = bool(owned)
        self.proc = proc
        self.api = CoreApi(self.url)

    async def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if not self.owned or proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            await asyncio.to_thread(proc.wait, 5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _same_path(left: str, right: str) -> bool:
    a = os.path.normcase(os.path.abspath(str(left or "").strip()))
    b = os.path.normcase(os.path.abspath(str(right or "").strip()))
    return bool(a and b and a == b)


async def ensure_core(*, data_dir: Path, module_root: Path, core_port: int = 6196, bridge_port: int = 6197, proxy_port: int = 7300, log=lambda message: None) -> CoreService:
    port = max(1, int(core_port or 6196))
    url = f"http://127.0.0.1:{port}"
    api = CoreApi(url)
    health = await api.health(1500)
    if health:
        home = str(health.get("home") or "")
        if not home:
            raise CoreServiceError("端口上的服务不是公共核心（缺少 home）：" + url)
        if not _same_path(home, str(data_dir)):
            raise CoreServiceError("端口上的核心服务属于其它数据目录：" + home)
        log("core reused at " + url)
        return CoreService(url=url, owned=False)

    module_root = Path(module_root)
    script = module_root / "core" / "server.py"
    if not script.is_file():
        raise CoreServiceError("找不到公共核心服务 core/server.py")
    log_dir = Path(data_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, str(script),
        "--home", str(data_dir),
        "--asset-root", str(module_root),
        "--port", str(port),
        "--bridge-port", str(int(bridge_port or 6197)),
        "--proxy-port", str(int(proxy_port or 7300)),
    ]
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    with open(log_dir / "core.log", "ab") as log_file:
        proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT, env=env, creationflags=flags)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        health = await api.health(1500)
        if health:
            home = str(health.get("home") or "")
            if not home:
                try:
                    proc.terminate()
                except Exception:
                    pass
                raise CoreServiceError("端口上的服务不是公共核心（缺少 home）：" + url)
            if not _same_path(home, str(data_dir)):
                try:
                    proc.terminate()
                except Exception:
                    pass
                raise CoreServiceError("端口上的核心服务属于其它数据目录：" + home)
            log("core service ready: " + url)
            return CoreService(url=url, owned=True, proc=proc)
        if proc.poll() is not None:
            raise CoreServiceError("core service exited: code=" + str(proc.returncode))
        await asyncio.sleep(0.25)
    try:
        proc.terminate()
    except Exception:
        pass
    raise CoreServiceError("core service failed to start: " + url)
