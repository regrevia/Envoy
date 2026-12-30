import { promises as fs } from 'node:fs'
import { join, isAbsolute } from 'node:path'
import { homedir } from 'node:os'
import { readSettings, writeSettings, isValidDataRoot } from './lib/settings.js'
import { syncFromEnvoy, readIndex, listEntries, dirSize, checkedArchivePath, deleteEntries, isInsideRoot } from './lib/library.js'
import { envoyHome, resolveEnvoyBin, envoyCacheStatus, envoyCachePrune } from './lib/envoy-cache.js'
import { runDouyinRead, douyinToolText, douyinRuntimeDir } from './lib/douyin.js'
import { detectBrowserChannel, normalizeBrowserChannel, browserLabel } from './lib/browser.js'
import { douyinLoginStatus, startDouyinLogin, importDouyinCookies, clearDouyinLogin } from './lib/douyin-login.js'
import { injectDouyinRouting } from './lib/routing.js'
import { runDouyinSetup } from './lib/douyin-setup.js'

export const name = 'envoy-manager'

const VERSION = '0.2.3'
const AUTO_SYNC_THROTTLE_MS = 60_000

const state = {
  running: null,
  last: null,
  lastAutoAt: 0,
  douyin: null,
  douyinTool: false,
  douyinLogin: null,
  douyinStatus: null,
  douyinLoginLast: null,
  douyinSetup: null,
}

async function performSync(reason) {
  const settings = await readSettings()
  const startedAt = Date.now()
  const report = await syncFromEnvoy({ root: settings.dataRoot, envoyHome: envoyHome() })
  const entry = {
    at: new Date().toISOString(),
    reason,
    duration_ms: Date.now() - startedAt,
    report,
  }
  state.last = entry
  return entry
}

function syncNow(reason) {
  if (state.running) return state.running
  state.running = performSync(reason).finally(() => {
    state.running = null
  })
  return state.running
}

function isLoopback(address) {
  const a = String(address || '')
  return a === '127.0.0.1' || a === '::1' || a === '::ffff:127.0.0.1'
}

function sendJson(response, statusCode, payload) {
  const body = JSON.stringify(payload)
  response.writeHead(statusCode, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
  })
  response.end(body)
}

async function readJsonBody(request, maxBytes = 1024 * 1024) {
  const chunks = []
  let size = 0
  for await (const chunk of request) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
    size += buf.length
    if (size > maxBytes) throw new Error('request body too large')
    chunks.push(buf)
  }
  const raw = Buffer.concat(chunks).toString('utf8').trim()
  return raw ? JSON.parse(raw) : {}
}

async function entriesPayload(root) {
  const entries = await listEntries(root)
  const withSizes = await Promise.all(
    entries.map(async (e) => {
      let size = 0
      try {
        size = await dirSize(join(root, e.dir))
      } catch {}
      return { ...e, size_bytes: size }
    }),
  )
  withSizes.sort((a, b) => String(b.captured_at || '').localeCompare(String(a.captured_at || '')))
  const latest = withSizes.filter((e) => e.is_latest)
  const byPlatform = {}
  for (const e of latest) byPlatform[e.platform] = (byPlatform[e.platform] || 0) + 1
  const totalBytes = withSizes.reduce((a, e) => a + e.size_bytes, 0)
  return {
    ok: true,
    dataRoot: root,
    entries: withSizes,
    total_entries: withSizes.length,
    latest_entries: latest.length,
    total_bytes: totalBytes,
    by_platform: byPlatform,
  }
}

