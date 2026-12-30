"""Run the site login in a local browser across separate tool calls."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from . import authflow, auth_window, process_control
from .media import interprocess_file_lock
from .permissions import restrict_to_owner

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
    "扫码",
    "二维码",
)

FIRST_SHOT_SECONDS = 20.0
DEFAULT_TIMEOUT_SECONDS = 300

# Sites that answer a link with a risk-control page instead of the article put
# their own sign-in entry on a stable path; the picture the user needs is the
# code on that page, not the error text of the blocked one.
_LOGIN_URLS = {
    "zhihu.com": "https://www.zhihu.com/signin",
    "xiaohongshu.com": "https://www.xiaohongshu.com/login",
    "weibo.com": "https://weibo.com/login.php",
    "douyin.com": "https://www.douyin.com/",
    "tiktok.com": "https://www.tiktok.com/login",
    "youtube.com": "https://www.youtube.com/signin",
    "youtu.be": "https://www.youtube.com/signin",
}
_BLOCKED_HINTS = (
    "异常",
    "403",
    "captcha",
    "安全验证",
    "人机",
    "访问受限",
    "forbidden",
    "too many requests",
)
# A risk-control page refuses the sign-in entry itself (Xiaohongshu answers the
# QR create API with error_code 300012 and lands on /website-login/error). No
# scan can clear it: the verdict is about the network egress, so the state must
# say so instead of reporting a sign-in that never happened.
_RISK_CONTROL_HINTS = (
    "安全限制",
    "ip存在风险",
    "ip 存在风险",
    "切换可靠网络",
    "访问过于频繁",
    "请求过于频繁",
    "too many requests",
    "300012",
)
# A page that still sits on the site's sign-in path has not moved past the gate
# even when its wording carries no hint word (a password form, a QR panel).
_LOGIN_PATH_HINTS = ("/login", "/signin", "/sign-in", "/passport", "/auth/", "/sso")


# Which half of the gate the page is waiting on decides what the agent has to
# ask the user for: a code to scan from the site's own app, or a phone number
# followed by an SMS code typed into the page. Both live on the same screen, so
# the words on it are the only discriminator.
_CODE_HINTS = (
    "验证码",
    "短信",
    "手机号",
    "手机号码",
    "verification code",
    "sms",
    "one-time",
    "phone",
    "mobile number",
)
_SCAN_HINTS = ("扫码", "二维码", "扫一扫", "qr", "scan")


def _gate_phase(title: str, text: str, url: str = "") -> str:
    """Name the step the human has to complete, or "" when there is no gate."""

    if not _looks_like_gate(title, text, url):
        return ""
    probe = f"{title} {text}".lower()
    has_code = any(hint in probe for hint in _CODE_HINTS)
    has_scan = any(hint in probe for hint in _SCAN_HINTS)
    if has_code and not has_scan:
        return "waiting_for_code"
    if has_scan:
        return "waiting_for_scan"
    return "waiting_for_scan" if not has_code else "waiting_for_code"


def _looks_like_gate(title: str, text: str, url: str = "") -> bool:
    """True while the page still shows the sign-in/verification step."""

    from .browser import _looks_like_login_route

    try:
        if _looks_like_login_route(url):
            return True
        path = urllib.parse.urlsplit(str(url or "")).path.lower()
    except ValueError:
        path = ""
    if any(hint in path for hint in _LOGIN_PATH_HINTS):
        return True
    probe = f"{title} {text}".lower()
    if not probe.strip():
        return False
    if any(hint in probe for hint in _LOGIN_HINTS):
        return True
    return any(hint in probe for hint in _BLOCKED_HINTS)


def _looks_blocked(text: str) -> bool:
    lowered = text.lower()
    if not text.strip():
        return False
    return any(hint in lowered for hint in _BLOCKED_HINTS)


def _risk_controlled(title: str, text: str, url: str = "") -> bool:
    """True when the site refused the network itself, not the sign-in step."""

    haystack = f"{title}\n{text}\n{url}".lower()
    if not haystack.strip():
        return False
    return any(hint in haystack for hint in _RISK_CONTROL_HINTS)


def _login_url(url: str) -> str:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return url
    for site, login in _LOGIN_URLS.items():
        if host == site or host.endswith("." + site):
            return login
    return url


def _session_dir(action_id: str) -> Path:
    if not authflow.valid_action_id(action_id):
        raise ValueError("Invalid sign-in action ID")
    return authflow.actions_dir() / action_id


def _state_path(action_id: str) -> Path:
    return _session_dir(action_id) / "session.json"


def read_state(action_id: str) -> dict:
    try:
        payload = json.loads(_state_path(action_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    if payload.get("final_url"):
        original = str(payload["final_url"])
        redacted = authflow.redact_auth_result_url(original)
        payload["final_url"] = redacted
        if redacted != original:
            # Scrub legacy OAuth parameters from disk as well as from the result.
            try:
                _write_state(action_id, payload)
            except OSError:
                pass
    reason = str(payload.get("reason") or "")
    if payload.get("reason_code") == "profile_busy" or reason.startswith("profile_busy:"):
        payload["reason"] = "profile_busy: Another browser is using the Envoy profile"
    elif reason and not (
        reason.startswith("the site's network risk control")
        or reason in {
            "playwright_missing",
            "sign_in_failed",
            "The previous sign-in window is still running; close it before switching mode.",
        }
    ):
        # Legacy errors could embed a URL, cookie or command line. Keep only a
        # stable category; detailed local logs are never returned through MCP.
        payload["reason"] = "sign_in_failed"
    return payload


def _write_state(action_id: str, payload: dict) -> None:
    path = _state_path(action_id)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    restrict_to_owner(path.parent, directory=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="")
    restrict_to_owner(tmp)
    os.replace(tmp, path)
    # Windows may apply the destination directory's inherited ACL on replace.
    restrict_to_owner(path)


def _action_start_lock(action_id: str):
    """Serialize worker creation for one action across processes."""

    return interprocess_file_lock(
        _session_dir(action_id) / "start.lock",
        max_wait_seconds=30,
        busy_message="Another sign-in open is already starting this browser session.",
    )


def _retire_previous_handoffs(action_id: str) -> None:
    """A new sign-in may change accounts. Never reuse a previous account's verification."""
    current = authflow.load_auth_action(action_id)
    if not current:
        return

    def site(action):
        return urllib.parse.urlsplit(_login_url(str(action.get("source_url") or ""))).hostname

    host = site(current)
    for other in authflow.list_auth_actions():
        key = other.get("action_id")
        if not key or key == action_id or other.get("status") not in {"pending", "ok", "verifying", "failed"}:
            continue
        if not host or site(other) != host:
            continue
        if other["status"] in {"ok", "verifying"} or read_state(key).get("status") == "signed_in":
            authflow.update_auth_action(key, status="canceled", invalidated_reason="another_sign_in",
                                        last_verification=None)


