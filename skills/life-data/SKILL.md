---
name: life-data
description: "人生数据核心：world/read 合并视图、事件入口、时间线走云端；关系卡/人物/规则读取直接读本地同步目录；房间见 life-data-rooms。"
---
# life-data

人生数据核心：world / bonds / media / runtime。规则、羁绊、形象、记忆这些**文件类**数据直接读写本地同步目录；编年史、房间、事件这类**大脑态**走云端人生服务（GhcBionicPerson 实例）。房间状态和调度由 `life-data-rooms` 负责。

## 什么时候用

- 需要确认云端人生服务状态（health / 端口 / dataRoot），或写入/读取世界事件。
- 需要读 `/v1/world/read` 合并视图、`/v1/life/today`，或写入 `/v1/events`。
- 需要世界事件、时间线、关系卡、媒体这些数据面。
- 关系卡/人物记忆加载 `life-data-bonds`；世界事件格式/时间线加载 `life-data-chronicle`。
- 聊天媒体加载 `life-data-chat-media`；形象库/自画像加载 `life-data-appearance`；跨库找图加载 `life-data-media-search`。
- 需要生成/管理图片（形象能力在 `life-data-appearance`，不在本服务）。

## 目录

- 世界事件契约以 `GhcWorldEvent.h`（`GhcBionicServer-QT/GhcBionicPerson/Common/`）为准；person.json 已退役（身份以规则文件与羁绊卡为准）。
- `bonds/`：关系卡；具体规则见 `life-data-bonds`。
- `skills/`：技能库；具体规则见 `life-data-skills`。
- `chronicle/`：世界事件（容量滚动 SQLite 段，默认 2×100MB）；格式/时间线见 `life-data-chronicle`。
- 房间状态归 `life-data-rooms`（状态 `rooms/state`；游标 `rooms/state/cursor`）。
- `appearance/`：形象库（平铺定稿图）；相册在本地文件夹（路径见每轮 prompt 的【相册】行），规则见 `life-data-chat-media`。
- `rules/`：人格规则（AGENTS.md 的 @ 行是启停开关）。
- `memory/`：鱼的自由记忆（她自己读写）。
- 管理 API 在云端实例的 `/api/*`（云端面板用）；本机配置面板是统一 HTML 管理页（默认 `http://127.0.0.1:6196/ui`，DSH 设置「生命服务」内嵌；同源接口 `/api/ghc-life-admin`：云端接入 / 模型档位 / 房间档位 / 资源路径）。

## 领域 skill

- `life-data-bonds`：关系卡、person/bonds、稳定 ID、目录规范、别名/旧身份、合并迁移、房间记忆。
- `life-data-chronicle`：world 事件字段、附件、`/v1/world/event`、timeline、audit。
- `life-data-chat-media`：发图与存图：从相册找图、发给谁、什么不能发（相册是本机身体文件夹）。
- `life-data-skills`：鱼自己的技能库。
- `life-data-rooms`：会话房间状态、唤醒、消费调度和动作/大脑端口。
- `life-data-appearance`：形象库/设计图/自画像。
- `life-data-media-search`：跨 appearance/chat-media 的检索。

## 构建与运行

GhcBionicPerson 是 C++/Qt6 一体服务（源码 `GhcBionicServer-QT/GhcBionicPerson/`），云端由总控 systemd 托管、本机由身体反代访问：

```bash
# 构建：vcvars64 + qmake + jom（产物在 build/<套件>-Release/Install/GhcBionicPerson_v<版本>.exe）
qmake ../../GhcBionicPerson.pro -spec win32-msvc CONFIG+=release
jom -j99

# 起服务
GhcBionicPerson_v<版本>.exe --config <插件配置目录>/bionic-life.json
```

## 接口（HTTP；MCP 工具已接线）

MCP 工具（`world_read` / `life_today` / `bonds_*` / `people_*` / `person_files` / `person_rule` 等）已由插件接线，工具优先；工具没覆盖或失败时，再用 run_code / HTTP 调。`media_*` 由插件内置的图库引擎框架提供（本机 7301 纯 Python，默认不含模型；模型就绪时可用，工具恒常 7 个，调用时才懒探活/拉起，未就绪返回 `MEDIA_ENGINE_NOT_DEPLOYED`）：就绪时直接可用，不可用时跳过即可，不影响人生数据；本插件的 `ghc_life` 不包含媒体工具。注意：文件域的读工具（bonds/people/person）直接读本地目录，不经网络。

- `GET /health`
- `POST /v1/events`（生产者入站事件；平铺 WorldEvent 字段，target 三列由器官填好；无事件 id、无身体列，服务端只补 seq）
- `GET /v1/world/read?channelId=...&actorId=...&limit=40&days=3[&since=...][&pre=2]`
- `/v1/world/event`、`/v1/timeline/*`：细节见 `life-data-chronicle`。

### /v1/world/read 合并视图

