window.__ModuleLoader__.load({
  id: 'envoy-manager',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useState, useEffect, useCallback, useMemo } = React

    const PLATFORM_LABELS = {
      all: '全部',
      douyin: '抖音',
      bilibili: 'B站',
      youtube: 'YouTube',
      github: 'GitHub',
      web: '网页',
      local: '本地',
    }
    const PLATFORM_ORDER = ['all', 'douyin', 'bilibili', 'youtube', 'github', 'web', 'local']
    const MUTED = { opacity: 0.65, fontSize: 13 }
    const BORDER = '1px solid var(--dsw-alias-border, rgba(128,128,128,.25))'
    const BTN = {
      padding: '5px 12px',
      borderRadius: 6,
      border: BORDER,
      background: 'transparent',
      color: 'inherit',
      cursor: 'pointer',
    }
    const INPUT = {
      padding: '6px 10px',
      border: BORDER,
      borderRadius: 6,
      background: 'transparent',
      color: 'inherit',
      outline: 'none',
    }

    function fmtBytes(n) {
      const v = Number(n) || 0
      if (v < 1024) return v + ' B'
      if (v < 1024 * 1024) return (v / 1024).toFixed(1) + ' KB'
      if (v < 1024 * 1024 * 1024) return (v / 1048576).toFixed(1) + ' MB'
      return (v / 1073741824).toFixed(2) + ' GB'
    }

    function fmtTime(iso) {
      if (!iso) return ''
      const d = new Date(iso)
      return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString()
    }

    function EnvoyIcon({ size = 16 } = {}) {
      return h(
        'svg',
        {
          width: size,
          height: size,
          viewBox: '0 0 24 24',
          fill: 'none',
          stroke: 'currentColor',
          strokeWidth: 1.6,
          strokeLinecap: 'round',
          strokeLinejoin: 'round',
          'aria-hidden': true,
          style: { display: 'block' },
        },
        h('circle', { cx: 12, cy: 12, r: 9 }),
        h('path', { d: 'M3.5 12h17' }),
        h('path', { d: 'M12 3c2.8 2.4 4.2 5.4 4.2 9s-1.4 6.6-4.2 9c-2.8-2.4-4.2-5.4-4.2-9S9.2 5.4 12 3z' }),
      )
    }

    function EnvoyPage() {
      const [status, setStatus] = useState(null)
      const [entriesData, setEntriesData] = useState(null)
      const [cache, setCache] = useState(null)
      const [detail, setDetail] = useState(null)
      const [selected, setSelected] = useState({})
      const [platform, setPlatform] = useState('all')
      const [query, setQuery] = useState('')
      const [showOld, setShowOld] = useState(false)
      const [removeCache, setRemoveCache] = useState(true)
      const [busy, setBusy] = useState(false)
      const [syncInfo, setSyncInfo] = useState(null)
      const [notice, setNotice] = useState('')
      const [error, setError] = useState('')
      const [pruneResult, setPruneResult] = useState(null)
      const [settings, setSettings] = useState(null)
      const [rootDraft, setRootDraft] = useState('')
      const [migrateOnChange, setMigrateOnChange] = useState(true)
      const [autoOpen, setAutoOpen] = useState(true)
      const [autoStart, setAutoStart] = useState(true)
      const [deleteCacheSetting, setDeleteCacheSetting] = useState(true)
      const [runtimeDirDraft, setRuntimeDirDraft] = useState('')
      const [page, setPage] = useState(0)
      const [douyinLogin, setDouyinLogin] = useState(null)
      const [douyinCookiePath, setDouyinCookiePath] = useState('')
      const [douyinMsg, setDouyinMsg] = useState('')
      const [douyinBusy, setDouyinBusy] = useState(false)
      const [showDouyinHelp, setShowDouyinHelp] = useState(false)
      const [douyinSetup, setDouyinSetup] = useState(null)

      const refreshAll = useCallback(async () => {
        try {
          const [s, e, c] = await Promise.all([
            fetch('/envoy-manager/status').then((r) => r.json()),
            fetch('/envoy-manager/entries').then((r) => r.json()),
            fetch('/envoy-manager/cache').then((r) => r.json()),
          ])
          if (s && s.ok) setStatus(s)
          if (e && e.ok) setEntriesData(e)
          setCache(c)
          setError('')
        } catch (err) {
          setError(String((err && err.message) || err))
        }
      }, [])

      const doSync = useCallback(
        async (auto) => {
          setBusy(true)
          setError('')
          try {
            const r = await fetch('/envoy-manager/sync?auto=' + (auto ? '1' : '0'), { method: 'POST' })
            const d = await r.json()
            if (!r.ok || d.ok === false) throw new Error(d.error || 'HTTP ' + r.status)
            setSyncInfo(d)
            await refreshAll()
          } catch (err) {
            setError(String((err && err.message) || err))
          } finally {
            setBusy(false)
          }
        },
        [refreshAll],
      )

      const loadDouyinStatus = useCallback(async () => {
        try {
          const r = await fetch('/envoy-manager/douyin/status')
          const d = await r.json()
          if (d) setDouyinLogin(d)
        } catch {}
      }, [])

      const loadDouyinSetup = useCallback(async () => {
        try {
          const r = await fetch('/envoy-manager/douyin/setup/status')
          const d = await r.json()
          setDouyinSetup(d)
          return d
        } catch {
          return null
        }
      }, [])

      useEffect(() => {
        loadDouyinStatus()
      }, [loadDouyinStatus])

      const douyinLoggingIn = Boolean(douyinLogin && douyinLogin.logging_in)
      const douyinLoggedIn = Boolean(douyinLogin && douyinLogin.logged_in)
      const douyinNeedsSetup = Boolean(douyinLogin && douyinLogin.needs_setup)
      useEffect(() => {
        if (!douyinLoggingIn) return
        const t = setInterval(() => { loadDouyinStatus() }, 3000)
        return () => clearInterval(t)
      }, [douyinLoggingIn, loadDouyinStatus])

      useEffect(() => {
        if (!douyinNeedsSetup) return
        let alive = true
        loadDouyinSetup()
        const t = setInterval(async () => {
          const d = await loadDouyinSetup()
          if (!alive || !d) return
          if (d.done && !d.error) loadDouyinStatus()
        }, 2500)
        return () => {
          alive = false
          clearInterval(t)
        }
      }, [douyinNeedsSetup, loadDouyinSetup, loadDouyinStatus])

      useEffect(() => {
        if (douyinLogin === null || douyinLoggingIn) return
        try {
          if (window.localStorage.getItem('envoy-manager:douyin-help-dismissed') === '1') return
        } catch {}
        setShowDouyinHelp(true)
      }, [douyinLogin, douyinLoggingIn])

      const toggleDouyinHelp = () => {
        setShowDouyinHelp((v) => {
          const next = !v
          if (!next) {
            try { window.localStorage.setItem('envoy-manager:douyin-help-dismissed', '1') } catch {}
          }
          return next
        })
      }

      const startDouyinSetup = async () => {
        setDouyinBusy(true)
        setDouyinMsg('')
        try {
          const r = await fetch('/envoy-manager/douyin/setup', { method: 'POST' })
          const d = await r.json()
          if (!d.ok) throw new Error(d.error || 'HTTP ' + r.status)
          setDouyinMsg('正在安装抖音运行环境，请保持联网…')
          await loadDouyinSetup()
        } catch (err) {
          setDouyinMsg('启动安装失败：' + ((err && err.message) || err))
        } finally {
          setDouyinBusy(false)
        }
      }

      const startDouyinLogin = async () => {
        setDouyinBusy(true)
        setDouyinMsg('')
        try {
          const r = await fetch('/envoy-manager/douyin/login', { method: 'POST' })
          const d = await r.json()
          if (!d.ok) throw new Error(d.error || 'HTTP ' + r.status)
          setDouyinMsg('已打开浏览器登录窗口：请用抖音 App 扫码登录；登录完成后窗口会自动关闭，状态会自动更新。')
          await loadDouyinStatus()
        } catch (err) {
          setDouyinMsg('打开登录窗口失败：' + ((err && err.message) || err))
        } finally {
          setDouyinBusy(false)
        }
      }

      const importDouyinCookies = async () => {
        const p = douyinCookiePath.trim()
        if (!p) {
          setDouyinMsg('请先填写 cookies.txt 的本地路径')
          return
        }
        setDouyinBusy(true)
        setDouyinMsg('')
        try {
          const r = await fetch('/envoy-manager/douyin/import-cookies', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ path: p, deleteSource: true }),
          })
          const d = await r.json()
          if (!d.ok) throw new Error(d.error || 'HTTP ' + r.status)
          const n = d.imported ? d.imported.added : 0
          setDouyinMsg('已导入 cookies：' + n + ' 条' + (d.imported && d.imported.sessionid ? '（含登录态）' : '') + (d.source_deleted ? '，已删除原文件' : ''))
          setDouyinCookiePath('')
          await loadDouyinStatus()
        } catch (err) {
          setDouyinMsg('导入 cookies 失败：' + ((err && err.message) || err))
        } finally {
          setDouyinBusy(false)
        }
      }

      const logoutDouyin = async () => {
        setDouyinBusy(true)
        setDouyinMsg('')
        try {
          const r = await fetch('/envoy-manager/douyin/logout', { method: 'POST' })
          const d = await r.json()
          if (!d.ok) throw new Error(d.error || 'HTTP ' + r.status)
          setDouyinMsg('已清除登录态')
          await loadDouyinStatus()
        } catch (err) {
          setDouyinMsg('清除登录态失败：' + ((err && err.message) || err))
        } finally {
          setDouyinBusy(false)
        }
      }

      useEffect(() => {
        let alive = true
        refreshAll().then(() => {
          if (alive) doSync(true)
        })
        return () => {
          alive = false
        }
      }, [refreshAll, doSync])

      useEffect(() => {
        let alive = true
        fetch('/envoy-manager/settings')
          .then((r) => r.json())
          .then((d) => {
            if (!alive || !d || !d.ok || !d.settings) return
            const st = d.settings
            setSettings(st)
            setRootDraft(st.dataRoot || '')
            setRemoveCache(st.deleteEnvoyCache !== false)
            setAutoOpen(st.autoSyncOnOpen !== false)
            setAutoStart(st.autoSyncOnStart !== false)
            setDeleteCacheSetting(st.deleteEnvoyCache !== false)
            setRuntimeDirDraft(st.douyinRuntimeDir || '')
          })
          .catch(() => {})
        return () => {
          alive = false
        }
      }, [])

      const allEntries = entriesData ? entriesData.entries || [] : []
      const visibleBase = showOld ? allEntries : allEntries.filter((e) => e.is_latest)
      const counts = useMemo(() => {
        const m = { all: 0 }
        for (const e of visibleBase) {
          m.all++
          m[e.platform] = (m[e.platform] || 0) + 1
        }
        return m
      }, [visibleBase])

      const filtered = useMemo(() => {
        const q = query.trim().toLowerCase()
        return visibleBase
          .filter((e) => platform === 'all' || e.platform === platform)
          .filter((e) => {
            if (!q) return true
            return [e.title, e.author, e.source_url, e.folder_name]
              .some((v) => String(v || '').toLowerCase().includes(q))
          })
      }, [visibleBase, platform, query])

      const PAGE_SIZE = 100
      const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
      const curPage = Math.min(page, totalPages - 1)
      const pageRows = filtered.slice(curPage * PAGE_SIZE, (curPage + 1) * PAGE_SIZE)

      useEffect(() => {
        setPage(0)
      }, [platform, query, showOld])

      const selectedCount = Object.keys(selected).filter((k) => selected[k]).length
      const allSelected = pageRows.length > 0 && pageRows.every((e) => selected[e.dir])

      const toggleAll = () => {
        const next = { ...selected }
        if (allSelected) for (const e of pageRows) delete next[e.dir]
        else for (const e of pageRows) next[e.dir] = true
        setSelected(next)
      }

      const toggleOne = (dir) => {
        setSelected((prev) => {
          const next = { ...prev }
          if (next[dir]) delete next[dir]
          else next[dir] = true
          return next
        })
      }

      const afterDelete = async (d) => {
        if (d && d.cache && d.cache.removed && d.cache.removed.length) {
          setNotice('已删除 ' + (d.deleted ? d.deleted.length : 0) + ' 条；同时清理 Envoy 缓存 ' + d.cache.removed.length + ' 个文件')
        } else if (d && d.errors && d.errors.length) {
          setError('部分删除失败：' + JSON.stringify(d.errors.slice(0, 3)))
        } else {
          setNotice('已删除 ' + (d && d.deleted ? d.deleted.length : 0) + ' 条')
        }
        setDetail(null)
        setSelected({})
        await refreshAll()
      }

      const deleteDirs = async (dirs) => {
        if (!dirs.length) return
        const msg =
          '确认删除 ' + dirs.length + ' 条存档？' +
          (removeCache ? '\n将同时删除对应的 Envoy 缓存（mat 文件）。' : '\n只删除归档库，保留 Envoy 缓存。')
        if (!window.confirm(msg)) return
        setBusy(true)
        setError('')
        setNotice('')
        try {
          const r = await fetch('/envoy-manager/delete', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ dirs, removeEnvoyCache: removeCache }),
          })
          const d = await r.json()
          if (!r.ok || d.ok === false) throw new Error(d.error || '删除失败')
          await afterDelete(d)
        } catch (err) {
          setError(String((err && err.message) || err))
        } finally {
          setBusy(false)
        }
      }

      const deletePlatform = async () => {
        if (platform === 'all') return
        const label = PLATFORM_LABELS[platform] || platform
        const msg = '确认清空「' + label + '」平台的全部存档？' + (removeCache ? '\n将同时删除对应的 Envoy 缓存。' : '')
        if (!window.confirm(msg)) return
        setBusy(true)
        setError('')
        setNotice('')
        try {
          const r = await fetch('/envoy-manager/delete-platform', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ platform, removeEnvoyCache: removeCache }),
          })
          const d = await r.json()
          if (!r.ok || d.ok === false) throw new Error(d.error || '删除失败')
          await afterDelete(d)
        } catch (err) {
          setError(String((err && err.message) || err))
        } finally {
          setBusy(false)
        }
      }

      const showDetail = async (dir) => {
        setError('')
        try {
          const r = await fetch('/envoy-manager/entry?dir=' + encodeURIComponent(dir))
          const d = await r.json()
          if (!r.ok || !d.ok) throw new Error(d.error || '读取详情失败')
          setDetail(d)
        } catch (err) {
          setError(String((err && err.message) || err))
        }
      }

      const runPrune = async (dryRun) => {
        setBusy(true)
        setError('')
        try {
          const r = await fetch('/envoy-manager/prune', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ dryRun }),
          })
          const d = await r.json()
          if (!d.ok) throw new Error(d.error || 'prune 失败')
          setPruneResult(d)
          if (!dryRun) await refreshAll()
        } catch (err) {
          setError(String((err && err.message) || err))
        } finally {
          setBusy(false)
        }
      }

      const cacheStatus = cache && cache.ok ? cache.status : null
      const changeRoot = async () => {
        const next = String(rootDraft || '').trim()
        if (!next) {
          setError('请填写数据位置')
          return
        }
        if (settings && next === settings.dataRoot) {
          setNotice('数据位置未变化')
          return
        }
        const msg =
          '更改数据根目录为：\n' + next + '\n' +
          (migrateOnChange ? '将迁移现有数据到新位置。' : '不迁移现有数据（仅改设置）。')
        if (!window.confirm(msg)) return
        setBusy(true)
        setError('')
        setNotice('')
        try {
          const r = await fetch('/envoy-manager/settings/root', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ dataRoot: next, migrate: migrateOnChange }),
          })
          const d = await r.json()
          if (!r.ok || d.ok !== true) throw new Error(d.error || '更改位置失败')
          setNotice('数据位置已切换到 ' + d.dataRoot + (d.migrated ? '（已迁移现有数据）' : ''))
          const sr = await fetch('/envoy-manager/settings').then((x) => x.json())
          if (sr && sr.ok) {
            setSettings(sr.settings)
            setRootDraft(sr.settings.dataRoot)
          }
          await refreshAll()
        } catch (err) {
          setError(String((err && err.message) || err))
        } finally {
          setBusy(false)
        }
      }

      const saveSettings = async () => {
        setBusy(true)
        setError('')
        setNotice('')
        try {
          const r = await fetch('/envoy-manager/settings', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({
              autoSyncOnOpen: autoOpen,
              autoSyncOnStart: autoStart,
              deleteEnvoyCache: deleteCacheSetting,
              douyinRuntimeDir: runtimeDirDraft.trim(),
            }),
          })
          const d = await r.json()
          if (!r.ok || d.ok !== true) throw new Error(d.error || '保存失败')
          setSettings(d.settings)
          setRemoveCache(d.settings.deleteEnvoyCache !== false)
          setNotice('设置已保存')
          await Promise.all([refreshAll(), loadDouyinStatus()])
        } catch (err) {
          setError(String((err && err.message) || err))
        } finally {
          setBusy(false)
        }
      }

      const pruneSummary = pruneResult && pruneResult.result ? pruneResult.result : null

      return h(
        'div',
        { style: { padding: '20px 28px', maxWidth: 1180, lineHeight: 1.55, height: '100%', overflowY: 'auto', boxSizing: 'border-box' } },
        h(
          'div',
          { style: { display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 16, marginBottom: 12, flexWrap: 'wrap' } },
          h(
            'div',
            null,
            h('h2', { style: { margin: '0 0 2px', fontSize: 20 } }, 'Envoy 数据管理'),
            h('div', { style: MUTED }, '根目录：', status ? status.dataRoot : '…'),
            h(
              'div',
              { style: MUTED },
              '条目 ' + (entriesData ? entriesData.latest_entries ?? 0 : 0) + '（含旧版本 ' + (entriesData ? entriesData.total_entries ?? 0 : 0) + '）· 占用 ' + fmtBytes(entriesData ? entriesData.total_bytes : 0),
              status && status.lastSync ? ' · 上次同步 ' + fmtTime(status.lastSync.at) + '（' + status.lastSync.reason + '）' : '',
            ),
          ),
          h(
            'div',
            { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' } },
            h(
              'label',
              { style: { ...MUTED, display: 'flex', alignItems: 'center', gap: 4 } },
              h('input', { type: 'checkbox', checked: removeCache, onChange: (ev) => setRemoveCache(ev.target.checked) }),
              '删除时同时清理 Envoy 缓存',
            ),
            h('button', { type: 'button', style: BTN, disabled: busy, onClick: () => doSync(false) }, busy ? '处理中…' : '同步 Envoy 缓存'),
            h('button', { type: 'button', style: BTN, disabled: busy, onClick: refreshAll }, '刷新'),
          ),
        ),
        error ? h('div', { style: { color: 'var(--dsw-alias-danger, #d33)', marginBottom: 8 } }, '出错：' + error) : null,
        notice ? h('div', { style: { ...MUTED, marginBottom: 8 } }, notice) : null,
        syncInfo && syncInfo.at
          ? h('div', { style: { ...MUTED, marginBottom: 8 } },
              syncInfo.skipped
                ? '自动同步：' + (syncInfo.reason === 'throttled' ? '60 秒内已同步过，跳过' : '自动同步已关闭')
                : '本次同步：扫描 ' + (syncInfo.report?.scanned ?? 0) + ' · 新增 ' + (syncInfo.report?.added ?? 0) + ' · 已存在 ' + (syncInfo.report?.skippedExisting ?? 0) + ' · 过期跳过 ' + (syncInfo.report?.skippedExpired ?? 0) + ' · 不可用跳过 ' + (syncInfo.report?.skippedUnusable ?? 0) + ' · 失败 ' + ((syncInfo.report?.failed || []).length),
            )
          : null,
        h(
          'div',
          { style: { border: BORDER, borderRadius: 8, padding: '12px 14px', marginBottom: 10 } },
          h('div', { style: { fontWeight: 600, marginBottom: 4 } }, '抖音登录'),
          h(
            'div',
            { style: { ...MUTED, marginBottom: 8 } },
            douyinLogin
              ? douyinLogin.logging_in
                ? '登录窗口已打开：请在浏览器窗口里用抖音 App 扫码登录…'
                : douyinLogin.ok === false
                  ? (douyinLogin.needs_setup
                    ? '首次使用：正在自动安装抖音运行环境（Python 依赖），装好后这里会显示登录状态…'
                    : '登录态检测失败：' + (douyinLogin.error || '未知错误'))
                  : douyinLogin.logged_in
                    ? '已登录（专用浏览器 profile；cookie 只留在该 profile，不导出明文文件）'
                    : '未登录：公开视频可直接读；需要登录的视频请扫码登录，或导入浏览器扩展导出的 cookies.txt'
              : '正在检测登录态…',
          ),
          h(
            'div',
            { style: { ...MUTED, marginBottom: 8 } },
            '当前浏览器：' + ((douyinLogin && douyinLogin.browser_label) || (status && status.douyinBrowserLabel) || '检测中…') +
            ' · 运行环境：' + ((douyinLogin && douyinLogin.douyin_runtime_dir) || (status && status.douyinRuntimeDir) || '默认位置'),
          ),
          douyinNeedsSetup
            ? h(
                'div',
                { style: { marginBottom: 8, padding: '8px 10px', border: BORDER, borderRadius: 6, fontSize: 12, lineHeight: 1.6 } },
                h('div', { style: { fontWeight: 600 } }, '首次使用：自动安装抖音运行环境'),
                h('div', { style: MUTED }, '需要联网下载 Python 依赖（约 2–4 GB，视网络而定）；首次转写还会下载语音模型（约 1.6 GB）。请保持 DSH 开着。'),
                h('div', { style: MUTED }, '安装位置：' + ((status && status.douyinRuntimeDir) || (douyinLogin && douyinLogin.douyin_runtime_dir) || '默认位置') + '（可在下方「设置」里修改，修改后需重新安装运行环境）'),
                h('pre', { style: { margin: '6px 0', maxHeight: 160, overflow: 'auto', fontSize: 11, whiteSpace: 'pre-wrap', ...MUTED } }, douyinSetup && douyinSetup.log && douyinSetup.log.length ? douyinSetup.log.slice(-25).join('\n') : (douyinSetup && douyinSetup.done && !douyinSetup.error ? '安装完成，正在刷新状态…' : '等待安装日志…')),
                douyinSetup && douyinSetup.error ? h('div', { style: { color: 'var(--dsw-alias-danger, #d33)' } }, '安装失败：' + douyinSetup.error) : null,
                h('button', { type: 'button', style: BTN, disabled: Boolean(douyinSetup && douyinSetup.running) || douyinBusy, onClick: startDouyinSetup }, douyinSetup && douyinSetup.running ? '安装中…' : '重新安装 / 继续安装'),
              )
            : null,
          h(
            'div',
            { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' } },
            h(
              'button',
              { type: 'button', style: { ...BTN, padding: '6px 14px', fontWeight: 600 }, disabled: douyinBusy || douyinLoggingIn || douyinNeedsSetup, onClick: startDouyinLogin },
              douyinLoggedIn ? '已登录 · 重新扫码登录' : '打开浏览器扫码登录',
            ),
            h('button', { type: 'button', style: BTN, disabled: douyinBusy || douyinLoggingIn || douyinNeedsSetup || !douyinLoggedIn, onClick: logoutDouyin }, '清除登录态'),
          ),
          douyinMsg ? h('div', { style: { ...MUTED, marginTop: 6 } }, douyinMsg) : null,
          h(
            'details',
            { style: { marginTop: 8, fontSize: 12 } },
            h('summary', { style: { cursor: 'pointer', ...MUTED } }, '高级 / 备用：用浏览器扩展导出 cookies.txt 后导入'),
            h(
              'div',
              { style: { marginTop: 6, padding: '8px 10px', border: BORDER, borderRadius: 6, lineHeight: 1.6 } },
              h('div', { style: MUTED }, '一般不需要：先试「打开浏览器扫码登录」。只有扫码登录用不了，或你想直接用平时浏览器里的登录状态时，才走这条路。'),
              h(
                'ol',
                { style: { margin: '4px 0 6px 18px', padding: 0 } },
                h('li', null, '在 Edge / Chrome 安装扩展「Get cookies.txt LOCALLY」（开源，纯本地处理，不上传数据）。'),
                h('li', null, '在浏览器里打开 https://www.douyin.com/ 并登录你的抖音账号。'),
                h('li', null, '点浏览器工具栏的扩展图标 → 选择 Export / 导出 → 会下载一个 cookies.txt 文件，一般在「下载」文件夹里，名字类似 www.douyin.com_cookies.txt。'),
                h('li', null, '复制这个文件的完整路径（可以在文件管理器里右键 → 复制文件地址/复制为路径），粘贴到下面输入框，再点「导入 cookies」。'),
                h('li', null, '导入成功后会自动删除这个 cookies.txt，状态变成「已登录」。'),
              ),
              h(
                'div',
                { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' } },
                h('input', {
                  type: 'text',
                  placeholder: 'cookies.txt 的完整路径',
                  value: douyinCookiePath,
                  onChange: (ev) => setDouyinCookiePath(ev.target.value),
                  style: { ...INPUT, flex: '1 1 280px', maxWidth: 420 },
                }),
                h('button', { type: 'button', style: BTN, disabled: douyinBusy || douyinLoggingIn || douyinNeedsSetup, onClick: importDouyinCookies }, '导入 cookies'),
              ),
              h('div', { style: { marginTop: 6, ...MUTED } }, '注意：cookies.txt 相当于你的登录凭证，只在本机使用；不要发给别人，也不要放进 git 或网盘同步目录。公开视频不需要登录也能读，只有受限内容才需要登录。建议用专门给 AI 注册的不重要账号登录，降低风险。'),
            ),
          ),
          h(
            'div',
            { style: { marginTop: 8 } },
            h(
              'button',
              { type: 'button', style: { ...BTN, padding: '2px 8px', fontSize: 12 }, onClick: toggleDouyinHelp },
              showDouyinHelp ? '收起登录步骤' : '第一次用？查看登录步骤（手把手教程）',
            ),
          ),
          showDouyinHelp
            ? h(
                'div',
                { style: { marginTop: 8, padding: '8px 10px', border: BORDER, borderRadius: 6, fontSize: 12, lineHeight: 1.65 } },
                h('div', { style: { fontWeight: 600, marginBottom: 4 } }, '怎么登录抖音'),
                h('div', null, '直接点上面的「打开浏览器扫码登录」→ 弹出的浏览器窗口会打开抖音网页 → 用手机抖音 App 扫网页上的二维码 → 登录成功后窗口自动关闭，上面状态会变成「已登录」。'),
                h('div', { style: { marginTop: 4 } }, '建议登录一个不重要的抖音账号（例如新注册一个专门给 AI 用的小号），降低安全风险。'),
                h('div', { style: { marginTop: 6, ...MUTED } }, '如果扫码登录失败：展开上面的「高级 / 备用」，按步骤用浏览器扩展导出 cookies.txt 导入（一般用不到）。'),
                h('div', { style: { marginTop: 4, ...MUTED } }, '公开视频不需要登录也能读；只有受限内容才需要登录。'),
              )
            : null,
        ),
        h(
          'div',
          { style: { display: 'flex', gap: 6, flexWrap: 'wrap', margin: '12px 0' } },
          PLATFORM_ORDER.map((p) =>
            h(
              'button',
              {
                key: p,
                type: 'button',
                onClick: () => setPlatform(p),
                style: {
                  ...BTN,
                  padding: '4px 10px',
                  fontWeight: platform === p ? 600 : 400,
                  background: platform === p ? 'var(--dsw-alias-fill-2, rgba(128,128,128,.18))' : 'transparent',
                },
              },
              (PLATFORM_LABELS[p] || p) + ' (' + (counts[p] || 0) + ')',
            ),
          ),
        ),
        h(
          'div',
          { style: { display: 'flex', gap: 10, alignItems: 'center', marginBottom: 10, flexWrap: 'wrap' } },
          h('input', {
            type: 'search',
            placeholder: '搜索标题 / 作者 / 链接',
            value: query,
            onChange: (ev) => setQuery(ev.target.value),
            style: { ...INPUT, flex: '1 1 260px', maxWidth: 420 },
          }),
          h(
            'label',
            { style: { ...MUTED, display: 'flex', alignItems: 'center', gap: 4 } },
            h('input', { type: 'checkbox', checked: showOld, onChange: (ev) => setShowOld(ev.target.checked) }),
            '显示旧版本',
          ),
          h('span', { style: { ...MUTED, marginLeft: 'auto' } }, '显示 ' + filtered.length + ' 条'),
        ),
        h(
          'div',
          { style: { border: BORDER, borderRadius: 8, overflow: 'hidden', marginBottom: 10 } },
          h(
            'div',
            { style: { display: 'flex', gap: 10, alignItems: 'center', padding: '8px 12px', borderBottom: BORDER, flexWrap: 'wrap' } },
            h('span', { style: MUTED }, '已选 ' + selectedCount + ' 条'),
            h('button', { type: 'button', style: BTN, disabled: busy || !selectedCount, onClick: () => deleteDirs(Object.keys(selected).filter((k) => selected[k])) }, '删除选中'),
            platform !== 'all'
              ? h('button', { type: 'button', style: BTN, disabled: busy || !filtered.length, onClick: deletePlatform }, '清空「' + (PLATFORM_LABELS[platform] || platform) + '」')
              : null,
          ),
          filtered.length
            ? h(
                'table',
                { style: { width: '100%', borderCollapse: 'collapse', fontSize: 13 } },
                h(
                  'thead',
                  null,
                  h(
                    'tr',
                    { style: { textAlign: 'left', ...MUTED } },
                    h('th', { style: { padding: '6px 10px', width: 28 } }, h('input', { type: 'checkbox', checked: allSelected, onChange: toggleAll })),
                    h('th', { style: { padding: '6px 8px' } }, '标题 / 作者'),
                    h('th', { style: { padding: '6px 8px', width: 70 } }, '平台'),
                    h('th', { style: { padding: '6px 8px', width: 150 } }, '时间'),
                    h('th', { style: { padding: '6px 8px', width: 80 } }, '大小'),
                    h('th', { style: { padding: '6px 8px', width: 120 } }, '操作'),
                  ),
                ),
                h(
                  'tbody',
                  null,
                  pageRows.map((e) =>
                    h(
                      'tr',
                      { key: e.dir, style: { borderTop: BORDER } },
                      h('td', { style: { padding: '6px 10px' } }, h('input', { type: 'checkbox', checked: !!selected[e.dir], onChange: () => toggleOne(e.dir) })),
                      h(
                        'td',
                        { style: { padding: '6px 8px' } },
                        h('div', null, e.title || '未命名', e.is_latest ? null : h('span', { style: { ...MUTED, marginLeft: 6 } }, '（旧版本）')),
                        h('div', { style: { ...MUTED, fontSize: 12 } }, e.author ? e.author : e.folder_name),
                      ),
                      h('td', { style: { padding: '6px 8px' } }, PLATFORM_LABELS[e.platform] || e.platform),
                      h('td', { style: { padding: '6px 8px' } }, fmtTime(e.captured_at)),
                      h('td', { style: { padding: '6px 8px' } }, fmtBytes(e.size_bytes)),
                      h(
                        'td',
                        { style: { padding: '6px 8px' } },
                        h('button', { type: 'button', style: { ...BTN, padding: '2px 8px', marginRight: 4 }, onClick: () => showDetail(e.dir) }, '详情'),
                        h('button', { type: 'button', style: { ...BTN, padding: '2px 8px' }, disabled: busy, onClick: () => deleteDirs([e.dir]) }, '删除'),
                      ),
                    ),
                  ),
                ),
              )
            : h('div', { style: { padding: '18px 14px', ...MUTED } }, '暂无条目。读完链接后会自动同步，也可以点「同步 Envoy 缓存」。'),
          totalPages > 1
            ? h(
                'div',
                { style: { display: 'flex', gap: 8, alignItems: 'center', padding: '8px 12px', borderTop: BORDER } },
                h('button', { type: 'button', style: BTN, disabled: curPage <= 0, onClick: () => setPage(curPage - 1) }, '上一页'),
                h('span', { style: MUTED }, '第 ' + (curPage + 1) + ' / ' + totalPages + ' 页'),
                h('button', { type: 'button', style: BTN, disabled: curPage >= totalPages - 1, onClick: () => setPage(curPage + 1) }, '下一页'),
              )
            : null,
        ),
        detail
          ? h(
              'div',
              { style: { border: BORDER, borderRadius: 8, padding: '12px 14px', marginBottom: 10 } },
              h(
                'div',
                { style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center' } },
                h('strong', null, '详情：' + (detail.entry.title || detail.entry.dir)),
                h('button', { type: 'button', style: BTN, onClick: () => setDetail(null) }, '关闭'),
              ),
              h('div', { style: { ...MUTED, marginTop: 6 } }, '路径：', detail.entry.dir),
              h('div', { style: { ...MUTED, wordBreak: 'break-all' } }, '来源：', detail.entry.source_url),
              h('div', { style: { ...MUTED } }, 'revision：', String(detail.entry.source_revision || '').slice(0, 16) + '… · 材料：' + (detail.entry.material_ids || []).join(', ')),
              h('div', { style: { ...MUTED } }, '文件：' + (detail.files || []).map((f) => f.name + ' (' + fmtBytes(f.size_bytes) + ')').join(' · ')),
              detail.digest_files && detail.digest_files.length
                ? h('div', { style: { ...MUTED, wordBreak: 'break-word' } }, 'digest：' + detail.digest_files.map((f) => f.name + ' (' + fmtBytes(f.size_bytes) + ')').join(' · '))
                : null,
              detail.frame_count ? h('div', { style: MUTED }, 'frames：' + detail.frame_count + ' 张') : null,
              detail.citations
                ? h('pre', { style: { margin: '6px 0 0', whiteSpace: 'pre-wrap', maxHeight: 160, overflow: 'auto', fontSize: 12, ...MUTED } }, detail.citations)
                : null,
              h('pre', { style: { margin: '8px 0 0', whiteSpace: 'pre-wrap', maxHeight: 240, overflow: 'auto', fontSize: 12, ...MUTED } }, detail.transcript_preview || '(无文本预览)'),
            )
          : null,
        h(
          'div',
          { style: { border: BORDER, borderRadius: 8, padding: '12px 14px' } },
          h('div', { style: { fontWeight: 600, marginBottom: 4 } }, 'Envoy 缓存'),
          cacheStatus
            ? h(
                'div',
                null,
                h('div', { style: MUTED }, '总计 ' + fmtBytes(cacheStatus.total_bytes) + ' · 可回收 ' + (cacheStatus.reclaimable_files || 0) + ' 个文件 / ' + fmtBytes(cacheStatus.reclaimable_bytes || 0)),
                h(
                  'div',
                  { style: { display: 'flex', flexWrap: 'wrap', gap: '4px 14px', margin: '6px 0', fontSize: 13 } },
                  Object.entries(cacheStatus.categories || {}).map(([name, c]) =>
                    h('span', { key: name, style: { ...MUTED } }, name + ' ' + (c.count || 0) + ' 项 / ' + fmtBytes(c.bytes || 0)),
                  ),
                ),
              )
            : h('div', { style: MUTED }, cache && !cache.ok ? 'Envoy 缓存统计不可用：' + (cache.error || '') : '加载中…'),
          h(
            'div',
            { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 6 } },
            h('button', { type: 'button', style: BTN, disabled: busy, onClick: () => runPrune(true) }, '清理过期缓存'),
            pruneSummary
              ? h('span', { style: MUTED },
                  pruneSummary.dry_run
                    ? '可回收 ' + (pruneSummary.removed ? pruneSummary.removed.length : 0) + ' 个文件 / ' + fmtBytes(pruneSummary.freed_bytes || 0) + ((pruneSummary.freed_bytes || 0) > 0 ? ' —— 确认清理？' : '（没有可清理的）')
                    : '已清理 ' + (pruneSummary.removed ? pruneSummary.removed.length : 0) + ' 个文件 / ' + fmtBytes(pruneSummary.freed_bytes || 0),
                )
              : null,
            pruneSummary && pruneSummary.dry_run && (pruneSummary.freed_bytes || 0) > 0
              ? h('button', { type: 'button', style: BTN, disabled: busy, onClick: () => runPrune(false) }, '确认清理')
              : null,
          ),
        ),
        h(
          'div',
          { style: { border: BORDER, borderRadius: 8, padding: '12px 14px', marginTop: 10 } },
          h('div', { style: { fontWeight: 600, marginBottom: 6 } }, '设置'),
          h(
            'div',
            { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 6 } },
            h('span', { style: { ...MUTED, minWidth: 60 } }, '数据位置'),
            h('input', {
              type: 'text',
              value: rootDraft,
              onChange: (ev) => setRootDraft(ev.target.value),
              style: { ...INPUT, flex: '1 1 320px', maxWidth: 520 },
            }),
            h(
              'label',
              { style: { ...MUTED, display: 'flex', alignItems: 'center', gap: 4 } },
              h('input', { type: 'checkbox', checked: migrateOnChange, onChange: (ev) => setMigrateOnChange(ev.target.checked) }),
              '迁移现有数据',
            ),
            h('button', { type: 'button', style: BTN, disabled: busy, onClick: changeRoot }, '更改位置'),
          ),
          h(
            'div',
            { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 6 } },
            h('span', { style: { ...MUTED, minWidth: 60 } }, '运行环境位置'),
            h('input', {
              type: 'text',
              value: runtimeDirDraft,
              placeholder: (status && status.douyinRuntimeDir) || '默认位置',
              onChange: (ev) => setRuntimeDirDraft(ev.target.value),
              style: { ...INPUT, flex: '1 1 320px', maxWidth: 520 },
            }),
          ),
          h(
            'div',
            { style: { ...MUTED, marginBottom: 6, fontSize: 12 } },
            '当前生效：' + ((status && status.douyinRuntimeDir) || '默认位置') +
            '。留空使用默认位置（Windows 上会自动优先选择空间足够的非系统盘）；修改「保存设置」后，新的安装会装到新位置，旧目录不会自动迁移。',
          ),
          h(
            'div',
            { style: { display: 'flex', gap: 16, flexWrap: 'wrap', marginBottom: 6 } },
            h(
              'label',
              { style: { ...MUTED, display: 'flex', alignItems: 'center', gap: 4 } },
              h('input', { type: 'checkbox', checked: autoOpen, onChange: (ev) => setAutoOpen(ev.target.checked) }),
              '打开页面时自动同步',
            ),
            h(
              'label',
              { style: { ...MUTED, display: 'flex', alignItems: 'center', gap: 4 } },
              h('input', { type: 'checkbox', checked: autoStart, onChange: (ev) => setAutoStart(ev.target.checked) }),
              'DSH 启动时自动同步',
            ),
            h(
              'label',
              { style: { ...MUTED, display: 'flex', alignItems: 'center', gap: 4 } },
              h('input', { type: 'checkbox', checked: deleteCacheSetting, onChange: (ev) => setDeleteCacheSetting(ev.target.checked) }),
              '删除条目时同时清理 Envoy 缓存',
            ),
          ),
          h(
            'div',
            { style: { display: 'flex', gap: 8, alignItems: 'center' } },
            h('button', { type: 'button', style: BTN, disabled: busy, onClick: saveSettings }, '保存设置'),
            settings && settings.dataRoot ? h('span', { style: MUTED }, '当前设置根目录：' + settings.dataRoot) : null,
          ),
        ),
      )
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('sidebar.panellist', () =>
          ctx.slots.register(
            { name: 'sidebar.panellist', id: 'envoy-manager', order: 35, label: 'Envoy' },
            EnvoyIcon,
          ),
        )
        ctx.slots.inject('main', () =>
          ctx.slots.register({ name: 'main', key: 'envoy-manager' }, EnvoyPage),
        )
      },
    }
  },
})
