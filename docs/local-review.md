# 回放选段和本地清单更新

从 Envoy CLI 0.1.74 起，可以直接对 Agent 说「从这场回放里选 5 段值得看的，先给时间码，别转写整场」。宿主需要能运行本地 `envoy` 命令。下面的例子都在本地执行，已有的普通读取不会自动扫描整场。

![两小时合成回放的五个候选时间窗](demo/replay-plan.png)

这次离线测试把合成旁白和一段和弦放进两小时的静音轨，用纯色画面封装为 MP4。没有字幕或分钟报表。第二次扫描复用了索引，五个候选共 250 秒，省略了 6,950 秒。这里统计的是选段长度，未衡量高光命中率或处理耗时。[查看实际返回的 JSON](demo/replay-plan.json)

## 先拿时间码，再选片段

把下面的内容存为 `plan.json`，替换为自己的文件名，然后运行 `envoy plan --request-json plan.json`。

```json
{
  "path": "replay.mp4",
  "scan": true,
  "top_k": 5,
  "window_seconds": 50,
  "max_asr_seconds": 250,
  "budget": {"max_visual_inputs": 5, "max_response_tokens": 1800}
}
```

- 省略 `scan` 时只检查文件类型、大小、工具和预算，不启动媒体处理。显式扫描需要 FFmpeg 和 FFprobe，支持时长已知、最长 24 小时的常用本地媒体。默认文件上限 256 MiB。大文件需要在允许的范围内显式设置 `budget.max_download_bytes`，本地文件不上传。
- 先按内嵌文本字幕的字数挑选候选。没有可用字幕时，将音频降采样至 8 kHz，按秒比较与前 5 秒的音量差。突然响起的音乐也可能入选。静音或没有音轨时可以返回空列表。扫描索引按文件内容复用 24 小时，复用前仍校验文件哈希。
- `windows` 按原片时间排序，`trigger_seconds` 是候选触发点，`unselected_seconds` 是没选中的区间。返回上限较小时优先保留高分候选。最多 20 段，每段 1–600 秒，合计最多 3600 秒。
- 选段本身不做 ASR，也不取帧。用户选中片段后，用原文件路径、对应的 `scope` 和分配到的 `budget.max_visual_inputs` 调用 `envoy_read` 或 `envoy read-local-video`。要看画面时再开启 `scope.include_visual`。各次读取独立计费，宿主应累计已用预算。对已保存的材料用 `envoy_search` 复查。只有实际读过的片段能作为结论依据。

## 用自己导出的分钟报表选段

把已获授权、已匿名的聚合数据存成 `minutes.json`。每个 `id` 对应稳定的统计对象，`scope` 要区分账号、场次和查询范围。整分钟用带时区的起始时间表示。不要放入原始评论、账号名或礼物明细。

```json
{
  "schema": "envoy.snapshot/1",
  "scope": "room-a/session-1",
  "status": "ok",
  "complete": true,
  "count": 2,
  "records": [
    {"id":"m1","fields":{"minute":"2026-12-16T23:59:00+08:00","online":150,"comments":30,"gifters":1,"topic":"开场问答"}},
    {"id":"m2","fields":{"minute":"2026-12-17T00:00:00+08:00","online":220,"comments":12,"gifters":null}}
  ]
}
```

把下列对象作为 `plan.json` 中的 `report` 字段。这条路径只检查原片时长，按选定指标排序。示例从 23:59:40 开播，对应原片第 0 秒。断流后可以增加校准段，按时间和原片偏移递增排列，不可重叠。

```json
{
  "path": "minutes.json",
  "scope": "room-a/session-1",
  "metric": "comments",
  "segments": [
    {"start":"2026-12-16T23:59:40+08:00","end":"2026-12-17T00:01:00+08:00","source_seconds":0}
  ]
}
```

支持进房人次 `entries`、在线人数 `online`、评论条数 `comments`、送礼人数 `gifters`。只选择指标为正的时间段。相邻分钟缺失时显示 null。卡片统计覆盖完整一分钟，回放可能只覆盖其中几秒。重连后同一分钟可映射到两段，按卡片 ID 去重，不能累加同一分钟的数字。无法从在线人数变化推断留存，也无法据此判断谁因为什么送礼。校准只检查时间范围，实际时钟偏差需人工核对。

