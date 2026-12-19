import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, writeFile, rm, readdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { syncFromEnvoy, listEntries, deleteEntries, readIndex } from '../lib/library.js'
import { removeEnvoyMaterials } from '../lib/envoy-cache.js'
import { changeDataRoot } from '../index.js'
import { readSettings, writeSettings } from '../lib/settings.js'

async function exists(p) {
  try {
    await readdir(p)
    return true
  } catch {
    return false
  }
}

test('P8 acceptance: sync across platforms, folder naming, dedupe, delete + cache cleanup', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-p8-'))
  const root = join(base, 'data')
  const envoyHome = join(base, 'envoy')
  const materials = join(envoyHome, 'materials')
  await mkdir(materials, { recursive: true })
  const future = Math.floor(Date.now() / 1000) + 3600

  const items = {
    'mat-dy1.json': { source_kind: 'video', source_url: 'https://v.douyin.com/x/', source_revision: 'r1', title_text: '【测试作者的作品】示例标题', text: 't1', expires_at: future },
    'mat-dy2.json': { source_kind: 'video', source_url: 'https://v.douyin.com/x/', source_revision: 'r2', title_text: '【测试作者的作品】示例标题', text: 't2', expires_at: future },
    'mat-bili.json': { source_kind: 'video', source_url: 'https://www.bilibili.com/video/BV1', source_revision: 'b1', title_text: 'B站视频', text: 'b', expires_at: future },
    'mat-web.json': { source_kind: 'article', source_url: 'https://example.com/a', source_revision: 'w1', title_text: '网页文章', text: 'w', expires_at: future },
  }
  for (const [name, obj] of Object.entries(items)) {
    await writeFile(join(materials, name), JSON.stringify(obj), 'utf8')
  }

  const r = await syncFromEnvoy({ root, envoyHome })
  assert.equal(r.scanned, 4)
  assert.equal(r.added, 4)

  const top = await readdir(root)
  assert.ok(top.includes('douyin'))
  assert.ok(top.includes('bilibili'))
  assert.ok(top.includes('web'))

  const dy = await readdir(join(root, 'douyin'))
  assert.equal(dy.length, 2)
  assert.ok(dy.includes('【测试作者的作品】-示例标题'))

  const entries = await listEntries(root)
  assert.equal(entries.length, 4)
  const dyLatest = entries.filter((e) => e.platform === 'douyin' && e.is_latest)
  assert.equal(dyLatest.length, 1)

  // delete the bilibili entry from the library only
  const bili = entries.find((e) => e.platform === 'bilibili')
  const del = await deleteEntries({ root, dirs: [bili.dir, '../escape'] })
  assert.equal(del.deleted.length, 1)
  assert.equal(del.errors.length, 1)
  assert.equal((await readIndex(root)).entries.length, 3)

  // delete its envoy cache by source_url+revision and remove the material file
  const cache = await removeEnvoyMaterials({
    envoyHomeDir: envoyHome,
    keys: ['https://www.bilibili.com/video/BV1\u0000b1'],
  })
  assert.deepEqual(cache.removed, ['mat-bili.json'])
  assert.equal(await exists(join(materials, 'mat-bili.json')), false)

  // re-sync after removing the bilibili cache: only the remaining three materials are present,
  // and all are already indexed, so nothing is added and nothing is duplicated
  const r2 = await syncFromEnvoy({ root, envoyHome })
  assert.equal(r2.added, 0)
  assert.equal(r2.skippedExisting, 3)

  await rm(base, { recursive: true, force: true })
})

