import { existsSync } from 'node:fs'
import { posix as posixPath, win32 as win32Path } from 'node:path'
import { homedir } from 'node:os'

// Browser channels supported by the Douyin reader. `chromium` means Playwright's
// bundled Chromium (no system browser required); `msedge` and `chrome` use the
// system-installed Microsoft Edge / Google Chrome.
export const BROWSER_CHANNELS = ['msedge', 'chrome', 'chromium']

export function normalizeBrowserChannel(value) {
  const v = String(value || '').trim().toLowerCase()
  if (!v || v === 'auto') return ''
  if (v === 'msedge' || v === 'edge') return 'msedge'
  if (v === 'chrome' || v === 'google-chrome' || v === 'googlechrome') return 'chrome'
  if (v === 'chromium' || v === 'bundled' || v === 'playwright') return 'chromium'
  return ''
}

export function profileDirName(channel) {
  if (channel === 'msedge') return 'edge-profile'
  if (channel === 'chrome') return 'chrome-profile'
  return 'chromium-profile'
}

export function browserLabel(channel) {
  if (channel === 'msedge') return 'Microsoft Edge'
  if (channel === 'chrome') return 'Google Chrome'
  return 'Playwright Chromium'
}

function envValue(env, ...names) {
  for (const name of names) {
    const v = env && env[name]
    if (v) return v
  }
  return ''
}

function browserPaths(platform, env) {
  const home = envValue(env, 'HOME', 'USERPROFILE') || homedir()
  if (platform === 'win32') {
    const j = win32Path.join
    const pf = envValue(env, 'ProgramFiles') || 'C:\\Program Files'
    const pf86 = envValue(env, 'ProgramFiles(x86)') || 'C:\\Program Files (x86)'
    const local = envValue(env, 'LOCALAPPDATA') || j(home, 'AppData', 'Local')
    return {
      msedge: [
        j(pf86, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
        j(pf, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
        j(local, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
      ],
      chrome: [
        j(pf, 'Google', 'Chrome', 'Application', 'chrome.exe'),
        j(pf86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
        j(local, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      ],
    }
  }
  const j = posixPath.join
  if (platform === 'darwin') {
    const appDirs = ['/Applications', j(home, 'Applications')]
    return {
      msedge: appDirs.map((d) => j(d, 'Microsoft Edge.app', 'Contents', 'MacOS', 'Microsoft Edge')),
      chrome: appDirs.map((d) => j(d, 'Google Chrome.app', 'Contents', 'MacOS', 'Google Chrome')),
    }
  }
  const dirs = String(envValue(env, 'PATH', 'Path') || '')
    .split(':')
    .map((d) => d.trim().replace(/^"|"$/g, ''))
    .filter(Boolean)
  return {
    msedge: dirs.flatMap((d) => ['microsoft-edge', 'microsoft-edge-stable'].map((n) => j(d, n))),
    chrome: dirs.flatMap((d) => ['google-chrome', 'google-chrome-stable'].map((n) => j(d, n))),
  }
}

export function detectBrowserChannel({ platform = process.platform, env = process.env, exists = existsSync } = {}) {
  const forced = normalizeBrowserChannel(env && env.DOUYIN_BROWSER_CHANNEL)
  if (forced) return forced
  const paths = browserPaths(platform, env || {})
  for (const channel of ['msedge', 'chrome']) {
    for (const p of paths[channel] || []) {
      try {
        if (exists(p)) return channel
      } catch {}
    }
  }
  return 'chromium'
}
