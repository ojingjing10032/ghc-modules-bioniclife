---
name: life-data-chronicle
description: "世界日志与时间线：事件字段、附件、world/event、timeline、audit；world/read 合并视图仍在 life-data core。"
---
# life-data-chronicle

`life-data` 的领域 skill。它不启动新服务；世界日志由云端一体服务（GhcBionicPerson）写入和读取。

**注意**：`GET /v1/world/read` 的合并视图、自动读取、`pre/since` 属于 `life-data` core；本 skill 只负责事件本体、单事件查询和时间线。行文本由身体插件渲染，服务端只给结构化字段。

## 什么时候用

- 需要看世界日志某一天发生了什么。
- 需要按关键词搜时间线、列有记录的日期。
- 需要按渠道消息 id 找回单条事件。
- 需要解析事件字段、附件种类、来源（origin）、房间（room）、说话人（actor）、对象（target）。

## 数据位置

- `chronicle/seg-NNNNNN.sqlite`：世界事件本体（容量滚动 SQLite 段，默认 2×100MB，最多 2 段，满段自动淘汰最旧段；`month` 仅按事件时间过滤，没有按月目录）；**不要直接写**。
- 附件媒体不在存档树：适配层归档到该鱼的媒体根（`data/<fishUuid>/config/chronicle-media.json` 的 `path`，默认 `data/<fishUuid>/chronicle-media`），文件直接平铺在根下（不按月份建子目录），事件里只存文件名；自动读取会渲染本地绝对路径，需要时也可用 `chronicle_media` 工具换本地路径（多鱼传 `fish_id`），找不到就是没有。
- 房间状态与唤醒统计归 `life-data-rooms`；本 skill 不写房间状态。


## 事件契约

`WorldEvent` 18 列平铺 snake，与 SQL 列同名（结构锚点：`Docs/02-设计/2026-12-08-编年史存储表-结构锚点.html`）：

```text
seq             全局序号（服务端补；跨段递增；定位 = date + line 或 seq）
at              时间戳 YYYY-MM-DDTHH:MM:SS.SSS
origin_organ    来源器官（字符串，由器官原样给出）
origin_platform 来源平台（字符串，由器官原样给出）
organ_key       器官消息编号（云端不去重，重复投递原样入列）
event_type      事件类型（开放值域；由器官给中文本意，历史数据可能是旧英文值）
room_id/room_kind/room_name    房间三列；room_kind 是自然语言描述（只展示，不参与判断）
actor_id/actor_kind/actor_name 说话人；actor_kind 是自由描述，只有 [owner] 主人 / [self] 我自己 / [system] 系统 / [bot] 机器人 是约定标记，其余文字只是描述
target_id/target_kind/target_name 动作对象；target_kind 是自由描述，[self] 我自己 / [owner] 主人 是约定标记，其余文字只是描述
text            正文
attachments     附件数组（JSON）
data            附加信息（JSON，器官语义原文；云端不解析，仅关键词扫描）
```

必填：`organ_key`、`event_type`、`origin_organ`、`origin_platform`、`actor_id`、`room_id`。单条事件最大 256 KiB。

## 接口

- `GET /v1/world/event?key=<organ_key>[&channelId=...][&days=30]`：按器官消息编号找回单条事件。
- `GET /v1/timeline/dates`：列出有记录的日期。
- `POST /v1/timeline/search` / `POST /api/chronicle/search`：body `{query?, terms?, actor_id?, room_id?, event_type?, origin_platform?, target_id?, organ_key?, date_from?, date_to?, limit?}`；`query` 可按空格/逗号拆多个关键词（同时出现优先，找不到退回任一），匹配正文、data、说话人/房间/对象名字与 ID；可按 `actor_id` 跨房查某人、按 `room_id`/日期过滤。
- MCP 工具 `chronicle_search` 直接封装上述搜索；每轮宿主还会把自动认人/旧事候选放在 `【自动回想·仅参考】` 里。
- `GET /v1/timeline/<date>?from=1&limit=200`：按日期切页。
- `GET /v1/life/today?limit=50`：今天的概览。

需要“当前房间 + 这个人别处 + 私聊”的合并视图时，不要在本 skill 里拼；先调 core：

```text
GET /v1/world/read?channelId=...&actorId=...&limit=40&days=3[&since=...][&pre=2]
```

## 读取规则

- 世界日志是唯一历史源；不依赖生产者摘要/预判。
- 结构化处理直接用 18 列原样字段；行文本由身体插件渲染，服务端不提供整行文本。
- 附件名相对该鱼媒体根（事件里只存文件名）；图片/语音/文件/视频都看 `attachments`。
- 图片识别结果（OCR/tags）由人生插件 7300 入站层统一追加：保留在 `attachments[].identify`，并追加到 `data.identify`（数组，按图对应 `{media, ocr?, tags?}`，空字段省略；图片身份 `labels` 暂不上传）；器官只需把图片归档到该鱼编年史媒体根并在 `attachments` 给文件名。云端关键词唤醒会扫 `text`、`data`、`attachments` 里的字符串值。
- 引用消息：`target_*` 指向被引用的人/自己/群；被引用内容在 `data.reply`（`at` 时间 + 桥接层已渲染的 `text`），`data.reply_to` 是被引用消息编号（可用它去本批事件或 `/v1/world/event?key=<编号>` 查原事件）。`target_kind` 为「一条消息」只用于撤回/精华这类真正以消息为对象的 notice。
- 房间状态/唤醒统计归 `life-data-rooms`；不要把房间状态当世界事件。
- 跨房间/私聊内容只当背景，任务归发起它的房间；别处的任务/催办/承诺不接、不派活、不代发，回话只发当前 `channelId`；私聊原话不要搬进群。当前房间明确转派才接。

## 写入规则

- **不要直接写 `chronicle/seg-*.sqlite`**。
- 入站事件统一走 core 的 `POST /v1/events`（多鱼用 `/f/<fishUuid>/v1/events`，单鱼可省略前缀）；鱼自己发出的消息由当前器官回放进入同一管道（对鱼不唤醒、可正常回读；是否回放由器官决定），`/v1/self` 已退役。
- 鱼发言与媒体归档全自动；正常不需要鱼或任何组件手动补写。
- 只存事实、唤醒、读队列；不写摘要/预判。

## 与其他 skill 的边界

- `life-data`：数据根、云端服务、world/read、events、公共边界。
- `life-data-bonds`：关系卡、人物/群记忆、房间记忆。
- 媒体库、形象仍由 `life-data` / `life-data-appearance` 管。
