# envoy-manager · Envoy 数据管理（DSH 插件）

在 DeepSeek Harness 左侧栏增加一个「Envoy」入口，用来查看、同步、删除、迁移 Envoy 蒸馏出来的数据。

![envoy-manager 管理页](docs/screenshot.png)

## 功能

- **归档库**：把 Envoy 读过的材料按来源平台 + 标题整理成文件夹（`<root>\<platform>\<folder>\`）
- **同步**：扫描 `~/.envoy/materials/mat-*.json`，复制进库并写入 `meta.json` / `transcript.txt` / `material.json`
  - 手动「同步 Envoy 缓存」按钮
  - 打开页面自动同步（60 秒内最多一次）
  - DSH / 插件启动时自动同步（开关可关）
- **管理页**：平台筛选（抖音/B站/YouTube/GitHub/网页/本地）、搜索、显示旧版本、表格（标题/作者/平台/时间/大小）、详情（文件清单 + 文本预览）、100 条/页分页
- **删除**：单条 / 批量 / 清空整个平台；默认同时删除对应 Envoy 缓存（`mat-*.json` + `.expires`）；越界路径拒绝
- **Envoy 缓存统计**：`envoy cache status --json` 的分类占用；「清理过期缓存」先 dry-run 展示可回收量再确认执行
- **设置**：数据根目录（可迁移）/ 三个自动化开关 / Envoy 可执行文件路径 / 抖音读取环境（`douyinToolsDir` / `douyinPython`）
- **抖音读取**：新 DSH 工具 `douyin_read`（真实 Edge 页面内 detail → 本地转写 + 字幕 OCR 校正 → 入库）；用户消息里的抖音链接自动路由到它（覆盖 envoy_read 的默认提示）
- **抖音登录**：管理页「抖音登录」卡片（状态检测、打开 Edge 扫码登录、导入 cookies.txt、清除登录态）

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
   | Envoy CLI | 自动探测 | 仅 `cache status/prune` 用；探测顺序：设置 `envoyBin` → `ENVOY_BIN` → `%LOCALAPPDATA%\envoy-dsh\runtime\Scripts\envoy.exe` → PATH。没装时除缓存统计/清理外功能正常 |
   | 抖音运行环境（uv/Python + yueying/Playwright/OCR/ffmpeg） | **插件自动安装** | 打开 Envoy 页面即自动准备到 `%USERPROFILE%\.envoy-manager\douyin-runtime`（约 2–4 GB）；pip 源依次试 清华 → 华为 → 腾讯 → 官方 → 阿里；没 uv 时从清华/华为/腾讯镜像下载 uv（实测约 5 MB/s）；失败时页面显示日志与重试 |
   | 语音模型 large-v3-turbo | **自动**（安装时预下载） | 优先 ModelScope 镜像（实测约 5 MB/s；1.6 GB），失败回退 HuggingFace |
   | Microsoft Edge | 需本机安装（Windows 通常自带；macOS/Linux 请自行安装） | 抖音扫码登录与页面内 fetch 使用；缺失时安装日志会警告（macOS/Linux 上请先确认 `msedge` 可用） |

## 数据布局

```
<dataRoot>\                       （默认 %USERPROFILE%\envoy-data）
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

存放：`%USERPROFILE%\.envoy-manager\settings.json`

```json
{
  "dataRoot": "C:\\Users\\<your-name>\\envoy-data",
  "autoSyncOnOpen": true,
  "autoSyncOnStart": true,
  "deleteEnvoyCache": true,
  "envoyBin": ""
}
```

- 修改数据位置：设置区输入新路径 → 勾选/取消「迁移现有数据」→「更改位置」
  - 迁移：目标必须为空 → 拷贝 → 校验索引条目数 + 各条目目录 → 写设置 → 清理旧库自己的文件
  - 不迁移：只改设置，旧数据留在原处
- 若目标非空会报错（避免覆盖）

## 抖音读取（douyin_read 工具）

- 用户消息里出现 `douyin.com` / `v.douyin.com` 链接时，插件会在 `agent/pre-step` 注入路由提示：**抖音链接用 `douyin_read`，不要用 `mcp__envoy__envoy_read`**
- 工具 `douyin_read({ url })`：启动本机 Edge（`channel=msedge`）在页面内 fetch detail 接口 → 下载 mp4 → yueying 转写 + 字幕后处理 → 归档并返回转写
- 运行环境：
  - **首次使用自动安装**：打开 Envoy 数据管理页时会检测 `~/.envoy-manager/douyin-runtime`，缺少 Python 依赖则自动安装（用 uv 或本机 Python 3.10–3.13 创建 venv，pip 安装 yueying/Playwright/OCR/ffmpeg，约 2–4 GB；pip 源依次试 清华 → 华为 → 腾讯 → 官方 → 阿里；管理页显示进度与日志）
  - **语音模型**：安装时从 ModelScope 镜像预下载 `large-v3-turbo`（约 1.6 GB，实测约 5 MB/s），失败回退 HuggingFace；也可设 `HF_ENDPOINT` 使用其它 HF 镜像
  - 也可手动指定已有环境：`douyinToolsDir`（包含 `uv/tools/yueying`、`models/faster-whisper-large-v3-turbo`、`edge-profile`）或 `douyinPython`；对应环境变量 `DOUYIN_TOOLS_DIR` / `DOUYIN_PYTHON`
