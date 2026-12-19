# 安全说明（抖音登录态 / cookies）

## 风险

浏览器导出的 `cookies.txt` 等同于登录凭证（`sessionid` 等）。任何人拿到它，在有效期内都可以冒充该抖音账号。

| 风险途径 | 说明 |
|---|---|
| 本地明文文件 | 同机其他账号 / 进程 / 恶意软件可读；同步盘备份会把它带到云上 |
| 误操作 | `git add`、发给别人、粘进聊天（会进入会话日志与模型上下文） |
| 浏览器扩展 | `cookies` 权限过宽、第三方扩展被污染或自动更新引入恶意代码 |
| 有效期长 | 抖音 cookie 常可用数周到数月，泄露窗口长 |

## 我们的做法

- **默认不登录**：公开抖音作品用真实 Chromium 页面（Edge / Chrome / 自带 Chromium）内 fetch 就能读取（实测 4/4 成功）
- **建议用不重要的账号**：例如新注册一个专门给 AI 用的小号；避免用主力账号登录，降低风险
- **扫码登录**：cookie 只留在专用浏览器 profile，由 Chromium 自身加密存储；不导出明文。profile 按浏览器分开，默认在运行环境目录下的 `edge-profile`（Edge）、`chrome-profile`（Chrome）、`chromium-profile`（Playwright 自带 Chromium），可用 `DOUYIN_BROWSER_PROFILE` 覆盖
- **导入 cookies.txt**：
  - 只接受 Netscape 格式（含 `#HttpOnly_` 前缀）
  - 只保留 `douyin.com` / `iesdouyin.com` 域名的 cookie；其他域名跳过
  - 必须含 `sessionid` / `sessionid_ss`，否则拒绝
  - 注入成功后删除源文件；失败则保留原文件，错误信息不含 cookie 值
  - 注入用的临时 JSON 写系统临时目录，用完立即删除
- **不进入日志 / 模型上下文**：接口返回值只给数量与布尔标记；`~/.envoy-manager/tools-result.log` 只记录工具名、参数键名与 `material_id`
- **清除登录态**：清空当前专用浏览器 profile 的 cookie
- **仓库**：`.gitignore` 已屏蔽 `cookies*.txt`、`*.cookies`、`edge-profile/`、`chrome-profile/`、`chromium-profile/`、`*.log`、`*.mp4` 等

## 浏览器扩展建议（可选 fallback）

- 推荐开源 MIT 的 `kairi003/Get-cookies.txt-LOCALLY`（仅本地处理，不上传）；也可用其它能导出 Netscape `cookies.txt` 的扩展
- 只授予 `douyin.com` 域的读取权限；不要在扩展里登录其它网站
- 导出后尽快在管理页导入（导入成功会自动删除源文件）；不要把 `cookies.txt` 放进 git、网盘同步目录或聊天
- GPL-3.0 的 Cookie-Editor 不并入本仓库（许可证不兼容）；用户自行安装使用不在本项目分发范围内

## 未做 / 限制

- 登录态依赖专用浏览器 profile 的自身加密（Windows DPAPI / macOS Keychain 等），未另外做一份加密备份
- 受限 / 私密视频的登录流程尚未用真实样本验证
- 路径解析已按平台区分（Windows 为 `Scripts/*.exe`，macOS/Linux 为 `bin/*`）；浏览器按 Edge → Chrome → Playwright 自带 Chromium 自动选择，没有系统 Edge/Chrome 时自动安装 Chromium。macOS/Linux 的无头详情抓取已验证，但扫码登录、可见窗口、本地转写尚未用真机样本验证，需要本机安装 Python 3.10–3.13（或 `uv`）
- 抖音风控会拒绝 WebKit 引擎，Safari / Playwright WebKit 不作为可用方案
