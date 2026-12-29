import { appendFileSync, mkdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join as joinPath } from 'node:path'
import { deepFreeze } from '@deepseek-ai/dsh-util-values'

const REDACTED = '[这段内容因平台内容审核被移除]'
const IMAGE_REDACTED = '[图片因平台内容审核被移除；不要再读取或描述这张图]'

// 官方记录入口：事件自动带 ignorable 标记，旧内核/无插件时安全忽略，不会被拒绝加载
// 0.3+ 宿主把 appendPluginRecord 移到了 dsh-session-store；0.2.x 仍在 dsh-session，两处都试
let appendPluginRecord = null
try {
  const sessionModule = await import('@deepseek-ai/dsh-session')
  if (typeof sessionModule.appendPluginRecord === 'function') appendPluginRecord = sessionModule.appendPluginRecord
} catch { /* 宿主未暴露 dsh-session */ }
if (!appendPluginRecord) {
  try {
    const storeModule = await import('@deepseek-ai/dsh-session-store')
    if (typeof storeModule.appendPluginRecord === 'function') appendPluginRecord = storeModule.appendPluginRecord
  } catch { /* 宿主未暴露 dsh-session-store */ }
}

export const name = 'ghc-moderation-guard'

const LOG_FILE = joinPath(homedir(), '.dsh', 'ghc-modules-bioniclife', 'logs', 'moderation-guard.log')

