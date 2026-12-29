from __future__ import annotations

import asyncio
import json
from urllib.parse import quote

import aiohttp


class LifeChannel:
    """身体通道：连云端控制面 WS，把 bridge 帧转给本机宿主 bridge HTTP（127.0.0.1:<bridge_port>）。"""

    def __init__(self, *, uuid: str, base_url: str, token: str, plugin_id: str, bridge_port: int = 6197, log=None):
        self.uuid = str(uuid or "").strip()
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.token = str(token or "").strip()
        self.plugin_id = str(plugin_id or "").strip()
        self.bridge_port = int(bridge_port or 6197)
        self.log = log if callable(log) else (lambda message: None)
        self.state = "off"
        self.reconnects = 0
        self.started_at = 0.0
        self.stopped = True
        self.task: asyncio.Task | None = None
        self.retry = 1.0

    def start(self) -> None:
        if not self.stopped:
            return
        self.stopped = False
        self.started_at = asyncio.get_event_loop().time()
        self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self.stopped = True
        self.state = "off"
        task = self.task
        self.task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    def status(self) -> dict:
        return {"state": self.state, "reconnects": self.reconnects, "startedAt": int(self.started_at * 1000)}

    def _ws_url(self) -> str:
        base = self.base_url
        if base.startswith("https://"):
            base = "wss://" + base[len("https://"):]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://"):]
        url = f"{base}/console/api/body/{self.uuid}/ws?token={quote(self.token, safe='')}"
        if self.plugin_id:
            url += "&plugin=" + quote(self.plugin_id, safe="")
        return url

    async def _loop(self) -> None:
        while not self.stopped:
            try:
                await self._connect_once()
            except asyncio.CancelledError:
                break
            except Exception as error:
                status = int(getattr(error, "status", 0) or 0)
                self.state = "denied" if status in (401, 403) else "error"
                self.log("body channel failed: " + str(error))
            if self.stopped:
                break
            self.retry = min(self.retry * 2, 15.0)
            self.reconnects += 1
            await asyncio.sleep(self.retry)

    async def _connect_once(self) -> None:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.ws_connect(self._ws_url(), heartbeat=None, autoping=True) as socket:
                self.state = "online"
                self.retry = 1.0
                self.log("body channel online: " + self.uuid)
                send_lock = asyncio.Lock()
                heartbeat = asyncio.create_task(self._heartbeat(socket, send_lock))
                tasks: set[asyncio.Task] = set()
                bridge_timeout = aiohttp.ClientTimeout(total=300)
                async with aiohttp.ClientSession(timeout=bridge_timeout) as bridge_session:
                    try:
                        async for message in socket:
                            if message.type == aiohttp.WSMsgType.TEXT:
                                # 每个 bridge 帧是独立 jobId，不能等待前一个 /turn 的首响应才读下一帧
                                task = asyncio.create_task(self._on_text(socket, message.data, send_lock, bridge_session))
                                tasks.add(task)
                                task.add_done_callback(tasks.discard)
                            elif message.type == aiohttp.WSMsgType.BINARY:
                                continue
                            elif message.type in (
                                aiohttp.WSMsgType.CLOSE,
                                aiohttp.WSMsgType.CLOSING,
                                aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.ERROR,
                            ):
                                break
                    finally:
                        heartbeat.cancel()
                        try:
                            await heartbeat
                        except (asyncio.CancelledError, Exception):
                            pass
                        pending = list(tasks)
                        for task in pending:
                            task.cancel()
                        if pending:
                            await asyncio.gather(*pending, return_exceptions=True)
                        if self.state == "online":
                            self.state = "off"

    async def _heartbeat(self, socket, send_lock: asyncio.Lock) -> None:
        try:
            while True:
                await asyncio.sleep(25)
                async with send_lock:
                    await socket.send_str('{"type":"ping"}')
        except (asyncio.CancelledError, Exception):
            return

    async def _on_text(self, socket, raw: str, send_lock: asyncio.Lock, bridge_session: aiohttp.ClientSession) -> None:
        try:
            frame = json.loads(str(raw))
        except ValueError:
            return
        if not isinstance(frame, dict) or frame.get("type") != "bridge":
            return
        action = str(frame.get("action") or "").strip().lstrip("/")
        payload = dict(frame.get("payload") or {}) if isinstance(frame.get("payload"), dict) else {}
        payload["fishId"] = self.uuid
        status = 502
        result = {"ok": False, "error": "本地 bridge 不可达"}
        try:
            async with bridge_session.post(
                f"http://127.0.0.1:{self.bridge_port}/{action}",
                json=payload,
            ) as response:
                status = response.status
                try:
                    result = await response.json(content_type=None)
                except Exception:
                    result = {"ok": False, "error": "本地 bridge 返回非 JSON"}
        except Exception as error:
            result = {"ok": False, "error": "本地 bridge 不可达：" + str(error)[:200]}
        try:
            async with send_lock:
                await socket.send_str(json.dumps({
                    "type": "result",
                    "jobId": frame.get("jobId"),
                    "status": status,
                    "result": result,
                }, ensure_ascii=False))
        except Exception:
            pass
