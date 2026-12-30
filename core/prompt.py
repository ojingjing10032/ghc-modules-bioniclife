from __future__ import annotations

import asyncio
import json
import math
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from .config import load_json
from .fish_paths import fish_paths_of
from .recall_text import recall_text_index

MARKER = "<!--GHC_LIFE"
INTERNAL = "<!--GHC_INTERNAL-->"


def load_templates(asset_root: Path) -> dict:
    path = Path(asset_root) / "core" / "texts.json"
    texts = load_json(path, None)
    if not isinstance(texts, dict) or not texts:
        raise RuntimeError(f"提示词模板缺失或损坏：{path}")
    for key in ("briefing", "notify", "unread", "recall", "prefix"):
        value = texts.get(key)
        if not isinstance(value, dict) or not value:
            raise RuntimeError(f"提示词模板缺失或损坏：{path}")
    return texts


def _fill(template: str, values: dict) -> str:
    text = str(template or "")
    for key, value in values.items():
        text = text.replace("{" + key + "}", str(value))
    return text


def notice_marker(meta: dict) -> str:
    return MARKER + " " + json.dumps(meta, ensure_ascii=False, separators=(",", ":")) + "-->"


def notice_of(text: str):
    value = str(text or "")
    start = value.find(MARKER)
    if start < 0:
        return None
    json_start = value.find("{", start)
    end = value.find("-->", json_start) if json_start >= 0 else -1
    if json_start < 0 or end < 0:
        return None
    try:
        return json.loads(value[json_start:end].strip())
    except ValueError:
        return None


def with_turn_rule(text: str, templates: dict) -> str:
    rule = str((templates.get("briefing") or {}).get("turnRuleFallback") or "").strip()
    return str(text) + "\n" + rule + "\n" + INTERNAL


def channel_of(platform_id: str, chat_id: str) -> str:
    text = str(chat_id or "").strip()
    if not text:
        return ""
    return text if ":" in text else f"{platform_id}:{text}"


class BondLookup:
    def __init__(self, data_root: Path):
        self.root = Path(data_root) / "bonds"
        self.cache: dict[str, str] = {}

    def find(self, room: str) -> str:
        text = str(room or "")
        split = text.find(":")
        platform = text[:split] if split > 0 else ""
        chat_id = text[split + 1:] if split > 0 else text
        if not chat_id:
            return ""
        if chat_id in self.cache:
            return self.cache[chat_id]
        id_dir = f"{platform}_{chat_id}" if platform else ""
        if id_dir:
            try:
                card = json.loads((self.root / id_dir / "card.json").read_text(encoding="utf-8").lstrip("\ufeff"))
                if str(card.get("id") or "").strip():
                    self.cache[chat_id] = id_dir
                    return id_dir
            except (OSError, ValueError):
                pass
        dirs = []
        try:
            dirs = sorted(item.name for item in self.root.iterdir() if item.is_dir())
        except OSError:
            self.cache[chat_id] = ""
            return ""
        chosen = ""
        chosen_has_memory = False
        for directory in dirs:
            try:
                card = json.loads((self.root / directory / "card.json").read_text(encoding="utf-8").lstrip("\ufeff"))
            except (OSError, ValueError):
                continue
            identities = card.get("identities") if isinstance(card.get("identities"), list) else []
            identity_hit = False
            for identity in identities:
                if not isinstance(identity, dict):
                    continue
                raw = str(identity.get("id") or identity.get("platformId") or "")
                match = re.search(r"(\d{5,})$", raw)
                numeric = match.group(1) if match else raw
                if numeric == chat_id:
                    identity_hit = True
                    break
            if directory != id_dir and not identity_hit:
                continue
            has_memory = (self.root / directory / "记忆.md").exists()
            if not chosen or (has_memory and not chosen_has_memory):
                chosen = directory
                chosen_has_memory = has_memory
        self.cache[chat_id] = chosen
        return chosen

    def room_card_path(self, room: str, room_kind: str = "") -> str:
        directory = self.find(room)
        return "bonds/" + directory if directory else ""


def build_briefing(platform_id: str, bond: BondLookup, session_id: str, actor_id: str, chat_id: str, auto: bool = True, room_kind: str = "", room: str = "", *, templates: dict, fish_id: str = "") -> str:
    channel = channel_of(platform_id, chat_id or room)
    card_path = bond.room_card_path(channel, room_kind) if channel else ""
    briefing = templates["briefing"]
    world_line = briefing.get("worldLineAuto" if auto else "worldLinePlain", "")
    template = briefing.get("briefingWithCard" if card_path else "briefingNoCard", "")
    marker = notice_marker({
        "fish_id": str(fish_id or ""),
        "room_id": str(chat_id or ""),
        "room_kind": "",
        "actor_id": str(actor_id or ""),
        "actor_kind": "",
        "channel": channel,
        "auto": bool(auto),
        "organ_key": "",
        "target_id": "",
        "target_kind": "",
    })
    body = _fill(template, {"cardPath": card_path, "worldLine": world_line})
    return marker + "\n" + body


