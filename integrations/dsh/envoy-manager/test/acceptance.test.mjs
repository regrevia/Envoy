import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, writeFile, readFile, rm, readdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { syncFromEnvoy, listEntries, deleteEntries, readIndex } from '../lib/library.js'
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

  // delete the bilibili entry with explicit cache cleanup
  const bili = entries.find((e) => e.platform === 'bilibili')
  const del = await deleteEntries({ root, dirs: [bili.dir, '../escape'], envoyHomeDir: envoyHome, removeEnvoyCache: true })
  assert.equal(del.deleted.length, 1)
  assert.equal(del.errors.length, 1)
  assert.equal((await readIndex(root)).entries.length, 3)

  assert.deepEqual(del.cache.removed, ['mat-bili.json'])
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

test('Envoy material copies merge into the rich Douyin image_note archive', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-merge-'))
  const root = join(base, 'data')
  const envoyHome = join(base, 'envoy')
  const materials = join(envoyHome, 'materials')
  await mkdir(materials, { recursive: true })
  const future = Math.floor(Date.now() / 1000) + 3600
  const noteUrl = 'https://www.douyin.com/note/7716037063917680744'
  const folder = '【灵星社的作品】-喜欢上哪个了？'
  const dir = join(root, 'douyin', folder)
  await mkdir(dir, { recursive: true })
  const meta = {
    id: 'douyin-rich', platform: 'douyin', key: `${noteUrl}\u00007716037063917680744`,
    source_url: noteUrl, source_revision: '7716037063917680744', source_kind: 'image_note',
    title: '喜欢上哪个了？', author: '灵星社', folder_name: folder, material_ids: [],
    captured_at: new Date().toISOString(), expires_at: null, text_chars: 4, duration_ms: 0,
    aweme_id: '7716037063917680744', image_count: 7, album_total: 7, images: ['images/01.webp'],
    files: ['meta.json', 'transcript.txt', 'douyin-detail.json', 'images/', 'page.html'],
  }
  await writeFile(join(dir, 'meta.json'), JSON.stringify(meta, null, 2), 'utf8')
  await writeFile(join(dir, 'transcript.txt'), '标题', 'utf8')

  const oldFolder = '喜欢上哪个了？ - 抖音-4abd8ffa'
  const oldDir = join(root, 'douyin', oldFolder)
  await mkdir(oldDir, { recursive: true })
  const oldMeta = {
    id: 'douyin-old', platform: 'douyin', key: `${noteUrl}\u0000rev-old`,
    source_url: noteUrl, source_revision: 'rev-old', source_kind: '',
    title: '喜欢上哪个了？ - 抖音', author: '', folder_name: oldFolder,
    material_ids: ['mat-old'], captured_at: new Date().toISOString(), expires_at: null,
    text_chars: 1, files: ['meta.json', 'transcript.txt', 'material.json'],
  }
  await writeFile(join(oldDir, 'meta.json'), JSON.stringify(oldMeta, null, 2), 'utf8')
  await writeFile(join(oldDir, 'material.json'), JSON.stringify({ source_url: noteUrl, source_revision: 'rev-old' }), 'utf8')
  await writeFile(join(root, '_index.json'), JSON.stringify({
    version: 1,
    entries: [{ ...oldMeta, dir: `douyin/${oldFolder}` }, { ...meta, dir: `douyin/${folder}` }],
  }), 'utf8')

  await writeFile(join(materials, 'mat-new.json'), JSON.stringify({
    source_url: noteUrl, source_revision: 'rev-new', source_kind: '',
    title_text: '喜欢上哪个了？ - 抖音', text: 't', expires_at: future,
  }), 'utf8')

  const r = await syncFromEnvoy({ root, envoyHome })
  assert.equal(r.added, 0)
  assert.equal(r.merged, 1)
  const idx = await readIndex(root)
  assert.equal(idx.entries.length, 2)
  const target = idx.entries.find(e => e.id === meta.id)
  assert.deepEqual(target.material_ids, ['mat-new'])
  assert.deepEqual(JSON.parse(await readFile(join(oldDir, 'meta.json'), 'utf8')), oldMeta)
  const tmeta = JSON.parse(await readFile(join(dir, 'meta.json'), 'utf8'))
  assert.ok(tmeta.files.includes('materials/'))
  assert.equal((await syncFromEnvoy({ root, envoyHome })).merged, 0)
  await writeFile(join(dir, 'meta.json'), '{')
  await writeFile(join(materials, 'mat-later.json'), JSON.stringify({
    source_url: noteUrl, source_revision: 'later', expires_at: future,
  }))
  assert.equal((await syncFromEnvoy({ root, envoyHome })).failed.length, 1)
  assert.equal(await readFile(join(dir, 'meta.json'), 'utf8'), '{')
  assert.deepEqual((await readIndex(root)).entries, idx.entries)

  await rm(base, { recursive: true, force: true })
})
