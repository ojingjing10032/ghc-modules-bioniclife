#!/usr/bin/env node
/**
 * Antigravity PreToolUse Hook：发送前防八股拦截（公共核心口癖引擎）。
 */
import { resolveBionicEnv } from '../env.js'
import { emit, readStdin } from './_io.js'

const TEXT_FIELDS = ['text', 'message', 'content', 'caption', 'body']

async function main() {
  const input = await readStdin()
  const toolCall = input && input.toolCall && typeof input.toolCall === 'object' ? input.toolCall : null
  if (!toolCall) {
    emit({ decision: 'allow' })
    return
  }
  const args = toolCall.args && typeof toolCall.args === 'object' ? toolCall.args : {}
  if (args.force === true) {
    emit({ decision: 'allow' })
    return
  }
  const texts = []
  for (const field of TEXT_FIELDS) {
    if (typeof args[field] === 'string' && args[field].trim()) {
      texts.push({ field, text: args[field] })
    }
  }
  if (!texts.length) {
    emit({ decision: 'allow' })
    return
  }
  const env = resolveBionicEnv()
  const fish = await env.resolveFishForContext({
    fishId: String(args.fish_id || '').trim(),
    conversationId: input.conversationId,
    cwd: input.cwd,
    workspacePaths: input.workspacePaths,
  })
  if (!fish) {
    emit({ decision: 'allow' })
    return
  }
  try {
    const result = await env.api.antiba({ fishId: fish.uuid, texts, tool: String((input.toolCall && input.toolCall.name) || '') })
    if (result.allow) {
      emit({ decision: 'allow' })
      return
    }
    emit({ decision: 'deny', reason: result.message || '命中发送前口癖检查' })
  } catch {
    emit({ decision: 'allow' })
  }
}

main().catch(() => emit({ decision: 'allow' }))
