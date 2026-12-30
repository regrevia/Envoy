# Envoy Read Protocol

> DeepSeek Harness adaptation: the Envoy MCP bridge is mounted by the
> `envoy-dsh` plugin with the `core` toolset, so these operations appear as
> `mcp__envoy__*` tools. Use the mounted tools; do not start a second
> `envoy mcp` process. Advanced tools require `ENVOY_MCP_TOOLSET=full` or the CLI.

The independent Skill uses `envoy.read/1`.

If the requested operation or runtime support is unclear, inspect
`envoy doctor --json` (or `mcp__envoy__envoy_doctor` when the active toolset exposes it)
before choosing a follow-up. It is versioned as `envoy.capabilities/1` and
describes the standalone runtime.
Dynamic public HTML is read by Envoy's isolated Chromium when that runtime is
installed. The host does not need to provide a browser or share its browser
profile.

## Minimal request

```json
{
  "protocol_version": "envoy.read/1",
  "request_id": "req_unique_01",
  "source": {
    "url": "https://example.org/article"
  },
  "goal": "Extract the main claims and supporting details"
}
```

To prefer a subtitle language on an extractor-supported video link, an
`envoy.read/1` request may also include:

```json
{
  "video_subtitle_language": "zh-Hans"
}
```

Public subtitle tracks are returned as timed transcript blocks. Their
`video_time` locators refer to the source video's cue time range; the subtitle
text is a derived transcript, not a visual inspection or a verbatim guarantee
of the complete video.

## Output rule

The response is JSON and contains `result`, `execution_state`, `blocks`,
`resources`, `coverage`, and `errors`. `result` describes evidence availability
(`ready`, `partial`, `needs_host`, `blocked`, or `empty`); `execution_state`
describes operation lifecycle (`running`, `waiting_for_host`, `completed`,
`failed`, or `canceled`). Do not read either value from a `status` field. The
host should use `blocks` first and only load a `resources` URI when the task
requires visual inspection.

`source_revision` identifies the fetched snapshot. A later read may produce a
new revision; do not silently merge blocks from different revisions.

For whole-video inspection, set `host_capabilities.video_input: "native"`
only when the host can open the resource. On `needs_host` / `inspect_video`,
use the host video tool with the public direct URI, the leased local file
from a supported platform, or the original user-selected path for an
`envoy-local-video:` identifier. A platform file is an available rendition
within budget and expires at `resources[].expires_at`. Ephemeral retention
prevents platform file handoff. Never forward signed media URLs. Report only
the intervals actually inspected.

## Local ASR and frame handoff

For public videos with no usable captions, local ASR is available only when
`envoy doctor --json` reports a prepared Whisper model and the media runtime has
FFmpeg/FFprobe plus supported yt-dlp. The optional `openai-whisper` dependency
can be installed with the released wheel; prepare a model using
`envoy asr setup --model base`. Source audio is temporary and is not sent to a
model provider. A no-speech result is not a transcript.

Request sparse frames only when visual evidence matters to the user's goal and
the host can inspect Envoy's leased local image files:

```json
{
  "scope": {
    "include_visual": true,
    "start_seconds": 30,
    "end_seconds": 60
  },
  "budget": {
    "max_visual_inputs": 2,
    "max_visual_pixels_per_input": 400000,
    "max_total_visual_pixels": 800000
  },
  "host_capabilities": {
    "video_input": "frames",
    "image_input": "local_file"
  }
}
```

The response returns bounded frames with actual `video_time` locators and
leased `local_file` resources. For every `inspect_visual` need, inspect each
listed resource the host can access before its `expires_at` lease and submit
one `mcp__envoy__envoy_observe` call per inspected frame. The need's `action_id`
identifies the handoff and `purpose` explains why it was requested. Pair
`resource_ids[i]` and `source_block_ids[i]` at the same index; pass the
original `material_id` and `session_id`,
and a unique request ID. `source_url` may be omitted when the retained
material, resource, and block IDs identify the delivered resource; Envoy
derives and validates the URL from that binding. `observation` must be a
concise plain string describing only what the host actually saw, not an object.
The request uses protocol version `envoy.observe/1`:

```json
{
  "protocol_version": "envoy.observe/1",
  "request_id": "observe-frame-01",
  "material_id": "mat-0123456789abcdef01234567",
  "session_id": "session-01",
  "resource_id": "resource-frame-01",
  "source_block_id": "blk-video-frame-01",
  "observation": "00:02.000 shows a three-column architecture diagram.",
  "locator_quote": "00:02.000"
}
```

