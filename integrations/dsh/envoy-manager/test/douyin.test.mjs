import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, writeFile, readFile, rm, mkdir } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { createServer } from 'node:http'
import { tmpdir, homedir } from 'node:os'
import { join } from 'node:path'
import { parseNetscapeCookies, importDouyinCookies } from '../lib/douyin-login.js'
import { isDouyinUrl, douyinToolText, resolveDouyinConfig, defaultDouyinRuntimeDir, pickTranscript } from '../lib/douyin.js'
import { detectBrowserChannel, normalizeBrowserChannel, profileDirName, browserLabel } from '../lib/browser.js'
import { douyinPackages, DOUYIN_VERIFY_CODE, downloadToFile, setupCacheEnv } from '../lib/douyin-setup.js'
import { injectDouyinRouting } from '../lib/routing.js'

test('parseNetscapeCookies keeps only douyin domains and handles #HttpOnly_', () => {
  const text = [
    '# Netscape HTTP Cookie File',
    '#HttpOnly_.douyin.com\tTRUE\t/\tTRUE\t1893456000\tsessionid\tsecret-value',
    '.douyin.com\tTRUE\t/\tFALSE\t0\tttwid\ttwid-value',
    '.iesdouyin.com\tTRUE\t/\tTRUE\t0\tttwid\tx',
    '.example.com\tTRUE\t/\tFALSE\t0\tfoo\tbar',
    'not-a-cookie-line',
  ].join('\n')
  const { cookies, skipped, rejected } = parseNetscapeCookies(text)
  assert.equal(cookies.length, 3)
  assert.equal(skipped, 1)
  assert.equal(rejected, 1)
  const s = cookies.find((c) => c.name === 'sessionid')
  assert.equal(s.httpOnly, true)
  assert.equal(s.domain, '.douyin.com')
  assert.equal(s.secure, true)
  assert.equal(s.expires, 1893456000)
  assert.equal(s.sameSite, 'Lax')
  const t = cookies.find((c) => c.name === 'ttwid' && c.domain === '.douyin.com')
  assert.equal(t.expires, -1)
  assert.equal(t.secure, false)
})

test('isDouyinUrl accepts douyin hosts and rejects others', () => {
  assert.equal(isDouyinUrl('https://v.douyin.com/abc/'), true)
  assert.equal(isDouyinUrl('https://www.douyin.com/video/123'), true)
  assert.equal(isDouyinUrl('https://example.com/x'), false)
  assert.equal(isDouyinUrl('not a url'), false)
  assert.equal(isDouyinUrl('https://douyin.com.evil.example/x'), false)
})

