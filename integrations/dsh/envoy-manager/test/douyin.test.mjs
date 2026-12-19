import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, writeFile, rm, mkdir } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { parseNetscapeCookies, importDouyinCookies } from '../lib/douyin-login.js'
import { isDouyinUrl, douyinToolText, resolveDouyinConfig } from '../lib/douyin.js'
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
  const keys = ['DOUYIN_TOOLS_DIR', 'DOUYIN_PYTHON', 'DOUYIN_YUEYING_PYTHON', 'DOUYIN_RUNTIME_DIR', 'DOUYIN_YUEYING_BIN']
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
    const cfg = resolveDouyinConfig({ douyinRuntimeDir: base })
    assert.equal(cfg.python, join(base, 'venv', binDir, pythonName))
    assert.equal(cfg.env.DOUYIN_YUEYING_BIN, join(base, 'venv', binDir, yueyingName))
    assert.equal(cfg.env.DOUYIN_WHISPER_MODEL, 'large-v3-turbo')
    assert.equal(cfg.env.DOUYIN_EDGE_PROFILE, join(base, 'edge-profile'))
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
  const keys = ['DOUYIN_TOOLS_DIR', 'DOUYIN_PYTHON', 'DOUYIN_YUEYING_PYTHON', 'DOUYIN_RUNTIME_DIR', 'DOUYIN_YUEYING_BIN', 'DOUYIN_WHISPER_MODEL', 'DOUYIN_EDGE_PROFILE']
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
    const cfg = resolveDouyinConfig({ douyinToolsDir: toolsDir, douyinRuntimeDir: join(base, 'rt') })
    assert.equal(cfg.python, join(pydir, pythonName))
    assert.equal(cfg.env.DOUYIN_YUEYING_BIN, join(toolsDir, 'uv', 'bin', yueyingName))
    assert.equal(cfg.env.DOUYIN_TOOLS_DIR, toolsDir)
    assert.equal(cfg.env.DOUYIN_WHISPER_MODEL, join(toolsDir, 'models', 'faster-whisper-large-v3-turbo'))
    assert.equal(cfg.env.DOUYIN_EDGE_PROFILE, join(toolsDir, 'edge-profile'))
  } finally {
    for (const k of keys) {
      if (saved[k] === undefined) delete process.env[k]
      else process.env[k] = saved[k]
    }
    await rm(base, { recursive: true, force: true })
  }
})
