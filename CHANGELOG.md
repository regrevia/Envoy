# 更新日志 / Changelog

## 未发布 / Unreleased

## 0.1.82 - 2026-12-31

- 直接用抖音视频、图文或分享短链查看评论。按用户目标展开可见评论区，作品和讨论分开缓存。
- Codex、Claude Code、DSH 遇到抖音主播复盘链接时提示本人核对账号和范围，使用授权脱敏导出。路由提示不复述后台链接参数。对不支持的链接只建议后台抓取，禁用默认桌面兜底。
- 补充[抖音页面支持表](https://github.com/regrevia/Envoy/blob/v0.1.82/docs/link-support-matrix.md)，区分作品、可见评论和精确命中。

Read visible Douyin comments directly from a work link with a discussion goal. Host hooks now route creator reviews to authorized local exports and limit unsupported links to background fetching.

## 0.1.81 - 2026-12-30

- 同站完成新的登录交接后，旧验证结果和对应的恢复令牌失效，防止切换账号后误报已验证。
- 同一个 `plan` 和 `watch` 可核对 GitHub 公开发布事件与 npm 新版本。遵守轮询间隔，事件缺页时停止，不自动更新软件。[使用示例](https://github.com/regrevia/Envoy/blob/v0.1.81/docs/local-review.md)

Track GitHub release events and npm versions with bounded conditional checks. Gaps stop delivery without advancing the cursor. No automatic upgrades. A new sign-in retires earlier verification results for the same site.

## 0.1.80 - 2026-12-30

- 只装了对应版本 Chromium 无头浏览器时也能后台读取。每个任务独立建页，用户接手验证窗口后停止自动滚动和点击，只在原链接恢复时读取。
- 评论区读取保留已显示完整边界的抖音讨论摘录，跳过播放器等待。返回原作链接，未定位到单条评论时明确禁止按目标评论起草回复。

Headless-only Chromium installs can read in the background. Visible verification waits passively for the original URL. Discussion excerpts keep their work link and never count as a verified reply target.

## 0.1.79 - 2026-12-30

- 多个订阅可用 `watch --once` 共用一次本地读取或公开 HTTPS 请求，按各自游标计算差异。相同基线可共用 304 响应，来源范围不同则停止。[使用示例](https://github.com/regrevia/Envoy/blob/v0.1.79/docs/local-review.md)

One bounded snapshot check can serve up to eight cursors from the same source. Each subscriber acknowledges its own changes independently.

## 0.1.78 - 2026-12-30

- 抖音评论短链保留显式评论和回复编号。跳转冲突、父级不明或验证后目标不可见时停止，避免串帖。只想看讨论时，可用 `#comments` 读取当前可见片段。
- 登录复检固定在后台。拒绝跨任务、已取消和已过期的接手请求，避免复用已恢复的工作页。宿主仍需遵守暂停信号。
- `plan` 支持离线识别网址。主播复盘只读授权脱敏的 JSON 或指定格式 HTML 导出，可筛选场次、核对渠道进房人次和原片偏移。未接入实时后台。
- `watch` 增加公开 HTTPS 快照条件检查与限时 JSONL 轮询。仅适用于允许检查的完整快照。用法见[示例](https://github.com/regrevia/Envoy/blob/v0.1.78/docs/local-review.md)。

Comment verification checks target and parent IDs. Background handoffs reject mismatches and stale actions. Plan routing works offline. Creator review accepts scoped local exports. Watch adds conditional public HTTPS snapshots and bounded JSONL polling.

## 0.1.77 - 2026-12-30

- 评论因响应预算截断时暂停拟回复，只列出已返回的目标评论时间码。
- `watch --once` 收到空游标时停止，保留原进度。首次建立基线请省略 `cursor`。
- 回放选段遇到损坏的扫描索引会重新扫描。补充说明社区 Manager 的自动归档范围与保存期限。

Comment drafts now require a complete response. Only timecodes in the delivered comment are cited. Omit the cursor for the initial watch baseline. An explicit null cursor stops the comparison. Replay planning rebuilds damaged scan indexes.

## 0.1.76 - 2026-12-30

- 验证墙只暂停当前来源。Codex、Claude Code 与 DSH 的中英文路由和 MCP 提示不再要求换工具重抓。保留已经读到的内容，用户确认且验证通过后再继续。
- 社区 Envoy Manager 更新至 0.2.3，主仓另外保留历史归档及索引，后台读取核对作品编号，评论链接交由 Envoy 核对。该社区集成独立于 envoy-dsh 安装包。

## 0.1.75 - 2026-12-30

- 验证受阻时，CLI 和 MCP 标明只暂停当前来源。宿主先询问用户，验证通过后续读原目标。
- 核对评论原文时间标记，排除贴吧首楼正文，明确草稿边界。没有新增发送权限。
- 支持[本地脱敏场次导出](docs/local-review.md)，显示分钟报表缺失指标、时钟误差和快照可用性。尚未连接直播后台。
- 收录社区 Envoy Manager，限制归档删除时的源缓存清理范围。

## 0.1.74 - 2026-12-17

![两小时回放选段实测](https://raw.githubusercontent.com/regrevia/Envoy/v0.1.74/docs/demo/replay-plan.png)

### 中文

- **先选时间段，再看回放。** `envoy plan` 可以在本机按内嵌字幕或音量变化选出互不重叠的片段，也可以按脱敏分钟报表找评论、进房、在线或送礼高峰。保留原片时间码，标出未选区间，扫描阶段不做转写或抽帧。
- **只看本次更新。** `envoy watch --once` 对比两份本地清单，首次建立基线，之后只报告新增和修订。排序变化不重复通知，导出不完整时保留旧游标。
- 抖音作品详情排除推荐区，主页发现共用总时限并隐藏底层 URL 日志。后台受阻时提示暂停，用户选择接手后再打开登录窗口。
- [回放与本地更新示例](https://github.com/regrevia/Envoy/blob/v0.1.74/docs/local-review.md) · [安装](https://github.com/regrevia/Envoy#安装)

### English

- Pick non-overlapping review windows using embedded captions, audio changes or a calibrated local report. Scanning runs locally without ASR or frame extraction.
- Compare complete local exports with `envoy watch --once`. Reordering produces no events, and incomplete inputs leave the prior cursor intact.
- Scope Douyin evidence to the selected work, bound discovery time across retries and pause background reads for user handoff.

## 0.1.73 - 2026-12-17

### 中文

- 抖音短链落到推荐页时停止读取，提示补充作品直链，避免误将推荐内容当成目标作品（#104）。
- 仅在可用图片确实超过上限时建议增加预算，分别说明装饰、敏感链接及不可用图片（#105）。
- 本地视频超限时给出文件大小、限制与裁段建议，说明时间窗不改变整文件的大小限制（#106）。

### English

- Stop on unresolved Douyin shares and request a direct link instead of returning recommendations.
- Separate image filtering from budget limits and report actionable local video size limits.

## 0.1.72 - 2026-12-17

### 中文

- 支持按宿主能力交付原视频。长视频转写及 yt-dlp 下载可续传，仓颉可增量分析。
- 可选安装 `envoy-cli[subtitle]` 并配置 OCR，用画面硬字幕交叉检查转写，保留逐行修改记录。感谢 @skarn-sec 的贡献（#102）。
- 实验性区分抖音作品与评论定位，无法核对时明确返回未确认。统一 DSH、CLI 与插件版本。

### English

- Deliver native video to compatible hosts, resume ASR and yt-dlp downloads, and analyze Cangjie updates incrementally.
- Optionally cross-check transcripts against burned-in subtitles with OCR and audit the changes (#102).
- Separate Douyin comment targets from works experimentally. Align DSH, CLI and plugin versions.

## 0.1.68 - 2026-12-07

### 中文

- 登录凭据边界继续收紧：MCP 运行时白名单与 timeout/browser 校验不再回显秘密；远程 HTTP 登录先升级 HTTPS；
  query 中的用户名、密码、OAuth code/token 会被拒绝或去敏。登录回跳 `final_url` 在新写入和 legacy 读取时都脱敏，
  登录/账号选择页不再返回正文或整页截图。`auth clear` 同时移除 profile-session 标记、派生 jar、活动 worker 和缓存，
  长驻 MCP 进程也不能继续附着已清除会话。action、session、log、QR 文件统一 owner-only。

- 后端媒体下载不再把 Cookie 或签名媒体 URL 放进 ffmpeg argv：HLS 经带一次性路径的 loopback 临时代理读取，
  每个上游 URL 独立校验 cookie 的 domain/path/Secure/expiry，成功、异常、超时均关闭代理并清理 session 私有 profile 与 jar。
  yt-dlp 错误中的 Cookie、会话键值和签名查询参数统一去敏，登录页只返回站点内安全输入指引。

- 链接与 UX：Google Drive `open?id=<id>` 复用文件下载端点并保留原始 locator；YouTube Music 进入正式支持；
  `youtube-nocookie.com/embed/<id>` 在 CLI、后端任务和 DSH 中按视频读取，其他 nocookie 路径不泛化。

### English

- Tightened credential boundaries: runtime auth allowlists and validation no longer reflect secrets; remote HTTP sign-in
  upgrades to HTTPS before navigation; credential-bearing query values are rejected or redacted. OAuth callback `final_url`
  is sanitized for new and legacy sessions. Login/account-picker pages no longer return body text or full-page screenshots.
  `auth clear` invalidates profile markers, derived jars, active workers and cached cookies, including in long-lived MCP processes.
  Auth state, logs and QR files are owner-only.

- Backend HLS downloads no longer place cookies or signed media URLs in ffmpeg argv. A loopback proxy with a one-time path
  injects authentication per upstream URL after checking domain, path, Secure and expiry, then closes on success, error or
  timeout. Session-private profiles and jars are cleaned up, and yt-dlp errors are redacted before reaching task results.

- Link UX: Drive `open?id=<id>` uses the file download endpoint while retaining the original locator; YouTube Music is
  supported; `youtube-nocookie.com/embed/<id>` takes the video path in the CLI, backend and DSH without generalizing other paths.

## 0.1.67 - 2026-12-07

### 中文

- 链接等价形式补齐：X 的 `mobile.x.com` / `mobile.twitter.com` 单条帖与 NPM
  `registry.npmjs.org/<package>` 现在和桌面链接一样判为 `supported`；B 站 `av<ID>`
  使用正确的 `aid` 公开元数据查询，`bili2233.cn` 与 `b23.tv` 短链都保留原 host 解析。
  四种形式均完成真实匿名读取，支持矩阵、Skill、Hook 和 DSH verdict JSON 同步更新。

- 登录交接去重并收紧凭据边界：同一 action 的并发 `open` 只启动一个 worker，`attempt_id`
  阻止旧 worker 覆盖新状态；QR 首屏复用导航后的正文，合成慢页面首次截图从 10 秒提前到 5 秒。
  Cookie 按 domain、path、Secure、expiry 过滤（保留浏览器 loopback 特例），派生 yt-dlp jar
  采用 owner-only 原子写入，清除导入登录态时一并删除。URL userinfo 不再进入 action、
  worker argv 或 MCP 回显，旧 action 读取时也会去敏。

- 前端依赖 overrides 升级至 `cross-spawn 7.1.1` 与 `minimatch 11.0.10`，覆盖 Windows 命令注入和共享 matcher cache 两个 Dependabot 告警；`npm audit` 为 0。

### English

- Completed equivalent link forms: single posts on `mobile.x.com` and `mobile.twitter.com`,
  plus `registry.npmjs.org/<package>`, now have the same `supported` verdict as their desktop
  forms. Bilibili `av<ID>` reads use the correct public `aid` query, and both `bili2233.cn`
  and `b23.tv` resolve through the original share host. All four forms passed live anonymous
  reads; the support matrix, Skill, hooks and generated DSH verdict JSON are synchronized.

- Deduplicated sign-in handoffs and tightened credential boundaries: concurrent `open` calls
  for one action start only one worker, while `attempt_id` prevents an old worker from replacing
  a newer state. The first QR frame reuses the navigation body read, moving the synthetic slow-page
  capture from 10 seconds to 5. Cookies now respect domain, path, Secure and expiry (with the
  browser's loopback exception); derived yt-dlp jars use owner-only atomic writes and are removed
  when imported sessions are cleared. URL userinfo no longer reaches actions, worker argv or MCP
  responses, and it is scrubbed from legacy actions when read.

- Updated the frontend overrides to `cross-spawn 7.1.1` and `minimatch 11.0.10`, resolving the Windows command-injection and shared-matcher-cache Dependabot alerts. `npm audit` reports zero vulnerabilities.

## 0.1.66 - 2026-12-06

### 中文

- MCP 桥接接受省略、`null` 或空白的 `request_id`：这三种写法都表示「由 Envoy 生成」，
  不再被当成缺少必填字段。此前按工具声明办事的宿主会收到
  `-32602 Input should be a valid string`，或整个工具调用以
  `Internal error while handling MCP tool call` 失败。改动落在三处：
  `ContractModel` 的 before 校验器把缺省/`null`/空白补成 `uuid4().hex`；
  `mcp._server_arguments()` 只把真正的字符串透传；八个工具声明把 `request_id`
  公布为可选（`["string", "null"]`，1–128 字符），任何 `required` 都不含它。

- 工具声明的 `required` 不再和 pydantic 模型互相矛盾：`envoy_read` 只要
  `source`（`goal` 在模型里默认 `""`，是宿主的阅读指令而不是调用方必须写出的
  请求前缀），`envoy_read_local_video` 只要 `path`（`idempotency_key` 在模型里
  默认 `None`，Envoy 会从文件身份派生一个稳定的键）。按旧声明办事的宿主此前会把
  「本地读一段视频」写成一次无法通过的调用。

- 同一个本地文件换一种读法再读一次，不再撞成
  `invalid_request: operation_id was already used for different input`。派生键曾只由
  文件身份（内容哈希、大小、mtime）决定，同一个文件在操作台账里恒为同一个 id，而指纹
  覆盖请求字段，于是第二次读必然与自己的旧记录冲突——换 `goal`、换页码或时间区间、
  换 `budget`、换 `host_capabilities` 都会命中。现在 `local_source.local_request_shape()`
  把「决定这次读多少活」的字段哈希进派生键（`local-<文件身份>-<12 位形状哈希>`），
  `local_read_request()` 与 `mcp._local_video_arguments()` 共用它；`goal`、`path`、
  `source`、`request_id`、`session_id` 不参与形状，因为这些都不改变工作量。同一文件、
  同一种读法仍然复用上一次的转写；`goal` 属于宿主侧阅读指令，`local_video.read_local_video()`
  与 `reader._serialize_read_request()` 的指纹也一并去掉它。

- 后台任务状态与重试恢复一致：本地服务重启会重新投递 `public_page_to_markdown`，不再静默留下
  `pending/running`；导出任务手动 retry 会保留素材、标题与 `source_asset_id` 溯源，不再生成空报告；
  `analyze_job` 只在自动重试耗尽后写入 `failed`，后续成功不会再被终态保护吞掉；`dispatch_failed`
  的诊断、取消接口与数据库统一按终态处理，诊断只建议有效的 retry。

- 登录交接与正式读取采用同一拦截判定：闲鱼「非法访问」不再被复检误报为 readable；登录窗口在等待
  期间取消后，`envoy_auth open` 返回 `result=canceled` 和重新打开指引；Chromium profile 被占用时，
  `TargetClosedError` 会归类为 `reason_code=profile_busy`，分别指引复用活跃窗口、关闭占用进程或重试恢复遗留锁，
  不要求删除活跃锁。

- 闲鱼商品链接落到「非法访问」提示或只含站点导航的空壳时，返回结构化失败并记录落地页与浏览器回退情况。

- 登录交接默认打开站点自己的浏览器窗口。扫码模式只截取二维码，原链接复检通过后才报告可续读。
- 批次按站点暂停。不同站点可以并行读取，同一站点首条链接触发登录墙后，余下条目等待登录。
- 补齐 YouTube 移动链接和直播分享路径、TikTok 站内短链。TikTok 明确报告地区限制时，读取结果会标明来源不可用。

- 图文帖不再被当成全部内容：读取时从正文里挖出 `http(s)` 外链，写进
  `coverage.modalities["links"].details`——`links`、按 `read_support_verdict()`
  分好的 `supported` / `unsupported` / `unknown` 三档，以及恒为 `false` 的
  `followed`。这一条读只报告，不追进去；追读是调用方的下一次 `envoy_read`。
  图片 CDN 主机和帖子自身地址会被剔掉，`t.co` 短链按一次重定向展开（上限 3 条，
  走读取本身那条网络路径，解析不出来就保留原样）。实现落在新模块
  `envoy_cli/outbound.py`，在 `reader.read_public_page()` 返回前加一层注解，
  不新增协议字段。

- 劫持型 DNS 的 AAAA 占位地址不再让公开域名整个被拒。这类解析器对没有可达 v6
  主机的名字统一回一个不可路由地址（`2001::/32`、`2001:db8::/32`），于是
  `youtube.com`、`tiktok.com` 会变成「一条真实 IPv4 + 一个 `2001::1`」。占位段现在
  按「不指向任何目的地」处理：先从答案里剔除，再判剩下的地址；只剩占位、或占位旁
  边还有私有地址，仍然按内网拒绝。改动落在 `netpolicy.PLACEHOLDER_V6_RANGES` /
  `is_unroutable_placeholder()`，`reader._all_global()` 与 `media.public_network_guard()`
  的解析与重定向校验同步生效；调用方手写的字面地址不享受这条豁免。

- `x.com` / `twitter.com` 的单条帖（`/<user>/status/<id>`）现在算 `supported`：正文
  从 X 自己的 oEmbed（`publish.x.com/oembed`）取，不需要账号。个人页、列表页、搜索页
  仍是登录墙，继续判 `unsupported`。拿不到公开帖时回报 `source_unavailable`
  （不可重试），不会伪装成一条空帖。路由加在 `fallbacks.SITE_BACKENDS` 的 `x` 行，
  判定口径在 `platforms.read_support_verdict()`。

### English

- The MCP bridge accepts an omitted, `null`, or blank `request_id`: all three mean
  "Envoy mints one" instead of reading as a missing required field. A host that
  obeyed the tool declaration used to get `-32602 Input should be a valid string`,
  or the whole call failed as `Internal error while handling MCP tool call`. The
  fix lands in three places: a `ContractModel` before-validator fills a missing,
  `null`, or blank id with `uuid4().hex`; `mcp._server_arguments()` passes through
  only a real string; and the eight tool declarations publish `request_id` as
  optional (`["string", "null"]`, 1–128 characters), with no `required` naming it.

- Published `required` lists no longer contradict the pydantic models:
  `envoy_read` requires only `source` (`goal` defaults to `""` in the model and is
  a host-side reading instruction, not part of the request prefix a caller must
  state), and `envoy_read_local_video` requires only `path` (`idempotency_key`
  defaults to `None`, and Envoy derives a stable one from the file identity). A
  host that obeyed the old declarations could not phrase a plain local read at
  all.

- Reading the same local file a second, different way no longer fails as
  `invalid_request: operation_id was already used for different input`. The
  derived key used to be a function of the file identity alone (content hash,
  size, mtime), so one file mapped to one ledger id, while the fingerprint
  covered the request fields — so the second read always collided with its own
  earlier record. A changed `goal`, page or time range, `budget`, or
  `host_capabilities` all hit it. `local_source.local_request_shape()` now hashes
  the fields that decide how much work a read does into the derived key
  (`local-<file identity>-<12-char shape hash>`), and both
  `local_read_request()` and `mcp._local_video_arguments()` use it. `goal`,
  `path`, `source`, `request_id` and `session_id` stay out of the shape because
  none of them changes the work. The same file read the same way still replays
  the earlier transcript, and `goal` is also out of the fingerprint in
  `local_video.read_local_video()` and `reader._serialize_read_request()`.

- Backend task recovery and retries now agree with the task API: a local-service restart requeues
  `public_page_to_markdown` instead of leaving it pending or running; a manual export retry preserves its
  material, title and `source_asset_id` trace instead of producing an empty report; `analyze_job` writes
  `failed` only after its automatic retries are exhausted, so a later success is not discarded by the
  terminal-state guard; and `dispatch_failed` is consistently terminal in diagnostics, cancellation and
  the database, leaving retry as the available action.

- Sign-in verification now uses the reader's marketplace-block verdict: a Goofish "illegal access" shell is
  no longer reported as readable. Canceling the sign-in window while `envoy_auth open` waits returns
  `result=canceled` with reopening instructions. A Chromium profile collision now reports
  `reason_code=profile_busy`, with separate recovery steps for an active window, an owning browser process,
  and a stale lock; it never asks the user to delete an active lock.

- Goofish listing reads report a structured failure when the site serves an access notice or navigation-only shell, with the landing page and browser fallback recorded.

- Sign-in opens the site's own browser window by default. QR mode captures the code, and the original link is checked before the read can resume.
- Batch reads can run across sites in parallel. If a site's first read hits a sign-in wall, its remaining items wait for sign-in.
- Route mobile YouTube and shared live URLs as videos, resolve TikTok share links within the site, and report explicit TikTok regional restrictions as source unavailability.

- An image-and-text post is no longer treated as the whole of the material: a read
  now digs the `http(s)` addresses out of the body and records them in
  `coverage.modalities["links"].details` — `links`, the `supported` /
  `unsupported` / `unknown` groups the router would give them, and a `followed`
  that is always `false`. That read reports the links and does not enter them;
  following up is the caller's next `envoy_read`. Image CDN hosts and the post's
  own address are removed, and a `t.co` share link is expanded through one
  redirect (at most 3, over the same network path as the read, kept as-is when it
  does not resolve). The work lands in a new `envoy_cli/outbound.py`, annotated
  onto the response by `reader.read_public_page()`, with no protocol field added.

- A hijacking resolver's AAAA placeholder no longer condemns an entire public host
  name. Such a resolver answers a name with no reachable v6 host with one unroutable
  address (`2001::/32`, `2001:db8::/32`), so `youtube.com` and `tiktok.com` arrive as
  one real IPv4 answer plus a `2001::1`. The placeholder range is now read as "names no
  destination": it is dropped before the remaining answers are judged, while an answer
  that is only a placeholder, or a placeholder beside a private address, is still
  refused. The change lands in `netpolicy.PLACEHOLDER_V6_RANGES` /
  `is_unroutable_placeholder()`, and applies to both `reader._all_global()` and the
  resolution and redirect checks in `media.public_network_guard()`; a literal address
  written by a caller gets no such allowance.

- A single `x.com` / `twitter.com` post (`/<user>/status/<id>`) now reads as
  `supported`: the text comes from X's own oEmbed endpoint
  (`publish.x.com/oembed`) and needs no account. A profile, list or search page is
  still a login wall and stays `unsupported`. A post that is not public reports
  `source_unavailable` (not retryable) instead of posing as an empty post. The
  route is one row in `fallbacks.SITE_BACKENDS`; the verdict is decided in
  `platforms.read_support_verdict()`.

## 0.1.65 - 2026-12-02

### 中文

- 读取失败时先说清楚「卡在哪一页」：`BrowserReadError` 现在带上观测到的
  `final_url`、`final_page_kind`、`failure_kind`，经 `_browser_failure_details`
  并进 `ReadError.details`。到登录页就报「需要登录并转交登录」，不再报
  「检查你的网络」；只有真的传输失败（`net::ERR_*`、`Page.goto` 超时、
  browser context 被关）才建议查网络。
- 落地页分类只读 URL，不读正文：小红书分享短链会落到
  `https://www.xiaohongshu.com/login`，页面正文里同时写着「安全限制」，读正文会把
  一次登录跳转判成风控。`_looks_like_login_route` 只看 host 前缀和路径。
- 显式声明的 `failure_kind` 优先：`_browser_failure_details` 用 `setdefault`，
  已经写了 `source_blocked` 的调用点只补上观测到但没声明的字段，不会被覆盖。
  `SOURCE_BLOCKED` / `NETWORK_ERROR` / `BUDGET_EXHAUSTED` 仍在
  `_SESSION_CANNOT_FIX` 里，不会多给一步清不掉的登录动作。
- 隔离浏览器「跑完了但没有可读内容」不再静默落成空文档：补一条
  `browser_error`，走正常的失败信封。平台空壳页那条分支保持原样，`example.com`
  这类普通空页依旧不冒出一个登录转交。
- 公开支持表 `docs/link-support-matrix.md` 改写成本机实测的 verdict：补完整英文
  小节，抖音/TikTok 按「平台支持≠这台机器能连通」写，YouTube 带上 bot wall 与有界
  范围两条已知限制；Instagram 单条（`/p/`、`/reel/`、`/tv/`）与整个 `x.com` /
  `twitter.com` 标 `unsupported`，Instagram 个人主页、小红书、Dailymotion、Vimeo
  非单条路径标 `unknown`，不再把 Dailymotion 写成 supported。
- `tests/test_link_support_docs.py` 把三处口径钉在 `read_support_verdict` 上：支持表
  的每一行、Skill 的「送 / 不送」名单、prompt hook 的分组注入。任一处漂移就红。
- `integrations/skills/envoy/INSTALL.md` 里指向不存在的 `COMPATIBILITY.md` 的那句话
  改成指向 `docs/link-support-matrix.md`。
- Skill 的 `## Common Video Links` 段不再让 Instagram 单条和 X/Twitter 走
  `envoy_read`：与 hook 的 `unsupported` 分组对齐，改成用宿主原生抓取或明说被登录墙
  挡住。

### English

- A failed read now says which page it stopped on. `BrowserReadError` carries the
  observed `final_url`, `final_page_kind` and `failure_kind`, and
  `_browser_failure_details` merges them into `ReadError.details`. Landing on a sign-in
  page reports "needs login" and hands the sign-in over instead of "check your network";
  network diagnostics are only suggested when the transport really failed
  (`net::ERR_*`, a `Page.goto` timeout, a closed browser context).
- The landing-page category reads the URL only, never the body. A Xiaohongshu share short
  link lands on `https://www.xiaohongshu.com/login`, whose body also contains risk-control
  wording, so reading the body turned one sign-in redirect into a block.
  `_looks_like_login_route` looks at the host prefix and the path.
- A declared `failure_kind` wins: `_browser_failure_details` uses `setdefault`, so a call
  site that already declared `source_blocked` only gains the observed-but-undeclared
  fields and is never overwritten. `SOURCE_BLOCKED`, `NETWORK_ERROR` and
  `BUDGET_EXHAUSTED` stay in `_SESSION_CANNOT_FIX`, so no unfixable sign-in step is
  offered.
- The isolated browser finishing without readable content no longer falls through to an
  empty document: it records a `browser_error` and takes the normal failure envelope. The
  platform empty-shell branch is unchanged, so a plain empty page such as `example.com`
  still does not invent a sign-in handoff.
- `docs/link-support-matrix.md` now states the measured verdicts: a complete English
  section, Douyin/TikTok phrased as platform support rather than "this machine reaches the
  network", YouTube with its bot-wall and bounded-range caveats, Instagram items
  (`/p/`, `/reel/`, `/tv/`) and all of `x.com` / `twitter.com` as `unsupported`,
  Instagram profiles, Xiaohongshu, Dailymotion and non-video Vimeo paths as `unknown`.
  Dailymotion is no longer claimed as supported.
- `tests/test_link_support_docs.py` pins all three surfaces to `read_support_verdict`:
  every row of the support page, the Skill's send/do-not-send list, and the prompt hook's
  groups. A drift in any of them fails the build.
- The pointer to the non-existent `COMPATIBILITY.md` in
  `integrations/skills/envoy/INSTALL.md` now points at `docs/link-support-matrix.md`.
- The Skill's `## Common Video Links` section no longer sends Instagram items or
  X/Twitter links through `envoy_read`; it matches the hook's `unsupported` group and says
  to use the host's native fetch or state that the post is login-walled.

## 0.1.64 - 2026-11-30

### 中文

- 小红书个人主页不再被当成「一批视频」：`is_collection_url` 里那条
  `^/user/profile/[0-9a-zA-Z]{5,40}/?$` 已删。主页按普通单页读，笔记卡片要枚举就走
  `envoy_discover`；`/explore/<id>` 仍是单条笔记。原来那条正则把主页判成集合，读它直接
  回「这是一批视频不是一条」。
- 小红书笔记静态抓取报 `NETWORK_ERROR` 时改用隔离浏览器重试一次，不再把网络错误当结论。
  风控拒绝照旧按 `source_blocked` 报，登录墙照旧转交登录。
- `envoy_auth status` 不带 `action_id` 时列出所有待处理登录：有 pending 回 `waiting` 并附
  `action_id` 清单，没有回 `ready`，不再报「需要 action_id」。
- 购物站点接进同一套路由：闲鱼、淘宝、天猫、京东的个人主页、收藏夹、商品详情和分享
  短链都归 `platform_page`，短链照旧不预解析，由隔离浏览器跟随重定向后按落地页分类。
  分类表仍然只有 `platforms.py` 一份。
- 主页和收藏夹走 `envoy_discover`：闲鱼主页按 `userId` 归一，淘宝收藏夹只有
  `favorites.taobao.com/favorite` 一种写法，京东补了 `if not path` 才认根路径。商品
  详情不进候选列表——一条商品不是一批商品。
- 购物站点的收藏夹在未登录时返回登录转交，不是空列表：四个域名都有自己的收藏页，未
  登录一律先拦。淘宝宝贝收藏夹未登录会落到首页，那份正文不会被当成「收藏为空」。
- 风控页与「读到薄内容」分开判：闲鱼给静态抓取的永远是应用外壳，被限流时外壳只剩
  「网络不见了 / 暂时没有推荐」，JD 商品落到 `pc-frequent-pro` 403 页写「暂时无法展示」。
  这些外壳有标题也有句子，长度阈值拦不住，会被报成只读到一点正文的商品页。现在按措辞
  判 `source_blocked`，且只在这四个域名上判——同一句 `请稍后重试` 在别处是普通文案。
- 风控页不自带登录转交：`SOURCE_BLOCKED` 已在 `_SESSION_CANNOT_FIX` 里，登录清不掉限流，
  所以拒一次就不再多给一步没用的动作。
- 登录墙现在两条路都通：扫码（`envoy_auth` 返回的截图里那张码）优先，扫码不方便时
  同一个页面上的手机号 + 短信验证码也认。工具描述、`instruction`、CLI 回执和
  `docs/product/qr-signin-handoff.md` 统一按这个顺序说，不再只写扫码。
- 判「进去了」改用站点自己发的会话 cookie（只在页面看起来还是登录墙时才查）：登录成
  功后常见的那个「还要再确认一步」的过渡页，文字仍然像拦截页，光看文字会继续干等。
  cookie 比页面上的字更难伪造。
- 拿到登录态后、关闭浏览器之前，把没有过期时间的会话 cookie 补一个期限写回 profile。
  否则 cookie 随这次 context 一起消失，下一次无头读取看到的仍是匿名 profile。
- `auth_session` 的 worker 打开浏览器时持有 profile 锁（与 `auth open` 同一条锁），
  Chromium 启动参数补 `--no-proxy-server`，与其它读取腿一致：代理不能让登录页落在
  之后读取落不到的地方。第二个登录请求不再开第二个 Chromium 去抢同一个 profile 目录，
  而是快速失败并回 `profile_busy`。
- `envoy auth shot` 遇到失败态不再打印一份看似正常的回执：把 `reason` 写 stderr 并回
  退出码 2。
- 风控页不再被当成「登录成功、可以继续」：`auth verify` / `auth resume` / `auth open`
  复检时先认风控（`300012`、`IP存在风险`、`切换可靠网络`、`访问过于频繁` 这类），命中就
  回 `reason: egress_blocked`、`headless_reusable: false`，不写会话记录、`envoy auth
  verify` 也不回 0 —— 站点拒绝的是这条网络的出口，不是这一步登录，换个网络重试才有意义。
- 新增 `envoy knowledge pack <unit_id>... --target codex|claude|dsh`：从一个或多个单元
  出发，沿 `depends_on` / `composed_of` 做依赖闭包，把整组单元编成一个包——`PACK.md`
  加 `manifest.json`，每个成员各自的 `SKILL.md` 装在包的目录下。同一个包编两次字节相同，
  第二次 `written` 为空。
- 关系类型补齐 `composed_of` 和 `alternative_to`，并把「会拉进包」和「只是退路」分开
  写进代码常量：`REQUIRING_RELATIONS = ("depends_on", "composed_of")`（没它就装不成），
  `FALLBACK_RELATIONS = ("alternative_to",)`（这条路被挡住时有别的走法）。`alternative_to`
  永不进成员列表，只写进 `PACK.md` 的 `## If a Step Is Blocked`，否则每个包都会被备选
  方案撑大。
- 依赖闭包里任何一个成员编不出来，整个包就不落地：候选单元回 `needs_promotion` 并点名是
  哪个单元，locator 失效回 `evidence_unresolved`，已经存在的 `PACK.md` 不会被半成品覆盖。
  环路被切断并记进 manifest 的 `cycles`，不是死循环也不是悄悄删掉。
- `envoy_knowledge` 多一个 `pack` action，闸门顺序与 `compile` 一致：`knowledge_units`
  关着时连读都拦，开着但 `skill_distillation` 关着时 `compile` / `pack` 一起回
  `extension_disabled`。
- 公开接口这条读取腿（Stack Exchange、npm、Hacker News、Bilibili、豆瓣、掘金、少数派、
  Vimeo）失败时不再只剩一个 `None`：每行后端把自己的失败交成一份带错误码的记录，回包
  里写明是哪个后端、问的是哪个地址、这个码属于哪一类、换同一个接口重试有没有用，以及
  下一步该做什么。**「这个地址不归任何后端管」仍然是 `None`**，所以原本按 `None` 判断
  的调用方一行没改。
- 已经 `BLOCKED` 的读取会把这份记录挂到它本来就要回的那条错误上（`details` 里的
  `public_endpoint_failure`），只挂一次、只在第一条 `network_error` /
  `source_unavailable` / `empty_content` 上，且只解释「为什么这个后端什么都没给」——
  不改结果、不改错误码、不冒充「已经读到东西」。
- `envoy doctor --json` 的能力目录新增 `failures` 表：13 个 `error.code` 全在里面，每行
  给这个码的种类、能不能重试、是不是非得人动手、以及该做什么。这张表不在目录里另写一份，
  它就是把 `diagnosis` 对每个码已有的回答公开出来，所以不会和真正回包时的说法走岔。
- 目录的 `selection_policy` 多一条：读失败时按错误码分支，不解析 `message` 里的文字。
- 新增 `envoy knowledge eval --run <record>`：把一次三臂（`plain` / `material` / `bundle`）
  实验的录像打分成四支——证据、蒸馏、技能、运行时——并给出这次能不能对外说结论。
  打分时每一支都从存储里重新推导：引用要重新解析到材料和字节定位器，技能产物要拿
  `render_skill` 重新渲染到字节相同，声明成员要重新跑包闭包，运行时的 token 只认宿主
  上报的用量。录像里说自己对了，这个引擎不认。
- 「一条推论」要有两个独立评审人才算数：只有一个评审人的单元记成阻断项
  `single_reviewer:<unit_id>`，不是记 0 分；两人不一致又没留裁决记录的，记
  `unadjudicated_disagreement:<unit_id>`。没有标注时 precision 是 `null` 而不是 `0`
  ——「没人看过」和「看过了全是错的」不是一件事。
- 配对差值只有在整个置信区间都在 0 以上才算「成立」：`material − plain` 量的是材料的
  价值，`bundle − material` 量的是知识单元的价值，区间跨过 0 就回 `not supported`，
  不给一个偏向正的区间冒充结果。宿主没交用量时该对的 token 差直接被排除，不拿 Envoy
  自己的字数估算去顶替厂商计数。
- 录像里出现这个 schema 不认识的字段一律回 `invalid_record` 拒收，而不是忽略它继续打分：
  否则悄悄加一列的那次实验会显得比没加的好看。

### English

- A Xiaohongshu profile is no longer read as a set of videos: the
  `^/user/profile/[0-9a-zA-Z]{5,40}/?$` rule is gone from `is_collection_url`. A profile
  is an ordinary single-page read, its note cards are enumerated with `envoy_discover`,
  and `/explore/<id>` stays the single-note route. The old rule classified the profile as
  a collection, so reading it answered "this is a set, not one item" -- the exact answer
  the reporter got.
- A Xiaohongshu note that a static fetch reports as `NETWORK_ERROR` is retried once
  through the isolated browser instead of being concluded as a network failure. A
  risk-control refusal still reports `source_blocked`, and a login wall still hands the
  sign-in over.
- `envoy_auth status` without an `action_id` lists every pending sign-in: `waiting` with
  the `action_id` list when there is one, `ready` when there is none, instead of
  demanding an `action_id`.
- Shopping sites join the same routing table: a Xianyu, Taobao, Tmall or JD profile,
  favourites list, item page and share short link all classify as `platform_page`.
  Short links are still not pre-resolved; the isolated browser follows the redirect and
  the landing URL decides. `platforms.py` stays the only copy of the rule table.
- Profiles and favourites go through `envoy_discover`: a Xianyu profile normalizes on
  its `userId`, a Taobao favourites list has one spelling
  (`favorites.taobao.com/favorite`), and JD needed `if not path` before it recognized
  its own root. An item page never becomes a candidate list -- one item is not a set.
- A shopping favourites list that is signed out asks for the sign-in instead of
  reporting an empty list. Taobao's signed-out favourites lands on the homepage, and
  that body is not read as "no favourites".
- A risk-control page is no longer read as thin content. Xianyu only ever serves an app
  shell to a static fetch, and a throttled shell says 「网络不见了 / 暂时没有推荐」; a JD
  item lands on `pc-frequent-pro` with 「暂时无法展示」. Those shells have a title and
  sentences, so no length check stops them, and they used to be reported as an item
  page that read a little. The wording now yields `source_blocked`, and only on those
  four hosts -- the same 「请稍后重试」 is ordinary copy anywhere else.
- That refusal carries no sign-in handoff: `SOURCE_BLOCKED` is already in
  `_SESSION_CANNOT_FIX`, and a session does not lift a rate limit, so one refusal does
  not offer a step that cannot work.
- A login wall now has two ways through: scanning the code in the picture `envoy_auth`
  returns (preferred), or the phone number and SMS code the same page offers when
  scanning is not handy. Tool description, `instruction`, CLI receipt and
  `docs/product/qr-signin-handoff.md` all state them in that order instead of naming
  only the scan.
- "Signed in" is decided by the site's own session cookie, checked only while the page
  still looks like a gate: the post-login interstitial that still reads like a block no
  longer holds the action waiting on page text. A cookie the site set is harder
  evidence than its words.
- Before closing the browser, a session cookie with no expiry gets a horizon written
  back to the profile. Without it the cookie dies with that context and the next
  headless read sees an anonymous profile again.
- The `auth_session` worker holds the profile lock while the browser is open (the same
  lock `auth open` takes) and passes `--no-proxy-server`, matching every other leg so a
  proxy cannot land the sign-in page somewhere the later read will not. A second
  sign-in request fails fast with `profile_busy` instead of starting a second Chromium
  on the same directory.
- `envoy auth shot` on a failed payload no longer prints a receipt that looks healthy:
  the `reason` goes to stderr and the exit code is 2.
- A network risk-control page is no longer read as a cleared sign-in: the re-check behind
  `auth verify` / `auth resume` / `auth open` tests for it first (`300012`,
  `IP存在风险`, `切换可靠网络`, `访问过于频繁` and friends) and answers
  `reason: egress_blocked` with `headless_reusable: false`, writes no session record and
  exits non-zero. What the site refused was this network's egress, not that sign-in step,
  so another network is the only thing that changes the answer.
- `envoy knowledge pack <unit_id>... --target codex|claude|dsh` walks `depends_on` and
  `composed_of` from the units named and compiles the whole set into one pack: a `PACK.md`
  and a `manifest.json`, with each member's `SKILL.md` installed under the pack directory.
  Same units in, same bytes out; a second build writes nothing.
- The relation vocabulary gains `composed_of` and `alternative_to`, and the difference that
  matters is a pair of constants rather than a comment: `REQUIRING_RELATIONS` is
  `("depends_on", "composed_of")` — the set cannot be applied without them — while
  `FALLBACK_RELATIONS` is `("alternative_to",)`, a way round a blocked step. An alternative
  never becomes a member; it only appears under `## If a Step Is Blocked`, because a
  fallback that silently joins every pack inflates all of them.
- If any member of the closure cannot be compiled, nothing lands: a candidate returns
  `needs_promotion` naming the unit, a moved locator returns `evidence_unresolved`, and an
  existing `PACK.md` is never left half-overwritten. Loops are cut and recorded in the
  manifest's `cycles` rather than hanging or being quietly dropped.
- `envoy_knowledge` gains a `pack` action behind the same gates as `compile`: with
  `knowledge_units` off even a read is refused, and with it on but `skill_distillation`
  off both `compile` and `pack` answer `extension_disabled`.
- The public-endpoint read leg (Stack Exchange, npm, Hacker News, Bilibili, Douban,
  Juejin, SSPAI, Vimeo) no longer collapses every failure into a bare `None`: a backend
  hands back a record naming which backend was asked, which address, which error code,
  what kind of failure that code is, whether asking the same endpoint again can help, and
  what to do instead. **A URL no backend claims is still `None`**, so callers that branch
  on `None` needed no change.
- A read that is already `BLOCKED` now attaches that record to the error it was going to
  return anyway (`details.public_endpoint_failure`): once, on the first `network_error` /
  `source_unavailable` / `empty_content` only, and only to explain *why* the endpoint gave
  nothing — it does not change the result, the code, or claim material was delivered.
- `envoy doctor --json` publishes a `failures` table in the capability catalog: all 13
  `error.code` values with the kind of failure each is, whether retrying helps, whether a
  human must act, and the next step. The table is not written there by hand; it is what
  `diagnosis` already answers per code, published so it cannot disagree with the response
  a host actually receives.
- The catalog's `selection_policy` gains one line: on a failed read, branch on the error
  code instead of parsing `message` text.
- New `envoy knowledge eval --run <record>` scores one recorded three-arm run
  (`plain` / `material` / `bundle`) across four branches — evidence, distillation, skill,
  runtime — and says whether any claim can be made from it. Every branch re-derives its
  numbers from the store at scoring time: citations are re-resolved to a material and a
  byte locator, a skill artifact is re-rendered through `render_skill` and compared byte
  for byte, declared pack membership is recomputed from the closure, and tokens are only
  what the host reported. A run that says it was right is not evidence that it was.
- A distilled unit needs two independent reviewers to count: one reviewer records a
  blocker, `single_reviewer:<unit_id>`, rather than a score of zero, and two reviewers
  who disagree with no adjudication on file record
  `unadjudicated_disagreement:<unit_id>`. With no labels, precision is `null`, never
  `0` — nobody looked and everybody was wrong are different facts.
- A paired delta counts as supported only when the whole interval sits above zero:
  `material − plain` isolates what the material was worth and `bundle − material` what
  the knowledge units were worth, an interval that straddles zero answers
  `not supported`, and a merely positive-leaning interval is not a result. When the host
  reported no usage for a pair, that pair's token delta is dropped instead of being
  filled in with Envoy's own character estimate.
- A record carrying a field this schema does not know is refused with `invalid_record`
  instead of being scored with the field ignored, because a run that quietly adds a
  column would otherwise look better than one that does not.

## 0.1.63 - 2026-11-21

### 中文

- 新增 `envoy knowledge compile <unit_id> --target codex|claude|dsh`：把一个已 `promote`
  的知识单元渲染成目标运行时能直接加载的 `SKILL.md`，外加一份 `manifest.json`，装到
  `.codex/skills/`、`.claude/skills/` 或 `.dsh/skills/` 下。三个运行时的 frontmatter
  实测只认 `name` 和 `description`，其余可选，所以只写这两个（DSH 多带一条 `metadata`
  写死单元身份），一份文件在两边都能读。
- 编译是一个本地确定性步骤，不调模型、不改单元、不写回 `content_hash`：同一个单元编两
  次，字节完全相同，第二次 `written` 是空列表。产物写在单元库旁边的 `skills/`，不写进
  `knowledge-units/`——派生物和事实分开。
- 只有 `promoted` 的单元能编译。候选单元回 `needs_promotion`，已归档回 `unit_archived`，
  验证后 locator 被改动过回 `evidence_unresolved` 并列出问题，验证指纹对不上回
  `verification_stale`——一份会被当成指令读的文件，引用错了比没有更糟。
- 每个 skill 都带 `## When to Use This Skill`（来自 `trigger`）、`## Inputs` 和
  `## Evidence`：证据一节逐条写出 `material_id`、`evidence_id`、locator 和 material
  的 revision，manifest 同时钉住单元 version、`content_hash` 与 `verified_against`。
  换句话说，skill 说得出自己是从哪一版材料里长出来的。
- 三个目标各一份 golden 文件测试（`tests/fixtures/skills/{codex,claude,dsh}/`），加上
  同名同字节、只写变化、候选/归档/证据失效/未知目标/目录冲突各一条拒绝对照，共 18 条。
- MCP 的 `envoy_knowledge` 加了 `compile`（`target` / `force`），开关是
  `skill_distillation`，与 `knowledge_units` 互相独立：能读能写单元不等于能出 skill。
- 修 `tests/test_repo_consistency.py` 的 Markdown 链接发现范围：原先在工作区里 `rglob`
  所有 `.md`，于是本地虚拟环境、被忽略的 `tmp/`、解出来的包各自的 README 都被当成仓库
  文档，链接一坏就挂在这台机器上（且只能靠删本地文件“修好”）。改成只查 `git ls-files`
  收录的 Markdown——进不了仓库的文件，本来也不该由仓库的测试负责。

### English

- New `envoy knowledge compile <unit_id> --target codex|claude|dsh`: render a promoted
  knowledge unit into a `SKILL.md` the target runtime loads directly, plus a
  `manifest.json`, installed under `.codex/skills/`, `.claude/skills/` or
  `.dsh/skills/`. Measured against all three runtimes, their skills need only `name`
  and `description`; everything else is optional, so only those two are written (DSH
  gets a `metadata` block pinning the unit identity), and one file reads in either place.
- Compilation is a local, deterministic step: no model call, no unit mutation, no
  `content_hash` write-back. Compile the same unit twice and the bytes are identical,
  with the second run reporting an empty `written` list. Artifacts land in `skills/`
  beside the unit store, never inside `knowledge-units/` — a derived thing and a fact
  are stored separately.
- Only a `promoted` unit compiles. A candidate answers `needs_promotion`, an archived
  unit `unit_archived`, a locator edited after verification `evidence_unresolved` with
  the problems listed, and a moved verification fingerprint `verification_stale` — a
  file that will be read as an instruction is worse than missing when its citation is
  broken.
- Every skill carries `## When to Use This Skill` (from `trigger`), `## Inputs`, and
  `## Evidence`: that section names each `material_id`, `evidence_id`, locator and the
  material revision, while the manifest pins the unit version, `content_hash` and
  `verified_against`. A skill can therefore say which revision of which material it
  grew out of.
- One golden file per target (`tests/fixtures/skills/{codex,claude,dsh}/`), plus
  same-bytes-on-recompile, write-only-changes, and one refusal case each for candidate,
  archived, stale evidence, unknown target and directory conflict: 18 tests.
- MCP `envoy_knowledge` gained `compile` (`target` / `force`), gated on
  `skill_distillation` independently of `knowledge_units`: being able to read and write
  units does not mean being able to emit a skill.
- Fixed the Markdown link discovery in `tests/test_repo_consistency.py`: it walked every
  `.md` in the working tree, so a local virtualenv, an ignored `tmp/` scratch directory
  and an extracted package each had their own README checked as repository docs, and a
  broken link there failed on this machine only (fixable only by deleting local files).
  Discovery now uses `git ls-files`: a file git does not carry is not the repository's
  test's business.

## 0.1.62 - 2026-11-21

### 中文

- 知识单元多两个字段：`trigger` 说清这条能力什么时候该用，`inputs` 说清用它之前得先
  拿到什么，schema 升到 `envoy.knowledge-unit/3`（`/3` 仍读 `/2`，`/2` 仍读 `/1`）。
  没有这两个字段的旧记录按「没有触发条件、不需要输入」读入，内容哈希不变，下一次写入
  也不会因此改指纹。`promote` 现在要求 `trigger`：一个没法被路由到任务上的单元，
  无论多真都不算可用。
- 新增 MCP 工具 `envoy_knowledge`（`--toolset full` 加 `knowledge_units` 开关）：宿主
  Agent 提交单元正文与 `source_refs`，Envoy 存成候选，`verify` 时逐个重新解析
  `material_id`、`evidence_id` 与 locator，解析不了就回 `evidence_unresolved` 并列出
  第几条出了问题。全程不调模型——模型提议，证据裁决。`list`/`show` 不需要开任何开关。
- `envoy doctor` 的能力目录开始广告这个工具（12 项能力），新增输出
  `evidence_checked_knowledge_units`。
- 两份知识单元 schema 补上 `content_hash`（代码自 v1 就在写，schema 一直没声明），并
  加了一条测试钉住「schema 必须描述代码真正写下去的那条记录」。同一条测试还拿
  `unit_id` 和 `content_hash` 的 pattern 去匹配代码刚写出来的值——先前补的 pattern 写
  成 64 位，而哈希实取 16 位，两份 schema 于是会拒掉每一条合法记录。
- 新增 `docs/architecture/capability-bundle-review.md`：对 Capability Bundle 方向的
  审查，说清哪些是仓库里已经有的、哪些是真新增、哪些应当推迟，以及模型该站在哪一层。

### English

- A knowledge unit now carries `trigger` (the sentence a task is matched against) and
  `inputs` (what must be in hand before it can be used), and the schema moves to
  `envoy.knowledge-unit/3` (`/3` still reads `/2`, `/2` still reads `/1`). Records
  written before those fields existed read as "no trigger, no inputs", keep their
  content hash, and are not re-stamped by the next write. `promote` now requires a
  `trigger`: a unit that cannot be routed to a task is not usable, however true it is.
- New MCP tool `envoy_knowledge` (`--toolset full` plus the `knowledge_units` flag):
  the host agent submits a unit body with its `source_refs`, Envoy stores it as a
  candidate, and `verify` re-resolves every `material_id`, `evidence_id` and locator,
  answering `evidence_unresolved` with the index of the ref that failed. No model is
  called — the model proposes, evidence disposes. `list`/`show` need no flag.
- `envoy doctor` now advertises that tool in its capability catalog (12 operations) and
  lists `evidence_checked_knowledge_units` among its outputs.
- Both knowledge-unit schemas now declare `content_hash` (the code has written it since
  v1), and a test holds the schemas to the record the code actually writes. That test
  also matches the `unit_id` and `content_hash` patterns against the bytes the writer
  just emitted: the pattern added here said 64 hex characters while the digest is cut
  to 16, so both schemas would have rejected every valid record.
- New `docs/architecture/capability-bundle-review.md`: a review of the Capability
  Bundle direction — what already exists in this repository, what is genuinely new,
  what should be deferred, and where the model belongs.

## 0.1.61 - 2026-11-19

### 中文

- 仓库首页原先要用三行才说完这是什么，读者翻到第四段才知道一个链接能出什么。现在
  第一屏就说同一件事的三种说法：蒸馏一切链接 / 把链接分享给你的 AI / 一个链接，蒸馏
  出你要的全部产物，紧跟产物清单（摘要、Markdown、Wiki、知识库，或者干脆不写、直接
  让 AI 拿材料作答），以及视频为什么这样读（时序 + 关键帧 + ASR 转写，材料定到
  `[mm:ss]`，不是标题、推荐流和弹幕）。安装命令降到自己的小节，不再占第一屏。
- 评测结论提到首屏引用块，并当场写明口径：22% → 92% 数的是「正常结束且没有自报读不
  到」的疑似完成，不是人工判对错，链接指向评测小节的原始记录。这行数字以前只在页面
  最底部的「评测」小节里，容易被读成准确率。
- 插件管理器的卡片文案、`package.json` 描述与插件 README 开头换成同一句话：一个链接
  进来能拿什么出去、视频怎么读，数字只留「正常读完 22% → 92%、跑到超时 68% → 0%」与
  「123 条真实链接 80% 能当素材」，并注明这组 A/B 是探索性的、未做人工正确性复核。

- MCP 桥只在工具内部把异常收成错误，请求层抛出来的异常从没有答案：宿主拿到
  的是 `-32603`，或者更糟，一个已经关掉的管道。读以调用方自己发来的 request id
  为键，同一个 id 重跑不会重复副作用，所以现在先静默重试一次，两次都失败才回
  `-32603`，并说清「已经用同一个 id 重试过、再发一次可再试一次」，以及登录态
  页面该交给 `envoy_auth`。这是 Envoy 自己能做的那一半；管道是宿主关的。
- 平台页对匿名请求只回一个空壳（没有正文、没有图片、没有视频）时，以前只报
  「没有可读的 HTML 正文」。小红书这类站是脚本渲染、只对已登录会话出正文，所以
  现在会说明这是空壳并带上 `needs_user_action` 与 `authenticate` 的 need：宿主
  直接 `envoy_auth action open` 让用户登一次，同一个链接就能正常读。普通空页面
  的文案不变，不会凭空要求登录。
- 拒绝类结果在 MCP 的文本里只剩理由。图文笔记的图片、封面即使已经被读取器拿
  到手，`blocked` 也会把它们全部丢掉，于是「读到了一半」和「彻底失败」长得一
  样。现在先渲染已经拿到的材料和 resource id，再给拒绝理由与可执行动作。
  `PublicPageError` 里带的 `needs_user_action`、`needs`、`coverage` 也提升到
  payload 顶层，不再只藏在 error 记录里。
- 图片源同时满足「宿主不能看图」和「本地 OCR 没出字」时，错误里带上安装 OCR 的
  那一条命令（`pip install 'envoy-cli[ocr]'`，或 `[ocr-vision]` / `[ocr-rapid]`
  扩展）并标注要先问用户，因为那是一次下载。两条路都断的时候，这是人唯一还能
  做的下一步。
- `envoy auth import` 一直照旧写入 cookie，但读取只在开启 credential handoff 时
  才会用它。命令现在会明说这一点并指向 `envoy auth handoff on`，免得用户以为
  导入完成了却发现读还是进不去。

- 有八处文档链接写的是某个人机器上的绝对路径（`$HOME/Desktop/2026/Envoy/...`），
  只有在那个 checkout 上才点得开，GitHub 上全是死链。现在改用仓库相对路径，并
  加了一条守则：所有 `*.md` 里的正文链接必须是相对的、而且真的存在（代码块里的
  方括号不算，网络链接与锚点跳过）。

- `scripts/acceptance/route_eval.py` 终于进了 CI（`ci.yml` 里
  `export_link_verdicts.py --check` 之后）。它退出码就是判据，不包 `|| true`、
  也不接管道，语料和规则走散直接红。测试钉住这一行存在，免得步骤被删掉后仍然
  全绿。

- 中文里链接后面没有空格，`参考https://x/a的内容` 到 hook 手里是一整个 token，
  以前 `的内容` 会被当成路径读走。真正的 URL 从浏览器复制出来是百分号编码的，
  所以第一个中日韩字符就是链接的结尾，现在在 `_strip_url` 里据此截断。这不是
  排版问题：带着中文尾巴的 URL 指向不存在的主机和路径，路由会认错主机别名、
  认不出代码托管路径，或者去读一个 404，再把「读不到」报给用户。全角引号
  （`”`、`’`）也加进了要去掉的尾部字符。
- Skill 补齐了四节：`## Mission`、`## When to call it`、`## Input requirements`、
  `## Output structure`。原来只有「怎么调」和「不该调」，缺了「为什么存在」和
  「需要什么输入、交什么交付物」，宿主模型判断要不要发这一次调用时没有依据。
- `benchmarks/agent_product_eval.py` 新增 `--routing-only`：路由决策是这个实验
  里唯一不需要基线就能打分的一层，因为 hook 只看 prompt 就能得出决定。给一份
  JSONL prompt 语料（每行 `prompt`，可选 `prompt_id` 与 `expect`），输出
  `envoy.routing-only/1`：每条 prompt 抽到的 `urls`、`opted_out`、实际路由，以及
  与期望是否一致，另加 `checked` / `matched` / `mismatches` 汇总。有任一期望对
  不上就返回非零，可以直接当路由改动的闸门。没有 `expect` 的 prompt 照样测量和
  上报，只是不参与判定。
- `scripts/acceptance/route_eval.py` 之前没有任何测试在跑。它现在是唯一一处拿
  产品真实规则去核对路由语料的地方，两件事会悄悄坏掉而没人发现：语料和规则
  走散，文档里的语料不再描述 hook 的实际行为；`## Decide before you call` 被
  改名或改形，脚本解析的那张表连同它的路由提示一起消失。现在两者都断言了，
  另外还钉住「规则必须来自产品代码而不是本地兜底」和「`--live` 仍然只是个
  返回 2 的空壳」。
- 一次失败以前只有 `ErrorCode`，而那个枚举回答的是「Envoy 内部哪一步坏了」，
  不是「接下来该做什么」。限流页和登录墙都落到 `challenge_required`，但只有后
  者靠登录能解开，于是拿到限流页的宿主会去做一次没用的登录，再拿到同样的拒绝。
  现在每种失败归一个 kind（`login_required`、`source_blocked`、`dynamic_content`、
  `capability_missing`、`transport_closed`、`budget_exhausted`、
  `material_expired`、`source_unavailable`、`network_error`、`empty_document`、
  `unknown`），带 `summary`、`next_step`、`retryable`、`needs_user_action`，
  在 MCP 文本、MCP 结构化 payload、CLI 的 stdout 三处是同一份判断。kind 能否决
  code 隐含的登录交接，所以边缘限流页面不再被推去登录，而是「换出口或晚点再来」。
  请求层抛异常时 `-32603` 的 `error.data` 也带上 `transport_closed` 与
  `retry_with_same_id`，宿主不必从错误码猜这次是谁的问题。
- 浏览器接管的动作（走哪条登录路、打开命令、回来验证的 action id、恢复读取的
  resume token）只挂在 `errors[0].details` 下面，而同一份拒绝从工具里抛出来时
  却提升到了 payload 顶层。同一个失败，宿主能不能找到唯一可做的那一步，取决
  于它是哪条代码路径产生的。现在两条路径同一处、同一个 key，读结构化结果的
  宿主不必知道 `details` 这个内部位置。
- 读一个只对已登录会话出正文的平台页时，人拿到的是一句「只有登录才看得到」，却
  没有那张页面长什么样的图。遇到验证码、App 内打开、页面真的坏了，光看文字分不
  出来。现在 `include_visual` 的读取会顺带截一张渲染后的页面，作为 resource 交
  回（`transform.derived = page_screenshot`、`image/png`、带 sha256 与过期时间），
  MCP 文本里也带着一行指向这张图的图片语法（alt 文案是「页面截图」），纯文本
  宿主也能让人看到。截图只算
  `screenshot` 这一种覆盖，不计入 `images`，免得用一张页面图把真正缺的图片说成
  已经交付。被拒绝的结果同样带这张图 —— 那正是人要看着决定要不要登录的时刻。
  普通文本读取不截图：那会让一个可能已登录的页面在磁盘上留下照片。
- 截图存在本地材料根下（`browser-screenshots/`），文件名带站点名，七天过期并
  在下次写入时清理。截不到图不是失败：拍照抛异常只写一条空路径，读取照常返回。

### English

- The front page took three lines to say what this is, and a reader reached the
  fourth paragraph before learning what one link produces. The first screen now
  says it three ways -- distill any link, share a link with your AI, one link and
  every artifact you wanted out of it -- then lists the artifacts (a summary,
  Markdown, a wiki, a knowledge base, or nothing written at all with the material
  handed over to answer from) and says why video is worth reading this way (its own
  timeline, ordered segments with keyframes and ASR transcripts locatable to
  `[mm:ss]`, not the title, the recommendation rail and the danmaku). The install
  commands moved down to their own section instead of occupying the first screen.
- The evaluation result moved into a quoted line near the top, with its method
  stated where the number is: 22% -> 92% counts turns that ended normally without
  reporting an unreadable source, is suspected rather than human-graded, and links
  to the raw records in the evaluation section. The number used to live only at the
  bottom of the page, where it read like an accuracy rate.
- The DSH card in the Plugin Manager, the `package.json` description and the
  opening of the bundle README now say the same sentence: what comes out of one
  link, how video is read, and only two numbers -- 22% -> 92% finishing normally and
  68% -> 0% timing out, plus 80% of 123 live links usable as material -- with the
  A/B marked exploratory and not human-reviewed.

- The MCP bridge only turned exceptions inside a tool into an error; one raised at
  the request layer produced no answer at all, so the host saw `-32603` or a pipe
  that had already closed. A read is keyed by the request id the caller sent, so
  running it again cannot duplicate a side effect: the first failure is now
  retried once silently, and only a second failure returns `-32603` -- saying
  that the same id was already retried, that sending it once more buys another
  attempt, and that a page behind a sign-in belongs to `envoy_auth`. That is the
  half Envoy can do; the pipe is closed by the host.
- When a platform page answers an anonymous request with a bare shell -- no text,
  no images, no video -- the report used only to say "no readable HTML text".
  Sites like Xiaohongshu render with a script and serve the body only to a
  signed-in session, so the error now says it is an empty shell and carries
  `needs_user_action` plus an `authenticate` need: the host calls
  `envoy_auth action open`, the user signs in once, and the same link reads.
  A plain empty page keeps its old wording and is not asked for a login.
- Refusals reached the host as a reason and nothing else. An image note whose
  images and cover had already been captured lost all of them because the result
  was `blocked`, which made a half-successful read indistinguishable from a
  total failure. The captured material and its resource ids are now rendered
  first, followed by the reason and the action that resolves it. The
  `needs_user_action`, `needs` and `coverage` a `PublicPageError` carries are
  hoisted onto the payload instead of staying buried in the error record.
- An image source that meets both "the host cannot look at it" and "local OCR
  found no text" now names the one command that fixes it
  (`pip install 'envoy-cli[ocr]'`, or the `[ocr-vision]` / `[ocr-rapid]`
  extras) and marks that the user should be asked first, since it is a download.
  With both routes closed, that is the only step a person can still take.
- `envoy auth import` has always stored the cookies, but a read only uses them
  when credential handoff is on. The command now says so and points at
  `envoy auth handoff on`, instead of leaving an import that appears to do
  nothing.

- Eight documentation links carried an absolute path from one machine's
  checkout (`$HOME/Desktop/2026/Envoy/...`), so they only opened for the author
  and were dead on GitHub. They are repository-relative now, and a guard keeps
  it that way: every prose link in a `*.md` must be relative and must resolve
  (fenced code blocks, URLs and anchors excluded).

- `scripts/acceptance/route_eval.py` now runs in CI, right after
  `export_link_verdicts.py --check`. Its exit code is the verdict: no `|| true`
  and no pipe, so corpus drift turns the build red. A test pins the step, so
  deleting it cannot leave the suite green.

- A Chinese sentence runs straight into a link, so `参考https://x/a的内容` reaches the
  hook as a single token and the trailing `的内容` was read as part of the path. A
  link copied out of a browser is percent-encoded, so the first CJK character ends
  it; `_strip_url` now truncates there. This was a real routing defect, not
  cosmetics: a URL carrying CJK points at a host and path that do not exist, so the
  hook misrecognises the host alias, misses a code-host path, or reads a 404 and
  reports a source it never read. Closing full-width quotes (`”`, `’`) joined the
  stripped tail characters.
- The skill gained four sections: `## Mission`, `## When to call it`,
  `## Input requirements` and `## Output structure`. It described how to call and
  when not to, but not why the capability exists, what input earns a good call, or
  what a call is supposed to hand back.
- `benchmarks/agent_product_eval.py` gained `--routing-only`. Routing is the one
  layer of the experiment that needs no measured baseline, because the hook derives
  the decision from the prompt alone. Point it at a JSONL prompt corpus (one
  `prompt` per line, optional `prompt_id` and `expect`) and it emits
  `envoy.routing-only/1`: the `urls` extracted for each prompt, `opted_out`, the
  resulting route, whether that matches the expectation, and `checked` /
  `matched` / `mismatches` totals. Any disagreeing expectation exits nonzero, so it
  can gate a routing change. A prompt with no `expect` is measured and reported but
  cannot pass or fail.
- `scripts/acceptance/route_eval.py` had no test driving it. It is the only place
  that checks the routing corpus against the rules the product actually ships, and
  two failures would go unnoticed: the corpus drifting from the rules, so the
  documented links stop describing what the hook does; and `## Decide before you
  call` being renamed or reshaped, so the table the script parses disappears along
  with its route hints. Both are now asserted, together with "the rules come from
  the product code, not the labelled fallback" and "`--live` is still a stub that
  returns 2".
- A failure used to arrive as an `ErrorCode` alone, and that enum answers "which
  step inside Envoy broke", not "what do I do next". A rate-limit page and a
  sign-in wall both landed on `challenge_required`, but only the second yields to
  a session, so a host holding a rate limit was sent to sign in once and got the
  same refusal back. Every failure now resolves to a kind (`login_required`,
  `source_blocked`, `dynamic_content`, `capability_missing`, `transport_closed`,
  `budget_exhausted`, `material_expired`, `source_unavailable`, `network_error`,
  `empty_document`, `unknown`) carrying `summary`, `next_step`, `retryable` and
  `needs_user_action`, and it is the same judgement in the MCP text, the MCP
  structured payload and CLI stdout. The kind can veto the sign-in handoff its
  code implies, so a rate-limited read is told to change network exit or come back
  later instead of being sent to log in. When the request layer itself raises,
  `-32603` now carries `transport_closed` and `retry_with_same_id` in `error.data`,
  so the host no longer has to guess whose problem it was.
- The browser takeover -- which sign-in route applies, the command that opens it,
  the action id that verifies it, the resume token that continues the read -- sat
  under `errors[0].details`, while the same refusal raised out of a tool hoisted
  it onto the payload. Whether the host could find the one actionable thing in
  the result depended on which code path produced it. Both paths now put it in
  the same place, so a host reading `structuredContent` no longer needs to know
  that internal path.
- Reading a platform page that only renders its body for a signed-in session used
  to hand the human one line saying a sign-in is needed, and no picture of what
  the page actually shows. A captcha, an "open in the app" notice and a page that
  is simply broken read the same as text. A read made with `include_visual` now
  also captures the rendered page and returns it as a resource
  (`transform.derived = page_screenshot`, `image/png`, with sha256 and an expiry),
  and the MCP text carries a markdown image line pointing at it (alt text 页面截图),
  so a text-only host can show it too. The capture counts as its own `screenshot` coverage item and never as an
  `images` one, so a picture of the page cannot pass for the images that were
  missing. A refusal carries the picture as well -- that is exactly the moment a
  human has to look at the page before deciding whether to sign in. A plain text
  read takes no picture: that would leave a photograph of a possibly signed-in
  page on disk.
- Captures live under the local material root (`browser-screenshots/`), are named
  after the site, expire after seven days and are swept on the next write. A
  capture that fails is not a failed read: an exception from the screenshot call
  only leaves an empty path.

## 0.1.60 - 2026-11-17

### 中文

- Skill 现在先讲清「该不该叫」，再讲「叫哪个工具」：`## Decide before you call`
  里补了一段 ✅/❌ 边界。✅ 是值得发的六种情况（视频音频的转写、时间轴与画面帧；
  PDF、DOCX、PPTX、XLSX、EPUB 这类文档；要滚动、要 cookie、要登录，或者拿回来
  是个空壳的页面；普通抓取被截断、跑题、或缺了正文里的表格图表附件代码块；
  手上没有 `gh`、`git` 时的 GitHub 仓库 / 目录 / 文件 / commit / PR / issue；
  这一轮之后还要能展开、搜索、回放的读取）；❌ 是不该发的六种情况（材料已经在本
  轮上下文里、链接只用来改一下、一句普通抓取就能读完的短静态页、正文已经完整且
  结束在你要的那一节、手上有 `gh` 或 `git` 的代码托管页、localhost 与私有地址）。
- 新增 `test-prompts.json`：19 个用例分「应调用 / 诱饵 / 边界模糊」三类，诱饵里有
  四个必须交给兄弟能力的（`envoy_expand`、`envoy_search`、宿主的 `git`、普通抓
  取），并且每个用例的 `routing` 字段都对 `inspect_prompt` 断言过，文件不会和
  代码走散若干版本后才发现对不上。
- GitHub 页面不再被当成代码托管的 diff 页丢掉。GitHub API 路径能直接读文件按行
  范围、目录树、commit 的 diff 与统计，以及 PR 和 issue 的正文加评论，本来就不
  需要浏览器；旧的无条件过滤与 Skill 自己写的表格互相矛盾。GitLab、Bitbucket、
  Codeberg 的 diff 页仍然交给 `git`，因为拿回来的还是渲染后的标题。判断不看
  `shutil.which("gh")`——路由不能取决于某台机器上装了什么。
- `test-prompts.json` 跟着两个生成器一起分发：宿主 skill 包里三份副本（Claude
  Code、Codex、canonical）保持逐字节一致，DSH bundle 里的那份会被加上
  `mcp__envoy__` 前缀并重新解析一遍 JSON，确认前缀没把文件写坏。

### English

- The skill now settles whether to call at all before it says which tool: a ✅/❌
  boundary in `## Decide before you call`. ✅ is the six cases that earn a call
  (a video or audio transcript, timeline, or frame; a PDF, DOCX, PPTX, XLSX or
  EPUB; a page that needs scrolling, cookies or a login, or comes back as an
  empty shell; a plain fetch that was truncated, went off topic, or is missing
  the table, figure, attachment or code block the request points at; a GitHub
  repo, tree, blob, commit, pull or issue with no `gh` or `git` at hand; a read
  that must be expandable, searchable or replayable after this turn). ❌ is the
  six that do not (material already in this turn's context, a link only edited,
  a short static page one plain fetch answers, a body already complete and
  ending where the requested section ends, a code-host page with `gh` or `git`
  at hand, and localhost or a private address).
- New `test-prompts.json`: 19 cases in should-call, decoy and ambiguous classes.
  Four decoys must reach a sibling instead — `envoy_expand`, `envoy_search`, the
  host's `git`, and a plain fetch — and every case's `routing` field is asserted
  against `inspect_prompt`, so the file cannot drift from the code unnoticed.
- GitHub pages are no longer dropped as code-host diff pages. The GitHub API path
  reads a file by line range, a tree, a commit's diff and stats, and a PR or
  issue body with its comments, with no browser at all, so the old unconditional
  filter contradicted the skill's own table. GitLab, Bitbucket and Codeberg diff
  pages still go to `git`, because what comes back is still a rendered title.
  The decision is not gated on `shutil.which("gh")`: routing must not depend on
  what happens to be installed on one machine.
- `test-prompts.json` ships through both generators: the three host skill copies
  (Claude Code, Codex, canonical) stay byte-identical, and the copy inside the
  DSH bundle gets the `mcp__envoy__` prefix and is re-parsed as JSON to prove the
  prefixing did not corrupt it.

## 0.1.59 - 2026-11-16

### 中文

- `relate` 的两个端点都要闸门：命令新增 `--if-target-version`，与 `--if-version`
  一起决定这次写入。任一端在你读过之后动过，整条关系都不写，两端记录的
  `from_version` 因此不会各说各话。
- 同一条关系换个方向再写一次，现在认作同一条关系：判重按「无向对」比对两端，
  返回 `relation_exists`，不再追加第二行；同一对单元换成另一种关系类型仍是另一
  个事实，允许写入。
- 归档不是可以顺手绕过的小旗子：`update`、`rollback`、`verify`、`promote` 和再
  次 `archive` 一律以 `unit_archived` 拒绝对已归档单元动手，而不是在它上面悄悄
  升一个版本把撤回的说法放回场上。新增 `envoy knowledge reopen` 作为唯一出口，
  它把单元放回 `candidate` 且不升版本（正文没变），并清空验证结果——被撤回过的
  说法要重新挣得 `verified`。未归档的单元 `reopen` 返回 `not_archived`。
- 关系的两半要么都写要么都不写：第二端写入失败时把第一端补回原样；连补回都失
  败才报 `relation_half_written` 并指明两端都要检查，不再留半条关系。
- 所有 knowledge 写命令都接受 `--json`（`promote`、`archive`、`reopen`、
  `update`、`rollback`、`relate` 补齐），脚本不必再从人类可读输出里抠结果。

### English

- Both ends of `relate` are gated: the command gains `--if-target-version`, which
  together with `--if-version` decides the write. If either unit moved since it was
  read, the whole relation is refused, so the two ends cannot record different
  `from_version`s for one fact.
- The same relation written the other way round is now the same relation: the
  duplicate check compares the pair without direction and answers
  `relation_exists` instead of appending a second row. A different relation type
  between the same pair is still a different fact, and is allowed.
- Archival is not a flag to write around: `update`, `rollback`, `verify`, `promote`
  and a second `archive` all refuse an archived unit with `unit_archived`, instead of
  quietly bumping its version and putting a withdrawn claim back in play. The new
  `envoy knowledge reopen` is the one way out — it returns the unit to `candidate`
  without bumping `version` (the body did not change) and clears verification, so a
  withdrawn claim has to earn `verified` again. Reopening a unit that is not
  archived answers `not_archived`.
- A relation is written on both ends or on neither: if the mirror cannot be written,
  the asserted end is put back; only when that also fails does it report
  `relation_half_written`, naming both units to check.
- Every knowledge write command accepts `--json` (`promote`, `archive`, `reopen`,
  `update`, `rollback` and `relate` now join the rest), so scripts no longer have to
  scrape the human-readable output.

## 0.1.58 - 2026-11-16

### 中文

- Windows 上 CLI 起不来（`ModuleNotFoundError: No module named 'fcntl'`）已修复：
  批处理队列的锁改成按平台选择，POSIX 用 `flock`、Windows 用 `msvcrt`，模块级不再
  导入平台库。0.1.57 的 wheel 里 `envoy --version` 能打、`envoy --help` 和
  `envoy mcp` 直接退出，就是这一条；这个版本换了正确的锁，Windows 上整条 CLI 与
  MCP server 恢复（`serverInfo` 报 `envoy`，5 个工具）。
- 写入给回读与散列的字节固定为构建时的字节：证据包把内存文本的 sha256 写进
  manifest 再读回磁盘校验，Windows 文本模式会把 `\n` 改成 `\r\n`，于是刚导出的
  包通不过自己的 manifest、转换器也随之拒收。所有会被回读或参与散列的写入改为
  `newline=""`。
- 媒体 worker 崩溃时的 stderr 改为按路径交接：Windows 上 `open` 打开的文件不能
  被子进程继承 `fd 2`，父进程改为把临时文件路径经环境变量交给子进程、由子进程
  自己重开，结束时清理；POSIX 仍走 `fd 2`。
- Evidence Pack 升到 v2：`manifest.files` 从六项扩到八项并新增 `inventory`（除
  `manifest.json` 外每个文件记 sha256 与大小，文件凭空出现或消失都算损坏）；
  `pack_id` 明确排除 `pack_id` 与 `inventory`，避免两条互相定义成环；证据索引与
  文档块增加 `origin`/`extractor`/`extractor_version`，`source` 表示原文自带、
  `asr`/`ocr`/`vision` 表示模型产出、`derived` 表示读取器计算得出，材料没记版本
  时留 null 不猜。`verify` 重写为依次算包、证据文件、清单项，并报出清单之外的多
  余文件；路径为空、绝对或带 `..` 的清单项直接拒绝。v1 包仍可读、可校验、可转
  Cangjie。新增 `docs/architecture/evidence-pack-v2.md` 与五份 v2 schema。
- 同一来源的并发读取只取一次：读路径按「来源 + 会话/请求」加锁，第二个调用者等
  候后直接拿到已完成的材料，而不是把同一来源再取一遍。等候开始的时刻界定可交接
  的范围——读取在别人等候之前就已结束，则必须重取，看到的是来源当前的样子。
  media 已有的跨进程锁复用到读路径，状态目录不可写时退回不串行读；operations 账
  本新增共享窗口，只对「已在等候」的调用者生效，同一来源的过期记录不再抛冲突而
  是重新执行；调用者自带的 `idempotency_key` 仍是普通幂等重放。
- `source_revision` 改为描述材料内容而非地址：同一份材料换一个带签名或追踪参数
  的地址不再被当成另一份；同一个地址明天配送出不同内容，也不再被当成同一份。新
  增 `_content_revision` 对材料本身取 sha256，`_url_basis_revision` 只用于
  `NEEDS_HOST` 这类手里没有材料字节、只剩地址可依据的路径并以 `url-basis:` 前缀
  保证不会被误读成内容摘要；`_evidence_revision_kind` 报 `url_digest`，旧租约里
  直接哈希裸 URL 的修订在过期前仍照旧可读。
- 知识单元写入串行化并加版本闸门：写入命令按 `os.name` 分支加锁（`flock` /
  `msvcrt`，模块级不导入平台库），新增 `--if-version` 比对，版本不符返回
  `version_conflict` 而不是静默覆盖；`/2` 记录带 `content_hash`，`/1` 记录仍可读、
  按需算哈希且不在读路径写盘；关系改成两端各一条带 `relation_id` 与 `content_hash`
  的记录，旧的 inline 关系标 `legacy` 仍可读；验证增加 `verification_stale`。
- 知识单元快照与记录对齐：每次变更都写当前版本快照，快照只在它的版本仍是当前版
  本时重写，一旦有更新的版本就冻结；内容没变的写入不落盘（`_write_if_changed`），
  读一次不带的单元也不会被顺手改写（字节与修改时间都不变）。
- 批处理每次尝试都落审计：item 记录 `batch_id` / `item_id` / `attempt_id` /
  `material_id` / `status` / `started_at` / `finished_at` / `work_seconds` /
  `error_code`，`attempts_log` 每次尝试一条、上限 10 条；老状态文件按
  `setdefault` 补齐，不覆盖已有值。
- 缓存状态与清理共用一次遍历：`cache status` 与 `cache prune` 由同一份 plan 得出
  数字，dry-run 与真删不再可能各算各的；保留项给出未过期 / 被锁 / 读取失败三个
  原因；`--json` 只增键不改旧键。

### English

- The CLI no longer dies on Windows (`ModuleNotFoundError: No module named 'fcntl'`):
  the batch queue lock is chosen per platform, `flock` on POSIX and `msvcrt` on
  Windows, and no platform module is imported at module scope. In the 0.1.57 wheel
  `envoy --version` printed but `envoy --help` and `envoy mcp` exited immediately;
  this release restores the whole CLI and the MCP server on Windows
  (`serverInfo` reports `envoy`, 5 tools).
- Bytes that get read back or hashed are now written exactly as built: an evidence
  pack writes the sha256 of the in-memory text into its manifest and verifies the
  bytes on disk, and Windows text mode rewrote `\n` to `\r\n`, so a freshly
  exported pack failed its own manifest and the converter refused it. Every write
  that is read back or hashed now uses `newline=""`.
- A crashed media worker hands its stderr over by path: on Windows a file opened by
  the parent cannot be inherited by the child as `fd 2`, so the parent passes the
  temporary file path through the environment and the child reopens it, cleaning up
  when it exits; POSIX still uses `fd 2`.
- Evidence Pack v2: `manifest.files` grows from six entries to eight and gains an
  `inventory` (sha256 and size for every file but `manifest.json`, so a file that
  appears or vanishes also counts as damage); `pack_id` explicitly excludes
  `pack_id` and `inventory`, which would otherwise define each other in a cycle;
  evidence index and document blocks gain `origin`/`extractor`/`extractor_version`,
  where `source` means the material carried it, `asr`/`ocr`/`vision` mean a model
  produced it and `derived` means the reader computed it, left null when the
  material records no version rather than guessed. `verify` is rewritten to compute
  the pack, then each evidence file, then each inventory entry, and to report files
  outside the inventory; entries with an empty, absolute or `..` path are rejected.
  v1 packs stay readable, verifiable and convertible to Cangjie.
  `docs/architecture/evidence-pack-v2.md` and five v2 schemas are new.
- Concurrent reads of one source are taken once: the read path locks on
  source plus session/request, and a second caller waits and receives the finished
  material instead of fetching the source again. The moment the wait began bounds
  what may be handed over — if the read finished before someone started waiting, it
  must be re-fetched, because what that caller needs is the source as it is now.
  media's existing cross-process lock is reused on the read path, and a state
  directory that cannot be written falls back to unserialised reads; the operations
  ledger gains a shared window that only applies to callers already waiting, and an
  expired record for the same source re-runs instead of raising a conflict; a
  caller-supplied `idempotency_key` is still ordinary idempotent replay.
- `source_revision` now describes the material rather than the address: the same
  material behind a signed or tracking-parameter URL is no longer a second material,
  and one address delivering different content tomorrow is no longer the same one.
  `_content_revision` hashes the material itself; `_url_basis_revision` is used only
  where no bytes are in hand and nothing but the address exists (`NEEDS_HOST`) and
  carries a `url-basis:` prefix so it can never be mistaken for a content digest;
  `_evidence_revision_kind` reports `url_digest`, and older leases that hashed the
  bare URL stay readable until they expire.
- Knowledge-unit writes are serialised behind a version gate: write commands lock by
  `os.name` (`flock` / `msvcrt`, no platform import at module scope), `--if-version`
  compares the expected version and returns `version_conflict` instead of silently
  overwriting, `/2` records carry `content_hash`, `/1` records stay readable and are
  hashed on demand without writing on the read path, relations become one record on
  each side carrying `relation_id` and `content_hash` with older inline relations
  read as `legacy`, and verification gains `verification_stale`.
- Knowledge-unit snapshots line up with what the record said: every mutation writes
  the current version's snapshot, a snapshot is rewritten only while its version is
  still current and freezes once a later version exists, a write that changes
  nothing leaves the file alone (`_write_if_changed`), and reading a unit that has no
  content hash does not rewrite it (bytes and modification time unchanged).
- Every batch attempt is audited: an item records `batch_id` / `item_id` /
  `attempt_id` / `material_id` / `status` / `started_at` / `finished_at` /
  `work_seconds` / `error_code`, and `attempts_log` holds one entry per attempt, up
  to 10; older state files are filled in with `setdefault` rather than overwritten.
- `cache status` and `cache prune` share one traversal: both derive their numbers
  from the same plan, so dry-run and a real delete can no longer disagree; a retained
  entry says why (not expired, locked, or unreadable), and `--json` only adds keys.

## 0.1.57 - 2026-11-12

### 中文

- 什么时候算读完，改成按任务需要判断，不再看字数：正文里有任务要的段落和数值、
  并且停在所请求的段尾，才算完成；被截断、缺表格/图片/附件/代码块、正文是
  登录或 JavaScript 壳、返回的是导航或无关内容、答案要跨轮留存，才升级到
  `envoy_read`。判不出来时说明可能缺什么，不靠怀疑升级。取工具的选择也只说
  一次：有 `gh` 或 `git` 就先用它们，没有时 GitHub 链接走 API 路径。
- GitHub 的 403 不再一律当限流：权限不足返回 `github_forbidden` 并提示配置
  `GITHUB_TOKEN`，仓库被禁返回 `github_blocked` 且不可重试；真的配额耗尽才是
  `github_rate_limited`，`details.github_quota` 带总量、剩余、重置时间与
  `Retry-After`。
- 一次读取的证据可以导出成目录，交给别的工具用：`envoy evidence export` 把保留的
  材料写成 Evidence Pack（源文档、章节、原文证据、覆盖缺口、清单），同一份材料导出
  两次 `pack_id` 与每个 `evidence_id` 完全相同；证据文件带 sha256，引用能指回原文，
  PDF 页码、视频时间、GitHub 行号都保持原样，没读到的部分在 `coverage.json` 里标明。
  `envoy evidence verify` 重新算一遍清单与证据摘要，被改过就报 `damaged`。导出失败
  不碰原材料，目标目录已存在时报 `pack_exists`，`--overwrite` 才覆盖。
- 新增可选扩展层，默认全关，普通读链接不受影响、也不多发一次模型调用：
  `envoy extensions status|enable|disable` 管开关（`ENVOY_EXTENSIONS` 按名字覆盖单个
  开关），`envoy evidence export|cangjie` 由 `evidence_pack_export`、
  `cangjie_adapter` 开关控制，知识单元写入由 `knowledge_units` 控制；`evidence check`、
  `evidence verify`、`knowledge list|show`、`extensions status` 不需要任何开关，关掉
  扩展不会让已有材料变得更难读。扩展失败只报错，不影响这次读取或已存材料。
- 新增知识单元（`envoy knowledge …`）：一条主张连同它的出处、适用条件、边界和测试
  问题一起存，`unit_id` 由主张内容算出；`verify` 要求每个 `source_ref` 的
  `evidence_id` 在当前材料的证据索引里、版本未移动、定位仍对得上，未验证的进不了
  `verified`；`promote` 还要求条件、步骤、边界、测试都不为空。每次改动是一个新版本，
  `rollback` 把旧版本恢复成新的当前版本，`archive` 只回收不删除。多份材料可以支持
  同一条，冲突记成 `contradicts`。
- 新增 Cangjie 适配器（`envoy evidence cangjie`）：把已校验的 Evidence Pack 转成
  材质文档，段落按阅读顺序、定位原样保留，ASR 转写与 OCR 文本标成 `inferred`、
  原始字幕和正文标成 `source`；先校验包再转换，包被改过就拒转，写入是原子的，
  转换前后包内容逐字节不变。不跑五代理蒸馏、不调模型（`adapter.distilled` 为 false）。
- 新增 `docs/architecture/evidence-pack-v1.md`、`knowledge-units-v1.md`、
  `cangjie-adapter.md` 与 `docs/schemas/` 下的 v1 JSON Schema，说明标识符、覆盖缺口、
  扩展开关与失败边界。

- 每次读 GitHub 都在 commit 下定版一份轻量快照（`details.repository_snapshot`）：
  哪些目录已展开、哪些只列出未展开、每个文件读到百分之多少、哪些只列出没读过、
  哪段区间还没解析。第二次读同一 commit 时状态会累积（部分读变完整读），索引按
  仓库 + commit 落本地，不复制仓库、不建数据库；记账失败不会影响这次读取本身。
- 两种本地语音转写后端现在返回同一种结果：`segments`、`language`、`duration`、
  `model`、`backend`、`processed_until`、`resume_available`、`status`。调用方
  不再按引擎分支；`resume_available` 在转完时为 false、还有音频没听时为 true，
  `processed_until` 是已确认听过的进度，读数与回执都记后端。旧的
  `next_seconds`、`duration_seconds` 保留一个版本作别名，checkpoint 格式不变。
- 同一个公开地址读第二次不必再下一次：成功响应的正文按「地址 + 凭据 + 字节上限」
  存一份本地条目，cookie 只进摘要、不进磁盘，新鲜期内直接复用；过期后带
  `ETag`/`Last-Modified` 发条件请求，`304` 时用回原正文。`Cache-Control` 的
  `no-store`、`private`、`no-cache`、`Vary: *`、`Authorization` 一律不存，`max-age`
  为零不存，`Expires` 已经是过去时不存、`Age` 超过 `max-age` 也不存，来源给的时长
  比默认新鲜期短就按来源的算；判断的是最终响应的策略，重定向到别处之后 `private`
  或 `no-store` 一样生效，目标地址换了凭据则不存；失败永不写入缓存；命中前重新做一次
  公共地址校验，并核对最终地址当前的凭据，凭据不同的读不会共用同一条正文；
  多个进程同时读同一地址时只有一个真正发请求。读取结果在 `details.fetch_cache`
  报告 `bypass`（缓存关闭）、`miss`、`hit` 或 `revalidated`。GitHub 索引和 HTTP
  条目都计入 `envoy cache status`，`envoy cache prune` 按年龄回收它们。

- 一次给多个链接：`envoy batch` 把地址排队读完，进度写在磁盘上，中断后
  `envoy batch --resume` 只重跑没完成的；登录墙按站点暂停而不是整批停下，
  `--login-first` 先登录再读，`--retry-login`、`--retry-failed`、`--cancel`
  分别处理补读和收尾。普通单条读取的路径不变。
- 媒体 worker 改在私有工作目录里启动，并把子进程的 stderr 带回来：调用目录里有
  同名 `struct.py` 这类文件时不再把 worker 搞崩；worker 真的死掉时，报错里带它
  自己打的最后几千字节，而不是一句「exited without a result」。
- 图片和视频帧被预算截掉时说清事实：几张里内联了几张、卡在
  `budget.max_visual_inputs` 还是像素预算、内联文件落在哪个目录、要改成多少才能
  全带上；因为这些没内联的图，不再笼统地写成「有些图片没包含」。
- 缺能力的报错本身可执行：`details.needs_user_action` 给出安装命令、要下载多大
  （Chromium 约 683 MB、Whisper base 约 140 MB）和 `ask_first`，让调用方先问用户
  再装；不装也照样给页面文字，不把「没装」说成读不了。
- 视频转写只说它真覆盖了什么：读的是请求区间就写清区间、只用了站点的人工字幕轨
  就写明不是自动字幕也没转音频、字幕轨比视频短就写到哪一秒、ASR 停在
  `budget.max_work_seconds` 后面还剩多少没听，并给出从该秒继续读的写法。
- 帧提取和语音提取失败时，`errors` 里带 `stage`（`speech_extraction`、
  `frame_extraction`、`frame_lease`）和 worker 原始原因，`result: partial` 不再
  和「干净完成」长得一样。

- `envoy read-local-video` 的帮助写明请求形状：本地文件放顶层 `path`，不是
  `source.url`（后者是 `envoy_read` 的形状，这个子命令会拒绝）；四份技能文档
  同步了这句，从 `envoy_read` 示例复制来的请求不会再落地就失败。

### English

- Reading is complete when the body carries what the task needs, not when it passes
  a character count: the requested passage or values are present and the text ends
  where the requested section ends. Escalate to `envoy_read` on evidence — a
  truncated body, a missing table/figure/attachment/code block, a login or
  JavaScript shell, navigation or off-topic text, or an answer that must outlive the
  turn. When completeness cannot be judged, say what may be missing instead of
  escalating on suspicion. Tool selection is stated once: use `gh` or `git` first
  when either is at hand; without them a GitHub link takes the API path.
- A GitHub 403 is no longer always a rate limit: missing permission returns
  `github_forbidden` with a `GITHUB_TOKEN` hint, a blocked repository returns
  `github_blocked` and is not retryable, and only an exhausted quota is
  `github_rate_limited`, whose `details.github_quota` carries the limit, remaining
  count, reset time and `Retry-After`.
- A read's evidence can now be exported as a directory other tools can consume:
  `envoy evidence export` writes an Evidence Pack (source document, sections, the
  verbatim evidence, coverage gaps, manifest). Exporting the same material twice
  yields identical `pack_id` and `evidence_id` values; evidence files carry their
  sha256, a citation points back into the original text, PDF page numbers, video
  timestamps and GitHub line numbers keep their own coordinates, and anything not
  read is stated in `coverage.json`. `envoy evidence verify` recomputes the
  manifest and evidence digests and reports `damaged` when a file was touched. A
  failed export leaves the source material untouched; an existing target is
  `pack_exists` unless `--overwrite` is given.
- A new optional extension layer, off by default, adds no cost to ordinary link
  reading and no extra model call: `envoy extensions status|enable|disable` manages
  the switches (`ENVOY_EXTENSIONS` overrides one name at a time), `envoy evidence
  export|cangjie` are gated by `evidence_pack_export` and `cangjie_adapter`,
  knowledge-unit writes by `knowledge_units`; `evidence check`, `evidence verify`,
  `knowledge list|show` and `extensions status` need no flag, so turning an
  extension off never makes existing material harder to read. An extension failure
  reports an error and leaves the read and the stored material alone.
- Knowledge Units (`envoy knowledge …`): a claim stored with its sources, conditions,
  limits and test questions, with `unit_id` derived from the claim itself. `verify`
  requires every `source_ref` to resolve in the current material's evidence index,
  at the claimed revision, with a matching locator — unverified evidence cannot
  reach `verified`; `promote` additionally requires conditions, steps, limits and
  at least one test. Every edit is a new version, `rollback` restores an old version
  as a new current one, and `archive` retires without deleting. Several materials
  may support one unit; a conflicting one is recorded as `contradicts`.
- A Cangjie adapter (`envoy evidence cangjie`): converts a verified Evidence Pack
  into a material document with segments in reading order and locators unchanged,
  labelling ASR transcripts and OCR text `inferred` and original captions and body
  text `source`. It verifies the pack before converting, refuses a pack that no
  longer matches its manifest, writes atomically, and leaves the pack byte-identical.
  No five-agent distillation and no model call (`adapter.distilled` is false).
- New docs: `docs/architecture/evidence-pack-v1.md`, `knowledge-units-v1.md`,
  `cangjie-adapter.md`, and v1 JSON Schemas under `docs/schemas/` covering the
  identifiers, coverage gaps, extension gates and failure boundaries.

- Every GitHub read pins a lightweight snapshot at its commit
  (`details.repository_snapshot`): which directories were expanded, which were only
  listed, how much of each file was actually read, which files were never read, and
  which ranges remain unresolved. A second read of the same commit accumulates
  (a partial file becomes complete), the index is stored locally keyed by repository
  and commit, no repository copy and no database, and a failure to record never
  breaks the read itself.
- Both local speech backends now return one shape: `segments`, `language`,
  `duration`, `model`, `backend`, `processed_until`, `resume_available`, `status`.
  Callers no longer branch on the engine; `resume_available` is false when the
  transcription finished and true while audio is still unheard, `processed_until`
  is the confirmed cursor, and the reading and its details name the backend. The
  old `next_seconds` and `duration_seconds` stay as aliases for one release and the
  checkpoint format is unchanged.
- Reading the same public address twice no longer downloads it twice: the body of a
  successful response is kept locally under "address + credentials + size cap", with
  the cookie going into the digest only and never onto disk, and served from there
  while fresh. A stale entry sends a conditional request carrying its `ETag` and
  `Last-Modified`, and a `304` reuses the body already held. `no-store`, `private`,
  `no-cache`, `Vary: *` and `Authorization` are never stored, a `max-age` of zero is
  refused, an `Expires` already in the past or an `Age` past the `max-age` is refused
  too, a shorter origin lifetime wins over the default freshness window, and the policy
  that counts is the final response's: `private` or `no-store` behind a redirect still
  refuses storage, and a target that needs other credentials is not stored at all. A
  failed response never becomes cached content, the public-address check and the final
  address's current credentials are both re-checked before every hit, two reads with
  different credentials never share a body, and
  concurrent readers of the
  same address let one request through. `details.fetch_cache` reports `bypass`
  (cache disabled), `miss`, `hit` or `revalidated`. GitHub indexes and HTTP entries
  both appear in `envoy cache status`, and `envoy cache prune` reclaims them by age.

- Many links at once: `envoy batch` queues addresses and reads them, keeps its
  progress on disk so `envoy batch --resume` re-runs only the unfinished items,
  pauses per site instead of stopping the whole batch at a login wall,
  `--login-first` signs in before reading, and `--retry-login`,
  `--retry-failed` and `--cancel` handle the follow-up. Single reads are
  unchanged.
- The media worker now starts in a private working directory and brings its
  child's stderr back: a stray `struct.py` in the caller's directory can no
  longer crash it, and a worker that really dies reports the last few kilobytes
  it wrote instead of "exited without a result".
- Budget-capped images and video frames state the facts: how many of how many
  were inlined, which budget capped them (`budget.max_visual_inputs` or the
  pixel budget), where the inlined files live, and what to raise to carry them
  all; omitted images are no longer reported as "some images were missing".
- A missing-capability error is actionable on its own:
  `details.needs_user_action` carries the install command, the download size
  (about 683 MB for Chromium, about 140 MB for Whisper base) and `ask_first`, so
  the caller asks before installing. Without it the page text still comes back,
  so "not installed" is never dressed up as "unreadable".
- A video transcript states what it actually covered: the requested range when
  one was read, that only the site's manual subtitle track was used (not
  automatic captions, no local ASR), where a subtitle track ends short of the
  video, and how much audio remains unheard when ASR stopped at
  `budget.max_work_seconds` — plus how to resume from that second.
- Frame and speech extraction failures now carry `errors` with a `stage`
  (`speech_extraction`, `frame_extraction`, `frame_lease`) and the worker's own
  reason, so `result: partial` no longer looks like a clean finish.

- `envoy read-local-video --help` states the request shape: the local file
  goes in the top-level `path` field, not `source.url` (that is the
  `envoy_read` shape, and this subcommand rejects it); the four skill copies
  say the same, so a request copied from an `envoy_read` example no longer
  fails on arrival.

## 0.1.56 - 2026-11-10

### 中文

- 技能文档写清本地视频的实测成本对比，而不是只说「更便宜」：11 MB、279 秒
  的讲课视频，转写回来是 1216 个字符（含回执约 1.2k token）；按每秒一帧看
  同一个文件约 28 万图像 token，差两个数量级。只有问题本身是视觉的，才要帧。
- 发布清单一并被修正：`integrations/release-manifest.json`、DSH 启动器与
  preset patch 此前仍写 0.1.54，会让发布校验失败、标签打不出来，现在与其他
  声明同步。
- Windows 上的 `file://` 路径现在能读：`Path.as_uri()` 产出的
  `file:///C:/...` 路径段带 Windows 不用的前导斜杠，本地文件判定因此失效并
  静默回落到公网读取；去掉该斜杠后两个平台一致。
- 回执夹具不再带平台路径分隔符，同一份 fixture 在 Windows 与 macOS 上都匹配。

### English

- The skill documents the measured local-video cost instead of claiming it is
  merely cheaper: an 11 MB, 279-second lecture returns a 1,216-character
  transcript (about 1.2k tokens with the receipt), while one frame per second
  over the same file is roughly 280k image tokens — two orders of magnitude.
  Ask for frames only when the question is genuinely visual.
- The release declarations are fixed too: `integrations/release-manifest.json`,
  the DSH launcher and the preset patch still said 0.1.54, which failed release
  validation and kept the tag from being cut; they now match every other
  declaration.
- `file://` paths work on Windows: `Path.as_uri()` writes `file:///C:/...`,
  whose path part carries a leading slash Windows does not use, so the
  local-file check failed and the read silently fell back to the public-URL
  path. Dropping that slash makes both platforms agree.
- Receipt fixtures no longer carry a platform path separator, so one committed
  fixture matches on Windows and macOS alike.

## 0.1.55 - 2026-11-10

### 中文

- 本地视频可以像链接一样读：`envoy read` 与 `envoy_read` 的 `source.url`
  给绝对路径或 `file://` URL 时，直接走本地视频读取（本机 Whisper 转写，
  可选择关键帧），不再把它当成网址去请求。原文件不上传、不复制，返回的定位
  信息用内容哈希与文件名，不暴露绝对路径。
- 保留下来的源视频默认是**短期租借**而不是永久档案：`retention.raw_media`
  默认 `session`，最多保留 30 分钟（`ENVOY_MEDIA_RETENTION_SECONDS` 可调），
  响应里的 `raw_media_retention` / `raw_media_path` / `raw_media_ttl_seconds` /
  `raw_media_expires_at` 说明实际发生了什么、文件在哪、什么时候消失。
- 清理真正生效了：保留目录此前被写到 `<数据根>/materials/video-*`，而清理
  扫的是 `<数据根>/video-*`，两边不是同一个地方，所以过期文件从来没被回收。
  现在写入、每次读取后的自动回收、`envoy cache prune` 都指向同一个目录。
- 只为「保留」而下载的情况被去掉：本机没有语音转写、也没有要求关键帧时，
  不会仅因为保留策略就下载整段视频。`speech_coverage` 不再超过 1.0。
- `envoy doctor` 的 `asr_cpp_binary` 只报告当前后端实际使用的 whisper.cpp
  可执行文件，不再在后端是 openai-whisper 时也报一个路径。

### English

- A local video is now readable like a link: when `source.url` in `envoy read`
  or `envoy_read` is an absolute path or a `file://` URL, the request goes
  through local-video reading (on-device Whisper, optional keyframes) instead of
  being requested as a web address. The original file is never uploaded or
  copied, and locators carry a content hash plus the filename rather than the
  absolute path.
- Kept source video is a short lease, not an archive: `retention.raw_media`
  defaults to `session`, held for at most 30 minutes (tune with
  `ENVOY_MEDIA_RETENTION_SECONDS`). `raw_media_retention`, `raw_media_path`,
  `raw_media_ttl_seconds` and `raw_media_expires_at` say what actually happened,
  where the file is, and when it goes away.
- Pruning actually works now: kept media was written under
  `<data root>/materials/video-*` while pruning swept `<data root>/video-*`, so
  expired files were never reclaimed. Writing, the sweep after every read, and
  `envoy cache prune` now agree on one directory.
- A retention policy no longer causes a download by itself: with no speech
  runtime and no requested frames, the video is not fetched just to be kept.
  `speech_coverage` no longer exceeds 1.0.
- `envoy doctor`'s `asr_cpp_binary` reports the whisper.cpp binary the active
  backend actually uses, instead of naming one while openai-whisper is active.

## 0.1.54 - 2026-11-09

### 中文

- 分享短链（例如 `v.douyin.com/...`）现在先解析成它指向的
  `/video/<id>` 页面，再走视频分支：本地语音转写与关键帧不会再因为链接里
  没有 `/video/` 路径而回落成整页 DOM 文本。
- 本机装了 whisper.cpp 的 `whisper-cli` 并备好 GGML 模型时，转写直接走它；
  即使当前解释器没有 numpy 或 openai-whisper 也能完成，不再报「媒体能力缺失」。
  `envoy doctor` 的状态会说明这次用的是哪个后端、哪个模型文件，以及缺模型时
  该跑哪条命令。
- 本地语音不可用时，报错信息会带上取模型的具体命令，而不是只说「不可用」。

### English

- A share link (for example `v.douyin.com/...`) is resolved to the
  `/video/<id>` page it points at before the video branch runs: local speech
  transcription and keyframes no longer fall back to raw page DOM text just
  because the link carries no `/video/` path.
- When whisper.cpp's `whisper-cli` and a GGML model are present, transcription
  runs through it, even if the current interpreter has no numpy or
  openai-whisper, instead of reporting a missing media capability. `envoy doctor`
  now says which backend and model file were used, and which command fetches a
  model when one is missing.
- The local-speech-unavailable error names the command that fetches a model
  instead of only saying it is unavailable.

## 0.1.53 - 2026-11-09

### 中文

- 全新机器上按文档跑 Codex 安装器的 dry run，不再在列出插件与 hook 步骤之前以
  「没找到 envoy runtime」退出：dry run 不创建可执行文件，所以它报告计划中的
  runtime 路径，而不是去要求一个这次运行故意没装的 runtime。
- 前端与后端的版本约束升级：`@types/react`、`@types/node`、`autoprefixer`、
  `eslint-config-next`、`pydantic`、`setuptools`、`yt-dlp`。

### English

- A documented Codex installer dry run on a fresh machine no longer exits with
  "no envoy runtime found" before it prints the plugin and hook steps: a dry run
  creates no executable, so it reports the planned runtime path instead of
  demanding the runtime it deliberately did not install.
- Frontend and backend version constraints were refreshed: `@types/react`,
  `@types/node`, `autoprefixer`, `eslint-config-next`, `pydantic`, `setuptools`,
  `yt-dlp`.

## 0.1.52 - 2026-11-09

### 中文

- 开着伪装 IP（fake-IP）的 TUN 代理时，公网链接不再一律被当成内网拒绝：域名解析
  结果全部落在代理的占位池里就按域名放行，字面 IP 永远不走这条路，混合答案仍然
  拒绝。池子默认 `198.18.0.0/15`，可用 `ENVOY_FAKE_IP_RANGES` 声明自己的；写错的
  条目会被跳过并回落到默认。拒绝文案只说该去声明池子，不再点名解析到的地址——
  判定只做一次解析，不为了装饰错误再查一次。
- MCP 客户端把对象参数写成 JSON 字符串时，不再以 `-32603` 内部错误结束：
  `budget`、`retention`、`host_capabilities` 会被解码回对象，解不开的明确回
  `-32602` 并说明是哪个参数，而不是崩在工具实现里。`envoy_task` 的 `source` 依旧是
  URL 字符串，不会被当成对象。
- Windows 上每次启动桌面 Host 都会在桌面上留下一个整会话期的控制台窗口，手动关掉
  它就等于杀掉 MCP 桥：启动器现在传 `CREATE_NO_WINDOW`，控制台还在，窗口不再出现。

### English

- With a fake-IP TUN proxy running, public links are no longer refused as
  private ones: a name whose every resolved address is inside the proxy's
  placeholder pool is accepted by name, a literal address never is, and a mixed
  answer is still a refusal. The pool defaults to `198.18.0.0/15` and can be
  declared with `ENVOY_FAKE_IP_RANGES`; malformed entries are skipped and fall
  back to the default. The refusal names the pool to declare instead of the
  address it saw, because the decision costs exactly one lookup.
- An MCP client that stringifies its object arguments no longer ends in a
  `-32603` internal error: `budget`, `retention` and `host_capabilities` are
  decoded back into objects, and a value that will not decode answers `-32602`
  naming the parameter. `envoy_task`'s `source` stays a URL string and is never
  read as an object.
- On Windows every desktop Host start left a console window on the desktop for
  the whole session, and closing it killed the MCP bridge: the launcher now
  passes `CREATE_NO_WINDOW`, so the console stays and its window does not.

## 0.1.51 - 2026-11-09

### 中文

- 目录、issue、PR 读完也留在材料里：下一轮可以直接搜索这次交付的清单或正文，不必
  重新抓取；它们的引用停在裸 URL，因为渲染视图的行号并不对应真实页面。
- 带斜杠的分支名（`/tree/feature/auth/src`）不再读错：链接本身只能按第一段切成
  `ref=feature`，现在这次读失败时会用候选切分再问一次 API，选中的切分写进
  `coverage.modalities.code.details["ref_path_reinterpreted"]`，不会静默读成另一个
  东西，也不会退化成浏览器。
- GitHub 文件读的 `source_revision` 现在能说明它覆盖什么：`source_revision_kind`
  是 `byte_digest`（依据是 commit、路径和行范围，digest 与依据对得上才认）。

### English

- Directory, issue and pull-request reads also stay in the material store: a
  later turn can search the listing or body they delivered without fetching it
  again. Their citations stop at the bare URL, because line numbers of a
  rendered view say nothing about the real page.
- A branch name containing slashes (`/tree/feature/auth/src`) no longer reads
  the wrong thing: the link alone can only split it as `ref=feature`, so when
  that read fails the candidate splits are asked for once more, and the one that
  worked is recorded in `coverage.modalities.code.details["ref_path_reinterpreted"]`
  instead of silently reading something else or falling back to a browser.
- A GitHub file read's `source_revision` now says what it covers:
  `source_revision_kind` is `byte_digest` (the basis is commit, path and line
  range; the digest is only accepted while it still matches that basis).

## 0.1.50 - 2026-11-08

### 中文

- GitHub 文件阅读接进 Envoy 既有的材料机制：`envoy read` 读 `blob` / `raw` 之后返回
  `material_id`，同一 `session_id` 的下一轮可以直接 `envoy search` 搜索、用
  `envoy_verify` 校验引用，不用重新下载。材料里存的是文件原文（字符偏移与真实文件
  对得上）、`line_count` 和行号起点，而不是这次只交付的那一段。
- 搜索结果里的引用现在指向命中本身：`blk-search-*` 的 `source_url` 是
  `…long_task.py#L535`，不是把读取范围 `#L1-L30` 抄给每个命中
  （`reader.search_material` 对 `source_kind="github"` 走行号定位）。
- 单个代码块的定位器不再把 fragment 拼两遍（此前会读成
  `…#L1-L30#L1-L30`）。
- 代码块的 fragment 落在真正交付的末行：请求整个文件而响应预算只放下前 92 行时，
  引用是 `#L1-L92`，不会让人以为这一屏就是全部 881 行。
- GitHub 的下载字节与读取窗口共用一次请求的预算：`max_download_bytes` 设 0 时直接
  返回 `budget_exceeded`，不发请求；`max_work_seconds` 是整次读取的硬截止。
- 任务检查点：`budget_exceeded`、`network_error`、`rate_limited`、`auth_required`、
  `challenge_required` 这类可恢复错误让任务停在 `blocked`，不再记成 `failed`；同一个
  `receipt_id` / `operation_id` 提交两次只生效一次，不重复推进偏移、不重复计费。
- 没有 `applied_receipts` 字段的旧检查点仍然能加载。

### English

- GitHub file reads now use Envoy's existing material store: `envoy read` on a
  `blob` / `raw` returns a `material_id`, and a later turn with the same
  `session_id` can `envoy search` or `envoy_verify` it without downloading the
  file again. The stored text is the file itself (character offsets line up with
  the real file), plus `line_count` and the line-number origin, not only the
  range this read delivered.
- A search hit cites the hit: `blk-search-*` locators are
  `…long_task.py#L535` instead of repeating the read's `#L1-L30` for every match
  (`reader.search_material` uses the line locator for `source_kind="github"`).
- A code block locator no longer carries its fragment twice (it used to read
  `…#L1-L30#L1-L30`).
- A code block's fragment now ends on the line actually delivered: asking for a
  whole file that only fits 92 lines into the response budget cites `#L1-L92`
  instead of implying the screen holds all 881 lines.
- GitHub download bytes and the read window share one request budget:
  `max_download_bytes: 0` answers `budget_exceeded` without making a request, and
  `max_work_seconds` is the hard deadline for the whole read.
- Task checkpoints: recoverable errors (`budget_exceeded`, `network_error`,
  `rate_limited`, `auth_required`, `challenge_required`) park the task in
  `blocked` instead of `failed`; the same `receipt_id` / `operation_id` applied
  twice only takes effect once, without advancing offsets or billing twice.
- Older checkpoints without `applied_receipts` still load.

## 0.1.49 - 2026-11-07

### 中文

- `envoy_auth` 的 `open` / `status` 现在把登录页截图变成一行可直接转发的
  markdown（`picture_markdown`）：模型把这一行原样发出去，聊天里就渲染出二维码，
  不用再让用户自己去找图片路径。相对路径一律不转，避免生成点不开的链接
  （`mcp._picture_markdown`）。
- 站点的网络风控页不再被当成「登录成功」。小红书对可疑出口连二维码创建接口都拒
  （`error_code=300012`，跳到 `/website-login/error`），以前 `auth status` 会报
  `signed_in`，调用方据此重读又失败一遍。现在这种页面判为 `failed` 并带
  `egress_blocked`，`envoy_auth` 返回 `result: blocked` 与「别再扫码、换网络出口」
  的指令，不再给出无意义的错误页截图（`auth_session._risk_controlled`）。

### English

- `envoy_auth` `open` / `status` turn the sign-in screenshot into one relayable
  markdown line (`picture_markdown`), so the picture renders in the chat instead
  of leaving the user to find the file path. Relative paths are never turned into
  a link (`mcp._picture_markdown`).
- A network risk-control page no longer counts as a finished sign-in.
  Xiaohongshu refuses even its QR create API on a flagged egress
  (`error_code=300012`, redirects to `/website-login/error`); `auth status` used
  to report `signed_in`, sending the caller into a read that failed again. Such a
  page is now `failed` with `egress_blocked`, `envoy_auth` answers
  `result: blocked` with a "stop scanning, change the network egress" instruction,
  and the useless error screenshot is no longer offered
  (`auth_session._risk_controlled`).

## 0.1.48 - 2026-11-06

### 中文

- 修好 DSH 插件里 MCP 连接起不来（`include:envoy-mcp` 纤维 `failed`、
  `initial connection or tool synchronization failed`）：该条目原先用 `command: node`
  启动桥接进程，而桌面宿主由 launchd/Explorer 用系统默认 PATH 拉起，PATH 上没有 `node`，
  spawn 直接 ENOENT，连 MCP 握手都没开始。宿主自己就是 Node，改为
  `command: !!js process.execPath`，用宿主自己的可执行文件启动（`cordis.patch.yml`）。
- 插件 launcher 找 `envoy` 时不再只看 PATH：GUI 启动的进程 PATH 里没有 `~/.local/bin`，
  现在按「`ENVOY_BIN` → PATH → 知名安装目录（`~/.local/bin`、uv tool shim、
  Homebrew、`/usr/local/bin`）→ 私有安装」的顺序解析（`launch.cjs` `wellKnownDirs()`）。
- 浏览器读取不再把站点的网络风控页误报成登录墙：小红书对可疑出口返回 41 字的
  `安全限制 / 当前网络存在风险 / 300012` 页面，以前被当成「读取成功」，上层再把它当
  `challenge_required`，让用户去扫码登录——页面从没要过登录。现在该页面被判为出口风控，
  换 `proxy_plan()` 里的下一条出口（系统代理）重试；全部出口都被拒时如实返回
  `network_error`（`browser._egress_blocked`，复用 `reader._challenge_suggests_egress_issue`
  的标记集，错误码不再落成 `challenge_required`）。

### English

- Fixed the DSH plugin's MCP connection never starting (`include:envoy-mcp` fiber `failed`,
  `initial connection or tool synchronization failed`): the entry launched the bridge with
  `command: node`, but the desktop Host is started by launchd/Explorer with the system PATH,
  which has no `node` on it, so the spawn died with ENOENT before the MCP handshake. The Host is
  itself Node, so the entry now uses `command: !!js process.execPath` (`cordis.patch.yml`).
- The plugin launcher no longer trusts PATH alone to find `envoy`: a GUI-launched process has no
  `~/.local/bin` on PATH, so resolution is now `ENVOY_BIN` → PATH → well-known install
  directories (`~/.local/bin`, uv tool shims, Homebrew, `/usr/local/bin`) → private install
  (`launch.cjs` `wellKnownDirs()`).
- Browser reads stop mislabelling a site's network risk control as a login wall: Xiaohongshu
  answers a suspicious egress with a 41-character `安全限制 / 300012` page, which was captured as
  a successful read and then reported as `challenge_required`, sending the user to a sign-in the
  page never asked for. That page is now treated as an egress refusal and the next entry in
  `proxy_plan()` (the system proxy) is tried; when every route is refused the read returns
  `network_error` instead (`browser._egress_blocked`, reusing
  `reader._challenge_suggests_egress_issue`'s marker set).

## 0.1.47 - 2026-11-06

### 中文

- `envoy doctor` 不再被 ASR 权重卡死：普通状态检查不再无条件对整个 checkpoint 做 SHA-256，
  先看配置文件里记录的 `size` + `mtime_ns` 指纹，命中就沿用已存摘要；没命中才哈希，且限时
  2 秒（`ENVOY_ASR_STATUS_HASH_TIMEOUT_SECONDS` 可调），超过 256 MB 的权重直接跳过
  （`ENVOY_ASR_STATUS_HASH_MAX_BYTES` 可调）。哈希拿不到时如实报
  `asr_model_verified: null`，不假装通过也不假装失败（`media._status_digest`、
  `_sha256_file_bounded`、`_remember_checkpoint_fingerprint`）。
- `envoy doctor --verify-asr` 语义不变：仍然完整哈希并跑一次短推理，是唯一会付全量读取代价的入口。
- 连带修好视频读取的挂起：B 站等视频源在权重盘掉线时以前会卡在哈希上不返回，现在按 2 秒上限
  继续，实测 `envoy read` 18.7 秒返回 `partial` + `missing_capability`，而不是无限等待。

### English

- `envoy doctor` no longer hangs on the ASR checkpoint: a plain status check stops hashing the whole
  file. It first trusts the recorded `size` + `mtime_ns` fingerprint, hashes only on a miss, caps that
  hash at 2 seconds (`ENVOY_ASR_STATUS_HASH_TIMEOUT_SECONDS`), and skips files over 256 MB
  (`ENVOY_ASR_STATUS_HASH_MAX_BYTES`). When the digest is unavailable the status reports
  `asr_model_verified: null` instead of guessing (`media._status_digest`, `_sha256_file_bounded`,
  `_remember_checkpoint_fingerprint`).
- `envoy doctor --verify-asr` keeps its meaning: the full hash plus a short inference run, and the only
  path that pays the whole read.
- The same fix unsticks video reads: a video source whose weight disk stalls used to block on the hash;
  it now continues after the 2 second cap, and `envoy read` returns `partial` + `missing_capability`
  in 18.7 seconds instead of waiting forever.

## 0.1.46 - 2026-11-06

### 中文

- 默认安装包从 ~1 GB 降到 **178 MB**：`install.sh` / `install.ps1` 现在默认 `minimal` 档，只装
  CLI 本体；Chromium（约 683 MB）和 Whisper 权重（base 约 140 MB）改成首次用到时按提示拉取。
  跳过它们的安装不会静默——结束时打印 `envoy browser setup` 与 `envoy asr install --model base`
  两条命令。要一次装全用 `--profile standard`（约 860 MB）。
- 缺能力不再只报错：浏览器/ASR 未安装时，错误里带 `needs_user_action`（`kind=install_capability`、
  `command`），宿主可以直接把安装命令转给用户；`envoy doctor --json` 同时给
  `browser.ready` / `asr_model_available`（`browser.py`、`reader.py` `_capability_user_action`、
  `local_video.py`、`media.py`）。
- 直连不通时自动走用户可信代理：`netpolicy.proxy_plan()` 先直连，连接失败再用系统检测到的代理
  重试，所有取页/取图/取 PDF/取媒体的入口共用这套计划（`reader._fetch_html`、`_fetch_source`、
  `_read_pdf_source`、`_download_image_for_ocr`、`browser.py`、`media.py`、`collections.py`）。
  `ENVOY_BROWSER_PROXY=off` 钉死直连，给具体地址则钉死该代理；证书校验两条路径都不关。
- SOCKS 代理不再被当成 HTTP 代理：系统里只写了 `127.0.0.1:1080` 的 socks 条目会补 `socks5://`
  再归一化，避免把 SOCKS 端点交给 HTTP CONNECT（`netpolicy.detected_proxy`）。
- 视频早退不再吃掉视频：带专用提取器或直链的源以前会在「页面文本够长」时提前返回，字幕/ASR
  根本没跑；现在这类源先走视频路径，失败才回落到页面文本（`reader._DEFERRED_VIDEO_FALLBACK`）。
- 视频平台的真实读数写进验收页：YouTube 给 `[mm:ss]` 字幕片段，B 站/Dailymotion 在没有本地
  Whisper 时只给页面文本并说明装哪一条命令，Vimeo 走代理回退后可读页面，Instagram 报
  `auth_required` 并要求登录而不是假装读过
  （`docs/acceptance/video-platforms-2026-11-06.md`）。
- 长视频时间上限实测复算：10 次运行、9 个上限档，900 s 与 2400 s 两档都到 0 超限，重算脚本可重跑
  （`docs/acceptance/long-video-baseline-2026-11-06.md`、
  `scripts/acceptance/long_video_baseline_recompute.py`）。
- 安装档位与首用命令单独成文（`docs/acceptance/minimal-install-2026-11-06.md`、
  `DEV/INSTALL-PROFILES.md`、`integrations/skills/envoy/INSTALL.md`）。
- README 首屏写明发布范围：真正发的是 CLI 与三个宿主的插件/skills；根目录 `docker-compose.yml`
  那套 Web 界面（FastAPI + Next.js + MySQL）是遗留选项，CLI 不需要它；PyPI 上还没有发布，
  Python 包只随 GitHub Release 提供 whl。
- 60 秒演示 GIF 进 README（`docs/demo/envoy-demo-60s.gif`，链接 → `[mm:ss]` 片段 → 待覆盖范围）。

### English

- The default install drops from ~1 GB to **178 MB**: `install.sh` / `install.ps1` now default to the
  `minimal` profile and install only the CLI. Chromium (~683 MB) and the Whisper weights (base,
  ~140 MB) are fetched on first use, and skipping them is never silent — the installer prints
  `envoy browser setup` and `envoy asr install --model base`. `--profile standard` (~860 MB) still
  installs everything up front.
- A missing capability is actionable instead of a dead end: browser/ASR errors carry
  `needs_user_action` (`kind=install_capability`, `command`) so a host can hand the install command
  to the user, and `envoy doctor --json` reports `browser.ready` / `asr_model_available` (`browser.py`,
  `reader.py` `_capability_user_action`, `local_video.py`, `media.py`).
- A blocked direct connection now falls back to the user's trusted proxy automatically:
  `netpolicy.proxy_plan()` tries direct first and retries through the detected system proxy on a
  connect failure, shared by every page/image/PDF/media fetch (`reader._fetch_html`, `_fetch_source`,
  `_read_pdf_source`, `_download_image_for_ocr`, `browser.py`, `media.py`, `collections.py`).
  `ENVOY_BROWSER_PROXY=off` pins direct, a concrete address pins that proxy, and certificate
  verification stays on for both paths.
- A SOCKS entry is no longer treated as HTTP: a scheme-less socks value gets `socks5://` before
  normalization, so an HTTP CONNECT client is never handed a SOCKS endpoint
  (`netpolicy.detected_proxy`).
- Video no longer loses to an early page-text return: sources with a specialized extractor or a
  direct media URL used to return the page as soon as it was long enough, without ever running
  subtitles/ASR. They now take the video path first and fall back to page text only when it fails
  (`reader._DEFERRED_VIDEO_FALLBACK`).
- Real per-platform readings are recorded in an acceptance page: YouTube returns `[mm:ss]` subtitle
  segments, Bilibili and Dailymotion return page text plus the exact install command when no local
  Whisper exists, Vimeo is readable through the proxy fallback, and Instagram reports
  `auth_required` and asks for a sign-in instead of pretending to have read the post
  (`docs/acceptance/video-platforms-2026-11-06.md`).
- The long-video time cap is measured and recomputed: 10 runs across 9 cap values, zero overruns at
  both 900 s and 2400 s, with a rerunnable script
  (`docs/acceptance/long-video-baseline-2026-11-06.md`,
  `scripts/acceptance/long_video_baseline_recompute.py`).
- Install profiles and first-use commands are documented separately
  (`docs/acceptance/minimal-install-2026-11-06.md`, `DEV/INSTALL-PROFILES.md`,
  `integrations/skills/envoy/INSTALL.md`).
- The README first screen states the release scope: the shipped product is the CLI plus the plugins
  and skills for the three hosts; the root `docker-compose.yml` web interface (FastAPI + Next.js +
  MySQL) is a legacy option the CLI does not need; nothing is on PyPI yet, the wheel ships with the
  GitHub release only.
- A 60-second demo GIF leads the README (`docs/demo/envoy-demo-60s.gif`: link → `[mm:ss]` segments →
  explicitly listed uncovered range).

## 0.1.45 - 2026-11-05

### 中文

- 可关闭的登录浮层不再算登录墙。点击关闭控件没生效的（没有 ×、或点完又弹回来），Envoy 会把
  那一层「盖住视口且写着登录」的节点从页面里移除，再读下面的正文；只有移除后仍然读不到内容才算
  真墙。抖音图文这类「弹登录框但正文就在底下」的链接现在后台直接读完，不会把登录推给用户
  （`browser._strip_wall_dialogs`、`browser._load_visible_content`）。
- 判定挑战页不再只看文本。`browser._page_state` 在整页命中「验证码/安全验证」等词时，会先取
  「去掉弹层后的页面正文」：正文足够长且不含这些词，就按可读页处理。以前页面里残留一句
  `验证码登录` 就能让有正文的页面被判成墙（`browser._read_main_content`、
  `tests/cli/test_overlay_dismissal.py`）。
- 静态 HTML 里的墙也不再一律跳过浏览器：只有真的是用户名/密码表单（标题是登录、有密码框、有
  「忘记密码」这类）才快速失败；只出现登录措辞的页面会给隔离浏览器一次关闭浮层的机会
  （`reader.py` 静态快速失败条件）。
- 登录墙不再是终点。判定为墙的链接现在返回 `blocked` 的同时带一个 `authenticate` 需求，模型
  在会话里调用 `envoy_auth` 的 `open` 动作即可弹出站点自己的登录页（多数带二维码），用户扫一次
  后 `envoy_auth status` 变成 `signed_in`，再读同一链接就拿到正文，整个过程不需要终端、不需要
  重启（`auth_session.py`、`mcp.py` `_action_text`；会话内登录默认开启，`ENVOY_IN_CHAT_SIGN_IN`）。
- 只吐出标题的脚本渲染页（微信公众号、微博正文页这类）以前给 `partial` 却没有任何下一步；现在
  `needs` 里带可执行的 `authenticate` 动作，`coverage.details.needs_user_action` 同时给面向人的
  说明，读不到既不假装成功也不是死路（`reader.py`，`tests/cli/test_login_wall.py`）。
- Cookie 只对「真在这台机器上完成过登录」的主机复用：未登录过的主机，公开链接不会为了取 Cookie
  启动浏览器、也不多花计时（`authflow.profile_session_known` 门控 `browser.profile_cookie_rows`
  / `profile_cookie_header`、`cookies.yt_dlp_cookie_file`、`reader._credential_cookie_header`）。
  从用户自己浏览器导入 Cookie 仍需主动开启（`ENVOY_CREDENTIAL_HANDOFF`，默认关闭）。
- 登录页 URL（`/login`、`/signin`、`/passport`、`/sso` 等）在页面渲染之前就算墙，不会把登录表单
  当正文返回（`auth_session._looks_like_gate`）。
- 429 等限流页不再可能被报成 `signed_in`：`signed_in` 仍要求页面出现过挑战、正文足够长、且不再
  像墙。
- 图文帖（抖音、小红书这类「正文全在图片里」的页面）现在读成完整正文：所有图片先按图序跑一遍
  OCR，合并成一段按阅读顺序排好的文字当页正文，不再只回「一点」；识别不出的图记为
  `partial` 并给 `inspect_visual` 需求，不假装读完（`reader._image_note_ocr_text`、图文相册分支）。
- 原图直接交到宿主手上：宿主声明 `image_input: local_file` 时，每张图以
  `delivery.type=local_file`（带 `sha256` 与过期时间）返回并附对应 OCR 块，宿主可以直接看原图，
  也能读图里的字（`reader.py` 图文相册分支）。
- 图文页的多个小标题只保留第一条：以前每条图内标题都进块，正文被切成碎段
  （`reader.py` `heading_blocks` 裁剪）。
- 图片下载或 OCR 失败不再把整篇读成 `blocked`：那一层文字按「没拿到」降级，页面正文照常返回
  （`reader.py` 图文 OCR 的失败兜底）。
- OCR 块的覆盖度记账修正：发出的 OCR 块计入 `region_count`；识别结果为空的图片进
  `unresolved` 并给出 partial，而不是报 `complete`（`reader.py` 图文相册分支）。

### English

- A dismissible login overlay is no longer a sign-in wall. When clicking the close control has no
  effect (no ×, or the prompt comes back), Envoy removes the covering layer that both fills the
  viewport and talks about signing in, then reads the material underneath; only a page that still
  has nothing after that is a gate. Douyin image posts — a login prompt floating over the published
  text — now read to the end in the background instead of asking the user to sign in
  (`browser._strip_wall_dialogs`, `browser._load_visible_content`).
- Challenge detection no longer reads plain text alone. When the full page matches "验证码" /
  "安全验证" wording, `browser._page_state` first takes the document text with floating layers
  excluded: long and clean means a readable page. A leftover `验证码登录` in the DOM used to turn a
  page that has its article into a wall (`browser._read_main_content`,
  `tests/cli/test_overlay_dismissal.py`).
- A wall in the static HTML no longer always skips the browser: only a real username/password form
  (sign-in title, password field, "forgot password") fails fast; wording alone earns an isolated
  browser attempt that may simply dismiss the prompt (`reader.py`).
- A sign-in wall is no longer the end of a read. A walled link returns `blocked` together with an
  `authenticate` need: the model calls the `open` action of `envoy_auth`, the site's own sign-in
  page (usually its QR code) opens in the background, the user signs in once, `envoy_auth status`
  turns `signed_in`, and the original link reads normally on the retry — no terminal and no restart
  (`auth_session.py`, `mcp.py` `_action_text`; in-chat sign-in is on by default,
  `ENVOY_IN_CHAT_SIGN_IN`).
- A script-rendered page that yields only a title (a WeChat or Weibo article shell) used to come
  back `partial` with no next step; it now carries an actionable `authenticate` need in `needs`,
  plus a human-facing `coverage.details.needs_user_action`, so a thin read is neither sold as
  success nor a dead end (`reader.py`, `tests/cli/test_login_wall.py`).
- Cookies are reused only for a host where a sign-in actually finished: a public link never pays
  for a browser launch or extra timing just to fetch cookies
  (`authflow.profile_session_known` gates `browser.profile_cookie_rows` /
  `profile_cookie_header`, `cookies.yt_dlp_cookie_file`, `reader._credential_cookie_header`).
  Importing cookies from the user's own browser still requires opting in
  (`ENVOY_CREDENTIAL_HANDOFF`, off by default).
- A sign-in URL (`/login`, `/signin`, `/passport`, `/sso`, …) counts as a wall before the page
  renders, so a sign-in form is never returned as the article body
  (`auth_session._looks_like_gate`).
- A rate-limited page (429) can no longer be reported as `signed_in`: `signed_in` still requires
  that a challenge was seen, that the text is long enough, and that the page no longer looks like
  a gate.
- Image posts (Douyin and Xiaohongshu keep the body inside the pictures) now read as a full
  article: every image is OCR'd once in album order and the merged, reading-order text becomes the
  page body instead of a fragment. Images that yield no text are reported as `partial` with an
  `inspect_visual` need rather than passed off as complete (`reader._image_note_ocr_text`, gallery
  branch).
- The original images are handed to the host: when it declares `image_input: local_file` each image
  comes back as `delivery.type=local_file` (with `sha256` and an expiry) next to its OCR block, so
  the host can open the original and read the words in it (`reader.py` gallery branch).
- An image post keeps only its first heading: earlier every in-image caption became a heading block
  and cut the body into fragments (`reader.py` `heading_blocks` trim).
- A failed image download or OCR no longer turns the whole read into `blocked`; that layer is
  degraded to "not captured" and the rest of the page is still returned (gallery OCR fallback in
  `reader.py`).
- OCR coverage accounting fixed: emitted OCR blocks count toward `region_count`, and an image whose
  OCR is empty goes into `unresolved` with a partial result instead of `complete` (gallery branch of
  `reader.py`).

## 0.1.44 - 2026-11-03

### 中文

- `envoy_read` 的 `blocked` / `empty` 回执现在自己说明「这是本读取器失败，不是源不可读」，
  并明确要求调用方改用自带的普通抓取拿原文，不要再把可读页面报成打不开（`mcp.py`
  `_READER_REFUSAL_FALLBACK`，接在 `_blocked_lines` / `_empty_lines` 之后）；此前这类回执只讲
  Envoy 侧原因，模型容易据此停下。`envoy_search` 的零命中回执不受影响。
- `envoy_read` 的工具说明补上两条现有行为：回执被截断时可用 `budget.max_response_chars`
  压到更省 token 的量，剩余内容仍在 `coverage.next_offset` + `envoy_expand` 里；默认渲染上限
  约 12,000 字符。
- 同一页面内的块不再逐块重复整条来源 URL：70 块的维基条目实测回执 21,354 → 16,534
  字符（少 4,820），页面在块前声明一次、块行只留 `#blk-…` 锚点；跨多页的集合仍逐块给完整
  locator。
- 新增回执回归测试（`tests/cli/test_mcp_content_selfcontained.py`）：`blocked`、`empty` 必带
  自行抓取提示，`envoy_search` 零命中不带。

### English

- A `blocked` / `empty` `envoy_read` receipt now says the failure belongs to this reader, not to
  the source, and tells the caller to take the page with its own plain fetch instead of reporting a
  readable page as unavailable (`mcp.py` `_READER_REFUSAL_FALLBACK`, appended after `_blocked_lines`
  / `_empty_lines`); previously the receipt only explained Envoy's side and the model could stop
  there. Zero-hit `envoy_search` receipts are unchanged.
- The `envoy_read` description now states two behaviours that already existed: a trimmed answer can
  be made cheaper with `budget.max_response_chars`, with the rest still reachable through
  `coverage.next_offset` and `envoy_expand`; the default rendered cap is about 12,000 characters.
- Blocks from one page no longer repeat that page's URL on every line: a real 70-block
  Wikipedia receipt went from 21,354 to 16,534 characters (4,820 fewer) by declaring the page once
  and keeping only the `#blk-...` fragment per block; collections spanning several pages keep a full
  locator each.
- New receipt regression tests (`tests/cli/test_mcp_content_selfcontained.py`): `blocked` and
  `empty` must carry the fetch-it-yourself line, zero-hit `envoy_search` must not.

## 0.1.43 - 2026-11-03

### 中文

- 视频原始文件下载改走直连 HTTP：浏览器抓到的播放地址（如 `aweme/v1/play/`）
  直接跟随 302 到签名 CDN 并流式落盘，不再交给 yt-dlp 通用提取器；抖音这类
  依赖 `a_bogus` 签名的站现在能拿到原始 mp4（`media.py`）。
- 直连下载只在响应 `Content-Type` 为 `video/` / `audio/`，或为通用二进制类型且
  重定向后的 URL 形似媒体文件时才接受，避免把页面文档当视频存下来；页面文档类
  响应不再进入视频候选（`media.py`、`reader.py`）。
- 请求持久保留原始媒体、但本机没有 ASR 运行时也没有抽帧消费方时，返回
  `ready` 并给出 `raw_media_path` / `media_only`，不再报「缺能力」的 partial
  （`reader.py`）。
- yt-dlp 兜底路径现在能拿到 Envoy 已保存的登录 cookie：以 Netscape cookiefile
  形式写入 `~/.envoy/yt-dlp-cookies/<host>.txt`（仅本人可读），按行保留各自的
  domain/path 作用域，不向跨源 CDN 发送 `Cookie` 头；只用手上已有的 cookie
  存储，不为一次下载另开浏览器（`cookies.py`、`media.py`、`video.py`）。
- 新增回归测试：媒体单独交付、页面文档过滤、播放地址 302 直连、HTML 与未知
  二进制类型拒收（`tests/cli/test_browser_runtime.py`，65 passed）。

### English

- Raw video acquisition now streams the URL the browser captured straight to disk,
  following the 302 to the signed CDN, instead of handing it to yt-dlp's generic
  extractor; signature-gated sites such as Douyin now yield the original MP4
  (`media.py`).
- The direct downloader accepts a response only when its `Content-Type` is `video/`
  or `audio/`, or a generic binary type whose post-redirect URL still looks like a
  media file, so a captured page document can no longer be saved as a video
  (`media.py`, `reader.py`).
- A read that asks for persistent raw media, with neither an ASR runtime nor a frame
  consumer installed, now returns `ready` with `raw_media_path` / `media_only`
  instead of a capability-gap `partial` (`reader.py`).
- The yt-dlp fallback now receives the session Envoy already stores, written as a
  Netscape cookiefile (`~/.envoy/yt-dlp-cookies/<host>.txt`, owner-only) that keeps
  each row's domain/path scope, so no `Cookie` header goes cross-origin; it never
  opens a browser for a download (`cookies.py`, `media.py`, `video.py`).
- New regression tests cover media-only delivery, page-document filtering, the
  player-redirect download, and rejection of HTML and unknown binary types
  (`tests/cli/test_browser_runtime.py`, 65 passed).

## 0.1.42 - 2026-11-03

### 中文

- 依赖升级，不改运行行为：backend 的 fastapi 0.115.6 → 0.162.0、reportlab 4.5.0 → 5.1.0、
  python-multipart 0.0.28 → 0.0.32、pytest 9.1.1 → 9.2.0；CLI 的 `pyobjc-framework-vision` /
  `pyobjc-framework-quartz` 范围随本机 macOS 26 框架版本同步（`packages/envoy-cli/pyproject.toml`）。
- 前端工具链：Next 15.5.28 → 16.4.3、React / React-DOM 19.0.0 → 19.3.1、eslint 9 → 10 并改用 flat config
  （`frontend/eslint.config.mjs`）；`npm run lint` 与 `npm run build` 通过。
- CI 的 actions/upload-artifact、actions/setup-node 升到 v7，工作流语法未变。

### English

- Dependency upgrades only, no runtime behaviour change: backend fastapi 0.115.6 → 0.162.0,
  reportlab 4.5.0 → 5.1.0, python-multipart 0.0.28 → 0.0.32, pytest 9.1.1 → 9.2.0; the CLI's
  `pyobjc-framework-vision` / `pyobjc-framework-quartz` ranges follow the macOS 26 framework versions
  (`packages/envoy-cli/pyproject.toml`).
- Frontend toolchain: Next 15.5.28 → 16.4.3, React / React-DOM 19.0.0 → 19.3.1, eslint 9 → 10 with a flat
  config (`frontend/eslint.config.mjs`); `npm run lint` and `npm run build` pass.
- CI actions/upload-artifact and actions/setup-node move to v7; workflow syntax is unchanged.

## 0.1.40 - 2026-11-03

### 中文

- 字幕拿不到不再说成“整个视频要登录”。yt-dlp 只在子站把字幕列给登录用户时才发
  `need_login_subtitle` 警告，这个警告以前被 `no_warnings` 吞掉，于是落到“ASR 不可用”的通用话术。
  现在用私有 logger 收下警告（`video.py:251`），命中登录标记返回独立状态 `subtitle_login_required`
  且带 `login_required=true`（`video.py:391`）；成功路径也回传 `track_errors`（`video.py:469`），
  告诉调用方是哪几条轨道被拒、为什么。
- `reader.py` 改成按结构化字段判定登录（`subtitle_status` / `subtitle_login_required`，`reader.py:10256-10257`），
  删掉原来的 `auth_markers` 子串匹配；只有页面正文读取失败（`_looks_like_page_access_failure`，
  `reader.py:11346`）才开隔离浏览器，字幕受限不再触发整页登录流程。
- 字幕受限时的措辞直接说清楚：“站点只把字幕轨道给登录用户，公开转录不存在”，需要用户动作时才附带登录指引
  （`reader.py:10333-10356`、`reader.py:11378`）；本地 ASR 不可用的提示与它分开（`reader.py:9098` 附近）。
- 视频帧下载按质量档逐级降级（`media._VIDEO_FRAME_FORMATS`，`media.py:1039`）：403 / 格式不可用 / 该档没有产出文件才降一档
  （`_format_unavailable`，`media.py:1059`），超时和预算超限不降级；挑文件时排除 `.part` / `.ytdl` 临时产物
  （`pick_video_file`，`media.py:1136`），避免把半截文件当成品。
- 后端下载同样按档降级（`video_source_service._download_tiers`，`video_source_service.py:315`），
  403 换下一档而不是整单失败；超时仍是硬错误（`_format_unavailable`，`video_source_service.py:347`）。

### English

- A subtitle limitation is no longer reported as "the video needs a login". yt-dlp announces a login-gated
  subtitle list only through a `need_login_subtitle` warning, which `no_warnings` used to swallow, so the read
  fell back to the generic "ASR unavailable" wording. A private logger now keeps that warning
  (`video.py:251`); when it matches, the worker returns its own status `subtitle_login_required` with
  `login_required: true` (`video.py:391`), and the success path carries `track_errors` (`video.py:469`) so callers
  can see which tracks were rejected and why.
- `reader.py` decides "login" from structured fields (`subtitle_status` / `subtitle_login_required`,
  `reader.py:10256-10257`) instead of the old `auth_markers` substring match; the isolated browser is opened only
  when the page body itself fails (`_looks_like_page_access_failure`, `reader.py:11346`), so restricted subtitles no
  longer drag the whole read into a login flow.
- When subtitles are gated the response says so plainly ("the site serves this video's subtitle tracks only to
  signed-in accounts, so no public transcript exists") and attaches a login action only when the user can act on it
  (`reader.py:10333-10356`, `reader.py:11378`); the local-ASR capability message is kept separate (`reader.py:9098`).
- Video-frame downloads now step down a quality ladder (`media._VIDEO_FRAME_FORMATS`, `media.py:1039`): only a 403,
  an unavailable format, or a tier that produced no file moves it down one rung (`_format_unavailable`,
  `media.py:1059`); timeouts and budget overruns do not downgrade. The picker ignores `.part` / `.ytdl` residue
  (`pick_video_file`, `media.py:1136`), so a half-written file is never taken as the download.
- The backend download path steps down the same ladder (`video_source_service._download_tiers`,
  `video_source_service.py:315`): a 403 switches tiers instead of failing the whole task, while a timeout stays fatal
  (`_format_unavailable`, `video_source_service.py:347`).

## 0.1.39 - 2026-11-02

### 中文

- 素材检查点升到 v2：媒体材料记录 10 个字段（`kind`、`total_seconds`、`processed_seconds`、`completed_seconds`、
  `transcription_status`、`transcript_source`、`continuation_start_seconds`、`unprocessed_seconds`、
  `downloaded_bytes`、`media_calls`），`processed_seconds` 取 receipt 中 `processed_until_seconds` /
  `transcript_processed_until_seconds` / `transcript_delivered_until_seconds` / 音频 `sampled_ranges` 末端四者的
  **最大值**（`long_task.py:433-443`）。只读“已交付”键会让一次 3600 秒视频的 120 秒转录被当成完成，这是本轮修的缺陷。
- “是否读完”改由函数判断，不看状态词：新增 `media_pending()`（三个独立信号的并集，`long_task.py:296-314`）、
  `remaining_seconds()`（字幕型视频返回 `None` 而不是整段时长，`long_task.py:316-333`）、`resume_kind()`、
  `is_finished()`；`overall_state()` 对“所有材料 `is_finished()`”判 `COMPLETED`，因此任务可以是 `completed`
  而材料 `state` 仍是最后一次 receipt 的 `partial`——两级语义刻意保留，调用方必须调函数而非比较字符串。
  `with_delivery` 另有回落保护：已完成材料若仍有未处理秒数会降级为 `partial`（`long_task.py:517-523`）。
- v1 检查点仍可读（`SUPPORTED_CHECKPOINT_VERSIONS = (1, 2)`，`long_task.py:36-38`）：v1 无媒体字段，按“未知”加载，
  不回写、不把未知当 0。
- CLI 的 `get` / `next` / `list` 增加派生视图键 `kind`、`media`（8 键）、`remaining_seconds`、`is_finished`、
  `resume_kind`（`packages/envoy-cli/src/envoy_cli/tasks.py:116-136`）；落盘记录不含这些键。
- 新增 4 份 receipt 形状夹具与“重新生成必须字节一致”的守卫测试；`_provenance` 标为
  `kind: captured_shape` / `signal: synthetic`，即单测替换调用得到的形状，不是真实交付。
- 文档：`docs/architecture/long-task-checkpoint-v2.md`（协议与两级状态，`unit_checked`）、
  `docs/acceptance/long-video-acceptance-2026-11-01.md`（7 个场景全部 `not_run`，含确切命令与缺失前置）、
  `docs/experiments/long-task-metrics-2026-11-01.md`（逐阶段漏斗替换 57 条总覆盖率）。
- 路由收敛为“先自己抓，抓不到才找 Envoy”：`envoy_read` 的工具描述与 SKILL 元数据改成“宿主抓不到的材料才读”，
  新增 `## Decide before you call` 路由表（GitHub 子页、短静态页归宿主自抓）；三份手同步副本与 DSH 生成副本一致。
- 静态页结构化读取：`blocks` 增加标题块（`blk-heading-NNNN`，`locator.selector` 为 `h1`–`h6` 并按标题 `id` 追加
  `#anchor`，`parent_id` 指上级标题、首个标题指 `blk-title`）与表格块（`blk-table-NNNN`，`columns`/`rows`/`caption`）；
  `coverage.modalities.text.details` 增加 `headings`/`page_links`/`tables`、三个 `*_truncated` 及
  `canonical_url`/`description`/`og_title`。页面没有这些结构时整组键不出现，普通页响应体积不变
  （上限常量 `reader.py:315-322`，产物 `:579`/`:608`/`:641`/`:677`，注入 `:10280`）。
- 新增 GitHub 适配器（不 clone、不起浏览器）：默认只列一层，`ref` 先解析成 commit SHA，再发
  `git/trees/<sha>` 与 `contents/<path>?ref=<sha>` 共 2 次请求；`recursive=1` 仅在目标含“全部文件/递归/代码搜索”
  等词或 `ENVOY_GITHUB_RECURSIVE_TREE=1` 时启用，超时或触顶则降级并把原因写进 `plan_downgraded_from`；
  截断时只报 `entries_total_lower_bound` 与 `listing_capped_by_api`，不冒充全量
  （`packages/envoy-cli/src/envoy_cli/github_source.py`）。
- 路由语料与评估脚本：`tests/fixtures/routing/links.json` 60 条 / 6 类；`scripts/acceptance/route_eval.py` 的
  `gh_git` 判定改为直接调用 `hooks.inspect_prompt`（此前探测一个并不存在的导航谓词，属于虚假依赖），
  `--dry-run` 60/60 一致、`route_mismatches 0`、`unavailable []`。
- 文档：`docs/architecture/link-routing-policy.md`、`docs/acceptance/github-reader-acceptance-2026-11-01.md`、
  `docs/acceptance/site-reader-page-structure-2026-11-01.md`（静态页结构，含 3 个真实链接的 `verified` 复核）。
- 证据级别：改动为 `unit_checked`（`tests/cli` 1119 项通过；本轮新增定向 51 项——GitHub 适配器 34、页面结构 10、
  路由纪律 7；探针复算 3480.0 / `None` / 范围 `120→3600` 未变）。真实页面上 `verified` 的只有 3 个静态页结构。
  **未验证**：**未验证**：真实 ≥60 分钟视频的 ASR 续读（本机无 whisper）、扫描件/复杂版式 PDF、
  以及“只改一个时间段、复用其余片段”——ASR 检查点身份带范围（`media.py:1491-1515`），改范围即重转录；本轮只把
  重复工作量界定为 `processed_until_seconds − continuation_start_seconds` 并写进文档，未修。支持的表述仍只是
  “部分材料能续读”。

- PDF 扫描页 OCR（可选能力）：无文本层的页在读取时就地渲染为 PNG（200 dpi）再识别，识别文本按页码顺序进入正文与
  `page_spans`；失败落到 `ocr_failed` 并写 `failed_reason` 与 `coverage.unresolved`，不静默留空。渲染走可选 extra
  `pdf-render`（`pypdfium2` / Pillow），缺依赖时显式报错并给出 `pip install 'envoy-cli[pdf-render]'`；OCR 后端按
  `vision` → `paddleocr` → `rapidocr` → `tesseract` 选择，单次最多 40 页（`ENVOY_PDF_OCR_MAX_PAGES` 可覆盖），超出或
  墙钟到点记 `unprocessed` + `ocr_budget_exhausted`。本机实测：`tests/fixtures/pdf/scanned-text.pdf` 2 页全扫描 1.06 s，
  `tesseract 5.5.2` 识别出 20/21 字符，`summary.counts = {ocr: 2}`（`reader.py:6433`、`pdf_render.py:196`、`ocr.py:169`）。
- 多栏阅读顺序：文本层页按行聚类与起始 x 距聚类判断栏数，`columns >= 2` 且 `layout_score >= 0.6` 才重排，重排前后词袋
  必须一致，否则保留流式顺序；门槛是 ≥600 字符（`ENVOY_PDF_LAYOUT=off` 可关）。本机实测：三栏夹具 1084 字符 →
  `columns=3, layout_score=1.0`；合成双栏长页 1410 字符 → `columns=2, lines_reordered=true`，重排后先左栏后右栏。
  仓库自带 `two-column.pdf` 每页仅 129 字符，低于门槛，仍走流式，不作为双栏证据（`reader.py:6658`、`pdf_layout.py:203`）。
- 逐页证据 `envoy.page-evidence/1`：`coverage.modalities.text.details.page_evidence` 给出 `page_count` / `window` /
  `indexed_page_count` / `pages` / `pages_truncated` / `summary`；每页含 `status`、`extraction_mode`、`chars`、
  `text_sha256`、`reading_order`、`layout`、`ocr`、`citation`、`flags`。`pages` 最多 200 条、按页码升序，截断时
  `pages_truncated=true`；`summary.counts` 与各区域页码清单按整个窗口统计，不受 `pages` 截断影响。只有 PDF 源带该键，
  非 PDF 源的 `details` 不含（`reader.py:6734`、`:6252-6253`；`tests/cli/test_pdf_evidence.py` 13 项通过）。
- 验收与证据级别：新增 `docs/acceptance/pdf-page-evidence-2026-11-02.md`；本轮改动为 `unit_checked`（离线合成夹具与直接
  调用 `_pdf_page_evidence`）。`verified` 只有本机后端探测：`render_backend_status()` 可用（`pypdfium2 5.14.0`）、
  `tesseract 5.5.2` 可用；`vision` / `paddleocr` / `rapidocr` 与 `pdftoppm` / `mutool` 未安装，均 `not_run`。
  **未验证**：真实公开 PDF、>1000 页真实大文件、旋转/竖排文字、表格结构重建、加密文件与表单、扫描页版式分析。
  支持的表述是“部分 PDF 的扫描页可识别、部分双栏页阅读顺序已修正”。
- 正文渲染不再被截断：此前的旧协议回包把整份 JSON 原样放进 `content`，撞上宿主的工具结果上限后正文被切在中间，
  而覆盖信息仍声称“全文已交付”。现在 `content` 一律渲染为可读文本并有保底预算——正文 ≤ 24,000 字符时整篇渲染
  （字符余量按块数计：`_MATERIAL_CHROME_ROOM` / `_MATERIAL_BLOCK_LINE_ROOM`，`mcp.py:951`），超过上限才截断，
  且必须同时给出截断说明和可用的 `offset`，不再出现“切了却报完整”。实测 Magpie 那篇 9,631 字符文章：旧回包
  39,103 字符原始 JSON（一次调用合计 78,206 字符），新回包 14,291 字符渲染文本，末句与原文一致；legacy 会话与
  `2026-07-28` 元数据两条协议路径字节一致。
- 续读链路实测：26,031 字符文章在 12,000 预算下首读交付 11,978 字符并给 `next_offset`，两次 `envoy_expand`
  接着取回 11,987 / 2,064 字符，拼接覆盖全文（含埋在中段的“数值一览”“准确率”两节），无丢失。
- 触发条件改为可数：`## Decide before you call` 增加数值门槛——一次普通抓取拿到 ≥800 字符正文就直接用并停止；
  只有正文 <200 字符、出现 challenge/JS/登录字样、文档或媒体扩展名、需要 cookie/滚动/渲染壳，或答案要跨轮保留
  （`envoy_expand` / `envoy_search` / `envoy_replay` / 视频帧 / 音频转录）才升级到 `envoy_read`。三份手同步副本与
  DSH 生成副本一致；`tests/cli/test_routing_discipline.py` 增加数值门槛守卫（8 项通过）。这是提示词契约，
  不是运行时拦截：宿主仍可自行决定调用。

- 依赖安全更新：`pypdf` 5.1.0 → 6.21.4（`backend/requirements.txt` 与 `packages/envoy-cli/pyproject.toml` 的
  `>=6.21.4,<7`）、`cryptography` 44.0.1 → 50.0.0、`python-multipart` 0.0.20 → 0.0.31、`pytest` 8.4.1 → 9.0.3；
  前端 `postcss` 8.5.23，并给 `brace-expansion@^1.1.0` 加 `overrides`。按 OSV 对 15 个固定版本逐条核对，后端
  **0 条**；前端剩 18 条仅落在 eslint/minimatch/rimraf 开发链上的 moderate，除跨大版本换工具外无解，本次不动。
- 仓库卫生：把 `DEV/` 与 `docs/` 下 17 个文件里残留的 51 处本机绝对路径改写成 `$HOME` 写法；发布前巡检
  未发现凭据、token 或私钥。这些是 `419969f` 清理时漏掉的部分。

### English

- Material checkpoints move to v2: a media material records ten fields (`kind`, `total_seconds`,
  `processed_seconds`, `completed_seconds`, `transcription_status`, `transcript_source`,
  `continuation_start_seconds`, `unprocessed_seconds`, `downloaded_bytes`, `media_calls`), and
  `processed_seconds` is the **maximum** of `processed_until_seconds`, `transcript_processed_until_seconds`,
  `transcript_delivered_until_seconds` and the ends of the audio `sampled_ranges` (`long_task.py:433-443`).
  Reading only the delivered key let a 120 s transcript of a 3600 s video count as finished — the defect fixed here.
- Whether a material is done is decided by functions, not by the state word: new `media_pending()` (union of three
  independent signals, `long_task.py:296-314`), `remaining_seconds()` (`None`, not the whole duration, for a
  subtitle-only video, `long_task.py:316-333`), `resume_kind()` and `is_finished()`; `overall_state()` marks a task
  `COMPLETED` when every material `is_finished()`, so a task can be `completed` while a material's `state` still reads
  `partial` from its last receipt. The two levels are deliberate; callers must call the functions. `with_delivery`
  also downgrades a completed material that still has unprocessed seconds (`long_task.py:517-523`).
- v1 checkpoints still load (`SUPPORTED_CHECKPOINT_VERSIONS = (1, 2)`, `long_task.py:36-38`): v1 has no media fields,
  so they load as unknown — not written back, never treated as zero.
- `get` / `next` / `list` gain derived view keys `kind`, `media` (8 keys), `remaining_seconds`, `is_finished`,
  `resume_kind` (`packages/envoy-cli/src/envoy_cli/tasks.py:116-136`); the stored record does not contain them.
- Four receipt-shape fixtures plus a guard test that fails unless regeneration is byte-identical; their
  `_provenance` says `kind: captured_shape` / `signal: synthetic` — shapes captured by monkeypatching, not deliveries.
- Docs: `docs/architecture/long-task-checkpoint-v2.md` (protocol and two-level state, `unit_checked`),
  `docs/acceptance/long-video-acceptance-2026-11-01.md` (all seven scenarios `not_run`, with exact commands and
  missing prerequisites) and `docs/experiments/long-task-metrics-2026-11-01.md` (a per-stage funnel replacing the
  57-link total rate).
- Routing narrows to “fetch it yourself first, come to Envoy only when that fails”: the `envoy_read` tool description
  and the SKILL metadata now say “read what the host cannot get itself”, and a `## Decide before you call` table
  sends GitHub subpages and short static pages back to the host fetch. All three hand-synced copies match the
  generated DSH copy.
- Structured static-page reading: `blocks` gain heading blocks (`blk-heading-NNNN`, `locator.selector` `h1`–`h6` plus
  `#anchor`, `parent_id` pointing at the enclosing heading, first heading at `blk-title`) and table blocks
  (`blk-table-NNNN`, `columns`/`rows`/`caption`); `coverage.modalities.text.details` gains `headings`, `page_links`,
  `tables`, three `*_truncated` flags and `canonical_url`/`description`/`og_title`. A page without that structure omits
  the whole key set, so a plain page keeps its old response size (`reader.py:315-322` caps, `:579`/`:608`/`:641`/`:677`
  emitters, `:10280` injection).
- New GitHub adapter (no clone, no browser): one-level listing by default, `ref` resolved to a commit SHA first, then
  `git/trees/<sha>` plus `contents/<path>?ref=<sha>` — two requests. `recursive=1` only when the goal mentions all
  files / recursion / code search or `ENVOY_GITHUB_RECURSIVE_TREE=1` is set; a timeout or cap downgrades the plan and
  records the reason in `plan_downgraded_from`; truncation reports `entries_total_lower_bound` and
  `listing_capped_by_api` instead of claiming a full listing (`packages/envoy-cli/src/envoy_cli/github_source.py`).
- Routing corpus and evaluator: `tests/fixtures/routing/links.json` (60 links, 6 categories); `route_eval.py` now calls
  `hooks.inspect_prompt` for its `gh_git` verdict instead of probing a navigation predicate that never existed —
  `--dry-run` matches 60/60 with `route_mismatches 0` and `unavailable []`.
- Docs: `docs/architecture/link-routing-policy.md`, `docs/acceptance/github-reader-acceptance-2026-11-01.md` and
  `docs/acceptance/site-reader-page-structure-2026-11-01.md` (three real links re-checked there).
- Evidence: `unit_checked` (1119 `tests/cli` tests pass plus 51 new targeted tests — 34 GitHub adapter, 10 page
  structure, 7 routing discipline; the probe still prints 3480.0 / `None` / range `120→3600`). Only three real static
  pages are `verified` for the structure output. the probe still prints 3480.0 /
  `None` / range `120→3600`). **Not verified**: ASR continuation on a real ≥60-minute video (no whisper locally),
  scanned or complex-layout PDFs, and “change one time range and reuse the rest” — ASR checkpoint identity is
  range-scoped (`media.py:1491-1515`), so a changed range re-transcribes; this round only bounds the duplicate work
  as `processed_until_seconds − continuation_start_seconds` and documents it. The supported claim remains that some
  materials can be continued.

- Scanned-page OCR (optional): pages with no text layer are rendered to PNG (200 dpi) in place and then recognised, and the
  recognised text enters the body and `page_spans` in page order; a failure becomes `ocr_failed` with `failed_reason` and
  `coverage.unresolved` rather than a silent blank. Rendering uses the optional `pdf-render` extra (`pypdfium2` / Pillow);
  when the dependencies are missing the read fails with an explicit error naming `pip install 'envoy-cli[pdf-render]'`.
  OCR backends are tried in the order `vision` → `paddleocr` → `rapidocr` → `tesseract`; one read OCRs at most 40 pages
  (`ENVOY_PDF_OCR_MAX_PAGES` overrides), and pages beyond that cap or past the wall-clock deadline are recorded as
  `unprocessed` + `ocr_budget_exhausted`. Measured here: `tests/fixtures/pdf/scanned-text.pdf` (2 fully scanned pages)
  took 1.06 s, `tesseract 5.5.2` recovered 20/21 characters, `summary.counts = {ocr: 2}`
  (`reader.py:6433`, `pdf_render.py:196`, `ocr.py:169`).
- Multi-column reading order: text-layer pages are clustered into lines by `y` and into columns by start-`x` gaps, and a
  page is reordered only when `columns >= 2` and `layout_score >= 0.6`; the bag of words must be identical before and
  after, otherwise the stream order is kept. The page must also carry ≥600 characters (`ENVOY_PDF_LAYOUT=off` disables
  the step). Measured here: the three-column fixture (1084 characters) gives `columns=3, layout_score=1.0`; a synthesised
  two-column page (1410 characters) gives `columns=2, lines_reordered=true` with the left column delivered before the
  right. The shipped `two-column.pdf` holds only 129 characters per page, stays below the threshold and remains stream
  order — it is not evidence for two-column reordering (`reader.py:6658`, `pdf_layout.py:203`).
- Per-page evidence `envoy.page-evidence/1`: `coverage.modalities.text.details.page_evidence` carries `page_count`,
  `window`, `indexed_page_count`, `pages`, `pages_truncated` and `summary`; each page carries `status`,
  `extraction_mode`, `chars`, `text_sha256`, `reading_order`, `layout`, `ocr`, `citation` and `flags`. `pages` holds at
  most 200 entries in ascending page order and sets `pages_truncated=true` when it drops any; `summary.counts` and the
  per-area page lists cover the whole window and are unaffected by that cap. Only PDF sources carry the key; a non-PDF
  source's `details` does not (`reader.py:6734`, `:6252-6253`; `tests/cli/test_pdf_evidence.py`, 13 tests pass).
- Acceptance and evidence: new `docs/acceptance/pdf-page-evidence-2026-11-02.md`; this round is `unit_checked` (offline
  synthetic fixtures and direct calls to `_pdf_page_evidence`). Only the local backend probe is `verified`:
  `render_backend_status()` reports `pypdfium2 5.14.0` and `tesseract 5.5.2` is present; `vision`, `paddleocr`,
  `rapidocr`, `pdftoppm` and `mutool` are absent and `not_run`. **Not verified**: real public PDFs, real files beyond
  1000 pages, rotated or vertical text, table structure reconstruction, encrypted files and forms, layout analysis on
  scanned pages. The supported claim is that the scanned pages of some PDFs can be recognised and the reading order of
  some two-column pages is corrected.
- Rendered bodies are no longer cut: the legacy response used to put the whole JSON payload into `content`, and the
  host's tool-result limit sliced the article mid-sentence while coverage still claimed full delivery. `content` is now
  always rendered text with a floor: a body of 24,000 characters or less is rendered whole (chrome room scales with the
  block count: `_MATERIAL_CHROME_ROOM` / `_MATERIAL_BLOCK_LINE_ROOM`, `mcp.py:951`), and a larger body is cut only with
  an explicit truncation notice plus a usable `offset`. Measured on the 9,631-character Magpie article: 39,103 characters
  of raw JSON before (78,206 for the call), 14,291 characters of rendered text now, final sentence intact, identical on
  the legacy session path and the `2026-07-28` metadata path.
- Continuation verified end to end: a 26,031-character article under a 12,000 budget delivers 11,978 characters with a
  `next_offset`; two `envoy_expand` rounds return 11,987 and 2,064 characters, and the concatenation covers the whole
  document including two sections buried in the middle. Nothing is lost.
- Trigger conditions became countable: `## Decide before you call` now states the threshold — 800 characters or more of
  article text from one plain fetch is the answer, stop there; escalate to `envoy_read` only on fewer than 200 characters,
  challenge/JS/login markers, a document or media extension, a need for cookies/scrolling/a rendered shell, or an answer
  that must outlive the turn (`envoy_expand` / `envoy_search` / `envoy_replay` / video frames / audio transcript). The
  three hand-synced copies and the generated DSH copy agree; `tests/cli/test_routing_discipline.py` guards the numbers
  (8 passing). This is a prompt contract, not a runtime block: the host still chooses whether to call.

- Dependency security updates: `pypdf` 5.1.0 → 6.21.4 (`backend/requirements.txt` and
  `>=6.21.4,<7` in `packages/envoy-cli/pyproject.toml`), `cryptography` 44.0.1 → 50.0.0,
  `python-multipart` 0.0.20 → 0.0.31, `pytest` 8.4.1 → 9.0.3; frontend `postcss` 8.5.23 plus an
  `overrides` entry for `brace-expansion@^1.1.0`. Checked all 15 pinned backend versions against OSV:
  **zero** alerts. The frontend keeps 18 moderate findings that only sit in the eslint/minimatch/rimraf
  dev chain and have no fix short of replacing the toolchain, so they are left alone.
- Repository hygiene: 51 leftover absolute local paths in 17 files under `DEV/` and `docs/` now read
  `$HOME/...`; the pre-release sweep found no credentials, tokens, or private keys. These were missed
  by the `419969f` cleanup.

## 0.1.38 - 2026-10-31

### 中文

- 修 `0.1.37` 的续读请求形状：`envoy_task` 的 `next` 交回的请求带着 `source_revision`，而 `envoy expand`
  的请求模型禁止这个字段，于是恢复的第一步就被 6 条校验错误拒绝（`material_id: Extra inputs are not permitted`）。
  现在请求只带 `material_id`、`offset`、`max_chars`、`max_total_response_chars` 和协议头；`source_revision`
  放在 `next` 回执的顶层，作为下次 `observed_revision` 的校验依据，恢复仍然不重下、不重新解析。
- 三份 `SKILL.md` 与 `references/protocol.md` 同步改写：revision 在回执上，不在请求里。
- 真机验收脚本新增 `task_checkpoint` 检查：`create → read → apply → next → expand → apply → next`，
  并且错 revision 必须 `blocked`。
- 证据级别：修复为 `unit_checked`（离线单测 + 本机端到端 CLI 链）；Windows 真机验收为 `verified`
  （run 41124602040，`regrevia-win`，`task_checkpoint` 通过：material 复用、偏移 248 → 892、错 revision
  返回 `source_revision_changed`，9 项检查 0 失败；另有 PowerShell 5.1 / 7 与托管干净机 job 全绿）。

### English

- Fixed the resume-request shape shipped in `0.1.37`: the request returned by `envoy_task` `next` carried
  `source_revision`, which `ExpandRequest` forbids, so the first resume step was rejected by six validation
  errors (`material_id: Extra inputs are not permitted`). The request now carries only `material_id`, `offset`,
  `max_chars`, `max_total_response_chars` and the protocol header; `source_revision` moved to the top level of the
  `next` receipt and remains the guard for `observed_revision`, so resuming still neither re-downloads nor
  re-extracts.
- All three `SKILL.md` files and `references/protocol.md` were rewritten to say the revision lives on the receipt,
  not in the request.
- The real-machine acceptance script gained a `task_checkpoint` check:
  `create → read → apply → next → expand → apply → next`, plus a mismatched revision that must come back
  `blocked`.
- Evidence: the fix is `unit_checked` (offline unit tests + an end-to-end CLI chain on this machine); the
  Windows acceptance is `verified` (run 41124602040 on `regrevia-win`: `task_checkpoint` passed with the
  material reused, offsets 248 → 892, a mismatched revision returning `source_revision_changed`, 0 failed of
  9 checks; the PowerShell 5.1, PowerShell 7 and hosted clean-machine jobs also passed).

## 0.1.37 - 2026-10-31

### 中文

- 长读现在是一条可恢复的任务，而不是一次会话：`envoy_task`（`create` / `get` / `apply` / `next` / `list`）
  只记「实际交付过的区间」，`next` 交回的请求从第一个没交付过的偏移继续，带原 `material_id` 与
  `source_revision`（该版本发出的续读请求形状有误，见 `0.1.38`），因此恢复不需要重下、也不需要重新解析材料。收到 `source_revision_changed` 或材料已过期时
  明确返回 `blocked`，不猜偏移。
- 状态落盘方式沿用 collection checkpoint：原子写、进程锁、按 revision 校验的 `apply`；
  checkpoint 里刻意不含租约、`session_id`、`expires_at`，所以换一个模型、换一个会话也能接着做完。
- 同一套逻辑有 CLI 出口 `envoy task-checkpoint --request-json <file|->`（JSON 进、JSON 出，`blocked` 退出码 2），
  未开 `full` 工具集时 MCP 不暴露 `envoy_task`。
- 证据级别：核心与 CLI 为 `unit_checked`（24 例离线单测 + 1 例 MCP bridge），
  真机 120 页 PDF 的「读 → 续读 → 换进程重放」链为 `verified`（run 41109097051，18 项检查 0 失败，
  `long_pdf_pages` 与 `resume_after_interrupt` 通过）；`envoy_task` 本身在 Windows 真机上仍是 `not_run`。

### English

- A long read is now a resumable task rather than a session: `envoy_task` (`create` / `get` / `apply` / `next` /
  `list`) records only the ranges actually delivered, and `next` hands back the request that continues from the
  first unseen offset carrying the retained `material_id` and `source_revision` (that request shape was wrong; see `0.1.38`) — so resuming neither re-downloads
  nor re-extracts the material. A moved revision or an expired material returns `blocked`; it never guesses an offset.
- State is persisted the way collection checkpoints already are: atomic write, interprocess lock, revision-checked
  `apply`. The checkpoint deliberately carries no lease, `session_id`, or `expires_at`, so another model in another
  session can finish the same task.
- The same core is reachable from the CLI as `envoy task-checkpoint --request-json <file|->` (JSON in, JSON out,
  exit 2 when blocked), and `envoy_task` stays hidden while the MCP `full` toolset is off.
- Evidence: core and CLI are `unit_checked` (24 offline unit tests + 1 MCP bridge example); the real-machine chain
  "120-page PDF read → continue → replay in a fresh process" is `verified` (run 41109097051, 0 failed of 18 checks,
  with `long_pdf_pages` and `resume_after_interrupt` passing). `envoy_task` itself remains `not_run` on Windows.

## 0.1.36 - 2026-10-30

### 中文

- 在 Envoy 自己的浏览器窗口里登录之后，`envoy read` 终于能用上这次登录：过去读取只查导入的 cookie 存储，
  登录态落在 `~/.envoy/browser-profile` 里没人看，同一个链接明明已经登录仍返回 `auth_required`。
  现在导入的 cookie 优先，为空时读该 profile 针对目标域名的会话；交接开关关闭时不打开 profile。
  实测同一 URL：开关打开 `ready`（7982 字符），关闭 `blocked`/`auth_required`。
- 未登录的 GitHub 设置页不再被当成内容页：登录表单页补标题行首锚定与独立长度上限后判为登录墙，
  返回 `blocked`/`auth_required`；带正文的正常页面不受影响。
- `envoy auth status` 的 `signed_in_sites` 改名为 `cookie_domains`：它数的是 cookie 行数，不是「已登录站点数」。

### English

- After signing in inside Envoy's own browser window, `envoy read` can finally use that session: reads consulted
  only the imported cookie store while the session lived in `~/.envoy/browser-profile`, so an already signed-in
  URL still came back `auth_required`. Imported cookies win; when there are none, reads use the profile's cookies
  for the target host, and the profile is never opened while the handoff switch is off. Measured on one URL:
  switch on gives `ready` (7982 chars), switch off gives `blocked`/`auth_required`.
- A signed-out GitHub settings page is no longer mistaken for content: the sign-in form is detected by a
  title-line anchor with its own length cap and reported as a login wall (`blocked`/`auth_required`).
- `envoy auth status` renames `signed_in_sites` to `cookie_domains`: it counts cookie rows, not signed-in sites.


### 中文

- 浏览器 profile 里能再生、也会无限长大的部分现在可以回收了：`envoy cache status` 新增 `browser_cache` 一行，
  `envoy cache prune` 只删 Chromium 的 HTTP/代码/GPU 缓存目录，cookies、登录态、Local Storage 一律不动；
  浏览器正在运行时整体跳过。本机实测 858 MB 的 profile 里 837 MB 是这类缓存，回收耗时 3.6 秒，之后 cookies 与登录数据仍在原处。
- 远程 PDF 下载中途断流不再从头再来：已落盘的字节让下一次尝试只请求缺失的尾部（`Range: bytes=<size>-`）；
  服务器不支持 Range、返回 416、或 `Content-Range` 与本地文件对不上，这三种情况都退回整份重下，字节上限仍按总量算。
  补 5 例单测（截断后续传、无视 Range 重下、区间不符不拼接、416 从零开始、续传仍守 `max_download_bytes`）。
- 只调 `max_response_chars` 的调用方（CLI 直传请求、第三方 SDK 也一样）不会再被
  「总预算必须 ≥ 单次预算」卡在校验上：没显式给总预算就自动抬到同值，显式给了仍按旧规则判。
  补两例单测；0.1.31 wheel 隔离安装后 MCP 读 500 页 PDF 仍是 500 页 / 51892 字符 / 0.19 秒。
- 长 PDF 续读一次交一窗，而不是一页：`envoy_expand` 把还能装进本次响应的页一起给出，
  `expansion_rounds` 按一次回答计 1；500 页样本默认预算下 1 次读 + 3 次续读、0.52 秒读完。
- 调用方把 `max_response_chars` 调到 48k 以上不再被总预算卡住校验：未显式给总预算时自动抬到同值，
  显式给的与小于 48k 的旧行为都不变；一份 500 页 PDF 可以一次读到全文（51892/52890 字符，0.26 秒）。
- 复用已存材料读 PDF 时，`continuation_available` 不再配一个空的 `next_offset`。
- B 站空间候选的标题取自封面 `img[alt]`，不再是「167.5万 3992 00:19」这类统计条；
  `creator`/`duration_seconds` 一并修正，被 412 挡住时补一句登录/导入 cookie 的下一步。
- Windows 上「仅自己可读」原来等于没设：`os.chmod(0o600)` 在 NTFS 上不生效，开关配置与导入的 cookie 存储改为用 `icacls` 断继承、只授权当前账户（POSIX 仍是 0600/0700，有单测覆盖两种平台）。
- 发版不再因为一次红灯 CI 把版本永久卡住：标签不存在时，即使包版本未变也会补发。
- 没有任何 Python 的 Windows 机器上的完整安装修好了：自取的 `uv.exe` 不再放进 venv 目标目录、也不会被「清理半成品运行目录」删掉，缓存改到 `%LOCALAPPDATA%\envoy-dsh\tools\uv`（可用 `ENVOY_UV_HOME` 指定）；托管干净机的 0.1.27 / 0.1.28 验收依次死在这两步。
- A speech model download no longer waits forever: one download is capped at 10 minutes by default,
  keeps the resumable partial file and exits with a retry instruction; on slow links it prints
  downloaded/total, rate and remaining time roughly every 8 seconds (`ENVOY_ASR_DOWNLOAD_SECONDS`
  overrides the cap). The Windows self-hosted acceptance used to be killed by its 60-minute timeout
  exactly here: that machine got about 130 KB/s from the model source, i.e. 18 minutes for the 145 MB
  `base` model while only 12 minutes of the job budget were left when the download started.
- A red CI run no longer strands a version: when the tag is missing, the release is retried even though the package version did not change.
- Full install on a Windows machine with no Python works: the fetched `uv.exe` no longer lands inside the venv target and is no longer wiped with a half-written runtime; it is cached under `%LOCALAPPDATA%\envoy-dsh\tools\uv` (override with `ENVOY_UV_HOME`).
- 完整安装不再要求机器上先有 `uv`：缺了就由 Envoy 自己下载官方发布的二进制、按它的 SHA-256 校验后放进 `%LOCALAPPDATA%\envoy-dsh\tools\uv`，`envoy asr install --model base` 因此在干净机器上也能装好。
- 语音模型下载不再无限等：单次下载默认最多 10 分钟，超时保留断点文件、按可续跑的方式报错，
  慢链路上每约 8 秒报一次「已下/总量、速率、预计剩余」（`ENVOY_ASR_DOWNLOAD_SECONDS` 可调）。
  Windows 自托管验收从前就是被这一步按 60 分钟超时杀掉的：那台机器从模型源约 130 KB/s，
  145 MB 的 `base` 要 18 分钟，而下载开始时 job 预算只剩 12 分钟，旧代码没有单次下载上限。
- Windows 验收可以只验一档：`scripts/windows/acceptance.ps1` 新增 `-Profile`，
  Actions 里新增 `profile` 输入，装完用 `envoy doctor --json` 断言这一档到底装了什么
  （A8：`minimal` 无浏览器无转写引擎、`standard` 浏览器就绪、`full` 两者都在）。
- 长 PDF 按窗口读：超过 500 页不再整份判错，`page_start`/`page_end` 一次读一段，
  报告里给 `page_window` 与 `not_processed_ranges`，并说明下一段该传什么参数
  （700 页样本连读两段即可覆盖全篇）。
- 长视频/长音频先转写一段：ASR 每个窗口单独用 FFmpeg 解码 60 秒，不再把整段音频
  读进内存——21.7 分钟样本实测峰值 51.6 MB（整份解码 516.9 MB），预算用完返回
  `partial` + `next_seconds`，下一轮从该点续跑。
- 网页正文里讨论「验证码/安全验证」不再被误判为风控页：整页超过 400 字时不看正文
  标记，只用标题判定（GitHub Release 页此前被误报 `challenge_required`，现在正常读）。
- 读不到的链接不再白等：连接预算从「直连 20 秒 + 代理 20 秒」降到「10 秒 + 6 秒」。
- 页面打不开但站点公共接口有正文时照样给出内容：短正文留作最后兜底，报告里标
  `page_unreachable`（Hacker News 薄条目从 45 秒报错变成 18 秒读到 187 字）。
- 文档链接直接读成正文：`.docx` / `.pptx` / `.epub` / `.odt` 用标准库解包取文本，
  安装体积不变；普通 `.zip` 不会被误当文档（实测 docx 链接 8952 字、EPUB 11412 字）。
- 表格和富文本链接也直接读：`.xlsx` / `.xlsm` / `.ods` 按工作表还原成「A | B | C」行，
  `.rtf` 去掉控制字取正文（中文按 `\u` 还原）；公开 xlsx 样本实测 15 列财务数据、
  全篇 96109 字。旧的 `.doc` / `.xls` / `.ppt` 会直接提示「另存为 .docx/.xlsx 再读」。
- YouTube 播放列表可用 `envoy_discover` 枚举（只取元数据，不下载媒体）。
- 播放列表/合集链接（YouTube `playlist`、B站 `list`/`medialist`、合集与系列）不再被当普通页渲染，
  直接回「给单条链接或用 envoy_discover 枚举」。
- Office 模板与宏格式（`.dotx/.dotm/.xltx/.xltm/.potx/.potm/.ppsx/.ppsm`）按同构 OOXML 直接读，
  宏不执行。
- B站合集（`collectiondetail?sid=`）与系列（`seriesdetail?sid=`）链接可直接做集合发现，
  不再要求改传作者主页链接。
- B站多P 视频的 `?p=N` 不再被归一化成同一个候选，分P 各自成项、不再互相去重。
- Apple iWork（`.pages`/`.numbers`/`.key`）与 `.xlsb` 不再给含糊报错，
  直接提示导出/另存为 `.docx`/`.xlsx`/`.pptx` 或 PDF 再读。
- 长 PDF 链接走完整读取链路时按页窗口取，续读窗口互不重取正文；
  声明体积超过 64 MiB 的 PDF 不下载正文直接拒绝。
- 被当成二进制附件（`application/octet-stream`）下发的纯文本不再被拒绝：
  小体积文本按 UTF-8 / GB18030 嗅探后照常读取，含 NUL 或大文件仍判为二进制。
- `.tsv` 链接按制表符原样读成文本；OneDrive 分享链接（`1drv.ms` / `onedrive.live.com`）
  补 `download=1` 取原始文件。
- 分享链接直接读正文：`drive.google.com/file/d/<id>/view` 换成下载地址，
  `docs.google.com` 的文档 / 表格 / 幻灯片换成对应导出格式，Dropbox 链接补 `dl=1`；
  按原样抓只会拿到 JS 外壳。
- 安装完整性用 `envoy doctor` 判定，不再只看命令退出码：选了 `standard`/`full`
  却拿不到 Chromium 或 Whisper 模型时，安装以非零退出并说明补救命令，
  不会留下「装好了、第一次用视频再下 140 MB」；
  离线安装检查覆盖这两种结果（12/12）。
- 需要登录时可以把认证交给用户，默认关闭：`envoy auth handoff on|status|off`（或
  一次性 `ENVOY_CREDENTIAL_HANDOFF=1`）。关着时 `envoy_auth` 不出现在工具列表里，
  读到的登录墙只给「用户在终端自己登录」一条路，已导入的会话也不会被自动使用。
- 打开后多一条更快的路：`envoy_auth` 用 `action: "import"` 加 `browser: "chrome"`
  （Edge/Brave/Vivaldi/Chromium/Safari 同）直接把用户本机浏览器里该站点的会话
  复制进 Envoy 的本地存储，不用终端、不用扫码；开着开关时静态 `envoy_read` 也会
  带上该站点的 cookie，登录墙页面不启动浏览器就能读。
- 凭据只在本机：cookie 存 `~/.envoy/imported-cookies.json`（0600、原子替换），
  开关存 `~/.envoy/config.json`（0600、目录 0700），工具返回里只有数量、域名和
  cookie 名，值不出现、不入日志、不上传（有测试驱动 401 读取并断言值不在结果里）。
- 插件市场介绍重写：开头直接说覆盖哪些平台（小红书笔记、抖音与 B 站视频、微信公众号文章，
  连同文章 / PDF / 音频）和产出什么（可引用的 Markdown，进知识库或 wiki），
  列表卡片只渲染前 160 字符，所以平台与产物放在最前；60 轮 A/B、123 条真实链接的测量数字留在后面，
  A/B 的探索性注脚照旧保留。npm 包的 description 同步成同一版。

### English

- The part of the browser profile that is regenerable — and grew without limit — is reclaimable now:
  `envoy cache status` reports a `browser_cache` row and `envoy cache prune` deletes only Chromium's
  HTTP, code and GPU cache directories, leaving cookies, logins and local storage alone, and skips the
  whole profile while a browser is running on it. Measured here: 837 MB of an 858 MB profile, 3.6 s to
  reclaim, with the stored cookies and login data still in place afterwards.
- A remote PDF download that dies mid-body no longer starts over: the bytes already on disk make the
  next attempt request only the missing tail (`Range: bytes=<size>-`). A server that ignores the range,
  answers 416, or returns a `Content-Range` that does not match the local file all fall back to a full
  download, and the byte cap still counts the whole document. Five new tests cover truncation and resume,
  an ignored range, a mismatched range, a 416 restart, and the cap across a resumed download.
- A caller that only raises `max_response_chars` (a raw CLI request, a third-party SDK) is no longer
  rejected by the "cumulative budget must be at least the reply budget" check: an omitted cumulative
  budget is lifted to match, while an explicit smaller one is still rejected. Two unit tests cover it;
  the 0.1.31 wheel, installed in isolation, still reads a 500-page PDF as 500 pages / 51892 chars / 0.19 s.
- A long PDF continues by a window of pages per expand instead of one page: everything that still fits the
  response is handed over at once, and `expansion_rounds` counts one answer as one round (500-page sample:
  1 read + 3 expands, 0.52 s under the default budget).
- Raising `max_response_chars` past 48k is no longer rejected: the total budget is derived from it when the
  caller did not pass one, while an explicit total and budgets under 48k keep the old behaviour (a 500-page
  PDF reads in one call, 51892/52890 chars, 0.26 s).
- Reusing a stored PDF material now reports a real continuation offset instead of a null one.
- Bilibili space candidates take the title from the cover `img[alt]` instead of the statistics strip, fix
  `creator`/`duration_seconds`, and a 412 block now points at the sign-in or cookie-import next step.
- "Owner-only" was a no-op on Windows: `os.chmod(0o600)` does nothing on NTFS,
  so the switch config and the imported cookie store now break ACL inheritance
  with `icacls` and grant only the running account (POSIX keeps 0600/0700; unit
  tests cover both paths).
- A full install no longer needs `uv` to exist first: Envoy downloads the official
  binary, verifies its published SHA-256, and keeps it in its own tools cache, so
  `envoy asr install --model base` also works on a clean machine.
- Windows acceptance can now verify one install profile on its own: `acceptance.ps1`
  takes `-Profile`, the workflow takes a `profile` input, and the run asserts what that
  profile provisioned through `envoy doctor --json` (check A8).
- Long PDFs are read in page windows: past 500 pages a read no longer fails as a whole;
  `page_start`/`page_end` cover one window, and the report carries `page_window` plus
  `not_processed_ranges` so the next call knows what to ask for.
- Long recordings transcribe window by window: each 60 s window is decoded by FFmpeg on
  its own instead of loading the whole file (51.6 MB peak vs 516.9 MB on a 21.7-minute
  sample), and an exhausted budget returns `partial` with `next_seconds` to resume from.
- A page that merely mentions a captcha is no longer reported as a challenge: when the
  body is longer than 400 characters only the title decides (GitHub release pages were
  being misreported as `challenge_required`).
- An unreachable link no longer burns the budget on connects: the per-attempt budget
  drops from 20 s direct plus 20 s proxy to 10 s plus 6 s.
- When a page cannot be opened but the site's public endpoint still has text, that text
  is the answer: short answers are kept as a last resort and flagged with
  `page_unreachable` (a thin Hacker News item went from a 45 s error to 187 characters
  in 18 s).
- Document links now read as text: `.docx`, `.pptx`, `.epub` and `.odt` are unpacked with
  the standard library only, so the install stays the same size; a plain `.zip` is not
  mistaken for a document (measured: 8952 characters from a .docx link, 11412 from an
  EPUB).
- Spreadsheets and rich text now read too: `.xlsx`/`.xlsm`/`.ods` come back as
  `A | B | C` rows per worksheet and `.rtf` is reduced to its text (CJK restored from
  `\u`), measured against a public xlsx sample with 15 columns and 96109 characters.
  Legacy `.doc`/`.xls`/`.ppt` files answer with "save it as .docx/.xlsx".
- A YouTube playlist is enumerable through `envoy_discover` (metadata only, no media download).
- Playlist and collection links (YouTube `playlist`, Bilibili `list`/`medialist`, collections
  and series) are no longer rendered as a page; the answer names the next step instead.
- Office templates and macro-enabled formats (`.dotx/.dotm/.xltx/.xltm/.potx/.potm/.ppsx/.ppsm`)
  are read as the same OOXML structure they are; macros are never executed.
- Bilibili collection (`collectiondetail?sid=`) and series (`seriesdetail?sid=`) links
  are discovered directly, without rewriting them to the creator space URL.
- Each part of a multi-part Bilibili video (`?p=N`) is now its own candidate instead
  of collapsing into one deduplicated entry.
- Apple iWork files (`.pages`/`.numbers`/`.key`) and `.xlsb` answer with a concrete
  conversion hint instead of a generic binary-content error.
- A long PDF link is read one page window at a time through the real fetch path,
  and a PDF that declares more than 64 MiB is refused before its body is read.
- Plain text served as a binary attachment (`application/octet-stream`) is read
  again: a small body is sniffed as UTF-8/GB18030 text, while NUL bytes and
  large downloads stay classified as binary.
- `.tsv` links read as text with their tabs intact, and OneDrive share links
  (`1drv.ms`, `onedrive.live.com`) ask for `download=1` to get the file itself.
- Share links read as content: a `drive.google.com/file/d/<id>/view` link asks for
  the download endpoint, `docs.google.com` documents/sheets/slides ask for their
  export format, and Dropbox links get `dl=1`; fetched as written they return a
  JavaScript shell.
- Install completeness is judged by `envoy doctor`, not by a command's exit
  code: a `standard`/`full` run that ends without Chromium or the Whisper model
  now exits non-zero and names the repair, instead of leaving the download for
  the first video. The offline installer check covers both outcomes (12/12).
- Sign-in can be handed to the user, and it ships off: `envoy auth handoff on|status|off`
  (or `ENVOY_CREDENTIAL_HANDOFF=1` for one shell). While it is off `envoy_auth` is not
  advertised, a blocked read offers only the terminal sign-in, and a stored session is
  never attached.
- With it on there is a faster route: `envoy_auth` with `action: "import"` and
  `browser: "chrome"` (also edge, brave, vivaldi, chromium, safari) copies that site's
  session out of the user's own local browser into Envoy's store — no terminal, no QR
  scan — and an enabled static `envoy_read` attaches the same cookies, so a gated page
  reads without launching a browser.
- Credentials stay on the machine: cookies live in `~/.envoy/imported-cookies.json`
  (0600, atomic replace), the switch in `~/.envoy/config.json` (0600, directory 0700),
  and tool output carries counts, domains, and cookie names only — never values, which
  a test drives through a 401 read to prove absent from the result.
- Rewrote the marketplace and npm description: it now opens with the platforms it covers
  (Xiaohongshu notes, Douyin and Bilibili videos, WeChat official posts, plus articles, PDFs
  and audio) and what they become (citable Markdown for a wiki or knowledge base). The list card
  renders only the first 160 characters, so platforms and outcomes come first and the 60-turn
  A/B plus the 123-live-link numbers follow, still labelled exploratory.


## 0.1.27

- 完整安装时如果机器上没有 `uv`，Envoy 自己下好它（按官方发布包的 SHA-256 校验，存进 Envoy 的 tools 缓存（0.1.29 起位置见上）），ASR 模型因此不再需要用户先装工具链——GitHub 托管干净机上 `envoy asr install --model base` 因缺 uv 而失败的路径已修。
- YouTube 播放列表可用 `envoy_discover` 枚举（只取元数据，不下载媒体）。
## 0.1.27

- A full install no longer needs `uv` to be present first: Envoy downloads the official binary once, verifies its published SHA-256, and keeps it in Envoy's tools cache (relocated in 0.1.29), so `envoy asr install --model base` works on a clean machine.
- A YouTube playlist is enumerable through `envoy_discover` (metadata only, no media download).

## 0.1.26 - 2026-10-28

### 中文

- 升级不再涨盘：Playwright 每次升级都下新版本浏览器、从不删旧的（本机实测积压
  5 份、714.8 MB），`envoy browser setup` 装完现在会删掉被替换掉的旧版本；
  新增 `envoy browser prune [--dry-run] [--json]` 手动回收，只认
  `<家族>-<数字>` 目录名，其它内容不动。
- 安装档位：安装脚本新增 `--profile minimal|standard|full`（`ENVOY_PROFILE`
  同义），默认 `full` 且是推荐档。`minimal` 只装 runtime（实测 178 MB），
  `standard` 加 Chromium（实测 683 MB，读抖音/视频页），`full` 再加 Whisper
  `base`（权重约 140 MB + 依赖）并预取，装完即可离线转写——默认档不再有任何
  「首次使用才下载」的能力。`ENVOY_SETUP_BROWSER`/`ENVOY_SETUP_MEDIA` 仍可单独
  覆盖某一步（CI 场景），`ENVOY_ASR_MODEL` 换 `full` 预取的模型；补档只需重跑
  安装脚本，provision 两步都是幂等的。

### English

- Setup no longer grows the disk: a Playwright upgrade used to leave the previous
  browser behind forever (5 directories / 714.8 MB measured on this machine);
  `envoy browser setup` now removes superseded versions and
  `envoy browser prune [--dry-run] [--json]` reclaims them by hand, touching only
  `<family>-<number>` directories.
- Install profiles: `--profile minimal|standard|full` (or `ENVOY_PROFILE`),
  default and recommended `full`. `minimal` is runtime only (178 MB measured),
  `standard` adds Chromium (683 MB measured, needed for video pages), `full` also
  pre-fetches Whisper `base` (about 140 MB of weights plus deps), so the default
  install downloads nothing on first use. `ENVOY_SETUP_BROWSER` /
  `ENVOY_SETUP_MEDIA` still override one step (CI), `ENVOY_ASR_MODEL` picks the
  model `full` fetches, and re-running the installer upgrades a profile in place.


- 安装后自检：`envoy doctor` 新增 `runtime` 一行，显示当前运行的 `envoy` 是否就是
  安装时固定在 `~/.envoy/runtime-path` 的那份，并对未固定 / 固定文件已消失 /
  PATH 里另有旧 `envoy`（`shadowed`）各给一条修复动作；`doctor --json` 同步给出
  `runtime.install`。
- 安装收尾：`install.sh` 与 `install.ps1` 装完打印浏览器状态和安装状态，非 `pinned`
  时点名 PATH 实际指向哪里；Windows 安装用法并入 `INSTALL.md`。
- 读取判定稳定：同一个链接是「不是公网地址」还是「域名解析不出来」，现在由
  一次解析给出结论并在本次读取内复用，不再解析两次——两次之间 DNS 抖一下，
  报错码就可能从 `source_unavailable` 翻成 `network_error`（或反过来）。

- 安装源可覆盖：`install.sh` 与 `install.ps1` 的四处下载都走 `ENVOY_RELEASES_BASE`（清单地址另有
  `ENVOY_MANIFEST_URL`），镜像/本地目录按 `v<版本>/` 放产物与 `SHA256SUMS` 即可，默认仍是公开路径。
  `scripts/check_installer_e2e_local.sh` 在 `127.0.0.1` 上真跑一遍「解析版本 → 下载 → 校验摘要 → 解包」，
  再确认 `ENVOY_DRY_RUN=1` 只打印计划不落盘、篡改摘要会中止安装。
- 装前校验管到实验计划：`verify_delivery.py` 多查一项 `EXPERIMENT-PLAN.json` —— schema、条目 id
  唯一、状态合法，`passed`/`failed` 必须带 `evidence` 与 `observed_at`，`not_run` 不许夹带证据；
  预览包之前根本没带这份计划，已补上。
- 预演不落盘：`ENVOY_DRY_RUN=1` 原来会在 `ensure_runtime` 里把选中的 `envoy` 真的 pin 到
  `~/.envoy/runtime-path`；预演现在连这一步都只打印 `  + pin …`，`mcp` 分支也不再写模板文件。
- 安装可换仓库：`install.sh` 与 `install.ps1` 的清单地址、发布根、插件市场地址都由 `ENVOY_REPO` 推出
  （默认 `regrevia/Envoy`），fork 或内网镜像仓库不必再改脚本；README 中/英同步说明。
- 快速失败：连接级失败（拒绝连接、连接超时、代理不可用）不再在同一个出口上
  连试三次——每次都要重新付一次连接超时。出口仍按 `proxy_plan()` 逐个尝试。
  实测不可达页面（reuters.com）单行从 `77.4 s` 降到 `25.9 s`，结论与错误码不变。
- 适配：`podcasts.apple.com`、`open.spotify.com`、`docs.anthropic.com`、
  `infoq.cn`、`engadget.com`、`php.net`、`theverge.com` 提升为 supported
  （均以实测出正文为前提）。非 http(s) scheme（`mailto:` / `ftp:` / `file:` 等）
  与 `x.com` / `twitter.com`、微信首页改判 unsupported：宿主要求「别调用工具、
  走原生能力」，不再白付一次读。
- 语料：第 19 轮补 3 行、第 20 轮补 5 行、第 21 轮补 5 行，声明 138 行；最近一轮
  实跑 123 行、可用 `99 = 80.5%`（同组成 118 行子集 `94 = 79.7%`，可达口径
  `99/107 = 92.5%`，两轮稳定口径 `92/118 = 78.0%`）。
- 度量修正：`classify()` 原先用 200 字硬下限判可用，整页交付但只有 170 字的
  `example.com` 被误记为 empty；现在「交付 ≥40 字且整页不超过交付量 2 倍」按短页
  计可用，`total_chars >= 1000` 的截断分支保留。
- Skill：长视频 / 播客要在同一次调用里显式抬高 `budget.max_work_seconds`
  （短集 300、长录音到 900），而不是超时后重读一遍。
- 实验记录：`record_experiment.py` 把一条实测结果连同证据行和观测数字写进
  `EXPERIMENT-PLAN.json`；没有证据的「通过 / 失败」写不进去，跑过的条目也不会
  被悄悄改回 `not_run`，计划级状态跟着条目重算。不带 `--write` 只干跑。
- 安装包校验：`install.sh` 下载后核对 `SHA256SUMS`，取不到清单或机器上没有
  `shasum`/`sha256sum` 时各打一行说明；清单拿到了却没有该文件条目就直接失败，
  不再像以前那样静默跳过；`install.ps1` 侧也改成同样的两条分支，两平台对
  「不可达」与「缺条目」给一样的反应。
- 安装源可覆盖：`ENVOY_RELEASES_BASE` 与 `ENVOY_MANIFEST_URL` 让镜像或本地目录
  按同样布局（`v<版本>/` + 清单）提供安装包，默认值仍是公开路径，`install.sh` 与 `install.ps1` 的
  四处下载全部走同一个根（Windows 侧同名变量）。`scripts/check_installer_e2e_local.sh` 在 127.0.0.1 上
  起一个镜像，完整跑「解析版本 → 下载 → 校验摘要 → 解包」，并把摘要改错验证它会
  真的停下：不进公网、不装运行时 wheel。


- Post-install self-check: `envoy doctor` gains a `runtime` line that says whether
  the running `envoy` is the one pinned at `~/.envoy/runtime-path`, with one
  repair action for unpinned, stale-pin, and shadowed-by-PATH installs;
  `doctor --json` exposes the same data under `runtime.install`.
- Installer epilogue: `install.sh` and `install.ps1` now print the browser state
  and the install state, naming where `PATH` actually points when it is not the
  pinned runtime; the Windows usage lives in `INSTALL.md`.
- Stable URL verdict: whether a link is a non-public address or a host name that
  does not resolve is now decided by one lookup and reused for the whole read
  attempt. Two lookups moments apart could disagree and flip the reported code
  between `source_unavailable` and `network_error`.

- Fast fail: connect-level failures (refused, connect timeout, unusable proxy) are
  no longer retried three times on the same exit; each retry paid a fresh connect
  timeout. Planned exits are still tried in order. Measured on an unreachable page
  (reuters.com): one row drops from `77.4 s` to `25.9 s` with the same verdict.
- Support: `podcasts.apple.com`, `open.spotify.com`, `docs.anthropic.com`,
  `infoq.cn`, `engadget.com`, `php.net` and `theverge.com` become supported
  (each one measured delivering text first). Non-HTTP(S) schemes (`mailto:`,
  `ftp:`, `file:`, ...), `x.com` / `twitter.com` and the WeChat home page now
  report unsupported, so the host skips the tool call and uses its native
  reader instead of paying for a read that cannot succeed.
- Corpus: 3 rows added in round 19, 5 in round 20 and 5 in round 21; 138 declared.
  The latest round measured 123 rows, usable `99 = 80.5%` (same-composition
  118-row subset `94 = 79.7%`, reachable denominator `99/107 = 92.5%`, and a
  two-round stable measure of `92/118 = 78.0%`).
- Measurement fix: `classify()` used a flat 200-character floor, so
  `example.com` (whole page delivered, 170 characters) was recorded as empty;
  a page delivered in full with at least 40 characters now counts as usable,
  while the `total_chars >= 1000` truncation branch stays.
- Skill: a long video or podcast should raise `budget.max_work_seconds` in the
  same call (300 for a short episode, up to 900 for a long recording) instead of
  re-reading after the budget timeout.

- Experiment record: `record_experiment.py` writes one measured result, its
  evidence line and the observed numbers into `EXPERIMENT-PLAN.json`. A
  pass or fail without evidence is refused, an entry that already ran cannot
  be quietly turned back into `not_run`, and the plan-level status is
  recomputed from the entries. Without `--write` it only prints the change.

- Installer checksum: `install.sh` verifies `SHA256SUMS` after downloading and now
  says so when the list is unreachable or no `shasum`/`sha256sum` exists; a
  reachable list that lacks the file's entry fails instead of being skipped, so
  POSIX and Windows now react the same way to an unreachable list and to a
  list missing the entry.
- The release root is overridable: `ENVOY_RELEASES_BASE` and
  `ENVOY_MANIFEST_URL` let a mirror or a local directory serve the same
  layout, defaulting to the public paths. `scripts/check_installer_e2e_local.sh`
  serves the release over 127.0.0.1 and runs version resolution, download,
  checksum verification and unpacking end to end, plus a tampered digest case.

### 文档

- `INSTALL.md` 新增「三档安装」：三档各自装什么、实测体积、`--profile`/`ENVOY_PROFILE` 用法、覆盖变量与补档方式；「装完就是完整的」原段落并入该表，`envoy browser prune` 的回收口径保留。
- README（中/英）安装段补充默认 `full` 档与 `minimal`/`standard` 的取舍及体积，装后自检改为 `envoy doctor --json`（`browser.ready` 与 `asr_model_available`）加 `envoy browser setup` / `envoy browser prune`。

## 0.1.25 - 2026-10-28

### 中文

- MCP 正文预算：单行超长 JSON 不再只输出头部——正文按 240 字符硬折行，逐块给出
  字符数与 `output truncated: showing N of M characters`，续读提示按材料是否还在
  决定给 `envoy_expand` 还是 `envoy_read refresh=true`。
- 材料过期不再误导：缓存里仍有的 payload 照常返回给被拦的源，但正文不再提示
  `envoy_expand` 一个已被回收的 `material_id`（正是它把调用方引到
  `expired_resource`），改为明确的 `refresh=true` 续读路径。
- 启动轻量化：`httpx` / `pypdf` / Playwright / feed 解析改为惰性导入，
  `envoy --version` 走独立快路径，`doctor` 报浏览器磁盘占用；默认安装依然不拉
  `torch` / `whisper`（`[media]` 之外没有入口），mac 上 `import envoy_cli.cli`
  从 127.8 ms 降到 106.8 ms、`--version` 从 130.1 ms 降到 109.1 ms。
- Windows 适配合并：dry-run 不再因「计划内 runtime」报退出码 1、用户 PATH 保持
  `REG_EXPAND_SZ`、安装脚本 UTF-8 无 BOM 并兼顾 OEM 代码页、uv 分支在临时目录里
  按 `SHA256SUMS` 校验并保留 wheel 文件名。

### English

- MCP body budget: a single-line oversized JSON block is now hard-wrapped at 240
  characters and reported as `output truncated: showing N of M characters`
  instead of arriving as a header with no body; the continuation hint chooses
  `envoy_expand` or `envoy_read refresh=true` by whether the material survives.
- Expired material no longer misleads: a cached payload is still served when the
  source is blocked, but its text stops offering `envoy_expand` for a reclaimed
  `material_id` (the path that led to `expired_resource`) and names the
  `refresh=true` re-read instead.
- Startup lightweighting: lazy `httpx` / `pypdf` / Playwright / feed imports, a
  dedicated `envoy --version` fast path, browser disk usage in `doctor`; a
  default install still pulls no `torch` / `whisper` (only the `[media]` extra
  does). On macOS `import envoy_cli.cli` went 127.8 → 106.8 ms and `--version`
  130.1 → 109.1 ms.
- Windows adaptation merged: dry-run no longer exits 1 on a planned runtime, the
  user PATH keeps `REG_EXPAND_SZ`, the installer writes UTF-8 without BOM around
  the OEM code page, and the uv branch verifies `SHA256SUMS` in a temp directory
  while preserving the wheel filename.

## 0.1.24 - 2026-10-28

### 中文

- 一键安装：`install.sh`（macOS / Linux）与新增的 `install.ps1`（Windows）都能在
  一条命令里装好 runtime、装好浏览器、认好宿主（Claude Code / Codex / DSH），
  再把 MCP 条目接到对应配置。没检测到宿主 CLI 时改为写 MCP 条目，不再假装装上了
  Skill。
- 固定单一 runtime：安装时把所用的 `envoy` 绝对路径写进 `~/.envoy/runtime-path`，
  之后一律用它。PATH 里更早出现的旧 `envoy` 不会再悄悄盖掉新装的那份
  （离线用例 `scripts/check_installer_offline.sh` 覆盖）。
- 一键安装的仓库源可覆盖：`ENVOY_REPO=<owner>/Envoy` 同时改下载地址、Claude Code
  插件市场源与 Codex 市场源；镜像或 fork 装出来的就是那份代码，不会悄悄装成上游
  （环回干跑 `scripts/check_installer_e2e_local.sh` 覆盖两条一键分支）。
- 浏览器只在安装期准备一次：读网页时缺浏览器直接快速失败并给出
  `envoy browser setup`，不再在宿主的 300 秒工具时限里下 900 秒的 Chromium。
- Windows：新增 `process_control.py`，探活用 `OpenProcess` / `GetExitCodeProcess`，
  停进程用 `taskkill /PID /T /F`，不再调用 Windows 上不存在的 `os.killpg` /
  `signal.SIGTERM`；取消 auth 会话也走同一条路径。
- 本地 PDF：本地 PDF 不再走视频请求，按页解析并按页提交断点；下载与逐页解析
  共用一个剩余时限，预算不够时明确给出 paused / resumable 而不是超时。
- 长视频 / 播客：ASR 断点按音频内容摘要命名，换一个临时目录仍能接着跑；`collect`
  的子请求拿到剩余预算，不会各自从头计时。
- 发行包：`SHA256SUMS` 与 `release-manifest.json` 现在覆盖 DSH bundle
  （`envoy-dsh-<version>.tgz`）与两个安装脚本；正式发行工作流新增 npm 发布步骤
  （未配置 `NPM_TOKEN` 时跳过并说明）。

### English

- One-command install: `install.sh` (macOS / Linux) and the new `install.ps1`
  (Windows) provision the runtime, the browser, and the detected host
  (Claude Code / Codex / DSH), then wire the MCP entry. With no host CLI
  detected they write the MCP entry instead of pretending a Skill was installed.
- One pinned runtime: install records the absolute `envoy` path in
  `~/.envoy/runtime-path` and every later command uses it, so an older `envoy`
  earlier in `PATH` cannot silently win (`scripts/check_installer_offline.sh`).
- The one-click installer takes its repository from `ENVOY_REPO=<owner>/Envoy`,
  which now redirects the download base, the Claude Code marketplace source and
  the Codex marketplace source together, so a mirror or fork installs that copy
  instead of silently installing upstream (`scripts/check_installer_e2e_local.sh`).
- The browser is provisioned once at install time: a read that finds no browser
  fails fast with `envoy browser setup` instead of downloading Chromium for up
  to 900 s inside a 300 s host tool deadline.
- Windows: new `process_control.py` probes with `OpenProcess` /
  `GetExitCodeProcess` and stops with `taskkill /PID /T /F` instead of the
  Unix-only `os.killpg` / `signal.SIGTERM`; auth-session cancel uses the same
  path.
- Local PDF: a local PDF is parsed as a document (never as video), committed one
  page at a time, and download plus per-page parsing share one remaining
  deadline, so an exhausted budget reports paused / resumable instead of a
  timeout.
- Long video / podcast: ASR checkpoints are named by the audio content digest,
  so a re-read from a different temp directory resumes instead of starting
  over; `collect` passes its remaining budget to child reads.
- Release assets: `SHA256SUMS` and `release-manifest.json` now cover the DSH
  bundle (`envoy-dsh-<version>.tgz`) and both installers, and the release
  workflow publishes the npm bundle (skipping with a note when `NPM_TOKEN` is
  absent).

## 0.1.21 - 2026-10-27

- 适配：`theguardian.com`、`youtube.com`、`platformer.news`、`feeds.arstechnica.com`、
  `feeds.simplecast.com`、`dev.to`、`discourse.mozilla.org`、`forum.arduino.cc`
  提升为 supported（均以实测出正文为前提）。
- 适配：语料新增 6 行 feed / forum / audio，第 15 轮 107 行口径可用 83（78.3%），
  可达口径 90.2%，同组成子集 77.5%。
- 文档：`docs/experiments/link-compatibility.md` 补第 14、15 轮（含三口径与抖动披露）。

## 0.1.20 - 2026-10-27

### 中文

- 验收语料质量修正：把 23 字的 dummy PDF 换成真实 `rfc9110.pdf`（7389 字），
  历史里那条永远 `empty` 的假阴性消失。
- `news` 族补 `oschina.net`（5637 字）与 `pingwest` 文章页（2542 字），news 族可用
  行从 3 升到 6。
- 语料 102 行 / 分母 101：可用 `79/101 = 78.2%`；剔 13 条本机出口不可达后
  可达口径 `79/88 = 89.8%`；同组成 98 行子集 `76/98 = 77.6%`。

### English

- Corpus quality fix: the 23-character dummy PDF is replaced with the real
  `rfc9110.pdf` (7389 chars), removing a permanent false `empty` from the history.
- The `news` family gains `oschina.net` (5637 chars) and a `pingwest` article
  (2542 chars): usable news rows go from 3 to 6.
- Corpus is 102 rows over a denominator of 101: usable `79/101 = 78.2%`; excluding
  the 13 locally unreachable rows, `79/88 = 89.8%`; the same-scope 98-row subset is
  `76/98 = 77.6%`.

## 0.1.19 - 2026-10-27

### 中文

- 新增 3 个可读站点：`gitlab.com`（README 7961 字）、`douban.com` 小组话题（1253 字，
  `static_http`）、`ximalaya.com` 专辑页（504 字，需浏览器）。
- 验收语料 97 → 100 行，预检剔 1 条死链，分母 99：可用 `76/99 = 76.8%`；剔掉 13 条本机
  出口不可达的行后，可达口径 `76/86 = 88.4%`；同口径 96 行子集 `75/96 = 78.1%`。
- `social` 与 `audio` 两个家族第一次出现可用行（此前各自 0 可用）。
- 关闭弹窗逻辑补上欧洲同意横幅：`.cmp-container`、`#onetrust-banner-sdk`、
  `.qc-cmp2-container`、`[aria-label*="consent" i]`。

### English

- Three new readable hosts: `gitlab.com` (README, 7961 chars), `douban.com` group topics
  (1253 chars via `static_http`) and `ximalaya.com` album pages (504 chars via the browser).
- Acceptance corpus 97 → 100 rows with one dead link removed (denominator 99): usable
  `76/99 = 76.8%`; with the 13 locally unreachable rows excluded, `76/86 = 88.4%`; the
  same-scope 96-row subset is `75/96 = 78.1%`.
- The `social` and `audio` families now have usable rows for the first time.
- The overlay dismissal script also closes European consent banners: `.cmp-container`,
  `#onetrust-banner-sdk`, `.qc-cmp2-container` and `[aria-label*="consent" i]`.

## 0.1.18 - 2026-10-27

### 中文

- 新增 5 个可读站点：`solidot.org`、`guancha.cn`、`thepaper.cn`、`developer.mozilla.org`、
  `docs.python.org`（实测 7942 / 7938 / 785 / 7540 / 3708 字，全部 `static_http`，`< 2.1s`）。
- 验收语料 93 → 97 行，预检剔 1 条死链，分母 96：可用 `75/96 = 78.1%`（可读 20 + 部分 55），
  零超时；同口径 95 行子集 `74/95 = 77.9%`。
- YouTube 字幕通道两次运行稳定返回 `video_subtitles`（`manual_subtitles`，2.2 万字原文、
  单次返回 1.1 万字，可继续 `envoy_expand`），此前 `challenge_required` 是本机出口问题。
- 修复 CI 静态检查：`mcp.py` 里重复的 `urlparse` 导入触发 ruff `F811`，0.1.16/0.1.17 两次
  `main` 的静态检查因此失败，现已修掉并恢复绿灯。

### English

- Five new readable hosts: `solidot.org`, `guancha.cn`, `thepaper.cn`, `developer.mozilla.org`
  and `docs.python.org` (7942 / 7938 / 785 / 7540 / 3708 chars respectively, all `static_http`,
  under 2.1s).
- Acceptance corpus 93 → 97 rows with one dead link removed (denominator 96): usable
  `75/96 = 78.1%` (20 readable + 55 partial), zero timeouts; the same-scope 95-row subset is
  `74/95 = 77.9%`.
- YouTube subtitles came back consistently across two runs as `video_subtitles`
  (`manual_subtitles`, 22k chars available, 11k returned with continuation), so the earlier
  `challenge_required` was a local egress problem rather than a capability gap.
- Fixed the CI static check: a duplicated `urlparse` import in `mcp.py` tripped ruff `F811` and
  failed the static-check job on `main` for both 0.1.16 and 0.1.17; the import is gone and CI is green.

## 0.1.17 - 2026-10-27

### 中文

- 新增可读站点 `ted.com`（演讲页，`static_http`，实测 502 字 / 1.5s）；`ruanyifeng.com` 的 Atom 源与 `ithome.com` 的 RSS 经 `public_api:feed` 通道读取成功，语料补 3 行后全部可用。
- 修复错误归类：浏览器导航失败（`net::ERR_CONNECTION_CLOSED`、目标被关闭这类传输层错误）以前会被报成 `auth_required`，让模型对一个根本没出登录框的站点去跑 `envoy_auth`；现在统一报 `network_error`。
- 验收语料 90 → 93 行，预检剔 1 条死链，分母 92：可用 `69/92 = 75.0%`（可读 20 + 部分 49），零超时，p50 `4.46s`；与上一轮同口径的 89 行子集 `66/92` 之外无任何一条行发生判定翻转。

### English

- `ted.com` talk pages are now readable (`static_http`, 502 chars in 1.5s), and the `ruanyifeng.com` Atom feed plus the `ithome.com` RSS both read through `public_api:feed`; three new corpus rows, all usable.
- Fixed a misclassification: a browser navigation failure (`net::ERR_CONNECTION_CLOSED`, closed target and similar transport errors) used to be reported as `auth_required`, which sent the model to `envoy_auth` for a site that never showed a sign-in wall. It now reports `network_error`.
- The acceptance corpus grew from 90 to 93 rows with one dead link removed, so the denominator is 92: usable `69/92 = 75.0%` (20 readable + 49 partial), zero timeouts, p50 `4.46s`, and not a single verdict flip among the 89 rows shared with the previous round.

## 0.1.16 - 2026-10-27

### 中文

- 新增 17 个可读站点，全部有实测正文（`static_http` 通道）：技术/开发媒体 `dev.to`、`zenn.dev`、`qiita.com`、`lwn.net`、`brendangregg.com`、`techcrunch.com`；国内媒体 `ithome.com`、`ifanr.com`、`pingwest.com`、`qbitai.com`；财经媒体 `jiemian.com`、`cls.cn`、`yicai.com`、`caixin.com`、`wallstreetcn.com`；个人博客 `ruanyifeng.com` 与图库 `commons.wikimedia.org`。
- JSON 状态桩不再冒充正文：接口只回一个 `{"status": ...}` 的空壳（快手分享链 63 字）以前被当成 `ready` + `extraction=complete` 交付，现在按 `empty_content` 拒绝，宿主不会再收到「读完了但什么都没有」。
- 平台页只剩几百字外壳时标 `details.thin_platform_page=true`，让宿主知道拿到的是壳而不是全文；同时修正一条把该语义写错的测试。
- DNS 解析失败不再被 URL 守卫吞成「不支持」，统一返回 `network_error` 与 `reader=url_guard`，不再把出口问题伪装成能力问题。
- 视频/播客链接在 MCP 侧拿到更长的默认时间预算（300s，调用方显式给的 `budget` 仍然优先），长视频字幕/ASR 不再在 180s 处被判超时；普通网页保持原默认，不吃这条预算。
- 验收语料扩到 83 行并重跑：同分母同组成的旧 72 行子集可用率 `65.3% → 68.1%`（+2 行），全语料 `59/82 = 72.0%`，随后补 7 条新行后全语料 `66/89 = 74.2%`；零超时，p50 延迟 `7.29s → 4.43s`。
- 新增回归测试：真实 JSON API 响应仍算正文（`api.github.com` 不回退），JSON 状态桩判定 `empty_content`。

### English

- Seventeen new readable hosts, each verified with real extracted text over the `static_http` path: developer media `dev.to`, `zenn.dev`, `qiita.com`, `lwn.net`, `brendangregg.com`, `techcrunch.com`; Chinese outlets `ithome.com`, `ifanr.com`, `pingwest.com`, `qbitai.com`; finance media `jiemian.com`, `cls.cn`, `yicai.com`, `caixin.com`, `wallstreetcn.com`; the `ruanyifeng.com` blog and `commons.wikimedia.org`.
- A JSON status stub no longer passes as content: an endpoint returning only `{"status": ...}` (a 63-character Kuaishou share response) used to be delivered as `ready` with `extraction=complete`; it is now rejected as `empty_content` instead of handing the host an empty successful read.
- Platform pages reduced to a few hundred characters now set `details.thin_platform_page=true`, so the host knows it received a shell rather than the article, and a test that encoded the old semantics was corrected.
- DNS resolution failures are no longer swallowed by the URL guard as "unsupported"; they return `network_error` with `reader=url_guard`, so an egress problem is not reported as a capability problem.
- Video and podcast URLs now get a longer default work budget on the MCP side (300s, and an explicit caller `budget` still wins), so long-video subtitles/ASR stop timing out at 180s; ordinary web pages keep the old default and never inherit the media allowance.
- The acceptance corpus grew to 83 rows: the identical 72-row subset moved `65.3% → 68.1%` usable (+2 rows) and the full corpus reports `59/82 = 72.0%`, reaching `66/89 = 74.2%` after seven more rows, with no timeouts and p50 latency `7.29s → 4.43s`.
- New regression tests cover a real JSON API response still counting as content (`api.github.com` no longer falls back) and a JSON status stub being rejected as `empty_content`.

## 0.1.15 - 2026-10-27

### 中文

- 登录墙不再被当成正文卖：Instagram reel、`mp.weixin.qq.com` 这类只回一屏「请登录 / Post isn't available」的链接，现在统一报 `blocked`、`auth_required`、`action_required: true`，并带 `envoy_auth` 的扫码入口；不再返回 `partial` 让宿主以为读到了内容。
- 静态 HTML 里就已经是登录墙的短页不再启浏览器，直接失败交回登录动作（`mp.weixin.qq.com/` 实测 85.9s → 29s）；带「安全验证」字样的挑战页仍先让浏览器解一次人机校验，避免误杀能过的站。
- 新增两个公开 API 回退：Hacker News 走 Firebase item API（`reader=public_api:hackernews`，正文 + 评论 2481 字）、Vimeo 走 oEmbed（标题/作者/缩略图，`backend=vimeo`）。
- `pinterest.com`、`figma.com`、`api.github.com` 三个站有实测可读结果，写进支持清单；`link-verdicts.json` 同步，JS/Python 判定一致性继续由 CI 守住。
- 修掉回退正文标题被拆成一字一行的问题（`_clean_text` 收到字符串被按字符遍历）。
- 抖音短链在只剩 400 字以内空壳时多给一次浏览器重试；验收语料第 3→4 轮配对（n=56）可用率 82.1% → 80.4%，下降的 1 条正是上面两处登录墙改判，没有真实的读取回退。

### English

- Sign-in walls are no longer sold as content: links that only return "log in to continue" / "Post isn't available" (Instagram reels, `mp.weixin.qq.com`) now report `blocked` with `auth_required` and `action_required: true`, plus the `envoy_auth` handoff, instead of a misleading `partial`.
- A static short page that is already a wall no longer boots the browser (85.9s → 29s on `mp.weixin.qq.com/`); "security verification" challenges still get one browser pass so real pages are not misjudged.
- Two new public-API fallbacks: Hacker News via the Firebase item API (`reader=public_api:hackernews`, 2481 chars incl. comments) and Vimeo via oEmbed (`backend=vimeo`).
- `pinterest.com`, `figma.com`, `api.github.com` join the supported hosts on measured reads; `link-verdicts.json` is regenerated and CI keeps the JS/Python verdicts identical.
- Fixes fallback titles being split one character per line (`_clean_text` iterating a string).
- Douyin short links get one more browser retry while the static shell stays under 400 chars; acceptance rounds 3→4 paired (n=56) usable 82.1% → 80.4%, where the single lost row is one of the two sign-in-wall corrections above.

## 0.1.14 - 2026-10-26

### 中文

- 三个宿主都能一条命令装完：`curl -fsSL https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.sh | sh -s -- dsh|claude-code|codex`。脚本先确保 PATH 上有够新的 `envoy`（已装好且够新就直接复用），再装对应插件；Codex 的用户级 hook 也在同一条命令里写完。
- 插件市场那条命令不再依赖已发布的 npm 版本：发行版同时挂出 `envoy-dsh-<版本>.tgz`，`dsh plugin add` 可直接装这个包，和 npm 发布解耦。
- 修掉 0.1.13 的安装断点：`min_runtime` 指向的 0.1.13 wheel 从未发行（GitHub 上最新正式发行还是 0.1.9），按文档装的新用户会拿到 404；本版补上发行，并把版本号纳入自动发布检查。
- 首次读网页缺 Chromium 时自动装（`playwright install chromium`），失败才提示手动 `envoy browser setup`；`ENVOY_DISABLE_AUTO_BROWSER_SETUP=1` 可关掉自动安装。
- 安装脚本补上 `mcp` 与 `skill` 两个目标（覆盖 Claude Desktop / Cursor / Windsurf 这类只有 MCP 配置、或只认 skill 目录的宿主），下载后用发行里的 `SHA256SUMS` 校验，结束时自己跑 `envoy doctor --json` 报版本，失败停在出错的那一步。

### English

- One command per host: `curl -fsSL https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.sh | sh -s -- dsh|claude-code|codex` provisions a current `envoy` when needed, then registers the plugin; the Codex user-level hook is installed in the same run.
- The marketplace install no longer waits on npm: each release publishes `envoy-dsh-<version>.tgz`, which `dsh plugin add` accepts directly.
- Fixes the 0.1.13 install gap: the wheel its `min_runtime` pointed at was never released, so a fresh install hit a 404. This release publishes it.
- A missing Chromium is installed on first page read (with `ENVOY_DISABLE_AUTO_BROWSER_SETUP=1` as the opt-out) instead of failing the read.
- The installer also covers `mcp` and `skill` targets (Claude Desktop, Cursor, Windsurf, and hosts that only read a skill directory), verifies downloads against the release `SHA256SUMS`, and ends with an `envoy doctor --json` version check.

## 0.1.13 - 2026-10-26

### 中文

- 新增 `envoy_auth`（`core` 工具集自带）：遇到需要登录或风控验证的链接时，它在后台浏览器里打开该站登录页，把首帧截图路径（通常是二维码）返回给模型，模型把图给用户，用户扫一次码即可，不用离开对话去终端。
  浏览器在两次调用之间保持运行，同站点一个批次里的一次扫码覆盖全部暂停；`action: "status"` 报 `signed_in` 后再用 `envoy_read` 读原链接。
- 风控页会主动改走该站的登录入口（知乎、小红书、微博、抖音），截图里是真正的登录/扫码页而不是 403 文本。
- `needs_user_action` 的选项新增 `in_chat_sign_in`，排在第一条：告诉模型用 `envoy_auth` 把二维码发出来，而不是让用户去开终端。
- CLI 等价入口：`envoy auth shot --url <link> --json`，其余参数与 MCP 工具一致。
- 视频页没有字幕、本地又没装 ASR 时，不再整条 `blocked`：回退读该页自身正文（标题、简介、分P），结果标 `partial` 并写明「没有转写，下面是页面本身」。
- 链接覆盖基线入库：57 条真实链接、14 个类别，脚本 `scripts/acceptance/link_coverage.py`，可用率 45.6% → 54.4%（可达到语料 68.4% → 81.6%），原始测量 JSON 与复测命令见 `docs/product/link-coverage-benchmark.md`。

## 0.1.12 - 2026-10-26

- `envoy_read` 的 `needs_host` 交接现在列出每份原始帧的绝对路径，并说明可以直接用宿主的图片/文件工具打开原图，不需要再回头找文件。
- 视觉交接文本与结构化载荷同时带路径：文本宿主（DSH）和 JSON 宿主（Codex、Claude Code）都能拿到同一份位置。

## 0.1.11 - 2026-10-26

### 中文

- 修复「工具结果只给回执」这一类故障：`envoy_read` / `envoy_search` / `envoy_expand`
  的 `content` 文本现在自带正文、命中片段、`material_id`、`source_revision`、资源 id 与
  应调用的下一步；`structuredContent` 同样携带完整载荷。三宿主对「哪个字段到模型」的
  结论不同（DSH 只读 `content`，Codex CLI 与 Claude Code 只读 `structuredContent`），
  两者都放回执就会在对应宿主上复现该故障，详见 `docs/product/mcp-host-content-matrix.md`。
- `envoy_search` 不再把命中的窗口写进读取交付账本，命中后再 `envoy_expand` 同一区域
  不再被「overlaps an earlier response」挡住（此前会把模型逼回重读 URL）。
- `envoy_replay` 允许省略 `source_session_id`，由保留物料记录推断；跨进程/重启后接管
  不再因为模型不知道服务端会话 id 而失败。

### English

- Fix the "receipt-only tool result" class of failure: the `content` text of
  `envoy_read` / `envoy_search` / `envoy_expand` now carries the block text,
  search hits, `material_id`, `source_revision`, resource ids, and the next call,
  and `structuredContent` carries the same full payload. Hosts disagree about
  which field reaches the model (DSH reads only `content`; Codex CLI and Claude
  Code read only `structuredContent`), so a receipt in either field reproduces
  the failure on that host. See `docs/product/mcp-host-content-matrix.md`.
- `envoy_search` no longer records hit windows in the delivery ledger, so
  `envoy_expand` of the same region is not rejected with "overlaps an earlier
  response".
- `envoy_replay` accepts an omitted `source_session_id` and derives it from the
  retained material, so taking over after a process restart no longer fails.

## 0.1.10 - 2026-10-26

### 中文

- 登录暂停成为可恢复的一步：新增 `envoy auth open|verify|resume|status|clear`。
  同一站点在一批任务里只暂停一次，恢复时用 `--retry-reason auth` 只重试被挡住的
  条目；判定只来自对原链接的无头复检，打开窗口本身不算成功。
- 长读取期间心跳续租 item lease，避免长视频在读完前被 `lease-reap` 判为超时；
  `touch_lease` 只接受处于 `processing` 的条目，不消耗重试次数。
- ASR 每 60 秒把已完成分片写入检查点；中断后从最后一片续跑，完整转写直接复用。
- 任务可发现：`envoy collect --list [--json]` 与 `envoy_collection_checkpoint`
  的 `action="list"` 列出本机可续跑的任务、完成数与待登录数。
- 工具改名 `envoy_observe_visual` → `envoy_observe`，保留一个版本的调用别名。
- 新增 `scripts/acceptance/auth_pause_resume.py`：覆盖「17 条完成、3 条因同一站点
  认证暂停、只打开一次验证窗口、只续那 3 条、退出后重开仍能找到任务」。

### English

- A login pause is now a resumable, site-scoped step (`envoy auth open|verify|resume|status|clear`).
  One site pauses once per batch; resume re-reads only the blocked items via
  `--retry-reason auth`, and success is decided by a headless re-check of the
  original URL, never by the window having opened.
- Long reads renew their item lease; `touch_lease` accepts only `processing` items
  and does not consume attempts.
- ASR persists finished chunks every 60 seconds, resumes from the last chunk, and
  reuses a complete transcript.
- `envoy collect --list [--json]` and `envoy_collection_checkpoint` `action="list"`
  report resumable runs with progress.
- Renamed `envoy_observe_visual` to `envoy_observe`, with a one-release alias.
- Added `scripts/acceptance/auth_pause_resume.py` for the 17+3 pause scenario.

## 0.1.9 - 2026-10-26

### 中文

- 安装/升级链路对齐：`INSTALL.md` 指向的正式发行版、wheel 名和 Release 链接统一为
  `0.1.9`（`hook install` 只存在于 0.1.7 及以后，旧文档却让人先装 0.1.6），
  `scripts/check_versions.py` 仍然校验文档里的版本号。
- DSH 插件启动器不再「有旧 runtime 就直接用」：每次挂载先比对 `envoy --version`
  与插件要求的最低 runtime，自备 runtime 过低时原地升级（venv 与 `~/.envoy` 分离，
  ASR/OCR 配置与已下载模型保留），`ENVOY_BIN`/PATH 上的外部 runtime 过低时直接报
  升级命令而不是静默使用不兼容 CLI。
- 新增 `integrations/release-manifest.json` 与 `scripts/check_release_manifest.py`：
  Skill/插件版本、最低兼容 runtime、协议版本写在一处，安装侧读它，发布时用
  `--emit` 生成带源码提交和产物 sha256 的清单随 Release 发布；CI 校验四处不漂移。
- 自动发布只在同一 SHA 的 CI 成功后打标签（最多等 40 分钟），并且只由 tag push
  触发一次 `release.yml`；此前 tag push 与 `workflow_call` 会各发布一次。
- 状态目录不可写（宿主沙箱、只读容器、CI 只挂只读 `$HOME`）不再让整次读取失败：
  物料根按「显式配置 → `~/.envoy` → 系统临时目录」依次探测可写落点；跨进程读锁
  拿不到时退化为不串行执行，并在 `coverage.modalities[*].details.state_lock` 标注
  `skipped` 与回退原因，已经取到的证据照常返回。
- 状态目录相关失败在 CLI 与 MCP 都改为可执行的说明：新增
  `state_not_writable`（含 `ENVOY_LOCAL_DATA_DIR=<可写目录>` 的修复命令），不再只回
  `invalid_request` 或让 MCP 客户端只能看到 `[object Object]`。
- `envoy_read` 的可见文本补齐行动信息：`partial` 时直接列出 `unresolved` 与
  `needs_user_action`（要转述的问题和两条带站点范围的选项），并让真实缺口排在
  装饰性排除项之前；请求了 `include_visual` 而该来源没有交付任何帧/图时，明确写
  「未交付画面，不要描述画面与镜头节奏」，避免模型拿封面、评论区或壳层文字补想象。
- 「取画面」的开关不再藏在服务端字段里：`envoy_read` / `envoy_read_local_video`
  的 `inputSchema` 现在声明 `host_capabilities`（`video_input:
  none|native|frames`、`image_input: none|local_file|uri`）与 `retention`
  （`raw_media: ephemeral|session|persistent`、`derived_ttl_seconds`）。请求了
  `include_visual` 却没声明帧能力时，可见文本与
  `coverage.modalities.video.details.visual_requirement` 直接给出
  `host_capabilities {video_input: frames, image_input: local_file}` 加
  `retention {raw_media: persistent}` 的原文，并写明「按这些字段重读，不要改开
  独立浏览器面板」。此前该契约不可见，模型会把「没声明能力」读成「Envoy 不能看
  视频」，转而去侧边栏开页面、撞上验证码，再拿封面帧当观察证据。
- 隔离浏览器改为**默认全程静默**：登录浮层先被关闭再判定页面状态，浮层自身文案
  （如「验证码登录」）不再被误判成安全验证；确实需要人工验证时返回
  `challenge_required`，不再自动弹窗。可见浏览器回退只属于人类自己的交互式终端：
  stdin 与 stdout 同时是 TTY 且显式设置 `ENVOY_VISIBLE_BROWSER=1`；在 agent、MCP
  宿主或任何非交互进程里一律拒绝，agent 不得自行设置该变量。
- 修复抖音类 feed 页拿不到原片：播放器起步只有 `blob:` MSE 源甚至没有源，Envoy
  现在会短暂等待真实 HTTP 片源出现（已播放的 MSE 页面立即返回），忽略
  `blob:`/`data:` 播放器内部地址，并用每个候选前 64 KiB 的 sha256 指纹把同一文件的
  镜像地址（签名 CDN + `aweme/v1/play` 跳转）归并成一个下载目标，不再把多候选
  整体拒绝或误判为“没有唯一的页面视频地址”。真机验证：抖音单条视频静默取回
  7.0 MB 原片、216 秒时长、109 段中文 ASR 与 12 个章节，全程无窗口、无人工介入。
- 新增 `envoy auth import --from chrome|edge|brave|vivaldi|chromium|safari`
  （按 `--domain` 或 `--url` 限定范围）把用户本机浏览器已登录的会话写进 Envoy
  自己的 profile，另有 `envoy auth status` 与 `envoy auth clear`。导入前由模型
  征得用户同意，不主动读 cookie；密钥从系统钥匙串取，Chromium 的 `v10/v11`
  值按 OSCrypt 解密、剥离 `SHA256(host_key)` 前缀，Safari 走 `Cookies.binarycookies`；
  落盘为 0600、只保留 45 天内的 cookie。
- 修复「封面预览顶替原片」再次复现：抖音的封面 teaser 从静态预览域
  （`*.douyinstatic.com`）自动播放，会在真播放器挂载前抢先绑定。现在等待
  真播放器时直接排除预览域，候选按实测字节数排序并用 sha256 去重，若页面只
  暴露 teaser 就**不下载**，返回 `browser_media_preview_only` 与
  `page_player_bound: false`，并附 `needs_user_action` 让模型请用户选择注入
  cookie 或一次性可见登录。连续三轮真机实测（其中一轮是全新进程、cookie 仓库为空、
  且 yt-dlp 明确报 “Fresh cookies are needed”）均为 19,604,211 字节、690.6 秒、
  354 段 ASR、6 个候选源（镜像域在 `v95-web-sz` / `v11-weba` 之间漂移），
  归并到同一文件：仅靠“点掉登录浮层”即可稳定取回原片。
- 被登录/验证挡住时，`challenge_required` 的 `details.needs_user_action`
  统一给出 `kind`（`login_or_verification`；站点只是要新鲜 cookie、不一定要账号时
  为 `cookies_required`）、`host`、要转述的 `question` 和两条人类动作
  `options`：`import_cookies`（由用户在自己的终端运行
  `envoy auth import --from chrome --domain <host>`，导入自带站点范围，授权一个
  站点不等于交出浏览器全部 cookie）与 `human_sign_in`（请用户登录/验证一次）。
  每条选项都带 `requires_human: true` 和 `instruction`，不带可直接执行的
  `command` 字段；模型据此询问并等待人类，而不是把选项当工具调用、自行打开
  窗口或设置 `ENVOY_VISIBLE_BROWSER`。三宿主 Skill 文案同步。
- 素材已下载、ASR 也跑通、但音轨里没有人声时（纯音乐、无声帖）不再返回
  `blocked` 的空回答：现在返回 `result: partial`，保留标题块与
  `page_player_bound: true`、时长，并在 `coverage.modalities.video.details.no_speech`
  与 `unresolved` 里写明「音轨无可识别语音，需要画面或换源」，模型据此告诉用户，
  而不是把可读的来源报成读取失败。
- 平台识别补齐国内内容站：B 站短链（`b23.tv`、`bili2233.cn`）、移动站
  `m.bilibili.com`、知乎问答/专栏（`article_page`）、微信公众号文章
  （`mp.weixin.qq.com`）不再落进 generic 分支；短链后续按跳转后的真实视频页处理。
- 转写质量可核验：ASR 结果新增 `speech_seconds`、`speech_coverage`、
  `transcript_confidence`。当人声占比过低（例如纯音乐），`unresolved` 会说明
  「音频主要是音乐或噪声，转写可能不可靠」。B 站实测：212 秒 MV 里 whisper
  只吐出一句 2.5 秒的幻觉台词（占比 1.2%），现在会被标成 low，而不会被当成
  全文转写直接交付。

- 新增 DeepSeek Harness 插件 `integrations/dsh/envoy-dsh`：在插件管理器中一次安装即可挂载
  `envoy mcp`（默认 `core`）、注册 Envoy Skill，并通过 `agent/pre-step` 实现链接优先路由；
  保留原有读取、发现、续读和视觉交接能力；高级工具可用 `ENVOY_MCP_TOOLSET=full` 开启。
- 新增 Claude Code 与 Codex 插件（`integrations/claude-code`、`integrations/codex`），共享
  `envoy hook prompt` 的 URL 检测、内网过滤、显式退出和失败开放策略。路由提示默认按用户
  消息自动选择中文或英文（`ENVOY_HOOK_LANGUAGE=auto`）。Claude Code 直接加载插件 hook；
  Codex 0.156 起只加载用户级 hook，需执行一次 `envoy hook install --host codex` 写入
  `~/.codex/hooks.json`。
- 该路由只处理用户给出的链接、视频/音频和需要完整来源证据的读取，**不替代**宿主自带联网
  搜索；模型遇到链接时优先用分段读取/`envoy_expand`/`envoy_search` 控制上下文。
- 媒体下载（yt-dlp）与页面读取、Chromium 统一走同一套出网策略：**默认直连**，只有直连失败且
  存在可用代理时才自动回退；`ENVOY_BROWSER_PROXY` 仍可指定代理或设为 `none/off` 禁止代理。
  此前 yt-dlp 会自行采用系统代理，导致系统代理不可用时页面能读、视频/ASR 抓取却报 SSL 握手
  超时；现在两条路径的出口一致，且失败后的回退只发生一次。
- OCR 新增 macOS Vision 与 RapidOCR 后端，默认语言改为 `auto`（中文优先、兼容英文），新增
  `envoy ocr status|test`，并支持 `ENVOY_OCR_BACKEND` / `ENVOY_OCR_LANG`。
- 新增 MCP `--toolset core|full`（环境变量 `ENVOY_MCP_TOOLSET`）：`core` 只声明
  `envoy_read`、`envoy_expand`、`envoy_search`、`envoy_observe_visual`，工具声明从约
  19.9 KB 降到约 8.2 KB。`envoy mcp` 现在默认 `core`；Claude Code、Codex、通用 Skill
  和 DSH 插件的配置统一只写 `envoy mcp`，因此 `ENVOY_MCP_TOOLSET` 是唯一的全局开关：
  在启动宿主的环境里导出 `full` 即可获得本地视频、主页发现、合集、回放、视觉历史和
  doctor。此前配置里的 `--toolset` 参数会遮蔽该环境变量，现已移除。工具集在进程启动时
  固定，避免中途换 schema 破坏缓存。
- 新增 DSH Skill 生成器与测试，将全部 MCP 工具名适配为 `mcp__envoy__*`（`core` 默认外露
  四个，`full` 暴露十个），并检查生成文件与 CLI 版本同步。
- 新增 `envoy hook status --host <claude-code|codex|dsh> [--json]`：只读地报告 hook 投递
  方式、配置文件、wrapper 是否存在、以及 Codex 是否已安装；Codex 的 `/hooks` 信任发生在
  CLI 内且不落盘，因此诚实报告为 `trusted: unknown`，不臆测。
- 新增 `scripts/check_versions.py --check`：交叉校验 10 处版本声明（两个 `pyproject.toml`、
  三个插件/市场清单、DSH bundle、Skill 打包脚本和两个测试常量）与 CLI 权威版本一致，
  并接入 CI；`scripts/sync_host_skills.py --check` 同时防止宿主技能副本漂移。
- `envoy_read` 现在直接接受本地文件路径和 `file://` URL（视频走本机 Whisper，原文件不上传），
  失败原因同时写进 `content[0].text` 与 `structuredContent.errors[0].details`，不再只回
  `source_unavailable` 而没有细节。
- MCP 读取结果的可行动句柄写进 `content[0].text`：`material_id`、`source_revision`，以及
  “用 `envoy_search`/`envoy_expand` 继续、不要重读 URL”。同一 URL 再次读取直接复用本进程
  已保留的物料（`served_from_retained_material`，不发网络请求），确实要重抓时传
  `refresh: true`；重抓遇到登录、验证或源不可用时降级为保留物料并附
  `notices[].refetch_error`，而不是返回 `blocked`。本服务不声明 MCP resources 能力，
  `list_mcp_resources` 为空是设计如此，物料只经 structuredContent 下发。
- 原始视频改为**默认不落盘**、按需保留：读请求可用
  `retention.raw_media: persistent`（配合 `derived_ttl_seconds`）把下载的视频留在
  Envoy 数据目录，同一 `source_revision` 复读直接复用这些字节（`raw_media_reused: true`）
  而不是再下一次 19.6 MB；`envoy cache status` 新增 `video_media` 计数/占用，
  `envoy cache prune` 一并清理孤儿目录。
- ASR 未就绪时不再先下载再报错：视频读取直接返回 `partial`，带
  `media_fetched: false`、`media_fetch_skipped: local_asr_unavailable` 与安装提示，
  不再为一个必然失败的转写白下整段视频。
- 新增 `envoy asr status [--json]`：报告当前模型、引擎、checkpoint 是否在盘以及下一步；
  `envoy doctor` 的五行摘要同时列出 whisper 模型、ffmpeg/ffprobe、浏览器与已导入 cookie
  数。磁盘上已有的其他 checkpoint 只在状态里列出（`asr_models_cached`），不会静默顶替
  用户显式或已持久化的模型选择。
- 长转写不再悄悄截断：超过 200 段时结果带 `transcript_segments_returned`、
  `transcript_truncated: true`，并在 `unresolved` 里给出从哪一秒继续读
  （`scope.start_seconds`），而不是看起来像完整转写。
- 抽帧时间点钳制在视频时长内（`-ss` 不超过 `duration - 0.05`），片尾请求不再返回空帧。
- 页面章节列表可能因页面未加载完而偏短：当最后章节早于时长的 90% 时，结果带
  `chapters_incomplete: true` 与 `page_chapter_span`，避免把半截章节当成完整目录。
- Windows cookie 导入补齐：从 `Local State` 的 `os_crypt.encrypted_key` 经 DPAPI 取
  主密钥，`v10` 值按 AES-256-GCM 解密（纯 Python 实现，不引入新依赖）；Chrome 127+
  的 `v20` app-bound 值需要浏览器提权服务，明确失败并指向 `ENVOY_VISIBLE_BROWSER=1`，
  不再笼统报“无法解密”。该路径以 NIST/McGrew 向量与注入式 DPAPI 单测验证，尚未在
  真实 Windows 主机上跑过。
- `envoy_read` 的工具描述现在声明高级块（`budget`、`retention`、`refresh`），
  `envoy_observe_visual` 声明 `session_id`，模型不必猜；JSON schema 仍只保留必填项，
  避免工具声明挤占每次请求的前缀上下文。
- `challenge_required` / `auth_required` 现在如实标注 `retryable: true`，并在剩余预算
  不少于 5 秒时内部重试一次（`internal_retry_attempts`），用于站点抖动后自行恢复；
  仍不绕过验证。
- 页面本身已报出登录/验证墙时，回退浏览器即使起不来也保持 `challenge_required`，
  不再降级成 `missing_capability`：要人做的事没有因为本机缺浏览器而消失，运行时
  失败原因写进消息。
- 页面视频绑定不再“看到播放器就用第一个地址”：`envoy_read` 依次用房源 JSON-LD
  `contentUrl`、`og:video`、播放器状态、主播放器 `currentSrc` 与 URL 身份确认候选，
  字节数只在已归因的镜像之间排序；无法唯一确认时**不下载**，返回
  `media_selection: "unconfirmed"` 并把视觉选择交回模型。候选探测跟随重定向
  （最多 5 跳、每跳最多读 64 KiB），并把已耗字节计入下载预算。
- 长转写按共享预算分段交付：新增 `transcript_processed_until_seconds`、
  `transcript_delivered_until_seconds`、`transcript_segment_count`、
  `transcript_unprocessed_seconds`、`continuation_available` 与
  `transcript_continuation_start_seconds`，可以从没读到的秒数继续，而不是把截断
  当成完整转写。
- 保留物料缓存修复：被拦截的重读不再把错误写进缓存，而是回退到已有物料并带
  `refetch_error`；`PublicPageError` 保留 `needs` 与 `request_id`；OCR 比较改为
  对称；URL fragment 进入缓存键；`visual_observation` 不再被普通读取冒充；只有
  `refresh` 严格为 `true` 才强制刷新；`compact` 成为独立缓存维度。
- cookie 域范围改用公共后缀私有表与 registrable domain 规则（含 20 个托管后缀）：
  `www.ck`、`city.kawasaki.jp`、`*.compute.amazonaws.com` 这类主机按站点匹配而不是
  按后缀匹配；单标签主机只接受 `localhost` 与 IP 字面量，其余一律 fail-closed；
  cookie 导入失败的提示改成「请人类在自己的终端登录一次」，不再给可直接执行的
  环境变量命令。
- 评测口径修正：评级默认只用终端答案并给每行写 `answer_source`，transcript 回收
  文本需显式 `INCLUDE_RECOVERED=1` 且只作诊断；引用只统计文章级
  `citation_hits`，host 归属降级为诊断列；facts 阈值与 516 的重复计数写进所有表
  脚注；token 对比只给倍数并写明「envoy 更贵」，不再出现负百分比形式的「节省」。
  验收记录与产物按重算结果重写，撤回 `81/516`、`29 vs 42`、`95/120` 等旧数字。

### English

- Install and upgrade paths now agree: `INSTALL.md` names release `0.1.9` in its
  prose, wheel name, and Release link, because `envoy hook install` only exists
  from 0.1.7 on while the document used to install 0.1.6 first.
- The DSH bundle launcher no longer accepts any existing runtime: on every mount
  it compares `envoy --version` with the bundled minimum, upgrades its private
  venv in place when the runtime is older (the venv is separate from `~/.envoy`,
  so ASR/OCR settings and downloaded models are kept), and fails with the
  upgrade command when `ENVOY_BIN` or a PATH runtime is too old.
- `integrations/release-manifest.json` plus `scripts/check_release_manifest.py`
  declare the Skill/plugin version, the minimum compatible runtime, and the
  protocol versions in one place; installers read them, `release.yml` emits the
  published copy with the source commit and artifact sha256 values, and CI fails
  on drift.
- Auto release tags only after CI succeeds on the same SHA (up to 40 minutes of
  waiting) and lets the tag push be the single `release.yml` trigger; the tag
  push and the `workflow_call` used to publish each release twice.
- An unwritable state directory (host sandbox, read-only container, CI mounting
  `$HOME` read-only) no longer fails the read: the material root probes the
  configured path, then `~/.envoy`, then the system temp directory; an
  unavailable cross-process lock degrades to an unserialized read and says so
  in `coverage.modalities[*].details.state_lock`, while the evidence already
  gathered is still returned.
- State-directory failures now name the fix instead of returning
  `invalid_request` or letting an MCP client see `[object Object]`: the CLI
  command carries an `ENVOY_LOCAL_DATA_DIR=<writable dir>` retry, and the MCP
  payload returns `state_not_writable` with a `requires_human` instruction to
  restart the host process against that directory.
- The visible `envoy_read` text carries the action on a `partial` result: the
  `unresolved` reasons and `needs_user_action` question plus its site-scoped
  options,
  with real gaps ahead of cosmetic exclusions. When `include_visual` was
  requested and the source delivered no frames or images, the text says so
  explicitly, so a cover still or a comment section is not rewritten into an
  observed visual style.
- The switch that unlocks frames is now declared, not hidden: the
  `envoy_read` / `envoy_read_local_video` `inputSchema` lists
  `host_capabilities` (`video_input: none|native|frames`, `image_input:
  none|local_file|uri`) and `retention` (`raw_media: ephemeral|session|persistent`,
  `derived_ttl_seconds`). When a read requests `include_visual` without declaring
  frame capability, the visible text and
  `coverage.modalities.video.details.visual_requirement` carry the exact
  `host_capabilities {video_input: frames, image_input: local_file}` plus
  `retention {raw_media: persistent}` request, with the instruction to re-read
  with it instead of opening a separate browser panel. The contract used to be
  invisible, so a model read "no capability declared" as "Envoy cannot see
  video", opened the page in its own browser, hit a captcha, and treated the
  cover still as observed evidence.
- Reading in the isolated browser is now **silent by default**: a dismissible
  login dialog is cleared before the page state is judged, so the dialog's own
  wording (for example a `验证码登录` tab) is no longer mistaken for a captcha.
  A page that genuinely needs verification returns `challenge_required`
  instead of opening a window; visible browser mode belongs to a human's own
  interactive terminal only (stdin and stdout must both be a TTY plus an
  explicit `ENVOY_VISIBLE_BROWSER=1`) and is refused in an agent, MCP host, or
  any non-interactive process, so an agent must never set that variable.
- When the page itself already returned a login or verification wall, a fallback
  browser that cannot start no longer downgrades the result to
  `missing_capability`: the human step is still there, and the runtime failure is
  named in the message.
- Fix original-video capture on feed pages such as Douyin: the player may start
  with only a `blob:` MSE source or none at all. Envoy now waits briefly for a
  real HTTP source (returning immediately when the page is already playing
  MSE), ignores `blob:`/`data:` player internals, and groups mirror URLs of one
  file (a signed CDN link plus an `aweme/v1/play` redirect) by the sha256 of
  their first 64 KiB, so one post yields one download target instead of a
  rejected multi-candidate or ambiguous set. Verified against the live site:
  one Douyin post returned a 7.0 MB source file, 216 seconds of duration, 109
  Chinese ASR segments, and 12 chapters with no window and no user action.
- Add `envoy auth import --from chrome|edge|brave|vivaldi|chromium|safari`
  (scoped by `--domain` or `--url`) to copy a session the user already signed in
  to in their own browser into Envoy's profile, plus `envoy auth status` and
  `envoy auth clear`. The model asks before importing and never reads cookies
  on its own; the key comes from the system keychain, Chromium `v10/v11` values
  are OSCrypt-decrypted with the `SHA256(host_key)` prefix stripped, Safari is
  read from `Cookies.binarycookies`, and the store is written 0600 with cookies
  older than 45 days dropped.
- Fix the cover-teaser regression that replaced the real post: Douyin's cover
  teaser autoplays from the static preview stack (`*.douyinstatic.com`) and can
  bind before the real player mounts. The wait now excludes preview hosts,
  candidates are ranked by probed byte size and deduped by sha256, and a page
  that exposes only the teaser is **never downloaded** — it returns
  `browser_media_preview_only` with `page_player_bound: false` and a
  `needs_user_action` block instead. Three consecutive live runs — one of them a
  fresh process with an empty cookie store, where yt-dlp itself demanded
  "Fresh cookies (not necessarily logged in)" — each produced 19,604,211 bytes,
  690.6 seconds, 354 ASR segments and 6 candidates, with the mirror moving
  between the `v95-web-sz` and `v11-weba` CDNs for the same file. Dismissing the
  login dialog is enough; no cookie import is needed for this class of URL.
- A login or verification wall now carries a structured
  `details.needs_user_action`: the `kind` (`login_or_verification`, or
  `cookies_required` when a site only wants fresh cookies rather than an
  account), the `host`, a `question` to relay, and two human-action `options`:
  `import_cookies` (the user runs
  `envoy auth import --from chrome --domain <host>` in their own terminal; the
  import carries the site scope, so granting one site never means handing over
  the whole browser's cookies) and `human_sign_in` (the user signs in or passes
  verification once). Every option carries `requires_human: true` and an
  `instruction`, never a runnable `command`, so the host model asks and waits
  instead of calling an option, opening a window, or setting
  `ENVOY_VISIBLE_BROWSER` itself. The Claude Code, Codex, and DSH skill wording
  is synced with the same behavior.
- A source that downloads and transcribes but whose audio holds no speech (a
  music clip or a silent post) no longer returns an empty `blocked` answer: it
  returns `result: partial` with the title block, `page_player_bound: true`, the
  duration, `coverage.modalities.video.details.no_speech`, and an `unresolved`
  line saying the audio carries no detectable speech and frames or another
  source would be needed — the model reports that instead of calling a readable
  source a failed read.
- Chinese content sites are classified instead of falling through to generic:
  Bilibili share links (`b23.tv`, `bili2233.cn`), the mobile host
  `m.bilibili.com`, Zhihu answers and columns (`article_page`), and WeChat
  official-account articles (`mp.weixin.qq.com`). Share links are followed, then
  handled as the video page they resolve to.
- Transcription quality is now checkable: ASR responses carry
  `speech_seconds`, `speech_coverage`, and `transcript_confidence`, and an
  `unresolved` line explains a low value. On a live 212 s Bilibili music video
  whisper emitted a single 2.5 s hallucinated line (1.2% of the clip); that is
  now marked low instead of being delivered as the transcript.

- Route media downloads (yt-dlp) through the same outbound policy as page reads
  and Chromium: connect directly by default and fall back to a proxy only after
  a direct attempt fails. `ENVOY_BROWSER_PROXY` still pins a proxy or disables
  proxying with `none`/`off`. yt-dlp previously adopted the operating-system
  proxy on its own, so with an unreachable proxy a page could be read while its
  video/ASR capture failed with an SSL handshake timeout.
- Add MCP `--toolset core|full` (also `ENVOY_MCP_TOOLSET`): `core` declares only
  `envoy_read`, `envoy_expand`, `envoy_search`, and `envoy_observe_visual`,
  reducing resident tool declarations from about 19.9 KB to about 8.2 KB.
  Bare `envoy mcp` now defaults to `core`. Every bundled config (Claude Code,
  Codex, the generic skill host, and the DSH bundle) launches plain
  `envoy mcp`, so `ENVOY_MCP_TOOLSET` is the single global switch: export
  `full` in the environment that starts the host to add local video, profile
  discovery, collections, replay, visual history, and doctor. A `--toolset`
  argument in a bundled config used to shadow that variable and has been
  removed. The toolset stays fixed at process startup so schemas never change
  mid-session.
- Add the `integrations/dsh/envoy-dsh` DeepSeek Harness bundle: one Plugin
  Manager install mounts plain `envoy mcp` (core default), registers the Envoy
  skill, and enables link-first routing through `agent/pre-step` while
  preserving reading, discovery, expansion, and visual handoff behavior;
  advanced tools remain available with `ENVOY_MCP_TOOLSET=full`.
- Add Claude Code and Codex plugins (`integrations/claude-code`,
  `integrations/codex`) sharing the `envoy hook prompt` URL detection,
  private-address filtering, explicit opt-out, and fail-open policy. The notice
  language defaults to `auto` (Chinese prompt → `zh`, otherwise `en`). Claude
  Code loads plugin hooks directly; Codex 0.156+ only loads user-level hooks,
  so run `envoy hook install --host codex` once to write
  `~/.codex/hooks.json`.
- Routing only covers user-supplied links, video/audio, and reads that need
  full-source evidence. It does **not** replace the host's web search; the
  model uses bounded reads plus `envoy_expand` / `envoy_search` to control
  context.
- Add macOS Vision and RapidOCR OCR backends, default the language to `auto`
  (Chinese first, English compatible), add `envoy ocr status|test`, and support
  `ENVOY_OCR_BACKEND` / `ENVOY_OCR_LANG`.
- Add a DSH skill generator and tests that adapt every MCP tool name to
  `mcp__envoy__*` (four exposed by `core`, all ten under `full`) and keep
  generated files in sync with the CLI version.
- `envoy_read` now accepts a local file path or `file://` URL directly (video
  goes through on-device Whisper; the original file is never uploaded), and a
  failure carries its reason in both `content[0].text` and
  `structuredContent.errors[0].details` instead of a bare `source_unavailable`.
- Every read result carries the actionable handle in `content[0].text` —
  `material_id`, `source_revision`, and "continue with `envoy_search` /
  `envoy_expand`, do not re-read the URL" — so a host that drops
  `structuredContent` can still continue. Reading the same URL again answers
  from the material retained in the process
  (`served_from_retained_material`, no network call); pass `refresh: true` for
  a deliberate new read, and a refresh that hits sign-in, a challenge, or a
  source error falls back to the retained material with a `refetch_error`
  notice instead of `blocked`. This server declares no MCP resources
  capability, so an empty `list_mcp_resources` is by design; material only
  travels in `structuredContent`.
- Downloaded source video is now **not kept by default**, and retention is
  explicit: a read may pass `retention.raw_media: persistent` (with
  `derived_ttl_seconds`) to keep the file under Envoy's data root, where a repeat
  read of the same `source_revision` reuses those bytes
  (`raw_media_reused: true`) instead of downloading the same 19.6 MB again.
  `envoy cache status` reports a `video_media` category and `envoy cache prune`
  removes orphaned media directories.
- A missing ASR runtime no longer costs a download first: the video read returns
  `partial` immediately with `media_fetched: false`,
  `media_fetch_skipped: local_asr_unavailable`, and the install hint, instead of
  fetching a whole video for a transcription that cannot run.
- Add `envoy asr status [--json]`: the model in use, the engine, whether the
  checkpoint is on disk, and the next step; `envoy doctor` now prints a five-line
  summary of the Whisper model, ffmpeg/ffprobe, browser setup, and imported
  cookie count. Other checkpoints already on disk are listed
  (`asr_models_cached`) but never silently replace an explicit or persisted
  model selection.
- Long transcripts no longer truncate silently: beyond 200 segments the result
  carries `transcript_segments_returned` and `transcript_truncated: true`, and
  `unresolved` names the second to continue from (`scope.start_seconds`) instead
  of leaving a partial transcript looking complete.
- Frame seeks are clamped inside the reported duration (`-ss` never exceeds
  `duration - 0.05`), so a tail frame request no longer comes back empty.
- A page chapter list can be short because the page has not finished loading:
  when the last chapter ends before 90% of the duration the result carries
  `chapters_incomplete: true` and `page_chapter_span`, so a half list is not
  presented as the full table of contents.
- Windows cookie import is implemented: the master key is unwrapped with DPAPI
  from `os_crypt.encrypted_key` in `Local State`, and `v10` values are decrypted
  as AES-256-GCM (pure Python, no new dependency). Chrome 127+ `v20` app-bound
  values need the browser elevation service, so they fail explicitly and point
  at `ENVOY_VISIBLE_BROWSER=1` instead of reporting a generic decryption error.
  This path is covered by NIST/McGrew vectors and injected DPAPI unit tests; it
  has not yet run on a real Windows host.
- The `envoy_read` tool description now declares the advanced blocks (`budget`,
  `retention`, `refresh`) and `envoy_observe_visual` declares `session_id`, so a
  model need not guess; the JSON schema still declares only required fields so
  the per-request tool prefix stays small.
- Page-video binding no longer takes the first address that looks like a player:
  `envoy_read` confirms candidates through feed JSON-LD `contentUrl`,
  `og:video`, player state, the main player's `currentSrc`, and URL identity,
  and ranks byte size only among mirrors already attributed to one file. When
  it cannot confirm one file it **does not download**, returns
  `media_selection: "unconfirmed"`, and hands the visual choice back to the
  model. Probing follows redirects (at most 5 hops, at most 64 KiB per hop) and
  charges the bytes read to the download budget.
- Long transcripts are delivered in shared-budget slices:
  `transcript_processed_until_seconds`, `transcript_delivered_until_seconds`,
  `transcript_segment_count`, `transcript_unprocessed_seconds`,
  `continuation_available`, and `transcript_continuation_start_seconds` let a
  caller resume from the second it has not read instead of mistaking a
  truncated transcript for a complete one.
- Retained-material cache fixes: a blocked refetch no longer poisons the cache
  and falls back to the existing material with `refetch_error`;
  `PublicPageError` keeps `needs` and `request_id`; OCR comparison is
  symmetric; the URL fragment is part of the cache key; a `visual_observation`
  is not passed off as a plain read; only `refresh` strictly equal to `true`
  forces a refetch; `compact` is an independent cache dimension.
- Cookie domain scope now uses the public-suffix private list and registrable
  domains (20 hosting suffixes), so hosts such as `www.ck`,
  `city.kawasaki.jp`, and `*.compute.amazonaws.com` match by site rather than
  by suffix; single-label hosts accept only `localhost` and IP literals, and
  everything else fails closed. Cookie-import errors now ask the human to sign
  in once in their own terminal instead of printing a runnable environment
  variable command.
- Evaluation methodology fixes: grading uses terminal answers only, stamps
  `answer_source` on every row, and admits transcript-recovered text only
  behind an explicit `INCLUDE_RECOVERED=1` diagnostic switch; citations count
  only article-level `citation_hits` while host attribution is a diagnostic
  column; every table footnote states the facts threshold and the duplicated
  516 count; token comparisons report a multiplier and say Envoy is more
  expensive, never a negative percentage that reads as savings. The acceptance
  record and artifacts are regenerated from the recomputed run, withdrawing
  `81/516`, `29 vs 42`, `95/120`, and the other superseded numbers.

**Known boundaries**

- Codex 0.156+ ignores plugin-supplied lifecycle hooks; the plugin provides
  MCP only, and the hook must be installed at user level.
- Vision OCR is macOS-only; RapidOCR/PaddleOCR require optional extras, and
  PaddleOCR/RapidOCR paths are mock-tested rather than validated on every
  platform.

## 0.1.6 - 2026-10-22

### 中文

- 原创代码与文档采用 Apache-2.0；发行包包含 `LICENSE` 和 `NOTICE`。
- 网络、依赖、登录或验证恢复后，允许使用同一 operation key 重试可恢复的读取；已完成材料与视觉交接可复用。
- 增加实验性小红书图文/分享链接路由，保留图集来源、顺序，并明确未知总量。
- 扩展常见平台 URL 路由与 headless 回退；路由可识别不代表平台已真实验收，也不代表绕过站点限制。
- 结构化报告 HTTP 404，不将其直接推断为删除或封锁；仅使用用户配置或明确认可的可信代理。
- 将 Agent 安装入口前置，说明 Skill、runtime、MCP 的分步配置，并增加注意脱敏的反馈表单。

**已知边界**

- Whisper 与 FFmpeg 为可选依赖；缺少 ASR 或只有稀疏帧时，不能视为完整视频证据。本版未新增平台真实验收声明。
- 抖音主页发现为实验能力：规范作者主页、最多保存 100 个候选、快照内分页；不支持日期范围检索，批量预算由宿主记账。
- 独立 runtime 暂不支持扫描版 PDF OCR。
- v1.0 前仍需重复验证全新安装和真实链接、ASR 恢复流程，并完成宿主实际用量对比。

### English

- Adopt Apache-2.0 for original code and documentation; include `LICENSE` and
  `NOTICE` in distributions.
- Retry recoverable reads with the same operation key after network,
  dependency, login, or verification recovery; reuse completed materials and
  visual handoffs.
- Add experimental Xiaohongshu image-note/share routing with source-bound
  ordering and explicit unknown-total coverage.
- Expand common platform URL routing and headless fallback. URL routing does
  not imply real-world acceptance or bypass site restrictions.
- Return structured HTTP 404 diagnostics without assuming deletion or
  blocking. Use only configured or explicitly approved trusted proxies.
- Put Agent installation first, clarify separate Skill/runtime/MCP setup, and
  add redaction-aware feedback forms.

**Known boundaries**

- Whisper and FFmpeg are optional. Missing ASR or sparse frames are not full
  video evidence. This release adds no new real-platform acceptance claims.
- Douyin discovery is experimental: canonical author URLs, up to 100 saved
  candidates, snapshot pagination, no date-range query, and host-accounted
  batch budgets.
- Scan-only PDF OCR is unavailable in the standalone runtime.
- v1.0 readiness still requires repeatable fresh-install and real-link
  acceptance, ASR recovery validation, and measured host-usage comparisons.
