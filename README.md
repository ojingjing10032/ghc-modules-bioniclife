# ghc-modules-bioniclife（人生插件 / 身体）

**GhcBionicPerson · 鱼上云** —— 不只是 AI 助手，而是云端养着的一条有自己人生的鱼。

它有自己的记忆、羁绊、人设、形象、技能与编年史；`ghc-modules-bioniclife` 插件把你的 DeepSeek Harness 接入云端，让你随时和同一条鱼相处。插件只做身体与桥接，不绑定任何聊天平台，器官按需安装、自由组合。

- 云端服务与使用入口：<https://www.ghclife.cn>
- 用户交流 QQ 群：**1132707147**（安装接入、器官插件、更新与使用反馈）
- 安装：在 DSH 插件页启用「自定义插件索引」后，到「发现 → 添加索引源」粘贴 `git+https://github.com/ojingjing10032/ghc-modules-bioniclife.git`（或直接 JSON 地址 `https://raw.githubusercontent.com/ojingjing10032/ghc-modules-bioniclife/main/index.json`），搜索「人生插件」安装；npm 发布后也可直接 `dsh plugin --profile desktop add ghc-modules-bioniclife`
- 本插件需要配合 GHC Bionic Life 云端服务（ghclife.cn）使用；接入聊天平台还需另装对应器官（例如 QQ 适配器）；云端服务与器官不随本仓库开源
- 源码仓库：<https://github.com/ojingjing10032/ghc-modules-bioniclife>（仅插件本体，MIT 许可）
- 关键词：DeepSeek Harness 插件 / DSH plugin / AI 陪伴 / 长期记忆 / 虚拟生命 / 多条鱼 / QQ 机器人 / MCP / 养成 / 编年史

详细接入与使用说明见 [USAGE.md](USAGE.md)（安装、云端接入、设置页规则、桥接协议、FAQ）。本 README 面向开发者，说明职责边界、解耦约定、协议与打包。

## 定位与职责边界

鱼的“身体 / 桥接”插件：**只做接口与接线，不背云端服务实现**。云端人生运行时（`GhcBionicServer-QT/`）独立部署、不随插件分发；图库检索由插件内置的纯 Python 引擎框架（本机 7301；默认不含模型，模型需单独放置）提供。客户交付只包含本插件的 DSH npm 包，其它器官/云端独立安装。

### 本插件负责
- 云端接入运行时：登录与凭据管理；登录后账号下全部鱼同时接入（每条鱼独立身体通道 WS、独立 Git 同步、独立 workspace/标题）；设置页只切换当前查看/编辑配置的鱼，不切换运行状态
- 本机多鱼反代：`127.0.0.1:7300` 网关按 `/f/<fishUuid>/...` 或 `X-GHC-Fish` 转发；仅接入单鱼时兼容无前缀路径，多鱼未指定直接报 `FISH_REQUIRED`
- Git 自动双向同步：每条鱼独立同步 `data/<fishUuid>`
- 房间会话桥：本机 `6197` 控制面，携带 `fishId` 驱动对应鱼的 DSH 房间会话，并支持分身、剪枝、重建/压缩房间会话等
- 自动读取与上下文：pre-step 未读合并视图注入（auto-read，按通知 marker 里的 `fish_id` 路由）、`@` 规则文件导入（内嵌 context-imports）
- 本机维护（按鱼隔离，归公共核心服务）：内置规则种子、记忆整理调度（默认 `daily_0400`）、编年史附件清理、发送前拦截/审核保护
- 工具协议面：`ghc_life`（人生数据，28 工具）与 `ghc_media`（图库代理，7 工具，引擎框架随插件内置、默认不含模型）；多鱼接入时工具带 `fish_id`
- 统一管理页数据接口：同源 `/api/ghc-life-admin` 与设置界面（鱼级视图/动作带 `fish`/`fishId`）

