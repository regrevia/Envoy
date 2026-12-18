<a id="top"></a>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/brand/envoy-bird-paper.png">
    <img src="frontend/public/brand/envoy-bird-ink.png" alt="Envoy" width="104">
  </picture>
</p>

<h1 align="center">蒸馏一切链接</h1>

<p align="center"><strong>把链接分享给你的 AI</strong></p>

<p align="center">
  抖音 / B 站视频 / 图文、公众号文章、小红书、PDF / 视频 —— 一个链接，蒸馏出你需要的一切产物：摘要、Markdown、Wiki、知识库。
</p>

<p align="center">
  <a href="#安装">安装 Envoy</a> ·
  <a href="https://github.com/regrevia/Envoy/releases">下载发行版</a> ·
  <a href="https://github.com/regrevia/Envoy/issues/new/choose">反馈问题</a> ·
  <a href="#english">English</a>
</p>

也可以什么都不写：刷到一条干货视频、一篇笔记，丢个链接给 AI，让它直接当素材和参考。按「时序 + 关键帧 + ASR 转写」读，每一段都定到 `[mm:ss]`，AI 少花 token 就把你要的全部关键内容理解好，而不是先啃标题、推荐流和弹幕。

已验证适配 **Claude Code**、**Codex**、**DeepSeek Harness**。

> **两小时回放，先看哪五段？** 在含旁白、静音和音乐的合成样片上，Envoy 选出 5 段各 50 秒的候选，保留原片时间码。你可以只复核感兴趣的片段，也可以按自己的分钟报表找评论高峰。[试试回放选段和清单更新](docs/local-review.md)

Envoy 以本地命令行 `envoy` 和 Claude Code / Codex / DeepSeek Harness 的插件与 skills 交付，安装后即可在本机运行。

## 演示

[![两小时回放的五个候选片段](docs/demo/replay-plan.png)](docs/local-review.md)

60 秒演示：一条真实链接 → 直接拿到 `[mm:ss]` 字幕片段 → 没读到的范围显式列为待覆盖（读 TED 演讲 0–30 秒）。

![60 秒演示：链接 → [mm:ss] 片段 → 待覆盖](docs/demo/envoy-demo-60s.gif)

录制与复现命令见 [docs/demo/README.md](docs/demo/README.md)。

各站点实际能读到什么（YouTube / B 站 / Vimeo / Dailymotion / Instagram 的真实实测，含网络不通时自动走可信代理）见 [站点可读性说明](docs/acceptance/video-platforms-2026-11-06.md)。

## 安装

三个宿主各一行。安装脚本只要求 `curl`：uv 和 Python 3.11 它自己装，装好会打印 `envoy install: runtime … protocol … browser …`。

```sh
# Claude Code
curl -fsSL https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.sh | sh -s -- claude-code

# Codex
curl -fsSL https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.sh | sh -s -- codex

# DeepSeek Harness —— 只装阅读插件，不带运行时
dsh plugin --profile desktop add envoy-dsh   # 桌面版
dsh plugin --profile web add envoy-dsh       # dsh web
```

默认是完整档：runtime + Chromium + Whisper `base` 权重，≈1.0 GB（178 + 683 + 141 MB），安装时备好渲染用的浏览器和本地转写模型。扫描 PDF 渲染与图片 OCR 另有可选依赖。Chromium 占其中 1–2 分钟，权重随后下载；两步都可以重跑补齐，幂等。磁盘吃紧或只在 CI/容器里跑，用 `--profile minimal`：只装 runtime（≈178 MB，读普通网页、PDF、图片），Chromium 与权重留给首次使用时的报错命令（`envoy browser setup`、`envoy asr install --model base`）。介于两者之间是 `--profile standard`（runtime + Chromium，≈860 MB，不求转写）。体积口径与平台差异见 [INSTALL.md](integrations/skills/envoy/INSTALL.md)。

不确定宿主是哪个：把最后一段换成 `auto`，脚本会识别已装的 Claude Code / Codex / DSH，都没有就写 MCP 条目（`mcp`、`skill` 也可以单独装；`all` 等同于 `auto`）。只想先看它要做什么，命令前加 `ENVOY_DRY_RUN=1`。从镜像或本地目录安装时，把下载根换成 `ENVOY_RELEASES_BASE`、清单地址换成 `ENVOY_MANIFEST_URL`（目录按 `v<版本>/` 放产物与 `SHA256SUMS`），默认值不变；整仓换到 fork 时设 `ENVOY_REPO`（默认 `regrevia/Envoy`）。Windows PowerShell 用 `irm https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.ps1 | iex`（默认 auto，指定宿主时下载后 `powershell -ExecutionPolicy Bypass -File install.ps1 dsh`）。