- `channelId` 用标准通道 id（`<platform>:<room>`，如 `local:主人`），不要用裸房间号；裸号会读不到。
- `actorId` 是当前消息的 `actor_id`。带上它时返回：当前房间全部事件 ∪ 这个人在任何房间的事件，按时间合并、去重。
- 每个房间的 `readSince` 由 `life-data-rooms` 保存；调用本接口时把 `since` 传进来，这个时间之后算本房间未读。
- `events` 每条就是事件本身：`date`+`line` 是定位（年月日 + 当天序号，line 即 seq）；其余字段原样——`at, origin_organ, origin_platform, organ_key, event_type, room_id/kind/name, actor_*, target_*, text, attachments, data`。云端不解释任何字段。
- `room_kind`/`actor_kind`/`target_kind` 是自由描述文本；只有 4 个约定标记：`[owner] 主人`、`[self] 我自己`、`[system] 系统`、`[bot] 机器人`（可作前缀）；其余（群聊/私聊/本机/群主/管理员/群成员/某人/一条消息/整个群 等）只是描述，不参与判断。
- 云端唤醒规则（硬规则，只看协议标记与配置）：`actor_kind` 含 `[self]` 或 `[system]` 不唤醒；每房间从「主人 / 艾特 / 唤醒词 / 概率 / 其他消息」多选规则判定：主人（含 `[owner]`）、艾特（`target_kind` 含 `[self]` 冲我来，或 `target_id == room_id` 即 @全体）、唤醒词（命中全局唤醒词，扫 text + data/attachments 字符串值）、概率（未命中其他项时按房间概率随机命中）、其他消息（任意消息都唤醒）；话题热度只在勾选至少一个非主人项时生效，全部不选不自动唤醒；`data` 不参与语义判断。
- 自动读取 40 条（本房间 30 / 此人别处 10），不补位；未展示条数看 `roomUnread/otherUnread` 与 `roomShown/otherShown`。`pre=N` 返回当前房间 since 之前的 N 条前情。
- 旧 `line`/`next` **游标参数**已退役；不要再传 `date/line/sinceDate`。新的 `since` 是房间 `readSince` 时间标志。
- 跨房间/私聊内容只当背景，任务归发起它的房间；别处的任务/催办/承诺不接、不派活、不代发，回话只发当前 `channelId`；私聊原话不要搬进群。当前房间明确转派才接。
- 房间状态由 `life-data-rooms` 持有，不混在世界事件日志里。
- `GET /v1/life/today`
- `/v1/sessions`、`/v1/channels`、`/v1/wake`：房间 API，由 `life-data-rooms` 域提供（已并入一体服务同端口）。
- `/v1/people`、`/v1/people/<id>`：细节见 `life-data-bonds`。
- 六驱力/情绪/日程/期望/口味接口已移除。

### 数据文件直读边界（2026-12-12 云身体形态）

- 会话工作目录（cwd）是你的鱼数据根（`data/<鱼编号>`，云端同步副本）。可读可写的本地目录：`rules/`、`AGENTS.md`、`bonds/`、`memory/`、`skills/`、`appearance/`。
- **读**：`bonds_list` / `bonds_get` / `people_list` / `people_get` / `person_files` / `person_rule` 直接读本地文件，离线可用；不要再去调云端面板接口。
- **写**：不需要任何工具——直接用你自己的编辑工具改上述目录里的文件；图片字节直接放进 `appearance/`。改完就是结果，不需要做任何同步操作。
- 本地没有、也不要去找：`chronicle/`、`rooms/`、`config/`、`runtime/`、`logs/`（`config/` 是插件本机配置目录，不是给鱼写人生数据用的）。查编年史、时间线、房间、唤醒一律用云端工具（`chronicle_search` / `world_read` / `life_today` / rooms 工具）；写事件只走 `/v1/events`（多鱼按 `/f/<fishUuid>/v1/events` 或由当前器官/工具处理）。
- 目录里若出现 `.sync-conflict-*` 副本：说明云端与本地同时改了同一文件，合并两份内容后删掉副本即可。
- 关系卡规则看 `life-data-bonds`；事件字段/时间线看 `life-data-chronicle`；媒体看 `life-data-chat-media`。

## 规则与 skill 的分工

- 自我/身体/会话/房间的定义和跨房间硬边界在 `GhcPersonaCore.md`；唤醒后的判断、沉默、发送习惯在 `GhcPersonaHabit.md`。
- 本 skill 只描述数据面：`/v1/world/read` 的字段、事件/附件/媒体路径和读写接口。
- 平台/器官的唤醒 marker、对外发送工具和媒体标记由当前安装的器官说明，不在本 skill 里重复；平台名与工具名按器官给出的原值使用，本插件不绑定具体平台。
- 唤醒只应带动态状态（当前房间、未读数、时间、唤醒人、key、是否点名）；固定规则由 Core/Habit 在会话建立时加载，不在每条唤醒里重复。

## 规则

- 一条鱼一套独立数据/配置/同步；一个身体可同时接入多条鱼，本地 MCP 进程共享但每次调用用 `fish_id`（多鱼必填）选当前鱼。
- 世界日志是唯一历史源；每轮不注入上下文，鱼自己读。
- 数据根顶层（云端布局；本地同步副本只有文件类目录）：`rules / appearance / bonds / memory / skills`，以及本机独有 `config/ / work/ / media/ / chronicle-media/ / state/`（默认在鱼根下，位置见 prompt 的【工作目录】【相册】【编年史附件】行，可在生命服务页配置）。
- 不改 self 的 Self/Core/Structure；软规则和成长归鱼自己。
- 不对接生产者的摘要/预判；只存事实、唤醒、读队列。