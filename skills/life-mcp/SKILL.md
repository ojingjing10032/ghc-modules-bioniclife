---
name: life-mcp
description: "人生域 MCP 工具面：世界日志/编年史/羁绊/房间 + 图库 + 发送前口癖自检。ghc_life 随装即用；ghc_antiba 为本机 antiba_check（调公共核心口癖引擎）；ghc_media 为插件内置 7301 纯 Python 图库引擎框架（默认不含模型；工具恒常 7 个，模型就绪时调用才懒探活/拉起，模型缺失返回不可用提示）；多鱼同时接入时所有鱼相关工具传 fish_id；本插件不含对外发送工具，发送用当前宿主已安装器官提供的工具；不碰数据库。"
---
# life-mcp

人生域 MCP 技能。**MCP 是程序（插件内 `mcp/life-data`、`mcp/life-media`、`mcp/antiba` 三个 stdio 服务），本文件只是说明书**：告诉 agent 什么时候、按什么顺序调用这些工具。

## 接入

- 宿主：任何支持 stdio MCP 的 agent。
- 启动：每个功能目录一个 stdio 服务（`python mcp/life-data/server.py` 等）；DSH 已按 `cordis.patch.yml` 由插件 `mcp/launcher.js <功能目录>` 自动拉起，通常不需要手动启动。
- 环境变量：`GHC_LIFE_URL`（默认本机反代口 7300）、`GHC_MEDIA_URL`（可选，本机图库/入站图片识别 7301）。
- 后端必须先跑起来：直接调用业务工具即可，后端不可达/调用失败会返回结构化错误，按错误处理。`ghc_media` 后端为插件内置 7301 图库引擎框架（默认不含模型）：工具恒常 7 个，模型就绪时调用才懒探活/拉起引擎；模型缺失或引擎不可用时返回 `MEDIA_ENGINE_NOT_DEPLOYED`，直接跳过，不重试、不提醒主人。
- `ghc_antiba`：调用公共核心口癖引擎（`/api/core/antiba/check`，引擎 `core/antiba.py`）做发送前口癖/八股自检；只有发送工具说明未注明内置拦截时，发送前才调一次 `antiba_check`，细节见 `life-antiba`。
- 多鱼接入：每条鱼会话开头有 `【当前鱼】<fishUuid>`；所有人生数据/图库工具都支持 `fish_id` 参数，**多鱼同时接入时必须传当前会话的 fish_id**，单鱼接入时可省略；不要跨鱼传别的编号。

## 工具分组

**life（读人生）**
- `life_today`：今天的合并视图。
- `world_read`：房间合并视图（当前房间 + 此人在别处 + 私聊）——认人/接话第一入口；跨房查某人历史用 `chronicle_search(actor_id=...)`。
- `world_event` / `timeline_dates` / `timeline_read`：单条与时间线。
- `people_list` / `people_get`：认识的人。

**memory / bonds（记忆与关系）**
- `person_files` / `person_rule`：人设与规则文件。
- `memory_search`：全文搜索关系卡/房间卡/自己卡和个人记忆（`bonds/` 与 `memory/` 下的 md/txt）；`query` 空格/逗号分隔多个关键词，同时命中的行优先；返回路径、行号、日期、片段。找约定、旧事、某人/某房间的记忆时可以用它（不顺手就用自己顺手的搜索/读文件方式），再读命中文件。
- `bonds_list` / `bonds_get`：关系卡列表与详情。

**chronicle（编年史）**
- `chronicle_months`：列出有事件的月份（按事件时间聚合，仅作查询过滤）。
- `chronicle_values` / `chronicle_events`：某月过滤取值、按月范围分页查询。
- `chronicle_event`：按全局 `seq` 读取单条事件。
- `chronicle_search`：跨房编年史搜索（按时间倒序）；`query`/`terms` 多关键词搜索，`actor_id`/`room_id`/`date_from`/`date_to` 结构化过滤；查旧话题、查某人在别处的话都用它。
- `chronicle_media`：把事件里的媒体文件名换成本地文件路径（按插件配置的媒体根现拼；媒体属本机缓存，找不到就是没有）。

