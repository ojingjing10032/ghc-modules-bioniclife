---
name: life-data-bonds
description: "关系卡与房间记忆：bonds 卡目录、稳定身份、目录规范、别名/旧身份、合并迁移与房间记忆。"
---
# life-data-bonds

`life-data` 的领域 skill。它不启动新服务；数据仍由云端一体服务和 `skills/life-data` 管理。

公共的 `dataRoot`、`/v1/world/read`、`/v1/events` 在 `life-data` core；本 skill 只管关系卡和人物/群记忆。

## 什么时候用

- 查一个人或一个群的关系卡、别名、旧身份、群成员。
- 读/写人物记忆、群记忆、房间记忆。
- 合并误分类或重复卡，迁移旧目录/旧 id。
- 需要按人/群查最近聊过什么，再决定怎么记、怎么回。
- 按约定/关键词找卡片或记忆正文：可以用 `memory_search` 全文搜 `bonds/` 与 `memory/`（也可以自己搜文件/读文件），拿到路径再读命中文件。

## 数据位置

- `bonds/<dir>/card.json`：关系卡身份。
- 卡目录就是人物/房间记忆仓库；`记忆.md` 只是可选索引，不是唯一正文。
- 卡目录里可以放 md/txt/json/图片/子目录，按自己的习惯分类，文件名推荐带日期；重复也保留，不进任何回收目录。
- `memory/`：个人自由记忆。
- `skills/`：技能库，不属于关系卡正文。

## 卡结构

`card.json` 常见字段：

- `id`、`kind`、`role`、`displayName`
- `aliases`、`legacyIds`、`identities`、`legacyIdentities`
- `members`（群卡）
- `relation`、`visibility`、`status`
- `schemaVersion`、`createdAt`、`updatedAt`

卡里只放静态资料：`identities` 只记录 `platform/id/displayName/firstSeen`，不记录 `lastSeen` 等活跃时间；`updatedAt` 仅资料变化时更新（新卡等于 `createdAt`），无变化不写盘。

身份规则：

- 关系卡按身份建档：一个 `<platform>_<rawId>` 一张卡；目录名就是身份，不带类型后缀；`owner` / `self` 是协议目录（主人卡、自己卡）。
- 普通身份卡的 `id` 为 `<platform>:<rawId>`（`owner` / `self` 协议卡按各自 `id`）；身份列表 `identities` 记录 `platform / id / displayName / firstSeen`；昵称只放 `displayName` / `aliases`，不参与匹配。
- 主人由 `role=owner` 协议标记表示（事件带 `[owner]` 时写入），不是第三种卡。
- `kind` 直接保存事件里的 `actor_kind`（说话人卡）或 `room_kind`（房间卡）原文，`visibility.scope` 记房间描述/协议值，只作展示；历史卡上的 `person`/`group` 等文字不参与身份匹配、建卡判断或筛选（身份只看 `platform + id`）。
- 旧身份/旧卡 id/旧目录保留在 `legacyIdentities`/`legacyIds`/`legacyDirs`；昵称历史保留在 `aliases`。
- `memory-people.md` 是人物辅助记忆，不是房间记忆的唯一正文；结构模板在 `memory-people.md`。
- 实际记忆文件仍在数据根 `bonds/<dir>/` 下，不放进插件源码。

## 读写规则

- 关系卡由云端服务根据世界事件自动 upsert；不要手工造 `id`、改 `kind`、改稳定前缀。
- 手工补记忆写到卡目录即可；不要为了让鱼记住而改 `card.json` 的身份字段。
- 新会话先看卡目录、`记忆.md` 和最近一周回忆；需要可读一个月/全量/搜索，读多少自己判断。
- 涉及人、承诺、资源必须先查卡目录，查无才说不记得。
- 合并和迁移前先停写、整树备份；旧目录归档，不删除。
- 读上下文先走 core 的 `GET /v1/world/read`，用 `channelId` + `actorId`；私聊内容只当背景，不搬进群；任务归发起它的房间，别处的催办/承诺不接。

## 接口

- `GET /v1/people`：列出人物卡。
- `GET /v1/people/<id>`：人物卡和个人档案；`id` 用稳定 id 或卡 id。
- 关系卡没有手工写入 API；更新由云端一体服务从事件驱动，记忆正文写卡目录。

## 与其他 skill 的边界

- `life-data`：数据根、云端服务、world/read、events、公共边界。
- `life-data-chronicle`：事件字段、时间线。
- 媒体与房间状态不在本 skill：图库见 `life-data-media-search`，房间见 `life-data-rooms`。
