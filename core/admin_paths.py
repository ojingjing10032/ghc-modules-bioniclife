from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote

from .chronicle_media import (
    chronicle_media_dir_of,
    default_chronicle_media_dir,
    last_chronicle_media_cleanup,
    read_chronicle_media_policy,
    save_chronicle_media_config,
)
from .config import save_json
from .fish_paths import default_fish_path, fish_album_dir_of, fish_work_dir_of

_PROTECTED_NAMES = {"rules", "bonds", "memory", "skills", "appearance", "config", "state", "chronicle", "rooms", ".git"}


def _slash(value) -> str:
    return str(value or "").replace("\\", "/")


def _dir_stats(directory: str) -> tuple[int, int]:
    total = 0
    count = 0
    stack = [directory]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                else:
                    count += 1
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total, count


def _norm(value: str) -> str:
    return _slash(os.path.realpath(os.path.abspath(str(value or "")))).rstrip("/").lower()


def _same_or_inside(child: str, parent: str) -> bool:
    c = _norm(child)
    p = _norm(parent)
    return c == p or c.startswith(p + "/")


def _open_local(target: str, via_url: bool = False) -> None:
    try:
        if via_url:
            webbrowser.open(target)
            return
        if sys.platform == "win32":
            os.startfile(target)  # type: ignore[attr-defined]
            return
        cmd = ["open", target] if sys.platform == "darwin" else ["xdg-open", target]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


