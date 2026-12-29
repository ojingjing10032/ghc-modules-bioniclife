/**
 * 公共核心服务 HTTP 客户端（宿主播材）：只做请求与错误归一，不承载业务逻辑。
 */
export class CoreApi {
  constructor(baseUrl = 'http://127.0.0.1:6196', timeoutMs = 30000) {
    this.baseUrl = String(baseUrl || 'http://127.0.0.1:6196').replace(/\/+$/, '')
    this.timeoutMs = Math.max(500, Number(timeoutMs) || 30000)
  }

  async request(method, path, { query, body, timeoutMs } = {}) {
    const search = new URLSearchParams()
    for (const [key, value] of Object.entries(query || {})) {
      if (value === undefined || value === null || String(value) === '') continue
      search.set(key, String(value))
    }
    const suffix = search.toString() ? '?' + search.toString() : ''
    const response = await fetch(this.baseUrl + path + suffix, {
      method,
      headers: body === undefined ? undefined : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs ?? this.timeoutMs),
    })
    const data = await response.json().catch(() => ({ ok: false, error: '核心服务返回非 JSON' }))
    if (!response.ok || (data && data.ok === false)) {
      throw new Error(String((data && data.error) || ('核心服务 HTTP ' + response.status)))
    }
    return data
  }

  async get(path, query, timeoutMs) {
    return this.request('GET', path, { query, timeoutMs })
  }

  async post(path, body, timeoutMs) {
    return this.request('POST', path, { body: body || {}, timeoutMs })
  }

  async fishContexts() {
    return this.get('/api/core/fish-context', undefined, 10000)
  }

  async read(payload, timeoutMs) {
    return this.post('/api/core/read', payload, timeoutMs ?? 40000)
  }

  async render(payload, timeoutMs) {
    const data = await this.post('/api/core/render', payload, timeoutMs ?? 30000)
    return String(data.text || '')
  }

  async room(payload, timeoutMs) {
    return this.post('/api/core/room', payload, timeoutMs ?? 30000)
  }

  async antiba(payload, timeoutMs) {
    return this.post('/api/core/antiba/check', payload, timeoutMs ?? 10000)
  }

  async adminGet(view, fishId) {
    return this.get('/api/ghc-life-admin', { view, fish: fishId || '' })
  }

  async adminPost(body) {
    return this.post('/api/ghc-life-admin', body, 60000)
  }

  async text(section, key, values) {
    return this.render({ action: 'text', section: section || '', key: key || '', values: values || {} })
  }

  async sessionTitle(roomId, roomName) {
    return this.render({ action: 'session-title', roomId: roomId || '', roomName: roomName || '' })
  }

  async modelCenter() {
    const data = await this.adminGet('model')
    return data && typeof data.model === 'object' && data.model ? data.model : {}
  }
}
