/**
 * Node 宿主共用的房间桥公共层：订阅状态、云端房间操作、core 文本渲染。
 * 具体怎么驱动会话由 DSH / Antigravity 各自的宿主 bridge 决定。
 */
import { join } from 'node:path'
import { CoreApi } from './core-api.js'
import { SubscriptionStore } from './subscriptions.js'

export const MARKER = '<!--GHC_LIFE'
export const INTERNAL = '<!--GHC_INTERNAL-->'

export function normalizeRoom(platformId, room) {
  const text = String(room || '').trim()
  if (!text) return ''
  return text.includes(':') ? text : platformId + ':' + text
}

export function platformOf(channel, fallback = 'unknown') {
  const text = String(channel || '').trim()
  const index = text.indexOf(':')
  return index > 0 ? text.slice(0, index) : fallback
}

export function channelOf(platformId, sessionId, chatId) {
  if (chatId) return normalizeRoom(platformId, platformId + ':' + chatId)
  const text = String(sessionId || '')
  return text.startsWith(platformId + ':') ? text.split(':').slice(0, 2).join(':') : ''
}

export function sessionIdAscii(value) {
  return /^[\x21-\x7e]+$/.test(String(value || ''))
}

export function hasLifeMarker(text) {
  return String(text || '').includes(MARKER)
}

export async function fishContextsFromCore(api, stateSubdir) {
  const data = await api.fishContexts()
  return (Array.isArray(data.fishes) ? data.fishes : []).map((fish) => ({
    uuid: String(fish.uuid || '').trim(),
    name: String(fish.name || fish.uuid || '').trim(),
    dataRoot: String(fish.dataRoot || ''),
    configDir: String(fish.configDir || ''),
    stateDir: String(fish.dataRoot || '') ? join(String(fish.dataRoot), 'state', String(stateSubdir || 'dsh-bridge')) : '',
  })).filter((fish) => fish.uuid)
}

export function findFishContext(fishes, wanted = '') {
  const list = Array.isArray(fishes) ? fishes : []
  const id = String(wanted || '').trim()
  if (id) {
    const found = list.find((fish) => fish.uuid === id)
    if (!found) throw new Error('鱼未接入本身体：' + id)
    return found
  }
  if (list.length === 1) return list[0]
  if (!list.length) throw new Error('尚未登录云端或没有接入任何鱼')
  throw new Error('当前身体接入了多条鱼，请指定 fishId（当前鱼编号见会话开头【当前鱼】）')
}

export class RoomCore {
  constructor({ coreUrl, platformId = 'unknown', stateSubdir = 'dsh-bridge' }) {
    this.api = new CoreApi(coreUrl)
    this.platformId = String(platformId || 'unknown')
    this.stateSubdir = String(stateSubdir || 'dsh-bridge')
    this.states = new Map()
  }

  stateOf(fish) {
    const key = String((fish && fish.uuid) || '')
    let state = this.states.get(key)
    if (!state) {
      state = { store: null, storeDir: '' }
      this.states.set(key, state)
    }
    return state
  }

  storeOf(fish) {
    const state = this.stateOf(fish)
    const dir = String((fish && fish.stateDir) || '')
    const nextDir = dir || (fish && fish.dataRoot ? join(fish.dataRoot, 'state', this.stateSubdir) : '')
    if (state.store && state.storeDir === nextDir) return state.store
    state.storeDir = nextDir
    state.store = nextDir ? new SubscriptionStore(nextDir, (room) => normalizeRoom(this.platformId, room)) : null
    if (!state.store) return null
    for (const room of Object.keys(state.store.rooms())) {
      const ids = state.store.subs(room)
      const kept = ids.filter((id) => sessionIdAscii(id))
      if (kept.length !== ids.length) {
        if (kept.length) state.store.set(room, kept)
        else state.store.remove(room)
      }
    }
    return state.store
  }

  subsOf(fish, room) {
    const store = this.storeOf(fish)
    return store ? store.subs(room) : []
  }

  managedAny(id) {
    for (const state of this.states.values()) {
      if (state.store && state.store.managed(id)) return true
    }
    return false
  }

  async roomInfo(fish, room) {
    if (!room) return null
    try {
      const data = await this.api.room({ action: 'info', fishId: fish.uuid, room })
      return data.room || null
    } catch {
      return null
    }
  }

  async rewindReadSince(fish, room) {
    if (!room) return
    await this.api.room({ action: 'rewind', fishId: fish.uuid, channel: room })
  }

  async persistHost(fish, room, hostId) {
    if (!room || !hostId) return false
    try {
      const data = await this.api.room({ action: 'persist-host', fishId: fish.uuid, channel: room, hostId })
      return data.persisted === true
    } catch {
      return false
    }
  }

  async notification(fish, notification, includePrefix = true) {
    return this.api.render({ action: 'notification', fishId: fish.uuid, notification, includePrefix })
  }

  async workPrefix(fish) {
    return this.api.render({ action: 'work-prefix', fishId: fish.uuid })
  }

  async briefing(fish, options = {}) {
    return this.api.render({
      action: 'briefing',
      fishId: fish.uuid,
      platformId: options.platformId || this.platformId,
      sessionId: options.sessionId || '',
      actorId: options.actorId || '',
      chatId: options.chatId || '',
      auto: options.auto !== false,
      roomKind: options.roomKind || '',
      room: options.room || '',
      stripMarker: options.stripMarker === true,
    })
  }

  async turnRule(text) {
    return this.api.render({ action: 'turn-rule', text: String(text || '') })
  }

  async text(section, key, values) {
    return this.api.text(section, key, values)
  }

  async sessionTitle(roomId, roomName) {
    return this.api.sessionTitle(roomId, roomName)
  }

  async modelCenter() {
    return this.api.modelCenter()
  }

  async modelRows() {
    try {
      const mc = await this.modelCenter()
      const raw = Array.isArray(mc.chain) ? mc.chain : []
      return raw.filter((row) => row && typeof row === 'object').map((row) => ({ ...row, enabled: row.enabled !== false }))
    } catch {
      return []
    }
  }
}
