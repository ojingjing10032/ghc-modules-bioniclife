import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export function loadInstance(dshHome) {
  const home = String(dshHome || '').trim()
  if (!home) return {}
  try {
    return JSON.parse(readFileSync(join(home, 'instance.json'), 'utf8'))
  } catch {
    return {}
  }
}

export function instancePort(instance, name, fallback) {
  const value = Number(instance && instance.ports ? instance.ports[name] : 0)
  return Number.isFinite(value) && value > 0 ? value : fallback
}
