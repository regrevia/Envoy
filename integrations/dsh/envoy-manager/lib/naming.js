import { createHash } from 'node:crypto'

const WINDOWS_RESERVED = /^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$/i
const INVALID_CHARS = /[\\/:*?"<>|\u0000-\u001f\u007f]/g

export function shortId(sourceUrl, sourceRevision) {
  return createHash('sha1')
    .update(`${sourceUrl || ''}\u0000${sourceRevision || ''}`)
    .digest('hex')
    .slice(0, 8)
}

export function sanitizeSegment(raw, maxLen = 80) {
  let s = String(raw ?? '')
    .replace(INVALID_CHARS, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  s = s.replace(/[. ]+$/g, '')
  if (!s) return ''
  if (WINDOWS_RESERVED.test(s)) s = '_' + s
  if (s.length > maxLen) s = s.slice(0, maxLen).replace(/[. ]+$/g, '').trim()
  return s
}

function firstLine(text) {
  return String(text ?? '')
    .split(/\r?\n/)
    .map((l) => l.replace(/^\[[0-9:.]+\]\s*/, '').trim())
    .find(Boolean) || ''
}

export function extractTitleAuthor(material) {
  const rawTitle = String(material?.title_text ?? '').replace(/\s+/g, ' ').trim()
  const text = String(material?.text ?? '').trim()
  let author = ''
  let title = rawTitle

  const m = rawTitle.match(/^【([^】]{1,24}?)的作品】\s*(.*)$/)
  if (m) {
    author = m[1].trim()
    title = m[2].trim()
  }
  if (!author) {
    const maybe = material?.author ?? material?.creator ?? material?.owner ?? material?.uploader ?? material?.user?.name
    if (typeof maybe === 'string' && maybe.trim()) author = maybe.trim().slice(0, 24)
  }
  if (!title) {
    title = firstLine(text).slice(0, 60)
  }
  if (!title) {
    try {
      const u = new URL(String(material?.source_url ?? ''))
      title = decodeURIComponent(u.pathname.split('/').filter(Boolean).pop() || '')
    } catch {}
  }
  if (!title) title = '未命名'
  return { title: title.trim(), author: author.trim() }
}

export function uniqueFolderName(base, existing = []) {
  const taken = new Set((existing || []).map((n) => String(n).toLowerCase()))
  if (!taken.has(base.toLowerCase())) return base
  for (let i = 2; i < 10000; i++) {
    const candidate = `${base} (${i})`
    if (!taken.has(candidate.toLowerCase())) return candidate
  }
  throw new Error('unable to allocate a unique folder name')
}

export function buildFolderName({ title, author, sourceUrl, sourceRevision, existing = [] }) {
  const sid = shortId(sourceUrl, sourceRevision)
  const safeAuthor = sanitizeSegment(author, 24)
  const rawTitle = String(title || '').trim() || '未命名'

  let base
  if (safeAuthor) {
    const prefix = `【${safeAuthor}的作品】-`
    const room = Math.max(8, 80 - prefix.length)
    const safeTitle = sanitizeSegment(rawTitle, room) || '未命名'
    base = prefix + safeTitle
  } else {
    const room = Math.max(8, 80 - sid.length - 1)
    const safeTitle = sanitizeSegment(rawTitle, room) || '未命名'
    base = `${safeTitle}-${sid}`
  }
  base = sanitizeSegment(base, 80)
  return uniqueFolderName(base, existing)
}
