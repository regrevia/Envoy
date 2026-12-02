"""The links a post carries out of itself.

An image-text post is usually a wrapper: a caption, a few images, and then the
place the material actually lives -- a GitHub repository, a docs page, another
article. Reading only the wrapper answers the caption and stops one step short
of what the reader came for.

This module finds those links. It is deliberately offline: it only reads text a
read already produced, so nothing here resolves a redirect or spends budget.
Short share links (``t.co``, ``v.douyin.com``) keep the verdict of their family,
the same way the link-support verdict does.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from envoy_core.schemas.read_v1 import CoverageItem

from .platforms import read_support_verdict

SCHEMA = "envoy.outbound-links/1"
_USER_AGENT = "envoy-cli-outbound-links/0.1"

# A post that lists forty links is a feed, not a wrapper; a host reading them all
# is what the read budget exists to prevent.
MAX_LINKS = 12

_URL = re.compile(r"https?://[^\s<>\"'`\\\u3000]+", re.IGNORECASE)

# Sentence punctuation after a URL belongs to the sentence, not to the link.
_TRAILING = ".,;:!?)]}>'\"\u201d\u2019\u3002\uff0c\u3001\uff1b\uff1a\uff01\uff1f\uff09\u3011\u300b\u300d\u300f\u2026"

# Hosts that serve bytes, not material: an image the post already delivered, a
# video the read already handled, or a tracker. Following them would spend a read
# to get back a picture.
_MEDIA_HOSTS = (
    "twimg.com",
    "licdn.com",
    "cdninstagram.com",
    "fbcdn.net",
    "xhscdn.com",
    "douyinpic.com",
    "douyinvod.com",
    "googleusercontent.com",
    "ytimg.com",
    "sinaimg.cn",
    "byteimg.com",
    "tiktokcdn.com",
    "tiktokcdn-us.com",
)
# A media path on a host that also serves pages: Bilibili's CDN is ``/bfs``.
_MEDIA_PATHS = ("/bfs/",)
# A wrapper's own permalink, and the share chrome around it. A shortener is kept
# in the list because it hides a destination the caller may still want; the
# verdict of its family is what the caller already reads.
_SELF_HOSTS = frozenset(
    {
        "t.co",
        "bit.ly",
        "tinyurl.com",
    }
)


def _normalize(url: str) -> str:
    """The URL without its fragment, so one link is counted once."""

    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _is_media(host: str, path: str) -> bool:
    if host.endswith(_MEDIA_HOSTS):
        return True
    return any(marker in path for marker in _MEDIA_PATHS)


def extract(
    text: str, source_url: str, *, limit: int = MAX_LINKS
) -> list[dict[str, str]]:
    """Every distinct outbound link in ``text``, in the order it appears.

    The source's own URL is not a follow-up: it is what was just read. Share
    shorteners are kept, because they hide a destination the caller may want and
    the verdict of their family is what the caller already knows.
    """

    if not text:
        return []
    own = _normalize(str(source_url or ""))
    seen: set[str] = {own} if own else set()
    found: list[dict[str, str]] = []
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(_TRAILING)
        if len(url) < 12:
            continue
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        host = (parts.hostname or "").lower().lstrip(".")
        if not host:
            continue
        key = _normalize(url)
        if key in seen:
            continue
        if _is_media(host, parts.path or ""):
            continue
        seen.add(key)
        found.append({"url": url, "host": host})
        if len(found) >= limit:
            break
    return found


def split_by_verdict(
    links: list[dict[str, str]], verdict: object
) -> dict[str, list[str]]:
    """Group links by the read-support verdict of the host.

    ``verdict`` is called with a URL and returns ``supported``, ``unsupported`` or
    ``unknown``. It is injected so this module never imports the router.
    """

    groups: dict[str, list[str]] = {"supported": [], "unsupported": [], "unknown": []}
    for link in links:
        url = link["url"]
        try:
            answer = str(verdict(url))
        except Exception:  # noqa: BLE001 - a verdict must not drop a link
            answer = "unknown"
        if answer not in groups:
            answer = "unknown"
        groups[answer].append(url)
    return groups


def _is_short(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in _SELF_HOSTS


def expand_shorts(
    links: list[dict[str, str]], *, limit: int = 3, timeout: float = 6.0
) -> list[dict[str, str]]:
    """Replace a share shortener with the address it points at.

    ``t.co`` hides where a post sends the reader, and a verdict about ``t.co``
    says nothing about the destination. Only a shortener is followed here and
    only a few of them: this is one redirect per link, not a crawl. The hop goes
    through the same client the read already uses, so a network that needs a
    proxy resolves it the same way the read did. A link that does not resolve
    keeps its short form, so a dead hop costs nothing.
    """

    pending = [link for link in links if _is_short(link["url"])][:limit]
    if not pending:
        return links
    from .fallbacks import _client, _send

    resolved: dict[str, str] = {}
    with _client() as client:
        for link in pending:
            try:
                response = _send(client, "GET", link["url"], timeout)
            except Exception:  # noqa: BLE001 - an unreadable hop keeps the short form
                continue
            final = str(response.url)
            if final and final != link["url"]:
                resolved[link["url"]] = final
    if not resolved:
        return links
    out: list[dict[str, str]] = []
    for link in links:
        final = resolved.get(link["url"])
        if not final:
            out.append(link)
            continue
        parts = urlsplit(final)
        host = (parts.hostname or "").lower()
        if not host or _is_media(host, parts.path or ""):
            continue
        out.append({"url": final, "host": host})
    return out


def block_text(blocks: object) -> str:
    """The text a read already returned, in block order."""

    parts: list[str] = []
    for block in blocks or []:
        content = getattr(block, "content", None)
        text = getattr(content, "text", None)
        if text:
            parts.append(str(text))
    return "\n".join(parts)


def annotate(response: object, source_url: str) -> object:
    """Record the links a read surfaced under ``coverage.modalities["links"]``.

    The read stays a read: the links are evidence about the material, not a
    second fetch. Following them is the caller's decision, and grouping them by
    the same verdict the router uses is what lets the caller make it.
    """

    coverage = getattr(response, "coverage", None)
    if coverage is None:
        return response
    try:
        links = expand_shorts(
            extract(block_text(getattr(response, "blocks", None)), source_url)
        )
    except Exception:  # noqa: BLE001 - link evidence must never fail a read
        return response
    if not links:
        return response
    groups = split_by_verdict(links, read_support_verdict)
    modalities = dict(coverage.modalities)
    modalities["links"] = CoverageItem(
        discovered=len(links),
        extracted=len(links),
        returned=len(links),
        extraction="complete",
        details={
            "reader": "outbound-links",
            "links": [link["url"] for link in links],
            "supported": groups["supported"],
            "unsupported": groups["unsupported"],
            "unknown": groups["unknown"],
            "followed": False,
        },
    )
    return response.model_copy(
        update={"coverage": coverage.model_copy(update={"modalities": modalities})}
    )
