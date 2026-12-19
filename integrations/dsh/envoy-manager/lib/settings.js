import { homedir } from 'node:os'
import { join, dirname, isAbsolute } from 'node:path'
import { readFile, writeFile, mkdir } from 'node:fs/promises'

export const DEFAULT_SETTINGS = {
  dataRoot: join(homedir(), 'envoy-data'),
  autoSyncOnOpen: true,
  autoSyncOnStart: true,
  deleteEnvoyCache: true,
  envoyBin: '',
  douyinRuntimeDir: '',
  douyinToolsDir: '',
  douyinPython: '',
}

export function settingsPath() {
  if (process.env.ENVOY_MANAGER_SETTINGS) return process.env.ENVOY_MANAGER_SETTINGS
  return join(homedir(), '.envoy-manager', 'settings.json')
}

export function isValidDataRoot(value) {
  return typeof value === 'string' && value.trim() !== '' && isAbsolute(value.trim())
}

export async function readSettings() {
  try {
    const raw = await readFile(settingsPath(), 'utf8')
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return { ...DEFAULT_SETTINGS }
    return { ...DEFAULT_SETTINGS, ...parsed }
  } catch {
    return { ...DEFAULT_SETTINGS }
  }
}

export async function writeSettings(patch) {
  const current = await readSettings()
  const next = { ...current, ...(patch || {}) }
  if (!isValidDataRoot(next.dataRoot)) {
    throw new Error('dataRoot must be an absolute path')
  }
  await mkdir(dirname(settingsPath()), { recursive: true })
  await writeFile(settingsPath(), JSON.stringify(next, null, 2) + '\n', 'utf8')
  return next
}