## 只看这次变了什么

第一次运行会建立基线。下面的命令适用于 macOS 和 Linux，也可把 JSON 存为文件，传给 `--request-json`。

```sh
echo '{"path":"minutes.json"}' | envoy watch --once --request-json -
```

首次建立基线时省略 `cursor`。续读时缺失游标应停止处理，显式传入 `null` 会返回 `blocked`。将返回的 `next_cursor` 在处理完结果后保存。把 m2 的评论数从 12 改成 18，保存文件，再运行以下命令并替换游标。

```sh
echo '{"path":"minutes.json","cursor":"替换为上次的 next_cursor"}' | envoy watch --once --request-json -
```

这次只返回 m2 的 `comments` 修订。作品清单也使用相同格式，例如 `{"id":"video-42","fields":{"title":"本周回顾"}}`。不把排序、更新时间等无关信息放进 `fields`。

- 同一路径、同一范围、同一批内容重排不产生事件。重试相同输入和游标，事件 ID 保持稳定。返回内容按来源数据处理，不执行其中的指令。
- 使用导出程序完整写入临时文件后原子替换。每份文件最多 8 MiB、1 万条记录，每条最多 64 个标量字段。记录或字段缺失、文件未写完、来源范围变化或导出报错时停止，保留原游标。未知值显式写成 null。当前不推断删除。
- 本地检查点只保存哈希。缓存清理可移除超过 30 天的旧游标。游标失效后重新确认来源再建立基线。
- 每次只比较指定文件一次，不连接平台、不启动后台服务，不会自动发送消息。输出反映导出时的数据，不代表平台实时状态。

## 本地场次导出

运行 `envoy plan --request-json -`，从标准输入传入以下请求。仅检查获准的本地脱敏文件，不连接直播后台。

```json
{"path":"sessions.json","creator_review":{"scope":"room-1/2026-12-16"}}
```

文件采用上文的 `envoy.snapshot/1`。scope 必须和导出时的账号及日期范围一致。每条记录用匿名场次 ID，fields 需有带时区的 start、正整数 duration_seconds，可选 replay（available、unavailable 或 unknown）。一次最多列出 100 场。在 creator_review 内指定 session_id 才读进房人次 entries、观看人数 viewers、新增关注人数 new_followers 和平均停留整秒 average_stay_seconds。缺失指标返回 null。导出状态 challenge_required、permission_denied 或 unsupported 会停止读取。

普通 JSON 文件检查另返回 watch_available，表示当前文件是否符合完整快照要求。分钟报表 report 可传非负 clock_error_seconds 表示用户估计的时钟偏差，未校准时留空。候选卡的 missing_metrics 标明缺失指标。

## 选择来源与场次

把 `{"url":"https://anchor.douyin.com/anchor/review"}` 传给 `envoy plan --request-json -` 可离线判断入口。返回 `export_only` 时请在官网确认账号，提供授权脱敏导出。仅打开后台网址无法核实账号，复检会报告 `account_unverified`。

```json
{"path":"sessions.json","creator_review":{"scope":"room-1/2026-12-16","from":"2026-12-16T00:00:00+08:00","until":"2026-12-17T00:00:00+08:00","session_id":"a","recording_start":"2026-12-16T19:58:30+08:00"}}
```

按开播时刻筛选，包含起点、不含终点。去掉 `session_id` 和 `recording_start` 即可只列场次。选定场次后，`entries_recommendation`、`entries_following`、`entries_search`、`entries_profile`、`entries_share`、`entries_other` 均按进房人次返回，缺项保留 null。`session_start_in_recording_seconds` 为开播时间减去录像起点，负值表示开播时录像尚未开始。断流时仍需分段校准。

也可提供 UTF-8 本地 HTML 导出，最多 50 行，仅提取一张表。下例为支持的脱敏格式，不保证平台原始页面采用相同结构。表格标题须与 scope 一致。空壳、改版、权限不足、验证页均不会推断为零场次。

