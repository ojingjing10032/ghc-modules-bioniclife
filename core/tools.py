from __future__ import annotations

import asyncio
import re
from pathlib import Path
from urllib.parse import quote, urlencode

import aiohttp

from . import life_files
from .context import fish_root, resolve_fish_id
from .fish_paths import fish_chronicle_media_dir_of
from .memory_organizer import make_local_room_event
from .recall_text import recall_text_index

DEFAULT_LIFE_URL = "http://127.0.0.1:7300"


class ToolContext:
    def __init__(self, *, base_url: str = "", current_fish_id: str = "", current_channel: str = "", current_actor_id: str = "", fish_resolver=None, root_resolver=None):
        self.base_url = str(base_url or DEFAULT_LIFE_URL).strip().rstrip("/")
        self.current_fish_id = str(current_fish_id or "").strip()
        self.current_channel = str(current_channel or "").strip()
        self.current_actor_id = str(current_actor_id or "").strip()
        self.fish_resolver = fish_resolver or resolve_fish_id
        self.root_resolver = root_resolver or fish_root

    def fish_id(self, value: object = "") -> str:
        wanted = str(value or "").strip()
        if wanted:
            return str(self.fish_resolver(wanted))
        if self.current_fish_id:
            return self.current_fish_id
        return str(self.fish_resolver(""))

    def root(self, value: object = "") -> Path:
        return Path(self.root_resolver(self.fish_id(value)))

    def media_dir(self, value: object = "") -> Path:
        root = self.root(value)
        return Path(fish_chronicle_media_dir_of(root / "config", root))

    async def life(self, method: str, path: str, *, query: dict | None = None, body: dict | None = None, timeout: float = 30, fish_id: str = ""):
        fid = str(fish_id or "").strip() or self.fish_id()
        url = self.base_url + "/f/" + quote(fid, safe="") + path
        params = {key: value for key, value in (query or {}).items() if value is not None and str(value) != ""}
        if params:
            url += "?" + urlencode(params)
        headers = {}
        data = None
        if body is not None:
            headers["content-type"] = "application/json"
            data = body
        timeout_obj = aiohttp.ClientTimeout(total=timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout_obj) as session:
                async with session.request(method.upper(), url, headers=headers, json=data) as response:
                    raw = await response.read()
                    try:
                        result = await response.json(content_type=None)
                    except Exception:
                        result = None
                    if response.status < 200 or response.status >= 300:
                        detail = raw.decode("utf-8", "replace")[:300]
                        if isinstance(result, dict):
                            error = result.get("error")
                            if isinstance(error, dict) and error.get("message"):
                                detail = str(error["message"])
                        raise RuntimeError(f"{method.upper()} {path} HTTP {response.status}: {detail}")
                    if result is None:
                        return {"ok": True, "text": raw.decode("utf-8", "replace")}
                    return result
        except aiohttp.ClientError as error:
            raise RuntimeError(f"{method.upper()} {path} 不可达：{error}") from error


def invalid(message: str) -> dict:
    return {"ok": False, "error": {"code": "INVALID", "message": message}}


def _args(args: dict) -> dict:
    return {key: value for key, value in args.items() if key != "fish_id"}


def _clean_query(args: dict, skip: tuple[str, ...] = ("fish_id",)) -> dict:
    return {key: value for key, value in args.items() if key not in skip and value is not None and str(value) != ""}


def _spec(name: str, group: str, description: str, properties: dict | None = None, required: list[str] | None = None, additional: bool = False) -> dict:
    return {
        "name": name,
        "group": group,
        "description": description,
        "properties": dict(properties or {}),
        "required": list(required or []),
        "additional": bool(additional),
    }


