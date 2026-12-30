# envoy-manager · Envoy 数据管理（DSH 插件）

在 DeepSeek Harness 左侧栏增加一个「Envoy」入口，用来查看、同步、删除、迁移 Envoy 蒸馏出来的数据。

![envoy-manager 管理页](docs/screenshot.png)

## 功能

- **归档库**：把 Envoy 读过的材料按来源平台 + 标题整理成文件夹（`<root>\<platform>\<folder>\`）
- **同步**：扫描 `~/.envoy/materials/mat-*.json`，复制进库并写入 `meta.json` / `transcript.txt` / `material.json`
  - 手动「同步 Envoy 缓存」按钮
  - 打开页面自动同步（60 秒内最多一次）
  - DSH / 插件启动时自动同步（开关可关）
  - Envoy 同作品的普通材料副本会合并进 `douyin_read` 的图文/视频归档（追加 `material_ids` 与 `materials/`），不重复显示；被合并的副本目录保留在数据根 `.merged/`
- **管理页**：平台筛选（抖音/B站/YouTube/GitHub/网页/本地）、搜索、显示旧版本、表格（标题/作者/平台/时间/大小）、详情（文件清单 + 文本预览）、100 条/页分页
- **删除**：单条 / 批量 / 清空整个平台；默认保留 Envoy 缓存，可单次勾选清理（`mat-*.json` + `.expires`）；只清理成功删除且无保留条目引用的材料；越界路径拒绝
- **Envoy 缓存统计**：`envoy cache status --json` 的分类占用；「清理过期缓存」先 dry-run 展示可回收量再确认执行
- **设置**：数据根目录（可迁移）/ 运行环境位置 / 两个自动同步开关 / Envoy 可执行文件路径 / 抖音读取环境（`douyinToolsDir` / `douyinPython`）
- **抖音读取**：新 DSH 工具 `douyin_read`（Chromium 浏览器页面内 detail → 本地转写 + 字幕 OCR 校正 → 入库）；用户消息里的抖音链接自动路由到它（覆盖 envoy_read 的默认提示）
- **抖音图文帖**：`douyin_read` 识别 `/note/<id>` 短链与规范链接：浏览器打开图文页，提取 `tplv-dy-aweme-images` 无水印原图与 `dySwiperSlide` 计数，按相册顺序下载原图并归档（`images/` + `meta.json`）；不走 `aweme_detail` 和视频转写；与已有视频/图文按 aweme_id 判重
- **抖音登录**：管理页「抖音登录」卡片（状态检测、打开浏览器扫码登录、导入 cookies.txt、清除登录态）

## 安装

1. 插件源目录：`<你的仓库目录>`
2. 用 DSH 的 `plugin_manager` 装本地目录，或在 DSH「插件」页里添加本地目录：

   - `plugin_manager`：`action=install_bundle`，`target=<你的仓库目录>`
   - 装完若页面未刷新，刷新一下 DSH 页面即可在侧栏看到 **Envoy**

3. 依赖与环境（用户实际要装什么）：

   | 组件 | 谁负责 | 说明 |
   |---|---|---|
   | DSH 桌面端 | 已有 | 自带 Node（≥20），无需额外 npm 依赖 |
   | Envoy / envoy-dsh 插件 | 前置生态（用户已有） | 读链接生成材料、缓存统计；没有它时归档浏览 / 抖音读取仍可用 |
   | Envoy CLI | 自动探测 | 仅 `cache status/prune` 用；探测顺序：设置 `envoyBin` → `ENVOY_BIN` → `%LOCALAPPDATA%\envoy-dsh\runtime\Scripts\envoy.exe`（macOS/Linux 为 `~/.local/share/envoy-dsh/runtime/bin/envoy`、`~/.local/bin/envoy`）→ PATH。没装时除缓存统计/清理外功能正常 |
   | 抖音运行环境（uv/Python + yueying/Playwright/OCR/ffmpeg） | **插件自动安装** | 打开 Envoy 页面即自动准备（默认位置见「安装位置与磁盘占用」，约 2–4 GB）；pip 先并行探测各镜像响应时间，从最快的开始装、失败按序重试；依赖固定 `av<14`（兼容 faster-whisper）；没 uv 时从 清华 → 华为 → 腾讯 → 官方 → 阿里 镜像下载 uv（实测约 5 MB/s）；失败时页面显示日志与重试 |
   | 语音模型 large-v3-turbo | **自动**（安装时预下载） | 优先 ModelScope 镜像（约 1.6 GB），失败回退 HuggingFace；与依赖安装并行下载；已下载的文件跳过；中断后的 `.part` 文件用 Range 续传 |
   | 浏览器 | 自动选择：本机 Edge → 本机 Chrome → Playwright 自带 Chromium | 不再要求必装 Edge。本机有 Edge/Chrome 就直接用；都没有时自动下载 Playwright Chromium（约 170 MB）到运行环境目录。Safari / WebKit 会被抖音风控拦截，不支持 |

## 安装位置与磁盘占用

插件涉及的所有目录如下（Windows 示例按 `%USERPROFILE%` 展开；macOS/Linux 对应 `~`）：

| 内容 | 默认位置 | 大致占用 | 怎么改 |
|---|---|---|---|
| 归档数据 `dataRoot` | Windows `%USERPROFILE%\envoy-data`；macOS/Linux `~/envoy-data` | 随使用增长（每个视频含 `src.mp4`） | 管理页「设置」→ 数据位置 →「更改位置」，可勾选迁移现有数据 |
| 抖音运行环境 | **Windows**：自动挑一个剩余空间 ≥ 8GB 的非系统盘，装到 `<盘符>:\envoy-manager-runtime`（如 `D:\envoy-manager-runtime`）；没有符合条件的非系统盘时退回 `%USERPROFILE%\.envoy-manager\douyin-runtime`。**macOS/Linux**：`~/.envoy-manager/douyin-runtime` | 约 2–4 GB（CUDA 依赖较大时更多） | 管理页「设置」→ 运行环境位置（必须绝对路径，留空用默认）；或环境变量 `DOUYIN_RUNTIME_DIR` |
| 语音模型 | `<运行环境>/models/faster-whisper-large-v3-turbo/` | 约 1.6 GB | 跟随运行环境目录 |
| Playwright Chromium | `<运行环境>/browsers/` | 约 170 MB（仅本机没有 Edge/Chrome 时下载） | 跟随运行环境目录 |
| 安装缓存 | `<运行环境>/uv-cache/`、`python/`、`pip-cache/`、`hf-cache/` | 视安装过程，数 GB | 默认跟随运行环境目录；如果你已设置 `UV_CACHE_DIR`、`UV_PYTHON_INSTALL_DIR`、`PIP_CACHE_DIR`、`PLAYWRIGHT_BROWSERS_PATH`、`HF_HOME`，则优先用你的设置 |
| 浏览器 profile（登录态） | `<运行环境>/edge-profile/`、`chrome-profile/`、`chromium-profile/`（按实际使用的浏览器） | 几十到几百 MB | 跟随运行环境目录；不建议手动改 |
| 设置文件 | `%USERPROFILE%\.envoy-manager\settings.json`（macOS/Linux `~/.envoy-manager/settings.json`） | 几 KB | 环境变量 `ENVOY_MANAGER_SETTINGS` 指定完整文件路径 |
| 工具结果日志 | `%USERPROFILE%\.envoy-manager\tools-result.log` | 很小 | 跟随用户目录 |
| Envoy 上游缓存 | `~/.envoy/materials/` | 由 Envoy 管理 | Envoy 自身设置（本插件读取 `ENVOY_HOME`） |
| DSH 自身目录 | `~/.dsh/`（profile、插件配置、pnpm 等） | 由 DSH 管理 | 插件改动不了，随 DSH 安装位置 |
| envoy-dsh 的 Envoy CLI 运行时 | Windows `%LOCALAPPDATA%\envoy-dsh\runtime`；macOS/Linux `~/.local/share/envoy-dsh/runtime` | 由 envoy-dsh 管理 | 由上游 envoy-dsh 插件管理 |

说明：

- **非必要不装系统盘**：体积最大的抖音运行环境（Python 依赖、模型、可选的 Chromium、安装缓存）默认会优先放到 Windows 非系统盘；归档数据 `dataRoot` 也可以在设置里改位置。
- 修改「运行环境位置」后，需要重新安装运行环境才会装到新目录；旧目录不会自动迁移或删除，确认新环境可用后自行清理旧目录。
- **仍然会落在系统盘（Windows 默认 C 盘）的内容**：
  - `~/.dsh`：DSH 自身的 profile 和插件配置，由 DSH 管理，本插件没有控制权。
  - `~/.envoy-manager/settings.json` 和 `tools-result.log`：很小；可以把 `ENVOY_MANAGER_SETTINGS` 指到别处，但日志文件仍跟用户目录。
  - `~/.envoy`：Envoy 上游的缓存目录，属于 Envoy；可用 `ENVOY_HOME` 调整。
  - `%LOCALAPPDATA%\envoy-dsh\runtime`：envoy-dsh 插件的运行时，属于上游插件。
  - 系统临时目录（`%TEMP%` / `/tmp`）：cookie 导入的临时 JSON 等，用完立即删除，不长期占用。
- Linux 上 Playwright 自带 Chromium 可能缺少系统库（如 `libnss3` 等）；如启动报缺库，需要管理员安装对应系统库（`python -m playwright install-deps chromium`）。

## 数据布局

```
<dataRoot>\                       （Windows 默认 %USERPROFILE%\envoy-data；macOS/Linux 默认 ~/envoy-data）
  _index.json
  douyin\
    【作者的作品】-标题\
      meta.json
      transcript.txt
      douyin-detail.json
      digest\                  （字幕/转写/报告/关键帧等 digest 产物）
      src.mp4
      material.json            （Envoy 来源的条目才有）
  bilibili\ ...
  youtube\ ...
  github\ ...
  web\ ...
  local\ ...