def _write_worker_state(action_id: str, payload: dict, attempt_id: str) -> bool:
    """Publish worker state only while this attempt still owns the action."""

    current = read_state(action_id)
    if current.get("status") == "canceled":
        return False
    current_attempt = str(current.get("attempt_id") or "")
    if current_attempt and current_attempt != attempt_id:
        return False
    if payload.get("status") == "signed_in":
        _retire_previous_handoffs(action_id)
    safe_payload = dict(payload)
    if safe_payload.get("final_url"):
        safe_payload["final_url"] = authflow.redact_auth_result_url(
            str(safe_payload["final_url"])
        )
    _write_state(
        action_id,
        {**safe_payload, **({"attempt_id": attempt_id} if attempt_id else {})},
    )
    return True


def _pid_alive(pid: object) -> bool:
    # One portable probe: on Windows the Unix answer would terminate the
    # process it was asked about (see process_control).
    return process_control.pid_alive(pid)


def _worker_env() -> dict[str, str]:
    """Give the worker the same code the caller imported.

    `sys.executable` may carry an installed envoy_cli that is older than the
    source tree this process is running. The child would then write session
    state in the older shape, so a field the caller reads (the gate phase)
    would silently go missing while the sign-in itself still worked.
    """

    env = dict(os.environ)
    roots: list[str] = []
    for name in ("envoy_cli", "envoy_core"):
        module = sys.modules.get(name)
        origin = str(getattr(module, "__file__", "") or "")
        if not origin:
            continue
        root = str(Path(origin).resolve().parent.parent)
        if root not in roots:
            roots.append(root)
    if roots:
        existing = env.get("PYTHONPATH", "")
        if existing:
            roots.append(existing)
        env["PYTHONPATH"] = os.pathsep.join(roots)
    return env


