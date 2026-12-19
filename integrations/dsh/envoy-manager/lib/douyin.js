import { promises as fs, existsSync, statfsSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawn } from 'node:child_process'
import { homedir } from 'node:os'
import { readIndex, writeIndex, existingFolderNames, isInsideRoot } from './library.js'
import { buildFolderName, shortId } from './naming.js'
import { detectBrowserChannel, normalizeBrowserChannel, profileDirName } from './browser.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const DOUYIN_SCRIPTS_DIR = join(HERE, '..', 'douyin')
const DEFAULT_TIMEOUT_MS = 20 * 60 * 1000
const IS_WIN = process.platform === 'win32'
const VENV_BIN_DIR = IS_WIN ? 'Scripts' : 'bin'
const PYTHON_EXE = IS_WIN ? 'python.exe' : 'python'
const YUEYING_EXE = IS_WIN ? 'yueying.exe' : 'yueying'

export class DouyinConfigError extends Error {
  constructor(message, { needsSetup = false } = {}) {
    super(message)
    this.name = 'DouyinConfigError'
    this.needsSetup = needsSetup
  }
}

const RUNTIME_MIN_FREE_BYTES = 8 * 1024 * 1024 * 1024

// On Windows prefer a non-system drive with enough free space for the runtime
// (venv + model + optional Chromium). Fall back to the user profile directory.
export function defaultDouyinRuntimeDir({ platform = process.platform, env = process.env, statfs = statfsSync } = {}) {
  if (platform === 'win32') {
    const sys = String(env.SystemDrive || 'C:').trim().toUpperCase().slice(0, 2)
    for (let code = 67; code <= 90; code++) {
      const letter = String.fromCharCode(code)
      if ((letter + ':') === sys) continue
      const root = letter + ':\\'
      try {
        const st = statfs(root)
        const free = Number(st.bavail) * Number(st.bsize)
        if (Number.isFinite(free) && free >= RUNTIME_MIN_FREE_BYTES) return root + 'envoy-manager-runtime'
      } catch {}
    }
  }
  return join(homedir(), '.envoy-manager', 'douyin-runtime')
}

export function douyinRuntimeDir(settings = {}) {
  const configured = String(settings.douyinRuntimeDir || process.env.DOUYIN_RUNTIME_DIR || '').trim()
  if (configured) return configured
  return defaultDouyinRuntimeDir()
}

