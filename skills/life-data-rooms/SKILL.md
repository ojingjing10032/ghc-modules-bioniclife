---
name: life-data-rooms
description: "会话房间与消费调度：唤醒、批处理、大脑端口；渠道实现留在适配层。"
---
# life-data-rooms

会话房间领域 skill：房间的消费循环、批量、唤醒和调度。它不存世界事件，不执行 DSH 会话，也不实现渠道 wire。

## 当前阶段

房间运行时是云端一体服务（GhcBionicPerson，C++）里的 `LifeDataRooms` 模块，源码在 `<repo>/GhcBionicServer-QT/GhcBionicPerson/LifeDataRooms/`，与数据面同进程（单端口，单分派/单鉴权）。

- 模块文件：`GhcRoomStore`（房间状态与调度：IngestEvent/唤醒阀门/游标/唤醒统计）、`GhcRoomActor`（房间消费循环：取批→结构化通知→问脑）、`GhcBrainClient`（大脑端口，HTTP bridge 6197）、`GhcRoomManager`（启动装配与定时对账）。
- 装配在 `main.cpp`：`LifeService.RoomNotifier = RoomStore.IngestEvent`（ingest 后进程内直调，不走 HTTP）。
- 模型档位只存房间 `modelRow`，映射由插件端 model-center.json 完成。
- 所有对外发送/撤回/戳由当前安装的器官执行；rooms 只调度，不发送消息。
- 鱼的发言由适配层发送成功后回放成「聊天消息」事件进同一入站管道；房间层对 self 不唤醒、只记热度，读取时照常可见。

## 什么时候用

- 需要排查一个房间的 wake 为什么没有被消费、为什么没有触发 turn。
- 需要调整房间的 look interval 或唤醒阀门。
- 需要确认房间状态/游标/唤醒统计文件的位置与格式。

## 它负责什么

- 房间状态：`rooms/state`（sessions、rooms、trash、cursor、stats）、wake、readSince、唤醒计数。
- 房间 API（云端一体服务单端口）：`/api/channels`、`/v1/world/read`（读侧）、`/v1/rooms/<id>/unread`、`/api/rooms/stats` 等。
- 开本机房间：人生数据 MCP `local_room_open`（房间号 `local:<房名>`，房名不能含空格或冒号）或统一管理页「开本机房间」；仍走同一套房间/唤醒链路。
- 按房间串行化一轮消费，获取当前事件。
- 调用大脑端口触发当前房间 turn；是否回复、怎么发由模型和渠道 adapter 决定。
- 维护消费游标；沉默不记账（鱼自己会选，非聊天插件同样走这条链）。

## 它不负责什么

- 世界事件存储、时间线、关系卡、媒体库：`life-data`。
- DSH 的 `sessionController`、workspace、模型目录、`agent/pre-step`：`adapters/dsh`。
- 具体平台协议与登录态：归对应器官插件（本插件不绑定平台）。
- 模型 provider 的实际调用：大脑端口（bridge 6197）。

## 房间语义

- 房间是会话边界，不是身份、身体或器官；一个聊天/私聊/内容通道对应一个房间。
- 房间 id 用 `<platform>:<room>`（如 `local:主人`，永不含身体/器官）；`room_kind` 是自然语言描述（如 `群聊`），`displayName` 只用于认人。
- 一个自我可以有多房间会话，但同一房间同一时刻只有一个活跃主会话/主脑，避免两个会话同时回复。
- 任务是房间属性：任务归发起它的房间；别处房间的内容只作背景，不接活、不派活、不代发。要换房间做，发起人在当前房间再说一次。
- 房间状态由 `GhcRoomStore` 持有：`rooms/state/sessions`、`rooms`、`cursor`、`trash`、`stats`，以及 `wake`、`readSince`。
- 唤醒规则按房间多选 `wakeRules`（owner/mention/keyword/probability/any；默认 owner+mention；全空不自动唤醒）；概率 `wakeProbability` 默认 10%，话题热度 `heatSeconds` 默认 300 秒（只勾主人不触发热度）；鱼自己的发言永不唤醒自己，但照常刷新热度锚点。
- 消费循环按房间串行：一个房间一个 actor，单飞、批量、游标都由房间层负责；看间隔与 debounce 在 `GhcRoomActor`。
- 当前是单进程单写者；多身体/多实例时的房间 active owner、租约和故障切换尚未实现，不要在文档里当成已有能力。
- 失败语义：bridge 在插件侧重试；房间层在取批时即推进游标，失败不把房间卡死，下一条再补。
- 规则分工：房间的自我/跨房间硬边界在 `rules/GhcPersonaCore.md`，唤醒后的操作习惯在 `rules/GhcPersonaHabit.md`；本 skill 只描述房间机制和 API。

## 运行

房间随云端一体服务一起启动（`GhcBionicPerson_v* --config <实例>/config/bionic-life.json`），没有独立进程；日志即服务标准输出（云端实例 `logs/`）。