test('injectDouyinRouting adds or replaces the routing notice for douyin links', () => {
  const user = { id: 'u1', role: 'user', content: [{ type: 'text', text: '看这个 https://v.douyin.com/abc/ 谢谢' }] }
  const payload = { step: 1, messages: [user], signal: { aborted: false } }
  const out = injectDouyinRouting({ kind: 'enter', messages: [user] }, payload)
  assert.equal(out.messages.length, 2)
  assert.equal(out.messages[0].source.kind, 'envoy-link-routing')
  assert.match(out.messages[0].content[0].text, /douyin_read/)
  assert.match(out.messages[0].content[0].text, /https:\/\/v\.douyin\.com\/abc\//)

  const oldRouting = {
    id: 'r1', role: 'user', source: { kind: 'envoy-link-routing' },
    content: [{ type: 'text', text: '[envoy-link-routing]\n以下链接用 envoy_read 读：\n- https://v.douyin.com/abc/' }],
  }
  const out2 = injectDouyinRouting({ kind: 'enter', messages: [oldRouting, user] }, payload)
  assert.equal(out2.messages.length, 2)
  assert.match(out2.messages[0].content[0].text, /douyin_read/)
})

test('injectDouyinRouting leaves non-douyin input and later steps untouched', () => {
  const user = { id: 'u1', role: 'user', content: [{ type: 'text', text: 'https://example.com/x' }] }
  const base = { kind: 'enter', messages: [user] }
  assert.equal(injectDouyinRouting(base, { step: 1, messages: [user] }), base)
  const dy = { id: 'u2', role: 'user', content: [{ type: 'text', text: 'https://v.douyin.com/abc/' }] }
  const base2 = { kind: 'enter', messages: [dy] }
  assert.equal(injectDouyinRouting(base2, { step: 2, messages: [dy] }), base2)
})

test('injectDouyinRouting tells the model to use envoy_read for other links', () => {
  const user = { id: 'u1', role: 'user', content: [{ type: 'text', text: 'https://v.douyin.com/abc/ and https://example.com/x' }] }
  const out = injectDouyinRouting({ kind: 'enter', messages: [user] }, { step: 1, messages: [user] })
  const text = out.messages[0].content[0].text
  assert.match(text, /douyin_read/)
  assert.match(text, /mcp__envoy__envoy_read/)
  assert.match(text, /https:\/\/example\.com\/x/)
})

test('douyinToolText formats success, truncates long transcript and shows login guidance', () => {
  const ok = douyinToolText({ ok: true, title: 'T', author: 'A', dir: 'douyin/x', transcript: 'hello' })
  assert.match(ok, /【抖音】T · A/)
  assert.match(ok, /已归档：douyin\/x/)
  assert.match(ok, /hello/)

  const long = douyinToolText({ ok: true, title: 'T', dir: 'douyin/x', transcript: 'x'.repeat(20050) })
  assert.match(long, /已截断（共 20050 字）/)
  assert.match(long, /douyin\/x\/transcript\.txt/)

  const login = douyinToolText({ ok: false, error: 'blocked', needs_login: true })
  assert.match(login, /抖音读取失败：blocked/)
  assert.match(login, /需要登录抖音/)
  assert.match(login, /cookies\.txt/)

  const plain = douyinToolText({ ok: false, error: 'other' })
  assert.doesNotMatch(plain, /需要登录抖音/)
})

test('importDouyinCookies rejects bad files and keeps the source file', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-dyc-'))
  try {
    const other = join(base, 'other.txt')
    await writeFile(other, '# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tFALSE\t0\tfoo\tbar\n', 'utf8')
    const r1 = await importDouyinCookies({}, { path: other, deleteSource: true })
    assert.equal(r1.ok, false)
    assert.match(r1.error, /douyin\.com/)
    assert.equal(existsSync(other), true)

    const nosession = join(base, 'nosession.txt')
    await writeFile(nosession, '# Netscape HTTP Cookie File\n.douyin.com\tTRUE\t/\tFALSE\t0\tttwid\tx\n', 'utf8')
    const r2 = await importDouyinCookies({}, { path: nosession, deleteSource: true })
    assert.equal(r2.ok, false)
    assert.match(r2.error, /sessionid/)
    assert.equal(existsSync(nosession), true)

    const missing = await importDouyinCookies({}, { path: join(base, 'nope.txt'), deleteSource: true })
    assert.equal(missing.ok, false)
  } finally {
    await rm(base, { recursive: true, force: true })
  }
})

test('resolveDouyinConfig uses the automatic runtime layout and flags missing runtime', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-rt-'))
  const keys = ['DOUYIN_TOOLS_DIR', 'DOUYIN_PYTHON', 'DOUYIN_YUEYING_PYTHON', 'DOUYIN_RUNTIME_DIR', 'DOUYIN_YUEYING_BIN', 'DOUYIN_BROWSER_CHANNEL', 'DOUYIN_BROWSER_PROFILE', 'PLAYWRIGHT_BROWSERS_PATH', 'HF_HOME']
  const saved = {}
  for (const k of keys) { saved[k] = process.env[k]; delete process.env[k] }
  try {
    assert.throws(
      () => resolveDouyinConfig({ douyinRuntimeDir: join(base, 'missing') }),
      (e) => Boolean(e && e.needsSetup === true),
    )
    const win = process.platform === 'win32'
    const binDir = win ? 'Scripts' : 'bin'
    const pythonName = win ? 'python.exe' : 'python'
    const yueyingName = win ? 'yueying.exe' : 'yueying'
    const scripts = join(base, 'venv', binDir)
    await mkdir(scripts, { recursive: true })
    await writeFile(join(scripts, pythonName), '')
    await writeFile(join(scripts, yueyingName), '')
    const cfg = resolveDouyinConfig({ douyinRuntimeDir: base, douyinBrowser: 'msedge' })
    assert.equal(cfg.python, join(base, 'venv', binDir, pythonName))
    assert.equal(cfg.env.DOUYIN_YUEYING_BIN, join(base, 'venv', binDir, yueyingName))
    assert.equal(cfg.env.DOUYIN_WHISPER_MODEL, 'large-v3-turbo')
    assert.equal(cfg.env.DOUYIN_EDGE_PROFILE, join(base, 'edge-profile'))
    assert.equal(cfg.browserChannel, 'msedge')
    assert.equal(cfg.env.DOUYIN_BROWSER_CHANNEL, 'msedge')
    assert.equal(cfg.env.DOUYIN_BROWSER_PROFILE, join(base, 'edge-profile'))
    assert.equal(cfg.env.PLAYWRIGHT_BROWSERS_PATH, join(base, 'browsers'))
    assert.equal(cfg.env.HF_HOME, join(base, 'hf-cache'))
  } finally {
    for (const k of keys) {
      if (saved[k] === undefined) delete process.env[k]
      else process.env[k] = saved[k]
    }
    await rm(base, { recursive: true, force: true })
  }
})

