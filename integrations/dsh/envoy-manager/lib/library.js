import { promises as fs } from 'node:fs'
import { join, relative, resolve, isAbsolute, basename } from 'node:path'
import { platformFor } from './platform.js'
import { extractTitleAuthor, buildFolderName, shortId } from './naming.js'
import { removeEnvoyMaterials } from './envoy-cache.js'

export const INDEX_VERSION = 1

export function indexPath(root) {
  return join(root, '_index.json')
}

export function isInsideRoot(root, target) {
  const rel = relative(resolve(root), resolve(target))
  return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel))
}

export async function readIndex(root) {
  try {
    const raw = await fs.readFile(indexPath(root), 'utf8')
    const data = JSON.parse(raw)
    if (!data || !Array.isArray(data.entries)) return { version: INDEX_VERSION, entries: [] }
    return data
  } catch (e) {
    if (e && e.code === 'ENOENT') return { version: INDEX_VERSION, entries: [] }
    throw e
  }
}

export async function writeIndex(root, index) {
  await fs.mkdir(root, { recursive: true })
  const tmp = `${indexPath(root)}.tmp-${process.pid}-${Date.now()}`
  await fs.writeFile(tmp, JSON.stringify(index, null, 2) + '\n', 'utf8')
  await fs.rename(tmp, indexPath(root))
}

export async function scanMaterials(envoyHome) {
  const dir = join(envoyHome, 'materials')
  let names = []
  try {
    names = await fs.readdir(dir)
  } catch {
    return []
  }
  const out = []
  for (const name of names.filter((n) => n.startsWith('mat-') && n.endsWith('.json')).sort()) {
    const file = join(dir, name)
    try {
      const raw = await fs.readFile(file, 'utf8')
      const material = JSON.parse(raw)
      if (!material || typeof material !== 'object') continue
      out.push({ materialId: name.replace(/\.json$/, ''), file, raw, material })
    } catch {
      // skip unreadable/broken material files
    }
  }
  return out
}

function entryKey(material) {
  return `${String(material?.source_url ?? '')}\u0000${String(material?.source_revision ?? '')}`
}

function isArchivedDouyinKind(kind) {
  return kind === 'video' || kind === 'image_note'
}

// Only douyin_read archives carry aweme_id / douyin-detail.json / media dirs.
// Envoy-synced materials can also have source_kind "video" but do not.
function isRichDouyinEntry(e) {
  if (!e || e.platform !== 'douyin' || !isArchivedDouyinKind(e.source_kind)) return false
  if (e.aweme_id) return true
  const files = Array.isArray(e.files) ? e.files : []
  return files.includes('douyin-detail.json') || files.includes('digest/') || files.includes('images/')
}

function douyinWorkId(url) {
  const m = String(url || '').match(/\/(?:video|note)\/(\d+)/)
  return m ? m[1] : ''
}

function isSameWork(platform, a, b) {
  if (a === b) return true
  if (platform !== 'douyin') return false
  const ida = douyinWorkId(a)
  const idb = douyinWorkId(b)
  return Boolean(ida && idb && ida === idb)
}

// Attach an Envoy-synced material to an existing rich Douyin archive instead of
// creating a second visible library entry for the same work.
async function mergeMaterialIntoEntry(root, entry, materialIds, rawText) {
  const ids = [...new Set((materialIds || []).map(String).filter(Boolean))]
  if (!ids.length) return
  const entryDir = join(root, entry.dir)
  const matDir = join(entryDir, 'materials')
  await fs.mkdir(matDir, { recursive: true })
  if (rawText) {
    await fs.writeFile(join(matDir, `${ids[0]}.json`), rawText, 'utf8')
  }
  const metaPath = join(entryDir, 'meta.json')
  let meta = {}
  try { meta = JSON.parse(await fs.readFile(metaPath, 'utf8')) } catch {}
  const mergedIds = Array.isArray(meta.material_ids) ? meta.material_ids.slice() : []
  for (const id of ids) if (!mergedIds.includes(id)) mergedIds.push(id)
  meta.material_ids = mergedIds
  const files = Array.isArray(meta.files) ? meta.files.slice() : []
  if (rawText && !files.includes('materials/')) files.push('materials/')
  meta.files = files
  await fs.writeFile(metaPath, JSON.stringify(meta, null, 2) + '\n', 'utf8')
  entry.material_ids = mergedIds
  entry.files = files
}

