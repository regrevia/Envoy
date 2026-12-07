from contextlib import nullcontext
import io
import json
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen as real_urlopen

import pytest

from app.services import browser_session_service as session_service
from app.services import browser_worker as worker
from app.services import video_source_service


SECRET = "synthetic-secret-7f3c9e"
ACCOUNT_NAME = "synthetic-account-name"
MEDIA_URL = f"https://media.example.test/hls/master.m3u8?signature={SECRET}"
COOKIE = f"session={SECRET}"
COOKIE_ROWS = [{
    "domain": ".example.test", "path": "/", "name": "session", "value": SECRET,
    "secure": True, "expires": 0,
}]


def _assert_secret_absent_from_tree(root: Path):
    for path in root.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes(), str(path)
            assert ACCOUNT_NAME.encode() not in path.read_bytes(), str(path)


class _UpstreamResponse:
    def __init__(self, url: str, body: bytes, content_type: str):
        self._url = url
        self._body = io.BytesIO(body)
        self.status = 200
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body))}

    def read(self, size=-1):
        return self._body.read(size)

    def geturl(self):
        return self._url

    def close(self):
        self._body.close()


def test_hls_ffmpeg_gets_only_loopback_and_proxy_is_closed(monkeypatch, tmp_path, caplog):
    playlist = (
        "#EXTM3U\n"
        f'#EXT-X-KEY:METHOD=AES,URI="key.bin?token={SECRET}"\n'
        "#EXTINF:4,\n"
        f"segment.ts?signature={SECRET}\n"
    ).encode()
    upstream_requests = []
    subprocess_calls = []

    def fake_upstream(request, timeout):
        url = request.full_url
        upstream_requests.append((url, request.get_header("Cookie")))
        if url == MEDIA_URL:
            return _UpstreamResponse(url, playlist, "application/vnd.apple.mpegurl")
        if url.endswith("/hls/key.bin?token=" + SECRET):
            return _UpstreamResponse(url, b"key", "application/octet-stream")
        if url.endswith("/hls/segment.ts?signature=" + SECRET):
            return _UpstreamResponse(url, b"segment", "video/mp2t")
        raise AssertionError("unexpected upstream URL")

    def fake_run(argv, **kwargs):
        subprocess_calls.append((argv, kwargs))
        local_playlist_url = argv[argv.index("-i") + 1]
        parsed = urlsplit(local_playlist_url)
        with pytest.raises(URLError):
            real_urlopen(f"{parsed.scheme}://{parsed.netloc}/", timeout=0.2)
        with real_urlopen(local_playlist_url, timeout=2) as response:
            rewritten = response.read().decode()
        assert SECRET not in rewritten
        for local_url in re.findall(r"http://127\.0\.0\.1:\d+[^\s\"']*/resource/\d+", rewritten):
            with real_urlopen(local_url, timeout=2) as response:
                assert response.read()
        Path(argv[-1]).write_bytes(b"video")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(worker, "urlopen", fake_upstream)
    monkeypatch.setattr(worker.subprocess, "run", fake_run)
    output = tmp_path / "media.mp4"
    worker._download_hls(
        "ffmpeg",
        MEDIA_URL,
        str(output),
        {"Referer": "https://site.example.test/watch", "User-Agent": "test"},
        COOKIE_ROWS,
    )

    argv = subprocess_calls[0][0]
    serialized_argv = json.dumps(argv)
    assert "-headers" not in argv
    assert MEDIA_URL not in serialized_argv
    assert SECRET not in serialized_argv
    assert COOKIE not in serialized_argv
    assert argv[argv.index("-i") + 1].startswith("http://127.0.0.1:")
    assert [url for url, _cookie in upstream_requests] == [
        MEDIA_URL,
        f"https://media.example.test/hls/key.bin?token={SECRET}",
        f"https://media.example.test/hls/segment.ts?signature={SECRET}",
    ]
    assert all(cookie == COOKIE for _url, cookie in upstream_requests)
    with pytest.raises(URLError):
        real_urlopen(argv[argv.index("-i") + 1], timeout=0.2)
    assert SECRET not in caplog.text
    _assert_secret_absent_from_tree(tmp_path)


