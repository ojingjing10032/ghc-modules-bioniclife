from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

RULE_FORBIDDEN = set('/\\:*?"<>|')


class LocalFilesError(RuntimeError):
    pass


def _iso_ms(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise LocalFilesError(f"解析 JSON 失败：{path}：{error}") from error


def _bond_entries(root: Path) -> list[dict]:
    bonds_dir = Path(root) / "bonds"
    entries = []
    try:
        subdirs = sorted((item for item in bonds_dir.iterdir() if item.is_dir()), key=lambda item: item.name.lower())
    except FileNotFoundError:
        return entries
    for subdir in subdirs:
        card = _read_json(subdir / "card.json")
        if isinstance(card, dict) and str(card.get("id") or "").strip():
            entries.append({"dir": subdir.name, "card": card})
    return entries


def _search_names(card: dict) -> list[str]:
    names = [str(card.get("id") or ""), str(card.get("displayName") or "")]
    for alias in card.get("aliases") or []:
        names.append(str(alias))
    for identity in card.get("identities") or []:
        if isinstance(identity, dict):
            names.append(str(identity.get("displayName") or ""))
            names.append(str(identity.get("id") or ""))
            names.append(str(identity.get("platformId") or ""))
    return names


def bonds_page(root: Path, query: str = "", kind: str = "", role: str = "", limit: int = 60, offset: int = 0) -> dict:
    entries = _bond_entries(root)
    counts = {"total": len(entries), "owner": 0}
    for entry in entries:
        card = entry["card"]
        card_kind = str(card.get("kind") or "").strip()
        if card_kind and card_kind != "owner":
            counts[card_kind] = counts.get(card_kind, 0) + 1
        if card.get("role") == "owner":
            counts["owner"] += 1
    text = str(query or "").strip().lower()
    wanted_kind = str(kind or "").strip()
    filtered = []
    for entry in entries:
        card = entry["card"]
        if wanted_kind and str(card.get("kind") or "") != wanted_kind:
            continue
        card_role = str(card.get("role") or "")
        if role == "owner" and card_role != "owner":
            continue
        if role == "normal" and card_role == "owner":
            continue
        if text and not any(text in name.lower() for name in _search_names(card)):
            continue
        filtered.append(card)
    filtered.sort(key=lambda card: str(card.get("updatedAt") or ""), reverse=True)
    filtered.sort(key=lambda card: 0 if card.get("role") == "owner" else 1)
    size = min(max(int(limit or 60), 1), 200)
    start = max(int(offset or 0), 0)
    items = []
    for card in filtered[start:start + size]:
        identities = card.get("identities") or []
        items.append({
            "id": card.get("id"),
            "kind": card.get("kind"),
            "role": card.get("role"),
            "displayName": card.get("displayName"),
            "aliases": list(card.get("aliases") or [])[:5],
            "identityCount": len(identities),
            "memberCount": len(card.get("members") or []),
            "updatedAt": str(card.get("updatedAt") or ""),
            "status": str(card.get("status") or ""),
        })
    return {"total": len(filtered), "offset": start, "limit": size, "counts": counts, "items": items}


def _find_bond(root: Path, bond_id: str):
    wanted = str(bond_id or "").strip()
    if not wanted:
        return None
    entries = _bond_entries(root)
    for entry in entries:
        if str(entry["card"].get("id") or "") == wanted:
            return entry
    for entry in entries:
        if entry["dir"] == wanted:
            return entry
    for entry in entries:
        if wanted in [str(item) for item in (entry["card"].get("legacyIds") or [])]:
            return entry
    return None


def bond_detail(root: Path, bond_id: str) -> dict:
    entry = _find_bond(root, bond_id)
    if entry is None:
        raise LocalFilesError(f"没有这张关系卡：{bond_id}；先用 bonds_list 查看现有卡")
    profile = _read_json(Path(root) / "bonds" / entry["dir"] / "profile.json")
    if not isinstance(profile, dict) or not profile:
        profile = None
    return {"card": entry["card"], "profile": profile}


def people(root: Path) -> list[dict]:
    return [entry["card"] for entry in _bond_entries(root)]


def _safe_rule_name(name: str) -> str:
    safe = str(name or "").strip()
    if not safe or ".." in safe or len(safe) > 128 or any(ch in RULE_FORBIDDEN for ch in safe):
        raise LocalFilesError('规则名非法：不能包含 / \\ : * ? " < > | 或 ..，长度 1-128；请换一个名字')
    if not safe.lower().endswith(".md"):
        safe += ".md"
    return safe


def person_files(root: Path) -> dict:
    root = Path(root)
    active = set()
    try:
        agents_text = (root / "AGENTS.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        agents_text = ""
    for line in agents_text.splitlines():
        trimmed = line.strip()
        if trimmed.startswith("@rules/"):
            active.add(trimmed[len("@rules/"):].strip())
    rules = []
    try:
        candidates = sorted(
            (path for path in (root / "rules").iterdir() if path.is_file() and path.suffix.lower() == ".md"),
            key=lambda path: path.name.lower(),
        )
    except OSError:
        candidates = []
    for path in candidates:
        stat = path.stat()
        rules.append({
            "name": path.name,
            "bytes": stat.st_size,
            "updatedAt": _iso_ms(stat.st_mtime),
            "active": path.name in active,
        })
    return {"rules": rules}


def person_rule(root: Path, name: str) -> dict:
    safe = _safe_rule_name(name)
    path = Path(root) / "rules" / safe
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise LocalFilesError(f"规则文件不存在：rules/{safe}；先用 person_files 查看现有规则") from None
    return {"name": safe, "bytes": len(raw), "text": raw.decode("utf-8", "replace")}


def safe_path(root: Path, relative: str) -> Path:
    text = str(relative or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise LocalFilesError("路径必须是相对人生数据根的路径")
    parts = [part for part in text.split("/") if part]
    if any(part == ".." for part in parts):
        raise LocalFilesError("路径不允许包含 ..")
    base = Path(root).resolve()
    target = (base.joinpath(*parts)).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise LocalFilesError("路径越出人生数据根") from None
    return target


def read_file(root: Path, relative: str, offset: int = 0, limit: int = 200000) -> dict:
    target = safe_path(root, relative)
    if not target.is_file():
        raise LocalFilesError(f"文件不存在：{relative}")
    data = target.read_bytes()
    if len(data) > 2 * 1024 * 1024:
        raise LocalFilesError("文件超过 2MB，请用 offset/limit 或命令行工具分段读取")
    text = data.decode("utf-8", "replace")
    start = max(int(offset or 0), 0)
    size = max(1, min(int(limit or 200000), 200000))
    chunk = text[start:start + size]
    return {"path": str(target.relative_to(Path(root).resolve())).replace("\\", "/"), "bytes": len(data), "offset": start, "text": chunk, "truncated": start + size < len(text)}


def write_file(root: Path, relative: str, content: str) -> dict:
    target = safe_path(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(content or ""), encoding="utf-8", newline="")
    return {"ok": True, "path": str(target.relative_to(Path(root).resolve())).replace("\\", "/"), "bytes": target.stat().st_size}


def edit_file(root: Path, relative: str, old_text: str, new_text: str) -> dict:
    target = safe_path(root, relative)
    if not target.is_file():
        raise LocalFilesError(f"文件不存在：{relative}")
    text = target.read_text(encoding="utf-8")
    old = str(old_text or "")
    if not old:
        raise LocalFilesError("old_text 不能为空")
    count = text.count(old)
    if count == 0:
        raise LocalFilesError("没有找到 old_text；先用 read_file 确认原文")
    if count > 1:
        raise LocalFilesError("old_text 命中多处；请带更多上下文让它只匹配一处")
    result = text.replace(old, str(new_text or ""), 1)
    target.write_text(result, encoding="utf-8", newline="")
    return {"ok": True, "path": str(target.relative_to(Path(root).resolve())).replace("\\", "/")}


def list_files(root: Path, relative: str = ".") -> dict:
    base = Path(root).resolve() if str(relative or ".").strip() in ("", ".") else safe_path(root, relative)
    if not base.exists():
        raise LocalFilesError(f"目录不存在：{relative}")
    items = []
    for entry in sorted(base.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))[:300]:
        items.append({
            "name": entry.name,
            "path": str(entry.relative_to(Path(root).resolve())).replace("\\", "/"),
            "kind": "dir" if entry.is_dir() else "file",
            "bytes": entry.stat().st_size if entry.is_file() else 0,
        })
    return {"path": str(base.relative_to(Path(root).resolve())).replace("\\", "/") or ".", "items": items}


def search_files(root: Path, query: str, relative: str = ".", max_results: int = 50) -> dict:
    needle = str(query or "").strip()
    if not needle:
        raise LocalFilesError("query 不能为空")
    base = Path(root).resolve() if str(relative or ".").strip() in ("", ".") else safe_path(root, relative)
    if not base.exists():
        raise LocalFilesError(f"路径不存在：{relative}")
    limit = min(max(int(max_results or 50), 1), 200)
    matches = []
    files = [base] if base.is_file() else sorted(path for path in base.rglob("*") if path.is_file())
    for path in files:
        if len(matches) >= limit:
            break
        if any(part in (".git", "node_modules", "__pycache__", "work", "media", "chronicle-media") for part in path.parts):
            continue
        try:
            if path.stat().st_size > 1024 * 1024:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:8000]:
            continue
        text = data.decode("utf-8", "replace")
        for number, line in enumerate(text.splitlines(), 1):
            if needle.lower() in line.lower():
                matches.append({
                    "path": str(path.relative_to(Path(root).resolve())).replace("\\", "/"),
                    "line": number,
                    "text": line.strip()[:500],
                })
                if len(matches) >= limit:
                    break
    return {"query": needle, "count": len(matches), "items": matches}