```

- 平台：`douyin` / `bilibili` / `youtube` / `github` / `web` / `local`（本地视频）
- 文件夹命名：`【作者的作品】-标题`；作者取不到 → `标题-8位hash`
- 清洗：非法字符 `\ / : * ? " < > |` 去掉，折叠空白，去尾部点/空格，最长 80 字符；重名追加 ` (2)`
- 去重：`source_url + source_revision`；同一 URL 多个 revision 都保留，按 `captured_at` 最新的标 `is_latest: true`（默认只显示最新）
- 过期：`expires_at` 已过的 material 跳过

## 设置

存放：`%USERPROFILE%\.envoy-manager\settings.json`（可用 `ENVOY_MANAGER_SETTINGS` 覆盖路径）

```json
{
  "dataRoot": "C:\\Users\\<your-name>\\envoy-data",
  "autoSyncOnOpen": true,
  "autoSyncOnStart": true,
  "envoyBin": "",
  "douyinRuntimeDir": "",
  "douyinToolsDir": "",
  "douyinPython": ""
}
```

- 修改数据位置：设置区输入新路径 → 勾选/取消「迁移现有数据」→「更改位置」
  - 迁移：目标必须为空 → 拷贝 → 校验索引条目数 + 各条目目录 → 写设置 → 清理旧库自己的文件
  - 不迁移：只改设置，旧数据留在原处