def start(
    url: str,
    *,
    action_id: str | None = None,
    purpose: str = "read_source",
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    visible: bool = False,
) -> dict:
    """Open the sign-in page in a detached browser and wait for its first picture."""

    action = authflow.load_auth_action(action_id) if action_id else None
    if action_id and (not action or action.get("status") in {"expired", "canceled"}):
        raise ValueError("Unknown or inactive sign-in action. Open the original link again.")
    if action and url and authflow.validate_auth_url(url) != action["source_url"]:
        raise ValueError("The requested URL does not match this sign-in action.")
    if action is None:
        action = authflow.create_auth_action(url, purpose=purpose, reason="needs_user_action")
    if visible and action.get("allow_visible") is False:
        return {"action_id": action["action_id"], "status": "failed", "reason_code": "background_only",
                "reason": "This action is background-only. No window was opened."}
    action["source_url"] = authflow.validate_auth_url(action.get("source_url") or url)
    action_id = str(action["action_id"])
    work = _session_dir(action_id)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    restrict_to_owner(work, directory=True)

    # A second open can arrive before the first worker writes its PID. Keep the
    # check and spawn in one per-action lock, then register the child immediately.
    with _action_start_lock(action_id):
        state = read_state(action_id)
        running = bool(state) and state.get("status") not in {"signed_in", "canceled", "failed"}
        running = running and _pid_alive(state.get("pid"))
        if running and bool(state.get("visible")) != visible:
            pid = state.get("pid")
            if not process_control.stop_process(pid) and _pid_alive(pid):
                return {
                    "action_id": action_id,
                    "source_url": action.get("source_url"),
                    "status": "failed",
                    "reason": "The previous sign-in window is still running; close it before switching mode.",
                }
            running = False
        captured = state.get("status") == "signed_in" and action.get("status") in {
            "pending", "verifying", "ok",
        }
        if not running and not captured:
            authflow.update_auth_action(action_id, status="pending", last_verification=None)
            attempt_id = secrets.token_hex(8)
            _write_state(
                action_id,
                {
                    "status": "starting",
                    "visible": visible,
                    "attempt_id": attempt_id,
                    "updated_at": time.time(),
                },
            )
            log = work / "session.log"
            cmd = [
                sys.executable,
                "-m",
                "envoy_cli.auth_session",
                "--worker",
                "--url",
                str(action.get("source_url") or url),
                "--action-id",
                action_id,
                "--out",
                str(work),
                "--timeout",
                str(int(timeout_seconds)),
                "--attempt-id",
                attempt_id,
            ]
            cmd.append("--visible" if visible else "--headless")
            with open(log, "ab") as handle:
                restrict_to_owner(log)
                process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=handle,
                    stderr=handle,
                    start_new_session=True,
                    env=_worker_env(),
                )
            current = read_state(action_id)
            if str(current.get("attempt_id") or "") == attempt_id:
                _write_state(
                    action_id,
                    {
                        **current,
                        "status": current.get("status") or "starting",
                        "pid": current.get("pid") or getattr(process, "pid", None),
                        "visible": visible,
                        "attempt_id": attempt_id,
                        "updated_at": time.time(),
                    },
                )

    deadline = time.monotonic() + FIRST_SHOT_SECONDS
    screen_path = ""
    while time.monotonic() < deadline:
        current = read_state(action_id)
        candidate = str(current.get("screenshot") or "")
        if current.get("qr_only") and candidate and Path(candidate).exists():
            screen_path = candidate
            break
        if current.get("status") in {"failed", "signed_in", "canceled"}:
            break
        if current.get("status") == "waiting" and (
            current.get("visible") or current.get("phase") == "waiting_for_code"
        ):
            break
        time.sleep(0.5)

    current = read_state(action_id)
    return {
        "action_id": action_id,
        "host": action.get("host"),
        "source_url": action.get("source_url") or url,
        "status": current.get("status") or ("screenshot_ready" if screen_path else "starting"),
        "screen_path": screen_path,
        "screen_mime": "image/png",
        "browser": "visible" if current.get("visible", visible) else "background",
        "timeout_seconds": int(timeout_seconds),
        "log_path": str(work / "session.log"),
        "browser_pid": current.get("pid"),
        "final_url": current.get("final_url") or "",
        "phase": str(current.get("phase") or ""),
        "egress_blocked": bool(current.get("egress_blocked")),
        "reason": str(current.get("reason") or ""),
        "reason_code": str(current.get("reason_code") or ""),
    }


