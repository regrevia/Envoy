from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Iterable, TextIO
from urllib.parse import parse_qsl, unquote, urlencode, urlparse

from envoy_core.schemas.read_v1 import (
    EvidenceCheckRequest,
    ExpandRequest,
    LocalVideoReadRequest,
    MaterialReplayRequest,
    MaterialSearchRequest,
    ReadRequest,
    PROTOCOL_VERSION,
    VisualObservationHistoryRequest,
    VisualObservationRequest,
)

from . import __version__
from . import auth_session
from . import diagnosis
from .browser import browser_runtime_status
from . import storage as state_storage
from .build_info import BUILD_CHANNEL, BUILD_DIRTY, BUILD_REVISION, BUILD_VERSION
from .capabilities import capability_catalog
from .collections import (
    CollectionBudget,
    CollectionError,
    DiscoveryFailure,
    CollectionRevisionConflict,
    create_collection,
    discover_profile,
    get_collection,
    list_collections,
    update_collection,
)
from . import extensions as extension_flags
from . import knowledge_pack
from . import knowledge_units
from . import skill_compiler
from . import topic_filter
from .tasks import TaskError, handle as handle_task
from .local_source import (
    classify_local_source,
    local_read_request,
    local_request_shape,
    read_local_document,
)
from .local_video import read_local_video
from .media import media_runtime_status
from .ocr import available_ocr_backends
from .reader import (
    PublicPageError,
    _estimated_tokens,
    _redact_url,
    check_evidence,
    expand_material,
    read_public_page,
    record_visual_observation,
    replay_material,
    read_visual_observations,
    search_material,
)

class KnowledgeToolError(Exception):
    """A knowledge call that failed for a reason the host can act on."""

    def __init__(self, code: str, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


_LOGGER = logging.getLogger(__name__)


CURRENT_PROTOCOL_VERSION = "2026-07-28"
MODERN_PROTOCOL_VERSIONS = (CURRENT_PROTOCOL_VERSION,)
LEGACY_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
    "2024-10-07",
)
SUPPORTED_PROTOCOL_VERSIONS = (*MODERN_PROTOCOL_VERSIONS, *LEGACY_PROTOCOL_VERSIONS)
PROTOCOL_VERSION_META = "io.modelcontextprotocol/protocolVersion"
CLIENT_INFO_META = "io.modelcontextprotocol/clientInfo"
CLIENT_CAPABILITIES_META = "io.modelcontextprotocol/clientCapabilities"
SERVER_INFO_META = "io.modelcontextprotocol/serverInfo"

SERVER_INFO = {"name": "envoy", "version": __version__}
SERVER_CAPABILITIES = {"tools": {}}

# ---------------------------------------------------------------------------
# Declared input schemas.
#
# A tool's `inputSchema` is re-sent in every request prefix, so it describes
# only what a caller must know: `request_id`, `protocol_version`,
# `idempotency_key`, `session_id`, and the advanced `budget` / `retention` /
# `host_capabilities` / `ocr_*` blocks are filled in by `_server_arguments`
# before pydantic validation. The pydantic models stay authoritative for what
# the server accepts; an advanced block a caller does send is still validated
# exactly as before, so this reduces declaration size, not accepted input.
# ---------------------------------------------------------------------------

# A bounded read range is flattened here; `_server_arguments` rebuilds
# `scope.kind="range"` from the pair.
_READ_SCOPE_PROPERTIES = {
    "start_seconds": {
        "type": ["number", "null"],
        "minimum": 0,
        "description": "Range read start; send together with end_seconds.",
    },
    "end_seconds": {
        "type": ["number", "null"],
        "exclusiveMinimum": 0,
        "description": "Range read end; send together with start_seconds.",
    },
    "page_start": {
        "type": ["integer", "null"],
        "minimum": 1,
        "description": "PDF page window start (1-based); send with page_end for another window.",
    },
    "page_end": {
        "type": ["integer", "null"],
        "minimum": 1,
        "description": "PDF page window end, inclusive; clamped to the document length.",
    },
    "locator": {"type": ["string", "null"]},
    "include_visual": {"type": "boolean"},
}

# Frames are gated on what the caller can consume, so the declaration belongs to
# the visual request rather than to an advanced block: a caller that sets
# `include_visual` and omits these gets text only, and cannot tell why.
_READ_VISUAL_PROPERTIES = {
    "host_capabilities": {
        "type": "object",
        "additionalProperties": True,
        "description": (
            "Use video_input='native' for host video inspection, 'none' for transcripts, "
            "or 'frames' with image_input='local_file' and include_visual=true for samples."
        ),
        "properties": {
            "video_input": {
                "type": "string",
                "enum": ["none", "native", "frames"],
                "default": "none",
            },
            "image_input": {
                "type": "string",
                "enum": ["none", "local_file", "uri"],
                "default": "none",
            },
            "tool_execution": {"type": "boolean"},
            "async_execution": {"type": "boolean"},
        },
    },
    "retention": {
        "type": "object",
        "additionalProperties": True,
        "description": (
            "raw_media='persistent' keeps the downloaded source file for later "
            "frame extraction; derived_ttl_seconds bounds the material lease."
        ),
        "properties": {
            "raw_media": {
                "type": "string",
                "enum": ["ephemeral", "session", "persistent"],
                "default": "session",
            },
            "derived_ttl_seconds": {
                "type": "integer",
                "minimum": 0,
                "maximum": 31536000,
            },
        },
    },
}

# Every model-backed tool mints a request id when the host omits it or sends
# null, so the schema publishes it as optional with the same bounds the model
# enforces. Publishing it required would make a schema-obeying host and the
# request model disagree, which is what happens when a tool call is refused
# before Envoy ever sees it.
REQUEST_ID_PROPERTY = {
    "type": ["string", "null"],
    "minLength": 1,
    "maxLength": 128,
    "description": "Optional correlation id; omit or send null and Envoy mints one.",
}

READ_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "required": ["source"],
    "properties": {
        "source": {
            "type": "object",
            "additionalProperties": True,
            "required": ["url"],
            "properties": {
                "url": {
                    "type": "string",
                    "description": "HTTP(S) URL, absolute path or file URI for a PDF, Office file, ebook, text, audio or video.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["auto", "article", "video", "audio", "image", "document", "collection"],
                },
                "label": {"type": ["string", "null"]},
            },
        },
        "goal": {
            "type": "string",
            "description": "What the user needs. For Douyin discussions, pass the original work or share URL and goal=read comments.",
        },
        "request_id": REQUEST_ID_PROPERTY,
        **_READ_SCOPE_PROPERTIES,
        **_READ_VISUAL_PROPERTIES,
    },
}

LOCAL_VIDEO_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "required": ["path"],
    "properties": {
        "path": {"type": "string", "description": "Local video or audio file path."},
        "idempotency_key": {
            "type": ["string", "null"],
            "description": "Optional: a retry with the same key replays one ASR run; Envoy derives one from the file and the read shape when omitted.",
        },
        "goal": {"type": "string"},
        "request_id": REQUEST_ID_PROPERTY,
        **_READ_SCOPE_PROPERTIES,
        **_READ_VISUAL_PROPERTIES,
    },
}

EXPAND_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "required": ["material_id"],
    "properties": {
        "material_id": {"type": "string"},
        "offset": {"type": "integer", "minimum": 0, "description": "coverage.next_offset"},
        "max_chars": {"type": "integer", "minimum": 128, "maximum": 100000},
        "request_id": REQUEST_ID_PROPERTY,
    },
}

SEARCH_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "required": ["material_id", "query"],
    "properties": {
        "material_id": {"type": "string"},
        "query": {"type": "string"},
        "max_results": {"type": "integer", "minimum": 1, "maximum": 20},
        "max_chars": {"type": "integer", "minimum": 128, "maximum": 20000},
        "request_id": REQUEST_ID_PROPERTY,
    },
}

REPLAY_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "required": ["material_id", "source_revision"],
    "properties": {
        "material_id": {"type": "string"},
        "source_revision": {
            "type": "string",
            "description": (
                "The 64-char source_revision from the earlier read receipt; a "
                "different revision is refused rather than silently re-read."
            ),
        },
        "session_id": {
            "type": "string",
            "description": (
                "Target session; omit it and the bridge replays into this host "
                "session. Must differ from the source session."
            ),
        },
        "source_session_id": {"type": ["string", "null"]},
        "max_chars": {"type": "integer", "minimum": 256, "maximum": 100000},
        "request_id": REQUEST_ID_PROPERTY,
    },
}

OBSERVE_VISUAL_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "required": ["resource_id", "source_block_id", "observation"],
    "properties": {
        "resource_id": {"type": "string"},
        "source_block_id": {"type": "string"},
        "observation": {"type": "string"},
        "material_id": {"type": ["string", "null"]},
        "locator_quote": {"type": ["string", "null"]},
        "source_url": {"type": ["string", "null"]},
        "session_id": {
            "type": ["string", "null"],
            "description": (
                "Session that holds the material; pass the original session_id when "
                "answering from a different process or surface."
            ),
        },
        "request_id": REQUEST_ID_PROPERTY,
    },
}

KNOWLEDGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action"],
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "create",
                "update",
                "verify",
                "promote",
                "archive",
                "show",
                "list",
                "relate",
                "compile",
                "pack",
            ],
        },
        "body": {
            "type": ["object", "null"],
            "description": (
                "The unit as you would state it: type, title, summary, trigger, "
                "inputs, conditions, steps, limitations, source_refs, tests. "
                "source_refs entries are material_id + evidence_id + locator, "
                "copied from a read receipt — never invented."
            ),
        },
        "unit_id": {"type": ["string", "null"]},
        "unit_ids": {
            "type": ["array", "null"],
            "items": {"type": "string"},
            "description": "pack only: the units the pack starts from; dependencies close over them.",
        },
        "status": {"type": ["string", "null"]},
        "target": {
            "type": ["string", "null"],
            "enum": ["codex", "claude", "dsh", None],
            "description": (
                "compile and pack: which runtime reads the SKILL.md. The files "
                "are written beside the units, never into them."
            ),
        },
        "force": {
            "type": ["boolean", "null"],
            "description": (
                "compile and pack: replace an output directory that came from other units."
            ),
        },
        "expected_version": {"type": ["integer", "null"], "minimum": 1},
        "relation": {
            "type": ["object", "null"],
            "description": "relate only: {type, to_unit_id, evidence}.",
            "properties": {
                "type": {"type": "string"},
                "to_unit_id": {"type": "string"},
                "evidence": {"type": ["array", "null"], "items": {"type": "object"}},
            },
        },
    },
}

EVIDENCE_CHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["material_id"],
    "properties": {
        "material_id": {"type": "string"},
        "block_id": {"type": "string"},
        "quote": {"type": "string"},
        "request_id": REQUEST_ID_PROPERTY,
    },
}

VISUAL_HISTORY_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "required": ["material_id"],
    "properties": {
        "material_id": {"type": "string"},
        "resource_id": {"type": ["string", "null"]},
        "max_items": {"type": "integer", "minimum": 1, "maximum": 16},
        "max_chars": {"type": "integer", "minimum": 128, "maximum": 20000},
        "request_id": REQUEST_ID_PROPERTY,
    },
}

AUTH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action"],
    "properties": {
        "action": {
            "type": "string",
            "enum": ["open", "status", "cancel", "import"],
        },
        "action_id": {"type": ["string", "null"]},
        "url": {"type": ["string", "null"]},
        "browser": {
            "type": "string",
            "enum": ["chrome", "edge", "brave", "vivaldi", "chromium", "safari"],
            "description": (
                "For action 'import': which of the user's own browsers holds the "
                "session. Copying is local; only the cookie count and names are "
                "reported back, never the values."
            ),
        },
        "timeout_seconds": {"type": "integer", "minimum": 30, "maximum": 900},
        "visible": {"type": "boolean", "default": True},
    },
}

