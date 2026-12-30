# 社区集成 / Community integrations

## Envoy Manager

[Envoy Manager](../integrations/dsh/envoy-manager/README.md) 是由 [skarn-sec](https://github.com/skarn-sec/envoy-manager) 发起的 DeepSeek Harness 社区插件。Envoy 仓库收录了单独维护的版本，安装 `envoy-dsh` 不会安装 Manager。两者的版本和更新节奏可能不同。

**安装前请确认材料的保存范围。** Manager 默认在启动和打开管理页时同步本机 Envoy 缓存。关闭这两个开关后，成功的 `envoy_read` 工具调用仍会触发同步。同步会扫描缓存，可能归档其他任务的材料，包括文本和画面。原缓存过期后，归档副本仍会保留。若材料不应长期保存，请勿在能访问该缓存的环境中启用 Manager。

本仓库版本删除归档时默认保留源缓存。抖音读取另需 Edge、Python、转写、OCR 和 FFmpeg 环境。请核对所安装版本的[安全说明](../integrations/dsh/envoy-manager/docs/SECURITY.md)和[上游发行记录](https://github.com/skarn-sec/envoy-manager/releases)。

## Community integrations

[Envoy Manager](../integrations/dsh/envoy-manager/README.md) is a DeepSeek Harness community plugin started by [skarn-sec](https://github.com/skarn-sec/envoy-manager). This repository maintains a separate copy. Installing `envoy-dsh` does not install Manager.

**Check retention before enabling Manager.** By default it syncs the local Envoy cache at startup and when the dashboard opens. Successful `envoy_read` calls can trigger a sync even with both switches off. A sync scans the cache and can archive text and frames from other tasks. Copies persist after cache expiry. If long-term storage is inappropriate, keep Manager disabled wherever it can access that cache.

The version here keeps source cache files by default when deleting archives. Douyin reading requires a separate Edge, Python, transcription, OCR and FFmpeg setup. Check the [security notes](../integrations/dsh/envoy-manager/docs/SECURITY.md) and [upstream releases](https://github.com/skarn-sec/envoy-manager/releases) for the version you install.
