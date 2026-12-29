import { execFile } from 'node:child_process'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { promisify } from 'node:util'

const execFileP = promisify(execFile)
const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i

/**
 * Antigravity 宿主会话原语客户端：
 * - ConversationService（Connect HTTP+JSON）：创建/查询/重命名/归档会话；
 * - agentapi CLI（Sidecar 自动注入 PATH）：向已有会话发送消息、无 LS 环境变量时兜底创建会话；
 * - agy CLI（可选兜底）：独立进程无 agentapi 时通过 `agy -p --conversation` 驱动会话。
 */
export class AntigravityHostClient {
  constructor(options = {}) {
    this.lsAddress = String(options.lsAddress || process.env.ANTIGRAVITY_LS_ADDRESS || '').trim()
    this.csrfToken = String(options.csrfToken || process.env.ANTIGRAVITY_CSRF_TOKEN || '').trim()
    this.projectId = String(options.projectId || process.env.ANTIGRAVITY_PROJECT_ID || '').trim()
    this.agentApiExe = String(options.agentApiExe || process.env.ANTIGRAVITY_AGENTAPI_EXE || '').trim()
    this.agentApiBin = String(options.agentApiBin || process.env.GHC_AGY_AGENTAPI || 'agentapi').trim()
    this.agyCliBin = String(options.agyCliBin || process.env.GHC_AGY_CLI || 'agy').trim()
    this.eventsDir = String(options.eventsDir || process.env.GHC_AGY_EVENTS_DIR || '').trim()
    this.defaultModel = String(options.defaultModel || process.env.GHC_AGY_MODEL || '').trim()
    this.log = typeof options.log === 'function' ? options.log : () => {}
  }

  hasConversationService() {
    return Boolean(this.lsAddress && this.csrfToken)
  }

  async rpc(method, body = {}, timeoutMs = 15000) {
    if (!this.hasConversationService()) {
      throw new Error('ConversationService 不可用（缺少 ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN）')
    }
    const url = `http://${this.lsAddress}/product.v1.ConversationService/${method}`
    const response = await fetch(url, {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        'connect-protocol-version': '1',
        'x-antigravity-csrf-token': this.csrfToken,
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    })
    const text = await response.text()
    let data = null
    try { data = text ? JSON.parse(text) : null } catch { /* non-json */ }
    if (!response.ok) {
      const detail = (data && (data.message || data.error)) || text.slice(0, 240)
      const error = new Error(`ConversationService.${method} HTTP ${response.status}: ${detail}`)
      error.status = response.status
      error.code = (data && data.code) || ''
      throw error
    }
    return data || {}
  }

  async runBin(bin, args, timeoutMs = 30000) {
    try {
      const result = await execFileP(bin, args, {
        timeout: timeoutMs,
        maxBuffer: 16 * 1024 * 1024,
        windowsHide: true,
        env: process.env,
      })
      return { ok: true, code: 0, stdout: String(result.stdout || ''), stderr: String(result.stderr || '') }
    } catch (error) {
      if (typeof error.code === 'number') {
        return { ok: false, code: error.code, stdout: String(error.stdout || ''), stderr: String(error.stderr || '') }
      }
      return { ok: false, code: -1, stdout: '', stderr: String((error && error.message) || error) }
    }
  }

  extractUuidFromOutput(stdout, stderr) {
    const combined = `${stdout || ''}\n${stderr || ''}`
    const match = combined.match(UUID_RE)
    return match ? match[0] : ''
  }

  latestEventConversationId(sinceMs) {
    if (!this.eventsDir) return ''
    try {
      const files = readdirSync(this.eventsDir)
        .filter((name) => name.endsWith('.json'))
        .map((name) => {
          const full = join(this.eventsDir, name)
          return { full, mtimeMs: statSync(full).mtimeMs }
        })
        .filter((item) => item.mtimeMs >= sinceMs - 1000)
        .sort((a, b) => b.mtimeMs - a.mtimeMs)
      for (const file of files.slice(0, 5)) {
        const raw = readFileSync(file.full, 'utf8')
        try {
          const parsed = JSON.parse(raw)
          const id = parsed.conversationId || parsed.conversation_id || (parsed.conversation && parsed.conversation.id) || ''
          if (id) return String(id)
        } catch {
          const match = raw.match(UUID_RE)
          if (match) return match[0]
        }
      }
    } catch { /* ignore */ }
    return ''
  }

  async runAgentApi(subArgs, timeoutMs = 30000) {
    if (this.agentApiExe) {
      return this.runBin(this.agentApiExe, ['agentapi', ...subArgs], timeoutMs)
    }
    return this.runBin(this.agentApiBin, subArgs, timeoutMs)
  }

