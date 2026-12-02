"""Outbound links in a read: found, expanded, grouped, never followed."""

from __future__ import annotations

import httpx
import pytest

from envoy_cli import outbound
from envoy_cli.platforms import read_support_verdict
from envoy_core.schemas.read_v1 import (
    Coverage,
    CoverageItem,
    ExecutionState,
    MaterialBlock,
    MaterialKind,
    MaterialOrigin,
    ReadResponse,
    ReadResult,
    TextContent,
    WebLocator,
)


def _response(text: str, source_url: str = "https://x.com/someone/status/1") -> ReadResponse:
    blocks = [
        MaterialBlock(
            id="blk-body-0001",
            kind=MaterialKind.PARAGRAPH,
            content=TextContent(type="text", text=text),
            origin=MaterialOrigin.SOURCE_TEXT,
            locator=WebLocator(
                type="web", source_url=source_url, block_id="blk-body-0001", quote=text[:20]
            ),
            order=0,
        )
    ]
    return ReadResponse(
        request_id="req-1",
        session_id="sess-1",
        material_id="mat-1",
        source_revision="rev-1",
        execution_state=ExecutionState.COMPLETED,
        result=ReadResult.READY,
        blocks=blocks,
        coverage=Coverage(modalities={"text": CoverageItem(discovered=1, extracted=1)}),
    )


def test_a_body_link_is_reported_with_its_host() -> None:
    links = outbound.extract(
        "code is here https://github.com/regrevia/Envoy and docs at https://docs.python.org/3/.",
        "https://x.com/someone/status/1",
    )
    assert links == [
        {"url": "https://github.com/regrevia/Envoy", "host": "github.com"},
        {"url": "https://docs.python.org/3/", "host": "docs.python.org"},
    ]


def test_the_post_itself_is_not_a_follow_up_source() -> None:
    source = "https://github.com/regrevia/Envoy"
    assert outbound.extract(f"{source}\n\n{source}#readme", source) == []


def test_trailing_punctuation_is_not_part_of_the_url() -> None:
    links = outbound.extract("see https://example.com/a, and https://example.com/b.", "")
    assert [link["url"] for link in links] == [
        "https://example.com/a",
        "https://example.com/b",
    ]


def test_a_media_host_is_not_a_follow_up_source() -> None:
    links = outbound.extract(
        "https://pbs.twimg.com/media/abc.jpg https://i0.hdslb.com/bfs/archive/x.png", ""
    )
    assert links == []


def test_a_share_shortener_is_kept_so_its_destination_can_be_found() -> None:
    links = outbound.extract("https://t.co/abc123", "")
    assert links == [{"url": "https://t.co/abc123", "host": "t.co"}]


def test_extraction_stops_at_the_limit() -> None:
    body = " ".join(f"https://example.com/{index}" for index in range(20))
    assert len(outbound.extract(body, "", limit=5)) == 5


def test_links_are_grouped_by_the_router_verdict() -> None:
    links = outbound.extract(
        "https://github.com/regrevia/Envoy https://x.com/someone https://example.com/x", ""
    )
    groups = outbound.split_by_verdict(links, read_support_verdict)
    assert groups["supported"] == ["https://github.com/regrevia/Envoy"]
    assert groups["unsupported"] == ["https://x.com/someone"]
    assert groups["unknown"] == ["https://example.com/x"]


def test_a_verdict_that_raises_does_not_drop_a_link() -> None:
    def broken(_url: str) -> str:
        raise RuntimeError("offline")

    groups = outbound.split_by_verdict([{"url": "https://a.test/x", "host": "a.test"}], broken)
    assert groups["unknown"] == ["https://a.test/x"]


def test_the_read_records_links_under_its_own_modality() -> None:
    annotated = outbound.annotate(
        _response("repo https://github.com/regrevia/Envoy"), "https://x.com/someone/status/1"
    )
    item = annotated.coverage.modalities["links"]
    assert item.details["reader"] == "outbound-links"
    assert item.details["links"] == ["https://github.com/regrevia/Envoy"]
    assert item.details["supported"] == ["https://github.com/regrevia/Envoy"]
    assert item.details["followed"] is False
    assert item.returned == 1


def test_the_text_modality_is_left_as_the_reader_built_it() -> None:
    original = _response("no links at all")
    annotated = outbound.annotate(original, "https://x.com/someone/status/1")
    assert annotated is original
    assert set(annotated.coverage.modalities) == {"text"}


def test_a_shortener_is_replaced_by_its_destination(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_send(_client, _method, url, _budget, **_kwargs):
        return httpx.Response(
            200, request=httpx.Request("GET", "https://github.com/regrevia/Envoy")
        )

    monkeypatch.setattr("envoy_cli.fallbacks._send", fake_send)
    links = outbound.expand_shorts([{"url": "https://t.co/abc123", "host": "t.co"}])
    assert links == [{"url": "https://github.com/regrevia/Envoy", "host": "github.com"}]


def test_a_hop_that_never_resolves_keeps_the_short_form(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_send(*_args, **_kwargs):
        raise httpx.ConnectTimeout("no route")

    monkeypatch.setattr("envoy_cli.fallbacks._send", fake_send)
    links = outbound.expand_shorts([{"url": "https://t.co/abc123", "host": "t.co"}])
    assert links == [{"url": "https://t.co/abc123", "host": "t.co"}]


def test_a_hop_into_a_media_host_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_send(_client, _method, _url, _budget, **_kwargs):
        return httpx.Response(
            200, request=httpx.Request("GET", "https://pbs.twimg.com/media/x.jpg")
        )

    monkeypatch.setattr("envoy_cli.fallbacks._send", fake_send)
    assert outbound.expand_shorts([{"url": "https://t.co/abc123", "host": "t.co"}]) == []


def test_only_a_shortener_is_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*_args, **_kwargs):
        raise AssertionError("a normal link must not be re-fetched")

    monkeypatch.setattr("envoy_cli.fallbacks._send", explode)
    links = [{"url": "https://github.com/a/b", "host": "github.com"}]
    assert outbound.expand_shorts(links) == links
