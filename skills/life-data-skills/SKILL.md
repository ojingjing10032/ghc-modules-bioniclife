---
name: life-data-skills
description: "鱼自己的技能库：skills 的 index 与 s-*.json，记录步骤、工具、证据、版本和状态。"
---
# life-data-skills

`life-data` 的技能库领域 skill。它是**鱼自己沉淀的技能**，不是 DSH 的 skill catalog。

## 什么时候用

- 把一次验证过的做法沉淀成技能。
- 查已有技能、步骤、工具、证据和版本。
- 退役/替换过时技能。
- 需要按主题找“以前怎么做过”。

## 数据位置

```text
skills/
├─ index.json       # 至少含 {"version":1,"ids":[...]}（可带 updatedAt 等扩展字段）
└─ <id>.json        # 单个技能
```

技能卡片字段：

```text
id, title, kind, steps, tools, evidence,
sourceRefs, verifiedAt, version, status, history, updatedAt
```

`kind`：

- `procedure`：步骤型做法
- `tool-usage`：工具用法
- `judgment`：判断/取舍

## 写入规则

- 技能必须有 `title`、`steps`、`evidence`；没有验证证据不要入库。
- 不要写“固定话术/只回什么/下次要”这种行为脚本；这里存procedure，不存回复模板。
- 新建或更新后，必须同时维护 `index.json` 的 id 列表。
- 旧版本保留在 `history`，不要覆盖丢失。
- `status=retired` 表示退役；不要物理删除，除非主人明确要求。

## 接口/代码

- 文件库：`skills/index.json` + 单技能 `<id>.json`，由云端 `GhcSkillStore` 读取；本地同步副本可直接用文件工具维护。
- HTTP 管理入口（云端实例，`/api/*`）：
  - `GET /api/skills`：列出 active 技能
  - `GET /api/skills/item?id=<id>`：读取单条技能
  - `POST /api/skills/retire`（body `{id}`）：标记退役并记入 `history`

## 与其他 skill 的边界

- `life-data`：云端服务、dataRoot、world/read、events。
- `life-data-bonds`：人物/群/房间记忆。
- `memory/`：自由记忆，不是技能库。