def test_proxy_cookie_scope_is_recomputed_for_every_upstream():
    assert worker._cookie_header_for_url(COOKIE_ROWS, MEDIA_URL) == COOKIE
    assert worker._cookie_header_for_url(
        COOKIE_ROWS, "https://other.test/hls/segment.ts"
    ) == ""
    assert worker._cookie_header_for_url(
        COOKIE_ROWS, "http://media.example.test/hls/segment.ts"
    ) == ""
    admin = [dict(COOKIE_ROWS[0], path="/admin")]
    assert worker._cookie_header_for_url(admin, "https://media.example.test/public") == ""
    assert worker._cookie_header_for_url(admin, "https://media.example.test/admin/segment") == COOKIE
    expired = [dict(COOKIE_ROWS[0], expires=1)]
    assert worker._cookie_header_for_url(expired, MEDIA_URL) == ""


@pytest.mark.parametrize(
    ("failure", "category"),
    [
        (
            subprocess.CalledProcessError(
                1,
                ["ffmpeg", "-headers", COOKIE, "-i", MEDIA_URL],
                stderr=f"ffmpeg rejected {MEDIA_URL} with {COOKIE}",
            ),
            "media_process_failed",
        ),
        (
            subprocess.TimeoutExpired(cmd=f"ffmpeg -i {MEDIA_URL} {COOKIE}", timeout=600),
            "media_download_timeout",
        ),
    ],
)
def test_hls_process_errors_are_fixed_and_secret_free(
    monkeypatch, tmp_path, capsys, caplog, failure, category
):
    captured = []

    def fail_run(argv, **kwargs):
        captured.append(argv)
        raise failure

    monkeypatch.setattr(worker.subprocess, "run", fail_run)
    with pytest.raises(type(failure)) as caught:
        worker._download_hls(
            "ffmpeg",
            MEDIA_URL,
            str(tmp_path / "media.mp4"),
            {"Referer": "https://site.example.test", "User-Agent": "test"},
            COOKIE_ROWS,
        )
    worker._write({"status": "failed", "error": worker._download_error(caught.value)})
    response = capsys.readouterr().out
    assert json.loads(response)["error"] == category
    for exposed in (response, caplog.text, json.dumps(captured)):
        assert SECRET not in exposed
        assert MEDIA_URL not in exposed
        assert COOKIE not in exposed
    _assert_secret_absent_from_tree(tmp_path)


class _FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector

    def count(self):
        return 0

    def is_visible(self):
        return False

    def inner_text(self, timeout):
        return self.page.body_text

    def evaluate_all(self, _script):
        return []


class _AuthPage:
    url = f"https://accounts.example.test/signin?account={ACCOUNT_NAME}&token={SECRET}"
    body_text = f"Choose an account to continue\n{ACCOUNT_NAME}\n{SECRET}"
    mouse = SimpleNamespace(wheel=lambda *_args: None)
    keyboard = SimpleNamespace(press=lambda *_args: None)

    def title(self):
        return "Choose an account"

    def locator(self, selector):
        return _FakeLocator(self, selector)

    def evaluate(self, _script):
        return []

    def eval_on_selector_all(self, *_args):
        raise AssertionError("auth pages must not expose account records")

    def on(self, *_args):
        return None

    def goto(self, *_args, **_kwargs):
        return None

    def wait_for_timeout(self, _milliseconds):
        return None