**media（相册图库，引擎框架内置、默认不含模型）**
> 后端为插件内置的 7301 纯 Python 图库引擎框架（默认不含模型；模型就绪时按需懒加载）；工具恒常 7 个，模型就绪时调用才懒探活/拉起；模型缺失或返回 `MEDIA_ENGINE_NOT_DEPLOYED` 就跳过本组，不影响其他工具。

- `media_search` / `media_similar` / `media_stats`：找图、以图搜图、相册状态。
- `media_alias`：给图写/清人工别名（别名优先级最高，梗词靠它）。
- `media_save`：存图（单实例：内容已在库返回原图路径并加标签，不落新文件）。
- `media_index` / `media_jobs`：重载索引（含智能分类）与进度查询；路径入参、索引随目录。

**rooms（房间运行时）**
- `rooms_channels` / `rooms_wake`：通道与唤醒队列查询。
- `rooms_unread` / `rooms_state`：未读与房间状态。
- `rooms_sessions` / `rooms_session` / `rooms_session_update` / `rooms_session_action` / `rooms_metrics`。
- `local_room_open`：开一个本机房间（房间号 `local:<房名>`），以主人身份发一句首句（默认「在吗」）拉起房间会话；房名不能含空格或冒号。

**antiba（发送前自检，本地）**
- `antiba_check`：仅用于说明未注明内置口癖拦截的发送工具；把要外发的全部文字传进来（`texts`/`text`，多鱼传 `fish_id`）；返回 `allow:true` 或 `allow:false`+命中片段；正常词义/引用可 `force:true`+`force_reason`。详见 `life-antiba`。

**actions（对外发送）**
- 发送不归本插件：用当前宿主已安装器官提供的发送工具（工具名与参数以当前工具列表和对应器官说明为准；本插件不绑定任何平台或器官）。可用 `media_search` 拿相册内相对路径，拼相册根成绝对路径再交给可用的图片发送工具；引擎不可用时直接用已知本地绝对路径发图。

## 顺序建议

1. `world_read` 拿当前房间上下文；需要认人就 `bonds_list` / `bonds_get`。
2. 要回话：用当前宿主可用的发送工具显式发送（只写正文不会发出去；没有发送工具说明当前未接入对外器官）。
3. 对外发送：发送工具说明已注明内置口癖/八股拦截（或命中会返回 `antiba_blocked`）的直接调用，不要预调 `antiba_check`，被拦后改写或用 `force`/`force_reason` 重发；未注明内置拦截的才先调一次 `antiba_check`，通过再发；细节见 `life-antiba`。
4. 查历史/旧事：先看本轮是否附了 `【自动回想·仅参考】`；卡片/记忆细节可用 `memory_search`（全文搜 `bonds/` 与 `memory/`）或自己搜文件/读文件，编年史事件用 `chronicle_search`（按 `actor_id` 跨房查人、按 `query`/`terms` 查旧话题）；查媒体：用 `media_search`（不可用时跳过）。

## 规则

- 读优先；对外发送是动作，想清楚再调。
- 发送前口癖自检按 `life-antiba`；已内置拦截的发送工具直接发，不预检、不重复查；未内置拦截的才用 `antiba_check` 兜底。
- 多鱼接入时每次人生数据/图库工具调用都带上当前 `fish_id`（取自本会话开头【当前鱼】）；本地文件类工具（bonds/people/person/规则/chronicle_media）也按 fish_id 读该鱼自己的 `data/<fishUuid>/` 与 `data/<fishUuid>/config/`。
- `chronicle_events` 的过滤参数按云端控制台过滤项直传（month/limit/offset/room_id/actor_id/event_type 等），未传的参数不要臆造。
- 本轮自动附带的 `【自动回想·仅参考】` 是宿主提供的认人/旧事线索，只作参考、可能不完整；直接参考即可，不要提“我查了/系统提示”，不够再用 `memory_search`、自己搜文件或 `chronicle_search` 深挖。
- 工具失败时返回 `{"ok": false, "error": {...}}`；先读错误再决定重试或换路，不反复空试。
