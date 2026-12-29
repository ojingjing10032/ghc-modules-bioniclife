import { readFile } from 'node:fs/promises'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { CoreApi } from '../../core/core-api.js'
import { INTERNAL, hasLifeMarker } from '../../core/room-bridge.js'

export const name = 'ghc-auto-read'

const IMAGE_TYPES = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif' }
const preloadedImages = new WeakMap()

function log(ctx, level, message) {
  try {
    const logger = ctx && ctx.logger
    if (logger && typeof logger[level] === 'function') logger[level]('[auto-read] ' + message)
    else console.error('[auto-read] ' + message)
  } catch {}
}

function messageText(message) {
  const content = message && message.content
  if (typeof content === 'string') return content
  if (Array.isArray(content)) return content.filter((item) => item && item.type === 'text').map((item) => String(item.text || '')).join('')
  return ''
}

function mergedContent(message, block, imageBlocks = []) {
  const content = message && message.content
  if (typeof content === 'string') return [{ type: 'text', text: content + block }, ...imageBlocks]
  if (Array.isArray(content)) return [...content, { type: 'text', text: block }, ...imageBlocks]
  return [{ type: 'text', text: block }, ...imageBlocks]
}

function imageMediaTypeOf(filePath) {
  const match = /\.[^.\/\\]+$/.exec(String(filePath || ''))
  return match ? IMAGE_TYPES[match[0].toLowerCase()] : undefined
}

async function routeSupportsImages(ctx, agent) {
  try {
    const session = agent && agent.session
    const header = session && typeof session.requestHeader === 'function' ? session.requestHeader() : null
    const routed = header && header.config ? header.config : null
    const provider = routed && routed.provider !== undefined ? routed.provider : agent && agent.options ? agent.options.provider : undefined
    const model = routed && routed.model !== undefined ? routed.model : agent && agent.options ? agent.options.model : undefined
    const llm = ctx && typeof ctx.get === 'function' ? ctx.get('llm') : undefined
    if (provider === undefined || model === undefined || !llm || typeof llm.resolveModelInfo !== 'function') return false
    const info = await llm.resolveModelInfo(provider, model)
    return !!info && Array.isArray(info.inputModalities) && info.inputModalities.includes('image')
  } catch {
    return false
  }
}

async function preloadImageBlocks(ctx, agent, view) {
  const items = view && Array.isArray(view.preloadImages) ? view.preloadImages : []
  if (!items.length) return []
  const attachments = ctx && typeof ctx.get === 'function' ? ctx.get('attachments') : undefined
  if (!attachments || typeof attachments.saveImage !== 'function') return []
  if (!(await routeSupportsImages(ctx, agent))) {
    log(ctx, 'warn', 'preload skipped: current route does not support image input')
    return []
  }
  const target = agent && agent.session
  let seen = target && typeof target === 'object' ? preloadedImages.get(target) : null
  if (target && typeof target === 'object' && !seen) {
    seen = new Set()
    preloadedImages.set(target, seen)
  }
  const blocks = []
  for (const item of items) {
    const key = String((item && (item.key || item.path)) || '')
    const filePath = String((item && item.path) || '')
    const mediaType = imageMediaTypeOf(filePath)
    if (!key || !filePath || !mediaType || (seen && seen.has(key))) continue
    try {
      const limits = attachments.imageLimits
      if (limits && Array.isArray(limits.mediaTypes) && !limits.mediaTypes.includes(mediaType)) continue
      const data = await readFile(filePath)
      const name = String((item && item.name) || '').trim()
      const ref = await attachments.saveImage({ data, mediaType, ...(name ? { name } : {}) })
      if (!ref || !ref.attachmentId) continue
      blocks.push({ type: 'image', attachment: ref })
      if (seen) seen.add(key)
      log(ctx, 'info', 'preload image=' + (name || filePath) + ' bytes=' + data.length)
    } catch (error) {
      log(ctx, 'warn', 'preload image failed ' + filePath + ': ' + String(error && error.message || error))
    }
  }
  return blocks
}