- 归档位置：`<dataRoot>/douyin/【作者的作品】-标题/`（`digest/`、`douyin-detail.json`、`meta.json`、`transcript.txt`、`src.mp4`）
- 登录：
  - 公开抖音作品无需登录即可读取（已实测）
  - **建议用不重要的抖音账号登录**（例如新注册一个专门给 AI 用的小号），降低账号风险；不要让 AI 使用你的主力账号
  - 需要登录时：管理页「抖音登录」→「打开 Edge 扫码登录」，用抖音 App 扫码；登录态只留在专用 Edge profile，不导出明文文件
  - 也可导入浏览器扩展导出的 Netscape `cookies.txt`：在界面填路径后点「导入 cookies」，注入成功后源文件会被删除
  - 「清除登录态」清理该专用 profile 的 cookie
  - cookie 值不写日志 / 不进入模型上下文 / 不进入仓库

## HTTP 接口（仅本机回环）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/envoy-manager/status` | 版本、根目录、条目数、上次同步 |
| POST | `/envoy-manager/sync` (`?auto=1`) | 同步 Envoy 缓存（auto 受开关与 60s 节流约束） |
| GET | `/envoy-manager/entries` | 条目列表 + 大小 + 分平台计数 |
| GET | `/envoy-manager/entry?dir=...` | 单条详情 + 文本预览 |
| POST | `/envoy-manager/delete` | `{dirs:[...], removeEnvoyCache:true}` |
| POST | `/envoy-manager/delete-platform` | `{platform, removeEnvoyCache}` |
| GET | `/envoy-manager/cache` | Envoy 缓存分类统计 |
| POST | `/envoy-manager/prune` | `{dryRun:true}` / `{dryRun:false}` |
| GET/POST | `/envoy-manager/settings` | 读取/保存设置 |
| POST | `/envoy-manager/settings/root` | `{dataRoot, migrate}` |
| GET | `/envoy-manager/douyin/status` | 抖音登录态（`logged_in` / `logging_in` / cookie 数） |
| POST | `/envoy-manager/douyin/login` | 打开专用 Edge 登录窗口 |
| POST | `/envoy-manager/douyin/import-cookies` | `{path, deleteSource}` 导入 Netscape cookies.txt |
| POST | `/envoy-manager/douyin/logout` | 清除登录态 |
| POST | `/envoy-manager/douyin/setup` | 手动启动 / 重试抖音运行环境安装 |
| GET | `/envoy-manager/douyin/setup/status` | 安装进度（`running` / `done` / `error` / `log`） |

## 删除语义

- 库删除：删 `<root>\<platform>\<folder>` 并从 `_index.json` 移除
- 勾选「同时清理 Envoy 缓存」（默认开）：按 `material_ids` 或 `source_url + source_revision` 匹配 `~/.envoy/materials/mat-*.json`，一并删 `.expires`
- 路径越界（`../`、绝对路径）一律拒绝

## 卸载 / 回滚

- 卸载：`plugin_manager` `action=remove_bundle`，`target=envoy-manager`
- 卸载前建议备份 DSH profile 配置（`package.json`、`cordis.yml`、`cordis.patch.yml`、`pnpm-lock.yaml`），需要时还原即可

## 已知限制

- **抖音读取**依赖本机 Microsoft Edge（`msedge`）+ 自动安装的 Python 运行环境（yueying / Playwright / OCR）；首次使用自动安装依赖（约 2–4 GB）与语音模型（约 1.6 GB）。公开视频实测无需登录，受限/需要登录的视频尚无专门测试样本
- 页面文案目前只有中文（bundle 的 locale 元数据有中/英）
- 同步只在 DSH / 页面运行时触发；Envoy material 默认 24h 过期，长期不开 DSH 可能错过未同步的材料
- `~/.dsh` profile 与 DSH 版本升级后需留意 slot/接口兼容

## 开发 / 测试

```
cd <你的仓库目录>
node --check index.js client.js
node --test test/p2.test.mjs test/p4p5.test.mjs test/acceptance.test.mjs test/douyin.test.mjs
```

共 22 个测试：平台识别 / 命名清洗 / 标题作者抽取 / 重名 / 越界 / 同步去重幂等 / 删除与缓存清理 / 根目录迁移 / 非空目标拒绝 / resolveEnvoyBin / frames 复制 / Netscape cookies 解析 / 抖音链接路由 / 工具渲染与截断 / cookies 导入校验。

安全说明见 [docs/SECURITY.md](docs/SECURITY.md)。

## License

Apache-2.0 · Copyright 2026 Skarn。见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。
