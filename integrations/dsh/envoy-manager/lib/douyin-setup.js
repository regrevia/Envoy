import { existsSync, promises as fs } from 'node:fs'
import { join, dirname, basename } from 'node:path'
import { spawn } from 'node:child_process'
import { douyinRuntimeDir } from './douyin.js'
import { detectBrowserChannel, normalizeBrowserChannel, profileDirName, browserLabel } from './browser.js'

const WIN = process.platform === 'win32'
const VENV_PYTHON = WIN ? ['Scripts', 'python.exe'] : ['bin', 'python']
const VENV_YUEYING = WIN ? ['Scripts', 'yueying.exe'] : ['bin', 'yueying']

// Keep caches and browser downloads inside the plugin runtime unless the user
// explicitly points an env var somewhere else.
export function setupCacheEnv(runtimeDir, baseEnv = process.env) {
  const pick = (key, fallback) => String(baseEnv?.[key] || '').trim() || fallback
  return {
    UV_CACHE_DIR: pick('UV_CACHE_DIR', join(runtimeDir, 'uv-cache')),
    UV_PYTHON_INSTALL_DIR: pick('UV_PYTHON_INSTALL_DIR', join(runtimeDir, 'python')),
    PIP_CACHE_DIR: pick('PIP_CACHE_DIR', join(runtimeDir, 'pip-cache')),
    PLAYWRIGHT_BROWSERS_PATH: pick('PLAYWRIGHT_BROWSERS_PATH', join(runtimeDir, 'browsers')),
    HF_HOME: pick('HF_HOME', join(runtimeDir, 'hf-cache')),
  }
}

function runStream(cmd, args, { env, cwd, onLog, timeoutMs = 45 * 60 * 1000 } = {}) {
  return new Promise((resolve) => {
    let child
    try {
      child = spawn(cmd, args, {
        env: { ...process.env, ...(env || {}) },
        cwd,
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
      })
    } catch (e) {
      resolve({ code: -1, stdout: '', stderr: String((e && e.message) || e) })
      return
    }
    let stdout = ''
    let stderr = ''
    let buf = ''
    let settled = false
    const timer = setTimeout(() => { try { child.kill() } catch {} }, timeoutMs)
    const emit = (chunk) => {
      const text = chunk.toString('utf8').replace(/\r/g, '')
      if (onLog) {
        buf += text
        let i
        while ((i = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, i).trimEnd()
          buf = buf.slice(i + 1)
          if (line) onLog(line)
        }
      }
    }
    child.stdout.on('data', (d) => { stdout = (stdout + d.toString('utf8')).slice(-30000); emit(d) })
    child.stderr.on('data', (d) => { stderr = (stderr + d.toString('utf8')).slice(-30000); emit(d) })
    const finish = (code) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      if (onLog && buf.trim()) onLog(buf.trim())
      buf = ''
      resolve({ code: typeof code === 'number' ? code : -1, stdout, stderr })
    }
    child.on('error', (e) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve({ code: -1, stdout, stderr: `${stderr}\n${(e && e.message) || e}`.trim() })
    })
    child.on('close', finish)
  })
}

async function probeVersion(cmd, prefixArgs) {
  const r = await runStream(cmd, [...prefixArgs, '-c', 'import sys; print("%d.%d" % sys.version_info[:2])'], { timeoutMs: 15000 })
  if (r.code !== 0) return null
  const m = String(r.stdout || '').trim().match(/^(\d+)\.(\d+)/m)
  if (!m) return null
  return [Number(m[1]), Number(m[2])]
}

