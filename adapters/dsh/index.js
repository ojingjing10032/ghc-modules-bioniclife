import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import * as bridgePlugin from './bridge.js'
import * as autoReadPlugin from './auto-read.js'
import * as contextImportsPlugin from './context-imports.js'
import * as moderationGuard from './moderation-guard.js'
import { makeApiHandler, API_ROUTE } from './admin-api.js'
import { CoreApi } from '../../core/core-api.js'
import { ensureCore, ensureMedia } from '../../core/core-service.js'
import { fishContextsFromCore, findFishContext } from '../../core/room-bridge.js'
import { instancePort, loadInstance } from '../../core/instance.mjs'

export const name = 'ghc-bionic-life'
export const inject = ['agents', 'sessions']

function log(message) {
  console.error(`[ghc-bionic-life] ${message}`)
}

function dshHomeOf(value) {
  const text = String(value ?? '').trim()
  if (!text || text.includes('{')) {
    const env = String(process.env.DSH_HOME || '').trim()
    if (env) {
      log('dshHome missing or unexpanded, fallback env: ' + text + ' -> ' + env)
      return env
    }
  }
  return text
}

function localizedText(value) {
  if (typeof value === 'string') return value
  if (value && typeof value === 'object') {
    if (typeof value.en === 'string') return value.en
    const first = Object.values(value).find((item) => typeof item === 'string')
    return typeof first === 'string' ? first : ''
  }
  return ''
}