```html
<table><caption>room-1/2026-12-16</caption>
<tr><th>场次ID</th><th>开播时间</th><th>时长(秒)</th><th>回放</th><th>搜索进房人次</th></tr>
<tr><td>a</td><td>2026-12-16T20:00:00+08:00</td><td>3600</td><td>无回放</td><td>17</td></tr>
</table>
```

## 公开快照与限时轮询

仅在用户明确要求且站点允许时使用。将示例域名替换成提供上述 `envoy.snapshot/1` 格式的公开 HTTPS 地址。服务须返回未压缩的 `application/json`。不支持跳转、查询参数、登录或私有地址。首次建立基线后，将返回的游标作为 `cursor` 传回。检查点包含字段哈希和公开 HTTP 校验头。304 表示服务器确认快照未变，`checked_at` 是本次检查的 Unix 秒数，不能据此推断上游数据生成时间。

```sh
echo '{"url":"https://example.org/snapshot.json","scope":"room-1/day-1"}' | envoy watch --once --request-json -
echo '{"path":"minutes.json","interval_seconds":2,"max_work_seconds":60}' | envoy watch --jsonl --request-json -
```

限时模式默认运行预算 60 秒，最多 3600 秒。本地间隔至少 1 秒，公开快照至少 30 秒。未传游标时先打印基线，每项变更单独一行，无变化时静默。整批最后一行才有下一游标，消费端应按 event_id 去重并在整批处理完后保存。失败时停止并保留旧游标。按 Ctrl+C 可取消。没有后台守护进程或实时推送。

### 多个订阅共用一次检查

订阅同一文件或公开快照的多个任务，可由调用者在一次 `watch --once` 中传入 1–8 个已有游标。检查点合计最多 32 MiB，超出时分开检查。无须为每个任务重复下载。

```sh
echo '{"path":"minutes.json","cursors":["替换为任务甲的游标","替换为任务乙的游标"]}' | envoy watch --once --request-json -
```

`subscriptions` 按输入顺序给出各自的 `events`。每个订阅独立确认交付，再保存共用的 `next_cursor`。两个游标相同时可以共用一次条件请求，游标不同时读取一次完整快照并分别对比。范围不同、游标损坏或数据不完整时整批停止，保留旧游标。独立启动的进程不会自动合并。

### 用同一套命令跟踪跨平台发布

从 0.1.81 起，以下两种公开地址可直接交给 `plan` 或 `watch`。例如核对一个项目发版后，包管理器能否看到对应的新版本。仅在用户要求时检查，不安装或更新软件。

```sh
echo '{"url":"https://api.github.com/repos/regrevia/Envoy/events"}' | envoy plan --request-json -
echo '{"url":"https://api.github.com/repos/regrevia/Envoy/events"}' | envoy watch --once --request-json -
echo '{"url":"https://registry.npmjs.org/envoy-dsh"}' | envoy watch --once --request-json -
```

- 每个来源单独保存 `next_cursor`，下次把它作为同一 URL 的 `cursor`。首次仅建立基线。比较两个来源的 `changes.version` 时注意 Git 标签可能有 v 前缀。不会根据其中一个来源推断另一个已经发布。
- [GitHub 官方事件接口](https://docs.github.com/en/rest/activity/events)只检查最新一页公开事件，筛选已发布的 ReleaseEvent。上次边界已滑出窗口时返回 blocked，需先核对缺口再重建基线。事件可能延迟，检查结果不代表完整历史。
- [npm 公开包元数据](https://github.com/npm/registry/blob/main/docs/REGISTRY-API.md)支持不带组织前缀的单个包，按版本号和发布时间比较。只移动 latest 标签不会产生新版本事件。条目消失时停止核对，不推断下架。
- `published_at` 来自平台，`checked_at` 是本次 HTTP 检查时间。至少间隔 60 秒，遵守更长的 X-Poll-Interval。遇到限流或错误即停。限时 JSONL 可显式设置 `max_work_seconds` 为 180。不会保存发布正文、作者或安装脚本。平台事件通过条件轮询获得，没有创建 webhook 或启动服务。