async function findBasePython(reqLog) {
  const candidates = []
  if (process.env.DOUYIN_SETUP_PYTHON) candidates.push({ cmd: process.env.DOUYIN_SETUP_PYTHON, args: [] })
  if (WIN) {
    candidates.push({ cmd: 'py', args: ['-3.12'] })
    candidates.push({ cmd: 'py', args: ['-3.11'] })
    candidates.push({ cmd: 'py', args: ['-3.10'] })
    candidates.push({ cmd: 'python', args: [] })
    candidates.push({ cmd: 'python3', args: [] })
  } else {
    candidates.push({ cmd: 'python3', args: [] })
    candidates.push({ cmd: 'python', args: [] })
  }
  for (const c of candidates) {
    const v = await probeVersion(c.cmd, c.args)
    if (!v) continue
    const [maj, min] = v
    if (maj === 3 && min >= 10 && min <= 13) {
      reqLog && reqLog(`找到 Python ${maj}.${min}: ${c.cmd} ${c.args.join(' ')}`.trim())
      return c
    }
  }
  return null
}

async function findUv() {
  const candidates = [process.env.DOUYIN_UV_BIN, 'uv'].filter(Boolean)
  for (const cmd of candidates) {
    const r = await runStream(cmd, ['--version'], { timeoutMs: 15000 })
    if (r.code === 0) return { cmd, args: [] }
  }
  return null
}

async function findFileByName(dir, name) {
  let entries
  try { entries = await fs.readdir(dir, { withFileTypes: true }) } catch { return null }
  for (const de of entries) {
    const p = join(dir, de.name)
    if (de.isFile() && de.name.toLowerCase() === name.toLowerCase()) return p
    if (de.isDirectory()) {
      const found = await findFileByName(p, name)
      if (found) return found
    }
  }
  return null
}

