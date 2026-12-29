from __future__ import annotations

import asyncio
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, TCPConnector, web

from .channel import LifeChannel
from .chronicle_media import cleanup_loop
from .cloud import CloudClient, LifeClient
from .config import DEFAULT_CLOUD_BASE_URL, data_root_of, ensure_plugin_id, load_cloud_config, migrate_cloud_config, migrate_legacy_fish_config, normalize_fish_list, save_cloud_config
from .git_sync import GitSync
from .memory_organizer import organizer_loop
from .proxy import create_proxy_app


class CoreRuntime:
    def __init__(self, *, home: Path, asset_root: Path, bridge_port: int = 6197, proxy_port: int = 7300, log=None):
        self.home = Path(home)
        self.asset_root = Path(asset_root)
        self.config_dir = self.home / "config"
        self.data_root = self.home
        self.runtime_dir = self.home / "runtime"
        self.bridge_port = int(bridge_port or 6197)
        self.proxy_port = int(proxy_port or 7300)
        self.log = log if callable(log) else (lambda message: print(message, flush=True))
        self.plugin_id = ""
        self.fishes: dict[str, dict] = {}
        self.proxy_runner: web.AppRunner | None = None
        self._http_session: ClientSession | None = None
        self.runtime_auth_key = ""
        self.last_error = ""

    def cloud_base(self) -> str:
        value = load_cloud_config(self.config_dir)
        return str(value.get("baseUrl") or "").strip().rstrip("/")

    def cloud_token(self) -> str:
        value = load_cloud_config(self.config_dir)
        return str(value.get("token") or "").strip()

    def cloud_selected_uuid(self) -> str:
        value = load_cloud_config(self.config_dir)
        return str(value.get("selectedFishUuid") or "").strip()

    def attached_fish_ids(self) -> set[str]:
        return set(self.fishes.keys())

    def fish_contexts_payload(self) -> dict:
        current = load_cloud_config(self.config_dir)
        fishes = []
        for item in current.get("fishes") or []:
            uuid = str(item.get("uuid") or "").strip()
            if not uuid:
                continue
            root = data_root_of(self.data_root, uuid)
            fishes.append({
                "uuid": uuid,
                "name": str(item.get("name") or uuid).strip() or uuid,
                "dataRoot": str(root),
                "configDir": str(root / "config"),
            })
        return {
            "ok": True,
            "selectedFishUuid": str(current.get("selectedFishUuid") or ""),
            "fishes": fishes,
        }

    def fish_context(self, uuid: str) -> dict:
        fish_id = str(uuid or "").strip()
        if fish_id in self.fishes:
            return self.fishes[fish_id]
        current = load_cloud_config(self.config_dir)
        for item in current.get("fishes") or []:
            if item.get("uuid") == fish_id:
                root = data_root_of(self.data_root, fish_id)
                return {
                    "uuid": fish_id,
                    "name": item.get("name") or fish_id,
                    "dataRoot": str(root),
                    "configDir": str(root / "config"),
                    "stateDir": str(root / "state"),
                }
        raise ValueError("鱼上下文不存在：" + fish_id)

    def client_for(self, uuid: str, base_url: str | None = None, token: str | None = None) -> LifeClient:
        current = load_cloud_config(self.config_dir)
        base = base_url if base_url is not None else str(current.get("baseUrl") or "").rstrip("/")
        value = token if token is not None else str(current.get("token") or "")
        return LifeClient(base, value, uuid, self.plugin_id, session=self._http_session)

    async def ensure_proxy(self) -> None:
        if self.proxy_runner is not None:
            return
        app = create_proxy_app(self)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", self.proxy_port)
        await site.start()
        self.proxy_runner = runner
        self.log(f"proxy listening on 127.0.0.1:{self.proxy_port}")

    def proxy_status(self) -> dict:
        if self.proxy_runner is None:
            return {"state": "off", "port": self.proxy_port, "host": "127.0.0.1", "fishes": sorted(self.fishes.keys())}
        return {"state": "listening", "port": self.proxy_port, "host": "127.0.0.1", "fishes": sorted(self.fishes.keys())}

    async def stop_fish(self, uuid: str) -> None:
        fish = self.fishes.pop(uuid, None)
        if not fish:
            return
        for task in fish.get("tasks") or []:
            task.cancel()
        if fish.get("channel"):
            try:
                await fish["channel"].stop()
            except Exception:
                pass
        if fish.get("git"):
            try:
                await fish["git"].stop()
            except Exception:
                pass

    async def stop_runtime(self) -> None:
        for uuid in list(self.fishes.keys()):
            await self.stop_fish(uuid)
        self.runtime_auth_key = ""

    async def start_fish(self, uuid: str, name: str, base_url: str, token: str) -> None:
        root = data_root_of(self.data_root, uuid)
        config_dir = root / "config"
        config_dir.mkdir(parents=True, exist_ok=True)
        root.mkdir(parents=True, exist_ok=True)
        git = GitSync(
            data_dir=root,
            runtime_dir=self.runtime_dir,
            base_url=base_url,
            token=token,
            uuid=uuid,
            plugin_id=self.plugin_id,
            asset_root=self.asset_root,
            log=self.log,
        )
        git.start()
        channel = LifeChannel(uuid=uuid, base_url=base_url, token=token, plugin_id=self.plugin_id, bridge_port=self.bridge_port, log=self.log)
        channel.start()
        tasks = [
            asyncio.create_task(cleanup_loop(config_dir, root, self.log)),
            asyncio.create_task(organizer_loop(config_dir, lambda fish_id=uuid: self.client_for(fish_id), root / "state" / "memory-organizer.json", self.log)),
        ]
        self.fishes[uuid] = {
            "uuid": uuid,
            "name": name or uuid,
            "dataRoot": str(root),
            "configDir": str(config_dir),
            "stateDir": str(root / "state"),
            "git": git,
            "channel": channel,
            "tasks": tasks,
            "active": True,
        }

    async def start_runtime(self, current: dict) -> None:
        self.last_error = ""
        base_url = str(current.get("baseUrl") or "").strip().rstrip("/")
        token = str(current.get("token") or "").strip()
        fishes = normalize_fish_list(current.get("fishes") or [])
        if not base_url or not token or not fishes:
            await self.stop_runtime()
            return
        plugin = ensure_plugin_id(self.config_dir)
        self.plugin_id = str(plugin.get("pluginId") or "")
        auth_key = base_url + "\n" + token + "\n" + self.plugin_id
        if auth_key != self.runtime_auth_key:
            await self.stop_runtime()
            self.runtime_auth_key = auth_key
        wanted = {item["uuid"]: item for item in fishes}
        for uuid in list(self.fishes.keys()):
            if uuid not in wanted:
                await self.stop_fish(uuid)
        for uuid, item in wanted.items():
            existing = self.fishes.get(uuid)
            if existing:
                existing["name"] = item["name"] or uuid
                continue
            await self.start_fish(uuid, item["name"], base_url, token)
        await self.ensure_proxy()
        self.log("cloud runtime started: fishes=" + ",".join(sorted(self.fishes.keys())) + " plugin=" + self.plugin_id)

    async def start(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        migrate_cloud_config(self.config_dir)
        migrate_legacy_fish_config(self.home)
        plugin = ensure_plugin_id(self.config_dir)
        self.plugin_id = str(plugin.get("pluginId") or "")
        await self.ensure_proxy()
        if self._http_session is None or self._http_session.closed:
            self._http_session = ClientSession(timeout=ClientTimeout(total=None), connector=TCPConnector(limit=32, keepalive_timeout=60))
        current = load_cloud_config(self.config_dir)
        if current.get("baseUrl") and current.get("token") and current.get("fishes"):
            await self.start_runtime(current)

    async def stop(self) -> None:
        await self.stop_runtime()
        if self.proxy_runner is not None:
            try:
                await self.proxy_runner.cleanup()
            except Exception:
                pass
            self.proxy_runner = None
        session = self._http_session
        self._http_session = None
        if session is not None and not session.closed:
            await session.close()

    async def login(self, body: dict) -> dict:
        body = body if isinstance(body, dict) else {}
        current = load_cloud_config(self.config_dir)
        base_url = str(body.get("baseUrl") or body.get("base_url") or current.get("baseUrl") or "").strip().rstrip("/")
        if not base_url:
            base_url = DEFAULT_CLOUD_BASE_URL
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        client = CloudClient(base_url, str(current.get("token") or ""))
        token = str(current.get("token") or "")
        account = str(current.get("username") or "")
        if username and password:
            session = await client.login(username, password)
            token = session["token"]
            account = session["username"]
        if not token:
            raise ValueError("尚未登录云端：请填写账号密码登录")
        client.token = token
        raw_fishes = await client.fishes()
        fishes = normalize_fish_list(raw_fishes)
        if not fishes:
            raise ValueError("该账号名下还没有鱼；请先在云端总控创建")
        preferred = str(current.get("selectedFishUuid") or "").strip()
        selected = preferred if any(item["uuid"] == preferred for item in fishes) else fishes[0]["uuid"]
        next_config = {
            **current,
            "baseUrl": base_url,
            "token": token,
            "username": account,
            "fishes": fishes,
            "selectedFishUuid": selected,
        }
        save_cloud_config(self.config_dir, next_config)
        await self.start_runtime(next_config)
        return await self.status_payload()

    async def logout(self) -> dict:
        current = {**load_cloud_config(self.config_dir)}
        for key in ("token", "fishes", "selectedFishUuid"):
            current.pop(key, None)
        save_cloud_config(self.config_dir, current)
        await self.stop_runtime()
        return await self.status_payload()

    async def select_fish(self, uuid: str) -> dict:
        fish_id = str(uuid or "").strip()
        if not fish_id:
            raise ValueError("uuid 必填")
        current = load_cloud_config(self.config_dir)
        if not current.get("token"):
            raise ValueError("尚未登录云端")
        if not any(item.get("uuid") == fish_id for item in current.get("fishes") or []):
            raise ValueError("鱼未接入本身体：" + fish_id)
        save_cloud_config(self.config_dir, {**current, "selectedFishUuid": fish_id})
        return await self.status_payload()

    async def refresh_fishes(self) -> dict:
        current = load_cloud_config(self.config_dir)
        base_url = str(current.get("baseUrl") or "").rstrip("/")
        token = str(current.get("token") or "")
        if not base_url or not token:
            return await self.status_payload()
        try:
            raw = await CloudClient(base_url, token).fishes()
            cloud_fishes = normalize_fish_list(raw)
            old = {item["uuid"]: item for item in current.get("fishes") or []}
            fishes = []
            for item in cloud_fishes:
                previous = old.get(item["uuid"])
                fishes.append({"uuid": item["uuid"], "name": item["name"] or (previous or {}).get("name") or item["uuid"]})
            selected = str(current.get("selectedFishUuid") or "")
            if selected and not any(item["uuid"] == selected for item in fishes):
                selected = fishes[0]["uuid"] if fishes else ""
            elif not selected and fishes:
                selected = fishes[0]["uuid"]
            next_config = {**current, "fishes": fishes, "selectedFishUuid": selected}
            save_cloud_config(self.config_dir, next_config)
            await self.start_runtime(next_config)
        except Exception as error:
            self.last_error = "拉取鱼列表失败：" + str(error)
        return await self.status_payload()

    async def status_payload(self, refresh: bool = False) -> dict:
        if refresh:
            return await self.refresh_fishes()
        current = load_cloud_config(self.config_dir)
        fishes_out = []
        for fish in current.get("fishes") or []:
            state = self.fishes.get(fish["uuid"])
            channel_status = state["channel"].status() if state else {"state": "off"}
            sync_status = state["git"].status() if state else {"state": "off"}
            fishes_out.append({
                "uuid": fish["uuid"],
                "name": fish.get("name") or fish["uuid"],
                "state": channel_status.get("state"),
                "channel": channel_status,
                "sync": sync_status,
                "dataDir": str(data_root_of(self.data_root, fish["uuid"])),
                "selected": fish["uuid"] == current.get("selectedFishUuid"),
            })
        return {
            "ok": True,
            "configured": bool(current.get("baseUrl")),
            "baseUrl": current.get("baseUrl") or "",
            "defaultBaseUrl": DEFAULT_CLOUD_BASE_URL,
            "username": current.get("username") or "",
            "loggedIn": bool(current.get("token")),
            "selectedFishUuid": current.get("selectedFishUuid") or "",
            "pluginId": self.plugin_id,
            "proxy": self.proxy_status(),
            "fishes": fishes_out,
            "error": self.last_error,
        }