test('resolveDouyinConfig uses the tools layout per platform', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-tools-'))
  const toolsDir = join(base, 'tools')
  const keys = ['DOUYIN_TOOLS_DIR', 'DOUYIN_PYTHON', 'DOUYIN_YUEYING_PYTHON', 'DOUYIN_RUNTIME_DIR', 'DOUYIN_YUEYING_BIN', 'DOUYIN_WHISPER_MODEL', 'DOUYIN_EDGE_PROFILE', 'DOUYIN_BROWSER_CHANNEL', 'DOUYIN_BROWSER_PROFILE', 'PLAYWRIGHT_BROWSERS_PATH', 'HF_HOME']
  const saved = {}
  for (const k of keys) { saved[k] = process.env[k]; delete process.env[k] }
  try {
    const win = process.platform === 'win32'
    const binDir = win ? 'Scripts' : 'bin'
    const pythonName = win ? 'python.exe' : 'python'
    const yueyingName = win ? 'yueying.exe' : 'yueying'
    const pydir = join(toolsDir, 'uv', 'tools', 'yueying', binDir)
    await mkdir(pydir, { recursive: true })
    await writeFile(join(pydir, pythonName), '')
    const cfg = resolveDouyinConfig({ douyinToolsDir: toolsDir, douyinRuntimeDir: join(base, 'rt'), douyinBrowser: 'msedge' })
    assert.equal(cfg.python, join(pydir, pythonName))
    assert.equal(cfg.env.DOUYIN_YUEYING_BIN, join(toolsDir, 'uv', 'bin', yueyingName))
    assert.equal(cfg.env.DOUYIN_TOOLS_DIR, toolsDir)
    assert.equal(cfg.env.DOUYIN_WHISPER_MODEL, join(toolsDir, 'models', 'faster-whisper-large-v3-turbo'))
    assert.equal(cfg.env.DOUYIN_EDGE_PROFILE, join(toolsDir, 'edge-profile'))
    assert.equal(cfg.env.DOUYIN_BROWSER_PROFILE, join(toolsDir, 'edge-profile'))
    assert.equal(cfg.env.PLAYWRIGHT_BROWSERS_PATH, join(base, 'rt', 'browsers'))
    assert.equal(cfg.env.HF_HOME, join(toolsDir, 'hf-cache'))
  } finally {
    for (const k of keys) {
      if (saved[k] === undefined) delete process.env[k]
      else process.env[k] = saved[k]
    }
    await rm(base, { recursive: true, force: true })
  }
})

test('douyin setup pins PyAV below 14 and verifies it after install', () => {
  for (const gpu of [true, false]) {
    const pkgs = douyinPackages(gpu)
    assert.ok(pkgs.includes('av<14'))
    assert.ok(pkgs.includes(gpu ? 'yueying[cuda]' : 'yueying'))
  }
  assert.match(DOUYIN_VERIFY_CODE, /av\.__version__/)
  assert.match(DOUYIN_VERIFY_CODE, /major < 14/)
})

