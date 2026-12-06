"""The public guidance must say what the router actually decides.

A first-time user can meet three answers for the same link: the support page,
the Skill, and the prompt hook. This file pins all three to
``read_support_verdict`` so a later verdict change cannot leave a stale page
behind, and a doc edit cannot promise a read the code refuses.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for source in (
    ROOT / "packages" / "envoy-core" / "src",
    ROOT / "packages" / "envoy-cli" / "src",
):
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))

from envoy_cli.hooks import HOOK_MARKER, build_prompt_context
from envoy_cli.platforms import read_support_verdict


MATRIX = ROOT / "docs" / "link-support-matrix.md"
SKILL = ROOT / "integrations" / "skills" / "envoy" / "SKILL.md"
INSTALL = ROOT / "integrations" / "skills" / "envoy" / "INSTALL.md"

YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
YOUTU_BE = "https://youtu.be/dQw4w9WgXcQ"
TIKTOK = "https://www.tiktok.com/@creator/video/7300000000000000000"
INSTAGRAM_ITEM = "https://www.instagram.com/reel/CxAbCdEfGh/"
INSTAGRAM_PROFILE = "https://www.instagram.com/somecreator/"
X_POST = "https://x.com/somecreator/status/1700000000000000000"
TWITTER_POST = "https://twitter.com/somecreator/status/1700000000000000000"
MOBILE_X_POST = "https://mobile.x.com/somecreator/status/1700000000000000000"
MOBILE_TWITTER_POST = "https://mobile.twitter.com/somecreator/status/1700000000000000000"
REGISTRY_PACKAGE = "https://registry.npmjs.org/left-pad"
BILIBILI_AV = "https://www.bilibili.com/video/av170001"
XIAOHONGSHU = "https://www.xiaohongshu.com/explore/66f0000000000000000000"
DAILYMOTION = "https://www.dailymotion.com/video/x8abcdef"

# The overseas links a first-time user is most likely to paste.
LIVE_VERDICTS = [
    (YOUTUBE, "supported"),
    (YOUTU_BE, "supported"),
    (TIKTOK, "supported"),
    (INSTAGRAM_ITEM, "unsupported"),
    (INSTAGRAM_PROFILE, "unknown"),
    (X_POST, "supported"),
    (TWITTER_POST, "supported"),
    (MOBILE_X_POST, "supported"),
    (MOBILE_TWITTER_POST, "supported"),
    (REGISTRY_PACKAGE, "supported"),
    (BILIBILI_AV, "supported"),
    ("https://x.com/somecreator", "unsupported"),
    (XIAOHONGSHU, "unknown"),
    (DAILYMOTION, "unknown"),
]

# Tokens the support page has to answer for, each paired with its verdict.
DOC_ROWS = [
    ("youtube.com/watch", "supported"),
    ("youtu.be/<id>", "supported"),
    ("/video/av<ID>", "supported"),
    ("bili2233.cn", "supported"),
    ("registry.npmjs.org/<package>", "supported"),
    ("tiktok.com", "supported"),
    ("vm.tiktok.com", "supported"),
    ("instagram.com/p/", "unsupported"),
    ("`x.com`, `twitter.com` single post", "supported"),
    ("`x.com`, `twitter.com` profile", "unsupported"),
    ("instagram.com/<user>/", "unknown"),
    ("xiaohongshu.com", "unknown"),
    ("dailymotion.com", "unknown"),
    ("linkedin.com", "unsupported"),
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("url,verdict", LIVE_VERDICTS)
def test_the_router_still_returns_this_verdict(url: str, verdict: str) -> None:
    assert read_support_verdict(url) == verdict


@pytest.mark.parametrize("token,verdict", DOC_ROWS)
def test_support_page_states_the_live_verdict(token: str, verdict: str) -> None:
    doc = _read(MATRIX)
    rows = [
        line
        for line in doc.splitlines()
        if token in line and line.lstrip().startswith("|")
    ]
    assert rows, f"{MATRIX} has no row for {token}"
    assert any(f"`{verdict}`" in row for row in rows), (
        f"{MATRIX} does not state {verdict} for {token}: {rows}"
    )


def test_support_page_is_readable_in_english() -> None:
    doc = _read(MATRIX)
    assert "This page is the public answer" in doc
    assert "`read_support_verdict()`" in doc


def test_support_page_names_the_guard_that_keeps_it_honest() -> None:
    assert "tests/test_link_support_docs.py" in _read(MATRIX)


def _skill_video_section() -> str:
    text = _read(SKILL)
    start = text.index("## Common Video Links")
    return text[start : text.index("\n## ", start + 1)]


def test_skill_sends_no_instagram_item_through_envoy_read() -> None:
    section = _skill_video_section()
    send_sentence = section[: section.index("\n\n")]
    assert "Instagram" not in send_sentence or "Do not send" in send_sentence
    assert "Instagram items" in section


def test_skill_keeps_x_and_twitter_out_of_the_send_list() -> None:
    section = _skill_video_section()
    send_sentence = section[: section.index("\n\n")]
    assert "X/Twitter" not in send_sentence
    assert "`unsupported`" in section


def test_skill_and_hook_agree_on_an_instagram_item() -> None:
    section = _skill_video_section()
    context = build_prompt_context([INSTAGRAM_ITEM], language="en")
    assert "Do not call Envoy tools" in context
    assert INSTAGRAM_ITEM not in context.split("Do not call Envoy tools")[0]
    assert "unsupported" in section


def test_skill_and_hook_agree_on_an_x_post() -> None:
    post = build_prompt_context([X_POST], language="en")
    profile = build_prompt_context(["https://x.com/somecreator"], language="en")
    assert "Read these links with `envoy_read`" in post
    assert "Do not call Envoy tools" not in post
    assert "Do not call Envoy tools" in profile
    assert "`x.com`" in _skill_video_section()


def test_skill_and_hook_cover_mobile_x_and_bilibili_aliases() -> None:
    mobile = build_prompt_context([MOBILE_X_POST], language="en")
    assert "Read these links with `envoy_read`" in mobile
    assert "Do not call Envoy tools" not in mobile
    section = _skill_video_section()
    assert "mobile.twitter.com" in section
    assert "bili2233.cn" in section
    assert "`aid`" in section
    assert "registry.npmjs.org/<package>" in section


def test_hook_still_routes_youtube_to_envoy() -> None:
    context = build_prompt_context([YOUTUBE], language="en")
    assert context.startswith(HOOK_MARKER)
    assert "Read these links with `envoy_read`" in context
    assert "Do not call Envoy tools" not in context


def test_hook_splits_a_mixed_prompt_by_verdict() -> None:
    profile = "https://x.com/somecreator"
    context = build_prompt_context([YOUTUBE, profile], language="en")
    confident, refused = context.split("Do not call Envoy tools")
    assert YOUTUBE in confident
    assert profile in refused
    assert profile not in confident


def test_install_does_not_point_at_a_missing_document() -> None:
    install = _read(INSTALL)
    assert "COMPATIBILITY.md" not in install
    assert "docs/link-support-matrix.md" in install
    assert (ROOT / "docs" / "link-support-matrix.md").is_file()