def test_worker_status_and_extract_hide_auth_page_secrets(monkeypatch, capsys):
    page = _AuthPage()
    context = SimpleNamespace(
        pages=[page],
        new_page=lambda: page,
        cookies=lambda: [{"name": "session", "value": SECRET}],
        close=lambda: None,
    )
    chromium = SimpleNamespace(launch_persistent_context=lambda **_kwargs: context)
    manager = nullcontext(SimpleNamespace(chromium=chromium))
    monkeypatch.setitem(sys.modules, "playwright", SimpleNamespace(__path__=[]))
    monkeypatch.setitem(
        sys.modules,
        "playwright.sync_api",
        SimpleNamespace(sync_playwright=lambda: manager),
    )
    monkeypatch.setattr(worker, "_executable_path", lambda: None)
    monkeypatch.setattr(
        sys,
        "argv",
        ["browser_worker", "--url", page.url, "--platform", "generic", "--profile-dir", "unused-test-profile"],
    )
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO('{"command":"status"}\n{"command":"extract"}\n{"command":"close"}\n'),
    )

    assert worker.main() == 0
    responses = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    serialized = json.dumps(responses, ensure_ascii=False)
    assert SECRET not in serialized
    assert ACCOUNT_NAME not in serialized
    for response in responses[1:3]:
        assert response["status"] == "auth_required"
        assert response["auth_required"] is True
        assert "body_text" not in response
        assert "records" not in response
        assert "title" not in response
        assert "官方登录页" in response["message"]
        assert "地址栏" in response["message"]


class _FakeProcess:
    def __init__(self, stdout="", timeout_on_wait=False):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(stdout)
        self.timeout_on_wait = timeout_on_wait
        self.killed = False
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout):
        if self.timeout_on_wait and not self.killed:
            raise subprocess.TimeoutExpired("synthetic-worker", timeout)
        return self.returncode


@pytest.fixture()
def manager_setup(monkeypatch, tmp_path):
    profile_root = tmp_path / "shared-profiles"
    monkeypatch.setenv("ENVOY_BROWSER_PROFILE_DIR", str(profile_root))
    monkeypatch.setattr(
        session_service,
        "browser_source_metadata",
        lambda _url: {"platform": "generic", "source_kind": "browser_page"},
    )
    processes = []

    def popen(command, **_kwargs):
        process = _FakeProcess('{"status":"ready"}\n')
        process.command = command
        processes.append(process)
        return process

    monkeypatch.setattr(session_service.subprocess, "Popen", popen)
    manager = session_service.BrowserSessionManager()
    return manager, processes, profile_root


def _profile_from_process(process):
    return Path(process.command[process.command.index("--profile-dir") + 1])


def test_cookie_jar_profile_and_timeout_cleanup_preserve_shared_files(manager_setup):
    manager, processes, profile_root = manager_setup
    created = manager.create("https://site.example.test/watch")
    process = processes[0]
    process.timeout_on_wait = True
    profile_dir = _profile_from_process(process)
    shared_file = profile_root / "shared.cookies.txt"
    shared_file.write_text("shared-do-not-delete", encoding="utf-8")
    process.stdout = io.StringIO(json.dumps({
        "status": "cookies",
        "cookies": [{
            "domain": ".example.test",
            "path": "/",
            "name": "session",
            "value": SECRET,
            "secure": True,
            "expires": 0,
        }],
    }) + "\n")

    jar = Path(manager.export_cookies(created["session_id"]))
    assert jar.parent == profile_dir
    assert jar.exists()
    assert jar.stat().st_mode & 0o077 == 0
    assert manager.close(created["session_id"])["status"] == "closed"
    assert process.killed
    assert not jar.exists()
    assert not profile_dir.exists()
    assert shared_file.read_text(encoding="utf-8") == "shared-do-not-delete"
    _assert_secret_absent_from_tree(profile_root)


def test_cookie_export_failure_removes_partial_jar_then_close(monkeypatch, manager_setup):
    manager, processes, profile_root = manager_setup
    created = manager.create("https://site.example.test/watch")
    process = processes[0]
    profile_dir = _profile_from_process(process)
    process.stdout = io.StringIO(json.dumps({
        "status": "cookies",
        "cookies": [{"domain": ".example.test", "name": "session", "value": SECRET}],
    }) + "\n")
    monkeypatch.setattr(
        session_service,
        "_netscape_cookie_line",
        lambda _cookie: (_ for _ in ()).throw(ValueError(SECRET)),
    )

    with pytest.raises(session_service.BrowserSessionError) as caught:
        manager.export_cookies(created["session_id"])
    assert str(caught.value) == "Browser cookie export failed"
    assert SECRET not in str(caught.value)
    assert list(profile_dir.iterdir()) == []
    manager.close(created["session_id"])
    assert not profile_dir.exists()
    _assert_secret_absent_from_tree(profile_root)