- 若目标非空会报错（避免覆盖）
- 修改运行环境位置：设置区「运行环境位置」输入绝对路径 →「保存设置」；留空表示用默认位置（见上一节）
- 手动指定已有环境：`douyinToolsDir`（包含 `uv/tools/yueying`、`models/faster-whisper-large-v3-turbo`、浏览器 profile）或 `douyinPython`
- 相关环境变量：`DOUYIN_RUNTIME_DIR`（运行环境目录）、`DOUYIN_BROWSER_CHANNEL`（`msedge` / `chrome` / `chromium`，默认自动检测）、`DOUYIN_BROWSER_PROFILE`（profile 目录）、`DOUYIN_TOOLS_DIR` / `DOUYIN_PYTHON`（已有环境）

## 抖音读取（douyin_read 工具）

- 用户消息里出现 `douyin.com` / `v.douyin.com` 链接时，插件会在 `agent/pre-step` 注入路由提示：**抖音链接用 `douyin_read`，不要用 `mcp__envoy__envoy_read`**
- 工具 `douyin_read({ url, full? })`：启动浏览器（本机 Edge / 本机 Chrome / Playwright 自带 Chromium）在页面内 fetch detail 接口 → 下载 mp4 → yueying 转写 + 字幕后处理 → 归档；首次读取返回转写（默认上限 20000 字，超出截断并附归档路径）
- 重复读取已归档视频：默认只返回标题/作者/字数/归档路径 + 短预览，不重发全文；传 `full=true` 可返回完整转写（并绕过 20000 字默认输出上限）。转写很短时直接返回全文，避免回执比原文更长；归档 `transcript.txt` 始终保留完整文本；图文帖输出不变
- 运行环境：
  - **首次使用自动安装**：打开 Envoy 数据管理页时会检测运行环境（默认位置见「安装位置与磁盘占用」），缺少 Python 依赖则自动安装（用 uv 或本机 Python 3.10–3.13 创建 venv，pip 安装 yueying/Playwright/OCR/ffmpeg（固定 `av<14`），约 2–4 GB；pip 先并行探测各镜像响应时间，从最快的开始装、失败按序重试；管理页显示进度、耗时与日志）
  - **浏览器**：自动按 Edge → Chrome → Playwright Chromium 选择；没有系统 Edge/Chrome 时自动下载 Playwright Chromium（约 170 MB）到运行环境目录。不同浏览器使用不同 profile 目录，切换浏览器后需要重新扫码登录
  - **语音模型**：安装时从 ModelScope 镜像预下载 `large-v3-turbo`（约 1.6 GB），失败回退 HuggingFace；与依赖安装并行下载；已下载的文件不会重复下载；中断后的 `.part` 文件用 Range 续传；也可设 `HF_ENDPOINT` 使用其它 HF 镜像
  - 也可手动指定已有环境：`douyinToolsDir`（包含 `uv/tools/yueying`、`models/faster-whisper-large-v3-turbo`、profile）或 `douyinPython`；对应环境变量 `DOUYIN_TOOLS_DIR` / `DOUYIN_PYTHON`