装完两条自检：

```sh
envoy doctor --json     # runtime.install.status 应为 pinned；完整档下 browser.ready 与 asr_model_available 也应为 true
envoy browser setup     # 最小档或换 Chromium 版本时用（约 683 MB），装完会自动清掉被替换的旧版本
envoy asr install --model base   # 最小档补齐 Whisper 权重（约 141 MB）；有 whisper.cpp 就只下 GGML 权重，没有才装 torch
envoy browser prune     # 回收旧版本浏览器下载（升级几次后缓存会翻倍），--dry-run 只报不删
```

升级就是重跑同一行；卸载、企业镜像、各宿主插件目录见 [INSTALL.md](integrations/skills/envoy/INSTALL.md)。

## 能做什么

**关键帧** — 视频里的 PPT、图表、演示画面按时间点抽帧交给 AI 看，不用来回拖进度条。

**视频理解** — 优先读公开字幕；没有字幕时对指定时间段跑本地 Whisper，返回带 `[mm:ss]` 的转写片段。

**图文** — 网页、公众号文章、PDF、图片帖，变成干净正文、图片和来源。

**知识库 / Wiki** — 长视频整段读完，按主题分节，每条结论带时间戳，直接放进 Obsidian、Notion。

## 怎么用

把链接或文件交给 AI，直接说你想知道什么。Agent 会按问题和可用工具选择读文字、查看画面或检查视频。

- “这段访谈里，嘉宾为什么改了主意？给我时间点。”
- “看看第 2 分钟的动作是怎么衔接的。”
- “接着上次读到的地方，整理这份 PDF 剩下的章节。”

需要更具体的交付格式时，可以这样说：

> 把这条视频整理成知识库：`https://www.bilibili.com/video/BV...`
>
> 先读前 10 分钟，按主题分节；每条结论后标注 `[mm:ss]`；没覆盖到的部分单列“待补”，不要猜。

材料到手就已经分好段、带定位，所以产出可以直接引用：

```markdown
## 2. 为什么选择固定轮

- 固定轮把连续动作拆成可复用的阶段，便于逐段调试。[04:18]
- 作者对比了三种方案，并给出取舍条件。[07:02]
- 这一段没有展示实际测试数据；待补。[09:31]
```

## 工作原理

1. **取材料** — 打开链接，拿到标题、正文、字幕或转写、PDF 文本、图片。
2. **带定位** — 切成片段并附 `video_time` 或来源坐标，给一个 material id。
3. **按需续读** — `envoy_search` 定位关键词，`envoy_expand` 补齐没读的部分，不重拉整页。
4. **缺口照实报** — 没字幕、要登录、模态缺失、下载预算不够，标记为未覆盖，不写成结论。

浏览器在后台运行，遇到登录或验证才请你接管。接入方式是 Agent Skill + MCP，Claude Code、Codex、DeepSeek Harness 各有插件（Codex 0.156 起需执行一次 `envoy hook install --host codex`）。

## 评测

两组使用相同模型和题目，每组 20 个任务包 × 3 轮提问。两组时间上限不同，未人工判定答案正确性。正常结束率仅反映任务执行情况。题目与来源冻结在 `benchmarks/fixed-set-v1`。

| 发生了什么 | 没装 Envoy | 装了 Envoy |
| --- | --- | --- |
| 进程正常结束且未报告无法读取 | 22%（13/60） | **92%（55/60）** |
| 跑到超时也没结论 | 68%（41/60） | **0%** |
| 答案至少命中一条参考事实关键词 | 23%（14/60） | **82%（49/60）** |
| 参考事实关键词覆盖率 | 9.1%（47/516） | **38.2%（197/516）** |
| 第一次拿到证据（中位） | 88 秒 | **48 秒**（少 45%） |
| 回答长度（中位） | 3,125 字 | **8,142 字**（2.6 倍） |
| 空回答（另一组 60 对） | 31 处 | **0 处** |

## 链接兼容性

123 条真实链接（新闻、公众号、B站、播客、PDF、论坛、代码文档……）跑了一遍，看三件事：