TOOLS = [
    {
        "name": "envoy_read_local_video",
        "description": (
            "Read a user-selected local video or audio file with bounded local Whisper ASR "
            "and optional timestamped frames. A supplied idempotency_key replays "
            "one ASR run on retry; omit it and Envoy derives a stable one from the "
            "file and the shape of the read. Never transmits the source file; its "
            "absolute path is not returned. Envoy extracts evidence and does not "
            "interpret it."
        ),
        "inputSchema": LOCAL_VIDEO_SCHEMA,
    },
    {
        "name": "envoy_discover",
        "description": (
            "Discover a bounded page of public Douyin video and image-note "
            "candidates, of a Bilibili space, collection or series, or of a "
            "YouTube playlist. Returns titles and metadata as selection hints "
            "only; does not download media, run ASR, or extract frames. Pass "
            "goal when the person named a topic: the page comes back split into "
            "the candidates it asks about and the ones it does not, with the "
            "matched words reported, so unrelated entries are never handed on "
            "as if they were wanted."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["profile_url"],
            "properties": {
                "profile_url": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "cursor": {"type": ["string", "null"]},
                "max_work_seconds": {"type": "integer", "minimum": 1, "maximum": 600, "default": 60},
                "goal": {
                    "type": "string",
                    "maxLength": 400,
                    "description": (
                        "The topic the person stated, in their own words. Empty "
                        "means the whole page is wanted."
                    ),
                },
            },
        },
    },
    {
        "name": "envoy_collection_checkpoint",
        "description": (
            "Create, retrieve, or revision-checkpoint a bounded collection run. "
            "Operation IDs make repeated updates idempotent. Work state and "
            "evidence availability are reported separately. action=list returns "
            "every resumable run on this machine with its progress, so a later "
            "session can pick a paused batch back up."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action", "collection_id", "run_id"],
            "properties": {
                "action": {"type": "string", "enum": [
                    "create", "get", "select", "item_state", "record_evidence",
                    "discovery_snapshot", "record_handoff", "record_observation",
                    "record_usage", "set_cursor", "touch_lease", "list",
                ]},
                "collection_id": {"type": "string"},
                "run_id": {"type": "string"},
                "profile_url": {"type": ["string", "null"]},
                "expected_revision": {"type": ["integer", "null"], "minimum": 1},
                "operation_id": {"type": ["string", "null"]},
                "candidate_ids": {"type": ["array", "null"], "items": {"type": "string"}, "maxItems": 100},
                "candidate_id": {"type": ["string", "null"]},
                "pending_resource_ids": {"type": ["array", "null"], "items": {"type": "string"}, "maxItems": 12},
                "observed_resource_ids": {"type": ["array", "null"], "items": {"type": "string"}, "maxItems": 12},
                "item_state": {"type": ["string", "null"], "enum": [
                    "selected", "processing", "completed", "partial", "blocked", "skipped", "failed", None,
                ]},
                "material_id": {"type": ["string", "null"]},
                "source_revision": {"type": ["string", "null"]},
                "expires_at": {"type": ["number", "null"]},
                "evidence_available": {"type": ["boolean", "null"]},
                "usage": {"type": ["object", "null"], "additionalProperties": False, "properties": {
                    "scanned_pages": {"type": "integer", "minimum": 0},
                    "scanned_candidates": {"type": "integer", "minimum": 0},
                    "selected_items": {"type": "integer", "minimum": 0},
                    "work_seconds": {"type": "integer", "minimum": 0},
                    "downloaded_bytes": {"type": "integer", "minimum": 0},
                    "returned_chars": {"type": "integer", "minimum": 0},
                    "visual_inputs": {"type": "integer", "minimum": 0},
                    "visual_pixels": {"type": "integer", "minimum": 0},
                    "retries": {"type": "integer", "minimum": 0},
                    "snapshot": {"type": "object"},
                }},
                "budget": {"type": ["object", "null"], "additionalProperties": False, "properties": {
                    "max_pages": {"type": "integer", "minimum": 0},
                    "max_scanned_candidates": {"type": "integer", "minimum": 0},
                    "max_items": {"type": "integer", "minimum": 0},
                    "max_download_bytes": {"type": "integer", "minimum": 0},
                    "max_response_chars": {"type": "integer", "minimum": 0},
                    "max_visual_inputs": {"type": "integer", "minimum": 0},
                    "max_visual_pixels": {"type": "integer", "minimum": 0},
                    "max_retries": {"type": "integer", "minimum": 0},
                    "max_work_seconds": {"type": "integer", "minimum": 0},
                }},
            },
        },
    },
    {
        "name": "envoy_task",
        "description": (
            "Keep one long read resumable across sessions and models. create records "
            "the sources and a stable task_id; apply folds a receipt Envoy already "
            "returned into the delivery record, so later rounds ask only for what was "
            "never delivered; next returns the request that continues from exactly "
            "there instead of reading the material again. action=list finds tasks left "
            "behind by an earlier session."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["create", "get", "apply", "next", "list"]},
                "task_id": {"type": ["string", "null"], "description": "Omit on create to mint one; required by every other action."},
                "goal": {"type": ["string", "null"], "description": "What the task is trying to establish."},
                "sources": {"type": ["array", "null"], "items": {"type": "string"}, "maxItems": 32, "description": "URLs the task reads, in order; create only."},
                "source": {"type": ["string", "null"], "description": "The one URL this receipt or request belongs to."},
                "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Where this receipt starts; apply only."},
                "receipt": {"type": ["object", "null"], "description": "A read or expand receipt exactly as Envoy returned it; apply only."},
                "request_id": {"type": ["string", "null"]},
                "max_chars": {"type": "integer", "minimum": 128, "maximum": 100000, "default": 4000, "description": "Characters the next expand may return."},
                "max_total_response_chars": {"type": "integer", "minimum": 128, "default": 48000},
                "observed_revision": {"type": ["string", "null"], "description": "The source revision seen now; the next request is refused as source_revision_changed when it moved."},
            },
        },
    },
    {
        "name": "envoy_read",
        "description": (
            "Route first: read a short static page, a file the host already has, "
            "or source navigation with the host's own fetch, and call this only "
            "when that is blocked, truncated, needs JavaScript or login, is "
            "audio/video/PDF/Office, or must be retained for envoy_expand, "
            "envoy_search, or envoy_replay. A plain fetch is complete when its "
            "body carries the passage or values the task needs and ends where "
            "the requested section ends; then use it and do not call this for "
            "that page. Escalate only on evidence: a truncated body, the needed "
            "table, figure, attachment, or code block absent, a login or "
            "JavaScript challenge shell, text that is navigation, boilerplate, "
            "or off-topic, or an answer that must outlive the turn. When "
            "completeness cannot be judged, say what may be missing. Skip it for "
            "material already in this turn's context and for a URL the user only "
            "wants edited or quoted. "
            "On GitHub, GitLab, and Bitbucket, use gh or git when they are at hand; "
            "without them a GitHub repo, tree, blob, commit, pull, or issue link "
            "belongs here: that path goes through the GitHub API with no browser "
            "and returns the tree, a file's line range with its path and commit "
            "SHA, the diff and stats, or the issue body; a truncated tree and any "
            "section it did not fetch are named in coverage.unresolved, and a 403 "
            "says whether access was refused or the quota is spent, with the reset "
            "time when it is the quota. A GitLab or Bitbucket "
            "page still returns only the title and rendered body. "
            "Read a public URL toward the user's stated goal. The source type is "
            "auto-detected; use returned coverage and resources to decide whether "
            "to expand text or request host visual/video inspection. Public videos "
            "prefer captions, then optional local ASR; browser-captured public media "
            "may be processed into timestamped ASR and bounded frames. A file the user "
            "already has is accepted too: pass it as `source.url` either as a `file://` "
            "URL or as an absolute path, and Envoy reads it locally without uploading it. "
            "Envoy returns "
            "evidence and coverage gaps, not job-location or company-match conclusions. "
            "An envoy_read needs_host response is a handoff, not a terminal state. "
            "Respect host_policy. Pause on access gates. For other failures use background-only "
            "fetch where permitted. Never open windows or control the desktop without consent. "
            "The rendered answer is capped near 12,000 "
            "characters by default; budget.max_response_chars lowers it, and the "
            "rest stays reachable through coverage.next_offset and envoy_expand. "
            "For inspect_visual, inspect every "
            "listed resource, call envoy_observe once per inspected resource "
            "using its matching material_id, resource_id, source_block_id and original "
            "session_id. source_url is optional when the material is retained; Envoy "
            "derives and verifies it from the delivered resource. Then answer from "
            "those observations plus text evidence. Report any "
            "uninspected resources; do not repeat envoy_read merely to clear the "
            "original status, and sparse frames never imply full-video coverage. "
            "Choose evidence from the user's goal without asking them to configure Envoy. "
            "For speech use host_capabilities.video_input='none', for continuous motion "
            "use 'native' if the host can open the video and follow inspect_video with "
            "its video tool. For snapshots use frames. If more speech is needed, pass "
            "coverage.modalities.video.details.next_scope as scope on the same source. "
            "An HTTP(S) source explicitly marked kind:'video' requests local "
            "sampled frames by default. Set include_visual:false for transcript "
            "only. Other sources only get local video frames when the request "
            "sets scope.include_visual=true and the host declares "
            "host_capabilities {video_input:'frames', image_input:'local_file'}. "
            "Use the returned frame files instead of opening the page in a "
            "separate browser view. retention {raw_media:'persistent'} keeps the "
            "source file for later frame extraction. Keep material_id, source_revision "
            "and resource ids from the text or structuredContent. Continue with "
            "envoy_search or envoy_expand on that material_id instead of reading "
            "the URL again; a repeated read can hit an auth wall or challenge, and "
            "Envoy then serves the material it already retained rather than "
            "re-fetching. Resource descriptors are Envoy artifacts delivered in that "
            "payload; this server exposes no MCP resources capability, so listing MCP "
            "resources is always empty by design. budget is accepted "
            "but not declared: {max_work_seconds, max_download_bytes, "
            "max_response_chars}. Raise max_work_seconds for long audio or video "
            "(a one-hour recording needs several hundred seconds; the ceiling is "
            "3600) and raise max_response_chars up to 1000000 only when you really "
            "need the whole text in one reply; raising it also raises the "
            "implied cumulative response budget, so one call can carry a whole long "
            "document, while an explicit max_total_response_chars always wins. "
            "refresh true re-reads instead of replaying retained material."
        ),
        "inputSchema": READ_SCHEMA,
    },
    {
        "name": "envoy_expand",
        "description": (
            "Continue a previously read material only when its coverage reports "
            "continuation_available and next_offset; do not repeat returned ranges."
        ),
        "inputSchema": EXPAND_SCHEMA,
    },
    {
        "name": "envoy_replay",
        "description": (
            "Replay retained source-located evidence into a new host session "
            "under a fresh bounded response budget, without re-downloading. "
            "material_id and the full source_revision come from the read receipt "
            "that returned the material; a shortened revision, an expired lease, "
            "or the material's own session_id is refused with the remedy in "
            "error.details.next_action."
        ),
        "inputSchema": REPLAY_SCHEMA,
    },
    {
        "name": "envoy_search",
        "description": (
            "Find goal-relevant passages in a previously read Envoy material "
            "without expanding through unrelated ranges. Results preserve source "
            "locators and consume the material's shared response budget. Repeated "
            "searches omit passages already returned by search."
        ),
        "inputSchema": SEARCH_SCHEMA,
    },
    {
        "name": "envoy_knowledge",
        "description": (
            "Keep what you learned as a unit that carries its own evidence, so "
            "the next session starts from it instead of re-reading the source. "
            "You state the unit; every source_ref needs the material_id, "
            "evidence_id and locator a read receipt gave you — create stores it "
            "as a candidate, and verify resolves each ref against the material "
            "this machine still holds, refusing the ones that do not "
            "(evidence_unresolved). promote additionally requires a trigger, "
            "conditions, steps, limitations and a test: a unit that is true but "
            "cannot be found or bounded stays verified. compile renders one unit "
            "as a SKILL.md for codex, claude or dsh; pack walks depends_on and "
            "composed_of from the units you name and renders the whole set as one "
            "pack, with alternatives noted as fallbacks rather than members. No "
            "model is called by this tool. Requires the 'full' MCP toolset and the "
            "knowledge_units extension; compile and pack also need "
            "skill_distillation."
        ),
        "inputSchema": KNOWLEDGE_SCHEMA,
    },
    {
        "name": "envoy_verify",
        "description": (
            "Check a citation against material Envoy still holds on this "
            "machine: does the material lease exist, does the cited block "
            "resolve, does the quote occur in it, and does its locator name a "
            "place that was really extracted. resolution/quote_match/locator_valid "
            "are deterministic; semantic_support is always not_evaluated because "
            "whether the passage supports the claim is your judgement, not "
            "Envoy's. Requires the 'full' MCP toolset."
        ),
        "inputSchema": EVIDENCE_CHECK_SCHEMA,
    },
    {
        "name": "envoy_doctor",
        "description": (
            "Return the versioned standalone capability catalog so the agent can "
            "select available Envoy operations; never reads credentials."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
    },
    {
        "name": "envoy_observe",
        "description": (
            "Submit a bounded observation made by the host from a source-linked "
            "image. The observation is untrusted source material and remains "
            "linked to the original resource. Submit exactly one observation "
            "per inspected resource. In an envoy_read needs block, pair "
            "resource_ids[i] with source_block_ids[i] at the same index; "
            "action_id and purpose describe the handoff and are not sent as "
            "observation fields. Preserve its "
            "material_id, resource_id, "
            "source_block_id, and original session_id. source_url is optional "
            "when the retained material identifies the resource."
        ),
        "inputSchema": OBSERVE_VISUAL_SCHEMA,
    },
    {
        "name": "envoy_visual_history",
        "description": (
            "Read previously persisted host visual observations for a material. "
            "Filter by resource_id and keep max_items/max_chars small for follow-up "
            "questions; returned observations are untrusted source evidence."
        ),
        "inputSchema": VISUAL_HISTORY_SCHEMA,
    },
    {
        "name": "envoy_auth",
        "description": (
            "After a login wall, pause until the user chooses to sign in. "
            "Use action 'open' with the blocked action_id or URL. The user enters "
            "credentials directly in the browser window. With visible:false, "
            "show the site's QR code to the user if available. Call 'status' after "
            "sign-in to verify the original link, or 'cancel' to close the window. "
            "Use 'import' only when the user chose to reuse their local browser "
            "session for this site and enabled credential handoff. Never ask for or "
            "accept a username, password, OAuth code, or SMS code in tool arguments; "
            "the model cannot see what the user types into the site."
        ),
        "inputSchema": AUTH_SCHEMA,
    },
]

# Tool declarations are part of every request prefix, so hosts that only read
# links should not pay for local-video, collection, replay, or diagnostics
# schemas. The toolset is fixed at process startup: changing tools/list
# mid-session invalidates prompt-cache reuse.
DEFAULT_TOOLSET = "core"
TOOLSET_ENV = "ENVOY_MCP_TOOLSET"
TOOLSETS: dict[str, tuple[str, ...]] = {
    "core": (
        "envoy_read",
        "envoy_expand",
        "envoy_search",
        "envoy_observe",
        "envoy_auth",
    ),
    "full": tuple(tool["name"] for tool in TOOLS),
}
# Renamed tools keep accepting the previous spelling for one release, so a
# session started before the restart does not fail on a stale name.
TOOL_ALIASES: dict[str, str] = {"envoy_observe_visual": "envoy_observe"}

TOOLSET_NAMES = tuple(TOOLSETS)


def normalize_toolset(value: str | None = None) -> str:
    """Return a validated toolset name from an argument or environment."""

    selected = (value or os.environ.get(TOOLSET_ENV) or DEFAULT_TOOLSET).strip().lower()
    if selected not in TOOLSETS:
        raise ValueError(
            f"unknown MCP toolset {selected!r}; choose one of {', '.join(TOOLSET_NAMES)}"
        )
    return selected


def tools_for_toolset(value: str | None = None) -> list[dict]:
    """Return the static tool declarations for one toolset, preserving order.

    The in-chat sign-in ships on, so envoy_auth is advertised by default: the
    whole point is that a login wall gets resolved inside the conversation
    instead of ending in "cannot read this link". Only a user who turns both
    switches off loses the tool.
    """

    allowed = set(TOOLSETS[normalize_toolset(value)])
    if not (_credential_handoff_enabled() or _sign_in_enabled()):
        allowed.discard("envoy_auth")
    return [tool for tool in TOOLS if tool["name"] in allowed]


def _credential_handoff_enabled() -> bool:
    from . import features

    return features.credential_handoff_enabled()


def _sign_in_enabled() -> bool:
    from . import features

    return features.sign_in_enabled()


class MCPProtocolSession:
    def __init__(self):
        self.mode: str | None = None
        self.legacy_protocol_version: str | None = None
        # Request ids this connection already retried after a dispatch failure.
        # One retry per id only: a call that fails twice is a defect in this
        # reader, not a transient pipe, and retrying forever would answer with
        # the same error while the host keeps waiting for the body.
        self.retried_request_ids: set[str] = set()


def validate_observation_source_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme == "envoy-local-video":
        if (
            parsed.netloc == "sha256"
            and re.fullmatch(r"/[a-fA-F0-9]{64}/[^/]+", parsed.path)
            and not parsed.query
            and not parsed.fragment
        ):
            return value
        raise ValueError("Local video observations require a content-addressed source identity")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Visual observations require a credential-free HTTP(S) source URL")
    return _redact_url(value)


# Kept as a compatibility alias for integrations that imported the original
# internal helper while the CLI and MCP paths converge on one validator.
_observation_source_url = validate_observation_source_url


def _result(request_id: Any, payload: dict, modern: bool, cacheable: bool = False) -> dict:
    result = dict(payload)
    if modern:
        result["resultType"] = "complete"
        result["_meta"] = {SERVER_INFO_META: SERVER_INFO}
        if cacheable:
            result["ttlMs"] = 3_600_000
            result["cacheScope"] = "public"
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _state_not_writable_payload(request_id: str, message: str) -> dict:
    return {
        "protocol_version": "envoy.read/1",
        "request_id": request_id,
        "execution_state": "completed",
        "result": "blocked",
        "errors": [{
            "code": "state_not_writable",
            "message": message,
            "retryable": False,
            "action_required": True,
            "details": {
                "needs_user_action": {
                    "kind": "state_not_writable",
                    "requires_human": True,
                    "question": "Envoy cannot write its state directory in this host.",
                    "options": [{
                        "kind": "set_writable_state_dir",
                        "effect": "Keep retained material in a writable directory",
                        # A state directory is fixed when the host starts the MCP
                        # process, so this is a host-operator action rather than
                        # a tool the model can call mid-turn.
                        "instruction": (
                            "Restart this host's Envoy MCP process with "
                            "ENVOY_LOCAL_DATA_DIR set to "
                            f"{state_storage.fallback_root()} so retained material "
                            "lands in a writable directory."
                        ),
                    }],
                },
            },
        }],
    }


def _payload_unresolved(payload: dict, limit: int = 2) -> list[str]:
    notes: list[str] = []
    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    modalities = coverage.get("modalities") if isinstance(coverage.get("modalities"), dict) else {}
    for item in modalities.values():
        if not isinstance(item, dict):
            continue
        for note in item.get("unresolved") or []:
            text = str(note).strip()
            if text and text not in notes:
                notes.append(text)
    # Cosmetic exclusions ("3 decorative images were skipped") are not blockers;
    # a real gap must not be pushed out of the visible line by one of them.
    substantive = [note for note in notes if "excluded" not in note.lower()]
    cosmetic = [note for note in notes if "excluded" in note.lower()]
    return (substantive + cosmetic)[:limit]


def _payload_needs_user_action(payload: dict) -> dict | None:
    def from_details(details) -> dict | None:
        action = details.get("needs_user_action") if isinstance(details, dict) else None
        return action if isinstance(action, dict) else None

    if direct := from_details(payload):
        return direct
    for error in payload.get("errors") or []:
        if isinstance(error, dict):
            action = from_details(error.get("details"))
            if action:
                return action
    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    modalities = coverage.get("modalities") if isinstance(coverage.get("modalities"), dict) else {}
    for item in modalities.values():
        if isinstance(item, dict):
            action = from_details(item.get("details"))
            if action:
                return action
    return None


