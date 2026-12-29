import json
import os
import shutil
import socket
from pathlib import Path
from secrets import token_hex

PLUGIN_ID_LIMIT = 16
DEFAULT_CLOUD_BASE_URL = "https://www.ghclife.cn"
LEGACY_FISH_CONFIG_FILES = (
    "work.json",
    "gallery.json",
    "chronicle-media.json",
    "antiba.json",
    "appearance.json",
    "memory-organizer.json",
)


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, value) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, target)


def normalize_fish_list(items) -> list[dict]:
    result = []
    seen = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        uuid = str(item.get("uuid") or "").strip()
        if not uuid or uuid in seen:
            continue
        seen.add(uuid)
        result.append({"uuid": uuid, "name": str(item.get("name") or "").strip() or uuid})
    return result


def normalize_cloud_config(raw) -> dict:
    value = raw if isinstance(raw, dict) else {}
    next_config = dict(value)
    fishes = normalize_fish_list(value.get("fishes")) if isinstance(value.get("fishes"), list) else []
    if not isinstance(value.get("fishes"), list) and str(value.get("activeUuid") or "").strip():
        uuid = str(value.get("activeUuid") or "").strip()
        fishes.append({"uuid": uuid, "name": str(value.get("activeFishName") or "").strip() or uuid})
    next_config["fishes"] = fishes
    next_config.pop("activeUuid", None)
    next_config.pop("activeFishName", None)
    selected = str(value.get("selectedFishUuid") or value.get("activeUuid") or "").strip()
    if selected and any(fish["uuid"] == selected for fish in fishes):
        next_config["selectedFishUuid"] = selected
    elif fishes:
        next_config["selectedFishUuid"] = fishes[0]["uuid"]
    else:
        next_config.pop("selectedFishUuid", None)
    return next_config


def load_cloud_config(config_dir: Path) -> dict:
    data = load_json(Path(config_dir) / "console.json", {})
    return normalize_cloud_config(data if isinstance(data, dict) else {})


def save_cloud_config(config_dir: Path, config: dict) -> dict:
    next_config = normalize_cloud_config(config)
    save_json(Path(config_dir) / "console.json", next_config)
    return next_config


def migrate_cloud_config(config_dir: Path) -> dict:
    raw = load_json(Path(config_dir) / "console.json", None)
    next_config = normalize_cloud_config(raw if isinstance(raw, dict) else {})
    if raw != next_config:
        save_cloud_config(config_dir, next_config)
    return next_config


def ensure_plugin_id(config_dir: Path) -> dict:
    path = Path(config_dir) / "plugin.json"
    data = load_json(path, {})
    plugin_id = str((data or {}).get("pluginId") or "").strip()
    if plugin_id:
        return {
            "pluginId": plugin_id,
            "name": str((data or {}).get("name") or "").strip() or socket.gethostname(),
            "path": str(path),
        }
    record = {
        "pluginId": token_hex(PLUGIN_ID_LIMIT // 2),
        "name": socket.gethostname(),
    }
    save_json(path, record)
    return {**record, "path": str(path)}


def load_plugin_id(config_dir: Path) -> str:
    data = load_json(Path(config_dir) / "plugin.json", {})
    return str((data or {}).get("pluginId") or "").strip()


def data_root_of(data_dir: Path, uuid: str) -> Path:
    return Path(data_dir) / "data" / str(uuid)


def migrate_legacy_fish_config(home: Path) -> dict:
    plugin_root = Path(home)
    legacy_config_dir = plugin_root / "config"
    cloud = load_cloud_config(legacy_config_dir)
    fishes = list(cloud.get("fishes") or [])
    target_uuid = str(cloud.get("selectedFishUuid") or (fishes[0].get("uuid") if fishes else "") or "").strip()
    archive_dir = plugin_root / "state" / "legacy-config"
    moved = False

    def archive(path: Path, name: str) -> None:
        try:
            archive_dir.mkdir(parents=True, exist_ok=True)
            target = archive_dir / name
            if target.exists():
                target.unlink()
            shutil.move(str(path), str(target))
        except OSError:
            pass

    if target_uuid:
        fish_root = plugin_root / "data" / target_uuid
        target_config_dir = fish_root / "config"
        target_config_dir.mkdir(parents=True, exist_ok=True)
        for name in LEGACY_FISH_CONFIG_FILES:
            source = legacy_config_dir / name
            if not source.exists():
                continue
            target = target_config_dir / name
            if not target.exists():
                try:
                    shutil.move(str(source), str(target))
                    moved = True
                except OSError:
                    pass
            else:
                archive(source, name)
        legacy_state = plugin_root / "state" / "memory-organizer.json"
        target_state = fish_root / "state" / "memory-organizer.json"
        if legacy_state.exists() and not target_state.exists():
            try:
                target_state.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(legacy_state), str(target_state))
                moved = True
            except OSError:
                pass
    persons = legacy_config_dir / "persons.json"
    if persons.exists():
        archive(persons, "persons.json")
    for fish in fishes:
        uuid = str(fish.get("uuid") or "").strip()
        if not uuid:
            continue
        old_file = plugin_root / "state" / "dsh-bridge" / uuid / "subscriptions.json"
        if not old_file.exists():
            continue
        target_dir = plugin_root / "data" / uuid / "state" / "dsh-bridge"
        target_file = target_dir / "subscriptions.json"
        if target_file.exists():
            continue
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old_file), str(target_file))
            moved = True
            for directory in (old_file.parent, plugin_root / "state" / "dsh-bridge"):
                try:
                    directory.rmdir()
                except OSError:
                    pass
        except OSError:
            pass
    return {"moved": moved, "targetUuid": target_uuid}
