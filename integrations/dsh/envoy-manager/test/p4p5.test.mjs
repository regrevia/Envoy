import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, writeFile, readFile, rm, readdir, access } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { syncFromEnvoy, deleteEntries, dirSize, readIndex } from '../lib/library.js'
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

  const out = await removeEnvoyMaterials({ envoyHomeDir: envoyHome, keys: [url + '\u0000r1'], materialIds: [] })
  assert.deepEqual(out.removed, ['mat-one.json'])
  assert.equal(await exists(join(materials, 'mat-one.json')), false)
  assert.equal(await exists(join(materials, 'mat-one.expires')), false)
  assert.equal(await exists(join(materials, 'mat-two.json')), true)
  assert.equal(await exists(join(materials, 'mat-two.expires')), true)

  const out2 = await removeEnvoyMaterials({ envoyHomeDir: envoyHome, keys: [], materialIds: ['mat-two'] })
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
