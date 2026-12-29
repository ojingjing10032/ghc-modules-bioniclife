from __future__ import annotations

import os
from pathlib import Path

from .config import load_cloud_config
from .fish_paths import expand_path, read_fish_config


def dsh_home() -> Path:
    home = (os.environ.get("GHC_DSH_HOME") or os.environ.get("DSH_HOME") or "").strip()
    return Path(home).expanduser() if home else Path.home() / ".dsh"


def plugin_root() -> Path:
    explicit = str(os.environ.get("GHC_HOME") or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return dsh_home() / "ghc-modules-bioniclife"


def config_dir() -> Path:
    return plugin_root() / "config"


def fishes() -> list[dict]:
    data = load_cloud_config(config_dir())
    return list(data.get("fishes") or [])


def resolve_fish_id(value: object = "") -> str:
    wanted = str(value or "").strip()
    items = fishes()
    known = {item["uuid"] for item in items}
    if wanted:
        if not items:
            raise ValueError("尚未登录云端或没有接入任何鱼，无法确认 fish_id：" + wanted)
        if wanted not in known:
            raise ValueError("鱼未接入本身体：" + wanted + "；当前已接入：" + ", ".join(sorted(known)))
        return wanted
    if len(items) == 1:
        return items[0]["uuid"]
    if not items:
        raise ValueError("尚未登录云端或没有接入任何鱼")
    raise ValueError("当前身体接入了多条鱼，请传入 fish_id（当前鱼编号见会话开头【当前鱼】）")


def fish_root(fish_id: str) -> Path:
    fid = str(fish_id or "").strip()
    if not fid or fid in {".", ".."} or "/" in fid or "\\" in fid or ".." in Path(fid).parts:
        raise ValueError("非法 fish_id：" + fid)
    return plugin_root() / "data" / fid


def fish_config_dir(fish_id: str) -> Path:
    return fish_root(fish_id) / "config"


def fish_config_value(fish_id: str, file_name: str, field: str) -> str:
    return expand_path(read_fish_config(fish_config_dir(fish_id), file_name).get(field))
