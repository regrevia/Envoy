# Envoy 数据管理

侧栏「Envoy」入口，用于查看、同步、删除与迁移 Envoy 蒸馏的数据。

- 数据按平台分目录（douyin / bilibili / youtube / github / web / local）
- 条目文件夹：`【作者的作品】-标题`
- 默认数据根目录：`%USERPROFILE%\envoy-data`（macOS/Linux 为 `~/envoy-data`，可在设置里改）
- 抖音运行环境默认位置：Windows 自动优先选剩余空间 ≥ 8GB 的非系统盘（`<盘符>:\envoy-manager-runtime`），否则 `%USERPROFILE%\.envoy-manager\douyin-runtime`；macOS/Linux `~/.envoy-manager/douyin-runtime`（可在设置「运行环境位置」或 `DOUYIN_RUNTIME_DIR` 改）
- 浏览器自动选择：本机 Edge → 本机 Chrome → Playwright 自带 Chromium（没有系统浏览器时自动下载 Chromium）
- 抖音读取：DSH 工具 `douyin_read({url})` + 消息路由覆盖（抖音链接优先走它）
- 抖音登录：管理页「抖音登录」卡片（打开浏览器扫码登录 / 导入 cookies.txt / 清除登录态），登录态按浏览器 profile 分开保存

当前阶段：P8 完成；抖音读取、登录态与路由已并入（2026-12-18）。