export async function changeDataRoot({ dataRoot, migrate }) {
  if (!isValidDataRoot(dataRoot)) throw new Error('dataRoot must be an absolute path')
  const newRoot = String(dataRoot).trim()
  const settings = await readSettings()
  const oldRoot = settings.dataRoot
  if (newRoot === oldRoot) return { ok: true, dataRoot: newRoot, migrated: false, unchanged: true }

  await fs.mkdir(newRoot, { recursive: true })
  const probe = join(newRoot, `.envoy-manager-write-${process.pid}`)
  await fs.writeFile(probe, 'ok')
  await fs.rm(probe, { force: true })

  let migrated = false
  let oldIndex = { entries: [] }
  try {
    oldIndex = await readIndex(oldRoot)
  } catch {}

  if (migrate && oldIndex.entries.length > 0) {
    const from = await fs.realpath(oldRoot)
    const to = await fs.realpath(newRoot)
    if (isInsideRoot(from, to) || isInsideRoot(to, from)) throw new Error('迁移目录不能重叠')
    for (const entry of oldIndex.entries) await checkedArchivePath(oldRoot, entry)
    const existing = await fs.readdir(newRoot)
    if (existing.length > 0) throw new Error('目标目录非空，无法迁移（请选空目录或先清理）')
    for (const item of await fs.readdir(oldRoot)) {
      await fs.cp(join(oldRoot, item), join(newRoot, item), { recursive: true })
    }
    const newIndex = await readIndex(newRoot)
    if (newIndex.entries.length !== oldIndex.entries.length) {
      throw new Error('迁移校验失败：索引条目数不一致')
    }
    for (const e of newIndex.entries) {
      try {
        await checkedArchivePath(newRoot, e)
      } catch {
        throw new Error('迁移校验失败：缺少目录 ' + e.dir)
      }
    }
    migrated = true
  }

  await writeSettings({ dataRoot: newRoot })

  if (migrated) {
    for (const e of oldIndex.entries) {
      try {
        await fs.rm(await checkedArchivePath(oldRoot, e), { recursive: true })
      } catch {}
    }
    try {
      await fs.rm(join(oldRoot, '_index.json'), { force: true })
    } catch {}
    for (const platform of [...new Set(oldIndex.entries.map((e) => e.platform))]) {
      try {
        await fs.rmdir(join(oldRoot, platform))
      } catch {}
    }
    try {
      await fs.rmdir(oldRoot)
    } catch {}
  }
  return { ok: true, dataRoot: newRoot, migrated, oldRoot }
}


function guard(handler) {
  return async (request, response) => {
    if (!isLoopback(request.socket?.remoteAddress)) {
      return sendJson(response, 403, { ok: false, error: 'forbidden' })
    }
    try {
      await handler(request, response)
    } catch (e) {
      sendJson(response, 500, { ok: false, error: String((e && e.message) || e) })
    }
  }
}

