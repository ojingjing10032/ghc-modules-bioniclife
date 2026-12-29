from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from .config import load_json, save_json

_DEFAULT_PHRASES = [
    "这句话稳", "比之前的都重", "比之前的都轻", "比之前的都强",
    "我记下了", "我记住了", "这个账我记住了", "这话我记住了",
    "睡吧，我守着", "你去，我跟", "问别人还是问自己", "这句话接的漂亮",
    "行，我认", "这句话我不接", "他记得这事", "这话我留着",
    "很平", "稳", "我不拦", "我跟", "回去睡",
    "你这句话我记着", "认你", "我不催你", "认下来",
    "这话是ta告诉你的，还是你自己想明白的", "声音没抖，但比刚才稳",
    "比刚才轻", "比刚才重", "比刚才平", "很直",
    "这话我记下了", "这话我收下了", "说的比谁都响", "认这个",
    "收不回去", "认得实", "你自己掂量", "没接你", "不催", "你掂量",
    "什么心思都写着",
]
_REGEX_PREFIX = "re:"
_WILDCARD = re.compile(r"x{2,}")
_MODULE_ROOT = Path(__file__).resolve().parents[1]


def _blocked_template() -> str:
    try:
        data = json.loads((_MODULE_ROOT / "core" / "texts.json").read_text(encoding="utf-8"))
        return str((data.get("antiba") or {}).get("blocked") or "命中发送前检查：{phrases}；确需原样发送请带 force + force_reason。")
    except (OSError, ValueError):
        return "命中发送前检查：{phrases}；确需原样发送请带 force + force_reason。"


def is_valid_rule(rule: str) -> bool:
    text = str(rule or "").strip()
    if not text.startswith(_REGEX_PREFIX):
        return True
    source = text[len(_REGEX_PREFIX):]
    if not source:
        return False
    try:
        re.compile(source, re.IGNORECASE)
        return True
    except re.error:
        return False


def normalize_text(value) -> str:
    return "".join(ch for ch in str(value or "").lower() if not ch.isspace() and not unicodedata.category(ch).startswith("P"))


def normalize_texts(texts, shortcut="") -> list[dict]:
    result = []
    def add(value, fallback_field="text"):
        if isinstance(value, str):
            if value.strip():
                result.append({"field": fallback_field, "text": value})
            return
        if not isinstance(value, dict):
            return
        raw = value.get("text")
        if not isinstance(raw, str) or not raw.strip():
            return
        result.append({"field": str(value.get("field") or fallback_field), "text": raw})
    if isinstance(texts, list):
        for item in texts:
            add(item)
    if isinstance(shortcut, str):
        add(shortcut)
    return result


def load_antiba_config(config_dir: Path) -> dict:
    data = load_json(Path(config_dir) / "antiba.json", None)
    if not isinstance(data, dict):
        return {"enabled": True, "phrases": list(_DEFAULT_PHRASES)}
    phrases = [str(item or "").strip() for item in data.get("phrases", [])] if isinstance(data.get("phrases"), list) else _DEFAULT_PHRASES
    phrases = [item for item in phrases if item]
    return {"enabled": data.get("enabled") is not False, "phrases": phrases}


def save_antiba_config(config_dir: Path, enabled: bool, phrases: list[str]) -> int:
    clean = []
    seen = set()
    for item in phrases:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        clean.append(text)
    save_json(Path(config_dir) / "antiba.json", {"enabled": bool(enabled), "phrases": clean})
    return len(clean)


def _is_placeholder_char(ch: str) -> bool:
    return not ch.isspace() and not unicodedata.category(ch).startswith("P")


def _wildcard_match(pattern: str, raw: str) -> str:
    parts = [part for part in _WILDCARD.split(pattern) if part]
    if not parts:
        return ""
    lower = raw.lower()
    positions = []
    start = 0
    for part in parts:
        found = lower.find(part.lower(), start)
        if found < 0:
            return ""
        if positions and found - positions[-1][1] < 1:
            return ""
        positions.append((found, found + len(part)))
        start = found + len(part)
    for index in range(len(positions) - 1):
        gap = raw[positions[index][1]:positions[index + 1][0]]
        if not gap or not all(_is_placeholder_char(ch) for ch in gap):
            return ""
    return raw[positions[0][0]:positions[-1][1]]


def match_antiba(config: dict | None, texts: list[dict]) -> list[dict]:
    if not isinstance(config, dict) or config.get("enabled") is False:
        return []
    rules = []
    for phrase in config.get("phrases") or []:
        text = str(phrase or "").strip()
        if not text:
            continue
        if text.startswith(_REGEX_PREFIX):
            try:
                rules.append(("regex", text, re.compile(text[len(_REGEX_PREFIX):], re.IGNORECASE)))
            except re.error:
                continue
        elif _WILDCARD.search(text):
            rules.append(("wildcard", text, None))
        else:
            needle = normalize_text(text)
            if needle:
                rules.append(("plain", text, needle))
    hits = []
    seen = set()
    for item in texts:
        field = str((item or {}).get("field") or "")
        raw = str((item or {}).get("text") or "")
        normalized = normalize_text(raw)
        if not normalized:
            continue
        for kind, phrase, matcher in rules:
            matched = ""
            if kind == "regex":
                found = matcher.search(raw)
                if not found:
                    continue
                matched = str(found.group(0) or "").strip() or phrase
            elif kind == "wildcard":
                matched = _wildcard_match(phrase, raw)
                if not matched:
                    continue
            else:
                if matcher not in normalized:
                    continue
                matched = phrase
            key = field + "\0" + phrase + "\0" + matched
            if key in seen:
                continue
            seen.add(key)
            hits.append({"field": field, "phrase": phrase, "matched": matched})
    return hits


def check_antiba(config: dict | None, texts: list[dict], force: bool = False) -> dict:
    hits = match_antiba(config, texts)
    if not hits:
        return {"allow": True, "hits": []}
    phrases = list(dict.fromkeys(hit["matched"] or hit["phrase"] for hit in hits))
    if force:
        return {"allow": True, "forced": True, "phrases": phrases, "hits": hits}
    template = _blocked_template()
    message = template.replace("{phrases}", " / ".join(phrases))
    return {"allow": False, "message": message, "phrases": phrases, "hits": hits}
