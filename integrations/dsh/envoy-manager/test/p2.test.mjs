import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, writeFile, readFile, rm, readdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { platformFor } from '../lib/platform.js'
import { sanitizeSegment, extractTitleAuthor, buildFolderName, shortId } from '../lib/naming.js'
import { syncFromEnvoy, listEntries, isInsideRoot } from '../lib/library.js'

test('platformFor maps hosts and local sources', () => {
  assert.equal(platformFor({ source_url: 'https://v.douyin.com/abc/' }), 'douyin')
  assert.equal(platformFor({ source_url: 'https://www.douyin.com/video/1' }), 'douyin')
  assert.equal(platformFor({ source_url: 'https://www.bilibili.com/video/BV1' }), 'bilibili')
  assert.equal(platformFor({ source_url: 'https://b23.tv/xyz' }), 'bilibili')
  assert.equal(platformFor({ source_url: 'https://youtu.be/abc' }), 'youtube')
  assert.equal(platformFor({ source_url: 'https://github.com/a/b' }), 'github')
  assert.equal(platformFor({ source_url: 'https://example.com/x' }), 'web')
  assert.equal(platformFor({ source_kind: 'video', source_url: 'envoy-local-video://sha256/x/src.mp4' }), 'local')
})

test('sanitizeSegment handles invalid chars, trailing dots, length and reserved names', () => {
  assert.equal(sanitizeSegment('a/b:c*?"<>|d'), 'a b c d')
  assert.equal(sanitizeSegment('name... '), 'name')
  assert.equal(sanitizeSegment('x'.repeat(100)).length, 80)
  assert.equal(sanitizeSegment('CON'), '_CON')
  assert.equal(sanitizeSegment('  '), '')
})

test('extractTitleAuthor reads douyin author prefix and falls back to text', () => {
  const a = extractTitleAuthor({ title_text: '【测试作者的作品】示例标题' })
  assert.deepEqual(a, { title: '示例标题', author: '测试作者' })
  assert.deepEqual(extractTitleAuthor({ title_text: '普通标题' }), { title: '普通标题', author: '' })
  assert.deepEqual(extractTitleAuthor({ title_text: '', text: '[00:00.000] 第一句\n第二行' }), { title: '第一句', author: '' })
  assert.equal(extractTitleAuthor({}).title, '未命名')
})

test('buildFolderName follows the confirmed rule and suffix on conflict', () => {
  const base = buildFolderName({
    title: '示例标题',
    author: '测试作者',
    sourceUrl: 'https://v.douyin.com/x/',
    sourceRevision: 'rev1',
  })
  assert.equal(base, '【测试作者的作品】-示例标题')

  const withoutAuthor = buildFolderName({
    title: '示例标题',
    author: '',
    sourceUrl: 'https://v.douyin.com/x/',
    sourceRevision: 'rev1',
  })
  assert.ok(withoutAuthor.startsWith('示例标题-'))
  assert.ok(withoutAuthor.endsWith(shortId('https://v.douyin.com/x/', 'rev1')))

  const next = buildFolderName({
    title: '示例标题',
    author: '测试作者',
    sourceUrl: 'https://v.douyin.com/x/',
    sourceRevision: 'rev1',
    existing: ['【测试作者的作品】-示例标题'],
  })
  assert.equal(next, '【测试作者的作品】-示例标题 (2)')
})

test('isInsideRoot rejects traversal', () => {
  assert.equal(isInsideRoot('D:/root', 'D:/root/a/b'), true)
  assert.equal(isInsideRoot('D:/root', 'D:/root/../evil'), false)
})

test('syncFromEnvoy builds library folders, dedupes by url+revision and is idempotent', async () => {
  const base = await mkdtemp(join(tmpdir(), 'envoy-manager-test-'))
  const root = join(base, 'data')
  const envoyHome = join(base, 'envoy')
  const materials = join(envoyHome, 'materials')
  await mkdir(materials, { recursive: true })

  const future = Math.floor(Date.now() / 1000) + 3600
  const v = 'video'
  const items = {
    'mat-aaaa.json': { source_kind: v, source_url: 'https://v.douyin.com/x/', source_revision: 'r1', title_text: '【测试作者的作品】示例标题', text: '[00:00] 你好', expires_at: future },
    'mat-bbbb.json': { source_kind: v, source_url: 'https://v.douyin.com/x/', source_revision: 'r1', title_text: '【测试作者的作品】示例标题', text: '[00:00] 你好', expires_at: future },
    'mat-cccc.json': { source_kind: v, source_url: 'https://v.douyin.com/x/', source_revision: 'r2', title_text: '【测试作者的作品】示例标题', text: '[00:00] 更新', expires_at: future },
    'mat-dddd.json': { source_kind: v, source_url: 'https://www.bilibili.com/video/x', source_revision: 'b1', title_text: 'B站视频', text: 'B 文本', expires_at: future },
    'mat-eeee.json': { source_kind: v, source_url: 'https://example.com/old', source_revision: 'e1', title_text: '过期', text: '过期', expires_at: Math.floor(Date.now() / 1000) - 100 },
    'mat-ffff.json': { source_kind: v, source_url: 'envoy-local-video://sha256/x/src.mp4', source_revision: 'l1', title_text: 'src.mp4', text: '[00:00] 本地' },
  }
  for (const [name, obj] of Object.entries(items)) {
    await writeFile(join(materials, name), JSON.stringify(obj), 'utf8')
  }

  const first = await syncFromEnvoy({ root, envoyHome })
  assert.equal(first.scanned, 6)
  assert.equal(first.added, 4)
  assert.equal(first.skippedExisting, 1)
  assert.equal(first.skippedExpired, 1)
  assert.deepEqual(first.failed, [])

  const rootList = await readdir(root)
  assert.ok(rootList.includes('douyin'))
  assert.ok(rootList.includes('bilibili'))
  assert.ok(rootList.includes('local'))

  const dy = await readdir(join(root, 'douyin'))
  const folder = '【测试作者的作品】-示例标题'
  assert.ok(dy.includes(folder))
  const files = await readdir(join(root, 'douyin', folder))
  assert.ok(files.includes('meta.json'))
  assert.ok(files.includes('transcript.txt'))
  assert.ok(files.includes('material.json'))
  const meta = JSON.parse(await readFile(join(root, 'douyin', folder, 'meta.json'), 'utf8'))
  assert.equal(meta.platform, 'douyin')
  assert.equal(meta.author, '测试作者')
  assert.equal(meta.title, '示例标题')

  const second = await syncFromEnvoy({ root, envoyHome })
  assert.equal(second.added, 0)
  assert.equal(second.skippedExisting, 5)

  const entries = await listEntries(root)
  assert.equal(entries.length, 4)
  const douyinEntries = entries.filter((e) => e.platform === 'douyin')
  assert.equal(douyinEntries.filter((e) => e.is_latest).length, 1)
  assert.equal(douyinEntries.filter((e) => !e.is_latest).length, 1)

  await rm(base, { recursive: true, force: true })
})