function uvWheelFromIndex(html, baseUrl) {
  if (process.platform !== 'win32') return null
  const arch = process.arch === 'arm64' ? 'win_arm64' : 'win_amd64'
  const hrefs = [...String(html).matchAll(/href="([^"]+)"/g)]
    .map((m) => m[1].replace(/&amp;/g, '&'))
    .filter((h) => h.includes(arch) && /\.whl(#.*)?$/i.test(h))
  if (!hrefs.length) return null
  const scored = hrefs.map((h) => {
    const m = h.match(/uv-(\d+)\.(\d+)\.(\d+)/)
    const v = m ? Number(m[1]) * 1e6 + Number(m[2]) * 1e3 + Number(m[3]) : 0
    return { h: h.split('#')[0], v }
  }).sort((a, b) => b.v - a.v)
  try { return new URL(scored[0].h, baseUrl).toString() } catch { return null }
}

async function ensureUv(runtimeDir, log) {
  const binDir = join(runtimeDir, 'bin')
  const uvExe = join(binDir, process.platform === 'win32' ? 'uv.exe' : 'uv')
  if (existsSync(uvExe)) return { cmd: uvExe, args: [] }
  if (process.platform !== 'win32') return null
  const mirrors = [
    'https://pypi.tuna.tsinghua.edu.cn/simple/uv/',
    'https://repo.huaweicloud.com/repository/pypi/simple/uv/',
    'https://mirrors.cloud.tencent.com/pypi/simple/uv/',
    'https://pypi.org/simple/uv/',
    'https://mirrors.aliyun.com/pypi/simple/uv/',
  ]
  for (const indexUrl of mirrors) {
    try {
      log(`尝试从 ${new URL(indexUrl).host} 下载 uv（约 15–30 MB）…`)
      const res = await fetch(indexUrl, { signal: AbortSignal.timeout(25000) })
      if (!res.ok) throw new Error('HTTP ' + res.status)
      const html = await res.text()
      const wheelUrl = uvWheelFromIndex(html, indexUrl)
      if (!wheelUrl) throw new Error('页面里没有找到适用于本机的 uv wheel')
      const dlDir = join(runtimeDir, 'uv-download')
      await fs.mkdir(dlDir, { recursive: true })
      const whlName = basename(wheelUrl.split('?')[0]) || 'uv.whl'
      const whlPath = join(dlDir, whlName)
      log(`下载 ${whlName} …`)
      const r2 = await fetch(wheelUrl, { signal: AbortSignal.timeout(180000) })
      if (!r2.ok) throw new Error('HTTP ' + r2.status)
      const buf = Buffer.from(await r2.arrayBuffer())
      await fs.writeFile(whlPath, buf)
      log(`已下载 ${(buf.length / 1048576).toFixed(1)} MB，解压…`)
      const ex = await runStream('tar', ['-xf', whlPath, '-C', dlDir], { timeoutMs: 120000 })
      if (ex.code !== 0) throw new Error('解压 wheel 失败')
      const found = await findFileByName(dlDir, 'uv.exe')
      if (!found) throw new Error('解压后找不到 uv.exe')
      await fs.mkdir(binDir, { recursive: true })
      await fs.copyFile(found, uvExe)
      log('uv 已就绪。')
      return { cmd: uvExe, args: [] }
    } catch (e) {
      log(`此来源失败：${(e && e.message) || e}`)
    }
  }
  return null
}

// PyAV 14+ removed the metadata_errors argument that faster-whisper 1.2.1 passes to
// av.open(); keep the dependency below 14 so pip/uv never resolves a broken combo.
export function douyinPackages(hasGpu) {
  return [
    ...(hasGpu ? ['yueying[cuda]'] : ['yueying']),
    'av<14',
    'playwright',
    'rapidocr_onnxruntime',
    'opencv-python-headless',
    'jieba',
    'imageio-ffmpeg',
  ]
}

export const DOUYIN_VERIFY_CODE = [
  'import av, yueying, faster_whisper, playwright, rapidocr_onnxruntime, jieba, cv2',
  'major = int(av.__version__.split(".")[0])',
  'assert major < 14, "PyAV %s is incompatible with faster-whisper (need av<14)" % av.__version__',
  'print("DEPS_OK av=%s" % av.__version__)',
].join('; ')

const PIP_MIRRORS = [
  { label: '清华镜像', indexUrl: 'https://pypi.tuna.tsinghua.edu.cn/simple', env: { PIP_INDEX_URL: 'https://pypi.tuna.tsinghua.edu.cn/simple', UV_INDEX_URL: 'https://pypi.tuna.tsinghua.edu.cn/simple', UV_DEFAULT_INDEX: 'https://pypi.tuna.tsinghua.edu.cn/simple' } },
  { label: '华为云镜像', indexUrl: 'https://repo.huaweicloud.com/repository/pypi/simple', env: { PIP_INDEX_URL: 'https://repo.huaweicloud.com/repository/pypi/simple', UV_INDEX_URL: 'https://repo.huaweicloud.com/repository/pypi/simple', UV_DEFAULT_INDEX: 'https://repo.huaweicloud.com/repository/pypi/simple' } },
  { label: '腾讯云镜像', indexUrl: 'https://mirrors.cloud.tencent.com/pypi/simple', env: { PIP_INDEX_URL: 'https://mirrors.cloud.tencent.com/pypi/simple', UV_INDEX_URL: 'https://mirrors.cloud.tencent.com/pypi/simple', UV_DEFAULT_INDEX: 'https://mirrors.cloud.tencent.com/pypi/simple' } },
  { label: 'PyPI 官方源', indexUrl: 'https://pypi.org/simple', env: {} },
  { label: '阿里云镜像', indexUrl: 'https://mirrors.aliyun.com/pypi/simple/', env: { PIP_INDEX_URL: 'https://mirrors.aliyun.com/pypi/simple/', UV_INDEX_URL: 'https://mirrors.aliyun.com/pypi/simple/', UV_DEFAULT_INDEX: 'https://mirrors.aliyun.com/pypi/simple/' } },
]

const MODEL_DIR_NAME = 'faster-whisper-large-v3-turbo'
const MODEL_REQUIRED = ['config.json', 'preprocessor_config.json', 'tokenizer.json', 'vocabulary.json', 'model.bin']
const MODELSCOPE_API = 'https://www.modelscope.cn/api/v1/models/himyworld/fasterwhisper/repo/files?Revision=master&Root=large-v3-turbo'
const MODELSCOPE_BASE = 'https://www.modelscope.cn/models/himyworld/fasterwhisper/resolve/master/large-v3-turbo/'
const HF_MODEL_BASE = 'https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/main/'

function combineSignals(timeoutMs, outerSignal) {
  const controller = new AbortController()
  const timer = setTimeout(() => {
    controller.abort(new DOMException('operation timed out', 'TimeoutError'))
  }, timeoutMs)
  const forward = () => controller.abort(outerSignal.reason)
  if (outerSignal) {
    if (outerSignal.aborted) forward()
    else outerSignal.addEventListener('abort', forward, { once: true })
  }
  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer)
      if (outerSignal) outerSignal.removeEventListener('abort', forward)
    },
  }
}

