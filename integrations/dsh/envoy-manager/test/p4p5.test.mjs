import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, writeFile, readFile, rm, readdir, access } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { syncFromEnvoy, deleteEntries, dirSize, readIndex, writeIndex } from '../lib/library.js'
import { removeEnvoyMaterials, resolveEnvoyBin } from '../lib/envoy-cache.js'

async function exists(p) {
  try {
    await access(p)
    return true
  } catch {
    return false
  }
}

test('deleteEntries removes folder and index entry and rejects traversal', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-p5-'))
  const root = join(base, 'data')
  const envoyHome = join(base, 'envoy')
  const materials = join(envoyHome, 'materials')
  await mkdir(materials, { recursive: true })
  await writeFile(
    join(materials, 'mat-aaaa.json'),
    JSON.stringify({
      source_kind: 'video',
      source_url: 'https://v.douyin.com/x/',
      source_revision: 'r1',
      title_text: '【测试作者的作品】示例标题',
      text: 'hello',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    }),
    'utf8',
  )

  const r = await syncFromEnvoy({ root, envoyHome })
  assert.equal(r.added, 1)
  const after = await readIndex(root)
  assert.equal(after.entries.length, 1)
  const dir = after.entries[0].dir
  assert.ok(await exists(join(root, dir)))
  assert.ok((await dirSize(join(root, dir))) > 0)

  const del = await deleteEntries({ root, dirs: [dir, '../escape', 'nope/missing'] })
  assert.equal(del.cache, null)
  assert.ok(await exists(join(materials, 'mat-aaaa.json')))
  assert.deepEqual(del.deleted, [dir])
  assert.equal(del.errors.length, 1)
  assert.equal(del.notFound.length, 1)
  assert.equal(await exists(join(root, dir)), false)
  assert.equal((await readIndex(root)).entries.length, 0)

  await rm(base, { recursive: true, force: true })
})

test('removeEnvoyMaterials removes matching material files and their expires sidecars', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-p5b-'))
  const envoyHome = join(base, 'envoy')
  const materials = join(envoyHome, 'materials')
  await mkdir(materials, { recursive: true })

  const url = 'https://v.douyin.com/x/'
  await writeFile(join(materials, 'mat-one.json'), JSON.stringify({ source_url: url, source_revision: 'r1', text: 'a' }))
  await writeFile(join(materials, 'mat-one.expires'), '123')
  await writeFile(join(materials, 'mat-two.json'), JSON.stringify({ source_url: url, source_revision: 'r2', text: 'b' }))
  await writeFile(join(materials, 'mat-two.expires'), '456')

  const out = await removeEnvoyMaterials({ envoyHomeDir: envoyHome, candidates: new Map([['mat-one', url + '\u0000r1'], ['mat-two', url + '\u0000r1']]) })
  assert.deepEqual(out.removed, ['mat-one.json'])
  assert.equal(await exists(join(materials, 'mat-one.json')), false)
  assert.equal(await exists(join(materials, 'mat-one.expires')), false)
  assert.equal(await exists(join(materials, 'mat-two.json')), true)
  assert.equal(await exists(join(materials, 'mat-two.expires')), true)

  const out2 = await removeEnvoyMaterials({ envoyHomeDir: envoyHome, candidates: new Map([['mat-two', url + '\u0000r2']]) })
  assert.deepEqual(out2.removed, ['mat-two.json'])
  assert.equal(await exists(join(materials, 'mat-two.json')), false)

  await rm(base, { recursive: true, force: true })
})

test('resolveEnvoyBin honours an explicit existing path', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-p5c-'))
  const fake = join(base, 'envoy.exe')
  await writeFile(fake, 'x')
  assert.equal(resolveEnvoyBin({ envoyBin: fake }), fake)
  await rm(base, { recursive: true, force: true })
})

test('partial failure preserves failed and shared materials and their expiry files', async t => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-partial-'))
  t.after(() => rm(base, { recursive: true, force: true }))
  const root = join(base, 'archive')
  const materials = join(base, 'materials')
  await mkdir(materials)
  const entries = []
  for (const name of ['ok', 'failed', 'shared', 'kept', 'duplicate']) {
    const url = name === 'duplicate' ? 'shared' : name
    const entry = { platform: 'web', folder_name: name, dir: 'web/' + name,
      source_url: url, source_revision: 'r1', material_ids: ['mat-' + name] }
    entries.push(entry)
    await mkdir(join(root, entry.dir), { recursive: true })
    await writeFile(join(materials, 'mat-' + name + '.json'), JSON.stringify(entry))
    await writeFile(join(materials, 'mat-' + name + '.expires'), '123')
  }
  entries[3].material_ids.push('mat-linked')
  entries[0].material_ids.push('mat-linked')
  await writeFile(join(materials, 'mat-linked.json'), JSON.stringify(entries[0]))
  entries[3].material_ids.push('mat-duplicate')
  await writeIndex(root, { entries })
  const fs = (await import('node:fs')).promises
  const realRm = fs.rm
  const mock = t.mock.method(fs, 'rm', async (path, opts) => {
    if (path === join(root, 'web/failed')) throw new Error('locked')
    return realRm(path, opts)
  })
  const del = await deleteEntries({ root, dirs: ['web/ok', 'web/failed', 'web/shared'],
    envoyHomeDir: base, removeEnvoyCache: true })
  mock.mock.restore()
  assert.deepEqual(del.deleted, ['web/ok', 'web/shared'])
  assert.equal(del.errors[0].dir, 'web/failed')
  assert.deepEqual(del.cache.removed, ['mat-ok.json'])
  assert.ok(await exists(join(materials, 'mat-linked.json')))
  assert.ok(await exists(join(root, 'web/failed')))
  for (const name of ['failed', 'kept', 'shared', 'duplicate']) {
    assert.ok(JSON.parse(await readFile(join(materials, 'mat-' + name + '.json'))))
    assert.equal(await readFile(join(materials, 'mat-' + name + '.expires'), 'utf8'), '123')
  }
})

test('malformed index cannot delete the root or cross a platform symlink', async t => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-path-'))
  t.after(() => rm(base, { recursive: true, force: true }))
  const root = join(base, 'archive')
  const outside = join(base, 'outside')
  await mkdir(join(outside, 'item'), { recursive: true })
  await writeIndex(root, { entries: [
    { dir: '.', platform: '.', folder_name: '.' },
    { dir: 'web/item', platform: 'web', folder_name: 'item' },
  ] })
  const { symlink } = await import('node:fs/promises')
  await symlink(outside, join(root, 'web'), 'junction')
  const result = await deleteEntries({ root, dirs: ['.', 'web/item'], removeEnvoyCache: 'true' })
  assert.equal(result.errors.length, 2)
  assert.equal((await readIndex(root)).entries.length, 2)
  assert.ok(await exists(join(outside, 'item')))
})
