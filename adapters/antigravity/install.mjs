#!/usr/bin/env node
/**
 * 将 ghc-modules-bioniclife 打包/安装为标准 Antigravity 插件（多鱼版）：
 * 目标默认 ~/.gemini/config/plugins/ghc-bionic-life（可用 --out 指定）。
 * 复用包根 core/（含平台规则/UI）、mcp/、skills/ 与 adapters/antigravity/，不改动核心源码。
 *
 * 用法：
 *   node adapters/antigravity/install.mjs [--out <dir>]
 */
import { cpSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { ensureCore } from '../../core/core-service.js'
import { pythonOf } from '../../core/python.js'
import { resolveBionicEnv } from './env.js'

const pkgRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')
const pkgJson = JSON.parse(readFileSync(join(pkgRoot, 'package.json'), 'utf8'))

function parseArgs(argv) {
  let outDir = join(homedir(), '.gemini', 'config', 'plugins', 'ghc-bionic-life')
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (arg === '--out' && argv[i + 1]) {
      outDir = resolve(argv[i + 1])
      i += 1
    }
  }
  return { outDir }
}

function writeJson(filePath, data) {
  mkdirSync(dirname(filePath), { recursive: true })
  writeFileSync(filePath, JSON.stringify(data, null, 2) + '\n', 'utf8')
}

function quoteCmd(value) {
  return `"${String(value).replace(/"/g, '\\"')}"`
}

