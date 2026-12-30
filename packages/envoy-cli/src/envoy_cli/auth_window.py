"""Open the site's own sign-in page, then check whether it actually helped.

Opening a window is not a success signal. The user may sign in, hit a
captcha, or leave the window on a page that still refuses the media, so the
window only marks the request as "a human looked at it"; a separate
headless check decides whether the original link is readable now.
"""

from __future__ import annotations

import time
from urllib.parse import parse_qs, urlparse

from . import authflow
from .browser import browser_profile_dir, harden_context, persistent_context_kwargs, work_page
from .media import interprocess_file_lock

# A site only sets these once a person is actually signed in; their presence in
# the window's profile is harder evidence than any wording on the page.
_SIGNED_IN_COOKIES = {
    "douyin.com": ("sessionid", "sessionid_ss", "sid_tt"),
    "xiaohongshu.com": ("web_session",),
    "bilibili.com": ("SESSDATA",),
    "zhihu.com": ("z_c0",),
    "weibo.com": ("SUB",),
}

# How long a captured sign-in is kept in the profile. Douyin and Xiaohongshu
# set their session cookies without an expiry, which Chromium never writes to
# disk; re-adding them with one keeps the sign-in for the headless runs after
# the window is gone.
_SIGNED_IN_COOKIE_DAYS = 30

_LOGIN_HINTS = (
    "登录",
    "登入",
    "sign in",
    "log in",
    "login",
    "验证",
    "verify",
    "captcha",
    "人机",
    "安全验证",
)


class AuthWindowError(RuntimeError):
    pass


def _signed_in_cookie_names(host: str) -> tuple[str, ...]:
    lowered = (host or "").strip().lower()
    if not lowered:
        return ()
    for domain, names in _SIGNED_IN_COOKIES.items():
        if lowered == domain or lowered.endswith("." + domain):
            return names
    return ()


def _domain_covers(cookie_domain: str, host: str) -> bool:
    domain = (cookie_domain or "").strip().lstrip(".").lower()
    lowered = (host or "").strip().lower()
    if not domain or not lowered:
        return False
    return lowered == domain or lowered.endswith("." + domain)


def _persist_session_cookies(context, host: str) -> int:
    """Give the host's session-only cookies an expiry so they survive the close."""

    try:
        cookies = context.cookies()
    except Exception:
        return 0
    expires = int(time.time()) + _SIGNED_IN_COOKIE_DAYS * 24 * 60 * 60
    keep = []
    for cookie in cookies:
        if not _domain_covers(str(cookie.get("domain") or ""), host):
            continue
        try:
            already_persistent = float(cookie.get("expires") or -1) > 0
        except (TypeError, ValueError):
            already_persistent = False
        value = str(cookie.get("value") or "")
        name = str(cookie.get("name") or "")
        if already_persistent or not value or not name:
            continue
        item = {
            "name": name,
            "value": value,
            "domain": str(cookie.get("domain") or ""),
            "path": str(cookie.get("path") or "/"),
            "expires": expires,
            "httpOnly": bool(cookie.get("httpOnly")),
            "secure": bool(cookie.get("secure")),
        }
        same_site = str(cookie.get("sameSite") or "")
        if same_site in {"Strict", "Lax", "None"}:
            item["sameSite"] = same_site
        keep.append(item)
    if not keep:
        return 0
    try:
        context.add_cookies(keep)
    except Exception:
        return 0
    return len(keep)


def _has_sign_in_cookie(context, host: str) -> bool:
    names = _signed_in_cookie_names(host)
    if not names:
        return False
    try:
        cookies = context.cookies()
    except Exception:
        return False
    return any(
        str(cookie.get("name") or "") in names
        and bool(cookie.get("value"))
        and _domain_covers(str(cookie.get("domain") or ""), host)
        for cookie in cookies
    )