test('P8 acceptance: root migration copies, verifies, switches settings and cleans old root', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-p8b-'))
  const oldRoot = join(base, 'old')
  const newRoot = join(base, 'new')
  const envoyHome = join(base, 'envoy')
  const mats = join(envoyHome, 'materials')
  await mkdir(mats, { recursive: true })
  await writeFile(
    join(mats, 'mat-a.json'),
    JSON.stringify({
      source_kind: 'video',
      source_url: 'https://v.douyin.com/x/',
      source_revision: 'r1',
      title_text: '【测试作者的作品】标题',
      text: 'x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    }),
    'utf8',
  )

  const prev = process.env.ENVOY_MANAGER_SETTINGS
  process.env.ENVOY_MANAGER_SETTINGS = join(base, 'settings.json')
  try {
    await writeSettings({ dataRoot: oldRoot })
    const r = await syncFromEnvoy({ root: oldRoot, envoyHome })
    assert.equal(r.added, 1)

    const res = await changeDataRoot({ dataRoot: newRoot, migrate: true })
    assert.equal(res.migrated, true)
    assert.equal((await readSettings()).dataRoot, newRoot)
    assert.equal((await readIndex(newRoot)).entries.length, 1)
    assert.deepEqual((await readdir(newRoot)).sort(), ['_index.json', 'douyin'])
    assert.equal(await exists(oldRoot), false)

    // non-empty destination is rejected
    const busy = join(base, 'busy')
    await mkdir(busy)
    await writeFile(join(busy, 'x.txt'), 'x')
    await assert.rejects(() => changeDataRoot({ dataRoot: busy, migrate: true }), /非空/)

    // unchanged root is a no-op
    const same = await changeDataRoot({ dataRoot: newRoot, migrate: true })
    assert.equal(same.unchanged, true)

    // migrate:false only rewrites settings
    const third = join(base, 'third')
    const moved = await changeDataRoot({ dataRoot: third, migrate: false })
    assert.equal(moved.migrated, false)
    assert.equal((await readSettings()).dataRoot, third)
    assert.equal((await readdir(newRoot)).includes('_index.json'), true)
  } finally {
    if (prev === undefined) delete process.env.ENVOY_MANAGER_SETTINGS
    else process.env.ENVOY_MANAGER_SETTINGS = prev
    await rm(base, { recursive: true, force: true })
  }
})

test('P8 acceptance: sync skips blocked materials and materials with pending needs', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-p8c-'))
  const root = join(base, 'data')
  const envoyHome = join(base, 'envoy')
  const materials = join(envoyHome, 'materials')
  await mkdir(materials, { recursive: true })
  const future = Math.floor(Date.now() / 1000) + 3600
  const mk = (extra) => JSON.stringify({ source_kind: 'video', source_url: 'https://v.douyin.com/x/', source_revision: 'r1', title_text: '标题', text: 't', expires_at: future, ...extra })
  await writeFile(join(materials, 'mat-needs.json'), mk({ source_revision: 'r1', operation_response: { result: 'partial', needs: [{ type: 'authenticate' }] } }), 'utf8')
  await writeFile(join(materials, 'mat-blocked.json'), mk({ source_revision: 'r2', operation_response: { result: 'blocked' } }), 'utf8')
  await writeFile(join(materials, 'mat-ok.json'), mk({ source_revision: 'r3' }), 'utf8')

  const r = await syncFromEnvoy({ root, envoyHome })
  assert.equal(r.scanned, 3)
  assert.equal(r.added, 1)
  assert.equal(r.skippedUnusable, 2)

  await rm(base, { recursive: true, force: true })
})

test('P8 acceptance: sync copies visual resources (frames) into the entry', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-p8d-'))
  const root = join(base, 'data')
  const envoyHome = join(base, 'envoy')
  const materials = join(envoyHome, 'materials')
  await mkdir(materials, { recursive: true })
  const frameSrc = join(base, 'frame-001.jpg')
  await writeFile(frameSrc, Buffer.from([0xff, 0xd8, 0xff, 0xd9]))
  const future = Math.floor(Date.now() / 1000) + 3600
  const mat = {
    source_kind: 'video', source_url: 'https://example.com/v/1', source_revision: 'rev1',
    title_text: 'Frame Test', text: 'hello', expires_at: future,
    visual_resources: [{ resource_id: 'r1', block_id: 'b1', frame_path: frameSrc }],
  }
  await writeFile(join(materials, 'mat-frames.json'), JSON.stringify(mat), 'utf8')

  const r = await syncFromEnvoy({ root, envoyHome })
  assert.equal(r.added, 1)
  const platforms = await readdir(join(root, 'web'))
  assert.equal(platforms.length, 1)
  const copied = await readdir(join(root, 'web', platforms[0], 'frames'))
  assert.equal(copied.length, 1)
  assert.match(copied[0], /frame-001\.jpg$/)

  await rm(base, { recursive: true, force: true })
})