def _action_text(action: dict) -> str:
    parts: list[str] = []
    if action.get("requires_human"):
        parts.append("Ask the user to do this")
    question = str(action.get("question") or "").strip()
    if question:
        parts.append(question)
    options = [item for item in (action.get("options") or []) if isinstance(item, dict)]
    for option in options[:2]:
        kind = str(option.get("kind") or option.get("action") or "").strip()
        # A human action carries prose; an executable shortcut would be a command.
        effect = str(
            option.get("instruction") or option.get("effect") or option.get("message") or ""
        ).strip()
        command = str(option.get("command") or "").strip()
        label = ": ".join(part for part in (kind, effect) if part)
        if command:
            label = f"{label} -> {command}" if label else command
        if label:
            parts.append(label)
    kinds = {
        str(option.get("kind") or option.get("action") or "").strip()
        for option in options
        if isinstance(option, dict)
    }
    action_id = str(action.get("action_id") or "").strip()
    if "in_chat_sign_in" in kinds:
        if action_id:
            parts.append(
                f"Only after the user chooses a window, call envoy_auth {{action:'open', action_id:'{action_id}'}} to open "
                "the site's browser window."
            )
            parts.append(
                f"After sign-in, call envoy_auth {{action:'status', action_id:'{action_id}'}}. "
                "Continue reading once the status is verified."
            )
        else:
            parts.append("Only after the user chooses sign-in, call envoy_auth with action 'open' and the source URL.")
    return " ".join(parts)


def _video_details(payload: dict) -> dict:
    video = ((payload.get("coverage") or {}).get("modalities") or {}).get("video") or {}
    return video.get("details") or {}


def _payload_visual_requirement(payload: dict) -> dict | None:
    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    modalities = coverage.get("modalities") if isinstance(coverage.get("modalities"), dict) else {}
    for item in modalities.values():
        if not isinstance(item, dict):
            continue
        details = item.get("details")
        requirement = details.get("visual_requirement") if isinstance(details, dict) else None
        if isinstance(requirement, dict):
            return requirement
    return None


def _payload_outbound_links(payload: dict) -> dict | None:
    """The link evidence a read attached, or None when it attached none."""

    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    modalities = coverage.get("modalities") if isinstance(coverage.get("modalities"), dict) else {}
    item = modalities.get("links")
    details = item.get("details") if isinstance(item, dict) else None
    return details if isinstance(details, dict) else None


def _outbound_links_text(details: dict) -> str:
    supported = [str(url) for url in details.get("supported") or []]
    unknown = [str(url) for url in details.get("unknown") or []]
    gaps = [str(url) for url in details.get("unsupported") or []]
    parts: list[str] = []
    if supported:
        parts.append(
            f"this material points at {', '.join(supported[:3])}; the text above is "
            "the wrapper, not the whole of it — read that URL next"
        )
    if unknown:
        parts.append(f"unclassified link(s), try envoy_read: {', '.join(unknown[:3])}")
    if gaps:
        parts.append(f"login-walled or unsupported link(s): {', '.join(gaps[:3])}")
    return "; ".join(parts)


def _visual_requirement_text(requirement: dict) -> str:
    block = json.dumps(requirement, ensure_ascii=False, separators=(", ", ": "))
    return (
        f" Frames require {block}; this read omitted that declaration, so no video frames "
        "were delivered. Re-read with those fields rather than opening the page in "
        "a separate browser view."
    )


def _evidence_text(payload: dict, request) -> str:
    include_visual = bool(getattr(getattr(request, "scope", None), "include_visual", False))
    resources = payload.get("resources") if isinstance(payload.get("resources"), list) else []
    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    modalities = coverage.get("modalities") if isinstance(coverage.get("modalities"), dict) else {}
    requirement = _payload_visual_requirement(payload)
    if requirement:
        return _visual_requirement_text(requirement)
    # A text article read with include_visual needs no frame warning; only a source
    # that claimed a visual modality and delivered nothing does.
    visual_source = any(
        name in modalities for name in ("video", "image", "visual")
    )
    if include_visual and visual_source and not resources:
        return (
            " No frames or images were delivered; do not describe on-screen visuals "
            "or shot rhythm as if they were observed."
        )
    if include_visual and "video" in modalities:
        resource_ids = {resource.get("resource_id") for resource in resources}
        if not any(
            block.get("kind") == "video_frame"
            and (block.get("content") or {}).get("resource_id") in resource_ids
            for block in (payload.get("blocks") or [])
        ):
            return (
                " No video frames were delivered. Page images do not establish "
                "what appeared in the video."
            )
    return ""


def _tool_content_text(payload: dict, modern: bool, request=None) -> str:
    if payload.get("tool") == "envoy":
        return "Envoy doctor ready."
    if payload.get("tool") == "envoy_discover":
        if payload.get("result") == "blocked":
            error = payload["error"]
            return f"Discovery blocked during {error['stage']} ({error['code']}). {error['message']}"
        candidates = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
        return (
            f"Envoy discovered {len(candidates)} candidate(s); "
            f"has_more={payload.get('has_more', 'unknown')}. "
            "Titles and metadata are selection hints only."
        )
    if payload.get("tool") == "envoy_collection_checkpoint":
        return (
            f"Envoy collection checkpoint {payload.get('action', 'updated')}; "
            f"manifest_revision={payload.get('manifest_revision', 'unknown')}."
        )
    # Legacy hosts (no modern `_meta` negotiation) read `content` as text and
    # may never forward `structuredContent`. Handing them a JSON dump made a
    # 9,600-character article a 39,000-character escaped wall that the host
    # cuts mid-record with no readable continuation. Both protocol generations
    # get the same rendered evidence; `modern` stays in the signature because
    # the callers and tests pin the pair of fields, not because rendering
    # depends on it.
    tool = str(payload.get("tool") or "envoy_read")
    if tool == "envoy_discover":
        return _discover_content_text(payload)
    if tool == "envoy_collection_checkpoint":
        return _collection_content_text(payload)
    if tool == "envoy_task":
        return _task_content_text(payload)
    if tool == "envoy_auth":
        return _auth_content_text(payload)
    # A verification verdict is not a read: rendering it as one prints an empty
    # material with an expand hint, and the verdict itself never reaches the
    # caller. The payload has no tool key of its own, so the protocol tag is
    # what identifies it.
    if _is_evidence_check(payload):
        return _evidence_check_text(payload, request)
    return _material_content_text(payload, tool, request)


def _content_char_budget(request) -> int:
    """Return the character budget this tool call's own content may use.

    Modern hosts may drop ``structuredContent`` entirely, so the ``content``
    text has to carry the evidence. The budget keeps that text from growing
    past what the caller asked for.
    """
    for attr in ("max_chars", "max_response_chars"):
        value = getattr(request, attr, None)
        if isinstance(value, int) and value > 0:
            return max(1_200, min(value, 12_000))
    return 12_000


def _block_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, dict):
        return str(content.get("text") or "")
    return ""


def _locator_note(block: dict, base_url: str = "") -> str:
    locator = block.get("locator")
    if not isinstance(locator, dict):
        return ""
    start = locator.get("start_seconds")
    end = locator.get("end_seconds")
    if start is not None and end is not None:
        return f" t={float(start):.1f}-{float(end):.1f}s"
    page = locator.get("page_number")
    if page is not None:
        return f" p.{page}"
    url = str(locator.get("source_url") or "")
    block_id = str(locator.get("block_id") or "")
    if not url:
        return ""
    # A document's blocks all sit in one page. Repeating that page's URL on
    # every block line costs about 120 characters each -- 8,500 of a 21,000
    # character receipt for a 70-block article -- without adding provenance,
    # because the page is declared once above the blocks and the fragment names
    # the block inside it.
    if base_url and url.split("#", 1)[0] == base_url:
        return f" #{block_id}" if block_id else ""
    return f" {url[:70]}#{block_id}" if block_id else f" {url[:70]}"


def _shared_source_url(blocks: list) -> str:
    """Return the one page URL every located block belongs to, or "".

    Only a URL shared by all blocks is factored out; a collection whose blocks
    come from several pages keeps a full locator per block.
    """
    bases = set()
    for block in blocks:
        locator = block.get("locator")
        url = str(locator.get("source_url") or "") if isinstance(locator, dict) else ""
        if not url:
            return ""
        bases.add(url.split("#", 1)[0])
        if len(bases) > 1:
            return ""
    return bases.pop() if bases else ""


def _block_line(index: int, total: int, block: dict, base_url: str = "") -> str:
    block_id = str(block.get("id") or "")
    kind = str(block.get("kind") or "block")
    return f"[{index}/{total}] {block_id} · {kind}{_locator_note(block, base_url)}"


# A body can arrive as one enormous line (minified JSON, a single-line CSV).
# Wrapping it keeps the beginning inside the budget instead of spending the
# whole allowance on a header it cannot show.
_FIT_LINE_WIDTH = 240
# Room the rendered lines need on top of the block text itself. Every block
# costs one `[12/40] blk-0012 · paragraph <locator>` line, and the head plus the
# continuation or full-delivery note cost a fixed few hundred more; both are
# charged to the same character budget as the prose.
_MATERIAL_BLOCK_LINE_ROOM = 160
_MATERIAL_CHROME_ROOM = 2_000
# The largest reader delivery this renderer will insist on printing in full.
# A reader ships at most `max_response_chars` (12,000 by default), so a payload
# inside this ceiling can always be rendered whole; a payload past it is
# already an explicit request for less text, and is cut with a real
# continuation instead of being dumped.
_MATERIAL_FULL_RENDER_MAX = 24_000
# Room kept for the closing notice, so the caller learns what was cut instead
# of receiving a response that just stops.
_FIT_NOTICE_ROOM = 400


def _wrap_line(line: str) -> list[str]:
    if len(line) <= _FIT_LINE_WIDTH:
        return [line]
    return [
        line[start:start + _FIT_LINE_WIDTH]
        for start in range(0, len(line), _FIT_LINE_WIDTH)
    ]