TOOL_SPECS = [
    _spec("life_today", "life", "读取今天的合并人生视图（世界日志今天，按时间排序）。", {"limit": {"type": "integer", "description": "条数，默认 50"}}),
    _spec("world_read", "life", "读取房间合并视图：当前房间 + 此人在别处 + 私聊，按时间排序；认人/接话的第一入口。要跨房查某人的历史用 chronicle_search(actor_id=...)。", {
        "channel_id": {"type": "string", "description": "标准通道 id，留空默认当前房间"},
        "actor_id": {"type": "string", "description": "说话人 actor id，留空默认当前发送者"},
        "limit": {"type": "integer", "description": "条数，默认 40"},
        "days": {"type": "integer", "description": "回看天数，默认 3"},
        "since": {"type": "string", "description": "可选时间起点"},
        "pre": {"type": "integer", "description": "附加前情条数"},
    }),
    _spec("world_event", "life", "按器官消息编号 organ_key 读取单条世界事件。", {
        "key": {"type": "string", "description": "器官消息编号 organ_key"},
        "channel_id": {"type": "string", "description": "可选，限定通道"},
        "days": {"type": "integer", "description": "回看天数，默认 30"},
    }, ["key"]),
    _spec("timeline_dates", "life", "列出编年史有事件的日期。"),
    _spec("timeline_read", "life", "读取指定日期的时间线（分页）。", {
        "date": {"type": "string", "description": "YYYY-MM-DD"},
        "from": {"type": "integer", "description": "起始序号，默认 1"},
        "limit": {"type": "integer", "description": "条数，默认 200"},
    }, ["date"]),
    _spec("people_list", "life", "列出认识的人（本地关系卡）。"),
    _spec("people_get", "life", "按 id 读取单人档案（本地关系卡）。", {"id": {"type": "string"}}, ["id"]),
    _spec("person_files", "memory", "列出人格规则清单（rules/*.md + AGENTS.md 启用状态）。"),
    _spec("person_rule", "memory", "按名字读取一份人格/规则文件原文。", {"name": {"type": "string"}}, ["name"]),
    _spec("memory_search", "memory", "全文搜索自己的关系卡/房间卡/自己卡和个人记忆（bonds/ 与 memory/ 下的 md/txt）：query 用空格或逗号分隔多个关键词，同一行同时命中的优先、否则退回任一关键词；返回路径、行号、日期和片段。自动回想没兜住时可以先用它找约定、旧事、人物/房间记忆；也可以用自己顺手的搜索或读文件方式；编年史旧事件用 chronicle_search。", {
        "query": {"type": "string", "description": "关键词，空格或逗号分隔多个"},
        "path": {"type": "string", "description": "可选，限定相对子目录，如 bonds/owner、memory/projects"},
        "limit": {"type": "integer", "description": "最多命中数，默认 8，最大 50"},
    }, ["query"]),
    _spec("bonds_list", "bonds", "列出关系卡（人/群），支持搜索与过滤；数据来自本地人生目录。", {
        "q": {"type": "string", "description": "搜索词"},
        "kind": {"type": "string", "description": "类型原文精确筛选"},
        "role": {"type": "string", "description": "角色过滤，如 owner"},
        "limit": {"type": "integer", "description": "条数，默认 60"},
        "offset": {"type": "integer", "description": "偏移，默认 0"},
    }),
    _spec("bonds_get", "bonds", "按 id 读取一张关系卡详情（卡 + 档案）。", {"id": {"type": "string"}}, ["id"]),
    _spec("chronicle_months", "chronicle", "列出有编年史事件的月份（按事件时间聚合，仅作查询过滤）。"),
    _spec("chronicle_values", "chronicle", "读取某月事件的去重取值（房间/说话人/类型等过滤项）。", {"month": {"type": "string", "description": "YYYY-MM"}}, ["month"]),
    _spec("chronicle_events", "chronicle", "按月范围过滤分页查询编年史事件；month 为事件时间过滤条件，参数按云端控制台过滤项直传（month/limit/offset/room_id/actor_id/event_type/origin_organ/origin_platform/organ_key/date_from/date_to 等）。", {
        "month": {"type": "string", "description": "YYYY-MM"},
        "limit": {"type": "integer"},
        "offset": {"type": "integer"},
    }, ["month"], additional=True),
    _spec("chronicle_event", "chronicle", "按全局序号读取单条事件。", {"seq": {"type": "integer", "description": "全局序号"}}, ["seq"]),
    _spec("chronicle_search", "chronicle", "跨月/全房间搜索编年史（按时间倒序）：query 可用空格/逗号分隔多个关键词；可传 actor_id 跨房查某人的全部发言、room_id 限定房间、date_from/date_to 限定日期；匹配正文、data、说话人/房间/对象名字与 ID。", {
        "query": {"type": "string", "description": "关键词；可空格或逗号分隔多个（同时出现优先，找不到退回任一）"},
        "terms": {"type": "array", "items": {"type": "string"}, "description": "关键词数组（与 query 合并去重）"},
        "actor_id": {"type": "string", "description": "按说话人 actor id 过滤，如 person:qq:<id>"},
        "room_id": {"type": "string", "description": "按房间号过滤（群号/QQ号）"},
        "event_type": {"type": "string", "description": "事件类型"},
        "origin_platform": {"type": "string", "description": "来源平台"},
        "target_id": {"type": "string", "description": "按对象 actor id 过滤"},
        "organ_key": {"type": "string", "description": "器官消息编号"},
        "date_from": {"type": "string", "description": "起始日期 YYYY-MM-DD"},
        "date_to": {"type": "string", "description": "结束日期 YYYY-MM-DD"},
        "limit": {"type": "integer", "description": "1-100，默认 20"},
    }),
    _spec("chronicle_media", "chronicle", "解析编年史媒体引用为本地文件路径（按插件配置的媒体根现拼；找不到就是没有）。", {
        "date": {"type": "string", "description": "事件日期 YYYY-MM-DD"},
        "name": {"type": "string", "description": "媒体文件名"},
    }, ["date", "name"]),
    _spec("rooms_channels", "rooms", "列出通道（房间）注册表。"),
    _spec("rooms_wake", "rooms", "读取房间唤醒队列（可带 channel_id 等查询参数）。", {"session_id": {"type": "string", "description": "可选房间/会话 id"}}, additional=True),
    _spec("rooms_unread", "rooms", "读取房间未读合并视图。", {"room_id": {"type": "string", "description": "标准通道 id，留空默认当前房间"}}),
    _spec("rooms_state", "rooms", "读取房间状态（游标/host 等）。", {"room_id": {"type": "string", "description": "标准通道 id，留空默认当前房间"}}),
    _spec("rooms_sessions", "rooms", "列出房间会话。"),
    _spec("rooms_session", "rooms", "读取单个会话。", {"session_id": {"type": "string"}}, ["session_id"]),
    _spec("rooms_session_update", "rooms", "更新会话（标题/host 等）。", {"session_id": {"type": "string"}}, ["session_id"], additional=True),
    _spec("rooms_session_action", "rooms", "会话动作（如 archive）。", {
        "session_id": {"type": "string"},
        "action": {"type": "string", "description": "动作名，如 archive"},
    }, ["session_id", "action"], additional=True),
    _spec("rooms_metrics", "rooms", "房间运行指标。"),
    _spec("local_room_open", "rooms", "开一个本机房间（房间号 local:<房名>）：以主人身份 @鱼 发一句初始消息（默认「在吗」），云端按现有唤醒规则拉起房间会话。房名不能含空格或冒号。", {
        "name": {"type": "string", "description": "房名（成为房间号 local:<房名>）"},
        "text": {"type": "string", "description": "第一句话，默认「在吗」"},
    }, ["name"]),
    _spec("read_file", "files", "读取人生数据根内的文本文件；路径用相对路径（如 rules/xxx.md、bonds/xxx/记忆.md）。", {
        "path": {"type": "string", "description": "相对人生数据根的路径"},
        "offset": {"type": "integer", "description": "字符偏移，默认 0"},
        "limit": {"type": "integer", "description": "最多字符数，默认 200000"},
    }, ["path"]),
    _spec("write_file", "files", "写入人生数据根内的文本文件（会覆盖）；用于写 bonds/、memory/、skills/ 等记忆文件。", {
        "path": {"type": "string", "description": "相对人生数据根的路径"},
        "content": {"type": "string", "description": "完整文件内容"},
    }, ["path", "content"]),
    _spec("edit_file", "files", "精确替换人生数据根内文本文件中的一段唯一文本；找不到或命中多处会报错。", {
        "path": {"type": "string", "description": "相对人生数据根的路径"},
        "old_text": {"type": "string", "description": "必须唯一命中的原文"},
        "new_text": {"type": "string", "description": "替换后的文本"},
    }, ["path", "old_text", "new_text"]),
    _spec("list_files", "files", "列出人生数据根内某个目录的内容。", {"path": {"type": "string", "description": "相对目录，默认 ."}}),
    _spec("search_files", "files", "在人生数据根内递归搜索文本（不搜 work/media/chronicle-media）。", {
        "query": {"type": "string", "description": "搜索词（不区分大小写）"},
        "path": {"type": "string", "description": "相对起始目录，默认 ."},
        "max_results": {"type": "integer", "description": "最多命中数，默认 50"},
    }, ["query"]),
    _spec("life_health", "health", "检查云端人生数据服务健康状态。"),
]

