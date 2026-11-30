"""A background sign-in session for links that need a human.

A model cannot see a login page, and asking the user to find a terminal is the
wrong shape for a chat. This session keeps the site's own sign-in page open in a
browser of its own, publishes a screenshot of that page (usually the QR code the
site wants scanned) so the agent can hand the picture to the user, and records
when the sign-in actually worked so the original link can be read afterwards.

The browser is a separate process on purpose: the agent's turn ends right after
the screenshot is delivered, the page stays open while the user scans, and a
later call inspects the record instead of holding a request open.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
import unicodedata
import urllib.parse
from pathlib import Path

from . import authflow, auth_window, process_control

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

    try:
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
    return authflow.actions_dir() / str(action_id)


def _state_path(action_id: str) -> Path:
    return _session_dir(action_id) / "session.json"


def read_state(action_id: str) -> dict:
    try:
        payload = json.loads(_state_path(action_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_state(action_id: str, payload: dict) -> None:
    path = _state_path(action_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="")
    os.replace(tmp, path)


def _input_path(action_id: str) -> Path:
    return _session_dir(action_id) / "input.json"


def _clean_phone(value: object) -> str:
    """Keep only what a sign-in form can use: digits, plus a leading +code."""

    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    plus = text.startswith("+")
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits:
        return ""
    return ("+" if plus else "") + digits


def _clean_code(value: object) -> str:
    """SMS codes arrive pasted with spaces or full-width digits; strip both."""

    text = unicodedata.normalize("NFKC", str(value or ""))
    return "".join(ch for ch in text if ch.isdigit())


def submit_input(
    action_id: str,
    *,
    phone: str = "",
    code: str = "",
) -> dict:
    """Hand a phone number or an SMS code to the browser that is already open.

    The sign-in page lives in another process, so the value travels through a
    file the worker polls: the agent never needs the page handle, and a user who
    types the code into the chat gets it onto the page they cannot reach.
    """

    phone = _clean_phone(phone)
    code = _clean_code(code)
    if not phone and not code:
        return {"action_id": action_id, "status": "rejected", "reason": "nothing to submit"}
    current = read_state(action_id)
    if current.get("status") in {"signed_in", "canceled", "failed"}:
        return {
            "action_id": action_id,
            "status": str(current.get("status")),
            "reason": "the sign-in session already ended",
        }
    path = _input_path(action_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Carry forward the stamp of the half that already went in, so sending the
    # code after the number does not put the number back on the page.
    stamp = read_input(action_id)
    payload = {
        "phone": phone,
        "code": code,
        "queued_at": time.time(),
        "applied_at": 0,
    }
    for key in ("phone_applied_at", "code_applied_at"):
        if stamp.get(key):
            payload[key] = stamp[key]
    if phone and phone != str(stamp.get("phone") or ""):
        payload.pop("phone_applied_at", None)
    if code and code != str(stamp.get("code") or ""):
        payload.pop("code_applied_at", None)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="")
    os.replace(tmp, path)
    # A number that was just queued makes the code the next thing owed, and the
    # page has not applied it yet, so the persisted phase still says "scan".
    # Reporting that back would tell the caller to ask for the number again.
    phase = "waiting_for_code" if phone and not code else _effective_phase(action_id, current)
    return {
        "action_id": action_id,
        "status": "queued",
        "browser_alive": _pid_alive(current.get("pid")),
        "phase": phase,
    }


def read_input(action_id: str) -> dict:
    try:
        payload = json.loads(_input_path(action_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


# Selectors for the two fields a phone sign-in always has; each is tried in
# order and the first one that exists wins, so a site that renames its classes
# still gets found by type and by name. Only visible fields count: Taobao keeps
# a hidden picture-captcha box (#fm-login-checkcode) on the same page, and
# filling that instead of the SMS code silently sends the wrong value.
_PHONE_SELECTORS = (
    "input[type=tel]",
    "#fm-sms-login-id",
    "input[name*=phone i]",
    "input[id*=phone i]",
    "input[name*=mobile i]",
    "input[id*=mobile i]",
    "input[placeholder^=请输入手机号]",
    "input[placeholder^=手机号]",
    "input[autocomplete=tel]",
)
_CODE_SELECTORS = (
    "input[autocomplete=one-time-code]",
    "input[id*=smscode i]",
    "input[name*=smscode i]",
    "input[placeholder*=验证码]",
    "input[id*=verify i]",
    "input[name*=verify i]",
    "input[name*=code i]",
    "input[id*=code i]",
    "input[inputmode=numeric]",
)
# A page that offers both routes keeps the SMS half behind a tab, so the toggle
# has to be pressed before its fields exist.
_CODE_FORM_LABELS = ("短信登录", "短信验证码登录", "验证码登录", "手机登录", "手机号登录", "SMS")
_SEND_CODE_LABELS = ("获取验证码", "发送验证码", "获取短信验证码", "send code", "get code")
_TERMS_SELECTORS = (
    "#fm-agreement-checkbox",
    "input[id*=agreement i]",
    "input[name*=agreement i]",
    "input[id*=consent i]",
)
_TERMS_LABELS = ("同意协议", "已阅读并同意", "同意并继续")
_SUBMIT_LABELS = ("登录", "下一步", "确定", "提交", "sign in", "log in", "submit", "next", "continue")


def _human_click(locator, *, timeout: int = 3000) -> bool:
    """Click a control the way a hand would: move there, settle, then press.

    A machine click lands on the middle of the box with no pointer motion at all,
    and sites score that as one of the cheapest bot signals there is. Moving the
    pointer in several steps, hovering a moment and pressing afterwards costs a
    few hundred milliseconds and makes the press indistinguishable from a person
    finding the button.
    """

    try:
        box = locator.bounding_box()
    except Exception:
        box = None
    page = None
    try:
        page = locator.page
    except Exception:
        page = None
    if box and page is not None:
        try:
            # Aim at a point inside the box but never its exact centre.
            x = box["x"] + box["width"] * random.uniform(0.32, 0.68)
            y = box["y"] + box["height"] * random.uniform(0.34, 0.66)
            page.mouse.move(x, y, steps=random.randint(9, 18))
            page.wait_for_timeout(random.randint(90, 260))
        except Exception:
            pass
    locator.click(timeout=timeout)
    return True


def _visible(locator) -> bool:
    try:
        return bool(locator.is_visible())
    except Exception:
        # A double without is_visible still has to be usable, so an unknown
        # visibility counts as visible and the fill decides.
        return True


def _fill_first(page, selectors: tuple[str, ...], value: str) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() == 0:
                continue
            if not _visible(locator):
                continue
            _human_click(locator)
            locator.fill("", timeout=3000)
            locator.type(value, delay=60)
            return True
        except Exception:
            continue
    return False


def _click_first(page, selectors: tuple[str, ...]) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() == 0:
                continue
            _human_click(locator)
            return True
        except Exception:
            continue
    return False


def _open_code_form(page) -> bool:
    """Press the SMS tab a two-route login page keeps its code fields behind."""

    for selector in _CODE_SELECTORS:
        try:
            locator = page.locator(selector).first
            if locator.count() and _visible(locator):
                return True
        except Exception:
            continue
    for label in _CODE_FORM_LABELS:
        for make in (
            lambda: page.get_by_text(label, exact=True).first,
            lambda: page.get_by_role("tab", name=label).first,
        ):
            try:
                target = make()
                if target.count() == 0:
                    continue
                _human_click(target)
                return True
            except Exception:
                continue
    return False


def _already_checked(locator) -> bool:
    try:
        return bool(locator.is_checked())
    except Exception:
        return False


def _accept_terms(page) -> bool:
    """Tick the agreement box an SMS login refuses to proceed without.

    Taobao ships the box pre-ticked, so a blind click unticks it and the login
    button then does nothing. Read the state first and only click what is off.
    """

    for selector in _TERMS_SELECTORS:
        try:
            locator = page.locator(selector).first
            if locator.count() == 0:
                continue
            if _already_checked(locator):
                return True
            _human_click(locator)
            return True
        except Exception:
            continue
    for label in _TERMS_LABELS:
        try:
            target = page.get_by_text(label, exact=False).first
            if target.count() == 0:
                continue
            _human_click(target)
            return True
        except Exception:
            continue
    return False


def _send_code(page) -> bool:
    """Ask the site to send the SMS once the number is in the field."""

    for label in _SEND_CODE_LABELS:
        try:
            target = page.get_by_role("button", name=label).first
            if target.count() == 0:
                continue
            _human_click(target)
            return True
        except Exception:
            continue
    for label in _SEND_CODE_LABELS:
        try:
            target = page.locator(f"text={label}").first
            if target.count() == 0:
                continue
            _human_click(target)
            return True
        except Exception:
            continue
    return False


def _press_submit(page) -> bool:
    for label in _SUBMIT_LABELS:
        try:
            button = page.get_by_role("button", name=label).first
            if button.count() == 0:
                continue
            _human_click(button)
            return True
        except Exception:
            continue
    for label in _SUBMIT_LABELS:
        try:
            button = page.locator(f"button:has-text('{label}')").first
            if button.count() == 0:
                continue
            _human_click(button)
            return True
        except Exception:
            continue
    return False


def _apply_pending_input(page, action_id: str) -> str:
    """Type a queued phone number or code into the open page, once each.

    The two halves arrive in separate calls — the number first, the code after
    the SMS lands — so each half carries its own applied stamp. One shared stamp
    would make the second call look like a repeat of the first and silently drop
    the code.
    """

    payload = read_input(action_id)
    if not payload:
        return ""
    phase = ""
    phone = str(payload.get("phone") or "").strip()
    code = str(payload.get("code") or "").strip()
    if phone and not payload.get("phone_applied_at"):
        _open_code_form(page)
        _accept_terms(page)
        filled = _fill_first(page, _PHONE_SELECTORS, phone)
        if filled:
            payload["phone_applied_at"] = time.time()
            _accept_terms(page)
            _send_code(page)
            phase = "phone_filled"
    if code and not payload.get("code_applied_at"):
        _open_code_form(page)
        filled = _fill_first(page, _CODE_SELECTORS, code)
        if filled:
            payload["code_applied_at"] = time.time()
            _accept_terms(page)
            _press_submit(page)
            phase = "code_filled"
    if phase:
        payload["applied_at"] = time.time()
        payload["applied_phase"] = phase
        try:
            path = _input_path(action_id)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="")
            os.replace(tmp, path)
        except OSError:
            pass
    return phase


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
    if action is None:
        action = authflow.create_auth_action(url, purpose=purpose, reason="needs_user_action")
    action_id = str(action["action_id"])
    work = _session_dir(action_id)
    work.mkdir(parents=True, exist_ok=True)

    state = read_state(action_id)
    running = bool(state) and state.get("status") not in {"signed_in", "canceled", "failed"}
    running = running and _pid_alive(state.get("pid"))
    if not running:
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
        ]
        cmd.append("--visible" if visible else "--headless")
        with open(log, "ab") as handle:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=handle,
                start_new_session=True,
                env=_worker_env(),
            )

    deadline = time.monotonic() + FIRST_SHOT_SECONDS
    screen_path = ""
    while time.monotonic() < deadline:
        current = read_state(action_id)
        candidate = str(current.get("screenshot") or "")
        if candidate and Path(candidate).exists():
            screen_path = candidate
            break
        if current.get("status") in {"failed", "signed_in"}:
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
        "browser": "visible" if visible else "background",
        "timeout_seconds": int(timeout_seconds),
        "log_path": str(work / "session.log"),
        "browser_pid": current.get("pid"),
        "final_url": current.get("final_url") or "",
        "phase": str(current.get("phase") or ""),
        "egress_blocked": bool(current.get("egress_blocked")),
        "reason": str(current.get("reason") or ""),
    }


def _effective_phase(action_id: str, current: dict) -> str:
    """The half of the gate that is still open, given what was already typed.

    A page can carry both halves at once: Taobao keeps the scan block in the DOM
    while the SMS tab is the visible one, so reading the page alone keeps saying
    "scan" after the number has gone in. What was applied is the stronger fact —
    once the number is in and the code is not, the code is what the human owes.
    """

    phase = str(current.get("phase") or "")
    applied = read_input(action_id)
    if applied.get("phone_applied_at") and not applied.get("code_applied_at"):
        return "waiting_for_code"
    return phase


def status(action_id: str) -> dict:
    """Report whether the human finished, without opening anything."""

    action = authflow.load_auth_action(action_id) or {}
    current = read_state(action_id)
    screen = str(current.get("screenshot") or "")
    state = current.get("status") or "unknown"
    alive = _pid_alive(current.get("pid"))
    if state in {"starting", "waiting"} and not alive:
        state = "not_running"
    payload = {
        "action_id": action_id,
        "host": action.get("host"),
        "source_url": action.get("source_url"),
        "status": state,
        "screen_path": screen if screen and Path(screen).exists() else "",
        "screen_mime": "image/png",
        "final_url": current.get("final_url") or "",
        "phase": _effective_phase(action_id, current),
        "egress_blocked": bool(current.get("egress_blocked")),
        "reason": str(current.get("reason") or ""),
        "browser_alive": alive,
        "action_status": action.get("status"),
        "action_url": action.get("source_url"),
    }
    if payload["status"] == "signed_in":
        action = authflow.update_auth_action(action_id, status="verifying") or action
        payload["action_status"] = action.get("status")
    return payload


def stop(action_id: str) -> dict:
    """Close the background browser and mark the pause canceled."""

    current = read_state(action_id)
    pid = current.get("pid")
    stopped = process_control.stop_process(pid)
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
) -> int:
    from .browser import (
        browser_profile_dir,
        harden_context,
        persistent_context_kwargs,
    )

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _write_state(
            action_id,
            {
                "status": "failed",
                "reason": "playwright_missing",
                "updated_at": time.time(),
            },
        )
        return 2

    out_dir.mkdir(parents=True, exist_ok=True)
    shot = out_dir / "sign-in.png"
    shot_tmp = out_dir / "sign-in.tmp.png"
    _write_state(
        action_id,
        {"status": "starting", "pid": os.getpid(), "updated_at": time.time()},
    )
    signed_in = False
    risk_blocked = False
    status = "waiting"
    phase = ""
    final_url = ""
    host = urllib.parse.urlsplit(url).hostname or ""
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
                page = context.pages[0] if context.pages else context.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                except Exception:
                    pass
                fallback = _login_url(url)
                try:
                    _t0, first_text, _c0 = _page_state(page)
                except Exception:
                    _t0, first_text = "", ""
                try:
                    first_url = page.url
                except Exception:
                    first_url = url
                if fallback != url and _looks_blocked(first_text):
                    try:
                        page.goto(fallback, wait_until="domcontentloaded", timeout=45000)
                    except Exception:
                        pass
                    try:
                        _t0, first_text, _c0 = _page_state(page)
                    except Exception:
                        first_text = ""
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
                while time.monotonic() < deadline:
                    try:
                        page.screenshot(path=str(shot_tmp))
                        os.replace(shot_tmp, shot)
                    except Exception:
                        pass
                    pending = _apply_pending_input(page, action_id)
                    if pending:
                        try:
                            page.wait_for_timeout(1500)
                        except Exception:
                            pass
                    _title, text, phase = _page_state(page)
                    try:
                        final_url = page.url
                    except Exception:
                        final_url = ""
                    if shot.exists():
                        _write_state(
                            action_id,
                            {
                                "status": "waiting",
                                "pid": os.getpid(),
                                "phase": phase,
                                "screenshot": str(shot),
                                "final_url": final_url,
                                "updated_at": time.time(),
                            },
                        )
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
    except TimeoutError as exc:
        # Another Envoy browser holds the profile. Failing fast is the honest
        # answer: two Chromium instances on one profile corrupt each other.
        _write_state(
            action_id,
            {
                "status": "failed",
                "reason": f"profile_busy: {exc}",
                "updated_at": time.time(),
            },
        )
        return 2
    except Exception as exc:  # pragma: no cover - depends on the local browser
        _write_state(
            action_id,
            {
                "status": "failed",
                "reason": f"{type(exc).__name__}: {exc}",
                "screenshot": str(shot) if shot.exists() else "",
                "updated_at": time.time(),
            },
        )
        return 1
    if status == "signed_in":
        # The browser is closed now, so the profile's cookies are on disk. Only
        # this marker makes the cheap legs (page fetch, yt-dlp jar) pay for a
        # profile read; a public link never touches the browser.
        try:
            authflow.mark_profile_session(host)
        except Exception:  # noqa: BLE001 - the record must still be written
            pass
    _write_state(
        action_id,
        {
            "status": status,
            "pid": None,
            "screenshot": str(shot) if shot.exists() else "",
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
    )


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main())