function log(message) {
  try {
    mkdirSync(dirname(LOG_FILE), { recursive: true })
    appendFileSync(LOG_FILE, new Date().toISOString() + ' ' + message + '\n')
  } catch { /* 诊断日志失败不影响主流程 */ }
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isIndex(value) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

// 识别：先分层（请求被拒=输入 / 流内截断=输出），再看审核特征；不依赖单一平台文案
function classify(failure) {
  if (!failure) return null
  const lower = String(failure.message || '').toLowerCase()
  const output = failure.code === 'PI_AI_ERROR'
    && (lower.includes('finish_reason') || lower.includes('content_filter') || lower.includes('output data'))
  if (output) return 'output'
  const rejected = failure.code === 'INVALID_REQUEST' || failure.status === 400 || lower.includes('400')
  const moderation = lower.includes('data_inspection') || lower.includes('content_policy')
    || lower.includes('content_filter') || lower.includes('safety system')
    || lower.includes('inappropriate content') || lower.includes('moderation')
  if (!rejected || !moderation) return null
  if (lower.includes('input image')) return 'image'
  if (lower.includes('input text')) return 'text'
  return 'input'
}

// 持久化遮蔽：plugin:ghc/redact 在派生历史时把选中文本块整段替换为占位（原文保留在会话日志）
const redactProjection = {
  type: 'plugin:ghc/redact',
  project(event, context) {
    const data = event.data
    if (!isRecord(data) || !Array.isArray(data.targets) || data.targets.length === 0) {
      throw new Error('bionic/redact: data must contain a nonempty targets array')
    }
    const messages = new Map()
    const nodes = new Set(context.nodes)
    for (const target of data.targets) {
      if (!isRecord(target) || !isIndex(target.seq) || !isIndex(target.block)) {
        throw new Error('bionic/redact: each target must contain seq and block indexes')
      }
      const seq = target.seq
      if (!nodes.has(seq)) throw new Error('plugin:ghc/redact: target seq ' + seq + ' is not a current surface node')
      const source = context.events[seq - context.baseSeq]
      if (!source || (source.type !== 'user/message' && source.type !== 'tool/result' && source.type !== 'assistant/message')) {
        throw new Error('plugin:ghc/redact: target seq ' + seq + ' must be user/tool/assistant message')
      }
      const message = messages.get(seq)
        || context.messages.get(seq)
        || (source.type === 'user/message' ? source.data : source.data.message)
      if (!isRecord(message) || !Array.isArray(message.content)) continue
      const blockIndex = target.block
      const block = message.content[blockIndex]
      if (!isRecord(block) || (block.type !== 'text' && block.type !== 'reasoning' && block.type !== 'tool-call' && block.type !== 'image')) {
        throw new Error('plugin:ghc/redact: block ' + blockIndex + ' of seq ' + seq + ' is not a redactable block')
      }
      if (block.type === 'image') {
        const content = message.content.slice()
        content[blockIndex] = { type: 'text', text: IMAGE_REDACTED }
        messages.set(seq, deepFreeze({ ...message, content }))
        continue
      }
      if (block.type === 'tool-call') {
        if (String(block.arguments || '') === '{}') continue
        const content = message.content.slice()
        content[blockIndex] = { ...block, arguments: '{}' }
        messages.set(seq, deepFreeze({ ...message, content }))
        continue
      }
      if (String(block.text || '').includes(REDACTED)) continue
      const content = message.content.slice()
      content[blockIndex] = block.type === 'reasoning'
        ? { ...block, text: REDACTED }
        : { type: 'text', text: REDACTED }
      messages.set(seq, deepFreeze({ ...message, content }))
    }
    return messages
  }
}

function findTextBlock(session) {
  const messages = session.deriveMessages()
  const nodes = session.surface.nodes
  const count = Math.min(messages.length, nodes.length)
  let toolCall = null
  for (let i = count - 1; i >= 0; i -= 1) {
    const message = messages[i]
    if (!message || message.role === 'system') continue
    const content = message.content
    if (!Array.isArray(content)) continue
    for (let b = content.length - 1; b >= 0; b -= 1) {
      const block = content[b]
      if (!block) continue
      if (block.type === 'text' || block.type === 'reasoning') {
        const text = String(block.text || '')
        if (!text.trim()) continue
        if (text.includes(REDACTED)) continue
        return { seq: nodes[i], block: b }
      }
      if (block.type === 'tool-call' && !toolCall) {
        const args = String(block.arguments || '')
        if (args.trim() && args.trim() !== '{}') toolCall = { seq: nodes[i], block: b }
      }
    }
  }
  return toolCall
}

function findImageBlock(session) {
  const messages = session.deriveMessages()
  const nodes = session.surface.nodes
  const count = Math.min(messages.length, nodes.length)
  for (let i = count - 1; i >= 0; i -= 1) {
    const message = messages[i]
    if (!message) continue
    const content = message.content
    if (!Array.isArray(content)) continue
    for (let b = content.length - 1; b >= 0; b -= 1) {
      const block = content[b]
      if (block && block.type === 'image' && block.offloaded !== true) return { seq: nodes[i], block: b }
    }
  }
  return null
}

export function apply(ctx) {
  log('apply: sessions=' + !!ctx.sessions + ' register=' + typeof (ctx.sessions && ctx.sessions.registerMessageProjection) + ' append=' + (appendPluginRecord ? 'ready' : 'missing'))
  try {
    ctx.sessions.registerMessageProjection(redactProjection)
    log('projection registered')
  } catch (error) {
    log('register projection failed: ' + String((error && error.stack) || error))
  }
  const attempts = new Map()
  ctx.on('agent/request-error', ({ agent, turn, step, failure, signal }, next) => {
    if (!failure || (signal && signal.aborted)) return next()
    const kind = classify(failure)
    log('error code=' + failure.code + ' kind=' + kind + ' msg=' + String(failure.message || '').slice(0, 140))
    if (!kind) return next()
    const session = agent && agent.session
    if (!session || typeof session.deriveMessages !== 'function') return next()
    const key = String(session.id || '') + ':' + turn + ':' + step + ':' + kind
    const count = (attempts.get(key) || 0) + 1
    attempts.set(key, count)
    if (attempts.size > 2000) attempts.clear()
    try {
      if (kind === 'image' || kind === 'input' || kind === 'output') {
        const image = findImageBlock(session)
        if (image) {
          if (!appendPluginRecord) {
            log('appendPluginRecord unavailable, skip image redact')
            return next()
          }
          appendPluginRecord(session, 'plugin:ghc/redact', { targets: [{ seq: image.seq, block: image.block }] })
          log('redact image seq=' + image.seq + ' block=' + image.block)
          return Promise.resolve({ kind: 'retry' })
        }
      }
      if (kind === 'output' && count <= 1) {
        log('output retry without action')
        return Promise.resolve({ kind: 'retry' })
      }
      const target = findTextBlock(session)
      if (target) {
        if (!appendPluginRecord) {
          log('appendPluginRecord unavailable, skip text redact')
          return next()
        }
        appendPluginRecord(session, 'plugin:ghc/redact', { targets: [{ seq: target.seq, block: target.block }] })
        const echoed = session.deriveMessages()
        const nodes = session.surface.nodes
        const index = nodes.indexOf(target.seq)
        const message = index >= 0 ? echoed[index] : null
        const block = message && Array.isArray(message.content) ? message.content[target.block] : null
        log('redact seq=' + target.seq + ' block=' + target.block + ' applied=' + String(block && (block.text || block.arguments) || '').slice(0, 60))
        return Promise.resolve({ kind: 'retry' })
      }
    } catch (error) {
      log('guard action failed: ' + String((error && error.stack) || error))
    }
    return next()
  })
}