def status(action_id: str) -> dict:
    """Report whether the human finished, without opening anything."""

    action = authflow.load_auth_action(action_id) or {}
    current = read_state(action_id)
    screen = str(current.get("screenshot") or "") if current.get("qr_only") else ""
    state = current.get("status") or "unknown"
    alive = _pid_alive(current.get("pid"))
    if action.get("status") in {"canceled", "expired"}:
        state = action["status"]
    elif state in {"starting", "waiting"} and not alive:
        state = "not_running"
    payload = {
        "action_id": action_id,
        "host": action.get("host"),
        "source_url": action.get("source_url"),
        "status": state,
        "screen_path": screen if alive and state == "waiting" and screen and Path(screen).exists() else "",
        "screen_mime": "image/png",
        "final_url": current.get("final_url") or "",
        "phase": str(current.get("phase") or ""),
        "browser": "visible" if current.get("visible") else "background",
        "egress_blocked": bool(current.get("egress_blocked")),
        "reason": str(action.get("invalidated_reason") or current.get("reason") or ""),
        "browser_alive": alive,
        "action_status": action.get("status"),
        "action_url": action.get("source_url"),
    }
    if payload["status"] == "signed_in" and action.get("status") == "pending":
        action = authflow.update_auth_action(action_id, status="verifying") or action
        payload["action_status"] = action.get("status")
    return payload


def stop(action_id: str) -> dict:
    """Close the background browser and mark the pause canceled."""

    work = _session_dir(action_id)
    current = read_state(action_id)
    pid = current.get("pid")
    stopped = process_control.stop_process(pid)
    for name in ("sign-in.png", "sign-in.tmp.png", "input.json"):
        (work / name).unlink(missing_ok=True)
    _write_state(
        action_id,
        {**current, "status": "canceled", "updated_at": time.time(), "pid": None},
    )
    authflow.update_auth_action(action_id, status="canceled")
    return {"action_id": action_id, "status": "canceled", "browser_stopped": stopped}


def _page_state(page) -> tuple[str, str, str]:
    try:
        title = page.title()
    except Exception:
        title = ""
    try:
        text = page.inner_text("body", timeout=5000)
    except Exception:
        text = ""
    try:
        url = page.url
    except Exception:
        url = ""
    return title, text, _gate_phase(title, text, url)


