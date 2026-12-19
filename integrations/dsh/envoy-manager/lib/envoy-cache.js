import { promises as fs, existsSync } from 'node:fs'
import { join } from 'node:path'
import { homedir } from 'node:os'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const execFileP = promisify(execFile)

export function envoyHome() {
  return process.env.ENVOY_HOME || join(homedir(), '.envoy')
}

export function resolveEnvoyBin(settings = {}) {
  const candidates = []
  if (settings.envoyBin) candidates.push(String(settings.envoyBin))
  if (process.env.ENVOY_BIN) candidates.push(process.env.ENVOY_BIN)
  if (process.platform === 'win32') {
    const localAppData = process.env.LOCALAPPDATA || join(homedir(), 'AppData', 'Local')
    candidates.push(join(localAppData, 'envoy-dsh', 'runtime', 'Scripts', 'envoy.exe'))
  } else {
    candidates.push(join(homedir(), '.local', 'share', 'envoy-dsh', 'runtime', 'bin', 'envoy'))
    candidates.push(join(homedir(), '.local', 'bin', 'envoy'))
  }
  const pathValue = process.env.PATH || process.env.Path || ''
  const sep = process.platform === 'win32' ? ';' : ':'
  const names = process.platform === 'win32' ? ['envoy.exe', 'envoy.cmd', 'envoy.bat'] : ['envoy']
  for (const dir of pathValue.split(sep)) {
    const clean = String(dir || '').trim().replace(/^"|"$/g, '')
    if (!clean) continue
    for (const n of names) candidates.push(join(clean, n))
  }
  for (const c of candidates) {
    if (c && existsSync(c)) return c
  }
  return null
}

async function runJson(bin, args, timeout = 30000) {
  const { stdout } = await execFileP(bin, args, {
    timeout,
    windowsHide: true,
    maxBuffer: 32 * 1024 * 1024,
  })
  const text = String(stdout || '').trim()
  const start = text.indexOf('{')
  if (start < 0) throw new Error('unexpected envoy output: ' + text.slice(0, 200))
  return JSON.parse(text.slice(start))
}

export async function envoyCacheStatus(envoyBin) {
  return runJson(envoyBin, ['cache', 'status', '--json'], 30000)
}

export async function envoyCachePrune(envoyBin, { dryRun = true } = {}) {
  const args = ['cache', 'prune']
  if (dryRun) args.push('--dry-run')
  args.push('--json')
  return runJson(envoyBin, args, 60000)
}

export async function removeEnvoyMaterials({ envoyHomeDir, keys = [], materialIds = [] }) {
  const dir = join(envoyHomeDir || envoyHome(), 'materials')
  const keySet = new Set(keys)
  const idSet = new Set(materialIds)
  let names = []
  try {
    names = await fs.readdir(dir)
  } catch {
    return { removed: [] }
  }
  const removed = []
  for (const name of names) {
    if (!name.startsWith('mat-') || !name.endsWith('.json')) continue
    const file = join(dir, name)
    const id = name.replace(/\.json$/, '')
    let match = idSet.has(id)
    if (!match && keySet.size) {
      try {
        const j = JSON.parse(await fs.readFile(file, 'utf8'))
        const key = `${String(j.source_url ?? '')}\u0000${String(j.source_revision ?? '')}`
        match = keySet.has(key)
      } catch {}
    }
    if (!match) continue
    try {
      await fs.rm(file, { force: true })
      await fs.rm(file.replace(/\.json$/, '.expires'), { force: true })
      removed.push(name)
    } catch {}
  }
  return { removed }
}
