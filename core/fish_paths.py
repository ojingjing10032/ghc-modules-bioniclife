from __future__ import annotations

import json
import os
from pathlib import Path


def slash(value) -> str:
    return str(value or "").replace("\\", "/")


def expand_path(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = os.path.expanduser(text)
    text = os.path.expandvars(text)
    return slash(text)


def read_fish_config(config_dir: Path, name: str) -> dict:
    try:
        data = json.loads((Path(config_dir) / name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def default_fish_path(config_dir: Path, data_root: Path, name: str) -> str:
    base = str(data_root or "").strip() or str(Path(config_dir) / "..")
    return slash(Path(base) / name)


def fish_work_dir_of(config_dir: Path, data_root: Path) -> str:
    return expand_path(read_fish_config(config_dir, "work.json").get("path")) or default_fish_path(config_dir, data_root, "work")


def fish_album_dir_of(config_dir: Path, data_root: Path) -> str:
    return expand_path(read_fish_config(config_dir, "gallery.json").get("albumDir")) or default_fish_path(config_dir, data_root, "media")


def fish_chronicle_media_dir_of(config_dir: Path, data_root: Path) -> str:
    return expand_path(read_fish_config(config_dir, "chronicle-media.json").get("path")) or default_fish_path(config_dir, data_root, "chronicle-media")


def fish_paths_of(data_root: Path, config_dir: Path | None = None) -> dict[str, str]:
    root = Path(data_root)
    config = Path(config_dir) if config_dir else root / "config"
    return {
        "work": fish_work_dir_of(config, root),
        "album": fish_album_dir_of(config, root),
        "chronicle-media": fish_chronicle_media_dir_of(config, root),
    }
