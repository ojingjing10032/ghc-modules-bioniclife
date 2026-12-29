---
name: life-antiba
description: "发送前口癖/八股自检：先看发送工具说明；已注明内置口癖/八股拦截的发送工具直接调用，被拦返回 antiba_blocked 后再改写或带 force 重发，不要预调 antiba_check；未内置拦截的发送工具才在发送前调一次 antiba_check。"
---
# life-antiba

发送前自检（防口癖/八股）。匹配引擎在公共核心 `core/antiba.py`，规则按鱼存在 `config/antiba.json`；本 skill 只讲调用时机，不复制规则。

## 先看发送工具说明

- **发送工具说明已注明“内置口癖/八股拦截”（或命中会返回 `antiba_blocked`）→ 直接调用发送工具，不要先调 `antiba_check`。**
  - 正常消息一次发送完成。
  - 被拦时按返回的 `message` 里的命中片段改写，再调同一个发送工具重发。
  - 确属正常词义、引用或角色设定：直接给同一个发送工具带 `force: true`、`force_reason: "理由"` 重发。
  - 不要预检、不要用 `antiba_check` 反复试写或比较措辞。
- **发送工具说明没有注明内置拦截 → 发送前调用一次 `antiba_check`，通过后再调发送工具。**
  - 返回 `allow:false` 时按命中片段改写后再发；确属正常词义/引用直接发（原发送工具支持 `force`/`force_reason` 就一并带上），不再重复自查。
- 纯图片/语音/文件没有文字时跳过；带 caption/正文时必须把文字一起检查。
- 检查是内部动作，不在群里说“我查了/被拦了”。

## 怎么调 antiba_check（仅未内置拦截时）

- 工具：`antiba_check`（MCP 服务 `ghc_antiba`；宿主里通常显示为 `mcp__ghc_antiba__antiba_check`）。
- 多鱼接入或拿不准时传 `fish_id`（会话开头 `【当前鱼】` 的编号）；单鱼可省。
- 把本次要发的全部文字放一次调用里：

```json
{
  "fish_id": "当前鱼编号（多鱼必填）",
  "tool": "即将调用的发送工具名",
  "texts": [
    { "field": "text", "text": "要发出去的完整正文" }
  ],
  "force": false
}
```

- `texts` 每项可为字符串，或 `{field,text}`；单条文字也可用 `text` 字段快捷传；多个字段（正文/标题/配文等）一次传齐。

## 返回怎么处理（仅未内置拦截的发送工具）

- `{"ok":true,"allow":true}` → 调用原发送工具。
- `{"ok":true,"allow":false,"message":"……","hits":[...]}` → `message` 列出了命中的规则词/原文片段：
  - 按命中片段改写后再发；
  - 确属正常词义、引用或角色设定：直接发（需要留痕时带 `force:true`、`force_reason:"理由"` 查一次再发）；不拿它反复试写或比较措辞。
- 工具报错/不可用（没接入、没传 `fish_id`、服务异常）：**fail-open**，不要把聊天卡住；能修正参数就重试一次，否则直接走原发送工具。
- 一次发送只查一次，合并所有字段；已内置拦截的发送工具不要再调本工具。