export function resolveDouyinConfig(settings = {}) {
  const toolsDir = String(settings.douyinToolsDir || process.env.DOUYIN_TOOLS_DIR || '').trim()
  const runtimeDir = douyinRuntimeDir(settings)
  const explicitPython = String(
    settings.douyinPython || process.env.DOUYIN_PYTHON || process.env.DOUYIN_YUEYING_PYTHON || '',
  ).trim()
  const toolsPython = toolsDir ? join(toolsDir, 'uv', 'tools', 'yueying', VENV_BIN_DIR, PYTHON_EXE) : ''
  const runtimePython = join(runtimeDir, 'venv', VENV_BIN_DIR, PYTHON_EXE)
  const candidates = [explicitPython, toolsPython, runtimePython].filter(Boolean)
  const python = candidates.find((p) => existsSync(p))
  if (!python) {
    throw new DouyinConfigError(
      '尚未安装抖音运行环境（找不到 Python 解释器）。在 Envoy 数据管理页「抖音登录」卡片点「一键安装运行环境」即可，或等待自动安装完成。',
      { needsSetup: true },
    )
  }
  const script = join(DOUYIN_SCRIPTS_DIR, 'digest.py')
  if (!existsSync(script)) throw new DouyinConfigError(`找不到 douyin/digest.py：${script}`)

  const env = { ...process.env }
  const useToolsLayout = Boolean(toolsDir) && python === toolsPython
  if (useToolsLayout) {
    env.DOUYIN_TOOLS_DIR = toolsDir
    if (!env.DOUYIN_YUEYING_BIN) env.DOUYIN_YUEYING_BIN = join(toolsDir, 'uv', 'bin', YUEYING_EXE)
    if (!env.DOUYIN_WHISPER_MODEL) env.DOUYIN_WHISPER_MODEL = join(toolsDir, 'models', 'faster-whisper-large-v3-turbo')
  } else {
    if (!env.DOUYIN_YUEYING_BIN) {
      env.DOUYIN_YUEYING_BIN = join(dirname(python), YUEYING_EXE)
    }
    if (!env.DOUYIN_WHISPER_MODEL) {
      const localModel = join(runtimeDir, 'models', 'faster-whisper-large-v3-turbo')
      env.DOUYIN_WHISPER_MODEL = existsSync(join(localModel, 'model.bin')) ? localModel : 'large-v3-turbo'
    }
  }
  const browserChannel = normalizeBrowserChannel(settings.douyinBrowser) || detectBrowserChannel({ env: process.env })
  const layoutBase = useToolsLayout ? toolsDir : runtimeDir
  const explicitProfile = String(env.DOUYIN_BROWSER_PROFILE || env.DOUYIN_EDGE_PROFILE || '').trim()
  const browserProfile = explicitProfile || join(layoutBase, profileDirName(browserChannel))
  env.DOUYIN_BROWSER_CHANNEL = browserChannel
  env.DOUYIN_BROWSER_PROFILE = browserProfile
  env.DOUYIN_EDGE_PROFILE = browserProfile
  if (!env.PLAYWRIGHT_BROWSERS_PATH) env.PLAYWRIGHT_BROWSERS_PATH = join(runtimeDir, 'browsers')
  if (!env.HF_HOME) env.HF_HOME = join(layoutBase, 'hf-cache')
  env.DOUYIN_YUEYING_PYTHON = python
  env.DOUYIN_OCR_PY = join(DOUYIN_SCRIPTS_DIR, 'ocr_subtitle.py')
  env.DOUYIN_FIX_PY = join(DOUYIN_SCRIPTS_DIR, 'correct_transcript.py')
  env.DOUYIN_INDEX_PY = join(DOUYIN_SCRIPTS_DIR, 'index_videos.py')
  return { python, script, env, toolsDir, runtimeDir, browserChannel, browserProfile }
}

export function isDouyinUrl(value) {
  try {
    const u = new URL(String(value || '').trim())
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return false
    const host = u.hostname.toLowerCase()
    return host === 'douyin.com' || host.endsWith('.douyin.com')
  } catch {
    return false
  }
}

function killTree(child) {
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
    } else {
      child.kill('SIGKILL')
    }
  } catch {}
}

function runProcess(command, args, { env, cwd, signal, timeoutMs }) {
  return new Promise((resolve) => {
    let settled = false
    const finish = (value) => {
      if (settled) return
      settled = true
      if (timer) clearTimeout(timer)
      if (signal && onAbort) signal.removeEventListener('abort', onAbort)
      resolve(value)
    }
    let child
    try {
      child = spawn(command, args, { env, cwd, windowsHide: true })
    } catch (e) {
      resolve({ code: -1, stdout: '', stderr: String((e && e.message) || e), timedOut: false, aborted: false })
      return
    }
    let stdout = ''
    let stderr = ''
    let timedOut = false
    let aborted = false
    const KEEP = 40000
    child.stdout?.setEncoding('utf8')
    child.stderr?.setEncoding('utf8')
    child.stdout?.on('data', (d) => { stdout = (stdout + d).slice(-KEEP) })
    child.stderr?.on('data', (d) => { stderr = (stderr + d).slice(-KEEP) })
    const timer = timeoutMs
      ? setTimeout(() => { timedOut = true; killTree(child) }, timeoutMs)
      : null
    const onAbort = signal
      ? () => { aborted = true; killTree(child) }
      : null
    if (signal) {
      if (signal.aborted) onAbort()
      else signal.addEventListener('abort', onAbort, { once: true })
    }
    child.on('error', (e) => {
      finish({ code: -1, stdout, stderr: `${stderr}\n${(e && e.message) || e}`.trim(), timedOut, aborted })
    })
    child.on('close', (code) => {
      finish({ code: typeof code === 'number' ? code : -1, stdout, stderr, timedOut, aborted })
    })
  })
}