def _lease(timeout_seconds: float):
    lock_path = browser_profile_dir(create=False).parent / "browser-profile.lock"
    return interprocess_file_lock(
        lock_path,
        max_wait_seconds=timeout_seconds,
        busy_message=(
            "Another Envoy browser is using this profile. Close it, or wait for "
            "the run to finish, then try again."
        ),
    )


def open_login_window(
    source_url: str,
    *,
    timeout_seconds: float = 300,
    lease_wait_seconds: float = 15,
) -> dict:
    """Show the real page in a visible window and wait for the human."""

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on install extras
        raise AuthWindowError(
            "A visible sign-in window needs Playwright: run `envoy browser setup`."
        ) from exc

    profile = browser_profile_dir()
    from .authflow import session_cookie_host

    host = session_cookie_host(urlparse(str(source_url or "")).hostname or "")
    started = time.monotonic()
    timed_out = True
    signed_in = False
    pages_seen = 0
    final_url = ""
    with _lease(lease_wait_seconds):
        with sync_playwright() as playwright:
            # The sign-in page is where risk control looks hardest, so this
            # window presents the same UA, locale and timezone as the read that
            # follows it, and carries the same automation-tell removals.
            context = playwright.chromium.launch_persistent_context(
                str(profile),
                **persistent_context_kwargs(False),
            )
            harden_context(context)
            try:
                page = work_page(context)
                try:
                    page.goto(source_url, wait_until="domcontentloaded", timeout=45000)
                except Exception:
                    pass
                final_url = page.url
                deadline = started + float(timeout_seconds)
                while time.monotonic() < deadline:
                    pages = list(context.pages)
                    pages_seen = max(pages_seen, len(pages))
                    if page not in pages:
                        timed_out = False
                        break
                    time.sleep(1.0)
                    try:
                        final_url = page.url
                    except Exception:
                        final_url = ""
                    # Close the window the moment the sign-in lands: a window
                    # left in front of the person is in their way, not help.
                    if _has_sign_in_cookie(context, host):
                        signed_in = True
                        timed_out = False
                        _persist_session_cookies(context, host)
                        break
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    return {
        "opened": True,
        "signed_in": signed_in,
        "closed_after_login": signed_in,
        "timed_out": timed_out,
        "waited_seconds": round(time.monotonic() - started, 1),
        "pages_seen": pages_seen,
        "final_url": authflow.redact_auth_result_url(final_url),
    }


def _safe_verification_diagnostics(details: dict) -> dict:
    """Keep only non-secret diagnostic values and redact every URL field."""

    safe = {}
    for key, value in (details or {}).items():
        if "url" in key.lower():
            if isinstance(value, str):
                safe[key] = authflow.redact_auth_result_url(value)
            elif isinstance(value, (list, tuple)):
                safe[key] = [
                    authflow.redact_auth_result_url(item) if isinstance(item, str) else ""
                    for item in value
                ]
        elif key in {"failure_kind", "final_page_kind", "reason", "code", "backend", "kind", "page_kind"}:
            safe[key] = str(value)[:80]
        elif isinstance(value, (bool, int, float)) or value is None:
            safe[key] = value
    return safe


