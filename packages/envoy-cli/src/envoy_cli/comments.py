"""Read only explicit, visible comment targets on a single detail page."""

import re
from urllib.parse import parse_qsl, urlencode, urlparse

_KEYS = ("comment_id", "reply_id")
_TIEBA = {"tieba.baidu.com"}
_WEIBO = {"weibo.com", "www.weibo.com", "m.weibo.cn"}
_DOUYIN = {"douyin.com", "www.douyin.com", "m.douyin.com"}
_ID = re.compile(r"[0-9]{1,24}")


def target(url):
    parsed = urlparse(url)
    host = parsed.hostname
    if host not in _TIEBA | _WEIBO | _DOUYIN | {"v.douyin.com"}:
        return None
    tieba = host in _TIEBA
    weibo = host in _WEIBO
    section = parsed.fragment == "comments" and (
        tieba or weibo or host == "v.douyin.com" or parsed.path.startswith(("/video/", "/note/"))
    )
    if tieba and not parsed.path.startswith("/p/"):
        return None
    if weibo and not re.match(r"/(?:[0-9]+|detail|status)/", parsed.path):
        return None
    names = {"pid": "comment_id", "cid": "reply_id", "spid": "reply_id"} if tieba else {
        key: key for key in _KEYS
    }
    if weibo:
        names["cid"] = "comment_id"
    ids = {}
    params = {}
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if key in names:
            if names[key] in ids or not _ID.fullmatch(value):
                return {}
            if tieba and value == "0":
                continue
            ids[names[key]] = value
            params[key] = value
        elif tieba and key == "pn" and re.fullmatch("[1-9][0-9]{0,5}", value):
            params[key] = value
    if tieba and _ID.fullmatch(parsed.fragment):
        if not ids:
            ids["comment_id"] = params["pid"] = parsed.fragment
        elif parsed.fragment not in ids.values():
            return {}
    if not ids and not section:
        return None
    if ids and ("comment_id" not in ids or ids.get("reply_id") == ids["comment_id"]):
        return {}
    if tieba:
        work = re.fullmatch(r"/p/([0-9]{1,24})/?", parsed.path)
        platform = "tieba"
    elif weibo:
        work = re.fullmatch(r"/(?:[0-9]+|detail|status)/([A-Za-z0-9]{1,32})/?", parsed.path)
        platform = "weibo"
    else:
        work = re.fullmatch(r"/(?:video|note)/([0-9]{1,24})/?", parsed.path)
        platform = "douyin"
        host = "www.douyin.com"
    if not work:
        return {}
    fragment = "comments" if not ids else parsed.fragment if tieba and _ID.fullmatch(parsed.fragment) else ""
    clean = parsed._replace(scheme="https", netloc=host, path=parsed.path.rstrip("/"),
                            params="", query=urlencode(params), fragment=fragment)
    return {"platform": platform, "work_id": work[1], **ids, "url": clean.geturl()}


def resolved_target(original_url, final_url):
    """Bind explicit short-link IDs to one resolved work, never replace conflicting IDs."""
    final = target(final_url)
    original = target(original_url)
    if original is None:
        return final
    source, landed = urlparse(original_url), urlparse(final_url)
    if source.hostname == "v.douyin.com" and landed.hostname in _DOUYIN:
        original = target(landed._replace(query=source.query, fragment=source.fragment).geturl())
        if final is None:
            return original
        if original and final and all(original.get(key) == final.get(key) for key in _KEYS):
            return final
        return {}
    return final if original == final else {}


def discussion_url(url, goal):
    """Route a discussion request, never an instruction to write a comment."""
    page = urlparse(url)
    if not isinstance(goal, str) or not goal or page.hostname not in _DOUYIN | {"v.douyin.com"}:
        return url
    if page.hostname in _DOUYIN and not re.fullmatch(r"/(?:video|note)/[0-9]+/?", page.path):
        return url
    if target(url) is not None:
        return url
    if re.search(r"(?:不要|不用|别|无需|忽略|跳过|不看|排除|写|发布一条|发一条|拟|撰写|生成).{0,8}评论|"
                 r"\b(?:skip|ignore|without|exclude|write|post|no)\b.{0,20}\bcomments?\b", goal, re.I):
        return url
    if re.search(r"评论区|热评|高赞评论|(?:看|读|提取|整理|分析|汇总|总结|收集|获取|查).{0,16}评论|"
                 r"^评论$|\bcomments\b|\bcomment section\b", goal.strip(), re.I):
        return page._replace(fragment="comments").geturl()
    return url


def open_discussion(page, locator):
    """Open only the one visible discussion toggle on the requested public work."""
    if not same_work(page.url, locator):
        return
    try:
        panel = '[data-e2e="comment-list"]:visible'
        if not page.locator(panel).count():
            toggle = page.locator('[data-e2e="feed-comment-icon"]:visible')
            if toggle.count() != 1 or not same_work(page.url, locator):
                return
            work = toggle.evaluate("el => el.closest('[data-aweme-id]')?.dataset.awemeId")
            if work and work != locator["work_id"]:
                return
            toggle.click(timeout=1200)
        page.locator(panel + ' [data-e2e="comment-item"]:visible').first.wait_for(timeout=2500)
    except Exception:
        # A missing or stale control is not evidence that there are no comments.
        return


