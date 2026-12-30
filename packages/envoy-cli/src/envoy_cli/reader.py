from __future__ import annotations

import contextvars
import hashlib
import html
import io
import ipaddress
import json
import mimetypes
import os
import re
import socket
import shutil
import sys
import tempfile
import time
import zipfile
from contextvars import ContextVar
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from functools import wraps
from io import BytesIO
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import (
    parse_qsl,
    unquote,
    urlencode,
    urljoin,
    urlparse,
    urlunparse,
)

from ._lazy_module import lazy_attr, lazy_module

from .video import extract_public_subtitles, has_specialized_extractor
from . import comments
from .burned_subtitles import extract_burned_subtitles
from .subtitle_crosscheck import CrosscheckUnavailable, crosscheck_cues
from .netpolicy import (
    DEFAULT_FAKE_IP_RANGES,
    FAKE_IP_ENV_VAR,
    detected_proxy,
    explicit_proxy,
    is_fake_ip,
    is_unroutable_placeholder,
    proxy_plan,
)
from .platforms import (
    classify_public_url,
    extract_xhs_note_images,
    is_collection_url,
    is_creator_review,
    is_marketplace_page,
    is_platform_page,
)
from . import diagnosis, http_cache, storage
from .media import (
    MediaBudgetExceeded,
    MediaCapabilityMissing,
    MediaNoSpeech,
    MediaProcessingError,
    MediaUnsafeAddress,
    asr_model_cache_dir,
    download_audio_for_asr,
    download_video_for_frames,
    extract_video_frames,
    interprocess_file_lock,
    optional_interprocess_lock,
    media_runtime_status,
    probe_media_duration,
    probe_media_streams,
    transcribe_audio_file,
)
from .ocr import (
    DEFAULT_OCR_BACKEND,
    OCR_PIPELINE_REVISION,
    OCR_PROFILES,
    _engine_version,
    available_ocr_backends,
    extract_image_ocr,
    ocr_cache_key,
    resolve_ocr_language,
    select_ocr_backend,
)
from .pdf_render import (
    INSTALL_HINT as PDF_RENDER_INSTALL_HINT,
    PdfRenderUnavailable,
    render_backend_status,
    render_page_to_png,
)

try:
    # 契约 §3 的版式分析模块与本次改动同批交付；模块缺失时退回 extract_text 的
    # 流式阅读顺序，而不是让整个 PDF 读取失败。
    from .pdf_layout import analyse_runs as _pdf_analyse_runs
except ImportError:  # pragma: no cover - 只在未安装版式模块时走到
    _pdf_analyse_runs = None
from envoy_core.schemas.read_v1 import (
    Coverage,
    CoverageItem,
    ErrorCode,
    EvidenceCheckRequest,
    EvidenceCheckResponse,
    ExpandRequest,
    ExecutionState,
    HostDelivery,
    ImageContent,
    ImageRegionLocator,
    ImageInputCapability,
    MaterialBlock,
    MaterialKind,
    MaterialOrigin,
    MaterialReplayRequest,
    ReadError,
    ReadRequest,
    ReadResponse,
    ReadResult,
    ResourceRef,
    Relation,
    Need,
    Quality,
    MaterialSearchRequest,
    PdfLocator,
    TableContent,
    TextContent,
    Usage,
    VideoLocator,
    VideoContent,
    VisualObservationHistoryRequest,
    WebLocator,
)

# Imported on first use: every invocation paid for both of these even when it only
# needed the argument parser (see DEV/LIGHTWEIGHT-WINDOWS.md, L1).
httpx = lazy_module("httpx")
PdfReader = lazy_attr("pypdf", "PdfReader")

# Both modules import httpx at their own module scope; keeping them lazy keeps
# the network stack out of `envoy --version` and `import envoy_cli.reader`.
public_api_fallback = lazy_attr("envoy_cli.fallbacks", "public_api_fallback")
fetch_feed = lazy_attr("envoy_cli.feeds", "fetch_feed")
looks_like_feed_url = lazy_attr("envoy_cli.feeds", "looks_like_feed_url")


MAX_HTML_BYTES = 20 * 1024 * 1024
MAX_TEXT_SOURCE_BYTES = 20 * 1024 * 1024
MAX_PDF_BYTES = 64 * 1024 * 1024
MAX_PDF_PAGES = 500
MAX_TEXT_CHARS = 2_000_000
MAX_SEARCH_CACHE_CHARS = 256_000
MAX_IMAGES = 40
CHALLENGE_MARKERS = (
    "安全限制",
    "ip存在风险",
    "切换可靠网络",
    "访问过于频繁",
    "请求过于频繁",
    "当前笔记暂时无法浏览",
    "验证码",
    "安全验证",
    "人机验证",
    "登录后继续",
    "verify you are human",
    "checking your browser",
    "captcha",
    # Volcengine / ByteDance WAF interstitial: 36kr and other Chinese portals
    # serve this shell to a plain fetch and open the page only to a browser.
    "正在进行安全检测",
    "检测当前网络环境",
    "安全检测中",
    "just a moment",
    "enable javascript and cookies",
)
MAX_FETCH_ATTEMPTS = 3
MIN_EXPANSION_CHARS = 128
# Upper bound for the subtitle-discovery leg of a video read. Sites whose
# extractor negotiates against a signed API can stall for minutes; the page
# fallback must still get its turn inside the caller's budget.
_SUBTITLE_PHASE_SECONDS = 45
# A site's own JSON endpoint answers in a second or two; give it a short slice
# of the budget and fall through to the page when it cannot.
_PUBLIC_API_FALLBACK_SECONDS = 15
_PUBLIC_API_FALLBACK_MIN_CHARS = 200
# Below this a platform page is a script shell rather than content.
_THIN_PLATFORM_PAGE_CHARS = 300
_EXPIRED_MATERIAL_NEXT_ACTION = (
    "read the source URL again with envoy_read; a retained material can only be reused while its lease is alive"
)

MATERIAL_TTL_SECONDS = 7 * 24 * 60 * 60
MAX_CACHED_MATERIALS = 100
MAX_LOCATOR_QUOTE_CHARS = 120
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif")
DIRECT_VIDEO_SUFFIXES = (
    ".mp4", ".m4v", ".mov", ".webm", ".m3u8", ".ogv", ".avi", ".mkv",
    ".mpeg", ".mpg", ".3gp", ".ts", ".flv", ".wmv",
)
_READ_WORK_DEADLINE: ContextVar[float | None] = ContextVar(
    "envoy_read_work_deadline",
    default=None,
)
_DOWNLOAD_CHECKPOINTS: ContextVar[dict[str, Path] | None] = ContextVar(
    "envoy_download_checkpoints", default=None,
)
SAFE_VIDEO_QUERY_KEYS = {
    "v", "t", "start", "end", "list", "index", "share", "modal_id",
    "mid", "item_id", "lang", "p", "page", "download", "filename",
    "format", "quality", "source", "utm_source", "utm_medium", "utm_campaign",
}
TEXT_SUFFIXES = (
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".log", ".rst",
)
# ZIP container documents. They are parsed with the standard library only, so
# reading a .docx or .epub link costs nothing at install time.
OFFICE_SUFFIXES = (
    ".docx", ".docm", ".dotx", ".dotm",
    ".pptx", ".pptm", ".potx", ".potm", ".ppsx", ".ppsm",
    ".xlsx", ".xlsm", ".xltx", ".xltm",
    ".epub", ".odt", ".ods",
)
OFFICE_CONTENT_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    "application/vnd.ms-word.template.macroenabled.12",
    "application/vnd.ms-word.document.macroenabled.12",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "application/vnd.openxmlformats-officedocument.presentationml.template",
    "application/vnd.ms-powerpoint.presentation.macroenabled.12",
    "application/vnd.ms-powerpoint.template.macroenabled.12",
    "application/vnd.ms-powerpoint.slideshow.macroenabled.12",
    "application/epub+zip",
    "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.spreadsheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
    "application/vnd.ms-excel.template.macroenabled.12",
    "application/vnd.ms-excel.sheet.macroenabled.12",
    "application/zip",
}
RTF_SUFFIXES = (".rtf",)
RTF_CONTENT_TYPES = {"application/rtf", "text/rtf", "application/x-rtf"}
# Legacy binary Office files are OLE2 containers we do not parse; they get a
# clear "save it as .docx/.xlsx" answer instead of a generic HTML error.
LEGACY_OFFICE_SUFFIXES = (".doc", ".xls", ".ppt")
# Files Envoy cannot unpack, but which users hit often enough to deserve a
# concrete "save it as" answer instead of a binary-content error.
IWORK_SUFFIXES = (".pages", ".numbers", ".key")
BINARY_SHEET_SUFFIXES = (".xlsb",)
LEGACY_OFFICE_CONTENT_TYPES = {
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
}
_MAX_OFFICE_UNCOMPRESSED = 64 * 1024 * 1024
_MAX_OFFICE_ENTRIES = 4000
_SNIFF_MAX_BYTES = 1 << 20
_PRINTABLE_TABLES = ("utf-8", "gb18030")
TEXT_CONTENT_TYPES = {
    "application/atom+xml",
    "application/rss+xml",
    "application/rdf+xml",
    "application/x-rss+xml",
    "text/plain",
    "text/markdown",
    "text/csv",
    "text/tab-separated-values",
    "application/json",
    "application/xml",
    "text/xml",
    "application/yaml",
    "text/yaml",
    "application/x-yaml",
}
SENSITIVE_QUERY_KEYS = {
    "access_token",
    "api_key",
    "auth",
    "authorization",
    "code",
    "cookie",
    "email",
    "login",
    "passwd",
    "password",
    "phone",
    "pwd",
    "user",
    "username",
    "secret",
    "session",
    "signature",
    "sig",
    "token",
    "x-amz-signature",
    "x-goog-signature",
    "x-oss-signature",
}


class PublicPageError(RuntimeError):
    def __init__(
        self,
        message: str,
        code: ErrorCode = ErrorCode.SOURCE_UNAVAILABLE,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def _http_proxy_configured() -> bool:
    return any(
        os.getenv(name, "").strip()
        for name in (
            "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
            "ALL_PROXY", "all_proxy",
        )
    )


class DetectedPDF(PublicPageError):
    def __init__(self, source: dict):
        super().__init__("The URL resolved to a PDF document", ErrorCode.UNSUPPORTED_SOURCE)
        self.source = source


class DetectedOffice(PublicPageError):
    def __init__(self, source: dict) -> None:
        super().__init__("This URL serves a ZIP container document")
        self.source = source


class DetectedText(PublicPageError):
    def __init__(self, source: dict):
        super().__init__("The URL resolved to a text document", ErrorCode.UNSUPPORTED_SOURCE)
        self.source = source


class DetectedImage(PublicPageError):
    def __init__(self, source: dict):
        super().__init__("The URL resolved to an image document", ErrorCode.UNSUPPORTED_SOURCE)
        self.source = source


class DetectedMedia(PublicPageError):
    def __init__(self, source: dict):
        super().__init__("The URL resolved to a media document", ErrorCode.UNSUPPORTED_SOURCE)
        self.source = source


MAX_PAGE_HEADINGS = 200
MAX_PAGE_LINKS = 200
MAX_PAGE_LINK_CANDIDATES = 600
MAX_PAGE_TABLES = 20
MAX_PAGE_TABLE_ROWS = 50
MAX_PAGE_TABLE_COLUMNS = 20

_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK_BREAK_TAGS = {"p", "div", "li", "br", "tr", *_HEADING_TAGS}
_IGNORED_LINK_PREFIXES = ("javascript:", "data:", "mailto:", "tel:", "blob:")


def _page_inline_text(values) -> str:
    return " ".join(" ".join(str(value) for value in values).split())


class _PageParser(HTMLParser):
    _ignored_tags = {"script", "style", "noscript", "template", "svg", "nav", "footer", "aside", "header"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.images: list[dict[str, str]] = []
        self.video_urls: list[str] = []
        self.headings: list[dict[str, object]] = []
        self.links: list[dict[str, str]] = []
        self.tables: list[dict[str, object]] = []
        self.meta: dict[str, str] = {}
        self.headings_truncated = False
        self.links_truncated = False
        self.tables_truncated = False
        self._ignored_depth = 0
        self._in_title = False
        self._block_depth = 0
        self._heading_stack: list[dict[str, object]] = []
        self._link_stack: list[dict[str, object] | None] = []
        self._table_stack: list[dict[str, object] | None] = []
        self._cell_stack: list[dict[str, object]] = []

    def handle_starttag(self, tag: str, attrs):
        tag = tag.lower()
        attrs_map = dict(attrs)
        if tag in self._ignored_tags:
            self._ignored_depth += 1
        if tag == "title":
            self._in_title = True
        if self._ignored_depth == 0:
            self._capture_start(tag, attrs_map)
        if tag in _BLOCK_BREAK_TAGS:
            self.text_parts.append("\n")
            self._block_depth += 1
        if tag == "img" and self._ignored_depth == 0:
            src = (attrs_map.get("src") or attrs_map.get("data-src") or "").strip()
            if src:
                self.images.append({"url": src, "alt": (attrs_map.get("alt") or "").strip()})
        if tag in {"video", "source"} and self._ignored_depth == 0:
            src = (attrs_map.get("src") or "").strip()
            if src:
                self.video_urls.append(src)

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag in self._ignored_tags and self._ignored_depth:
            self._ignored_depth -= 1
        self._capture_end(tag)
        if tag in _BLOCK_BREAK_TAGS and self._block_depth:
            self.text_parts.append("\n")
            self._block_depth -= 1

    def handle_data(self, data: str):
        if self._ignored_depth:
            return
        value = data.strip()
        if not value:
            return
        if self._in_title:
            self.title_parts.append(value)
            return
        if self._link_stack:
            entry = self._link_stack[-1]
            if entry is not None:
                entry["parts"].append(value)
        if self._heading_stack:
            self._heading_stack[-1]["parts"].append(value)
        record = self._table_stack[-1] if self._table_stack else None
        if isinstance(record, dict) and record.get("in_caption"):
            record["caption_parts"].append(value)
            self.text_parts.append(value)
            return
        if self._cell_stack:
            cell = self._cell_stack[-1]
            cell["parts"].append(value)
            if cell["overflow"]:
                return
            self.text_parts.append(value)
            return
        if self._heading_stack:
            # Heading text is exposed as its own HEADING block; keeping it out of the
            # flat text avoids duplicating it as an ordinary paragraph.
            return
        self.text_parts.append(value)

    def _capture_start(self, tag: str, attrs_map: dict[str, str]) -> None:
        if tag in _HEADING_TAGS:
            if len(self._heading_stack) < 2:
                self._heading_stack.append({
                    "level": int(tag[1]),
                    "anchor": (attrs_map.get("id") or "").strip(),
                    "parts": [],
                })
            return
        if tag == "a":
            href = (attrs_map.get("href") or "").strip()
            if not href or href.lower().startswith(_IGNORED_LINK_PREFIXES):
                self._link_stack.append(None)
            else:
                self._link_stack.append({
                    "href": href,
                    "label": (attrs_map.get("aria-label") or attrs_map.get("title") or "").strip(),
                    "parts": [],
                })
            return
        if tag == "link":
            href = (attrs_map.get("href") or "").strip()
            rel = (attrs_map.get("rel") or "").lower().split()
            if href and "canonical" in rel and "canonical_url" not in self.meta:
                self.meta["canonical_url"] = href
            return
        if tag == "meta":
            name = (attrs_map.get("name") or attrs_map.get("property") or "").strip().lower()
            content = _page_inline_text([attrs_map.get("content") or ""])
            if not content:
                return
            if name == "description" and "description" not in self.meta:
                self.meta["description"] = content
            elif name == "og:description" and "description" not in self.meta:
                self.meta["description"] = content
            elif name == "og:title" and "og_title" not in self.meta:
                self.meta["og_title"] = content
            return
        if tag == "table":
            record: dict[str, object] | None = None
            if not self._table_stack and len(self.tables) < MAX_PAGE_TABLES:
                record = {
                    "rows": [],
                    "columns": [],
                    "caption_parts": [],
                    "caption": "",
                    "in_caption": False,
                    "truncated_rows": False,
                    "truncated_columns": False,
                    "row_index": 0,
                    "current_row": None,
                    "heading_index": len(self.headings),
                }
            elif not self._table_stack:
                self.tables_truncated = True
            self._table_stack.append(record)
            return
        if not self._table_stack:
            return
        record = self._table_stack[-1]
        if record is None:
            return
        if tag == "caption":
            record["in_caption"] = True
        elif tag == "tr":
            record["row_index"] = int(record["row_index"]) + 1
            record["current_row"] = {"cells": [], "header": True}
        elif tag in {"td", "th"}:
            row = record["current_row"]
            if not isinstance(row, dict):
                return
            if tag == "td":
                row["header"] = False
            overflow_row = int(record["row_index"]) > MAX_PAGE_TABLE_ROWS + 1
            overflow_column = len(row["cells"]) >= MAX_PAGE_TABLE_COLUMNS
            if overflow_row:
                record["truncated_rows"] = True
            elif overflow_column:
                record["truncated_columns"] = True
            self._cell_stack.append({"parts": [], "overflow": overflow_row or overflow_column})
            if not (overflow_row or overflow_column):
                self.text_parts.append(" ")

    def _capture_end(self, tag: str) -> None:
        if tag in _HEADING_TAGS:
            if self._heading_stack:
                heading = self._heading_stack.pop()
                text = _page_inline_text(heading["parts"])
                if text:
                    if len(self.headings) < MAX_PAGE_HEADINGS:
                        self.headings.append({
                            "level": heading["level"],
                            "text": text,
                            "anchor": heading["anchor"],
                        })
                    else:
                        self.headings_truncated = True
            return
        if tag == "a":
            if self._link_stack:
                entry = self._link_stack.pop()
                if isinstance(entry, dict):
                    text = _page_inline_text(entry["parts"]) or entry["label"]
                    if text:
                        if len(self.links) < MAX_PAGE_LINK_CANDIDATES:
                            self.links.append({"text": text, "href": entry["href"]})
                        else:
                            self.links_truncated = True
            return
        if tag == "table":
            if self._table_stack:
                record = self._table_stack.pop()
                if isinstance(record, dict):
                    row = record["current_row"]
                    if isinstance(row, dict):
                        self._finish_row(record, row)
                    record["current_row"] = None
                    caption = _page_inline_text(record["caption_parts"])
                    record["caption"] = caption
                    if record["rows"] or record["columns"] or caption:
                        self.tables.append(record)
                    if record["truncated_rows"] or record["truncated_columns"]:
                        self.tables_truncated = True
            return
        if not self._table_stack:
            return
        record = self._table_stack[-1]
        if record is None:
            return
        if tag == "caption":
            record["in_caption"] = False
        elif tag in {"td", "th"}:
            if self._cell_stack:
                cell = self._cell_stack.pop()
                row = record["current_row"]
                if isinstance(row, dict) and not cell["overflow"]:
                    text = _page_inline_text(cell["parts"])
                    if text:
                        row["cells"].append(text)
        elif tag == "tr":
            row = record["current_row"]
            if isinstance(row, dict):
                self._finish_row(record, row)
            record["current_row"] = None

    def _finish_row(self, record: dict[str, object], row: dict[str, object]) -> None:
        cells = [str(cell) for cell in row["cells"]]
        if not cells:
            return
        if int(record["row_index"]) == 1 and row["header"] and not record["columns"]:
            record["columns"] = cells
            return
        rows = record["rows"]
        if len(rows) < MAX_PAGE_TABLE_ROWS:
            rows.append(cells)
        else:
            record["truncated_rows"] = True


_HTML_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _DouyinDetailParser(_PageParser):
    """Only pass the requested detail subtree to the ordinary material parser."""

    def __init__(self, work_id):
        super().__init__()
        self.work_id = work_id
        self.matches = 0
        self.stack = []
        self.active = False

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        marker = fields.get("data-e2e") or ""
        work = fields.get("data-aweme-id")
        active = self.active
        if marker in {"video-detail", "video-desc"} and not self.stack:
            if work in (None, self.work_id):
                self.matches += 1
                active = True
        identity = " ".join(fields.get(key) or "" for key in ("class", "id", "data-e2e", "data-testid")).lower()
        if (work and work != self.work_id) or any(
            token in identity for token in ("recommend", "related-list", "comment-list")
        ):
            active = False
        if self.stack or active:
            if tag not in _HTML_VOID_TAGS:
                self.stack.append((tag, self.active))
                self.active = active
            if active:
                super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1][0] == tag:
            if self.active:
                super().handle_endtag(tag)
            _, self.active = self.stack.pop()

    def handle_data(self, data):
        if self.active:
            super().handle_data(data)


def _page_heading_blocks(parser: _PageParser, source_url: str) -> list[MaterialBlock]:
    blocks: list[MaterialBlock] = []
    ancestors: list[tuple[int, str]] = []
    for index, heading in enumerate(parser.headings, start=1):
        level = int(heading["level"])
        while ancestors and ancestors[-1][0] >= level:
            ancestors.pop()
        block_id = f"blk-heading-{index:04d}"
        anchor = str(heading.get("anchor") or "")
        text = str(heading["text"])
        blocks.append(MaterialBlock(
            id=block_id,
            kind=MaterialKind.HEADING,
            content=TextContent(type="text", text=text),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web",
                source_url=source_url,
                block_id=block_id,
                selector=f"h{level}" + (f"#{anchor}" if anchor else ""),
                quote=text[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            parent_id=ancestors[-1][1] if ancestors else "blk-title",
            order=index,
        ))
        ancestors.append((level, block_id))
    return blocks


def _page_structured_links(parser: _PageParser, base_url: str) -> tuple[list[dict[str, str]], bool]:
    links: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    truncated = parser.links_truncated
    base_host = (urlparse(base_url).hostname or "").lower()
    for item in parser.links:
        href = item["href"].strip()
        if not href:
            continue
        if href.lower().startswith(_IGNORED_LINK_PREFIXES):
            continue
        absolute = _redact_url(urljoin(base_url, href))
        if not absolute.lower().startswith(("http://", "https://")):
            continue
        text = item["text"] or absolute
        key = (text, absolute)
        if key in seen:
            continue
        seen.add(key)
        host = (urlparse(absolute).hostname or "").lower()
        if href.startswith("#"):
            kind = "anchor"
        elif host == base_host:
            kind = "internal"
        else:
            kind = "external"
        links.append({"text": text, "url": absolute, "kind": kind})
        if len(links) >= MAX_PAGE_LINKS:
            truncated = True
            break
    return links, truncated


def _page_table_blocks(parser: _PageParser, source_url: str, start_order: int) -> list[MaterialBlock]:
    blocks: list[MaterialBlock] = []
    for index, table in enumerate(parser.tables, start=1):
        columns = [str(cell) for cell in table.get("columns") or []]
        rows = [[str(cell) for cell in row] for row in table.get("rows") or []]
        if not columns and not rows:
            continue
        block_id = f"blk-table-{index:04d}"
        caption = str(table.get("caption") or "") or None
        heading_index = int(table.get("heading_index") or 0)
        parent_id = f"blk-heading-{heading_index:04d}" if heading_index else "blk-title"
        quote_source = caption or (columns[0] if columns else (rows[0][0] if rows and rows[0] else ""))
        unresolved: list[str] = []
        if table.get("truncated_rows"):
            unresolved.append(f"Table rows beyond {MAX_PAGE_TABLE_ROWS} were not extracted")
        if table.get("truncated_columns"):
            unresolved.append(f"Table columns beyond {MAX_PAGE_TABLE_COLUMNS} were not extracted")
        blocks.append(MaterialBlock(
            id=block_id,
            kind=MaterialKind.TABLE,
            content=TableContent(type="table", columns=columns, rows=rows, caption=caption),
            origin=MaterialOrigin.TABLE_PARSE,
            locator=WebLocator(
                type="web",
                source_url=source_url,
                block_id=block_id,
                selector="table",
                quote=quote_source[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            parent_id=parent_id,
            order=start_order + index - 1,
            quality=Quality(unresolved=unresolved),
        ))
    return blocks


def _page_structure_details(
    parser: _PageParser,
    base_url: str,
    heading_blocks: list[MaterialBlock],
    table_blocks: list[MaterialBlock],
    page_links: list[dict[str, str]],
    links_truncated: bool,
) -> dict[str, object]:
    headings = []
    for index, block in enumerate(heading_blocks):
        heading = parser.headings[index]
        headings.append({
            "block_id": block.id,
            "level": int(heading["level"]),
            "text": block.content.text,
            "anchor": str(heading.get("anchor") or "") or None,
        })
    tables = [
        {
            "block_id": block.id,
            "rows": len(block.content.rows),
            "columns": len(block.content.columns),
            "caption": block.content.caption,
            "truncated": bool(block.quality and block.quality.unresolved),
        }
        for block in table_blocks
    ]
    canonical = parser.meta.get("canonical_url", "")
    details: dict[str, object] = {
        "headings": headings,
        "headings_truncated": parser.headings_truncated,
        "page_links": page_links,
        "links_truncated": links_truncated,
        "tables": tables,
        "tables_truncated": parser.tables_truncated,
        "canonical_url": _redact_url(urljoin(base_url, canonical)) if canonical else None,
        "description": parser.meta.get("description") or None,
        "og_title": parser.meta.get("og_title") or None,
    }
    # A page without headings, links, tables or head metadata keeps its previous
    # response shape; the structure keys only cost tokens when there is structure.
    if not any((
        headings,
        page_links,
        tables,
        details["canonical_url"],
        details["description"],
        details["og_title"],
    )):
        return {}
    return details


class _DouyinNoteGalleryParser(HTMLParser):
    _excluded_markers = (
        "recommend", "related", "related-list", "video-playing-item",
        "avatar", "profile", "comment", "feed",
    )
    _gallery_markers = ("note-image", "image-list", "swiper", "album")

    def __init__(self, source_url: str):
        super().__init__(convert_charrefs=True)
        self.source_url = source_url
        self.images: list[dict[str, str]] = []
        self.total_count: int | None = None
        self._note_depth = 0
        self._gallery_depth = 0
        self._excluded_depth = 0
        self._stack: list[tuple[bool, bool, bool]] = []

    def handle_starttag(self, tag: str, attrs):
        attrs_map = dict(attrs)
        identity = " ".join(str(attrs_map.get(key) or "") for key in (
            "class", "id", "data-e2e", "data-testid",
        )).lower()
        excluded = any(marker in identity for marker in self._excluded_markers)
        note_region = (
            attrs_map.get("data-e2e") == "note-detail"
            or "note-detail-container" in identity
        )
        gallery = self._note_depth > 0 and any(
            marker in identity for marker in self._gallery_markers
        )
        if tag.lower() not in _HTML_VOID_TAGS:
            self._stack.append((note_region, gallery, excluded))
        if note_region:
            self._note_depth += 1
        if gallery:
            self._gallery_depth += 1
            for key in ("data-total", "data-count", "data-image-count"):
                try:
                    count = int(attrs_map.get(key))
                except (TypeError, ValueError):
                    continue
                if count >= len(self.images):
                    self.total_count = count
                    break
        if excluded:
            self._excluded_depth += 1
        if tag.lower() != "img" or self._gallery_depth <= 0 or self._excluded_depth:
            return
        src = next((
            str(attrs_map.get(key) or "").strip()
            for key in ("src", "data-src", "data-lazy-src", "data-origin-src")
            if str(attrs_map.get(key) or "").strip()
        ), "")
        if not src:
            srcset = str(attrs_map.get("srcset") or "").strip()
            if srcset:
                src = srcset.split(",")[0].strip().split(" ")[0]
        if src:
            absolute = urljoin(self.source_url, src)
            if absolute not in {image["url"] for image in self.images}:
                self.images.append({
                    "url": absolute,
                    "alt": str(attrs_map.get("alt") or "").strip(),
                })

    def handle_endtag(self, _tag: str):
        if not self._stack:
            return
        note_region, gallery, excluded = self._stack.pop()
        if note_region:
            self._note_depth = max(0, self._note_depth - 1)
        if gallery:
            self._gallery_depth = max(0, self._gallery_depth - 1)
        if excluded:
            self._excluded_depth = max(0, self._excluded_depth - 1)


def extract_douyin_note_gallery(html: str, source_url: str) -> tuple[list[dict[str, str]], int | None]:
    parser = _DouyinNoteGalleryParser(source_url)
    parser.feed(html)
    parser.close()
    return parser.images, parser.total_count


PUBLIC_URL = "public"
POLICY_REJECTION = "policy"
DNS_FAILURE = "dns"


def _public_url_rejection(value: str, dns_cache: dict[str, str] | None = None) -> str | None:
    """Why a URL must not be fetched, or ``None`` for a public HTTP(S) URL.

    The verdict is one value rather than a bool because the read path has to
    tell a policy refusal (loopback, private address, embedded credentials)
    from a host name that simply does not resolve; those are different errors
    and one of them is retryable. A host's verdict is cached as this reason,
    so a read attempt resolves a name once and the error code cannot flip
    between two lookups taken milliseconds apart.
    """

    try:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return POLICY_REJECTION
        if parsed.username or parsed.password:
            return POLICY_REJECTION
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith(".localhost"):
            return POLICY_REJECTION
        try:
            addresses = {ipaddress.ip_address(host)}
        except ValueError:
            if dns_cache is not None and host in dns_cache:
                cached = dns_cache[host]
                return None if cached == PUBLIC_URL else cached
            try:
                addresses = {
                    ipaddress.ip_address(item[4][0])
                    for item in socket.getaddrinfo(
                        host,
                        parsed.port or (443 if parsed.scheme == "https" else 80),
                    )
                }
            except OSError:
                if dns_cache is not None:
                    dns_cache[host] = DNS_FAILURE
                return DNS_FAILURE
            verdict = PUBLIC_URL if _all_global(addresses, from_name=True) else POLICY_REJECTION
            if dns_cache is not None:
                dns_cache[host] = verdict
            return None if verdict == PUBLIC_URL else verdict
        return None if _all_global(addresses) else POLICY_REJECTION
    except (ValueError, TypeError):
        return POLICY_REJECTION


def _all_global(addresses: set, *, from_name: bool = False) -> bool:
    if not addresses:
        return False
    if all(address.is_global for address in addresses):
        return True
    if not from_name:
        return False
    # A hijacking resolver answers a name's AAAA query with a placeholder from
    # its own range (see netpolicy.PLACEHOLDER_V6_RANGES), so a perfectly public
    # name arrives as one real IPv4 address plus one unroutable IPv6 stand-in.
    # The stand-in names no destination and must not condemn the name; a private
    # address arriving beside it still does.
    reachable = {
        address for address in addresses if not is_unroutable_placeholder(address)
    }
    if not reachable:
        return False
    if all(address.is_global for address in reachable):
        return True
    # Only a name can be answered by a fake-IP proxy. Every remaining address has
    # to be in the placeholder pool: a name that resolves to the pool *and* to a
    # private address is still the machine's own network, not a proxy answer.
    return all(is_fake_ip(address) for address in reachable)


_GOOGLE_DOC_FORMATS = {"document": "docx", "spreadsheets": "xlsx", "presentation": "pptx"}


def _with_flag(parsed, flag: str) -> str:
    """Ask a share link for the bytes while leaving its other parameters alone.

    Re-encoding the whole query would rewrite values like `resid=ABC!123`, so the
    raw parameter text is kept and only the requested flag is replaced.
    """

    kept = [
        part
        for part in parsed.query.split("&")
        if part and not part.startswith(f"{flag}=")
    ]
    kept.append(f"{flag}=1")
    return parsed._replace(query="&".join(kept)).geturl()


def share_export_url(url: str) -> str:
    """Turn a share/view link into the URL that returns the file itself.

    Drive and Docs answer their share links with a JavaScript shell, so a reader
    that fetches the link as written sees an empty page. Their export endpoints
    return the bytes under the same permissions. Dropbox is the same story with
    `dl=0` instead of `dl=1`. Anything unrecognised is returned unchanged.
    """

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host in {"drive.google.com", "docs.google.com"}:
        if host == "drive.google.com" and parsed.path == "/open":
            file_id = dict(parse_qsl(parsed.query, keep_blank_values=True)).get("id", "").strip()
            if file_id:
                return f"https://drive.google.com/uc?export=download&id={file_id}"
        segments = [part for part in parsed.path.split("/") if part]
        if len(segments) >= 3 and segments[1] == "d":
            kind, file_id = segments[0], segments[2]
            if kind == "file" and host == "drive.google.com":
                return f"https://drive.google.com/uc?export=download&id={file_id}"
            if kind in _GOOGLE_DOC_FORMATS and host == "docs.google.com":
                return (
                    f"https://docs.google.com/{kind}/d/{file_id}/export"
                    f"?format={_GOOGLE_DOC_FORMATS[kind]}"
                )
        return url
    if host == "1drv.ms" or host == "onedrive.live.com":
        return _with_flag(parsed, "download")
    if (host == "dropbox.com" or host.endswith(".dropbox.com")) and (
        host != "dl.dropboxusercontent.com"
    ):
        return _with_flag(parsed, "dl")
    return url


def _is_public_http_url(value: str, dns_cache: dict[str, str] | None = None) -> bool:
    return _public_url_rejection(value, dns_cache) is None


def _is_sensitive_query_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9_-]", "", key.lower())
    return normalized in SENSITIVE_QUERY_KEYS or normalized.endswith(("_token", "_secret", "_signature"))


def _video_handoff_url_is_safe(value: str) -> bool:
    parsed = urlparse(value)
    if parsed.username or parsed.password or parsed.fragment:
        return False
    for key, _item in parse_qsl(parsed.query, keep_blank_values=True):
        normalized = re.sub(r"[^a-z0-9_-]", "", key.lower())
        if _is_sensitive_query_key(key):
            return False
        if normalized not in SAFE_VIDEO_QUERY_KEYS and not normalized.startswith("utm_"):
            return False
    return True


def _redact_url(value: str) -> str:
    parsed = urlparse(value)
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = host
    if port is not None:
        netloc = f"{netloc}:{port}"
    safe_query = [
        (key, "[REDACTED]" if _is_sensitive_query_key(key) else item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
    ]
    return urlunparse((
        parsed.scheme,
        netloc,
        parsed.path,
        parsed.params,
        urlencode(safe_query),
        "",
    ))


def _media_origin(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        return f"{parsed.scheme}://{host}"
    netloc = f"{host}:{port}" if port is not None else host
    return f"{parsed.scheme}://{netloc}"


def _visual_source_identity(value: str) -> str:
    parsed = urlparse(value)
    safe_query = [
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not _is_sensitive_query_key(key)
    ]
    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        urlencode(safe_query),
        "",
    ))


def _clean_text(values: list[str]) -> str:
    text = "\n".join(values)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_TEXT_CHARS]


def _goal_terms(goal: str) -> list[str]:
    terms = []
    for item in re.split(r"[\s,，。.!！?？:：;；/、()\[\]{}]+", str(goal or "").lower()):
        value = item.strip()
        if len(value) >= 2 and value not in terms:
            terms.append(value)
    return terms[:24]


def _goal_score(value: str, terms: list[str]) -> int:
    haystack = str(value or "").lower()
    score = 0
    for term in terms:
        if term.isascii() and term.isalnum():
            score += len(re.findall(
                rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])",
                haystack,
            ))
        else:
            score += haystack.count(term)
    return score


def _is_probable_ui_image(image: dict) -> bool:
    image_url = urlparse(str(image.get("url") or ""))
    filename = image_url.path.rsplit("/", 1)[-1]
    normalized = re.sub(r"([a-z])([A-Z])", r"\1 \2", filename).lower()
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    markers = {
        "avatar", "background", "bg", "btn", "button", "close", "icon",
        "logo", "loading", "placeholder", "sprite",
    }
    return bool(markers & set(normalized.split()))


def _safe_visual_candidates(
    images: list[dict],
    page_url: str,
    dns_cache: dict[str, str],
) -> tuple[list[dict], int]:
    selected = []
    seen_urls = set()
    skipped_sensitive = 0
    for rank, image in enumerate(images, start=1):
        image_url = urljoin(page_url, str(image.get("url") or ""))
        if any(
            _is_sensitive_query_key(key)
            for key, _value in parse_qsl(urlparse(image_url).query, keep_blank_values=True)
        ):
            skipped_sensitive += 1
            continue
        if image_url in seen_urls or not _is_public_http_url(image_url, dns_cache):
            continue
        seen_urls.add(image_url)
        source_index = int(image.get("source_index", rank - 1))
        block_id = f"blk-image-{source_index + 1:04d}"
        resource_id = f"resource-{hashlib.sha256(image_url.encode()).hexdigest()[:16]}"
        selected.append({
            "image": image,
            "image_url": image_url,
            "block_id": block_id,
            "resource_id": resource_id,
            "source_index": source_index,
        })
    return selected, skipped_sensitive


_IMAGE_NOTE_OCR_PROFILE = "balanced"
_IMAGE_NOTE_OCR_MAX_IMAGES = 12
_IMAGE_DOWNLOAD_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _is_cjk_char(char: str) -> bool:
    code = ord(char)
    return (
        0x2E80 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFFEF
        or 0x3000 <= code <= 0x303F
    )


def _merge_ocr_region_text(regions: list[dict]) -> str:
    """Join OCR regions into readable text, keeping CJK tight and line breaks.

    ``bbox`` follows the contract's normalized corner form: left, top, right,
    bottom. Regions are clustered into lines by vertical overlap, so words that
    sit on the same line but differ slightly in height stay together.
    """
    rows: list[tuple[float, float, float, float, str]] = []
    for region in regions:
        text = str(region.get("text") or "").strip()
        bbox = region.get("bbox")
        if not text or not isinstance(bbox, list) or len(bbox) != 4:
            continue
        try:
            left, top, right, bottom = (float(value) for value in bbox)
        except (TypeError, ValueError):
            continue
        if right <= left or bottom <= top:
            continue
        rows.append((top, left, right, bottom, text))
    if not rows:
        return ""
    rows.sort(key=lambda row: (row[0], row[1]))

    lines: list[dict] = []
    for top, left, right, bottom, text in rows:
        height = bottom - top
        target: dict | None = None
        for line in reversed(lines[-6:]):
            overlap = min(bottom, line["bottom"]) - max(top, line["top"])
            if overlap > 0.5 * min(height, line["bottom"] - line["top"]):
                target = line
                break
        if target is None:
            lines.append({"top": top, "bottom": bottom, "items": [(left, text)]})
        else:
            target["top"] = min(target["top"], top)
            target["bottom"] = max(target["bottom"], bottom)
            target["items"].append((left, text))

    rendered: list[str] = []
    for line in sorted(lines, key=lambda item: (item["top"], item["items"][0][0])):
        pieces: list[str] = []
        for _left, text in sorted(line["items"], key=lambda entry: entry[0]):
            if not pieces:
                pieces.append(text)
            elif _is_cjk_char(text[0]) or _is_cjk_char(pieces[-1][-1]):
                pieces.append(text)
            else:
                pieces.append(" " + text)
        rendered.append("".join(pieces))
    return "\n".join(rendered).strip()


def _prefetch_gallery_images(
    images: list[dict],
    *,
    max_bytes: int,
    dns_cache: dict[str, str],
) -> dict[str, tuple[Path, str]]:
    """Download a gallery's pictures so a host that reads local files gets them.

    This must not depend on OCR being installed: a host that declared
    ``image_input: local_file`` wants the original picture, and the words are a
    bonus only when this machine can read them.
    """
    files: dict[str, tuple[Path, str]] = {}
    for item in images[:_IMAGE_NOTE_OCR_MAX_IMAGES]:
        try:
            files[item["resource_id"]] = _download_image_for_ocr(
                item["image_url"],
                max_bytes=max_bytes,
                dns_cache=dns_cache,
            )
        except (OSError, httpx.HTTPError, PublicPageError, ValueError):
            continue
    return files


def _image_note_ocr_text(
    images: list[dict],
    *,
    profile: str,
    language: str,
    backend: str,
    max_bytes: int,
    dns_cache: dict[str, str],
    downloads: dict[str, tuple[Path, str]] | None = None,
    prefetched: dict[str, tuple[Path, str]] | None = None,
) -> dict[str, str]:
    """OCR an image post's gallery so the words of the post come back as text.

    An image post carries no body text in the page: without this the caller only
    receives image references and cannot say what the post contains.
    """
    texts: dict[str, str] = {}
    if not images:
        return texts
    if not profile:
        try:
            if not any(available_ocr_backends().values()):
                return texts
        except (OSError, ValueError, RuntimeError):
            return texts
        profile = _IMAGE_NOTE_OCR_PROFILE
    for item in images[:_IMAGE_NOTE_OCR_MAX_IMAGES]:
        try:
            reused = (prefetched or {}).get(item["resource_id"])
            if reused is not None:
                image_path, image_sha256 = reused
            else:
                image_path, image_sha256 = _download_image_for_ocr(
                    item["image_url"],
                    max_bytes=max_bytes,
                    dns_cache=dns_cache,
                )
            if downloads is not None:
                downloads[item["resource_id"]] = (image_path, image_sha256)
            result = _read_cached_image_ocr(
                image_path,
                image_sha256,
                profile=profile,
                language=language,
                backend=backend,
            )
        except (OSError, ValueError, PublicPageError, MediaBudgetExceeded, RuntimeError):
            continue
        merged = _merge_ocr_region_text(result.get("regions") or [])
        if merged:
            texts[item["resource_id"]] = merged
    return texts


def _download_image_for_ocr(
    image_url: str,
    *,
    max_bytes: int,
    dns_cache: dict[str, str],
) -> tuple[Path, str]:
    if not _is_public_http_url(image_url, dns_cache):
        raise PublicPageError("OCR image URL is not a public HTTP(S) address")
    parsed = urlparse(image_url)
    image_headers = {
        "User-Agent": _IMAGE_DOWNLOAD_USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        # Image CDNs behind a gallery check the referrer; without it they serve
        # an HTML error page instead of the picture.
        "Referer": f"{parsed.scheme}://{parsed.netloc}/",
    }
    root = _material_root() / "ocr-inputs"
    root.mkdir(mode=0o700, exist_ok=True)
    # Image CDNs are often reachable only through the network the rest of the
    # page was read through. A direct connection that times out or is refused
    # says nothing about the image, so walk the same direct-then-proxy plan the
    # HTML fetch uses instead of giving up on the picture.
    last_error: Exception | None = None
    for proxy in proxy_plan():
        connect_timeout = 10 if proxy is None else 6
        current_url = image_url
        try:
            with httpx.Client(
                timeout=httpx.Timeout(connect_timeout, read=45),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as client:
                for _ in range(5):
                    if not _is_public_http_url(current_url, dns_cache):
                        raise PublicPageError("OCR image redirect resolved to a non-public address")
                    with client.stream("GET", current_url, headers=image_headers) as response:
                        if response.status_code in {301, 302, 303, 307, 308}:
                            location = response.headers.get("location")
                            if not location:
                                raise PublicPageError("OCR image returned an invalid redirect")
                            current_url = urljoin(current_url, location)
                            continue
                        return _download_image_response(response, root, max_bytes)
            raise PublicPageError("OCR image exceeded redirect limit")
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
            continue
    raise PublicPageError(
        "OCR image could not be fetched directly or through the configured proxy",
        ErrorCode.NETWORK_ERROR,
    ) from last_error


def _download_image_response(response, root: Path, max_bytes: int) -> tuple[Path, str]:
    response.raise_for_status()
    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
    if not content_type.startswith("image/"):
        raise PublicPageError(
            f"OCR source returned unsupported content type: {content_type or 'unknown'}",
            ErrorCode.UNSUPPORTED_SOURCE,
        )
    extension = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/bmp": ".bmp",
        "image/tiff": ".tiff",
        "image/gif": ".gif",
    }.get(content_type, ".img")
    digest = hashlib.sha256()
    temporary = tempfile.NamedTemporaryFile(
        prefix=".ocr-", suffix=extension, dir=root, delete=False
    )
    total = 0
    try:
        with temporary:
            for chunk in response.iter_bytes(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise MediaBudgetExceeded("OCR image exceeded max_download_bytes")
                digest.update(chunk)
                temporary.write(chunk)
            temporary.flush()
            os.fsync(temporary.fileno())
        target = root / f"{digest.hexdigest()}{extension}"
        legacy_target = root / f"{digest.hexdigest()}.img"
        if not target.exists() and legacy_target.is_file():
            try:
                legacy_target.rename(target)
            except OSError:
                target = legacy_target
        if not target.exists():
            os.replace(temporary.name, target)
        else:
            Path(temporary.name).unlink(missing_ok=True)
        return target, digest.hexdigest()
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def _ocr_zero_confidence_regions(regions) -> int:
    count = 0
    for region in regions or []:
        try:
            count += float(region.get("confidence") or 0) <= 0
        except (AttributeError, TypeError, ValueError):
            continue
    return count


def _read_cached_image_ocr(
    image_path: Path,
    image_sha256: str,
    *,
    profile: str,
    language: str,
    backend: str = DEFAULT_OCR_BACKEND,
) -> dict:
    cache_root = _material_root() / "ocr-cache"
    cache_root.mkdir(mode=0o700, exist_ok=True)
    available = available_ocr_backends()
    selected_backend = select_ocr_backend(backend, available=available)
    # The lookup key has to be computable before extraction, so it uses the
    # language the backend is configured for. Environment-aware backends (the
    # Tesseract traineddata fallback) may report a narrower language in the
    # result, and the entry is still stored under this stable key.
    cache_language = resolve_ocr_language(selected_backend, language)
    cache_engine_version = (
        f"{_engine_version(selected_backend)}+{OCR_PIPELINE_REVISION}"
    )
    key = ocr_cache_key(
        image_sha256,
        profile=profile,
        language=cache_language,
        backend=selected_backend,
        engine_version=cache_engine_version,
    )
    cache_path = cache_root / f"{key}.json"
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(cached, dict) and cached.get("source_sha256") == image_sha256:
            return {**cached, "cache_hit": True}
    except (FileNotFoundError, OSError, ValueError):
        pass
    result = extract_image_ocr(
        image_path,
        profile=profile,
        language=language,
        backend=selected_backend,
        available=available,
    )
    result_backend = str(result.get("backend") or selected_backend)
    result_language = str(result.get("language") or cache_language)
    cache_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8", newline="")
    try:
        cache_path.chmod(0o600)
    except OSError:
        pass
    return {
        **result,
        "backend": result_backend,
        "language": result_language,
        "cache_hit": False,
    }


def _goal_candidates(text: str, terms: list[str], limit: int = 5) -> list[dict]:
    if not terms:
        return []
    candidates = []
    cursor = 0
    for paragraph in re.split(r"\n{2,}", text):
        paragraph = paragraph.strip()
        if not paragraph:
            cursor += 2
            continue
        offset = text.find(paragraph, cursor)
        if offset < 0:
            offset = cursor
        score = _goal_score(paragraph, terms)
        if score:
            candidates.append({
                "offset": offset,
                "end_offset": offset + len(paragraph),
                "score": score,
                "snippet": paragraph[:MAX_LOCATOR_QUOTE_CHARS],
            })
        cursor = offset + len(paragraph)
    return sorted(candidates, key=lambda item: (-item["score"], item["offset"]))[:limit]


def _estimated_tokens(value: str | int) -> int:
    if isinstance(value, int):
        return max(0, (value + 3) // 4)
    non_ascii_count = sum(1 for character in value if ord(character) > 0x7F)
    ascii_count = len(value) - non_ascii_count
    return non_ascii_count + (ascii_count + 3) // 4


def _token_budget_details(request, returned_tokens: int, remaining_text: str) -> dict:
    response_limit = request.budget.max_response_tokens
    total_limit = request.budget.max_total_response_tokens
    if response_limit is None and total_limit is None:
        return {}
    limits = [int(value) for value in (response_limit, total_limit) if value is not None]
    return {
        "estimated_returned_tokens": returned_tokens,
        "estimated_remaining_tokens": _estimated_tokens(remaining_text),
        "estimated_token_basis": "ascii4_nonascii1_v1",
        "estimated_token_scope": "returned_material_text_only",
        "token_budget": response_limit,
        "total_token_budget": total_limit,
        "remaining_tokens": max(0, min(limits) - returned_tokens),
        "returned_tokens": returned_tokens,
    }


def _take_text_budgeted(
    text: str,
    offset: int,
    max_chars: int,
    max_tokens: int | None,
) -> tuple[str, int]:
    if max_tokens is None:
        return _take_text_range(text, offset, max_chars)
    if max_tokens <= 0 or max_chars <= 0:
        return "", offset
    high = min(len(text), offset + max_chars)
    ascii_count = 0
    non_ascii_count = 0
    budget_end = offset
    for index in range(offset, high):
        if ord(text[index]) > 0x7F:
            non_ascii_count += 1
        else:
            ascii_count += 1
        if non_ascii_count + (ascii_count + 3) // 4 > max_tokens:
            break
        budget_end = index + 1
    content, end = _take_text_range(text, offset, budget_end - offset)
    while content and _estimated_tokens(content) > max_tokens:
        content = content[:-1]
        end -= 1
    return content, end


def _unseen_ranges(start: int, end: int, returned_ranges: list[list[int]]) -> list[tuple[int, int]]:
    segments = [(start, end)]
    for returned_start, returned_end in returned_ranges:
        remaining = []
        for segment_start, segment_end in segments:
            if returned_end <= segment_start or returned_start >= segment_end:
                remaining.append((segment_start, segment_end))
                continue
            if segment_start < returned_start:
                remaining.append((segment_start, returned_start))
            if returned_end < segment_end:
                remaining.append((returned_end, segment_end))
        segments = remaining
        if not segments:
            break
    return segments


def _merge_ranges(ranges: list[list[int]]) -> list[list[int]]:
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _response_char_budget(request) -> int:
    return int(request.budget.max_response_chars)


def _source_text_was_truncated(values: list[str]) -> bool:
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(values)).strip()
    return len(text) > MAX_TEXT_CHARS


# A challenge interstitial is a stub page: title, one sentence of script or a
# captcha box. Read as full text those markers also show up inside real
# articles -- a release note that discusses captchas, a security-industry post,
# this project's own changelog -- so a marker only counts when the title
# carries it or the page body is too short to be the source itself.
CHALLENGE_MARKER_MAX_CHARS = 400


def _looks_like_access_challenge(title: str, text: str) -> bool:
    title_haystack = title.lower()
    if title_haystack.strip() == "sina visitor system" or any(marker in title_haystack for marker in CHALLENGE_MARKERS):
        return True
    if len(text.strip()) > CHALLENGE_MARKER_MAX_CHARS:
        return False
    haystack = f"{title}\n{text}".lower()
    return any(marker in haystack for marker in CHALLENGE_MARKERS)


MISSING_PAGE_MARKERS = (
    "你访问的页面不见了",
    "笔记不存在",
    "笔记已删除",
    "该内容已被删除",
    "内容已删除",
    "page not found",
    "this page does not exist",
)


def _looks_like_missing_page(title: str, text: str) -> bool:
    haystack = f"{title}\n{text}".lower()
    return any(marker in haystack for marker in MISSING_PAGE_MARKERS)


EGRESS_CHALLENGE_MARKERS = (
    "安全限制",
    "ip存在风险",
    "ip 存在风险",
    "切换可靠网络",
    "访问过于频繁",
    "请求过于频繁",
    "too many requests",
    "300012",
    "请求存在异常",
    "限制本次访问",
)


LOGIN_WALL_MARKERS = (
    "log in to continue",
    "sign in to continue",
    "you must be logged in",
    "sign up for instagram",
    "log in to instagram",
    "post isn't available",
    "this post isn't available",
    "create an account to continue",
    "join to view",
    "登录后查看",
    "登录后继续",
    "请先登录",
    "扫码登录",
)
LOGIN_WALL_MAX_CHARS = 600
# A redirect-based wall (github.com/settings/profile -> /login) names itself
# only in the title and the field labels, and the form chrome alone can pass 600
# characters, so the phrase list above misses it. Its title still starts with
# the verb of the form, which is what keeps a help article titled "Log in to X"
# from matching here.
LOGIN_FORM_TITLE = re.compile(
    r"^(?:sign\s*in|signin|log\s*in|login|登录|登陆)\b|^(?:登录|登陆)", re.IGNORECASE
)
LOGIN_FORM_MAX_CHARS = 1500


def _looks_like_login_form(title: str, text: str) -> bool:
    """True when the page *is* a username/password form, not an article about one."""

    if not LOGIN_FORM_TITLE.match((title or "").strip()):
        return False
    stripped = text.strip()
    if not stripped or len(stripped) > LOGIN_FORM_MAX_CHARS:
        return False
    lowered = stripped.lower()
    has_secret_field = "password" in lowered or "密码" in stripped
    if not has_secret_field:
        return False
    return any(
        marker in lowered
        for marker in ("forgot password", "sign in", "log in", "continue", "submit")
    ) or "忘记密码" in stripped


def _looks_like_login_wall(title: str, text: str) -> bool:
    """A short page that is a sign-in prompt rather than the source itself.

    Pointing a reader at a login wall yields a plausible-looking excerpt that is
    entirely about logging in. Counting that as partial text would inflate
    coverage with text the human already knows; the honest answer is "this page
    wants a session".
    """

    if _looks_like_login_form(title, text):
        return True
    if len(text.strip()) > LOGIN_WALL_MAX_CHARS:
        return False
    haystack = f"{title}\n{text}".lower()
    return any(marker in haystack for marker in LOGIN_WALL_MARKERS)


def _looks_like_machine_error_payload(text: str) -> bool:
    """True when a browser-read "page" is really a JSON error envelope.

    Some sites answer an automated visit with a 200 response whose body is a
    short JSON object such as ``{"error":{"message":"...restricted..."}}``.
    Parsed as HTML that becomes a hundred characters of error JSON, which would
    be handed to the caller as if it were the page's material.
    """

    stripped = text.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return False
    if len(stripped) > 600 or "\n\n" in stripped:
        return False
    lowered = stripped.lower()
    if any(marker in lowered for marker in ('"error"', '"errmsg"', '"errorcode"')):
        return True
    code = re.search(r'"code"\s*:\s*(-?\d+)', lowered)
    return bool(code and code.group(1) not in {"0", "200"})


def _challenge_suggests_egress_issue(title: str, text: str) -> bool:
    """True when a block page blames the network exit rather than the visitor."""
    haystack = f"{title}\n{text}".lower()
    return any(marker in haystack for marker in EGRESS_CHALLENGE_MARKERS)


MARKETPLACE_BLOCK_MARKERS = (
    "非法访问",
    "访问受限",
    "访问异常",
    "网络不见了",
    "暂时没有推荐",
    "暂时无法展示",
    "页面加载失败",
    "亲，小二正忙",
    "pc-frequent-pro",
    "请稍后重试",
)


def _challenge_suggests_marketplace_block(
    url: str, title: str, text: str, *, headings: list[dict] | None = None
) -> bool:
    """True when a marketplace answered with a risk-control shell.

    Xianyu and JD ship an app shell that a static fetch cannot render, and the
    shell they serve to a throttled request says so in its own words. Left to
    the duration checks that follow, that shell reads as a thin but valid page
    and is reported as partial content -- an item that loaded with no price and
    no title. The wording only counts on the four marketplace hosts, because
    "请稍后重试" is ordinary copy everywhere else.
    """

    if not is_marketplace_page(url):
        return False
    haystack = f"{title}\n{text}"
    return any(marker in haystack for marker in MARKETPLACE_BLOCK_MARKERS) or (
        "请使用正常浏览器访问闲鱼" in text
        and any(heading["text"] == "非法访问" for heading in (headings or [])[:3])
    )


def _read_with_isolated_browser(
    request: ReadRequest,
    source_url: str,
    dns_cache: dict[str, str],
    only_proxy: bool = False,
):
    from . import browser

    def user_action(url: str) -> None:
        print(
            "Envoy opened its isolated browser for "
            f"{_redact_url(url)}. Complete the normal login or verification "
            "action there; Envoy will resume automatically.",
            file=sys.stderr,
            flush=True,
        )

    try:
        page = browser.read_page(
            source_url,
            max_work_seconds=_remaining_work_seconds(request),
            on_user_action=user_action,
            only_proxy=only_proxy,
            # A picture of the rendered page is itself visual material, so the
            # request that asks for visual material is the one that gets it: a
            # plain text read never leaves a picture of a signed-in page behind.
            capture_screenshot=_wants_page_screenshot(request),
        )
    except MediaBudgetExceeded as exc:
        raise PublicPageError(str(exc), ErrorCode.BUDGET_EXCEEDED) from exc
    except browser.BrowserChallengeRequired as exc:
        return None, exc
    except (browser.BrowserRuntimeUnavailable, browser.BrowserReadError) as exc:
        # The caller distinguishes these by type and maps them to ErrorCode, so
        # the failure must stay an exception rather than a formatted string.
        return None, exc
    except Exception as exc:
        return None, exc
    if not _is_public_http_url(page.url, dns_cache):
        return None, PublicPageError(
            "The browser resolved the source to a non-public address",
            ErrorCode.SOURCE_UNAVAILABLE,
        )
    return page, None


def _wants_page_screenshot(request: ReadRequest) -> bool:
    """A picture is visual material, so only a visual read may take one.

    The flag is the consent: `include_visual` is an explicit request for what
    the page shows, and it is the same flag that already asks the reader for
    frames and images. A plain text read never photographs a page that may be
    signed in.
    """

    return bool(getattr(getattr(request, "scope", None), "include_visual", False))


def _screenshot_resource(
    page,
    request: ReadRequest,
) -> tuple[ResourceRef | None, str]:
    """The rendered page as a picture, with the reason when there is none.

    A host that renders only the text block still shows the picture through the
    same markdown image line Envoy already uses for sign-in screens, so the file
    has to exist locally and be named by an absolute path. The delivery stays
    `unverified` like every other derived resource: nothing confirmed the host
    read it.
    """

    path = str(getattr(page, "screenshot_path", "") or "")
    if not path:
        return None, "No picture of the rendered page could be taken"
    target = Path(path)
    try:
        if not target.is_file() or target.stat().st_size == 0:
            return None, "The rendered page produced an empty picture"
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError:
        return None, "The picture of the rendered page could not be read back"
    seed = f"{request.source.url or ''}:screenshot"
    return (
        ResourceRef(
            resource_id=f"resource-{hashlib.sha256(seed.encode()).hexdigest()[:16]}",
            mime_type="image/png",
            delivery=HostDelivery(type="local_file", path=str(target)),
            sha256=digest,
            delivery_evidence="unverified",
            # Marked so a host can name it as the page picture rather than as
            # one of the page's own images.
            transform={"derived": "page_screenshot"},
            expires_at=datetime.fromtimestamp(
                time.time() + min(
                    request.retention.derived_ttl_seconds,
                    MATERIAL_TTL_SECONDS,
                ),
                tz=timezone.utc,
            ),
        ),
        "",
    )


def _browser_read_failure_code(error) -> ErrorCode:
    from .browser import (
        BrowserChallengeRequired,
        BrowserReadError,
        BrowserRegionUnavailable,
        BrowserRuntimeUnavailable,
    )

    if isinstance(error, BrowserRegionUnavailable):
        return ErrorCode.SOURCE_UNAVAILABLE
    if isinstance(error, BrowserRuntimeUnavailable):
        # A missing browser binary or runtime is a capability gap, not a page
        # that demanded credentials; doctor and the model can act on that.
        return ErrorCode.MISSING_CAPABILITY
    if isinstance(error, BrowserChallengeRequired):
        return ErrorCode.CHALLENGE_REQUIRED
    if isinstance(error, BrowserReadError):
        return ErrorCode.NETWORK_ERROR
    if isinstance(error, TimeoutError) or type(error).__name__ == "TimeoutError":
        return ErrorCode.NETWORK_ERROR
    # A browser driver failure (navigation reset, connection closed, target
    # crashed) is an egress/transport problem, not a page asking for a sign-in.
    # Labelling it `auth_required` told the model to run `envoy_auth` on a site
    # that never presented a login wall.
    message = str(error)
    if "net::ERR" in message or "Page.goto" in message or "Target closed" in message:
        return ErrorCode.NETWORK_ERROR
    return ErrorCode.AUTH_REQUIRED


def _browser_failure_details(error, details: dict | None = None) -> dict:
    """Add what the browser actually saw to a refusal's details.

    The error code says how the read failed, not which page it landed on: a site
    that redirects a signed-out visit to its own sign-in route and a site whose
    edge refuses this network exit both arrive as "no page". The browser records
    the landing page and the redacted final URL when it observed one, so they
    travel with the refusal and the host can pick the right next step. A
    transport failure observed no page and therefore adds nothing.
    """

    payload = dict(details or {})
    observed = getattr(error, "diagnostics", None)
    if isinstance(observed, dict):
        for key, value in observed.items():
            if value:
                payload.setdefault(key, value)
    return payload


def _blocked_challenge_code(error) -> ErrorCode:
    """Code for a page that already presented a verification wall.

    The static body says the source demands login or verification. A fallback
    browser that cannot even start does not turn that into a capability gap:
    the page still asks the human for something, so keep the challenge code and
    let the message name the runtime failure too.
    """

    from .browser import BrowserRuntimeUnavailable

    if isinstance(error, BrowserRuntimeUnavailable):
        return ErrorCode.CHALLENGE_REQUIRED
    if isinstance(error, Exception):
        return _browser_read_failure_code(error)
    return ErrorCode.CHALLENGE_REQUIRED


def _browser_page_has_video(page, requested_kind: str) -> bool:
    path = urlparse(page.url).path.lower()
    return (
        requested_kind == "video"
        or bool(page.page_video_urls)
        or classify_public_url(page.url) == "video_page"
        or bool(re.search(r"/(?:video|watch|shorts?)/", path))
    )


def _should_read_media_first(url: str, include_visual: bool) -> bool:
    """Decide whether a page URL is a single video worth a media-first read.

    Media extractors also match pages that merely embed a player (a tweet, a
    subreddit thread, a product page, a record page). Reading those through
    subtitles/ASR first turns a perfectly readable link into a
    missing-capability block, so only a single-video page - or a caller that
    asked for visuals - takes that route.
    """
    if _SKIP_MEDIA_FIRST.get():
        return False
    return include_visual or _url_is_video_page(url) or _is_single_video_path(url)


# Set while a video page is being re-read as plain text after the media route
# found nothing readable (no subtitle track and no local ASR). Without this the
# retry would immediately take the same media route again.
_SKIP_MEDIA_FIRST: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "envoy_skip_media_first", default=False
)

# A public endpoint sometimes answers with real but short material (a three
# comment forum item, a one line package description). That answer is below the
# floor for *replacing* a page, but when the page itself turns out to be
# unreachable it is strictly better than a block, so it is kept here and only
# used as the last resort.
_SHORT_PUBLIC_FALLBACK: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "envoy_short_public_fallback", default=None
)

# A video page's public endpoint returns the description, not the transcript.
# Returning it early would answer "what does this video say" with a caption, so
# the media route runs first and this copy is only used when that route fails.
_DEFERRED_VIDEO_FALLBACK: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "envoy_deferred_video_fallback", default=None
)


def _url_is_video_page(value: str) -> bool:
    return (
        classify_public_url(value) == "video_page"
        or bool(re.search(r"/(?:video|watch|shorts?)/", urlparse(value).path.lower()))
    )


def _is_single_video_path(value: str) -> bool:
    """A path ending in a player segment is one video, not a page with a player."""

    return bool(
        re.search(r"/(?:video|watch|shorts?)(?:/|$)", urlparse(value).path.lower())
    )


# A share sheet hands out a redirect link (`v.douyin.com/<token>`) whose path is
# not a player path, so every "is this one video" test said no and the read fell
# through to the rendered page: comments and recommendations came back, the video
# never did. One hop through the redirect turns it into the `/video/<id>` page the
# existing media route already handles.
_SHORT_TIKTOK_VIDEO_HOSTS = frozenset({"vm.tiktok.com", "vt.tiktok.com"})
_SHORT_VIDEO_LINK_HOPS = 4
_SHORT_VIDEO_LINK_SECONDS = 8.0


def _resolve_short_video_url(
    source_url: str, dns_cache: dict[str, str] | None = None
) -> str:
    """Follow a video share link to its canonical page, or leave it untouched.

    Only the location header is read: the caller wants the canonical URL, and
    downloading the page here would spend the read budget twice. Every hop is
    checked against the public-address guard, and any failure keeps the original
    link so a broken redirect still gets a normal page read.
    """

    source = urlparse(source_url)
    host = (source.hostname or "").lower()
    tiktok = host in _SHORT_TIKTOK_VIDEO_HOSTS or (
        host in {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}
        and bool(re.fullmatch(r"/t/[A-Za-z0-9_-]+/?", source.path))
    )
    if host != "v.douyin.com" and not tiktok:
        return source_url
    dns_cache = dns_cache if dns_cache is not None else {}
    headers = {"User-Agent": "Envoy/0.1 (+https://github.com/regrevia/Envoy)"}
    for proxy in proxy_plan():
        current = source_url
        try:
            with httpx.Client(
                timeout=httpx.Timeout(_SHORT_VIDEO_LINK_SECONDS),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as client:
                for _ in range(_SHORT_VIDEO_LINK_HOPS):
                    if not _is_public_http_url(current, dns_cache):
                        return source_url
                    with client.stream("GET", current, headers=headers) as response:
                        location = response.headers.get("location")
                        if response.status_code not in {301, 302, 303, 307, 308}:
                            break
                        if not location:
                            return source_url
                    current = urljoin(current, location)
                    target = urlparse(current)
                    if tiktok and target.hostname not in {
                        "tiktok.com", "www.tiktok.com", "m.tiktok.com",
                        *_SHORT_TIKTOK_VIDEO_HOSTS,
                    }:
                        return source_url
                if not tiktok:
                    target = urlparse(current)
                    if target.hostname not in _SHORT_VIDEO_RETRY_HOSTS:
                        return source_url
                    if comments.target(current) is not None:
                        return current
                    if re.fullmatch(r"/note/[0-9]+/?", target.path):
                        return current.split("?")[0].split("#")[0]
                is_video = (
                    classify_public_url(current) == "video_page"
                    if tiktok else _url_is_video_page(current)
                )
                if not is_video or not _is_public_http_url(current, dns_cache):
                    return source_url
                parts = urlparse(current)
                if re.fullmatch(r"/video/[^/]+", parts.path):
                    # `/video/<id>` is self-contained. Dropping the share
                    # tracking query keeps the material identity stable between
                    # the share link and the page link.
                    return urlunparse(
                        (parts.scheme, parts.netloc, parts.path, "", "", "")
                    )
                return current
        except (httpx.TimeoutException, httpx.TransportError):
            continue
    return source_url


def _http_media_candidates(values: list[str] | None) -> list[str]:
    """Keep only directly downloadable media URLs.

    A page can expose its player internals next to the real file: Douyin
    publishes a ``blob:`` MSE source while a ``<source>`` element carries the
    signed CDN URL. Counting the ``blob:`` entry as a competing candidate hid
    the single URL that can actually be fetched.
    """

    candidates = [
        text
        for text in (str(value or "").strip() for value in values or [])
        if text.lower().startswith(("http://", "https://"))
    ]
    return list(dict.fromkeys(candidates))


def _is_cover_preview_media_url(url: str) -> bool:
    """True for the feed's static cover-preview stack, not a title source."""

    from .browser import _is_preview_media_url

    return _is_preview_media_url(url)


_PAGE_MEDIA_PROBE_BYTES = 64 * 1024
# A prefix probe spends a request per candidate, so it obeys a hop cap, its own
# wall-clock deadline, and a byte allowance drawn from the download budget: a
# page cannot turn a size hint into an unbounded fetch.
_PAGE_MEDIA_PROBE_MAX_HOPS = 5
_PAGE_MEDIA_PROBE_MAX_CANDIDATES = 5
_PAGE_MEDIA_PROBE_DEADLINE_SECONDS = 15.0


def _probe_page_media(
    url: str,
    dns_cache: dict[str, str],
    *,
    deadline: float | None = None,
) -> tuple[str, str, int] | None:
    """Fingerprint the first bytes of a page media URL.

    Redirects are followed here instead of by httpx so every hop passes the
    public-address check: a CDN that answers ``302 http://127.0.0.1/...`` must
    be refused before the second request is sent. The digest covers only the
    first :data:`_PAGE_MEDIA_PROBE_BYTES`, so it proves a shared prefix, never
    file equality; callers compare the reported full size as well.
    """

    if not str(url).lower().startswith(("http://", "https://")):
        return None
    if not _is_public_http_url(url, dns_cache):
        return None
    if deadline is None:
        deadline = time.monotonic() + _PAGE_MEDIA_PROBE_DEADLINE_SECONDS
    headers = {
        "Range": f"bytes=0-{_PAGE_MEDIA_PROBE_BYTES - 1}",
        "User-Agent": "Envoy/0.1 (+https://github.com/regrevia/Envoy)",
    }
    for proxy in proxy_plan():
        if time.monotonic() >= deadline:
            return None
        try:
            with httpx.Client(
                timeout=httpx.Timeout(10),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as client:
                current = url
                for _hop in range(_PAGE_MEDIA_PROBE_MAX_HOPS + 1):
                    if time.monotonic() >= deadline:
                        return None
                    with client.stream("GET", current, headers=headers) as response:
                        status = int(response.status_code)
                        if status in {301, 302, 303, 307, 308}:
                            location = str(response.headers.get("location") or "").strip()
                            if not location:
                                return None
                            current = urljoin(current, location)
                            if not _is_public_http_url(current, dns_cache):
                                return None
                            continue
                        if status < 200 or status >= 400:
                            return None
                        content_type = str(response.headers.get("content-type") or "").lower()
                        content_length = _page_media_total_bytes(
                            response.headers.get("content-range"),
                            response.headers.get("content-length"),
                        )
                        digest = hashlib.sha256()
                        remaining = _PAGE_MEDIA_PROBE_BYTES
                        for chunk in response.iter_bytes():
                            if not chunk:
                                continue
                            digest.update(chunk[:remaining])
                            remaining -= min(len(chunk), remaining)
                            if remaining <= 0:
                                break
                        return digest.hexdigest(), content_type, content_length
                return None
        except (httpx.TimeoutException, httpx.TransportError):
            continue
    return None


def _page_media_total_bytes(content_range: str | None, content_length: str | None) -> int:
    """Full media size, preferring the range total over the partial chunk size."""

    total = str(content_range or "").rpartition("/")[2].strip()
    for value in (total, content_length):
        try:
            size = int(str(value or "").strip())
        except (TypeError, ValueError):
            continue
        if size > 0:
            return size
    return 0


def _media_identity_key(identity: tuple[str, str, int] | None) -> tuple[str, str, int]:
    """The full identity of one file: prefix digest, type, and total size."""

    if identity is None:
        return ("", "", 0)
    digest, content_type, size = identity
    return (str(digest), str(content_type or ""), int(size or 0))


def _probe_page_media_identities(
    candidates: list[str],
    dns_cache: dict[str, str],
    *,
    max_probe_bytes: int | None = None,
    deadline: float | None = None,
) -> tuple[dict[str, tuple[str, str, int]], int]:
    """Probe candidates in DOM order until bytes or time run out.

    Returns the identities that came back and the bytes the probing charged;
    a failed probe still spends a request, so it is charged too.
    """

    identities: dict[str, tuple[str, str, int]] = {}
    spent = 0
    remaining = max_probe_bytes
    for candidate in candidates[:_PAGE_MEDIA_PROBE_MAX_CANDIDATES]:
        if deadline is not None and time.monotonic() >= deadline:
            break
        if remaining is not None:
            if remaining < _PAGE_MEDIA_PROBE_BYTES:
                break
            remaining -= _PAGE_MEDIA_PROBE_BYTES
        spent += _PAGE_MEDIA_PROBE_BYTES
        identity = _probe_page_media(candidate, dns_cache)
        if identity is not None:
            identities[candidate] = identity
    return identities, spent


def _order_media_urls(
    candidates: list[str],
    identities: dict[str, tuple[str, str, int]],
) -> list[str]:
    """Group mirrors of one file and order groups from the largest file down.

    Two URLs are one file only when digest, content type, *and* total size
    match; a shared 64 KiB prefix with a different size is two files, and
    treating it as a mirror is exactly how a recommendation outranked the post.
    Unprobed candidates keep their DOM order after the known files.
    """

    groups: dict[tuple, dict] = {}
    ordered_groups: list[dict] = []
    for url in candidates:
        identity = identities.get(url)
        key = ("file", *_media_identity_key(identity)) if identity is not None else ("unprobed", url)
        group = groups.get(key)
        if group is None:
            group = {
                "urls": [],
                "bytes": _media_identity_key(identity)[2] if identity is not None else 0,
                "probed": identity is not None,
            }
            groups[key] = group
            ordered_groups.append(group)
        group["urls"].append(url)
    ordered_groups.sort(key=lambda item: (0 if item["probed"] else 1, -int(item["bytes"])))
    return list(dict.fromkeys(url for group in ordered_groups for url in group["urls"]))


def _rank_page_media_urls(
    candidates: list[str],
    dns_cache: dict[str, str],
    *,
    max_probe_bytes: int | None = None,
    deadline: float | None = None,
) -> list[str]:
    """Order player sources from the largest file down.

    One player publishes the same title through several signed URLs (mirror
    CDNs, an ``aweme/v1/play`` redirect) and a feed page sometimes binds a short
    teaser clip beside it. Grouping real mirrors keeps one entry per file;
    ordering groups by size keeps a 200 KB cover teaser from standing in for
    the real title when both are exposed.

    ``max_probe_bytes`` and ``deadline`` bound the probing requests themselves,
    which is a network cost the download budget also pays. A caller that omits
    them keeps the historical unbounded behaviour for ranking-only use.
    """

    identities, _spent = _probe_page_media_identities(
        candidates,
        dns_cache,
        max_probe_bytes=max_probe_bytes,
        deadline=deadline,
    )
    return _order_media_urls(candidates, identities)


def _choose_page_media_url(
    candidates: list[str],
    dns_cache: dict[str, str],
) -> tuple[str | None, int]:
    """Choose one player source, grouping mirrors of the same file together."""

    ranked = _rank_page_media_urls(candidates, dns_cache)
    if not ranked:
        return None, 0
    return ranked[0], len(ranked)


def _select_browser_video_url(
    candidates: list[str],
    dns_cache: dict[str, str],
) -> tuple[str | None, int]:
    rejected = 0
    accepted = []
    seen = set()
    for candidate in candidates:
        value = str(candidate or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        parsed = urlparse(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
            or not _is_public_http_url(value, dns_cache)
        ):
            rejected += 1
            continue
        accepted.append(value)
    return (accepted[0] if accepted else None), rejected


_WORK_ID_PATH_PATTERNS = (
    re.compile(r"/(?:video|videos|shorts|reel|reels|watch|p|status|note|item|moments?)/([0-9A-Za-z_-]{6,})"),
    re.compile(r"(?<![0-9A-Za-z])(BV[0-9A-Za-z]{8,})"),
)
_WORK_ID_QUERY_KEYS = (
    "v",
    "vid",
    "video_id",
    "videoid",
    "item_id",
    "aweme_id",
    "note_id",
    "object_id",
)


def _page_work_tokens(source_url: str) -> list[str]:
    """Identifiers the requested page uses for its own work.

    A media URL that repeats one of these is the requested post; a
    recommendation repeats a different id. Only long, id-shaped values count,
    so a shared host or a generic ``video`` path segment decides nothing.
    """

    try:
        parsed = urlparse(source_url)
    except ValueError:
        return []
    tokens: list[str] = []
    path = str(parsed.path or "")
    for pattern in _WORK_ID_PATH_PATTERNS:
        for match in pattern.finditer(path):
            tokens.append(match.group(1))
    for segment in path.split("/"):
        value = segment.strip()
        if len(value) >= 6 and value.isdigit():
            tokens.append(value)
    for key, value in parse_qsl(parsed.query or "", keep_blank_values=False):
        if str(key).lower() in _WORK_ID_QUERY_KEYS:
            tokens.append(str(value).strip())
    return list(dict.fromkeys(token.lower() for token in tokens if len(token) >= 6))


def _media_url_carries_token(candidate: str, tokens: list[str]) -> str | None:
    lowered = candidate.lower()
    for token in tokens:
        if token in lowered:
            return token
    return None


def _browser_media_binding(
    source_url: str,
    candidates: list[str],
    identities: dict[str, tuple[str, str, int]],
) -> dict:
    """Decide which candidate may be published as the requested post.

    Signals, strongest first, using only what the browser page exposes:

    * the requested work id appearing in the media URL (a CDN path or signed
      filename that repeats the post id),
    * a page that exposes exactly one distinct file.

    Two distinct files with no matching id is not a ranking problem: byte size
    says nothing about which file the post is, so the honest answer is
    "unconfirmed" rather than the largest neighbour.
    """

    tokens = _page_work_tokens(source_url)
    matched: list[tuple[str, str]] = []
    for candidate in candidates:
        token = _media_url_carries_token(candidate, tokens)
        if token is not None:
            matched.append((candidate, token))
    if len(matched) == 1:
        return {
            "selected_url": matched[0][0],
            "reason": "work_id",
            "work_id": matched[0][1],
        }
    if len(matched) > 1:
        matched_urls = [url for url, _token in matched]
        keys = {_media_identity_key(identities[url]) for url in matched_urls if url in identities}
        if len(keys) == 1 and all(url in identities for url in matched_urls):
            return {
                "selected_url": matched_urls[0],
                "reason": "work_id",
                "work_id": matched[0][1],
            }
        return {"selected_url": None, "reason": "unconfirmed", "work_id": None}
    if len(candidates) == 1:
        return {"selected_url": candidates[0], "reason": "single_player", "work_id": None}
    probed = {url: identity for url, identity in identities.items() if url in candidates}
    keys = {_media_identity_key(identity) for identity in probed.values()}
    if keys and len(keys) == 1 and len(probed) == len(candidates):
        return {"selected_url": candidates[0], "reason": "single_player", "work_id": None}
    return {"selected_url": None, "reason": "unconfirmed", "work_id": None}


def _chapter_timestamp(value: str) -> float | None:
    pieces = value.split(":")
    try:
        numbers = [float(item) for item in pieces]
    except ValueError:
        return None
    if len(numbers) == 2:
        return numbers[0] * 60 + numbers[1]
    if len(numbers) == 3:
        return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    return None


def _chapter_span_state(
    chapter_blocks: list[MaterialBlock],
    duration: float | None,
) -> tuple[tuple[float, float] | None, bool]:
    starts = [
        float(block.locator.start_seconds)
        for block in chapter_blocks
        if getattr(block.locator, "start_seconds", None) is not None
    ]
    if not starts:
        return None, False
    ends = [
        float(block.locator.end_seconds)
        for block in chapter_blocks
        if getattr(block.locator, "end_seconds", None) is not None
    ]
    span = (min(starts), max(ends or starts))
    if not duration:
        return span, False
    return span, span[1] < float(duration) * 0.9


def _page_video_chapter_blocks(
    text: str,
    source_url: str,
    *,
    first_order: int,
    duration: float | None,
) -> list[MaterialBlock]:
    chapters = []
    pattern = re.compile(
        r"(?m)^\s*(?P<time>(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?)\s+"
        r"(?P<label>\S[^\n]*)$"
    )
    for match in pattern.finditer(text):
        timestamp = _chapter_timestamp(match.group("time"))
        label = " ".join(match.group("label").split())
        if timestamp is None or not label:
            continue
        if duration is not None and timestamp >= duration:
            continue
        chapters.append((timestamp, label, match.group(0).strip()))
    chapters.sort(key=lambda item: item[0])
    blocks = []
    for index, (timestamp, label, quote) in enumerate(chapters):
        next_timestamp = chapters[index + 1][0] if index + 1 < len(chapters) else None
        end = next_timestamp if next_timestamp and next_timestamp > timestamp else timestamp + 1
        if duration is not None:
            end = min(end, duration)
        if end <= timestamp:
            end = timestamp + 0.001
        block_id = f"blk-video-chapter-{index + 1:03d}"
        blocks.append(MaterialBlock(
            id=block_id,
            kind=MaterialKind.VIDEO_SEGMENT,
            content=TextContent(type="text", text=label),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=VideoLocator(
                type="video_time",
                source_url=_redact_url(source_url),
                start_seconds=timestamp,
                end_seconds=end,
            ),
            order=first_order + index,
            quality=Quality(
                engine="page_chapter_metadata",
                unresolved=["Chapter text was extracted from the page, not verified against video playback"],
            ),
        ))
    return blocks


_SITE_DOCUMENT_SUFFIXES = frozenset({".html", ".htm", ".xhtml", ".php", ".asp", ".aspx"})


def _is_site_document_candidate(media_url: str, page_url: str) -> bool:
    """True when a captured URL is the page document itself, not a media file.

    The passive response listener keeps responses that are not obviously assets,
    so the page HTML can look like a bound player source; publishing it as "the
    video" would hand the caller the site front page.
    """

    try:
        media = urlparse(str(media_url or ""))
        page = urlparse(str(page_url or ""))
    except ValueError:
        return False
    if media.scheme not in {"http", "https"} or not media.netloc:
        return False
    leaf = (media.path or "").rsplit("/", 1)[-1]
    if "." in leaf and ("." + leaf.rsplit(".", 1)[-1].lower()) in _SITE_DOCUMENT_SUFFIXES:
        return True
    if media.netloc.lower() != page.netloc.lower():
        return False
    media_path = (media.path or "/").rstrip("/")
    page_path = (page.path or "/").rstrip("/")
    return media_path in {"", page_path}


def _asr_next_scope(request: ReadRequest, cursor, duration, resume_available) -> dict | None:
    """Only advance on confirmed audio progress within the requested window."""
    if cursor is None or resume_available is False:
        return None
    end = request.scope.end_seconds or duration
    if duration and end:
        end = min(end, duration)
    if end and (request.scope.start_seconds or 0) < cursor < end:
        return {"start_seconds": cursor, "end_seconds": end}
    return None


def _attach_browser_video_evidence(
    request: ReadRequest,
    source_url: str,
    media_urls: list[str],
    response: ReadResponse,
    *,
    duration_seconds: float | None = None,
    bound_media_urls: list[str] | None = None,
) -> ReadResponse:
    # Only the page's own player binds a URL to the requested post; passively
    # captured responses are diagnostics and may belong to other clips. The
    # page player also publishes undownloadable player internals (`blob:` MSE
    # sources), which must not compete with the signed URL beside them.
    bound_urls = _http_media_candidates(bound_media_urls)
    # A cover teaser is a legal HTTPS player source, so no scheme or host rule
    # rejects it, and autoplay makes it look loaded. Dropping it means a player
    # that never mounted reports the login wall instead of publishing a 2.6 s
    # silent preview as the post.
    eligible_urls = [
        url
        for url in bound_urls
        if not _is_cover_preview_media_url(url)
        and not _is_site_document_candidate(url, source_url)
    ]
    preview_only = bool(bound_urls) and not eligible_urls
    video_coverage = response.coverage.modalities.get("video") or CoverageItem(
        discovered=1,
        extraction="partial",
    )
    obsolete_video_gaps = {
        "Browser page was read, but video transcript and frames have not been extracted",
        "Embedded video was discovered but not processed",
    }
    obsolete_coverage_gaps = {
        "Embedded video resources were discovered but not processed",
        "The isolated browser read the video page only; no transcript or video-frame inspection was completed",
    }
    unresolved = [
        item for item in video_coverage.unresolved
        if item not in obsolete_video_gaps
    ]
    frame_enabled = (
        request.scope.include_visual
        and request.host_capabilities.video_input == "frames"
        and request.host_capabilities.image_input == ImageInputCapability.LOCAL_FILE
    )
    retention_mode = str(getattr(request.retention, "raw_media", "session") or "session")
    requested_ttl = int(getattr(request.retention, "derived_ttl_seconds", 0) or 0)
    if retention_mode == "ephemeral":
        media_ttl_seconds = 0
    elif requested_ttl > 0:
        media_ttl_seconds = min(requested_ttl, MEDIA_RETENTION_SECONDS)
    else:
        # ``session``/``persistent`` without an explicit TTL still gets the
        # short media lease: kept bytes are never an archive.
        media_ttl_seconds = MEDIA_RETENTION_SECONDS
    keep_media = retention_mode != "ephemeral" and media_ttl_seconds > 0
    # Only an explicit persistent request with a TTL asks for the source file
    # as the deliverable. ``session`` keeps bytes a read already needed, but it
    # must never be the reason a video is downloaded.
    deliver_media_only = retention_mode == "persistent" and requested_ttl > 0
    runtime = media_runtime_status()
    asr_ready = bool(runtime.get("asr_installed") and runtime.get("asr_model_available"))
    media_budget = int(request.budget.max_download_bytes or 0)

    def _browser_video_gap(
        reason: str,
        details: dict,
        *,
        handoff: bool = False,
    ) -> ReadResponse:
        """Return a gap response that keeps the media out of the answer.

        A gap never carries a media URL: the whole point is that this read could
        not decide (or afford) which file is the post, so publishing a signed
        CDN link would assert the association it just refused to make.
        """

        gap_coverage = video_coverage.model_copy(update={
            "discovered": max(int(video_coverage.discovered or 0), 1),
            "extraction": "partial",
            "unresolved": list(dict.fromkeys([*unresolved, reason])),
            "details": {**video_coverage.details, **details},
        })
        modalities = dict(response.coverage.modalities)
        modalities["video"] = gap_coverage
        update: dict = {
            "result": ReadResult.NEEDS_HOST if handoff else ReadResult.PARTIAL,
            "coverage": response.coverage.model_copy(update={"modalities": modalities}),
        }
        if handoff:
            update["execution_state"] = ExecutionState.WAITING_FOR_HOST
            update["needs"] = [
                Need(
                    action_id=f"confirm-page-video-{response.material_id or request.request_id}",
                    type="request_input",
                    purpose="provide the requested video for frame inspection",
                    reason=reason,
                )
            ]
        return response.model_copy(update=update)

    if not eligible_urls:
        # The player stayed unbound: a login or verification wall is the usual
        # reason on feed pages, and it needs a cookie or a one-time sign-in
        # rather than another silent attempt.
        return _browser_video_gap(
            (
                "The page player bound no downloadable source; a login or verification "
                "wall can keep it from mounting, so retry after importing browser cookies "
                "or signing in through a visible browser"
            ),
            {
                "browser_media_candidates": len(media_urls),
                "rejected_media_candidates": 0,
                "page_player_bound": False,
                "browser_media_preview_only": preview_only,
                "needs_user_action": _login_user_action(source_url),
                "transcript_source": "unavailable",
                "visual_inspection": "not_performed",
            },
        )
    # A retention policy must never by itself cause a download: keeping media
    # is only meaningful for bytes this read already needed, and only an
    # explicit persistent request makes the file itself the deliverable.
    native = request.host_capabilities.video_input == "native"
    if native and not keep_media:
        return _native_lease_required(request)
    if not native and not asr_ready and not frame_enabled and not deliver_media_only:
        # Nothing in this response would consume the media, so do not spend the
        # probe requests or the download only to report that ASR cannot run.
        visual_requirement = None
        if request.scope.include_visual:
            visual_requirement = {
                "host_capabilities": {
                    "video_input": "frames",
                    "image_input": "local_file",
                },
                "retention": {"raw_media": "persistent"},
            }
            unresolved.append(
                "Visual frames were requested but the host did not declare "
                "video_input=frames and image_input=local_file; send "
                "host_capabilities {video_input: frames, image_input: local_file} "
                "to receive frames"
            )
        unresolved.append(
            "Local video ASR is unavailable because Whisper is not installed"
            if not runtime.get("asr_installed")
            else "Local video ASR is unavailable because its Whisper model is not prepared"
        )
        return _browser_video_gap(
            (
                "Browser media was not fetched because no local consumer "
                "(ASR or frame inspection) is available"
            ),
            {
                "browser_media_candidates": len(media_urls),
                "browser_media_candidate_files": 0,
                "page_player_bound": False,
                "browser_media_preview_only": preview_only,
                "needs_user_action": None,
                "media_fetched": False,
                "media_fetch_skipped": "local_asr_unavailable",
                "media_selection": "not_probed",
                "media_selection_reason": "no_consumer",
                # Nothing was downloaded, so there is no file to point at and
                # no lease to report; ``media_fetched`` says the same thing.
                "raw_media_retention": retention_mode,
                "raw_media_path": None,
                "raw_media_ttl_seconds": None,
                "raw_media_expires_at": None,
                "transcript_source": "unavailable",
                "visual_inspection": "not_performed",
                **(
                    {"visual_requirement": visual_requirement}
                    if visual_requirement
                    else {}
                ),
            },
        )
    if media_budget <= 0:
        return _browser_video_gap(
            (
                "Browser media was not fetched because budget.max_download_bytes is 0; "
                "raise budget.max_download_bytes to let Envoy download and transcribe "
                "the page video"
            ),
            {
                "browser_media_candidates": len(media_urls),
                "browser_media_candidate_files": 0,
                "page_player_bound": False,
                "browser_media_preview_only": preview_only,
                "needs_user_action": None,
                "media_fetched": False,
                "media_fetch_skipped": "download_budget_exhausted",
                "media_selection": "not_probed",
                "media_selection_reason": "download_budget_exhausted",
                "transcript_source": "unavailable",
                "visual_inspection": "not_performed",
            },
        )

    # Probing is a network cost, so it obeys the download budget and the read
    # deadline; a page cannot make this read fetch more than the download would.
    probe_deadline = time.monotonic() + max(1.0, float(_remaining_work_seconds(request)))
    identities, probe_spent = _probe_page_media_identities(
        eligible_urls,
        {},
        max_probe_bytes=min(
            media_budget,
            _PAGE_MEDIA_PROBE_MAX_CANDIDATES * _PAGE_MEDIA_PROBE_BYTES,
        ),
        deadline=probe_deadline,
    )
    ranked_urls = _order_media_urls(eligible_urls, identities)
    binding = _browser_media_binding(source_url, ranked_urls, identities)
    selected_url = binding["selected_url"]
    rejected_count = 0
    if selected_url is not None:
        selected_url, rejected_count = _select_browser_video_url([selected_url], {})
        if selected_url is None:
            rejected_count = max(rejected_count, 1)
    distinct_files = (
        len({_media_identity_key(identity) for identity in identities.values()})
        or len(ranked_urls)
    )
    if selected_url is None:
        if rejected_count:
            reason = (
                "Browser media URLs were private, malformed, or otherwise unsafe "
                "for local processing"
            )
            selection_reason = "unsafe_candidate"
        elif distinct_files == 1:
            reason = (
                "One candidate video file was identified, but the player did not "
                "confirm that it belongs to the requested post."
            )
            selection_reason = "single_unconfirmed_page_media"
        else:
            reason = (
                f"The page exposes {distinct_files} video candidates and none could "
                "be confirmed as the requested post."
            )
            selection_reason = "multiple_distinct_page_media"
        reason += (
            " Ask the user to provide the original local video file, then call "
            "envoy_read with its absolute path as source.url and the same scope."
        )
        return _browser_video_gap(
            reason,
            {
                "browser_media_candidates": len(media_urls),
                "browser_media_candidate_files": distinct_files,
                "rejected_media_candidates": rejected_count,
                "page_player_bound": False,
                "browser_media_preview_only": preview_only,
                "needs_user_action": None,
                "media_fetched": False,
                "media_fetch_skipped": "media_selection_unconfirmed",
                "media_selection": "unconfirmed",
                "media_selection_reason": selection_reason,
                "transcript_source": "unavailable",
                "visual_inspection": "not_performed",
            },
            handoff=frame_enabled,
        )

    selection_details = {
        "page_player_bound": True,
        "media_selection": binding["reason"],
        "media_selection_reason": None,
        "browser_media_candidate_files": distinct_files,
        "media_probe_bytes": probe_spent,
    }
    if binding.get("work_id"):
        selection_details["media_selected_work_id"] = binding["work_id"]
    download_budget = max(0, media_budget - probe_spent)

    root = _material_root()
    media_dir = root / f"video-{response.material_id or 'browser'}"
    if media_dir.is_symlink() or (media_dir.exists() and not media_dir.is_dir()):
        video_coverage = video_coverage.model_copy(update={
            "extraction": "failed",
            "unresolved": list(dict.fromkeys([*unresolved, "Video staging path is not a regular directory"])),
        })
        modalities = dict(response.coverage.modalities)
        modalities["video"] = video_coverage
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "coverage": response.coverage.model_copy(update={"modalities": modalities}),
        })
    if download_budget <= 0:
        return _browser_video_gap(
            (
                "Browser media was not fetched because the media prefix probes used the "
                "whole budget.max_download_bytes allowance"
            ),
            {
                **selection_details,
                "browser_media_candidates": len(media_urls),
                "page_player_bound": True,
                "browser_media_preview_only": preview_only,
                "needs_user_action": None,
                "media_fetched": False,
                "media_fetch_skipped": "download_budget_exhausted",
                "transcript_source": "unavailable",
                "visual_inspection": "not_performed",
            },
        )
    if keep_media:
        _write_media_deadline(media_dir, media_ttl_seconds)

    duration = float(duration_seconds or 0)
    downloaded = None
    media_reused = False
    transcript_source = "unavailable"
    transcript_segments: list[dict] = []
    language = None
    asr_model = None
    asr_backend = None
    asr_status = None
    asr_processed_until = None
    asr_resume_available = None
    asr_elapsed_ms = None
    downloaded_bytes = None
    frame_response = response
    try:
        with tempfile.TemporaryDirectory(prefix="envoy-browser-video-") as temporary_dir:
            media_prefix = _browser_media_prefix(
                selected_url, response.material_id, response.source_revision
            )
            cached_media = None
            if keep_media:
                cached_media = next(
                    (
                        item for item in sorted(media_dir.glob(f"{media_prefix}*"))
                        if item.is_file() and not item.is_symlink() and item.stat().st_size > 0
                    ),
                    None,
                )
            if cached_media is not None:
                downloaded = {
                    "path": str(cached_media),
                    "duration": None,
                    "downloaded_bytes": cached_media.stat().st_size,
                }
                media_reused = True
            else:
                downloaded = _download_media(
                    request, "video", selected_url,
                    temporary_dir,
                    max_download_bytes=download_budget,
                    max_work_seconds=_remaining_work_seconds(request),
                )
                media_reused = False
            video_path = Path(downloaded["path"]).resolve()
            if keep_media and not media_reused and video_path.is_file():
                target = media_dir / f"{media_prefix}{video_path.suffix or '.mp4'}"
                try:
                    os.replace(video_path, target)
                    video_path = target
                    downloaded = {**downloaded, "path": str(target)}
                    _prune_browser_media(media_dir, keep_prefix=media_prefix)
                except OSError:
                    pass  # fall back to the temporary copy for this read
            if not video_path.is_file() or video_path.stat().st_size <= 0:
                raise MediaProcessingError("Browser video download did not produce a usable file")
            if native:
                if video_path.parent != media_dir or video_path.stat().st_size > download_budget:
                    raise MediaProcessingError("Could not retain the requested video within budget")
                return _native_file_response(request, source_url, video_path)
            duration = duration or float(downloaded.get("duration") or 0)
            if duration <= 0:
                duration = probe_media_duration(
                    video_path,
                    max_work_seconds=_remaining_work_seconds(request),
                )
            downloaded_bytes = int(downloaded.get("downloaded_bytes") or video_path.stat().st_size)
            if deliver_media_only and not asr_ready and not frame_enabled:
                # The caller asked for the source file and nothing else: no ASR
                # runtime and no frame consumer are installed, so the download
                # itself is the whole deliverable. Report it as delivered rather
                # than as a gap, and keep the page text the read already had.
                media_only_details = {
                    **video_coverage.details,
                    **selection_details,
                    "browser_media_url": _media_origin(selected_url),
                    "media_downloaded_bytes": downloaded_bytes,
                    "duration_seconds": duration or None,
                    "transcript_source": "unavailable",
                    "visual_inspection": "not_performed",
                    "frame_inspection": "not_requested",
                    "media_fetched": True,
                    "media_only": True,
                    "raw_media_retention": retention_mode,
                    "raw_media_reused": media_reused,
                    "raw_media_path": str(video_path) if keep_media else None,
                    "raw_media_ttl_seconds": media_ttl_seconds if keep_media else None,
                    "raw_media_expires_at": (
                        _media_deadline_iso(media_dir) if keep_media else None
                    ),
                    "media_file_name": video_path.name,
                }
                media_only_coverage = video_coverage.model_copy(
                    update={
                        "discovered": 1,
                        "extracted": 1,
                        "returned": 1,
                        "processed": 1,
                        "delivered": 1,
                        "extraction": "complete",
                        "unresolved": list(dict.fromkeys(unresolved)),
                        "details": media_only_details,
                    }
                )
                modalities = dict(response.coverage.modalities)
                modalities["video"] = media_only_coverage
                coverage_unresolved = [
                    item
                    for item in response.coverage.unresolved
                    if item not in obsolete_coverage_gaps
                ]
                return response.model_copy(
                    update={
                        "coverage": response.coverage.model_copy(
                            update={"modalities": modalities, "unresolved": coverage_unresolved}
                        ),
                        "result": ReadResult.READY,
                    }
                )

            runtime = media_runtime_status()
            if runtime.get("asr_installed") and runtime.get("asr_model_available"):
                try:
                    asr_result = transcribe_audio_file(
                        video_path,
                        model_name=str(runtime["asr_model"]),
                        download_root=asr_model_cache_dir(),
                        max_work_seconds=_remaining_work_seconds(request),
                        start_seconds=request.scope.start_seconds or 0,
                        end_seconds=request.scope.end_seconds or duration,
                    )
                    transcript_segments = list(asr_result.get("segments") or [])
                    transcript_source = "asr" if transcript_segments or asr_result.get("status") == "partial" else "no_speech"
                    language = asr_result.get("language")
                    asr_model = asr_result.get("model")
                    asr_backend = asr_result.get("backend")
                    asr_status = asr_result.get("status")
                    # Canonical cursor first; `next_seconds` is the deprecated
                    # alias older media results still carry.
                    asr_processed_until = asr_result.get(
                        "processed_until", asr_result.get("next_seconds")
                    )
                    asr_resume_available = asr_result.get("resume_available")
                    asr_elapsed_ms = asr_result.get("elapsed_ms")
                    if not transcript_segments:
                        unresolved.append("ASR work budget ended before speech was found" if asr_status == "partial" else "ASR completed without speech segments")
                except MediaNoSpeech as exc:
                    transcript_source = "no_speech"
                    unresolved.append(str(exc))
                except (MediaBudgetExceeded, MediaCapabilityMissing, MediaProcessingError) as exc:
                    transcript_source = "failed"
                    unresolved.append(f"Local ASR did not complete ({exc})")
            elif not runtime.get("asr_installed"):
                unresolved.append("Local video ASR is unavailable because Whisper is not installed")
            else:
                unresolved.append("Local video ASR is unavailable because its Whisper model is not prepared")

            blocks = list(response.blocks)
            source_text = "\n".join(
                block.content.text
                for block in response.blocks
                if isinstance(block.content, TextContent)
            )
            chapter_blocks = _page_video_chapter_blocks(
                source_text,
                source_url,
                first_order=len(blocks),
                duration=duration or None,
            )
            blocks.extend(chapter_blocks)
            chapter_span, chapters_incomplete = _chapter_span_state(chapter_blocks, duration)
            if chapters_incomplete:
                unresolved.append(
                    "Page chapters stop at "
                    f"{chapter_span[1]:.0f}s of a {float(duration):.0f}s video, "
                    "so the chapter list is incomplete; reload the page for a fuller list"
                )
            page_text = "\n".join(
                block.content.text
                for block in blocks
                if isinstance(block.content, TextContent)
            )
            asr_extracted = {
                "source": "asr",
                "title": str(response.blocks[0].content.text)
                if response.blocks
                and isinstance(response.blocks[0].content, TextContent)
                else request.source.label or "Video transcript",
                "language": language,
                "model": asr_model,
                "backend": asr_backend,
                "transcription_status": asr_status,
                "processed_until_seconds": asr_processed_until,
                "resume_available": asr_resume_available,
                "cues": transcript_segments,
            }
            # Charge the page blocks already in this answer against the same
            # budget the transcript is taken under, then derive the delivered
            # ASR blocks from the text that budget actually produced.
            transcript_lines = _video_transcript_lines(request, asr_extracted)
            transcript_title_block = _video_title_block(
                source_url, transcript_lines["title"]
            )
            delivery = _video_transcript_budget(
                request,
                transcript_lines,
                transcript_title_block,
                consumed_chars=len(page_text),
                consumed_tokens=_estimated_tokens(page_text),
            )
            delivered_end = int(delivery["returned_end"])
            considered_spans = transcript_lines["spans"][:200]
            delivered_spans = [
                span for span in considered_spans
                if int(span["end_offset"]) <= delivered_end
            ]
            for index, span in enumerate(delivered_spans, start=1):
                cue_text = re.sub(
                    r"^\[[0-9:.]+\]\s*",
                    "",
                    transcript_lines["full_text"][
                        int(span["start_offset"]):int(span["end_offset"])
                    ],
                )
                blocks.append(MaterialBlock(
                    id=f"blk-video-asr-{index:04d}",
                    kind=MaterialKind.TRANSCRIPT,
                    content=TextContent(
                        type="text",
                        text=cue_text,
                        language=transcript_lines["language"] or None,
                    ),
                    origin=MaterialOrigin.ASR,
                    locator=VideoLocator(
                        type="video_time",
                        source_url=_redact_url(source_url),
                        start_seconds=float(span["start_seconds"]),
                        end_seconds=float(span["end_seconds"]),
                    ),
                    parent_id=response.blocks[0].id if response.blocks else None,
                    order=len(blocks),
                    quality=Quality(
                        engine=(
                            "whisper.cpp"
                            if str(asr_backend or "").lower().startswith("whisper.cpp")
                            else f"whisper-{asr_model or 'local'}"
                        )
                    ),
                ))
            returned_segments = len(delivered_spans)
            segment_inventory = len(transcript_lines["spans"])
            delivered_until = float(delivered_spans[-1]["end_seconds"]) if delivered_spans else None
            retention_available = request.retention.derived_ttl_seconds > 0
            continuation_available = (
                delivery["response_partial"]
                and not transcript_lines["source_truncated"]
                and retention_available
            )
            if delivered_end < len(transcript_lines["full_text"]):
                limiting = (
                    "response token budget"
                    if delivery["response_token_limit"] is not None
                    else "response character budget"
                )
                unresolved.append(
                    f"ASR transcript was truncated by the {limiting}; "
                    f"{segment_inventory - returned_segments} later segment(s) remain "
                    "undelivered. Expand the retained transcript before continuing the audio."
                    if continuation_available else
                    f"ASR transcript was truncated by the {limiting}. Request a narrower time range."
                )
            elif segment_inventory > returned_segments:
                unresolved.append(
                    f"The transcript has {segment_inventory} segments but only the first "
                    f"{returned_segments} are returned. Request a narrower time range."
                )
            next_scope = None
            if asr_status == "partial":
                next_scope = _asr_next_scope(request, asr_processed_until, duration, asr_resume_available)
            unprocessed_seconds = None
            if next_scope:
                unprocessed_seconds = next_scope["end_seconds"] - asr_processed_until
                unresolved.append(
                    f"Local ASR stopped at {_format_video_time(asr_processed_until)}; "
                    f"{unprocessed_seconds:.0f}s remains untranscribed in the requested window."
                )

            persisted_transcript = None
            if transcript_segments:
                persisted_transcript = _video_subtitle_response(
                    request,
                    source_url,
                    asr_extracted,
                    consumed_chars=len(page_text),
                    consumed_tokens=_estimated_tokens(page_text),
                )

            processed_from = float(request.scope.start_seconds or 0.0)
            confidence, speech_seconds, speech_ratio = _transcript_confidence(
                transcript_segments,
                duration,
                processed_from=processed_from,
                processed_until=asr_processed_until,
            )
            if confidence == "low" and transcript_source == "asr":
                scored_span = max(
                    float(asr_processed_until or duration or 0) - processed_from, 0.0
                )
                unresolved.append(
                    "The audio is mostly music or noise: "
                    f"{len(transcript_segments)} short speech segment(s) cover "
                    f"{speech_ratio:.1%} of the {scored_span:.0f}s transcribed so far, "
                    "so the transcript may be unreliable"
                )
            video_coverage = video_coverage.model_copy(update={
                "discovered": 1,
                "extracted": 1 if transcript_segments or frame_enabled else 0,
                "returned": 1 if transcript_segments or frame_enabled else 0,
                "processed": 1 if downloaded else 0,
                "extraction": "partial",
                "unresolved": list(dict.fromkeys(unresolved)),
                "details": {
                    **video_coverage.details,
                    **selection_details,
                    "browser_media_url": _media_origin(selected_url),
                    "media_downloaded_bytes": downloaded_bytes,
                    "duration_seconds": duration or None,
                    "transcript_source": transcript_source,
                    "transcript_language": language,
                    "asr_model": asr_model,
                    "asr_backend": asr_backend,
                    "asr_duration_ms": asr_elapsed_ms,
                    "asr_resume_available": asr_resume_available,
                    "transcription_status": asr_status,
                    **({"next_scope": next_scope} if next_scope else {}),
                    "page_chapter_count": len(chapter_blocks),
                    "page_chapter_span": list(chapter_span) if chapter_span else None,
                    "chapters_incomplete": chapters_incomplete,
                    "transcript_segment_count": len(transcript_segments),
                    "transcript_segments_returned": returned_segments,
                    "transcript_truncated": segment_inventory > returned_segments,
                    "transcript_processed_until_seconds": (
                        float(asr_processed_until)
                        if asr_processed_until is not None
                        else None
                    ),
                    "transcript_delivered_until_seconds": delivered_until,
                    "transcript_unprocessed_seconds": (
                        round(unprocessed_seconds, 3)
                        if unprocessed_seconds is not None
                        else None
                    ),
                    "continuation_available": continuation_available,
                    "transcript_continuation_start_seconds": delivered_until,
                    "requested_start_seconds": request.scope.start_seconds,
                    "requested_end_seconds": request.scope.end_seconds,
                    **_token_budget_details(
                        request,
                        int(delivery["returned_tokens"]),
                        transcript_lines["full_text"][delivered_end:],
                    ),
                    "speech_seconds": round(speech_seconds, 3),
                    "speech_coverage": round(speech_ratio, 4),
                    "transcript_confidence": confidence,
                    "frame_inspection": (
                        "requested" if request.scope.include_visual else "not_requested"
                    ),
                    "media_fetched": True,
                    "raw_media_retention": retention_mode,
                    "raw_media_reused": media_reused,
                    "raw_media_path": str(video_path) if keep_media else None,
                    "raw_media_ttl_seconds": media_ttl_seconds if keep_media else None,
                    "raw_media_expires_at": (
                        _media_deadline_iso(media_dir) if keep_media else None
                    ),
                },
            })
            modalities = dict(response.coverage.modalities)
            modalities["video"] = video_coverage
            evidence_response = response.model_copy(update={
                "blocks": blocks,
                **(
                    {
                        "material_id": persisted_transcript.material_id,
                        "source_revision": persisted_transcript.source_revision,
                    }
                    if persisted_transcript is not None
                    else {}
                ),
                "coverage": response.coverage.model_copy(update={
                    "modalities": modalities,
                    "unresolved": [
                        item for item in response.coverage.unresolved
                        if item not in obsolete_coverage_gaps
                    ],
                }),
                "result": ReadResult.PARTIAL,
            })
            frame_response = _attach_video_frames(
                request,
                source_url,
                evidence_response,
                downloaded_media=downloaded,
            )
    except MediaBudgetExceeded as exc:
        unresolved.append(str(exc))
    except MediaUnsafeAddress:
        unresolved.append("A browser-captured video redirect resolved to a non-public address")
    except (MediaCapabilityMissing, MediaProcessingError) as exc:
        unresolved.append(f"Browser-captured video processing failed ({exc})")
    except (OSError, ValueError, TypeError) as exc:
        unresolved.append(f"Browser-captured video evidence could not be stored ({type(exc).__name__})")

    if downloaded is None:
        video_coverage = video_coverage.model_copy(update={
            "discovered": 1,
            "extraction": "partial",
            "unresolved": list(dict.fromkeys(unresolved)),
            "details": {
                **video_coverage.details,
                "browser_media_url": _media_origin(selected_url),
                "transcript_source": "unavailable",
                "visual_inspection": "not_performed",
            },
        })
        modalities = dict(response.coverage.modalities)
        modalities["video"] = video_coverage
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "coverage": response.coverage.model_copy(update={"modalities": modalities}),
        })

    if frame_response.result == ReadResult.NEEDS_HOST:
        return frame_response
    return frame_response.model_copy(update={
        "result": ReadResult.PARTIAL,
        "execution_state": ExecutionState.COMPLETED,
    })


def _take_text_range(text: str, offset: int, max_chars: int) -> tuple[str, int]:
    end = min(len(text), offset + max_chars)
    if end < len(text):
        boundary = max(
            text.rfind("\n", offset, end),
            text.rfind("。", offset, end),
            text.rfind("！", offset, end),
            text.rfind("？", offset, end),
            text.rfind(". ", offset, end),
            text.rfind("! ", offset, end),
            text.rfind("? ", offset, end),
        )
        if boundary >= offset + max_chars // 2:
            end = boundary + (2 if text[boundary:boundary + 2] in {". ", "! ", "? "} else 1)
    return text[offset:end], end


BROWSER_MEDIA_PREFIX = "source-"


def _browser_media_prefix(source_url: str, material_id, source_revision) -> str:
    """A stable file prefix so the same video is fetched once per revision."""

    seed = "|".join([
        _redact_url(str(source_url or "")),
        str(material_id or ""),
        str(source_revision or ""),
    ])
    return f"{BROWSER_MEDIA_PREFIX}{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:20]}-"


def _prune_browser_media(media_dir: Path, keep_prefix: str) -> None:
    for item in media_dir.glob(f"{BROWSER_MEDIA_PREFIX}*"):
        if item.name.startswith(keep_prefix):
            continue
        try:
            item.unlink()
        except OSError:
            pass


def _material_root() -> Path:
    root = storage.resolve_material_root()
    now = time.time()
    expiry_paths = sorted(
        root.glob("mat-*.expires"),
        key=lambda item: item.lstat().st_mtime,
        reverse=True,
    )
    valid_material_names = set()
    for expiry_path in expiry_paths:
        material_id = expiry_path.name.removesuffix(".expires")
        if not re.fullmatch(r"mat-[a-f0-9]{24}", material_id):
            continue
        try:
            with interprocess_file_lock(
                root / f".material-{hashlib.sha256(material_id.encode()).hexdigest()[:2]}.lock",
                max_wait_seconds=5,
                busy_message="Material is being updated",
            ):
                if expiry_path.is_symlink():
                    expiry_path.unlink(missing_ok=True)
                    continue
                expires_at = float(expiry_path.read_text(encoding="ascii").strip())
                material_path = expiry_path.with_suffix(".json")
                ranked_materials = sorted(
                    (
                        (path.lstat().st_mtime, path.name)
                        for path in root.glob("mat-*.expires")
                        if not path.is_symlink()
                    ),
                    reverse=True,
                )
                rank = next(
                    (
                        position for position, (_, name) in enumerate(ranked_materials)
                        if name == expiry_path.name
                    ),
                    MAX_CACHED_MATERIALS,
                )
                should_remove = (
                    now >= expires_at
                    or rank >= MAX_CACHED_MATERIALS
                    or material_path.is_symlink()
                    or not material_path.is_file()
                )
                if should_remove:
                    expiry_path.unlink(missing_ok=True)
                    material_path.unlink(missing_ok=True)
                    continue
                valid_material_names.add(material_path.name)
        except (OSError, TimeoutError):
            continue
        except ValueError:
            try:
                with interprocess_file_lock(
                    root / f".material-{hashlib.sha256(material_id.encode()).hexdigest()[:2]}.lock",
                    max_wait_seconds=5,
                    busy_message="Material is being updated",
                ):
                    expiry_path.unlink(missing_ok=True)
            except (OSError, TimeoutError):
                continue
    for material_path in root.glob("mat-*.json"):
        if material_path.name not in valid_material_names:
            material_id = material_path.stem
            if not re.fullmatch(r"mat-[a-f0-9]{24}", material_id):
                continue
            try:
                with interprocess_file_lock(
                    root / f".material-{hashlib.sha256(material_id.encode()).hexdigest()[:2]}.lock",
                    max_wait_seconds=5,
                    busy_message="Material is being updated",
                ):
                    expiry_path = material_path.with_suffix(".expires")
                    if expiry_path.is_file() and not expiry_path.is_symlink():
                        continue
                    material_path.unlink(missing_ok=True)
            except (OSError, TimeoutError):
                continue
    valid_material_ids = {
        name.removesuffix(".json")
        for name in valid_material_names
    }
    for frame_dir in root.glob("frames-mat-*"):
        match = re.fullmatch(r"frames-(mat-[a-f0-9]{24})", frame_dir.name)
        if not match:
            continue
        if frame_dir.is_symlink():
            frame_dir.unlink(missing_ok=True)
            continue
        if (
            match.group(1) not in valid_material_ids
            and frame_dir.is_dir()
            and frame_dir.resolve().parent == root.resolve()
        ):
            shutil.rmtree(frame_dir, ignore_errors=True)
    return root


def _content_revision(tag: str, *parts: str) -> str:
    """Digest the material a revision describes, never the address it came from.

    A revision answers "is this the same material". A URL does not answer that:
    the same page, video or transcript served through a re-signed or
    tracking-parameter address is the same material, and the same address can
    serve different material tomorrow. `tag` keeps two kinds of content that
    happen to share text from colliding and records what the digest covers.

    Callers pass the material itself (bytes, text, or a digest of them). Do not
    mix `source_url` into `parts`; that belongs in `_material_id`, which already
    scopes identity by address and session.
    """
    digest = hashlib.sha256()
    digest.update(tag.encode("utf-8"))
    for part in parts:
        digest.update(b"\0")
        digest.update(part.encode("utf-8", errors="replace"))
    return digest.hexdigest()


def _url_basis_revision(tag: str, url: str) -> str:
    """Revision for a path that never holds the material's own content.

    A NEEDS_HOST handoff passes the address to the host and keeps no bytes, so
    the address is the only thing left to derive a revision from. The `url-basis:`
    tag keeps the result from ever being mistaken for a content digest, and
    `_evidence_revision_kind` reports it as `url_digest` rather than claiming the
    revision covers the material's bytes.
    """
    return _content_revision(f"url-basis:{tag}", url)


def _material_id(
    source_url: str,
    source_revision: str,
    session_id: str | None,
    request_id: str,
) -> str:
    scope = f"session:{session_id}" if session_id is not None else f"request:{request_id}"
    identity = f"{source_url}\0{source_revision}\0{scope}"
    return f"mat-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"


def _load_matching_material(material_id: str, source_revision: str, session_id: str | None) -> dict | None:
    root = _material_root()
    material_path = root / f"{material_id}.json"
    expiry_path = root / f"{material_id}.expires"
    if material_path.is_symlink() or expiry_path.is_symlink():
        return None
    try:
        data = json.loads(material_path.read_text(encoding="utf-8"))
        expires_at = float(expiry_path.read_text(encoding="ascii").strip())
    except (FileNotFoundError, OSError, ValueError, TypeError):
        return None
    if expires_at <= time.time() or not isinstance(data, dict):
        return None
    if data.get("source_revision") != source_revision or data.get("session_id") != session_id:
        return None
    return data


def material_is_retained(
    material_id: str,
    source_revision: str,
    session_id: str | None,
) -> bool:
    """Whether the material a finished response names can still be expanded.

    The MCP bridge keeps a finished read in memory for the life of the process;
    the material behind it lives on disk under a lease. Advertising or serving a
    material that is already gone turns a recoverable read into a dead end, so the
    bridge asks this before it reuses one.
    """
    if not material_id or not source_revision:
        return False
    return (
        _load_matching_material(material_id, source_revision, session_id) is not None
    )


def persist_operation_response(
    material_id: str | None,
    response: dict,
    *,
    metadata: dict | None = None,
) -> None:
    """Persist the final response before the idempotency ledger is completed."""
    if not material_id:
        return
    root = _material_root()
    path = root / f"{material_id}.json"
    if path.is_symlink() or not path.is_file():
        return
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(stored, dict):
        return
    stored["operation_response"] = response
    if metadata:
        stored["operation_metadata"] = metadata
    _store_material(material_id, stored, merge=False)


def recover_operation_response(
    request: ReadRequest,
    source_url: str,
    *,
    original_request_id: str = "",
) -> dict | None:
    """Find a response persisted before a process exited during ledger commit."""
    root = _material_root()
    safe_source_url = _redact_url(source_url)
    for path in sorted(root.glob("mat-*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        material_id = path.stem
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(stored, dict):
            continue
        stored_sources = {str(stored.get("source_url") or "")}
        operation_metadata = stored.get("operation_metadata")
        if isinstance(operation_metadata, dict) and operation_metadata.get("source_url"):
            stored_sources.add(_redact_url(str(operation_metadata["source_url"])))
        if safe_source_url not in stored_sources:
            continue
        if stored.get("session_id") != request.session_id:
            continue
        operation_response = stored.get("operation_response")
        if not isinstance(operation_response, dict):
            continue
        if request.session_id is None and (
            not original_request_id
            or str(operation_response.get("request_id") or "") != original_request_id
        ):
            continue
        source_revision = str(stored.get("source_revision") or "")
        if not re.fullmatch(r"[a-f0-9]{64}", source_revision):
            continue
        if _load_matching_material(material_id, source_revision, request.session_id) is None:
            continue
        if _read_operation_result_is_cacheable(operation_response):
            return operation_response
    return None


def _source_coverage_unresolved(stored: dict) -> list[str]:
    values = stored.get("source_coverage_unresolved")
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(str(item) for item in values if str(item).strip()))


# A delivery gap is not a source gap: once `expand` has handed over the rest of
# the text the material is complete. Real gaps (scans, parse errors, pages the
# work budget never reached) stay unresolved no matter how often we expand.
_PDF_DELIVERY_GAP_MARKERS = (
    "exceeds the initial response budget",
    "limited by the response budget",
)


def _pdf_source_unresolved(stored: dict) -> list[str]:
    gaps = _source_coverage_unresolved(stored)
    if stored.get("source_kind") != "pdf":
        return gaps
    return [
        gap
        for gap in gaps
        if not any(marker in gap for marker in _PDF_DELIVERY_GAP_MARKERS)
    ]


def _pdf_page_coverage_details(stored: dict) -> dict:
    if stored.get("source_kind") != "pdf":
        return {}
    spans = stored.get("page_spans") if isinstance(stored.get("page_spans"), list) else []
    coverage = stored.get("page_coverage") if isinstance(stored.get("page_coverage"), dict) else {}
    indexed = sorted({
        int(span["page_number"])
        for span in spans
        if isinstance(span, dict) and str(span.get("page_number", "")).isdigit()
    })
    page_count = int(stored.get("page_count") or coverage.get("page_count") or len(spans))
    evidence = stored.get("page_evidence")
    result = {
        "page_count": page_count,
        "indexed_page_count": len(indexed),
        "indexed_pages": indexed,
        "unindexed_pages": sorted(set(range(1, page_count + 1)) - set(indexed)),
        "page_coverage": coverage,
        "delivery_gap": bool(stored.get("delivery_gap")),
    }
    if isinstance(evidence, dict):
        result["page_evidence"] = evidence
    return result


def _remaining_work_seconds(request: ReadRequest) -> int:
    deadline = _READ_WORK_DEADLINE.get()
    if deadline is None:
        return max(int(request.budget.max_work_seconds), 1)
    remaining = int(deadline - time.monotonic())
    if remaining < 1:
        raise MediaBudgetExceeded("The request max_work_seconds budget is exhausted")
    return remaining


def _read_operation_result_is_cacheable(payload: dict) -> bool:
    try:
        response = ReadResponse.model_validate(payload)
    except (TypeError, ValueError):
        return True
    if any(
        item.delivery.type == "local_file" and item.mime_type.startswith("video/")
        for item in response.resources
    ):
        return False
    retryable_codes = {
        ErrorCode.NETWORK_ERROR,
        ErrorCode.SOURCE_UNAVAILABLE,
        ErrorCode.AUTH_REQUIRED,
        ErrorCode.CHALLENGE_REQUIRED,
        ErrorCode.MISSING_CAPABILITY,
        ErrorCode.BUDGET_ENFORCEMENT_UNAVAILABLE,
        ErrorCode.BUDGET_EXCEEDED,
    }
    if response.result == ReadResult.BLOCKED:
        return not any(
            error.retryable
            or error.action_required
            or error.code in retryable_codes
            for error in response.errors
        )
    video = response.coverage.modalities.get("video")
    if video and (
        video.details.get("transcription_status") == "partial"
        or video.details.get("next_scope") or video.details.get("download_checkpoints")
    ):
        return False
    if response.result == ReadResult.PARTIAL:
        # A partial read that stopped on authentication would replay the same
        # truncated result after the user signs in; keep it retryable instead.
        return not any(error.code in retryable_codes for error in response.errors)
    return True


@contextmanager
def _material_transaction(material_id: str):
    root = _material_root()
    lock_bucket = hashlib.sha256(material_id.encode()).hexdigest()[:2]
    try:
        with interprocess_file_lock(
            root / f".material-{lock_bucket}.lock",
            max_wait_seconds=30,
            busy_message="Material is busy; timed out waiting to update its evidence ledger",
        ):
            yield
    except TimeoutError:
        raise PublicPageError(
            "Material evidence ledger is busy; retry this operation",
            ErrorCode.BUDGET_ENFORCEMENT_UNAVAILABLE,
        ) from None


def _serialize_material_request(function):
    @wraps(function)
    def wrapped(request, *args, **kwargs):
        with _material_transaction(request.material_id):
            return function(request, *args, **kwargs)

    return wrapped


def _serialize_material_id_first(function):
    @wraps(function)
    def wrapped(material_id, *args, **kwargs):
        if not material_id:
            return function(material_id, *args, **kwargs)
        with _material_transaction(material_id):
            return function(material_id, *args, **kwargs)

    return wrapped


def _annotate_unserialized_read(response: ReadResponse) -> ReadResponse:
    """Record that the read ran without its cross-process lock.

    The lock is an optimization against concurrent duplicate reads; the state
    directory being unwritable is a host fact worth surfacing, not a reason to
    withhold the evidence that was already gathered.
    """

    report = storage.fallback_report()
    note = (
        "Envoy could not write its state directory in this host, so this read ran "
        "without process serialization and its material may not persist"
    )
    detail: dict = {"state_lock": "skipped"}
    if report:
        detail["state_root_fallback"] = report
    modalities = dict(response.coverage.modalities)
    for name, item in modalities.items():
        if not isinstance(item, CoverageItem):
            continue
        modalities[name] = item.model_copy(update={
            "unresolved": list(dict.fromkeys([*item.unresolved, note])),
            "details": {**item.details, **detail},
        })
    errors = [
        error.model_copy(update={"details": {**(error.details or {}), **detail}})
        for error in response.errors
    ]
    return response.model_copy(update={
        "coverage": response.coverage.model_copy(update={"modalities": modalities}),
        "errors": errors,
    })


def _annotate_reacquired_read(response: ReadResponse) -> ReadResponse:
    """Record that a stale completed result was replaced by a fresh read.

    Returning the re-read evidence with a note is better than an EXPIRED_RESOURCE
    error: the caller asked for the source, not for the ledger's copy of it.
    """
    note = (
        "The completed result recorded for this operation had expired, so the "
        "source was read again instead of returning stale evidence"
    )
    detail = {"reacquired_after_expiry": True}
    modalities = dict(response.coverage.modalities)
    for name, item in modalities.items():
        if not isinstance(item, CoverageItem):
            continue
        modalities[name] = item.model_copy(update={
            "unresolved": list(dict.fromkeys([*item.unresolved, note])),
            "details": {**item.details, **detail},
        })
    return response.model_copy(update={
        "coverage": response.coverage.model_copy(update={"modalities": modalities}),
    })


def _pretty_json_text(text: str) -> str:
    """Indent a JSON body so a caller reading line-oriented text can find an entry.

    A minified endpoint answer arrives as one enormous line: nothing in it can be
    located, quoted or excerpted, and any host that reads text line by line sees a
    single unusable block. The parsed form carries the same content. Anything that
    is not JSON, or whose formatted form would change truncation behaviour, is
    returned exactly as received.
    """
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return text
    if not isinstance(parsed, (dict, list)):
        return text
    try:
        pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        return text
    if len(pretty) > MAX_TEXT_CHARS:
        return text
    return pretty


def _serialize_read_request(function):
    @wraps(function)
    def wrapped(request, *args, **kwargs):
        root = _material_root()
        request_scope = (
            f"session:{request.session_id}"
            if request.session_id is not None
            else f"request:{request.request_id}"
        )
        identity = f"{request.source.url}\0{request_scope}"
        lock_id = hashlib.sha256(identity.encode()).hexdigest()
        # Wall-clock instant at which this caller started waiting for whatever
        # read of this source is in flight. The ledger only hands over a
        # completed result that finished after this instant, so a shared read is
        # always work this caller was waiting for, never an older result.
        wait_started = time.time()

        def execute():
            token = _READ_WORK_DEADLINE.set(
                time.monotonic() + max(int(request.budget.max_work_seconds), 1)
            )
            try:
                return function(request, *args, **kwargs)
            finally:
                _READ_WORK_DEADLINE.reset(token)

        def run_locked(lock_held: bool):
            # Every read that holds its cross-process lock goes through the
            # operation ledger, so a caller that had to wait for another read of
            # the same source in the same scope picks up that finished work
            # instead of fetching the source a second time. The caller's
            # idempotency_key stays authoritative when it is set; otherwise the
            # share key is derived from the request shape plus its scope, which
            # keeps envoy.read/1 unchanged. A read that could not take the lock
            # (an unwritable state directory) skips the ledger: writing to that
            # directory is exactly what failed.
            share_enabled = lock_held and (
                bool(request.idempotency_key)
                or request.retention.derived_ttl_seconds > 0
            )
            if not share_enabled:
                return execute()
            from .operations import OperationConflict, run_idempotent

            # `goal` is a reading instruction the host supplies for the same
            # source, not part of what is being read: hashing it in made a
            # second read of one source under a different instruction look like
            # a different operation and collide with the first record.
            fingerprint_payload = request.model_dump(
                mode="json",
                exclude={"request_id", "session_id", "idempotency_key", "goal"},
            )
            fingerprint = hashlib.sha256(json.dumps(
                fingerprint_payload,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()).hexdigest()

            executed_here: list = []

            def execute_payload():
                response = execute()
                executed_here.append(response)
                if not isinstance(response, ReadResponse):
                    # A source-specific reader may answer with its own object.
                    # It is not a ledger payload, so it is handed back untouched
                    # and never persisted.
                    return response
                payload = response.model_dump(mode="json")
                persist_operation_response(
                    response.material_id,
                    payload,
                    metadata={
                        "source_url": _redact_url(request.source.url),
                        "session_id": request.session_id,
                        "request_id": request.request_id,
                    },
                )
                return payload

            operation_id = request.idempotency_key or (
                "envoy-share:"
                + hashlib.sha256(f"{request_scope}\0{fingerprint}".encode()).hexdigest()
            )

            try:
                payload = run_idempotent(
                    operation_id,
                    fingerprint=fingerprint,
                    execute=execute_payload,
                    should_cache=lambda result: isinstance(result, dict)
                    and _read_operation_result_is_cacheable(result),
                    recover=lambda record: recover_operation_response(
                        request,
                        request.source.url,
                        original_request_id=str(
                            (record.get("recovery_metadata") or {}).get("request_id") or ""
                        ),
                    ),
                    recovery_metadata={
                        "source_url": _redact_url(request.source.url),
                        "session_id": request.session_id,
                        "request_id": request.request_id,
                    },
                    ttl_seconds=min(
                        request.retention.derived_ttl_seconds,
                        MATERIAL_TTL_SECONDS,
                    ),
                    # A caller-supplied operation id keeps plain idempotency
                    # semantics: its completed record is replayed whenever it has
                    # not expired. A derived share key is only ever redeemed by a
                    # caller that was already waiting, so it needs the window.
                    share_window_start=(
                        None if request.idempotency_key else wait_started
                    ),
                )
                if not isinstance(payload, dict):
                    return payload
                response = ReadResponse.model_validate(payload)
                if executed_here:
                    # This caller executed the read itself, so it already holds
                    # the evidence and must not be handed anything back through
                    # the record: the rebind below is for a caller that only read
                    # a finished record, and re-executing here would read the
                    # source twice for one request.
                    return response
                if response.material_id and response.source_revision:
                    cached_material = _load_matching_material(
                        response.material_id,
                        response.source_revision,
                        response.session_id,
                    )
                    if cached_material is None:
                        # The ledger still holds a completed result whose evidence
                        # is gone, and the caller never sets idempotency_key itself,
                        # so "use a new key" would be advice it cannot follow. The
                        # read is idempotent by source, not by bookkeeping: read it.
                        return _annotate_reacquired_read(execute())
                for resource in response.resources:
                    target = resource.delivery.path
                    if target and not Path(target).is_file():
                        raise OperationConflict(
                            "The delivered resources for this completed read expired; "
                            "retry envoy_read with refresh=true to reacquire them"
                        )
                return _rebind_cached_response_session(
                    response,
                    request.session_id,
                    request.request_id,
                )
            except OperationConflict as exc:
                code = (
                    ErrorCode.EXPIRED_RESOURCE
                    if "expired" in str(exc).lower() or "evicted" in str(exc).lower()
                    else ErrorCode.INVALID_REQUEST
                )
                return _blocked(request, code, str(exc))

        lock_held = False
        try:
            with optional_interprocess_lock(
                root / f".read-{lock_id[:2]}.lock",
                max_wait_seconds=request.budget.max_work_seconds,
                busy_message="This source is already being read in the current session",
            ) as locked:
                lock_held = locked
                response = run_locked(locked)
        except TimeoutError:
            return _blocked(
                request,
                ErrorCode.BUDGET_EXCEEDED,
                "Timed out waiting for another read of this source in the same session",
            )

        if not lock_held:
            return _annotate_unserialized_read(response)
        return response

    return wrapped


def _cached_material_read_response(
    request: ReadRequest,
    material_id: str,
    source_revision: str,
    stored: dict,
    *,
    modality: str = "text",
) -> ReadResponse:
    title = str(stored.get("title_text") or request.source.label or "Cached material")
    title_block = MaterialBlock(
        id="blk-title",
        kind=MaterialKind.HEADING,
        content=TextContent(type="text", text=title),
        origin=MaterialOrigin.SOURCE_TEXT,
        locator=WebLocator(
            type="web",
            source_url=str(stored.get("source_url") or request.source.url),
            block_id="blk-title",
            quote=title[:MAX_LOCATOR_QUOTE_CHARS],
        ),
        order=0,
    )
    state = stored.get("budget_state") if isinstance(stored.get("budget_state"), dict) else {}
    returned_chars = int(state.get("returned_chars") or 0)
    returned_tokens = int(state.get("returned_tokens") or 0)
    source_unresolved = [
        str(item) for item in stored.get("source_coverage_unresolved", [])
        if str(item).strip()
    ]
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=source_revision,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL,
        blocks=[title_block],
                coverage=Coverage(
                    modalities={
                modality: CoverageItem(
                    discovered=1,
                    extracted=1,
                    returned=0,
                    extraction="partial",
                    unresolved=["This source revision was already returned in this session; use envoy_search for another goal."],
                    details={
                        "already_returned": True,
                        "next_operation": "envoy_search",
                        "returned_chars": returned_chars,
                        "returned_tokens": returned_tokens,
                        "remaining_chars": max(
                            0,
                            int(state.get("max_total_response_chars") or request.budget.max_total_response_chars)
                            - returned_chars,
                        ),
                        "remaining_tokens": (
                            max(0, int(state["max_total_response_tokens"]) - returned_tokens)
                            if state.get("max_total_response_tokens") is not None
                            else None
                        ),
                    },
                )
            },
            unresolved=source_unresolved,
        ),
    )


def _stable_evidence_digest(*parts: object) -> str:
    """Content/locator-derived suffix so a block id survives a re-query.

    Position-based ids (``blk-search-0001``) change whenever a different query
    touches the same material, which makes a citation unverifiable later. The
    digest covers the material, the offset and the text itself.
    """

    identity = "\0".join(str(part) for part in parts)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


def _evidence_text(content: object) -> str:
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return text
    return ""


def _normalize_quote_text(value: str) -> str:
    """Whitespace-insensitive comparison form; punctuation and wording stay exact."""

    return re.sub(r"\s+", "", value.replace("\u200b", "").replace("\ufeff", ""))


def _coverage_pages(stored: dict) -> set[int]:
    pages: set[int] = set()
    for key in ("page_spans", "pdf_page_spans", "text_pages"):
        spans = stored.get(key)
        if not isinstance(spans, list):
            continue
        for span in spans:
            if isinstance(span, dict):
                page = span.get("page_number", span.get("page"))
                if isinstance(page, int) and page >= 1:
                    pages.add(page)
            elif isinstance(span, int):
                pages.add(span)
    return pages


_EVIDENCE_RANGE_SUFFIX = re.compile(r"^(?P<base>[a-z0-9][a-z0-9-]*?)-range-(?P<offset>\d+)$")
_EVIDENCE_SEARCH_ID = re.compile(r"^blk-search-(?P<start>\d+)-(?P<end>\d+)-[a-f0-9]+$")
_EVIDENCE_WHOLE_TEXT_IDS = (
    "blk-body-0001",
    "blk-video-0001",
    "blk-video-transcript",
    "blk-office-0001",
)


def _evidence_locator_dict(locator) -> dict | None:
    """Keep locators in the stored shape a check reads, not as pydantic objects."""

    if locator is None:
        return None
    if isinstance(locator, dict):
        return locator
    dump = getattr(locator, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    return None


def _evidence_text_slice(stored: dict, start: int, end: int) -> str:
    text = str(stored.get("text") or "")
    start = max(0, min(int(start), len(text)))
    end = max(start, min(int(end), len(text)))
    return text[start:end]


def _evidence_text_locator(stored: dict, block_id: str, content: str, start: int, end: int):
    """Return the best locator this material can honestly attach to a range.

    A citation check must answer "is this range locatable" from what was stored,
    not from the shape of the id the host typed. PDF page spans, video cue spans
    and OCR regions are the only things that pin a range to a place in the
    source; everything else falls back to a web locator that names the block.
    """

    source_url = _redact_url(str(stored.get("source_url") or ""))
    source_kind = stored.get("source_kind")
    if source_kind == "pdf":
        spans = stored.get("page_spans") if isinstance(stored.get("page_spans"), list) else []
        span = next(
            (
                item for item in spans
                if isinstance(item, dict)
                and int(item.get("start") or 0) <= start < int(item.get("end") or 0)
            ),
            None,
        )
        return PdfLocator(
            type="pdf_page",
            page_number=int(span["page_number"]) if span else None,
            locator_valid=span is not None,
        )
    if source_kind == "video":
        locator = _video_locator_for_range(
            source_url,
            stored.get("video_spans") if isinstance(stored.get("video_spans"), list) else [],
            start,
            end,
        )
        if locator is not None:
            return locator
    if source_kind == "image":
        spans = stored.get("ocr_spans") if isinstance(stored.get("ocr_spans"), list) else []
        span = next(
            (
                item for item in spans
                if isinstance(item, dict)
                and int(item.get("end") or 0) > start
                and int(item.get("start") or 0) < end
            ),
            None,
        )
        if span is not None:
            return ImageRegionLocator(
                type="image_region",
                resource_id=str(span.get("resource_id") or ""),
                coordinate_system="normalized_top_left",
                bbox=[float(value) for value in span.get("bbox") or []],
            )
    if source_kind == "github":
        line_count = int(stored.get("line_count") or 0)
        if line_count > 0:
            text = str(stored.get("text") or "")
            offset = max(1, int(stored.get("line_number_offset") or 1))
            start = max(0, min(int(start), len(text)))
            end = max(start, min(int(end), len(text)))
            first_line = offset + text.count("\n", 0, start)
            last_line = offset + text.count("\n", 0, max(start, end - 1))
            base_url = source_url.split("#", 1)[0]
            fragment = (
                f"#L{first_line}-L{last_line}" if last_line > first_line else f"#L{first_line}"
            )
            return WebLocator(
                type="web",
                source_url=f"{base_url}{fragment}",
                block_id=block_id,
                quote=content[:MAX_LOCATOR_QUOTE_CHARS],
            )
    return WebLocator(
        type="web",
        source_url=source_url,
        block_id=block_id,
        quote=content[:MAX_LOCATOR_QUOTE_CHARS],
    )


def _material_evidence_blocks(stored: dict) -> dict[str, dict]:
    """Build the block view a citation check resolves against.

    One index feeds every locator question, so a block id printed by read,
    search, expand or replay resolves against the same stored material record
    instead of each path inventing its own idea of what a block is. Explicitly
    stored blocks win; page, cue and OCR spans are rebuilt from the flat text;
    whole-document blocks are synthesised so later ``-range-`` ids have a base.
    """

    records: dict[str, dict] = {}

    def add(block_id: str, content: str, locator, order: int) -> None:
        if not block_id or block_id in records:
            return
        records[block_id] = {
            "text": content,
            "locator": _evidence_locator_dict(locator),
            "order": order,
        }

    raw = stored.get("blocks")
    if isinstance(raw, list):
        for position, block in enumerate(raw):
            if not isinstance(block, dict):
                continue
            try:
                order = int(block.get("order"))
            except (TypeError, ValueError):
                order = position
            add(
                str(block.get("id") or ""),
                _evidence_text(block.get("content")),
                block.get("locator"),
                order,
            )

    text = str(stored.get("text") or "")
    source_kind = stored.get("source_kind")
    title_text = str(stored.get("title_text") or "").strip()
    if title_text:
        # A title is not a place in the source, so it carries no locator at all;
        # inventing one would let a check claim a passage is pinned when it is not.
        add("blk-title", title_text, None, 0)

    page_spans = stored.get("page_spans")
    if isinstance(page_spans, list):
        for span in page_spans:
            if not isinstance(span, dict):
                continue
            try:
                page_number = int(span.get("page_number") or 0)
                start = int(span.get("start") or 0)
                end = int(span.get("end") or 0)
            except (TypeError, ValueError):
                continue
            if page_number < 1 or end <= start or start < 0 or end > len(text):
                continue
            add(
                f"blk-pdf-page-{page_number:04d}",
                text[start:end],
                PdfLocator(
                    type="pdf_page",
                    page_number=page_number,
                    locator_valid=True,
                ),
                page_number,
            )

    video_spans = stored.get("video_spans")
    if isinstance(video_spans, list):
        for index, span in enumerate(video_spans):
            if not isinstance(span, dict):
                continue
            try:
                start = int(span.get("start_offset") or 0)
                end = int(span.get("end_offset") or 0)
                start_seconds = float(span.get("start_seconds") or 0)
                end_seconds = float(span.get("end_seconds") or 0)
            except (TypeError, ValueError):
                continue
            if end <= start or start < 0 or end > len(text):
                continue
            add(
                f"blk-video-asr-{index + 1:04d}",
                text[start:end],
                VideoLocator(
                    type="video_time",
                    source_url=_redact_url(str(stored.get("source_url") or "")),
                    start_seconds=start_seconds,
                    end_seconds=max(end_seconds, start_seconds + 0.001),
                ),
                index + 1,
            )

    if text:
        if source_kind == "video":
            whole_ids = ("blk-video-transcript", "blk-video-0001")
        elif source_kind == "pdf":
            whole_ids = ()
        elif source_kind == "image":
            whole_ids = ("blk-image-0001", "blk-body-0001")
        else:
            whole_ids = ("blk-body-0001", "blk-office-0001")
        for block_id in whole_ids:
            add(
                block_id,
                text,
                _evidence_text_locator(stored, block_id, text, 0, len(text)),
                1,
            )
    return records


def _resolve_evidence_block(stored: dict, block_id: str | None, records: dict[str, dict]) -> dict | None:
    """Resolve any id a receipt can print back to text plus a locator.

    Read prints ``blk-body-0001``/``blk-video-transcript``, search prints
    ``blk-search-{start}-{end}-{digest}`` and expand prints
    ``{base}-range-{offset}``. All three encode a character range, so a check can
    rebuild the same block without the earlier response still being in hand.
    """

    if not block_id:
        return None
    record = records.get(block_id)
    if record is not None:
        return record
    text = str(stored.get("text") or "")
    search = _EVIDENCE_SEARCH_ID.match(block_id)
    if search:
        start = int(search.group("start"))
        end = int(search.group("end"))
        content = _evidence_text_slice(stored, start, end)
        if not content:
            return None
        return {
            "text": content,
            "locator": _evidence_locator_dict(
                _evidence_text_locator(stored, block_id, content, start, end)
            ),
            "order": start,
        }
    ranged = _EVIDENCE_RANGE_SUFFIX.match(block_id)
    if ranged:
        base = str(ranged.group("base"))
        offset = int(ranged.group("offset"))
        base_record = records.get(base)
        if base_record is None and base not in _EVIDENCE_WHOLE_TEXT_IDS:
            return None
        if offset < 0 or offset > len(text):
            return None
        end = len(text)
        budget_state = stored.get("budget_state")
        if isinstance(budget_state, dict):
            for delivered_start, delivered_end in _material_returned_ranges(budget_state, len(text)):
                if delivered_start <= offset < delivered_end:
                    end = delivered_end
                    break
        content = _evidence_text_slice(stored, offset, end)
        if not content:
            return None
        return {
            "text": content,
            "locator": _evidence_locator_dict(
                _evidence_text_locator(stored, base or block_id, content, offset, end)
            ),
            "order": offset,
        }
    return None


def _stored_evidence_blocks(stored: dict) -> list[dict]:
    """The block index in the list shape older callers expect."""

    return [
        {"id": block_id, **record}
        for block_id, record in _material_evidence_blocks(stored).items()
    ]


def _evidence_revision_kind(stored: dict, source_revision: str | None) -> str:
    """Say what the stored revision string traces to, not more.

    PDF reads hash the file bytes; several media paths fall back to hashing the
    URL. Both are 64 hex characters, so the length proves nothing — only the
    source kind and a comparison against the URL digest separate them.
    """

    if not source_revision:
        return "unknown"
    if stored.get("source_kind") == "pdf":
        return "byte_digest"
    basis = stored.get("revision_basis")
    if isinstance(basis, str) and basis.startswith(("github\0blob\0", "github\0raw\0")):
        # A file read pins the bytes to a commit, a path and a line range; the
        # response digest is computed from exactly that basis. Calling it a
        # byte digest is honest as long as the digest still matches.
        if hashlib.sha256(basis.encode("utf-8")).hexdigest() == source_revision:
            return "byte_digest"
        return "unknown"
    source_url = stored.get("source_url")
    if isinstance(source_url, str) and source_url:
        if source_revision == hashlib.sha256(source_url.encode("utf-8")).hexdigest():
            # Materials leased before revisions were tagged hashed the bare URL.
            # They are still inside their TTL, so keep naming them honestly.
            return "url_digest"
        for candidate in (source_url, _redact_url(source_url)):
            for tag in ("video", "image"):
                if source_revision == _url_basis_revision(tag, candidate):
                    return "url_digest"
    return "unknown"


def check_evidence(request: EvidenceCheckRequest) -> EvidenceCheckResponse:
    """Settle the deterministic half of a citation check on this machine.

    Envoy answers three questions and refuses the fourth: does the material still
    exist, does the cited block resolve, does the quote occur in it, and does the
    locator name a place that was actually extracted. Whether the cited text
    *supports* the claim stays with the host model; ``semantic_support`` is
    always ``not_evaluated``.
    """

    material_id = request.material_id.strip()
    block_id = request.block_id.strip() if isinstance(request.block_id, str) else None
    quote = request.quote if isinstance(request.quote, str) else None
    base = {
        "material_id": material_id,
        "block_id": block_id,
        "evidence_id": "ev-" + (hashlib.sha256(
            "\0".join((material_id, block_id or "", quote or "")).encode("utf-8")
        ).hexdigest()[:24]),
    }

    def reply(**kwargs) -> EvidenceCheckResponse:
        return EvidenceCheckResponse(**base, **kwargs)

    if not re.fullmatch(r"mat-[a-f0-9]{24}", material_id):
        return reply(
            resolution="unmatched",
            quote_match="none",
            locator_valid=False,
            reason="material_missing",
            notes=["material_id is not one Envoy issued; copy it from a read or search response"],
        )
    # Deliberately skip the expiry sweeper: it deletes an expired lease before a
    # check could report that it expired, which would turn "your lease ran out,
    # re-read the source" into an indistinguishable "no such material".
    root = storage.resolve_material_root()
    source_path = root / f"{material_id}.json"
    expiry_path = root / f"{material_id}.expires"
    if source_path.is_symlink() or expiry_path.is_symlink() or not source_path.is_file():
        return reply(
            resolution="unmatched",
            quote_match="none",
            locator_valid=False,
            reason="material_missing",
            next_action=(
                "envoy_read the source URL again: material ids are per-machine "
                "and per-lease, so this citation cannot be resolved without a new read"
            ),
            notes=[
                "no retained material under this id on this machine; read the source URL again with envoy_read to get a live material_id"
            ],
        )
    try:
        stored = json.loads(source_path.read_text(encoding="utf-8"))
        expires_at = float(expiry_path.read_text(encoding="ascii").strip())
    except (OSError, ValueError, TypeError):
        return reply(
            resolution="unmatched",
            quote_match="none",
            locator_valid=False,
            reason="material_missing",
            notes=["retained material is unreadable"],
        )
    if not isinstance(stored, dict):
        return reply(
            resolution="unmatched", quote_match="none", locator_valid=False,
            reason="material_missing", notes=["retained material is not a material record"],
        )
    source_revision = str(stored.get("source_revision") or "") or None
    base["source_revision"] = source_revision
    base["source_revision_kind"] = _evidence_revision_kind(stored, source_revision)
    records = _material_evidence_blocks(stored)
    blocks = _stored_evidence_blocks(stored)
    if expires_at <= time.time():
        return reply(
            resolution="unmatched",
            quote_match="none",
            locator_valid=False,
            reason="material_expired",
            next_action=(
                "envoy_read the source URL again to get a live material_id, then "
                "envoy_verify with the quoted words; an expired lease cannot be reopened"
            ),
            notes=["material lease expired; read the source URL again with envoy_read to cite it"],
        )

    target = _resolve_evidence_block(stored, block_id, records) if block_id else None
    if block_id and target is None:
        return reply(
            resolution="unmatched",
            quote_match="none",
            locator_valid=False,
            reason="block_missing",
            next_action=(
                "envoy_verify again without block_id: the check then covers the "
                "whole material, whose text may still contain the quotation"
            ),
            notes=["this material holds no block with that id; block ids are not portable across materials"],
        )
    search_text = target["text"] if target else "\n".join(
        record["text"] for record in records.values()
    )
    quote_match = "none"
    if quote:
        if quote in search_text:
            quote_match = "exact"
        elif _normalize_quote_text(quote) and _normalize_quote_text(quote) in _normalize_quote_text(search_text):
            quote_match = "normalized"
    found_quote = quote_match in ("exact", "normalized")
    locator = target.get("locator") if target else None
    notes: list[str] = []
    locator_valid = False
    if isinstance(locator, dict):
        locator_type = str(locator.get("type") or "")
        if locator_type == "pdf_page":
            page = locator.get("page_number")
            pages = _coverage_pages(stored)
            locator_valid = (
                locator.get("locator_valid", True) is not False
                and isinstance(page, int)
                and page >= 1
                and (not pages or page in pages)
            )
            if not locator_valid:
                notes.append(
                    "PDF text offset falls outside the extracted page spans; "
                    "re-read with page_start/page_end to obtain a page locator"
                )
        elif locator_type in ("web", "video_time", "audio_time", "image_region", "office_location"):
            locator_valid = True
            if (
                locator_type == "web"
                and locator.get("block_id")
                and _resolve_evidence_block(stored, str(locator["block_id"]), records) is None
            ):
                locator_valid = False
                notes.append("locator points at a block this material no longer holds")

    if target is not None and not quote:
        return reply(
            resolution="matched",
            quote_match="none",
            locator_valid=locator_valid,
            reason="block_found" if locator_valid else "quote_not_provided",
            notes=notes + (["quote not provided; pass the sentence you intend to cite to check it here"] if quote is None else []),
        )
    if found_quote:
        if locator_valid:
            reason = "quote_found"
        else:
            reason = "no_locator" if locator is None else "locator_unverifiable"
            if locator is None:
                notes.append(
                    "this block carries no locator; the words are in the material "
                    "but the passage cannot be pinned to a page, time or region"
                )
        return reply(
            resolution="matched",
            quote_match=quote_match,
            locator_valid=locator_valid,
            reason=reason,
            notes=notes,
        )
    if quote is None:
        return reply(
            resolution="matched" if blocks else "unmatched",
            quote_match="none",
            locator_valid=locator_valid,
            reason="quote_not_provided",
            next_action="pass block_id and the quoted sentence to get a locatable check",
            notes=["material resolves; pass block_id and the quoted sentence for a locatable check"],
        )
    missing_notes = ["quoted text does not occur in the checked block"]
    if target is not None and len(target["text"]) < len(str(stored.get("text") or "")):
        # A block id narrows the check to one range, so a miss here is not a
        # statement about the whole source; say that instead of letting the host
        # read "absent" into a scoped answer.
        missing_notes.append(
            "the check covered only one block of this material, not its whole text; "
            "the sentence may occur elsewhere — verify again without block_id"
        )
    return reply(
        resolution="unmatched",
        quote_match="none",
        locator_valid=locator_valid,
        reason="quote_missing",
        next_action=(
            "envoy_verify again without block_id to check the whole material, "
            "then read the material if the quotation is still absent"
            if missing_notes[1:] else
            "quote a contiguous passage exactly as the material prints it, or "
            "envoy_read the source again and pick the passage from the returned blocks"
        ),
        notes=notes + missing_notes,
    )


def replay_material(request: MaterialReplayRequest) -> ReadResponse:
    """Replay retained evidence into a fresh host session without mutating its ledger."""
    root = _material_root()
    source_path = root / f"{request.material_id}.json"
    expiry_path = root / f"{request.material_id}.expires"
    if source_path.is_symlink() or expiry_path.is_symlink():
        raise PublicPageError("Material is unavailable", ErrorCode.EXPIRED_RESOURCE)
    try:
        stored = json.loads(source_path.read_text(encoding="utf-8"))
        expires_at = float(expiry_path.read_text(encoding="ascii").strip())
    except (FileNotFoundError, OSError, ValueError, TypeError) as exc:
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={
                "next_action": "read the source URL again with envoy_read; a material can only be replayed while its lease is alive"
            },
        ) from exc
    if expires_at <= time.time():
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={
                "next_action": "read the source URL again with envoy_read; a material can only be replayed while its lease is alive"
            },
        )
    stored_revision = str(stored.get("source_revision") or "")
    if stored_revision != request.source_revision:
        raise PublicPageError(
            "Material source revision does not match",
            ErrorCode.INVALID_REQUEST,
            details={
                "expected_source_revision": stored_revision,
                "next_action": (
                    "pass the exact source_revision printed by the read that returned "
                    "this material_id; it is a full hex digest and a shortened prefix "
                    "is rejected"
                ),
            },
        )
    stored_session = str(stored.get("session_id") or "")
    # A model only holds its own host session id, never the id Envoy minted for
    # the old material, so an omitted source_session_id means "the material's
    # own session" rather than a mismatch.
    expected_source = request.source_session_id or stored_session
    if stored_session != expected_source:
        raise PublicPageError(
            "Material source session does not match",
            ErrorCode.INVALID_REQUEST,
            details={"next_action": "omit source_session_id so Envoy uses the retained material's session"},
        )
    if request.session_id == expected_source:
        raise PublicPageError(
            "Replay requires a new session_id distinct from source_session_id",
            ErrorCode.INVALID_REQUEST,
            details={
                "next_action": "pass the new host session's id as session_id; replay exists to move evidence into a different session"
            },
        )

    source_url = _redact_url(str(stored.get("source_url") or ""))
    replay_id = _material_id(
        source_url,
        request.source_revision,
        request.session_id,
        request.request_id,
    )
    replay_path = root / f"{replay_id}.json"
    replay_expiry = root / f"{replay_id}.expires"
    frame_dir = root / f"frames-{replay_id}"
    if (
        replay_path.is_symlink()
        or replay_expiry.is_symlink()
        or frame_dir.is_symlink()
        or (frame_dir.exists() and not frame_dir.is_dir())
    ):
        raise PublicPageError("Replay material path is not a regular Envoy path", ErrorCode.INVALID_REQUEST)
    if _load_matching_material(replay_id, request.source_revision, request.session_id):
        raise PublicPageError(
            "Material was already replayed to this session; continue with envoy_search or envoy_expand",
            ErrorCode.INVALID_REQUEST,
            details={
                "material_id": replay_id,
                "source_revision": request.source_revision,
                "next_action": "continue the existing replay material instead of resetting its budget",
            },
        )

    original_title = str(stored.get("title_text") or "Cached material")
    token_limits = [
        value for value in (
            request.max_response_tokens,
            request.max_total_response_tokens,
        )
        if value is not None
    ]
    title_token_budget = max(0, min(token_limits) - 64) if token_limits else None
    title, _title_end = _take_text_budgeted(
        original_title,
        0,
        min(256, request.max_chars // 4),
        title_token_budget,
    )
    title_block = (
        MaterialBlock(
            id="blk-title",
            kind=MaterialKind.HEADING,
            content=TextContent(type="text", text=title),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web",
                source_url=source_url,
                block_id="blk-title",
                quote=title[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            order=0,
        )
        if title
        else None
    )

    expiry = min(expires_at, float(stored.get("expires_at") or expires_at))
    replayed = {
        **stored,
        "session_id": request.session_id,
        "expires_at": expiry,
        "budget_state": {
            "max_total_response_chars": request.max_total_response_chars,
            "max_total_response_tokens": request.max_total_response_tokens,
            "max_expansion_rounds": request.max_expansion_rounds,
            "returned_chars": 0,
            "returned_tokens": 0,
            "expansion_rounds": 0,
            "returned_ranges": [],
        },
    }
    old_visual_resources = stored.get("visual_resources")
    old_visual_resources = old_visual_resources if isinstance(old_visual_resources, list) else []
    new_visual_resources = []
    staged_frames: list[tuple[Path, Path]] = []
    staging_dir = Path(tempfile.mkdtemp(prefix=".replay-frames-", dir=root))
    for item in old_visual_resources:
        if not isinstance(item, dict):
            continue
        copied = dict(item)
        frame_path = str(item.get("frame_path") or "")
        if frame_path:
            source_frame = Path(frame_path)
            if source_frame.is_symlink() or not source_frame.is_file():
                copied.pop("frame_path", None)
                copied["unavailable"] = True
            else:
                resolved_frame = source_frame.resolve()
                try:
                    relative = resolved_frame.relative_to(root.resolve())
                except ValueError:
                    copied.pop("frame_path", None)
                    copied["unavailable"] = True
                else:
                    if not relative.parts or not relative.parts[0].startswith("frames-mat-"):
                        copied.pop("frame_path", None)
                        copied["unavailable"] = True
                    else:
                        target = frame_dir / resolved_frame.name
                        staged = staging_dir / resolved_frame.name
                        try:
                            if not staged.exists():
                                shutil.copyfile(resolved_frame, staged)
                                staged.chmod(0o600)
                        except OSError:
                            copied.pop("frame_path", None)
                            copied["unavailable"] = True
                        else:
                            copied["frame_path"] = str(target)
                            staged_frames.append((staged, target))
        new_visual_resources.append(copied)
    if old_visual_resources:
        replayed["visual_resources"] = new_visual_resources
    try:
        with _material_transaction(replay_id):
            if replay_path.exists() or replay_expiry.exists():
                raise PublicPageError(
                    "Material was already replayed to this session; continue with envoy_search or envoy_expand",
                    ErrorCode.INVALID_REQUEST,
                    details={
                        "material_id": replay_id,
                        "source_revision": request.source_revision,
                        "next_action": "continue the existing replay material instead of resetting its budget",
                    },
                )
            _store_material_unlocked(replay_id, replayed, merge=False)
            if staged_frames:
                frame_dir.mkdir(mode=0o700, exist_ok=True)
                for staged, target in staged_frames:
                    if not target.exists():
                        os.replace(staged, target)
                    else:
                        staged.unlink(missing_ok=True)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    title_tokens = _estimated_tokens(title)
    body_token_limit = (
        max(0, request.max_response_tokens - title_tokens)
        if request.max_response_tokens is not None
        else None
    )
    total_token_limit = (
        max(64, request.max_total_response_tokens - title_tokens)
        if request.max_total_response_tokens is not None
        else None
    )
    body_char_limit = max(128, request.max_chars - len(title))
    text_response = expand_material(ExpandRequest.model_validate({
        "request_id": request.request_id,
        "material_id": replay_id,
        "session_id": request.session_id,
        "offset": 0,
        "max_chars": body_char_limit,
        "max_response_tokens": body_token_limit,
        "max_total_response_tokens": total_token_limit,
        "max_total_response_chars": request.max_total_response_chars,
        "max_expansion_rounds": request.max_expansion_rounds,
    }))
    body_blocks = [
        block.model_copy(update={"order": block.order + (1 if title_block else 0)})
        for block in text_response.blocks
        if block.id != "blk-title"
    ]
    blocks = ([title_block] if title_block else []) + body_blocks

    resources: list[ResourceRef] = []
    visual_blocks = []
    unavailable_visual_count = sum(
        1 for item in new_visual_resources
        if isinstance(item, dict) and item.get("unavailable")
    )
    visual_candidates = [
        item for item in new_visual_resources
        if isinstance(item, dict)
        and not item.get("unavailable")
        and str(item.get("resource_id") or "") not in {
            str(observation.get("resource_id") or "")
            for observation in (stored.get("visual_observations") or [])
            if isinstance(observation, dict)
        }
    ]
    stored_visual_observation_count = sum(
        1
        for item in (stored.get("visual_observations") or [])
        if isinstance(item, dict)
    )
    host_image_capability = request.host_capabilities.image_input
    if request.include_visual:
        for index, item in enumerate(visual_candidates[:request.max_visual_inputs], start=1):
            resource_id = str(item.get("resource_id") or "")
            source_block_id = str(item.get("source_block_id") or f"blk-image-{index:04d}")
            image_url = _redact_url(str(item.get("source_url") or source_url))
            frame_path = str(item.get("frame_path") or "")
            if frame_path:
                if host_image_capability != ImageInputCapability.LOCAL_FILE:
                    continue
                resources.append(ResourceRef(
                    resource_id=resource_id,
                    mime_type="image/jpeg",
                    delivery=HostDelivery(type="local_file", path=frame_path),
                    delivery_evidence="generated_only",
                    expires_at=datetime.fromtimestamp(expiry, tz=timezone.utc),
                ))
                timestamp = float(item.get("timestamp") or 0)
                visual_blocks.append(MaterialBlock(
                    id=source_block_id,
                    kind=MaterialKind.VIDEO_FRAME,
                    content=ImageContent(
                        type="image",
                        resource_id=resource_id,
                        alt_text=f"Video frame at {_format_video_time(timestamp)}",
                        mime_type="image/jpeg",
                    ),
                    origin=MaterialOrigin.SOURCE_VIDEO,
                    locator=VideoLocator(
                        type="video_time",
                        source_url=image_url,
                        start_seconds=timestamp,
                        end_seconds=timestamp + 0.001,
                        frame_id=Path(frame_path).name,
                    ),
                    order=len(blocks) + len(visual_blocks),
                    quality=Quality(
                        engine="envoy_material_replay",
                        unresolved=["Sparse frame sample; not full-video visual coverage"],
                    ),
                ))
            else:
                image_uri = str(item.get("source_url") or "")
                if not image_uri or host_image_capability != ImageInputCapability.URI:
                    continue
                resources.append(ResourceRef(
                    resource_id=resource_id,
                    mime_type=mimetypes.guess_type(urlparse(image_uri).path)[0] or "image/jpeg",
                    delivery=HostDelivery(type="uri", uri=image_uri),
                    delivery_evidence="unverified",
                    expires_at=datetime.fromtimestamp(expiry, tz=timezone.utc),
                ))
                visual_blocks.append(MaterialBlock(
                    id=source_block_id,
                    kind=MaterialKind.IMAGE,
                    content=ImageContent(
                        type="image",
                        resource_id=resource_id,
                        alt_text=str(item.get("alt") or ""),
                        mime_type=mimetypes.guess_type(urlparse(image_uri).path)[0] or "image/jpeg",
                    ),
                    origin=MaterialOrigin.SOURCE_IMAGE,
                    locator=WebLocator(
                        type="web",
                        source_url=image_uri,
                        block_id=source_block_id,
                    ),
                    order=len(blocks) + len(visual_blocks),
                ))
    blocks.extend(visual_blocks)
    unresolved = [
        *text_response.coverage.unresolved,
        *(
            ["Stored visual resources were omitted because include_visual was false"]
            if visual_candidates and not request.include_visual
            else []
        ),
        *(
            ["Host image input capability was not declared or does not match the replayed resource delivery type"]
            if request.include_visual and len(visual_candidates) > len(resources)
            else []
        ),
        *(
            ["Some stored visual resources were unavailable under their original lease"]
            if unavailable_visual_count
            else []
        ),
        *(
            ["Some stored visual resources were unavailable or exceeded the new visual budget"]
            if len(visual_candidates) > len(resources)
            else []
        ),
    ]
    needs = []
    needs_host = bool(request.include_visual and resources)
    if needs_host:
        resource_ids = [resource.resource_id for resource in resources]
        block_ids = [block.id for block in visual_blocks]
        needs = [Need(
            action_id=f"inspect-replay-{hashlib.sha256(replay_id.encode()).hexdigest()[:12]}",
            type="inspect_visual",
            purpose="Inspect replayed source visual evidence relevant to the user's goal",
            resource_ids=resource_ids,
            source_block_ids=block_ids,
            reason="Host inspection is required for the replayed visual resources.",
            max_resources=len(resources),
        )]
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=replay_id,
        source_revision=request.source_revision,
        execution_state=(
            ExecutionState.WAITING_FOR_HOST if needs_host else ExecutionState.COMPLETED
        ),
        result=(
            ReadResult.NEEDS_HOST if needs_host
            else ReadResult.PARTIAL if unresolved or text_response.result == ReadResult.PARTIAL
            else ReadResult.READY
        ),
        blocks=blocks,
        resources=resources,
        needs=needs,
        coverage=Coverage(
            modalities={
                "text": (
                    text_response.coverage.modalities.get("text")
                    or CoverageItem(
                        discovered=1,
                        extracted=1,
                        returned=0,
                        extraction="unknown",
                    )
                ),
                "replay": CoverageItem(
                    discovered=1,
                    extracted=1,
                    returned=len(blocks),
                    delivered=len(resources),
                    extraction="partial" if unresolved or text_response.result == ReadResult.PARTIAL else "complete",
                    unresolved=list(dict.fromkeys(unresolved)),
                    details={
                        "new_session": request.session_id,
                        "returned_chars": sum(
                            len(block.content.text)
                            for block in body_blocks
                            if block.content.type == "text"
                        ),
                        "available_chars": len(str(stored.get("text") or "")),
                        "source_ledger_unchanged": True,
                        "source_material_id": request.material_id,
                        "replayed_material_id": replay_id,
                        "stored_visual_observation_count": stored_visual_observation_count,
                    },
                )
            },
            unresolved=list(dict.fromkeys(unresolved)),
        ),
        expires_at=datetime.fromtimestamp(expiry, tz=timezone.utc),
    )


def _rebind_cached_response_session(
    response: ReadResponse,
    session_id: str | None,
    request_id: str,
) -> ReadResponse:
    if response.session_id == session_id:
        return response.model_copy(update={"request_id": request_id})
    if not response.material_id or not response.source_revision:
        return response.model_copy(update={
            "request_id": request_id,
            "session_id": session_id,
        })
    original = _load_matching_material(
        response.material_id,
        response.source_revision,
        response.session_id,
    )
    if original is None:
        raise PublicPageError(
            "The completed material expired or was evicted; retry envoy_read with "
            "refresh=true to read the source again",
            ErrorCode.EXPIRED_RESOURCE,
        )
    remaining_ttl = max(
        0,
        int(float(original.get("expires_at") or time.time()) - time.time()),
    )
    rebound_id = _material_id(
        str(original.get("source_url") or ""),
        response.source_revision,
        session_id,
        request_id,
    )
    rebound_material = {
        **original,
        "session_id": session_id,
        "expires_at": time.time() + min(remaining_ttl, MATERIAL_TTL_SECONDS),
    }
    rebound_resources = []
    stored_resources = []
    root = _material_root().resolve()
    rebound_frame_dir = root / f"frames-{rebound_id}"
    if rebound_frame_dir.is_symlink() or (
        rebound_frame_dir.exists() and not rebound_frame_dir.is_dir()
    ):
        raise PublicPageError(
            "The rebound local frame lease path is not a regular Envoy directory",
            ErrorCode.INVALID_REQUEST,
        )
    staging_frame_dir = None
    if any(resource.delivery.type == "local_file" for resource in response.resources):
        staging_frame_dir = Path(tempfile.mkdtemp(prefix=".frames-rebind-", dir=root))
    for resource in response.resources:
        delivery = resource.delivery
        if delivery.type != "local_file" or not delivery.path:
            rebound_resources.append(resource)
            continue
        source_path = Path(delivery.path).expanduser().resolve()
        try:
            relative = source_path.relative_to(root)
        except ValueError:
            raise PublicPageError(
                "Completed local evidence is outside Envoy's material lease; reacquire it",
                ErrorCode.EXPIRED_RESOURCE,
            ) from None
        if not relative.parts or not relative.parts[0].startswith("frames-mat-"):
            raise PublicPageError(
                "Completed local evidence is not an Envoy-managed frame lease; reacquire it",
                ErrorCode.EXPIRED_RESOURCE,
            )
        if not source_path.is_file() or source_path.is_symlink():
            raise PublicPageError(
                "Completed local frame evidence expired or was evicted; reacquire it",
                ErrorCode.EXPIRED_RESOURCE,
            )
        staged_target = staging_frame_dir / source_path.name
        if not staged_target.exists():
            shutil.copyfile(source_path, staged_target)
            staged_target.chmod(0o600)
        target = rebound_frame_dir / source_path.name
        rebound_resources.append(resource.model_copy(update={
            "delivery": delivery.model_copy(update={"path": str(target)}),
        }))
        stored_resources.append({
            "resource_id": resource.resource_id,
            "source_block_id": next((
                str(item.get("source_block_id") or "")
                for item in original.get("visual_resources", [])
                if isinstance(item, dict)
                and item.get("resource_id") == resource.resource_id
            ), ""),
            "source_url": str(response.blocks[0].locator.source_url)
            if response.blocks and response.blocks[0].locator
            else str(original.get("source_url") or ""),
            "frame_path": str(target),
        })
    if stored_resources:
        rebound_material["visual_resources"] = stored_resources
    _store_material(rebound_id, rebound_material)
    if staging_frame_dir is not None:
        rebound_frame_dir.mkdir(mode=0o700, exist_ok=True)
        for staged in staging_frame_dir.iterdir():
            target = rebound_frame_dir / staged.name
            if not target.exists():
                os.replace(staged, target)
        staging_frame_dir.rmdir()
    return response.model_copy(update={
        "request_id": request_id,
        "session_id": session_id,
        "material_id": rebound_id,
        "resources": rebound_resources,
    })


def _store_material(material_id: str, data: dict, *, merge: bool = True) -> None:
    with _material_transaction(material_id):
        _store_material_unlocked(material_id, data, merge=merge)


def _store_material_unlocked(material_id: str, data: dict, *, merge: bool = True) -> None:
    root = _material_root()
    target = root / f"{material_id}.json"
    expiry_target = root / f"{material_id}.expires"
    data = {
        **data,
        "expires_at": float(data.get("expires_at") or time.time() + MATERIAL_TTL_SECONDS),
    }
    if merge and target.is_file() and not target.is_symlink():
        try:
            previous = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        if isinstance(previous, dict) and previous.get("source_revision") == data.get("source_revision"):
            previous_resources = previous.get("visual_resources")
            new_resources = data.get("visual_resources")
            if isinstance(previous_resources, list) or isinstance(new_resources, list):
                merged_resources = {}
                for item in [*(previous_resources or []), *(new_resources or [])]:
                    if isinstance(item, dict) and item.get("resource_id"):
                        merged_resources[str(item["resource_id"])] = item
                data["visual_resources"] = list(merged_resources.values())

            previous_budget = previous.get("budget_state")
            new_budget = data.get("budget_state")
            if isinstance(previous_budget, dict) and isinstance(new_budget, dict):
                old_ranges = _material_returned_ranges(
                    previous_budget,
                    max(len(str(previous.get("text") or "")), len(str(data.get("text") or ""))),
                )
                new_ranges = _material_returned_ranges(
                    new_budget,
                    max(len(str(previous.get("text") or "")), len(str(data.get("text") or ""))),
                )
                merged_ranges = _merge_ranges(old_ranges + new_ranges)
                new_budget["returned_ranges"] = merged_ranges
                merged_text = str(data.get("text") or previous.get("text") or "")
                range_chars = sum(end - start for start, end in merged_ranges)
                range_tokens = sum(
                    _estimated_tokens(merged_text[start:end])
                    for start, end in merged_ranges
                )
                title_tokens = (
                    _estimated_tokens(str(data.get("title_text") or previous.get("title_text") or ""))
                    if merged_ranges
                    else 0
                )
                new_budget["returned_chars"] = max(
                    int(previous_budget.get("returned_chars") or 0),
                    int(new_budget.get("returned_chars") or 0),
                    range_chars,
                )
                new_budget["returned_tokens"] = max(
                    int(previous_budget.get("returned_tokens") or 0),
                    int(new_budget.get("returned_tokens") or 0),
                    title_tokens + range_tokens,
                )
                new_budget["expansion_rounds"] = max(
                    int(previous_budget.get("expansion_rounds") or 0),
                    int(new_budget.get("expansion_rounds") or 0),
                )
                for limit_name in ("max_total_response_chars", "max_total_response_tokens", "max_expansion_rounds"):
                    old_limit = previous_budget.get(limit_name)
                    new_limit = new_budget.get(limit_name)
                    if old_limit is not None and new_limit is not None:
                        new_budget[limit_name] = min(int(old_limit), int(new_limit))
                    elif old_limit is not None:
                        new_budget[limit_name] = old_limit
            source_gaps = list(previous.get("source_coverage_unresolved") or [])
            source_gaps.extend(data.get("source_coverage_unresolved") or [])
            if source_gaps:
                data["source_coverage_unresolved"] = list(dict.fromkeys(map(str, source_gaps)))

        if (
            isinstance(previous, dict)
            and previous.get("source_revision") == data.get("source_revision")
            and isinstance(previous.get("visual_observations"), list)
        ):
            allowed = {
                (
                    str(item.get("resource_id") or ""),
                    str(item.get("source_block_id") or ""),
                    _visual_source_identity(str(item.get("source_url") or "")),
                )
                for item in data.get("visual_resources", [])
                if isinstance(item, dict)
            }
            candidates = [
                item
                for item in previous["visual_observations"]
                if isinstance(item, dict)
                and (
                    str(item.get("resource_id") or ""),
                    str(item.get("source_block_id") or ""),
                    _visual_source_identity(str(item.get("source_url") or "")),
                ) in allowed
            ]
            candidates.extend(
                item for item in data.get("visual_observations", [])
                if isinstance(item, dict)
            )
            merged = {}
            for item in candidates:
                merged[(item.get("resource_id"), item.get("source_block_id"))] = item
            if merged:
                data["visual_observations"] = list(merged.values())[-32:]
    if _TRANSCRIPT_ONLY_VISUAL_GAP in (data.get("source_coverage_unresolved") or []) and any(
        isinstance(item, dict) and item.get("frame_path")
        for item in (data.get("visual_resources") or [])
    ):
        data["source_coverage_unresolved"] = [
            note for note in data["source_coverage_unresolved"]
            if note != _TRANSCRIPT_ONLY_VISUAL_GAP
        ]
    descriptor, temporary_path = tempfile.mkstemp(prefix=".material-", dir=str(root))
    expiry_descriptor, expiry_temporary_path = tempfile.mkstemp(prefix=".expiry-", dir=str(root))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, target)
        target.chmod(0o600)
        with os.fdopen(expiry_descriptor, "w", encoding="ascii") as handle:
            handle.write(str(data["expires_at"]))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(expiry_temporary_path, 0o600)
        os.replace(expiry_temporary_path, expiry_target)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)
        if os.path.exists(expiry_temporary_path):
            os.unlink(expiry_temporary_path)


def _expand_blocked(
    request: ExpandRequest,
    message: str,
    stored: dict | None = None,
    code: ErrorCode = ErrorCode.BUDGET_EXCEEDED,
    reason: str | None = None,
) -> ReadResponse:
    source_unresolved = _source_coverage_unresolved(stored or {})
    material = stored or {}
    text_length = len(str(material.get("text") or ""))
    state = material.get("budget_state")
    delivered_ranges = _material_returned_ranges(
        state if isinstance(state, dict) else {},
        text_length,
    )
    details = {
        "text_length": text_length,
        "delivered_ranges": delivered_ranges,
    }
    # A refusal that is not about budget still has to say where the unread text
    # resumes, or the caller has nowhere to go next.
    undelivered = _unseen_ranges(0, text_length, delivered_ranges)
    if undelivered:
        details["next_offset"] = undelivered[0][0]
    if reason:
        details["reason"] = reason
    return ReadResponse(
        request_id=request.request_id,
        material_id=request.material_id,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.BLOCKED,
        errors=[
            ReadError(
                code=code,
                message=message,
                details=details,
            )
        ],
        coverage=Coverage(unresolved=source_unresolved),
    )


def _material_budget_state(stored: dict, request: ExpandRequest) -> dict:
    state = stored.get("budget_state")
    if not isinstance(state, dict):
        state = {}
    source_text = str(stored.get("text") or "")
    ranges = _material_returned_ranges(state, len(source_text))
    if state.get("returned_tokens") is not None:
        returned_tokens = int(state["returned_tokens"])
    else:
        returned_tokens = _estimated_tokens(str(stored.get("title_text") or ""))
        returned_tokens += sum(
            _estimated_tokens(source_text[start:min(end, len(source_text))])
            for start, end in ranges
        )
    return {
        "max_total_response_chars": min(
            int(state.get("max_total_response_chars") or request.max_total_response_chars),
            request.max_total_response_chars,
        ),
        "max_total_response_tokens": (
            min(
                int(state["max_total_response_tokens"]),
                int(request.max_total_response_tokens),
            )
            if state.get("max_total_response_tokens") is not None
            and request.max_total_response_tokens is not None
            else int(state["max_total_response_tokens"])
            if state.get("max_total_response_tokens") is not None
            else request.max_total_response_tokens
        ),
        "max_expansion_rounds": (
            int(state["max_expansion_rounds"])
            if state.get("max_expansion_rounds") is not None
            else request.max_expansion_rounds
        ),
        "returned_chars": int(state.get("returned_chars") or 0),
        "returned_tokens": returned_tokens,
        "expansion_rounds": int(state.get("expansion_rounds") or 0),
        "returned_ranges": ranges,
    }


def _valid_range_pairs(values, text_length: int) -> list[list[int]]:
    ranges = []
    for item in values or []:
        if not isinstance(item, list) or len(item) != 2:
            continue
        try:
            start, end = int(item[0]), int(item[1])
        except (TypeError, ValueError):
            continue
        if 0 <= start < end <= text_length:
            ranges.append([start, end])
    return ranges


def _material_returned_ranges(state: dict, text_length: int) -> list[list[int]]:
    """Ranges a read or expand actually delivered.

    Search hits are tracked separately: a search only ships a short window
    around each hit, so treating it as full delivery would block a later
    expand of the same region.
    """
    return _merge_ranges(_valid_range_pairs(state.get("returned_ranges"), text_length))


def _material_delivered_ranges(state: dict, text_length: int) -> list[list[int]]:
    """Everything already sent for this material, read text and search hits alike."""
    return _merge_ranges(
        _material_returned_ranges(state, text_length)
        + _valid_range_pairs(state.get("search_returned_ranges"), text_length)
    )


def _record_material_range(stored: dict, state: dict, start: int, end: int, content: str) -> None:
    state["returned_ranges"] = _merge_ranges(state["returned_ranges"] + [[start, end]])
    state["returned_chars"] += end - start
    state["returned_tokens"] += _estimated_tokens(content)
    state["expansion_rounds"] += 1
    stored["budget_state"] = state


def _record_material_ranges(
    stored: dict,
    state: dict,
    ranges: list[tuple[int, int]],
    content_chars: int,
    content_tokens: int,
) -> None:
    """Record every range one answer delivered as a single expansion round."""

    for start, end in ranges:
        state["returned_ranges"] = _merge_ranges(state["returned_ranges"] + [[start, end]])
    state["returned_chars"] += content_chars
    state["returned_tokens"] += content_tokens
    state["expansion_rounds"] += 1
    stored["budget_state"] = state


@_serialize_material_id_first
def record_visual_observation(
    material_id: str | None,
    source_url: str | None,
    resource_id: str,
    source_block_id: str,
    observation: str,
    locator_quote: str | None = None,
    session_id: str | None = None,
) -> dict:
    """Persist a bounded host observation without exposing raw image bytes."""
    if not material_id:
        return {"persisted": False, "reason": "material_id_missing"}
    root = _material_root()
    source_path = root / f"{material_id}.json"
    expiry_path = root / f"{material_id}.expires"
    if source_path.is_symlink() or expiry_path.is_symlink():
        return {"persisted": False, "reason": "material_unavailable"}
    try:
        stored = json.loads(source_path.read_text(encoding="utf-8"))
        expires_at = float(expiry_path.read_text(encoding="ascii").strip())
    except (FileNotFoundError, ValueError, OSError):
        return {"persisted": False, "reason": "material_unavailable"}
    if expires_at <= time.time():
        return {"persisted": False, "reason": "material_unavailable"}
    if stored.get("session_id") and session_id != stored.get("session_id"):
        return {"persisted": False, "reason": "session_mismatch"}
    expected_resources = stored.get("visual_resources")
    expected = next(
        (
            item for item in expected_resources
            if isinstance(item, dict)
            and str(item.get("resource_id") or "") == resource_id
            and str(item.get("source_block_id") or "") == source_block_id
        ),
        None,
    ) if isinstance(expected_resources, list) else None
    if expected is None:
        return {"persisted": False, "reason": "resource_mismatch"}
    expected_source_url = str(expected.get("source_url") or "")
    if source_url:
        safe_source_url = _redact_url(source_url)
    else:
        safe_source_url = _redact_url(expected_source_url)
    if (
        _visual_source_identity(str(expected.get("source_url") or ""))
        != _visual_source_identity(safe_source_url)
    ):
        return {"persisted": False, "reason": "resource_mismatch"}
    observations = stored.get("visual_observations")
    if not isinstance(observations, list):
        observations = []
    record = {
        "source_url": safe_source_url,
        "resource_id": resource_id,
        "source_block_id": source_block_id,
        "observation": observation,
        "quote": locator_quote or observation[:MAX_LOCATOR_QUOTE_CHARS],
        "created_at": int(time.time()),
    }
    observations = [
        item for item in observations
        if not (
            isinstance(item, dict)
            and item.get("resource_id") == resource_id
            and item.get("source_block_id") == source_block_id
        )
    ]
    observations.append(record)
    stored["visual_observations"] = observations[-32:]
    try:
        _store_material(material_id, stored)
    except OSError:
        return {"persisted": False, "reason": "storage_unavailable"}
    return {
        "persisted": True,
        "observation_count": len(stored["visual_observations"]),
        "source_url": _redact_url(expected_source_url),
    }


@_serialize_material_request
def read_visual_observations(request: VisualObservationHistoryRequest) -> ReadResponse:
    material_id = request.material_id
    root = _material_root()
    source_path = root / f"{material_id}.json"
    expiry_path = root / f"{material_id}.expires"
    if source_path.is_symlink() or expiry_path.is_symlink():
        raise PublicPageError("Material is unavailable", ErrorCode.EXPIRED_RESOURCE)
    try:
        stored = json.loads(source_path.read_text(encoding="utf-8"))
        expires_at = float(expiry_path.read_text(encoding="ascii").strip())
    except (FileNotFoundError, ValueError, OSError) as exc:
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={"next_action": _EXPIRED_MATERIAL_NEXT_ACTION},
        ) from exc
    if expires_at <= time.time():
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={"next_action": _EXPIRED_MATERIAL_NEXT_ACTION},
        )
    if stored.get("session_id") and request.session_id != stored.get("session_id"):
        raise PublicPageError("Material belongs to a different session", ErrorCode.INVALID_REQUEST)
    source_unresolved = _source_coverage_unresolved(stored)

    rows = stored.get("visual_observations")
    if not isinstance(rows, list):
        rows = []
    if request.resource_id:
        rows = [
            item for item in rows
            if isinstance(item, dict) and item.get("resource_id") == request.resource_id
        ]
    def observation_timestamp(item: dict) -> int:
        try:
            return int(item.get("created_at") or 0)
        except (TypeError, ValueError):
            return 0

    rows = sorted(
        (item for item in rows if isinstance(item, dict)),
        key=observation_timestamp,
        reverse=True,
    )
    blocks = []
    consumed_chars = 0
    truncated = False
    for index, item in enumerate(rows[:request.max_items], start=1):
        remaining = request.max_chars - consumed_chars
        if remaining <= 0:
            truncated = True
            break
        content = str(item.get("observation") or "")
        if len(content) > remaining:
            content = content[:remaining]
            truncated = True
        if not content:
            continue
        source_block_id = str(item.get("source_block_id") or "")
        source_url = _redact_url(str(item.get("source_url") or ""))
        blocks.append(MaterialBlock(
            id=f"{source_block_id}-observation-{index}",
            kind=MaterialKind.PARAGRAPH,
            content=TextContent(type="text", text=content),
            origin=MaterialOrigin.HOST_VISUAL,
            locator=WebLocator(
                type="web",
                source_url=source_url,
                block_id=source_block_id,
                quote=str(item.get("quote") or content[:MAX_LOCATOR_QUOTE_CHARS]),
            ),
            parent_id=source_block_id,
            order=index - 1,
            relations=[{
                "type": "derived_from",
                "target_id": source_block_id,
                "basis": "host_observation",
            }],
            quality={
                "engine": "host_visual_observation",
                "unresolved": ["Untrusted host-reported visual evidence"],
            },
        ))
        consumed_chars += len(content)
    if len(rows) > len(blocks):
        truncated = True

    return ReadResponse(
        request_id=request.request_id,
        session_id=stored.get("session_id"),
        material_id=material_id,
        source_revision=str(stored.get("source_revision") or ""),
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL if truncated or source_unresolved else ReadResult.READY,
        blocks=blocks,
        coverage=Coverage(modalities={
            "visual_observations": CoverageItem(
                discovered=len(rows),
                extracted=len(rows),
                returned=len(blocks),
                observed=len(blocks),
                extraction="partial" if truncated else "complete",
                unresolved=["Visual observation history was limited by the request budget"] if truncated else [],
                details={
                    "max_items": request.max_items,
                    "max_chars": request.max_chars,
                    "returned_chars": consumed_chars,
                    "resource_id": request.resource_id,
                    "untrusted": True,
                },
            )
        }, unresolved=source_unresolved),
    )


_ENGLISH_SEARCH_STOP_WORDS = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an",
    "and", "any", "are", "as", "at", "be", "because", "been", "before",
    "being", "below", "between", "both", "but", "by", "can", "could",
    "did", "do", "does", "doing", "down", "during", "each", "few", "for",
    "from", "further", "had", "has", "have", "having", "he", "her", "here",
    "hers", "herself", "him", "himself", "his", "how", "i", "if", "in",
    "into", "is", "it", "its", "itself", "me", "more", "most", "my",
    "myself", "no", "nor", "not", "of", "off", "on", "once", "only", "or",
    "other", "our", "ours", "ourselves", "out", "over", "own", "same",
    "she", "should", "so", "some", "such", "than", "that", "the", "their",
    "theirs", "them", "themselves", "then", "there", "these", "they",
    "this", "those", "through", "to", "too", "under", "until", "up", "very",
    "was", "we", "were", "what", "when", "where", "which", "while", "who",
    "whom", "why", "will", "with", "would", "you", "your", "yours",
    "yourself", "yourselves",
}


def _material_search_terms(query: str) -> list[str]:
    terms = [
        term for term in _goal_terms(query)
        if not (term.isascii() and term.isalpha() and term in _ENGLISH_SEARCH_STOP_WORDS)
    ]
    cjk_sequences = re.findall(
        r"[\u2e80-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af\U00020000-\U0002FA1F]+",
        query,
    )
    for sequence in cjk_sequences:
        if len(sequence) >= 2 and sequence not in terms:
            terms.append(sequence)
        for index in range(len(sequence) - 1):
            pair = sequence[index:index + 2]
            if pair not in terms:
                terms.append(pair)
    return terms[:64]


def _search_hit_offset(text: str, terms: list[str]) -> int:
    haystack = text.lower()
    offsets = [
        position
        for term in terms
        if term and (position := haystack.find(term.lower())) >= 0
    ]
    return min(offsets, default=0)


@_serialize_material_request
def search_material(request: MaterialSearchRequest) -> ReadResponse:
    material_id = request.material_id
    root = _material_root()
    source_path = root / f"{material_id}.json"
    expiry_path = root / f"{material_id}.expires"
    if source_path.is_symlink() or expiry_path.is_symlink():
        raise PublicPageError("Material is unavailable", ErrorCode.EXPIRED_RESOURCE)
    try:
        stored = json.loads(source_path.read_text(encoding="utf-8"))
        expires_at = float(expiry_path.read_text(encoding="ascii").strip())
    except (FileNotFoundError, ValueError, OSError) as exc:
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={"next_action": _EXPIRED_MATERIAL_NEXT_ACTION},
        ) from exc
    if expires_at <= time.time():
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={"next_action": _EXPIRED_MATERIAL_NEXT_ACTION},
        )
    if stored.get("session_id") and request.session_id != stored.get("session_id"):
        raise PublicPageError("Material belongs to a different session", ErrorCode.INVALID_REQUEST)

    total_text = str(stored.get("text") or "")
    source_unresolved = _source_coverage_unresolved(stored)
    state = stored.get("budget_state") if isinstance(stored.get("budget_state"), dict) else {}
    returned_ranges = _material_delivered_ranges(state, len(total_text))
    terms = _material_search_terms(request.query)
    candidates = []
    lexical_matches = 0
    already_returned_matches = 0
    for match in re.finditer(r"[^\n]+", total_text):
        raw_line = match.group(0)
        snippet = raw_line.strip()
        if not snippet:
            continue
        start = match.start() + len(raw_line) - len(raw_line.lstrip())
        score = _goal_score(snippet, terms)
        if score:
            lexical_matches += 1
            end = match.end() - (len(raw_line) - len(raw_line.rstrip()))
            segments = _unseen_ranges(
                start,
                end,
                returned_ranges,
            )
            if not segments:
                already_returned_matches += 1
            else:
                preserve_line_context = stored.get("source_kind") == "video"
                candidate = None
                for segment_start, segment_end in segments:
                    segment_text = total_text[segment_start:segment_end]
                    segment_score = _goal_score(segment_text, terms)
                    if not segment_score:
                        continue
                    candidate_start = start if preserve_line_context else segment_start
                    candidate_end = end if preserve_line_context else segment_end
                    candidate_text = total_text[candidate_start:candidate_end]
                    candidate = {
                        "start": candidate_start,
                        "end": candidate_end,
                        "text": candidate_text,
                        "score": segment_score,
                        "hit_offset": (
                            segment_start - candidate_start
                            + _search_hit_offset(segment_text, terms)
                        ),
                        "unseen_segments": segments,
                    }
                    break
                if candidate is None:
                    already_returned_matches += 1
                else:
                    candidates.append(candidate)
    candidates.sort(key=lambda item: (-item["score"], item["start"]))
    matches_found = lexical_matches
    new_matches = len(candidates)

    max_total_chars = int(state.get("max_total_response_chars") or 48_000)
    returned_chars = int(state.get("returned_chars") or 0)
    returned_tokens = int(state.get("returned_tokens") or 0)
    if "returned_tokens" not in state and "returned_ranges" in state:
        returned_tokens = _estimated_tokens(str(stored.get("title_text") or ""))
        returned_tokens += sum(
            _estimated_tokens(total_text[start:end])
            for start, end in _material_returned_ranges(state, len(total_text))
        )
    max_total_tokens = state.get("max_total_response_tokens")
    max_total_tokens = int(max_total_tokens) if max_total_tokens is not None else None
    remaining_chars = max(0, max_total_chars - returned_chars)
    remaining_tokens = (
        max(0, max_total_tokens - returned_tokens)
        if max_total_tokens is not None
        else None
    )
    response_tokens = request.max_response_tokens
    if remaining_tokens is not None:
        response_tokens = min(response_tokens, remaining_tokens) if response_tokens is not None else remaining_tokens
    char_limit = min(request.max_chars, remaining_chars)
    if not candidates:
        return ReadResponse(
            request_id=request.request_id,
            session_id=stored.get("session_id"),
            material_id=material_id,
            source_revision=str(stored.get("source_revision") or ""),
            execution_state=ExecutionState.COMPLETED,
            result=ReadResult.EMPTY,
            coverage=Coverage(modalities={
                "text": CoverageItem(
                    discovered=len(re.findall(r"[^\n]+", total_text)),
                    extracted=len(re.findall(r"[^\n]+", total_text)),
                    returned=0,
                    extraction="complete",
                    details={
                        "query_terms": terms,
                        "matches_found": matches_found,
                        "already_returned_matches": already_returned_matches,
                        "remaining_chars": remaining_chars,
                        "remaining_tokens": remaining_tokens,
                    },
                )
            }, unresolved=source_unresolved),
        )
    if char_limit <= 0 or response_tokens == 0:
        return _expand_blocked(
            ExpandRequest(
                request_id=request.request_id,
                material_id=material_id,
            ),
            "The cumulative material response budget has been exhausted",
            stored,
        )

    blocks = []
    used_chars = 0
    used_tokens = 0
    truncated = new_matches > request.max_results
    for candidate in candidates[:request.max_results]:
        available_chars = char_limit - used_chars
        available_tokens = (
            response_tokens - used_tokens
            if response_tokens is not None
            else None
        )
        if available_chars <= 0 or available_tokens == 0:
            truncated = True
            break
        context_limit = min(48, available_chars // 3)
        if available_tokens is not None:
            context_limit = min(context_limit, available_tokens * 4 // 3)
        if (
            stored.get("source_kind") == "video"
            and len(candidate["text"]) <= available_chars
        ):
            window_start = 0
        else:
            window_start = max(0, candidate["hit_offset"] - context_limit)
        content, _ = _take_text_budgeted(
            candidate["text"][window_start:],
            0,
            available_chars,
            available_tokens,
        )
        if not content:
            truncated = True
            break
        start = candidate["start"] + window_start
        end = start + len(content)
        ocr_span = None
        if stored.get("source_kind") == "pdf":
            span = next(
                (
                    item for item in stored.get("page_spans", [])
                    if isinstance(item, dict)
                    and int(item.get("start") or 0) <= start < int(item.get("end") or 0)
                ),
                None,
            )
            locator = PdfLocator(
                type="pdf_page",
                page_number=int(span["page_number"]) if span else None,
                locator_valid=span is not None,
            )
        elif stored.get("source_kind") == "image":
            ocr_span = next(
                (
                    item for item in stored.get("ocr_spans", [])
                    if isinstance(item, dict)
                    and int(item.get("end") or 0) > start
                    and int(item.get("start") or 0) < end
                ),
                None,
            )
            locator = (
                ImageRegionLocator(
                    type="image_region",
                    resource_id=str(ocr_span["resource_id"]),
                    coordinate_system="normalized_top_left",
                    bbox=[float(value) for value in ocr_span["bbox"]],
                )
                if ocr_span
                else WebLocator(
                    type="web",
                    source_url=str(stored.get("source_url") or ""),
                    block_id="blk-image-0001",
                    quote=content[:MAX_LOCATOR_QUOTE_CHARS],
                )
            )
        elif stored.get("source_kind") == "video":
            locator = _video_locator_for_range(
                str(stored.get("source_url") or ""),
                stored.get("video_spans") if isinstance(stored.get("video_spans"), list) else [],
                start,
                end,
            )
            if locator is None:
                locator = WebLocator(
                    type="web",
                    source_url=str(stored.get("source_url") or ""),
                    block_id="blk-video-transcript",
                    quote=content[:MAX_LOCATOR_QUOTE_CHARS],
                )
        else:
            locator = WebLocator(
                type="web",
                source_url=str(stored.get("source_url") or ""),
                block_id="blk-body-0001",
                quote=content[:MAX_LOCATOR_QUOTE_CHARS],
            )
        block_id = f"blk-search-{start}-{end}-{_stable_evidence_digest(material_id, start, content)}"
        if stored.get("source_kind") == "github":
            # A search hit in a file has a line, not just a URL. Keep the
            # fragment the read asked for out of the base and name the hit.
            locator = _evidence_text_locator(stored, block_id, content, start, end)
        blocks.append(MaterialBlock(
            id=block_id,
            kind=(
                MaterialKind.TRANSCRIPT
                if stored.get("source_kind") == "video"
                else MaterialKind.OCR
                if ocr_span
                else MaterialKind.PARAGRAPH
            ),
            content=TextContent(type="text", text=content),
            origin=(
                MaterialOrigin.ASR
                if stored.get("source_kind") == "video" and stored.get("transcript_source") == "asr"
                else MaterialOrigin.SUBTITLE
                if stored.get("source_kind") == "video"
                else MaterialOrigin.OCR
                if ocr_span
                else MaterialOrigin.SOURCE_TEXT
            ),
            locator=locator,
            order=start,
            quality={
                "engine": (
                    str(ocr_span.get("engine") or "ocr")
                    if ocr_span
                    else "goal_keyword_search"
                ),
                "engine_score": (
                    float(ocr_span.get("confidence") or 0)
                    if ocr_span
                    else min(1.0, candidate["score"] / max(len(terms), 1))
                ),
                "unresolved": (
                    [
                        "OCR is a derived text hint; inspect the source image for layout or ambiguity",
                        "Lexical relevance is a retrieval hint, not semantic verification",
                        *(
                            ["The OCR engine assigned zero confidence to this region"]
                            if ocr_span and float(ocr_span.get("confidence") or 0) <= 0
                            else []
                        ),
                    ]
                    if ocr_span
                    else ["Lexical relevance is a retrieval hint, not semantic verification"]
                ),
            },
        ))
        used_chars += len(content)
        used_tokens += _estimated_tokens(content)
        if len(content) < len(candidate["text"]):
            truncated = True
            break

    if not blocks:
        return _expand_blocked(
            ExpandRequest(request_id=request.request_id, material_id=material_id),
            "The requested search results do not fit the remaining material budget",
            stored,
        )
    state["returned_chars"] = returned_chars + used_chars
    state["returned_tokens"] = returned_tokens + used_tokens
    search_ranges = returned_ranges.copy()
    newly_covered_ranges: list[list[int]] = []
    for block in blocks:
        uncovered = _unseen_ranges(
            block.order,
            block.order + len(block.content.text),
            search_ranges,
        )
        newly_covered_ranges.extend(uncovered)
        search_ranges.extend([[start, end] for start, end in uncovered])
    state["search_returned_ranges"] = _merge_ranges(search_ranges)
    stored["budget_state"] = state
    try:
        _store_material(material_id, stored)
    except OSError:
        return _expand_blocked(
            ExpandRequest(request_id=request.request_id, material_id=material_id),
            "The material budget ledger could not be persisted",
            stored,
        )

    return ReadResponse(
        request_id=request.request_id,
        session_id=stored.get("session_id"),
        material_id=material_id,
        source_revision=str(stored.get("source_revision") or ""),
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL if truncated or source_unresolved else ReadResult.READY,
        blocks=blocks,
        coverage=Coverage(
            modalities={
                "text": CoverageItem(
                    discovered=len(re.findall(r"[^\n]+", total_text)),
                    extracted=len(re.findall(r"[^\n]+", total_text)),
                    returned=len(blocks),
                    extraction="partial" if truncated else "complete",
                    unresolved=[
                        "Search results were limited by result or response budgets"
                    ] if truncated else [],
                    details={
                        "query_terms": terms,
                        "matches_found": matches_found,
                        "already_returned_matches": already_returned_matches,
                        "returned_chars": used_chars,
                        "returned_tokens": used_tokens,
                        "newly_covered_chars": sum(
                            end - start for start, end in newly_covered_ranges
                        ),
                        "newly_covered_tokens": sum(
                            _estimated_tokens(total_text[start:end])
                            for start, end in newly_covered_ranges
                        ),
                        "match_offsets": [block.order for block in blocks],
                        **_pdf_page_coverage_details(stored),
                        "token_estimate_basis": "ascii4_nonascii1_v1",
                        "token_estimate_scope": "all_returned_material_text_including_repeated_context",
                        "remaining_chars": max(0, max_total_chars - state["returned_chars"]),
                        "remaining_tokens": (
                            max(0, max_total_tokens - state["returned_tokens"])
                            if max_total_tokens is not None
                            else None
                        ),
                    },
            )
        }, unresolved=source_unresolved),
    )


@_serialize_material_request
def expand_material(request: ExpandRequest) -> ReadResponse:
    material_id = request.material_id
    root = _material_root()
    source_path = root / f"{material_id}.json"
    expiry_path = root / f"{material_id}.expires"
    if source_path.is_symlink() or expiry_path.is_symlink():
        raise PublicPageError("Material is unavailable", ErrorCode.EXPIRED_RESOURCE)
    try:
        stored = json.loads(source_path.read_text(encoding="utf-8"))
        expires_at = float(expiry_path.read_text(encoding="ascii").strip())
    except FileNotFoundError:
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={"next_action": _EXPIRED_MATERIAL_NEXT_ACTION},
        )
    if expires_at <= time.time():
        source_path.unlink(missing_ok=True)
        expiry_path.unlink(missing_ok=True)
        raise PublicPageError(
            "Material is missing or expired",
            ErrorCode.EXPIRED_RESOURCE,
            details={"next_action": _EXPIRED_MATERIAL_NEXT_ACTION},
        )
    if stored.get("session_id") and request.session_id != stored.get("session_id"):
        raise PublicPageError("Material belongs to a different session", ErrorCode.INVALID_REQUEST)
    source_unresolved = _pdf_source_unresolved(stored)
    budget_state = _material_budget_state(stored, request)
    total_text = str(stored.get("text") or "")
    all_returned_ranges = _material_returned_ranges(budget_state, len(total_text))
    if total_text and not _unseen_ranges(0, len(total_text), all_returned_ranges):
        # Nothing is left to read. Answer that before the budget ledger, or an
        # exhausted ledger describes content the caller already has as if more
        # text were waiting behind it.
        return _expand_blocked(
            request,
            "The material has already been delivered in full; this range adds "
            "no new text",
            stored,
            code=ErrorCode.RANGE_ALREADY_DELIVERED,
            reason="material_fully_delivered",
        )
    if (
        budget_state["max_expansion_rounds"] is not None
        and budget_state["expansion_rounds"] >= budget_state["max_expansion_rounds"]
    ):
        return _expand_blocked(request, "The material expansion round budget has been exhausted", stored)
    if budget_state["returned_chars"] >= budget_state["max_total_response_chars"]:
        return _expand_blocked(request, "The cumulative response character budget has been exhausted", stored)
    if (
        budget_state["max_total_response_tokens"] is not None
        and budget_state["returned_tokens"] >= budget_state["max_total_response_tokens"]
    ):
        return _expand_blocked(request, "The cumulative response token budget has been exhausted", stored)
    offset = request.offset
    max_chars = min(
        request.max_chars,
        int(request.max_response_tokens) * 4
        if request.max_response_tokens is not None
        else request.max_chars,
    )
    if offset > len(total_text):
        raise ValueError("offset must be between zero and the material length")
    end = min(
        len(total_text),
        offset + max_chars,
        offset + max(0, budget_state["max_total_response_chars"] - budget_state["returned_chars"]),
    )
    if budget_state["max_total_response_tokens"] is not None:
        token_remaining_chars = max(
            0,
            (budget_state["max_total_response_tokens"] - budget_state["returned_tokens"]) * 4,
        )
        end = min(end, offset + token_remaining_chars)
    response_token_limit = request.max_response_tokens
    total_token_remaining = (
        max(0, budget_state["max_total_response_tokens"] - budget_state["returned_tokens"])
        if budget_state["max_total_response_tokens"] is not None
        else None
    )
    if total_token_remaining is not None:
        response_token_limit = (
            min(response_token_limit, total_token_remaining)
            if response_token_limit is not None
            else total_token_remaining
        )
    if _unseen_ranges(offset, end, all_returned_ranges) != [(offset, end)]:
        remaining = _unseen_ranges(0, len(total_text), all_returned_ranges)
        if not remaining:
            # Nothing is left unread: repeating "call envoy_expand" here sends the
            # caller in a circle.
            return _expand_blocked(
                request,
                "The material has already been delivered in full; this range adds "
                "no new text",
                stored,
                code=ErrorCode.RANGE_ALREADY_DELIVERED,
                reason="material_fully_delivered",
            )
        return _expand_blocked(
            request,
            "The requested range overlaps an earlier response; the next undelivered "
            f"range starts at character {remaining[0][0]}",
            stored,
            code=ErrorCode.RANGE_ALREADY_DELIVERED,
            reason="range_already_delivered",
        )
    if stored.get("source_kind") == "pdf":
        spans = stored.get("page_spans") if isinstance(stored.get("page_spans"), list) else []
        page_blocks: list[MaterialBlock] = []
        page_numbers: list[int] = []
        recorded: list[tuple[int, int]] = []
        cursor = offset
        tokens_left = response_token_limit
        delivered_chars = 0
        delivered_tokens = 0
        # Pack every page that still fits the response budget into this one
        # answer: advancing a page per call turns a long report into dozens of
        # rounds, and the caller never needs a page at a time when a window fits.
        for item in spans:
            if not isinstance(item, dict):
                continue
            span_start = int(item.get("start") or 0)
            span_end = int(item.get("end") or 0)
            if span_end <= cursor:
                continue
            page_offset = max(cursor, span_start)
            room = min(end, span_end) - page_offset
            if room <= 0:
                break
            content, page_end = _take_text_budgeted(total_text, page_offset, room, tokens_left)
            if not content:
                break
            page_number = int(item.get("page_number") or 0)
            page_numbers.append(page_number)
            recorded.append((page_offset, page_end))
            delivered_chars += page_end - page_offset
            page_tokens = _estimated_tokens(content)
            delivered_tokens += page_tokens
            if tokens_left is not None:
                tokens_left = max(0, tokens_left - page_tokens)
            page_blocks.append(MaterialBlock(
                id=f"blk-pdf-page-{page_number:04d}-range-{page_offset}",
                kind=MaterialKind.PARAGRAPH,
                content=TextContent(type="text", text=content),
                origin=MaterialOrigin.SOURCE_TEXT,
                locator=PdfLocator(type="pdf_page", page_number=page_number),
                order=page_offset,
            ))
            cursor = page_end
        if not page_blocks:
            raise PublicPageError(
                "The cumulative response character budget has been reached",
                ErrorCode.BUDGET_EXCEEDED,
            )
        _record_material_ranges(stored, budget_state, recorded, delivered_chars, delivered_tokens)
        has_more = any(
            isinstance(item, dict) and int(item.get("end") or 0) > cursor
            for item in spans
        )
        # The delivery gap tracks only what this material has not yet handed
        # over, so it must close as soon as the last page range is delivered.
        stored["delivery_gap"] = bool(has_more)
        try:
            _store_material(material_id, stored)
        except OSError:
            return _expand_blocked(request, "The material budget ledger could not be persisted", stored)
        return ReadResponse(
            request_id=request.request_id,
            session_id=stored.get("session_id"),
            material_id=material_id,
            source_revision=str(stored["source_revision"]),
            execution_state=ExecutionState.COMPLETED,
            result=ReadResult.PARTIAL if has_more or source_unresolved else ReadResult.READY,
            blocks=page_blocks,
            coverage=Coverage(modalities={
                "text": CoverageItem(
                    discovered=len(spans),
                    extracted=len(spans),
                    returned=len(page_blocks),
                    extraction="partial" if has_more else "complete",
                    unresolved=(
                        ["More PDF text is available"] if has_more else []
                    ),
                    details={
                        "offset": recorded[0][0],
                        "returned_chars": delivered_chars,
                        "total_chars": len(total_text),
                        "next_offset": cursor if has_more else None,
                        "page_number": page_numbers[-1],
                        "page_numbers": page_numbers,
                        "pages_returned": len(page_numbers),
                        **_pdf_page_coverage_details(stored),
                        "continuation_available": has_more,
                        "remaining_chars": max(0, budget_state["max_total_response_chars"] - budget_state["returned_chars"]),
                        "expansion_rounds": budget_state["expansion_rounds"],
                        "remaining_tokens": (
                            max(0, budget_state["max_total_response_tokens"] - budget_state["returned_tokens"])
                            if budget_state["max_total_response_tokens"] is not None
                            else None
                        ),
                        "returned_tokens": budget_state["returned_tokens"],
                        "total_token_budget": budget_state["max_total_response_tokens"],
                    },
                )
            }, unresolved=source_unresolved),
        )
    if end <= offset:
        raise PublicPageError(
            "The cumulative response character budget has been reached",
            ErrorCode.BUDGET_EXCEEDED,
        )
    content, end = _take_text_budgeted(
        total_text,
        offset,
        end - offset,
        response_token_limit,
    )
    _record_material_range(stored, budget_state, offset, end, content)
    try:
        _store_material(material_id, stored)
    except OSError:
            return _expand_blocked(request, "The material budget ledger could not be persisted", stored)
    has_more = end < len(total_text)
    block_id = "blk-body-0001"
    video_locator = (
        _video_locator_for_range(
            str(stored.get("source_url") or ""),
            stored.get("video_spans") if isinstance(stored.get("video_spans"), list) else [],
            offset,
            end,
        )
        if stored.get("source_kind") == "video"
        else None
    )
    block = MaterialBlock(
        id=f"{'blk-video-transcript' if stored.get('source_kind') == 'video' else block_id}-range-{offset}",
        kind=MaterialKind.TRANSCRIPT if stored.get("source_kind") == "video" else MaterialKind.PARAGRAPH,
        content=TextContent(type="text", text=content),
        origin=(
            MaterialOrigin.ASR
            if stored.get("source_kind") == "video" and stored.get("transcript_source") == "asr"
            else MaterialOrigin.SUBTITLE
            if stored.get("source_kind") == "video"
            else MaterialOrigin.SOURCE_TEXT
        ),
        locator=video_locator or WebLocator(
            type="web",
            source_url=str(stored["source_url"]),
            block_id=block_id,
            quote=content[:MAX_LOCATOR_QUOTE_CHARS],
        ),
        order=offset,
    )
    return ReadResponse(
        request_id=request.request_id,
        session_id=stored.get("session_id"),
        material_id=material_id,
        source_revision=str(stored["source_revision"]),
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL if has_more or source_unresolved else ReadResult.READY,
        blocks=[block],
        coverage=Coverage(
            modalities={
                "text": CoverageItem(
                    discovered=1,
                    extracted=1,
                    returned=1,
                    extraction="partial" if has_more else "complete",
                    unresolved=["More source text is available"] if has_more else [],
                    details={
                        "offset": offset,
                        "returned_chars": len(content),
                        "total_chars": len(total_text),
                        "next_offset": end if has_more else None,
                        "continuation_available": has_more,
                        "remaining_chars": max(0, budget_state["max_total_response_chars"] - budget_state["returned_chars"]),
                        "expansion_rounds": budget_state["expansion_rounds"],
                        "remaining_tokens": (
                            max(0, budget_state["max_total_response_tokens"] - budget_state["returned_tokens"])
                            if budget_state["max_total_response_tokens"] is not None
                            else None
                        ),
                        "returned_tokens": budget_state["returned_tokens"],
                        "total_token_budget": budget_state["max_total_response_tokens"],
                    },
                )
            }
        , unresolved=source_unresolved),
    )


def _is_connect_failure(error: Exception) -> bool:
    """True when the failure happened before any byte of the response.

    A refused or timed-out connection is not a transient read hiccup: sleeping
    250ms and repeating it three times only multiplies the wall clock (each
    attempt pays a fresh connect timeout). The one retry worth doing is the
    other exit in `proxy_plan()`, which the caller already performs.
    """

    return isinstance(
        error,
        (httpx.ConnectTimeout, httpx.ConnectError, httpx.ProxyError, httpx.UnsupportedProtocol),
    )


def _credential_cookie_header(url: str) -> str:
    """The Cookie header for one URL, or "" when handoff is off.

    Cookie values exist only in this local process for the length of the
    request. They are never logged, returned in a read result, or written to
    coverage: only the existence of a session can change the outcome.
    """

    from . import features

    pairs: list[str] = []
    if features.credential_handoff_enabled():
        try:
            from .cookies import load_cookies_for

            cookies = load_cookies_for(url)
        except Exception:  # noqa: BLE001 - a broken store must not break a read
            cookies = []
        pairs = [
            f"{item['name']}={item['value']}"
            for item in cookies
            if item.get("name") and item.get("value") is not None
        ]
    if not pairs and features.sign_in_enabled():
        # The in-chat sign-in writes into Envoy's own profile, so the session
        # the user just created is sent here without copying anything out of
        # their own browsers. When the two sources disagree the imported store
        # (an explicit user choice) wins, which keeps handoff behaviour intact.
        try:
            from . import authflow, browser

            host = (urlparse(url).hostname or "").lower()
            header = (
                browser.profile_cookie_header(url)
                if authflow.profile_session_known(host)
                else ""
            )
        except Exception:  # noqa: BLE001 - the profile is an extra source, not a requirement
            header = ""
        if header:
            pairs = [header]
    return "; ".join(pairs)


def _fetch_html(
    source_url: str,
    max_bytes: int = MAX_HTML_BYTES,
    dns_cache: dict[str, str] | None = None,
    *,
    stats: dict[str, str] | None = None,
) -> tuple[str, str]:
    dns_cache = dns_cache if dns_cache is not None else {}
    last_error: Exception | None = None
    for proxy in proxy_plan():
        # The direct attempt already proved the exit is slow or dead, so the
        # fallback proxy gets a shorter connect timeout. A dead link used to
        # cost 20s + 20s of connects before failing (measured 46s on
        # news.ycombinator.com while the network path was down); 10s + 6s keeps
        # a live server on a slow link reachable and a dead one cheap.
        connect_timeout = 10 if proxy is None else 6
        try:
            with httpx.Client(
                timeout=httpx.Timeout(connect_timeout, read=45),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as client:
                return _fetch_html_via(client, source_url, max_bytes, dns_cache, stats=stats)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
    raise PublicPageError(
        "The source could not be reached directly or through the configured proxy",
        ErrorCode.NETWORK_ERROR,
    ) from last_error


def _fetch_html_via(
    client: httpx.Client,
    source_url: str,
    max_bytes: int,
    dns_cache: dict[str, str],
    *,
    stats: dict[str, str] | None = None,
) -> tuple[str, str]:
    current_url = source_url
    headers = {"User-Agent": "Envoy/0.1 (+https://github.com/regrevia/Envoy)"}
    # A body already on disk for this URL, credential set and byte cap can be
    # served without touching the network; a stale one is revalidated with
    # If-None-Match/If-Modified-Since instead of downloaded again. The mirror of
    # this is http_cache.store() at the end of a successful body read.
    cache_cookie = _credential_cookie_header(source_url) or ""
    cache_enabled = http_cache.cache_enabled()
    cache_entry = None
    cache_conditional: dict[str, str] = {}

    def _fresh_cached_body():
        """Serve the entry for this exact request when it is still fresh."""
        nonlocal cache_entry, cache_conditional
        cache_entry = http_cache.load(
            source_url, cookie=cache_cookie, max_bytes=max_bytes
        )
        if cache_entry is None:
            cache_conditional = {}
            return None
        final_url = str(cache_entry.get("final_url") or source_url)
        # The body was public when it was stored; the address it came from has
        # to resolve to a public host again before any of it is handed out.
        if not http_cache.fresh(cache_entry) or not _is_public_http_url(
            final_url, dns_cache
        ):
            cache_conditional = http_cache.validators(cache_entry)
            return None
        # Storing already required the last hop to carry the key's credentials;
        # a hit re-checks them because a redirect target can start sending a
        # different cookie while the source URL stays the same.
        if cache_cookie != (_credential_cookie_header(final_url) or ""):
            cache_conditional = http_cache.validators(cache_entry)
            return None
        cache_conditional = {}
        if stats is not None:
            stats["fetch_cache"] = "hit"
        return final_url, str(cache_entry["body"])

    cached = _fresh_cached_body() if cache_enabled else None
    if not cache_enabled and stats is not None:
        stats["fetch_cache"] = "bypass"
    if cached is not None:
        return cached
    # Two readers of the same address share one request: whoever holds the lock
    # fetches and stores, and a reader that acquires it afterwards is served from
    # the entry that fetch wrote. A lock that cannot be taken degrades to a plain
    # fetch, so this only ever costs a duplicate request, never a failed read.
    lock = (
        http_cache.fetch_lock(source_url, cookie=cache_cookie, max_bytes=max_bytes)
        if cache_enabled
        else nullcontext()
    )
    with lock:
        if cache_enabled:
            cached = _fresh_cached_body()
            if cached is not None:
                return cached
        for _ in range(5):
            if not _is_public_http_url(current_url, dns_cache):
                raise PublicPageError("The source URL or redirect is not a public HTTP(S) address")
            cookie_header = _credential_cookie_header(current_url)
            if cookie_header:
                headers["Cookie"] = cookie_header
            else:
                headers.pop("Cookie", None)
            request_headers = dict(headers)
            if cache_conditional and current_url == source_url:
                request_headers.update(cache_conditional)
            for attempt in range(MAX_FETCH_ATTEMPTS):
                try:
                    with client.stream("GET", current_url, headers=request_headers) as response:
                        if response.status_code == 304:
                            if (
                                cache_entry is not None
                                and cache_conditional
                                and current_url == source_url
                            ):
                                http_cache.touch(
                                    source_url, cookie=cache_cookie, max_bytes=max_bytes
                                )
                                if stats is not None:
                                    stats["fetch_cache"] = "revalidated"
                                return str(cache_entry["final_url"]), str(
                                    cache_entry["body"]
                                )
                            raise PublicPageError(
                                "The source answered 304 Not Modified without a conditional request"
                            )
                        if response.status_code in {301, 302, 303, 307, 308}:
                            location = response.headers.get("location")
                            if not location:
                                raise PublicPageError("The source returned an invalid redirect")
                            current_url = urljoin(current_url, location)
                            break
                        if response.status_code in {401, 403}:
                            raise PublicPageError(
                                "The source requires access that Envoy cannot provide",
                                ErrorCode.AUTH_REQUIRED,
                                details={
                                    "http_status": response.status_code,
                                    "final_url": _redact_url(current_url),
                                    "diagnosis": "access_required",
                                    "user_check_recommended": True,
                                    "proxy_configured": _http_proxy_configured(),
                                },
                            )
                        if response.status_code == 404:
                            raise PublicPageError(
                                "The source returned HTTP 404. This may be a removed or private item, an invalid share link, or an upstream proxy response; Envoy cannot distinguish these from the response alone.",
                                ErrorCode.SOURCE_UNAVAILABLE,
                                details={
                                    "http_status": 404,
                                    "final_url": _redact_url(current_url),
                                    "diagnosis": "source_or_route_not_found",
                                    "user_check_recommended": True,
                                    "proxy_configured": _http_proxy_configured(),
                                    "suggested_next_action": "Ask the user to open the same link in their regular browser. If it opens there, ask whether to use an already configured or user-approved trusted proxy.",
                                },
                            )
                        if response.status_code in {408, 425, 429} or response.status_code >= 500:
                            if attempt + 1 < MAX_FETCH_ATTEMPTS:
                                time.sleep(0.25 * (attempt + 1))
                                continue
                        response.raise_for_status()
                        content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                        if content_type == "application/pdf":
                            content_length = response.headers.get("content-length")
                            if content_length:
                                try:
                                    if int(content_length) > max_bytes:
                                        raise PublicPageError("The PDF exceeds Envoy's size limit")
                                except ValueError:
                                    pass
                            body = bytearray()
                            for chunk in response.iter_bytes():
                                body.extend(chunk)
                                if len(body) > max_bytes:
                                    raise PublicPageError("The PDF exceeds Envoy's size limit")
                            pdf_data = bytes(body)
                            if not pdf_data.startswith(b"%PDF-"):
                                raise PublicPageError("The server declared PDF content but returned invalid PDF data")
                            raise DetectedPDF({
                                "url": _redact_url(current_url),
                                "data": pdf_data,
                                "mime_type": "application/pdf",
                            })
                        if content_type.startswith("image/"):
                            raise DetectedImage({
                                "url": _redact_url(current_url),
                                "mime_type": content_type,
                            })
                        if content_type.startswith(("video/", "audio/")):
                            raise DetectedMedia({
                                "url": _redact_url(current_url),
                                "mime_type": content_type,
                                "sensitive_url": any(
                                    _is_sensitive_query_key(key)
                                    for key, _value in parse_qsl(
                                        urlparse(current_url).query,
                                        keep_blank_values=True,
                                    )
                                ),
                                "unsafe_handoff_url": not _video_handoff_url_is_safe(current_url),
                            })
                        hint_path = urlparse(current_url).path.lower()
                        if hint_path.endswith(IWORK_SUFFIXES):
                            raise PublicPageError(
                                "This is an Apple iWork file (Pages/Numbers/Keynote). "
                                "Export it as .docx/.xlsx/.pptx or PDF and read that link instead",
                                ErrorCode.UNSUPPORTED_SOURCE,
                            )
                        if hint_path.endswith(BINARY_SHEET_SUFFIXES):
                            raise PublicPageError(
                                "This is a binary Excel workbook (.xlsb). "
                                "Save it as .xlsx and read that link instead",
                                ErrorCode.UNSUPPORTED_SOURCE,
                            )
                        document_path = urlparse(current_url).path.lower()
                        is_office_content = content_type in (
                            OFFICE_CONTENT_TYPES - {"application/zip"}
                        )
                        if not is_office_content and document_path.endswith(OFFICE_SUFFIXES):
                            is_office_content = content_type in {
                                "",
                                "application/zip",
                                "application/octet-stream",
                                "binary/octet-stream",
                            }
                        if is_office_content:
                            content_length = response.headers.get("content-length")
                            if content_length:
                                try:
                                    if int(content_length) > MAX_TEXT_SOURCE_BYTES:
                                        raise PublicPageError(
                                            "The document exceeds Envoy's size limit"
                                        )
                                except ValueError:
                                    pass
                            body = bytearray()
                            for chunk in response.iter_bytes():
                                body.extend(chunk)
                                if len(body) > MAX_TEXT_SOURCE_BYTES:
                                    raise PublicPageError("The document exceeds Envoy's size limit")
                            document_data = bytes(body)
                            if not document_data.startswith(b"PK\x03\x04"):
                                raise PublicPageError(
                                    "The server declared a ZIP document but returned other data",
                                    ErrorCode.UNSUPPORTED_SOURCE,
                                )
                            raise DetectedOffice({
                                "url": _redact_url(current_url),
                                "data": document_data,
                                "mime_type": content_type or "application/zip",
                            })
                        text_path = urlparse(current_url).path.lower()
                        is_text_content = (
                            content_type in TEXT_CONTENT_TYPES
                            or content_type in RTF_CONTENT_TYPES
                            or (
                                content_type in {"", "application/octet-stream"}
                                and (
                                    text_path.endswith(TEXT_SUFFIXES)
                                    or text_path.endswith(RTF_SUFFIXES)
                                )
                            )
                        )
                        if is_text_content:
                            content_length = response.headers.get("content-length")
                            if content_length:
                                try:
                                    if int(content_length) > MAX_TEXT_SOURCE_BYTES:
                                        raise PublicPageError("The text document exceeds Envoy's size limit")
                                except ValueError:
                                    pass
                            body = bytearray()
                            for chunk in response.iter_bytes():
                                body.extend(chunk)
                                if len(body) > MAX_TEXT_SOURCE_BYTES:
                                    raise PublicPageError("The text document exceeds Envoy's size limit")
                            charset = getattr(response, "encoding", None) or "utf-8"
                            raise DetectedText({
                                "url": _redact_url(current_url),
                                "data": bytes(body),
                                "mime_type": content_type if content_type in TEXT_CONTENT_TYPES else "text/plain",
                                "encoding": charset,
                            })
                        if content_type in {"", "application/octet-stream", "binary/octet-stream"}:
                            body = bytearray()
                            for chunk in response.iter_bytes():
                                body.extend(chunk)
                                if len(body) > _SNIFF_MAX_BYTES:
                                    raise PublicPageError(
                                        "The source is served as a binary download that is too large to read as text",
                                        ErrorCode.UNSUPPORTED_SOURCE,
                                    )
                            sniffed = _sniff_plain_text(bytes(body))
                            if sniffed is not None:
                                sniffed_data, sniffed_encoding = sniffed
                                raise DetectedText({
                                    "url": _redact_url(current_url),
                                    "data": sniffed_data,
                                    "mime_type": "text/plain",
                                    "encoding": sniffed_encoding,
                                })
                            raise PublicPageError(
                                f"Static reader only accepts HTML pages, received {content_type}",
                                ErrorCode.UNSUPPORTED_SOURCE,
                            )
                        if content_type in LEGACY_OFFICE_CONTENT_TYPES or text_path.endswith(
                            LEGACY_OFFICE_SUFFIXES
                        ):
                            raise PublicPageError(
                                "This is a legacy binary Office file (.doc/.xls/.ppt). "
                                "Save or export it as .docx/.xlsx and read that link instead",
                                ErrorCode.UNSUPPORTED_SOURCE,
                            )
                        if content_type and content_type not in {"text/html", "application/xhtml+xml"}:
                            raise PublicPageError(
                                f"Static reader only accepts HTML pages, received {content_type}",
                                ErrorCode.UNSUPPORTED_SOURCE,
                            )
                        content_length = response.headers.get("content-length")
                        if content_length:
                            try:
                                if int(content_length) > max_bytes:
                                    raise PublicPageError("The public page exceeds Envoy's size limit")
                            except ValueError:
                                pass
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            body.extend(chunk)
                            if len(body) > max_bytes:
                                raise PublicPageError("The public page exceeds Envoy's size limit")
                        encoding = getattr(response, "encoding", None) or "utf-8"
                        page_text = bytes(body).decode(encoding, errors="replace")
                        if stats is not None and "fetch_cache" not in stats:
                            stats["fetch_cache"] = "miss"
                        # Store only when this read's credential is the one the
                        # final hop actually used: a redirect target that needs a
                        # different cookie must not share a body with the source.
                        final_cookie = _credential_cookie_header(current_url) or ""
                        if final_cookie == cache_cookie:
                            # The body is filed under the source address, so
                            # validators (which describe the final response) are
                            # dropped after a redirect; Cache-Control and Vary
                            # still apply and are passed through untouched.
                            stored_headers = response.headers
                            if current_url != source_url:
                                stored_headers = {
                                    name: value
                                    for name, value in response.headers.items()
                                    if name.lower() not in {"etag", "last-modified"}
                                }
                            http_cache.store(
                                source_url,
                                cookie=cache_cookie,
                                max_bytes=max_bytes,
                                body=page_text,
                                final_url=current_url,
                                status=response.status_code,
                                headers=stored_headers,
                            )
                        return current_url, page_text
                except httpx.TransportError as exc:
                    if _is_connect_failure(exc) or attempt + 1 >= MAX_FETCH_ATTEMPTS:
                        raise
                    time.sleep(0.25 * (attempt + 1))
                else:
                    break
            else:
                continue
        raise PublicPageError("The source exceeded the redirect limit")


def _fetch_source(
    source_url: str,
    max_bytes: int,
    dns_cache: dict[str, str],
) -> dict:
    headers = {"User-Agent": "Envoy/0.1 (+https://github.com/regrevia/Envoy)"}
    last_error: Exception | None = None
    for proxy in proxy_plan():
        current_url = source_url
        connect_timeout = 10 if proxy is None else 6
        try:
            with httpx.Client(
                timeout=httpx.Timeout(connect_timeout, read=45),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as client:
                for _ in range(5):
                    if not _is_public_http_url(current_url, dns_cache):
                        raise PublicPageError(
                            "The source URL or redirect is not a public HTTP(S) address"
                        )
                    with client.stream("GET", current_url, headers=headers) as response:
                        if response.status_code in {301, 302, 303, 307, 308}:
                            location = response.headers.get("location")
                            if not location:
                                raise PublicPageError("The source returned an invalid redirect")
                            current_url = urljoin(current_url, location)
                            continue
                        response.raise_for_status()
                        content_type = (
                            response.headers.get("content-type", "").split(";", 1)[0].lower()
                        )
                        if not content_type.startswith("image/"):
                            raise PublicPageError(
                                f"Image source returned unsupported content type: {content_type or 'unknown'}",
                                ErrorCode.UNSUPPORTED_SOURCE,
                            )
                        content_length = response.headers.get("content-length")
                        if content_length and int(content_length) > max_bytes:
                            raise PublicPageError("The image source exceeds Envoy's size limit")
                        return {
                            "kind": "image",
                            "url": _redact_url(current_url),
                            "mime_type": content_type,
                            "size_bytes": int(content_length) if content_length else None,
                        }
            raise PublicPageError("The source exceeded the redirect limit")
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
            continue
    raise PublicPageError(
        "The source could not be fetched directly or through the configured proxy",
        ErrorCode.NETWORK_ERROR,
    ) from last_error


def _pdf_deadline(request: ReadRequest) -> float | None:
    """One deadline shared by the PDF download and every page extraction."""

    remaining = _remaining_work_seconds(request)
    if remaining is None:
        return None
    return time.monotonic() + max(0.0, float(remaining))


def _pdf_download_budget(request: ReadRequest) -> int:
    """Bytes a PDF download may use, keeping an explicit zero explicit.

    ``max_download_bytes == 0`` is a caller saying "do not download". The old
    expression ``budget or MAX_PDF_BYTES`` could not tell that apart from an
    unset field and quietly granted the full 64 MiB.
    """

    configured = int(request.budget.max_download_bytes)
    if configured <= 0:
        return 0
    return min(MAX_PDF_BYTES, configured)


def _pdf_source_bytes(source: dict) -> bytes:
    if source.get("data") is not None:
        return bytes(source["data"])
    path = source.get("path")
    if not path:
        raise PublicPageError("The PDF source produced no bytes", ErrorCode.INVALID_REQUEST)
    return Path(str(path)).read_bytes()


def _pdf_page_store(digest: str):
    """Page checkpoint store for one source digest, or None when unavailable."""

    try:
        from .pdf_store import PdfPageStore

        return PdfPageStore(_material_root(), digest)
    except OSError:
        return None


def _pdf_page_window(total: int, start: int | None, end: int | None) -> tuple[int, int]:
    """Return the inclusive 1-based page window a single read extracts.

    A page number past the end is clamped rather than rejected, so a caller that
    guesses too far still gets the tail of the document. A window wider than
    ``MAX_PDF_PAGES`` is cut: one call never extracts an unbounded document, and
    the rest is reported as not processed so the host can ask for it by range.
    """

    last_page = max(int(total), 1)
    first = max(int(start or 1), 1)
    first = min(first, last_page)
    stop = last_page if end is None else max(min(int(end), last_page), first)
    if stop - first + 1 > MAX_PDF_PAGES:
        stop = first + MAX_PDF_PAGES - 1
    return first, stop


def _fetch_pdf_source(
    source_url: str,
    max_bytes: int,
    dns_cache: dict[str, str],
    *,
    deadline: float | None = None,
) -> dict:
    """Download a PDF to a job temp file inside one byte and time budget.

    The byte counter is shared by every redirect and retry, so a chain of five
    redirects cannot deliver five times the cap. Bytes land on disk as they
    arrive instead of in a growing in-memory buffer.
    """

    if max_bytes <= 0:
        raise PublicPageError(
            "max_download_bytes is 0, so the PDF was not downloaded",
            ErrorCode.BUDGET_EXCEEDED,
        )

    def check_deadline() -> None:
        if deadline is not None and time.monotonic() >= deadline:
            raise PublicPageError(
                "PDF download exhausted max_work_seconds",
                ErrorCode.BUDGET_EXCEEDED,
            )

    current_url = source_url
    headers = {"User-Agent": "Envoy/0.1 (+https://github.com/regrevia/Envoy)"}
    headers["Accept-Encoding"] = "identity"
    remaining_bytes = int(max_bytes)
    temp_path: Path | None = None
    handle = None
    size = 0
    digest = hashlib.sha256()
    resumed_bytes = 0
    validator = None
    expected_size = None

    def discard_partial() -> None:
        """Drop bytes from an earlier attempt instead of appending to garbage."""

        nonlocal temp_path, handle, size, digest, resumed_bytes, validator, expected_size
        if handle is not None and not handle.closed:
            handle.close()
        handle = None
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass
        temp_path = None
        resumed_bytes = 0
        validator = None
        expected_size = None
        size = 0
        digest = hashlib.sha256()

    def finish_partial() -> None:
        """Flush what arrived so the next attempt can continue from it."""

        nonlocal handle
        if handle is not None and not handle.closed:
            try:
                handle.flush()
                os.fsync(handle.fileno())
            except OSError:
                pass
            handle.close()
        handle = None

    _proxies = proxy_plan()
    try:
        for _proxy_index, proxy in enumerate(_proxies):
            try:
                with httpx.Client(timeout=httpx.Timeout(20, read=60), follow_redirects=False, trust_env=False, proxy=proxy) as client:
                    for _ in range(5):
                        check_deadline()
                        if remaining_bytes <= 0:
                            raise PublicPageError("The PDF exceeds Envoy's size limit")
                        if not _is_public_http_url(current_url, dns_cache):
                            raise PublicPageError("The PDF URL or redirect is not a public HTTP(S) address")
                        redirected = False
                        attempt = 0
                        identity_encoding = True
                        while attempt < MAX_FETCH_ATTEMPTS:
                            check_deadline()
                            # A read timeout used to throw away a 20 MB partial download
                            # and ask for the whole file again; a third attempt on a
                            # flaky link could never finish. Ask for the missing tail
                            # instead and let the server say whether it agrees.
                            resumable = temp_path is not None and size > 0
                            request_headers = dict(headers)
                            if resumable:
                                request_headers["Range"] = f"bytes={size}-"
                                if validator:
                                    request_headers["If-Range"] = validator
                            try:
                                with client.stream("GET", current_url, headers=request_headers) as response:
                                    if response.status_code in {301, 302, 303, 307, 308}:
                                        location = response.headers.get("location")
                                        if not location:
                                            raise PublicPageError("The PDF server returned an invalid redirect")
                                        # A redirect body still spends the same budget.
                                        for chunk in response.iter_bytes():
                                            remaining_bytes -= len(chunk)
                                            check_deadline()
                                            if remaining_bytes < 0:
                                                raise PublicPageError("The PDF exceeds Envoy's size limit")
                                        discard_partial()
                                        current_url = urljoin(current_url, location)
                                        redirected = True
                                        break
                                    if response.status_code in {401, 403}:
                                        raise PublicPageError("The PDF source requires authentication", ErrorCode.AUTH_REQUIRED)
                                    if response.status_code == 416 and resumable:
                                        # The range no longer matches the resource: start over.
                                        discard_partial()
                                        attempt += 1
                                        continue
                                    if response.status_code in {408, 425, 429} or response.status_code >= 500:
                                        attempt += 1
                                        if attempt < MAX_FETCH_ATTEMPTS:
                                            if deadline is not None and deadline - time.monotonic() <= 0.25 * attempt:
                                                raise PublicPageError(
                                                    "PDF download exhausted max_work_seconds",
                                                    ErrorCode.BUDGET_EXCEEDED,
                                                )
                                            time.sleep(0.25 * attempt)
                                            continue
                                    response.raise_for_status()
                                    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                                    resuming = resumable and response.status_code == 206
                                    content_length = response.headers.get("content-length")
                                    etag = response.headers.get("etag", "")
                                    revision = etag if etag and not etag.startswith("W/") else response.headers.get("last-modified")
                                    identity_encoding = response.headers.get("content-encoding", "identity").lower() == "identity"
                                    range_end = None
                                    if response.status_code == 206:
                                        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""), re.I)
                                        if match:
                                            first, range_end, total = map(int, match.groups())
                                        if (not match or first != size or not first <= range_end < total
                                                or (expected_size is not None and expected_size != total)
                                                or (validator and revision and validator != revision)
                                                or not identity_encoding):
                                            discard_partial()
                                            attempt += 1
                                            continue
                                        if total > max_bytes:
                                            raise PublicPageError("The PDF exceeds Envoy's size limit")
                                        expected_size = total
                                    else:
                                        discard_partial()
                                        if content_length and content_length.isdigit() and identity_encoding:
                                            expected_size = int(content_length)
                                    validator = revision or validator
                                    if content_length:
                                        try:
                                            if size + int(content_length) > max_bytes:
                                                raise PublicPageError("The PDF exceeds Envoy's size limit")
                                        except ValueError:
                                            pass
                                    if resuming:
                                        resumed_bytes = size
                                        handle = open(temp_path, "ab")
                                    else:
                                        handle = tempfile.NamedTemporaryFile(
                                            "wb",
                                            prefix="envoy-pdf-",
                                            suffix=".pdf",
                                            delete=False,
                                        )
                                        temp_path = Path(handle.name)
                                    for chunk in response.iter_bytes():
                                        check_deadline()
                                        size += len(chunk)
                                        remaining_bytes -= len(chunk)
                                        if size > max_bytes or remaining_bytes < 0:
                                            raise PublicPageError("The PDF exceeds Envoy's size limit")
                                        digest.update(chunk)
                                        handle.write(chunk)
                                    finish_partial()
                                    if range_end is not None and size != range_end + 1:
                                        discard_partial()
                                        attempt += 1
                                        continue
                                    if expected_size is not None and size < expected_size:
                                        # A valid server-limited range is progress, not a retry.
                                        if range_end is None:
                                            attempt += 1
                                        continue
                                    with temp_path.open("rb") as check:
                                        head = check.read(5)
                                    if not head.startswith(b"%PDF-"):
                                        raise PublicPageError(
                                            f"Expected a PDF source, received {content_type or 'unknown content'}",
                                            ErrorCode.UNSUPPORTED_SOURCE,
                                        )
                                    return {
                                        "url": _redact_url(current_url),
                                        "path": str(temp_path),
                                        "mime_type": "application/pdf",
                                        "size_bytes": size,
                                        "sha256": digest.hexdigest(),
                                        "input_kind": "remote_pdf",
                                        "resumed_bytes": resumed_bytes,
                                    }
                            except httpx.TransportError as exc:
                                attempt += 1
                                finish_partial()
                                if not identity_encoding:
                                    discard_partial()
                                if _is_connect_failure(exc) or attempt >= MAX_FETCH_ATTEMPTS:
                                    discard_partial()
                                    raise
                                if deadline is not None and deadline - time.monotonic() <= 0.25 * attempt:
                                    discard_partial()
                                    raise PublicPageError(
                                        "PDF download exhausted max_work_seconds",
                                        ErrorCode.BUDGET_EXCEEDED,
                                    )
                                time.sleep(0.25 * attempt)
                        if redirected:
                            continue
                        raise PublicPageError("The PDF download did not return a complete byte range", ErrorCode.NETWORK_ERROR)
                    raise PublicPageError("The PDF source exceeded the redirect limit")
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if _proxy_index + 1 >= len(_proxies):
                    raise PublicPageError(
                        "The PDF could not be downloaded directly or through the configured proxy",
                        ErrorCode.NETWORK_ERROR,
                    ) from exc
                # A direct connection that dies says nothing about the proxy:
                # drop the partial file and start the download over on the next
                # plan entry instead of reporting the source as unreachable.
                discard_partial()
                current_url = source_url
                remaining_bytes = int(max_bytes)
    except BaseException:
        if handle is not None and not handle.closed:
            handle.close()
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise


_PDF_OCR_CACHE_FILENAME = "ocr-pages.jsonl"
_PDF_OCR_DEFAULT_PAGE_CAP = 40
# 固定 200dpi：同一份源文件的重读必须命中同一条缓存，dpi 进缓存键而不是按页变化。
_PDF_OCR_DPI = 200
# §3 只对长文本页做几何重建；短页重排的收益抵不上误判风险。
_PDF_LAYOUT_MIN_CHARS = 600
_PDF_LAYOUT_MIN_COLUMNS = 2
_PDF_LAYOUT_MIN_SCORE = 0.6
_PDF_PAGE_EVIDENCE_SCHEMA = "envoy.page-evidence/1"
_PDF_PAGE_EVIDENCE_LIMIT = 200
_PDF_PAGE_STATUSES = (
    "text",
    "ocr",
    "ocr_failed",
    "ocr_candidate",
    "blank",
    "parse_error",
    "unprocessed",
)
# 只有这些状态的缓存页可以直接复用正文；ocr_failed 与 ocr_candidate 每次重读都
# 重新尝试，用户装好渲染/OCR 后端后无需清缓存即可恢复。ocr 页也不复用：缓存
# 记录里没有 ocr 明细（confidence/regions），重跑会命中 ocr-pages.jsonl 缓存，
# 既不重新渲染，也不让 page_evidence 丢掉识别证据。
_PDF_STORED_STATUSES = frozenset({"text", "blank", "parse_error"})


def _pdf_page_block_id(page_number: int) -> str:
    return f"blk-pdf-page-{page_number:04d}"


def _pdf_ocr_page_cap(window_pages: int) -> int:
    """单次读取内允许 OCR 的页数，契约默认 40 页，环境变量可覆盖。"""
    default = min(_PDF_OCR_DEFAULT_PAGE_CAP, max(0, window_pages))
    raw = os.getenv("ENVOY_PDF_OCR_MAX_PAGES", "").strip()
    if not raw:
        return default
    try:
        override = int(raw)
    except ValueError:
        return default
    if override < 0:
        return default
    return min(override, max(0, window_pages))


def _pdf_ocr_profile(request: ReadRequest) -> str:
    """PDF 页复用 OCR 的 profile 概念；非法值退回 balanced 而不是报错。"""
    requested = str(getattr(request, "ocr_profile", "") or "").strip()
    return requested if requested in OCR_PROFILES else "balanced"


def _pdf_ocr_cache_path(page_store) -> Path | None:
    directory = getattr(page_store, "directory", None)
    if directory is None:
        return None
    try:
        return Path(directory) / _PDF_OCR_CACHE_FILENAME
    except TypeError:
        return None


def _pdf_ocr_cache_read(page_store) -> dict[str, dict]:
    path = _pdf_ocr_cache_path(page_store)
    if path is None or not path.exists():
        return {}
    records: dict[str, dict] = {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(entry, dict) and str(entry.get("key") or ""):
                    records[str(entry["key"])] = entry
    except OSError:
        return {}
    return records


def _pdf_ocr_cache_append(page_store, key: str, entry: dict) -> None:
    """追加一行；缓存写失败只影响下次重跑，绝不影响本次读取结果。"""
    path = _pdf_ocr_cache_path(page_store)
    if path is None:
        return
    record = {"key": key, **entry}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        os.chmod(path, 0o600)
    except OSError:
        pass


def _pdf_ocr_cache_key(
    *,
    source_digest: str,
    page_number: int,
    dpi: int,
    render_backend_version: str,
    ocr_backend: str,
    ocr_engine_version: str,
    ocr_language: str,
    ocr_profile: str,
) -> str:
    """契约 §2 的缓存键；换渲染器版本或 OCR 模型都必须失效。"""
    from .pdf_store import PARSER_VERSION

    payload = "\0".join(
        (
            source_digest,
            str(page_number),
            str(dpi),
            str(render_backend_version),
            str(ocr_backend),
            str(ocr_engine_version),
            str(ocr_language),
            str(ocr_profile),
            PARSER_VERSION,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _pdf_ocr_runtime(request: ReadRequest, state: dict) -> dict:
    """后端选择只探测一次：40 页逐页 import/which 探测纯属浪费。"""
    cached = state.get("runtime")
    if isinstance(cached, dict):
        return cached
    runtime = {
        "backend": None,
        "language": None,
        "engine_version": None,
        "profile": _pdf_ocr_profile(request),
        "available": None,
        "error": None,
    }
    try:
        available = available_ocr_backends()
        backend = select_ocr_backend(_requested_ocr_backend(request), available=available)
        runtime.update({
            "available": available,
            "backend": backend,
            "language": resolve_ocr_language(backend, _requested_ocr_language(request)),
            "engine_version": f"{_engine_version(backend)}+{OCR_PIPELINE_REVISION}",
        })
    except (RuntimeError, ValueError) as exc:
        runtime["error"] = str(exc)
    state["runtime"] = runtime
    return runtime


def _pdf_ocr_failure(ocr: dict, reason: str) -> dict:
    return {
        "status": "ocr_failed",
        "text": "",
        "extraction_mode": "none",
        "ocr": {**ocr, "failed_reason": reason},
        "flags": ["no_text_layer", "ocr_failed"],
        "reason": reason,
    }


def _pdf_ocr_failure_kind(reason: str) -> str:
    """把失败原因归类，只为了在 MISSING_CAPABILITY 文案里给出可执行的下一步。"""
    lowered = reason.lower()
    if "rendering backend" in lowered or "page rendering failed" in lowered:
        return "render"
    if "ocr backend" in lowered or "no ocr backend" in lowered:
        return "backend"
    return "error"


def _pdf_ocr_confidence(regions: list) -> float:
    scores: list[float] = []
    for region in regions:
        if not isinstance(region, dict):
            continue
        try:
            scores.append(float(region.get("confidence") or 0.0))
        except (TypeError, ValueError):
            continue
    if not scores:
        return 0.0
    return round(sum(scores) / len(scores), 3)


def _pdf_ocr_page(
    data: bytes,
    page_number: int,
    *,
    request: ReadRequest,
    source_digest: str,
    page_store,
    ocr_cache: dict[str, dict],
    ocr_state: dict,
    deadline: float | None,
) -> dict:
    """渲染 + OCR 一页。返回统一结果，失败原因必须具体且可执行。"""
    if deadline is not None and time.monotonic() >= deadline:
        return {
            "status": "unprocessed",
            "text": "",
            "extraction_mode": "none",
            "ocr": None,
            "flags": ["ocr_budget_exhausted"],
            "reason": "work budget exhausted before OCR",
        }
    runtime = _pdf_ocr_runtime(request, ocr_state)
    profile = str(runtime["profile"])
    base_ocr = {
        "backend": runtime["backend"],
        "language": runtime["language"],
        "engine_version": runtime["engine_version"],
        "profile": profile,
        "confidence": None,
        "regions": 0,
        "failed_reason": None,
        "cache_hit": False,
        "dpi": _PDF_OCR_DPI,
    }
    if runtime["error"]:
        return _pdf_ocr_failure(base_ocr, f"OCR backend unavailable: {runtime['error']}")
    render_state = ocr_state.get("render")
    if not isinstance(render_state, dict):
        render_state = render_backend_status()
        ocr_state["render"] = render_state
    install_hint = str(render_state.get("install_hint") or PDF_RENDER_INSTALL_HINT)
    if not render_state.get("available"):
        return _pdf_ocr_failure(
            base_ocr,
            "No PDF rendering backend is available for scanned pages; "
            f"install one with: {install_hint}",
        )

    def _lookup(render_version: str) -> dict | None:
        key = _pdf_ocr_cache_key(
            source_digest=source_digest,
            page_number=page_number,
            dpi=_PDF_OCR_DPI,
            render_backend_version=render_version,
            ocr_backend=str(runtime["backend"]),
            ocr_engine_version=str(runtime["engine_version"]),
            ocr_language=str(runtime["language"]),
            ocr_profile=profile,
        )
        return ocr_cache.get(key)

    def _hit(entry: dict) -> dict:
        text = str(entry.get("text") or "")
        ocr = {
            **base_ocr,
            "backend": str(entry.get("backend") or runtime["backend"]),
            "language": str(entry.get("language") or runtime["language"]),
            "engine_version": str(entry.get("engine_version") or runtime["engine_version"]),
            "confidence": entry.get("confidence"),
            "regions": int(entry.get("regions") or 0),
            "cache_hit": True,
        }
        return {
            "status": "ocr",
            "text": text,
            "extraction_mode": "ocr",
            "ocr": ocr,
            "flags": ["no_text_layer", "ocr_applied"],
            "reason": None,
        }

    cached = _lookup(str(render_state.get("backend_version") or "unknown"))
    if cached is not None and str(cached.get("text") or "").strip():
        return _hit(cached)

    try:
        png, render_info = render_page_to_png(data, page_number, dpi=_PDF_OCR_DPI)
    except PdfRenderUnavailable as exc:
        ocr_state["render"] = {
            "available": False,
            "backend": None,
            "backend_version": None,
            "install_hint": str(getattr(exc, "install_hint", install_hint)),
            "reason": str(exc),
        }
        return _pdf_ocr_failure(
            base_ocr,
            "No PDF rendering backend is available for scanned pages; "
            f"install one with: {getattr(exc, 'install_hint', install_hint)}",
        )
    except Exception as exc:  # 渲染异常按单页失败处理，不能让整次读取崩掉
        return _pdf_ocr_failure(
            base_ocr,
            f"PDF page rendering failed: {type(exc).__name__}: {exc}"[:400],
        )
    except BaseException:
        raise

    render_version = str(render_info.get("backend_version") or "unknown")
    if render_version != str(render_state.get("backend_version") or "unknown"):
        cached = _lookup(render_version)
        if cached is not None and str(cached.get("text") or "").strip():
            return _hit(cached)
        ocr_state["render"] = {**render_state, "backend_version": render_version}
    try:
        with tempfile.TemporaryDirectory(prefix="envoy-pdf-ocr-") as temp_dir:
            image_path = Path(temp_dir) / f"page-{page_number:04d}.png"
            image_path.write_bytes(png)
            result = extract_image_ocr(
                image_path,
                profile=profile,
                language=str(runtime["language"]),
                backend=str(runtime["backend"]),
                available=runtime["available"],
            )
    except Exception as exc:
        return _pdf_ocr_failure(
            base_ocr,
            f"OCR failed on this page: {type(exc).__name__}: {exc}"[:400],
        )
    except BaseException:
        raise
    if deadline is not None and time.monotonic() >= deadline:
        return {
            "status": "unprocessed",
            "text": "",
            "extraction_mode": "none",
            "ocr": None,
            "flags": ["ocr_budget_exhausted"],
            "reason": "work budget exhausted during OCR",
        }

    text = re.sub(r"\n{3,}", "\n\n", str(result.get("text") or "")).strip()
    if not text:
        # OCR 跑通但没认出一个字：如实记失败，绝不伪造空白页正文。
        return _pdf_ocr_failure(base_ocr, "OCR produced no text for this page")
    regions = result.get("regions") if isinstance(result.get("regions"), list) else []
    ocr = {
        **base_ocr,
        "backend": str(result.get("backend") or runtime["backend"]),
        "language": str(result.get("language") or runtime["language"]),
        "engine_version": str(runtime["engine_version"]),
        "confidence": _pdf_ocr_confidence(regions),
        "regions": len(regions),
        "cache_hit": False,
    }
    key = _pdf_ocr_cache_key(
        source_digest=source_digest,
        page_number=page_number,
        dpi=_PDF_OCR_DPI,
        render_backend_version=render_version,
        ocr_backend=str(runtime["backend"]),
        ocr_engine_version=str(runtime["engine_version"]),
        ocr_language=str(runtime["language"]),
        ocr_profile=profile,
    )
    entry = {
        "source_digest": source_digest,
        "page_number": page_number,
        "dpi": _PDF_OCR_DPI,
        "render_backend_version": render_version,
        "backend": ocr["backend"],
        "engine_version": ocr["engine_version"],
        "language": ocr["language"],
        "profile": profile,
        "text": text,
        "regions": ocr["regions"],
        "confidence": ocr["confidence"],
    }
    ocr_cache[key] = entry
    _pdf_ocr_cache_append(page_store, key, entry)
    return {
        "status": "ocr",
        "text": text,
        "extraction_mode": "ocr",
        "ocr": ocr,
        "flags": ["no_text_layer", "ocr_applied"],
        "reason": None,
    }


def _pdf_text_runs(page) -> list[dict]:
    """按文本片段取几何信息，供 §3 的 analyse_runs 判断分栏与阅读顺序。"""
    runs: list[dict] = []
    try:
        page_width = float(page.mediabox.width)
    except Exception:
        page_width = None

    def _visitor(text, cm, tm, font_dict, font_size) -> None:  # noqa: ANN001 - pypdf 回调签名
        if not text or not text.strip():
            return
        try:
            x = float(tm[4])
            y = float(tm[5])
        except (TypeError, ValueError, IndexError):
            return
        size = None
        try:
            if font_size:
                size = float(font_size)
        except (TypeError, ValueError):
            size = None
        runs.append({"x": x, "y": y, "text": text, "size": size})

    try:
        page.extract_text(visitor_text=_visitor)
    except Exception:
        return []
    if page_width is not None:
        for run in runs:
            run["page_width"] = page_width
    return runs


def _pdf_apply_layout(
    page,
    page_text: str,
    *,
    deadline: float | None,
) -> tuple[str, dict | None, str, list[str]]:
    """§3：几何重建只改阅读顺序，不改字词；失败一律保留 extract_text 的结果。"""
    disabled = os.getenv("ENVOY_PDF_LAYOUT", "").strip().lower()
    if disabled in {"off", "0", "false", "no"}:
        return page_text, None, "stream", []
    if _pdf_analyse_runs is None or len(page_text) < _PDF_LAYOUT_MIN_CHARS:
        return page_text, None, "stream", []
    if deadline is not None and time.monotonic() >= deadline:
        return page_text, None, "stream", ["layout_skipped"]
    runs = _pdf_text_runs(page)
    if not runs:
        return page_text, None, "stream", []
    page_width = runs[0].get("page_width") if runs else None
    try:
        result = _pdf_analyse_runs(runs, page_width=page_width)
    except Exception as exc:
        # 版式分析是增强项；失败要留下原因，但不能把可读文本一起丢掉。
        return (
            page_text,
            {
                "columns": 0,
                "lines": 0,
                "lines_reordered": False,
                "table_like_rows": 0,
                "layout_score": 0.0,
                "notes": [f"layout analysis failed: {type(exc).__name__}"],
            },
            "stream",
            [],
        )
    if not isinstance(result, dict):
        return page_text, None, "stream", []
    try:
        columns = int(result.get("columns") or 0)
        lines = int(result.get("lines") or 0)
        table_rows = int(result.get("table_like_rows") or 0)
        score = float(result.get("layout_score") or 0.0)
    except (TypeError, ValueError):
        return page_text, None, "stream", []
    header_footer = 0
    try:
        header_footer = int(result.get("header_footer_lines") or 0)
    except (TypeError, ValueError):
        header_footer = 0
    layout: dict = {
        "columns": columns,
        "lines": lines,
        "lines_reordered": bool(result.get("lines_reordered")),
        "table_like_rows": table_rows,
        "layout_score": round(score, 3),
    }
    notes = result.get("notes")
    if isinstance(notes, list) and notes:
        layout["notes"] = [str(note) for note in notes[:5]]
    if header_footer:
        layout["header_footer_lines"] = header_footer
    flags: list[str] = []
    ordered = str(result.get("ordered_text") or "")
    if columns >= _PDF_LAYOUT_MIN_COLUMNS and score >= _PDF_LAYOUT_MIN_SCORE and ordered.strip():
        cleaned = re.sub(r"\n{3,}", "\n\n", ordered).strip()
        # 只接受字词完全一致的副本：重排不能成为丢字/改字的通道。
        if cleaned and sorted(cleaned.split()) == sorted(page_text.split()):
            flags.append("layout_reordered")
            if header_footer:
                flags.append("header_footer_like")
            return cleaned, layout, "columns", flags
    if header_footer:
        flags.append("header_footer_like")
    return page_text, layout, "stream", flags


def _pdf_page_evidence(
    *,
    total_page_count: int,
    window_start: int,
    window_end: int,
    page_records: dict[int, dict],
    page_spans: list[dict],
    delivered_pages: set[int] | None = None,
) -> dict:
    """契约 §1 的 page_evidence：窗口内逐页状态 + 真实计数。

    正文只存摘要（chars/sha256/citation 偏移），不复制全文；summary 的计数按
    整个窗口算，pages 超 200 页才截断，避免调用方把截断误读成「只读了这些页」。
    """
    delivered = delivered_pages or set()
    span_by_page: dict[int, dict] = {}
    for span in page_spans:
        if not isinstance(span, dict):
            continue
        try:
            number = int(span.get("page_number") or 0)
        except (TypeError, ValueError):
            continue
        if number > 0:
            span_by_page[number] = span
    window_pages = list(range(window_start, window_end + 1)) if window_end >= window_start else []
    counts = {status: 0 for status in _PDF_PAGE_STATUSES}
    pages: list[dict] = []
    ocr_pages: list[int] = []
    ocr_failed_pages: list[int] = []
    scanned_pages: list[int] = []
    complex_pages: list[int] = []
    parse_error_pages: list[int] = []
    not_processed_pages: list[int] = []
    for number in window_pages:
        record = page_records.get(number) or {}
        status = str(record.get("status") or "unprocessed")
        if status not in counts:
            status = "unprocessed"
        counts[status] += 1
        if status == "ocr":
            ocr_pages.append(number)
        if status == "ocr_failed":
            ocr_failed_pages.append(number)
        if status in {"ocr", "ocr_failed", "ocr_candidate"}:
            scanned_pages.append(number)
        if status == "parse_error":
            parse_error_pages.append(number)
        if status == "unprocessed":
            not_processed_pages.append(number)
        text = str(record.get("text") or "")
        layout = record.get("layout")
        layout_entry = None
        if isinstance(layout, dict):
            try:
                columns = int(layout.get("columns") or 0)
                if columns >= _PDF_LAYOUT_MIN_COLUMNS:
                    complex_pages.append(number)
                layout_entry = {
                    "columns": columns,
                    "lines": int(layout.get("lines") or 0),
                    "lines_reordered": bool(layout.get("lines_reordered")),
                    "table_like_rows": int(layout.get("table_like_rows") or 0),
                    "layout_score": round(float(layout.get("layout_score") or 0.0), 3),
                }
            except (TypeError, ValueError):
                layout_entry = None
            if layout_entry is not None:
                if isinstance(layout.get("notes"), list) and layout["notes"]:
                    layout_entry["notes"] = [str(note) for note in layout["notes"][:5]]
                if layout.get("header_footer_lines"):
                    try:
                        layout_entry["header_footer_lines"] = int(layout["header_footer_lines"])
                    except (TypeError, ValueError):
                        pass
        span = span_by_page.get(number)
        citation = {
            # 偏移是 full_text 里的绝对位置，必须与 page_spans 一致，调用方才能直接切片。
            "text_offset_start": int(span.get("start") or 0) if isinstance(span, dict) else 0,
            "text_offset_end": int(span.get("end") or 0) if isinstance(span, dict) else 0,
            "block_ids": (
                [_pdf_page_block_id(number)]
                if number in delivered and isinstance(span, dict)
                else []
            ),
            "page_number": number,
        }
        ocr_entry = record.get("ocr")
        pages.append({
            "page_number": number,
            "status": status,
            "extraction_mode": str(record.get("extraction_mode") or "none"),
            "chars": len(text),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "reading_order": str(record.get("reading_order") or ("columns" if record.get("extraction_mode") == "layout" else "stream")),
            "layout": layout_entry,
            "ocr": dict(ocr_entry) if isinstance(ocr_entry, dict) else None,
            "citation": citation,
            "flags": [str(flag) for flag in (record.get("flags") or [])],
        })
    truncated = len(pages) > _PDF_PAGE_EVIDENCE_LIMIT
    if truncated:
        pages = pages[:_PDF_PAGE_EVIDENCE_LIMIT]
    return {
        "schema": _PDF_PAGE_EVIDENCE_SCHEMA,
        "page_count": total_page_count,
        "window": {"page_start": window_start, "page_end": window_end},
        "indexed_page_count": len(window_pages),
        "pages": pages,
        "pages_truncated": truncated,
        "summary": {
            "counts": counts,
            "ocr_pages": ocr_pages,
            "ocr_failed_pages": ocr_failed_pages,
            "scanned_pages": scanned_pages,
            "complex_pages": complex_pages,
            "parse_error_pages": parse_error_pages,
            "not_processed_pages": not_processed_pages,
        },
    }


def _pdf_missing_ocr_message(
    *,
    ocr_failed_pages: list[int],
    failure_kind: str | None,
    failure_reason: str | None,
    pending_pages: list[int],
) -> str:
    base = "This PDF has no extractable text layer"
    # 带上页码：全部扫描件都失败时，用户至少要能从报错里看出是哪几页，
    # 否则只能猜「哪些页没有文字层」。
    failed_refs = ", ".join(str(number) for number in ocr_failed_pages[:10])
    if ocr_failed_pages and failure_kind == "render":
        return (
            base
            + f" (scanned pages {failed_refs})"
            + "; scanned-page OCR needs a PDF rendering backend, which is not installed. "
            + "Install it with: "
            + PDF_RENDER_INSTALL_HINT
        )
    if ocr_failed_pages and failure_kind == "backend":
        return (
            base
            + f" (scanned pages {failed_refs})"
            + f"; scanned-page OCR could not run: {failure_reason or 'no OCR backend is installed'}"
        )
    if ocr_failed_pages:
        return (
            base
            + f" (scanned pages {failed_refs})"
            + "; scanned-page OCR was attempted and failed: "
            + (failure_reason or "OCR produced no text")
        )
    if pending_pages:
        return (
            base
            + "; scanned pages were found but the OCR page budget left no room to OCR them "
            + f"({len(pending_pages)} pages, raise ENVOY_PDF_OCR_MAX_PAGES to include them)"
        )
    return base + "; OCR capability is required for scanned pages"


def _parse_pdf_source(
    request: ReadRequest,
    source: dict,
    *,
    deadline: float | None = None,
) -> ReadResponse:
    data = _pdf_source_bytes(source)
    source_digest = str(source.get("sha256") or hashlib.sha256(data).hexdigest())
    try:
        pdf = PdfReader(BytesIO(data), strict=False)
    except Exception as exc:
        raise PublicPageError(f"Could not parse PDF: {type(exc).__name__}", ErrorCode.INVALID_REQUEST) from exc
    if getattr(pdf, "is_encrypted", False):
        raise PublicPageError("Encrypted PDFs are not supported by the standalone Skill", ErrorCode.AUTH_REQUIRED)
    total_page_count = len(pdf.pages)
    window_start, window_end = _pdf_page_window(
        total_page_count,
        getattr(request.scope, "page_start", None),
        getattr(request.scope, "page_end", None),
    )
    window_gaps = [
        gap
        for gap in (
            (1, window_start - 1) if window_start > 1 else None,
            (window_end + 1, total_page_count) if window_end < total_page_count else None,
        )
        if gap is not None
    ]

    title = ""
    if pdf.metadata:
        title = str(pdf.metadata.title or "").strip()
    title = title or Path(urlparse(source["url"]).path).name or "PDF document"
    title_block = MaterialBlock(
        id="blk-title",
        kind=MaterialKind.HEADING,
        content=TextContent(type="text", text=title),
        origin=MaterialOrigin.SOURCE_TEXT,
        locator=WebLocator(
            type="web",
            source_url=source["url"],
            block_id="blk-title",
            quote=title[:MAX_LOCATOR_QUOTE_CHARS],
        ),
        order=0,
    )

    page_store = _pdf_page_store(source_digest)
    stored_pages = page_store.committed() if page_store is not None else {}
    page_texts: list[str] = []
    page_spans: list[dict] = []
    page_statuses: dict[int, str] = {}
    scanned_pages: list[int] = []
    blank_pages: list[int] = []
    parse_error_pages: list[int] = []
    # Long documents report the skipped window as a range plus a bounded page
    # list: a 10k-page PDF must not put 10k integers into the coverage payload.
    page_list_limit = 200
    gap_pages: list[int] = []
    for gap_first, gap_last in window_gaps:
        room = page_list_limit - len(gap_pages)
        if room <= 0:
            break
        gap_pages.extend(range(gap_first, min(gap_last, gap_first + room - 1) + 1))
    unprocessed_pages: list[int] = list(gap_pages)
    work_budget_exhausted = False
    cursor = 0
    ocr_pages: list[int] = []
    ocr_failed_pages: list[int] = []
    ocr_failure_kind: str | None = None
    ocr_failure_reason: str | None = None
    page_records: dict[int, dict] = {}
    ocr_cache = _pdf_ocr_cache_read(page_store) if page_store is not None else {}
    ocr_state: dict = {}
    ocr_cap = _pdf_ocr_page_cap(max(0, window_end - window_start + 1))
    ocr_attempts = 0
    for page_number in range(window_start, window_end + 1):
        if deadline is not None and time.monotonic() >= deadline:
            work_budget_exhausted = True
            unprocessed_pages = (
                gap_pages + list(range(page_number, window_end + 1))
            )[:page_list_limit]
            break
        record = stored_pages.get(page_number)
        reusing = (
            record is not None
            and str(record.get("status")) in _PDF_STORED_STATUSES
            # layout 明细同样没有落进页记录；重排页重新分析一次（只提文本、
            # 不渲染），否则复用后 page_evidence.layout 会变成 null。
            and str(record.get("extraction_mode") or "") != "layout"
        )
        layout_info: dict | None = None
        ocr_info: dict | None = None
        flags: list[str] = []
        reading_order = "stream"
        if reusing:
            status = str(record.get("status"))
            page_text = str(record.get("text") or "")
            extraction_mode = str(record.get("extraction_mode") or "text")
        else:
            page = pdf.pages[page_number - 1]
            raw = ""
            try:
                raw = str(page.extract_text() or "")
                cleaned = re.sub(r"\n{3,}", "\n\n", raw).strip()
            except Exception:
                status, page_text, extraction_mode = "parse_error", "", "error"
            else:
                page_text = cleaned
                if page_text:
                    status, extraction_mode = "text", "text"
                    page_text, layout_info, reading_order, flags = _pdf_apply_layout(
                        page,
                        page_text,
                        deadline=deadline,
                    )
                    # 只有真正按栏重排过才算 layout 模式：否则证据里的
                    # extraction_mode 会和 reading_order/flags 自相矛盾。
                    if reading_order == "columns":
                        extraction_mode = "layout"
                elif raw.strip():
                    # The page has content but its extracted text is whitespace
                    # only: it is genuinely blank to a text reader, not a scan.
                    status, extraction_mode = "blank", "text"
                else:
                    status, extraction_mode = "ocr_candidate", "none"
        if status == "ocr_candidate":
            # 扫描页在这里就地 OCR，而不是 continue：识别出的正文必须按页码
            # 顺序进入 full_text，否则后续 expand 的偏移会乱。
            if ocr_cap <= 0 or ocr_attempts >= ocr_cap:
                scanned_pages.append(page_number)
                page_statuses[page_number] = status
                page_records[page_number] = {
                    "status": status,
                    "extraction_mode": extraction_mode,
                    "text": "",
                    "reading_order": "stream",
                    "layout": None,
                    "ocr": None,
                    "flags": ["ocr_page_cap"],
                }
                continue
            ocr_attempts += 1
            outcome = _pdf_ocr_page(
                data,
                page_number,
                request=request,
                source_digest=source_digest,
                page_store=page_store,
                ocr_cache=ocr_cache,
                ocr_state=ocr_state,
                deadline=deadline,
            )
            if outcome["status"] == "unprocessed":
                work_budget_exhausted = True
                unprocessed_pages = (
                    gap_pages + list(range(page_number, window_end + 1))
                )[:page_list_limit]
                page_statuses[page_number] = "unprocessed"
                page_records[page_number] = {
                    "status": "unprocessed",
                    "extraction_mode": "none",
                    "text": "",
                    "reading_order": "stream",
                    "layout": None,
                    "ocr": None,
                    "flags": ["ocr_budget_exhausted"],
                }
                break
            status = str(outcome["status"])
            page_text = str(outcome["text"])
            extraction_mode = str(outcome["extraction_mode"])
            ocr_info = outcome["ocr"]
            flags = list(outcome["flags"])
            if status == "ocr":
                ocr_pages.append(page_number)
            else:
                ocr_failed_pages.append(page_number)
                if ocr_failure_reason is None and outcome.get("reason"):
                    ocr_failure_reason = str(outcome["reason"])
                    ocr_failure_kind = _pdf_ocr_failure_kind(ocr_failure_reason)
        page_statuses[page_number] = status
        page_records[page_number] = {
            "status": status,
            "extraction_mode": extraction_mode,
            "text": page_text,
            "reading_order": reading_order,
            "layout": layout_info,
            "ocr": ocr_info,
            "flags": flags,
        }
        if page_store is not None and not reusing:
            try:
                page_store.commit_page(
                    page_number,
                    status=status,
                    text=page_text,
                    extraction_mode=extraction_mode,
                    page_count=total_page_count,
                )
            except (OSError, ValueError):
                pass
        if status in {"ocr", "ocr_failed", "ocr_candidate"} and page_number not in scanned_pages:
            scanned_pages.append(page_number)
        if status == "blank":
            blank_pages.append(page_number)
            continue
        if status == "parse_error":
            parse_error_pages.append(page_number)
            continue
        if status == "ocr_failed":
            # 没识别出正文的页不能进 page_spans，否则 full_text 会出现空页偏移。
            continue
        if page_texts:
            cursor += 2
        start = cursor
        cursor += len(page_text)
        page_texts.append(page_text)
        page_spans.append({"page_number": page_number, "start": start, "end": cursor})
        if deadline is not None and time.monotonic() >= deadline:
            # This page is finished and committed; stop before starting the next.
            work_budget_exhausted = True
            unprocessed_pages = (
                gap_pages + list(range(page_number + 1, window_end + 1))
            )[:page_list_limit]
            break

    full_text = "\n\n".join(page_texts)
    material_id = _material_id(
        source["url"], source_digest, request.session_id, request.request_id
    )
    page_coverage = {
        "page_count": total_page_count,
        "text_pages": len(page_spans),
        "scan_candidate_pages": scanned_pages,
        "blank_pages": blank_pages,
        "parse_error_pages": parse_error_pages,
        "not_processed_pages": unprocessed_pages,
        "not_processed_count": sum(
            last - first + 1 for first, last in window_gaps
        ) + (len(unprocessed_pages) - len(gap_pages) if work_budget_exhausted else 0),
        "not_processed_ranges": [[first, last] for first, last in window_gaps],
        "page_window": {
            "page_start": window_start,
            "page_end": window_end,
            "limit": MAX_PDF_PAGES,
        },
    }
    real_unresolved: list[str] = []
    if window_gaps:
        real_unresolved.append(
            f"PDF has {total_page_count} pages; this read covered pages "
            f"{window_start}-{window_end} (limit {MAX_PDF_PAGES} per read). Pages not covered: "
            + ", ".join(
                str(first) if first == last else f"{first}-{last}"
                for first, last in window_gaps[:8]
            )
            + ". Send page_start/page_end to read another window"
        )
    ocr_pending_pages = [
        page_number
        for page_number in scanned_pages
        if page_statuses.get(page_number) == "ocr_candidate"
    ]
    if ocr_pending_pages:
        real_unresolved.append(
            "PDF pages without an extractable text layer were not OCRed "
            f"(OCR page cap {ocr_cap}, set ENVOY_PDF_OCR_MAX_PAGES to raise it): "
            + ", ".join(str(page_number) for page_number in ocr_pending_pages[:64])
        )
    if ocr_failed_pages:
        real_unresolved.append(
            "PDF scanned pages could not be OCRed and have no text: "
            + ", ".join(str(page_number) for page_number in ocr_failed_pages[:64])
            + f" ({ocr_failure_reason or 'OCR produced no text'})"
        )
    if parse_error_pages:
        real_unresolved.append(
            "PDF pages could not be parsed: "
            + ", ".join(str(page_number) for page_number in parse_error_pages[:64])
        )
    if work_budget_exhausted:
        real_unresolved.append(
            "max_work_seconds was exhausted before every page was processed; "
            "pages "
            + ", ".join(str(page_number) for page_number in unprocessed_pages[:64])
            + " were not processed"
        )
    if not full_text:
        if work_budget_exhausted or unprocessed_pages:
            if page_store is not None:
                try:
                    page_store.mark_not_processed(
                        unprocessed_pages,
                        page_count=total_page_count,
                        material_id=material_id,
                    )
                except OSError:
                    pass
            return ReadResponse(
                request_id=request.request_id,
                session_id=request.session_id,
                material_id=material_id,
                source_revision=source_digest,
                execution_state=ExecutionState.COMPLETED,
                result=ReadResult.PARTIAL,
                blocks=[title_block],
                coverage=Coverage(
                    modalities={
                        "text": CoverageItem(
                            discovered=total_page_count,
                            extracted=0,
                            returned=0,
                            extraction="partial",
                            unresolved=real_unresolved,
                            details={
                                **page_coverage,
                                "page_evidence": _pdf_page_evidence(
                                    total_page_count=total_page_count,
                                    window_start=window_start,
                                    window_end=window_end,
                                    page_records=page_records,
                                    page_spans=page_spans,
                                ),
                                "returned_chars": 0,
                                "total_chars": 0,
                                "continuation_available": False,
                                "next_offset": None,
                                "input_kind": str(source.get("input_kind") or "remote_pdf"),
                            },
                        )
                    },
                    unresolved=list(dict.fromkeys(real_unresolved)),
                ),
            )
        raise PublicPageError(
            _pdf_missing_ocr_message(
                ocr_failed_pages=ocr_failed_pages,
                failure_kind=ocr_failure_kind,
                failure_reason=ocr_failure_reason,
                pending_pages=ocr_pending_pages,
            ),
            ErrorCode.MISSING_CAPABILITY,
        )

    available_chars = max(
        0,
        _response_char_budget(request) - len(title_block.model_dump_json()),
    )
    initial_token_limit = request.budget.max_response_tokens
    if request.budget.max_total_response_tokens is not None:
        initial_token_limit = (
            min(initial_token_limit, request.budget.max_total_response_tokens)
            if initial_token_limit is not None
            else request.budget.max_total_response_tokens
        )
    returned_tokens = _estimated_tokens(title)
    token_remaining = (
        max(0, initial_token_limit - returned_tokens)
        if initial_token_limit is not None
        else None
    )
    blocks = [title_block]
    returned_chars = 0
    returned_end = 0
    response_budget_exhausted = False
    for span in page_spans:
        page_number = span["page_number"]
        page_text = full_text[span["start"]:span["end"]]
        overhead = 240
        remaining = available_chars - returned_chars - overhead
        if remaining <= 0:
            response_budget_exhausted = True
            break
        page_body, page_end = _take_text_budgeted(page_text, 0, remaining, token_remaining)
        if page_body:
            blocks.append(MaterialBlock(
                id=f"blk-pdf-page-{page_number:04d}",
                kind=MaterialKind.PARAGRAPH,
                content=TextContent(type="text", text=page_body),
                origin=MaterialOrigin.SOURCE_TEXT,
                locator=PdfLocator(type="pdf_page", page_number=page_number),
                order=page_number,
            ))
            returned_chars += len(page_body)
            page_tokens = _estimated_tokens(page_body)
            returned_tokens += page_tokens
            if token_remaining is not None:
                token_remaining = max(0, token_remaining - page_tokens)
            returned_end = span["start"] + page_end
        if page_end < len(page_text):
            response_budget_exhausted = True
            break
    if returned_end < len(full_text):
        response_budget_exhausted = True

    delivered_pages = {
        int(block.locator.page_number)
        for block in blocks
        if isinstance(block.locator, PdfLocator) and block.locator.page_number
    }
    page_evidence = _pdf_page_evidence(
        total_page_count=total_page_count,
        window_start=window_start,
        window_end=window_end,
        page_records=page_records,
        page_spans=page_spans,
        delivered_pages=delivered_pages,
    )

    retention_disabled = request.retention.derived_ttl_seconds <= 0
    can_continue = response_budget_exhausted and not retention_disabled
    # Only the initial response reports the delivery gap; the material records
    # what is missing from the source itself, so `expand` can converge once the
    # delivered text reaches the end instead of repeating a fixed gap.
    source_unresolved = list(real_unresolved)
    unresolved = list(real_unresolved)
    if response_budget_exhausted:
        unresolved.append("PDF text was limited by the response budget")
    if ocr_pending_pages:
        unresolved.append(
            "Some pages contain no text layer and were not OCRed (page cap or budget)"
        )
    if ocr_failed_pages:
        unresolved.append(
            "Some scanned pages could not be OCRed and have no text"
        )
    should_store_material = bool(
        can_continue or (not retention_disabled and len(full_text) <= MAX_SEARCH_CACHE_CHARS)
    )
    continuation_storage_failed = False
    if should_store_material:
        try:
            _store_material(material_id, {
                "source_kind": "pdf",
                "source_url": source["url"],
                "source_revision": source_digest,
                "session_id": request.session_id,
                "text": full_text,
                "title_text": title,
                "page_spans": page_spans,
                "page_count": total_page_count,
                "page_coverage": page_coverage,
                "page_evidence": page_evidence,
                "delivery_gap": response_budget_exhausted,
                "source_coverage_unresolved": source_unresolved,
                "budget_state": {
                    "max_total_response_chars": request.budget.max_total_response_chars,
                    "max_total_response_tokens": request.budget.max_total_response_tokens,
                    "max_expansion_rounds": request.budget.max_expansion_rounds,
                    "returned_chars": returned_chars,
                    "returned_tokens": returned_tokens,
                    "expansion_rounds": 0,
                    "returned_ranges": [[0, returned_end]] if returned_end else [],
                },
                "expires_at": time.time() + min(
                    request.retention.derived_ttl_seconds,
                    MATERIAL_TTL_SECONDS,
                ),
            })
        except OSError:
            can_continue = False
            continuation_storage_failed = True

    if page_store is not None:
        try:
            page_store.mark_not_processed(
                unprocessed_pages,
                page_count=total_page_count,
                material_id=material_id if should_store_material and not continuation_storage_failed else None,
                reason=(
                    "work budget exhausted"
                    if work_budget_exhausted
                    else "pages outside the requested window"
                ),
            )
        except OSError:
            pass

    if retention_disabled and response_budget_exhausted:
        unresolved.append("Continuation is unavailable because local retention is disabled")
    if continuation_storage_failed:
        unresolved.append("Continuation cache could not be written")
    has_unread_pages = bool(
        ocr_pending_pages
        or ocr_failed_pages
        or parse_error_pages
        or unprocessed_pages
        or window_gaps
    )
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=source_digest,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL if response_budget_exhausted or has_unread_pages else ReadResult.READY,
        blocks=blocks,
        coverage=Coverage(modalities={
            "text": CoverageItem(
                discovered=total_page_count,
                extracted=len(page_spans),
                returned=len(blocks) - 1,
                extraction="partial" if response_budget_exhausted or has_unread_pages else "complete",
                unresolved=list(dict.fromkeys(unresolved)),
                details={
                    **page_coverage,
                    "returned_chars": returned_chars,
                    "total_chars": len(full_text),
                    "continuation_available": can_continue,
                    "page_evidence": page_evidence,
                    "next_offset": returned_end if can_continue else None,
                    "input_kind": str(source.get("input_kind") or "remote_pdf"),
                    **_token_budget_details(request, returned_tokens, full_text[returned_end:]),
                },
            )
        }, unresolved=list(dict.fromkeys(source_unresolved))),
    )


def _read_pdf_source(request: ReadRequest, source_url: str, dns_cache: dict[str, str]) -> ReadResponse:
    try:
        deadline = _pdf_deadline(request)
    except MediaBudgetExceeded as exc:
        return _blocked(request, ErrorCode.BUDGET_EXCEEDED, str(exc))
    max_bytes = _pdf_download_budget(request)
    if max_bytes <= 0:
        reused = _reuse_pdf_material(request, source_url)
        if reused is not None:
            return reused
        return _blocked(
            request,
            ErrorCode.BUDGET_EXCEEDED,
            "max_download_bytes is 0, so the PDF was not downloaded",
            details={
                "input_kind": "remote_pdf",
                "max_download_bytes": 0,
                "downloaded_bytes": 0,
                "reason": "download_budget_zero",
            },
        )
    source = _fetch_pdf_source(source_url, max_bytes, dns_cache, deadline=deadline)
    try:
        return _parse_pdf_source(request, source, deadline=deadline)
    finally:
        temp_path = source.get("path")
        if temp_path:
            try:
                Path(str(temp_path)).unlink()
            except OSError:
                pass


def _reuse_pdf_material(request: ReadRequest, source_url: str) -> ReadResponse | None:
    """Serve an already retained PDF when the caller forbids a download."""

    try:
        root = _material_root()
    except OSError:
        return None
    best: tuple[float, Path, dict] | None = None
    try:
        entries = list(root.glob("*.json"))
    except OSError:
        return None
    for entry in entries:
        try:
            stored = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(stored, dict) or stored.get("source_kind") != "pdf":
            continue
        if stored.get("source_url") != _redact_url(source_url):
            continue
        if request.session_id and stored.get("session_id") != request.session_id:
            continue
        expires_at = float(stored.get("expires_at") or 0)
        if expires_at <= time.time():
            continue
        if best is None or expires_at > best[0]:
            best = (expires_at, entry, stored)
    if best is None:
        return None
    _, entry, stored = best
    material_id = entry.stem
    page_spans = stored.get("page_spans") if isinstance(stored.get("page_spans"), list) else []
    text = str(stored.get("text") or "")
    stored_pages = stored.get("page_coverage") if isinstance(stored.get("page_coverage"), dict) else {}
    blocks: list[MaterialBlock] = []
    returned_chars = 0
    available = _response_char_budget(request)
    for span in page_spans:
        if not isinstance(span, dict):
            continue
        page_number = int(span.get("page_number") or 0)
        page_text = text[int(span.get("start") or 0):int(span.get("end") or 0)]
        if returned_chars + len(page_text) > available:
            break
        blocks.append(MaterialBlock(
            id=f"blk-pdf-page-{page_number:04d}",
            kind=MaterialKind.PARAGRAPH,
            content=TextContent(type="text", text=page_text),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=PdfLocator(type="pdf_page", page_number=page_number),
            order=page_number,
        ))
        returned_chars += len(page_text)
    next_offset = None
    if len(blocks) < len(page_spans):
        pending = page_spans[len(blocks)]
        if isinstance(pending, dict):
            next_offset = int(pending.get("start") or 0)
    unresolved = [str(item) for item in (stored.get("source_coverage_unresolved") or [])]
    details = {
        **stored_pages,
        "returned_chars": returned_chars,
        "total_chars": len(text),
        "continuation_available": next_offset is not None,
        "next_offset": next_offset,
        "input_kind": "retained_material",
        "downloaded_bytes": 0,
        "max_download_bytes": 0,
    }
    # 复用材料时把原始逐页证据一并带回：缓存里 block id 与 page_spans 仍然成立，
    # 重算反而会丢掉当时才知道的 OCR 置信度和失败原因。
    evidence = stored.get("page_evidence")
    if isinstance(evidence, dict):
        details["page_evidence"] = evidence
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=str(stored.get("source_revision") or ""),
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL if unresolved else ReadResult.READY,
        blocks=blocks,
        coverage=Coverage(modalities={
            "text": CoverageItem(
                discovered=int(stored.get("page_count") or len(page_spans)),
                extracted=len(page_spans),
                returned=len(blocks),
                extraction="partial" if unresolved else "complete",
                unresolved=unresolved,
                details=details,
            )
        }, unresolved=unresolved),
    )


FEED_SEPARATOR = "\n\n"


def _render_feed_text(url: str, text: str) -> str | None:
    """Turn an RSS/Atom document into readable lines instead of raw markup."""
    head = text.lstrip()[:400].lower()
    if not text.lstrip().startswith("<"):
        return None
    if "<rss" not in head and "<feed" not in head and "<rdf:rdf" not in head:
        return None
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None

    def _local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower()

    def _text_of(node) -> str:
        for child in node:
            if _local(child.tag) in {"title", "name"}:
                return (child.text or "").strip()
        return ""

    def _plain(value: str) -> str:
        cleaned = re.sub(r"<[^>]+>", " ", value or "")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:400]

    feed_title = _text_of(root) or urlparse(url).hostname or "Feed"
    entries = [child for child in root.iter() if _local(child.tag) in {"item", "entry"}]
    lines = [f"Feed: {feed_title}", f"Source: {url}"]
    for entry in entries[:60]:
        fields: dict[str, str] = {}
        for child in entry:
            fields.setdefault(_local(child.tag), (child.text if child.text else "").strip())
            if _local(child.tag) == "link":
                href = child.get("href") or ""
                if href and "link" not in fields:
                    fields["link"] = href
        title = fields.get("title") or fields.get("name") or "(untitled)"
        link = fields.get("link") or ""
        summary = _plain(fields.get("description") or fields.get("summary") or fields.get("content") or "")
        stamp = fields.get("pubdate") or fields.get("updated") or fields.get("published") or ""
        line = f"- {title}"
        if stamp:
            line += f" ({stamp})"
        if link:
            line += f"\n  {link}"
        if summary:
            line += f"\n  {summary}"
        lines.append(line)
    if len(lines) <= 2:
        return None
    return FEED_SEPARATOR.join([lines[0], "\n".join(lines[1:])])


def _json_payload_has_content(text: str) -> bool:
    """True when a JSON document carries prose, not just an API status stub.

    Platform share endpoints often answer with ``{"result":2,"error_msg":null}``
    plus an id. That is a machine envelope, not content, so it must not be
    delivered as a complete read.
    """

    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return len(text.strip()) >= 200

    def _strings(value, depth: int = 0):
        if depth > 4:
            return
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from _strings(item, depth + 1)
        elif isinstance(value, (list, tuple)):
            for item in value[:50]:
                yield from _strings(item, depth + 1)

    return any(len(item.strip()) >= 40 for item in _strings(payload))


_RTF_SKIP_DESTINATIONS = {
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "pict",
    "object",
    "header",
    "footer",
    "headerl",
    "headerr",
    "footerl",
    "footerr",
    "listtable",
    "listoverridetable",
    "rsidtbl",
    "generator",
    "xmlnstbl",
    "themedata",
    "colorschememapping",
    "latentstyles",
    "datastore",
    "filetbl",
    "revtbl",
}


def _rtf_to_text(data: bytes) -> str:
    """Plain text of an RTF file, with no dependency beyond the standard library."""

    raw = data.decode("latin-1", errors="replace")
    output: list[str] = []
    depth = 0
    skip_at: list[int] = []
    index = 0
    length = len(raw)
    while index < length:
        char = raw[index]
        if char == "{":
            depth += 1
            match = re.match(r"\{\\([a-zA-Z]+)", raw[index:])
            if match and match.group(1).lower() in _RTF_SKIP_DESTINATIONS:
                skip_at.append(depth)
            index += 1
            continue
        if char == "}":
            if skip_at and skip_at[-1] == depth:
                skip_at.pop()
            depth = max(0, depth - 1)
            index += 1
            continue
        if char == "\\":
            match = re.match(r"\\'([0-9a-fA-F]{2})", raw[index:])
            if match:
                if not skip_at:
                    output.append(
                        bytes([int(match.group(1), 16)]).decode("cp1252", errors="replace")
                    )
                index += len(match.group(0))
                continue
            match = re.match(r"\\u(-?\d+)\s?", raw[index:])
            if match:
                if not skip_at:
                    code = int(match.group(1))
                    output.append(chr(code + 65536 if code < 0 else code))
                index += len(match.group(0))
                # A \u run is followed by a fallback character for old readers.
                if index < length and raw[index] not in "\\{}":
                    index += 1
                continue
            match = re.match(r"\\([a-zA-Z]+)(-?\d+)?\s?", raw[index:])
            if match:
                if not skip_at:
                    word = match.group(1).lower()
                    if word in {"par", "line", "row", "sect", "page"}:
                        output.append("\n")
                    elif word in {"tab", "cell"}:
                        output.append("\t")
                    elif word in {"emdash", "endash"}:
                        output.append("\u2014" if word == "emdash" else "\u2013")
                    elif word in {"lquote", "rquote", "ldblquote", "rdblquote"}:
                        output.append(
                            {
                                "lquote": "\u2018",
                                "rquote": "\u2019",
                                "ldblquote": "\u201c",
                                "rdblquote": "\u201d",
                            }[word]
                        )
                index += len(match.group(0))
                continue
            if raw[index:index + 2] in {"\\{", "\\}", "\\\\"}:
                if not skip_at:
                    output.append(raw[index + 1])
                index += 2
                continue
            index += 1
            continue
        if char in "{}":
            index += 1
            continue
        if not skip_at:
            output.append(char)
        index += 1
    text = "".join(output)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _office_unescape(value: str) -> str:
    return html.unescape(value)


def _office_run_text(blob: str, tag: str) -> str:
    """Collect the text runs of one XML element name, keeping line breaks."""

    parts: list[str] = []
    for match in re.finditer(
        rf"<{tag}\b[^>]*>(.*?)</{tag}>", blob, re.DOTALL | re.IGNORECASE
    ):
        inner = match.group(1)
        inner = re.sub(r"<[^>]+>", "", inner)
        parts.append(_office_unescape(inner))
    return re.sub(r"[ \t]+", " ", "".join(parts)).strip()


def _office_document_text(data: bytes, name: str, mime_type: str) -> tuple[str, str]:
    """Text of a ZIP container document, from the standard library only.

    Returns ``(kind, text)`` where kind is one of ``docx``, ``pptx``, ``epub``,
    ``odt``, ``xlsx`` or ``ods``. Unknown or oversized containers raise
    ``PublicPageError`` so the read reports a clear reason instead of dumping
    binary bytes.
    """

    suffix = Path(name).suffix.lower()
    by_type = {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.template": "docx",
        "application/vnd.ms-word.document.macroenabled.12": "docx",
        "application/vnd.ms-word.template.macroenabled.12": "docx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.slideshow": "pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.template": "pptx",
        "application/vnd.ms-powerpoint.presentation.macroenabled.12": "pptx",
        "application/vnd.ms-powerpoint.template.macroenabled.12": "pptx",
        "application/vnd.ms-powerpoint.slideshow.macroenabled.12": "pptx",
        "application/epub+zip": "epub",
        "application/vnd.oasis.opendocument.text": "odt",
        "application/vnd.oasis.opendocument.spreadsheet": "ods",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template": "xlsx",
        "application/vnd.ms-excel.sheet.macroenabled.12": "xlsx",
        "application/vnd.ms-excel.template.macroenabled.12": "xlsx",
    }
    by_suffix = {
        ".docx": "docx",
        ".docm": "docx",
        ".dotx": "docx",
        ".dotm": "docx",
        ".pptx": "pptx",
        ".pptm": "pptx",
        ".potx": "pptx",
        ".potm": "pptx",
        ".ppsx": "pptx",
        ".ppsm": "pptx",
        ".epub": "epub",
        ".odt": "odt",
        ".xlsx": "xlsx",
        ".xlsm": "xlsx",
        ".xltx": "xlsx",
        ".xltm": "xlsx",
        ".ods": "ods",
    }
    kind = by_type.get(mime_type) or by_suffix.get(suffix)
    if kind is None:
        raise PublicPageError(
            "This ZIP container is not a document Envoy can read",
            ErrorCode.UNSUPPORTED_SOURCE,
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise PublicPageError(
            f"The document ZIP is unreadable ({type(exc).__name__})",
            ErrorCode.UNSUPPORTED_SOURCE,
        ) from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > _MAX_OFFICE_ENTRIES:
            raise PublicPageError("The document has too many parts to read")
        if sum(info.file_size for info in infos) > _MAX_OFFICE_UNCOMPRESSED:
            raise PublicPageError("The document exceeds Envoy's unpacked size limit")
        names = {info.filename for info in infos}

        def read(name_in_zip: str, limit: int = MAX_TEXT_SOURCE_BYTES) -> str:
            with archive.open(name_in_zip) as handle:
                raw = handle.read(limit)
            return raw.decode("utf-8", errors="replace")

        def paragraphs(xml: str, tag: str, run_tag: str) -> str:
            lines: list[str] = []
            for match in re.finditer(
                rf"<{tag}\b[^>]*>(.*?)</{tag}>", xml, re.DOTALL | re.IGNORECASE
            ):
                text = _office_run_text(match.group(1), run_tag)
                if text.strip():
                    lines.append(text.strip())
            return "\n\n".join(lines)

        if kind == "xlsx":
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                for match in re.finditer(
                    r"<si\b[^>]*>(.*?)</si>",
                    read("xl/sharedStrings.xml"),
                    re.DOTALL | re.IGNORECASE,
                ):
                    shared.append(_office_run_text(match.group(1), "t"))
            rels: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                for match in re.finditer(
                    r"<Relationship\b[^>]*>", read("xl/_rels/workbook.xml.rels")
                ):
                    attrs = match.group(0)
                    rid = re.search(r'\bId="([^"]+)"', attrs)
                    target = re.search(r'\bTarget="([^"]+)"', attrs)
                    if not rid or not target:
                        continue
                    part = target.group(1).lstrip("/")
                    rels[rid.group(1)] = part if part.startswith("xl/") else f"xl/{part}"
            sheets: list[tuple[str, str]] = []
            if "xl/workbook.xml" in names:
                for match in re.finditer(r"<sheet\b[^>]*>", read("xl/workbook.xml")):
                    attrs = match.group(0)
                    label = re.search(r'\bname="([^"]*)"', attrs)
                    rid = re.search(r'\br:id="([^"]+)"', attrs) or re.search(
                        r'\brelationshipId="([^"]+)"', attrs
                    )
                    part = rels.get(rid.group(1)) if rid else None
                    if part and part in names:
                        sheets.append((label.group(1) if label else "", part))
            if not sheets:
                sheets = [
                    (f"Sheet {index}", sheet_name)
                    for index, sheet_name in enumerate(
                        sorted(
                            name_in_zip
                            for name_in_zip in names
                            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name_in_zip)
                        ),
                        start=1,
                    )
                ]
            if not sheets:
                raise PublicPageError("The spreadsheet has no worksheets")
            chunks: list[str] = []
            for label, part in sheets[:200]:
                rows: list[str] = []
                for row_match in re.finditer(
                    r"<row\b[^>]*>(.*?)</row>", read(part), re.DOTALL | re.IGNORECASE
                ):
                    cells: list[str] = []
                    for cell in re.finditer(
                        r"<c\b([^>]*?)(?:/>|>(.*?)</c>)",
                        row_match.group(1),
                        re.DOTALL | re.IGNORECASE,
                    ):
                        cell_attrs = cell.group(1) or ""
                        inner = cell.group(2) or ""
                        cell_type = re.search(r'\bt="([^"]+)"', cell_attrs)
                        value = re.search(r"<v\b[^>]*>(.*?)</v>", inner, re.DOTALL | re.IGNORECASE)
                        text_cell = ""
                        if cell_type and cell_type.group(1) == "s" and value:
                            try:
                                text_cell = shared[int(value.group(1))]
                            except (ValueError, IndexError):
                                text_cell = ""
                        elif cell_type and cell_type.group(1) == "inlineStr":
                            text_cell = _office_run_text(inner, "t")
                        elif value:
                            text_cell = _office_unescape(value.group(1))
                        cells.append(re.sub(r"\s+", " ", text_cell).strip())
                    line = " | ".join(cells).strip()
                    if line.strip(" |"):
                        rows.append(line)
                if rows:
                    chunks.append(f"{label}\n\n" + "\n".join(rows))
            if not chunks:
                raise PublicPageError("The spreadsheet has no readable cells")
            text = "\n\n".join(chunks)
        elif kind == "ods":
            if "content.xml" not in names:
                raise PublicPageError("The OpenDocument sheet has no content part")
            content = read("content.xml")
            chunks = []
            for table in re.finditer(
                r"<table:table\b([^>]*)>(.*?)</table:table>",
                content,
                re.DOTALL | re.IGNORECASE,
            ):
                attrs, body = table.group(1), table.group(2)
                label = re.search(r'table:name="([^"]*)"', attrs)
                rows = []
                for row in re.finditer(
                    r"<table:table-row\b[^>]*>(.*?)</table:table-row>",
                    body,
                    re.DOTALL | re.IGNORECASE,
                ):
                    cells = []
                    for cell in re.finditer(
                        r"<table:table-cell\b([^>]*?)(?:/>|>(.*?)</table:table-cell>)",
                        row.group(1),
                        re.DOTALL | re.IGNORECASE,
                    ):
                        cell_attrs = cell.group(1) or ""
                        cell_body = cell.group(2) or ""
                        paragraphs = re.findall(
                            r"<text:p\b[^>]*>(.*?)</text:p>",
                            cell_body,
                            re.DOTALL | re.IGNORECASE,
                        )
                        value = " ".join(
                            _office_unescape(re.sub(r"<[^>]+>", "", part)).strip()
                            for part in paragraphs
                            if part.strip()
                        )
                        if not value:
                            numeric = re.search(r'office:value="([^"]*)"', cell_attrs)
                            value = numeric.group(1) if numeric else ""
                        repeat = re.search(r'table:number-columns-repeated="(\d+)"', cell_attrs)
                        times = min(int(repeat.group(1)), 50) if repeat else 1
                        cells.extend([re.sub(r"\s+", " ", value).strip()] * times)
                    while cells and not cells[-1]:
                        cells.pop()
                    line = " | ".join(cells).strip()
                    if line.strip(" |"):
                        rows.append(line)
                if rows:
                    chunks.append(f"{label.group(1) if label else 'Sheet'}\n\n" + "\n".join(rows))
            if not chunks:
                raise PublicPageError("The spreadsheet has no readable cells")
            text = "\n\n".join(chunks)
        elif kind == "docx":
            if "word/document.xml" not in names:
                raise PublicPageError("The Word document has no body part")
            text = paragraphs(read("word/document.xml"), "w:p", "w:t")
        elif kind == "pptx":
            slides = sorted(
                (
                    name_in_zip
                    for name_in_zip in names
                    if re.fullmatch(r"ppt/slides/slide\d+\.xml", name_in_zip)
                ),
                key=lambda value: int(re.search(r"(\d+)\.xml$", value).group(1)),
            )
            if not slides:
                raise PublicPageError("The presentation has no slides")
            parts: list[str] = []
            for index, slide in enumerate(slides, start=1):
                body = _office_run_text(read(slide), "a:t")
                if body.strip():
                    parts.append(f"Slide {index}\n\n{body.strip()}")
            text = "\n\n".join(parts)
        elif kind == "odt":
            if "content.xml" not in names:
                raise PublicPageError("The OpenDocument text has no content part")
            lines: list[str] = []
            content = read("content.xml")
            for match in re.finditer(
                r"<text:p\b[^>]*>(.*?)</text:p>", content, re.DOTALL | re.IGNORECASE
            ):
                inner = re.sub(r"<text:s/>", " ", match.group(1))
                inner = re.sub(r"<[^>]+>", "", inner)
                inner = re.sub(r"[ \t]+", " ", _office_unescape(inner)).strip()
                if inner:
                    lines.append(inner)
            text = "\n\n".join(lines)
        else:  # epub
            spine: list[str] = []
            if "META-INF/container.xml" in names:
                container = read("META-INF/container.xml")
                match = re.search(r'full-path="([^"]+)"', container)
                if match and match.group(1) in names:
                    package = read(match.group(1))
                    base = str(PurePosixPath(match.group(1)).parent)
                    ids = dict(
                        re.findall(
                            r'<item\b[^>]*id="([^"]+)"[^>]*href="([^"]+)"', package
                        )
                    )
                    ids.update(
                        {
                            item_id: href
                            for href, item_id in re.findall(
                                r'<item\b[^>]*href="([^"]+)"[^>]*id="([^"]+)"', package
                            )
                        }
                    )
                    for idref in re.findall(r'<itemref\b[^>]*idref="([^"]+)"', package):
                        href = ids.get(idref)
                        if not href:
                            continue
                        candidate = (
                            href if base in {"", "."} else f"{base}/{href}"
                        ).replace("./", "/")
                        if candidate in names:
                            spine.append(candidate)
            if not spine:
                spine = sorted(
                    name_in_zip
                    for name_in_zip in names
                    if name_in_zip.lower().endswith((".xhtml", ".html", ".htm"))
                )
            if not spine:
                raise PublicPageError("The EPUB has no readable chapters")
            chapters: list[str] = []
            for chapter in spine[:200]:
                raw = read(chapter)
                plain = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
                plain = re.sub(r"(?i)</(p|div|h[1-6]|li|br)\s*>", "\n\n", plain)
                plain = re.sub(r"<[^>]+>", " ", plain)
                plain = _office_unescape(plain)
                plain = re.sub(r"[ \t]+", " ", plain)
                plain = re.sub(r"\n{3,}", "\n\n", plain).strip()
                if plain:
                    chapters.append(plain)
            text = "\n\n".join(chapters)
    text = text.strip()
    if not text:
        raise PublicPageError("The document has no extractable text", ErrorCode.EMPTY_CONTENT)
    return kind, text


def _with_source_url(source: dict, url: str) -> dict:
    """Report the link the user gave us, not the endpoint the reader hit.

    A share link is rewritten to an export URL before the fetch; the response
    should still name the material by the address that was handed in.
    """

    if str(source.get("url") or "") == url:
        return source
    return {**source, "url": url}


def _parse_office_source(request: ReadRequest, source: dict) -> ReadResponse:
    """Read a .docx/.pptx/.epub/.odt/.xlsx/.ods link as text."""

    url = str(source.get("url") or "")
    kind, text = _office_document_text(
        source["data"], urlparse(url).path, str(source.get("mime_type") or "")
    )
    response = _parse_text_source(
        request,
        {"url": url, "data": text.encode("utf-8"), "mime_type": "text/plain"},
    )
    coverage = response.coverage.model_copy(deep=True)
    for item in coverage.modalities.values():
        item.details = {**item.details, "reader": f"document:{kind}", "document_format": kind}
    return response.model_copy(update={"coverage": coverage})


def _sniff_plain_text(data: bytes) -> tuple[str, str] | None:
    """Decide whether bytes served as octet-stream are really plain text.

    Some hosts hand over text with `application/octet-stream` (a Drive download
    of a `.txt`, a pasted log, an old export). Refusing all of those loses pages
    that would read fine, so a short body is decoded strictly and only accepted
    when nearly every character is printable. Anything with a NUL byte is binary
    and stays refused.
    """

    if not data or b"\x00" in data or len(data) > _SNIFF_MAX_BYTES:
        return None
    for encoding in _PRINTABLE_TABLES:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if not text.strip():
            return None
        control = sum(
            1
            for char in text
            if ord(char) < 32 and char not in "\n\r\t\f\v"
        )
        if control * 20 > len(text):
            return None
        return data, encoding
    return None


def _text_document_title(url: str) -> str:
    """Name a text block by its file name, or by the host when the link has none.

    A share link such as …/document/d/<id>/edit carries no file name, and calling
    the block "edit" would be noise, so those fall back to the host.
    """

    parsed = urlparse(url)
    name = unquote(Path(parsed.path).name)
    if "." in name:
        return name
    return (parsed.hostname or "").lower() or "Text document"


def _parse_text_source(request: ReadRequest, source: dict) -> ReadResponse:
    data = source["data"]
    source_url = str(source.get("url") or "")
    mime = str(source.get("mime_type") or "").lower()
    is_rtf = mime in RTF_CONTENT_TYPES or urlparse(source_url).path.lower().endswith(
        RTF_SUFFIXES
    )
    if is_rtf:
        text = _rtf_to_text(data)
    else:
        text = data.decode(str(source.get("encoding") or "utf-8"), errors="replace")
        text = re.sub(
            r"\n{3,}", "\n\n", text.replace("\r\n", "\n").replace("\r", "\n")
        ).strip()
    feed_text = _render_feed_text(source["url"], text)
    if feed_text:
        text = feed_text
    if not text:
        raise PublicPageError("The text document is empty", ErrorCode.EMPTY_CONTENT)
    mime_type = str(source.get("mime_type") or "").lower()
    if mime_type.endswith("json") and not _json_payload_has_content(text):
        raise PublicPageError(
            "The endpoint returned a JSON status stub instead of readable content",
            ErrorCode.EMPTY_CONTENT,
        )
    if mime_type.endswith("json"):
        text = _pretty_json_text(text)
    source_truncated = len(text) > MAX_TEXT_CHARS
    text = text[:MAX_TEXT_CHARS]
    title = _text_document_title(source["url"])
    title_block = MaterialBlock(
        id="blk-title",
        kind=MaterialKind.HEADING,
        content=TextContent(type="text", text=title),
        origin=MaterialOrigin.SOURCE_TEXT,
        locator=WebLocator(
            type="web",
            source_url=source["url"],
            block_id="blk-title",
            quote=title[:MAX_LOCATOR_QUOTE_CHARS],
        ),
        order=0,
    )
    available_chars = max(
        0,
        _response_char_budget(request) - len(title_block.model_dump_json()) - 200,
    )
    initial_token_limit = request.budget.max_response_tokens
    if request.budget.max_total_response_tokens is not None:
        initial_token_limit = (
            min(initial_token_limit, request.budget.max_total_response_tokens)
            if initial_token_limit is not None
            else request.budget.max_total_response_tokens
        )
    title_tokens = _estimated_tokens(title)
    returned_text, returned_end = _take_text_budgeted(
        text,
        0,
        available_chars,
        max(0, initial_token_limit - title_tokens) if initial_token_limit is not None else None,
    )
    returned_tokens = title_tokens + _estimated_tokens(returned_text)
    response_partial = source_truncated or returned_end < len(text)
    source_revision = hashlib.sha256(data).hexdigest()
    material_id = _material_id(
        source["url"], source_revision, request.session_id, request.request_id
    )
    retention_disabled = request.retention.derived_ttl_seconds <= 0
    can_continue = response_partial and not source_truncated and not retention_disabled
    should_store_material = can_continue or (
        not retention_disabled and not source_truncated and len(text) <= MAX_SEARCH_CACHE_CHARS
    )
    continuation_storage_failed = False
    if should_store_material:
        try:
            _store_material(material_id, {
                "source_kind": "text",
                "source_url": source["url"],
                "source_revision": source_revision,
                "session_id": request.session_id,
                "text": text,
                "title_text": title,
                "budget_state": {
                    "max_total_response_chars": request.budget.max_total_response_chars,
                    "max_total_response_tokens": request.budget.max_total_response_tokens,
                    "max_expansion_rounds": request.budget.max_expansion_rounds,
                    "returned_chars": len(returned_text),
                    "returned_tokens": returned_tokens,
                    "expansion_rounds": 0,
                    "returned_ranges": [[0, len(returned_text)]] if returned_text else [],
                },
                "expires_at": time.time() + min(
                    request.retention.derived_ttl_seconds,
                    MATERIAL_TTL_SECONDS,
                ),
            })
        except OSError:
            can_continue = False
            continuation_storage_failed = True
    unresolved = []
    if returned_end < len(text):
        unresolved.append("Response character budget truncated the text document")
    if source_truncated:
        unresolved.append("Text source exceeded the extraction limit")
    if retention_disabled and response_partial:
        unresolved.append("Continuation is unavailable because local retention is disabled")
    if continuation_storage_failed:
        unresolved.append("Continuation cache could not be written")
    blocks = [title_block]
    if returned_text:
        blocks.append(MaterialBlock(
            id="blk-body-0001",
            kind=MaterialKind.PARAGRAPH,
            content=TextContent(type="text", text=returned_text),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web",
                source_url=source["url"],
                block_id="blk-body-0001",
                quote=returned_text[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            order=1,
        ))
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=source_revision,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL if response_partial else ReadResult.READY,
        blocks=blocks,
        coverage=Coverage(modalities={
            "text": CoverageItem(
                discovered=1,
                extracted=1,
                returned=1 if returned_text else 0,
                extraction="partial" if response_partial else "complete",
                unresolved=unresolved,
                details={
                    "mime_type": source["mime_type"],
                    **({"reader": "document:rtf", "document_format": "rtf"} if is_rtf else {}),
                    "total_chars": len(text),
                    "returned_chars": len(returned_text),
                    "continuation_available": can_continue,
                    "source_truncated": source_truncated,
                    "next_offset": returned_end if can_continue else None,
                    **_token_budget_details(request, returned_tokens, text[returned_end:]),
                },
            )
        }),
    )


def _requested_ocr_language(request: ReadRequest) -> str:
    return (
        request.ocr_language
        or os.getenv("ENVOY_OCR_LANG", "").strip()
        or "auto"
    )


def _requested_ocr_backend(request: ReadRequest) -> str:
    return (
        getattr(request, "ocr_backend", None)
        or os.getenv("ENVOY_OCR_BACKEND", "").strip().lower()
        or DEFAULT_OCR_BACKEND
    )


def _read_image_source(request: ReadRequest, source_url: str, dns_cache: dict[str, str]) -> ReadResponse:
    can_handoff_image = request.host_capabilities.image_input == ImageInputCapability.URI
    if not can_handoff_image and not request.ocr_profile:
        return _blocked(
            request,
            ErrorCode.MISSING_CAPABILITY,
            "The host must support URI image input to inspect this image source",
            action_required=True,
        )
    source = _fetch_source(
        source_url,
        min(MAX_HTML_BYTES, request.budget.max_download_bytes or MAX_HTML_BYTES),
        dns_cache,
    )
    resource_id = "resource-image"
    block_id = "blk-image-0001"
    ocr_blocks = []
    ocr_unresolved = []
    ocr_spans = []
    returned_ranges = []
    image_sha256 = None
    ocr_text = ""
    returned_chars = 0
    returned_tokens = 0
    ocr_result = {}
    ocr_language = _requested_ocr_language(request)
    ocr_backend = _requested_ocr_backend(request)
    if request.ocr_profile:
        try:
            image_path, image_sha256 = _download_image_for_ocr(
                source_url,
                max_bytes=request.budget.max_download_bytes,
                dns_cache=dns_cache,
            )
            ocr_result = _read_cached_image_ocr(
                image_path,
                image_sha256,
                profile=request.ocr_profile,
                language=ocr_language,
                backend=ocr_backend,
            )
            ocr_language = str(ocr_result.get("language") or ocr_language)
            text_parts = []
            pending_spans = []
            cursor = 0
            for region in ocr_result.get("regions") or []:
                text_value = str(region.get("text") or "").strip()
                bbox = region.get("bbox")
                if not text_value or not isinstance(bbox, list) or len(bbox) != 4:
                    continue
                try:
                    left, top, right, bottom = (float(value) for value in bbox)
                    confidence = max(0.0, min(1.0, float(region.get("confidence") or 0)))
                except (TypeError, ValueError):
                    continue
                if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
                    continue
                start = cursor
                end = start + len(text_value)
                if text_parts:
                    cursor += 1
                    start += 1
                    end += 1
                text_parts.append(text_value)
                cursor = end
                span = {
                    "start": start,
                    "end": end,
                    "resource_id": resource_id,
                    "source_block_id": block_id,
                    "bbox": [left, top, right, bottom],
                    "confidence": confidence,
                    "engine": f"{ocr_result.get('backend', 'ocr')}-{request.ocr_profile}",
                }
                pending_spans.append(span)
            if not pending_spans:
                ocr_unresolved.append("OCR returned no valid text regions")
            ocr_text = "\n".join(text_parts)
            char_limits = [
                request.budget.max_response_chars,
                request.budget.max_total_response_chars,
            ]
            max_chars = min(char_limits)
            token_limits = [
                value
                for value in (
                    request.budget.max_response_tokens,
                    request.budget.max_total_response_tokens,
                )
                if value is not None
            ]
            max_tokens = min(token_limits) if token_limits else None
            for span in pending_spans:
                text_value = ocr_text[span["start"]:span["end"]]
                region_tokens = _estimated_tokens(text_value)
                if (
                    returned_chars + len(text_value) > max_chars
                    or (
                        max_tokens is not None
                        and returned_tokens + region_tokens > max_tokens
                    )
                ):
                    ocr_unresolved.append(
                        "OCR regions were limited by the response character or token budget"
                    )
                    continue
                ocr_blocks.append(MaterialBlock(
                    id=f"{block_id}-ocr-{len(ocr_blocks) + 1:03d}",
                    kind=MaterialKind.OCR,
                    content=TextContent(type="text", text=text_value),
                    origin=MaterialOrigin.OCR,
                    locator=ImageRegionLocator(
                        type="image_region",
                        resource_id=resource_id,
                        coordinate_system="normalized_top_left",
                        bbox=span["bbox"],
                    ),
                    parent_id=block_id,
                    order=len(ocr_blocks) + 1,
                    relations=[Relation(
                        type="derived_from",
                        target_id=block_id,
                        basis="extraction",
                    )],
                    quality=Quality(
                        engine=span["engine"],
                        engine_score=span["confidence"],
                        unresolved=[
                            "OCR is a text extraction hint; inspect the source image for layout or ambiguity"
                        ],
                    ),
                ))
                span["returned"] = True
                returned_ranges.append([span["start"], span["end"]])
                returned_chars += len(text_value)
                returned_tokens += region_tokens
            returned_span_keys = {
                (span["start"], span["end"])
                for span in pending_spans
                if span.get("returned")
            }
            ocr_spans = [
                {
                    **span,
                    "returned": (span["start"], span["end"]) in returned_span_keys,
                }
                for span in pending_spans
            ]
            zero_confidence_regions = _ocr_zero_confidence_regions(
                ocr_result.get("regions")
            )
            if zero_confidence_regions:
                ocr_unresolved.append(
                    f"{zero_confidence_regions} OCR regions have zero confidence and need visual review"
                )
        except (
            OSError,
            ValueError,
            PublicPageError,
            MediaBudgetExceeded,
            RuntimeError,
            httpx.HTTPError,
        ) as exc:
            ocr_unresolved.append(f"OCR skipped for {resource_id} ({type(exc).__name__})")
    source_revision = image_sha256 or _url_basis_revision("image", source["url"])
    material_id = _material_id(
        source["url"], source_revision, request.session_id, request.request_id
    )
    if request.retention.derived_ttl_seconds > 0:
        try:
            _store_material(material_id, {
                "source_kind": "image",
                "source_url": source["url"],
                "source_revision": source_revision,
                "session_id": request.session_id,
                "text": ocr_text,
                "title_text": request.goal[:MAX_LOCATOR_QUOTE_CHARS] or "Source image",
                "visual_resources": ([{
                    "resource_id": resource_id,
                    "source_block_id": block_id,
                    "source_url": source["url"],
                    **({"sha256": image_sha256} if image_sha256 else {}),
                }] if can_handoff_image else []),
                **({"ocr_spans": ocr_spans} if ocr_spans else {}),
                "budget_state": {
                    "max_total_response_chars": request.budget.max_total_response_chars,
                    "max_total_response_tokens": request.budget.max_total_response_tokens,
                    "max_expansion_rounds": 0,
                    "returned_chars": returned_chars,
                    "returned_tokens": returned_tokens,
                    "expansion_rounds": 0,
                    "returned_ranges": returned_ranges,
                },
                "expires_at": time.time() + min(
                    request.retention.derived_ttl_seconds,
                    MATERIAL_TTL_SECONDS,
                ),
            })
        except OSError:
            pass
    ocr_complete = bool(ocr_blocks) and not ocr_unresolved
    response_errors = []
    if not can_handoff_image and not ocr_blocks:
        response_errors.append(ReadError(
            code=ErrorCode.EMPTY_CONTENT,
            message="Local OCR did not produce readable text and the host cannot inspect the source image",
            # Neither side could read it: no OCR text on this machine, and the
            # host cannot take the image itself. Naming the install is the only
            # step a person can still take.
            details={"needs_user_action": _ocr_user_action()},
        ))
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=source_revision,
        execution_state=(
            ExecutionState.WAITING_FOR_HOST
            if can_handoff_image
            else ExecutionState.COMPLETED
        ),
        result=(
            ReadResult.NEEDS_HOST
            if can_handoff_image
            else ReadResult.READY
            if ocr_complete
            else ReadResult.PARTIAL
            if ocr_blocks
            else ReadResult.BLOCKED
        ),
        blocks=[
            MaterialBlock(
                id=block_id,
                kind=MaterialKind.IMAGE,
                content=ImageContent(
                    type="image",
                    resource_id=resource_id,
                    alt_text=request.goal[:MAX_LOCATOR_QUOTE_CHARS] or "Source image",
                    mime_type=source["mime_type"],
                ),
                origin=MaterialOrigin.SOURCE_IMAGE,
                locator=WebLocator(
                    type="web",
                    source_url=source["url"],
                    block_id=block_id,
                    quote=request.goal[:MAX_LOCATOR_QUOTE_CHARS] or "Source image",
                ),
                order=0,
            ),
            *ocr_blocks,
        ],
        resources=[ResourceRef(
            resource_id=resource_id,
            mime_type=source["mime_type"],
            delivery=HostDelivery(type="uri", uri=source["url"]),
            sha256=image_sha256,
            delivery_evidence="unverified",
        )],
        needs=[Need(
            action_id="inspect-image-0001",
            type="inspect_visual",
            purpose=request.goal or "Inspect this image",
            resource_ids=[resource_id],
            source_block_ids=[block_id],
            reason="The source contains visual information that should be inspected by the host model.",
            max_resources=1,
        )] if can_handoff_image else [],
        coverage=Coverage(
            modalities={
                "images": CoverageItem(
                    discovered=1,
                    extracted=1,
                    returned=1,
                    delivered=1 if can_handoff_image else 0,
                    extraction="complete" if can_handoff_image else "partial",
                    unresolved=(
                        []
                        if can_handoff_image
                        else ["Original image was not delivered because the host lacks URI image input"]
                    ),
                ),
                **({
                    "ocr": CoverageItem(
                        discovered=len(ocr_spans),
                        extracted=len(ocr_spans),
                        returned=len(ocr_blocks),
                        extraction=(
                            "complete"
                            if not ocr_unresolved
                            and len(ocr_blocks) == len(ocr_spans)
                            else "partial"
                        ),
                        unresolved=ocr_unresolved,
                        details={
                            "profile": request.ocr_profile,
                            "language": ocr_language,
                            "region_count": len(ocr_spans),
                            "returned_regions": len(ocr_blocks),
                            "zero_confidence_regions": _ocr_zero_confidence_regions(
                                ocr_result.get("regions") if isinstance(ocr_result, dict) else []
                            ),
                            "cache_hit": bool(
                                isinstance(ocr_result, dict)
                                and ocr_result.get("cache_hit")
                            ),
                            **_token_budget_details(
                                request,
                                returned_tokens,
                                "\n".join(
                                    ocr_text[span["start"]:span["end"]]
                                    for span in ocr_spans
                                    if not span.get("returned")
                                ),
                            ),
                        },
                    )
                } if request.ocr_profile else {}),
            },
            unresolved=ocr_unresolved,
        ),
        errors=response_errors,
    )


def _format_video_time(seconds: float) -> str:
    total_millis = max(0, int(round(float(seconds) * 1000)))
    hours, remainder = divmod(total_millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, millis = divmod(remainder, 1000)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d}.{millis:03d}"
    return f"{minutes:02d}:{whole_seconds:02d}.{millis:03d}"


def _video_spans_for_range(spans: list[dict], start: int, end: int) -> list[dict]:
    return [
        item for item in spans
        if isinstance(item, dict)
        and int(item.get("end_offset") or 0) > start
        and int(item.get("start_offset") or 0) < end
    ]


def _video_locator_for_range(source_url: str, spans: list[dict], start: int, end: int):
    matched = _video_spans_for_range(spans, start, end)
    if not matched:
        return None
    return VideoLocator(
        type="video_time",
        source_url=source_url,
        start_seconds=float(matched[0]["start_seconds"]),
        end_seconds=max(
            float(matched[-1]["end_seconds"]),
            float(matched[0]["start_seconds"]) + 0.001,
        ),
    )


def _video_title_block(source_url: str, title: str) -> MaterialBlock:
    return MaterialBlock(
        id="blk-title",
        kind=MaterialKind.HEADING,
        content=TextContent(type="text", text=title),
        origin=MaterialOrigin.SOURCE_TEXT,
        locator=WebLocator(
            type="web",
            source_url=_redact_url(source_url),
            block_id="blk-title",
            quote=title[:MAX_LOCATOR_QUOTE_CHARS],
        ),
        order=0,
    )


def _video_transcript_lines(request: ReadRequest, extracted: dict) -> dict:
    """Format cues into numbered transcript lines whose spans index the text.

    This is the single place that decides which cues the requested window
    contains; both the stored material and the browser-video coverage read the
    delivered text through it, so they cannot disagree about the same budget.
    """

    is_asr = str(extracted.get("source") or "") == "asr"
    transcript_source = "asr" if is_asr else (
        "automatic_subtitles" if extracted.get("automatic") else "manual_subtitles"
    )
    transcript_origin = MaterialOrigin.ASR if is_asr else MaterialOrigin.SUBTITLE
    transcript_processing_partial = (
        is_asr and extracted.get("transcription_status") == "partial"
    )
    title = str(extracted.get("title") or request.source.label or "Video transcript")
    language = str(extracted.get("language") or "")
    requested_start = request.scope.start_seconds
    requested_end = request.scope.end_seconds
    parts = []
    spans = []
    cursor = 0
    track_end = 0.0
    for cue in extracted.get("cues") or []:
        if not isinstance(cue, dict):
            continue
        text = re.sub(r"\s+", " ", str(cue.get("text") or "")).strip()
        try:
            start_seconds = float(cue.get("start"))
            end_seconds = float(cue.get("end"))
        except (TypeError, ValueError):
            continue
        if not text or start_seconds < 0 or end_seconds <= start_seconds:
            continue
        track_end = max(track_end, end_seconds)
        if (
            requested_start is not None
            and requested_end is not None
            and (end_seconds <= requested_start or start_seconds >= requested_end)
        ):
            continue
        line = f"[{_format_video_time(start_seconds)}] {text}"
        start_offset = cursor
        cursor += len(line)
        parts.append(line)
        spans.append({
            "start_offset": start_offset,
            "end_offset": cursor,
            "start_seconds": start_seconds,
            "end_seconds": end_seconds,
        })
        cursor += 2
    full_text = "\n\n".join(parts)
    no_cues_in_requested_range = (
        requested_start is not None
        and requested_end is not None
        and not spans
    )
    source_truncated = len(full_text) > MAX_TEXT_CHARS
    if source_truncated:
        full_text = full_text[:MAX_TEXT_CHARS]
        spans = [item for item in spans if item["start_offset"] < len(full_text)]
        for item in spans:
            item["end_offset"] = min(item["end_offset"], len(full_text))
    return {
        "is_asr": is_asr,
        "transcript_source": transcript_source,
        "transcript_origin": transcript_origin,
        "track_end": track_end,
        "transcript_processing_partial": transcript_processing_partial,
        "title": title,
        "language": language,
        "requested_start": requested_start,
        "requested_end": requested_end,
        "parts": parts,
        "spans": spans,
        "full_text": full_text,
        "no_cues_in_requested_range": no_cues_in_requested_range,
        "source_truncated": source_truncated,
    }


def _video_transcript_budget(
    request: ReadRequest,
    lines: dict,
    title_block: MaterialBlock,
    *,
    consumed_chars: int = 0,
    consumed_tokens: int = 0,
) -> dict:
    """Take the delivered transcript text under the shared response budget.

    ``consumed_chars``/``consumed_tokens`` let a caller that already wrote page
    blocks into the same response charge them against the one budget, so a
    token limit applies to the whole answer rather than to each path alone.
    """

    full_text = lines["full_text"]
    spent_chars = max(0, int(consumed_chars))
    spent_tokens = max(0, int(consumed_tokens))
    available_chars = max(
        0,
        _response_char_budget(request) - len(title_block.model_dump_json()) - 256 - spent_chars,
    )
    response_token_limit = request.budget.max_response_tokens
    if request.budget.max_total_response_tokens is not None:
        response_token_limit = (
            min(response_token_limit, request.budget.max_total_response_tokens)
            if response_token_limit is not None
            else request.budget.max_total_response_tokens
        )
    title_tokens = _estimated_tokens(lines["title"])
    body_token_limit = (
        max(0, response_token_limit - title_tokens - spent_tokens)
        if response_token_limit is not None
        else None
    )
    returned_text, returned_end = _take_text_budgeted(
        full_text,
        0,
        available_chars,
        body_token_limit,
    )
    returned_tokens = title_tokens + spent_tokens + _estimated_tokens(returned_text)
    response_partial = (
        returned_end < len(full_text)
        or lines["source_truncated"]
        or lines["transcript_processing_partial"]
    )
    return {
        "available_chars": available_chars,
        "response_token_limit": response_token_limit,
        "title_tokens": title_tokens,
        "body_token_limit": body_token_limit,
        "returned_text": returned_text,
        "returned_end": returned_end,
        "returned_tokens": returned_tokens,
        "response_partial": response_partial,
    }


_TRANSCRIPT_ONLY_VISUAL_GAP = (
    "Video frames were not inspected; this material contains transcript evidence only"
)


def _video_subtitle_response(
    request: ReadRequest,
    source_url: str,
    extracted: dict,
    *,
    consumed_chars: int = 0,
    consumed_tokens: int = 0,
) -> ReadResponse:
    lines = _video_transcript_lines(request, extracted)
    is_asr = lines["is_asr"]
    transcript_source = lines["transcript_source"]
    transcript_origin = lines["transcript_origin"]
    transcript_processing_partial = lines["transcript_processing_partial"]
    title = lines["title"]
    language = lines["language"]
    requested_start = lines["requested_start"]
    requested_end = lines["requested_end"]
    spans = lines["spans"]
    full_text = lines["full_text"]
    source_truncated = lines["source_truncated"]
    no_cues_in_requested_range = lines["no_cues_in_requested_range"]
    source_revision = _content_revision("video-transcript", language, full_text)
    material_id = _material_id(
        source_url, source_revision, request.session_id, request.request_id
    )
    existing_material = _load_matching_material(
        material_id,
        source_revision,
        request.session_id,
    )
    if existing_material is not None and not is_asr:
        return _cached_material_read_response(
            request,
            material_id,
            source_revision,
            existing_material,
        )
    title_block = _video_title_block(source_url, title)
    budget = _video_transcript_budget(
        request,
        lines,
        title_block,
        consumed_chars=consumed_chars,
        consumed_tokens=consumed_tokens,
    )
    returned_text = budget["returned_text"]
    returned_end = budget["returned_end"]
    returned_tokens = budget["returned_tokens"]
    response_partial = budget["response_partial"]
    text_block = None
    if returned_text:
        text_block = MaterialBlock(
            id="blk-video-transcript",
            kind=MaterialKind.TRANSCRIPT,
            content=TextContent(type="text", text=returned_text, language=language or None),
            origin=transcript_origin,
            locator=_video_locator_for_range(source_url, spans, 0, returned_end),
            parent_id="blk-title",
            order=1,
        )
    retention_disabled = request.retention.derived_ttl_seconds <= 0
    can_continue = returned_end < len(full_text) and not source_truncated and not retention_disabled
    source_unresolved = [
        _TRANSCRIPT_ONLY_VISUAL_GAP
    ]
    speech_confidence = "normal"
    speech_seconds = 0.0
    speech_ratio = 0.0
    processed_from = float(requested_start or 0.0)
    processed_until = extracted.get("processed_until_seconds")
    # A transcript that stops early must say where it stopped, what stopped it
    # and how to get the rest; "partial" on its own reads like the video only
    # had that much speech.
    transcript_limit_notes: list[str] = []
    next_scope = None
    if transcript_processing_partial:
        duration_value = extracted.get("duration")
        if processed_until is not None:
            covered = (
                f"Local ASR transcribed {_format_video_time(processed_from)}"
                f"-{_format_video_time(float(processed_until))}"
            )
            if isinstance(duration_value, (int, float)) and float(duration_value) > 0:
                covered += f" of {_format_video_time(float(duration_value))}"
            covered += f" before budget.max_work_seconds={request.budget.max_work_seconds} ran out; later audio is untranscribed."
            next_scope = _asr_next_scope(
                request, processed_until, duration_value, extracted.get("resume_available")
            )
            if next_scope:
                covered += f" Re-read with scope.start_seconds={processed_until} and scope.end_seconds={next_scope['end_seconds']}."
            else:
                covered += " Retry the same range with a larger work budget."
            transcript_limit_notes.append(covered)
        else:
            transcript_limit_notes.append(
                "Local ASR returned a partial transcript without reporting how far it "
                "reached; audio coverage is incomplete"
            )
    if not is_asr and not transcript_processing_partial:
        duration_value = extracted.get("duration")
        track_end = lines["track_end"]
        if (
            track_end > 0
            and isinstance(duration_value, (int, float))
            and float(duration_value) > track_end + 5.0
        ):
            transcript_limit_notes.append(
                f"The site's subtitle track ends at {_format_video_time(track_end)} of "
                f"{_format_video_time(float(duration_value))}; this track has no later cues"
            )
    if is_asr:
        speech_confidence, speech_seconds, speech_ratio = _transcript_confidence(
            spans,
            extracted.get("duration"),
            processed_from=processed_from,
            processed_until=processed_until,
        )
    if requested_start is not None and requested_end is not None:
        source_unresolved.append(
            f"Transcript coverage is limited to the requested range "
            f"{_format_video_time(float(requested_start))}-"
            f"{_format_video_time(float(requested_end))}; other audio ranges were not read"
        )
    if no_cues_in_requested_range:
        source_unresolved.append(
            "No transcript cues intersect the requested video time range"
        )
    source_unresolved.extend(transcript_limit_notes)
    should_store_material = (
        bool(full_text)
        and not retention_disabled
        and (
            can_continue
            or transcript_processing_partial
            or len(full_text) <= MAX_SEARCH_CACHE_CHARS
        )
    )
    continuation_storage_failed = False
    if should_store_material:
        try:
            _store_material(material_id, {
                "source_kind": "video",
                "source_url": _redact_url(source_url),
                "source_revision": source_revision,
                "session_id": request.session_id,
                "text": full_text,
                "title_text": title,
                "subtitle_language": language,
                "transcript_source": transcript_source,
                "source_coverage_unresolved": source_unresolved,
                "video_spans": spans,
                "budget_state": {
                    "max_total_response_chars": request.budget.max_total_response_chars,
                    "max_total_response_tokens": request.budget.max_total_response_tokens,
                    "max_expansion_rounds": request.budget.max_expansion_rounds,
                    "returned_chars": len(returned_text),
                    "returned_tokens": returned_tokens,
                    "expansion_rounds": 0,
                    "returned_ranges": [[0, returned_end]] if returned_end else [],
                },
                "expires_at": time.time() + min(
                    request.retention.derived_ttl_seconds,
                    MATERIAL_TTL_SECONDS,
                ),
            })
        except OSError:
            can_continue = False
            continuation_storage_failed = True
    unresolved_text = []
    if no_cues_in_requested_range:
        unresolved_text.append(
            "No transcript cues intersect the requested video time range"
        )
    if returned_end < len(full_text) or source_truncated:
        unresolved_text.append("Transcript text is limited by the response or local extraction budget")
    unresolved_text.extend(transcript_limit_notes)
    if continuation_storage_failed:
        unresolved_text.append("Subtitle continuation cache could not be written")
    if retention_disabled and returned_end < len(full_text):
        unresolved_text.append("Subtitle continuation is unavailable because local retention is disabled")
    blocks = [title_block]
    if text_block:
        blocks.append(text_block)
    video_unresolved = [
        _TRANSCRIPT_ONLY_VISUAL_GAP
    ]
    if no_cues_in_requested_range:
        video_unresolved.append(
            "No transcript cues intersect the requested video time range"
        )
    if is_asr and speech_confidence == "low":
        scored_span = max(
            float(processed_until or extracted.get("duration") or 0) - processed_from,
            0.0,
        )
        video_unresolved.append(
            "The audio is mostly music or noise: "
            f"{len(spans)} short speech segment(s) cover {speech_ratio:.1%} of the "
            f"{scored_span:.0f}s transcribed so far, so the transcript "
            "may be unreliable"
        )
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=source_revision,
        execution_state=ExecutionState.COMPLETED,
        result=(
            ReadResult.EMPTY
            if no_cues_in_requested_range
            else ReadResult.PARTIAL if response_partial else ReadResult.READY
        ),
        blocks=blocks,
        coverage=Coverage(
            modalities={
                "text": CoverageItem(
                    discovered=len(spans),
                    extracted=len(spans),
                    returned=1 if text_block else 0,
                    extraction="partial" if response_partial else "complete",
                    unresolved=unresolved_text,
                    details={
                        "source": "video_asr" if is_asr else "video_subtitles",
                        "language": language,
                        "transcript_source": transcript_source,
                        "total_chars": len(full_text),
                        "returned_chars": len(returned_text),
                        "continuation_available": can_continue,
                        "next_offset": returned_end if can_continue else None,
                        "goal_candidates": _goal_candidates(full_text, _goal_terms(request.goal)),
                        **_token_budget_details(request, returned_tokens, full_text[returned_end:]),
                    },
                ),
                "video": CoverageItem(
                    discovered=1,
                    extracted=1,
                    returned=1,
                    processed=1,
                    extraction="partial",
                    unresolved=video_unresolved,
                    details={
                        "video_id": extracted.get("video_id"),
                        "duration_seconds": extracted.get("duration"),
                        "subtitle_language": language,
                        "transcript_source": transcript_source,
                        "requested_range": (
                            {
                                "start_seconds": requested_start,
                                "end_seconds": requested_end,
                            }
                            if requested_start is not None
                            else None
                        ),
                        "available_subtitle_languages": extracted.get("available_languages", []),
                        "visual_inspection": "not_performed",
                        "asr_model": extracted.get("model") if is_asr else None,
                        "transcription_status": extracted.get("transcription_status") if is_asr else None,
                        **({"resume_available": extracted["resume_available"]} if is_asr and extracted.get("resume_available") is not None else {}),
                        "processed_until_seconds": extracted.get("processed_until_seconds") if is_asr else None,
                        **({"next_scope": next_scope} if next_scope else {}),
                        "speech_seconds": round(speech_seconds, 3),
                        "speech_coverage": round(speech_ratio, 4),
                        "transcript_confidence": speech_confidence,
                        **(
                            {"burned_subtitle_crosscheck": extracted["burned_subtitle_crosscheck"]}
                            if (extracted.get("burned_subtitle_crosscheck") or {}).get("status")
                            in {"ready", "no_change", "rejected"}
                            else {}
                        ),
                    },
                ),
            },
            unresolved=source_unresolved,
            # Only report audio ranges that were actually transcribed.
            sampled_ranges=[{
                "modality": "audio",
                "start_seconds": (
                    float(request.scope.start_seconds)
                    if request.scope.start_seconds is not None
                    else 0
                ),
                "end_seconds": extracted.get("processed_until_seconds"),
            }] if is_asr and extracted.get("processed_until_seconds") is not None else [],
        ),
        usage=Usage(local={
            key: value
            for key, value in {
                "asr_model": extracted.get("model") if is_asr else None,
                "asr_duration_ms": extracted.get("asr_duration_ms") if is_asr else None,
                "downloaded_bytes": extracted.get("downloaded_bytes") if is_asr else None,
                "media_download_ms": extracted.get("media_download_ms") if is_asr else None,
            }.items()
            if value is not None
        }),
    )


_BURNED_SUBTITLE_SECONDS = 240


def _crosscheck_burned_subtitles(request, downloaded, source_url, temporary_dir, asr_cues, **kwargs):
    # Optional OCR must never invalidate a usable transcript.
    try:
        return _try_burned_subtitles(request, downloaded, source_url, temporary_dir, asr_cues, **kwargs)
    except Exception:
        return asr_cues, {"status": "unavailable", "reason": "subtitle check failed"}


def _try_burned_subtitles(
    request: ReadRequest,
    downloaded: dict,
    source_url: str,
    temporary_dir: str,
    asr_cues: list[dict],
    *,
    allow_download: bool = True,
) -> tuple[list[dict], dict]:
    """Cross-check ASR cues against burned-in subtitles when the media has frames.

    ASR stays the usable fallback: every failure here returns the original cues
    plus a short status note instead of raising. Think of it as an extra witness
    that shows up with a report, not a step that can sink the read.
    """
    try:
        remaining = _remaining_work_seconds(request)
    except MediaBudgetExceeded:
        return asr_cues, {"status": "skipped", "reason": "work budget exhausted"}
    budget = min(int(remaining), _BURNED_SUBTITLE_SECONDS)
    if budget < 5:
        return asr_cues, {"status": "skipped", "reason": "work budget exhausted"}
    from importlib.util import find_spec

    if find_spec("jieba") is None:
        return asr_cues, {"status": "unavailable", "reason": "install the subtitle extra"}
    try:
        select_ocr_backend(request.ocr_backend or DEFAULT_OCR_BACKEND)
    except RuntimeError as exc:
        return asr_cues, {"status": "unavailable", "reason": str(exc)}

    media_path = str(downloaded.get("path") or "")
    try:
        streams = set(probe_media_streams(media_path, max_work_seconds=min(budget, 15)))
    except (MediaCapabilityMissing, MediaProcessingError) as exc:
        return asr_cues, {"status": "unavailable", "reason": str(exc)}
    if "video" not in streams:
        if not allow_download or not request.ocr_profile:
            return asr_cues, {"status": "skipped", "reason": "no frames available"}
        spent = int(downloaded.get("downloaded_bytes") or Path(media_path).stat().st_size)
        left = request.budget.max_download_bytes - spent
        if left <= 0:
            return asr_cues, {"status": "skipped", "reason": "download budget exhausted"}
        video_download = _download_media(
            request, "video", source_url, temporary_dir,
            max_download_bytes=left, max_work_seconds=_remaining_work_seconds(request),
        )
        media_path = str(video_download.get("path") or "")

    burned_start = max(request.scope.start_seconds or 0.0, float(asr_cues[0]["start"]))
    burned_end = max(float(cue["end"]) for cue in asr_cues)
    if request.scope.end_seconds is not None:
        burned_end = min(burned_end, request.scope.end_seconds)
    budget = min(budget, int(_remaining_work_seconds(request)))
    if budget < 5 or burned_end <= burned_start:
        return asr_cues, {"status": "skipped", "reason": "no remaining range or budget"}
    try:
        burned = extract_burned_subtitles(
            media_path,
            ocr_profile=request.ocr_profile or "balanced",
            ocr_language=request.ocr_language or "auto",
            ocr_backend=request.ocr_backend or "auto",
            max_work_seconds=budget,
            start_seconds=burned_start,
            end_seconds=burned_end,
            workers=4,
        )
    except (MediaCapabilityMissing, MediaProcessingError) as exc:
        return asr_cues, {"status": "unavailable", "reason": str(exc)}
    if burned.get("status") != "ready":
        return asr_cues, {
            "status": str(burned.get("status") or "unavailable"),
            "reason": str(burned.get("reason") or ""),
        }
    try:
        checked = crosscheck_cues(asr_cues, burned["cues"])
    except CrosscheckUnavailable as exc:
        return asr_cues, {"status": "unavailable", "reason": str(exc)}
    return checked["cues"], {
        "status": checked["status"],
        "term_map": checked["term_map"],
        "replacements": checked["replacements"],
        "diff_count": len(checked["diff"]),
        "diff": checked["diff"][:20],
        "diff_truncated": len(checked["diff"]) > 20,
        "burned_cues": len(burned["cues"]),
        "ocr_backend": burned.get("backend") or "",
    }


def _read_video_asr(request: ReadRequest, source_url: str) -> ReadResponse:
    status = media_runtime_status()
    if not status["ffmpeg"] or not status["ffprobe"]:
        raise MediaCapabilityMissing("Local ASR requires FFmpeg and FFprobe")
    if not status["yt_dlp"]:
        raise MediaCapabilityMissing("Local ASR requires yt-dlp")
    if not status.get("yt_dlp_supported"):
        raise MediaCapabilityMissing(
            f"Local video extraction requires yt-dlp>={'.'.join(map(str, (2026, 8, 19)))}"
        )
    if not status["asr_installed"]:
        raise MediaCapabilityMissing(
            "Local ASR is disabled: openai-whisper is not importable by the Python "
            "interpreter running Envoy, so a whisper installed into a different "
            "virtualenv is invisible here. Install the extra in the environment "
            "that runs Envoy (uv tool install --force 'envoy-cli[asr]' for a uv "
            "tool install), then fetch the model with envoy asr install --model base"
        )
    if not status["asr_model_available"]:
        raise MediaCapabilityMissing(
            f"Local ASR model '{status['asr_model']}' is not prepared; run envoy asr setup --model {status['asr_model']}"
        )
    if request.budget.max_download_bytes <= 0:
        raise MediaBudgetExceeded("max_download_bytes does not allow media download")

    started = time.monotonic()
    work_limit = _remaining_work_seconds(request)
    with tempfile.TemporaryDirectory(prefix="envoy-asr-") as temporary_dir:
        downloaded = _download_media(
            request, "audio", source_url,
            temporary_dir,
            max_download_bytes=request.budget.max_download_bytes,
            max_work_seconds=work_limit,
        )
        try:
            remaining_work = min(
                work_limit - int(time.monotonic() - started),
                _remaining_work_seconds(request),
            )
        except MediaBudgetExceeded:
            raise MediaBudgetExceeded("Media download exhausted max_work_seconds before ASR")
        if remaining_work < 1:
            raise MediaBudgetExceeded("Media download exhausted max_work_seconds before ASR")
        # The checkpoint must follow the resolved video, not the temp directory
        # the audio was downloaded into: a re-signed URL serving the same media
        # resumes, a different revision starts fresh.
        video_id = str(downloaded.get("video_id") or "")
        asr_source_revision = (
            f"video:{video_id}:{downloaded.get('duration')}:{downloaded.get('downloaded_bytes')}"
            if video_id
            else None
        )
        asr_result = transcribe_audio_file(
            downloaded["path"],
            model_name=status["asr_model"],
            download_root=asr_model_cache_dir(),
            max_work_seconds=max(int(remaining_work), 1),
            start_seconds=request.scope.start_seconds or 0,
            end_seconds=request.scope.end_seconds or downloaded.get("duration"),
            source_revision=asr_source_revision,
        )
        asr_cues = asr_result.get("segments") if isinstance(asr_result.get("segments"), list) else []
        burned_check: dict = {}
        if asr_cues:
            asr_cues, burned_check = _crosscheck_burned_subtitles(
                request, downloaded, source_url, temporary_dir, asr_cues
            )
    cues = asr_cues
    if not cues:
        if asr_result.get("status") == "partial":
            raise MediaBudgetExceeded("ASR reached its work budget before finding speech; retry to resume from its checkpoint")
        raise MediaNoSpeech("Local ASR found no speech segments")
    return _video_subtitle_response(
        request,
        _redact_url(source_url),
        {
            "status": "ready",
            "source": "asr",
            "video_id": downloaded.get("video_id"),
            "title": downloaded.get("title"),
            "duration": downloaded.get("duration"),
            "language": asr_result.get("language"),
            "model": asr_result.get("model"),
            "transcription_status": asr_result.get("status"),
            "processed_until_seconds": asr_result.get(
                "processed_until", asr_result.get("next_seconds")
            ),
            "backend": asr_result.get("backend"),
            "resume_available": asr_result.get("resume_available"),
            "asr_duration_ms": asr_result.get("elapsed_ms"),
            "downloaded_bytes": downloaded.get("downloaded_bytes"),
            "media_download_ms": downloaded.get("elapsed_ms"),
            "automatic": False,
            "available_languages": [],
            "burned_subtitle_crosscheck": burned_check,
            "cues": cues,
        },
    )


def _video_frame_timestamps(request: ReadRequest, duration: float) -> list[float]:
    limit = min(max(int(request.budget.max_visual_inputs), 0), 6)
    if limit <= 0 or duration <= 0:
        return []
    if request.scope.start_seconds is not None and request.scope.end_seconds is not None:
        start = min(float(request.scope.start_seconds), duration)
        end = min(float(request.scope.end_seconds), duration)
        if end <= start:
            return []
        count = min(limit, 3)
        if count == 1:
            return [(start + end) / 2]
        return [
            start + ((end - start) * index / (count - 1))
            for index in range(count)
        ]
    count = min(limit, 6)
    return [duration * (index + 0.5) / count for index in range(count)]


def _video_frame_base_response(
    request: ReadRequest,
    source_url: str,
    title: str,
    duration: float | None,
    unresolved: list[str] | None = None,
    errors: list[ReadError] | None = None,
    details: dict | None = None,
) -> ReadResponse:
    safe_url = _redact_url(source_url)
    safe_title = title or request.source.label or "Video"
    source_revision = _url_basis_revision("video", safe_url)
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=_material_id(
            safe_url,
            source_revision,
            request.session_id,
            request.request_id,
        ),
        source_revision=source_revision,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL,
        blocks=[MaterialBlock(
            id="blk-video-title",
            kind=MaterialKind.HEADING,
            content=TextContent(type="text", text=safe_title),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web",
                source_url=safe_url,
                block_id="blk-video-title",
                quote=safe_title[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            order=0,
        )],
        coverage=Coverage(modalities={
            "video": CoverageItem(
                discovered=1,
                extracted=0,
                returned=1,
                extraction="partial",
                unresolved=unresolved or ["Speech transcript is not available"],
                details={
                    "duration_seconds": duration,
                    "visual_inspection": "not_performed",
                    **(details or {}),
                },
            ),
        }),
        errors=list(errors or []),
    )


def _replace_video_coverage(
    coverage: Coverage,
    video_item: CoverageItem,
    sampled_ranges: list[dict] | None = None,
) -> Coverage:
    modalities = dict(coverage.modalities)
    modalities["video"] = video_item
    return coverage.model_copy(update={
        "modalities": modalities,
        "sampled_ranges": [*coverage.sampled_ranges, *(sampled_ranges or [])],
    })


def _attach_video_frames(
    request: ReadRequest,
    source_url: str,
    response: ReadResponse,
    *,
    downloaded_media: dict | None = None,
) -> ReadResponse:
    if not request.scope.include_visual or response.result == ReadResult.BLOCKED:
        return response

    visual_capable = (
        request.host_capabilities.video_input == "frames"
        and request.host_capabilities.image_input == ImageInputCapability.LOCAL_FILE
    )
    video_coverage = response.coverage.modalities.get("video") or CoverageItem()
    if not visual_capable:
        video_coverage = video_coverage.model_copy(update={
            "extraction": "partial",
            "unresolved": list(dict.fromkeys([
                *video_coverage.unresolved,
                "Visual frames were requested but the host did not declare video_input=frames and image_input=local_file; send host_capabilities {video_input: frames, image_input: local_file} to receive frames",
            ])),
            "details": {
                **video_coverage.details,
                "frame_inspection": "host_capability_missing",
                "visual_requirement": {
                    "host_capabilities": {
                        "video_input": "frames",
                        "image_input": "local_file",
                    },
                    "retention": {"raw_media": "persistent"},
                },
            },
        })
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "coverage": _replace_video_coverage(response.coverage, video_coverage),
        })
    if request.retention.derived_ttl_seconds <= 0:
        video_coverage = video_coverage.model_copy(update={
            "extraction": "partial",
            "unresolved": list(dict.fromkeys([
                *video_coverage.unresolved,
                "Local frame delivery requires a temporary material lease",
            ])),
        })
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "coverage": _replace_video_coverage(response.coverage, video_coverage),
        })

    duration = float(video_coverage.details.get("duration_seconds") or 0)
    total_visuals = max(int(request.budget.max_visual_inputs), 0)
    pixel_capacity = max(int(request.budget.max_total_visual_pixels), 0)
    per_frame_limit = max(int(request.budget.max_visual_pixels_per_input), 0)
    frame_limit = min(
        total_visuals,
        pixel_capacity // per_frame_limit if per_frame_limit > 0 else 0,
        6,
    )
    if frame_limit <= 0:
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "coverage": _replace_video_coverage(
                response.coverage,
                video_coverage.model_copy(update={
                    "extraction": "partial",
                    "unresolved": list(dict.fromkeys([
                        *video_coverage.unresolved,
                        "No frame fits the declared visual input and pixel budgets",
                    ])),
                }),
            ),
        })

    root = _material_root()
    material_id = response.material_id or _material_id(
        _redact_url(source_url),
        _url_basis_revision("video", _redact_url(source_url)),
        request.session_id,
        request.request_id,
    )
    frame_dir = root / f"frames-{material_id}"
    if frame_dir.is_symlink():
        return _blocked(
            request,
            ErrorCode.INVALID_REQUEST,
            "The local frame lease path is not a regular Envoy directory",
        )
    if frame_dir.exists() and not frame_dir.is_dir():
        return _blocked(
            request,
            ErrorCode.INVALID_REQUEST,
            "The local frame lease path is not a directory",
        )
    material_path = root / f"{material_id}.json"
    if not material_path.is_file() or material_path.is_symlink():
        _store_material(material_id, {
            "source_kind": "video",
            "source_url": _redact_url(source_url),
            "source_revision": response.source_revision or _url_basis_revision(
                "video", _redact_url(source_url)
            ),
            "session_id": request.session_id,
            "text": "",
            "title_text": request.source.label or "Video",
            "source_coverage_unresolved": list(video_coverage.unresolved),
            "budget_state": {
                "max_total_response_chars": request.budget.max_total_response_chars,
                "max_total_response_tokens": request.budget.max_total_response_tokens,
                "max_expansion_rounds": 0,
                "returned_chars": 0,
                "returned_tokens": 0,
                "expansion_rounds": 0,
                "returned_ranges": [],
            },
            "expires_at": time.time() + min(
                request.retention.derived_ttl_seconds,
                MATERIAL_TTL_SECONDS,
            ),
        })
    frame_dir.mkdir(mode=0o700, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="envoy-video-frames-") as temporary_dir:
            downloaded = downloaded_media or _download_media(
                request, "video", source_url,
                temporary_dir,
                max_download_bytes=request.budget.max_download_bytes,
                max_work_seconds=_remaining_work_seconds(request),
            )
            media_path = Path(str(downloaded.get("path") or "")).resolve()
            if not media_path.is_file():
                raise MediaProcessingError("Downloaded video file is unavailable for frame extraction")
            duration = duration or float(downloaded.get("duration") or 0)
            if duration <= 0:
                remaining_work = _remaining_work_seconds(request)
                duration = probe_media_duration(
                    media_path,
                    max_work_seconds=remaining_work,
                )
            timestamps = _video_frame_timestamps(request, duration)[:frame_limit]
            if not timestamps:
                raise MediaProcessingError("The requested video time range is outside the video duration")
            remaining_work = _remaining_work_seconds(request)
            extracted_frames = extract_video_frames(
                media_path,
                Path(temporary_dir) / "frames",
                timestamps,
                max_visual_pixels_per_input=per_frame_limit,
                max_work_seconds=remaining_work,
                duration_seconds=duration,
            )
            if not extracted_frames:
                raise MediaProcessingError("No video frames were extracted")

            blocks = list(response.blocks)
            resources = list(response.resources)
            visual_records = []
            ocr_blocks = []
            ocr_unresolved = []
            zero_confidence_regions = 0
            ocr_language = _requested_ocr_language(request)
            ocr_backend = _requested_ocr_backend(request)
            frame_pixels = 0
            for index, frame in enumerate(extracted_frames[:len(timestamps)], start=1):
                source_frame = Path(frame["path"]).resolve()
                if source_frame.parent != (Path(temporary_dir) / "frames").resolve():
                    raise MediaProcessingError("Extracted frame escaped its temporary directory")
                frame_pixels += int(frame["pixels"])
                if int(frame["pixels"]) > per_frame_limit or frame_pixels > pixel_capacity:
                    raise MediaBudgetExceeded("Extracted frames exceeded the declared visual pixel budget")
                frame_name = f"frame-{index:03d}.jpg"
                destination = frame_dir / frame_name
                shutil.copyfile(source_frame, destination)
                destination.chmod(0o600)
                block_id = f"blk-video-frame-{index:03d}"
                resource_id = f"resource-{hashlib.sha256((material_id + frame_name + frame['sha256']).encode()).hexdigest()[:16]}"
                timestamp = float(frame["timestamp"])
                frame_block = MaterialBlock(
                    id=block_id,
                    kind=MaterialKind.VIDEO_FRAME,
                    content=ImageContent(
                        type="image",
                        resource_id=resource_id,
                        alt_text=f"Video frame at {_format_video_time(timestamp)}",
                        mime_type="image/jpeg",
                    ),
                    origin=MaterialOrigin.SOURCE_VIDEO,
                    locator=VideoLocator(
                        type="video_time",
                        source_url=_redact_url(source_url),
                        start_seconds=timestamp,
                        end_seconds=timestamp + 0.001,
                        frame_id=frame_name,
                    ),
                    parent_id=blocks[0].id if blocks else None,
                    order=len(blocks),
                    quality=Quality(
                        engine="ffmpeg",
                        unresolved=["Sparse frame sample; not full-video visual coverage"],
                    ),
                )
                blocks.append(frame_block)
                resources.append(ResourceRef(
                    resource_id=resource_id,
                    mime_type="image/jpeg",
                    delivery=HostDelivery(type="local_file", path=str(destination)),
                    width_px=int(frame["width_px"]),
                    height_px=int(frame["height_px"]),
                    sha256=str(frame["sha256"]),
                    delivery_evidence="generated_only",
                    expires_at=datetime.fromtimestamp(
                        time.time() + min(
                            request.retention.derived_ttl_seconds,
                            MATERIAL_TTL_SECONDS,
                        ),
                        tz=timezone.utc,
                    ),
                ))
                if request.ocr_profile:
                    try:
                        ocr_result = _read_cached_image_ocr(
                            destination,
                            str(frame["sha256"]),
                            profile=request.ocr_profile,
                            language=ocr_language,
                            backend=ocr_backend,
                        )
                        ocr_language = str(ocr_result.get("language") or ocr_language)
                        zero_confidence_regions += _ocr_zero_confidence_regions(
                            ocr_result.get("regions")
                        )
                        for region_index, region in enumerate(
                            ocr_result.get("regions") or [], start=1
                        ):
                            text_value = str(region.get("text") or "").strip()
                            bbox = region.get("bbox")
                            if not text_value or not isinstance(bbox, list) or len(bbox) != 4:
                                continue
                            ocr_blocks.append(MaterialBlock(
                                id=f"{block_id}-ocr-{region_index:03d}",
                                kind=MaterialKind.OCR,
                                content=TextContent(type="text", text=text_value),
                                origin=MaterialOrigin.OCR,
                                locator=ImageRegionLocator(
                                    type="image_region",
                                    resource_id=resource_id,
                                    coordinate_system="normalized_top_left",
                                    bbox=[float(value) for value in bbox],
                                ),
                                parent_id=block_id,
                                order=len(blocks) + len(ocr_blocks),
                                relations=[Relation(
                                    type="derived_from",
                                    target_id=block_id,
                                    basis="extraction",
                                )],
                                quality=Quality(
                                    engine=f"{ocr_result.get('backend', 'ocr')}-{request.ocr_profile}",
                                    engine_score=float(region.get("confidence") or 0),
                                    unresolved=[
                                        f"OCR region belongs to video frame at {timestamp:.3f}s"
                                    ],
                                ),
                            ))
                        if not any(
                            block.parent_id == block_id
                            and block.kind == MaterialKind.OCR
                            for block in ocr_blocks
                        ):
                            ocr_unresolved.append(
                                f"OCR returned no valid text regions for frame {frame_name}"
                            )
                    except (OSError, ValueError, PublicPageError, MediaBudgetExceeded, RuntimeError) as exc:
                        ocr_unresolved.append(
                            f"OCR skipped for frame {frame_name} ({type(exc).__name__})"
                        )
                visual_records.append({
                    "resource_id": resource_id,
                    "source_block_id": block_id,
                    "source_url": _redact_url(source_url),
                    "frame_path": str(destination),
                    "timestamp": timestamp,
                })
            if zero_confidence_regions:
                ocr_unresolved.append(
                    f"{zero_confidence_regions} frame OCR regions have zero confidence and need visual review"
                )
            blocks.extend(ocr_blocks)
    except MediaBudgetExceeded as exc:
        video_coverage = video_coverage.model_copy(update={
            "extraction": "partial",
            "unresolved": list(dict.fromkeys([*video_coverage.unresolved, str(exc)])),
        })
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "coverage": _replace_video_coverage(response.coverage, video_coverage),
        })
    except MediaUnsafeAddress:
        return _blocked(
            request,
            ErrorCode.SOURCE_UNAVAILABLE,
            "Media extraction resolved a non-public network address",
        )
    except (MediaCapabilityMissing, MediaProcessingError) as exc:
        # `extraction: failed` on its own reads like a clean partial. The stage
        # and the worker's own words are what let a caller act on it.
        capability_missing = isinstance(exc, MediaCapabilityMissing)
        video_coverage = video_coverage.model_copy(update={
            "extraction": "failed",
            "unresolved": list(dict.fromkeys([*video_coverage.unresolved, str(exc)])),
            "details": {
                **video_coverage.details,
                "frame_extraction": "capability_missing" if capability_missing else "failed",
            },
        })
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "errors": [*response.errors, ReadError(
                code=(
                    ErrorCode.MISSING_CAPABILITY
                    if capability_missing
                    else ErrorCode.NETWORK_ERROR
                ),
                message=str(exc),
                retryable=not capability_missing,
                action_required=capability_missing,
                details={"stage": "frame_extraction", "reason": str(exc)},
            )],
            "coverage": _replace_video_coverage(response.coverage, video_coverage),
        })
    except OSError as exc:
        message = f"Could not persist leased video frames ({type(exc).__name__})"
        video_coverage = video_coverage.model_copy(update={
            "extraction": "failed",
            "unresolved": list(dict.fromkeys([*video_coverage.unresolved, message])),
            "details": {**video_coverage.details, "frame_extraction": "failed"},
        })
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "errors": [*response.errors, ReadError(
                code=ErrorCode.INTERNAL_ERROR,
                message=message,
                retryable=True,
                details={"stage": "frame_lease", "reason": str(exc)},
            )],
            "coverage": _replace_video_coverage(response.coverage, video_coverage),
        })

    try:
        material_path = root / f"{material_id}.json"
        if material_path.is_file() and not material_path.is_symlink():
            stored = json.loads(material_path.read_text(encoding="utf-8"))
        else:
            stored = {
                "source_kind": "video",
                "source_url": _redact_url(source_url),
                "source_revision": response.source_revision or _url_basis_revision(
                    "video", _redact_url(source_url)
                ),
                "session_id": request.session_id,
                "text": "",
                "title_text": request.source.label or "Video",
                "source_coverage_unresolved": list(video_coverage.unresolved),
                "budget_state": {
                    "max_total_response_chars": request.budget.max_total_response_chars,
                    "max_total_response_tokens": request.budget.max_total_response_tokens,
                    "max_expansion_rounds": 0,
                    "returned_chars": 0,
                    "returned_tokens": 0,
                    "expansion_rounds": 0,
                    "returned_ranges": [],
                },
            }
        existing_visuals = stored.get("visual_resources")
        if not isinstance(existing_visuals, list):
            existing_visuals = []
        stored["visual_resources"] = [*existing_visuals, *visual_records]
        stored["frame_dir"] = str(frame_dir)
        stored["expires_at"] = time.time() + min(
            request.retention.derived_ttl_seconds,
            MATERIAL_TTL_SECONDS,
        )
        _store_material(material_id, stored)
    except (OSError, ValueError, TypeError) as exc:
        video_coverage = video_coverage.model_copy(update={
            "extraction": "failed",
            "unresolved": list(dict.fromkeys([
                *video_coverage.unresolved,
                f"Frame material lease could not be stored ({type(exc).__name__})",
            ])),
        })
        return response.model_copy(update={
            "result": ReadResult.PARTIAL,
            "coverage": _replace_video_coverage(response.coverage, video_coverage),
        })

    needs = list(response.needs)
    needs.append(Need(
        action_id=f"inspect-video-frames-{material_id[-8:]}",
        type="inspect_visual",
        purpose=request.goal or "Inspect the requested video frames",
        resource_ids=[record["resource_id"] for record in visual_records],
        source_block_ids=[record["source_block_id"] for record in visual_records],
        reason="The host declared local-file image input and Envoy extracted a bounded frame sample for model inspection.",
        max_resources=len(visual_records),
    ))
    video_coverage = video_coverage.model_copy(update={
        "returned": max(int(video_coverage.returned or 0), 1),
        "processed": max(int(video_coverage.processed or 0), 1),
        "delivered": len(visual_records),
        "extraction": "partial",
        "unresolved": list(dict.fromkeys([
            *(note for note in video_coverage.unresolved if note != _TRANSCRIPT_ONLY_VISUAL_GAP),
            "Only sparse frames were delivered for inspection; other times remain unobserved",
        ])),
        "details": {
            **video_coverage.details,
            "duration_seconds": duration,
            "visual_inspection": "waiting_for_host",
            "frame_inspection": "waiting_for_host",
            "frame_count": len(visual_records),
            "frame_timestamps": [item["timestamp"] for item in visual_records],
            "downloaded_bytes": downloaded.get("downloaded_bytes"),
            "media_download_ms": downloaded.get("elapsed_ms"),
            "frame_pixels": frame_pixels,
        },
    })
    updated_usage = dict(response.usage.local)
    updated_usage.update({
        "video_downloaded_bytes": downloaded.get("downloaded_bytes"),
        "video_download_ms": downloaded.get("elapsed_ms"),
        "frame_count": len(visual_records),
        "frame_pixels": frame_pixels,
    })
    updated_response = response.model_copy(update={
        "material_id": material_id,
        "blocks": blocks,
        "resources": resources,
        "needs": needs,
        "execution_state": ExecutionState.WAITING_FOR_HOST,
        "result": ReadResult.NEEDS_HOST,
        "coverage": _replace_video_coverage(
            response.coverage.model_copy(update={
                "unresolved": [
                    note for note in response.coverage.unresolved
                    if note != _TRANSCRIPT_ONLY_VISUAL_GAP
                ],
            }),
            video_coverage,
            [{
                "modality": "video_frame",
                "start_seconds": min(item["timestamp"] for item in visual_records),
                "end_seconds": max(item["timestamp"] for item in visual_records) + 0.001,
            }],
        ),
        "usage": response.usage.model_copy(update={"local": updated_usage}),
    })
    if request.ocr_profile:
        updated_response = updated_response.model_copy(update={
            "coverage": updated_response.coverage.model_copy(update={
                "modalities": {
                    **updated_response.coverage.modalities,
                    "ocr": CoverageItem(
                        discovered=len(visual_records),
                        extracted=len(ocr_blocks),
                        returned=len(ocr_blocks),
                        extraction="complete" if not ocr_unresolved else "partial",
                        unresolved=ocr_unresolved,
                        details={
                            "profile": request.ocr_profile,
                            "language": ocr_language,
                            "timestamp_source": "parent_video_frame_locator",
                            "frame_timestamps": [item["timestamp"] for item in visual_records],
                        },
                    ),
                },
            }),
        })
    return updated_response


def _read_video_source(request: ReadRequest, source: dict) -> ReadResponse:
    if request.host_capabilities.video_input != "native":
        return _blocked(
            request,
            ErrorCode.MISSING_CAPABILITY,
            "The host must support native video input to inspect this direct video",
            action_required=True,
        )
    source_url = str(source["url"])
    if source.get("sensitive_url") or source.get("unsafe_handoff_url") or not _video_handoff_url_is_safe(source_url):
        return _blocked(
            request,
            ErrorCode.MISSING_CAPABILITY,
            "This media URL has signed or unknown query parameters and cannot be sent to the host model",
        )
    return _native_video_response(
        request, source_url, str(source["mime_type"]),
        HostDelivery(type="uri", uri=source_url), title=source.get("title"),
    )


def _native_lease_required(request: ReadRequest) -> ReadResponse:
    return _blocked(
        request, ErrorCode.MISSING_CAPABILITY,
        "Native platform video needs a temporary file. Use session retention or request frames.",
    )


def _native_file_response(request: ReadRequest, source_url: str, path: Path) -> ReadResponse:
    expires = _media_deadline_iso(path.parent)
    if not expires or "video" not in probe_media_streams(
        path, max_work_seconds=_remaining_work_seconds(request)
    ):
        raise MediaProcessingError("No leased video stream is available")
    return _native_video_response(
        request, _redact_url(source_url), mimetypes.guess_type(path.name)[0] or "video/mp4",
        HostDelivery(type="local_file", path=str(path)), expires_at=expires,
    )


def _native_platform_video(request: ReadRequest, source_url: str) -> ReadResponse:
    if request.retention.raw_media == "ephemeral" or MEDIA_RETENTION_SECONDS <= 0:
        return _native_lease_required(request)
    try:
        root = _material_root()
        with tempfile.TemporaryDirectory(dir=root) as staging:
            downloaded = _download_media(
                request, "video", source_url, staging, max_download_bytes=request.budget.max_download_bytes,
                max_work_seconds=_remaining_work_seconds(request),
            )
            path = Path(downloaded["path"])
            if path.is_symlink() or path.resolve().parent != Path(staging).resolve() or not path.is_file():
                raise MediaProcessingError("Invalid video download")
            if path.stat().st_size > request.budget.max_download_bytes:
                raise MediaBudgetExceeded("Video exceeds max_download_bytes")
            directory = Path(tempfile.mkdtemp(prefix="video-mat-", dir=root))
            ttl = min(request.retention.derived_ttl_seconds or MEDIA_RETENTION_SECONDS, MEDIA_RETENTION_SECONDS)
            _write_media_deadline(directory, ttl)
            try:
                return _native_file_response(request, source_url, path.replace(directory / path.name))
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise
    except (MediaBudgetExceeded, TimeoutError):
        return _blocked(request, ErrorCode.BUDGET_EXCEEDED, "Native video exceeded the download or time budget")
    except MediaCapabilityMissing:
        return _blocked(request, ErrorCode.MISSING_CAPABILITY, "Native platform video requires yt-dlp and FFprobe")
    except (MediaProcessingError, OSError):
        return _blocked(
            request, ErrorCode.SOURCE_UNAVAILABLE,
            "Could not obtain a single playable video. Try subtitles or frames if suitable.",
        )


def _native_video_response(
    request: ReadRequest, source_url: str, mime_type: str, delivery: HostDelivery,
    *, expires_at: str | None = None, title: str | None = None,
) -> ReadResponse:
    local_input = source_url.startswith("envoy-local-video:")
    resource_id = f"resource-{hashlib.sha256(source_url.encode()).hexdigest()[:16]}"
    source_revision = _url_basis_revision("video", source_url)
    material_id = _material_id(
        source_url, source_revision, request.session_id, request.request_id
    )
    block_id = "blk-video-0001"
    if request.retention.derived_ttl_seconds > 0:
        try:
            _store_material(material_id, {
                "source_kind": "video",
                "source_url": source_url,
                "source_revision": source_revision,
                "session_id": request.session_id,
                "text": "",
                "title_text": request.source.label or title or Path(urlparse(source_url).path).name or "Video",
                "visual_resources": [{
                    "resource_id": resource_id,
                    "source_block_id": block_id,
                    "source_url": source_url,
                }],
                "budget_state": {
                    "max_total_response_chars": request.budget.max_total_response_chars,
                    "max_total_response_tokens": request.budget.max_total_response_tokens,
                    "max_expansion_rounds": 0,
                    "returned_chars": 0,
                    "returned_tokens": 0,
                    "expansion_rounds": 0,
                    "returned_ranges": [],
                },
                "expires_at": time.time() + min(
                    request.retention.derived_ttl_seconds,
                    MATERIAL_TTL_SECONDS,
                ),
            })
        except OSError:
            pass
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=source_revision,
        execution_state=ExecutionState.WAITING_FOR_HOST,
        result=ReadResult.NEEDS_HOST,
        blocks=[MaterialBlock(
            id=block_id,
            kind=MaterialKind.VIDEO,
            content=VideoContent(
                type="video",
                resource_id=resource_id,
                alt_text=request.goal or request.source.label or title or "Source video",
                mime_type=mime_type,
            ),
            origin=MaterialOrigin.SOURCE_VIDEO,
            locator=WebLocator(
                type="web",
                source_url=source_url,
                block_id=block_id,
                quote=request.goal[:MAX_LOCATOR_QUOTE_CHARS] or "Video source",
            ),
            order=0,
        )],
        resources=[ResourceRef(
            resource_id=resource_id,
            mime_type=mime_type,
            delivery=delivery,
            expires_at=expires_at,
            delivery_evidence="unverified",
        )],
        needs=[Need(
            action_id="inspect-video-0001",
            type="inspect_video",
            purpose=request.goal or "Inspect the video",
            resource_ids=[resource_id],
            source_block_ids=[block_id],
            reason=(
                "Use the original user-selected file path. The local URI identifies the input only."
                if local_input else "Inspect the delivered video with the host video tool before answering."
            ),
            max_resources=1,
        )],
        coverage=Coverage(modalities={
            "video": CoverageItem(
                discovered=1,
                extracted=0,
                returned=1,
                delivered=1,
                extraction="unknown",
                unresolved=["Video interpretation is delegated to the host model"],
                details={
                    "mime_type": mime_type,
                    "processing": "host_native",
                },
            )
        }),
    )


def _read_video_media_url(request: ReadRequest, media_source: dict) -> ReadResponse:
    if request.host_capabilities.video_input == "native":
        return _read_video_source(request, media_source)
    media_url = str(media_source["url"])
    try:
        transcript_response = _read_video_asr(request, media_url)
        return _attach_video_frames(request, media_url, transcript_response)
    except MediaUnsafeAddress:
        return _blocked(
            request,
            ErrorCode.SOURCE_UNAVAILABLE,
            "Media extraction resolved a non-public network address",
        )
    except MediaNoSpeech as exc:
        if request.scope.include_visual:
            frame_base = _video_frame_base_response(
                request,
                media_url,
                request.source.label or "",
                None,
                [str(exc)],
            )
            return _attach_video_frames(request, media_url, frame_base)
        return _no_speech_partial(
            request,
            media_url,
            str(exc),
            title=str(media_source.get("title") or ""),
        )
    except MediaCapabilityMissing as exc:
        if request.scope.include_visual:
            frame_base = _video_frame_base_response(
                request,
                media_url,
                request.source.label or "",
                None,
                [f"Local speech extraction is unavailable ({exc})"],
            )
            return _attach_video_frames(request, media_url, frame_base)
        return _blocked(
            request,
            ErrorCode.MISSING_CAPABILITY,
            f"Direct video requires local ASR or a host native-video capability ({exc})",
            action_required=True,
        )
    except MediaBudgetExceeded as exc:
        return _blocked(request, ErrorCode.BUDGET_EXCEEDED, str(exc))
    except MediaProcessingError as exc:
        return _blocked(
            request,
            ErrorCode.NETWORK_ERROR,
            f"Direct video local processing failed ({exc})",
        )


_CHALLENGE_RETRY_DELAY_SECONDS = 1.0


def _fallback_min_chars(fallback: dict) -> int:
    """How short a public-endpoint answer may be before rendering beats it.

    A generic endpoint is only worth taking when it clearly beats the page, so
    the floor is high. A backend that owns the whole article (a package readme, a
    post that is genuinely short) declares its own floor instead.
    """

    try:
        declared = int(fallback.get("min_chars") or 0)
    except (TypeError, ValueError):
        declared = 0
    return declared if declared > 0 else _PUBLIC_API_FALLBACK_MIN_CHARS


_FEED_ALTERNATE_PAGE_CHARS = 300

# Douyin renders its caption from a signed JSON call after the shell loads, so the
# same URL answers with the caption one run and with the bare shell the next. When a
# video page comes back with only shell text, the page itself is still readable; one
# more browser pass is the difference between a caption and an empty answer.
_SHORT_VIDEO_RETRY_HOSTS = frozenset({"douyin.com", "www.douyin.com", "m.douyin.com"})
_SHORT_VIDEO_RETRY_CHARS = 400
_ALTERNATE_LINK = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_ALTERNATE_ATTR = re.compile(r"""([a-zA-Z:-]+)\s*=\s*["']([^"']*)["']""")


def _read_feed_alternate(
    request: ReadRequest, source_url: str, final_url: str, html: str
) -> ReadResponse | None:
    """Follow a page's declared RSS/Atom alternate when the page itself is thin.

    Many blogs and news sites ship a script-rendered index but also declare a
    feed in the head. Reading that feed recovers real items when the rendered
    page carries a menu and nothing else.
    """

    if not html:
        return None
    alternates: list[str] = []
    for tag in _ALTERNATE_LINK.findall(html[:200_000]):
        attrs = {name.lower(): value for name, value in _ALTERNATE_ATTR.findall(tag)}
        rel = attrs.get("rel", "").lower()
        kind = attrs.get("type", "").lower()
        href = attrs.get("href", "").strip()
        if "alternate" not in rel or not href:
            continue
        if not any(marker in kind for marker in ("rss", "atom", "xml")):
            continue
        alternates.append(urljoin(final_url, href))
    for alternate in alternates[:2]:
        if not _is_public_http_url(alternate, {}):
            continue
        try:
            feed = fetch_feed(
                alternate,
                max_work_seconds=min(
                    _remaining_work_seconds(request), _PUBLIC_API_FALLBACK_SECONDS
                ),
            )
        except Exception:  # noqa: BLE001 - an alternate must never fail a read
            continue
        if feed is None:
            continue
        return _public_api_fallback_response(
            request,
            source_url,
            {**feed, "backend": "feed_alternate"},
        )
    return None


def _public_api_fallback_response(
    request: ReadRequest, source_url: str, fallback: dict
) -> ReadResponse:
    """Answer from a site's own public endpoint instead of its rendered page.

    A few sites serve a browser shell and keep the readable text behind a public
    JSON API (a question body, a package readme). Reading that endpoint is both
    faster and more complete than parsing the shell, and the reply says which
    reader produced it so the evidence stays traceable.
    """

    title = _clean_text([str(fallback.get("title") or "")]) or source_url
    backend = str(fallback.get("backend") or "public_api")
    text = str(fallback.get("text") or "").strip()
    char_budget = _response_char_budget(request)
    truncated = len(text) > char_budget
    if truncated:
        text = text[:char_budget]
    source_revision = _content_revision(f"public-api:{backend}", text)
    material_id = _material_id(
        source_url, source_revision, request.session_id, request.request_id
    )
    blocks = [
        MaterialBlock(
            id="blk-title",
            kind=MaterialKind.HEADING,
            content=TextContent(type="text", text=title),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web",
                source_url=source_url,
                block_id="blk-title",
                quote=title[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            order=0,
        )
    ]
    if text:
        blocks.append(
            MaterialBlock(
                id="blk-body-0001",
                kind=MaterialKind.PARAGRAPH,
                content=TextContent(type="text", text=text),
                origin=MaterialOrigin.SOURCE_TEXT,
                locator=WebLocator(
                    type="web",
                    source_url=source_url,
                    block_id="blk-body-0001",
                    quote=text[:MAX_LOCATOR_QUOTE_CHARS],
                ),
                parent_id="blk-title",
                order=1,
            )
        )
    response = ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        material_id=material_id,
        source_revision=source_revision,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL if truncated else ReadResult.READY,
        blocks=blocks,
        coverage=Coverage(
            modalities={
                "text": CoverageItem(
                    discovered=1,
                    extracted=1,
                    returned=1 if text else 0,
                    extraction="partial" if truncated else ("complete" if text else "failed"),
                    unresolved=(
                        ["The endpoint returned more text than the response budget allowed"]
                        if truncated
                        else []
                    ),
                    details={
                        "reader": f"public_api:{backend}",
                        "backend": backend,
                        "total_chars": len(str(fallback.get("text") or "")),
                        "returned_chars": len(text),
                        "continuation_available": False,
                    },
                )
            }
        ),
    )

    if backend == "bilibili":
        return _video_metadata_only(response)
    return response


def _video_metadata_only(response: ReadResponse) -> ReadResponse:
    gap = "Only video page text was returned; the audio and frames were not inspected"
    coverage = response.coverage.model_copy(deep=True)
    if gap not in coverage.unresolved:
        coverage.unresolved.append(gap)
    coverage.modalities["video"] = CoverageItem(
        discovered=1, processed=0, returned=0, extraction="partial", unresolved=[gap],
        details={"metadata_only": True},
    )
    return response.model_copy(update={"result": ReadResult.PARTIAL, "coverage": coverage})


def _read_video_page_text(request: ReadRequest, source_url: str) -> ReadResponse | None:
    """Read a video page as plain text when no transcript path is available.

    A video page still carries the title, the description, chapters and links;
    blocking the whole read hides material the page itself published. This
    retries the page with the media route disabled and only keeps the result
    when it actually produced body text.
    """

    if request.scope.include_visual:
        return None
    if _SKIP_MEDIA_FIRST.get():
        return None
    token = _SKIP_MEDIA_FIRST.set(True)
    try:
        fallback = _read_public_page_once(request)
    except Exception:  # noqa: BLE001 - a failed fallback must not mask the block
        return None
    finally:
        _SKIP_MEDIA_FIRST.reset(token)
    if fallback.result not in {ReadResult.READY, ReadResult.PARTIAL}:
        return None
    body_chars = sum(
        len(block.content.text or "")
        for block in fallback.blocks
        if getattr(block.content, "text", None)
    )
    if body_chars < 200:
        return None
    fallback = fallback.model_copy(update={
        "errors": [
            *fallback.errors,
            ReadError(
                code=ErrorCode.MISSING_CAPABILITY,
                message=(
                    "No transcript is available for this video; the text below is the page itself"
                ),
                retryable=False,
                action_required=False,
            ),
        ],
    })
    return _video_metadata_only(fallback)


# Kept media is a short lease: long enough for the caller to inspect the file
# it just asked about, short enough that abandoned downloads are reclaimed
# within half an hour. Override with ENVOY_MEDIA_RETENTION_SECONDS.
def _media_retention_seconds() -> int:
    raw = os.environ.get("ENVOY_MEDIA_RETENTION_SECONDS", "").strip()
    if not raw:
        return 1800
    try:
        return max(0, min(int(float(raw)), 86_400))
    except ValueError:
        return 1800


MEDIA_RETENTION_SECONDS = _media_retention_seconds()


def _local_file_source_path(source_url: str | None) -> Path | None:
    """Return the local file this source URL names, or ``None`` for a remote read.

    ``envoy_read`` accepts ``source.url`` as an HTTP(S) URL or a local path, and
    local files are classified before public URL validation. This keeps a path from
    being resolved as a host name and reported as a proxy/DNS problem.
    """

    raw = str(source_url or "").strip()
    if not raw:
        return None
    if raw.startswith("file://"):
        parsed = urlparse(raw)
        if parsed.netloc not in ("", "localhost"):
            return None
        raw = unquote(parsed.path)
        if re.match(r"^/[A-Za-z]:", raw):
            # ``Path.as_uri()`` writes ``file:///C:/Users/...``: the path starts
            # with a slash that Windows does not carry. Dropping it keeps the
            # same URL working on both platforms.
            raw = raw[1:]
    elif "://" in raw:
        return None
    if not raw:
        return None
    candidate = Path(os.path.expanduser(raw))
    if not candidate.is_absolute():
        return None
    try:
        if candidate.is_file():
            return candidate
    except OSError:
        return None
    return None


def _write_media_deadline(directory: Path, ttl_seconds: int) -> None:
    """Record when this kept-media directory may be deleted.

    The deadline lives next to the file so ``envoy cache prune`` and a manual
    look at the directory agree, and so a media lease can expire long before
    the transcript material it belongs to.
    """

    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        pending = directory / ".expires.tmp"
        pending.write_text(f"{time.time() + ttl_seconds:.3f}", encoding="ascii", newline="")
        os.replace(pending, directory / ".expires")
    except OSError:
        pass


def _media_deadline(directory: Path) -> float | None:
    try:
        return float((directory / ".expires").read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def _media_deadline_iso(directory: Path) -> str | None:
    deadline = _media_deadline(directory)
    if deadline is None:
        return None
    return datetime.fromtimestamp(deadline, tz=timezone.utc).isoformat()


def _download_media(
    request: ReadRequest, kind: str, url: str, destination: str, *,
    max_download_bytes: int, max_work_seconds: int,
) -> dict:
    """Keep only yt-dlp checkpoints across reads, never completed files or page URLs."""
    download = download_audio_for_asr if kind == "audio" else download_video_for_frames
    limits = {"max_download_bytes": max_download_bytes, "max_work_seconds": max_work_seconds}
    ttl = min(request.retention.derived_ttl_seconds or MEDIA_RETENTION_SECONDS, MEDIA_RETENTION_SECONDS)
    if request.retention.raw_media == "ephemeral" or not ttl:
        return download(url, destination, **limits)

    root = _material_root()
    key = hashlib.sha256(f"{kind}\0{url}".encode()).hexdigest()
    directory = root / f"video-resume-{key}"
    work = directory / "work"
    # The worker may be killed at its deadline. The parent owns the lock and lease.
    try:
        with interprocess_file_lock(
            root / f".download-{key[:3]}.lock", max_wait_seconds=1,
            busy_message="Another task is downloading this media",
        ):
            if directory.is_symlink() or work.is_symlink():
                raise MediaProcessingError("Invalid download workspace")
            if directory.exists() and (_media_deadline(directory) or 0) <= time.time():
                shutil.rmtree(directory)
            directory.mkdir(mode=0o700, exist_ok=True)
            work.mkdir(mode=0o700, exist_ok=True)
            _write_media_deadline(directory, max_work_seconds + ttl)
            if not _media_deadline(directory):
                raise MediaProcessingError("Cannot set download expiry")
            _clean_download_work(work, max_download_bytes)
            try:
                result = download(url, str(work), **limits)
            except Exception:
                if _clean_download_work(work, max_download_bytes):
                    _write_media_deadline(directory, ttl)
                    pending = _DOWNLOAD_CHECKPOINTS.get()
                    if pending is not None:
                        pending[kind] = directory
                else:
                    shutil.rmtree(directory, ignore_errors=True)
                raise
            try:
                path = Path(result["path"])
                if path.parent.resolve() == work.resolve() and path.is_file():
                    result["path"] = str(shutil.move(str(path), str(Path(destination) / path.name)))
                return result
            finally:
                shutil.rmtree(directory, ignore_errors=True)
    except TimeoutError as exc:
        raise MediaBudgetExceeded("Download workspace busy or timed out") from exc
    except OSError as exc:
        raise MediaProcessingError("Could not stage the download") from exc


def _clean_download_work(work: Path, limit: int) -> bool:
    """Discard stale outputs, fragment scratch files and oversized partials."""
    size = 0
    partial = False
    for item in work.iterdir():
        if item.is_symlink() or not item.is_file() or item.stat().st_nlink != 1:
            raise MediaProcessingError("Invalid entry in download workspace")
        if item.suffix in {".part", ".ytdl"}:
            size += item.stat().st_size
            partial |= item.suffix == ".part" and item.stat().st_size > 0
        else:
            item.unlink()
    if not partial or size > limit:
        for item in work.iterdir():
            item.unlink()
        return False
    return True


def _reclaim_expired_media() -> None:
    """Delete kept-media directories whose lease ran out.

    Called after every read so that a caller who never runs
    ``envoy cache prune`` still leaves nothing behind for long. Reclaiming
    space must never fail a read, so every error is ignored.
    """

    try:
        root = _material_root()
    except (OSError, RuntimeError):
        return
    now = time.time()
    for directory in root.glob("video-*"):
        if directory.is_symlink():
            continue
        deadline = _media_deadline(directory)
        if deadline is None or now < deadline:
            continue
        shutil.rmtree(directory, ignore_errors=True)


def read_public_page(request: ReadRequest) -> ReadResponse:
    pending = {}
    token = _DOWNLOAD_CHECKPOINTS.set(pending)
    try:
        response = _read_public_page_dispatch(request)
    finally:
        _DOWNLOAD_CHECKPOINTS.reset(token)
        _reclaim_expired_media()
    checkpoints = {
        kind: _media_deadline_iso(directory) for kind, directory in pending.items()
        if (directory / "work").is_dir()
    }
    if checkpoints:
        video = response.coverage.modalities.setdefault("video", CoverageItem())
        video.details["download_checkpoints"] = checkpoints
    # A post is often a wrapper around the link the material actually lives at.
    # The links are recorded on the read, not fetched: following them is the
    # caller's next call, so one read still costs one read.
    from .outbound import annotate as _annotate_outbound_links

    return _annotate_outbound_links(response, str(request.source.url))


def _read_public_page_dispatch(request: ReadRequest) -> ReadResponse:
    local_path = _local_file_source_path(request.source.url)
    if local_path is not None:
        from .local_source import classify_local_source, read_local_document
        from .local_video import read_local_video_from_read_request

        decision = classify_local_source(local_path, explicit_kind=request.source.kind.value)
        if decision.kind in {"pdf", "office", "text"}:
            return read_local_document(request, local_path, decision.kind)
        if decision.kind == "unsupported":
            return _blocked(request, ErrorCode.UNSUPPORTED_SOURCE, decision.message)
        return read_local_video_from_read_request(request, local_path)
    token = _SHORT_PUBLIC_FALLBACK.set(None)
    video_token = _DEFERRED_VIDEO_FALLBACK.set(None)
    try:
        return _read_public_page_with_retries(request)
    finally:
        _DEFERRED_VIDEO_FALLBACK.reset(video_token)
        _SHORT_PUBLIC_FALLBACK.reset(token)


def _read_public_page_with_retries(request: ReadRequest) -> ReadResponse:
    response = _read_public_page_once(request)
    if any((e.details or {}).get("reader") in {"douyin_comment", "douyin_share", "tieba_comment", "weibo_comment"} for e in response.errors):
        return response
    for attempt in range(1, 2):
        if response.result != ReadResult.BLOCKED:
            break
        if not any(
            error.code
            in {ErrorCode.CHALLENGE_REQUIRED, ErrorCode.AUTH_REQUIRED}
            and error.action_required
            for error in response.errors
        ):
            break
        try:
            if _remaining_work_seconds(request) < 5:
                break
        except MediaBudgetExceeded:
            break
        time.sleep(_CHALLENGE_RETRY_DELAY_SECONDS)
        retried = _read_public_page_once(request)
        response = retried.model_copy(update={
            "errors": [
                error.model_copy(update={
                    "retryable": True,
                    "details": {
                        **(error.details or {}),
                        "internal_retry_attempts": attempt,
                    },
                })
                for error in retried.errors
            ],
        })
    deferred_video = _DEFERRED_VIDEO_FALLBACK.get()
    if deferred_video is not None and response.result == ReadResult.BLOCKED:
        rescued = _public_api_fallback_response(
            request, str(request.source.url), deferred_video
        )
        return rescued.model_copy(update={"errors": response.errors, "needs": response.needs})
    short_fallback = _SHORT_PUBLIC_FALLBACK.get()
    if (
        short_fallback is not None
        and response.result == ReadResult.BLOCKED
        and any(
            error.code in {ErrorCode.NETWORK_ERROR, ErrorCode.SOURCE_UNAVAILABLE}
            for error in response.errors
        )
    ):
        rescued = _public_api_fallback_response(
            request, str(request.source.url), short_fallback
        )
        unreachable = next(
            (
                error
                for error in response.errors
                if error.code in {ErrorCode.NETWORK_ERROR, ErrorCode.SOURCE_UNAVAILABLE}
            ),
            None,
        )
        coverage = rescued.coverage.model_copy(deep=True)
        for item in coverage.modalities.values():
            item.details = {
                **item.details,
                "page_unreachable": True,
                "page_unreachable_cause": unreachable.code.value if unreachable else None,
                "note": (
                    "The page itself could not be reached; this text is what the "
                    "site's public endpoint returned, and it is short"
                ),
            }
        return rescued.model_copy(update={"coverage": coverage})
    return _annotate_public_endpoint_failure(request, response)


def _annotate_public_endpoint_failure(
    request: ReadRequest, response: ReadResponse
) -> ReadResponse:
    """Attach a recorded public-endpoint failure without changing read semantics."""

    if response.result != ReadResult.BLOCKED or not response.errors:
        return response
    try:
        from .fallbacks import failure_for
        failure = failure_for(str(request.source.url))
    except Exception:  # noqa: BLE001 - diagnostics must never fail a read
        return response
    if failure is None:
        return response
    report = failure.as_dict()
    errors = []
    annotated = False
    for error in response.errors:
        if annotated or error.code not in {
            ErrorCode.NETWORK_ERROR,
            ErrorCode.SOURCE_UNAVAILABLE,
            ErrorCode.EMPTY_CONTENT,
        }:
            errors.append(error)
            continue
        errors.append(error.model_copy(update={
            "details": {**(error.details or {}), "public_endpoint_failure": report}
        }))
        annotated = True
    if not annotated:
        return response
    return response.model_copy(update={"errors": errors})


def _attach_github_material(
    request: ReadRequest, response: ReadResponse, material: dict
) -> ReadResponse:
    """Persist what a GitHub read returned so a later turn can continue it.

    The response carries the block view a caller cites; this record carries the
    continuous text those citations index by character offset, plus the commit
    the bytes were read at. A replay in another session can therefore prove it
    saw the same file, not just the same URL.
    """

    text = str(material.get("text") or "")
    if not text or response.material_id:
        return response
    if request.retention.derived_ttl_seconds <= 0:
        return response
    if len(text) > MAX_SEARCH_CACHE_CHARS:
        # Same ceiling the PDF and text paths use: cache what a later search can
        # actually serve, and let the caller re-read larger files directly.
        return response
    source_revision = str(response.source_revision or "")
    material_id = _material_id(
        str(request.source.url),
        source_revision,
        request.session_id,
        request.request_id,
    )
    delivered_all = str(getattr(response.result, "value", response.result)) == "complete"
    returned = len(text) if delivered_all else 0
    blocks = []
    for position, block in enumerate(response.blocks):
        blocks.append({
            "id": str(block.id),
            "content": {"type": "text", "text": _evidence_text(block.content)},
            "locator": _evidence_locator_dict(block.locator),
            "order": int(block.order or position),
        })
    payload = {
        **material,
        "blocks": blocks,
        "source_kind": "github",
        "source_url": str(request.source.url),
        "source_revision": source_revision,
        "session_id": request.session_id,
        "text": text,
        "budget_state": {
            "max_total_response_chars": request.budget.max_total_response_chars,
            "max_total_response_tokens": request.budget.max_total_response_tokens,
            "max_expansion_rounds": request.budget.max_expansion_rounds,
            "returned_chars": returned,
            "returned_tokens": 0,
            "expansion_rounds": 0,
            "returned_ranges": [[0, returned]] if returned else [],
        },
        "expires_at": time.time() + min(
            request.retention.derived_ttl_seconds,
            MATERIAL_TTL_SECONDS,
        ),
    }
    try:
        _store_material(material_id, payload, merge=False)
    except OSError:
        return response
    return response.model_copy(update={"material_id": material_id})


def _unverified_douyin_share(request):
    return _blocked(
        request, ErrorCode.SOURCE_UNAVAILABLE,
        "Could not identify the shared work. Provide a direct Douyin /video/ or /note/ link.",
        details={"reader": "douyin_share", "failure_kind": "target_unverified"},
    )


@_serialize_read_request
def _read_public_page_once(request: ReadRequest) -> ReadResponse:
    dns_cache: dict[str, str] = {}
    if is_creator_review(request.source.url):
        return _blocked(
            request, ErrorCode.UNSUPPORTED_SOURCE,
            "Creator dashboard identity cannot be verified. Confirm the account on the official site "
            "and use envoy plan with an authorized anonymized session export.",
            details={"reader": "creator_review", "support": "export_only", "foreground_fallback": False},
        )
    source_url = _resolve_short_video_url(request.source.url, dns_cache)
    browser_snapshot = None
    browser_snapshot_for_video = False
    if not _is_public_http_url(source_url, dns_cache):
        # The guard's verdict is cached by host, so this call reuses the same
        # lookup instead of resolving the name a second time.
        if _public_url_rejection(source_url, dns_cache) == DNS_FAILURE:
            return _blocked(
                request,
                ErrorCode.NETWORK_ERROR,
                "The host name does not resolve from this machine, so the source cannot be reached (DNS lookup failed)",
                details={"reader": "url_guard"},
            )
        note = ""
        host = (urlparse(source_url).hostname or "").rstrip(".").lower()
        try:
            ipaddress.ip_address(host)
        except ValueError:
            # A TUN proxy in fake-IP mode answers DNS with a placeholder from its
            # own pool and routes the connection by name. A refused name is worth
            # explaining even when that pool is not configured on this machine.
            note = (
                " (the host name resolves to a non-public address; a TUN proxy in "
                "fake-IP mode answers DNS with a placeholder from its own pool and "
                "routes the connection by name — if one is running here, list its "
                f"pool in {FAKE_IP_ENV_VAR}, the built-in default is {DEFAULT_FAKE_IP_RANGES})"
            )
        return _blocked(
            request,
            ErrorCode.SOURCE_UNAVAILABLE,
            "Only public HTTP(S) URLs are allowed" + note,
            details={"reader": "url_guard"},
        )
    if urlparse(request.source.url).hostname == "v.douyin.com":
        target = urlparse(source_url)
        if target.hostname == "v.douyin.com":
            page, error = _read_with_isolated_browser(request, source_url, dns_cache)
            if error:
                code = _browser_read_failure_code(error)
                return _blocked(
                    request, code, "Unable to verify the Douyin share target.",
                    action_required=code in {ErrorCode.CHALLENGE_REQUIRED, ErrorCode.AUTH_REQUIRED},
                    details=_browser_failure_details(error, {"reader": "douyin_share"}),
                )
            target = urlparse(page.url)
            source_url = page.url
        if target.hostname not in _SHORT_VIDEO_RETRY_HOSTS or not re.fullmatch(
            r"/(?:video|note)/[0-9]+/?", target.path
        ):
            return _unverified_douyin_share(request)
    locator = comments.resolved_target(request.source.url, source_url)
    if locator is None and request.goal:
        locator = comments.target(comments.discussion_url(source_url, request.goal))
    if locator is not None:
        return comments.read_comment(request, locator, dns_cache)
    source_path = urlparse(source_url).path.lower()
    if is_collection_url(source_url):
        return _blocked(
            request,
            ErrorCode.UNSUPPORTED_SOURCE,
            "This link selects a set of items, not one. "
            "Pass the link of a single item (one video or post), or enumerate the "
            "set with envoy_discover on the collection or the creator's page",
            details={"reader": "collection_guard"},
        )
    if not request.scope.include_visual:
        # GitHub repository pages, file views (with line ranges), commits, pull
        # requests and issues are structured data. The REST API returns the tree,
        # the bytes and the diff directly; booting a browser for them costs a
        # process and still yields only a rendered page title.
        from .github_source import read_github_source

        github_material: dict = {}
        github_response = read_github_source(
            request, source_url=source_url, material_sink=github_material
        )
        if github_response is not None:
            if github_material:
                return _attach_github_material(request, github_response, github_material)
            return github_response
    direct_video_path = source_path.endswith(DIRECT_VIDEO_SUFFIXES)
    direct_douyin_note = (
        urlparse(source_url).hostname in {"douyin.com", "www.douyin.com"}
        and bool(re.match(r"^/note/[^/]+", source_path))
    )
    direct_xhs_note = classify_public_url(source_url) in {
        "xiaohongshu_note", "xiaohongshu_share",
    }
    native = request.host_capabilities.video_input == "native"
    media_first = _should_read_media_first(
        source_url, request.scope.include_visual or (native and request.source.kind.value == "video")
    )
    if not request.scope.include_visual and looks_like_feed_url(source_url):
        try:
            feed = fetch_feed(
                source_url,
                max_work_seconds=min(
                    _remaining_work_seconds(request), _PUBLIC_API_FALLBACK_SECONDS
                ),
            )
        except Exception:  # noqa: BLE001 - a feed probe must never fail a read
            feed = None
        if feed is not None:
            return _public_api_fallback_response(request, source_url, feed)

    if not native and not request.scope.include_visual:
        try:
            fallback = public_api_fallback(
                source_url,
                goal=request.goal,
                max_work_seconds=min(
                    _remaining_work_seconds(request), _PUBLIC_API_FALLBACK_SECONDS
                ),
            )
        except Exception:  # noqa: BLE001 - a fallback must never fail a read
            fallback = None
        if fallback is not None:
            if len(str(fallback.get("text") or "")) >= _fallback_min_chars(fallback):
                # A video page has a transcript behind the description. Take the
                # description only when subtitles and ASR both come up empty.
                prefers_media = (
                    media_first
                    and has_specialized_extractor(source_url)
                    and not direct_video_path
                    and not direct_douyin_note
                    and not direct_xhs_note
                )
                if prefers_media:
                    _DEFERRED_VIDEO_FALLBACK.set(fallback)
                else:
                    return _public_api_fallback_response(request, source_url, fallback)
            else:
                _SHORT_PUBLIC_FALLBACK.set(fallback)

    # Douyin exposes the selected source on the detail player. Subtitle
    # discovery can spend the frame budget before the player is even loaded.
    douyin_player = (
        (native or (
            request.scope.include_visual
            and request.host_capabilities.video_input == "frames"
            and request.host_capabilities.image_input == ImageInputCapability.LOCAL_FILE
        ))
        and urlparse(source_url).hostname in _SHORT_VIDEO_RETRY_HOSTS
        and bool(re.fullmatch(r"/video/\d+/?", source_path))
    )
    if douyin_player:
        page, browser_error = _read_with_isolated_browser(request, source_url, dns_cache)
        if page is not None and _http_media_candidates(page.page_video_urls):
            browser_snapshot = page
            browser_snapshot_for_video = True
        elif native:
            if browser_error is not None:
                code = _browser_read_failure_code(browser_error)
                return _blocked(
                    request, code, "The browser could not open the requested video",
                    action_required=code in {ErrorCode.CHALLENGE_REQUIRED, ErrorCode.AUTH_REQUIRED},
                    details=_browser_failure_details(browser_error),
                )
            return _blocked(request, ErrorCode.SOURCE_UNAVAILABLE, "No video bound to the requested player")

    if (
        browser_snapshot is None
        and not direct_video_path
        and not direct_douyin_note
        and not direct_xhs_note
        and has_specialized_extractor(source_url)
        and media_first
    ):
        if native:
            return _native_platform_video(request, source_url)
        subtitle_result = extract_public_subtitles(
            source_url,
            preferred_language=request.video_subtitle_language,
            max_download_bytes=request.budget.max_download_bytes,
            # Subtitle discovery is the cheap leg of a video read. A site whose
            # extractor answers slowly (signed APIs, anti-bot handshakes) must
            # not consume the whole budget before the page fallback runs; the
            # deep media budget belongs to ASR, which the caller opts into.
            max_work_seconds=min(_remaining_work_seconds(request), _SUBTITLE_PHASE_SECONDS),
            public_url_validator=lambda url: _is_public_http_url(url, dns_cache),
        )
        if subtitle_result.get("status") == "ready":
            transcript_response = _video_subtitle_response(request, source_url, subtitle_result)
            return _attach_video_frames(request, source_url, transcript_response)
        if subtitle_result.get("status") == "unsafe_target":
            return _blocked(
                request,
                ErrorCode.SOURCE_UNAVAILABLE,
                "Media extractor resolved a non-public network address",
            )
        if subtitle_result.get("status") not in {"not_single_video", "extractor_unavailable"}:
            status = str(subtitle_result.get("status") or "failed")
            message = str(subtitle_result.get("error") or "")
            subtitle_login_required = bool(subtitle_result.get("login_required")) or (
                status == "subtitle_login_required"
            )
            # Only a refused page is a cookie wall. A subtitle track the site
            # withholds from anonymous readers (Bilibili's need_login_subtitle)
            # is a narrower fact: the video itself was resolved, and telling the
            # user the source needs cookies would be wrong advice.
            page_access_refused = (
                not subtitle_login_required and _looks_like_page_access_failure(message)
            )
            source_host = urlparse(source_url).hostname or ""
            tiktok_response_unrecognized = (
                (source_host == "tiktok.com" or source_host.endswith(".tiktok.com"))
                and "unexpected response from webpage request" in message.lower()
            )
            browser_snapshot = None
            browser_snapshot_for_video = False
            if page_access_refused or tiktok_response_unrecognized:
                browser_snapshot, browser_error = _read_with_isolated_browser(
                    request,
                    source_url,
                    dns_cache,
                )
                if browser_snapshot is not None:
                    browser_snapshot_for_video = _browser_page_has_video(
                        browser_snapshot,
                        request.source.kind.value,
                    )
                else:
                    observed = _browser_failure_details(browser_error)
                    error_code = _browser_read_failure_code(browser_error)
                    auth_failure = error_code == ErrorCode.CHALLENGE_REQUIRED or (
                        page_access_refused and error_code == ErrorCode.AUTH_REQUIRED
                    )
                    can_sign_in = (
                        auth_failure and observed.get("failure_kind") not in _SESSION_CANNOT_FIX
                    )
                    if can_sign_in:
                        observed["needs_user_action"] = _login_user_action(
                            source_url, kind="cookies_required"
                        )
                    if (
                        page_access_refused or can_sign_in
                        or observed.get("failure_kind") == diagnosis.SOURCE_BLOCKED
                    ):
                        return _blocked(
                            request,
                            error_code,
                            f"Public subtitle extraction failed ({message or status}). "
                            f"{browser_error or 'Envoy could not read the page in its isolated browser.'}",
                            action_required=can_sign_in,
                            details=observed,
                        )
            if browser_snapshot is None:
                try:
                    transcript_response = _read_video_asr(request, source_url)
                    return _attach_video_frames(request, source_url, transcript_response)
                except MediaUnsafeAddress:
                    return _blocked(
                        request,
                        ErrorCode.SOURCE_UNAVAILABLE,
                        "Media extraction resolved a non-public network address",
                    )
                except MediaNoSpeech as exc:
                    if request.scope.include_visual:
                        frame_base = _video_frame_base_response(
                            request,
                            source_url,
                            str(subtitle_result.get("title") or ""),
                            subtitle_result.get("duration"),
                            [str(exc)],
                        )
                        return _attach_video_frames(request, source_url, frame_base)
                    return _no_speech_partial(
                        request,
                        source_url,
                        str(exc),
                        title=str(subtitle_result.get("title") or ""),
                        duration=subtitle_result.get("duration"),
                    )
                except MediaCapabilityMissing as exc:
                    if request.scope.include_visual:
                        frame_base = _video_frame_base_response(
                            request,
                            source_url,
                            str(subtitle_result.get("title") or ""),
                            subtitle_result.get("duration"),
                            [f"No transcript is available ({exc})"],
                            errors=[ReadError(
                                code=ErrorCode.EMPTY_CONTENT,
                                message=f"No transcript is available ({exc})",
                                details={
                                    "stage": "speech_extraction",
                                    "reason": str(exc),
                                },
                            )],
                            details={"speech_extraction": "no_speech"},
                        )
                        return _attach_video_frames(request, source_url, frame_base)
                    if subtitle_login_required:
                        subtitle_state = (
                            "The site serves this video's subtitle tracks only to "
                            "signed-in accounts, so no public transcript exists"
                        )
                    elif status == "no_subtitles":
                        subtitle_state = "No public subtitle track is available"
                    else:
                        subtitle_state = "Public subtitle extraction failed"
                    page_text = _read_video_page_text(request, source_url)
                    if page_text is not None:
                        return page_text
                    blocked_details = {
                        "subtitle_status": status,
                        "subtitle_login_required": subtitle_login_required,
                    }
                    if subtitle_login_required:
                        blocked_details["needs_user_action"] = _login_user_action(
                            source_url,
                            kind="subtitle_login_required",
                        )
                    return _blocked(
                        request,
                        ErrorCode.MISSING_CAPABILITY,
                        f"{subtitle_state}; {exc}",
                        action_required=True,
                        details=blocked_details,
                    )
                except MediaBudgetExceeded as exc:
                    return _blocked(request, ErrorCode.BUDGET_EXCEEDED, str(exc))
                except MediaProcessingError as exc:
                    if request.scope.include_visual:
                        frame_base = _video_frame_base_response(
                            request,
                            source_url,
                            str(subtitle_result.get("title") or ""),
                            subtitle_result.get("duration"),
                            [f"Local speech extraction failed ({exc})"],
                            errors=[ReadError(
                                code=ErrorCode.NETWORK_ERROR,
                                message=f"Local speech extraction failed ({exc})",
                                retryable=True,
                                details={
                                    "stage": "speech_extraction",
                                    "reason": str(exc),
                                },
                            )],
                            details={"speech_extraction": "failed"},
                        )
                        return _attach_video_frames(request, source_url, frame_base)
                    subtitle_message = message or status
                    if subtitle_login_required:
                        subtitle_message = (
                            "subtitle tracks need a signed-in session; the public "
                            "video itself was resolved"
                        )
                    return _blocked(
                        request,
                        ErrorCode.NETWORK_ERROR,
                        f"Public subtitle extraction failed ({subtitle_message}); local ASR failed ({exc})",
                    )
    if request.source.kind.value == "image" or source_path.endswith(IMAGE_SUFFIXES):
        try:
            return _read_image_source(request, source_url, dns_cache)
        except PublicPageError as exc:
            return _blocked(
                request,
                exc.code,
                str(exc),
                action_required=exc.code == ErrorCode.MISSING_CAPABILITY,
            )
        except httpx.HTTPError as exc:
            return _blocked(
                request,
                ErrorCode.NETWORK_ERROR,
                f"Image request failed ({type(exc).__name__}) for {_redact_url(source_url)}",
            )
    if request.source.kind.value == "document" or source_path.endswith(".pdf"):
        try:
            return _read_pdf_source(request, source_url, dns_cache)
        except PublicPageError as exc:
            return _blocked(
                request,
                exc.code,
                str(exc),
                action_required=exc.code == ErrorCode.MISSING_CAPABILITY,
            )
        except httpx.HTTPError as exc:
            return _blocked(
                request,
                ErrorCode.NETWORK_ERROR,
                f"PDF request failed ({type(exc).__name__}) for {_redact_url(source_url)}",
            )
    if direct_video_path:
        mime_type = mimetypes.guess_type(source_path)[0] or "video/octet-stream"
        return _read_video_media_url(request, {
            "url": source_url,
            "mime_type": mime_type,
        })
    if request.source.kind.value not in {"auto", "article", "video"}:
        return _blocked(request, ErrorCode.UNSUPPORTED_SOURCE, "The independent Skill currently reads public HTML pages")
    fetch_stats: dict[str, str] = {}
    try:
        browser_error = None
        browser_attempted = browser_snapshot is not None
        platform_retry_used = False
        browser_used = browser_snapshot is not None
        if browser_snapshot is not None:
            final_url, html = browser_snapshot.url, browser_snapshot.html
        else:
            try:
                final_url, html = _fetch_html(
                    share_export_url(source_url),
                    min(MAX_HTML_BYTES, request.budget.max_download_bytes or MAX_HTML_BYTES),
                    dns_cache,
                    stats=fetch_stats,
                )
            except DetectedPDF as detected_pdf:
                return _parse_pdf_source(
                    request, _with_source_url(detected_pdf.source, source_url)
                )
            except DetectedOffice as detected_office:
                return _parse_office_source(
                    request, _with_source_url(detected_office.source, source_url)
                )
            except DetectedText as detected_text:
                return _parse_text_source(
                    request, _with_source_url(detected_text.source, source_url)
                )
            except DetectedImage:
                if request.host_capabilities.image_input.value != "uri":
                    return _blocked(
                        request,
                        ErrorCode.MISSING_CAPABILITY,
                        "The host must support URI image input to inspect this image source",
                        action_required=True,
                    )
                return _read_image_source(request, source_url, dns_cache)
            except DetectedMedia as detected_media:
                if detected_media.source["mime_type"].startswith("video/"):
                    return _read_video_media_url(request, detected_media.source)
                return _blocked(
                    request,
                    ErrorCode.MISSING_CAPABILITY,
                    f"Standalone media extraction is unavailable for {detected_media.source['mime_type']}",
                )
            except PublicPageError as exc:
                use_browser_fallback = (
                    exc.code == ErrorCode.NETWORK_ERROR
                    and classify_public_url(source_url)
                    in {"xiaohongshu_note", "xiaohongshu_share"}
                )
                if exc.code != ErrorCode.AUTH_REQUIRED and not use_browser_fallback:
                    raise
                browser_page, browser_error = _read_with_isolated_browser(
                    request,
                    source_url,
                    dns_cache,
                )
                browser_attempted = True
                if browser_page is None:
                    observed = _browser_failure_details(browser_error)
                    if observed.get("failure_kind") == diagnosis.LOGIN_REQUIRED:
                        # The link redirected to the site's own sign-in route,
                        # which is what "unreadable" meant here; the static
                        # fetch's network error was only the symptom. Reporting
                        # the symptom sends the host after the wrong fix.
                        return _blocked(
                            request,
                            ErrorCode.CHALLENGE_REQUIRED,
                            f"{exc}. {browser_error}",
                            action_required=True,
                            details=observed,
                        )
                    if use_browser_fallback:
                        raise exc
                    return _blocked(
                        request,
                        _browser_read_failure_code(browser_error),
                        f"{exc}. {browser_error or 'The isolated browser could not read the page.'}",
                        action_required=True,
                        details=observed,
                    )
                browser_used = True
                final_url, html = browser_page.url, browser_page.html
                browser_snapshot = browser_page
                browser_snapshot_for_video = (
                    _browser_page_has_video(browser_page, request.source.kind.value)
                )
        if (
            browser_snapshot is None
            and (
                request.source.kind.value == "video"
                or _url_is_video_page(final_url)
                or is_platform_page(final_url)
            )
        ):
            browser_page, browser_error = _read_with_isolated_browser(
                request,
                final_url,
                dns_cache,
            )
            browser_attempted = True
            if browser_page is not None:
                browser_used = True
                final_url, html = browser_page.url, browser_page.html
                browser_snapshot = browser_page
                browser_snapshot_for_video = _browser_page_has_video(
                    browser_page,
                    request.source.kind.value,
                )
            else:
                browser_snapshot_for_video = (
                    request.source.kind.value == "video"
                    or _url_is_video_page(final_url)
                )
        parser = _PageParser()
        parser.feed(html)
        title = _clean_text(parser.title_parts) or final_url
        source_text_truncated = _source_text_was_truncated(parser.text_parts)
        text = _clean_text(parser.text_parts)
        if _looks_like_missing_page(title, text):
            return _blocked(
                request,
                ErrorCode.SOURCE_UNAVAILABLE,
                "The source page no longer exists or is not publicly viewable; "
                "the platform returned its own error page instead of content.",
                details={"diagnosis": "source_not_found"},
            )
        if (
            _looks_like_login_wall(title, text)
            and not browser_attempted
            and is_marketplace_page(str(source_url or ""))
        ):
            # A marketplace sign-in is usually a layer over a page the site will
            # still render: Taobao and JD both draw the form on top of the
            # content and leave it reachable once something closes it. The
            # isolated browser is what closes it (dismissal, then a full-viewport
            # strip), so ask it before deciding a human has to sign in.
            browser_page, browser_error = _read_with_isolated_browser(
                request,
                source_url,
                dns_cache,
            )
            browser_attempted = True
            if browser_page is not None:
                browser_used = True
                final_url, html = browser_page.url, browser_page.html
                browser_snapshot = browser_page
                browser_snapshot_for_video = _browser_page_has_video(
                    browser_page,
                    request.source.kind.value,
                )
                parser = _PageParser()
                parser.feed(html)
                title = _clean_text(parser.title_parts) or final_url
                source_text_truncated = _source_text_was_truncated(parser.text_parts)
                text = _clean_text(parser.text_parts)
        if (
            _looks_like_login_wall(title, text)
            and _looks_like_login_form(title, text)
            and not browser_attempted
            and not _looks_like_access_challenge(title, text)
            and not _looks_like_machine_error_payload(text)
        ):
            # Booting the isolated browser here only ever shows the same wall,
            # so fail fast and hand the sign-in back to the user (85.9s -> ~2s
            # on https://mp.weixin.qq.com/, whose landing page is a login form).
            return _blocked(
                request,
                ErrorCode.AUTH_REQUIRED,
                "The source returned a sign-in wall instead of its content",
                action_required=True,
                details={"reader": "static_http"},
            )
        if _looks_like_access_challenge(title, text) or _looks_like_machine_error_payload(text):
            if not browser_attempted:
                browser_page, browser_error = _read_with_isolated_browser(
                    request,
                    source_url,
                    dns_cache,
                )
                browser_attempted = True
                if browser_page is not None:
                    browser_used = True
                    final_url, html = browser_page.url, browser_page.html
                    browser_snapshot = browser_page
                    browser_snapshot_for_video = (
                        _browser_page_has_video(browser_page, request.source.kind.value)
                    )
                    parser = _PageParser()
                    parser.feed(html)
                    title = _clean_text(parser.title_parts) or final_url
                    source_text_truncated = _source_text_was_truncated(parser.text_parts)
                    text = _clean_text(parser.text_parts)
        if _looks_like_access_challenge(
            title, text
        ) and _challenge_suggests_egress_issue(title, text):
            fallback_proxy = explicit_proxy() or detected_proxy()
            if fallback_proxy:
                print(
                    "Envoy retried the source through a proxy after the network "
                    "exit was blocked.",
                    file=sys.stderr,
                    flush=True,
                )
                proxy_page, _proxy_error = _read_with_isolated_browser(
                    request,
                    source_url,
                    dns_cache,
                    only_proxy=True,
                )
                browser_attempted = True
                if proxy_page is not None:
                    final_url, html = proxy_page.url, proxy_page.html
                    browser_snapshot = proxy_page
                    browser_used = True
                    browser_snapshot_for_video = _browser_page_has_video(
                        proxy_page,
                        request.source.kind.value,
                    )
                    parser = _PageParser()
                    parser.feed(html)
                    title = _clean_text(parser.title_parts) or final_url
                    source_text_truncated = _source_text_was_truncated(
                        parser.text_parts
                    )
                    text = _clean_text(parser.text_parts)
                    browser_error = None
        marketplace_notice = _challenge_suggests_marketplace_block(
            final_url, title, text, headings=parser.headings,
        )
        landing = urlparse(final_url)
        landing_host = landing.hostname or ""
        goofish_shell = (
            (landing_host == "goofish.com" or landing_host.endswith(".goofish.com"))
            and landing.path.rstrip("/") == "/item"
            and title == "闲鱼 - 闲不住？上闲鱼！"
            and not parser.headings
            and len(text) < _THIN_PLATFORM_PAGE_CHARS
            and " ".join(text.split()).startswith("登录 搜索 消息 ")
            and "猜你喜欢" in text
        )
        if marketplace_notice or goofish_shell:
            return _blocked(
                request,
                ErrorCode.CHALLENGE_REQUIRED if marketplace_notice else ErrorCode.SOURCE_UNAVAILABLE,
                (
                    "The marketplace showed an access restriction instead of the requested listing."
                    if marketplace_notice
                    else "The Goofish item page only returned site navigation and recommendations."
                ),
                details=_browser_failure_details(
                    browser_error,
                    {
                        "failure_kind": diagnosis.SOURCE_BLOCKED if marketplace_notice else diagnosis.SOURCE_UNAVAILABLE,
                        "final_url": _redact_url(landing._replace(query="").geturl()),
                        "final_page_kind": "marketplace_access_notice" if marketplace_notice else "marketplace_shell",
                        "browser_attempted": browser_attempted,
                        "reader": "isolated_chromium" if browser_used else "static_http",
                    },
                ),
                page=browser_snapshot,
            )
        if _looks_like_access_challenge(title, text) or _looks_like_machine_error_payload(text):
            # A rate limit and a sign-in wall both arrive as a page that is not
            # the source, but only one of them yields to a session: offering a
            # sign-in after "too many requests" spends the one step the host can
            # take and the next read reports the same refusal.
            if _challenge_suggests_egress_issue(title, text):
                return _blocked(
                    request,
                    _blocked_challenge_code(browser_error),
                    "The source's edge refused this visit instead of serving the page: "
                    "it was rate limited or flagged as automated traffic. "
                    f"{browser_error or 'Retrying later or from a different network exit usually works.'}",
                    action_required=True,
                    details=_browser_failure_details(
                        browser_error, {"failure_kind": diagnosis.SOURCE_BLOCKED}
                    ),
                    page=browser_snapshot,
                )
            return _blocked(
                request,
                _blocked_challenge_code(browser_error),
                "The page still requires login or security verification. "
                f"{browser_error or 'Complete the action in Envoy’s isolated browser and retry.'}",
                action_required=True,
                details=_browser_failure_details(
                    browser_error, {"failure_kind": diagnosis.LOGIN_REQUIRED}
                ),
                page=browser_snapshot,
            )
        if not request.scope.include_visual and len(text.strip()) < _FEED_ALTERNATE_PAGE_CHARS:
            feed_page = _read_feed_alternate(request, source_url, final_url, html)
            if feed_page is not None:
                return feed_page

        if len(text) < 20 and not parser.images and not parser.video_urls:
            if not browser_attempted:
                browser_page, browser_error = _read_with_isolated_browser(
                    request,
                    source_url,
                    dns_cache,
                )
                browser_attempted = True
                if browser_page is not None:
                    browser_used = True
                    final_url, html = browser_page.url, browser_page.html
                    browser_snapshot = browser_page
                    browser_snapshot_for_video = (
                        _browser_page_has_video(browser_page, request.source.kind.value)
                    )
                    parser = _PageParser()
                    parser.feed(html)
                    title = _clean_text(parser.title_parts) or final_url
                    source_text_truncated = _source_text_was_truncated(parser.text_parts)
                    text = _clean_text(parser.text_parts)
            if _looks_like_access_challenge(title, text) or _looks_like_machine_error_payload(text):
                return _blocked(
                    request,
                    _blocked_challenge_code(browser_error),
                    "The page still requires login or security verification. "
                    f"{browser_error or 'Complete the action in Envoy’s isolated browser and retry.'}",
                    action_required=True,
                    page=browser_snapshot,
                )
            if isinstance(browser_error, Exception):
                failure_code = _browser_read_failure_code(browser_error)
                observed = _browser_failure_details(browser_error)
                if observed.get("failure_kind") == diagnosis.LOGIN_REQUIRED:
                    # The browser saw the site's sign-in page; the transport
                    # error code alone would send the host to fix the network.
                    failure_code = ErrorCode.CHALLENGE_REQUIRED
                return _blocked(
                    request,
                    failure_code,
                    str(browser_error),
                    action_required=failure_code in {
                        ErrorCode.CHALLENGE_REQUIRED,
                        ErrorCode.AUTH_REQUIRED,
                    },
                    details=observed,
                )
            if len(text) < 20 and not parser.images and not parser.video_urls:
                if browser_attempted and browser_error is None:
                    browser_error = "The isolated browser returned no readable page content."
                detail = f" Browser fallback: {browser_error}" if browser_error else ""
                # A platform page that yields an empty shell anonymously is
                # usually script-rendered behind a session cookie, not empty.
                # Reporting only "no text" leaves the host with no next step, so
                # name the likely cause and carry the sign-in path with it.
                if is_platform_page(str(request.source.url or "")) or is_platform_page(final_url):
                    host = (urlparse(final_url).hostname or "").replace("www.", "")
                    return _blocked(
                        request,
                        ErrorCode.EMPTY_CONTENT,
                        f"{host or 'This platform'} served an empty shell instead of the "
                        f"page: it renders its body only for a signed-in session.{detail}",
                        action_required=True,
                        details={"needs_user_action": _login_user_action(final_url)},
                        page=browser_snapshot,
                    )
                return _blocked(
                    request,
                    ErrorCode.EMPTY_CONTENT,
                    f"No readable public HTML text was found.{detail}",
                )
        short_video_host = (urlparse(final_url).hostname or "").lower()
        if (
            platform_retry_used is False
            and short_video_host in _SHORT_VIDEO_RETRY_HOSTS
            and not request.scope.include_visual
            and len(text.strip()) < _SHORT_VIDEO_RETRY_CHARS
            and not parser.images
        ):
            platform_retry_used = True
            retry_page, retry_error = _read_with_isolated_browser(
                request,
                final_url,
                dns_cache,
            )
            if retry_page is not None:
                browser_used = True
                final_url, html = retry_page.url, retry_page.html
                browser_snapshot = retry_page
                browser_snapshot_for_video = _browser_page_has_video(
                    retry_page,
                    request.source.kind.value,
                )
                parser = _PageParser()
                parser.feed(html)
                title = _clean_text(parser.title_parts) or final_url
                source_text_truncated = _source_text_was_truncated(parser.text_parts)
                text = _clean_text(parser.text_parts)
            elif retry_error is not None and browser_error is None:
                browser_error = retry_error
        if urlparse(request.source.url).hostname == "v.douyin.com" and (
            urlparse(final_url).hostname not in _SHORT_VIDEO_RETRY_HOSTS
            or urlparse(final_url).path.rstrip("/") != urlparse(source_url).path.rstrip("/")
        ):
            return _unverified_douyin_share(request)
        safe_source_url = _redact_url(final_url)
        image_note_page = (
            urlparse(final_url).hostname in {"douyin.com", "www.douyin.com"}
            and bool(re.match(
                r"^/note/[^/]+",
                urlparse(final_url).path,
                re.IGNORECASE,
            ))
        ) or classify_public_url(final_url) in {
            "xiaohongshu_note", "xiaohongshu_share",
        }
        image_note_total: int | None = None
        unbound_note_video = False
        detail = re.fullmatch(r"/video/([0-9]+)/?", urlparse(source_url).path)
        douyin_detail = bool(detail and urlparse(source_url).hostname in _SHORT_VIDEO_RETRY_HOSTS)
        unbound_detail = False
        if douyin_detail:
            if (urlparse(final_url).hostname not in _SHORT_VIDEO_RETRY_HOSTS
                    or urlparse(final_url).path.rstrip("/") != urlparse(source_url).path.rstrip("/")):
                return _unverified_douyin_share(request)
            scoped = _DouyinDetailParser(detail[1])
            scoped.feed(html)
            if scoped.matches == 1 and not scoped.stack:
                parser = scoped
            elif (scoped.matches or parser.headings or parser.links or "data-aweme-id" in html
                  or "推荐视频" in text.splitlines() or "video-detail" in html):
                # Preserve the page title, never a feed of unrelated works.
                parser = _PageParser()
                unbound_detail = True
            parser.images = []
            parser.headings = [h for h in parser.headings if h["text"].strip() != title]
            text = _clean_text([part for part in parser.text_parts if part.strip() != title])
            source_text_truncated = _source_text_was_truncated(parser.text_parts)
        if image_note_page:
            if classify_public_url(final_url) in {
                "xiaohongshu_note", "xiaohongshu_share",
            }:
                parser.images, image_note_total = extract_xhs_note_images(
                    html,
                    final_url,
                )
                unbound_note_video = bool(
                    parser.video_urls
                    or (browser_snapshot and browser_snapshot.page_video_urls)
                )
                # XHS recommendation media is not evidence for the requested note.
                parser.video_urls = []
                browser_snapshot_for_video = False
            else:
                # A related-work rail can contain unrelated durations and captions.
                if "发布时间：" in text:
                    before, marker, after = text.partition("发布时间：")
                    text = before + marker + re.split(r"(?m)^相关推荐$", after, maxsplit=1)[0].rstrip()
                parser.images, image_note_total = extract_douyin_note_gallery(
                    html,
                    final_url,
                )
        title_block = MaterialBlock(
            id="blk-title",
            kind=MaterialKind.HEADING,
            content=TextContent(type="text", text=title),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web",
                source_url=safe_source_url,
                block_id="blk-title",
                quote=title[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            order=0,
        )
        heading_blocks = _page_heading_blocks(parser, safe_source_url)
        if image_note_page and len(heading_blocks) > 1:
            # A gallery post's headings are the recommendation feed, not the
            # post; keep the post caption (the first one) and drop the rest.
            heading_blocks = heading_blocks[:1]
        page_links, page_links_truncated = _page_structured_links(parser, final_url)
        visual_budget = max(0, request.budget.max_visual_inputs)
        goal_terms = _goal_terms(request.goal)
        raw_image_candidates = [
            {
                **image,
                "score": _goal_score(f"{image.get('alt', '')} {image.get('url', '')}", goal_terms),
                "source_index": index,
            }
            for index, image in enumerate(parser.images)
        ]
        ui_images_excluded = sum(
            _is_probable_ui_image(item) and int(item["score"]) == 0
            for item in raw_image_candidates
        )
        image_candidates = [
            item for item in raw_image_candidates
            if not _is_probable_ui_image(item) or int(item["score"]) > 0
        ]
        if goal_terms and not image_note_page:
            image_candidates.sort(key=lambda item: (
                -int(item["score"]),
                _is_probable_ui_image(item),
                int(item["source_index"]),
            ))
        elif not image_note_page:
            image_candidates.sort(key=lambda item: (
                _is_probable_ui_image(item),
                int(item["source_index"]),
            ))
        safe_image_catalog, skipped_sensitive_images = _safe_visual_candidates(
            image_candidates,
            final_url,
            dns_cache,
        )
        safe_images = safe_image_catalog[:visual_budget]
        selected_images = [item["image"] for item in safe_images]
        budget_omissions = len(safe_image_catalog) - len(safe_images)
        unavailable = len(image_candidates) - skipped_sensitive_images - len(safe_image_catalog)
        image_note_ocr: dict[str, str] = {}
        image_local_files: dict[str, tuple[Path, str]] = {}
        gallery_ocr_active = bool(
            image_note_page
            and safe_images
            and (
                request.ocr_profile
                or request.host_capabilities.image_input == ImageInputCapability.LOCAL_FILE
            )
        )
        if request.host_capabilities.image_input == ImageInputCapability.LOCAL_FILE:
            image_local_files = _prefetch_gallery_images(
                safe_images,
                max_bytes=request.budget.max_download_bytes,
                dns_cache=dns_cache,
            )
        if gallery_ocr_active:
            try:
                image_note_ocr = _image_note_ocr_text(
                    safe_images,
                    profile=request.ocr_profile,
                    language=_requested_ocr_language(request),
                    backend=_requested_ocr_backend(request),
                    max_bytes=request.budget.max_download_bytes,
                    dns_cache=dns_cache,
                    downloads=image_local_files,
                    prefetched=image_local_files,
                )
            except (OSError, httpx.HTTPError, PublicPageError, ValueError):
                # The gallery's own words are a bonus; an unreachable image must
                # not turn a readable post into a failed read.
                image_note_ocr = {}
            if image_note_ocr:
                # The gallery is the post; the page itself only carries chrome
                # and recommendations, so the extracted words become the body.
                text = "\n\n".join(image_note_ocr.values())
        available_chars = max(
            0,
            _response_char_budget(request)
            - len(title)
            - sum(
                len(item["image"].get("alt", ""))
                for item in safe_images
            ),
        )
        initial_token_limit = request.budget.max_response_tokens
        if request.budget.max_total_response_tokens is not None:
            initial_token_limit = (
                min(initial_token_limit, request.budget.max_total_response_tokens)
                if initial_token_limit is not None
                else request.budget.max_total_response_tokens
            )
        title_tokens = _estimated_tokens(title)
        returned_text, returned_end = _take_text_budgeted(
            text,
            0,
            available_chars,
            max(0, initial_token_limit - title_tokens) if initial_token_limit is not None else None,
        )
        returned_text = returned_text.rstrip()
        returned_end = len(returned_text)
        returned_tokens = title_tokens + _estimated_tokens(returned_text)
        text_is_partial = returned_end < len(text)
        image_only = len(text) < 20 and bool(parser.images)
        video_urls = [
            _media_origin(urljoin(final_url, item))
            for item in parser.video_urls
            if _is_public_http_url(urljoin(final_url, item), dns_cache)
        ]
        video_urls = list(dict.fromkeys(url for url in video_urls if url))
        text_goal_candidates = _goal_candidates(text, goal_terms)
        source_revision = hashlib.sha256(html.encode("utf-8", errors="replace")).hexdigest()
        material_id = _material_id(
            final_url, source_revision, request.session_id, request.request_id
        )
        existing_material = _load_matching_material(
            material_id,
            source_revision,
            request.session_id,
        )
        already_returned = existing_material is not None
        if already_returned:
            returned_text = ""
            returned_end = 0
            returned_tokens = 0
            text_is_partial = True
            text_goal_candidates = []
        retention_disabled = request.retention.derived_ttl_seconds <= 0
        can_continue = (
            text_is_partial
            and not source_text_truncated
            and not retention_disabled
            and not already_returned
        )
        # A budget-capped image set is reported as what was inlined and where
        # the files are, never as an unexplained "some images were missing".
        omitted_images = max(0, len(parser.images) - len(safe_images))
        image_coverage_note = ""
        if omitted_images:
            inlined_dir = ""
            if image_local_files:
                try:
                    inlined_dir = str(next(iter(image_local_files.values()))[0].parent)
                except (StopIteration, IndexError):
                    inlined_dir = ""
            image_coverage_note = f"{len(safe_images)} of {len(parser.images)} source images were inlined"
            if ui_images_excluded:
                image_coverage_note += f"; {ui_images_excluded} interface decorations excluded"
            if skipped_sensitive_images:
                image_coverage_note += f"; {skipped_sensitive_images} sensitive URLs omitted"
            if unavailable:
                image_coverage_note += f"; {unavailable} duplicate or unavailable"
            if budget_omissions:
                image_coverage_note += (
                    f"; {budget_omissions} did not fit budget.max_visual_inputs={visual_budget}"
                    f" (raise it to {len(safe_image_catalog)} to inline them)"
                )
            if inlined_dir:
                image_coverage_note += f"; the inlined files are under {inlined_dir}"
        source_coverage_unresolved = [
            *(["Douyin detail could not be isolated; page body and recommendations omitted"]
              if unbound_detail else []),
            *(["No transcript or video-frame evidence was extracted from this video page"]
              if douyin_detail and not browser_snapshot_for_video else []),
            *(
                ["Page video detected but not attributed to this note; video-level evidence was not extracted"]
                if unbound_note_video else []
            ),
            *(
                ["Text source exceeded the local extraction limit"]
                if source_text_truncated
                else []
            ),
            *([image_coverage_note] if image_coverage_note else []),
            *(
                ["Embedded video resources were discovered but not processed"]
                if video_urls
                else []
            ),
            *(
                [
                    "The isolated browser read the video page only; no transcript or video-frame inspection was completed"
                ]
                if browser_snapshot_for_video
                else []
            ),
        ]
        should_store_material = (
            can_continue
            or bool(selected_images and not retention_disabled)
            or (
                not retention_disabled
                and not source_text_truncated
                and len(text) <= MAX_SEARCH_CACHE_CHARS
            )
        )
        continuation_storage_failed = False
        if should_store_material:
            try:
                _store_material(material_id, {
                    "source_url": safe_source_url,
                    "source_revision": source_revision,
                    "session_id": request.session_id,
                    "text": text,
                    "title_text": title,
                    "source_coverage_unresolved": source_coverage_unresolved,
                    "visual_resources": [
                        {
                            "resource_id": item["resource_id"],
                            "source_block_id": item["block_id"],
                            "source_url": _redact_url(item["image_url"]),
                        }
                        for item in safe_image_catalog
                    ],
                    "budget_state": {
                        "max_total_response_chars": request.budget.max_total_response_chars,
                        "max_total_response_tokens": request.budget.max_total_response_tokens,
                        "max_expansion_rounds": (
                            request.budget.max_expansion_rounds
                            if not source_text_truncated
                            else 0
                        ),
                        "returned_chars": len(returned_text),
                        "returned_tokens": returned_tokens,
                        "expansion_rounds": 0,
                        "returned_ranges": [[0, len(returned_text)]] if returned_text else [],
                    },
                    "expires_at": time.time() + min(
                        request.retention.derived_ttl_seconds,
                        MATERIAL_TTL_SECONDS,
                    ),
                })
            except OSError:
                can_continue = False
                continuation_storage_failed = True
        blocks = [title_block, *heading_blocks]
        if returned_text:
            blocks.append(MaterialBlock(
                id="blk-body-0001",
                kind=MaterialKind.PARAGRAPH,
                content=TextContent(type="text", text=returned_text),
                origin=MaterialOrigin.SOURCE_TEXT,
                locator=WebLocator(
                    type="web",
                    source_url=safe_source_url,
                    block_id="blk-body-0001",
                    quote=returned_text[:MAX_LOCATOR_QUOTE_CHARS],
                ),
                order=len(blocks),
            ))
        table_blocks = _page_table_blocks(parser, safe_source_url, len(blocks))
        blocks.extend(table_blocks)
        resources = []
        ocr_blocks = []
        ocr_unresolved = []
        zero_confidence_regions = 0
        ocr_profile = request.ocr_profile
        ocr_language = _requested_ocr_language(request)
        ocr_backend = _requested_ocr_backend(request)
        for item in safe_images:
            image = item["image"]
            image_url = item["image_url"]
            block_id = item["block_id"]
            resource_id = item["resource_id"]
            blocks.append(
                MaterialBlock(
                    id=block_id,
                    kind=MaterialKind.IMAGE,
                    content=ImageContent(type="image", resource_id=resource_id, alt_text=image["alt"]),
                    origin=MaterialOrigin.SOURCE_IMAGE,
                    locator=WebLocator(type="web", source_url=safe_source_url, block_id=block_id, quote=image["alt"] or image_url),
                    parent_id="blk-body-0001",
                    order=len(blocks),
                )
            )
            local_image = image_local_files.get(resource_id)
            if (
                local_image is not None
                and request.host_capabilities.image_input == ImageInputCapability.LOCAL_FILE
            ):
                resources.append(
                    ResourceRef(
                        resource_id=resource_id,
                        mime_type="image/*",
                        delivery=HostDelivery(type="local_file", path=str(local_image[0])),
                        sha256=local_image[1],
                        delivery_evidence="unverified",
                        expires_at=datetime.fromtimestamp(
                            time.time() + min(
                                request.retention.derived_ttl_seconds,
                                MATERIAL_TTL_SECONDS,
                            ),
                            tz=timezone.utc,
                        ),
                    )
                )
            else:
                resources.append(
                    ResourceRef(
                        resource_id=resource_id,
                        mime_type="image/*",
                        delivery=HostDelivery(type="uri", uri=image_url),
                        delivery_evidence="unverified",
                    )
                )
            note_image_text = image_note_ocr.get(resource_id)
            if note_image_text:
                ocr_blocks.append(f"{resource_id}-ocr")
                blocks.append(
                    MaterialBlock(
                        id=f"{resource_id}-ocr",
                        kind=MaterialKind.OCR,
                        content=TextContent(type="text", text=note_image_text),
                        origin=MaterialOrigin.OCR,
                        locator=ImageRegionLocator(
                            type="image_region",
                            resource_id=resource_id,
                            coordinate_system="normalized_top_left",
                            bbox=[0.0, 0.0, 1.0, 1.0],
                        ),
                        parent_id=block_id,
                        order=len(blocks),
                        relations=[Relation(
                            type="derived_from",
                            target_id=block_id,
                            basis="extraction",
                        )],
                        quality=Quality(
                            engine=f"ocr-{ocr_profile or _IMAGE_NOTE_OCR_PROFILE}",
                            unresolved=[
                                "OCR is a text extraction hint; inspect the source image for layout or ambiguity"
                            ],
                        ),
                    )
                )
            if len(resources) >= min(MAX_IMAGES, visual_budget):
                break
        if gallery_ocr_active and len(image_note_ocr) < len(safe_images):
            ocr_unresolved.append(
                f"OCR returned no valid text regions for {len(safe_images) - len(image_note_ocr)} gallery images"
            )
        if ocr_profile and not image_note_page:
            for item in safe_images:
                try:
                    image_path, image_sha256 = _download_image_for_ocr(
                        item["image_url"],
                        max_bytes=request.budget.max_download_bytes,
                        dns_cache=dns_cache,
                    )
                    ocr_result = _read_cached_image_ocr(
                        image_path,
                        image_sha256,
                        profile=ocr_profile,
                        language=ocr_language,
                        backend=ocr_backend,
                    )
                    ocr_language = str(ocr_result.get("language") or ocr_language)
                    zero_confidence_regions += _ocr_zero_confidence_regions(
                        ocr_result.get("regions")
                    )
                    for region_index, region in enumerate(ocr_result.get("regions") or [], start=1):
                        ocr_text = str(region.get("text") or "").strip()
                        bbox = region.get("bbox")
                        if not ocr_text or not isinstance(bbox, list) or len(bbox) != 4:
                            continue
                        ocr_blocks.append(MaterialBlock(
                            id=f"{item['block_id']}-ocr-{region_index:03d}",
                            kind=MaterialKind.OCR,
                            content=TextContent(type="text", text=ocr_text),
                            origin=MaterialOrigin.OCR,
                            locator=ImageRegionLocator(
                                type="image_region",
                                resource_id=item["resource_id"],
                                coordinate_system="normalized_top_left",
                                bbox=[float(value) for value in bbox],
                            ),
                            parent_id=item["block_id"],
                            order=len(blocks) + len(ocr_blocks),
                            relations=[Relation(
                                type="derived_from",
                                target_id=item["block_id"],
                                basis="extraction",
                            )],
                            quality=Quality(
                                engine=f"{ocr_result.get('backend', 'ocr')}-{ocr_profile}",
                                engine_score=float(region.get("confidence") or 0),
                                unresolved=[
                                    "OCR is a text extraction hint; inspect the source image for layout or ambiguity"
                                ],
                            ),
                        ))
                    if not any(
                        block.parent_id == item["block_id"]
                        and block.kind == MaterialKind.OCR
                        for block in ocr_blocks
                    ):
                        ocr_unresolved.append(
                            f"OCR returned no valid text regions for {item['resource_id']}"
                        )
                except (OSError, ValueError, PublicPageError, MediaBudgetExceeded, RuntimeError) as exc:
                    ocr_unresolved.append(
                        f"OCR skipped for {item['resource_id']} ({type(exc).__name__})"
                    )
            if zero_confidence_regions:
                ocr_unresolved.append(
                    f"{zero_confidence_regions} OCR regions have zero confidence and need visual review"
                )
            blocks.extend(ocr_blocks)
        ocr_visual_resources = [
            item for item in safe_images
            if any(resource.resource_id == item["resource_id"] for resource in resources)
        ]
        ocr_visual_need = (
            [Need(
                action_id="inspect-image-ocr-fallback",
                type="inspect_visual",
                purpose=request.goal or "Inspect the source images because local OCR is incomplete",
                resource_ids=[item["resource_id"] for item in ocr_visual_resources],
                source_block_ids=[item["block_id"] for item in ocr_visual_resources],
                reason="Local OCR returned no readable regions or unresolved low-confidence regions; inspect the delivered source images directly.",
                max_resources=len(ocr_visual_resources),
            )]
            if (
                ocr_profile
                and ocr_unresolved
                and ocr_visual_resources
                and request.host_capabilities.image_input == ImageInputCapability.URI
            )
            else []
        )
        if _looks_like_login_wall(title, text):
            return _blocked(
                request,
                ErrorCode.AUTH_REQUIRED,
                "The source returned a sign-in wall instead of its content",
                action_required=True,
                details={"reader": "isolated_chromium" if browser_snapshot else "static_http"},
            )
        image_note_unknown_total = image_note_page and image_note_total is None
        thin_platform_page = (
            len(text.strip()) < _THIN_PLATFORM_PAGE_CHARS
            and not douyin_detail
            and is_platform_page(str(request.source.url or ""))
        )
        thin_platform_action = (
            _login_user_action(str(request.source.url or "")) if thin_platform_page else {}
        )
        thin_platform_need = (
            [Need(
                action_id=str(thin_platform_action["action_id"]),
                type="authenticate",
                purpose="read_source",
                reason="The page renders its content only for a signed-in browser session",
                resume_token=thin_platform_action.get("resume_token"),
            )]
            if thin_platform_action.get("action_id")
            else []
        )
        screenshot_resource, screenshot_unresolved = (
            _screenshot_resource(browser_snapshot, request)
            if browser_snapshot is not None and not douyin_detail and _wants_page_screenshot(request)
            else (None, "")
        )
        image_partial = (
            len(resources) < len(parser.images)
            or (image_note_total is not None and len(resources) < image_note_total)
            or image_note_unknown_total
        )
        response = ReadResponse(
            request_id=request.request_id,
            session_id=request.session_id,
            material_id=material_id,
            source_revision=source_revision,
            execution_state=ExecutionState.COMPLETED,
            result=ReadResult.PARTIAL if text_is_partial or source_text_truncated or image_partial or image_only or video_urls or browser_snapshot_for_video or douyin_detail or unbound_note_video or ocr_unresolved or thin_platform_page else ReadResult.READY,
            blocks=blocks,
            resources=(
                [*resources, screenshot_resource]
                if screenshot_resource is not None
                else list(resources)
            ),
            needs=[*ocr_visual_need, *thin_platform_need],
            coverage=Coverage(
                modalities={
                    "text": CoverageItem(
                        discovered=1 if text else 0,
                        extracted=1 if text else 0,
                        returned=1 if returned_text else 0,
                        extraction=(
                            "partial" if text_is_partial or source_text_truncated
                            else "failed" if not text
                            else "complete"
                        ),
                        unresolved=(
                            [
                                *(
                                    ["Response character budget truncated the extracted text"]
                                    if text_is_partial
                                    else []
                                ),
                                *(
                                    ["Continuation is unavailable because local retention is disabled"]
                                    if len(text) > len(returned_text)
                                    and retention_disabled
                                    and not source_text_truncated
                                    else []
                                ),
                                *(
                                    ["Continuation cache could not be written"]
                                    if continuation_storage_failed
                                    else []
                                ),
                                *(
                                    ["Source text exceeded the local extraction limit; remaining text was not retained"]
                                    if source_text_truncated
                                    else []
                                ),
                                *(
                                    [
                                        "The platform page returned almost no text; it only renders inside a browser session that has cookies"
                                    ]
                                    if thin_platform_page
                                    else []
                                ),
                            ]
                        ),
                        details={
                            "reader": "isolated_chromium" if browser_used else "static_http",
                            **(
                                {"fetch_cache": fetch_stats["fetch_cache"]}
                                if not browser_used and fetch_stats.get("fetch_cache")
                                else {}
                            ),
                            "total_chars": len(text),
                            "returned_chars": len(returned_text),
                            "continuation_available": can_continue,
                            "next_offset": len(returned_text) if can_continue else None,
                            "remaining_chars": max(0, len(text) - returned_end),
                            **_token_budget_details(request, returned_tokens, text[returned_end:]),
                            "source_truncated": source_text_truncated,
                            "image_only": image_only,
                            **({"thin_platform_page": True} if thin_platform_page else {}),
                            **(
                                {"needs_user_action": thin_platform_action}
                                if thin_platform_action.get("action_id")
                                else {}
                            ),
                            **(
                                {
                                    "goal_terms": goal_terms,
                                    "goal_candidates": text_goal_candidates,
                                }
                                if goal_terms
                                else {}
                            ),
                            **_page_structure_details(
                                parser,
                                final_url,
                                heading_blocks,
                                table_blocks,
                                page_links,
                                page_links_truncated,
                            ),
                        },
                    ),
                    "images": CoverageItem(
                        discovered=len(parser.images),
                        extracted=len(resources),
                        returned=len(resources),
                        delivered=len(resources),
                        extraction="partial" if image_partial else "complete",
                        unresolved=[
                            *(
                                ["Image note album total was not exposed; discovered images may be incomplete"]
                                if image_note_unknown_total
                                else []
                            ),
                            *(
                                ["The note album contains images that were not returned"]
                                if image_note_total is not None and len(resources) < image_note_total
                                else []
                            ),
                            *(
                                ["Image input budget limited returned images"]
                                if budget_omissions
                                else []
                            ),
                            *(
                                [
                                    f"{ui_images_excluded} obvious interface decoration images were excluded"
                                ]
                                if ui_images_excluded
                                else []
                            ),
                            *(
                                ["Image resources with credential-like query parameters were omitted"]
                                if skipped_sensitive_images
                                else []
                            ),
                            *(
                                ["Some image resources could not be safely delivered"]
                                if unavailable or len(resources) < len(safe_images)
                                else []
                            ),
                        ],
                        details={
                            **(
                                {
                                "goal_terms": goal_terms,
                                "goal_ranked": True,
                                "selected_candidates": [
                                    {
                                        "source_index": image["source_index"],
                                        "alt": image.get("alt", ""),
                                        "score": image["score"],
                                    }
                                    for image in selected_images
                                ],
                            }
                                if goal_terms and not image_note_page
                                else {}
                            ),
                            **(
                                {
                                    "item_type": "image_note",
                                    "album_total": image_note_total,
                                    "album_total_known": image_note_total is not None,
                                    "discovered_image_count": len(parser.images),
                                    "read_image_count": len(resources),
                                    "uncovered_image_count": (
                                        max(0, image_note_total - len(resources))
                                        if image_note_total is not None
                                        else None
                                    ),
                                    "image_order": [item.resource_id for item in resources],
                                }
                                if image_note_page
                                else {}
                            ),
                            **(
                                {"ui_images_excluded": ui_images_excluded}
                                if ui_images_excluded
                                else {}
                            ),
                        },
                    ),
                    **({"ocr": CoverageItem(
                        discovered=len(safe_images),
                        extracted=len(ocr_blocks),
                        returned=len(ocr_blocks),
                        extraction="complete" if not ocr_unresolved else "partial",
                        unresolved=ocr_unresolved,
                        details={
                            "profile": ocr_profile,
                            "language": ocr_language,
                            "source_image_count": len(safe_images),
                            "region_count": len(ocr_blocks),
                            "zero_confidence_regions": zero_confidence_regions,
                            "host_visual_fallback": True,
                        },
                    )} if ocr_profile else {}),
                    **({"video": CoverageItem(
                        discovered=max(len(video_urls), 1),
                        extracted=0,
                        returned=0,
                        extraction="partial" if browser_snapshot_for_video else "failed" if video_urls else "complete",
                        unresolved=(
                            [
                                "Browser page was read, but video transcript and frames have not been extracted"
                                if browser_snapshot_for_video
                                else "Embedded video was discovered but standalone video extraction is unavailable"
                            ]
                            if video_urls or browser_snapshot_for_video
                            else []
                        ),
                        details={
                            "urls": video_urls,
                            "browser_media_candidates": len(browser_snapshot.media_urls)
                            if browser_snapshot is not None
                            else 0,
                        },
                    )} if video_urls or browser_snapshot_for_video else {}),
                    **({"screenshot": CoverageItem(
                        discovered=1,
                        extracted=1 if screenshot_resource is not None else 0,
                        returned=1 if screenshot_resource is not None else 0,
                        delivered=1 if screenshot_resource is not None else 0,
                        extraction=(
                            "complete" if screenshot_resource is not None else "failed"
                        ),
                        unresolved=[screenshot_unresolved] if screenshot_unresolved else [],
                        details={
                            "purpose": "evidence for what the rendered page showed",
                        },
                    )} if _wants_page_screenshot(request) else {}),
                    },
                    unresolved=source_coverage_unresolved,
                ),
        )
        if browser_snapshot_for_video and browser_snapshot is not None:
            response = _attach_browser_video_evidence(
                request,
                browser_snapshot.url,
                list(browser_snapshot.media_urls),
                response,
                bound_media_urls=list(browser_snapshot.page_video_urls),
            )
        return response
    except PublicPageError as exc:
        return _blocked(request, exc.code, str(exc), details=exc.details)
    except httpx.HTTPError as exc:
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        if status_code == 404:
            final_url = _redact_url(str(exc.response.url))
            return _blocked(
                request,
                ErrorCode.SOURCE_UNAVAILABLE,
                "The source returned HTTP 404. This may be a removed or private item, an invalid share link, or an upstream proxy response; Envoy cannot distinguish these from the response alone.",
                details={
                    "http_status": 404,
                    "final_url": final_url,
                    "diagnosis": "source_or_route_not_found",
                    "user_check_recommended": True,
                    "proxy_configured": _http_proxy_configured(),
                    "suggested_next_action": "Ask the user to open the same link in their regular browser. If it opens there, ask whether to use an already configured or user-approved trusted proxy.",
                },
            )
        return _blocked(
            request,
            ErrorCode.NETWORK_ERROR,
            f"Public page request failed ({type(exc).__name__}) for {_redact_url(source_url)}",
            details={
                "diagnosis": "transport_or_network_error",
                "proxy_configured": _http_proxy_configured(),
                "user_check_recommended": True,
            },
        )


def _persisted_auth_action(source_url: str, purpose: str) -> dict:
    """Remember the pause so a later run can find it again."""

    try:
        from . import authflow

        return authflow.create_auth_action(
            _redact_url(str(source_url or "")),
            purpose=purpose,
            reason=f"{urlparse(str(source_url or '')).hostname or ''} needs a signed-in session",
        )
    except (OSError, ValueError):
        return {}


_PAGE_ACCESS_FAILURE_MARKERS = (
    "sign in",
    "sign-in",
    "signin",
    "login required",
    "login is required",
    "log in to",
    "authentication required",
    "fresh cookies",
    "cookies required",
    "requires cookies",
    "http error 401",
    "http error 403",
    "403 forbidden",
    "private video",
    "members-only",
    "members only",
    "age-restricted",
    "age restricted",
    "confirm your age",
    "captcha",
    "challenge",
)


def _looks_like_page_access_failure(message: str) -> bool:
    """True only when the whole page was refused, not one track on it.

    Substring matching on "login"/"403" used to turn a login-gated subtitle
    list into "the source needs cookies". This keeps the cookie wall for pages
    that really were refused and leaves narrower limits to the caller.
    """

    lowered = str(message or "").lower()
    return any(marker in lowered for marker in _PAGE_ACCESS_FAILURE_MARKERS)


def _login_user_action(
    source_url: str,
    kind: str = "login_or_verification",
    *,
    purpose: str = "read_source",
) -> dict:
    """The choices to hand a human when a page needs their identity.

    Envoy never opens a foreground window on its own: a model that copied a
    runnable command from here would only hit the non-interactive refusal.
    Each option is therefore a human action, with the command kept out of any
    string a model could paste and execute unattended.
    """

    host = urlparse(str(source_url or "")).hostname or ""
    question = (
        "The site requires sign-in or verification before Envoy can read this "
        "link. Finish the site's sign-in step, then check the original link."
    )
    if kind == "subtitle_login_required":
        question = (
            f"{host or 'This site'} publishes this video's subtitle tracks only "
            "to signed-in accounts; the page and the video itself read fine "
            "anonymously. Signing the user in from the chat only buys the "
            "transcript: the video does not need a login."
        )
    elif kind == "cookies_required":
        question = (
            f"{host or 'This site'} asked for fresh cookies before serving this "
            "source, and a signed-in account is not necessarily what it wants. "
            "Open its sign-in page with envoy_auth so the site sets the cookies "
            "itself; importing cookies from another browser is the fallback."
        )
    elif is_marketplace_page(str(source_url or "")):
        question = (
            f"{host or 'This marketplace'} sends a signed-out read of a profile, a "
            "favourites list or an item to its own sign-in page across every host "
            "it owns, so what came back describes nobody's list. Sign the user in "
            "once from the chat and read the same link again: the sign-in page "
            "itself is not the page that was asked for."
        )

    from . import features

    handoff_enabled = features.credential_handoff_enabled()
    sign_in_enabled = features.sign_in_enabled()
    action = (
        _persisted_auth_action(source_url, purpose)
        if (handoff_enabled or sign_in_enabled)
        else {}
    )
    payload = {
        "kind": kind,
        "host": host,
        "question": question,
        "requires_human": True,
        "credential_handoff": {
            "enabled": handoff_enabled,
            "in_chat_sign_in": sign_in_enabled,
            "scope": "this machine only",
        },
        "options": [
            {
                "action": "in_chat_sign_in",
                "requires_human": True,
                "instruction": (
                    "Pause and offer sign-in. Only if the user chooses a window, "
                    "call envoy_auth with action open and the pending action_id. "
                    "The user signs in directly in the site's browser window. "
                    "Continue the read once envoy_auth status reports verified."
                ),
                "effect": (
                    "The user signs in once from the chat, without a terminal, "
                    "and Envoy's isolated profile keeps the session"
                ),
            },
            {
                "action": "import_cookies",
                "requires_human": True,
                "instruction": (
                    "If the user chooses to reuse a session, call envoy_auth "
                    "with action import, the original URL, and the browser the user "
                    "chose. Check the original link after importing."
                ),
                "sources": ["chrome", "edge", "safari"],
                "effect": (
                    "Envoy copies the site's cookies to its local session store"
                ),
            },
            {
                "action": "human_sign_in",
                "requires_human": True,
                "instruction": (
                    "From a terminal, read this page once with visible browser "
                    "mode enabled and complete the normal sign-in there; the "
                    "session is kept in ~/.envoy/browser-profile and reused by "
                    "later headless reads."
                ),
                "effect": (
                    "One sign-in at the user's terminal keeps the local browser "
                    "profile usable for later headless reads"
                ),
            },
        ],
    }
    if not sign_in_enabled:
        payload["options"] = [
            option for option in payload["options"] if option.get("action") != "in_chat_sign_in"
        ]
    if not handoff_enabled:
        # Copying cookies out of the user's own browsers is the opt-in half.
        # Say so once, in a form the model can relay but cannot act on itself:
        # enabling it is the user's step, and the in-chat sign-in above does not
        # need it.
        payload["credential_handoff"]["how_to_enable"] = (
            "Importing cookies from another browser is off. The user can enable "
            "it once with `envoy auth handoff on` (or ENVOY_CREDENTIAL_HANDOFF=1 "
            "for one shell); signing in from the chat works without it."
        )
        payload["options"] = [
            option for option in payload["options"] if option.get("action") != "import_cookies"
        ]
    if action.get("action_id"):
        action_id = str(action["action_id"])
        payload["action_id"] = action_id
        payload["resume_token"] = action.get("resume_token")
        payload["status"] = action.get("status")
        payload["open_command"] = f"envoy auth open --action-id {action_id}"
        payload["verify_command"] = f"envoy auth verify --action-id {action_id}"
    return payload


def _transcript_confidence(
    segments: list[dict],
    duration_seconds: float | None,
    *,
    processed_from: float | None = None,
    processed_until: float | None = None,
) -> tuple[str, float, float]:
    """Judge whether a transcript covers enough of what was transcribed.

    Whisper will emit a stray line for a music track, and presenting that as the
    transcript of an official music video is worse than saying the audio is
    music. Coverage is the only signal available consistently across models:
    real speech fills a usable share of a clip, a hallucinated line does not.

    The denominator is the audio span the ASR pass actually reached
    (``processed_from``..``processed_until``), not the whole file: a partial
    pass that stopped after 40s of a 1-hour video must not look like a 1%
    coverage failure. Without a processed span the full duration is used, so
    callers that only know the clip length keep the old behaviour.
    """

    segment_spans: list[tuple[float, float]] = []
    for segment in segments or []:
        try:
            start = float(segment.get("start", segment.get("start_seconds")))
            end = float(segment.get("end", segment.get("end_seconds")))
        except (TypeError, ValueError):
            continue
        if end > start:
            segment_spans.append((start, end))
    try:
        duration = float(duration_seconds or 0)
    except (TypeError, ValueError):
        duration = 0.0
    try:
        span_start = float(processed_from or 0.0)
    except (TypeError, ValueError):
        span_start = 0.0
    try:
        span_end = float(processed_until) if processed_until is not None else duration
    except (TypeError, ValueError):
        span_end = duration
    span = span_end - span_start
    # Whisper rounds the last window up to its 30s boundary, so a segment can
    # end past the clip: count only the part inside the span actually
    # transcribed, or speech_coverage exceeds 100% and the number stops being
    # evidence of anything.
    speech_seconds = 0.0
    for start, end in segment_spans:
        clipped_start = max(start, span_start)
        clipped_end = min(end, span_end) if span_end > 0 else end
        if clipped_end > clipped_start:
            speech_seconds += clipped_end - clipped_start
    if span <= 0:
        # No usable processed span (unknown range or a single point): fall back
        # to the whole clip rather than dividing by zero.
        span = duration
    if span <= 30:
        return "normal", speech_seconds, min(1.0, speech_seconds / span) if span else 0.0
    ratio = min(1.0, speech_seconds / span)
    if ratio < 0.02 or (len(segments) <= 2 and speech_seconds < 8):
        return "low", speech_seconds, ratio
    return "normal", speech_seconds, ratio


def _no_speech_partial(
    request: ReadRequest,
    source_url: str,
    message: str,
    *,
    title: str = "",
    duration: float | None = None,
) -> ReadResponse:
    """A reached video whose audio holds no speech is a gap, not a failure.

    The download and the speech pass both succeeded; refusing the whole read
    would hide that the source was reached and hand the model an empty answer
    for a music clip or a silent post. Return what is known, name the gap, and
    let the caller decide whether frames or another source are worth asking for.
    """

    host = urlparse(str(source_url or "")).hostname or ""
    heading = (title or request.source.label or "").strip() or "Video source"
    try:
        duration_seconds = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration_seconds = None
    details: dict = {"page_player_bound": True, "host": host}
    unresolved = [message]
    if duration_seconds:
        details["duration_seconds"] = duration_seconds
        unresolved.append(
            f"The audio track of this {duration_seconds:.0f}s video holds no detectable speech"
        )
    else:
        unresolved.append("The audio track holds no detectable speech")
    unresolved.append("Frames or a different source would be needed to cover the visual content")
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.PARTIAL,
        blocks=[MaterialBlock(
            id="blk-title",
            kind=MaterialKind.HEADING,
            content=TextContent(type="text", text=heading),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web",
                source_url=str(source_url),
                block_id="blk-title",
                quote=heading[:MAX_LOCATOR_QUOTE_CHARS],
            ),
            order=0,
        )],
        coverage=Coverage(modalities={
            "video": CoverageItem(
                discovered=1,
                extracted=1,
                returned=1,
                extraction="partial",
                unresolved=unresolved,
                details={**details, "no_speech": True},
            )
        }),
    )


# capability, install command, what the install costs. The size is what makes
# the question answerable: a caller must be able to say "this needs a 683 MB
# download, do you want it, or is the text alone enough?".
_CAPABILITY_FIRST_USE_COMMANDS = (
    ("envoy browser setup", "browser", "about 683 MB of Chromium"),
    ("envoy asr install", "speech_to_text", "about 140 MB of Whisper base weights"),
)


def _ocr_user_action() -> dict:
    """The install step that turns "no readable text" into text.

    An image source the host cannot look at is only readable through local
    OCR, so refusing it with a bare "did not produce readable text" describes
    the dead end without naming the one action that ends it.
    """

    return {
        "kind": "install_capability",
        "capability": "ocr",
        "command": "pip install 'envoy-cli[ocr]'",
        "download": "a local OCR backend",
        "ask_first": True,
        "question": (
            "This host cannot look at the image itself, so the text has to come "
            "from local OCR. One install lets the same read return it: "
            "`pip install 'envoy-cli[ocr]'` for tesseract, or the ocr-vision / "
            "ocr-rapid extras. Ask whether that is wanted before running it."
        ),
    }


def _capability_user_action(message: str) -> dict | None:
    """The fetch command that turns a missing capability into a working one.

    The minimal install leaves Chromium (about 683 MB) and the Whisper weights
    (about 140 MB for ``base``) out; each is fetched by the command its error
    already names. Making that explicit stops a caller from reporting the page
    as unreadable when one command would have read it.

    ``ask_first`` is what keeps that honest in both directions: the caller is
    told the download, so it can ask the person whether the extra capability is
    wanted instead of silently pulling hundreds of megabytes, and it is told the
    read still works without it, so a text-only need does not become an install
    prompt.
    """

    for command, capability, download in _CAPABILITY_FIRST_USE_COMMANDS:
        if command in message:
            return {
                "kind": "install_capability",
                "capability": capability,
                "command": command,
                "download": download,
                "ask_first": True,
                "question": (
                    f"This read needs {capability} that the minimal install leaves out. "
                    f"Installing it takes {download} (`{command}`). "
                    "Ask whether that is wanted before running it; the page text "
                    "alone is available without it."
                ),
            }
    return None


# Refusal codes a human can actually fix by signing in once. A bare "no text
# found" is the commonest shape of that refusal on a script-rendered page: the
# anonymous request gets an empty shell, so the failure report has to carry the
# same sign-in path as a plain login wall instead of leaving the host to guess.
_HANDOFF_CODES = frozenset(
    {
        ErrorCode.CHALLENGE_REQUIRED,
        ErrorCode.AUTH_REQUIRED,
        ErrorCode.EMPTY_CONTENT,
        ErrorCode.SOURCE_UNAVAILABLE,
    }
)


# A failure kind a session cannot fix. `challenge_required` covers both a
# captcha that a sign-in clears and an edge rate limit that it does not, so a
# declared kind has to be able to veto the sign-in handoff the code implies.
_SESSION_CANNOT_FIX = frozenset(
    {diagnosis.SOURCE_BLOCKED, diagnosis.NETWORK_ERROR, diagnosis.BUDGET_EXHAUSTED}
)


def _blocked(
    request: ReadRequest,
    code: ErrorCode,
    message: str,
    action_required: bool = False,
    details: dict | None = None,
    page=None,
) -> ReadResponse:
    payload = dict(details or {})
    # A refusal is the one answer where a picture matters most: the page that
    # rendered nothing is exactly the page a human has to look at before
    # deciding whether it is a sign-in gate, an app-only notice, or broken.
    screenshot_resource, _ = (
        _screenshot_resource(page, request)
        if page is not None and _wants_page_screenshot(request)
        else (None, "")
    )
    needs: list[Need] = []
    if (
        action_required
        and code in _HANDOFF_CODES
        and payload.get("failure_kind") not in _SESSION_CANNOT_FIX
    ):
        action = payload.get("needs_user_action")
        if not isinstance(action, dict):
            action = _login_user_action(str(request.source.url))
        payload.setdefault("needs_user_action", action)
        if action.get("action_id"):
            needs.append(
                Need(
                    action_id=str(action["action_id"]),
                    type="authenticate",
                    purpose="read_source",
                    reason=message,
                    resume_token=action.get("resume_token"),
                )
            )
    if code == ErrorCode.MISSING_CAPABILITY:
        capability_action = _capability_user_action(message)
        if capability_action:
            payload["needs_user_action"] = capability_action
    return ReadResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.BLOCKED,
        errors=[
            ReadError(
                code=code,
                message=message,
                retryable=code in {
                    ErrorCode.NETWORK_ERROR,
                    ErrorCode.CHALLENGE_REQUIRED,
                    ErrorCode.AUTH_REQUIRED,
                },
                action_required=action_required,
                details=payload,
            )
        ],
        needs=needs,
        resources=[screenshot_resource] if screenshot_resource is not None else [],
    )
