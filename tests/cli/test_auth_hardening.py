"""Focused regression coverage for fast, scoped, single-owner sign-in."""

from __future__ import annotations

import json
import types
from contextlib import nullcontext
from pathlib import Path

import pytest

from envoy_cli import auth_session, authflow, auth_window, browser, cache, cli, cookies, mcp, permissions, reader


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


def test_oauth_final_url_is_redacted_in_new_and_legacy_state(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    action = authflow.create_auth_action("https://example.com/login")
    action_id = action["action_id"]
    final_url = (
        "https://example.com/callback?code=oauth-secret&access_token=token-secret"
        "&state=keep#refresh-fragment"
    )
    assert auth_session._write_worker_state(
        action_id,
        {"status": "signed_in", "attempt_id": "attempt", "final_url": final_url},
        "attempt",
    )
    stored = auth_session._state_path(action_id).read_text(encoding="utf-8")
    assert "oauth-secret" not in stored
    assert "token-secret" not in stored
    assert "refresh-fragment" not in stored
    assert "state=keep" in stored

    auth_session._write_state(action_id, {"status": "signed_in", "final_url": final_url})
    result = auth_session.status(action_id)
    assert "oauth-secret" not in json.dumps(result)
    assert "token-secret" not in json.dumps(result)
    assert "refresh-fragment" not in json.dumps(result)
    assert "oauth-secret" not in auth_session._state_path(action_id).read_text(encoding="utf-8")


def test_remote_http_login_is_upgraded_but_loopback_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    remote = authflow.create_auth_action("http://example.com/login")
    local = authflow.create_auth_action("http://localhost:8000/login")
    assert remote["source_url"] == "https://example.com/login"
    assert local["source_url"] == "http://localhost:8000/login"


def test_auth_contract_declares_that_the_agent_never_sees_credentials(monkeypatch):
    monkeypatch.setattr(auth_session, "start", lambda *args, **kwargs: {
        "action_id": "auth-safe",
        "host": "example.com",
        "source_url": "https://example.com/login",
        "status": "waiting",
        "browser": "visible",
    })
    payload = mcp._auth_payload({"action": "open", "action_id": "auth-safe"})
    assert payload["secret_handling"] == {
        "input_mode": "direct_to_site",
        "origin": "example.com",
        "credentials_visible_to_agent": False,
        "session_store": "local_envoy_profile_owner_only",
    }
    assert "Never ask for or relay" in payload["instruction"]
    schema = mcp.AUTH_SCHEMA
    assert schema["additionalProperties"] is False
    assert not {"username", "password", "code"} & set(schema["properties"])
    assert "submit" not in schema["properties"]["action"]["enum"]
    description = next(tool for tool in mcp.TOOLS if tool["name"] == "envoy_auth")["description"]
    assert "model cannot see" in description


def test_full_mcp_never_reflects_legacy_secret_fields(capsys, caplog):
    secret = "fixture-password-never-reflect-86bd"
    exit_code = mcp.run_lines([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "envoy_auth",
            "arguments": {
                "action": "submit",
                "username": "fixture-user@example.invalid",
                "password": secret,
                "timeout_seconds": secret,
                "browser": secret,
            },
        }},
    ])
    output = capsys.readouterr().out
    assert exit_code == 0
    assert secret not in output
    assert secret not in caplog.text
    response = json.loads(output.splitlines()[1])
    structured = response["result"]["structuredContent"]
    if isinstance(structured, str):
        structured = json.loads(structured)
    assert structured["result"] == "blocked"


