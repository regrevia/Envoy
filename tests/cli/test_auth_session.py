"""The in-chat sign-in handoff: screenshot, state, and the tool that carries it.

These tests never open a browser. They cover the parts a model depends on:
which page is worth photographing, what a stale action must not report, and
that the MCP tool exists in the toolset every host loads.
"""

from __future__ import annotations

import json
import os
import sys
import time
import types
from pathlib import Path

import pytest

from envoy_cli import auth_session, authflow, cli, mcp


@pytest.fixture(autouse=True)
def _credential_handoff_on(monkeypatch):
    # These tests pin the enabled mechanics; the shipped default (off) has its
    # own coverage in tests/cli/test_credential_handoff.py.
    monkeypatch.setenv("ENVOY_CREDENTIAL_HANDOFF", "1")


@pytest.fixture(autouse=True)
def _isolated_auth_root(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    yield tmp_path

def test_login_url_maps_article_hosts_to_their_sign_in_entry():
    assert auth_session._login_url("https://zhuanlan.zhihu.com/p/123") == "https://www.zhihu.com/signin"
    assert auth_session._login_url("https://www.xiaohongshu.com/explore/x") == (
        "https://www.xiaohongshu.com/login"
    )
    assert auth_session._login_url("https://example.com/a") == "https://example.com/a"

def test_looks_blocked_only_reads_a_reached_page():
    assert auth_session._looks_blocked('{"error":{"code":40362}} 异常')
    assert auth_session._looks_blocked("请完成安全验证")
    assert not auth_session._looks_blocked("")
    assert not auth_session._looks_blocked("Late in the afternoon the harbour emptied.")

def test_a_page_that_never_showed_a_gate_cannot_report_a_sign_in():
    # The link may simply have been readable: claiming a sign-in would send the
    # caller into a retry loop for a page that never needed one.
    assert not auth_session._looks_like_gate("A normal article", "Body text here.", "https://example.com/a")
    assert auth_session._looks_like_gate("微博", "登录/注册", "https://weibo.com/u/1")


def test_a_sign_in_page_url_counts_as_a_gate_even_before_it_renders():
    assert auth_session._looks_like_gate("", "", "https://passport.example.com/sso/signin")
    assert auth_session._looks_like_gate("", "", "https://example.com/login?next=/a")
    assert not auth_session._looks_like_gate("", "", "https://example.com/article/1")


def test_a_rate_limited_page_is_a_gate_not_a_signed_in_page():
    assert auth_session._looks_like_gate("", "Too many requests. Try again later.", "https://example.com/a")


def test_status_of_a_dead_worker_is_not_running():
    action_dir = auth_session._session_dir("auth-dead")
    action_dir.mkdir(parents=True)
    (action_dir / "session.json").write_text(
        json.dumps({"status": "waiting", "pid": 999999, "screenshot": "/nope/gone.png"}),
        encoding="utf-8",
    )
    payload = auth_session.status("auth-dead")
    assert payload["status"] == "not_running"
    assert payload["browser_alive"] is False
    assert payload["screen_path"] == ""

def test_start_reports_the_first_screenshot_as_a_picture(tmp_path, monkeypatch):
    shot_holder: dict[str, Path] = {}
    calls: list[dict] = []

    def fake_popen(argv, **kwargs):
        calls.append({"argv": argv, "kwargs": kwargs})
        action_id = argv[argv.index("--action-id") + 1]
        work = auth_session._session_dir(action_id)
        shot = work / "sign-in.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        shot_holder["shot"] = shot
        (work / "session.json").write_text(
            json.dumps({"status": "waiting", "pid": os.getpid(), "screenshot": str(shot), "qr_only": True}),
            encoding="utf-8",
        )

        class _Proc:
            pid = 4242

        return _Proc()

    monkeypatch.setattr(auth_session.subprocess, "Popen", fake_popen)
    payload = auth_session.start("https://zhuanlan.zhihu.com/p/123", timeout_seconds=120)
    assert calls, "a background worker must be spawned"
    assert calls[0]["kwargs"]["start_new_session"] is True
    assert payload["screen_path"] == str(shot_holder["shot"])
    assert payload["screen_mime"] == "image/png"
    assert payload["host"] == "zhuanlan.zhihu.com"
    assert Path(payload["log_path"]).parent == auth_session._session_dir(payload["action_id"])

def test_auth_payload_open_names_the_picture_and_the_next_step(monkeypatch):
    def fake_start(url, **kwargs):
        return {
            "action_id": "auth-abc",
            "host": "zhuanlan.zhihu.com",
            "source_url": url,
            "status": "waiting",
            "screen_path": "/tmp/sign-in.png",
            "screen_mime": "image/png",
            "browser": "background",
        }

    monkeypatch.setattr(mcp.auth_session, "start", fake_start)
    payload = mcp._auth_payload(
        {"action": "open", "url": "https://zhuanlan.zhihu.com/p/123"}
    )
    assert payload["result"] == "waiting"
    assert payload["screen_path"] == "/tmp/sign-in.png"
    assert "envoy_auth" in payload["instruction"]
    assert "visible:true" in payload["instruction"]

def test_auth_payload_status_says_which_call_comes_next(monkeypatch):
    from envoy_cli import auth_window

    url = "https://example.com/article"
    action_id = authflow.create_auth_action(url)["action_id"]
    auth_session._write_state(action_id, {"status": "signed_in"})
    monkeypatch.setattr(
        auth_window, "verify_source",
        lambda source_url: {"page_access": source_url == url, "headless_reusable": True},
    )
    payload = mcp._auth_payload({"action": "status", "action_id": action_id})
    assert payload["result"] == "ready"
    assert payload["status"] == "verified"
    assert "envoy_read" in payload["instruction"]

    def unexpected_recheck(*args):
        pytest.fail("status must reuse the action's verification")

    monkeypatch.setattr(auth_window, "verify_source", unexpected_recheck)
    assert mcp._auth_payload({"action": "status", "action_id": action_id})["status"] == "verified"

    monkeypatch.setattr(
        mcp.auth_session,
        "status",
        lambda action_id: {"action_id": action_id, "status": "waiting"},
    )
    waiting = mcp._auth_payload({"action": "status", "action_id": "auth-abc"})
    assert waiting["result"] == "waiting"

def test_auth_reply_shows_the_picture_and_the_phase_instead_of_an_empty_read(tmp_path):
    """A sign-in step has no blocks, so the read renderer prints "0 blocks".

    That line named nothing the caller could act on: no action id, no phase, and
    no picture, which is the one thing a text-only host needs to show the QR.
    """

    image_path = tmp_path / "sign-in.png"
    payload = {
        "tool": "envoy_auth",
        "action": "open",
        "result": "ready",
        "status": "waiting",
        "phase": "waiting_for_scan",
        "action_id": "auth-abc",
        "source_url": "https://item.taobao.com/item.htm?id=1",
        "screen_path": str(image_path),
        "instruction": "scan it",
    }
    text = mcp._tool_content_text(payload, modern=True)
    assert "0 blocks" not in text
    assert "auth-abc" in text
    assert "waiting_for_scan" in text
    assert f"![扫码登录或验证](<{image_path}>)" in text
    assert "scan it" in text


def test_auth_payload_lists_pending_actions_without_an_action_id():
    with pytest.raises(ValueError):
        mcp._auth_payload({"action": "open"})
    action = authflow.create_auth_action("https://www.xiaohongshu.com/explore/abc123")
    payload = mcp._auth_payload({"action": "status"})
    assert payload["result"] == "waiting"
    assert payload["pending"][0]["action_id"] == action["action_id"]
    with pytest.raises(ValueError):
        mcp._auth_payload({"action": "dance"})

def test_envoy_auth_is_in_the_core_toolset_and_asks_nothing_new_of_a_host():
    names = [tool["name"] for tool in mcp.TOOLS]
    assert names.count("envoy_auth") == 1
    assert "envoy_auth" in mcp.TOOLSETS["core"]
    schema = next(tool["inputSchema"] for tool in mcp.TOOLS if tool["name"] == "envoy_auth")
    assert schema["properties"]["action"]["enum"] == [
        "open",
        "status",
        "cancel",
        "import",
    ]
    assert "phone" not in schema["properties"]
    assert "code" not in schema["properties"]


def test_auth_payload_hands_the_model_a_line_that_renders_the_picture(monkeypatch, tmp_path):
    screen = tmp_path / "qr.png"
    screen.write_bytes(b"png")
    line = f"![扫码登录或验证](<{screen}>)"
    monkeypatch.setattr(
        mcp.auth_session,
        "start",
        lambda url, **kwargs: {
            "action_id": "auth-abc",
            "host": "xiaohongshu.com",
            "source_url": url,
            "status": "waiting",
            "screen_path": str(screen),
            "screen_mime": "image/png",
        },
    )
    payload = mcp._auth_payload({"action": "open", "url": "https://www.xiaohongshu.com/explore/1"})
    assert payload["picture_markdown"] == line
    assert "picture_markdown" in payload["instruction"]

    monkeypatch.setattr(
        mcp.auth_session,
        "status",
        lambda action_id: {"action_id": action_id, "status": "waiting", "screen_path": str(screen)},
    )
    waiting = mcp._auth_payload({"action": "status", "action_id": "auth-abc"})
    assert waiting["picture_markdown"] == line

    monkeypatch.setattr(
        mcp.auth_session,
        "status",
        lambda action_id: {"action_id": action_id, "status": "signed_in", "screen_path": str(screen)},
    )
    signed_in = mcp._auth_payload({"action": "status", "action_id": "auth-abc"})
    assert "picture_markdown" not in signed_in


def test_a_relative_screenshot_path_never_becomes_a_chat_link():
    assert mcp._picture_markdown("qr.png") == ""
    assert mcp._picture_markdown("") == ""
    assert mcp._picture_markdown(None) == ""


def test_a_network_risk_control_page_is_not_a_signed_in_session():
    blocked = "安全限制 当前网络存在风险，请切换可靠网络后重试 300012"
    assert auth_session._risk_controlled("", blocked, "https://www.xiaohongshu.com/website-login/error") is True
    assert auth_session._risk_controlled("", "扫码登录 请使用小红书App扫描二维码", "/login") is False
    assert auth_session._risk_controlled("", "", "") is False


def test_auth_payload_open_stops_at_the_network_verdict(monkeypatch):
    monkeypatch.setattr(
        mcp.auth_session,
        "start",
        lambda url, **kwargs: {
            "action_id": "auth-abc",
            "host": "www.xiaohongshu.com",
            "source_url": url,
            "status": "failed",
            "screen_path": "/tmp/envoy-auth/blocked.png",
            "egress_blocked": True,
            "reason": "the site's network risk control refused the sign-in page itself",
        },
    )
    payload = mcp._auth_payload({"action": "open", "url": "https://www.xiaohongshu.com/explore/1"})
    assert payload["result"] == "blocked"
    assert "picture_markdown" not in payload
    assert "different network egress" in payload["instruction"]
    assert "scan" in payload["instruction"]

def _fake_qr_browser(monkeypatch, tmp_path, *, cookies, qr=None):
    """A Playwright stand-in: one page that stays on the site's gate."""

    added: list[list[dict]] = []
    launched: list[dict] = []

    class _Page:
        url = "https://www.zhihu.com/signin"

        def goto(self, *a, **k):
            return None

        def title(self):
            return "知乎 - 登录"

        def inner_text(self, *a, **k):
            return "扫码登录 请使用知乎App扫描二维码"

        def screenshot(self, **kwargs):
            pytest.fail("never capture the entire sign-in page")

        def locator(self, selector):
            return types.SimpleNamespace(first=qr)

    class _Context:
        pages = [_Page()]

        def new_page(self):
            page = _Page()
            self.pages.append(page)
            return page

        def cookies(self):
            return [dict(cookie) for cookie in cookies]

        def add_cookies(self, keep):
            added.append([dict(item) for item in keep])

        def close(self):
            return None

    class _Chromium:
        def launch_persistent_context(self, profile, **kwargs):
            launched.append({"profile": profile, **kwargs})
            return _Context()

    class _Playwright:
        chromium = _Chromium()

    class _Manager:
        def __enter__(self):
            return _Playwright()

        def __exit__(self, *exc):
            return False

    module = types.ModuleType("playwright.sync_api")
    module.sync_playwright = lambda: _Manager()
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", module)
    monkeypatch.setenv("ENVOY_BROWSER_PROFILE_DIR", str(tmp_path / "browser-profile"))
    return launched, added


def test_the_sign_in_browser_keeps_its_session_cookie_for_later_reads(tmp_path, monkeypatch):
    # The QR path used to close its context and leave a cookie with no expiry
    # behind, so the profile let the next headless read look anonymous.
    launched, added = _fake_qr_browser(
        monkeypatch,
        tmp_path,
        cookies=[
            {
                "name": "z_c0",
                "value": "tok",
                "domain": ".zhihu.com",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
    )
    work = auth_session._session_dir("auth-qr")
    work.mkdir(parents=True)
    assert auth_session._worker("https://www.zhihu.com/signin", "auth-qr", work, 30, False) == 0
    # A headless worker has no window to open, so it carries the two flags that
    # decide egress and none of the visible-mode ones -- the same shape the
    # isolated reader launches with.
    assert launched[0]["args"] == ["--disable-dev-shm-usage", "--no-proxy-server"]
    # The sign-in window presents the same browser identity as the read that
    # follows it; a mismatch between the two is a signal in itself.
    assert launched[0]["locale"] == "zh-CN"
    assert launched[0]["timezone_id"] == "Asia/Shanghai"
    assert launched[0]["user_agent"].endswith("Chrome/131.0.0.0 Safari/537.36")
    assert added and added[0][0]["name"] == "z_c0"
    assert added[0][0]["expires"] > time.time()
    assert auth_session.read_state("auth-qr")["status"] == "signed_in"
    assert authflow.profile_session_known("zhihu.com") is True


def test_a_profile_held_by_another_browser_fails_without_claiming_a_sign_in(tmp_path, monkeypatch):
    # Two Chromium instances on one profile corrupt each other, so the second
    # sign-in must stop at the lease instead of launching anyway.
    work = auth_session._session_dir("auth-busy")
    work.mkdir(parents=True)
    busied: list[str] = []

    class _Busy:
        def __enter__(self):
            raise TimeoutError("Another Envoy browser is using this profile.")

        def __exit__(self, *exc):
            return False

    def fake_lease(seconds):
        busied.append("lease")
        return _Busy()

    monkeypatch.setattr(auth_session.auth_window, "_lease", fake_lease)
    code = auth_session._worker("https://www.zhihu.com/signin", "auth-busy", work, 30, False)
    assert busied == ["lease"]
    assert code == 2
    state = auth_session.read_state("auth-busy")
    assert state["status"] == "failed"
    assert state["reason"].startswith("profile_busy:")
    assert auth_session.read_state("auth-busy").get("screenshot") in (None, "")


def test_chromium_profile_lock_has_a_specific_recovery_path(tmp_path, monkeypatch):
    from playwright.sync_api import Error as PlaywrightError

    work = auth_session._session_dir("auth-external-profile-lock")
    work.mkdir(parents=True)
    launch_error = PlaywrightError(
        "BrowserType.launch_persistent_context: Target page, context or browser has been closed\n"
        "process_singleton_posix.cc: Failed to create singleton: "
        "profile is already in use by another Chromium process."
    )

    class _Chromium:
        def launch_persistent_context(self, *args, **kwargs):
            raise launch_error

    class _Manager:
        def __enter__(self):
            return types.SimpleNamespace(chromium=_Chromium())

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("playwright.sync_api.sync_playwright", lambda: _Manager())
    assert auth_session._worker(
        "https://mp.weixin.qq.com/s/fixture",
        "auth-external-profile-lock",
        work,
        30,
        True,
    ) == 2
    state = auth_session.read_state("auth-external-profile-lock")
    assert state["reason_code"] == "profile_busy"
    assert state["reason"].startswith("profile_busy:")

    monkeypatch.setattr(auth_session, "start", lambda *args, **kwargs: {
        "action_id": "auth-external-profile-lock",
        "status": "failed",
        "browser": "visible",
        **state,
    })
    payload = mcp._auth_payload({
        "action": "open", "action_id": "auth-external-profile-lock", "visible": True,
    })
    assert payload["result"] == "blocked"
    assert payload["reason_code"] == "profile_busy"
    assert "envoy_auth status" in payload["instruction"]
    assert "stale lock" in payload["instruction"]
    assert "delete" not in payload["instruction"].lower()


def test_auth_shot_reports_a_qr_code_or_browser_error(monkeypatch, capsys):
    args = types.SimpleNamespace(
        url="https://zhuanlan.zhihu.com/p/1",
        action_id=None,
        timeout=300,
        visible=False,
        json=False,
    )
    monkeypatch.setattr(
        auth_session,
        "start",
        lambda url, **kwargs: {
            "action_id": "auth-abc",
            "host": "zhuanlan.zhihu.com",
            "source_url": url,
            "status": "waiting",
            "screen_path": "/tmp/sign-in.png",
            "screen_mime": "image/png",
            "timeout_seconds": 300,
        },
    )
    assert cli._run_auth_shot(args) == 0
    printed = capsys.readouterr().out
    assert "QR code" in printed and "SMS code" not in printed

    monkeypatch.setattr(
        auth_session,
        "start",
        lambda url, **kwargs: {
            "action_id": "auth-abc",
            "status": "failed",
            "reason": "profile_busy: another Envoy browser is using this profile",
            "timeout_seconds": 300,
        },
    )
    assert cli._run_auth_shot(args) == 2
    assert "profile_busy" in capsys.readouterr().err


def test_auth_payload_open_offers_the_phone_form_as_well_as_the_code(monkeypatch):
    monkeypatch.setattr(
        auth_session,
        "start",
        lambda url, **kwargs: {
            "action_id": "auth-abc",
            "host": "www.xiaohongshu.com",
            "source_url": url,
            "status": "waiting",
            "screen_path": "/tmp/sign-in.png",
            "screen_mime": "image/png",
        },
    )
    payload = mcp._auth_payload({"action": "open", "url": "https://www.xiaohongshu.com/explore/1"})
    assert "SMS code" in payload["instruction"]
    assert "picture_markdown" in payload["instruction"]


def test_the_gate_phase_says_which_half_the_page_is_waiting_on():
    assert auth_session._gate_phase("登录", "请使用App扫码登录") == "waiting_for_scan"
    assert auth_session._gate_phase("登录", "请输入手机号，点击获取验证码") == "waiting_for_code"
    assert auth_session._gate_phase("某篇文章", "这是一篇文章的开头，往下还有两千字") == ""


def test_the_worker_runs_the_same_code_the_caller_imported(monkeypatch, tmp_path):
    # A worker launched on an installed older package writes session state
    # without the fields this process reads, and the gate phase disappears.
    cli_path = tmp_path / "cli" / "envoy_cli" / "__init__.py"
    core_path = tmp_path / "core" / "envoy_core" / "__init__.py"
    older = tmp_path / "older-install"
    monkeypatch.setattr(sys.modules["envoy_cli"], "__file__", str(cli_path))
    monkeypatch.setattr(sys.modules["envoy_core"], "__file__", str(core_path))
    monkeypatch.setenv("PYTHONPATH", str(older))

    roots = [Path(root) for root in auth_session._worker_env()["PYTHONPATH"].split(os.pathsep)]
    assert roots == [cli_path.parent.parent, core_path.parent.parent, older]



def test_visible_sign_in_is_default_and_never_returns_a_picture(monkeypatch):
    def start(url, **kwargs):
        assert kwargs["visible"] is True
        return {"status": "waiting", "browser": "visible", "screen_path": "/tmp/old.png"}

    monkeypatch.setattr(auth_session, "start", start)
    payload = mcp._auth_payload({"action": "open", "url": "https://example.com/article"})
    assert not payload.get("screen_path")
    assert "browser window" in payload["instruction"]


def test_open_does_not_keep_waiting_after_the_window_is_canceled(monkeypatch):
    monkeypatch.setattr(
        auth_session,
        "start",
        lambda *args, **kwargs: {
            "action_id": "auth-canceled",
            "source_url": "https://example.com/login",
            "status": "canceled",
            "browser": "visible",
            "screen_path": "/tmp/stale-sign-in.png",
        },
    )
    payload = mcp._auth_payload({"action": "open", "action_id": "auth-canceled"})
    assert payload["status"] == "canceled"
    assert payload["result"] == "canceled"
    assert "screen_path" not in payload
    assert "original url" in payload["instruction"]


def test_old_submit_call_does_not_forward_secrets():
    payload = mcp._auth_payload({"action": "submit", "action_id": "auth-old", "code": "123456"})
    assert payload["result"] == "blocked"
    assert "123456" not in str(payload)
    assert not (auth_session._session_dir("auth-old") / "input.json").exists()


def test_a_visible_worker_does_not_write_a_login_picture(tmp_path, monkeypatch):
    _fake_qr_browser(monkeypatch, tmp_path, cookies=[])
    monkeypatch.setattr(auth_session, "_looks_like_gate", lambda *args: True)
    ticks = iter([0, 0, 31])
    monkeypatch.setattr(auth_session.time, "monotonic", lambda: next(ticks, 31))
    monkeypatch.setattr(auth_session.time, "sleep", lambda *_: None)
    work = auth_session._session_dir("auth-visible")
    assert auth_session._worker("https://www.zhihu.com/signin", "auth-visible", work, 30, True) == 0
    assert not (work / "sign-in.png").exists()


def test_mcp_checks_original_link_before_reporting_verified(monkeypatch):
    from envoy_cli import auth_window

    url = "https://example.com/article"
    action = authflow.create_auth_action(url)
    action_id = action["action_id"]
    auth_session._write_state(action_id, {"status": "signed_in"})
    checks = []

    def verify(source_url):
        checks.append(source_url)
        return {"page_access": False, "headless_reusable": False, "reason": "still_behind_login"}

    monkeypatch.setattr(auth_window, "verify_source", verify)
    payload = mcp._auth_payload({"action": "status", "action_id": action_id})
    assert checks == [url]
    assert payload["result"] == "blocked"
    assert payload["verification"]["reason"] == "still_behind_login"
    assert authflow.load_auth_action(action_id)["status"] == "failed"


def test_background_worker_publishes_only_a_qr_crop_and_deletes_it_on_exit(tmp_path, monkeypatch):
    from envoy_cli import auth_window

    captures = []

    def capture_qr(*, path, timeout):
        captures.append(path)
        Path(path).write_bytes(b"qr crop")

    qr = types.SimpleNamespace(is_visible=lambda: True, screenshot=capture_qr)
    _fake_qr_browser(monkeypatch, tmp_path, cookies=[], qr=qr)
    action_id = authflow.create_auth_action("https://www.zhihu.com/signin")["action_id"]
    work = auth_session._session_dir(action_id)
    shot = work / "sign-in.png"
    ticks = iter([0, 0, 31])
    monkeypatch.setattr(auth_session.time, "monotonic", lambda: next(ticks, 31))

    def assert_live_crop(_seconds):
        assert auth_session.status(action_id)["screen_path"] == str(shot)
        assert shot.read_bytes() == b"qr crop"

    monkeypatch.setattr(auth_session.time, "sleep", assert_live_crop)
    from contextlib import nullcontext

    monkeypatch.setattr(auth_window, "_lease", lambda _: nullcontext())
    assert auth_session._worker("https://www.zhihu.com/signin", action_id, work, 30, False) == 0
    assert len(captures) == 1
    assert not shot.exists()


def test_verify_rejects_a_login_route_even_when_it_loads_content(monkeypatch):
    from envoy_cli import auth_window, browser

    page = browser.BrowserPage(
        url="https://example.com/login", title="Welcome", text="Choose an account",
        html="", media_urls=("https://example.com/promo.mp4",),
    )
    monkeypatch.setattr(browser, "read_page", lambda *args, **kwargs: page)
    result = auth_window.verify_source("https://example.com/article")
    assert result["headless_reusable"] is False
    assert result["reason"] == "still_behind_login"


def test_verify_uses_the_readers_marketplace_block_verdict(monkeypatch):
    from envoy_cli import auth_window, authflow, browser

    blocked_url = "https://www.goofish.com/item?id=123"
    readable_url = "https://www.goofish.com/item?id=456"
    pages = {
        blocked_url: browser.BrowserPage(
            url=blocked_url, title="闲鱼", text="非法访问", html="", media_urls=(),
        ),
        readable_url: browser.BrowserPage(
            url=readable_url,
            title="九成新相机",
            text="九成新相机，价格 800 元，上海自提。",
            html="",
            media_urls=(),
        ),
    }
    marked = []
    monkeypatch.setattr(browser, "read_page", lambda url, **kwargs: pages[url])
    monkeypatch.setattr(authflow, "mark_profile_session", marked.append)

    blocked = auth_window.verify_source(blocked_url)
    readable = auth_window.verify_source(readable_url)

    assert blocked["page_access"] is False
    assert blocked["headless_reusable"] is False
    assert blocked["reason"] == "source_blocked"
    assert readable["page_access"] is True
    assert readable["reason"] == "readable"
    assert marked == ["www.goofish.com"]


@pytest.mark.parametrize(("url", "sign_in"), [
    ("https://youtu.be/iG9CE55wbtY", "https://www.youtube.com/signin"),
    ("https://m.youtube.com/watch?v=iG9CE55wbtY", "https://www.youtube.com/signin"),
    ("https://vt.tiktok.com/ZMexample/", "https://www.tiktok.com/login"),
    ("https://www.tiktok.com/@scout2015/video/6718335390845095173", "https://www.tiktok.com/login"),
    ("https://tiktok.com.example.org/video/1", "https://tiktok.com.example.org/video/1"),
])
def test_video_login_uses_the_platforms_own_sign_in_entry(url, sign_in):
    assert auth_session._login_url(url) == sign_in


def test_youtube_google_account_redirect_is_still_a_login_gate():
    from envoy_cli import browser

    url = "https://accounts.google.com/v3/signin/identifier"
    assert browser._looks_like_login_route(url)
    assert not browser._looks_like_login_route("https://accounts.google.com.example.org/v3/signin/identifier")


def test_unknown_sign_in_action_cannot_start_an_empty_browser(monkeypatch):
    def unexpected_spawn(*args, **kwargs):
        pytest.fail("a missing auth action must not launch a browser")

    monkeypatch.setattr(auth_session.subprocess, "Popen", unexpected_spawn)
    with pytest.raises(ValueError, match="action"):
        auth_session.start("", action_id="auth-missing")


def test_invalid_sign_in_action_cannot_reach_process_control(monkeypatch):
    def unexpected_stop(*args, **kwargs):
        pytest.fail("an invalid ID must not reach process control")

    monkeypatch.setattr(auth_session.process_control, "stop_process", unexpected_stop)
    with pytest.raises(ValueError, match="action"):
        auth_session.stop("invalid action")


def test_open_reuses_a_finished_sign_in_until_the_link_is_verified(monkeypatch):
    action = authflow.create_auth_action("https://example.com/article")
    action_id = action["action_id"]
    auth_session._write_state(action_id, {"status": "signed_in", "visible": True})

    def unexpected_spawn(*args, **kwargs):
        pytest.fail("an already captured session must proceed to verification")

    monkeypatch.setattr(auth_session.subprocess, "Popen", unexpected_spawn)
    assert auth_session.start("", action_id=action_id, visible=True)["status"] == "signed_in"


def test_blocked_read_reuses_its_action_and_waits_for_verification():
    from envoy_cli import reader

    action = reader._login_user_action("https://example.com/article")
    hint = mcp._action_text(action)
    assert action["action_id"] in hint
    assert "verified" in hint
    assert "signed_in" not in hint
    assert "browser window" in hint


def test_verification_preserves_a_regional_refusal(monkeypatch):
    from envoy_cli import auth_window, browser

    def refused(*args, **kwargs):
        raise browser.BrowserRegionUnavailable(
            "Unavailable in your area", failure_kind="source_blocked",
            page_kind="region_unavailable", final_url="https://www.tiktok.com/@example/video/123",
        )

    monkeypatch.setattr(browser, "read_page", refused)
    result = auth_window.verify_source("https://www.tiktok.com/@example/video/123")
    assert result["reason"] == "region_unavailable"
    assert result["failure_kind"] == "source_blocked"
    assert not result.get("egress_blocked")


def test_an_empty_verification_page_does_not_invent_an_http_status(monkeypatch):
    from envoy_cli import auth_window, browser

    url = "https://example.com/article"
    monkeypatch.setattr(
        browser, "read_page", lambda *a, **k: browser.BrowserPage(
            url=url, title="Example", text="", html="",
        ),
    )
    result = auth_window.verify_source(url)
    assert result["reason"] == "empty_content"
    assert "http_status" not in result
    assert not result["headless_reusable"]


@pytest.mark.parametrize(("original", "landing", "reason"), [
    ("https://example.com/article", "https://www.example.com/", "redirected_to_homepage"),
    ("https://youtu.be/iG9CE55wbtY", "https://www.youtube.com/watch?v=iG9CE55wbtY", "readable"),
    ("https://example.com/", "https://www.example.com/", "readable"),
])
def test_verify_distinguishes_a_homepage_redirect_from_a_canonical_redirect(
    monkeypatch, original, landing, reason,
):
    from envoy_cli import auth_window, browser

    monkeypatch.setattr(
        browser, "read_page", lambda *a, **k: browser.BrowserPage(
            url=landing, title="Welcome", text="Visible text", html="",
        ),
    )
    result = auth_window.verify_source(original)
    assert result["reason"] == reason
    assert result["headless_reusable"] is (reason == "readable")


def test_visible_auth_shot_succeeds_without_an_image(monkeypatch, capsys):
    monkeypatch.setattr(auth_session, "start", lambda *a, **k: {
        "browser": "visible", "status": "waiting", "screen_path": "", "action_id": "auth-test",
    })
    assert cli.main(["auth", "shot", "--url", "https://example.com/article", "--visible"]) == 0
    assert "browser window" in capsys.readouterr().out


def test_open_verifies_a_sign_in_already_completed_during_launch(monkeypatch):
    from envoy_cli import auth_window

    url = "https://example.com/article"
    action_id = authflow.create_auth_action(url)["action_id"]
    monkeypatch.setattr(auth_session, "start", lambda *a, **k: {
        "status": "signed_in", "source_url": url, "action_id": action_id,
    })
    monkeypatch.setattr(auth_window, "verify_source", lambda source: {
        "page_access": source == url, "headless_reusable": True,
    })
    payload = mcp._auth_payload({"action": "open", "action_id": action_id})
    assert payload["status"] == "verified"
    assert authflow.load_auth_action(action_id)["status"] == "ok"


@pytest.mark.parametrize("during_lease", [False, True])
def test_verification_timeout_is_a_structured_failure(monkeypatch, during_lease):
    from envoy_cli import auth_window, browser

    def timed_out(*args, **kwargs):
        raise TimeoutError("browser profile busy")

    if during_lease:
        monkeypatch.setattr(auth_window, "_lease", timed_out)
    else:
        monkeypatch.setattr(browser, "read_page", timed_out)
    result = auth_window.verify_source("https://example.com/article")
    assert result["reason"] == "verification_timeout"
    assert result["headless_reusable"] is False


def test_opening_visible_replaces_an_active_background_login(monkeypatch):
    url = "https://example.com/article"
    action_id = authflow.create_auth_action(url)["action_id"]
    auth_session._write_state(action_id, {
        "status": "waiting", "visible": False, "phase": "waiting_for_scan", "pid": 4242,
    })
    monkeypatch.setattr(auth_session, "_pid_alive", lambda pid: pid == 4242)
    stopped = []
    monkeypatch.setattr(auth_session.process_control, "stop_process", lambda pid: stopped.append(pid) or True)

    def spawn(argv, **kwargs):
        assert "--visible" in argv
        auth_session._write_state(action_id, {"status": "waiting", "visible": True, "pid": 4343})

    monkeypatch.setattr(auth_session.subprocess, "Popen", spawn)
    result = auth_session.start("", action_id=action_id, visible=True)
    assert result["browser"] == "visible"
    assert stopped == [4242]


def test_background_open_returns_promptly_for_a_code_only_page(monkeypatch):
    def spawn(argv, **kwargs):
        action_id = argv[argv.index("--action-id") + 1]
        auth_session._write_state(action_id, {
            "status": "waiting", "visible": False, "phase": "waiting_for_code",
        })

    def unexpected_sleep(*args):
        pytest.fail("a code-only page cannot produce a QR screenshot")

    monkeypatch.setattr(auth_session.subprocess, "Popen", spawn)
    monkeypatch.setattr(auth_session.time, "sleep", unexpected_sleep)
    result = auth_session.start("https://example.com/login", visible=False)
    assert not result["screen_path"]
    assert result["phase"] == "waiting_for_code"


def test_youtube_short_link_marks_the_video_cookie_scope():
    authflow.mark_profile_session("youtu.be")
    assert authflow.profile_session_known("www.youtube.com")
    assert not authflow.profile_session_known("accounts.google.com")


def test_a_youtube_share_login_persists_only_the_video_hosts_cookies(tmp_path, monkeypatch):
    from envoy_cli import auth_window

    cookies = [
        {"name": "video_session", "value": "synthetic", "domain": ".youtube.com"},
        {"name": "account_session", "value": "synthetic", "domain": ".google.com"},
    ]
    _, added = _fake_qr_browser(monkeypatch, tmp_path, cookies=cookies)
    monkeypatch.setattr(auth_window, "_has_sign_in_cookie", lambda context, host: host == "www.youtube.com")
    url = "https://youtu.be/iG9CE55wbtY"
    action_id = authflow.create_auth_action(url)["action_id"]
    work = auth_session._session_dir(action_id)
    assert auth_session._worker(url, action_id, work, 30, True) == 0
    assert [cookie["domain"] for cookie in added[0]] == [".youtube.com"]
    assert authflow.profile_session_known("www.youtube.com")


def test_verification_preserves_the_browser_login_challenge(monkeypatch):
    from envoy_cli import auth_window, browser

    landing = "https://example.com/login"

    def challenge(*args, **kwargs):
        raise browser.BrowserChallengeRequired(
            "The page asks for sign-in", final_url=landing,
            page_kind="login_page", failure_kind="login_required",
        )

    monkeypatch.setattr(browser, "read_page", challenge)
    result = auth_window.verify_source("https://example.com/article")
    assert result["reason"] == "still_behind_login"
    assert result["final_url"] == landing
    assert result["headless_reusable"] is False


def test_open_timeout_can_retry_verification_without_reopening_the_browser(monkeypatch):
    from envoy_cli import auth_window

    url = "https://example.com/article"
    action_id = authflow.create_auth_action(url)["action_id"]
    auth_session._write_state(action_id, {"status": "signed_in"})
    results = iter([
        {"page_access": False, "headless_reusable": False, "reason": "verification_timeout"},
        {"page_access": True, "headless_reusable": True, "reason": "readable"},
    ])
    monkeypatch.setattr(auth_window, "verify_source", lambda _: next(results))
    first = mcp._auth_payload({"action": "open", "action_id": action_id})
    assert first["status"] == "verification_failed"
    second = mcp._auth_payload({"action": "status", "action_id": action_id})
    assert second["status"] == "verified"


def test_same_host_three_tasks_cannot_resume_each_other(monkeypatch):
    from envoy_cli import auth_window

    urls = [f"https://www.douyin.com/video/{i}" for i in range(3)]
    actions = [authflow.create_auth_action(url) for url in urls]
    ids = [a["action_id"] for a in actions]
    for key in ids:
        auth_session._write_state(key, {"status": "signed_in"})
    with pytest.raises(ValueError, match="does not match"):
        auth_session.start(urls[1], action_id=ids[0], visible=True)
    assert mcp._auth_payload({"action": "status", "action_id": ids[0], "url": urls[1]})["status"] == "target_mismatch"
    def cancel(_):
        authflow.update_auth_action(ids[1], status="canceled")
        return {"page_access": True, "headless_reusable": True}
    monkeypatch.setattr(auth_window, "verify_source", cancel)
    assert mcp._auth_payload({"action": "status", "action_id": ids[1]})["result"] == "blocked"
    assert not authflow.resolve_resume_token(actions[1]["resume_token"])
    authflow.record_verification(ids[2], {"page_access": True, "headless_reusable": True})
    authflow.update_auth_action(ids[2], expires_at=1)
    assert auth_session.status(ids[2])["status"] == "expired"
    assert authflow.load_auth_action(ids[0])["status"] == "pending"


@pytest.mark.parametrize("source,landed,reason", [
    ("www.douyin.com/video/1", "www.douyin.com/video/2", "target_mismatch"),
    ("anchor.douyin.com/anchor/review", "anchor.douyin.com/anchor/review", "account_unverified"),
    ("www.douyin.com/video/1?comment_id=42", "www.douyin.com/video/1", "not_visible"),
    ("anchor.douyin.com/anchor/review?account_id=a&session_id=1",
     "anchor.douyin.com/anchor/review?account_id=b&session_id=1", "target_mismatch"),
])
def test_background_verify_never_accepts_wrong_target(monkeypatch, source, landed, reason):
    from envoy_cli import auth_window, browser

    def read(url, **kwargs):
        assert kwargs["allow_visible"] is False
        return browser.BrowserPage("https://" + landed, "Readable", "Readable", "")
    monkeypatch.setattr(browser, "read_page", read)
    result = auth_window.verify_source("https://" + source)
    assert not result["headless_reusable"] and result["reason"] == reason


def test_background_only_action_refuses_foreground_without_launch(monkeypatch):
    from envoy_cli import auth_window, cli

    url = "https://example.org/review"
    action = authflow.create_auth_action(url, allow_visible=False)
    key = action["action_id"]
    monkeypatch.setattr(auth_window, "open_login_window", lambda *_a, **_kw: pytest.fail("opened a window"))
    assert cli.main(["auth", "open", "--action-id", key]) == 2
    result = mcp._auth_payload({"action": "open", "action_id": key, "visible": True})
    assert result["result"] == "blocked" and result["reason_code"] == "background_only"
    assert authflow.load_auth_action(key)["status"] == "pending"


def test_second_sign_in_retires_cached_verification_but_not_waiting_tasks(monkeypatch):
    from envoy_cli import auth_window

    first, second, pending, unrelated = [
        authflow.create_auth_action("https://" + path) for path in (
            "www.douyin.com/video/1", "m.douyin.com/video/2", "www.douyin.com/video/3", "example.org/work",
        )
    ]
    key = first["action_id"]
    auth_session._write_state(key, {"status": "signed_in"})
    for item in (first, unrelated):
        authflow.record_verification(item["action_id"], {"page_access": True, "headless_reusable": True})
    monkeypatch.setattr(auth_window, "verify_source", lambda _: pytest.fail("should not read as a different account"))
    assert mcp._auth_payload({"action": "status", "action_id": key})["status"] == "verified"
    new = second["action_id"]
    auth_session._write_state(new, {"status": "waiting", "attempt_id": "fresh"})
    assert not auth_session._write_worker_state(new, {"status": "signed_in"}, "stale")
    assert authflow.resolve_resume_token(first["resume_token"])
    assert auth_session._write_worker_state(new, {"status": "signed_in"}, "fresh")
    result = mcp._auth_payload({"action": "status", "action_id": key})
    assert result["result"] == "blocked" and result["reason"] == "another_sign_in"
    assert not authflow.resolve_resume_token(first["resume_token"])
    assert authflow.load_auth_action(pending["action_id"])["status"] == "pending"
    assert authflow.load_auth_action(unrelated["action_id"])["status"] == "ok"