test('downloadToFile resumes a partial .part file with a Range request', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-dl-'))
  const dest = join(base, 'model.bin.part')
  const payload = Buffer.from('0123456789abcdefghij')
  await writeFile(dest, payload.subarray(0, 5))
  const ranges = []
  const server = createServer((req, res) => {
    ranges.push(req.headers.range || '')
    if (req.headers.range === 'bytes=5-') {
      res.writeHead(206, { 'content-length': String(payload.length - 5) })
      res.end(payload.subarray(5))
    } else {
      res.writeHead(200, { 'content-length': String(payload.length) })
      res.end(payload)
    }
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  try {
    const { port } = server.address()
    const got = await downloadToFile(`http://127.0.0.1:${port}/model.bin`, dest, 'model.bin', () => {}, payload.length)
    assert.equal(got, payload.length)
    assert.equal(await readFile(dest, 'utf8'), payload.toString())
    assert.deepEqual(ranges, ['bytes=5-'])
  } finally {
    server.close()
    await rm(base, { recursive: true, force: true })
  }
})

test('detectBrowserChannel picks Edge then Chrome then bundled Chromium per platform', () => {
  const home = { HOME: '/Users/me' }
  const darwinEdge = '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge'
  const darwinChrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  assert.equal(detectBrowserChannel({ platform: 'darwin', env: home, exists: (p) => p === darwinEdge }), 'msedge')
  assert.equal(detectBrowserChannel({ platform: 'darwin', env: home, exists: (p) => p === darwinChrome }), 'chrome')
  assert.equal(detectBrowserChannel({ platform: 'darwin', env: home, exists: (p) => p === darwinEdge || p === darwinChrome }), 'msedge')
  assert.equal(detectBrowserChannel({ platform: 'darwin', env: home, exists: () => false }), 'chromium')

  const winEnv = { ProgramFiles: 'C:\\PF', 'ProgramFiles(x86)': 'C:\\PF86', LOCALAPPDATA: 'C:\\UD' }
  assert.equal(detectBrowserChannel({ platform: 'win32', env: winEnv, exists: (p) => p.endsWith('msedge.exe') }), 'msedge')
  assert.equal(detectBrowserChannel({ platform: 'win32', env: winEnv, exists: (p) => p.endsWith('chrome.exe') }), 'chrome')
  assert.equal(detectBrowserChannel({ platform: 'win32', env: winEnv, exists: () => false }), 'chromium')

  assert.equal(detectBrowserChannel({ platform: 'linux', env: { PATH: '/usr/bin:/snap/bin' }, exists: (p) => p === '/usr/bin/google-chrome' }), 'chrome')
  assert.equal(detectBrowserChannel({ platform: 'linux', env: { PATH: '/usr/bin' }, exists: (p) => p === '/usr/bin/microsoft-edge-stable' }), 'msedge')
  assert.equal(detectBrowserChannel({ platform: 'linux', env: { PATH: '/usr/bin' }, exists: () => false }), 'chromium')
})

test('DOUYIN_BROWSER_CHANNEL overrides auto detection; profile dirs are per browser', () => {
  const exists = () => true
  assert.equal(detectBrowserChannel({ platform: 'darwin', env: { DOUYIN_BROWSER_CHANNEL: 'chrome' }, exists }), 'chrome')
  assert.equal(detectBrowserChannel({ platform: 'darwin', env: { DOUYIN_BROWSER_CHANNEL: 'chromium' }, exists }), 'chromium')
  assert.equal(detectBrowserChannel({ platform: 'darwin', env: { DOUYIN_BROWSER_CHANNEL: 'auto' }, exists }), 'msedge')
  assert.equal(normalizeBrowserChannel('edge'), 'msedge')
  assert.equal(normalizeBrowserChannel('bundled'), 'chromium')
  assert.equal(profileDirName('msedge'), 'edge-profile')
  assert.equal(profileDirName('chrome'), 'chrome-profile')
  assert.equal(profileDirName('chromium'), 'chromium-profile')
  assert.equal(browserLabel('chromium'), 'Playwright Chromium')
})

test('resolveDouyinConfig passes browser channel and per-browser profile to the environment', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-br-'))
  const keys = ['DOUYIN_TOOLS_DIR', 'DOUYIN_PYTHON', 'DOUYIN_YUEYING_PYTHON', 'DOUYIN_RUNTIME_DIR', 'DOUYIN_YUEYING_BIN', 'DOUYIN_BROWSER_CHANNEL', 'DOUYIN_BROWSER_PROFILE', 'DOUYIN_EDGE_PROFILE', 'PLAYWRIGHT_BROWSERS_PATH', 'HF_HOME']
  const saved = {}
  for (const k of keys) { saved[k] = process.env[k]; delete process.env[k] }
  try {
    const win = process.platform === 'win32'
    const binDir = win ? 'Scripts' : 'bin'
    const pythonName = win ? 'python.exe' : 'python'
    const scripts = join(base, 'venv', binDir)
    await mkdir(scripts, { recursive: true })
    await writeFile(join(scripts, pythonName), '')
    const cfg = resolveDouyinConfig({ douyinRuntimeDir: base, douyinBrowser: 'chrome' })
    assert.equal(cfg.browserChannel, 'chrome')
    assert.equal(cfg.env.DOUYIN_BROWSER_CHANNEL, 'chrome')
    assert.equal(cfg.env.DOUYIN_BROWSER_PROFILE, join(base, 'chrome-profile'))
    assert.equal(cfg.env.DOUYIN_EDGE_PROFILE, join(base, 'chrome-profile'))
    assert.equal(cfg.env.PLAYWRIGHT_BROWSERS_PATH, join(base, 'browsers'))
    assert.equal(cfg.env.HF_HOME, join(base, 'hf-cache'))
  } finally {
    for (const k of keys) {
      if (saved[k] === undefined) delete process.env[k]
      else process.env[k] = saved[k]
    }
    await rm(base, { recursive: true, force: true })
  }
})

