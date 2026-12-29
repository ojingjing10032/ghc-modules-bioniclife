#!/usr/bin/env node
/**
 * ghc-modules-bioniclife Antigravity 宿主适配入口（薄宿主胶水）。
 * 公共能力（云端接入 / Git 同步 / 管理 API / 统一 HTML UI / 未读回想渲染）由 Python 核心服务承载。
 */
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { ensureCore } from '../../core/core-service.js'
import { startAntigravityBridge } from './bridge.js'
import { resolveBionicEnv } from './env.js'

function log(message) {
  console.error(`[ghc-bionic-life:antigravity] ${message}`)
}

export async function startAntigravityRuntime(overrides = {}) {
  const env = resolveBionicEnv(overrides)
  const core = await ensureCore({
    moduleHome: env.moduleHome,
    dshHome: env.hostHome,
    bridgePort: env.bridgePort,
    proxyPort: env.lifePort,
    log,
  })

  const bridge = startAntigravityBridge({
    port: env.bridgePort,
    logDir: env.logDir,
    platformId: env.platformId,
    coreUrl: env.coreUrl,
    resolveFish: env.resolveFish,
    listFishes: env.listFishes,
  })

  log(`started moduleHome=${env.moduleHome} fishes=${(await env.listFishes()).length} lifeUrl=${env.lifeUrl} bridgePort=${env.bridgePort} core=${core.url}`)

  let stopping = false
  async function stop() {
    if (stopping) return
    stopping = true
    log('shutting down...')
    try { await bridge.close() } catch {}
    try { await core.stop() } catch {}
  }

  return { env, core, bridge, stop }
}

const isDirectRun = Boolean(process.argv[1] && resolve(process.argv[1]) === resolve(fileURLToPath(import.meta.url)))
if (isDirectRun) {
  startAntigravityRuntime()
    .then((runtime) => {
      const shutdown = () => {
        void runtime.stop().finally(() => process.exit(0))
      }
      process.on('SIGINT', shutdown)
      process.on('SIGTERM', shutdown)
    })
    .catch((error) => {
      log('start failed: ' + String((error && error.message) || error))
      process.exit(1)
    })
}