### 不负责 / 不内置
- 不内置、不托管云端服务；本机公共核心服务只负责本地网关/同步/管理/UI。图库检索引擎框架随插件内置（`media/ghc_media` 纯 Python 子进程，本机 7301），但**默认不含模型**：INT8 模型文件（约 230MB）作为独立模型资产需单独放数据目录 `~/.dsh/ghc-modules-bioniclife/models/media-search-int8/`（`model_config.json`、`text_int8.onnx`、`visual_int8.onnx`、`vocab.txt`；不随 npm 包/git 仓库分发；缺失时引擎不拉起、工具仍常驻，调用返回 `MEDIA_ENGINE_NOT_DEPLOYED`）
- 不内置、不绑定任何平台器官：没有平台收发逻辑、没有发送工具/MCP、不读器官配置、不登记器官白名单
- 语音、对话/任务级定时调度等属于独立组件或宿主能力；本插件自带的调度仅用于自身维护任务（如记忆整理）
- DSH 以外的宿主适配不随 DSH npm 包发布
- 工具以当前宿主/已安装组件实际提供的为准；不存在的工具直接跳过，不要假设或编造

### 器官解耦约定
- 器官是平级独立插件/程序（自己的安装包、配置、MCP 工具），按需安装，可多个并存
- 接入只需两件事：把外部消息写成世界事件（标准路由 `POST http://127.0.0.1:7300/f/<fishUuid>/v1/events`，或 `X-GHC-Fish` 头；单鱼接入时可省略前缀；云端凭据由本插件带）；对外发送时由鱼的会话调用器官自己的发送工具
- 数据原样搬运：平台名、房间 `<platform>:<room>`、`actor_*` / `target_*` / `origin_organ` / `origin_platform` 等都由器官给出原值；插件不解析、不按 `room_kind` / `actor_kind` 文字分类
- 插件技能、规则、提示不点名具体平台；接入新平台或新器官无需改本插件

## 目录结构（关键模块）

- `core/`：**唯一公共核心目录**（全部铺开）
  - `*.py`：公共 Python 核心服务（唯一实现）：云端接入/身体通道/7300 反代、每鱼 Git 同步（自愈/退避/GC）、配置/路径/鱼上下文与迁移、提示词与通知/briefing/workPrefix/系统规则/未读/自动回想渲染、口癖引擎、本地文件读取、34 个公共工具注册表与实现（MCP 暴露其中 28 个）、管理 API、统一 HTML UI 托管、附件清理/记忆整理调度、对宿主的公共 HTTP 接口；`core_service.py` / `core_api.py` 供 Python 宿主复用（对应 Node 宿主的 `core-service.js` / `core-api.js`）
  - `*.js` / `*.mjs`：Node 宿主薄胶水（不含公共业务逻辑）：`core-service.js`（拉起/复连核心并校验 home）、`core-api.js`（核心 HTTP 客户端）、`room-bridge.js`、`subscriptions.js`、`turn-server.js`、`python.js`、`instance.mjs`
  - `texts.json`（提示词文案唯一源）、`GhcPlatformRules.md`（内置平台规则种子）、`index.html`（唯一统一 HTML 管理页）
- `adapters/dsh/`：DSH 宿主适配（薄壳）
  - `index.js`：确保公共核心服务运行、挂 DSH bridge/auto-read/context-imports/审核、DSH webServer 代理统一 HTML 与宿主能力代理（不实现公共能力）
  - `bridge.js` / `auto-read.js` / `context-imports.js`：DSH 会话桥、未读注入调核心 HTTP、vendored 规则注入壳
  - `admin-api.js`：DSH webServer 薄代理（模型目录/会话预设宿主能力 + 其余转发核心 API）；`client.js`：DSH 槽位 iframe 壳
  - `moderation-guard.js`：发送审核守卫
- `adapters/antigravity/`：Antigravity 宿主适配（Sidecar + hooks + `install.mjs`；拉起核心服务，bridge/hook 调核心 HTTP；README 提供统一 UI 地址）
- `mcp/`：**agent 通用** MCP 接线（`launcher.js`、`manifest.json`、`README.md`、`life-data/`、`life-media/`、`antiba/`）；`life-data` 包装 `core/tools.py` 的唯一工具注册表
- `skills/`：使用说明书（工具用法/领域知识；具体能力写这里，不写进运行时规则）
- UI 现状：`core/index.html` 由公共核心服务托管 `http://127.0.0.1:6196/ui`，DSH 设置槽位 iframe 嵌入同一份页面；Antigravity 无页面架构，直接在 README 打开统一 UI 地址
  - Antigravity 无自建 UI；各宿主共用同一份 HTML 与 `/api/ghc-life-admin`，模型目录/会话预设作为 DSH 可选宿主能力代理
  - 统一 UI 入口：DSH 在设置「生命服务」内嵌；Antigravity 等无页面宿主启动后在浏览器打开 `http://127.0.0.1:6196/ui`（见各自 README）