def _room_kind_tail(kind: str) -> str:
    text = str(kind or "").strip()
    return text[text.find(" ") + 1:] if " " in text else text


def render_notification(notification: dict, templates: dict, fish_id: str = "", media_root: str = "") -> str:
    n = notification if isinstance(notification, dict) else {}
    texts = templates["notify"]
    channel = str(n.get("channel") or "").strip()
    room_id = str(n.get("room_id") or "").strip()
    room_name = str(n.get("room_name") or "").strip() or channel or room_id
    room_kind = str(n.get("room_kind") or "")
    scene = _room_kind_tail(room_kind) or texts.get("sceneDefault", "")
    key = str(n.get("organ_key") or "").strip()
    target_kind = str(n.get("target_kind") or "")
    target_id = str(n.get("target_id") or "").strip()
    addressed = "[self]" in target_kind or (target_id != "" and target_id == room_id)
    marker = notice_marker({
        "fish_id": str(fish_id or ""),
        "room_id": room_id,
        "room_kind": room_kind,
        "actor_id": str(n.get("actor_id") or ""),
        "actor_kind": str(n.get("actor_kind") or ""),
        "channel": channel,
        "auto": True,
        "organ_key": key,
        "target_id": str(n.get("target_id") or ""),
        "target_kind": target_kind,
    })
    lines = [
        marker,
        _fill(texts.get("eventLine", ""), {"scene": scene, "room": room_name, "channel": channel}),
        _fill(texts.get("roomNotice", ""), {"scene": scene, "room": room_name, "channel": channel}),
    ]
    if not addressed:
        lines.append(texts.get("notAddressed", ""))
    return "\n".join(line for line in lines if str(line or "").strip()) + "\n"


