import { existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, normalize, resolve } from 'node:path'
import { CoreApi } from '../../core/core-api.js'
import { fishContextsFromCore, findFishContext, normalizeRoom } from '../../core/room-bridge.js'
import { SubscriptionStore } from '../../core/subscriptions.js'
import { instancePort, loadInstance } from '../../core/instance.mjs'

function normPath(value) {
  const text = String(value || '').trim()
  if (!text) return ''
  const resolved = normalize(resolve(text)).replace(/[\\/]+$/, '')
  return process.platform === 'win32' ? resolved.toLowerCase() : resolved
}

function isSameOrInside(candidate, root) {
  const a = normPath(candidate)
  const b = normPath(root)
  if (!a || !b) return false
  if (a === b) return true
  return a.startsWith(b + (process.platform === 'win32' ? '\\' : '/'))
}

/**
 * Antigravity 适配层环境解析：宿主端口/目录 + 从公共核心读取鱼上下文。
 */
export function resolveBionicEnv(overrides = {}) {
  const explicitModuleHome = String(overrides.moduleHome || process.env.GHC_BIONIC_HOME || '').trim()
  const hostHome = String(
    overrides.hostHome || process.env.GHC_ANTIGRAVITY_HOME || process.env.GHC_DSH_HOME || process.env.DSH_HOME || join(homedir(), '.dsh')
  ).trim()
  const moduleHome = explicitModuleHome || join(hostHome, 'ghc-modules-bioniclife')
  const configDir = String(overrides.configDir || process.env.GHC_CONFIG_DIR || join(moduleHome, 'config')).trim()
  const logDir = String(overrides.logDir || process.env.GHC_LOG_DIR || join(moduleHome, 'logs')).trim()

  const instance = loadInstance(hostHome)
  const lifePort = Number(overrides.lifePort || process.env.GHC_LIFE_PROXY_PORT || instancePort(instance, 'bionicLife', 7300)) || 7300
  const bridgePort = Number(overrides.bridgePort || process.env.GHC_BRIDGE_PORT || 6197) || 6197
  const lifeUrl = String(overrides.lifeUrl || process.env.GHC_LIFE_URL || `http://127.0.0.1:${lifePort}`).replace(/\/+$/, '')
  const platformId = String(overrides.platformId || process.env.GHC_PLATFORM_ID || 'unknown').trim() || 'unknown'
  const coreUrl = String(overrides.coreUrl || process.env.GHC_CORE_URL || ('http://127.0.0.1:' + String(process.env.GHC_CORE_PORT || 6196))).replace(/\/+$/, '')
  const api = new CoreApi(coreUrl)

  async function listFishes() {
    try {
      return await fishContextsFromCore(api, 'antigravity-bridge')
    } catch {
      return []
    }
  }

  async function resolveFish(wanted = '') {
    return findFishContext(await listFishes(), wanted)
  }

  async function resolveFishForContext({ fishId = '', conversationId = '', cwd = '', workspacePaths = [], notice = null } = {}) {
    const explicit = String(fishId || (notice && notice.fish_id) || process.env.GHC_FISH_ID || '').trim()
    if (explicit) {
      try { return await resolveFish(explicit) } catch { return null }
    }
    const fishes = await listFishes()
    if (cwd || (Array.isArray(workspacePaths) && workspacePaths.length)) {
      for (const fish of fishes) {
        if (cwd && isSameOrInside(cwd, fish.dataRoot)) return fish
        if (Array.isArray(workspacePaths) && workspacePaths.some((item) => isSameOrInside(item, fish.dataRoot))) return fish
      }
    }
    const convId = String(conversationId || '').trim()
    if (convId) {
      for (const fish of fishes) {
        if (!existsSync(join(fish.stateDir, 'subscriptions.json'))) continue
        try {
          const store = new SubscriptionStore(fish.stateDir, (room) => normalizeRoom(platformId, room))
          if (store.managed(convId)) return fish
        } catch { /* ignore */ }
      }
    }
    if (fishes.length === 1) return fishes[0]
    return null
  }

  return {
    hostHome,
    moduleHome,
    configDir,
    logDir,
    lifePort,
    bridgePort,
    lifeUrl,
    platformId,
    coreUrl,
    api,
    listFishes,
    resolveFish,
    resolveFishForContext,
  }
}
