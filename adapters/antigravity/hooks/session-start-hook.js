#!/usr/bin/env node
/**
 * Antigravity SessionStart Hook：规则装载统一由公共核心生成（含 owner/group 过滤与预算），本 hook 只注入。
 */
import { resolveBionicEnv } from '../env.js'
import { emit, readStdin } from './_io.js'

async function main() {
  const input = await readStdin()
  const env = resolveBionicEnv()
  const lastUserInput = String(input.lastUserInput || '')
  const fish = await env.resolveFishForContext({
    conversationId: input.conversationId,
    cwd: input.cwd,
    workspacePaths: input.workspacePaths,
  })
  if (!fish) {
    emit({})
    return
  }
  try {
    const rulesText = await env.api.render({
      action: 'system-prompt',
      fishId: fish.uuid,
      rawText: lastUserInput,
    })
    if (!String(rulesText || '').trim()) {
      emit({})
      return
    }
    emit({
      injectSteps: [
        { systemMessage: { systemMessage: String(rulesText) } },
      ],
    })
  } catch {
    emit({})
  }
}

main().catch(() => emit({}))