async function movePath(src, dst) {
  try {
    await fs.rename(src, dst)
  } catch {
    await fs.cp(src, dst, { recursive: true, force: true })
    await fs.rm(src, { recursive: true, force: true })
  }
}

async function ocrGatePassed(digestDir) {
  try {
    const raw = await fs.readFile(join(digestDir, 'ocr-gate.json'), 'utf8')
    const gate = JSON.parse(raw)
    return !!(gate && gate.ok === true)
  } catch {
    return false
  }
}

export async function pickTranscript(digestDir) {
  // Burned-in subtitles are the creator's own wording, but only trust them
  // when the Python quality gate passed (ocr-gate.json ok=true). A missing
  // gate record (old archive / --skip-ocr) counts as unverified, so fall back
  // to the ASR-based corrected transcript.
  const ocrOk = await ocrGatePassed(digestDir)
  const order = ocrOk
    ? ['transcript-subtitle.txt', 'transcript-corrected.txt', 'transcript.txt']
    : ['transcript-corrected.txt', 'transcript.txt']
  for (const name of order) {
    try {
      const p = join(digestDir, name)
      const st = await fs.stat(p)
      if (st.size > 40) return await fs.readFile(p, 'utf8')
    } catch {}
  }
  return ''
}

async function ingestWork({ workDir, detail, dataRoot }) {
  const awemeId = String(detail?.aweme_id || '')
  if (!awemeId) return { ok: false, error: '作品详情缺少 aweme_id' }
  const sourceUrl = `https://www.douyin.com/video/${awemeId}`
  const sourceRevision = awemeId
  const index = await readIndex(dataRoot)
  const existing = index.entries.find(
    (e) => e.platform === 'douyin' && (e.source_url === sourceUrl || String(e.source_url || '').includes(`/video/${awemeId}`)),
  )
  if (existing) {
    let text = ''
    try { text = await pickTranscript(join(dataRoot, existing.dir, 'digest')) } catch {}
    if (!text) {
      try { text = await fs.readFile(join(dataRoot, existing.dir, 'transcript.txt'), 'utf8') } catch {}
    }
    return {
      ok: true, already: true,
      dir: existing.dir, title: existing.title, author: existing.author || '',
      transcript: text,
    }
  }

  const title = String(detail?.desc || '').replace(/\s+/g, ' ').trim() || `抖音视频 ${awemeId}`
  const author = String(detail?.author?.nickname || '').trim()
  const names = await existingFolderNames(dataRoot, 'douyin', index)
  const folder = buildFolderName({ title, author, sourceUrl, sourceRevision, existing: names })
  const entryDir = join(dataRoot, 'douyin', folder)
  if (!isInsideRoot(dataRoot, entryDir)) return { ok: false, error: 'entry path escapes data root' }
  await fs.mkdir(entryDir, { recursive: true })

  for (const name of await fs.readdir(workDir)) {
    const src = join(workDir, name)
    const dstName = name === 'meta.json' ? 'douyin-detail.json' : name
    await movePath(src, join(entryDir, dstName))
  }

  const text = await pickTranscript(join(entryDir, 'digest'))
  await fs.writeFile(join(entryDir, 'transcript.txt'), text, 'utf8')
  const durationMs = Number(detail?.video?.duration) || 0
  const meta = {
    id: `douyin-${shortId(sourceUrl, sourceRevision)}`,
    platform: 'douyin',
    key: `${sourceUrl}\u0000${sourceRevision}`,
    source_url: sourceUrl,
    source_revision: sourceRevision,
    source_kind: 'video',
    title,
    author,
    folder_name: folder,
    material_ids: [],
    captured_at: new Date().toISOString(),
    expires_at: null,
    text_chars: text.length,
    duration_ms: durationMs,
    aweme_id: awemeId,
    files: ['meta.json', 'transcript.txt', 'douyin-detail.json', 'digest/'],
  }
  await fs.writeFile(join(entryDir, 'meta.json'), JSON.stringify(meta, null, 2) + '\n', 'utf8')
  index.entries.push({ ...meta, dir: `douyin/${folder}` })
  await writeIndex(dataRoot, index)
  return {
    ok: true, already: false,
    dir: `douyin/${folder}`, title, author, transcript: text, duration_ms: durationMs,
  }
}

