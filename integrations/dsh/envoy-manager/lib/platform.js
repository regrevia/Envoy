export const PLATFORMS = ['douyin', 'bilibili', 'youtube', 'github', 'web', 'local']

export function platformFor(material) {
  const kind = String(material?.source_kind || '').toLowerCase()
  const url = String(material?.source_url || '')
  if (kind === 'local_file' || url.startsWith('envoy-local-video://') || url.startsWith('file://')) {
    return 'local'
  }
  let host = ''
  try {
    host = new URL(url).hostname.toLowerCase()
  } catch {
    return 'web'
  }
  if (/(^|\.)(douyin\.com|iesdouyin\.com)$/.test(host)) return 'douyin'
  if (/(^|\.)(bilibili\.com|b23\.tv)$/.test(host)) return 'bilibili'
  if (host === 'youtube.com' || /(^|\.)youtube\.com$/.test(host) || host === 'youtu.be') return 'youtube'
  if (host === 'github.com' || host.endsWith('.github.com')) return 'github'
  return 'web'
}