function markWhenAdmitted(ctx, agent, message, api, fishId, channelId, since) {
  if (!since || !message || !message.id) return
  const target = agent && agent.session
  const targetId = String(target && target.id || '')
  let timer = null
  let handle = null
  handle = ctx.on('session/event', (session, event) => {
    if (targetId ? String(session && session.id || '') !== targetId : session !== target) return
    if (!event || event.type !== 'user/message') return
    const admitted = event.data
    if (!admitted || String(admitted.id || '') !== String(message.id)) return
    if (timer) clearTimeout(timer)
    if (typeof handle === 'function') handle()
    else if (handle && typeof handle.dispose === 'function') handle.dispose()
    api.room({ action: 'mark', fishId, channel: channelId, since }).catch((error) => log(ctx, 'warn', 'mark failed channel=' + channelId + ': ' + String(error && error.message || error)))
  })
  timer = setTimeout(() => {
    if (typeof handle === 'function') handle()
    else if (handle && typeof handle.dispose === 'function') handle.dispose()
  }, 15000)
  if (timer && typeof timer.unref === 'function') timer.unref()
}

function fishRootFromAgent(agent) {
  const session = agent && agent.session
  return String((session && session.header && session.header.cwd) || (session && session.meta && session.meta.cwd) || '').replace(/\\/g, '/')
}

export function apply(ctx, config = {}) {
  if (config.enabled === false) return
  const coreUrl = String(config.coreUrl || process.env.GHC_CORE_URL || 'http://127.0.0.1:' + String(process.env.GHC_CORE_PORT || 6196)).replace(/\/+$/, '')
  const api = new CoreApi(coreUrl)
  const limit = Math.max(1, Math.floor(Number(config.limit) || 40))
  const baseDays = Math.max(1, Math.min(14, Math.floor(Number(config.days) || 3)))
  const timeoutMs = Math.max(100, Number(config.timeoutMs) || 1500)

  ctx.on('agent/pre-step', async (payload, next) => {
    const decision = await next()
    if (!decision || decision.kind === 'reject') return decision
    const agent = payload && payload.agent
    const sessionId = String(agent && (agent.id || (agent.session && agent.session.id)) || '')
    const messages = Array.isArray(decision.messages) ? decision.messages : []
    let index = -1
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      const candidate = messages[i]
      if (!candidate || !candidate.source || candidate.source.kind !== 'user') continue
      index = i
      break
    }
    if (index < 0) return decision
    const rawText = messageText(messages[index])
    if (!hasLifeMarker(rawText) && (sessionId.startsWith('fish-sub-') || rawText.includes(INTERNAL))) return decision
    try {
      const view = await api.read({
        sessionId,
        rawText,
        cwd: fishRootFromAgent(agent),
        limit,
        baseDays,
        timeoutMs: Math.max(timeoutMs, 1500),
      }, timeoutMs + 5000)
      if (!view || view.kind === 'skip' || !view.block) return decision
      const imageBlocks = await preloadImageBlocks(ctx, agent, view)
      const merged = createUserMessage({
        content: mergedContent(messages[index], String(view.block), imageBlocks),
        source: messages[index].source || { kind: view.kind === 'plain' ? 'user' : 'auto-read' }
      })
      const nextMessages = messages.slice()
      nextMessages[index] = merged
      if (view.channelId && view.nextSince) {
        try {
          const fishId = String(view.fishId || '')
          if (fishId) markWhenAdmitted(ctx, agent, merged, api, fishId, view.channelId, view.nextSince)
        } catch (markError) {
          log(ctx, 'warn', 'mark listener failed: ' + String(markError && markError.message || markError))
        }
      }
      log(ctx, 'info', 'read kind=' + view.kind + ' channel=' + view.channelId + ' shown=' + String(view.data && view.data.events ? view.data.events.length : 0) + ' images=' + String(imageBlocks.length))
      return { ...decision, messages: nextMessages }
    } catch (error) {
      log(ctx, 'warn', 'read failed: ' + String(error && error.message || error))
      return decision
    }
  })
}