export function douyinToolText(value) {
  const v = value && typeof value === 'object' ? value : {}
  if (v.ok !== true) {
    const lines = [`抖音读取失败：${v.error || '未知错误'}`]
    if (v.needs_login) {
      lines.push('')
      lines.push('需要登录抖音：打开 Envoy 数据管理页 →「抖音登录」→ 打开浏览器窗口扫码；或导入浏览器扩展导出的 cookies.txt 后重试。建议使用不重要的账号（如专门注册的小号）。')
    }
    return lines.join('\n')
  }
  const lines = []
  lines.push(`【抖音】${v.title || ''}${v.author ? ' · ' + v.author : ''}`)
  lines.push(`已归档：${v.dir || ''}`)
  const text = String(v.transcript || '') || '（无可用转写文本，详见归档目录）'
  const MAX = 20000
  lines.push('')
  if (text.length > MAX) {
    lines.push(text.slice(0, MAX))
    lines.push('')
    lines.push(`…已截断（共 ${text.length} 字），完整文本见 ${v.dir}/transcript.txt`)
  } else {
    lines.push(text)
  }
  return lines.join('\n')
}

export async function runDouyinRead({ url, dataRoot, settings = {}, signal } = {}) {
  const link = String(url || '').trim()
  if (!isDouyinUrl(link)) return { ok: false, error: '仅支持抖音链接（douyin.com / v.douyin.com 等）' }
  if (!dataRoot) return { ok: false, error: 'dataRoot 未配置' }

  let config
  try {
    config = resolveDouyinConfig(settings)
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) }
  }

  const stagingBase = join(dataRoot, '.staging')
  await fs.mkdir(stagingBase, { recursive: true })
  const runDir = await fs.mkdtemp(join(stagingBase, 'douyin-'))
  try {
    const timeoutMs = Number(process.env.DOUYIN_READ_TIMEOUT_MS) || DEFAULT_TIMEOUT_MS
    const res = await runProcess(config.python, [config.script, link, '--out', runDir], {
      env: config.env, cwd: runDir, signal, timeoutMs,
    })
    if (res.aborted) return { ok: false, error: '读取被取消' }
    if (res.timedOut) return { ok: false, error: `读取超时（${Math.round(timeoutMs / 1000)}s）` }
    if (res.code !== 0) {
      const tail = (res.stderr || res.stdout || '').trim().slice(-1500)
      return {
        ok: false,
        error: tail || `digest.py 执行失败（退出码 ${res.code}）`,
        needs_login: /需要登录|登录后|login/i.test(tail),
      }
    }

    let workDir = null
    for (const de of await fs.readdir(runDir, { withFileTypes: true })) {
      if (!de.isDirectory()) continue
      const p = join(runDir, de.name)
      if (existsSync(join(p, 'meta.json')) || existsSync(join(p, 'digest'))) { workDir = p; break }
    }
    if (!workDir) return { ok: false, error: 'digest.py 未产出目录' }

    let detail
    try {
      detail = JSON.parse(await fs.readFile(join(workDir, 'meta.json'), 'utf8'))
    } catch (e) {
      return { ok: false, error: `无法读取作品 meta.json：${(e && e.message) || e}` }
    }
    return await ingestWork({ workDir, detail, dataRoot })
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) }
  } finally {
    try { await fs.rm(runDir, { recursive: true, force: true }) } catch {}
  }
}