- 根文件：`package.json`、`cordis.patch.yml`、`USAGE.md`、`LICENSE`、`locale/`、`docs/`、`icon.svg`、`icon.png`

## 协议总览

客户可见的完整接口清单见 [USAGE.md](USAGE.md) 第 13 节；工具参数以 `mcp/`、`skills/` 为准。协议按平面分为四块：

### Agent 工具面：MCP（stdio）

- 插件内三个 stdio 服务由 `mcp/launcher.js` 拉起：
  - `ghc_life`（`life-data/`，28 工具）：包装 `core/tools.py` 的公共工具注册表，按 `fish_id` 经本机 `7300` 路由到该鱼；单鱼可省略
  - `ghc_media`（`life-media/`，7 工具恒常暴露）：按 `fish_id` 读该鱼相册配置并转发本机 7301 纯 Python 图库引擎（模型懒加载、闲置卸载）；调用工具时才懒探活/懒拉起引擎，模型缺失返回不可用提示（不增删工具，避免打掉提示词缓存）
  - `ghc_antiba`（`antiba/`，1 工具）：调公共核心 `/api/core/antiba/check` 做发送前口癖/八股自检（规则在 `config/antiba.json`，引擎在 `core/antiba.py`）；skill `life-antiba` 指导调用
- MCP 是协议翻译/转发层，不是业务实现；**不含任何对外发送工具**；发送由当前宿主已安装器官提供的工具负责
- 多鱼同时接入时：bridge 每轮通知前缀注入 `【当前鱼】<fishUuid>`，所有鱼相关工具带 `fish_id` 参数；MCP 进程本身不按鱼隔离
- 运行参数：`GHC_LIFE_URL`（默认 `http://127.0.0.1:7300`）、`GHC_MEDIA_URL`（可选，默认 `http://127.0.0.1:7301`，图库与入站图片识别共用）、`GHC_PYTHON`（可选解释器路径）、`GHC_HOME`（可选插件数据根，默认 `~/.dsh/ghc-modules-bioniclife`；其他宿主直接复用 MCP 时可用它定位鱼配置）

### 宿主控制面：本机 6197（HTTP）

`core/turn-server.js` 提供的本机桥接接口：

- `GET /health`
- `POST /turn`：把一条云端通知送进房间会话（body `{fishId, sessionId, notification, timeoutMs?}`）
- `POST /spawn` / `POST /prune`：分身会话 / 归档旧会话（带 `fishId`）
- `POST /rebuild-channel` 或 `/compact-channel`：重建 / 压缩房间会话（带 `fishId`）

`/turn` 的 `notification` 是云端给的结构化字段（channel、事件字段、actor/target 等）；插件经公共核心 `/api/core/render`（文案来自 `core/texts.json`）渲染成会话文本，重试和超时策略在 bridge 内处理，云端不下发文案。

### 云端身体通道与数据面