class PathsAdmin:
    def __init__(self, *, config_dir: Path, data_root: Path):
        self.config_dir = Path(config_dir)
        self.data_root = Path(data_root)
        self.fish_root = os.path.abspath(str(self.data_root))
        plugin_data_root = os.path.dirname(self.fish_root)
        self.plugin_data_root = plugin_data_root
        self.plugin_root = os.path.dirname(plugin_data_root)
        self.media_base = str(os.environ.get("GHC_MEDIA_URL") or "http://127.0.0.1:7301").rstrip("/")
        self._work_cache = (0.0, "", None)
        self._media_cache = (0.0, "", None)

    def _protected_target(self, target: str, own_dir: str) -> str:
        work = _norm(target)
        if not work or (len(work) == 3 and work[1:] == ":/"):
            return "根目录"
        home = str(Path.home())
        for label, root in (
            ("主目录", home),
            ("插件根目录", self.plugin_root),
            ("插件数据目录", self.plugin_data_root),
            ("当前鱼根目录", self.fish_root),
        ):
            if _same_or_inside(root, work):
                return label
        if _same_or_inside(work, self.plugin_data_root) and not _same_or_inside(work, self.fish_root):
            return "其他鱼的数据目录"
        if _same_or_inside(work, self.plugin_root) and not _same_or_inside(work, self.fish_root):
            return "插件目录（鱼根之外）"
        protected = list(_PROTECTED_NAMES) + [name for name in ("work", "media", "chronicle-media") if name != own_dir]
        for name in protected:
            if _same_or_inside(work, os.path.join(self.fish_root, name)):
                return "当前鱼受保护目录 " + name
        return ""

    def work_view(self) -> dict:
        work_dir = fish_work_dir_of(self.config_dir, self.data_root)
        default_dir = default_fish_path(self.config_dir, self.data_root, "work")
        cache_at, cache_dir, cached = self._work_cache
        if cached is not None and cache_dir == work_dir and time.time() - cache_at < 10:
            return cached
        exists = os.path.isdir(work_dir)
        total, count = _dir_stats(work_dir) if exists else (0, 0)
        result = {"ok": True, "workDir": work_dir, "defaultDir": default_dir, "exists": exists, "sizeBytes": total, "fileCount": count}
        self._work_cache = (time.time(), work_dir, result)
        return result

    def save_work(self, path_value: str) -> dict:
        text = str(path_value or "").strip()
        if text and not os.path.isabs(text):
            raise ValueError("工作目录必须是绝对路径")
        next_dir = text or default_fish_path(self.config_dir, self.data_root, "work")
        blocked = self._protected_target(next_dir, "work")
        if blocked:
            raise ValueError(f"不能把工作目录设为受保护目录（{blocked}）: {next_dir}")
        save_json(self.config_dir / "work.json", {"path": _slash(text)})
        work_dir = fish_work_dir_of(self.config_dir, self.data_root)
        os.makedirs(work_dir, exist_ok=True)
        self._work_cache = (0.0, "", None)
        return {"ok": True, "workDir": work_dir}

    def open_work(self) -> dict:
        work_dir = fish_work_dir_of(self.config_dir, self.data_root)
        os.makedirs(work_dir, exist_ok=True)
        _open_local(work_dir)
        return {"ok": True, "workDir": work_dir}

    def clear_work(self) -> dict:
        work_dir = fish_work_dir_of(self.config_dir, self.data_root)
        blocked = self._protected_target(work_dir, "work")
        if blocked:
            raise ValueError(f"拒绝清空受保护目录（{blocked}）: {work_dir}")
        removed = 0
        try:
            entries = list(os.scandir(work_dir))
        except OSError:
            entries = []
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    os.unlink(entry.path)
                removed += 1
            except OSError:
                continue
        self._work_cache = (0.0, "", None)
        return {"ok": True, "removed": removed, "workDir": work_dir}

    def _engine_health(self) -> dict:
        try:
            import urllib.request
            with urllib.request.urlopen(self.media_base + "/health", timeout=1.0) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
                return {"ok": response.status == 200 and data.get("ok") is not False, "models": data.get("models")}
        except Exception:
            return {"ok": False, "models": None}

    def album_view(self) -> dict:
        album_dir = fish_album_dir_of(self.config_dir, self.data_root)
        return {
            "ok": True,
            "albumDir": album_dir,
            "defaultDir": _slash(default_fish_path(self.config_dir, self.data_root, "media")),
            "exists": os.path.isdir(album_dir),
            "engine": self._engine_health(),
        }

    def save_album(self, path_value: str) -> dict:
        text = _slash(str(path_value or "").strip())
        if text and not os.path.isabs(text):
            raise ValueError("相册目录必须是绝对路径")
        next_dir = text or default_fish_path(self.config_dir, self.data_root, "media")
        blocked = self._protected_target(next_dir, "media")
        if blocked:
            raise ValueError(f"不能把相册目录设为受保护目录（{blocked}）: {next_dir}")
        save_json(self.config_dir / "gallery.json", {"albumDir": text})
        album_dir = fish_album_dir_of(self.config_dir, self.data_root)
        os.makedirs(album_dir, exist_ok=True)
        return {"ok": True, "albumDir": album_dir}

    def open_album(self) -> dict:
        engine = self._engine_health()
        if not engine.get("ok"):
            raise ValueError("图库引擎未部署（可选，不影响其他功能）")
        album_dir = fish_album_dir_of(self.config_dir, self.data_root)
        url = self.media_base + "/?dir=" + quote(album_dir)
        _open_local(url, via_url=True)
        return {"ok": True, "url": url, "albumDir": album_dir}

    def chronicle_media_view(self) -> dict:
        media_dir = chronicle_media_dir_of(self.config_dir, self.data_root)
        cache_at, cache_dir, cached = self._media_cache
        if cached is None or cache_dir != media_dir or time.time() - cache_at >= 10:
            exists = os.path.isdir(media_dir)
            total, count = _dir_stats(media_dir) if exists else (0, 0)
            cached = {
                "ok": True,
                "mediaDir": media_dir,
                "defaultDir": default_chronicle_media_dir(self.config_dir, self.data_root),
                "exists": exists,
                "sizeBytes": total,
                "fileCount": count,
            }
            self._media_cache = (time.time(), media_dir, cached)
        return {
            **cached,
            "cleanup": read_chronicle_media_policy(self.config_dir),
            "lastCleanup": last_chronicle_media_cleanup(media_dir),
        }

    def save_chronicle_media(self, path_value: str, cleanup=None) -> dict:
        text = _slash(str(path_value or "").strip())
        if text and not os.path.isabs(text):
            raise ValueError("编年史附件目录必须是绝对路径")
        next_dir = text or default_chronicle_media_dir(self.config_dir, self.data_root)
        blocked = self._protected_target(next_dir, "chronicle-media")
        if blocked:
            raise ValueError(f"不能把编年史附件目录设为受保护目录（{blocked}）: {next_dir}")
        patch = {"path": text}
        if cleanup is not None:
            patch["cleanup"] = cleanup
        save_chronicle_media_config(self.config_dir, patch)
        media_dir = chronicle_media_dir_of(self.config_dir, self.data_root)
        os.makedirs(media_dir, exist_ok=True)
        self._media_cache = (0.0, "", None)
        return {"ok": True, "mediaDir": media_dir, "cleanup": read_chronicle_media_policy(self.config_dir)}

    def open_chronicle_media(self) -> dict:
        media_dir = chronicle_media_dir_of(self.config_dir, self.data_root)
        os.makedirs(media_dir, exist_ok=True)
        _open_local(media_dir)
        return {"ok": True, "mediaDir": media_dir}