- 归档位置：`<dataRoot>/douyin/【作者的作品】-标题/`（`digest/`、`douyin-detail.json`、`meta.json`、`transcript.txt`、`src.mp4`）
- 字幕 OCR 管线：
  - `douyin/ocr_subtitle.py`：默认 1 秒一帧；有 ASR 时先抽约 10 张全帧探针，用句子级时间戳（优先 `transcript.srt`，否则 `transcript.txt` 段落）按"与语音重合的字幕行"自动定位字幕带（0.12 搜索窗，避开字幕上方的图表/标签行；无 ASR 时回退固定 y 71%–90%）；OCR 框按行聚类排序，过滤低分框（<0.7）、重叠框和贴边短水印，超大字形帧检测失败时半尺寸重试
  - 时间优化（2026-12-28）：空白帧保守预筛（`--prefilter off|shadow|on`，默认 on；环境变量 `DOUYIN_OCR_PREFILTER`）、pHash+文本掩码去重（默认开；`--no-mask-dedup` / `DOUYIN_OCR_MASK_DEDUP=0` 关闭）、probe 10 帧并行（`--probe-workers`，默认 10，`1` = 串行）；6 条评测样本输出与优化前逐字一致
  - `douyin/correct_transcript.py`：质量闸门（乱码拉丁串占比、与 ASR 同时间字符重合度、数字/长度）结果写入 `digest/ocr-gate.json`；不通过时清理旧的推导文件（corrected / subtitle / term-map / 05-diff / citations），原始 `subtitle_ocr.*` 保留排查
  - 返回文本优先级：`ocr-gate.json` 通过时 `transcript-subtitle.txt` 优先，否则 `transcript-corrected.txt` → `transcript.txt`；没有闸门记录的旧归档视为未校验，不优先返回字幕原文
  - 回归测试：`python test/test_ocr_gate.py`（质量闸门+术语映射）；OCR 评测：`python test/ocr_eval.py --runs <含各视频 OCR 输出目录的目录>`，人工校对样本在 `test/fixtures/ocr/`