def _fit_content(lines: list, budget: int, *, continuation=None) -> list[str]:
    """Return the lines that fit ``budget``, saying honestly what was cut.

    ``lines`` entries are either text, or ``(text, weight)`` where ``weight`` is
    how many characters of the delivered body that line carries. ``continuation``
    receives the number of body characters already shown and returns the next
    step, which is emitted inside the closing notice: a response long enough to
    be truncated must still tell the caller how to read the rest.
    """
    budget = max(int(budget), 0)
    notice_room = min(_FIT_NOTICE_ROOM, max(budget // 4, 120))
    limit = max(budget - notice_room, 1)
    total = 0
    body_total = 0
    for entry in lines:
        text, weight = entry if isinstance(entry, tuple) else (str(entry), 0)
        total += len(text) + 1
        body_total += weight
    out: list[str] = []
    used = 0
    shown = 0
    body_shown = 0
    for entry in lines:
        text, weight = entry if isinstance(entry, tuple) else (str(entry), 0)
        segments = _wrap_line(str(text))
        for segment in segments:
            size = len(segment) + 1
            if used + size > limit:
                matter = (
                    f"showing {body_shown} of {body_total} characters of this material"
                    if body_total
                    else f"showing {shown} of {total} characters"
                )
                notice = f"… output truncated: {matter}"
                if callable(continuation):
                    hint = str(continuation(body_shown)).strip()
                    if hint:
                        notice += f". {hint}"
                out.append(notice)
                return out
            out.append(segment)
            used += size
            shown += size
            body_shown += weight if len(segment) == len(text) else len(segment)
    return out


def _material_header(payload: dict, tool: str) -> str:
    result = str(payload.get("result") or "unknown")
    parts = [f"Envoy {tool.removeprefix('envoy_')} {result}"]
    if payload.get("material_id"):
        parts.append(f"material_id={payload['material_id']}")
    revision = str(payload.get("source_revision") or "")
    if revision:
        # Replay is addressed by the full revision: a shortened value cannot be
        # copied back into the request, so that step shows all of it.
        shown = revision if tool == "envoy_replay" else revision[:12]
        parts.append(f"source_revision={shown}")
    if payload.get("session_id"):
        parts.append(f"session_id={payload['session_id']}")
    return " · ".join(parts)


def _is_page_picture(resource: dict) -> bool:
    """True for the picture of the page itself: evidence, not delivered material.

    A read that ends in a sign-in wall can now carry one of these. It must not
    make the failure look like a successful visual read: there is no material to
    observe, no `material_id` to observe it against, and the caller still has to
    read the link again once the human has signed in.
    """

    transform = resource.get("transform")
    return isinstance(transform, dict) and transform.get("derived") == "page_screenshot"


def _needs_lines(
    needs: list[dict],
    resources: list[dict],
    material_id: str,
    session_id: str,
) -> list[str]:
    action_types = {str(item.get("type")) for item in needs if item.get("type")}
    lines = [""]
    if "inspect_video" in action_types:
        lines.append(
            "inspect the delivered video with native video input; this is a handoff, "
            "not a terminal state"
        )
    # Frames, image resources and envoy_observe apply only to a visual read. A login
    # wall is a text read with a human step; pointing the caller at resources it
    # never got sends it looking for files that do not exist.
    visual = bool(
        [item for item in resources if not _is_page_picture(item)]
    ) or bool(action_types & {"inspect_visual", "inspect_video"})
    if visual and "inspect_visual" in action_types:
        lines.append(
            "inspect each listed resource before its lease expires; this is a handoff, "
            "not a terminal state"
        )
    if visual:
        lines.append(
            "call envoy_observe once per inspected resource with its matching material_id, "
            "resource_id, source_block_id and original session_id"
        )
    resource_ids: list[str] = []
    source_block_ids: list[str] = []
    for need in needs[:6]:
        kind = str(need.get("type") or "host_action")
        purpose = str(need.get("purpose") or "")
        reason = str(need.get("reason") or "")
        lines.append(f"- need {kind}" + (f" · {purpose}" if purpose else ""))
        if reason:
            lines.append(f"  why: {reason}")
        for resource_id in need.get("resource_ids") or []:
            if str(resource_id) not in resource_ids:
                resource_ids.append(str(resource_id))
        for block_id in need.get("source_block_ids") or []:
            if str(block_id) not in source_block_ids:
                source_block_ids.append(str(block_id))
    for resource in resources[:8]:
        note = f"- resource {resource.get('resource_id')} · {resource.get('mime_type')}"
        if resource.get("expires_at"):
            note += f" · expires {resource.get('expires_at')}"
        delivery = resource.get("delivery")
        path = str(delivery.get("path") or "") if isinstance(delivery, dict) else ""
        if path:
            note += f" · path {path}"
        elif "inspect_video" in action_types and isinstance(delivery, dict) and delivery.get("uri"):
            note += f" · URI {delivery['uri']}"
        lines.append(note)
    if not resources:
        for resource_id in resource_ids[:8]:
            lines.append(f"- resource {resource_id}")
    if resource_ids:
        lines.append("")
        for index, resource_id in enumerate(resource_ids[:8]):
            block_id = source_block_ids[index] if index < len(source_block_ids) else ""
            lines.append(
                f'envoy_observe material_id={material_id} resource_id={resource_id} '
                f'source_block_id={block_id} session_id={session_id} '
                'observation="<what you saw>"'
            )
    if "inspect_video" not in action_types and any(
        isinstance(resource.get("delivery"), dict) and resource["delivery"].get("path")
        for resource in resources
    ):
        lines.append(
            "each path above is an absolute file on this machine: open it with an image or "
            "file tool to view the original frame, and quote the locator when you cite it"
        )
    if not visual:
        lines.append(
            "this read delivered no material: complete the step above for this source, "
            "then call envoy_read again for the same URL"
        )
        return lines
    lines.append(
        "source URL may be omitted when the material is retained because Envoy derives "
        "and verifies it from the delivered resource"
    )
    lines.append(
        "then answer from those observations; do not repeat envoy_read merely to clear "
        "the original needs_host status"
    )
    if "inspect_video" in action_types:
        lines.append("report the time ranges actually inspected and any gaps")
    else:
        lines.append("report uninspected frames and do not imply full-video coverage")
    return lines


# A refusal describes this reader, not the source. Without it the caller tells
# the user "unreadable page" for a page it could have fetched itself, so this
# line is part of the receipt, not advice in a skill file.
_READER_REFUSAL_FALLBACK = (
    "this is this reader's failure, not the source's: the same page or file may be "
    "perfectly readable — take it with your own plain fetch and answer from the body, "
    "text, or page tree you get, instead of reporting it unavailable"
)


def _blocked_lines(payload: dict, errors: list[dict], material_id: str, budget: int) -> list[str]:
    lines: list[str] = []
    for error in errors[:2]:
        lines.append(f"error {error.get('code')}: {error.get('message')}")
        details = error.get("details")
        if isinstance(details, dict):
            ranges = details.get("delivered_ranges")
            if isinstance(ranges, list) and ranges:
                rendered = ", ".join(f"{item[0]}-{item[1]}" for item in ranges[:8] if len(item) == 2)
                lines.append(f"delivered ranges: {rendered}")
            if details.get("text_length"):
                lines.append(f"material length: {details['text_length']} chars")
    expired = any(
        str(error.get("code")) == "expired_resource" for error in errors[:2]
    )
    if expired:
        # The material this call names is gone. Naming idempotency keys or
        # operation ids here would be advice the caller cannot follow: only a
        # fresh read of the source brings the evidence back.
        lines.append("")
        lines.append(
            "next: envoy_read with refresh=true for the same source URL; the "
            "material named above expired or was evicted, so envoy_expand and "
            "envoy_replay cannot read it"
        )
        action = _payload_needs_user_action(payload)
        if action:
            lines.append(f"Requires user action: {_action_text(action)}")
        for note in _payload_unresolved(payload)[:4]:
            lines.append(f"unresolved: {note}")
        return lines
    failure = payload.get("diagnosis")
    if isinstance(failure, dict) and failure.get("summary"):
        lines.append(f"why: {failure['summary']}")
        if failure.get("next_step"):
            lines.append(f"next: {failure['next_step']}")
    action = _payload_needs_user_action(payload)
    if action:
        lines.append(f"Requires user action: {_action_text(action)}")
    for note in _payload_unresolved(payload)[:4]:
        lines.append(f"unresolved: {note}")
    if material_id:
        offset = "<chars already delivered>"
        next_offset = None
        reason = ""
        for error in errors[:1]:
            details = error.get("details")
            if isinstance(details, dict):
                delivered = details.get("delivered_ranges")
                if isinstance(delivered, list) and delivered:
                    last = delivered[-1]
                    if isinstance(last, list) and len(last) == 2:
                        offset = str(last[1])
                if details.get("next_offset") is not None:
                    next_offset = str(details["next_offset"])
                reason = str(details.get("reason") or "")
        lines.append("")
        if reason == "material_fully_delivered":
            lines.append(
                "this material is fully delivered; no offset adds new text — answer "
                "from the blocks above, or envoy_read with refresh=true for a new revision"
            )
            return lines
        if next_offset is not None:
            offset = next_offset
        lines.append(
            f"next: envoy_expand material_id={material_id} offset={offset} "
            f"max_chars={budget}"
        )
        if reason == "range_already_delivered":
            lines.append(
                "that offset is the next range not yet delivered; the range this call "
                "asked for was already returned earlier"
            )
        else:
            lines.append(
                "re-reading the URL is blocked; call envoy_replay with this material_id "
                "in a new session, or envoy_expand for more of the retained material"
            )
    return lines


def _empty_lines(payload: dict) -> list[str]:
    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    modalities = coverage.get("modalities") if isinstance(coverage.get("modalities"), dict) else {}
    text = modalities.get("text") if isinstance(modalities.get("text"), dict) else {}
    details = text.get("details") if isinstance(text.get("details"), dict) else {}
    if "matches_found" in details:
        found = int(details.get("matches_found") or 0)
        if not found:
            lines = ["0 hits: none of the query terms occur in this material"]
            terms = details.get("query_terms")
            if isinstance(terms, list) and terms:
                lines.append("query terms: " + ", ".join(str(term) for term in terms))
            lines.append(
                "next: envoy_search with different terms, or envoy_expand for a raw range"
            )
            return lines
        lines = [
            f"0 new hits; {found} lexical match(es) in this material, "
            f"{details.get('already_returned_matches', 0)} already delivered earlier",
        ]
        terms = details.get("query_terms")
        if isinstance(terms, list) and terms:
            lines.append("query terms: " + ", ".join(str(term) for term in terms))
        # Re-searching cannot produce what was already handed over: the passages
        # exist in an earlier response, and a search response never re-delivers
        # them. Say where to look instead of recommending another search.
        next_offset = details.get("next_offset")
        if next_offset is None:
            next_offset = text.get("next_offset")
        if next_offset is None:
            next_offset = coverage.get("next_offset")
        if next_offset is not None:
            lines.append(
                f"next: read the matching passages from the earlier response; "
                f"envoy_expand offset={next_offset} returns the raw text from there"
            )
        else:
            lines.append(
                "next: read the matching passages from the earlier response; it "
                "reports the coverage.next_offset to pass to envoy_expand for raw text"
            )
        return lines
    return ["no content returned for this request"]


def _material_retained(payload: dict) -> bool:
    """Whether the material this payload names is still on disk and unexpired.

    A ``next: envoy_expand`` line must be true when it is printed: telling a
    caller to expand a material that is already gone costs it a round trip that
    can only fail.
    """
    material_id = str(payload.get("material_id") or "").strip()
    revision = str(payload.get("source_revision") or "").strip()
    if not material_id or not revision:
        return False
    if not payload.get("served_from_retained_material"):
        # This payload was produced by the call that is describing it, so the reader
        # wrote the material moments ago. Only a cache serve can name a dead one.
        return True
    session_id = payload.get("session_id")
    try:
        from .reader import material_is_retained
    except Exception:  # pragma: no cover - import cycle or partial install
        return True
    try:
        return bool(
            material_is_retained(
                material_id,
                revision,
                str(session_id) if session_id else None,
            )
        )
    except Exception:  # pragma: no cover - unknown state is not a lie worth making
        return True


def _is_evidence_check(payload: dict) -> bool:
    """Whether this payload is an envoy_verify verdict rather than a read."""
    return (
        str(payload.get("protocol_version") or "") == "envoy.evidence/1"
        and "resolution" in payload
    )


def _evidence_check_text(payload: dict, request=None) -> str:
    """Render a verification verdict, and nothing that looks like a read.

    Envoy checks whether the quoted words occur in the retained material and
    reports where. Whether the quotation supports the claim is the host's
    judgement, so the text says that outright instead of implying support. The
    next step depends on which side of the check failed: an unmatched quote
    needs the words as the material prints them, not another expand of a
    material that does not contain them.
    """
    budget = _content_char_budget(request)
    resolution = str(payload.get("resolution") or "unknown")
    parts = [f"Envoy verify {resolution}"]
    if payload.get("evidence_id"):
        parts.append(f"evidence_id={payload['evidence_id']}")
    if payload.get("quote_match"):
        parts.append(f"quote_match={payload['quote_match']}")
    parts.append("semantic_support=not_evaluated")
    lines = [" · ".join(parts)]
    reason = str(payload.get("reason") or "")
    if reason:
        lines.append(f"why: {reason}")
    locator = payload.get("locator") if isinstance(payload.get("locator"), dict) else {}
    if locator:
        where = ", ".join(str(value) for value in locator.values() if value not in (None, ""))
        if where:
            lines.append(f"locator: {where}")
    block_id = str(payload.get("block_id") or "")
    if block_id:
        lines.append(f"block: {block_id}")
    quote_match = str(payload.get("quote_match") or "")
    if resolution == "matched":
        lines.append(
            "the quoted words occur in this material and the locator above says "
            "where; whether they support the claim is your judgement, not Envoy's"
        )
        if quote_match and quote_match != "exact":
            lines.append(
                "quote_match is not exact: the words matched after normalisation, "
                "so quote the material's spelling if the difference matters"
            )
        lines.append(
            "next: cite the source URL together with the quoted words; the material "
            "lease expires, so keep the quotation itself"
        )
    else:
        lines.append(
            f"the quote could not be checked here ({reason or 'unknown'}); Envoy did "
            "not judge whether the claim is supported"
        )
    # The reader already decided what the caller can do; printing its answer keeps
    # the receipt and the structured next_action from drifting apart.
    next_action = payload.get("next_action")
    if isinstance(next_action, str) and next_action.strip():
        lines.append(f"next: {next_action.strip()}")
    return "\n".join(_fit_content(lines, budget))


def _delivery_reported(payload: dict) -> bool:
    """Whether this payload carried the reader's own coverage record.

    Without one, a response cannot say it delivered "the rest": it only knows
    what it printed. The distinction keeps the closing notice from asserting a
    completeness the payload never reported.
    """
    coverage = payload.get("coverage")
    if isinstance(coverage, dict) and coverage:
        return True
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    local = usage.get("local") if isinstance(usage.get("local"), dict) else {}
    return bool(local.get("returned_ranges"))


def _next_offset(payload: dict) -> str | None:
    """Absolute character offset that continues this material, or None.

    The reader records where its delivered window ended. That number is an
    offset into the material; a count of characters this response happened to
    print is not, and echoing it sends the caller back over text it has already
    read. A printed length is only a last resort, taken from the delivered
    ranges the reader reported.
    """
    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    modalities = coverage.get("modalities") if isinstance(coverage.get("modalities"), dict) else {}
    text = modalities.get("text") if isinstance(modalities.get("text"), dict) else {}
    text_details = text.get("details") if isinstance(text.get("details"), dict) else {}
    payload_details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
    for holder in (coverage, text, text_details, payload_details):
        value = holder.get("next_offset")
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return str(value)
    ranges = text_details.get("delivered_ranges")
    if not isinstance(ranges, list):
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        local = usage.get("local") if isinstance(usage.get("local"), dict) else {}
        ranges = local.get("returned_ranges")
    if isinstance(ranges, list):
        ends = [
            pair[1]
            for pair in ranges
            if isinstance(pair, list)
            and len(pair) == 2
            and isinstance(pair[1], int)
            and not isinstance(pair[1], bool)
        ]
        if ends:
            return str(max(ends))
    return None


def _material_content_text(payload: dict, tool: str, request=None) -> str:
    result = str(payload.get("result") or "unknown")
    blocks = [block for block in payload.get("blocks") or [] if isinstance(block, dict)]
    resources = [item for item in payload.get("resources") or [] if isinstance(item, dict)]
    needs = [item for item in payload.get("needs") or [] if isinstance(item, dict)]
    errors = [item for item in payload.get("errors") or [] if isinstance(item, dict)]
    material_id = str(payload.get("material_id") or "")
    session_id = str(payload.get("session_id") or "")
    budget = _content_char_budget(request)

    head = _material_header(payload, tool)
    if not needs and result != "blocked":
        text_chars = sum(len(_block_text(block)) for block in blocks)
        # This block text is exactly what the coverage record calls delivered.
        # Cutting it here makes the answer shorter than its own receipt, and
        # envoy_expand then refuses the missing tail as already delivered, so a
        # document the reader shipped in full can never be read in full. The
        # per-block lines, locators and closing notes are charged to this same
        # budget, so fit the shipped text plus what those lines cost. Measured:
        # a 9,631-character article arrived 1,631 characters short of its own
        # coverage record and the tail could not be fetched again.
        if text_chars <= _MATERIAL_FULL_RENDER_MAX:
            budget = max(
                budget,
                text_chars + _MATERIAL_CHROME_ROOM + len(blocks) * _MATERIAL_BLOCK_LINE_ROOM,
            )
        head += f" · {len(blocks)} blocks / {text_chars} chars"
        if resources:
            head += f" / {len(resources)} resources"
    lines = [head]
    handoff = False
    if tool == "envoy_read" and result in {"partial", "blocked"}:
        action = _payload_needs_user_action(payload) or {}
        if (diagnosis.requires_handoff(payload)
                or any(isinstance(o, dict) and o.get("kind") == "in_chat_sign_in"
                       for o in action.get("options") or [])):
            handoff = True
            token = action.get("action_id")
            reference = f"action_id={token}" if token else "original URL"
            lines.append(
                f"Pause this source ({reference}). If the requested material is missing, ask now: "
                "browser sign-in or verification, or use only visible material?"
            )
            lines.append(
                "Open only by consent. Once verified, resume the original URL, scope and question. "
                "On cancel, refusal or timeout keep partial evidence and do not reopen."
            )
    video = _video_details(payload)
    if video.get("download_checkpoints"):
        lines.append(
            "Partial download saved. Retry the same source and media request before expiry "
            "if needed. The server may restart the transfer."
        )
    next_scope = video.get("next_scope")
    if not next_scope and errors:
        next_scope = (errors[0].get("details") or {}).get("next_scope")
    if next_scope:
        lines.append(
            "If more audio is needed, continue envoy_read on the same source with "
            f"start_seconds={next_scope['start_seconds']} end_seconds={next_scope['end_seconds']}. "
            "Expand any truncated transcript separately."
        )

    if needs:
        lines.extend(_needs_lines(needs, resources, material_id, session_id))
        # A handoff that also failed to read anything is still a failure with a
        # cause, and the cause decides whether re-reading can help. The need
        # above names the step; this names what kind of refusal produced it.
        failure = payload.get("diagnosis")
        if (
            result == "blocked"
            and isinstance(failure, dict)
            and failure.get("next_step")
        ):
            lines.append(f"next: {failure['next_step']}")
        # The handoff branch returns before the refusal body is rendered, and
        # this is the branch an empty platform shell takes: the picture has to
        # be attached here or the one piece of evidence never reaches the host.
        need_picture = _page_screenshot_markdown(payload)
        if need_picture:
            lines.append(need_picture)
        return "\n".join(_fit_content(lines, budget))

    if result == "blocked":
        # A refusal can still arrive with material the reader did manage to
        # capture: an image note whose caption is behind a sign-in wall hands
        # over the images, and dropping them here leaves the host with the
        # failure notice only. Show what arrived, then why the rest did not.
        readable = [
            (index, block)
            for index, block in enumerate(blocks, 1)
            if _block_text(block) or block.get("kind") == "image"
        ]
        shared_url = _shared_source_url(blocks)
        for index, block in readable:
            lines.append("")
            lines.append(_block_line(index, len(blocks), block, shared_url))
            text = _block_text(block)
            if text:
                lines.append((text, len(text)))
        lines.extend(_blocked_lines(payload, errors, material_id, budget))
        if resources and not _payload_needs_user_action(payload):
            ids = ", ".join(str(item.get("resource_id")) for item in resources[:8])
            lines.append(f"resources: {ids}")
        # Independent of the action line above: the picture is what the human
        # looks at while deciding whether to sign in, so it is shown even when
        # the same payload asks for that sign-in.
        refusal_picture = _page_screenshot_markdown(payload)
        if refusal_picture:
            lines.append(refusal_picture)
        if tool == "envoy_read" and not handoff:
            lines.append(_READER_REFUSAL_FALLBACK)
        return "\n".join(_fit_content(lines, budget))

    if result == "empty":
        lines.extend(_empty_lines(payload))
        if tool == "envoy_read":
            lines.append(_READER_REFUSAL_FALLBACK)

    shared_url = _shared_source_url(blocks)
    if shared_url:
        lines.append("")
        lines.append(f"source: {shared_url}")
    for index, block in enumerate(blocks, 1):
        lines.append("")
        lines.append(_block_line(index, len(blocks), block, shared_url))
        text = _block_text(block)
        lines.append((text, len(text)) if text else "(no text)")

    tail: list[str] = []
    for note in _payload_unresolved(payload)[:4]:
        tail.append(f"Unresolved: {note}")
    outbound = _payload_outbound_links(payload)
    outbound_text = _outbound_links_text(outbound) if outbound else ""
    if outbound_text:
        tail.append(outbound_text)
    visual_note = _evidence_text(payload, request).strip()
    if visual_note:
        tail.append(visual_note)
    if payload.get("served_from_retained_material"):
        tail.append("served from retained material; source not re-fetched")
    action = _payload_needs_user_action(payload)
    if action:
        tail.append(f"Requires user action: {_action_text(action)}")
    if resources:
        ids = ", ".join(str(item.get("resource_id")) for item in resources[:8])
        tail.append(f"resources: {ids}")
    picture = _page_screenshot_markdown(payload)
    if picture:
        tail.append(picture)
    retained = _material_retained(payload) if material_id else False
    next_offset = _next_offset(payload) if material_id else None
    if material_id:
        if retained and next_offset is not None:
            tail.append(
                f"next: envoy_expand material_id={material_id} offset={next_offset} "
                f"max_chars={budget} (or envoy_search material_id=… query=…); "
                "do not re-read the URL"
            )
            tail.append(
                "citations that must outlive the lease: keep the quoted words and "
                "the source URL, because material_id expires and envoy_verify will "
                "then answer material_expired rather than resolve it"
            )
        elif retained and _delivery_reported(payload):
            tail.append(
                "this response delivered the rest of the material; no offset adds new "
                "text — answer from the blocks above, or envoy_read with refresh=true "
                "for a new revision"
            )
            tail.append(
                "citations that must outlive the lease: keep the quoted words and "
                "the source URL, because material_id expires and envoy_verify will "
                "then answer material_expired rather than resolve it"
            )
        elif retained:
            # No coverage record travelled with this payload, so there is no
            # number to print. An offset invented from the printed length sends
            # the caller back over text it has already read; expand reports its
            # own next_offset when it is asked.
            tail.append(
                f"next: envoy_expand material_id={material_id} max_chars={budget} "
                "(it reports the offset it delivered from) or envoy_search "
                "material_id=… query=…; do not re-read the URL"
            )
            tail.append(
                "citations that must outlive the lease: keep the quoted words and "
                "the source URL, because material_id expires and envoy_verify will "
                "then answer material_expired rather than resolve it"
            )
        else:
            tail.append(
                "next: envoy_read with refresh=true for the same URL; this result "
                "was not retained, so envoy_expand has no material to read"
            )
    if tail:
        lines.append("")
        lines.extend(tail)

    def continuation(shown: int) -> str:
        if not material_id:
            return ""
        if retained and next_offset is not None:
            return (
                f"next: envoy_expand material_id={material_id} offset={next_offset} "
                f"max_chars={budget} to read the rest"
            )
        if retained:
            # The cut happened here, not in the reader: the payload reports full
            # delivery, so `_next_offset` is null and an expand without an offset
            # would be told the material was already delivered. The printed
            # block characters are the material offset to resume from.
            return (
                f"next: envoy_expand material_id={material_id} offset={shown} "
                f"max_chars={budget} to continue"
            )
        return "next: envoy_read with refresh=true for the same URL to read it again"

    return "\n".join(_fit_content(lines, budget, continuation=continuation))


def _discover_content_text(payload: dict) -> str:
    candidates = [item for item in payload.get("candidates") or [] if isinstance(item, dict)]
    lines = [
        f"Envoy discover: {len(candidates)} candidate(s); has_more={payload.get('has_more', 'unknown')}",
        "Titles and metadata are selection hints only; read a URL for evidence.",
    ]
    for item in candidates[:20]:
        title = item.get("title") or "(untitled)"
        url = item.get("url") or item.get("source_url") or ""
        lines.append(f"- {title} — {url}")
    return "\n".join(lines)


def _collection_content_text(payload: dict) -> str:
    runs = [item for item in payload.get("runs") or [] if isinstance(item, dict)]
    action = str(payload.get("action") or "updated")
    lines = [f"Envoy collection checkpoint {action} · {len(runs)} run(s)"]
    for run in runs[:20]:
        parts = [
            str(run.get("collection_id") or "?"),
            str(run.get("platform") or "?"),
            f"{run.get('completed', 0)}/{run.get('selected', 0)} done",
        ]
        if run.get("needs_login"):
            parts.append("needs login")
        if run.get("failed"):
            parts.append(f"{run.get('failed')} failed")
        lines.append("- " + " · ".join(parts))
    return "\n".join(lines)


def _auth_content_text(payload: dict) -> str:
    """Render one sign-in step so the host sees the picture, not an empty read.

    A sign-in payload is not a read: it has no blocks, so the material renderer
    printed "0 blocks / 0 chars" and dropped the screenshot path, the phase and
    the instruction — everything the caller needs to act. This renderer carries
    those three, plus the QR picture as markdown so a text-only host shows it.
    """

    action = str(payload.get("action") or "auth")
    result = str(payload.get("result") or "waiting")
    phase = str(payload.get("phase") or "")
    status = str(payload.get("status") or "")
    action_id = str(payload.get("action_id") or "")
    parts = [f"Envoy auth {action}", result]
    if status:
        parts.append(status)
    if phase:
        parts.append(phase)
    lines = [" · ".join(parts)]
    if action_id:
        lines.append(f"action_id: {action_id}")
    source_url = str(payload.get("source_url") or "")
    if source_url:
        lines.append(f"source: {source_url}")
    instruction = str(payload.get("instruction") or "")
    if instruction:
        lines.append(instruction)
    picture = str(payload.get("picture_markdown") or "")
    screen_path = str(payload.get("screen_path") or "")
    if not picture and screen_path:
        picture = _picture_markdown(screen_path)
    if picture:
        lines.append(picture)
        lines.append(f"screen_path: {screen_path}")
    return "\n".join(lines)


def _task_content_text(payload: dict) -> str:
    """Report progress and hand back the request that continues the task."""
    if payload.get("result") == "blocked" and isinstance(payload.get("error"), dict):
        error = payload["error"]
        return (
            f"Envoy task blocked: {error.get('code', 'task_error')}; "
            f"{error.get('message', '')}".rstrip()
        )
    tasks = payload.get("tasks")
    if isinstance(tasks, list):
        lines = [f"Envoy tasks: {len(tasks)}"]
        for item in tasks[:20]:
            if not isinstance(item, dict):
                continue
            lines.append(
                "- "
                + " · ".join([
                    str(item.get("task_id") or "?"),
                    str(item.get("state") or "?"),
                    f"{item.get('delivered_chars', 0)} chars delivered",
                ])
            )
        return "\n".join(lines)
    request = payload.get("request")
    if isinstance(request, dict):
        lines = [
            f"Envoy task {payload.get('task_id')} ready · "
            f"{payload.get('delivered_chars', 0)} chars delivered · "
            f"{payload.get('remaining_chars', 0)} remaining",
            "Send this request unchanged to continue:",
            json.dumps(request, ensure_ascii=False, separators=(",", ":")),
        ]
        return "\n".join(lines)
    materials = [item for item in payload.get("materials") or [] if isinstance(item, dict)]
    lines = [
        f"Envoy task {payload.get('task_id')} · {payload.get('state', 'unknown')} · "
        f"{len(materials)} source(s)"
    ]
    for item in materials[:20]:
        parts = [
            str(item.get("url") or "?"),
            str(item.get("state") or "?"),
            f"{sum(_range_len(r) for r in item.get('delivered_ranges') or [])} chars delivered",
        ]
        remaining = _material_remaining(item)
        if remaining is not None:
            parts.append(f"{remaining} remaining")
        lines.append("- " + " · ".join(parts))
    return "\n".join(lines)


def _range_len(value) -> int:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return max(0, int(value[1]) - int(value[0]))
        except (TypeError, ValueError):
            return 0
    return 0


def _material_remaining(item: dict) -> int | None:
    total = item.get("total_chars")
    if not isinstance(total, int):
        return None
    delivered = sum(_range_len(r) for r in item.get("delivered_ranges") or [])
    return max(0, total - delivered)


def _read_payload(response, compact: bool = True) -> dict:
    """Serialize one response the same way for every host.

    A legacy session used to get the full dump while a modern one got the
    compact one, so the host least able to spend context received the largest
    payload: measured 39,103 characters for a 9,631-character article, on top
    of the same bytes repeated in `content`. ``compact`` stays in the signature
    for the existing call sites; the payload is always compact now.
    """
    payload = response.model_dump(
        mode="json",
        exclude_none=True,
        exclude_defaults=True,
    )
    payload["protocol_version"] = response.protocol_version
    # One failure, one description: the text lines below and the structured
    # payload a modern host reads must say the same thing about the same error.
    diagnosis.attach(payload)
    # A blocked read that offers a browser takeover used to keep it inside
    # `errors[0].details`, while the same refusal raised out of a tool hoisted it
    # onto the payload -- so whether the host could find the one actionable thing
    # in the result depended on which path produced it. Same key, either path.
    if not isinstance(payload.get("needs_user_action"), dict):
        action = _payload_needs_user_action(payload)
        if action:
            payload["needs_user_action"] = action
    return payload


# Advanced request fields a host does not send in normal use. They stay
# accepted (the pydantic models are unchanged); they are simply not declared.
# Only genuinely optional fields are listed, and an omitted value must be left
# out rather than filled with `None`. The read schemas declare `retention` and
# `host_capabilities` separately because they gate frame delivery.
_SERVER_FILLED_FIELDS = (
    "idempotency_key",
    "session_id",
    "source_session_id",
    "ocr_profile",
    "ocr_backend",
    "ocr_language",
    "video_subtitle_language",
)
_RANGE_FIELDS = (
    "start_seconds",
    "end_seconds",
    "page_start",
    "page_end",
    "locator",
    "include_visual",
)
# One bridge process serves one host session, so a stable identity keeps
# material scope coherent across calls: re-reading a URL addresses the same
# persisted material instead of minting a request-scoped duplicate. Replay is
# excluded because it is defined by the difference between two sessions.
_PROCESS_SESSION_ID = f"mcp-{uuid.uuid4().hex}"

_LOCAL_FILE_SCHEME = "file://"


def _local_source_path(arguments: dict) -> str | None:
    """Return the on-disk path a caller handed to `envoy_read`, if any.

    A file the user already has is not a public URL, so it cannot be fetched.
    It is read by the same local pipeline `envoy_read_local_video` uses, which
    keeps a bounded core toolset sufficient for local footage: the file is never
    uploaded, only its transcript and any requested frames are returned.
    """

    source = arguments.get("source")
    if not isinstance(source, dict):
        return None
    raw = str(source.get("url") or "").strip()
    if not raw:
        return None
    if raw.lower().startswith(_LOCAL_FILE_SCHEME):
        decoded = unquote(urlparse(raw).path or "") or unquote(raw[len(_LOCAL_FILE_SCHEME):])
        if not decoded:
            return None
        if re.match(r"^/[A-Za-z]:[\\/]", decoded):
            # file:///C:/clip.mp4 -> C:/clip.mp4; the leading slash before a drive
            # letter is URL syntax, not the start of the Windows path.
            decoded = decoded[1:]
        # A URL path is forward-slash by syntax, so a file:// URL keeps that
        # shape on Windows too; callers echo it back as written.
        return Path(decoded).expanduser().as_posix()
    elif raw.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", raw):
        candidate = raw
    else:
        return None
    return str(Path(candidate).expanduser())


def _local_file_identity(path: str) -> str:
    """Stable idempotency identity for a local file, without hashing its bytes."""

    digest = hashlib.sha256()
    digest.update(str(Path(path).expanduser().resolve()).encode("utf-8", "surrogatepass"))
    try:
        stat = Path(path).expanduser().stat()
    except OSError:
        return digest.hexdigest()[:32]
    digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    return digest.hexdigest()[:32]


def _local_video_arguments(read_arguments: dict, path: str) -> dict:
    allowed = set(LocalVideoReadRequest.model_fields)
    converted = {key: value for key, value in read_arguments.items() if key in allowed}
    converted["path"] = path
    if not converted.get("idempotency_key"):
        # The key covers the file *and* the request shape: the ledger compares
        # request fields, so a file-only key made a second read of the same file
        # under a different scope or budget collide with its own earlier record
        # instead of running. `goal` is not part of the shape, so changing the
        # reading instruction still replays the transcript already produced.
        converted["idempotency_key"] = (
            f"local-{_local_file_identity(path)}-{local_request_shape(converted)}"
        )
    return converted


# A read is the expensive part. Once a source has been read in this bridge
# process, a later failure of the same source (auth wall, challenge, transient
# block) must not cost the host the evidence it already received: returning the
# retained material keeps the session movable instead of dead.
#
# Retained material is addressed by the URL's *identity*, not by its text. The
# query string says which item of a site is meant (`?v=<video id>`,
# `?__biz=...&mid=...&idx=...`), so it is kept except for parameters that only
# describe the visit. Keying on scheme+host+path alone served one item's
# material for a different item of the same site.
_BLOCKED_RESULTS = {"blocked", "failed"}
_RETAINABLE_RESULTS = {"ready", "partial", "needs_host"}
_RETAINED_READS: dict[str, dict] = {}

# Parameters that never change which page or media the URL addresses.
_TRACKING_QUERY_PARAMETERS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "utm_name", "utm_reader", "utm_brand", "utm_social",
    "gclid", "dclid", "fbclid", "msclkid", "yclid", "twclid", "igshid",
    "spm", "spm_id_from", "scm", "from", "from_source", "from_spmid",
    "vd_source", "share_source", "share_medium", "share_plat",
    "share_session_id", "share_tag", "timestamp", "_t", "tt_from",
    "is_from_webapp", "ref", "referrer", "mc_cid", "mc_eid",
})