def _worker(
    url: str,
    action_id: str,
    out_dir: Path,
    timeout_seconds: int,
    visible: bool,
    attempt_id: str = "",
) -> int:
    from .browser import (
        browser_profile_dir,
        harden_context,
        persistent_context_kwargs,
        _looks_like_login_route,
        work_page,
    )

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _write_worker_state(
            action_id,
            {
                "status": "failed",
                "reason": "playwright_missing",
                "updated_at": time.time(),
            },
            attempt_id,
        )
        return 2

    out_dir.mkdir(parents=True, exist_ok=True)
    shot = out_dir / "sign-in.png"
    shot_tmp = out_dir / "sign-in.tmp.png"
    shot.unlink(missing_ok=True)
    shot_tmp.unlink(missing_ok=True)
    (out_dir / "input.json").unlink(missing_ok=True)
    if not _write_worker_state(
        action_id,
        {
            "status": "starting",
            "pid": os.getpid(),
            "visible": visible,
            "updated_at": time.time(),
        },
        attempt_id,
    ):
        return 0
    signed_in = False
    risk_blocked = False
    status = "waiting"
    phase = ""
    final_url = ""
    host = authflow.session_cookie_host(urllib.parse.urlsplit(url).hostname or "")
    try:
        with sync_playwright() as playwright, auth_window._lease(15):
            # One profile, one browser: the lease keeps a second sign-in from
            # writing the same Chromium directory while this one is open. The
            # direct egress matches every other leg, so a proxy cannot make the
            # sign-in page load somewhere the later read will not.
            context = playwright.chromium.launch_persistent_context(
                str(browser_profile_dir()),
                **persistent_context_kwargs(not visible),
            )
            harden_context(context)
            try:
                page = work_page(context)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                except Exception:
                    pass
                fallback = _login_url(url)
                try:
                    _t0, first_text, _c0 = _page_state(page)
                except Exception:
                    _t0, first_text, _c0 = "", "", ""
                try:
                    first_url = page.url
                except Exception:
                    first_url = url
                official_video_login = fallback in {
                    _LOGIN_URLS["youtube.com"], _LOGIN_URLS["tiktok.com"]
                }
                if (
                    fallback != url
                    and not _looks_like_login_route(first_url)
                    and (_looks_blocked(first_text) or (
                        official_video_login and _looks_like_gate(_t0, first_text, first_url)
                    ))
                ):
                    try:
                        page.goto(fallback, wait_until="domcontentloaded", timeout=45000)
                    except Exception:
                        pass
                    try:
                        _t0, first_text, _c0 = _page_state(page)
                    except Exception:
                        first_text, _c0 = "", ""
                    try:
                        first_url = page.url
                    except Exception:
                        first_url = fallback
                # A page that never showed a gate proves nothing: the link may
                # simply have been readable, and claiming "signed in" would send
                # the caller into a retry loop. Only a page that moved off the
                # gate counts.
                challenged = _looks_like_gate(_t0, first_text, first_url)
                deadline = time.monotonic() + max(30, int(timeout_seconds))
                first_poll = True
                while time.monotonic() < deadline:
                    if page not in context.pages:
                        break
                    if first_poll:
                        # Navigation already paid for this DOM read. Reuse it so
                        # a slow body cannot consume the QR budget twice.
                        _title, text, phase, final_url = _t0, first_text, _c0, first_url
                        first_poll = False
                    else:
                        _title, text, phase = _page_state(page)
                        try:
                            final_url = page.url
                        except Exception:
                            final_url = ""
                    if not visible and phase == "waiting_for_scan":
                        try:
                            qr = page.locator(
                                'img[alt*="二维码"], img[alt*="QR" i], canvas[aria-label*="二维码"], '
                                'canvas[aria-label*="QR" i], img[class*="qrcode" i], canvas[class*="qrcode" i]'
                            ).first
                            if qr.is_visible():
                                qr.screenshot(path=str(shot_tmp), timeout=1500)
                                restrict_to_owner(shot_tmp)
                                os.replace(shot_tmp, shot)
                                restrict_to_owner(shot)
                            else:
                                shot.unlink(missing_ok=True)
                        except Exception:
                            shot.unlink(missing_ok=True)
                    else:
                        shot.unlink(missing_ok=True)
                    if not _write_worker_state(
                        action_id,
                        {
                            "status": "waiting",
                            "pid": os.getpid(),
                            "visible": visible,
                            "phase": phase,
                            "screenshot": str(shot) if shot.exists() else "",
                            "qr_only": shot.exists(),
                            "final_url": final_url,
                            "updated_at": time.time(),
                        },
                        attempt_id,
                    ):
                        break
                    if _risk_controlled(_title, text, final_url):
                        risk_blocked = True
                        break
                    # The session cookie the site itself sets is harder
                    # evidence than any text on the page: it survives a
                    # post-login interstitial that still reads like a gate.
                    if challenged and auth_window._has_sign_in_cookie(context, host):
                        signed_in = True
                        break
                    if (
                        challenged
                        and len(text.strip()) > 20
                        and not _looks_like_gate(_title, text, final_url)
                    ):
                        signed_in = True
                        break
                    if _looks_like_gate(_title, text, final_url):
                        challenged = True
                    time.sleep(1.5)
                status = "failed" if risk_blocked else ("signed_in" if signed_in else "waiting")
                if status == "signed_in":
                    # A session cookie with no expiry dies with this context, so
                    # the profile on disk would still look anonymous to the next
                    # headless read. Give those cookies a horizon while the
                    # context can still write them.
                    try:
                        auth_window._persist_session_cookies(context, host)
                    except Exception:  # noqa: BLE001 - closing the browser still matters
                        pass
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    except TimeoutError:
        # Another Envoy browser holds the profile. Failing fast is the honest
        # answer: two Chromium instances on one profile corrupt each other.
        _write_worker_state(
            action_id,
            {
                "status": "failed",
                "reason": "profile_busy: Another browser is using the Envoy profile",
                "reason_code": "profile_busy",
                "updated_at": time.time(),
            },
            attempt_id,
        )
        return 2
    except Exception as exc:  # pragma: no cover - depends on the local browser
        shot.unlink(missing_ok=True)
        shot_tmp.unlink(missing_ok=True)
        # Chromium reports an external profile owner as TargetClosedError rather
        # than as a timeout on Envoy's own lease. Preserve that distinction for
        # the caller instead of hiding it behind a generic browser failure.
        busy = any(marker in str(exc).lower() for marker in (
            "process_singleton",
            "profile is already in use",
            "singletonlock",
        ))
        _write_worker_state(
            action_id,
            {
                "status": "failed",
                "reason": (
                    "profile_busy: Another browser is using the Envoy profile"
                    if busy else f"{type(exc).__name__}: browser launch failed"
                ),
                "reason_code": "profile_busy" if busy else "browser_launch_failed",
                "updated_at": time.time(),
            },
            attempt_id,
        )
        return 2 if busy else 1
    shot.unlink(missing_ok=True)
    shot_tmp.unlink(missing_ok=True)
    if status == "signed_in":
        # The browser is closed now, so the profile's cookies are on disk. Only
        # this marker makes the cheap legs (page fetch, yt-dlp jar) pay for a
        # profile read; a public link never touches the browser.
        try:
            authflow.mark_profile_session(host)
        except Exception:  # noqa: BLE001 - the record must still be written
            pass
    _write_worker_state(
        action_id,
        {
            "status": status,
            "pid": None,
            "visible": visible,
            "final_url": final_url,
            "phase": "" if signed_in else phase,
            "egress_blocked": risk_blocked,
            "reason": (
                "the site's network risk control refused the sign-in page itself, "
                "so this sign-in cannot clear it; a different network egress is "
                "what the site asks for"
                if risk_blocked
                else ""
            ),
            "updated_at": time.time(),
        },
        attempt_id,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="envoy-auth-session")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--url", default="")
    parser.add_argument("--action-id", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--attempt-id", default="")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--visible", action="store_true")
    group.add_argument("--headless", action="store_true")
    args = parser.parse_args(argv)
    if not args.worker or not args.action_id:
        parser.error("internal worker entry point")
    return _worker(
        args.url,
        args.action_id,
        Path(args.out or _session_dir(args.action_id)),
        args.timeout,
        bool(args.visible),
        args.attempt_id,
    )


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main())