export async function downloadToFile(url, dest, label, log, expectedSize = 0, timeoutMs = 30 * 60 * 1000, signal = null) {
  let have = 0
  try { have = (await fs.stat(dest)).size } catch {}
  if (expectedSize && have === expectedSize) return have
  if (expectedSize && have > expectedSize) have = 0
  const { signal: reqSignal, cleanup } = combineSignals(timeoutMs, signal)
  try {
    const headers = have > 0 ? { Range: `bytes=${have}-` } : {}
    const res = await fetch(url, { headers, signal: reqSignal })
    if (res.status === 416 && have > 0) {
      await fs.rm(dest, { force: true })
      cleanup()
      return downloadToFile(url, dest, label, log, expectedSize, timeoutMs, signal)
    }
    if (res.status !== 200 && res.status !== 206) throw new Error(`HTTP ${res.status}`)
    const append = have > 0 && res.status === 206
    const contentLength = Number(res.headers.get('content-length')) || 0
    const total = expectedSize || (append ? have + contentLength : contentLength) || 0
    const out = await fs.open(dest, append ? 'a' : 'w')
    let got = append ? have : 0
    let lastLog = got
    let lastTime = Date.now()
    try {
      const reader = res.body.getReader()
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        await out.write(value)
        got += value.length
        const now = Date.now()
        if (got - lastLog >= 16 * 1024 * 1024 || now - lastTime >= 10000) {
          lastLog = got
          lastTime = now
          const pct = total ? ` (${Math.round((got / total) * 100)}%)` : ''
          log(`${label}: ${(got / 1048576).toFixed(0)}${total ? '/' + (total / 1048576).toFixed(0) : ''} MB${pct}`)
        }
      }
    } finally {
      await out.close()
    }
    if (expectedSize && got !== expectedSize) throw new Error(`大小不符（期望 ${expectedSize} 实际 ${got}）`)
    return got
  } finally {
    cleanup()
  }
}

async function listModelFiles(signal = null) {
  const { signal: reqSignal, cleanup } = combineSignals(25000, signal)
  try {
    const res = await fetch(MODELSCOPE_API, { signal: reqSignal })
    if (!res.ok) throw new Error('HTTP ' + res.status)
    const j = await res.json()
    const items = (j && j.Data && Array.isArray(j.Data.Files) ? j.Data.Files : [])
      .filter((f) => f && f.Name && Number(f.Size) > 0)
      .map((f) => ({ name: f.Name, size: Number(f.Size) || 0 }))
    const names = new Set(items.map((i) => i.name))
    for (const req of MODEL_REQUIRED) if (!names.has(req)) items.push({ name: req, size: 0 })
    return items
  } catch (e) {
    if (signal?.aborted) throw e
    return MODEL_REQUIRED.map((name) => ({ name, size: 0 }))
  } finally {
    cleanup()
  }
}

async function downloadModel(runtimeDir, log, signal = null) {
  const modelDir = join(runtimeDir, 'models', MODEL_DIR_NAME)
  await fs.mkdir(modelDir, { recursive: true })
  const files = await listModelFiles(signal)
  const sources = [
    { label: 'ModelScope 镜像', base: MODELSCOPE_BASE },
    { label: 'HuggingFace 官方', base: HF_MODEL_BASE },
  ]
  let lastError = null
  for (const src of sources) {
    if (signal?.aborted) throw signal.reason || new Error('aborted')
    try {
      log(`从 ${src.label} 下载语音模型（约 1.6 GB）…`)
      for (const f of files) {
        if (signal?.aborted) throw signal.reason || new Error('aborted')
        const dest = join(modelDir, f.name)
        const part = dest + '.part'
        try {
          const st = await fs.stat(dest)
          if (f.size ? st.size === f.size : st.size > 0) continue
        } catch {}
        const url = src.base + encodeURIComponent(f.name)
        log(`下载 ${f.name}${f.size ? ` (${(f.size / 1048576).toFixed(0)} MB)` : ''} …`)
        await downloadToFile(url, part, f.name, log, f.size || 0, undefined, signal)
        await fs.rename(part, dest)
      }
      return true
    } catch (e) {
      if (signal?.aborted) throw e
      lastError = e
      log(`${src.label} 下载失败：${(e && e.message) || e}`)
    }
  }
  throw lastError || new Error('模型下载失败')
}

