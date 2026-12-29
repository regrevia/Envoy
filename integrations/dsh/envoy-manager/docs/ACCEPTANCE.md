# 手动验收清单（P1–P7 结果）

> 记录时间：2026-12-17；环境：DSH desktop profile（WIN）。
> 状态：✅ = 已验证；⚠ = 受外部前提限制未实测。

| # | 验收项 | 结果 | 证据/说明 |
|---|---|---|---|
| 1 | 侧栏出现 Envoy 入口、点开显示管理页 | ✅ | 用户截图确认：左栏 Purge 下方有「Envoy」；页面显示「Envoy 数据管理」 |
| 2 | 同步 Envoy 缓存 → 条目按平台/命名落盘 | ✅（本地视频）/ ⚠（抖音） | 3 条 local material → `local\src.mp4-*`（2 条，1 条去重跳过）；单测模拟抖音：`douyin\【测试作者的作品】-示例标题\` |
| 3 | 列表条数/大小与磁盘一致；重复同步不重复 | ✅ | `/entries` 2 条、18728 B 与磁盘一致；重复 sync `added 0` |
| 4 | 删除：目录消失、索引更新、越界拒绝 | ✅ | curl 删除单条 → 1 条；`../evil` 返回 `path escapes data root`；`delete-platform` 删 2 后 sync 重建 2 |
| 5 | 修改存储位置：迁移 | ✅ | `envoy-data → envoy-data-v3 → 回来`，migrated true，条目 2 条一致；非空目标被拒 |
| 6 | 平台分类正确 | ✅ | douyin/bilibili/youtube/github/web/local 单测通过 |
| 7 | 自动同步开关 / 节流 | ✅ | `auto=1` 第二次 `throttled`；开关 false → `skipped:disabled` |
| 8 | prune 过期缓存 | ✅（dry-run） | `prune --dry-run` 返回 `freed_bytes:0`（当前无过期）；不删除未过期材料 |
| 9 | 回归：envoy-dsh / envoy_read / Purge | ✅ | profile bundles 仍含 envoy-dsh、dsh-purge-community、envoy-manager；envoy_read 正常（会话中工具仍可用） |

## 未覆盖 / 后续

- 受限/需登录抖音视频未用样本实测（阶段 0.2 跳过）
- 大列表分页（100/页）仅代码实现、未用大量数据实测
- 中英文双语文案未做（页面中文）
- 登录态安全依赖 Edge profile 自身加密 + 导入删源；未做独立 DPAPI 备份

## 阶段 1–3 验收（2026-12-18）

| # | 验收项 | 结果 | 证据 |
|---|---|---|---|
| 1 | digest 并入 + `douyin_read` 注册/调用 | ✅ | 工具注册（status.douyinTool=true）；P6V7gQFgmA4、F-_t01uKTdg 归档成功 |
| 2 | 归档器复制 frames | ✅ | 单测 `sync copies visual resources` 通过 |
| 3 | 抖音登录态检测 | ✅ | `/douyin/status`：logged_in true / false 与 cookie 数 |
| 4 | 导入 cookies / 清除 / 恢复 | ✅ | import 58 条成功并删源文件；logout 后 logged_in=false；import 恢复 true |
| 5 | 登录窗口端点 | ✅ | `/douyin/login` started → logging_in → 关闭后回到探测状态 |
| 6 | 路由覆盖（抖音链接 → douyin_read） | ✅ 单测 | `injectDouyinRouting` 3 个用例（新增/替换/混合链接）；实际聊天验证待下一轮 |
| 7 | 单测 | ✅ 18/18 | `node --test ... test/douyin.test.mjs` |

## 阶段 4 测试与安全审计（2026-12-18）

| 项 | 结果 | 说明 |
|---|---|---|
| 单测 | ✅ 20/20 | 新增：工具渲染/截断/needs_login 提示、cookies 导入拒绝无效文件且不删源文件 |
| 集成：短/中/长视频 | ✅ | 32s / 23s / 389s（长视频耗时 160s、转写 2625 字）均归档成功 |
| 集成：失败路径 | ✅ | 不存在的作品 id：6s 内返回可读错误，无崩溃 |
| 安全扫描（bundle 文本文件） | ✅ | 无个人姓名/路径/token/cookie 值命中；`__pycache__` 已清 |
| 临时文件 | ✅ | cookie 导出文件、测试脚本均已删除 |
| 扩展权限说明 | ✅ | 写入 `docs/SECURITY.md`（推荐 MIT Get-cookies.txt-LOCALLY，仅 douyin.com 域） |

待验证：真实聊天中的抖音链接路由（发一条抖音链接即可确认）、受限/私密视频（无样本）。