export function apply(ctx) {
  readSettings()
    .then((settings) => {
      if (settings.autoSyncOnStart) syncNow('startup').catch(() => {})
    })
    .catch(() => {})

  // Read-time archive: after a successful Envoy read, pull the new material
  // (and its frames/resources) into the library immediately, instead of
  // waiting for the 24h cache to expire.
  ctx.on('tools/result', (exec, result) => {
    try {
      const name = String((exec && exec.name) || '')
      if (!name.includes('envoy') && !name.includes('douyin')) return
      let ids = []
      try {
        const raw = JSON.stringify((result && result.content) || [])
        const found = raw.match(/mat-[0-9a-f]{16,}/g)
        if (found) ids = [...new Set(found)]
      } catch {}
      const rec = {
        at: new Date().toISOString(),
        name,
        isError: Boolean(result && result.isError),
        material_ids: ids,
        args: exec && exec.arguments ? Object.keys(exec.arguments) : [],
      }
      const logDir = join(homedir(), '.envoy-manager')
      fs.mkdir(logDir, { recursive: true })
        .then(() => fs.appendFile(join(logDir, 'tools-result.log'), JSON.stringify(rec) + '\n'))
        .catch(() => {})
      if (!(result && result.isError) &&
          (name === 'envoy_read' || name.endsWith('__envoy_read'))) {
        syncNow('read').catch(() => {})
      }
    } catch {}
  })

  // Route Douyin links to the dedicated reader instead of envoy_read.
  ctx.on('agent/pre-step', async (payload, next) => {
    const decision = await next()
    try {
      return injectDouyinRouting(decision, payload)
    } catch {
      return decision
    }
  })

  const beginDouyinSetup = () => {
    if (state.douyinSetup && state.douyinSetup.running) return
    const entry = { running: true, done: false, error: null, log: [], startedAt: new Date().toISOString() }
    state.douyinSetup = entry
    ;(async () => {
      try {
        const settings = await readSettings()
        await runDouyinSetup({
          settings,
          onLog: (line) => {
            entry.log.push(String(line))
            if (entry.log.length > 300) entry.log.splice(0, entry.log.length - 300)
          },
        })
        entry.done = true
      } catch (e) {
        entry.error = String((e && e.message) || e)
        entry.done = true
      } finally {
        entry.running = false
        state.douyinStatus = null
      }
    })()
  }

  ctx.inject(['webServer'], (host) => {
    host.effect(() => {
      const routes = []
      const addRoute = (path, handler, label) => {
        routes.push(host.webServer.register({ kind: 'exact', path, handler: guard(handler) }, label))
      }

      addRoute('/envoy-manager/status', async (request, response) => {
        if (request.method !== 'GET') {
          response.writeHead(405, { allow: 'GET' })
          return response.end()
        }
        const settings = await readSettings()
        let count = 0
        try {
          count = (await readIndex(settings.dataRoot)).entries.length
        } catch {}
        const browserChannel = normalizeBrowserChannel(settings.douyinBrowser) || detectBrowserChannel({ env: process.env })
        sendJson(response, 200, {
          ok: true,
          name: 'envoy-manager',
          version: VERSION,
          dataRoot: settings.dataRoot,
          douyinRuntimeDir: douyinRuntimeDir(settings),
          douyinBrowser: browserChannel,
          douyinBrowserLabel: browserLabel(browserChannel),
          entries: count,
          lastSync: state.last,
          syncing: Boolean(state.running),
          douyinRunning: Boolean(state.douyin),
          douyinTool: Boolean(state.douyinTool),
          douyinLoginRunning: Boolean(state.douyinLogin),
          time: new Date().toISOString(),
        })
      }, 'envoy-manager status')

      addRoute('/envoy-manager/sync', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        const url = new URL(request.url || '/', 'http://localhost')
        const auto = url.searchParams.get('auto') === '1' || url.searchParams.get('trigger') === 'open'
        const settings = await readSettings()
        if (auto) {
          if (!settings.autoSyncOnOpen) {
            return sendJson(response, 200, { ok: true, skipped: true, reason: 'disabled', last: state.last })
          }
          if (Date.now() - state.lastAutoAt < AUTO_SYNC_THROTTLE_MS) {
            return sendJson(response, 200, { ok: true, skipped: true, reason: 'throttled', last: state.last })
          }
          state.lastAutoAt = Date.now()
        }
        const entry = await syncNow(auto ? 'open' : 'manual')
        sendJson(response, 200, { ok: true, auto, ...entry })
      }, 'envoy-manager sync')

      addRoute('/envoy-manager/entries', async (request, response) => {
        if (request.method !== 'GET') {
          response.writeHead(405, { allow: 'GET' })
          return response.end()
        }
        const settings = await readSettings()
        sendJson(response, 200, await entriesPayload(settings.dataRoot))
      }, 'envoy-manager entries')

      addRoute('/envoy-manager/entry', async (request, response) => {
        if (request.method !== 'GET') {
          response.writeHead(405, { allow: 'GET' })
          return response.end()
        }
        const url = new URL(request.url || '/', 'http://localhost')
        const dir = url.searchParams.get('dir') || ''
        if (!dir) return sendJson(response, 400, { ok: false, error: 'dir required' })
        const settings = await readSettings()
        const root = settings.dataRoot
        if (dir.includes('..') || !isInsideRoot(root, join(root, dir))) {
          return sendJson(response, 400, { ok: false, error: 'invalid dir' })
        }
        const entries = await listEntries(root)
        const entry = entries.find((e) => e.dir === dir)
        if (!entry) return sendJson(response, 404, { ok: false, error: 'entry not found' })
        const target = join(root, dir)
        const files = []
        try {
          const names = await fs.readdir(target, { withFileTypes: true })
          for (const de of names) {
            if (!de.isFile()) continue
            try {
              files.push({ name: de.name, size_bytes: (await fs.stat(join(target, de.name))).size })
            } catch {}
          }
        } catch {}
        let preview = ''
        try {
          preview = (await fs.readFile(join(target, 'transcript.txt'), 'utf8')).slice(0, 4000)
        } catch {}
        const digestFiles = []
        let citations = ''
        let frameCount = 0
        try {
          const digestDir = join(target, 'digest')
          for (const de of await fs.readdir(digestDir, { withFileTypes: true })) {
            if (!de.isFile()) continue
            try {
              digestFiles.push({ name: de.name, size_bytes: (await fs.stat(join(digestDir, de.name))).size })
            } catch {}
          }
          try {
            citations = (await fs.readFile(join(digestDir, 'citations.md'), 'utf8')).slice(0, 4000)
          } catch {}
        } catch {}
        try {
          frameCount = (await fs.readdir(join(target, 'frames'))).length
        } catch {}
        if (!frameCount) {
          try {
            frameCount = (await fs.readdir(join(target, 'digest', 'frames'))).length
          } catch {}
        }
        sendJson(response, 200, {
          ok: true, entry, files,
          digest_files: digestFiles,
          citations,
          frame_count: frameCount,
          transcript_preview: preview,
        })
      }, 'envoy-manager entry')

      addRoute('/envoy-manager/delete', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        const body = await readJsonBody(request)
        const dirs = Array.isArray(body.dirs) ? body.dirs.map(String) : []
        if (!dirs.length) return sendJson(response, 400, { ok: false, error: 'dirs required' })
        const settings = await readSettings()
        const result = await deleteEntries({ root: settings.dataRoot, dirs, removeEnvoyCache: body.removeEnvoyCache === true })
        sendJson(response, 200, { ok: result.errors.length === 0 && !result.cache?.errors.length, ...result })
      }, 'envoy-manager delete')

      addRoute('/envoy-manager/delete-platform', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        const body = await readJsonBody(request)
        const platform = String(body.platform || '')
        if (!platform) return sendJson(response, 400, { ok: false, error: 'platform required' })
        const settings = await readSettings()
        const entries = (await listEntries(settings.dataRoot)).filter((e) => e.platform === platform)
        const dirs = entries.map((e) => e.dir)
        if (!dirs.length) {
          return sendJson(response, 200, { ok: true, deleted: [], notFound: [], errors: [], cache: { removed: [] } })
        }
        const result = await deleteEntries({ root: settings.dataRoot, dirs, removeEnvoyCache: body.removeEnvoyCache === true })
        sendJson(response, 200, { ok: result.errors.length === 0 && !result.cache?.errors.length, ...result })
      }, 'envoy-manager delete-platform')

      addRoute('/envoy-manager/cache', async (request, response) => {
        if (request.method !== 'GET') {
          response.writeHead(405, { allow: 'GET' })
          return response.end()
        }
        const settings = await readSettings()
        const bin = resolveEnvoyBin(settings)
        if (!bin) return sendJson(response, 200, { ok: false, error: 'envoy binary not found' })
        try {
          const status = await envoyCacheStatus(bin)
          sendJson(response, 200, { ok: true, bin, status })
        } catch (e) {
          sendJson(response, 200, { ok: false, bin, error: String((e && e.message) || e) })
        }
      }, 'envoy-manager cache')

      addRoute('/envoy-manager/prune', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        const body = await readJsonBody(request)
        const dryRun = body.dryRun !== false
        const settings = await readSettings()
        const bin = resolveEnvoyBin(settings)
        if (!bin) return sendJson(response, 200, { ok: false, error: 'envoy binary not found' })
        try {
          const result = await envoyCachePrune(bin, { dryRun })
          sendJson(response, 200, { ok: true, dryRun, result })
        } catch (e) {
          sendJson(response, 200, { ok: false, error: String((e && e.message) || e) })
        }
      }, 'envoy-manager prune')

      addRoute('/envoy-manager/douyin/status', async (request, response) => {
        if (request.method !== 'GET') {
          response.writeHead(405, { allow: 'GET' })
          return response.end()
        }
        const settings = await readSettings()
        const browserChannel = normalizeBrowserChannel(settings.douyinBrowser) || detectBrowserChannel({ env: process.env })
        const browserInfo = {
          browser_channel: browserChannel,
          browser_label: browserLabel(browserChannel),
          douyin_runtime_dir: douyinRuntimeDir(settings),
        }
        if (state.douyinLogin) {
          return sendJson(response, 200, {
            ok: true, logging_in: true, started_at: state.douyinLogin.startedAt, ...browserInfo,
          })
        }
        if (state.douyinStatus && Date.now() - state.douyinStatus.at < 3000) {
          return sendJson(response, 200, { ...state.douyinStatus.data, ...browserInfo })
        }
        const data = await douyinLoginStatus(settings)
        const payload = { logging_in: false, ...data, ...browserInfo }
        if (payload.needs_setup && !state.douyinSetup) beginDouyinSetup()
        payload.setup_running = Boolean(state.douyinSetup && state.douyinSetup.running)
        state.douyinStatus = { at: Date.now(), data: payload }
        sendJson(response, 200, payload)
      }, 'envoy-manager douyin status')

      addRoute('/envoy-manager/douyin/login', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        if (state.douyinLogin) {
          return sendJson(response, 200, { ok: true, started: false, already: true })
        }
        const settings = await readSettings()
        try {
          const { child } = startDouyinLogin(settings)
          const entry = { child, startedAt: new Date().toISOString(), log: '' }
          state.douyinLogin = entry
          state.douyinStatus = null
          const onData = (d) => { entry.log = (entry.log + String(d)).slice(-4000) }
          child.stdout?.setEncoding?.('utf8')
          child.stderr?.setEncoding?.('utf8')
          child.stdout?.on('data', onData)
          child.stderr?.on('data', onData)
          child.on('error', (e) => { entry.log += `\n${(e && e.message) || e}` })
          child.on('close', (code) => {
            if (state.douyinLogin === entry) state.douyinLogin = null
            state.douyinStatus = null
            state.douyinLoginLast = { at: new Date().toISOString(), exit_code: code, log: entry.log }
          })
          sendJson(response, 200, { ok: true, started: true })
        } catch (e) {
          sendJson(response, 200, { ok: false, error: String((e && e.message) || e) })
        }
      }, 'envoy-manager douyin login')

      addRoute('/envoy-manager/douyin/import-cookies', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        if (state.douyinLogin) {
          return sendJson(response, 200, { ok: false, error: '登录窗口还开着，请先关闭登录窗口再导入 cookies' })
        }
        const body = await readJsonBody(request)
        const settings = await readSettings()
        const result = await importDouyinCookies(settings, {
          path: body.path,
          deleteSource: body.deleteSource !== false,
        })
        state.douyinStatus = null
        sendJson(response, 200, result)
      }, 'envoy-manager douyin import cookies')

      addRoute('/envoy-manager/douyin/logout', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        if (state.douyinLogin) {
          return sendJson(response, 200, { ok: false, error: '登录窗口还开着，请先关闭登录窗口' })
        }
        const settings = await readSettings()
        const result = await clearDouyinLogin(settings)
        state.douyinStatus = null
        sendJson(response, 200, result)
      }, 'envoy-manager douyin logout')

      addRoute('/envoy-manager/douyin/setup', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        beginDouyinSetup()
        sendJson(response, 200, { ok: true, started: true })
      }, 'envoy-manager douyin setup')

      addRoute('/envoy-manager/douyin/setup/status', async (request, response) => {
        if (request.method !== 'GET') {
          response.writeHead(405, { allow: 'GET' })
          return response.end()
        }
        const s = state.douyinSetup
        sendJson(response, 200, {
          ok: true,
          running: Boolean(s && s.running),
          done: Boolean(s && s.done),
          error: s && s.error ? s.error : null,
          log: s && Array.isArray(s.log) ? s.log.slice(-80) : [],
          started_at: s ? s.startedAt : null,
        })
      }, 'envoy-manager douyin setup status')

      addRoute('/envoy-manager/settings', async (request, response) => {
        if (request.method === 'GET') {
          const settings = await readSettings()
          return sendJson(response, 200, { ok: true, settings, envoyBin: resolveEnvoyBin(settings) })
        }
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'GET, POST' })
          return response.end()
        }
        const body = await readJsonBody(request)
        const patch = {}
        for (const key of ['autoSyncOnOpen', 'autoSyncOnStart']) {
          if (typeof body[key] === 'boolean') patch[key] = body[key]
        }
        if (typeof body.envoyBin === 'string') patch.envoyBin = body.envoyBin.trim()
        if (typeof body.douyinRuntimeDir === 'string') {
          const v = body.douyinRuntimeDir.trim()
          if (v && !isAbsolute(v)) throw new Error('运行环境位置必须是绝对路径')
          patch.douyinRuntimeDir = v
        }
        if (typeof body.douyinToolsDir === 'string') patch.douyinToolsDir = body.douyinToolsDir.trim()
        if (typeof body.douyinPython === 'string') patch.douyinPython = body.douyinPython.trim()
        const settings = await writeSettings(patch)
        sendJson(response, 200, { ok: true, settings })
      }, 'envoy-manager settings')

      addRoute('/envoy-manager/settings/root', async (request, response) => {
        if (request.method !== 'POST') {
          response.writeHead(405, { allow: 'POST' })
          return response.end()
        }
        const body = await readJsonBody(request)
        const result = await changeDataRoot({ dataRoot: body.dataRoot, migrate: body.migrate === true })
        sendJson(response, 200, result)
      }, 'envoy-manager settings root')

      return () => {
        for (const dispose of routes) {
          try {
            if (typeof dispose === 'function') dispose()
            else if (dispose && typeof dispose.dispose === 'function') dispose.dispose()
          } catch {}
        }
      }
    })
  })

  ctx.inject(['tools'], (host) => {
    host.tools.register({
      name: 'douyin_read',
      description: 'Read a Douyin video or image-post (图文) link and archive it. Videos use a real Chromium-based browser page (Edge, Chrome, or bundled Playwright Chromium) to fetch detail and run local speech-to-text plus OCR subtitle correction; image posts (/note/<id>) open the page in the same browser, count dySwiperSlide slides and download the clean tplv-dy-aweme-images originals. Works for public items without login. Only for requested work archives. For comment or reply links use envoy_read with the original URL. First read returns the transcript (default limit 20000 chars); an already archived video repeated read returns title/author/char count/archive path plus a short preview, not the full transcript — pass full=true to get the full transcript. Image posts return the image list and archive folder.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          url: { type: 'string', description: 'Douyin link: v.douyin.com short link or www.douyin.com/video|note/<id>' },
          full: { type: 'boolean', description: 'Return the full transcript (bypasses the 20000-char default output limit and the short receipt for already-archived videos).' },
        },
        required: ['url'],
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: true,
          properties: {
            ok: { type: 'boolean' },
            dir: { type: 'string' },
            title: { type: 'string' },
            author: { type: 'string' },
            transcript: { type: 'string' },
            transcript_chars: { type: 'number' },
            transcript_preview: { type: 'string' },
            error: { type: 'string' },
            needs_login: { type: 'boolean' },
            already: { type: 'boolean' },
            kind: { type: 'string' },
            images: { type: 'array', items: { type: 'string' } },
            image_count: { type: 'number' },
            album_total: { type: 'number' },
            abs_dir: { type: 'string' },
          },
          required: ['ok'],
        },
        render(args, value) {
          return [{ type: 'text', text: douyinToolText(value, { full: args && args.full === true }) }]
        },
      },
      async execute(args, exec) {
        const url = args && typeof args.url === 'string' ? args.url.trim() : ''
        const full = args && args.full === true
        if (!url) return { ok: false, error: 'url 不能为空' }
        if (state.douyin) return { ok: false, error: '已有抖音读取任务在运行，请稍后再试' }
        state.douyin = { startedAt: new Date().toISOString(), url }
        try {
          const settings = await readSettings()
          const r = await runDouyinRead({ url, dataRoot: settings.dataRoot, settings, signal: exec.signal, full })
          if (!r.ok) {
            const out = { ok: false, error: String(r.error || '读取失败') }
            if (typeof r.needs_login === 'boolean') out.needs_login = r.needs_login
            return out
          }
          const out = {
            ok: true,
            dir: r.dir,
            title: r.title || '',
            author: r.author || '',
            transcript: r.transcript || '',
          }
          if (r.already) out.already = true
          if (r.transcript_chars !== undefined) out.transcript_chars = r.transcript_chars
          if (r.transcript_preview !== undefined) out.transcript_preview = r.transcript_preview
          if (r.kind) out.kind = r.kind
          if (Array.isArray(r.images)) out.images = r.images
          if (r.image_count !== undefined) out.image_count = r.image_count
          if (r.album_total !== undefined) out.album_total = r.album_total
          if (r.abs_dir) out.abs_dir = r.abs_dir
          return out
        } finally {
          state.douyin = null
        }
      },
    })
    state.douyinTool = true
  })
}

export default { name, apply }