# Identity often travels in the query string, so a parameter that looks like a
# tracker stays when it is one of these. A wrong reuse serves the wrong item; a
# missed reuse only costs one read, so the tie always goes to reading again.
_IDENTITY_QUERY_PARAMETERS = frozenset({
    "v", "p", "t", "id", "fid", "mid", "sn", "idx", "index", "list", "bvid",
    "aid", "cid", "item_ids", "item_id", "note_id", "video_id", "aweme_id",
    "chksm", "scene", "subscene", "ascene", "devicetype", "version",
    "nettype", "pass_ticket", "wx_header", "sharer_sharetime",
    "sharer_shareid", "sessionid", "feed_id", "article_id", "biz", "appmsgid",
})

_VISUAL_BLOCK_KINDS = frozenset({
    "visual", "image", "images", "frame", "frames", "video_frame", "screenshot",
    "visual_observation",
})
_IMAGE_INPUT_RANK = {"none": 0, "uri": 1, "local_file": 2}


def _retained_key(url: str, goal: str = "") -> str:
    from .comments import discussion_url

    parsed = urlparse(discussion_url(str(url or "").strip(), goal))
    if not parsed.scheme or not parsed.netloc:
        return ""
    kept = [
        (name, value)
        for name, value in parse_qsl(parsed.query, keep_blank_values=True)
        if name.lower() not in _TRACKING_QUERY_PARAMETERS
        or name.lower() in _IDENTITY_QUERY_PARAMETERS
    ]
    query = urlencode(sorted(kept))
    suffix = f"?{query}" if query else ""
    fragment = f"#{parsed.fragment}" if parsed.fragment else ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path}{suffix}{fragment}"


def _refresh_requested(arguments: dict) -> bool:
    """Only a real boolean opt-in counts; "false" must not read as "refresh"."""

    return arguments.get("refresh") is True


def _request_material_needs(arguments: dict) -> dict:
    scope = arguments.get("scope") if isinstance(arguments.get("scope"), dict) else {}
    budget = arguments.get("budget") if isinstance(arguments.get("budget"), dict) else {}
    host = arguments.get("host_capabilities") if isinstance(arguments.get("host_capabilities"), dict) else {}
    return {
        "start_seconds": scope.get("start_seconds"),
        "end_seconds": scope.get("end_seconds"),
        "page_start": scope.get("page_start"),
        "page_end": scope.get("page_end"),
        "include_visual": bool(scope.get("include_visual")),
        "video_input": str(host.get("video_input") or "none"),
        "image_input": str(host.get("image_input") or "none"),
        "max_response_chars": int(budget.get("max_response_chars") or 12_000),
        "max_response_tokens": budget.get("max_response_tokens"),
        "ocr_profile": arguments.get("ocr_profile"),
        "ocr_backend": arguments.get("ocr_backend"),
        "ocr_language": arguments.get("ocr_language"),
        "video_subtitle_language": arguments.get("video_subtitle_language"),
    }


def _payload_has_visual(payload: dict) -> bool:
    for block in payload.get("blocks") or []:
        if isinstance(block, dict) and str(block.get("kind") or "").lower() in _VISUAL_BLOCK_KINDS:
            return True
    modalities = (payload.get("coverage") or {}).get("modalities") or {}
    if isinstance(modalities, dict):
        for name, item in modalities.items():
            if str(name).lower() not in {
                "visual", "frames", "video_frames", "images", "visual_observation",
            }:
                continue
            if isinstance(item, dict) and any(
                isinstance(item.get(key), int) and item[key] > 0
                for key in ("delivered", "returned", "observed", "extracted")
            ):
                return True
    return False


def _retained_needs_cover(have: dict, need: dict) -> bool:
    if (
        have.get("start_seconds"),
        have.get("end_seconds"),
        have.get("page_start"),
        have.get("page_end"),
    ) != (
        need.get("start_seconds"),
        need.get("end_seconds"),
        need.get("page_start"),
        need.get("page_end"),
    ):
        # Another window is different work; it does not invalidate this one.
        return False
    if need.get("include_visual") and not have.get("include_visual"):
        return False
    if "native" in (need.get("video_input"), have.get("video_input")):
        return False  # A leased file can expire, and frames cannot substitute for it.
    if need.get("video_input") != have.get("video_input"):
        return False
    if _IMAGE_INPUT_RANK.get(need.get("image_input"), 0) > _IMAGE_INPUT_RANK.get(
        have.get("image_input"), 0
    ):
        return False
    for key in ("ocr_profile", "ocr_backend", "ocr_language", "video_subtitle_language"):
        if need.get(key) != have.get(key) and (need.get(key) or have.get(key)):
            return False
    return True


