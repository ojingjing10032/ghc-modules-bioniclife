/**
 * life-bridge 0.13.2：房间多会话；标题以云端房间记录为唯一权威源；会话损坏自动重建兜底。
 * 网络壳在 core/turn-server.js，宿主共用房间桥在 core/room-bridge.js（核心 HTTP 渲染/房间操作）；
 * 本文件只做 DSH 会话驱动。
 * 房间=订阅边界：主会话默认接话+副会话(长任务,订阅)+子代理(短任务,不订阅)。主副=软规则。
 * 重建两相：归档∥新建(必须成功,重试)；新会话恢复关系卡记忆。异步不阻塞。
 * 命名=房间名-XXX。self 只读不wake；只投本房间。工作区按鱼数据根隔离。
 * 状态在鱼根 data/<uuid>/state/dsh-bridge/，不写同步人生数据根。
 */
import { randomUUID } from 'node:crypto'
import { appendFileSync, mkdirSync } from 'node:fs'
import { channelOf, hasLifeMarker, normalizeRoom, platformOf, RoomCore, sessionIdAscii } from '../../core/room-bridge.js'
import { createTurnServer } from '../../core/turn-server.js'

export const name = 'life-bridge'
export const inject = ['agents']

export function apply(ctx, config = {}) {
  const promptSignal = new AbortController().signal
  const logDir = String(config.logDir || '')
  if (logDir) { try { mkdirSync(logDir, { recursive: true }) } catch {} }
  const blog = (msg) => {
    console.error('[life-bridge] ' + msg)
    if (logDir) { try { appendFileSync(logDir + '/life-bridge.log', new Date().toISOString() + ' ' + msg + '\n') } catch {} }
  }
  const port = Number(config.port || 6197)
  const preset = String(config.preset || 'standard')
  const DEFAULT_ROOM_PERMISSION = 'danger-full-access'
  const platformId = String(config.platformId || 'unknown')
  const coreUrl = String(config.coreUrl || process.env.GHC_CORE_URL || ('http://127.0.0.1:' + String(process.env.GHC_CORE_PORT || 6196))).replace(/\/+$/, '')
  const bridgeCore = new RoomCore({ coreUrl, platformId, stateSubdir: 'dsh-bridge' })

  async function roomPresetConfig() {
    let stored = null
    if (typeof config.readRoomPreset === 'function') {
      try { stored = await config.readRoomPreset() } catch {}
    }
    if (!stored || typeof stored !== 'object') stored = {}
    return {
      agent: String(stored.agent || '').trim() || preset,
      permission: String(stored.permission || '').trim() || DEFAULT_ROOM_PERMISSION,
    }
  }

  async function applyRoomPermission(sessionId, permissionPreset) {
    if (!sessionId || !permissionPreset) return
    const service = ctx.get('permissionPresets')
    if (!service || typeof service.set !== 'function') { blog('permission preset skipped: service unavailable'); return }
    const agent = ctx.agents.get(sessionId)
    if (!agent || !agent.session) { blog('permission preset skipped: agent missing ' + sessionId); return }
    try {
      service.set(agent.session, permissionPreset)
      blog('permission preset ' + permissionPreset + ' -> ' + sessionId)
    } catch (error) {
      blog('permission preset failed ' + sessionId + ': ' + (error && error.message ? error.message : error))
    }
  }
  const workspaceTitle = String(config.workspaceTitle || '').trim()

  async function fishOf(fishId) {
    if (typeof config.resolveFish !== 'function') throw new Error('鱼上下文解析器未配置')
    return await config.resolveFish(String(fishId || '').trim())
  }
  function storeOf(fish) {
    return bridgeCore.storeOf(fish)
  }
  function subsOf(fish, room) {
    return bridgeCore.subsOf(fish, room)
  }
  function requireCwd(fish) {
    if (!fish || !fish.dataRoot) throw new Error('鱼上下文缺少数据根：' + String((fish && fish.uuid) || ''))
    return fish.dataRoot
  }
  let readyResolve
  const ready = new Promise((resolve) => { readyResolve = resolve })
  if (typeof ctx.inject === 'function') { try { ctx.inject(['sessionController', 'workspaceRegistry'], () => readyResolve()) } catch { readyResolve() } } else readyResolve()
  const steerAfterMs = Number(config.steerAfterMs || 120000)
  const turnStart = new Map()
  const lastTurnEnd = new Map()
  const toolLog = new Map()
  const continueLeft = new Map()
  const steerLatch = new Set()
  const ctxSize = new Map()
  const firstResponse = new Map()
  const turnCalls = new Set()
  const workspaceStates = new Map()

  function workspaceStateOf(fish) {
    const key = String((fish && fish.uuid) || '')
    let state = workspaceStates.get(key)
    if (!state) {
      state = { workspace: null, workspaceRoot: '', workspacePromise: null, workspacePromiseRoot: '' }
      workspaceStates.set(key, state)
    }
    return state
  }

  async function centerRows() {
    const rows = await bridgeCore.modelRows()
    return rows.filter((r) => r.provider && r.model)
  }
  async function firstEnabledSelection() {
    const rows = await centerRows()
    const row = rows.find((r) => r.enabled) || rows[0] || {}
    return {
      provider: String(row.provider || '').trim(),
      model: String(row.model || '').trim(),
      reasoningEffort: String(row.reasoningEffort || '').trim(),
    }
  }
  async function selectionForRoom(fish, room, roomInfo = null) {
    const rows = await centerRows()
    if (!rows.length) return firstEnabledSelection()
    const info = roomInfo || await bridgeCore.roomInfo(fish, room)
    const number = Math.min(Math.max(1, Number(info && info.modelRow) || 1), rows.length)
    const row = rows[number - 1]
    if (!row || row.enabled === false) return firstEnabledSelection()
    return {
      provider: String(row.provider || '').trim(),
      model: String(row.model || '').trim(),
      reasoningEffort: String(row.reasoningEffort || '').trim(),
    }
  }
  async function rebuildThresholdFor(provider, model) {
    const rows = await centerRows()
    const row = rows.find((r) => r.provider === provider && r.model === model) || rows.find((r) => r.enabled) || rows[0]
    const v = Number(row && row.rebuildThresholdTokens)
    return Number.isFinite(v) && v > 0 ? v : 400000
  }
  ctx.on('session/event', (current, event) => {
    const id = String(current && current.id || '')
    if (!id) return
    if (event.type === 'turn/start') { turnStart.set(id, Date.now()); steerLatch.delete(id) }
    else if (event.type === 'turn/end') {
      turnStart.delete(id); steerLatch.delete(id)
      const reason = (event.data && event.data.reason) || null
      lastTurnEnd.set(id, { at: Date.now(), reason })
      const kind = reason && reason.kind
      if (kind === 'completed') continueLeft.delete(id)
      else if (kind) void scheduleAutoContinue(id, reason, event.seq)
      resolveFirstResponse(id, 'ended')
    }
    else if (event.type === 'assistant/message') {
      resolveFirstResponse(id, 'response')
      const u = event.data && event.data.usage
      if (u) ctxSize.set(id, (Number(u.cacheReadTokens) || 0) + (Number(u.inputTokens) || 0))
    }
    else if (event.type === 'tool/ptc-dispatch-start' && String(event.data && event.data.name || '').endsWith('world_read')) steerLatch.delete(id)
    if (String(event.type).startsWith('tool/')) {
      const list = toolLog.get(id) || []
      list.push(Date.now())
      if (list.length > 200) list.splice(0, list.length - 200)
      toolLog.set(id, list)
    }
  })

  async function retryLimit() {
    try {
      const value = Number((await bridgeCore.modelCenter()).chatRetry)
      if (Number.isFinite(value)) return Math.max(0, Math.min(5, Math.round(value)))
    } catch {}
    return 1
  }
  function managedSession(id) {
    return bridgeCore.managedAny(id)
  }
  async function scheduleAutoContinue(sessionId, reason, seq) {
    const kind = String(reason && reason.kind || '')
    const code = String(reason && reason.error && reason.error.code || '')
    if (kind !== 'error' || code === 'INVALID_REQUEST') { blog('auto-continue skipped session=' + sessionId + ' kind=' + kind + ' code=' + code); return }
    if (managedSession(sessionId) && turnCalls.has(sessionId)) { blog('room-managed auto-continue skipped (turn retry active) session=' + sessionId + ' kind=' + kind); return }
    const limit = await retryLimit()
    const left = continueLeft.has(sessionId) ? continueLeft.get(sessionId) : limit
    if (left <= 0) { blog('auto-continue exhausted ' + sessionId); return }
    blog('auto-continue scheduled session=' + sessionId + ' kind=' + kind + ' code=' + code + ' left=' + (left - 1))
    setTimeout(() => {
      const ctl = ctx.get('sessionController')
      if (!ctl) return
      void (async () => {
        const live = ctx.agents.get(sessionId)
        const inbox = live && live.inbox
        if (inbox && ((inbox.nextTurn && inbox.nextTurn.length) || (inbox.nextStep && inbox.nextStep.length))) { blog('auto-continue skipped (inbox pending) session=' + sessionId); return }
        if (live && live.status === 'running') { blog('auto-continue skipped (running) session=' + sessionId); return }
        const current = continueLeft.has(sessionId) ? continueLeft.get(sessionId) : limit
        if (current <= 0) { blog('auto-continue exhausted ' + sessionId); return }
        continueLeft.set(sessionId, current - 1)
        const text = await bridgeCore.turnRule(await bridgeCore.text('turn', 'continuePrompt').catch(() => '继续'))
        const requestId = 'life-continue-' + sessionId + '-' + String(seq ?? Date.now())
        ctl.prompt({ requestId, sessionId, mode: 'queue', content: [{ type: 'text', text }] }, promptSignal)
          .catch((e) => blog('auto-continue failed: ' + (e && e.message ? e.message : e)))
      })()
    }, 1500)
  }
  async function rewindReadSince(fish, room) {
    try {
      await bridgeCore.rewindReadSince(fish, room)
    } catch (e) {
      blog('readSince rewind failed ' + room + ': ' + (e && e.message ? e.message : e))
    }
  }
  function archived(id) {
    try { const r = ctx.get('workspaceRegistry'); const ids = r && r.archivedSessionIds; return Array.isArray(ids) && ids.some((x) => String(x) === String(id)) } catch { return false }
  }
  async function persistHost(fish, room, hostId) {
    if (hostId === room) return
    const ok = await bridgeCore.persistHost(fish, room, hostId)
    if (!ok) blog('host persist failed: ' + room)
  }

  async function applyWorkspaceTitle(target, title) {
    const next = String(title || '').trim()
    if (!target || !next || target.title === next || typeof target.setTitle !== 'function') return false
    try {
      await target.setTitle(next)
      blog('workspace title: ' + next)
      return true
    } catch (error) {
      blog('workspace title failed: ' + (error && error.message ? error.message : error))
      return false
    }
  }

  async function ensureWorkspace(fish) {
    const root = requireCwd(fish)
    const state = workspaceStateOf(fish)
    const fishName = String((fish && fish.name) || '').trim()
    if (state.workspace && state.workspaceRoot === root) {
      if (fishName) await applyWorkspaceTitle(state.workspace, fishName)
      return state.workspace
    }
    const registry = ctx.get('workspaceRegistry')
    if (!registry || typeof registry.create !== 'function') return null
    if (state.workspacePromise && state.workspacePromiseRoot === root) return state.workspacePromise
    state.workspacePromiseRoot = root
    state.workspacePromise = (async () => {
      try {
        const title = fishName || workspaceTitle || fish.uuid
        const created = await registry.create(root, title)
        if (requiredRoot(fish) !== root) return null
        if (fishName) await applyWorkspaceTitle(created, fishName)
        state.workspace = created
        state.workspaceRoot = root
        const persistence = ctx.get('sessionPersistence')
        const attach = async (id) => { const text = String(id || '').trim(); if (!text || archived(text)) return; try { await created.attachSession(text) } catch {} }
        if (persistence) {
          const snaps = await persistence.list()
          for (const s of snaps) {
            const id = String((s && (s.id || s.sessionId)) || '')
            const cwd = String((s && (s.cwd || (s.meta && s.meta.cwd) || (s.header && s.header.cwd))) || '')
            if (cwd && cwd.toLowerCase() === String(root).toLowerCase()) await attach(id)
          }
        }
        for (const list of Object.values(storeOf(fish)?.rooms() || {})) {
          for (const id of (Array.isArray(list) ? list : [])) { if (!String(id || '').startsWith('session-')) continue; await attach(id) }
        }
        blog('workspace ready: ' + title + ' @ ' + root)
        return created
      } catch (e) {
        blog('workspace ensure failed: ' + e.message)
        return null
      } finally {
        if (state.workspacePromiseRoot === root) state.workspacePromise = null
      }
    })()
    return state.workspacePromise
  }
  function requiredRoot(fish) {
    return String(fish && fish.dataRoot || '')
  }

  async function ensureFishSession(fish, sessionId, title) {
    await ready
    const root = requireCwd(fish)
    const ws = await ensureWorkspace(fish)
    const ctl = ctx.get('sessionController')
    if (!ctl) throw new Error('sessionController unavailable')
    const room = await roomPresetConfig()
    let created
    try {
      created = await ctl.create({ ...(sessionId ? { sessionId } : {}), cwd: root, agentPreset: room.agent })
    } catch (error) {
      if (!sessionId) throw error
      blog('session create fallback ' + sessionId + ': ' + error.message)
      created = await ctl.create({ cwd: root, agentPreset: room.agent })
    }
    const id = created.sessionId
    await applyRoomPermission(id, room.permission)
    if (ws && typeof ws.attachSession === 'function') { try { await ws.attachSession(id) } catch (e) { blog('attach failed: ' + e.message) } }
    if (title) { const t = ctx.get('sessionTitle'); const a = ctx.agents.get(id); if (t && typeof t.rename === 'function' && a) { try { await t.rename(a.session, title) } catch (e) { blog('rename failed: ' + e.message) } } }
    return id
  }

  async function resolveEffort(provider, model, effort) {
    const wanted = String(effort || '').trim()
    if (!wanted) return undefined
    const ctl = ctx.get('sessionController')
    if (!ctl || typeof ctl.modelCatalog !== 'function') return wanted
    try {
      const catalog = await ctl.modelCatalog()
      const group = ((catalog && catalog.groups) || []).find((item) => item.id === provider)
      const entry = group && (group.models || []).find((item) => item.id === model)
      if (!entry) return undefined
      const info = entry.reasoning
      if (!info || !Array.isArray(info.efforts) || !info.efforts.length) return undefined
      const ids = info.efforts.map((item) => String(item.id))
      if (ids.indexOf(wanted) >= 0) return wanted
      const fallback = info.defaultEffort && ids.indexOf(String(info.defaultEffort)) >= 0 ? String(info.defaultEffort) : undefined
      blog('reasoning effort ' + wanted + ' unsupported for ' + provider + '/' + model + ', use ' + (fallback || 'default'))
      return fallback
    } catch (error) {
      blog('model catalog failed, drop effort ' + wanted + ': ' + error.message)
      return undefined
    }
  }

  async function applySessionModel(sessionId, provider, model, resolved) {
    const ctl = ctx.get('sessionController')
    if (ctl && typeof ctl.selectModel === 'function') {
      try {
        await ctl.selectModel({ sessionId, provider, model, ...(resolved ? { reasoningEffort: resolved } : {}) })
        return
      } catch (e) { blog('session selectModel failed: ' + e.message) }
    }
    const a0 = ctx.agents.get(sessionId)
    if (a0 && a0.model && typeof a0.model.select === 'function') {
      try { await a0.model.select({ provider, model, reasoningEffort: resolved || undefined }) }
      catch (e) { blog('model select failed: ' + e.message) }
    }
  }

  async function selectSessionModel(sessionId, provider, model, effort) {
    if (!sessionId || !provider || !model) return
    const resolved = await resolveEffort(provider, model, effort)
    await applySessionModel(sessionId, provider, model, resolved)
  }

  async function alignSessionModel(sessionId, selection) {
    if (!sessionId || !sessionIdAscii(sessionId) || archived(sessionId)) return
    const provider = String((selection && selection.provider) || '').trim()
    const model = String((selection && selection.model) || '').trim()
    if (!provider || !model) return
    const wanted = String((selection && selection.reasoningEffort) || '').trim()
    const live = ctx.agents.get(sessionId)
    const current = live && live.model && typeof live.model.current === 'function' ? live.model.current() : null
    if (current && current.provider === provider && current.model === model && String(current.reasoningEffort || '').trim() === wanted) return
    const resolved = await resolveEffort(provider, model, wanted)
    if (current && current.provider === provider && current.model === model && String(current.reasoningEffort || '').trim() === String(resolved || '').trim()) return
    await applySessionModel(sessionId, provider, model, resolved)
  }

  function resolveFirstResponse(sessionId, value) {
    const waiters = firstResponse.get(sessionId)
    if (!waiters) return
    firstResponse.delete(sessionId)
    for (const settle of waiters) settle(value)
  }
  function waitFirstResponse(sessionId, timeoutMs = 180000) {
    return new Promise((resolve) => {
      let waiters = firstResponse.get(sessionId)
      if (!waiters) {
        waiters = new Set()
        firstResponse.set(sessionId, waiters)
      }
      let timer = null
      const settle = (value) => {
        clearTimeout(timer)
        waiters.delete(settle)
        if (!waiters.size && firstResponse.get(sessionId) === waiters) firstResponse.delete(sessionId)
        resolve(value)
      }
      timer = setTimeout(() => settle('timeout'), timeoutMs)
      waiters.add(settle)
    })
  }

  async function briefingOf(fish, sessionId, actorId, chatId, auto = true, roomKind = '', room = '', stripMarker = false) {
    return await bridgeCore.briefing(fish, {
      platformId: platformOf(room, platformId),
      sessionId,
      actorId,
      chatId,
      auto,
      roomKind,
      room,
      stripMarker,
    })
  }

  async function applyRoomTitle(sessionId, base) {
    const svc = ctx.get('sessionTitle')
    const agent = ctx.agents.get(sessionId)
    if (!svc || typeof svc.rename !== 'function' || !agent || !base) return
    let current = ''
    try { current = typeof svc.get === 'function' ? String(svc.get(agent.session) || '') : '' } catch {}
    const desired = base
    if (current === desired) return
    try {
      await Promise.race([svc.rename(agent.session, desired), new Promise((resolve) => setTimeout(resolve, 3000))])
      blog('session title: ' + desired)
    } catch (e) { blog('rename failed: ' + e.message) }
  }

  async function deliver(fish, sessionId, content, title, actorId, chatId, roomKind = '', selection = null, room = '') {
    const roomKey = String(room || '').trim() || channelOf(platformId, sessionId, chatId)
    const store = storeOf(fish)
    // 会话 id 必须是 ASCII：DSH 会把 session id 放进 LLM 请求头（ByteString），中文房名派生的 id 会让回合直接失败
    const needFreshSession = !sessionIdAscii(sessionId)
    if (needFreshSession) {
      sessionId = ''
    }
    const withBriefing = async () => {
      const brief = await bridgeCore.briefing(fish, {
        platformId: platformOf(roomKey, platformId),
        sessionId,
        actorId,
        chatId,
        auto: true,
        roomKind,
        room: roomKey,
        stripMarker: true,
      })
      return content.concat([{ type: 'text', text: brief }])
    }
    if (needFreshSession || archived(sessionId)) {
      const id = await ensureFishSession(fish, '', title)
      await persistHost(fish, roomKey, id)
      sessionId = id
      await rewindReadSince(fish, roomKey)
      const head = await selectionForRoom(fish, roomKey)
      const chosen = head.provider && head.model ? head : selection
      if (chosen) await selectSessionModel(sessionId, chosen.provider, chosen.model, chosen.reasoningEffort)
      content = await withBriefing()
      if (store) store.set(roomKey, [sessionId])
    }
    const ctl = ctx.get('sessionController')
    try {
      await ctl.prompt({ requestId: randomUUID(), sessionId, mode: 'queue', content }, promptSignal)
    } catch (error) {
      const code = String(error && error.code || '')
      const message = String(error && error.message || '')
      if (/corrupt/i.test(code + ' ' + message)) {
        blog('session corrupt, rebuilding ' + roomKey + ' old=' + sessionId + ': ' + message.slice(0, 160))
        sessionId = await rebuildRoom(fish, roomKey, sessionId, actorId)
        await ctl.prompt({ requestId: randomUUID(), sessionId, mode: 'queue', content }, promptSignal)
        return sessionId
      }
      if (!/not-found|belongs to|no record/i.test(code + ' ' + message)) throw error
      const id = await ensureFishSession(fish, sessionId, title)
      await persistHost(fish, roomKey, id)
      sessionId = id
      await rewindReadSince(fish, roomKey)
      const head = await selectionForRoom(fish, roomKey)
      const chosen = head.provider && head.model ? head : selection
      if (chosen) await selectSessionModel(sessionId, chosen.provider, chosen.model, chosen.reasoningEffort)
      content = await withBriefing()
      await ctl.prompt({ requestId: randomUUID(), sessionId, mode: 'queue', content }, promptSignal)
    }
    return sessionId
  }

  async function archiveAll(ids) {
    const r = ctx.get('workspaceRegistry')
    if (!r || typeof r.archiveSession !== 'function') return
    for (const id of ids) {
      for (let i = 0; i < 3; i += 1) {
        try {
          await r.archiveSession(id, { stopActivity: true })
          break
        } catch (e) {
          if (i === 2) blog('archive failed ' + id + ': ' + e.message)
        }
      }
    }
  }
  async function pruneRooms(fish, keepIds) {
    const keep = new Set((Array.isArray(keepIds) ? keepIds : []).map((id) => String(id || '').trim()).filter(Boolean))
    if (!keep.size) return 0
    const store = storeOf(fish)
    if (!store) return 0
    const registry = ctx.get('workspaceRegistry')
    if (!registry || typeof registry.archiveSession !== 'function') return 0
    const archivedIds = new Set((Array.isArray(registry.archivedSessionIds) ? registry.archivedSessionIds : []).map(String))
    let archived = 0
    for (const room of Object.keys(store.rooms())) {
      const list = subsOf(fish, room)
      if (list.some((id) => keep.has(id))) continue
      let failed = false
      for (const id of list) {
        if (!id.startsWith('session-') || archivedIds.has(id)) continue
        try {
          await registry.archiveSession(id, { stopActivity: true })
          archived += 1
          archivedIds.add(id)
        } catch { failed = true }
      }
      if (!failed) store.remove(room)
    }
    return archived
  }
  async function rebuildRoom(fish, room, primaryOldId, actorId = '') {
    const store = storeOf(fish)
    const ids = subsOf(fish, room).slice()
    if (primaryOldId && !ids.includes(primaryOldId)) ids.push(primaryOldId)
    const info = await bridgeCore.roomInfo(fish, room)
    const title = await bridgeCore.sessionTitle(String(room || '').split(':').pop(), info && info.displayName)
    const createNew = async () => {
      let nid = ''
      for (let i = 0; i < 3; i += 1) {
        try {
          nid = await ensureFishSession(fish, '', title)
          break
        } catch (e) {
          if (i === 2) throw e
        }
      }
      await persistHost(fish, room, nid)
      return nid
    }
    const [, nid] = await Promise.all([archiveAll(ids), createNew()])
    if (store) store.set(room, [nid])
    const sel = await selectionForRoom(fish, room)
    if (sel.provider && sel.model) await selectSessionModel(nid, sel.provider, sel.model, sel.reasoningEffort)
    const ctl = ctx.get('sessionController')
    await rewindReadSince(fish, room)
    const brief = await briefingOf(fish, nid, actorId, String(room).split(':')[1] || '', true, String((info && info.kind) || ''), room)
    const handoff = await bridgeCore.text('turn', 'handoff')
    await ctl.prompt({ requestId: randomUUID(), sessionId: nid, mode: 'queue', content: [{ type: 'text', text: brief + handoff }] }, promptSignal).catch((e) => blog('rebuild onboard failed: ' + e.message))
    blog('room rebuilt ' + room + ' -> ' + nid)
    return nid
  }
  async function fanout(fish, room, excludeId) {
    const msg = await bridgeCore.turnRule(await bridgeCore.text('turn', 'roomNewMessage'))
    for (const id of subsOf(fish, room)) {
      if (id === excludeId) continue
      if (!sessionIdAscii(id)) continue
      const a = ctx.agents.get(id)
      if (!a || steerLatch.has(id)) continue
      const ctl = ctx.get('sessionController')
      ctl.prompt({ requestId: randomUUID(), sessionId: id, mode: 'steer', content: [{ type: 'text', text: msg }] }, promptSignal).catch(() => {})
      steerLatch.add(id)
      turnStart.set(id, Date.now())
    }
  }

  function textOf(m) {
    const c = m && m.content
    if (typeof c === 'string') return c
    if (Array.isArray(c)) return c.filter((x) => x && x.type === 'text').map((x) => x.text).join('')
    return ''
  }

  async function handlePrune(body) {
    const fish = await fishOf(body && body.fishId)
    const archived = await pruneRooms(fish, body && body.keepIds)
    blog('prune archived=' + archived)
    return { ok: true, archived }
  }

  async function handleTurn(body) {
    const fish = await fishOf(body.fishId)
    let sessionId = String(body.sessionId || '').trim()
    if (!sessionId) throw new Error('sessionId required')
    requireCwd(fish)
    const notification = body.notification && typeof body.notification === 'object' ? body.notification : null
    if (!notification) throw new Error('notification required')
    const store = storeOf(fish)
    const roomId = String(body.roomId || notification.room_id || '').trim()
    const roomKind = String(body.roomKind || notification.room_kind || '').trim()
    const actorId = String(body.actorId || notification.actor_id || '').trim()
    const chatId = roomId ? roomId.split(':').pop() : ''
    const room = normalizeRoom(platformId, String(notification.channel || '').trim() || channelOf(platformId, sessionId, chatId))
    const roomInfo = await bridgeCore.roomInfo(fish, room) // 云端房间记录是会话标题唯一权威源
    const roomDisplayName = String((roomInfo && roomInfo.displayName) || '').trim()
    const sessionTitle = roomDisplayName ? await bridgeCore.sessionTitle(chatId || roomId || room, roomDisplayName) : ''
    if (sessionIdAscii(sessionId) && store) store.subscribe(room, sessionId) // 非法（含中文）的旧会话 id 不再订阅，交给 deliver 重建
    const content = [{ type: 'text', text: await bridgeCore.notification(fish, notification) }]
    let selection = await selectionForRoom(fish, room, roomInfo).catch(() => null)
    const thr = await rebuildThresholdFor(selection && selection.provider, selection && selection.model)
    if (thr > 0 && (ctxSize.get(sessionId) || 0) >= thr) {
      blog('context ' + (ctxSize.get(sessionId) || 0) + ' >= ' + thr + ', rebuild ' + room)
      const nid = await rebuildRoom(fish, room, sessionId, actorId)
      ctxSize.delete(sessionId)
      sessionId = nid
      selection = await selectionForRoom(fish, room, roomInfo)
    }
    await alignSessionModel(sessionId, selection) // 跟着档位直接切模型，不重建会话
    const live = ctx.agents.get(sessionId)
    let started = turnStart.get(sessionId)
    const statusKnown = !!live && typeof live.status === 'string'
    if (!statusKnown && started && Date.now() - started > 10 * 60 * 1000) { turnStart.delete(sessionId); started = undefined }
    const running = statusKnown ? live.status === 'running' : !!started
    if (running && !started) { started = Date.now(); turnStart.set(sessionId, started) }
    if (!running && statusKnown) turnStart.delete(sessionId)
    // 通知单槽：待处理通知只留一条，重复唤醒用最新通知原地替换
    const pending = live && live.inbox && Array.isArray(live.inbox.nextTurn) ? live.inbox.nextTurn : []
    const markerItems = pending.filter((m) => hasLifeMarker(textOf(m)))
    let merged = false
    if (markerItems.length) {
      const ctl = ctx.get('sessionController')
      try {
        await ctl.updateQueue({ sessionId, itemId: markerItems[0].id, action: { kind: 'edit', content: [{ type: 'text', text: content[0].text }] } })
        for (const extra of markerItems.slice(1)) {
          await ctl.updateQueue({ sessionId, itemId: extra.id, action: { kind: 'remove' } })
        }
        merged = true
        blog('notice merged session=' + sessionId + ' replaced=' + markerItems.length)
      } catch (e) { blog('notice merge failed session=' + sessionId + ': ' + (e && e.message ? e.message : e)) }
    }
    const longBusy = running && (Date.now() - started) > steerAfterMs
    if (longBusy && !steerLatch.has(sessionId)) {
      const steerText = await bridgeCore.notification(fish, notification, false)
      const ctl = ctx.get('sessionController')
      try {
        await ctl.prompt({ requestId: randomUUID(), sessionId, mode: 'steer', content: [{ type: 'text', text: steerText }] }, promptSignal)
        steerLatch.add(sessionId)
        turnStart.set(sessionId, Date.now())
        return { ok: true, sessionId, queued: true, mode: 'steer' }
      } catch (e) { blog('steer failed session=' + sessionId + ': ' + (e && e.message ? e.message : e)) }
    }
    if (merged) {
      let woken = running
      if (!running) {
        try {
          await ctx.get('sessionController').resumeQueue({ sessionId })
          woken = true
        } catch (e) { blog('resume failed session=' + sessionId + ': ' + (e && e.message ? e.message : e)) }
      }
      if (woken) return { ok: true, sessionId, queued: true, dedup: true }
    }
    let failed = false
    let tools = 0
    let error = ''
    turnCalls.add(sessionId)
    try {
      sessionId = await deliver(fish, sessionId, content, sessionTitle, actorId, chatId, roomKind, selection, room)
      await applyRoomTitle(sessionId, sessionTitle)
      const deadline = Date.now() + Math.max(10000, (Number(body.timeoutMs) || 120000) - 5000)
      const budget = await retryLimit()
      let attempt = 0
      while (true) {
        const attemptAt = Date.now()
        await waitFirstResponse(sessionId, Math.max(10000, deadline - Date.now()))
        const ended = lastTurnEnd.get(sessionId)
        failed = !!ended && ended.at >= attemptAt && !!ended.reason && ended.reason.kind !== 'completed'
        tools = (toolLog.get(sessionId) || []).filter((t) => t >= attemptAt).length
        error = failed ? JSON.stringify(ended.reason).slice(0, 300) : ''
        if (!failed || tools > 0 || attempt >= budget || Date.now() >= deadline) break
        attempt += 1
        const moderation = /data_inspection|content policy|moderation/i.test(error)
        if (!moderation) {
          const pendingNow = ctx.agents.get(sessionId)
          const inboxNow = pendingNow && pendingNow.inbox
          if (inboxNow && ((inboxNow.nextTurn && inboxNow.nextTurn.length) || (inboxNow.nextStep && inboxNow.nextStep.length))) {
            blog('retry skipped (inbox pending) session=' + sessionId)
            break
          }
        }
        const retryKey = moderation ? 'retryModeration' : 'continuePrompt'
        const retryText = await bridgeCore.turnRule(await bridgeCore.text('turn', retryKey))
        blog('retry ' + attempt + '/' + budget + ' session=' + sessionId + ' room=' + room)
        const ctl = ctx.get('sessionController')
        await ctl.prompt({ requestId: randomUUID(), sessionId, mode: 'queue', content: [{ type: 'text', text: retryText }] }, promptSignal)
          .catch((e) => blog('retry prompt failed: ' + (e && e.message ? e.message : e)))
      }
    } finally {
      turnCalls.delete(sessionId)
    }
    await fanout(fish, room, sessionId)
    return { ok: true, sessionId, queued: true, dedup: false, failed, tools, error }
  }

  async function handleSpawn(body) {
    const fish = await fishOf(body.fishId)
    const store = storeOf(fish)
    const mode = String(body.mode || 'peer')
    const parentId = String(body.parentId || '').trim()
    const chatId = String(body.chatId || '').trim()
    const room = normalizeRoom(platformId, String(body.channel || '').trim() || (chatId ? platformId + ':' + chatId : ''))
    const info = room ? await bridgeCore.roomInfo(fish, room) : null
    const roomKind = String((info && info.kind) || '')
    const roomTitle = String((info && info.displayName) || room || '')
    const label = String(body.label || body.title || '分身').trim()
    const task = String(body.task || '').trim()
    const suffix = await bridgeCore.text('turn', 'taskSuffix')
    let id
    if (mode === 'subagent' && parentId) {
      await ready
      const subRoom = await roomPresetConfig()
      const sub = await ctx.agents.create({ sessionId: 'fish-sub-' + Date.now().toString(36), meta: { cwd: requireCwd(fish), origin: 'subagent', parentSession: parentId, delegationDepth: 1, agentPreset: subRoom.agent } })
      id = sub.agent.id
      await applyRoomPermission(id, subRoom.permission)
      const subTask = task || await bridgeCore.text('turn', 'defaultTaskSub')
      const brief = await briefingOf(fish, id, '', chatId, false, roomKind, room)
      sub.agent.followup({ id: randomUUID(), role: 'user', content: [{ type: 'text', text: brief + suffix + subTask }], source: { kind: 'user' } })
    } else {
      id = await ensureFishSession(fish, null, (room ? roomTitle + '-' : '') + label)
      if (store) store.subscribe(room, id)
      const peerTask = task || await bridgeCore.text('turn', 'defaultTaskPeer')
      const brief = await briefingOf(fish, id, '', chatId, false, roomKind, room)
      const ctl = ctx.get('sessionController')
      await ctl.prompt({ requestId: randomUUID(), sessionId: id, mode: 'queue', content: [{ type: 'text', text: brief + suffix + peerTask }] }, promptSignal)
    }
    blog('spawn(' + mode + '): ' + id + ' ' + label)
    return { ok: true, sessionId: id, mode }
  }

  async function handleRebuild(body) {
    const fish = await fishOf(body.fishId)
    const store = storeOf(fish)
    const sessionId = String(body.sessionId || '')
    if (!sessionId) throw new Error('sessionId required')
    const room = normalizeRoom(platformId, String(body.channel || '') || channelOf(platformId, sessionId, String(body.chatId || '')))
    if (store) store.subscribe(room, sessionId)
    void rebuildRoom(fish, room, sessionId).catch((e) => blog('rebuildRoom failed: ' + e.message))
    return { ok: true, queued: true, room }
  }

  const turnServer = createTurnServer({
    port,
    handlers: {
      health: async () => {
        const room = await roomPresetConfig()
        return { ok: true, service: 'life-bridge', version: '0.14.0', preset: room.agent, permission: room.permission, pid: process.pid, controller: !!ctx.get('sessionController') }
      },
      turn: handleTurn,
      spawn: handleSpawn,
      prune: handlePrune,
      rebuild: handleRebuild,
    },
    log: blog,
  })

  const startWorkspaces = async () => {
    const fishes = typeof config.listFishes === 'function' ? await config.listFishes() : []
    for (const fish of fishes) {
      try { await ensureWorkspace(fish) } catch { /* 单鱼初始化失败不影响其它鱼 */ }
    }
  }
  if (typeof ctx.inject === 'function') {
    try { ctx.inject(['workspaceRegistry', 'sessionPersistence'], () => { void startWorkspaces() }) } catch { void startWorkspaces() }
  } else {
    void startWorkspaces()
  }
  ctx.effect(() => () => { void turnServer.close() })
  blog('listening on ' + port)
}

