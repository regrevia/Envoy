"""Read only explicit, visible comment targets on a single Douyin detail page."""

import re
from urllib.parse import parse_qsl, urlencode, urlparse

_KEYS = ("comment_id", "reply_id")


def target(url):
    parsed = urlparse(url)
    if parsed.hostname not in {"douyin.com", "www.douyin.com", "m.douyin.com", "v.douyin.com"}:
        return None
    pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k in _KEYS]
    if not pairs:
        return None
    ids = dict(pairs)
    work = re.fullmatch(r"/(video|note)/([0-9]{1,24})/?", parsed.path)
    if (not work or len(pairs) != len(ids) or "comment_id" not in ids
            or any(not re.fullmatch("[0-9]{1,24}", v) for v in ids.values())
            or ids.get("reply_id") == ids["comment_id"]):
        return {}
    return {"work_id": work[2], **ids, "url": f"https://www.douyin.com/{work[1]}/{work[2]}?{urlencode(ids)}"}


def visible_comments(page, url):
    locator = target(url)
    if not locator:
        return ()
    try:
        rows = page.evaluate("""ids => {
            const rows = [];
            for (const el of document.querySelectorAll('[data-comment-id]')) {
                const id = el.dataset.commentId;
                if (!ids.includes(id) || !el.checkVisibility({visibilityProperty:true, opacityProperty:true})) continue;
                const root = el.closest('[data-aweme-id]');
                if (!root) continue;
                const bodies = [...el.querySelectorAll('[data-e2e="comment-content"],[data-comment-text]')]
                    .filter(x => x.closest('[data-comment-id]') === el && !x.querySelector('[data-comment-id]')
                        && x.checkVisibility({visibilityProperty:true, opacityProperty:true}));
                const text = bodies.length === 1 ? bodies[0].innerText.trim() : '';
                rows.push({id, work:root.dataset.awemeId, parent:el.dataset.parentId ||
                    el.parentElement?.closest('[data-comment-id]')?.dataset.commentId, text:text.slice(0,4096)});
                if (rows.length > 2) break;
            }
            return rows;
        }""", [locator[k] for k in _KEYS if k in locator])
        return tuple(rows or ())
    except Exception:
        return ()


def read_comment(request, locator, dns_cache):
    from . import reader as r

    def blocked(status, message):
        return r._blocked(request, r.ErrorCode.SOURCE_UNAVAILABLE, message,
                          details={"reader": "douyin_comment", "comment_status": status})

    if not locator:
        return blocked("ambiguous", "No unique comment locator. Provide the comment text or screenshot.")
    page, error = r._read_with_isolated_browser(request, locator["url"], dns_cache)
    if error:
        code = r._browser_read_failure_code(error)
        return r._blocked(request, code, "Could not access the target comment.",
                          action_required=code in {r.ErrorCode.CHALLENGE_REQUIRED, r.ErrorCode.AUTH_REQUIRED},
                          details=r._browser_failure_details(error, {"reader": "douyin_comment"}))
    if (urlparse(page.url).hostname not in {"www.douyin.com", "douyin.com", "m.douyin.com"}
            or urlparse(page.url).path.rstrip("/") != urlparse(locator["url"]).path):
        return blocked("work_mismatch", "Could not verify the requested work and comment.")
    lines = []
    for key in _KEYS:
        if key not in locator:
            continue
        matches = [row for row in page.comments if row.get("work") == locator["work_id"]
                   and row.get("id") == locator[key]]
        if len(matches) > 1:
            return blocked("ambiguous", "Multiple elements match the requested comment.")
        if not matches or not matches[0].get("text"):
            return blocked("not_visible", "Work opened, target comment not visible. Provide text or a screenshot.")
        if key == "reply_id" and matches[0].get("parent") != locator["comment_id"]:
            return blocked("ambiguous", "Cannot verify the reply's parent.")
        lines.append(matches[0]["text"])
    result = r._parse_text_source(request, {"url": locator["url"], "mime_type": "text/plain",
                                           "data": "\n\n".join(reversed(lines)).encode()})
    result.coverage.modalities["text"].details.update(
        reader="douyin_comment", comment_status="matched", **locator
    )
    return result
