import { closeSync, existsSync, mkdirSync, openSync } from 'node:fs'
import { spawn } from 'node:child_process'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { pythonOf } from './python.js'

const MODULE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const CORE_SCRIPT = join(MODULE_ROOT, 'core', 'server.py')
const MEDIA_DIR = join(MODULE_ROOT, 'media')


function normPath(value) {
  const text = String(value || '').trim()
  return text ? resolve(text).replace(/[\\/]+$/, '').toLowerCase() : ''
}

function healthMismatch(info, wantedHome, port) {
  const actualHome = normPath(info && info.home)
  if (!actualHome) return '端口 ' + port + ' 上的服务不是公共核心（缺少 home）'
  if (wantedHome && actualHome !== wantedHome) return '端口 ' + port + ' 上的核心服务属于其它数据目录：' + info.home
  return ''
}

async function healthInfo(url) {
  try {
    const response = await fetch(url + '/health', { signal: AbortSignal.timeout(1500) })
    if (!response.ok) return null
    const data = await response.json()
    return data && data.ok ? data : null
  } catch {
    return null
  }
}

/**
 * 确保公共 Python 核心服务运行：统一承载所有与 agent 无关的公共能力。
 * 宿主适配层只通过 HTTP 访问它，不再各自实现公共逻辑。
 */
export async function ensureCore({ moduleHome, dshHome, log = () => {}, bridgePort = 6197, proxyPort = 7300 } = {}) {
  const port = Number(process.env.GHC_CORE_PORT || 6196)
  const url = 'http://127.0.0.1:' + port
  const wantedHome = normPath(moduleHome)
  const existing = await healthInfo(url)
  if (existing) {
    const mismatch = healthMismatch(existing, wantedHome, port)
    if (mismatch) throw new Error(mismatch)
    log('core reused at ' + url)
    return { url, port, owned: false, stop: async () => {} }
  }
  if (!moduleHome) throw new Error('core moduleHome required')
  mkdirSync(moduleHome, { recursive: true })
  const logDir = join(moduleHome, 'logs')
  mkdirSync(logDir, { recursive: true })
  const fd = openSync(join(logDir, 'core.log'), 'a')
  const python = pythonOf(dshHome || process.env.DSH_HOME || process.env.GHC_DSH_HOME || '')
  const args = [
    CORE_SCRIPT,
    '--home', moduleHome,
    '--asset-root', MODULE_ROOT,
    '--port', String(port),
    '--bridge-port', String(bridgePort),
    '--proxy-port', String(proxyPort),
  ]
  const env = { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
  let child
  try {
    child = spawn(python, args, { env, windowsHide: true, stdio: ['ignore', fd, fd] })
  } finally {
    closeSync(fd)
  }
  child.on('error', (error) => log('core spawn failed: ' + String(error && error.message || error)))
  child.on('exit', (code) => log('core exited code=' + String(code)))
  const deadline = Date.now() + 15000
  while (Date.now() < deadline) {
    const info = await healthInfo(url)
    if (info) {
      const mismatch = healthMismatch(info, wantedHome, port)
      if (mismatch) {
        try { child.kill() } catch { /* 已退出 */ }
        throw new Error(mismatch)
      }
      log('core started at ' + url + ' python=' + python)
      return {
        url,
        port,
        owned: true,
        stop: async () => {
          try { child.kill() } catch { /* 已退出 */ }
        },
      }
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 250))
  }
  try { child.kill() } catch { /* 已退出 */ }
  throw new Error('core service failed to start: ' + url)
}

/**
 * 确保本机图库检索引擎运行（纯 Python 引擎框架随插件内置，默认不含模型；缺模型不拉起）。
 * 进程常驻很轻（空闲约 64MB），模型由引擎按需懒加载、闲置 5 分钟自动卸载；失败不影响其它能力。
 */
export async function ensureMedia({ moduleHome, dshHome, log = () => {}, port = 7301 } = {}) {
  const mediaPort = Number(process.env.GHC_MEDIA_PORT || port || 7301)
  const url = 'http://127.0.0.1:' + mediaPort
  const existing = await healthInfo(url)
  if (existing) {
    if (existing.service === 'GhcMediaSearchPy') {
      log('media engine reused at ' + url)
      return { url, port: mediaPort, owned: false, stop: async () => {} }
    }
    log('media port ' + mediaPort + ' occupied by ' + String(existing.service || 'unknown') + '; skip python engine')
    return { url, port: mediaPort, owned: false, stop: async () => {} }
  }
  if (!moduleHome) throw new Error('media moduleHome required')
  const modelDir = String(process.env.GHC_MEDIA_MODEL_DIR || join(moduleHome, 'models', 'media-search-int8'))
  const cacheDir = String(process.env.GHC_MEDIA_CACHE_DIR || join(moduleHome, 'state', 'media-cache'))
  if (!existsSync(join(modelDir, 'model_config.json'))) {
    log('media models missing at ' + modelDir + '; skip python engine')
    return { url, port: mediaPort, owned: false, stop: async () => {} }
  }
  mkdirSync(cacheDir, { recursive: true })
  const logDir = join(moduleHome, 'logs')
  mkdirSync(logDir, { recursive: true })
  const fd = openSync(join(logDir, 'media-engine.log'), 'a')
  const python = pythonOf(dshHome || process.env.DSH_HOME || process.env.GHC_DSH_HOME || '')
  const args = [
    '-m', 'ghc_media',
    '--host', '127.0.0.1',
    '--port', String(mediaPort),
    '--model-dir', modelDir,
    '--cache-dir', cacheDir,
  ]
  const delimiter = process.platform === 'win32' ? ';' : ':'
  const env = {
    ...process.env,
    PYTHONUTF8: '1',
    PYTHONIOENCODING: 'utf-8',
    PYTHONPATH: [MEDIA_DIR, process.env.PYTHONPATH || ''].filter(Boolean).join(delimiter),
  }
  let child
  try {
    child = spawn(python, args, { cwd: MEDIA_DIR, env, windowsHide: true, stdio: ['ignore', fd, fd] })
  } finally {
    closeSync(fd)
  }
  child.on('error', (error) => log('media spawn failed: ' + String((error && error.message) || error)))
  child.on('exit', (code) => log('media exited code=' + String(code)))
  const deadline = Date.now() + 15000
  while (Date.now() < deadline) {
    const info = await healthInfo(url)
    if (info) {
      if (info.service !== 'GhcMediaSearchPy') {
        try { child.kill() } catch { /* 已退出 */ }
        throw new Error('media port ' + mediaPort + ' occupied by ' + String(info.service || 'unknown'))
      }
      log('media started at ' + url + ' python=' + python)
      return {
        url,
        port: mediaPort,
        owned: true,
        stop: async () => {
          try { child.kill() } catch { /* 已退出 */ }
        },
      }
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 250))
  }
  try { child.kill() } catch { /* 已退出 */ }
  throw new Error('media engine failed to start: ' + url)
}