test('setupCacheEnv keeps caches inside the runtime unless explicitly overridden', () => {
  const base = join(tmpdir(), 'envoy-manager-cache-base')
  const env = setupCacheEnv(base, {})
  assert.equal(env.UV_CACHE_DIR, join(base, 'uv-cache'))
  assert.equal(env.UV_PYTHON_INSTALL_DIR, join(base, 'python'))
  assert.equal(env.PIP_CACHE_DIR, join(base, 'pip-cache'))
  assert.equal(env.PLAYWRIGHT_BROWSERS_PATH, join(base, 'browsers'))
  assert.equal(env.HF_HOME, join(base, 'hf-cache'))
  const custom = setupCacheEnv(base, { UV_CACHE_DIR: '/custom/uv', HF_HOME: '/custom/hf' })
  assert.equal(custom.UV_CACHE_DIR, '/custom/uv')
  assert.equal(custom.HF_HOME, '/custom/hf')
  assert.equal(custom.UV_PYTHON_INSTALL_DIR, join(base, 'python'))
})

test('defaultDouyinRuntimeDir picks a non-system Windows drive with enough space', () => {
  const stats = (gb) => ({ bavail: gb, bsize: 1024 ** 3 })
  const calls = []
  const picked = defaultDouyinRuntimeDir({
    platform: 'win32',
    env: { SystemDrive: 'C:' },
    statfs: (root) => {
      calls.push(root)
      if (root === 'D:\\') return stats(4)
      if (root === 'E:\\') return stats(10)
      throw new Error('ENOENT')
    },
  })
  assert.equal(picked, 'E:\\envoy-manager-runtime')
  assert.ok(!calls.includes('C:\\'))
  const fallback = defaultDouyinRuntimeDir({
    platform: 'win32',
    env: { SystemDrive: 'C:' },
    statfs: () => { throw new Error('ENOENT') },
  })
  assert.equal(fallback, join(homedir(), '.envoy-manager', 'douyin-runtime'))
})

test('pickTranscript trusts subtitles only when the OCR gate passed', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'envoy-pick-'))
  try {
    const sub = '# 字幕原文\n[00:00 - 00:00] ' + '作者字幕原文'.repeat(12) + '\n'
    const cor = '# transcript\n[00:00] ' + '校正后的口播文本'.repeat(12) + '\n'
    const asr = '# transcript\n[00:00] ' + '原始语音识别文本'.repeat(12) + '\n'
    await writeFile(join(dir, 'transcript-subtitle.txt'), sub, 'utf8')
    await writeFile(join(dir, 'transcript-corrected.txt'), cor, 'utf8')
    await writeFile(join(dir, 'transcript.txt'), asr, 'utf8')
    // no gate record (old archive): unverified OCR -> corrected / ASR
    assert.equal(await pickTranscript(dir), cor)
    await writeFile(join(dir, 'ocr-gate.json'), JSON.stringify({ ok: false, reason: 'test' }), 'utf8')
    assert.equal(await pickTranscript(dir), cor)
    await writeFile(join(dir, 'ocr-gate.json'), JSON.stringify({ ok: true, reason: 'test' }), 'utf8')
    assert.equal(await pickTranscript(dir), sub)
    await rm(join(dir, 'transcript-subtitle.txt'))
    assert.equal(await pickTranscript(dir), cor)
    await rm(join(dir, 'transcript-corrected.txt'))
    assert.equal(await pickTranscript(dir), asr)
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
})
