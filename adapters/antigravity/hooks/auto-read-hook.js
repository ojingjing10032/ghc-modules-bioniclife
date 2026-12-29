#!/usr/bin/env node
/**
 * Antigravity PreInvocation Hook：通过公共核心读取未读合并视图（自动读取/回想/失败文案均由核心生成）。
 */
import { CoreApi } from '../../../core/core-api.js'
import { hasLifeMarker } from '../../../core/room-bridge.js'
import { resolveBionicEnv } from '../env.js'
import { emit, readStdin } from './_io.js'

async function main() {
  const input = await readStdin()
  if (Number(input.invocationNum || 0) !== 0) {
    emit({})
    return
  }
  const lastUserInput = String(input.lastUserInput || '')
  const env = resolveBionicEnv()
  const fish = await env.resolveFishForContext({
    conversationId: input.conversationId,
    cwd: input.cwd,
    workspacePaths: input.workspacePaths,
  })
  const hasMarker = hasLifeMarker(lastUserInput)
  if (!hasMarker && !fish) {
    emit({})
    return
  }
  const api = new CoreApi(env.coreUrl)
  const limit = Math.max(1, Math.floor(Number(process.env.GHC_AUTO_READ_LIMIT) || 40))
  const baseDays = Math.max(1, Math.min(14, Math.floor(Number(process.env.GHC_AUTO_READ_DAYS) || 3)))
  const timeoutMs = Math.max(200, Number(process.env.GHC_AUTO_READ_TIMEOUT_MS) || 3000)
  try {
    const view = await api.read({
      fishId: fish ? fish.uuid : '',
      sessionId: String(input.conversationId || ''),
      rawText: lastUserInput,
      cwd: String(input.cwd || ''),
      limit,
      baseDays,
      timeoutMs: Math.max(timeoutMs, 1500),
    }, timeoutMs + 5000)
    if (!view || view.kind === 'skip' || !view.block) {
      emit({})
      return
    }
    if (view.channelId && view.nextSince && view.fishId) {
      await api.room({ action: 'mark', fishId: view.fishId, channel: view.channelId, since: view.nextSince }).catch(() => {})
    }
    emit({
      injectSteps: [
        { systemMessage: { systemMessage: String(view.block).trim() } },
      ],
    })
  } catch {
    emit({})
  }
}

main().catch(() => emit({}))