| 看什么 | 结果 |
| --- | --- |
| 100 条链接里，能拿到可用材料 | **80 条（80.5%）** |
| 能连上的 100 条里，能读出正文 | **93 条（92.5%）** |
| 打不开的链接要干等多久 | **26 秒**（原来 77 秒，少了 67%） |

「可用」= 能直接作为素材引用，或已经整理成带定位的材料。

复算：`scripts/acceptance/link_coverage.py`。

## 本地 Web 界面（Docker）

Claude Code / Codex / DSH 的插件与 skills 在本机运行。需要任务与产物界面时，可用 Docker 启动 FastAPI + Next.js + MySQL Web 界面。

需要 Docker Desktop，仓库根目录：

```bash
cp .env.example .env
docker compose up -d --build
```

前端 `http://127.0.0.1:8200`，后端健康检查 `http://127.0.0.1:8140/api/v1/health` 返回 `{"status":"ok"}`。`docker compose ps` 里 `mysql`、`redis`、`backend`、`frontend` 都 `healthy` 即可用；MySQL 首次启动会自动执行 `sql/` 下的建表脚本，上传与导出都写在 `envoy_runtime` 卷里，默认不需要对象存储。首次构建会拉 MySQL 8.4、Redis，并在后端镜像里装 FFmpeg、Tesseract、Chromium，耗时几分钟。`docker compose down` 保留数据卷；只有 `down -v` 会删库和本地文件。端口、密码、模型配置都在 `.env`，构建加速与排错见 [Docker 一键启动](docs/quickstart-docker.md)。

## 文档

- [安装、更新与 MCP 配置](integrations/skills/envoy/INSTALL.md)
- [Claude Code 插件](integrations/claude-code/envoy/README.md)
- [Codex 插件](integrations/codex/envoy/README.md)
- [DeepSeek Harness 插件](integrations/dsh/README.md)
- [产品与技术状态](docs/architecture/agent-link-reader-status.md)
- [平台真实验收矩阵](docs/acceptance/platform-coverage-matrix-2026-10-21.md)
- [链接覆盖基线与复测](docs/product/link-coverage-benchmark.md)
- [登录扫码交接](docs/product/qr-signin-handoff.md)
- [版本记录](CHANGELOG.md)
- [安全与隐私说明](NOTICE)
- [社区集成](docs/community-integrations.md)

<a id="english"></a>

## English

<p align="center"><a href="#top">中文</a></p>

<h3 align="center">Distill any link</h3>

<p align="center"><strong>Share a link with your AI</strong></p>

<p align="center">
  A public YouTube / TED talk, a Bilibili or Douyin video, a TikTok clip, a PDF, a WeChat article, a Xiaohongshu note — one link, every artifact you wanted out of it: a summary, Markdown, a wiki, a knowledge base.
</p>

Or write nothing at all: when a video or a note is worth keeping, hand the link to the AI and let it work from the material itself as source and reference. It is read as ordered segments with keyframes and ASR transcripts locatable to `[mm:ss]`, so the AI grasps everything that matters on far fewer tokens instead of chewing through the title, the recommendation rail and the danmaku.

Verified on **Claude Code**, **Codex**, and **DeepSeek Harness**.

> **Which five moments should I review first?** On a two-hour synthetic replay, Envoy proposed five 50-second windows before any transcription. Review only the windows you choose. [Examples](docs/local-review.md)

Envoy ships as the local `envoy` command plus plugins and skills for Claude Code, Codex, and DeepSeek Harness. Install it once and run the complete link-reading workflow on your machine.

### Try it in 60 seconds

One real link → returned `[mm:ss]` transcript segments → whatever was not reached listed as pending coverage (a TED talk read at 0–30 s).

![60-second demo: link → [mm:ss] segments → pending coverage](docs/demo/envoy-demo-60s.gif)

The recording and the commands to reproduce it are in [docs/demo/README.md](docs/demo/README.md); what each site actually returns is in [link support](docs/link-support-matrix.md).

### Install

One line per host. The installer only needs `curl`: it installs uv and Python 3.11 itself and prints `envoy install: runtime … protocol … browser …` when done.

```sh
# Claude Code
curl -fsSL https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.sh | sh -s -- claude-code

# Codex
curl -fsSL https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.sh | sh -s -- codex

# DeepSeek Harness — reading plugin only, no runtime
dsh plugin --profile desktop add envoy-dsh   # desktop app
dsh plugin --profile web add envoy-dsh       # dsh web
```

