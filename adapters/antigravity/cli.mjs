#!/usr/bin/env node
/**
 * Antigravity 云端管理 CLI（薄客户端）：实际工作由公共核心服务完成。
 * 用法：status / login <baseUrl> <username> <password> / use <uuid> / logout
 */
import { CoreApi } from '../../core/core-api.js'
import { ensureCore } from '../../core/core-service.js'
import { resolveBionicEnv } from './env.js'

const env = resolveBionicEnv()
const [command = 'status', ...args] = process.argv.slice(2)

async function main() {
  const core = await ensureCore({
    moduleHome: env.moduleHome,
    dshHome: env.hostHome,
    bridgePort: env.bridgePort,
    proxyPort: env.lifePort,
    log: (message) => console.error(message),
  })
  const api = new CoreApi(core.url)

  if (command === 'status') {
    const status = await api.adminGet('cloud-status')
    console.log(JSON.stringify({
      ok: true,
      coreUrl: core.url,
      uiUrl: core.url + '/ui',
      moduleHome: env.moduleHome,
      configDir: env.configDir,
      baseUrl: status.baseUrl || '',
      username: status.username || '',
      loggedIn: !!status.loggedIn,
      selectedFishUuid: status.selectedFishUuid || '',
      lifeUrl: env.lifeUrl,
      bridgePort: env.bridgePort,
      fishes: (status.fishes || []).map((fish) => ({ uuid: fish.uuid, name: fish.name || '' })),
    }, null, 2))
    return
  }

  if (command === 'login') {
    const [baseUrl, username, password] = args
    if (!baseUrl || !username || !password) {
      console.error('用法：node adapters/antigravity/cli.mjs login <baseUrl> <username> <password>')
      process.exit(1)
    }
    const status = await api.adminPost({ action: 'cloud-login', baseUrl: baseUrl.replace(/\/+$/, ''), username, password })
    console.log(JSON.stringify({
      ok: true,
      baseUrl: status.baseUrl,
      username: status.username,
      selectedFishUuid: status.selectedFishUuid,
      fishes: (status.fishes || []).map((fish) => ({ uuid: fish.uuid, name: fish.name || '' })),
    }, null, 2))
    return
  }

  if (command === 'use') {
    const [uuid] = args
    if (!uuid) {
      console.error('用法：node adapters/antigravity/cli.mjs use <uuid>')
      process.exit(1)
    }
    const status = await api.adminPost({ action: 'cloud-select', uuid: uuid.trim() })
    console.log(JSON.stringify({ ok: true, selectedFishUuid: status.selectedFishUuid }, null, 2))
    return
  }

  if (command === 'logout') {
    await api.adminPost({ action: 'cloud-logout' })
    console.log(JSON.stringify({ ok: true, loggedOut: true }, null, 2))
    return
  }

  console.error('未知命令：' + command + '（支持 status / login / use / logout）')
  process.exit(1)
}

main().catch((error) => {
  console.error(String((error && error.message) || error))
  process.exit(1)
})
