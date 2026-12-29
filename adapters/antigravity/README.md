# adapters/antigravity（Antigravity 宿主适配层）

遵循 `ghc-modules-bioniclife` 的「一套核心、多宿主适配」规范：不修改 `core/`、`mcp/`、`skills/` 和 `adapters/dsh/`，仅在 `adapters/antigravity/` 提供 Antigravity 宿主接入。多鱼同时在线；每条鱼独立数据根、配置与 Antigravity 会话订阅状态（`data/<鱼编号>/state/antigravity-bridge`）。

## 文件说明

- `env.js`：解析 `hostHome / moduleHome / logDir / 端口`，鱼上下文从公共核心 `/api/core/fish-context` 读取，按 workspace/cwd 或订阅表归属 Antigravity 会话。
- `host-client.js`：封装 Antigravity 原生会话原语（`ConversationService` + `agentapi` CLI + 可选 `agy` CLI 兜底）。
- `bridge.js`：基于 `core/room-bridge.js` 与 `core/turn-server.js` 实现 Antigravity 多鱼房间会话驱动（`/health`、`/turn`、`/spawn`、`/prune`、`/rebuild-channel`），通知/简报/房间操作统一调核心 HTTP。
- `index.js`：Sidecar / 守护进程入口，拉起公共核心服务（`core/server.py`，云接入 / Git 同步 / 管理 API / 统一 HTML UI / 未读回想）和 Antigravity `bridge.js`；不再持有云端运行时与维护调度。
- `hooks/`：
  - `session-start-hook.js`（`SessionStart`）：鱼工作区/鱼会话启动时通过核心生成并注入对应鱼的 `AGENTS.md` 与 `@rules/*.md`。
  - `auto-read-hook.js`（`PreInvocation`）：首轮把原始消息交给核心 `/api/core/read`，统一生成未读/回想/失败文案并注入。
  - `antiba-hook.js`（`PreToolUse`）：调公共核心口癖检查（`core/antiba.py`）在外发消息工具前拦截口癖。
- `cli.mjs`：命令行云端管理（`status` / `login` / `use` / `logout`）。
- `install.mjs`：生成并安装 Antigravity 插件到 `~/.gemini/config/plugins/ghc-bionic-life`。

## 安装

```bash
node adapters/antigravity/install.mjs
```

## 统一 UI 入口

启动 Antigravity sidecar 后，公共核心服务默认监听 `127.0.0.1:6196`，直接用浏览器打开：

```
http://127.0.0.1:6196/ui
```

首次使用在页面里登录云端控制台。Antigravity 没有自建页面，和 DSH/AstrBot 共用同一份 HTML 管理页；云端接入、Git 同步、管理 API 都由公共核心服务提供。

注意：Antigravity sidecar 与 DSH 插件使用同一份 `~/.dsh/ghc-modules-bioniclife` 数据与默认端口 7300/6197/6196，同一台电脑同一时间只应运行其中一个宿主；避免双进程写同一份鱼数据。