MCP_GROUPS = {"life", "memory", "bonds", "chronicle", "rooms"}


def tool_specs(*, mcp_only: bool = False) -> list[dict]:
    if mcp_only:
        return [spec for spec in TOOL_SPECS if spec["group"] in MCP_GROUPS]
    return list(TOOL_SPECS)


async def h_life_today(args: dict, ctx: ToolContext) -> dict:
    fid = ctx.fish_id(args.get("fish_id"))
    return await ctx.life("GET", "/v1/life/today", query={"limit": int(args.get("limit") or 50)}, fish_id=fid)


async def h_world_read(args: dict, ctx: ToolContext) -> dict:
    channel = str(args.get("channel_id") or ctx.current_channel or "").strip()
    actor = str(args.get("actor_id") or ctx.current_actor_id or "").strip()
    if not channel:
        return invalid("channel_id 必填")
    query = {
        "channelId": channel,
        "actorId": actor,
        "limit": args.get("limit") if args.get("limit") is not None else 40,
        "days": args.get("days") if args.get("days") is not None else 3,
        "since": args.get("since"),
        "pre": args.get("pre") if args.get("pre") is not None else 0,
    }
    return await ctx.life("GET", "/v1/world/read", query=query, timeout=5, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_world_event(args: dict, ctx: ToolContext) -> dict:
    key = str(args.get("key") or "").strip()
    if not key:
        return invalid("key 必填")
    query = {"key": key, "channelId": args.get("channel_id"), "days": args.get("days") if args.get("days") is not None else 30}
    return await ctx.life("GET", "/v1/world/event", query=query, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_timeline_dates(args: dict, ctx: ToolContext) -> dict:
    return await ctx.life("GET", "/v1/timeline/dates", fish_id=ctx.fish_id(args.get("fish_id")))


async def h_timeline_read(args: dict, ctx: ToolContext) -> dict:
    date = str(args.get("date") or "").strip()
    if not date:
        return invalid("date 必填")
    start = int(args.get("from", args.get("from_", 1)) or 1)
    limit = int(args.get("limit", 200) or 200)
    return await ctx.life("GET", f"/v1/timeline/{quote(date, safe='')}", query={"from": start, "limit": limit}, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_people_list(args: dict, ctx: ToolContext) -> dict:
    return {"people": life_files.people(ctx.root(args.get("fish_id")))}


async def h_people_get(args: dict, ctx: ToolContext) -> dict:
    detail = life_files.bond_detail(ctx.root(args.get("fish_id")), str(args.get("id") or ""))
    return {"person": detail["card"], "profile": detail["profile"]}


async def h_person_files(args: dict, ctx: ToolContext) -> dict:
    return life_files.person_files(ctx.root(args.get("fish_id")))


async def h_person_rule(args: dict, ctx: ToolContext) -> dict:
    return life_files.person_rule(ctx.root(args.get("fish_id")), str(args.get("name") or ""))


async def h_memory_search(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("query") or "").strip()
    terms = [part.strip().lower() for part in re.split(r"[\s,，、;；]+", query) if part.strip()]
    if not terms:
        return invalid("query 必填")
    scope = str(args.get("path") or "").strip().replace("\\", "/")
    if ".." in [part for part in scope.split("/") if part]:
        return invalid("path 不能包含 ..")
    try:
        limit = int(args.get("limit") or 8)
    except (TypeError, ValueError):
        return invalid("limit 必须是整数")
    limit = min(50, max(1, limit))
    index = recall_text_index(ctx.root(args.get("fish_id")))
    await asyncio.to_thread(index.refresh)
    result = await asyncio.to_thread(index.query, terms, scope, limit, 300)
    items = result.get("items") if isinstance(result, dict) and isinstance(result.get("items"), list) else []
    return {"query": query, "terms": terms, "count": len(items), "total": int((result or {}).get("total") or 0), "items": items}


async def h_bonds_list(args: dict, ctx: ToolContext) -> dict:
    return life_files.bonds_page(
        ctx.root(args.get("fish_id")),
        str(args.get("q") or ""),
        str(args.get("kind") or ""),
        str(args.get("role") or ""),
        int(args.get("limit") or 60),
        int(args.get("offset") or 0),
    )


async def h_bonds_get(args: dict, ctx: ToolContext) -> dict:
    return life_files.bond_detail(ctx.root(args.get("fish_id")), str(args.get("id") or ""))


async def h_chronicle_months(args: dict, ctx: ToolContext) -> dict:
    return await ctx.life("GET", "/api/chronicle/db/months", fish_id=ctx.fish_id(args.get("fish_id")))


async def h_chronicle_values(args: dict, ctx: ToolContext) -> dict:
    month = str(args.get("month") or "").strip()
    if not month:
        return invalid("month 必填")
    return await ctx.life("GET", "/api/chronicle/db/values", query={"month": month}, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_chronicle_events(args: dict, ctx: ToolContext) -> dict:
    month = str(args.get("month") or "").strip()
    if not month:
        return invalid("month 必填")
    query = _clean_query(args)
    query["month"] = month
    return await ctx.life("GET", "/api/chronicle/db/events", query=query, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_chronicle_event(args: dict, ctx: ToolContext) -> dict:
    seq = args.get("seq")
    if not seq:
        return invalid("seq 必填")
    return await ctx.life("GET", "/api/chronicle/db/event", query={"seq": int(seq)}, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_chronicle_search(args: dict, ctx: ToolContext) -> dict:
    body: dict = {}
    values = {
        "query": args.get("query"),
        "actor_id": args.get("actor_id"),
        "room_id": args.get("room_id"),
        "event_type": args.get("event_type"),
        "origin_platform": args.get("origin_platform"),
        "target_id": args.get("target_id"),
        "organ_key": args.get("organ_key"),
        "date_from": args.get("date_from"),
        "date_to": args.get("date_to"),
    }
    for key, value in values.items():
        if value not in (None, ""):
            body[key] = str(value)
    terms = args.get("terms")
    if isinstance(terms, list):
        clean_terms = [str(item).strip() for item in terms if str(item).strip()]
        if clean_terms:
            body["terms"] = clean_terms
    limit = args.get("limit")
    if limit:
        body["limit"] = min(100, max(1, int(limit)))
    return await ctx.life("POST", "/api/chronicle/search", body=body, timeout=15, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_chronicle_media(args: dict, ctx: ToolContext) -> dict:
    date_text = str(args.get("date") or "").strip()
    media_name = str(args.get("name") or "").strip()
    if not date_text or not media_name:
        return invalid("date 和 name 必填")
    if "/" in media_name or "\\" in media_name or media_name in {".", ".."}:
        return invalid("媒体文件名非法")
    root = ctx.media_dir(args.get("fish_id"))
    path = root / media_name
    if not path.is_file():
        return {"ok": False, "error": {"code": "NOT_FOUND", "message": f"媒体不存在：{path}"}}
    return {"ok": True, "path": str(path), "url": path.as_uri(), "note": "本地文件；媒体属本机缓存，缺失属正常"}


async def h_rooms_channels(args: dict, ctx: ToolContext) -> dict:
    return await ctx.life("GET", "/v1/channels", fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_wake(args: dict, ctx: ToolContext) -> dict:
    query = _clean_query(args)
    if "session_id" in query:
        query["sessionId"] = query.pop("session_id")
    return await ctx.life("GET", "/v1/wake", query=query or None, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_unread(args: dict, ctx: ToolContext) -> dict:
    target = str(args.get("room_id") or ctx.current_channel or "").strip()
    if not target:
        return invalid("room_id 必填")
    query = {"actorId": ctx.current_actor_id, "limit": 40, "days": 3, "pre": 2}
    return await ctx.life("GET", f"/v1/rooms/{quote(target, safe='')}/unread", query=query, timeout=5, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_state(args: dict, ctx: ToolContext) -> dict:
    target = str(args.get("room_id") or ctx.current_channel or "").strip()
    if not target:
        return invalid("room_id 必填")
    return await ctx.life("GET", f"/v1/rooms/{quote(target, safe='')}", fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_sessions(args: dict, ctx: ToolContext) -> dict:
    return await ctx.life("GET", "/v1/sessions", fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_session(args: dict, ctx: ToolContext) -> dict:
    sid = str(args.get("session_id") or "").strip()
    if not sid:
        return invalid("session_id 必填")
    return await ctx.life("GET", f"/v1/sessions/{quote(sid, safe='')}", fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_session_update(args: dict, ctx: ToolContext) -> dict:
    sid = str(args.get("session_id") or "").strip()
    if not sid:
        return invalid("session_id 必填")
    body = _args(args)
    body.pop("session_id", None)
    return await ctx.life("PUT", f"/v1/sessions/{quote(sid, safe='')}", body=body, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_session_action(args: dict, ctx: ToolContext) -> dict:
    sid = str(args.get("session_id") or "").strip()
    action_name = str(args.get("action") or "").strip()
    if not sid or not action_name:
        return invalid("session_id 和 action 必填")
    body = _args(args)
    body.pop("session_id", None)
    body.pop("action", None)
    return await ctx.life("POST", f"/v1/sessions/{quote(sid, safe='')}/{quote(action_name, safe='')}", body=body, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_rooms_metrics(args: dict, ctx: ToolContext) -> dict:
    return await ctx.life("GET", "/v1/metrics/rooms", fish_id=ctx.fish_id(args.get("fish_id")))


async def h_local_room_open(args: dict, ctx: ToolContext) -> dict:
    name = str(args.get("name") or "").strip()
    text = str(args.get("text") or "").strip() or "在吗"
    event = make_local_room_event(name, text)
    return await ctx.life("POST", "/v1/events", body=event, timeout=5, fish_id=ctx.fish_id(args.get("fish_id")))


async def h_read_file(args: dict, ctx: ToolContext) -> dict:
    return life_files.read_file(ctx.root(args.get("fish_id")), str(args.get("path") or ""), int(args.get("offset") or 0), int(args.get("limit") or 200000))


async def h_write_file(args: dict, ctx: ToolContext) -> dict:
    return life_files.write_file(ctx.root(args.get("fish_id")), str(args.get("path") or ""), str(args.get("content") or ""))


async def h_edit_file(args: dict, ctx: ToolContext) -> dict:
    return life_files.edit_file(ctx.root(args.get("fish_id")), str(args.get("path") or ""), str(args.get("old_text") or ""), str(args.get("new_text") or ""))


async def h_list_files(args: dict, ctx: ToolContext) -> dict:
    return life_files.list_files(ctx.root(args.get("fish_id")), str(args.get("path") or "."))


async def h_search_files(args: dict, ctx: ToolContext) -> dict:
    return life_files.search_files(ctx.root(args.get("fish_id")), str(args.get("query") or ""), str(args.get("path") or "."), int(args.get("max_results") or 50))


async def h_life_health(args: dict, ctx: ToolContext) -> dict:
    try:
        health = await ctx.life("GET", "/health", timeout=5, fish_id=ctx.fish_id(args.get("fish_id")))
        return {"ok": True, "life": health}
    except Exception as error:
        return {"ok": False, "error": str(error)}


HANDLERS = {
    "life_today": h_life_today,
    "world_read": h_world_read,
    "world_event": h_world_event,
    "timeline_dates": h_timeline_dates,
    "timeline_read": h_timeline_read,
    "people_list": h_people_list,
    "people_get": h_people_get,
    "person_files": h_person_files,
    "person_rule": h_person_rule,
    "memory_search": h_memory_search,
    "bonds_list": h_bonds_list,
    "bonds_get": h_bonds_get,
    "chronicle_months": h_chronicle_months,
    "chronicle_values": h_chronicle_values,
    "chronicle_events": h_chronicle_events,
    "chronicle_event": h_chronicle_event,
    "chronicle_search": h_chronicle_search,
    "chronicle_media": h_chronicle_media,
    "rooms_channels": h_rooms_channels,
    "rooms_wake": h_rooms_wake,
    "rooms_unread": h_rooms_unread,
    "rooms_state": h_rooms_state,
    "rooms_sessions": h_rooms_sessions,
    "rooms_session": h_rooms_session,
    "rooms_session_update": h_rooms_session_update,
    "rooms_session_action": h_rooms_session_action,
    "rooms_metrics": h_rooms_metrics,
    "local_room_open": h_local_room_open,
    "read_file": h_read_file,
    "write_file": h_write_file,
    "edit_file": h_edit_file,
    "list_files": h_list_files,
    "search_files": h_search_files,
    "life_health": h_life_health,
}


async def call_tool(name: str, arguments: dict | None, ctx: ToolContext) -> dict:
    handler = HANDLERS.get(str(name or ""))
    if handler is None:
        raise RuntimeError("未知工具：" + str(name or ""))
    return await handler(dict(arguments or {}), ctx)