def test_create_failure_and_timeout_remove_private_profile(monkeypatch, manager_setup):
    manager, processes, profile_root = manager_setup

    def fail_popen(command, **_kwargs):
        process = _FakeProcess()
        process.command = command
        processes.append(process)
        raise subprocess.TimeoutExpired("synthetic-worker", 5)

    monkeypatch.setattr(session_service.subprocess, "Popen", fail_popen)
    with pytest.raises(subprocess.TimeoutExpired):
        manager.create("https://site.example.test/watch")
    assert not _profile_from_process(processes[-1]).exists()
    assert list(profile_root.iterdir()) == []


def test_discover_auth_response_does_not_echo_source_account_or_body(manager_setup, tmp_path):
    manager, _processes, _profile_root = manager_setup
    source_url = f"https://accounts.example.test/{ACCOUNT_NAME}?token={SECRET}"
    process = _FakeProcess(json.dumps({
        "status": "auth_required",
        "auth_required": True,
        "url": "https://accounts.example.test",
        "message": "safe site input guidance",
    }) + "\n")
    profile = tmp_path / "owned-profile"
    profile.mkdir()
    session = session_service._BrowserSession(process, source_url, "generic", 100, profile)
    manager._sessions["synthetic"] = session

    result = manager.discover("synthetic")
    serialized = json.dumps(result)
    assert result["status"] == "needs_user_action"
    assert result["auth_required"] is True
    assert result["source_url"] == "https://accounts.example.test"
    assert "body_text" not in result
    assert SECRET not in serialized
    assert ACCOUNT_NAME not in serialized
    manager.close("synthetic")
    assert not profile.exists()


@pytest.mark.parametrize("outcome", ["success", "process_error", "timeout"])
def test_ytdlp_deletes_cookie_jar_and_redacts_errors(monkeypatch, tmp_path, outcome):
    jar = tmp_path / ".envoy-browser-test.cookies.txt"
    jar.write_text(COOKIE, encoding="utf-8")
    monkeypatch.setattr(
        video_source_service,
        "export_browser_session_cookies",
        lambda session_id: str(jar),
    )

    def run(argv, **kwargs):
        assert jar.exists()
        if outcome == "process_error":
            raise subprocess.CalledProcessError(
                1,
                ["yt-dlp", "--cookies", str(jar)],
                stderr=f"Cookie: {COOKIE}\nERROR: {MEDIA_URL}",
            )
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(
                cmd="yt-dlp",
                timeout=1,
                stderr=f"Cookie: {COOKIE}\nERROR: {MEDIA_URL}",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="ok")

    monkeypatch.setattr(video_source_service.subprocess, "run", run)
    auth = {"mode": "browser_session", "session_id": "synthetic"}
    if outcome == "success":
        assert video_source_service._run_ytdlp(["--version"], auth).stdout == "ok"
    else:
        with pytest.raises(video_source_service.VideoSourceError) as caught:
            video_source_service._run_ytdlp(["--version"], auth)
        assert SECRET not in str(caught.value)
        assert "signature=" not in str(caught.value)
    assert not jar.exists()


def test_invalid_worker_json_is_not_reflected():
    process = _FakeProcess(f"not-json {SECRET} {MEDIA_URL}\n")
    session = session_service._BrowserSession(process, "https://example.test", "generic", 100, Path("unused"))
    with pytest.raises(session_service.BrowserSessionError) as caught:
        session_service.BrowserSessionManager._read_response(session)
    assert str(caught.value) == "Browser worker returned invalid JSON"
    assert SECRET not in str(caught.value)
    assert MEDIA_URL not in str(caught.value)