// Collapse Envoy-synced material copies (source_kind='', material.json only)
// into the rich Douyin archive of the same work. Duplicate folders are kept
// out of the visible library under <root>/.merged/ so nothing is lost.
export async function mergeSyncedDuplicates(root) {
  const index = await readIndex(root)
  const rich = index.entries.filter(isRichDouyinEntry)
  if (!rich.length) return { merged: 0, moved: [] }
  const drop = new Set()
  const moved = []
  for (const e of index.entries) {
    if (e.platform !== 'douyin' || isRichDouyinEntry(e)) continue
    const target = rich.find((t) => isSameWork('douyin', t.source_url, e.source_url))
    if (!target) continue
    const dupDir = join(root, e.dir)
    let meta = {}
    try { meta = JSON.parse(await fs.readFile(join(dupDir, 'meta.json'), 'utf8')) } catch {}
    const ids = [
      ...(Array.isArray(meta.material_ids) ? meta.material_ids : []),
      ...(Array.isArray(e.material_ids) ? e.material_ids : []),
    ]
    const uniqueIds = [...new Set(ids.map(String).filter(Boolean))]
    let rawText = ''
    try { rawText = await fs.readFile(join(dupDir, 'material.json'), 'utf8') } catch {}
    if (uniqueIds.length || rawText) {
      if (!uniqueIds.length) uniqueIds.push(e.id || `material-${Date.now()}`)
      await mergeMaterialIntoEntry(root, target, uniqueIds, rawText)
    }
    try {
      const destDir = join(root, '.merged', e.platform || 'douyin')
      await fs.mkdir(destDir, { recursive: true })
      let dest = join(destDir, e.folder_name || e.id || `entry-${moved.length + 1}`)
      try { await fs.access(dest); dest = `${dest}-${Date.now()}` } catch {}
      await fs.rename(dupDir, dest)
      moved.push(dest)
    } catch {}
    drop.add(e)
  }
  if (drop.size) {
    index.entries = index.entries.filter((e) => !drop.has(e))
    await writeIndex(root, index)
  }
  return { merged: drop.size, moved }
}

export async function existingFolderNames(root, platform, index) {
  const names = index.entries
    .filter((e) => e.platform === platform)
    .map((e) => String(e.folder_name || ''))
    .filter(Boolean)
  try {
    const dir = join(root, platform)
    const entries = await fs.readdir(dir, { withFileTypes: true })
    for (const de of entries) if (de.isDirectory()) names.push(de.name)
  } catch {}
  return [...new Set(names)]
}

async function copyVisualResources(mat, entryDir) {
  const candidates = []
  const seen = new Set()
  const push = (p, extra = {}) => {
    const s = String(p || '')
    if (!s || seen.has(s)) return
    seen.add(s)
    candidates.push({ path: s, ...extra })
  }
  if (Array.isArray(mat.visual_resources)) {
    for (const v of mat.visual_resources) {
      if (!v || typeof v !== 'object') continue
      const p = v.frame_path || (v.delivery && (v.delivery.path || v.delivery.local_file)) || v.path || ''
      push(p, { resource_id: v.resource_id || v.id || '', block_id: v.block_id || v.source_block_id || '' })
    }
  }
  if (Array.isArray(mat.resources)) {
    for (const r of mat.resources) {
      if (!r || typeof r !== 'object') continue
      const d = r.delivery || {}
      const p = d.path || r.frame_path || r.path || ''
      push(p, { resource_id: r.resource_id || r.id || '' })
    }
  }
  if (!candidates.length) return []
  const dir = join(entryDir, 'frames')
  await fs.mkdir(dir, { recursive: true })
  const copied = []
  let index = 0
  for (const item of candidates) {
    try {
      const st = await fs.stat(item.path)
      if (!st.isFile()) continue
      index++
      const safeBase = basename(item.path).replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_') || `resource-${index}`
      const name = `${String(index).padStart(3, '0')}-${safeBase}`
      await fs.copyFile(item.path, join(dir, name))
      copied.push({ name, resource_id: item.resource_id || '', block_id: item.block_id || '' })
    } catch {}
  }
  if (!copied.length) {
    try { await fs.rmdir(dir) } catch {}
  }
  return copied
}

