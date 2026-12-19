# Envoy 数据管理

侧栏「Envoy」入口，用于查看、同步、删除与迁移 Envoy 蒸馏的数据。

- 数据按平台分目录（douyin / bilibili / youtube / github / web / local）
- 条目文件夹：`【作者的作品】-标题`
- 默认数据根目录：`%USERPROFILE%\envoy-data`（可在设置里改）
- 抖音读取：DSH 工具 `douyin_read({url})` + 消息路由覆盖（抖音链接优先走它）
- 抖音登录：管理页「抖音登录」卡片（扫码登录 / 导入 cookies.txt / 清除登录态）

当前阶段：P8 完成；抖音读取、登录态与路由已并入（2026-12-18）。
