import { randomUUID } from 'node:crypto'
import { isDouyinUrl } from './douyin.js'

export const LINK_ROUTING_MARKER = '[envoy-link-routing]'
export const LINK_ROUTING_SOURCE_KIND = 'envoy-link-routing'

const URL_RE = /https?:\/\/[^\s<>"'`，。；：！？、）】」』》]+/gi

function stripUrl(raw) {
  return String(raw || '').replace(/[)\]},.;:!?]+$/, '')
}

export function extractUrls(text) {
  const out = []
  for (const m of String(text || '').matchAll(URL_RE)) {
    const u = stripUrl(m[0])
    if (u) out.push(u)
  }
  return out
}

function messageText(message) {
  if (!message) return ''
  if (typeof message === 'string') return message
  const content = message.content
  if (typeof content === 'string') return content
  if (Array.isArray(content)) {
    return content
      .map((b) => {
        if (typeof b === 'string') return b
        if (b && typeof b.text === 'string') return b.text
        if (b && typeof b.content === 'string') return b.content
        return ''
      })
      .join('\n')
  }
  if (content && typeof content === 'object' && typeof content.text === 'string') return content.text
  return ''
}

function isRoutingMessage(message) {
  if (!message || typeof message !== 'object') return false
  if (message.source && message.source.kind === LINK_ROUTING_SOURCE_KIND) return true
  return messageText(message).includes(LINK_ROUTING_MARKER)
}

export function buildDouyinRoutingText(douyinUrls, otherUrls = []) {
  const lines = [LINK_ROUTING_MARKER]
  lines.push('仅在需要归档作品时用 `douyin_read`，定位评论请用 `mcp__envoy__envoy_read` 保留原链接和评论 ID。')
  for (const u of douyinUrls) lines.push('- ' + u)
  lines.push('`douyin_read` 会返回转写并自动归档到 Envoy 数据管理库（公开视频无需登录）。')
  if (otherUrls.length) {
    lines.push('')
    lines.push('本轮其他公网链接用 `mcp__envoy__envoy_read` 读取：')
    for (const u of otherUrls) lines.push('- ' + u)
  }
  return lines.join('\n')
}

export function injectDouyinRouting(decision, payload) {
  try {
    if (!decision || typeof decision !== 'object' || decision.kind !== 'enter') return decision
    if (!Array.isArray(decision.messages) || decision.messages.length === 0) return decision
    if (payload && payload.signal && payload.signal.aborted === true) return decision
    const step = payload && payload.step
    if (step !== undefined && step !== null && step !== 0 && step !== 1) return decision
    const sourceMessages = Array.isArray(payload && payload.messages) ? payload.messages : []
    if (!sourceMessages.length) return decision
    const text = sourceMessages.map(messageText).join('\n')
    const urls = extractUrls(text)
    const douyin = [...new Set(urls.filter((u) => isDouyinUrl(u)))]
    if (!douyin.length) return decision
    const others = [...new Set(urls.filter((u) => !isDouyinUrl(u)))]
    const routingText = buildDouyinRoutingText(douyin, others)
    const idx = decision.messages.findIndex(isRoutingMessage)
    if (idx >= 0) {
      const messages = decision.messages.slice()
      messages[idx] = { ...messages[idx], content: [{ type: 'text', text: routingText }] }
      return { ...decision, messages }
    }
    const routing = {
      id: randomUUID(),
      role: 'user',
      content: [{ type: 'text', text: routingText }],
      source: { kind: LINK_ROUTING_SOURCE_KIND },
    }
    return { ...decision, messages: [routing, ...decision.messages] }
  } catch {
    return decision
  }
}