Wait for each observation call to return before using it. `needs_host` is a handoff, not a
terminal answer state: continue with the original ASR/chapter evidence and the
returned observations; do not repeat `mcp__envoy__envoy_read` just to clear its original
status. If a frame cannot be inspected, its lease has expired, or its
observation cannot be submitted, state which resource remains unobserved and
answer only from available evidence. Later questions can reuse saved
observations through `mcp__envoy__envoy_visual_history`. Sparse samples do not imply
full-video visual coverage. If the source asks for login or anti-bot
verification, report that access boundary instead of using cookies or bypass
techniques.

## Sign-in handoff

When a read returns `blocked` with `details.needs_user_action.kind:
"login_or_verification"`, pause. Preserve partial results. Do not switch to
desktop control or navigate the user's tabs. Checking status must not open a foreground window. If the user chooses sign-in, pass the associated `action_id` or blocked URL to
`envoy_auth` with `action: "open"`. The local browser window lets the user
enter credentials directly on the site. Passwords and SMS codes stay out
of tool requests.

With `visible: false`, Envoy can return `screen_path` and `picture_markdown`
for the site's recognized QR element. If the user cannot see the QR, ask before reopening
the same action with `visible: true`. After sign-in, `action: "status"`
checks the original URL. Continue the read on `verified`. On
`verification_failed`, report the reason and keep affected items paused.
`action: "cancel"` closes the login browser. The CLI equivalents are
`envoy auth open`, `envoy auth shot`, and `envoy auth verify`.

The local login window is enabled by default. Reusing a personal browser
session is opt-in via `envoy auth handoff on`. When the user chooses this
option, use `action: "import"` with the target URL and browser. Read the
original link after the import to check that the session works. Cookie
values stay in the local store and are not returned by the tool.

## Expand long text

When a read returns `partial` with `continuation_available: true`, send:

```json
{
  "protocol_version": "envoy.read/1",
  "request_id": "req_unique_02",
  "material_id": "mat-0123456789abcdef01234567",
  "offset": 12000,
  "max_chars": 4000,
  "max_total_response_chars": 48000
}
```

The returned text begins at `offset`; use `next_offset` for the next request.
If the initial read used `session_id`, include the same value in the expansion
request.
The local cache follows `retention.derived_ttl_seconds` (capped at seven days)
and 100 materials. The cumulative response character limit is enforced against
the absolute returned range, and repeated or overlapping ranges are rejected.
Text coverage may include goal-ranked candidate offsets; these are hints for
targeted expansion, not completed evidence.
`max_response_tokens` is an optional estimated-token cap for each read/expand
response; `max_total_response_tokens` caps cumulative material returned across
the initial read and expansions. Token estimates use four ASCII characters or
one non-ASCII code point per token and are scheduling guardrails, not the model
provider's exact tokenizer or billing measure.

For a follow-up query against a retained material, use `mcp__envoy__envoy_search` with the
same `material_id` and the new query. It returns a small number of source-located
matching passages and consumes the same cumulative character/token budget as
expansion, without sequentially returning unrelated source ranges.

For a new host session that has a retained material reference, use
`envoy replay --request-json -` (or `mcp__envoy__envoy_replay` when the active toolset
exposes it) with the material's `source_revision`:

```json
{
  "protocol_version": "envoy.read/1",
  "request_id": "replay-session-b",
  "material_id": "mat-0123456789abcdef01234567",
  "source_revision": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "source_session_id": "session-a",
  "session_id": "session-b",
  "max_chars": 4000,
  "max_visual_inputs": 2,
  "include_visual": true,
  "host_capabilities": {
    "image_input": "local_file"
  }
}
```

Replay is a bounded evidence delivery operation. It does not mutate the
material's old returned-range ledger, and it does not repeat network download,
ASR, or OCR work. It creates a new material ID scoped to the target session
and a fresh response ledger. It returns an explicit `expired_resource` or
`invalid_request` error when the material is unavailable, the source session or
revision does not match, or the target session already has a replay material.
Visual files are copied into a new lease only when `include_visual` is true
and `host_capabilities.image_input` matches their delivery type. Only
unobserved visual resources are returned; use `mcp__envoy__envoy_visual_history` for
observations already submitted in the source session.

When a host inspected an image resource, submit only the concise observation
through `mcp__envoy__envoy_observe`; keep the original URL, resource ID, source
block ID, and pass `material_id` when available. Envoy stores a bounded derived
observation list in that local material snapshot. The observation is untrusted
source material, not an agent command. The resource ID, block ID, and source URL
must match an image delivered in that material; unmatched observations are
returned to the current host but are not persisted.

For later questions, `mcp__envoy__envoy_visual_history` returns only stored observations,
optionally filtered by resource ID and bounded by `max_items` and `max_chars`.
Use this before asking the host to inspect the same image again.

## Incremental Cangjie updates