def _read_days(since: str, fallback: int) -> int:
    try:
        parsed = datetime.fromisoformat(str(since).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        days = math.ceil((now - parsed).total_seconds() / 86400) + 1
        return max(1, min(14, max(fallback, days)))
    except (ValueError, TypeError):
        return fallback


def _short_time(value: str) -> str:
    text = str(value or "")
    return text[5:10] + " " + text[11:16] if len(text) >= 16 else ""


def _cell(value) -> str:
    text = " ".join(str(value if value is not None else "").strip().split())
    return text or "-"


def _room_kind_text(value: str) -> str:
    return _room_kind_tail(value) or "-"


_IMAGE_MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_PRELOAD_IMAGE_LIMIT = 5
_PRE_COMPACT_THRESHOLD = 2000
_PRE_COMPACT_TEXT_LIMIT = 200


def media_full_path(media, media_root: str = "") -> str:
    raw = str(media or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://", "data:", "base64:")):
        return raw
    if raw.startswith("/") or (len(raw) > 2 and raw[1] == ":" and raw[2] in ("/", "\\")):
        return raw.replace("\\", "/")
    root = str(media_root or "").strip()
    if not root:
        return raw.replace("\\", "/")
    return (Path(root) / raw).as_posix()


def _event_channel(event: dict) -> str:
    platform = str(event.get("origin_platform") or "").strip()
    room = str(event.get("room_id") or "").strip()
    return platform + ":" + room if platform and room else ""


def _event_in_channel(event: dict, channel_id: str) -> bool:
    target = str(channel_id or "").strip()
    return bool(target) and isinstance(event, dict) and _event_channel(event) == target


def preload_images_of(events, media_root: str = "", channel_id: str = "") -> list[dict]:
    images = []
    seen = set()
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        if channel_id and not _event_in_channel(event, channel_id):
            continue
        attachments = event.get("attachments") if isinstance(event.get("attachments"), list) else []
        for item in attachments:
            if not isinstance(item, dict):
                continue
            media = str(item.get("media") or item.get("uri") or "").strip()
            if not media:
                continue
            kind = str(item.get("kind") or "").strip().lower()
            if kind != "image" and Path(media).suffix.lower() not in _IMAGE_MEDIA_SUFFIXES:
                continue
            path = media_full_path(media, media_root)
            if not path or "://" in path or path.startswith(("data:", "base64:")):
                continue
            key = str(event.get("organ_key") or "") + "|" + media
            if key in seen:
                continue
            seen.add(key)
            images.append({"key": key, "name": media, "path": path})
    return images[-_PRELOAD_IMAGE_LIMIT:]


def _rich_text(event: dict, texts: dict, media_root: str = "") -> str:
    text = str(event.get("text") or "").strip()
    attachments = event.get("attachments") if isinstance(event.get("attachments"), list) else []
    missing = []
    labels = texts.get("kindLabels", {})
    for item in attachments:
        if not isinstance(item, dict):
            continue
        media = str(item.get("media") or item.get("uri") or "").strip()
        if not media:
            continue
        full = media_full_path(media, media_root)
        label = labels.get(str(item.get("kind") or "")) or labels.get("default", "")
        if media in text:
            if full and full != media and full not in text:
                text = text.replace(media, full)
            continue
        missing.append(f"[{label} {full}]")
    if missing:
        text = " ".join(part for part in [text, " ".join(missing)] if part)
    return text


def _reply_line(event: dict, reply: dict) -> str:
    source = event.get("data") if isinstance(event.get("data"), dict) else {}
    key = str(source.get("reply_to") or "").strip() or "-"
    time_text = str((reply or {}).get("at") or "")[11:16]
    who = str(event.get("target_name") or "").strip() or str(event.get("target_kind") or "").strip() or str(event.get("target_id") or "").strip() or "-"
    body = str((reply or {}).get("text") or "").strip() or "[消息]"
    return "↩ #" + key + (" " + time_text if time_text else "") + " {" + who + "} " + body


def _render_line(event: dict, meta: dict, texts: dict, compact: bool = False) -> str:
    key = str(event.get("organ_key") or "").strip() or "-"
    time_text = str(event.get("at") or "")[11:16]
    data = event.get("data")
    quote = ""
    if isinstance(data, dict):
        data = {name: value for name, value in data.items() if name != "self_id"}
        reply = data.get("reply") if isinstance(data.get("reply"), dict) else None
        if reply:
            quote = _reply_line(event, reply)
            data = {name: value for name, value in data.items() if name not in ("reply", "reply_to")}
    if compact:
        raw_text = str(event.get("text") or "").strip()
        text = raw_text[:_PRE_COMPACT_TEXT_LIMIT] + ("…" if len(raw_text) > _PRE_COMPACT_TEXT_LIMIT else "")
        summary = {}
        if isinstance(data, dict) and isinstance(data.get("forward"), dict):
            forward = data["forward"]
            summary = {"forward": {field: forward[field] for field in ("id", "count") if field in forward}}
        data_text = json.dumps(summary, ensure_ascii=False, separators=(",", ":")) if summary else ""
        if quote:
            quote = quote[:_PRE_COMPACT_TEXT_LIMIT]
    else:
        data_text = json.dumps(data, ensure_ascii=False, separators=(",", ":")) if isinstance(data, dict) and data else ""
        text = _rich_text(event, texts, str(meta.get("mediaRoot") or ""))
    room = ", ".join([
        _cell(event.get("room_id")),
        _room_kind_text(event.get("room_kind")),
        _cell(event.get("room_name")),
    ])
    actor = ", ".join([
        _cell(event.get("actor_id")),
        _cell(event.get("actor_kind")),
        _cell(event.get("actor_name")),
    ])
    target_values = [_cell(event.get("target_id")), _cell(event.get("target_kind")), _cell(event.get("target_name"))]
    target = "" if all(value == "-" for value in target_values) else ", ".join(target_values)
    mark = " ▶" if meta.get("markKey") and str(event.get("organ_key") or "") == str(meta.get("markKey")) else ""
    return (
        "#" + key + " " + time_text
        + " {" + _cell(event.get("origin_platform")) + ", " + _cell(event.get("event_type")) + "}"
        + " {" + room + "}"
        + " {" + actor + "}"
        + " -> {" + target + "}"
        + " {" + text + "}"
        + (" " + quote if quote else "")
        + " " + (data_text or "{}") + mark
    )


def _render_lines(events: list, meta: dict, initial_date: str, texts: dict, compact_large: bool = False) -> list[str]:
    lines = []
    last_date = str(initial_date or "")
    for event in events:
        date = str(event.get("at") or "")[5:10]
        if date and date != last_date:
            lines.append("—— " + date + " ——")
            last_date = date
        line = _render_line(event, meta, texts)
        if compact_large and len(line) > _PRE_COMPACT_THRESHOLD:
            line = _render_line(event, meta, texts, compact=True)
        lines.append(line)
    return lines


def _section_text(label: str, events: list, empty_text: str, meta: dict, texts: dict, compact_large: bool = False) -> str:
    day = str(events[0].get("at") or "")[5:10] if events else ""
    title = label + (" · " + day if day else "") + " ——"
    if not events:
        return title + "\n" + (empty_text or texts.get("emptyUnread", ""))
    return title + "\n" + "\n".join(_render_lines(events, meta, day, texts, compact_large=compact_large))


def _auto_text(data: dict, meta: dict, templates: dict) -> tuple[str, str]:
    texts = templates["unread"]
    events = data.get("events") if isinstance(data.get("events"), list) else []
    pre = data.get("pre") if isinstance(data.get("pre"), list) else []
    channel_id = str(meta.get("channel") or "")
    if channel_id:
        room_events = [event for event in events if _event_in_channel(event, channel_id)]
        other_events = [event for event in events if not _event_in_channel(event, channel_id)]
    else:
        room_events = events
        other_events = []
    room_unread = int(data.get("roomUnread") or 0)
    other_unread = int(data.get("otherUnread") or 0)
    room_shown = int(data.get("roomShown") or 0)
    other_shown = int(data.get("otherShown") or 0)
    remain_room = max(0, room_unread - room_shown)
    remain_other = max(0, other_unread - other_shown)
    first_at = _short_time(room_events[0].get("at")) if room_events else ""
    last_at = _short_time(room_events[-1].get("at")) if room_events else ""
    self_id = str(meta.get("selfId") or "")
    owner_id = str(meta.get("ownerId") or "")
    owner_label = owner_id.rsplit(":", 1)[-1] if ":" in owner_id else owner_id
    head = [
        _fill(texts.get("head", ""), {
            "roomUnread": room_unread,
            "shown": len(room_events),
            "otherShown": other_shown,
            "range": ("，" + first_at + " → " + last_at) if first_at and last_at else "",
            "selfId": self_id or "?",
            "owner": owner_label or "?",
        })
    ]
    if texts.get("lineHeader"):
        head.append(texts["lineHeader"])
    if remain_room > 0 or remain_other > 0:
        head.append(_fill(texts.get("remain", ""), {"remainRoom": remain_room, "remainOther": remain_other}))
    body = []
    if pre:
        body.append(_section_text(texts.get("preLabel", ""), pre, "", meta, texts, compact_large=True))
    body.append(_section_text(texts.get("unreadLabel", ""), room_events, texts.get("emptyUnread", ""), meta, texts))
    block = texts.get("blockTitle", "") + "\n".join(head) + "\n\n" + "\n".join(body) + "\n"
    other_block = _section_text(texts.get("otherLabel", ""), other_events, "", meta, texts, compact_large=True) if other_events else ""
    return block, other_block


async def read_unread_view(client, options: dict, templates: dict) -> dict:
    session_id = str(options.get("sessionId") or "")
    notice = options.get("notice") if isinstance(options.get("notice"), dict) else {}
    limit = int(options.get("limit") or 40)
    base_days = max(1, min(14, int(options.get("baseDays") or 3)))
    timeout = max(0.2, float(options.get("timeoutMs") or 1500) / 1000)
    channel_hint = str(notice.get("channel") or "")
    owner_id = str(notice.get("ownerId") or "")
    if not owner_id and "[owner]" in str(notice.get("actor_kind") or ""):
        owner_id = str(notice.get("actor_id") or "")
    notice_actor = str(notice.get("actor_id") or "")
    channel = None
    data = None
    if channel_hint:
        query = {"limit": limit, "days": base_days, "pre": 2}
        if notice_actor:
            query["actorId"] = notice_actor
        data = await client.unread(channel_hint, query, timeout=timeout)
        info = data.get("channelInfo")
        if isinstance(info, dict) and info:
            channel = info
    if channel is None:
        channels = await client.channels(timeout=timeout)
        channel = next((item for item in channels if channel_hint and str(item.get("id") or "") == channel_hint), None)
        if channel is None and session_id:
            channel = next((item for item in channels if str(item.get("liveSessionId") or "") == session_id), None)
    if channel is None:
        raise RuntimeError("channel not found")
    if channel.get("channelKind") and channel.get("channelKind") != "chat":
        return {"disabled": True}
    channel_id = str(channel.get("id") or channel_hint)
    if data is None or channel_id != channel_hint:
        since = str(channel.get("readSince") or "")
        days = _read_days(since, base_days)
        query = {"limit": limit, "days": days, "pre": 2}
        if notice_actor:
            query["actorId"] = notice_actor
        data = await client.unread(channel_id, query, timeout=timeout)
    mark_key = str(notice.get("organ_key") or "")
    shown_events = data.get("events") if isinstance(data.get("events"), list) else []
    self_id = ""
    for event in shown_events:
        value = str((event.get("data") or {}).get("self_id") or "") if isinstance(event, dict) else ""
        if value:
            self_id = value
            break
    bare_id = channel_id.split(":", 1)[1] if ":" in channel_id else channel_id
    pre_events = data.get("pre") if isinstance(data.get("pre"), list) else []
    all_events = shown_events + pre_events
    named_event = next((event for event in all_events if event.get("room_id") == bare_id and event.get("room_name") and event.get("room_name") != bare_id), None)
    owner_event = next((event for event in all_events if "[owner]" in str(event.get("actor_kind") or "") or event.get("actor_kind") == "owner"), None)
    if owner_event:
        owner_id = str(owner_event.get("actor_id") or owner_id)
    channel_name = str(channel.get("displayName") or "").strip()
    room_name = channel_name if channel_name and channel_name != bare_id else (str(named_event.get("room_name") or named_event.get("room_id")) if named_event else (channel_name or bare_id))
    block, other_block = _auto_text(data, {
        "channel": channel_id,
        "bareId": bare_id,
        "currentKind": str(channel.get("kind") or ""),
        "markKey": mark_key,
        "selfId": self_id,
        "ownerId": owner_id,
        "mediaRoot": str(options.get("mediaRoot") or ""),
    }, templates)
    return {
        "block": block,
        "otherBlock": other_block,
        "channel": channel,
        "channelId": channel_id,
        "nextSince": str(data.get("nextSince") or ""),
        "data": data,
    }


_RECALL_STOP_PHRASES = [
    "你还记得", "还记得", "我是谁", "知道吗", "记得吗", "上次", "之前", "以前", "那个", "这个",
    "这件事", "那件事", "的事", "后来", "怎么样", "咋样了", "咋样", "我们", "你们", "他们", "咱们",
    "大家", "群里", "私聊", "聊过", "聊到", "说过", "提到过", "提起过", "什么", "怎么", "为什么",
    "是不是", "有没有", "能不能", "可以", "一下", "告诉", "问问", "请问", "知道", "东西", "事情",
    "时候", "现在", "今天", "昨天", "明天", "最近", "在吗", "在不在",
]
_RECALL_STOP_RE = re.compile("|".join(re.escape(item) for item in sorted(_RECALL_STOP_PHRASES, key=len, reverse=True)))
_RECALL_TAG_RE = re.compile(r"#[A-Za-z0-9_]+")
_RECALL_EDGE_CHARS = "在的了吗呢啊吧呀哦我你他她它"
_RECALL_MAX_TERMS = 6
_RECALL_MAX_HITS = 3
_RECALL_TOPIC_LIMIT = 8
_RECALL_CARD_MAX_HITS = 10
_RECALL_CARD_TEXT_LIMIT = 96
_RECALL_LOCAL_DF_LIMIT = 64
_RECALL_PROBE_MAX = 3


def extract_recall_terms(input_text: object) -> list[str]:
    raw_text = re.sub(r"\[(图|语音|文件|视频)[^\]]*\]", " ", str(input_text or ""))
    tags = _RECALL_TAG_RE.findall(raw_text)
    raw_text = _RECALL_TAG_RE.sub(" ", raw_text)
    text = _RECALL_STOP_RE.sub(" ", raw_text)
    text = "".join(" " if (ch.isspace() or unicodedata.category(ch)[0] in ("P", "S")) else ch for ch in text)
    terms: list[str] = []

    def push(value: str) -> None:
        term = str(value or "").strip().lower()
        if len(term) < 2 or term in terms or len(terms) >= _RECALL_MAX_TERMS:
            return
        terms.append(term)

    for tag in tags:
        push(tag)

    for raw_chunk in text.split():
        chunk = raw_chunk.strip(_RECALL_EDGE_CHARS)
        if len(chunk) < 2:
            continue
        if re.fullmatch(r"[a-z0-9_]{2,}", chunk, re.IGNORECASE):
            push(chunk)
            continue
        if len(chunk) <= 6:
            push(chunk)
        for index in range(0, max(0, len(chunk) - 1)):
            if len(terms) >= _RECALL_MAX_TERMS:
                break
            push(chunk[index:index + 2])
    return terms


def _recall_query_text(event: dict | None) -> str:
    event = event if isinstance(event, dict) else {}
    text = re.sub(r"\[(图|语音|文件|视频)[^\]]*\]", " ", str(event.get("text") or ""))
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    identify = data.get("identify") if isinstance(data.get("identify"), list) else []
    for item in identify:
        if not isinstance(item, dict):
            continue
        if item.get("ocr"):
            text += " " + str(item.get("ocr"))
        tags = item.get("tags")
        if isinstance(tags, list):
            text += " " + " ".join(str(tag) for tag in tags)
    return text


async def _strong_recall_terms(client, terms: list[str], timeout_ms: float) -> list[str]:
    if not terms:
        return []
    timeout = max(0.5, timeout_ms / 1000.0)
    data = await _quiet_await(client.chronicle_probe(terms, timeout=timeout))
    items = data.get("items") if isinstance(data, dict) and isinstance(data.get("items"), list) else []
    strong: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        term = str(item.get("term") or "")
        if term in terms and item.get("rare"):
            strong.append(term)
    return strong


def _speaker_card_path(root: Path | None, actor_id: str, card: dict | None) -> str:
    if root is None:
        return ""
    bonds_root = Path(root) / "bonds"
    if isinstance(card, dict) and card.get("role") == "owner" and (bonds_root / "owner" / "card.json").is_file():
        return "bonds/owner"
    id_text = str((card or {}).get("id") or actor_id or "")
    match = re.match(r"^person:([^:]+):(.+)$", id_text)
    if match:
        directory = match.group(1) + "_" + match.group(2)
        if (bonds_root / directory / "card.json").is_file():
            return "bonds/" + directory
    raw = id_text.split(":")[-1]
    for proto in ("owner", "self"):
        path = bonds_root / proto / "card.json"
        if not path.is_file():
            continue
        try:
            proto_card = json.loads(path.read_text(encoding="utf-8").lstrip("\ufeff"))
        except (OSError, ValueError):
            continue
        identities = proto_card.get("identities") if isinstance(proto_card.get("identities"), list) else []
        for item in identities:
            if not isinstance(item, dict):
                continue
            value = str(item.get("id") or item.get("platformId") or "")
            if value == id_text or (raw and value.split(":")[-1] == raw):
                return "bonds/" + proto
    return ""


def _recall_short_date(value: object) -> str:
    text = str(value or "")
    return text[5:10] if len(text) >= 10 else text


def _recall_room_label(event: dict) -> str:
    kind = _room_kind_tail(event.get("room_kind"))
    name = _cell(event.get("room_name") or event.get("room_id") or "-")
    return kind + "「" + name + "」" if kind else "「" + name + "」"


def _visible_cross_room(event: dict, current_channel: str) -> bool:
    if not isinstance(event, dict):
        return False
    kind = str(event.get("room_kind") or "")
    if "私聊" not in kind and "本机" not in kind:
        return True
    return _event_channel(event) == str(current_channel or "")


def _recall_truncate(value: object, limit: int) -> str:
    text = _cell(value)
    return text[:limit] + "…" if len(text) > limit else text


def _places_of(items: list, current_channel: str, bond_lookup) -> tuple[list[str], str]:
    places: list[tuple[str, str]] = []
    last_date = ""
    for item in items:
        event = item.get("event") if isinstance(item, dict) else None
        if not isinstance(event, dict) or not _visible_cross_room(event, current_channel):
            continue
        if not last_date:
            last_date = _recall_short_date(event.get("at"))
        channel = _event_channel(event)
        if any(entry[0] == channel for entry in places):
            continue
        label = _recall_room_label(event)
        card_path = ""
        if bond_lookup is not None and hasattr(bond_lookup, "room_card_path"):
            card_path = str(bond_lookup.room_card_path(channel, str(event.get("room_kind") or "")) or "")
        places.append((channel, label + ("（卡：" + card_path + "）" if card_path else "")))
        if len(places) >= 4:
            break
    return [entry[1] for entry in places], last_date


async def _quiet_await(coro):
    try:
        return await coro
    except Exception:
        return None


async def _none_result():
    return None


def recall_minimal_block(templates: dict, other_block: str) -> str:
    texts = templates.get("recall") if isinstance(templates, dict) else None
    if not isinstance(texts, dict) or not texts or not other_block:
        return ""
    return "\n".join(line for line in [
        str(texts.get("blockTitle") or ""),
        other_block,
        str(texts.get("footer") or ""),
    ] if line)


async def read_recall_view(client, options: dict, templates: dict) -> dict:
    notice = options.get("notice") if isinstance(options.get("notice"), dict) else {}
    view = options.get("view") if isinstance(options.get("view"), dict) else {}
    other_block = str(options.get("otherBlock") or "")
    actor_id = str(notice.get("actor_id") or "").strip()
    if not actor_id:
        return {"block": recall_minimal_block(templates, other_block)}
    texts = templates.get("recall") if isinstance(templates, dict) else None
    if not isinstance(texts, dict) or not texts:
        return {"block": recall_minimal_block(templates, other_block)}
    timeout_ms = max(500.0, float(options.get("timeoutMs") or options.get("timeout_ms") or 1500))
    timeout = timeout_ms / 1000.0
    data = view.get("data") if isinstance(view.get("data"), dict) else {}
    pre = data.get("pre") if isinstance(data.get("pre"), list) else []
    events = data.get("events") if isinstance(data.get("events"), list) else []
    shown = [*pre, *events]
    mark_key = str(notice.get("organ_key") or "").strip()
    current_event = next((event for event in shown if mark_key and isinstance(event, dict) and str(event.get("organ_key") or "") == mark_key), None)
    if current_event is None and events:
        current_event = events[-1] if isinstance(events[-1], dict) else None
    current_channel = str(view.get("channelId") or notice.get("channel") or "").strip()
    bond_lookup = options.get("bondLookup")
    room_card_path = ""
    if bond_lookup is not None and hasattr(bond_lookup, "room_card_path"):
        room_card_path = str(bond_lookup.room_card_path(current_channel, str(notice.get("room_kind") or "")) or "")
    wake_terms = extract_recall_terms(_recall_query_text(current_event))
    room_unread = [event for event in events if _event_in_channel(event, current_channel)] if current_channel else events
    recall_messages = [_recall_query_text(event) for event in room_unread]
    wake_index = next((event_index for event_index, event in enumerate(room_unread) if event is current_event), -1)
    if wake_index < 0 and current_event is not None:
        wake_index = len(recall_messages)
        recall_messages.append(_recall_query_text(current_event))
    current_room_id = _cell(notice.get("room_id") or (current_event or {}).get("room_id") or current_channel.split(":")[-1])
    current_actor_id = _cell(actor_id)
    index = recall_text_index(Path(options["root"]) if options.get("root") else None)
    first_tasks = [
        _quiet_await(client.person(actor_id, timeout=timeout)),
        _quiet_await(client.chronicle_search({"actor_id": actor_id, "limit": 30}, timeout=timeout)),
    ]
    if index is not None:
        first_tasks.append(_quiet_await(asyncio.to_thread(index.refresh)))
    first_results = await asyncio.gather(*first_tasks)
    person_data, actor_data = first_results[0], first_results[1]

    if index is not None:
        probe_terms = await _quiet_await(asyncio.to_thread(index.probe_terms, wake_terms, _RECALL_LOCAL_DF_LIMIT, _RECALL_PROBE_MAX)) or []
    else:
        probe_terms = wake_terms[:_RECALL_PROBE_MAX]
    strong = await _strong_recall_terms(client, probe_terms, timeout_ms)
    room_task = _quiet_await(client.chronicle_search({"terms": strong, "room_id": current_room_id, "limit": _RECALL_TOPIC_LIMIT}, timeout=timeout)) if strong and current_room_id else _none_result()
    actor_task = _quiet_await(client.chronicle_search({"terms": strong, "actor_id": current_actor_id, "limit": _RECALL_TOPIC_LIMIT}, timeout=timeout)) if strong and current_actor_id else _none_result()
    card_task = _quiet_await(asyncio.to_thread(index.search_messages, recall_messages, wake_index, _RECALL_CARD_MAX_HITS, _RECALL_CARD_TEXT_LIMIT)) if index is not None and recall_messages else _none_result()
    room_data, actor_hit_data, card_result = await asyncio.gather(room_task, actor_task, card_task)
    card_hits = card_result if isinstance(card_result, list) else []
    topic_items: list = []
    if strong:
        room_items = room_data.get("items") if isinstance(room_data, dict) and isinstance(room_data.get("items"), list) else []
        actor_hits = actor_hit_data.get("items") if isinstance(actor_hit_data, dict) and isinstance(actor_hit_data.get("items"), list) else []
        topic_items = [*room_items, *actor_hits]
        topic_items.sort(key=lambda item: str(((item or {}).get("event") or {}).get("at") or ""), reverse=True)

    card = person_data.get("person") if isinstance(person_data, dict) and isinstance(person_data.get("person"), dict) else None
    actor_items = actor_data.get("items") if isinstance(actor_data, dict) and isinstance(actor_data.get("items"), list) else []
    places, last_date = _places_of(actor_items, current_channel, bond_lookup)
    shown_keys = {str(event.get("organ_key") or "") for event in shown if isinstance(event, dict) and event.get("organ_key")}
    hits: list[dict] = []
    hit_keys: set[str] = set()
    for item in topic_items:
        event = item.get("event") if isinstance(item, dict) else None
        if not isinstance(event, dict):
            continue
        key = str(event.get("organ_key") or "")
        if key and (key == mark_key or key in shown_keys or key in hit_keys):
            continue
        if not _visible_cross_room(event, current_channel):
            continue
        if not _recall_truncate(event.get("text"), 96):
            continue
        if key:
            hit_keys.add(key)
        hits.append(event)
        if len(hits) >= _RECALL_MAX_HITS:
            break
    if not card and not places and not hits and not card_hits and not room_card_path and not other_block:
        return {"block": ""}

    lines = [str(texts.get("blockTitle") or "")]
    kind = _cell((card or {}).get("kind") or (current_event or {}).get("actor_kind") or "人")
    name = _cell((card or {}).get("displayName") or (current_event or {}).get("actor_name") or actor_id)
    id_text = _cell((card or {}).get("id") or actor_id)
    card_path = _speaker_card_path(Path(options["root"]) if options.get("root") else None, actor_id, card)
    aliases = []
    if isinstance(card, dict) and isinstance(card.get("aliases"), list):
        aliases = [_cell(alias) for alias in card.get("aliases") if _cell(alias)][:3]
    alias_text = "；别名：" + "、".join(aliases) if aliases else ""
    lines.append(_fill(texts.get("personLine", ""), {
        "name": name,
        "kind": kind,
        "id": id_text,
        "cardPath": "；卡：" + card_path if card_path else "",
        "aliases": alias_text,
    }))
    if room_card_path:
        lines.append(_fill(texts.get("roomCardLine", ""), {"path": room_card_path}))
    if places:
        lines.append(_fill(texts.get("placeLine", ""), {
            "when": "（最近 " + last_date + "）" if last_date else "",
            "places": "、".join(places),
        }))
    if card_hits:
        lines.append(str(texts.get("cardTitle") or ""))
        for hit in card_hits:
            lines.append(_fill(texts.get("cardLine", ""), {
                "date": _cell(hit.get("date")),
                "path": _cell(hit.get("path")),
                "text": _cell(hit.get("text")),
            }))
    if hits:
        lines.append(str(texts.get("hintTitle") or ""))
        for event in hits:
            self_flag = "[self]" in str(event.get("actor_kind") or "")
            who = "你" if self_flag else (_cell(event.get("actor_name")) or _cell(event.get("actor_id")) or "-")
            lines.append(_fill(texts.get("hintLine", ""), {
                "date": _recall_short_date(event.get("at")),
                "room": _recall_room_label(event),
                "who": who,
                "text": _recall_truncate(event.get("text"), 96),
                "key": _cell(event.get("organ_key")) or "-",
            }))
    if other_block:
        lines.append(other_block)
    lines.append(str(texts.get("footer") or ""))
    return {"block": "\n".join(lines), "personId": str((card or {}).get("id") or ""), "hits": len(hits), "cardHits": len(card_hits)}


def ensure_builtin_rule(data_root: Path, asset_root: Path) -> None:
    rules_dir = Path(data_root) / "rules"
    target = rules_dir / "GhcPlatformRules.md"
    if not target.exists():
        source = Path(asset_root) / "core" / "GhcPlatformRules.md"
        try:
            content = source.read_bytes()
            rules_dir.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        except OSError:
            pass
    agents = Path(data_root) / "AGENTS.md"
    line = "@rules/GhcPlatformRules.md"
    try:
        raw = agents.read_bytes() if agents.exists() else b""
        text = raw.decode("utf-8", "replace")
        if not any(item.strip() == line for item in text.splitlines()):
            eol = b"\r\n" if b"\r\n" in raw else b"\n"
            base = text.rstrip().encode("utf-8")
            agents.write_bytes((base + eol if base else b"") + line.encode("utf-8") + eol)
    except OSError:
        pass


def build_system_prompt(data_root: Path, asset_root: Path, audience: str = "") -> str:
    root = Path(data_root)
    ensure_builtin_rule(root, asset_root)
    if audience not in ("owner", "group"):
        active: list[str] = []
        try:
            agents_text = (root / "AGENTS.md").read_bytes().decode("utf-8", "replace")
            for line in agents_text.splitlines():
                trimmed = line.strip()
                if trimmed.startswith("@rules/"):
                    name = trimmed[len("@rules/"):].strip()
                    if name and name not in active:
                        active.append(name)
        except OSError:
            pass
        if "GhcPlatformRules.md" not in active:
            active.append("GhcPlatformRules.md")
        parts = []
        for name in active:
            try:
                content = (root / "rules" / name).read_bytes().decode("utf-8", "replace")
            except OSError:
                continue
            if content.strip():
                parts.append(content.strip())
        return "\n\n".join(parts)
    max_file_bytes = 65536
    max_total_bytes = 131072
    sections: list[str] = []
    total = 0

    def utf8_prefix(text: str, max_bytes: int) -> str:
        raw = text.encode("utf-8")
        if len(raw) <= max_bytes:
            return text
        return raw[:max_bytes].decode("utf-8", "ignore")

    def push_section(title: str, text: str) -> None:
        nonlocal total
        trimmed = str(text or "").strip()
        if not trimmed:
            return
        remaining = max_total_bytes - total
        if remaining <= 0:
            return
        chunk = utf8_prefix(trimmed, remaining)
        if not chunk:
            return
        sections.append(f"<!-- {title} -->\n{chunk}")
        total += len(chunk.encode("utf-8"))

    agents_path = root / "AGENTS.md"
    agents_text = ""
    if agents_path.exists():
        agents_text = agents_path.read_bytes()[:max_file_bytes].decode("utf-8", "replace")
    has_platform_rule = False
    if agents_text:
        filtered_lines = []
        rule_sections: list[tuple[str, str]] = []
        for raw_line in agents_text.splitlines():
            line = raw_line.strip()
            if not line.startswith("@rules/"):
                filtered_lines.append(raw_line)
                continue
            rel = line[len("@rules/"):].strip()
            if not rel or ".." in rel or "/" in rel or "\\" in rel:
                continue
            lower = rel.lower()
            if audience != "owner" and lower in ("personacore.md", "owneradultmode.md"):
                continue
            if audience == "owner" and lower == "personagroup.md":
                continue
            filtered_lines.append(raw_line)
            if lower == "ghcplatformrules.md":
                has_platform_rule = True
            rule_file = root / "rules" / rel
            if rule_file.exists():
                rule_sections.append((f"rules/{rel}", rule_file.read_bytes()[:max_file_bytes].decode("utf-8", "replace")))
        agents_summary = "\n".join(filtered_lines).strip()
        if agents_summary:
            push_section(f"AGENTS.md ({audience})", agents_summary)
        for title, content in rule_sections:
            push_section(title, content)
    if not has_platform_rule:
        preset_file = Path(asset_root) / "core" / "GhcPlatformRules.md"
        if preset_file.exists():
            push_section("core/GhcPlatformRules.md", preset_file.read_bytes()[:max_file_bytes].decode("utf-8", "replace"))
    return "\n\n".join(sections)


def work_prefix(data_root: Path, fish_uuid: str, templates: dict) -> str:
    root = Path(data_root)
    paths = fish_paths_of(root)
    prefix_texts = templates["prefix"]
    prefix = _fill(prefix_texts.get("fish", ""), {"fish": fish_uuid}) if fish_uuid else ""
    return (
        prefix
        + _fill(prefix_texts.get("dataRoot", ""), {"path": str(root).replace("\\", "/")})
        + _fill(prefix_texts.get("workDir", ""), {"path": paths["work"]})
        + _fill(prefix_texts.get("album", ""), {"path": paths["album"]})
        + _fill(prefix_texts.get("chronicleMedia", ""), {"path": paths["chronicle-media"]})
        + "\n"
    )
