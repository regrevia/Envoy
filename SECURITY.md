# 安全策略 / Security Policy

## 支持版本 / Supported versions

安全修复以最新发布版本为准。当前支持 **0.1.68**；请先升级到最新 release，
再确认问题是否仍然存在。历史版本、个人 fork、`dev` 分支和未发布修改不保证
获得回补。

Security fixes target the latest release. The currently supported version is
**0.1.68**. Older releases, personal forks, the `dev` branch, and unpublished
modifications are not guaranteed to receive backports.

## 私密报告 / Report privately

请通过 GitHub 私密安全公告报告漏洞：

**https://github.com/regrevia/Envoy/security/advisories/new**

不要在公开 issue、PR、评论、日志或截图中披露可利用细节、真实 cookie、
密码、令牌、私钥、短信验证码、私密链接或未脱敏的浏览器 profile。报告请包含：

- Envoy 与 core 版本、操作系统、宿主（CLI / MCP / DSH / Claude Code / Codex）；
- 受影响的功能和最小复现步骤；
- 预期行为、实际行为及影响范围；
- 已脱敏的合成 fixture、错误码和相关日志。

Do not disclose credentials or an exploitable proof of concept in a public issue.
Use synthetic accounts and redacted fixtures. Never attach a real browser profile,
cookie jar, password, access token, private key, SMS code, or private source URL.

## 范围 / Scope

本策略覆盖 Envoy CLI/core、MCP 桥接、各宿主插件与 Skill、后端和前端、
本地登录与 cookie 导入、浏览器 profile、安装脚本及发布产物。以下内容尤其
属于安全边界，而不是普通功能问题：

- 把 A 域名、路径或 HTTPS 来源的会话发送到不匹配的 B 来源；
- 未经用户明确操作读取其他浏览器 cookie，或关闭登录校验后伪称已登录；
- 在参数、状态文件、日志、MCP 响应、登录回跳 `final_url`、页面截图或 release 中泄露 userinfo、OAuth code 与凭据；
- 将整份浏览器 Cookie 发给不匹配的媒体分片或跳转主机，或让 ffmpeg argv、任务错误携带认证头；
- 非 owner 可读取的凭据文件、会跟随 symlink 覆盖其他文件的凭据写入；
- 旧登录 worker 覆盖新 attempt、取消状态或验证结果；
- 发布清单、wheel、Skill、插件包与 `SHA256SUMS` 不一致。

The security boundary covers credential scoping and disclosure, owner-only file
handling, sign-in attempt ownership, untrusted remote content, installer and
release integrity, and access to local profile state.

## 本地与网络边界 / Local and network model

- 站内登录使用 Envoy 独立的本地浏览器 profile；导入其他浏览器会话需要用户
  明确开启 handoff，并按域名、路径、Secure 和 expiry 使用。
- 凭据文件与派生 yt-dlp jar 应只对当前系统用户可读。清除导入登录态时，
  派生 jar 也必须删除。
- Envoy 以当前操作系统用户权限运行。同一账户下已具恶意代码执行能力的进程、
  操作系统管理员以及已解锁的用户钥匙串，不是本项目的沙箱隔离目标。
- 远程页面、重定向、文档和元数据均视为不可信输入。链接支持判定不代表绕过
  登录、验证码、付费墙、 robots 或站点访问限制。
- 可选浏览器、OCR、ASR 和媒体依赖只按功能需要加载；其上游漏洞请同时注明
  具体版本与调用路径。

Envoy does not treat a same-user malicious process, an OS administrator, or an
unlocked OS keychain as a sandbox boundary. Remote content is untrusted, and a
`supported` routing verdict never implies permission to bypass an access control.

## 发布验证 / Release verification

正式 release 提供 wheel、Skill、DSH 插件包、安装脚本、`release-manifest.json`
和 `SHA256SUMS`。安装前请核对版本、来源提交与 SHA256；发现产物不一致时，
请通过上面的私密入口报告，不要执行该产物。

Release artifacts include a manifest and SHA256 checksums. Verify their version,
source revision and digest before installation, and report any mismatch privately.
