"""Focused regression coverage for fast, scoped, single-owner sign-in."""

from __future__ import annotations

import json
import types
from contextlib import nullcontext
from pathlib import Path

import pytest

from envoy_cli import auth_session, authflow, auth_window, browser, cache, cookies, mcp, permissions, reader


def _cookie(name: str, path: str, *, secure: bool = False, expires: float = 0) -> dict:
    return {
        "name": name,
        "value": name + "-value",
        "domain": ".example.com",
        "path": path,
        "secure": secure,
        "expires": expires,
    }


def test_concurrent_open_registers_one_worker(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    action = authflow.create_auth_action("https://example.com/login")
    monkeypatch.setattr(auth_session, "FIRST_SHOT_SECONDS", 0)
    monkeypatch.setattr(auth_session, "_pid_alive", lambda pid: True)
    children = []

    def spawn(command, **kwargs):
        children.append(command)
        return types.SimpleNamespace(pid=4242)

    monkeypatch.setattr(auth_session.subprocess, "Popen", spawn)
    first = auth_session.start("", action_id=action["action_id"], visible=True)
    second = auth_session.start("", action_id=action["action_id"], visible=True)

    assert len(children) == 1
    assert "--attempt-id" in children[0]
    assert first["browser_pid"] == second["browser_pid"] == 4242
    first_attempt = auth_session.read_state(action["action_id"])["attempt_id"]
    assert first_attempt
    assert second["status"] == "starting"


def test_a_late_worker_cannot_replace_a_new_attempt_or_cancellation(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    action = authflow.create_auth_action("https://example.com/login")
    action_id = action["action_id"]
    auth_session._write_state(action_id, {"status": "waiting", "attempt_id": "new"})

    assert not auth_session._write_worker_state(
        action_id, {"status": "failed", "reason": "profile_busy"}, "old"
    )
    assert auth_session.read_state(action_id)["status"] == "waiting"

    auth_session._write_state(action_id, {"status": "canceled", "attempt_id": "new"})
    assert not auth_session._write_worker_state(
        action_id, {"status": "waiting", "attempt_id": "new"}, "new"
    )
    assert auth_session.read_state(action_id)["status"] == "canceled"


def test_first_qr_reuses_the_navigation_body_read(monkeypatch, tmp_path):
    from test_auth_session import _fake_qr_browser

    clock = [0.0]
    reads = []
    captures = []
    monkeypatch.setattr(auth_session.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(auth_session.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))

    def page_state(_page):
        reads.append(clock[0])
        clock[0] += 5
        return "登录", "请使用App扫码登录", "waiting_for_scan"

    def capture(*, path, timeout):
        captures.append((clock[0], len(reads)))
        Path(path).write_bytes(b"qr")

    monkeypatch.setattr(auth_session, "_page_state", page_state)
    qr = types.SimpleNamespace(is_visible=lambda: True, screenshot=capture)
    _fake_qr_browser(monkeypatch, tmp_path, cookies=[], qr=qr)
    monkeypatch.setattr(auth_window, "_lease", lambda _: nullcontext())
    work = auth_session._session_dir("auth-first-body")

    assert auth_session._worker(
        "https://www.zhihu.com/signin", "auth-first-body", work, 15, False
    ) == 0
    assert captures[0] == (5.0, 1)


def test_cookie_scope_covers_path_secure_and_expiry(monkeypatch):
    rows = [
        _cookie("admin_session", "/admin"),
        _cookie("secure_session", "/", secure=True),
        _cookie("public_session", "/"),
        _cookie("expired_session", "/", expires=1),
    ]
    monkeypatch.setattr(cookies, "load_imported_cookies", lambda: {"cookies": rows})

    assert [row["name"] for row in cookies.load_cookies_for("http://example.com/public")] == [
        "public_session"
    ]
    assert [row["name"] for row in cookies.load_cookies_for("https://example.com/admin")] == [
        "admin_session", "secure_session", "public_session",
    ]
    assert cookies.load_cookies_for("https://example.com/administrator") == [
        rows[1], rows[2],
    ]


def test_profile_header_uses_the_same_url_scope(monkeypatch):
    rows = [
        _cookie("admin_session", "/admin"),
        _cookie("secure_session", "/", secure=True),
        _cookie("public_session", "/"),
    ]
    browser.reset_profile_cookie_cache()
    monkeypatch.setattr(browser, "profile_cookie_rows", lambda host: rows)

    assert browser.profile_cookie_header("http://example.com/public") == "public_session=public_session-value"
    assert browser.profile_cookie_header("https://example.com/admin") == (
        "admin_session=admin_session-value; secure_session=secure_session-value; "
        "public_session=public_session-value"
    )


def _imported_session(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_CREDENTIAL_HANDOFF", "1")
    monkeypatch.setenv("ENVOY_IN_CHAT_SIGN_IN", "0")
    monkeypatch.setattr(cache, "envoy_home", lambda: tmp_path)
    monkeypatch.setattr(cookies, "cookie_store_path", lambda: tmp_path / "imported-cookies.json")
    cookies._save_cookies("chrome", ["example.com"], [_cookie("public_session", "/", secure=True)])


def test_clear_removes_derived_yt_dlp_jars(monkeypatch, tmp_path):
    _imported_session(monkeypatch, tmp_path)
    jar = cookies.yt_dlp_cookie_file("https://example.com/public")
    assert jar and Path(jar).is_file()
    assert permissions.is_owner_only(Path(jar))

    assert cookies.clear_imported_cookies() is True
    assert not Path(jar).exists()
    assert cookies.clear_imported_cookies() is False


def test_jar_replacement_never_follows_a_symlink(monkeypatch, tmp_path):
    _imported_session(monkeypatch, tmp_path)
    jar_dir = tmp_path / "yt-dlp-cookies"
    jar_dir.mkdir()
    target = jar_dir / "example.com.txt"
    victim = tmp_path / "victim.txt"
    victim.write_text("do-not-overwrite", encoding="utf-8")
    target.symlink_to(victim)

    jar = cookies.yt_dlp_cookie_file("https://example.com/public")

    assert jar == str(target)
    assert not target.is_symlink()
    assert victim.read_text(encoding="utf-8") == "do-not-overwrite"
    assert "public_session-value" in target.read_text(encoding="utf-8")
    assert permissions.is_owner_only(target)


def test_userinfo_is_rejected_before_action_or_worker(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    url = "https://user:super-secret@example.com/login"
    with pytest.raises(ValueError, match="username or password"):
        authflow.create_auth_action(url)
    assert authflow.list_auth_actions() == []

    def unexpected_spawn(*args, **kwargs):
        pytest.fail("a userinfo URL must not reach worker argv")

    monkeypatch.setattr(auth_session.subprocess, "Popen", unexpected_spawn)
    with pytest.raises(ValueError, match="username or password"):
        auth_session.start(url, timeout_seconds=0)


def test_login_hint_and_mcp_import_redact_userinfo(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    monkeypatch.setenv("ENVOY_CREDENTIAL_HANDOFF", "1")
    url = "https://user:super-secret@example.com/login"
    hint = reader._login_user_action(url)
    stored = authflow.load_auth_action(hint["action_id"])
    assert stored["source_url"] == "https://example.com/login"
    assert "super-secret" not in json.dumps(hint)

    monkeypatch.setattr(cookies, "import_cookies", lambda *args, **kwargs: {
        "source": "chrome", "imported": 1, "domains": ["example.com"],
    })
    payload = mcp._auth_payload({"action": "import", "url": url, "browser": "chrome"})
    assert payload["source_url"] == "https://example.com/login"
    assert "super-secret" not in json.dumps(payload)