export async function syncFromEnvoy({ root, envoyHome, now = Date.now() }) {
  try { await mergeSyncedDuplicates(root) } catch {}
  const index = await readIndex(root)
  const keys = new Set(index.entries.map((e) => String(e.key ?? '')))
  const materials = await scanMaterials(envoyHome)
  let added = 0
  let merged = 0
  let skippedExisting = 0
  let skippedExpired = 0
  let skippedUnusable = 0
  const failed = []

  for (const m of materials) {
    const mat = m.material
    const sourceUrl = String(mat.source_url ?? '')
    const sourceRevision = String(mat.source_revision ?? '')
    const key = entryKey(mat)
    if (keys.has(key)) {
      skippedExisting++
      continue
    }
    const op = mat.operation_response && typeof mat.operation_response === 'object' ? mat.operation_response : null
    const needs = op && Array.isArray(op.needs) ? op.needs : []
    if ((op && op.result === 'blocked') || needs.length > 0) {
      skippedUnusable++
      continue
    }
    const expiresAt = Number(mat.expires_at) || 0
    if (expiresAt && expiresAt * 1000 < now) {
      skippedExpired++
      continue
    }
    try {
      const platform = platformFor(mat)
      const rich = index.entries.find((e) => e.platform === platform
        && isRichDouyinEntry(e)
        && isSameWork(platform, e.source_url, sourceUrl))
      if (rich) {
        await mergeMaterialIntoEntry(root, rich, [m.materialId], m.raw)
        keys.add(key)
        merged++
        continue
      }
      const { title, author } = extractTitleAuthor(mat)
      const existing = await existingFolderNames(root, platform, index)
      const folderName = buildFolderName({ title, author, sourceUrl, sourceRevision, existing })
      const entryDir = join(root, platform, folderName)
      if (!isInsideRoot(root, entryDir)) throw new Error('entry path escapes data root')

      await fs.mkdir(entryDir, { recursive: true })
      const frames = await copyVisualResources(mat, entryDir)
      const text = String(mat.text ?? '')
      const meta = {
        id: `${platform}-${shortId(sourceUrl, sourceRevision)}`,
        platform,
        key,
        source_url: sourceUrl,
        source_revision: sourceRevision,
        source_kind: String(mat.source_kind ?? ''),
        title,
        author,
        folder_name: folderName,
        material_ids: [m.materialId],
        captured_at: new Date().toISOString(),
        expires_at: mat.expires_at ?? null,
        text_chars: text.length,
        files: frames.length
          ? ['meta.json', 'transcript.txt', 'material.json', 'frames/']
          : ['meta.json', 'transcript.txt', 'material.json'],
        ...(frames.length ? { frames } : {}),
      }
      await fs.writeFile(join(entryDir, 'meta.json'), JSON.stringify(meta, null, 2) + '\n', 'utf8')
      await fs.writeFile(join(entryDir, 'transcript.txt'), text, 'utf8')
      await fs.writeFile(join(entryDir, 'material.json'), JSON.stringify(mat, null, 2) + '\n', 'utf8')

      index.entries.push({ ...meta, dir: `${platform}/${folderName}` })
      keys.add(key)
      added++
    } catch (e) {
      failed.push({ materialId: m.materialId, error: String((e && e.message) || e) })
    }
  }

  if (added > 0 || merged > 0) await writeIndex(root, index)
  return {
    ok: failed.length === 0,
    scanned: materials.length,
    added,
    merged,
    skippedExisting,
    skippedExpired,
    skippedUnusable,
    failed,
  }
}

export async function listEntries(root) {
  const index = await readIndex(root)
  const latestByUrl = new Map()
  for (const e of index.entries) {
    const cur = latestByUrl.get(e.source_url)
    if (!cur || String(e.captured_at || '') > String(cur.captured_at || '')) {
      latestByUrl.set(e.source_url, e)
    }
  }
  return index.entries.map((e) => ({
    ...e,
    is_latest: latestByUrl.get(e.source_url) === e,
  }))
}

export async function dirSize(path) {
  let total = 0
  async function walk(p) {
    let ents = []
    try {
      ents = await fs.readdir(p, { withFileTypes: true })
    } catch {
      return
    }
    for (const de of ents) {
      const full = join(p, de.name)
      if (de.isDirectory()) await walk(full)
      else if (de.isFile()) {
        try {
          total += (await fs.stat(full)).size
        } catch {}
      }
    }
  }
  await walk(path)
  return total
}

export async function checkedArchivePath(root, entry) {
  const { dir } = entry
  const target = join(root, dir)
  const parts = dir.split('/')
  if (!isInsideRoot(root, target) || parts.length !== 2 || parts.some(p => !p || p === '.' || p === '..' || p.includes('\\')) ||
      parts[0] !== entry.platform || parts[1] !== entry.folder_name ||
      !(await fs.lstat(join(root, entry.platform))).isDirectory() ||
      !(await fs.lstat(target)).isDirectory()) {
    throw new Error('invalid archive directory')
  }
  return target
}

export async function deleteEntries({ root, dirs = [], removeEnvoyCache = false, envoyHomeDir }) {
  const index = await readIndex(root)
  const wanted = [...new Set((dirs || []).map(String))]
  const deleted = []
  const notFound = []
  const errors = []
  const removedEntries = []

  for (const dir of wanted) {
    const target = join(root, dir)
    if (!dir || dir.includes('..') || isAbsolute(dir) || !isInsideRoot(root, target)) {
      errors.push({ dir, error: 'path escapes data root' })
      continue
    }
    const entry = index.entries.find((e) => e.dir === dir)
    if (!entry) {
      notFound.push(dir)
      continue
    }
    try {
      await checkedArchivePath(root, entry)
      await fs.rm(target, { recursive: true })
      deleted.push(dir)
      removedEntries.push(entry)
    } catch (e) {
      errors.push({ dir, error: String((e && e.message) || e) })
    }
  }

  let cache = null
  if (deleted.length) {
    const deletedSet = new Set(deleted)
    index.entries = index.entries.filter((e) => !deletedSet.has(e.dir))
    await writeIndex(root, index)
    if (removeEnvoyCache === true) {
      const keepIds = new Set(index.entries.flatMap(e => e.material_ids || []))
      const keepKeys = new Set(index.entries.flatMap(e => [e.key, entryKey(e)]))
      const candidates = new Map()
      for (const e of removedEntries) {
        const key = entryKey(e)
        if (!e.source_url || !e.source_revision || keepKeys.has(key)) continue
        for (const id of e.material_ids || []) {
          if (!keepIds.has(id)) candidates.set(id, key)
        }
      }
      cache = await removeEnvoyMaterials({ envoyHomeDir, candidates })
    }
  }
  return { deleted, notFound, errors, cache }
}

