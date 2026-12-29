export const API_ROUTE = '/api/ghc-life-admin'

function sameOrigin(req) {
  if (req.headers['sec-fetch-site'] === 'cross-site') return false
  const origin = req.headers.origin
  if (typeof origin !== 'string' || origin === '' || origin === 'null') return true
  const host = req.headers.host
  if (typeof host !== 'string' || host === '') return false
  try { return new URL(origin).host === host } catch { return false }
}

function send(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
  res.end(JSON.stringify(body))
}

function readBody(req, limit = 65536) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    req.on('data', (chunk) => {
      size += chunk.length
      if (size > limit) {
        reject(new Error('请求太大'))
        req.destroy()
        return
      }
      chunks.push(chunk)
    })
    req.on('end', () => {
      try { resolve(chunks.length ? JSON.parse(Buffer.concat(chunks).toString('utf8')) : {}) }
      catch { reject(new Error('请求体不是 JSON')) }
    })
    req.on('error', reject)
  })
}

// DSH 宿主能力只保留模型目录 / 会话预设；其余统一由公共核心服务提供。
export function makeApiHandler({ coreUrl, catalog, presets, roomPreset }) {
  const base = String(coreUrl || '').replace(/\/+$/, '')
  return async (req, res) => {
    try {
      if (!sameOrigin(req)) return send(res, 403, { ok: false, error: '只接受同源请求' })
      const url = new URL(req.url || '/', 'http://localhost')
      const view = url.searchParams.get('view') || ''
      if (req.method === 'GET' && view === 'catalog') {
        const models = typeof catalog === 'function' ? await catalog() : []
        return send(res, 200, { ok: true, supported: true, models })
      }
      if (req.method === 'GET' && view === 'presets') {
        const current = roomPreset && typeof roomPreset.current === 'function' ? roomPreset.current() : { agent: '', permission: '' }
        const agent = presets && typeof presets.agent === 'function' ? await presets.agent() : []
        const permission = presets && typeof presets.permission === 'function' ? presets.permission() : { options: [], defaultPreset: '' }
        return send(res, 200, { ok: true, supported: true, current, agent, permission })
      }
      const target = base + API_ROUTE + (url.search || '')
      if (req.method === 'POST') {
        const body = await readBody(req)
        if (body && body.action === 'save-room-preset') {
          if (!roomPreset || typeof roomPreset.save !== 'function') return send(res, 404, { ok: false, error: 'room preset unsupported' })
          const agent = String(body.agent || '').trim()
          const permission = String(body.permission || '').trim()
          if (!agent || !permission) return send(res, 400, { ok: false, error: 'agent preset 与 permission preset 都不能为空' })
          const saved = roomPreset.save({ agent, permission })
          return send(res, 200, { ok: true, roomPreset: saved || { agent, permission } })
        }
        const response = await fetch(target, {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(body),
          signal: AbortSignal.timeout(60000),
        })
        const data = await response.json().catch(() => ({ ok: false, error: '核心服务返回非 JSON' }))
        return send(res, response.status, data)
      }
      const response = await fetch(target, { signal: AbortSignal.timeout(30000) })
      const data = await response.json().catch(() => ({ ok: false, error: '核心服务返回非 JSON' }))
      return send(res, response.status, data)
    } catch (error) {
      return send(res, 400, { ok: false, error: String((error && error.message) || error) })
    }
  }
}