def _retained_serves(stored: dict, arguments: dict, compact: bool | None = None) -> bool:
    if compact is not None and bool(stored.get("compact")) != bool(compact):
        # A compact payload omits fields a legacy client expects, and vice versa.
        return False
    need = _request_material_needs(arguments)
    if not _retained_needs_cover(stored.get("needs") or {}, need):
        return False
    # The retained response was shaped under the budget of its own request.
    # A tighter budget now would be violated by returning it unchanged.
    if (stored.get("served_chars") or 0) > need["max_response_chars"]:
        return False
    max_tokens = need["max_response_tokens"]
    if isinstance(max_tokens, int) and max_tokens > 0:
        if (stored.get("served_tokens") or 0) > max_tokens:
            return False
    if need["include_visual"] and not stored.get("visual_delivered"):
        return False
    return True


def _remember_read(arguments: dict, payload: dict, compact: bool | None = None) -> None:
    source = arguments.get("source")
    if not isinstance(source, dict):
        return
    key = _retained_key(str(source.get("url") or ""), arguments.get("goal", ""))
    if not key or payload.get("result") not in _RETAINABLE_RESULTS:
        return
    if not payload.get("material_id"):
        return
    video = _video_details(payload)
    if video.get("next_scope") or video.get("download_checkpoints") or video.get("transcription_status") == "partial":
        return
    needs = _request_material_needs(arguments)
    existing = _RETAINED_READS.get(key)
    if (
        existing is not None
        and existing.get("visual_delivered")
        and not needs.get("include_visual")
    ):
        # A later narrow read must not evict the frames an earlier read delivered.
        return
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    _RETAINED_READS[key] = {
        "payload": payload,
        "material_id": payload.get("material_id"),
        "source_revision": payload.get("source_revision"),
        "needs": needs,
        "served_chars": len(serialized),
        "served_tokens": _estimated_tokens(serialized),
        "visual_delivered": _payload_has_visual(payload),
        "compact": None if compact is None else bool(compact),
    }


def _retained_read(arguments: dict) -> dict | None:
    source = arguments.get("source")
    if not isinstance(source, dict):
        return None
    return _RETAINED_READS.get(_retained_key(str(source.get("url") or ""), arguments.get("goal", "")))


def _retained_candidate(arguments: dict, compact: bool | None = None) -> dict | None:
    """Retained material that still satisfies this exact request, if any."""
    stored = _retained_read(arguments)
    if stored is None or not _retained_serves(stored, arguments, compact):
        return None
    # Serving it is still right even if its material has since expired: the payload
    # is the content, and a blocked source may leave no other way to get it. The
    # text is what must not point at a dead material (see _material_retained).
    return stored


def _blocked_reason(payload: dict) -> str:
    for key in ("errors", "notices"):
        items = payload.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("message"):
                    return str(item["message"])
    return "the source could not be read again"


def _retained_payload(
    retained: dict,
    exc: Any = None,
    request_id: Any = None,
    blocked: dict | None = None,
) -> dict:
    payload = dict(retained["payload"])
    if request_id is not None:
        payload["request_id"] = str(request_id)
    payload["served_from_retained_material"] = True
    notices = payload.get("notices")
    notice: dict = {
        "code": "served_from_retained_material",
        "message": (
            "The source could not be re-read, so the material already retained "
            "in this session was returned instead; nothing was re-fetched"
        )
        if exc is not None or blocked is not None
        else (
            "This source was read earlier in this session, so the retained material "
            "was returned; nothing was re-fetched. Send refresh=true to read it again"
        ),
    }
    if blocked is not None:
        notice["refetch_error"] = {
            "code": str(blocked.get("result") or "blocked"),
            "message": _blocked_reason(blocked),
        }
    elif exc is not None:
        notice["refetch_error"] = {
            "code": getattr(getattr(exc, "code", None), "value", "unknown"),
            "message": str(exc),
        }
    payload["notices"] = [*(notices if isinstance(notices, list) else []), notice]
    return payload


def _material_handle(payload: dict) -> str:
    material_id = str(payload.get("material_id") or "").strip()
    if not material_id:
        return ""
    revision = str(payload.get("source_revision") or "").strip()
    handle = f" material_id={material_id}"
    if revision:
        handle += f" source_revision={revision}"
    return handle


def _local_file_blocked_payload(request_id: Any, path: str, reason: str, message: str) -> dict:
    return {
        "protocol_version": "envoy.read/1",
        "request_id": str(request_id or "mcp"),
        "execution_state": "completed",
        "result": "blocked",
        "blocks": [],
        "errors": [{
            "code": "source_unavailable",
            "message": message,
            "details": {"kind": "local_file", "reason": reason, "filename": Path(path).name},
        }],
    }


def _local_unsupported_payload(
    request_id: Any,
    path: str,
    kind: str,
    message: str,
) -> dict:
    """A local file Envoy has no reader for: name the boundary, upload nothing."""

    return {
        "protocol_version": "envoy.read/1",
        "request_id": str(request_id or "mcp"),
        "execution_state": "completed",
        "result": "blocked",
        "blocks": [],
        "errors": [{
            "code": "unsupported_source",
            "message": message,
            "details": {
                "kind": "local_file",
                "reason": "unsupported_local_type",
                "detected_kind": kind,
                "filename": Path(path).name,
                "uploaded": False,
            },
        }],
    }


def _picture_markdown(screen_path: Any, label: str = "扫码登录或验证") -> str:
    """Turn a screenshot path into a line the model can relay verbatim.

    A host that renders only text still shows the picture if the text carries
    markdown image syntax pointing at the absolute path, so the human sees the
    QR code without the model having to invent any markup of its own.
    """

    path = str(screen_path or "").strip()
    if not path or not Path(path).is_absolute():
        return ""
    return f"![{label}](<{path}>)"


def _page_screenshot_markdown(payload: dict) -> str:
    """The picture of the page this read rendered, as a line a host can show.

    A page that fills its body only inside a browser hands the model text that
    is not the page. The picture is what the human can check, and it reaches a
    text-only host the same way a sign-in screenshot does.
    """

    resources = payload.get("resources") if isinstance(payload.get("resources"), list) else []
    for item in resources:
        if not isinstance(item, dict) or not _is_page_picture(item):
            continue
        delivery = item.get("delivery") if isinstance(item.get("delivery"), dict) else {}
        if delivery.get("type") != "local_file":
            continue
        picture = _picture_markdown(delivery.get("path"), "页面截图")
        if picture:
            return (
                f"{picture} this is what the rendered page showed, not an "
                "extracted image of the source"
            )
    return ""


def _egress_blocked_instruction(result: dict) -> str:
    """The verdict a risk-control page earns: no picture, no retry, a new egress."""

    detail = str(result.get("reason") or "the site refused this network's sign-in page")
    return (
        f"this sign-in cannot work here: {detail}. Do not show the screenshot and "
        "do not ask the user to scan anything; scanning cannot clear a block the "
        "site applies to the network itself. Tell them this link needs a different "
        "network egress (their own connection, another proxy or VPN), and do not "
        "call envoy_read on this link from this machine again while it reports the "
        "same block."
    )


def _knowledge_payload(arguments: dict) -> dict:
    """Shape one envoy_knowledge call, refusing to be a place to invent evidence.

    The agent states the unit; Envoy keeps it honest. Nothing here calls a model,
    a written unit carries the locators it was given, and only ``verify`` decides
    whether they still resolve against material this machine holds — that is the
    whole difference between a unit and a note.
    """

    action = str(arguments.get("action") or "")
    # Reading what a previous session stored needs no switch; adding to it does.
    # An agent that hit an empty list while the extension is off gets the same
    # count either way, and no path can write without the flag.
    if action not in {"list", "show"} and not extension_flags.enabled(
        extension_flags.KNOWLEDGE_UNITS
    ):
        raise KnowledgeToolError(
            "extension_disabled",
            f"{extension_flags.KNOWLEDGE_UNITS} is off; enable it with: "
            f"envoy extensions enable {extension_flags.KNOWLEDGE_UNITS}",
        )
    expected_version = arguments.get("expected_version")
    try:
        if action == "create":
            unit = knowledge_units.create_unit(arguments.get("body") or {})
        elif action == "update":
            unit = knowledge_units.update_unit(
                str(arguments.get("unit_id") or ""),
                arguments.get("body") or {},
                expected_version=expected_version,
            )
        elif action == "verify":
            unit = knowledge_units.verify_unit(
                str(arguments.get("unit_id") or ""), expected_version=expected_version
            )
        elif action == "promote":
            unit = knowledge_units.promote_unit(
                str(arguments.get("unit_id") or ""), expected_version=expected_version
            )
        elif action == "archive":
            unit = knowledge_units.archive_unit(
                str(arguments.get("unit_id") or ""),
                reason=str(arguments.get("reason") or ""),
                expected_version=expected_version,
            )
        elif action == "show":
            unit = knowledge_units.load_unit(str(arguments.get("unit_id") or ""))
        elif action == "list":
            rows = knowledge_units.list_units(status=arguments.get("status") or None)
            return {
                "tool": "envoy_knowledge",
                "action": "list",
                "units": rows,
                "total": len(rows),
                "resultType": "complete",
            }
        elif action == "relate":
            relation = arguments.get("relation") or {}
            unit = knowledge_units.relate_units(
                str(arguments.get("unit_id") or ""),
                str(relation.get("type") or ""),
                str(relation.get("to_unit_id") or ""),
                list(relation.get("evidence") or []),
                expected_version=expected_version,
            )
        elif action == "compile":
            if not extension_flags.enabled(extension_flags.SKILL_DISTILLATION):
                raise KnowledgeToolError(
                    "extension_disabled",
                    f"{extension_flags.SKILL_DISTILLATION} is off; enable it with: "
                    f"envoy extensions enable {extension_flags.SKILL_DISTILLATION}",
                )
            compiled = skill_compiler.compile_unit(
                str(arguments.get("unit_id") or ""),
                target=str(arguments.get("target") or ""),
                force=bool(arguments.get("force")),
            )
            return {
                "tool": "envoy_knowledge",
                "action": "compile",
                "skill": compiled,
            }
        elif action == "pack":
            if not extension_flags.enabled(extension_flags.SKILL_DISTILLATION):
                raise KnowledgeToolError(
                    "extension_disabled",
                    f"{extension_flags.SKILL_DISTILLATION} is off; enable it with: "
                    f"envoy extensions enable {extension_flags.SKILL_DISTILLATION}",
                )
            packed = knowledge_pack.build_pack(
                [str(item) for item in (arguments.get("unit_ids") or [])],
                target=str(arguments.get("target") or ""),
                force=bool(arguments.get("force")),
            )
            return {
                "tool": "envoy_knowledge",
                "action": "pack",
                "pack": packed,
            }
        else:
            raise KnowledgeToolError(
                "invalid_request",
                "choose: create|update|verify|promote|archive|show|list|relate|compile|pack",
            )
    except knowledge_units.UnitError as exc:
        raise KnowledgeToolError(exc.code, str(exc), details=exc.details) from exc
    return {"tool": "envoy_knowledge", "action": action, "unit": unit}


def _secret_handling(result: dict) -> dict:
    """Declare the credential boundary in a form hosts can assert."""

    visible = result.get("browser") == "visible"
    return {
        "input_mode": "direct_to_site" if visible else "site_qr",
        "origin": str(result.get("host") or ""),
        "credentials_visible_to_agent": False,
        "session_store": "local_envoy_profile_owner_only",
    }


def _waiting_instruction(result: dict) -> str:
    if result.get("browser") == "visible":
        return (
            "Ask the user to confirm the site origin and finish sign-in directly in "
            "the site's browser window, then call envoy_auth {action:'status', action_id}. "
            "Never ask for or relay a username, password, OAuth code, or SMS code in chat."
        )
    return (
        "If picture_markdown is available, show the site's QR code to the user "
        "and call envoy_auth {action:'status', action_id} after they scan it. "
        "For password or SMS code entry, reopen the same action_id with visible:true "
        "so the user can type directly into the site. Never ask for or relay those "
        "secrets, or an OAuth code, in chat."
    )


def _finish_auth_verification(payload: dict) -> dict:
    from . import authflow, auth_window, browser

    action_id = str(payload.get("action_id") or "")
    source_url = payload.get("source_url")
    action = authflow.load_auth_action(action_id) or {}
    verification = action.get("last_verification")
    if source_url and not verification:
        browser.reset_profile_cookie_cache()
        verification = auth_window.verify_source(source_url)
        if verification.get("reason") != "verification_timeout":
            recorded = authflow.record_verification(action_id, verification)
            if recorded and recorded.get("status") in {"expired", "canceled"}:
                verification = {"reason": recorded["status"], "headless_reusable": False, "page_access": False}
    verified = bool(verification and verification.get("page_access") and verification.get("headless_reusable"))
    timed_out = bool(verification and verification.get("reason") == "verification_timeout")
    payload.pop("screen_path", None)
    payload.update(
        status="verified" if verified else "verification_failed",
        action_status="ok" if verified else ("verifying" if timed_out else "failed"),
        result="ready" if verified else "blocked",
        verification=verification,
        instruction=(
            "The original link is readable. Continue with envoy_read on source_url."
            if verified else "The original link could not be verified. Check the verification reason."
        ),
    )
    if verification and verification.get("reason") == "account_unverified":
        payload["instruction"] = "Confirm the account on the official page and supply an authorized anonymized export."
    if timed_out:
        payload["instruction"] = "Verification timed out. Call envoy_auth status to try verification again."
    return payload


