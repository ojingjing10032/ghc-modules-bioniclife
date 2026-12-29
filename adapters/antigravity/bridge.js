/**
 * Antigravity 会话桥适配层：只把 /turn /spawn /prune /rebuild-channel 映射到 Antigravity 会话原语。
 * 订阅状态、云端房间操作、通知/briefing/文本渲染统一走公共核心服务。
 */
import { appendFileSync, mkdirSync } from 'node:fs'
import { channelOf, normalizeRoom, platformOf, RoomCore, sessionIdAscii } from '../../core/room-bridge.js'
import { createTurnServer } from '../../core/turn-server.js'
import { AntigravityHostClient } from './host-client.js'

export function startAntigravityBridge(config = {}) {
  const logDir = String(config.logDir || '')
  if (logDir) { try { mkdirSync(logDir, { recursive: true }) } catch {} }
  const blog = (msg) => {
    console.error('[life-bridge:agy] ' + msg)
    if (logDir) {
      try { appendFileSync(logDir + '/life-bridge-antigravity.log', new Date().toISOString() + ' ' + msg + '\n') } catch {}
    }
  }

  const port = Number(config.port || 6197)
  const platformId = String(config.platformId || 'unknown')
  const coreUrl = String(config.coreUrl || process.env.GHC_CORE_URL || ('http://127.0.0.1:' + String(process.env.GHC_CORE_PORT || 6196))).replace(/\/+$/, '')
  const bridgeCore = new RoomCore({ coreUrl, platformId, stateSubdir: 'antigravity-bridge' })
  const chatModel = String(config.chatModel || process.env.GHC_AGY_CHAT_MODEL || 'gemini-4-hydrogen-medium').trim()
  const workModel = String(config.workModel || process.env.GHC_AGY_WORK_MODEL || 'gemini-4-neon-high').trim()
  const host = config.hostClient || new AntigravityHostClient({ defaultModel: chatModel, log: blog })
  const resolveFish = typeof config.resolveFish === 'function' ? config.resolveFish : (async () => { throw new Error('鱼上下文解析器未配置') })
  const listFishes = typeof config.listFishes === 'function' ? config.listFishes : async () => []

  async function centerRows() {
    const rows = await bridgeCore.modelRows()
    return rows.filter((r) => r.antigravityModel || r.model)
  }

  async function modelForRoom(fish, room, { work = false } = {}) {
    const isLocalWork = work || String(room || '').startsWith('local:')
    if (isLocalWork) return workModel
    const rows = await centerRows()
    if (!rows.length) return chatModel
    const info = await bridgeCore.roomInfo(fish, room)
    const number = Math.min(Math.max(1, Number(info && info.modelRow) || 1), rows.length)
    const row = rows[number - 1] || rows.find((r) => r.enabled) || rows[0]
    return String((row && row.antigravityModel) || chatModel).trim()
  }

  async function briefingOf(fish, sessionId, actorId, chatId, auto = true, roomKind = '', room = '') {
    return await bridgeCore.briefing(fish, {
      platformId: platformOf(room, platformId),
      sessionId,
      actorId,
      chatId,
      auto,
      roomKind,
      room,
    })
  }

  async function persistHost(fish, roomKey, hostId) {
    if (!hostId || !roomKey) return
    const ok = await bridgeCore.persistHost(fish, normalizeRoom(platformId, roomKey), hostId)
    if (!ok) blog('host persist failed: ' + roomKey)
  }

  async function rewindReadSince(fish, room) {
    try { await bridgeCore.rewindReadSince(fish, room) }
    catch (e) { blog('readSince rewind failed ' + room + ': ' + String((e && e.message) || e)) }
  }

  async function createRoomSession(fish, { roomKey, title, model, initialPrompt }) {
    const prompt = initialPrompt || await bridgeCore.text('turn', 'sessionInit')
    const id = await host.createSession({
      title,
      model,
      tags: ['ghc-bionic', `fish:${fish.uuid}`, `room:${roomKey}`],
      prompt,
    })
    await persistHost(fish, roomKey, id)
    return id
  }

  async function deliver(fish, sessionId, promptText, title, actorId, chatId, roomKind = '', model = '', room = '') {
    const roomKey = String(room || '').trim() || channelOf(platformId, sessionId, chatId)
    const store = bridgeCore.storeOf(fish)
    const existingList = bridgeCore.subsOf(fish, roomKey)
    let targetId = sessionIdAscii(sessionId) ? sessionId : ''
    const managed = store ? store.managed(targetId) : false
    if (!targetId || !managed) {
      targetId = existingList.length && sessionIdAscii(existingList[0]) ? existingList[0] : ''
    }

    const withBriefing = async (sid) => {
      const brief = await bridgeCore.briefing(fish, {
        platformId: platformOf(roomKey, platformId),
        sessionId: sid || roomKey,
        actorId,
        chatId,
        auto: true,
        roomKind,
        room: roomKey,
        stripMarker: true,
      })
      return promptText + '\n' + brief
    }

    if (!targetId || await host.isArchived(targetId)) {
      await rewindReadSince(fish, roomKey)
      const fullPrompt = await withBriefing('')
      const newId = await createRoomSession(fish, { roomKey, title, model, initialPrompt: fullPrompt })
      if (store) store.set(roomKey, [newId])
      blog(`created conversation ${newId} for room ${roomKey}`)
      return newId
    }

    try {
      await host.sendPrompt({ conversationId: targetId, prompt: promptText, model })
      return targetId
    } catch (error) {
      if (error && error.code === 'not-found') {
        await rewindReadSince(fish, roomKey)
        const newId = await createRoomSession(fish, { roomKey, title, model, initialPrompt: await withBriefing('') })
        if (store) store.set(roomKey, [newId])
        blog(`recreated missing conversation ${targetId} -> ${newId} for room ${roomKey}`)
        return newId
      }
      throw error
    }
  }

  async function fanout(fish, room, excludeId) {
    const msg = await bridgeCore.turnRule(await bridgeCore.text('turn', 'roomNewMessage'))
    for (const id of bridgeCore.subsOf(fish, room)) {
      if (id === excludeId || !sessionIdAscii(id)) continue
      void host.sendPrompt({ conversationId: id, prompt: msg }).catch(() => {})
    }
  }

  async function archiveAll(ids) {
    for (const id of ids) {
      if (!id) continue
      await host.archiveSession(id)
    }
  }

  async function pruneRooms(fish, keepIds) {
    const keep = new Set((Array.isArray(keepIds) ? keepIds : []).map((id) => String(id || '').trim()).filter(Boolean))
    if (!keep.size) return 0
    const store = bridgeCore.storeOf(fish)
    if (!store) return 0
    let archivedCount = 0
    for (const room of Object.keys(store.rooms())) {
      const list = bridgeCore.subsOf(fish, room)
      if (list.some((id) => keep.has(id))) continue
      let failed = false
      for (const id of list) {
        if (!id) continue
        if (await host.archiveSession(id)) archivedCount += 1
        else failed = true
      }
      if (!failed) store.remove(room)
    }
    return archivedCount
  }

  async function rebuildRoom(fish, room, primaryOldId, actorId = '') {
    const store = bridgeCore.storeOf(fish)
    const ids = bridgeCore.subsOf(fish, room).slice()
    if (primaryOldId && !ids.includes(primaryOldId)) ids.push(primaryOldId)
    const info = await bridgeCore.roomInfo(fish, room)
    const title = await bridgeCore.sessionTitle(String(room || '').split(':').pop(), info && info.displayName)
    const model = await modelForRoom(fish, room).catch(() => '')
    await rewindReadSince(fish, room)
    const brief = await bridgeCore.workPrefix(fish)
      + await briefingOf(fish, room, actorId, String(room).split(':')[1] || '', true, String((info && info.kind) || ''), room)
      + await bridgeCore.text('turn', 'handoff')
    const [, newId] = await Promise.all([
      archiveAll(ids),
      createRoomSession(fish, { roomKey: room, title, model, initialPrompt: brief }),
    ])
    if (store) store.set(room, [newId])
    blog('room rebuilt ' + room + ' -> ' + newId)
    return newId
  }

  async function handleTurn(body) {
    const fish = await resolveFish(String((body && body.fishId) || '').trim())
    const incomingSessionId = String(body.sessionId || '').trim()
    if (!incomingSessionId) throw new Error('sessionId required')
    const notification = body.notification && typeof body.notification === 'object' ? body.notification : null
    if (!notification) throw new Error('notification required')
    const roomId = String(body.roomId || notification.room_id || '').trim()
    const roomKind = String(body.roomKind || notification.room_kind || '').trim()
    const actorId = String(body.actorId || notification.actor_id || '').trim()
    const chatId = roomId ? roomId.split(':').pop() : ''
    const room = normalizeRoom(platformId, String(notification.channel || '').trim() || channelOf(platformId, incomingSessionId, chatId))
    const sessionTitle = await bridgeCore.sessionTitle(chatId || roomId || room, notification.room_name)
    const model = await modelForRoom(fish, room).catch(() => '')
    const promptText = await bridgeCore.notification(fish, notification)

    const sessionId = await deliver(fish, incomingSessionId, promptText, sessionTitle, actorId, chatId, roomKind, model, room)
    await host.renameSession(sessionId, sessionTitle)
    await fanout(fish, room, sessionId)

    if (body.waitForTurn) {
      await host.waitForIdle(sessionId, Number(body.timeoutMs) || 120000)
    }
    return { ok: true, sessionId, queued: true, dedup: false, failed: false, tools: 0, error: '' }
  }

  async function handleSpawn(body) {
    const fish = await resolveFish(String((body && body.fishId) || '').trim())
    const mode = String(body.mode || 'peer')
    const chatId = String(body.chatId || '').trim()
    const room = normalizeRoom(platformId, String(body.channel || '').trim() || (chatId ? platformId + ':' + chatId : ''))
    const info = room ? await bridgeCore.roomInfo(fish, room) : null
    const roomKind = String((info && info.kind) || '')
    const roomTitle = String((info && info.displayName) || room || '')
    const label = String(body.label || body.title || '分身').trim()
    const task = String(body.task || '').trim()
    const model = await modelForRoom(fish, room, { work: true }).catch(() => workModel)
    const title = (room ? roomTitle + '-' : '') + label
    const defaultTask = task || await bridgeCore.text('turn', mode === 'subagent' ? 'defaultTaskSub' : 'defaultTaskPeer')
    const prompt = await bridgeCore.workPrefix(fish)
      + await briefingOf(fish, room || label, '', chatId, false, roomKind, room)
      + await bridgeCore.text('turn', 'taskSuffix')
      + defaultTask
    const id = await host.createSession({
      title,
      model,
      tags: ['ghc-bionic', `fish:${fish.uuid}`, `mode:${mode}`, ...(room ? [`room:${room}`] : [])],
      prompt,
    })
    if (mode !== 'subagent' && room) {
      const store = bridgeCore.storeOf(fish)
      if (store) store.subscribe(room, id)
    }
    blog('spawn(' + mode + '): ' + id + ' ' + label + ' fish=' + fish.uuid)
    return { ok: true, sessionId: id, mode }
  }

  async function handlePrune(body) {
    const fish = await resolveFish(String((body && body.fishId) || '').trim())
    const archived = await pruneRooms(fish, body && body.keepIds)
    blog('prune archived=' + archived + ' fish=' + fish.uuid)
    return { ok: true, archived }
  }

  async function handleRebuild(body) {
    const fish = await resolveFish(String((body && body.fishId) || '').trim())
    const sessionId = String(body.sessionId || '')
    if (!sessionId) throw new Error('sessionId required')
    const room = normalizeRoom(platformId, String(body.channel || '') || channelOf(platformId, sessionId, String(body.chatId || '')))
    void rebuildRoom(fish, room, sessionId).catch((e) => blog('rebuildRoom failed: ' + String((e && e.message) || e)))
    return { ok: true, queued: true, room }
  }

  const turnServer = createTurnServer({
    port,
    handlers: {
      health: async () => ({
        ok: true,
        service: 'life-bridge',
        host: 'antigravity',
        version: '0.2.0',
        pid: process.pid,
        conversationService: host.hasConversationService(),
        fishes: (await listFishes()).length,
        chatModel,
        workModel,
      }),
      turn: handleTurn,
      spawn: handleSpawn,
      prune: handlePrune,
      rebuild: handleRebuild,
    },
    log: blog,
  })

  blog('listening on 127.0.0.1:' + port + ' (conversationService=' + host.hasConversationService() + ')')
  return {
    port,
    close: () => turnServer.close(),
  }
}
