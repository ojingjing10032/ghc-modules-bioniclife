"""相册工具：语义检索 / 以图搜图 / 图库状态与索引（本机 7301 图库引擎，路径入参、索引随目录）。"""
from __future__ import annotations

from core.context import fish_config_value, fish_root, resolve_fish_id
from registry import ToolRegistry, schema
from upstream import request

GROUP = "media"


def album_dir(arguments: dict) -> str:
    explicit = str(arguments.get("dir") or "").strip()
    if explicit:
        return explicit  # 工具显式传目录优先（引擎是通用图库，任何目录都能管）
    fid = resolve_fish_id(arguments.get("fish_id"))
    custom = fish_config_value(fid, "gallery.json", "albumDir")
    if custom:
        return custom
    return str(fish_root(fid) / "media")


async def _search(arguments: dict) -> dict:
    body = {"root": album_dir(arguments), "text": str(arguments.get("text") or "").strip()}
    top = arguments.get("top")
    if top is not None:
        body["top"] = int(top)
    return request("media", "POST", "/album/search", body=body, timeout=60)


async def _similar(arguments: dict) -> dict:
    body = {"root": album_dir(arguments), "image": str(arguments.get("image") or "").strip()}
    top = arguments.get("top")
    if top is not None:
        body["top"] = int(top)
    return request("media", "POST", "/album/similar", body=body, timeout=60)


async def _status(arguments: dict) -> dict:
    return request("media", "POST", "/album/status", body={"root": album_dir(arguments)}, timeout=15)


async def _alias(arguments: dict) -> dict:
    body = {"root": album_dir(arguments), "path": str(arguments.get("path") or "").strip()}
    body["aliases"] = [str(item) for item in (arguments.get("aliases") or [])]
    return request("media", "POST", "/album/alias", body=body, timeout=15)


async def _save(arguments: dict) -> dict:
    body = {"root": album_dir(arguments), "src": str(arguments.get("src") or "").strip()}
    name = str(arguments.get("name") or "").strip()
    if name:
        body["name"] = name
    aliases = arguments.get("aliases")
    if aliases is not None:
        body["aliases"] = [str(item) for item in aliases]
    return request("media", "POST", "/album/save", body=body, timeout=30)


async def _index(arguments: dict) -> dict:
    return request("media", "POST", "/album/index", body={"root": album_dir(arguments)}, timeout=15)


async def _jobs(arguments: dict) -> dict:
    job_id = str(arguments.get("id") or "").strip()
    return request("media", "GET", "/jobs/" + job_id, timeout=15)


def register(registry: ToolRegistry) -> None:
    registry.register(
        "media_search",
        GROUP,
        "按描述搜索相册（表情包/自拍/图片），返回候选 {path,name,score}；path 是相册内相对路径。",
        schema(
            {
                "text": {"type": "string", "description": "查询文本（用描述找图，不靠文件名）"},
                "top": {"type": "integer", "description": "返回条数"},
                "dir": {"type": "string", "description": "图库目录（绝对路径；缺省用相册配置）"},
            },
            ["text"],
        ),
        _search,
    )
    registry.register(
        "media_similar",
        GROUP,
        "以图搜图：给相册内相对路径或 data URL，返回相似图片候选 {path,name,score}。",
        schema(
            {
                "image": {"type": "string", "description": "相册内相对路径或 data URL"},
                "top": {"type": "integer", "description": "返回条数"},
                "dir": {"type": "string", "description": "图库目录（绝对路径；缺省用相册配置）"},
            },
            ["image"],
        ),
        _similar,
    )
    registry.register(
        "media_stats",
        GROUP,
        "读取相册状态：目录、是否存在、图片总数（缺省用相册配置）。",
        schema({"dir": {"type": "string", "description": "图库目录（绝对路径；缺省用相册配置）"}}),
        _status,
    )
    registry.register(
        "media_alias",
        GROUP,
        "给图库图片绑定自定义叫法（别名）：以后用这些词搜索优先命中该图。主人说「以后这张叫XX」、或你觉得某张图该被记住时就绑。path 用 media_search 返回的相册内相对路径；aliases 传空数组可清除。",
        schema(
            {
                "path": {"type": "string", "description": "相册内相对路径（media_search 返回的 path）"},
                "aliases": {"type": "array", "items": {"type": "string"}, "description": "别名列表（如 [\"列队登场\", \"华丽登场\"]）"},
                "dir": {"type": "string", "description": "图库目录（绝对路径；缺省用相册配置）"},
            },
            ["path", "aliases"],
        ),
        _alias,
    )
    registry.register(
        "media_save",
        GROUP,
        "把一张本地图片存入图库（主人发的图想存起来用它，不要手动拷文件）：内容已在库时不重复保存——直接返回原图路径并把名字记为它的别名（库里永远只有一份本地实例）。返回 {existed, path, aliases, jobId?}；path 是相册内相对路径，发图时拼相册根用；新图会自动开始索引（jobId 可查进度）。",
        schema(
            {
                "src": {"type": "string", "description": "本地图片文件绝对路径（如看收到的媒体得到的本地缓存路径）"},
                "name": {"type": "string", "description": "可选：存图文件名（去扩展名也行，自动补）；缺省按内容哈希命名"},
                "aliases": {"type": "array", "items": {"type": "string"}, "description": "可选：给这张图记的别名（如 [\"列队登场\"]）"},
                "dir": {"type": "string", "description": "图库目录（绝对路径；缺省用相册配置）"},
            },
            ["src"],
        ),
        _save,
    )
    registry.register(
        "media_index",
        GROUP,
        "重建图库索引（含智能分类打 tag）：传入任意目录即可索引，索引保存在目录内 .ghc-index；返回 jobId，用 media_jobs 查进度。",
        schema({"dir": {"type": "string", "description": "图库目录（绝对路径；缺省用相册配置）"}}),
        _index,
    )
    registry.register(
        "media_jobs",
        GROUP,
        "查询图库索引作业进度：state / progress {done,total}。",
        schema({"id": {"type": "string", "description": "media_index 返回的 jobId"}}, ["id"], with_fish=False),
        _jobs,
    )