def same_work(url, locator):
    landed = urlparse(url)
    source = urlparse(locator["url"])
    hosts = _DOUYIN if locator["platform"] == "douyin" else {source.hostname}
    if landed.hostname not in hosts or landed.path.rstrip("/") != source.path:
        return False
    if "comment_id" not in locator:
        return True
    other = target(url)
    return other is None or (bool(other) and all(
        other.get(key) == locator.get(key) for key in _KEYS if key in other
    ))


def visible_comments(page, url):
    locator = target(url)
    if not locator or not same_work(str(page.url), locator):
        return ()
    try:
        rows = page.evaluate(r"""target => {
            const rows = [];
            const tieba = target.platform === 'tieba';
            const weibo = target.platform === 'weibo';
            const ids = [target.comment_id, target.reply_id].filter(Boolean);
            const selector = tieba ? '.l_post,.lzl_single_post' : weibo ?
                '[data-comment-id],.list_li[comment_id],.comment-item[data-id],[id^="comment_"]' :
                '[data-comment-id]';
            const visible = el => el.checkVisibility({visibilityProperty:true, opacityProperty:true});
            // Preserve decimal IDs longer than JavaScript's safe integer range.
            const field = (el, key) => el?.getAttribute('data-field')?.match(
                new RegExp('"' + key + '"\\s*:\\s*"?([0-9]+)"?(?=\\s*[,}])'))?.[1];
            const idOf = el => tieba ? el.dataset.spid || field(el, 'spid') || el.dataset.pid || field(el, 'post_id') :
                el.dataset.commentId || el.getAttribute('comment_id') || el.dataset.id ||
                el.id.match(/^comment_([0-9]+)$/)?.[1];
            for (const el of document.querySelectorAll(selector)) {
                const id = idOf(el);
                if (!id || !/^[0-9]{1,24}$/.test(id) || (ids.length && !ids.includes(id)) || !visible(el)) continue;
                const root = el.closest('[data-aweme-id]');
                let work = root?.dataset.awemeId;
                if (tieba) {
                    const post = el.closest('.l_post');
                    if (!post || !post.closest('#j_p_postlist,.p_postlist')) continue;
                    if (post === el && field(post, 'post_no') === '1' && !target.reply_id) continue;
                    work = field(post, 'thread_id') || target.work_id;
                } else if (weibo) {
                    const thread = el.closest('[data-status-id],.WB_feed_repeat,.comment-list,.comments,#comment');
                    if (!thread) continue;
                    work = el.closest('[data-status-id]')?.dataset.statusId || target.work_id;
                }
                if (work !== target.work_id) continue;
                const body = tieba ? '.d_post_content,.lzl_content_main' :
                    weibo ? '.WB_text,.comment-text,[data-comment-text],.weibo-text' :
                    '[data-e2e="comment-content"],[data-comment-text]';
                const bodies = [...el.querySelectorAll(body)]
                    .filter(x => x.closest(selector) === el && !x.querySelector(selector) && visible(x));
                const text = bodies.length === 1 ? bodies[0].innerText.trim() : '';
                const ancestor = el.parentElement?.closest(selector);
                const parent = el.dataset.parentId || el.getAttribute('root_comment_id') ||
                    (ancestor && idOf(ancestor));
                if (ancestor && parent !== idOf(ancestor)) continue;
                if (!ids.length && !text) continue;
                rows.push({id, work, parent, text:text.slice(0,4096), truncated:text.length > 4096});
                if (rows.length >= (ids.length ? 3 : 50)) break;
            }
            if (!rows.length && !ids.length && target.platform === 'douyin') {
                const panels = [...document.querySelectorAll('[data-e2e="comment-list"]')].filter(visible);
                if (panels.length !== 1) return [];
                const item = '[data-e2e="comment-item"]';
                for (const el of panels[0].querySelectorAll(item)) {
                    const work = el.closest('[data-aweme-id]')?.dataset.awemeId;
                    if ((work && work !== target.work_id) || el.parentElement.closest(item) || !visible(el)) continue;
                    const text = el.innerText.trim();
                    if (text) rows.push({work:target.work_id, excerpt:true, text:text.slice(0,4096),
                                        truncated:text.length > 4096});
                    if (rows.length === 50) break;
                }
            }
            return rows;
        }""", locator)
        return tuple(rows or ())
    except Exception:
        return ({"capture_failed": True},)


def match_target(rows, locator):
    """Apply identical target and parent checks to reads and post-login verification."""
    lines = []
    for key in _KEYS:
        if key not in locator:
            continue
        matches = [row for row in rows if row.get("work") == locator["work_id"]
                   and row.get("id") == locator[key]]
        if len(matches) > 1:
            return [], ("ambiguous", "Multiple elements match the requested comment.")
        if not matches or not matches[0].get("text"):
            return [], ("not_visible", "Work opened, target comment not visible. Provide text or a screenshot.")
        if key == "reply_id" and matches[0].get("parent") != locator["comment_id"]:
            return [], ("ambiguous", "Cannot verify the reply's parent.")
        lines.append(matches[0]["text"])
    return lines, None


