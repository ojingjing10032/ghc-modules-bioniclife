# mcp/（agent 通用 MCP 接线）

与 `skills/` 平级：**不绑定任何宿主**。外层 `mcp/` 是类别，内层按**后端端口**分功能单元——一个 MCP 服务代理一个后端：

| 功能目录 | 后端 | 内容 |
|---|---|---|
| `life-data/` | 云端一体服务（本机反代 7300）+ `core/tools.py` 唯一工具注册表 | 人生数据/羁绊/编年史/记忆/房间 |
| `life-media/` | 插件内置的纯 Python 图库引擎框架（本机 7301，默认不含模型；模型就绪时按需懒加载） | 相册检索/以图搜图/索引（7 工具恒常暴露，不随引擎状态增删；模型就绪时调用才懒探活/拉起引擎，模型缺失返回 `MEDIA_ENGINE_NOT_DEPLOYED`） |
| `antiba/` | 公共核心 `/api/core/antiba/check`（引擎 `core/antiba.py`） | 发送前口癖/八股自检（`antiba_check`，1 工具） |

发送不归本插件：对外动作由当前宿主已安装器官提供的发送工具负责（工具名与参数以当前工具列表和器官说明为准）；本插件不绑定任何平台或器官。

## 文件

- `launcher.js`：stdio 启动器。用法 `node launcher.js <life-data|life-media|antiba>`；三个服务都通过 `GHC_PYTHON` → venv → `python` 拉起对应目录的 `server.py`（`antiba/server.py` 调公共核心 `/api/core/antiba/check`）；stdio 直通（强制 UTF-8）。
- `manifest.json`：宿主接入总清单（三个服务的 command/args 写法）。
- `registry.py` / `upstream.py` / `stdio_server.py`：共享基础设施（工具注册表 / HTTP 转发 / stdio JSON-RPC 壳）；`life-data` 的工具定义与处理函数来自 `core/tools.py`，`life-media` 的路径解析来自 `core/context.py`。
- 每个功能目录：`manifest.json`（服务自描述：id/entry/env）+ `server.py`（stdio 协议壳）+ `tools_*.py`（该后端的工具组）。

## 接入方式

- DSH：插件根 `cordis.patch.yml` 各配一条 `@deepseek-ai/dsh-mcp-client`（serverName=ghc_life / ghc_media / ghc_antiba——统一 `ghc_` 前缀、合法标识符，连字符会破坏 PTC 的 `tools.mcp__<server>__<tool>` 调用语法；args 末尾带功能目录名）。
- 其他宿主：按 `manifest.json` 的 services 逐条翻译（command=node，args=`mcp/launcher.js` 绝对路径 + 功能目录名）。