def test_clear_invalidates_marker_and_long_lived_cookie_cache(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    authflow.mark_profile_session("example.com")
    browser._COOKIE_HEADER_CACHE["https://example.com/"] = "sid=cleared-secret"
    monkeypatch.setattr(
        "envoy_cli.profile_state.clear_profile_state",
        lambda: {"cleared": True, "entries_removed": 1, "failures": 0},
    )
    monkeypatch.setattr(cookies, "clear_imported_cookies", lambda: True)
    monkeypatch.setattr(auth_session, "stop", lambda action_id: {"status": "canceled"})

    args = types.SimpleNamespace(auth_command="clear", host=None, json=True)
    assert cli._run_auth(args) == 0
    assert authflow.profile_session_known("example.com") is False
    assert browser._COOKIE_HEADER_CACHE == {}
    monkeypatch.setattr(browser, "profile_cookie_header", lambda url: "sid=cleared-secret")
    assert reader._credential_cookie_header("https://example.com/") == ""
    assert "cleared-secret" not in capsys.readouterr().out


def test_login_form_is_never_serialized_or_photographed(monkeypatch):
    class Page:
        url = "https://example.com/login"
        def title(self):
            return "Choose an account"

        def inner_text(self, *args, **kwargs):
            return "fixture-user@example.invalid"

        def locator(self, selector):
            return types.SimpleNamespace(count=lambda: 1)

        def content(self):
            pytest.fail("credential HTML must not be serialized")

        def screenshot(self, **kwargs):
            pytest.fail("credential pixels must not be captured")

    page = Page()
    monkeypatch.setattr(
        browser,
        "_load_visible_content",
        lambda *args, **kwargs: ("Choose an account", "fixture-user@example.invalid"),
    )
    with pytest.raises(browser.BrowserChallengeRequired):
        browser._capture(page, page.url, capture_screenshot=True)
    assert browser._page_screenshot(page, page.url) == ""


def test_sensitive_query_is_rejected_and_scrubbed_from_legacy_action(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    secret = "fixture-password-query-7c21"
    with pytest.raises(ValueError, match="query"):
        authflow.create_auth_action(f"https://example.com/login?password={secret}")
    assert authflow.list_auth_actions() == []

    action_id = "auth-legacy-secret"
    authflow._write(authflow._action_path(action_id), {
        "action_id": action_id,
        "status": "pending",
        "source_url": f"https://example.com/login?username=fixture-user&password={secret}",
        "expires_at": 4_000_000_000,
    })
    authflow.load_auth_action(action_id)
    assert secret not in authflow._action_path(action_id).read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="query"):
        auth_session.start("", action_id=action_id, timeout_seconds=0)


def test_session_state_log_and_qr_files_are_owner_only(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVOY_AUTH_DIR", str(tmp_path / "auth"))
    action = authflow.create_auth_action("https://example.com/login")
    monkeypatch.setattr(auth_session, "FIRST_SHOT_SECONDS", 0)
    monkeypatch.setattr(auth_session, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(
        auth_session.subprocess,
        "Popen",
        lambda *args, **kwargs: types.SimpleNamespace(pid=5150),
    )
    result = auth_session.start("", action_id=action["action_id"], visible=True)
    state_path = auth_session._state_path(action["action_id"])
    account = permissions._account_of(permissions._owner_name() or "")
    sid = str(permissions._owner_sid() or "").lower()
    acl_summary = [
        {
            "owner_name": normalized == account,
            "owner_sid": normalized == sid,
            "raw_owner_sid": raw.lower() == sid,
            "system": normalized in permissions._SYSTEM_ACCOUNTS,
        }
        for raw, normalized in permissions._acl_entries(
            permissions._run_capture(["icacls", str(state_path)])
        )
    ]
    assert permissions.is_owner_only(state_path), acl_summary
    assert permissions.is_owner_only(Path(result["log_path"]))
    assert permissions.is_owner_only(auth_session._session_dir(action["action_id"]))
    assert permissions.is_owner_only(authflow.actions_dir())


def test_permission_calls_do_not_use_a_browser_popen_mock(monkeypatch):
    calls = []

    class RealProcess:
        returncode = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def communicate(self, **kwargs):
            return "fixture-owner", ""

    def real_popen(*args, **kwargs):
        calls.append((args, kwargs))
        return RealProcess()

    monkeypatch.setattr(permissions, "_REAL_POPEN", real_popen)
    monkeypatch.setattr(permissions.subprocess, "Popen", lambda *args, **kwargs: None)
    result = permissions._system_run(["whoami"], capture_output=True, text=True, timeout=1)
    assert result.stdout == "fixture-owner"
    assert calls[0][0][0] == ["whoami"]