def verify_source(source_url: str, *, timeout_ms: int = 45000) -> dict:
    """Check the source through the same browser path used by ``envoy_read``."""

    from . import browser

    try:
        with _lease(15):
            page = browser.read_page(
                source_url,
                max_work_seconds=max(1, int(timeout_ms / 1000)),
                allow_visible=False,
            )
    except browser.BrowserRuntimeUnavailable:
        return {
            "page_access": False,
            "media_access": False,
            "headless_reusable": False,
            "reason": "playwright_missing",
        }
    except browser.BrowserReadError as exc:
        reason = exc.failure_kind or "unreachable"
        if isinstance(exc, browser.BrowserRegionUnavailable):
            reason = "region_unavailable"
        elif isinstance(exc, browser.BrowserChallengeRequired):
            reason = "still_behind_login"
        return {
            "page_access": False,
            "media_access": False,
            "headless_reusable": False,
            "reason": reason,
            "error": type(exc).__name__,
            **_safe_verification_diagnostics(exc.diagnostics),
        }

    except Exception as exc:
        playwright_timeout = (
            type(exc).__name__ == "TimeoutError"
            and type(exc).__module__.startswith("playwright.")
        )
        if not isinstance(exc, TimeoutError) and not playwright_timeout:
            return {
                "page_access": False,
                "media_access": False,
                "headless_reusable": False,
                "reason": "verification_failed",
                "error": type(exc).__name__,
            }
        return {
            "page_access": False,
            "media_access": False,
            "headless_reusable": False,
            "reason": "verification_timeout",
            "error": type(exc).__name__,
        }

    title = page.title
    text = page.text
    media_urls = list(page.media_urls)

    lowered = f"{title}\n{text}".lower()
    login_route = browser._looks_like_login_route(page.url)
    looks_like_login = login_route or any(hint in lowered for hint in _LOGIN_HINTS)
    original = urlparse(source_url)
    landed = urlparse(page.url)
    redirected_to_homepage = (
        bool(original.path.strip("/") or original.query)
        and not (landed.path.strip("/") or landed.query)
        and (original.hostname or "").removeprefix("www.")
        == (landed.hostname or "").removeprefix("www.")
    )
    # The reader already recognizes marketplace risk-control shells whose short
    # text otherwise looks like readable content to this verification pass.
    from .reader import _challenge_suggests_marketplace_block

    marketplace_blocked = _challenge_suggests_marketplace_block(page.url, title, text)
    from . import comments
    from .platforms import is_creator_review

    mismatch = None
    locator = comments.target(source_url)
    if locator is not None:
        if not locator or not comments.same_work(page.url, locator):
            mismatch = "target_mismatch"
        elif "comment_id" in locator:
            _, failure = comments.match_target(page.comments, locator)
            if failure:
                mismatch = failure[0]
        elif not any(row.get("text") for row in page.comments) and not (
            locator["platform"] == "douyin" and comments.discussion_excerpt(text)
        ):
            mismatch = "not_visible"
    elif original.hostname in {"www.douyin.com", "douyin.com", "m.douyin.com", "anchor.douyin.com"}:
        query, final = parse_qs(original.query, keep_blank_values=True), parse_qs(landed.query, keep_blank_values=True)
        if ((original.hostname or "").removeprefix("www.") != (landed.hostname or "").removeprefix("www.")
                or original.path.rstrip("/") != landed.path.rstrip("/")
                or any(query.get(k) != final.get(k) for k in
                       ("account_id", "session_id", "room_id", "aweme_id", "modal_id"))):
            mismatch = "target_mismatch"
        elif is_creator_review(source_url):
            # The visible route alone cannot establish the active creator account.
            mismatch = "account_unverified"
    page_matches = not (login_route or redirected_to_homepage or marketplace_blocked or mismatch)
    media_access = page_matches and bool(media_urls)
    headless_reusable = page_matches and (
        media_access or (bool(text.strip()) and not looks_like_login)
    )
    if headless_reusable:
        reason = "readable"
        try:
            from . import authflow

            authflow.mark_profile_session(urlparse(str(source_url or "")).hostname or "")
        except Exception:  # noqa: BLE001 - the verification result still stands
            pass
    elif marketplace_blocked:
        reason = "source_blocked"
    elif redirected_to_homepage:
        reason = "redirected_to_homepage"
    elif looks_like_login:
        reason = "still_behind_login"
    elif mismatch:
        reason = mismatch
    else:
        reason = "empty_content"
    return {
        "page_access": headless_reusable,
        "media_access": media_access,
        "headless_reusable": headless_reusable,
        "reason": reason,
        "media_urls": len(media_urls),
    }
