import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { mkdtemp, mkdir, writeFile, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { apply } from '../index.js'
import { syncFromEnvoy, readIndex } from '../lib/library.js'
import { writeSettings } from '../lib/settings.js'

test('both routes require explicit boolean consent even with legacy cleanup enabled', async t => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-delete-routes-'))
  const root = join(base, 'archive')
  const envoyHome = join(base, 'cache')
  const routes = new Map()
  const server = createServer((req, res) => routes.get(req.url)(req, res))
  const saved = { ENVOY_HOME: process.env.ENVOY_HOME, ENVOY_MANAGER_SETTINGS: process.env.ENVOY_MANAGER_SETTINGS }
  t.after(async () => {
    server.close()
    for (const [k, v] of Object.entries(saved)) {
      if (v === undefined) delete process.env[k]
      else process.env[k] = v
    }
    await rm(base, { recursive: true, force: true })
  })
  process.env.ENVOY_HOME = envoyHome
  process.env.ENVOY_MANAGER_SETTINGS = join(base, 'settings.json')
  await writeSettings({ dataRoot: root, autoSyncOnStart: false, deleteEnvoyCache: true })
  await mkdir(join(envoyHome, 'materials'), { recursive: true })
  const file = join(envoyHome, 'materials', 'mat-route.json')
  apply({
    on() {},
    inject([name], fn) {
      if (name === 'webServer') fn({
        effect: f => f(),
        webServer: { register: ({ path, handler }) => routes.set(path, handler) },
      })
    },
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  for (const path of ['delete', 'delete-platform']) {
    for (const flag of [undefined, false, 'true', 1, true]) {
      await writeFile(file, JSON.stringify({ source_url: 'https://example.com/x', source_revision: 'v1', text: 'ok' }))
      await syncFromEnvoy({ root, envoyHome })
      const [entry] = (await readIndex(root)).entries
      const res = await fetch(`http://127.0.0.1:${server.address().port}/envoy-manager/${path}`, {
        method: 'POST',
        body: JSON.stringify({ dirs: [entry.dir], platform: entry.platform, removeEnvoyCache: flag }),
      })
      assert.deepEqual((await res.json()).deleted, [entry.dir])
      if (flag === true) await assert.rejects(readFile(file), { code: 'ENOENT' })
      else assert.ok(await readFile(file))
    }
  }
})