def discussion_excerpt(text):
    """Only a bounded discussion, never infer IDs or parentage from display order."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines.count("全部评论") != 1:
        return ""
    lines = lines[lines.index("全部评论") + 1:]
    if "暂时没有更多评论" not in lines:
        return ""
    lines = lines[:lines.index("暂时没有更多评论")]
    if "相关推荐" in lines or "回复" not in lines:
        return ""
    if "大家都在搜：" in lines:
        lines = lines[lines.index("大家都在搜：") + 2:]
    elif "后发表评论" in lines:
        lines = lines[lines.index("后发表评论") + 1:]
    if "回复" not in lines:
        return ""
    return "\n".join(lines[:len(lines) - lines[::-1].index("回复")])[:16000]


def read_comment(request, locator, dns_cache):
    from . import reader as r

    platform = locator.get("platform")
    if not platform:
        host = urlparse(request.source.url).hostname
        platform = "tieba" if host in _TIEBA else "weibo" if host in _WEIBO else "douyin"
    name = platform + "_comment"

    def blocked(status, message):
        return r._blocked(request, r.ErrorCode.SOURCE_UNAVAILABLE, message,
                          details={"reader": name, "comment_status": status})

    if not locator:
        return blocked("ambiguous", "No unique comment locator. Provide the comment text or screenshot.")
    page, error = r._read_with_isolated_browser(request, locator["url"], dns_cache)
    if error:
        code = r._browser_read_failure_code(error)
        return r._blocked(request, code, "Could not access the target comment.",
                          action_required=code in {r.ErrorCode.CHALLENGE_REQUIRED, r.ErrorCode.AUTH_REQUIRED},
                          details=r._browser_failure_details(error, {"reader": name}))
    if not same_work(page.url, locator):
        return blocked("work_mismatch", "Could not verify the requested work and comment.")
    if any(row.get("capture_failed") for row in page.comments):
        return blocked("capture_failed", "Unable to inspect the comment section. Retry or provide a screenshot.")
    lines = []
    excerpt = ""
    section = "comment_id" not in locator
    if section:
        seen = set()
        for row in page.comments:
            if row.get("work") != locator["work_id"] or not row.get("text"):
                continue
            if row.get("excerpt") and platform == "douyin":
                excerpt = True
                lines.append(row["text"])
                continue
            label = row["id"]
            if label in seen:
                return blocked("ambiguous", "Duplicate visible comment IDs. Cannot verify the thread.")
            seen.add(label)
            if row.get("parent"):
                label += " → " + row["parent"]
            lines.append(f'[{label}] {row["text"]}')
        if not lines and platform == "douyin":
            excerpt = discussion_excerpt(page.text)
            if excerpt:
                lines.append(excerpt)
        if not lines:
            return blocked("not_visible", "No visible comments could be verified. The thread may be collapsed.")
    else:
        lines, failure = match_target(page.comments, locator)
        if failure:
            return blocked(*failure)
    result = r._parse_text_source(request, {"url": locator["url"], "mime_type": "text/plain",
                                           "data": "\n\n".join(lines if section else reversed(lines)).encode()})
    result.coverage.modalities["text"].details.update(
        reader=name, comment_status="visible_subset" if section else "matched", **locator
    )
    coverage = result.coverage.modalities["text"]
    coverage.details["work_url"] = locator["url"].split("?")[0].split("#")[0]
    if not section:
        coverage.details["target_id"] = locator.get("reply_id", locator["comment_id"])
        # Only cite literal timestamps in the selected comment, never its parent.
        selected = lines[-1]
        delivered = coverage.details["returned_chars"]
        coverage.details["explicit_timecodes"] = list(dict.fromkeys(
            match.group() for match in re.finditer(r"(?<![0-9:])(?:[0-9]{1,2}:)?[0-5]?[0-9]:[0-5][0-9](?![0-9:])", selected)
            if match.end() <= delivered
        ))[:16]
        coverage.details["draft_eligible"] = result.result == r.ReadResult.READY and not any(
            row.get("truncated") for row in page.comments
        )
    if section:
        coverage.details.update(complete=False, draft_eligible=False)
        if excerpt:
            coverage.details.update(comment_status="visible_excerpt")
            coverage.unresolved.append("Visible discussion only. Comment IDs and reply relationships are unverified.")
        else:
            coverage.details.update(visible_count=len(lines))
        coverage.unresolved.append("Visible comments only. Collapsed or unloaded replies may be missing.")
    if any(row.get("truncated") for row in page.comments):
        coverage.unresolved.append("Long comment text was clipped at 4096 characters.")
    if coverage.unresolved:
        coverage.extraction = "partial"
        result.result = r.ReadResult.PARTIAL
    return result