- 登录：
  - 公开抖音作品无需登录即可读取（已实测）
  - **建议用不重要的抖音账号登录**（例如新注册一个专门给 AI 用的小号），降低账号风险；不要让 AI 使用你的主力账号
  - 需要登录时：管理页「抖音登录」→「打开浏览器扫码登录」，在弹出的浏览器窗口里用抖音 App 扫码；登录态只留在专用浏览器 profile，不导出明文文件
  - 登录态按浏览器分开保存：`edge-profile` / `chrome-profile` / `chromium-profile`；管理页登录卡片会显示当前浏览器和运行环境目录
  - 也可导入浏览器扩展导出的 Netscape `cookies.txt`：在界面填路径后点「导入 cookies」，注入成功后源文件会被删除
  - 「清除登录态」清理当前专用 profile 的 cookie
  - cookie 值不写日志 / 不进入模型上下文 / 不进入仓库

## HTTP 接口（仅本机回环）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/envoy-manager/status` | 版本、根目录、条目数、上次同步、`douyinRuntimeDir`、`douyinBrowserLabel` |
| POST | `/envoy-manager/sync` (`?auto=1`) | 同步 Envoy 缓存（auto 受开关与 60s 节流约束） |
| GET | `/envoy-manager/entries` | 条目列表 + 大小 + 分平台计数 |
| GET | `/envoy-manager/entry?dir=...` | 单条详情 + 文本预览 |
| POST | `/envoy-manager/delete` | `{dirs:[...], removeEnvoyCache:true}` |
| POST | `/envoy-manager/delete-platform` | `{platform, removeEnvoyCache}` |
| GET | `/envoy-manager/cache` | Envoy 缓存分类统计 |
| POST | `/envoy-manager/prune` | `{dryRun:true}` / `{dryRun:false}` |
| GET/POST | `/envoy-manager/settings` | 读取/保存设置（支持 `douyinRuntimeDir`，非空须为绝对路径） |
| POST | `/envoy-manager/settings/root` | `{dataRoot, migrate}` |
| GET | `/envoy-manager/douyin/status` | 抖音登录态（`logged_in` / `logging_in` / cookie 数），以及 `browser_label`、`douyin_runtime_dir` |
| POST | `/envoy-manager/douyin/login` | 打开专用浏览器登录窗口 |
| POST | `/envoy-manager/douyin/import-cookies` | `{path, deleteSource}` 导入 Netscape cookies.txt |
| POST | `/envoy-manager/douyin/logout` | 清除登录态 |
| POST | `/envoy-manager/douyin/setup` | 手动启动 / 重试抖音运行环境安装 |
| GET | `/envoy-manager/douyin/setup/status` | 安装进度（`running` / `done` / `error` / `log`） |

## 删除语义

- 库删除：删 `<root>\<platform>\<folder>` 并从 `_index.json` 移除
- 勾选「同时清理 Envoy 缓存」（默认关闭，仅本次有效）：接口须显式传入 `removeEnvoyCache: true`。仅清理成功删除且无保留条目引用的材料，按 `material_ids` 和 `source_url + source_revision` 同时匹配 `~/.envoy/materials/mat-*.json`，一并删 `.expires`
- 路径越界（`../`、绝对路径）一律拒绝