export async function apply(ctx, config = {}) {
  const dshHome = dshHomeOf(config.dshHome ?? process.env.DSH_HOME ?? '')
  if (!dshHome) {
    throw new Error('DSH_HOME is required for ghc-bionic-life')
  }
  const instance = loadInstance(dshHome)
  const pluginRoot = join(dshHome, 'ghc-modules-bioniclife')

  const platformId = String(config.platformId || 'unknown').trim() || 'unknown' // 缺省房间前缀兜底；新代码按器官传入的 <platform>:<room> 原值处理
  log('platform ' + platformId)
  const lifePort = instancePort(instance, 'bionicLife', 7300)
  const logDir = join(pluginRoot, 'logs')
  const lifeUrlBase = String(config.lifeUrl || 'http://127.0.0.1:' + lifePort).replace(/\/+$/, '')
  const bridge = config.bridge && typeof config.bridge === 'object' ? config.bridge : null
  const roomPresetFile = join(pluginRoot, 'config', 'dsh-room-preset.json')
  const defaultRoomPreset = () => ({
    agent: String((bridge && bridge.preset) || 'standard').trim() || 'standard',
    permission: 'danger-full-access',
  })
  const normalizeRoomPreset = (value) => {
    const stored = value && typeof value === 'object' ? value : {}
    const fallback = defaultRoomPreset()
    return {
      agent: String(stored.agent || '').trim() || fallback.agent,
      permission: String(stored.permission || '').trim() || fallback.permission,
    }
  }
  const saveRoomPreset = (value) => {
    const next = normalizeRoomPreset(value)
    mkdirSync(dirname(roomPresetFile), { recursive: true })
    const temp = roomPresetFile + '.tmp'
    writeFileSync(temp, JSON.stringify(next, null, 2) + '\n', 'utf8')
    renameSync(temp, roomPresetFile)
    return next
  }
  const readRoomPreset = () => {
    try { return normalizeRoomPreset(JSON.parse(readFileSync(roomPresetFile, 'utf8'))) } catch {}
    try {
      const legacy = JSON.parse(readFileSync(join(pluginRoot, 'config', 'model-center.json'), 'utf8'))
      if (legacy && typeof legacy.roomPreset === 'object' && legacy.roomPreset) {
        const migrated = normalizeRoomPreset(legacy.roomPreset)
        saveRoomPreset(migrated)
        return migrated
      }
    } catch {}
    return defaultRoomPreset()
  }

  // 公共核心服务（Python）：云接入 / 身体通道 / 7300 代理 / Git 同步 / 管理 API / HTML UI
  const core = await ensureCore({
    moduleHome: pluginRoot,
    dshHome,
    bridgePort: Number((bridge && bridge.port) || 6197),
    proxyPort: lifePort,
    log,
  })
  const coreUrl = core.url
  const coreApi = new CoreApi(coreUrl)
  ctx.effect(() => () => { void core.stop() })

  // 图库检索引擎（纯 Python 引擎框架随插件内置，默认不含模型）：模型就绪后按需懒加载、闲置自动卸载；失败不影响其它能力
  let media = null
  try {
    media = await ensureMedia({ moduleHome: pluginRoot, dshHome, port: Number(process.env.GHC_MEDIA_PORT || 7301), log })
    ctx.effect(() => () => { if (media && media.owned) void media.stop() })
  } catch (error) {
    log('media engine setup failed: ' + String((error && error.message) || error))
  }

  const listFishContexts = async () => fishContextsFromCore(coreApi, 'dsh-bridge')
  const resolveFish = async (fishId) => findFishContext(await listFishContexts(), fishId)

  if (bridge && bridge.enabled !== false) {
    try {
      bridgePlugin.apply(ctx, {
        port: Number(bridge.port || 6197),
        preset: String(bridge.preset || 'standard'),
        workspaceTitle: String(bridge.workspaceTitle || ''),
        resolveFish,
        listFishes: listFishContexts,
        logDir: String(bridge.logDir || logDir),
        platformId,
        coreUrl,
        readRoomPreset,
      })
      log('bridge mounted on ' + String(bridge.port || 6197))
    } catch (error) {
      log('bridge mount failed: ' + String(error && error.message))
    }
  }

  // 模型配置页同源接口（adapters/dsh/admin-api.js，界面 core/index.html）：
  // webServer 只做宿主能力代理，其余请求转发公共核心服务
  try {
    const llmCatalog = async () => {
      const llm = ctx.get('llm')
      if (!llm) throw new Error('DSH llm 服务未就绪')
      const rows = []
      for (const provider of llm.listProviders()) {
        let models = []
        try { models = await llm.listModels(provider.id) } catch { continue }
        for (const model of models) {
          let info = null
          try { info = await llm.resolveModelInfo(provider.id, model.id) } catch { /* 目录条目允许缺元数据 */ }
          const efforts = info && info.reasoning && Array.isArray(info.reasoning.efforts) ? info.reasoning.efforts : []
          rows.push({
            provider: String(provider.id),
            providerName: String(provider.name || provider.id),
            model: String(model.id),
            modelName: String(model.name || model.id),
            badge: localizedText(model.badge && model.badge.text),
            efforts: efforts.map((effort) => ({ id: String(effort.id), name: String(effort.name || effort.id) })),
            defaultEffort: info && info.reasoning && info.reasoning.defaultEffort ? String(info.reasoning.defaultEffort) : '',
            contextWindow: info && info.contextWindow ? Number(info.contextWindow) : null
          })
        }
      }
      return rows
    }
    ctx.inject(['webServer'], async (sub) => {
      const presetCatalog = {
        agent: async () => {
          const service = ctx.get('agentPresets')
          if (!service || typeof service.list !== 'function') return []
          try { return await service.list() } catch { return [] }
        },
        permission: () => {
          const service = ctx.get('permissionPresets')
          if (!service || typeof service.catalog !== 'function') return { options: [], defaultPreset: '' }
          try { return service.catalog() } catch { return { options: [], defaultPreset: '' } }
        },
      }
      const handler = makeApiHandler({ coreUrl, catalog: llmCatalog, presets: presetCatalog, roomPreset: { current: readRoomPreset, save: saveRoomPreset } })
      const uiHandler = async (req, res) => {
        if (req.method !== 'GET' && req.method !== 'HEAD') {
          res.writeHead(405, { 'content-type': 'text/plain; charset=utf-8' })
          res.end('method not allowed')
          return
        }
        try {
          const response = await fetch(coreUrl + '/ui', { signal: AbortSignal.timeout(10000) })
          const body = Buffer.from(await response.arrayBuffer())
          res.writeHead(response.status, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' })
          res.end(req.method === 'HEAD' ? undefined : body)
        } catch {
          res.writeHead(502, { 'content-type': 'text/plain; charset=utf-8' })
          res.end('ui unavailable')
        }
      }
      const disposeApi = sub.webServer.register({ kind: 'exact', path: API_ROUTE, handler })
      const disposeUi = sub.webServer.register({ kind: 'exact', path: '/ghc-life-admin-ui', handler: uiHandler })
      return () => {
        if (typeof disposeApi === 'function') disposeApi()
        if (typeof disposeUi === 'function') disposeUi()
      }
    })
    log('admin api mounted on ' + lifeUrlBase)
  } catch (error) {
    log('admin api mount failed: ' + String((error && error.message) || error))
  }

  const autoRead = config.autoRead && typeof config.autoRead === 'object' ? config.autoRead : {}
  if (autoRead.enabled !== false) {
    try {
      autoReadPlugin.apply(ctx, {
        ...autoRead,
        coreUrl,
      })
      log('auto read mounted')
    } catch (error) {
      log('auto read mount failed: ' + String(error && error.message))
    }
  }

  const contextImports = config.contextImports && typeof config.contextImports === 'object' ? config.contextImports : {}
  if (contextImports.enabled !== false) {
    try {
      contextImportsPlugin.apply(ctx, {
        instructionFiles: ['AGENTS.md'],
        watchDebounceMs: 1200,
        minReinjectIntervalMs: 0,
        detectedLocale: 'zh',
        ...contextImports
      })
      log('context imports mounted')
    } catch (error) {
      log('context imports mount failed: ' + String(error && error.message))
    }
  }

  try {
    moderationGuard.apply(ctx)
    log('moderation guard mounted')
  } catch (error) {
    log('moderation guard mount failed: ' + String(error && error.message))
  }

  const count = (await listFishContexts().catch(() => [])).length
  log(`dshHome=${dshHome} fishes=${count} bridge=${bridge ? bridge.enabled !== false : false} autoRead=${autoRead.enabled !== false}`)
}