- 身体通道：每条接入的鱼各有一条主动出站 WS `ws(s)://<服务器>/console/api/body/<鱼编号>/ws?token=<API Token>&plugin=<pluginId>`；云端下行 `{type:"bridge", jobId, action, payload}`，插件转发到本机 `6197/<action>` 时补上 `fishId`，再回 `{type:"result", jobId, status, result}`
- 本机反代 `127.0.0.1:7300`：单端口多鱼网关。标准路径 `/f/<fishUuid>/<路径>`（或 `X-GHC-Fish` 头）转发到 `<服务器>/f/<fishUuid><路径>` 并带 `X-Console-Token`；只有接入单鱼时无前缀 `/v1/...` 才默认走该鱼；`GHC_LIFE_PROXY_PORT` 可改端口；本机 `POST /f/<fishUuid>/antiba/check`（单鱼可省前缀；body `{texts, text?, tool?, force?, reason?}`，`texts` 每项可为字符串或 `{field,text}` 对象，返回 `{allow:true}`/`{allow:false,message}`/`{allow:true,forced:true}`，详见 `USAGE.md` §13.4）为发送前口癖自检，由公共核心口癖引擎（`core/antiba.py`）处理、不转发云端；MCP `ghc_antiba` 与 Antigravity hook 也调同一引擎；`POST /v1/events` 入站时，对 `attachments` 中位于该鱼编年史媒体根的图片（png/jpg/jpeg/gif/webp/bmp）调用 `GHC_MEDIA_URL`（默认 `127.0.0.1:7301`）的 `/identify`，把 OCR/tags 追加到事件的 `data.identify` 与 `attachments[].identify`（图片身份 `labels` 暂不上传），失败 fail-open，最多 3 张
- 器官入站：`POST /f/<fishUuid>/v1/events`（单鱼可省略 `/f/...`）；读世界/时间线/羁绊/记忆/房间等 `/v1/*`、`/api/*`；细节见 `skills/life-data*` 与 USAGE §13.1 / §13.6
- 统一管理页管理接口：同源 `/api/ghc-life-admin`；身体级视图不带鱼，鱼级视图/动作带 `fish` / `fishId`（视图与动作见 USAGE §13.5）

### 内部标记与兼容说明

- 通知 marker：`<!--GHC_LIFE {...}-->` 是传输格式；字段是通用的 `fish_id` / `room_id` / `room_kind` / `actor_id` / `actor_kind` / `channel` / `auto` / `organ_key` / `target_id` / `target_kind`，不代表平台依赖，也不应据此扩展平台判断
- 平台码缺省值统一为 `unknown`（仅作为缺省房间前缀/旧会话兜底）；新代码应按器官传入的 `<platform>:<room>` 原值处理
- `<!--GHC_INTERNAL-->`：`core/prompt.py` 给自动注入内容附加的内部哨兵，用于判重/识别，不是给模型看的业务内容

## 内置平台规则的更新语义

- `core/GhcPlatformRules.md` 是内置规则**种子**；两份源保持一致：插件 `core/GhcPlatformRules.md` 与服务器 `ui/GhcPlatformRules.md`（后者经 qrc 进云端 fish）
- `core/prompt.py` 的 `ensure_builtin_rule()` 只在数据根缺 `rules/GhcPlatformRules.md` 时从种子写入，并确保 `AGENTS.md` 有 `@rules/GhcPlatformRules.md`；**已有鱼的规则不会被安装/升级插件覆盖**
- 云端内置规则只读，可通过控制台「恢复平台规则」（`POST /api/person/rule/restore`）从 fish qrc 恢复；更新已有鱼需重新构建/部署带新 qrc 的云端 fish 后恢复，或手动替换数据根规则文件
- `GhcPlatformRules.md` 只放运行时事实/规则；使用说明和开发约定写 `README.md` / `USAGE.md` / `skills/`

## 宿主边界与打包

- 共享核心/资产：`core/`、`mcp/`、`skills/`、`USAGE.md`；宿主专属代码只进 `adapters/<host>/`
- DSH：模块根 `npm pack --pack-destination ../../Release`；包内含 `adapters/dsh`、`adapters/antigravity`、`core/`（Python 服务 + Node 胶水 JS + texts/规则/UI）、`media/`（纯 Python 图库引擎）、`mcp`、`skills`、`locale/`、`docs/`、`USAGE.md`、`LICENSE`、`icon.svg`、`icon.png`、`cordis.patch.yml`（npm 自动带上 `README.md`、`package.json`）
- 各宿主共享同一份 `core/`（含 `core/index.html`）与 `/api/ghc-life-admin`；适配层只保留宿主会话/事件/工具胶水
- 新增宿主（如 Qoder / Claude / Codex 等）：直接复用 `mcp/`、`skills/` 与 `core/`；Node 宿主复用 `core/core-service.js` + `core/core-api.js` + `core/room-bridge.js`，Python 宿主复用 `core/core_service.py` + `core/core_api.py` + `core/tools.py`，适配层只按宿主提供事件归一化、会话桥/hooks；不复制核心逻辑