## 卸载与清理

- 卸载插件：`plugin_manager` `action=remove_bundle`，`target=envoy-manager`
- 卸载前建议备份 DSH profile 配置（`package.json`、`cordis.yml`、`cordis.patch.yml`、`pnpm-lock.yaml`），需要时还原即可
- 卸载插件不会自动删除以下目录，确认不再需要后可手动清理（删除前核对路径，数据不可恢复）：
  - 归档数据：设置里的 `dataRoot`（默认 `%USERPROFILE%\envoy-data`）
  - 抖音运行环境：设置里的运行环境位置或默认位置（如 `D:\envoy-manager-runtime`、`%USERPROFILE%\.envoy-manager\douyin-runtime`、`~/.envoy-manager/douyin-runtime`）；删除前先关闭 DSH，避免浏览器或 Python 文件被占用
  - 设置与日志：`%USERPROFILE%\.envoy-manager\settings.json`、`tools-result.log`

## 已知限制

- **抖音读取**依赖自动安装的 Python 运行环境（yueying / Playwright / OCR）和 Chromium 内核浏览器（Edge / Chrome，或自动安装的 Playwright Chromium）；首次安装约 2–4 GB 依赖 + 1.6 GB 模型 + 可选约 170 MB Chromium，耗时视网络而定（本机内网冷启动实测约 9 分钟，供参考）。公开视频实测无需登录，受限/需要登录的视频尚无专门测试样本
- **平台支持**：Windows 已验证真实读取与登录；macOS/Linux 已用 GitHub Actions 跑通测试套件，并在无头 Playwright Chromium 下实测能拿到抖音详情，但扫码登录、可见窗口、本地转写尚未用真机样本验证
- **Safari / WebKit 不支持**：抖音风控（Argus）会拒绝 WebKit 引擎，macOS 用户也不需要装 Safari 插件，直接用 Edge / Chrome / 自动下载的 Chromium
- **切换浏览器需重新登录**：登录态按浏览器 profile 分开保存（Windows 老用户的 Edge 登录态仍在 `edge-profile`）
- **Linux 系统库**：Playwright Chromium 可能缺系统库，需要管理员安装（见「安装位置与磁盘占用」）
- 页面文案目前只有中文（bundle 的 locale 元数据有中/英）
- 同步只在 DSH / 页面运行时触发；Envoy material 默认 24h 过期，长期不开 DSH 可能错过未同步的材料
- `~/.dsh` profile 与 DSH 版本升级后需留意 slot/接口兼容

## 开发 / 测试

```
cd <你的仓库目录>
node --check index.js client.js
node --test test/p2.test.mjs test/p4p5.test.mjs test/acceptance.test.mjs test/douyin.test.mjs test/delete-routes.test.mjs
```

共 41 项 Node 测试：平台识别 / 命名清洗 / 标题作者抽取 / 重名 / 越界 / 同步去重幂等 / 删除与缓存清理 / 根目录迁移 / 非空目标拒绝 / resolveEnvoyBin / frames 复制 / Netscape cookies 解析 / 抖音链接路由 / 工具渲染与截断 / cookies 导入校验 / 跨平台路径 / 浏览器检测与回退 / profile 分浏览器 / 安装缓存目录 / 默认运行目录选择 / PyAV 版本约束 / 断点续传 / OCR 闸门选文本 / 部分删除失败 / 共享引用 / 路径越界 / 两条删除接口显式授权。另含 12 项 Python 测试（`test_ocr_gate.py` 6、`test_note_gallery.py` 3、`test_ocr_prefilter.py` 3）。

安全说明见 [docs/SECURITY.md](docs/SECURITY.md)。

## License

Apache-2.0 · Copyright 2026 Skarn。见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。