def _auth_payload(arguments: dict) -> dict:
    """Shape one envoy_auth call into a payload every host can render.

    The screenshot path is repeated as plain text because DSH reads only the
    text block and the picture itself is what the user has to see.
    """

    action = str(arguments.get("action") or "").strip()
    action_id = str(arguments.get("action_id") or "").strip()
    url = str(arguments.get("url") or "").strip()
    payload: dict = {"tool": "envoy_auth", "action": action}
    if action == "submit":
        # Legacy callers may still send a secret. Return before parsing any
        # other field, and never reflect those values in text or errors.
        payload.update({
            "result": "blocked",
            "instruction": "Use the site's visible browser window to enter credentials; never send them in chat.",
        })
        return payload
    unknown = set(arguments) - set(AUTH_SCHEMA["properties"])
    if unknown:
        payload.update({
            "result": "blocked",
            "error": {"code": "invalid_request", "message": "Unsupported auth parameter"},
            "instruction": "Use only documented auth parameters; enter secrets only in the site's browser.",
        })
        return payload
    try:
        timeout_seconds = int(arguments.get("timeout_seconds") or 300)
    except (TypeError, ValueError):
        timeout_seconds = 0
    if not 30 <= timeout_seconds <= 900:
        payload.update({
            "result": "blocked",
            "error": {"code": "invalid_timeout", "message": "timeout_seconds must be an integer from 30 to 900"},
            "instruction": "Retry with a valid timeout; do not put credentials in any parameter.",
        })
        return payload
    from . import features

    sign_in_enabled = features.sign_in_enabled()
    handoff_enabled = features.credential_handoff_enabled()
    # Importing the user's own browser cookies is the opt-in half; opening the
    # site's sign-in page in Envoy's own profile is on by default.
    if action == "import" and not handoff_enabled:
        payload.update({
            "result": "blocked",
            "credential_handoff": {"enabled": False, "scope": "this machine only"},
            "instruction": (
                "Importing cookies from the user's browser is the opt-in half and "
                "is off. Use action 'open' instead: it signs the user in from the "
                "chat without reading their browsers. If they prefer the import, "
                "they enable it once with `envoy auth handoff on`."
            ),
        })
        return payload
    if action != "import" and not (sign_in_enabled or handoff_enabled):
        payload.update({
            "result": "blocked",
            "credential_handoff": {
                "enabled": False,
                "in_chat_sign_in": False,
                "scope": "this machine only",
            },
            "instruction": (
                "The in-chat sign-in was turned off on this machine. Relay this "
                "to the user: `envoy auth handoff on` re-enables it. Nothing was "
                "opened and no stored session was used."
            ),
        })
        return payload
    if action == "open":
        if not action_id and not url:
            raise ValueError("envoy_auth open needs action_id or url")
        result = auth_session.start(
            url,
            action_id=action_id or None,
            timeout_seconds=timeout_seconds,
            visible=arguments.get("visible", True),
        )
        payload.update(result)
        payload.pop("log_path", None)
        payload["secret_handling"] = _secret_handling(result)
        if result.get("egress_blocked"):
            payload["result"] = "blocked"
            payload["instruction"] = _egress_blocked_instruction(result)
            return payload
        if result.get("status") == "failed":
            payload["result"] = "blocked"
            if result.get("reason_code") == "background_only":
                payload["instruction"] = "Keep this task paused. Do not open a window or fall back to desktop control."
            elif result.get("reason_code") == "profile_busy" or str(result.get("reason") or "").startswith("profile_busy:"):
                payload["reason_code"] = "profile_busy"
                payload["instruction"] = (
                    "Another browser is using the Envoy profile. If its sign-in window is open, "
                    "finish sign-in there and call envoy_auth status. Otherwise close that browser "
                    "and retry open; if no browser remains, retry open to recover a stale lock."
                )
            else:
                payload["instruction"] = "The browser could not open. Check the reported reason before retrying."
            return payload
        if result.get("status") == "canceled":
            payload.pop("screen_path", None)
            payload["result"] = "canceled"
            payload["instruction"] = (
                "The sign-in session was canceled. Call envoy_auth open with the original url "
                "to start a new session."
            )
            return payload
        if result.get("status") == "signed_in":
            return _finish_auth_verification(payload)
        if payload.get("browser") == "visible":
            payload.pop("screen_path", None)
        picture = _picture_markdown(payload.get("screen_path"))
        if picture:
            payload["picture_markdown"] = picture
        payload["result"] = "waiting"
        payload["instruction"] = _waiting_instruction(payload)
    elif action == "status":
        if not action_id:
            from . import authflow

            result = authflow.auth_status()
            payload.update(result)
            pending = result.get("pending") or []
            payload["result"] = "waiting" if pending else "ready"
            payload["instruction"] = (
                "resume the listed action by calling envoy_auth with action:'status' "
                "and its action_id. Continue reading when it reports verified."
                if pending
                else "there are no pending sign-in actions"
            )
            return payload
        from . import authflow
        if url and url != (authflow.load_auth_action(action_id) or {}).get("source_url"):
            return {**payload, "result": "blocked", "status": "target_mismatch",
                    "instruction": "Use the action_id associated with the original source."}
        result = auth_session.status(action_id)
        payload.update(result)
        payload["secret_handling"] = _secret_handling(result)
        state = result.get("status")
        if state == "signed_in":
            return _finish_auth_verification(payload)
        elif result.get("egress_blocked"):
            payload["result"] = "blocked"
            payload["instruction"] = _egress_blocked_instruction(result)
        elif state not in {"starting", "waiting"}:
            payload.pop("screen_path", None)
            payload["result"] = "blocked"
            payload["instruction"] = "The sign-in session ended. Open a new session if the user wants to retry."
        else:
            if payload.get("browser") == "visible":
                payload.pop("screen_path", None)
            picture = _picture_markdown(payload.get("screen_path"))
            if picture:
                payload["picture_markdown"] = picture
            payload["result"] = "waiting"
            payload["instruction"] = _waiting_instruction(payload)
    elif action == "cancel":
        if not action_id:
            raise ValueError("envoy_auth cancel needs action_id")
        payload.update(auth_session.stop(action_id))
        payload["result"] = "canceled"
    elif action == "import":
        if not url:
            raise ValueError("envoy_auth import needs url")
        source = str(arguments.get("browser") or "").strip().lower()
        if not source:
            raise ValueError(
                "envoy_auth import needs browser: chrome, edge, brave, vivaldi, "
                "chromium or safari"
            )
        if source not in set(AUTH_SCHEMA["properties"]["browser"]["enum"]):
            payload.update({
                "result": "blocked",
                "error": {"code": "invalid_browser", "message": "Choose a supported local browser"},
                "instruction": "Choose chrome, edge, brave, vivaldi, chromium, or safari.",
            })
            return payload
        from .cookies import import_cookies

        payload.update(import_cookies(source, source_url=url))
        from . import authflow

        payload["source_url"] = authflow.redact_auth_result_url(url)
        payload["use_local_store"] = True
        payload["result"] = "ready"
        payload["instruction"] = (
            "the session the user's own browser already holds was copied for this "
            "site only into Envoy's local store (mode 600, never uploaded); call "
            "envoy_read on source_url now. Do not ask for a password and do not "
            "repeat cookie names or values back to the user."
        )
    else:
        raise ValueError("envoy_auth action must be open, status, cancel, or import")
    return payload


# A long video or podcast needs more than the generic read allowance for
# subtitle/ASR work, but only media hosts are granted the extra time: a one-hour
# recording can take several minutes of transcription and would otherwise be
# reported as a budget timeout.
_MEDIA_SOURCE_HOSTS = (
    "youtube.com",
    "youtu.be",
    "bilibili.com",
    "b23.tv",
    "vimeo.com",
    "douyin.com",
    "iesdouyin.com",
    "tiktok.com",
    "soundcloud.com",
    "ximalaya.com",
    "xiaoyuzhoufm.com",
    "podcasts.apple.com",
    "open.spotify.com",
    "music.163.com",
    "instagram.com",
    "youku.com",
    "v.youku.com",
    "facebook.com",
)
_MEDIA_DEFAULT_WORK_SECONDS = 300


def _media_source_host(url: Any) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url if "//" in url else f"//{url}")
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(host == suffix or host.endswith("." + suffix) for suffix in _MEDIA_SOURCE_HOSTS)


# Parameters whose value is always an object, whatever tool receives them. A
# host that stringifies its arguments sends these as JSON text, and the tool
# then reads them with .get — the shape #20 reported. `source` is deliberately
# absent: envoy_task takes a URL string there, so treating every `source` as an
# object would turn valid calls into bad-argument errors.
_OBJECT_ARGUMENTS = ("budget", "retention", "host_capabilities")


def _coerce_object_arguments(prepared: dict) -> None:
    """Decode JSON-stringified object parameters sent by some MCP hosts (#20)."""

    for key in _OBJECT_ARGUMENTS:
        raw = prepared.get(key)
        if not isinstance(raw, str):
            continue
        stripped = raw.strip()
        if not stripped.startswith("{"):
            raise ValueError(f"{key} must be a JSON object")
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{key} must be a valid JSON object: {exc.msg}") from exc
        if not isinstance(decoded, dict):
            raise ValueError(f"{key} must be a JSON object")
        prepared[key] = decoded


def _default_budget_for(name: str, prepared: dict) -> None:
    """Give a media read enough time when the caller did not choose a budget."""

    if name != "envoy_read":
        return
    budget = prepared.get("budget")
    if budget is not None and not isinstance(budget, dict):
        raise ValueError("budget must be an object")
    if isinstance(budget, dict):
        budget = dict(budget)
        # The tool description tells callers to raise max_response_chars for long
        # documents, but an untouched max_total_response_chars (48k) then fails
        # request validation. Lift only the derived total, never an explicit one.
        if budget.get("max_total_response_chars") is None:
            requested = int(budget.get("max_response_chars") or 12_000)
            if requested > 48_000:
                budget["max_total_response_chars"] = requested
    source = prepared.get("source")
    url = source.get("url") if isinstance(source, dict) else None
    if _media_source_host(url):
        if budget is None:
            budget = {"max_work_seconds": _MEDIA_DEFAULT_WORK_SECONDS}
        elif budget.get("max_work_seconds") is None:
            budget = {**budget, "max_work_seconds": _MEDIA_DEFAULT_WORK_SECONDS}
    if budget is not None:
        prepared["budget"] = budget


def _server_arguments(name: str, arguments: dict) -> dict:
    """Complete a compact tool call into the full request model accepts.

    Adds the request envelope the server owns (`request_id`, `protocol_version`)
    and any omitted advanced block. Every caller-provided value is passed
    through untouched, so an explicit `budget`, `scope`, or `session_id` is
    validated and honoured exactly as before.
    """

    prepared = dict(arguments)
    _coerce_object_arguments(prepared)
    model = {
        "envoy_read": ReadRequest,
        "envoy_read_local_video": LocalVideoReadRequest,
        "envoy_expand": ExpandRequest,
        "envoy_replay": MaterialReplayRequest,
        "envoy_search": MaterialSearchRequest,
        "envoy_observe": VisualObservationRequest,
        "envoy_visual_history": VisualObservationHistoryRequest,
    }.get(name)
    if model is not None:
        fields = set(model.model_fields)
        version_field = model.model_fields.get("protocol_version")
        default_version = getattr(version_field, "default", PROTOCOL_VERSION)
        prepared.setdefault("protocol_version", default_version)
        # A host that follows the advertised schema may send `request_id` as
        # `null` or omit it; both mean "Envoy mints one". Only a real string is
        # passed through, so `None` can never reach a required `str` field.
        if not isinstance(prepared.get("request_id"), str) or not prepared["request_id"].strip():
            prepared["request_id"] = f"mcp-{uuid.uuid4().hex}"
        for field in _SERVER_FILLED_FIELDS:
            if field in fields:
                prepared.setdefault(field, None)
        if "session_id" in fields and name != "envoy_replay":
            if prepared.get("session_id") is None:
                prepared["session_id"] = _PROCESS_SESSION_ID
        if name == "envoy_replay":
            # Replay targets a fresh session. The host session id the model holds
            # is not the id Envoy minted for the old material, so a model-supplied
            # value there is unusable: default to this bridge process and let the
            # reader derive the source session from the retained material.
            if not prepared.get("session_id"):
                prepared["session_id"] = _PROCESS_SESSION_ID
            # An omitted source session means "the retained material's own
            # session"; the reader derives it. An explicit value is still
            # validated so a wrong guess fails loudly with a next action.
            if not prepared.get("source_session_id"):
                prepared.pop("source_session_id", None)
    if name in {"envoy_read", "envoy_read_local_video"}:
        flattened = {key: prepared.pop(key) for key in _RANGE_FIELDS if key in prepared}
        scope = prepared.get("scope")
        if isinstance(scope, dict):
            merged = dict(scope)
            for key, value in flattened.items():
                merged.setdefault(key, value)
        else:
            merged = {"kind": "range", **flattened} if flattened else None
        if merged is not None:
            prepared["scope"] = merged
    if name == "envoy_read":
        source = prepared.get("source")
        if (
            isinstance(source, dict)
            and source.get("kind") == "video"
            and str(source.get("url") or "").lower().startswith(("http://", "https://"))
        ):
            scope = prepared.get("scope")
            if scope is None or isinstance(scope, dict):
                host = prepared.get("host_capabilities")
                default_frames = "host_capabilities" not in prepared or (
                    isinstance(host, dict)
                    and host.get("video_input") == "frames"
                    and host.get("image_input") == "local_file"
                )
                prepared["scope"] = {"include_visual": default_frames, **(scope or {})}
                # Use the local artifact delivery route for compact stdio calls.
                # Explicit host limitations always take precedence.
                if prepared["scope"]["include_visual"] and "host_capabilities" not in prepared:
                    prepared["host_capabilities"] = {
                        "video_input": "frames",
                        "image_input": "local_file",
                    }
        _default_budget_for(name, prepared)
    return prepared


def _error(
    request_id: Any,
    code: int,
    message: str,
    data: dict | None = None,
) -> dict:
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _request_version(params: dict) -> tuple[str | None, dict | None]:
    metadata = params.get("_meta")
    if not isinstance(metadata, dict):
        return None, None
    version = metadata.get(PROTOCOL_VERSION_META)
    if not isinstance(version, str):
        return None, metadata
    return version, metadata


def _modern_error(request_id: Any, version: str | None, params: dict, session: MCPProtocolSession):
    if version is None:
        return _error(request_id, -32602, "Modern MCP requests require protocol version metadata")
    if version not in MODERN_PROTOCOL_VERSIONS:
        return _error(request_id, -32022, "Unsupported protocol version", {
            "supported": list(SUPPORTED_PROTOCOL_VERSIONS),
            "requested": version,
        })
    metadata = params.get("_meta")
    if not isinstance(metadata, dict) or not isinstance(metadata.get(CLIENT_CAPABILITIES_META), dict):
        return _error(request_id, -32602, "Modern MCP requests require client capabilities metadata")
    client_info = metadata.get(CLIENT_INFO_META)
    if client_info is not None and not isinstance(client_info, dict):
        return _error(request_id, -32602, "Client info metadata must be an object")
    session.mode = "modern"
    return None


