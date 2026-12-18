# 社区集成 / Community integrations

这些项目由社区维护，属于 Envoy 的外部集成。它们不会随 Envoy 安装包发布，也不会自动获得 Envoy 的登录态、缓存或本地文件权限。使用前请单独阅读项目源码、许可证和隐私说明。

## envoy-manager

[skarn-sec/envoy-manager](https://github.com/skarn-sec/envoy-manager) 是一个 DeepSeek Harness 插件，提供 Envoy 材料归档、浏览、缓存统计，以及可选的抖音专用读取工具。

- [项目说明](https://github.com/skarn-sec/envoy-manager#readme)
- [安全说明](https://github.com/skarn-sec/envoy-manager/blob/main/docs/SECURITY.md)
- [最新版本](https://github.com/skarn-sec/envoy-manager/releases)

它目前不是 Envoy 官方发行包的一部分。抖音读取依赖外部 Edge、Python、转写、OCR 和 FFmpeg 环境。任何登录或 cookies 导入都应使用专用账号和专用浏览器配置，并按该项目自己的安全说明操作。

## Community integrations

Community projects are maintained outside Envoy. They are not bundled with Envoy and do not automatically receive Envoy credentials, cache files, or local data. Review each project's source, license, and privacy notes before installing it.

### envoy-manager

[skarn-sec/envoy-manager](https://github.com/skarn-sec/envoy-manager) is a DeepSeek Harness plugin for archiving and browsing Envoy materials, inspecting cache usage, and optionally reading Douyin links with a dedicated workflow.

- [Project](https://github.com/skarn-sec/envoy-manager#readme)
- [Security notes](https://github.com/skarn-sec/envoy-manager/blob/main/docs/SECURITY.md)
- [Releases](https://github.com/skarn-sec/envoy-manager/releases)

It is not part of the official Envoy release bundle. Its Douyin workflow uses an external Edge, Python, transcription, OCR, and FFmpeg environment. Use a dedicated account and browser profile for any login or cookie import, following that project's security notes.