async function main() {
  const { outDir } = parseArgs(process.argv.slice(2))
  const env = resolveBionicEnv()
  const nodeExe = process.execPath
  const pyBin = pythonOf(env.hostHome)
  const core = await ensureCore({
    moduleHome: env.moduleHome,
    dshHome: env.hostHome,
    bridgePort: env.bridgePort,
    proxyPort: env.lifePort,
    log: (message) => console.error(message),
  })
  let fishContexts = []
  let selectedFishUuid = ''
  try {
    const contexts = await env.api.fishContexts().catch(() => ({}))
    selectedFishUuid = String(contexts.selectedFishUuid || '').trim()
    fishContexts = await env.listFishes()
  } finally {
    await core.stop()
  }

  mkdirSync(outDir, { recursive: true })

  const pluginManifest = {
    $schema: 'https://antigravity.google/schemas/v1/plugin.json',
    name: 'ghc-bionic-life',
    displayName: 'Bioniclife 人生插件 (Antigravity 适配层)',
    version: String(pkgJson.version || ''),
    description: '复用 ghc-modules-bioniclife 公共核心（core / mcp / skills），接入仿生人云端控制台、人生数据 MCP、自动读取与后台身体桥接。',
    suggestedPrompts: [
      '查看当前仿生人的人生健康状态、今日动态与房间列表',
      '帮我查阅关系卡和记忆里的最新记录',
    ],
  }
  if (existsSync(join(pkgRoot, 'icon.png'))) {
    mkdirSync(join(outDir, 'assets'), { recursive: true })
    cpSync(join(pkgRoot, 'icon.png'), join(outDir, 'assets', 'icon.png'))
    pluginManifest.logo = 'assets/icon.png'
  }
  writeJson(join(outDir, 'plugin.json'), pluginManifest)

  const launcherPath = join(pkgRoot, 'mcp', 'launcher.js')
  const mcpEnv = {
    GHC_DSH_HOME: env.hostHome,
    GHC_LIFE_URL: env.lifeUrl,
    GHC_PYTHON: pyBin,
  }
  const mcpServers = {
    ghc_life: {
      command: nodeExe,
      args: [launcherPath, 'life-data'],
      env: mcpEnv,
    },
    ghc_media: {
      command: nodeExe,
      args: [launcherPath, 'life-media'],
      env: mcpEnv,
    },
    ghc_antiba: {
      command: nodeExe,
      args: [launcherPath, 'antiba'],
      env: mcpEnv,
    },
  }

  writeJson(join(outDir, 'mcp_config.json'), { mcpServers })

  const hookDir = join(pkgRoot, 'adapters', 'antigravity', 'hooks')
  const hooksConfig = {
    'ghc-bionic-session-start': {
      SessionStart: [
        {
          type: 'command',
          command: `${quoteCmd(nodeExe)} ${quoteCmd(join(hookDir, 'session-start-hook.js'))}`,
          timeout: 10,
        },
      ],
    },
    'ghc-bionic-auto-read': {
      PreInvocation: [
        {
          type: 'command',
          command: `${quoteCmd(nodeExe)} ${quoteCmd(join(hookDir, 'auto-read-hook.js'))}`,
          timeout: 10,
        },
      ],
    },
    'ghc-bionic-antiba': {
      PreToolUse: [
        {
          matcher: '.*(send|message|reply|post|publish|comment).*',
          hooks: [
            {
              type: 'command',
              command: `${quoteCmd(nodeExe)} ${quoteCmd(join(hookDir, 'antiba-hook.js'))}`,
              timeout: 5,
            },
          ],
        },
      ],
    },
  }
  writeJson(join(outDir, 'hooks.json'), hooksConfig)

  const sidecarDir = join(outDir, 'sidecars', 'bionic-bridge')
  writeJson(join(sidecarDir, 'sidecar.json'), {
    display_name: 'Bioniclife 身体桥接',
    description: '运行 ghc-modules-bioniclife 云端 WS 通道、7300 反代、Git 同步及 Antigravity 房间会话桥（6197）。',
    command: nodeExe,
    args: [join(pkgRoot, 'adapters', 'antigravity', 'index.js')],
    restart_policy: 'always',
    env: {
      GHC_DSH_HOME: env.hostHome,
      GHC_LIFE_URL: env.lifeUrl,
      GHC_LIFE_PROXY_PORT: String(env.lifePort),
      GHC_BRIDGE_PORT: String(env.bridgePort),
      GHC_PYTHON: pyBin,
      GHC_AGY_CHAT_MODEL: process.env.GHC_AGY_CHAT_MODEL || 'gemini-4-hydrogen-medium',
      GHC_AGY_WORK_MODEL: process.env.GHC_AGY_WORK_MODEL || 'gemini-4-neon-high',
      ...(process.env.ANTIGRAVITY_AGENTAPI_EXE ? { ANTIGRAVITY_AGENTAPI_EXE: process.env.ANTIGRAVITY_AGENTAPI_EXE } : {}),
    },
  })

  const srcSkills = join(pkgRoot, 'skills')
  const dstSkills = join(outDir, 'skills')
  if (existsSync(srcSkills)) {
    mkdirSync(dstSkills, { recursive: true })
    cpSync(srcSkills, dstSkills, { recursive: true, force: true })
  }

  const fishLines = fishContexts.length
    ? fishContexts.map((fish) => `- **${fish.name}** \`${fish.uuid}\`\n  - 数据根：\`${fish.dataRoot}\``).join('\n')
    : '- 尚未登录云端或没有接入任何鱼'
  const readme = `# ghc-bionic-life (Antigravity 平台适配层)

本插件基于 \`ghc-modules-bioniclife\` v${pkgJson.version} 生成，复用公共核心 \`core/\` 与通用资产 \`mcp/\`、\`skills/\`：

- **公共核心服务** (\`core/\`，含 \`core/core-service.js\` 拉起器): 云端接入、身体通道、7300 多鱼反代、每鱼 Git 同步、未读/自动回想渲染、管理 API 与统一 HTML UI
- **宿主胶水** (\`adapters/antigravity/\`): Sidecar 会话桥、hooks、CLI 薄客户端
- **通用 MCP** (\`mcp/\`): \`ghc_life\`（人生数据 29 工具）、\`ghc_media\`（7 个图库工具，插件内置引擎框架、默认不含模型）、\`ghc_antiba\`（1 个发送前口癖自检工具）
- **技能集** (\`skills/\`): 人生数据与房间/关系卡/编年史技能
- **平台规则** (\`core/GhcPlatformRules.md\`): 随机注入

## 鱼与路径

- 源码目录：\`${pkgRoot}\`
- 当前配置鱼：\`${selectedFishUuid || '(未选择，仅影响设置/CLI 展示)'}\`
- 已接入鱼：
${fishLines}

所有鱼共用同一份登录凭据并同时在线；Antigravity 会话按 workspace/cwd、通知 \`fish_id\` 或订阅表归属到对应鱼，各自使用 \`data/<鱼编号>/\` 下的配置与状态。

## 常用命令

\`\`\`bash
# 查看云端接入状态
node "${join(pkgRoot, 'adapters', 'antigravity', 'cli.mjs')}" status

# 登录云端总控（若尚未登录）
node "${join(pkgRoot, 'adapters', 'antigravity', 'cli.mjs')}" login <服务器地址> <账号> <密码>

# 选择设置/展示用的当前鱼（不影响所有鱼的在线与同步）
node "${join(pkgRoot, 'adapters', 'antigravity', 'cli.mjs')}" use <uuid>
\`\`\`

## 统一 UI 入口

启动 Antigravity sidecar 后，公共核心服务默认监听 \`127.0.0.1:6196\`，直接用浏览器打开：

\`\`\`
http://127.0.0.1:6196/ui
\`\`\`

首次使用在页面里登录云端控制台；Antigravity 不再提供自建 UI，与 DSH/AstrBot 共用同一份 HTML 管理页。

## 启用后台身体通道（Sidecar）

如需让 Antigravity 接管云端 WS 通道、7300 反代与房间唤醒，请在 Antigravity 的 **Automations / Sidecars** 面板启用 \`ghc-bionic-life/bionic-bridge\`。注意：如果本机同时开着 DSH，会占用相同的 7300/6197/6196 端口并同时写同一份 \`data/<uuid>\`，建议只运行其中一个宿主，或通过环境变量调整端口并避免双写。
`
  writeFileSync(join(outDir, 'README.md'), readme, 'utf8')

  console.log(JSON.stringify({
    ok: true,
    pluginDir: outDir,
    pkgRoot,
    selectedFishUuid,
    fishes: fishContexts.map((fish) => ({ uuid: fish.uuid, name: fish.name, dataRoot: fish.dataRoot })),
    mcpServers: Object.keys(mcpServers),
    sidecar: 'ghc-bionic-life/bionic-bridge',
  }, null, 2))
}

main().catch((error) => {
  console.error(String((error && error.message) || error))
  process.exit(1)
})