  async createSession({ title = '', model = '', tags = [], prompt = '' } = {}) {
    const resolvedModel = String(model || this.defaultModel || '').trim()
    if (this.hasConversationService()) {
      const payload = {}
      if (this.projectId) payload.projectId = this.projectId
      if (title) payload.title = title
      if (resolvedModel) payload.model = resolvedModel
      if (Array.isArray(tags) && tags.length) payload.tags = tags
      if (prompt) payload.prompt = [{ text: prompt }]
      const data = await this.rpc('CreateConversation', payload)
      const id = String((data && data.conversation && data.conversation.id) || '').trim()
      if (!id) throw new Error('CreateConversation 未返回 conversation.id')
      return id
    }

    const startedAt = Date.now()
    const args = ['new-conversation']
    if (resolvedModel) args.push(`--model=${resolvedModel}`)
    if (title) args.push(`--title=${title}`)
    if (prompt) args.push(prompt)
    const result = await this.runAgentApi(args, 30000)
    if (!result.ok) {
      throw new Error(`agentapi new-conversation 失败 (exit ${result.code}): ${(result.stderr || result.stdout).slice(0, 300)}`)
    }
    const id = this.extractUuidFromOutput(result.stdout, result.stderr) || this.latestEventConversationId(startedAt)
    if (!id) {
      throw new Error(`agentapi new-conversation 成功但未解析到 conversationId: ${result.stdout.slice(0, 200)}`)
    }
    return id
  }

  async sendPrompt({ conversationId, prompt, model = '', timeoutMs = 30000 } = {}) {
    const id = String(conversationId || '').trim()
    if (!id) throw new Error('conversationId required')
    const text = String(prompt || '')
    const resolvedModel = String(model || '').trim()

    const args = ['send-message', '--as-user']
    if (resolvedModel) args.push(`--model=${resolvedModel}`)
    args.push(id, text)
    let result = await this.runAgentApi(args, timeoutMs)
    if (!result.ok && /unknown flag|flag provided but not defined|as-user|only available to sidecars/i.test(result.stderr)) {
      result = await this.runAgentApi(['send-message', id, text], timeoutMs)
    }
    if (result.ok) return { ok: true, via: 'agentapi' }

    if (result.code === -1) {
      const cli = await this.runBin(this.agyCliBin, ['-p', text, '--conversation', id, '--output-format', 'json'], Math.max(timeoutMs, 120000))
      if (cli.ok) return { ok: true, via: 'agy-cli' }
      throw new Error(`发送消息失败（agentapi 与 agy 均不可用）：agentapi=${result.stderr}; agy=${cli.stderr}`)
    }
    const err = new Error(`agentapi send-message 失败 (exit ${result.code}): ${(result.stderr || result.stdout).slice(0, 300)}`)
    err.code = /not[- ]found|no such|404/i.test(result.stderr + ' ' + result.stdout) ? 'not-found' : ''
    throw err
  }

  async getConversation(conversationId) {
    if (!this.hasConversationService()) return null
    try {
      return await this.rpc('GetConversation', { conversationId: String(conversationId) }, 8000)
    } catch {
      return null
    }
  }

  async getRunState(conversationId) {
    const conv = await this.getConversation(conversationId)
    return String((conv && conv.state && conv.state.runState) || 'UNKNOWN')
  }

  async isArchived(conversationId) {
    const conv = await this.getConversation(conversationId)
    return Boolean(conv && conv.annotations && conv.annotations.archived)
  }

  async renameSession(conversationId, title) {
    if (!this.hasConversationService() || !conversationId || !title) return false
    try {
      await this.rpc('UpdateConversation', {
        conversationId: String(conversationId),
        annotations: { title: String(title) },
      }, 8000)
      return true
    } catch (error) {
      this.log('rename failed ' + conversationId + ': ' + String((error && error.message) || error))
      return false
    }
  }

  async archiveSession(conversationId) {
    if (!this.hasConversationService() || !conversationId) return false
    try {
      await this.rpc('UpdateConversation', {
        conversationId: String(conversationId),
        annotations: { archived: true },
      }, 8000)
      return true
    } catch (error) {
      this.log('archive failed ' + conversationId + ': ' + String((error && error.message) || error))
      return false
    }
  }

  async waitForIdle(conversationId, timeoutMs = 120000) {
    if (!this.hasConversationService()) return 'unknown'
    const deadline = Date.now() + Math.max(5000, Number(timeoutMs) || 120000)
    await new Promise((resolve) => setTimeout(resolve, 600))
    while (Date.now() < deadline) {
      const state = await this.getRunState(conversationId)
      if (state === 'RUN_STATE_IDLE') return 'idle'
      if (state === 'UNKNOWN') return 'unknown'
      await new Promise((resolve) => setTimeout(resolve, 1200))
    }
    return 'timeout'
  }
}