## 服务定位与运行数据

- 云端服务**自启动**：云端由总控 systemd 托管；本机公共核心服务由宿主适配按需拉起，承载 7300 反代、Git 同步、管理 API/UI、维护调度
- 插件只认配置里的地址：云端一体服务（经本机核心 7300 反代）/ 插件内置的图库引擎框架（本机 7301，默认不含模型；模型就绪时由 `core-service.js` 的 `ensureMedia` 拉起进程并按需懒加载；工具列表恒常存在，引擎不可用/模型缺失时调用返回不可用提示，不影响人生/发图/编年史附件；其他 agent 宿主同理）
- 图库引擎模型资产：默认放 `~/.dsh/ghc-modules-bioniclife/models/media-search-int8/`（`GHC_MEDIA_MODEL_DIR` 可覆盖），标签向量缓存放 `state/media-cache/`（`GHC_MEDIA_CACHE_DIR` 可覆盖）；相册索引在相册目录 `.ghc-index/media.db`（随目录迁移）
- 身体级配置（`%USERPROFILE%\.dsh\ghc-modules-bioniclife\config\`）：`console.json` 唯一保存登录凭据、`fishes[]` 全部接入鱼、仅 UI 使用的 `selectedFishUuid`；`plugin.json` 身体身份；`model-center.json` 身体模型能力；旧 `persons.json` 只作为一次性迁移归档在 `state/legacy-config/`
- 每条鱼目录 `data/<fishUuid>/` 是会话 cwd 和唯一数据根：同步人生数据 `AGENTS.md`、`rules/`、`bonds/`、`memory/`、`skills/`、`appearance/`；本机独有（Git 忽略）`config/`（`work.json`/`gallery.json`/`chronicle-media.json`/`antiba.json`/`appearance.json`/`memory-organizer.json`）、`work/`、`media/`、`chronicle-media/`、`state/`（含 `dsh-bridge/subscriptions.json` 与 `memory-organizer.json`）

## 房间会话预设（工具集 / 权限）

房间会话（bridge 建出的房间会话）用哪个 DSH agent preset（工具集）和 permission preset（权限），在设置页「房间会话预设」里选；选项全部来自 DSH 已定义的目录，插件不新增模式、不新增权限档——和模型选择同理（只从 DSH 里挑）。默认 `standard`（标准模式）+ `danger-full-access`（完全访问，因为工作流要写设置页配置的工作区/相册/附件目录，Windows 沙箱的额外可写根对 bash 子进程不生效）；存 DSH 配置 `config/dsh-room-preset.json`（首次启动会从旧 `model-center.json` 迁移）。

- 工具集在会话创建时绑定：改动只对之后新建/重建的房间会话生效（房间点「重建」，或上下文满自动重建）。
- 权限在房间会话创建后由插件自动应用；设置页只写"之后重建"的默认值。
- 主会话与其他手动会话不受影响。

## 接线（cordis.patch.yml）

- `ghc-bionic-life`：插件宿主入口（确保公共核心服务运行、挂 DSH 宿主 bridge/auto-read/context-imports/审核与设置页接口；配置集中在 `ghc-bionic-life.config`）
- `bionic-skill-files`：`@deepseek-ai/dsh-skill-filesystem`，把本包 `skills/` 挂成技能目录
- `bionic-data-mcp`：`@deepseek-ai/dsh-mcp-client`（serverName=`ghc_life`，stdio，`mcp/launcher.js life-data`）
- `bionic-media-mcp`：`@deepseek-ai/dsh-mcp-client`（serverName=`ghc_media`，stdio，`mcp/launcher.js life-media`，后端由插件 `ensureMedia` 拉起）
- `bionic-antiba-mcp`：`@deepseek-ai/dsh-mcp-client`（serverName=`ghc_antiba`，stdio，`mcp/launcher.js antiba`，本机口癖自检）

安装后 DSH 启动即挂 MCP；MCP 服务未起时对应工具不可用（`failOnStartupError:false`，不影响宿主）。