async function probeMirror(indexUrl) {
  const { signal, cleanup } = combineSignals(4000, null)
  const started = Date.now()
  try {
    const res = await fetch(indexUrl, { signal })
    try { await res.body?.cancel() } catch {}
    return res.ok ? Date.now() - started : null
  } catch {
    return null
  } finally {
    cleanup()
  }
}

async function rankMirrors(log) {
  const probed = await Promise.all(
    PIP_MIRRORS.map(async (m, i) => ({ m, i, ms: await probeMirror(m.indexUrl) })),
  )
  probed.sort((a, b) => {
    const an = a.ms === null
    const bn = b.ms === null
    if (an !== bn) return an ? 1 : -1
    if (!an && a.ms !== b.ms) return a.ms - b.ms
    return a.i - b.i
  })
  log('镜像探测：' + probed.map((r) => `${r.m.label} ${r.ms === null ? '不可达' : r.ms + 'ms'}`).join('，'))
  return probed.map((r) => r.m)
}

async function hasNvidiaGpu() {
  try {
    const r = await runStream('nvidia-smi', ['--query-gpu=name', '--format=csv,noheader'], { timeoutMs: 15000 })
    return r.code === 0 && String(r.stdout || '').trim().length > 0
  } catch {
    return false
  }
}

export async function runDouyinSetup({ settings = {}, onLog = () => {} } = {}) {
  const log = (s) => { try { onLog(String(s)) } catch {} }
  const runtimeDir = douyinRuntimeDir(settings)
  const venvDir = join(runtimeDir, 'venv')
  const pyExe = join(venvDir, ...VENV_PYTHON)
  const yueyingExe = join(venvDir, ...VENV_YUEYING)

  log(`抖音运行环境目录：${runtimeDir}`)
  await fs.mkdir(runtimeDir, { recursive: true })
  const cacheEnv = setupCacheEnv(runtimeDir)
  const browserChannel = normalizeBrowserChannel(settings.douyinBrowser) || detectBrowserChannel({ env: process.env })
  const browserProfile = join(runtimeDir, profileDirName(browserChannel))
  const startedAt = Date.now()
  const elapsed = () => `${Math.round((Date.now() - startedAt) / 1000)}s`

  // 模型下载与依赖安装互不依赖：并行跑，省掉串行等待；主流程失败时取消模型下载。
  const modelAbort = new AbortController()
  const modelPromise = (async () => {
    try {
      log('开始预下载语音模型（与依赖安装并行）…')
      await downloadModel(runtimeDir, log, modelAbort.signal)
      log(`语音模型已就绪（${elapsed()}）`)
    } catch (e) {
      if (modelAbort.signal.aborted) log('语音模型下载已取消。')
      else log(`模型预下载失败：${(e && e.message) || e}；首次转写时会再由 yueying 尝试下载。`)
    }
  })()

  try {
    let uv = await findUv()
    if (!uv) {
      log('未找到 uv，尝试自动下载（之后用它安装 Python 与依赖）…')
      uv = await ensureUv(runtimeDir, log)
    }
    if (!existsSync(pyExe)) {
      let created = false
      if (uv) {
        log('用 uv 创建虚拟环境（Python 3.12，如本机没有会自动下载）…')
        const r = await runStream(uv.cmd, ['venv', venvDir, '--python', '3.12'], { env: cacheEnv, onLog: log })
        created = r.code === 0 && existsSync(pyExe)
        if (!created) log('uv 创建虚拟环境失败，尝试用本机 Python…')
      }
      if (!created) {
        const base = await findBasePython(log)
        if (!base) {
          throw new Error('未找到可用的 Python 3.10–3.13，uv 自动下载也失败。请检查网络，或手动安装 Python 3.12 后点「重新安装」。')
        }
        log(`用 ${base.cmd} 创建虚拟环境…`)
        const r = await runStream(base.cmd, [...base.args, '-m', 'venv', venvDir], { onLog: log })
        if (r.code !== 0) throw new Error('创建虚拟环境失败（python -m venv）。详见上方日志。')
        created = existsSync(pyExe)
      }
      if (!created) throw new Error(`虚拟环境创建失败：找不到 ${pyExe}`)
    } else {
      log('虚拟环境已存在，跳过创建。')
    }
    if (!existsSync(pyExe)) throw new Error(`虚拟环境创建失败：找不到 ${pyExe}`)
    log(`虚拟环境就绪（${elapsed()}）`)

    const gpu = await hasNvidiaGpu()
    log(gpu ? '检测到 NVIDIA 显卡：安装 yueying[cuda]（会下载较大的 CUDA 运行库）…' : '未检测到 NVIDIA 显卡：安装 CPU 版 yueying（转写会较慢）…')
    const packages = douyinPackages(gpu)
    const env = { ...cacheEnv, PIP_DISABLE_PIP_VERSION_CHECK: '1', PYTHONUTF8: '1' }

    // 先并行探测各镜像响应时间，从最快的开始装；探测失败的排到最后仍可重试。
    const mirrors = await rankMirrors(log)
    let installed = false
    for (const mirror of mirrors) {
      log(`安装依赖（${mirror.label}）…`)
      const runEnv = { ...env, ...mirror.env }
      const r = uv
        ? await runStream(uv.cmd, ['pip', 'install', '--python', pyExe, ...packages], { env: runEnv, onLog: log })
        : await runStream(pyExe, ['-m', 'pip', 'install', '--disable-pip-version-check', ...packages], { env: runEnv, onLog: log })
      if (r.code === 0) { installed = true; break }
      log(`${mirror.label} 安装失败（退出码 ${r.code}），换下一个源重试…`)
    }
    if (!installed) throw new Error('依赖安装失败（默认源和国内镜像都试过）。详见上方日志。')
    log(`依赖安装完成（${elapsed()}）`)

    const verify = await runStream(pyExe, ['-c', DOUYIN_VERIFY_CODE], { env, timeoutMs: 120000 })
    if (verify.code !== 0 || !String(verify.stdout || '').includes('DEPS_OK')) {
      const detail = (verify.stderr || verify.stdout || '').trim().slice(-500)
      throw new Error(`依赖自检失败（导入 yueying/faster_whisper/playwright/rapidocr/jieba/cv2 或 PyAV 版本 <14 检查未通过）。${detail || '详见上方日志。'}`)
    }
    if (!existsSync(yueyingExe)) throw new Error(`找不到 yueying 可执行文件：${yueyingExe}`)
    try { await fs.mkdir(browserProfile, { recursive: true }) } catch {}
    log(`浏览器：${browserLabel(browserChannel)}（登录态保存在 ${browserProfile}）`)
    if (browserChannel === 'chromium') {
      log('未检测到系统 Edge/Chrome，下载 Playwright Chromium 到运行环境目录（约 170 MB）…')
      const br = await runStream(pyExe, ['-m', 'playwright', 'install', 'chromium'], {
        env, onLog: log, timeoutMs: 20 * 60 * 1000,
      })
      if (br.code !== 0) throw new Error('Playwright Chromium 安装失败，详见上方日志。')
    }
  } catch (e) {
    modelAbort.abort()
    await modelPromise
    throw e
  }

  await modelPromise
  log(`安装完成！总耗时 ${elapsed()}`)
  return { ok: true, runtimeDir, python: pyExe, browserChannel, browserProfile }
}