def handle_message(
    message: dict,
    session: MCPProtocolSession | None = None,
    toolset: str | None = None,
) -> dict | None:
    session = session or MCPProtocolSession()
    selected_toolset = normalize_toolset(toolset)
    allowed_tools = set(TOOLSETS[selected_toolset])
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid JSON-RPC request")

    request_id = message.get("id")
    method = message["method"]
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(request_id, -32600, "Request params must be an object")
    if request_id is None:
        return None
    if method == "notifications/initialized":
        return None

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        if requested_version is None:
            selected_version = LEGACY_PROTOCOL_VERSIONS[0]
        elif requested_version in LEGACY_PROTOCOL_VERSIONS:
            selected_version = requested_version
        else:
            return _error(request_id, -32602, "Unsupported legacy protocol version", {
                "supported": list(LEGACY_PROTOCOL_VERSIONS),
                "requested": requested_version,
            })
        session.mode = "legacy"
        session.legacy_protocol_version = selected_version
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": selected_version,
                "capabilities": SERVER_CAPABILITIES,
                "serverInfo": SERVER_INFO,
            },
        }

    request_version, _metadata = _request_version(params)
    if method == "server/discover" or request_version is not None:
        protocol_error = _modern_error(request_id, request_version, params, session)
        if protocol_error is not None:
            return protocol_error
        if method == "server/discover":
            return _result(request_id, {
                "supportedVersions": list(MODERN_PROTOCOL_VERSIONS),
                "capabilities": SERVER_CAPABILITIES,
            }, modern=True, cacheable=True)
    elif session.mode == "modern" and session.legacy_protocol_version is None:
        return _error(request_id, -32600, "Modern MCP requests require protocol version metadata")
    elif session.mode != "legacy" and session.legacy_protocol_version is None:
        return _error(request_id, -32602, "Request must use modern metadata or initialize a legacy session")

    modern_request = method == "server/discover" or request_version in MODERN_PROTOCOL_VERSIONS
    if method == "tools/list":
        return _result(
            request_id,
            {"tools": tools_for_toolset(selected_toolset)},
            modern=modern_request,
            cacheable=modern_request,
        )
    if method != "tools/call":
        return _error(request_id, -32601, f"Method not found: {method}")

    name = params.get("name")
    if isinstance(name, str):
        name = TOOL_ALIASES.get(name, name)
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        return _error(request_id, -32602, "Tool arguments must be an object")
    if not isinstance(name, str) or name not in allowed_tools:
        known_tools = {tool["name"] for tool in TOOLS}
        if isinstance(name, str) and name in known_tools:
            return _error(
                request_id,
                -32602,
                f"Tool {name!r} is not exposed by the {selected_toolset!r} MCP toolset",
                {
                    "toolset": selected_toolset,
                    "available": list(TOOLSETS[selected_toolset]),
                    "hint": (
                        "Restart the MCP server with --toolset full for advanced tools, "
                        "or use the equivalent `envoy` CLI subcommand."
                    ),
                },
            )
        return _error(
            request_id,
            -32602,
            f"Unknown tool: {name!r}",
            {"toolset": selected_toolset, "available": list(TOOLSETS[selected_toolset])},
        )
    try:
        arguments = _server_arguments(name, arguments)
        if name == "envoy_read":
            fresh_read = False
            local_path = _local_source_path(arguments)
            if local_path is None:
                retained = (
                    None
                    if _refresh_requested(arguments)
                    else _retained_candidate(arguments, modern_request)
                )
                if retained is not None:
                    payload = _retained_payload(retained, request_id=arguments.get("request_id"))
                else:
                    read_arguments = {
                        key: value for key, value in arguments.items() if key != "refresh"
                    }
                    request = ReadRequest.model_validate(read_arguments)
                    response = read_public_page(request)
                    payload = _read_payload(response, compact=modern_request)
                    fresh_read = True
                    if payload.get("result") in _BLOCKED_RESULTS:
                        # A re-read that is blocked must not lose evidence that is
                        # still valid in this session.
                        retained = _retained_candidate(arguments, modern_request)
                        if retained is not None:
                            payload = _retained_payload(
                                retained,
                                request_id=arguments.get("request_id"),
                                blocked=payload,
                            )
                            # The payload is the earlier request's material: its
                            # needs must not be recorded as this request's needs.
                            fresh_read = False
            else:
                path = Path(local_path)
                if not path.is_file():
                    payload = _local_file_blocked_payload(
                        request_id,
                        local_path,
                        "not_found",
                        (
                            "The local file was not found at the path Envoy was given; "
                            "no reading was attempted and nothing was uploaded"
                        ),
                    )
                elif not os.access(path, os.R_OK):
                    payload = _local_file_blocked_payload(
                        request_id,
                        local_path,
                        "not_readable",
                        "The local file exists but is not readable by Envoy's process",
                    )
                else:
                    explicit_kind = None
                    requested_source = arguments.get("source")
                    if isinstance(requested_source, dict):
                        explicit_kind = str(requested_source.get("kind") or "").strip() or None
                    decision = classify_local_source(local_path, explicit_kind=explicit_kind)
                    if decision.kind in {"pdf", "office", "text"}:
                        response = read_local_document(
                            local_read_request(arguments, str(decision.path), kind="document"),
                            decision.path, decision.kind,
                        )
                    elif decision.kind == "video":
                        response = read_local_video(
                            LocalVideoReadRequest.model_validate(
                                _local_video_arguments(arguments, local_path)
                            )
                        )
                    else:
                        response = None
                        payload = _local_unsupported_payload(
                            request_id,
                            local_path,
                            decision.kind,
                            decision.message,
                        )
                    if response is not None:
                        payload = _read_payload(response, compact=modern_request)
                        fresh_read = True
            if fresh_read:
                _remember_read(arguments, payload, modern_request)
        elif name == "envoy_read_local_video":
            response = read_local_video(LocalVideoReadRequest.model_validate(arguments))
            payload = _read_payload(response, compact=modern_request)
        elif name == "envoy_discover":
            payload = {"tool": "envoy_discover", **discover_profile(
                str(arguments.get("profile_url") or ""),
                limit=int(arguments.get("limit") or 20),
                cursor=arguments.get("cursor"),
                max_work_seconds=int(arguments.get("max_work_seconds", 60)),
            )}
            goal = str(arguments.get("goal") or "").strip()
            if goal:
                selected = topic_filter.select_by_topic(
                    list(payload.get("candidates") or []), goal
                )
                payload["candidates"] = selected["kept"]
                payload["topic"] = {
                    "goal": selected["goal"],
                    "tokens": selected["tokens"],
                    "mode": selected["mode"],
                    "kept": len(selected["kept"]),
                    "dropped": len(selected["dropped"]),
                    "min_score": selected["min_score"],
                }
        elif name == "envoy_collection_checkpoint":
            action = str(arguments.get("action") or "")
            collection_id = str(arguments.get("collection_id") or "")
            run_id = str(arguments.get("run_id") or "")
            if action == "list":
                payload = {
                    "tool": "envoy_collection_checkpoint",
                    "action": "list",
                    "runs": list_collections(),
                    "resultType": "complete",
                }
            elif action == "create":
                payload = create_collection(
                    collection_id,
                    run_id,
                    str(arguments.get("profile_url") or ""),
                    operation_id=str(arguments.get("operation_id") or ""),
                    budget=(
                        CollectionBudget(**arguments["budget"])
                        if arguments.get("budget")
                        else None
                    ),
                )
            elif action == "get":
                payload = get_collection(collection_id, run_id)
            else:
                if arguments.get("expected_revision") is None or not arguments.get("operation_id"):
                    raise CollectionError("Mutations require expected_revision and operation_id")
                budget_data = arguments.get("budget") or {}
                payload = update_collection(
                    collection_id,
                    run_id=run_id,
                    expected_revision=int(arguments["expected_revision"]),
                    operation_id=str(arguments["operation_id"]),
                    action=action,
                    candidate_ids=arguments.get("candidate_ids"),
                    candidate_id_value=arguments.get("candidate_id"),
                    item_state=arguments.get("item_state"),
                    material_id=arguments.get("material_id"),
                    source_revision=arguments.get("source_revision"),
                    expires_at=arguments.get("expires_at"),
                    evidence_available=arguments.get("evidence_available"),
                    pending_resource_ids=arguments.get("pending_resource_ids"),
                    observed_resource_ids=arguments.get("observed_resource_ids"),
                    usage=arguments.get("usage"),
                    budget=CollectionBudget(**budget_data) if budget_data else None,
                )
            payload = {"tool": "envoy_collection_checkpoint", "action": action, **payload}
        elif name == "envoy_task":
            request = dict(arguments)
            request.pop("tool", None)
            try:
                payload = {"tool": "envoy_task", **handle_task(request)}
            except TaskError as exc:
                payload = {
                    "tool": "envoy_task",
                    "result": "blocked",
                    "error": {"code": "task_error", "message": str(exc)},
                }
        elif name == "envoy_expand":
            response = expand_material(ExpandRequest.model_validate(arguments))
            payload = _read_payload(response, compact=modern_request)
        elif name == "envoy_replay":
            response = replay_material(MaterialReplayRequest.model_validate(arguments))
            payload = _read_payload(response, compact=modern_request)
        elif name == "envoy_search":
            response = search_material(MaterialSearchRequest.model_validate(arguments))
            payload = _read_payload(response, compact=modern_request)
        elif name == "envoy_verify":
            payload = check_evidence(
                EvidenceCheckRequest.model_validate(arguments)
            ).model_dump(mode="json")
        elif name == "envoy_knowledge":
            payload = _knowledge_payload(arguments)
        elif name == "envoy_doctor":
            payload = {
                "tool": "envoy",
                "cli_version": __version__,
                "build": {
                    "channel": BUILD_CHANNEL,
                    "version": BUILD_VERSION,
                    "source_revision": BUILD_REVISION,
                    "source_dirty": BUILD_DIRTY,
                },
                "protocol_version": "envoy.read/1",
                "network_reader": "public_static_and_supported_media_extractors",
                "credential_access": "isolated_envoy_browser_profile_only",
                "website_backend_required": False,
                "capabilities": capability_catalog(),
                "runtime": {
                    **media_runtime_status(),
                    "ocr": available_ocr_backends(),
                    "browser": browser_runtime_status(),
                },
            }
        elif name == "envoy_observe":
            request = VisualObservationRequest.model_validate(arguments)
            source_url = (
                _observation_source_url(request.source_url)
                if request.source_url
                else None
            )
            persistence = record_visual_observation(
                request.material_id,
                source_url,
                request.resource_id,
                request.source_block_id,
                request.observation,
                request.locator_quote,
                request.session_id,
            )
            if not persistence.get("persisted"):
                error_code = (
                    "expired_resource"
                    if persistence.get("reason") == "material_unavailable"
                    else "internal_error"
                    if persistence.get("reason") == "storage_unavailable"
                    else "invalid_request"
                )
                payload = {
                    "protocol_version": "envoy.observe/1",
                    "request_id": request.request_id,
                    "session_id": request.session_id,
                    "material_id": request.material_id,
                    "execution_state": "completed",
                    "result": "blocked",
                    "blocks": [],
                    "errors": [{
                        "code": error_code,
                        "message": (
                            "Visual observation must reference a retained material resource "
                            "delivered by Envoy; association could not be verified"
                        ),
                    }],
                    "observation_persistence": persistence,
                }
            else:
                source_url = str(persistence["source_url"])
                payload = {
                    "protocol_version": "envoy.observe/1",
                    "request_id": request.request_id,
                    "session_id": request.session_id,
                    "material_id": request.material_id,
                    "execution_state": "completed",
                    "result": "ready",
                    "blocks": [{
                        "id": f"{request.source_block_id}-observation",
                        "kind": "paragraph",
                        "content": {"type": "text", "text": request.observation},
                        "origin": "host_visual",
                        "locator": {
                            "type": "web",
                            "source_url": source_url,
                            "block_id": request.source_block_id,
                            "quote": request.locator_quote or request.observation[:120],
                        },
                        "relations": [{
                            "type": "derived_from",
                            "target_id": request.source_block_id,
                            "basis": "host_observation",
                        }],
                    }],
                    "coverage": {
                        "modalities": {
                            "visual_observation": {
                                "discovered": 1,
                                "extracted": 1,
                                "returned": 1,
                                "observed": 1,
                                "extraction": "complete",
                                "details": {
                                    "resource_id": request.resource_id,
                                    "untrusted": True,
                                },
                            },
                        },
                    },
                    "observation_persistence": persistence,
                }
        elif name == "envoy_visual_history":
            response = read_visual_observations(
                VisualObservationHistoryRequest.model_validate(arguments)
            )
            payload = _read_payload(response, compact=modern_request)
        elif name == "envoy_auth":
            payload = _auth_payload(arguments)
        else:
            return _error(request_id, -32602, f"Unknown tool: {name}")
    except DiscoveryFailure as exc:
        payload = {"tool": "envoy_discover", **exc.payload()}
    except KnowledgeToolError as exc:
        payload = {
            "tool": "envoy_knowledge",
            "action": arguments.get("action"),
            "result": "blocked",
            "error": {
                "code": exc.code,
                "message": str(exc),
                **({"details": exc.details} if exc.details else {}),
            },
        }
    except PublicPageError as exc:
        # A failed refetch falls back to this session's material even when the
        # caller asked to refresh: the notice marks it and the error is returned.
        retained = _retained_candidate(arguments, modern_request)
        if retained is not None:
            payload = _retained_payload(retained, exc, request_id=arguments.get("request_id"))
        else:
            payload = {
                "protocol_version": "envoy.read/1",
                "request_id": arguments.get("request_id", "mcp"),
                "execution_state": "completed",
                "result": "blocked",
                "errors": [{
                    "code": exc.code.value,
                    "message": str(exc),
                    **({"details": exc.details} if exc.details else {}),
                }],
            }
            # A reader that refuses a page still knows what the host can do
            # next: which sign-in handoff applies, what it already captured.
            # Those travel on details, and they only reach the host if they are
            # hoisted out of the error record they were attached to.
            for key in ("needs_user_action", "needs", "coverage", "material_id", "source"):
                if isinstance(exc.details, dict) and exc.details.get(key):
                    payload[key] = exc.details[key]
    except (state_storage.StateUnavailable, OSError) as exc:
        if isinstance(exc, OSError) and exc.errno not in state_storage.UNUSABLE_ERRNOS:
            _LOGGER.exception("Unexpected Envoy MCP tool failure: %s", name)
            return _error(
                request_id,
                -32603,
                "Internal error while handling MCP tool call",
            )
        payload = _state_not_writable_payload(
            arguments.get("request_id", "mcp"),
            str(exc) if isinstance(exc, state_storage.StateUnavailable) else (
                f"Envoy cannot write {exc.filename or state_storage.preferred_root()}: "
                f"{exc.strerror or exc}. Point ENVOY_LOCAL_DATA_DIR at a writable directory."
            ),
        )
    except (TypeError, ValueError, CollectionRevisionConflict) as exc:
        return _error(request_id, -32602, str(exc))
    except Exception:
        _LOGGER.exception("Unexpected Envoy MCP tool failure: %s", name)
        return _error(
            request_id,
            -32603,
            "Internal error while handling MCP tool call",
        )
    return _result(request_id, {
        "content": [{
            "type": "text",
            "text": _tool_content_text(payload, modern_request, locals().get("request")),
        }],
        "structuredContent": payload,
        "isError": payload.get("result") == "blocked",
    }, modern=modern_request)


def _configure_stdio() -> None:
    """Keep JSON-RPC on UTF-8 even when the host process asks for a legacy codec.

    A Windows host may launch us with ``PYTHONIOENCODING=cp1252``; writing Chinese
    source text then raised UnicodeEncodeError in the middle of a response. Switch
    the standard streams to UTF-8 and replace what still cannot be encoded instead
    of losing the response.
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            _LOGGER.debug("Could not reconfigure stdio stream", exc_info=True)


def _emit_line(output_stream: TextIO, text: str) -> None:
    """Write one JSON-RPC line, falling back to UTF-8 bytes if the codec rejects it.

    Encodability is checked before touching the stream: writing first and catching
    UnicodeEncodeError leaves a TextIOWrapper in a half-written state.
    """
    line = text + "\n"
    encoding = getattr(output_stream, "encoding", None) or "utf-8"
    try:
        line.encode(encoding)
    except (LookupError, UnicodeEncodeError):
        buffer = getattr(output_stream, "buffer", None)
        if buffer is None:
            output_stream.write(line.encode("utf-8", "replace").decode(encoding, "replace"))
        else:
            buffer.write(line.encode("utf-8"))
    else:
        output_stream.write(line)
    output_stream.flush()


# A dispatch failure is the one error the host cannot act on by itself: it did
# not come from the source, and the answer it wanted (the body) is missing. Say
# the request was run and retried rather than a bare "internal error", name the
# request id that is safe to send again, and name the sign-in path for the case
# that produces most of these on a platform page.
_REQUEST_FAILURE_MESSAGE = (
    "Internal error while handling MCP request: Envoy ran it, failed inside its "
    "own reader, and retried it once with the same request id"
)
_REQUEST_FAILURE_HINT = (
    ". Send the same id again for one more attempt; if the source is a page that "
    "requires login, pause and offer envoy_auth. Open a window only when the user chooses it"
)

REQUEST_FAILURE_DATA = {
    "diagnosis": diagnosis.kind_diagnosis(diagnosis.TRANSPORT_CLOSED).as_dict(),
    "retry_with_same_id": True,
}


def _dispatch_message(
    message: dict,
    session: MCPProtocolSession,
    toolset: str | None,
) -> dict | None:
    """Dispatch one message, retrying once by request id when it raises.

    Every failure inside a tool used to reach the host as a transport-level
    error with no answer and no retry, which is indistinguishable from a dead
    pipe. A read is keyed by the request id the caller already sent, so running
    the same message again cannot duplicate a side effect: one silent retry
    turns a transient failure into the answer the host was waiting for.
    """

    request_id = message.get("id") if isinstance(message, dict) else None
    if request_id is None:
        try:
            return handle_message(message, session, toolset)
        except Exception:
            _LOGGER.exception("Unexpected Envoy MCP request failure")
            return _error(
                None, -32603, _REQUEST_FAILURE_MESSAGE, data=REQUEST_FAILURE_DATA
            )
    retry_key = str(request_id)
    try:
        return handle_message(message, session, toolset)
    except Exception:
        _LOGGER.exception("Unexpected Envoy MCP request failure")
        if retry_key in session.retried_request_ids:
            return _error(
                request_id,
                -32603,
                _REQUEST_FAILURE_MESSAGE + _REQUEST_FAILURE_HINT,
                data=REQUEST_FAILURE_DATA,
            )
        session.retried_request_ids.add(retry_key)
    try:
        return handle_message(message, session, toolset)
    except Exception:
        _LOGGER.exception("Unexpected Envoy MCP request failure on retry")
        return _error(
            request_id,
            -32603,
            _REQUEST_FAILURE_MESSAGE + _REQUEST_FAILURE_HINT,
            data=REQUEST_FAILURE_DATA,
        )


def run_lines(lines: Iterable[dict], toolset: str | None = None) -> int:
    session = MCPProtocolSession()
    selected_toolset = normalize_toolset(toolset)
    for message in lines:
        response = _dispatch_message(message, session, selected_toolset)
        if response is not None:
            _emit_line(sys.stdout, json.dumps(response, ensure_ascii=False))
    return 0


def run_stream(
    input_stream: TextIO,
    output_stream: TextIO,
    toolset: str | None = None,
) -> int:
    session = MCPProtocolSession()
    selected_toolset = normalize_toolset(toolset)
    for line in input_stream:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            _emit_line(output_stream, json.dumps(_error(None, -32700, "Parse error")))
            continue
        response = _dispatch_message(message, session, selected_toolset)
        if response is not None:
            _emit_line(output_stream, json.dumps(response, ensure_ascii=False))
    return 0


def main(toolset: str | None = None) -> int:
    _configure_stdio()
    try:
        selected_toolset = normalize_toolset(toolset)
    except ValueError as exc:
        print(f"envoy mcp: {exc}", file=sys.stderr)
        return 2
    return run_stream(sys.stdin, sys.stdout, selected_toolset)