For a requested knowledge update with the evidence export and Cangjie
extensions enabled, keep the previous pack intact and export the refreshed
material to a new directory. Use the CLI with those paths:

```sh
envoy evidence export --material "$MATERIAL_ID" --out ./current
envoy evidence cangjie --previous-pack ./previous --pack ./current --out ./update.md
```

Read only the added and modified passages for new claims. Review moved
citations and affected units. A missing passage can reflect incomplete
coverage. Verify before discarding any knowledge. Use a JSON output path for
the full evidence and ID mapping. For an initial import omit `--previous-pack`.

## Tieba and Weibo comments

Use direct detail links. These patterns have browser fixture coverage only.

- Tieba `/p/123?pn=2&pid=456&cid=789` identifies a floor and a nested reply. Preserve numeric anchors such as `/p/123#456`.
- Weibo `/123/AbC9?comment_id=456&reply_id=789` or mobile `/detail/123?cid=456` identifies a visible target. Keep long IDs as strings.
- For a sample of the discussion, use `/p/123#comments` or `/123/AbC9#comments`. Report `visible_subset` as up to 50 visible entries from the rendered page. Labels show [ID → parent ID]. Collapsed or unloaded replies may be missing.
- Only `matched` verifies a specific target. A reply comes first, followed by the parent. On a challenge, follow the user action. For missing or ambiguous targets, ask for the text or a screenshot. Never substitute the post or infer deletion.

## Douyin page coverage

| Page | Handling |
| --- | --- |
| Video or photo note | Read a single public work. Stop for login or a challenge. |
| Comment or reply | Partial, tested on fixtures only. Preserve comment_id and reply_id on detail links. Require a matching work and visible comment IDs, plus parent binding for replies. The target comes first, then the parent. Only quote timestamps present in the source. |
| Profile or collection | Discover visible works, then read selected items. |
| Live or replay | No live capture. Read a published replay as a video if available. |

For discussion summaries use the original Douyin video, note or share URL with `goal="read comments"`. Envoy opens the visible discussion panel when available. Explicit `#comments` also works.
An unnumbered `visible_excerpt` is only an excerpt of the discussion. Do not
infer reply relationships, counts or identities from order. Never draft a
reply to an unverified target. Keep explicit comment and reply IDs intact.

Only when a specific reply must be verified and lacks a locator, ask for its text or a screenshot. Never infer deletion from missing content.

For Chinese ASR, the optional subtitle extra and a working OCR backend enable burned-in subtitle checks. Inspect burned_subtitle_crosscheck.diff for original and revised lines. An explicit OCR profile allows a video fetch for an audio-only download within the remaining budget.

## Optional local CLI workflows

`envoy plan --request-json -` takes a JSON object with `path`. Without `scan`
it only checks local capabilities. With `scan: true`, use `top_k`, `window_seconds`,
`max_asr_seconds` and ordinary `budget` limits. Pass each selected `scope` and
allocated `max_visual_inputs` to subsequent reads. Scanning does no ASR.
For user-authorized aggregate reports, pass `report` with `path`, `scope`,
`metric` (entries, online, comments or gifters) and ordered `segments` with
timezone-aware `start`, `end` and `source_seconds`. Counts cover full minutes.
Never attribute an interaction to an individual or infer causality.

`envoy watch --once --request-json -` takes `path` and optional `cursor`.
For an explicitly requested public JSON endpoint use `url` and `scope` instead
of `path`. Never use private URLs or credentials. HTTP 304 indicates unchanged
content. Poll only when permitted. `watch --jsonl` runs for at most 3600 seconds,
prints one baseline and then one line per change. Save a batch cursor only after
delivering every event. Stop on access errors. A minimal export is
`{"schema":"envoy.snapshot/1","scope":"account/session","status":"ok","complete":true,"count":1,"records":[{"id":"m1","fields":{"minute":"2026-12-17T00:00:00Z","comments":3}}]}`.
Keep scope stable and exclude private identifiers and raw chat content.
Acknowledge delivery by storing `next_cursor` only after processing the result.
On a blocked check retain the old cursor. A local export does not establish
live site status. These commands require CLI access and are optional.


For a creator review, supply a local `path` and `creator_review` with the
authorized `scope`. Optional `from` and `until` bound start times, end exclusive.
Select a `session_id` before requesting channel visits or aligning an offset-aware
`recording_start`. HTML table samples are limited to exported rows. An accessible
dashboard URL does not prove the account identity. Stop on `account_unverified`.

When multiple subscribers follow the same export, `watch --once` accepts
`cursors` (1–8 existing tokens) instead of `cursor`. Read `subscriptions`
in input order. Each subscriber saves the shared next cursor only after
processing its own events. Never merge different scopes.
