import { promises as fs, existsSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawn } from 'node:child_process'
import { tmpdir } from 'node:os'
import { randomBytes } from 'node:crypto'
import { resolveDouyinConfig } from './douyin.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const SCRIPTS_DIR = join(HERE, '..', 'douyin')
const SESSION_NAMES = new Set(['sessionid', 'sessionid_ss'])

function killTree(child) {
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
    } else {
      child.kill('SIGKILL')
    }
  } catch {}
}

function runHelper(settings, scriptName, args = [], timeoutMs = 60000) {
  return new Promise((resolve) => {
    let cfg
    try {
      cfg = resolveDouyinConfig(settings)
    } catch (e) {
      resolve({ code: -1, stdout: '', stderr: String((e && e.message) || e), timedOut: false })
      return
    }
    let child
    try {
      child = spawn(cfg.python, [join(SCRIPTS_DIR, scriptName), ...args], {
        env: cfg.env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
      })
    } catch (e) {
      resolve({ code: -1, stdout: '', stderr: String((e && e.message) || e), timedOut: false })
      return
    }
    let stdout = ''
    let stderr = ''
    let settled = false
    let timedOut = false
    const timer = setTimeout(() => { timedOut = true; killTree(child) }, timeoutMs)
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', (d) => { stdout = (stdout + d).slice(-40000) })
    child.stderr.on('data', (d) => { stderr = (stderr + d).slice(-40000) })
    const finish = (value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve(value)
    }
    child.on('error', (e) => finish({ code: -1, stdout, stderr: `${stderr}\n${(e && e.message) || e}`.trim(), timedOut }))
    child.on('close', (code) => finish({ code: typeof code === 'number' ? code : -1, stdout, stderr, timedOut }))
  })
}

function lastJsonLine(stdout) {
  const lines = String(stdout || '').trim().split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  for (let i = lines.length - 1; i >= 0; i--) {
    try { return JSON.parse(lines[i]) } catch {}
  }
  return null
}

export async function douyinLoginStatus(settings = {}) {
  try {
    resolveDouyinConfig(settings)
  } catch (e) {
    return {
      ok: false,
      needs_setup: Boolean(e && e.needsSetup),
      error: String((e && e.message) || e),
    }
  }
  const r = await runHelper(settings, 'login_status.py', [], 60000)
  if (r.timedOut) return { ok: false, error: '登录态检测超时' }
  const out = lastJsonLine(r.stdout)
  if (!out) return { ok: false, error: (r.stderr || r.stdout || '登录态检测失败').trim().slice(-800) }
  return {
    ok: true,
    logged_in: Boolean(out.logged_in),
    cookie_count: Number(out.cookie_count) || 0,
    has_sessionid: Boolean(out.has_sessionid),
    has_sid_tt: Boolean(out.has_sid_tt),
    profile_exists: Boolean(out.exists),
    probe_error: out.error || null,
  }
}

export function startDouyinLogin(settings = {}) {
  const cfg = resolveDouyinConfig(settings)
  const child = spawn(cfg.python, [join(SCRIPTS_DIR, 'login_window.py')], {
    env: cfg.env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
  })
  return { child }
}

export function parseNetscapeCookies(text) {
  const cookies = []
  let skipped = 0
  let rejected = 0
  for (const rawLine of String(text || '').split(/\r?\n/)) {
    let line = rawLine.trim()
    if (!line) continue
    let httpOnly = false
    if (line.startsWith('#HttpOnly_')) {
      httpOnly = true
      line = line.slice('#HttpOnly_'.length)
    } else if (line.startsWith('#')) {
      continue
    }
    const parts = line.split('\t')
    if (parts.length < 7) { rejected++; continue }
    const [domain, , path, secure, expires, name, ...rest] = parts
    const value = rest.join('\t')
    if (!domain || !name) { rejected++; continue }
    const host = domain.toLowerCase()
    if (!(host === 'douyin.com' || host.endsWith('.douyin.com') || host.endsWith('iesdouyin.com'))) {
      skipped++
      continue
    }
    const exp = Number(expires)
    cookies.push({
      name,
      value,
      domain,
      path: path || '/',
      secure: String(secure).toUpperCase() === 'TRUE',
      httpOnly,
      sameSite: 'Lax',
      expires: Number.isFinite(exp) && exp > 0 ? exp : -1,
    })
  }
  return { cookies, skipped, rejected }
}

export async function importDouyinCookies(settings = {}, { path, deleteSource = true } = {}) {
  const sourcePath = String(path || '').trim()
  if (!sourcePath) return { ok: false, error: '请提供 cookies.txt 路径' }
  let text
  try {
    const st = await fs.stat(sourcePath)
    if (!st.isFile()) return { ok: false, error: '路径不是文件' }
    if (st.size > 2 * 1024 * 1024) return { ok: false, error: 'cookies 文件过大' }
    text = await fs.readFile(sourcePath, 'utf8')
  } catch (e) {
    return { ok: false, error: `无法读取 cookies 文件：${(e && e.message) || e}` }
  }

  const { cookies, skipped, rejected } = parseNetscapeCookies(text)
  if (!cookies.length) {
    return { ok: false, error: '文件里没有 douyin.com 的 cookie（需要 Netscape cookies.txt 格式）' }
  }
  if (!cookies.some((c) => SESSION_NAMES.has(c.name))) {
    return { ok: false, error: 'cookies 里没有登录态（缺 sessionid / sessionid_ss）' }
  }

  const tmpFile = join(tmpdir(), `envoy-manager-cookies-${process.pid}-${randomBytes(4).toString('hex')}.json`)
  try {
    await fs.writeFile(tmpFile, JSON.stringify(cookies), { encoding: 'utf8', mode: 0o600 })
    const r = await runHelper(settings, 'inject_cookies.py', [tmpFile], 120000)
    const out = lastJsonLine(r.stdout)
    if (!out || !out.ok) {
      return { ok: false, error: (out && out.error) || (r.stderr || r.stdout || '注入 cookies 失败').trim().slice(-800) }
    }
    let sourceDeleted = false
    if (deleteSource) {
      try { await fs.rm(sourcePath, { force: true }); sourceDeleted = true } catch {}
    }
    return {
      ok: true,
      imported: {
        added: Number(out.added) || 0,
        cookie_count: Number(out.cookie_count) || 0,
        sessionid: Boolean(out.has_sessionid),
      },
      skipped_non_douyin: skipped,
      skipped_malformed: rejected,
      source_deleted: sourceDeleted,
    }
  } finally {
    try { await fs.rm(tmpFile, { force: true }) } catch {}
  }
}

export async function clearDouyinLogin(settings = {}) {
  const r = await runHelper(settings, 'logout.py', [], 120000)
  const out = lastJsonLine(r.stdout)
  if (!out || !out.ok) {
    return { ok: false, error: (out && out.error) || (r.stderr || r.stdout || '清除登录态失败').trim().slice(-800) }
  }
  return { ok: true, cookie_count_after: Number(out.cookie_count_after) || 0 }
}

export function exists(p) {
  try { return existsSync(p) } catch { return false }
}