Codex 0.156+ does not load plugin hooks, so the Codex line also runs `envoy hook install --host codex`; Codex then asks you once, inside Codex, to trust it with `/hooks`, and that approval is not written to disk (`envoy hook status --host codex` reports `trusted: unknown` rather than guessing). Restart the host after installing.

The default is the full profile: runtime + Chromium + the Whisper `base` weights, about 1.0 GB (178 + 683 + 141 MB), with the browser and local transcription model provisioned up front. Scanned PDF rendering and image OCR have separate optional dependencies. Chromium accounts for 1-2 minutes of it, the weights follow; both steps are idempotent and re-running the installer fills in anything missing. On a small disk, or in CI and containers, pass `--profile minimal`: the runtime alone (about 178 MB - plain pages, PDFs, images), where the first page that needs rendering reports `envoy browser setup` (a one-time ~683 MB Chromium download) and the first transcript reports `envoy asr install --model base` (~141 MB of GGML weights when whisper.cpp is present). `--profile standard` (runtime + Chromium, about 860 MB) sits between them. [INSTALL.md](integrations/skills/envoy/INSTALL.md) has the size accounting and platform differences.

Not sure which host you have: use `auto` instead — it detects an installed Claude Code / Codex / DSH and falls back to an MCP entry (`mcp` and `skill` also install on their own; `all` is the same as `auto`). Add `ENVOY_DRY_RUN=1` to see what it would do first. To install from a mirror or a local directory, point `ENVOY_RELEASES_BASE` at the download root and `ENVOY_MANIFEST_URL` at the manifest (layout: `v<version>/` with the artifacts and `SHA256SUMS`); the defaults are unchanged; to point at a fork set `ENVOY_REPO` (default `regrevia/Envoy`). On Windows PowerShell: `irm https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.ps1 | iex` (auto by default; for one host download it and run `powershell -ExecutionPolicy Bypass -File install.ps1 dsh`).

Two checks after installing:

```sh
envoy doctor --json     # runtime.install.status should be pinned; the minimal profile starts with browser.ready and asr_model_available false, and both turn true once fetched
envoy browser setup     # the minimal install has no Chromium; this fetches it (~683 MB), and repairs or changes versions, pruned stale copies included
envoy asr install --model base   # the minimal install has no Whisper weights; this fetches them (~140 MB)
envoy browser prune     # reclaim browser downloads left behind by upgrades; --dry-run only reports
```

Then the first read that matters — a public talk, bounded to 30 seconds, no account needed:

```sh
printf '%s' '{"protocol_version":"envoy.read/1","request_id":"first-read","source":{"url":"https://www.youtube.com/watch?v=iG9CE55wbtY"},"scope":{"start_seconds":0,"end_seconds":30}}' | envoy read --request-json -
```

`"result": "ready"` with `[mm:ss]`-stamped transcript blocks means captions worked. `"result": "partial"` still carries timed segments plus a `coverage.unresolved` list saying which part was not read; that is a working install, not a failure. A bot wall or a login page comes back as `failure_kind: source_blocked` or `login_required` instead, and `envoy auth handoff on` is the only thing that changes that. Missing ASR on a video without captions names `envoy asr install --model base`. The recorded output of that exact command is in [docs/demo](docs/demo/README.md).

Upgrading means running the same line again. Uninstall, mirrors, and each host's plugin directory: [INSTALL.md](integrations/skills/envoy/INSTALL.md).

### What it does

**Keyframes** — pull slides, charts, and demo frames at chosen timestamps and hand them to the AI, no scrubbing.

**Video** — captions first; when there are none, run local Whisper over the requested range and return transcript segments with `[mm:ss]`.

**Text and images** — web pages, articles, PDFs, image posts become clean text, images, and their source.

**Knowledge base / wiki** — read a long video end to end, group it by theme, put a timestamp on every claim, and drop the result into Obsidian or Notion.

### How to use it

Share a link or file and ask the question. The agent chooses text, images or video based on the task and available tools. For example, ask when a speaker changed their mind, how a movement unfolds in the second minute, or where to resume a long PDF.

For a specific output format, try this:

> Read the first 10 minutes of this TED talk: `https://www.youtube.com/watch?v=iG9CE55wbtY`
>
> Group sections by theme, add `[mm:ss]` after each claim, list anything not covered under "To fill", and do not guess.

The same shape works on the China platforms the Chinese section links:

