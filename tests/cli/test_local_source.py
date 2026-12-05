"""Local-file dispatch: a local PDF must never be mistaken for a video."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
for _path in (
    ROOT_DIR / "packages" / "envoy-core" / "src",
    ROOT_DIR / "packages" / "envoy-cli" / "src",
):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


from test_pdf_reader import _build_pdf


def test_pdf_magic_wins_over_a_misleading_suffix(tmp_path):
    from envoy_cli import local_source

    path = tmp_path / "paper.bin"
    path.write_bytes(_build_pdf(["Hidden extension"]))

    decision = local_source.classify_local_source(path)

    assert decision.kind == "pdf"
    assert decision.detected_by == "magic"


def test_video_magic_is_kept_on_the_video_path(tmp_path):
    from envoy_cli import local_source

    path = tmp_path / "clip.dat"
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)

    decision = local_source.classify_local_source(path)

    assert decision.kind == "video"
    assert decision.detected_by == "magic"


def test_explicit_document_kind_rejects_a_non_pdf(tmp_path):
    from envoy_cli import local_source

    path = tmp_path / "notes.txt"
    path.write_text("not a pdf", encoding="utf-8")

    decision = local_source.classify_local_source(path, explicit_kind="document")

    assert decision.kind == "unsupported"
    assert decision.detected_by == "explicit_kind"
    assert "not a PDF" in decision.message


def test_local_image_states_the_ocr_boundary(tmp_path):
    from envoy_cli import local_source

    path = tmp_path / "photo.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

    decision = local_source.classify_local_source(path)

    assert decision.kind == "unsupported"
    assert "OCR" in decision.message


def test_local_byte_cap_ignores_an_explicit_zero_download_budget():
    from envoy_cli import local_source, reader

    assert local_source.local_pdf_max_bytes(0) == reader.MAX_PDF_BYTES
    assert local_source.local_pdf_max_bytes(1024) == 1024
    assert (
        local_source.local_pdf_max_bytes(reader.MAX_PDF_BYTES + 1)
        == reader.MAX_PDF_BYTES
    )


def test_chinese_path_with_spaces_is_read_as_a_pdf(tmp_path):
    from envoy_cli import local_source

    folder = tmp_path / "我的 文档"
    folder.mkdir()
    path = folder / "报告 一.pdf"
    path.write_bytes(_build_pdf(["Chinese path text"]))

    request = local_source.local_read_request(
        {"source": {"url": path.as_uri()}, "goal": "read"}, str(path), kind="document",
    )
    response = local_source.read_local_pdf(request, path)

    assert response.result.value in {"ready", "partial"}
    assert "Chinese path text" in "".join(b.content.text for b in response.blocks)
    assert request.idempotency_key.startswith("local-")
    assert request.source.url.startswith("file://")


def test_a_local_read_key_covers_the_shape_of_the_read_not_the_goal(tmp_path):
    """A second read of one file must not collide with its own earlier record.

    The operation ledger compares the request fields it was called with, so a key
    minted from the file identity alone made any second read of that file a
    conflict ("operation_id was already used for different input"). The derived
    key therefore also covers the fields that decide how much work the read does.
    The goal decides none of that, so it stays out and a new reading instruction
    still replays the evidence already produced.
    """

    from envoy_cli import local_source, mcp

    path = tmp_path / "report.pdf"
    path.write_bytes(_build_pdf(["Key shape"]))
    source = {"source": {"url": path.as_uri()}}

    def key(**extra):
        return local_source.local_read_request(
            {**source, **extra}, str(path), kind="document",
        ).idempotency_key

    plain = key(goal="summarise")
    assert key(goal="summarise") == plain
    assert key(goal="list the requirements") == plain
    assert key() == plain

    assert key(scope={"kind": "range", "page_start": 1, "page_end": 2}) != plain
    assert key(budget={"max_work_seconds": 60}) != plain
    assert key(retention={"derived_ttl_seconds": 3_600}) != plain
    assert key(host_capabilities={"image_input": "inline"}) != plain

    # Both local entry points derive the same key for the same read, so a file
    # reached through `envoy_read` and through `envoy_read_local_video` shares
    # one ledger record instead of racing itself.
    assert mcp._local_video_arguments(
        {"goal": "summarise", "budget": {"max_work_seconds": 60}}, str(path),
    )["idempotency_key"] == key(budget={"max_work_seconds": 60})

    # A supplied key is still authoritative and never rewritten.
    assert key(idempotency_key="caller-chosen") == "caller-chosen"



    from envoy_cli import mcp

    assert mcp._local_source_path({
        "source": {"url": "file:///C:/Users/me/My%20Report.pdf"},
    }) == "C:/Users/me/My Report.pdf"


def test_unsupported_local_type_returns_a_clear_boundary(tmp_path):
    from envoy_cli import mcp

    path = tmp_path / "data.xlsx"
    path.write_bytes(b"PK\x03\x04" + b"\x00" * 16)
    buffer = io.StringIO()
    original = sys.stdout
    sys.stdout = buffer
    try:
        mcp.run_lines([
            {
                "jsonrpc": "2.0", "id": "init", "method": "initialize",
                "params": {"protocolVersion": "2025-11-25"},
            },
            {
                "jsonrpc": "2.0", "id": "call", "method": "tools/call",
                "params": {
                    "name": "envoy_read",
                    "arguments": {"source": {"url": path.as_uri()}},
                },
            },
        ])
    finally:
        sys.stdout = original

    payload = json.loads(buffer.getvalue().splitlines()[1])["result"]["structuredContent"]
    assert payload["result"] == "blocked"
    assert payload["errors"][0]["code"] == "unsupported_source"
    details = payload["errors"][0]["details"]
    assert details["detected_kind"] == "unsupported"
    assert details["uploaded"] is False