> Turn this video into a knowledge base: `https://www.bilibili.com/video/BV...`
>
> Read the first 10 minutes, group sections by theme, and add `[mm:ss]` after each claim. List anything not covered under "To fill"; do not guess.

The material arrives already segmented and located, so the output can cite directly:

```markdown
## 2. Why use a fixed wheel

- A fixed wheel splits a continuous action into reusable stages for per-stage debugging. [04:18]
- The author compares three approaches and states the trade-offs. [07:02]
- This section shows no measured data; to fill. [09:31]
```

### How it works

1. **Fetch** — open the link and take the title, body, captions or transcript, PDF text, and images.
2. **Locate** — split it into segments carrying `video_time` or source coordinates, and return a material id.
3. **Continue on demand** — `envoy_search` finds a term, `envoy_expand` fills the unread range; no second full fetch.
4. **Report gaps** — no captions, login required, missing modality, exhausted download budget: marked as uncovered rather than written up as a conclusion.

The browser runs headlessly and asks you to take over only for login or verification. Access is an Agent Skill plus MCP server; Claude Code, Codex, and DeepSeek Harness each have a plugin (Codex 0.156+ needs one `envoy hook install --host codex`).

### Evaluation

Exploratory comparison with the same model and tasks. Time limits differed and correctness was not reviewed by humans. The test used 20 task packages × 3 questions per arm (60 turns each) on a frozen package (`benchmarks/fixed-set-v1`).

| What happens | Without Envoy | With Envoy |
| --- | --- | --- |
| Ends normally without reporting it could not read | 22% (13/60) | **92% (55/60)** |
| Times out with no answer | 68% (41/60) | **0%** |
| Answer hits at least one reference-fact keyword | 23% (14/60) | **82% (49/60)** |
| Share of reference-fact keywords hit | 9.1% (47/516) | **38.2% (197/516)** |
| Time to the first piece of evidence (median) | 88 s | **48 s** (45% less) |
| Answer length (median) | 3,125 chars | **8,142 chars** (2.6×) |
| Empty answers (a separate 60-pair run) | 31 | **0** |

### Link coverage

123 real links (news, WeChat posts, Bilibili, podcasts, PDFs, forums, code docs) — three questions:

| Question | Answer |
| --- | --- |
| Out of 100 links, how many give usable material | **80 (80.5%)** |
| Out of the 100 that answered at all, how many yielded body text | **93 (92.5%)** |
| How long an unreachable link makes you wait | **26 s** (was 77 s, 67% less) |

"Usable" means ready to cite as source material. Rerun with `scripts/acceptance/link_coverage.py`.

### Local web interface (Docker)

The Claude Code, Codex, and DSH plugins and skills run locally. For a task and artifact workspace, start the FastAPI + Next.js + MySQL web interface with Docker.

With Docker Desktop running, from the repository root:

```bash
cp .env.example .env
docker compose up -d --build
```

The interface is at `http://127.0.0.1:8200`; `http://127.0.0.1:8140/api/v1/health` answers `{"status":"ok"}`. The stack is ready when `mysql`, `redis`, `backend` and `frontend` all report `healthy`; MySQL bootstraps the schema from `sql/` on first start, and uploads plus exports stay on the `envoy_runtime` volume, so no object storage is required. The first build pulls MySQL 8.4 and Redis and installs FFmpeg, Tesseract and Chromium into the backend image, so it takes a few minutes. `docker compose down` keeps the volumes; only `down -v` drops the database and local files. Ports, passwords and model settings live in `.env`; build acceleration and troubleshooting are in [Docker quickstart](docs/quickstart-docker.md).

### Documentation

- [Installation, updates, and MCP setup](integrations/skills/envoy/INSTALL.md)
- [Claude Code plugin](integrations/claude-code/envoy/README.md)
- [Codex plugin](integrations/codex/envoy/README.md)
- [DeepSeek Harness plugin](integrations/dsh/README.md)
- [Product and engineering status](docs/architecture/agent-link-reader-status.md)
- [Platform acceptance matrix](docs/acceptance/platform-coverage-matrix-2026-10-21.md)
- [Link coverage baseline and re-run](docs/product/link-coverage-benchmark.md)
- [Sign-in QR handoff](docs/product/qr-signin-handoff.md)
- [Changelog](CHANGELOG.md)
- [Security and privacy](NOTICE)
- [Community integrations](docs/community-integrations.md)

## 收录声明

本项目授权 [DSH Plugin](https://dsh-plugin.org/) 收录本仓库，并在该站展示插件信息。
