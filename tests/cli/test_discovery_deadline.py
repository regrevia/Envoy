import json
import subprocess
import sys
import time

import pytest

from envoy_cli import cli, collections, mcp, process_control

PROFILE = "https://www.douyin.com/user/private-creator-id"


@pytest.mark.parametrize("stage", ["extractor", "browser"])
def test_deadline_reaps_slow_worker_and_hides_diagnostics(stage, monkeypatch, capsys):
    original = subprocess.Popen
    workers = []

    def slow_worker(cmd, **kwargs):
        # Windows runs taskkill through Popen to reap the simulated worker.
        if cmd != [sys.executable, "-m", "envoy_cli.discovery_worker"]:
            return original(cmd, **kwargs)
        assert PROFILE not in str(cmd)
        script = (
            "import sys,time; print(sys.stdin.read(), file=sys.stderr); "
            f"print({stage!r}, flush=True); time.sleep(30)"
        )
        worker = original([sys.executable, "-c", script], **kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr(subprocess, "Popen", slow_worker)
    started = time.monotonic()
    assert cli.main(["discover", "--url", PROFILE, "--max-work-seconds", "1"]) == 2
    assert time.monotonic() - started < 4
    output = capsys.readouterr()
    assert not output.err and PROFILE not in output.out
    error = json.loads(output.out)["error"]
    assert error["code"] == "budget_exceeded" and error["stage"] == stage
    assert not process_control.pid_alive(workers[0].pid)


def test_real_worker_returns_structured_failure_without_echoing_source(capsys):
    with pytest.raises(collections.DiscoveryFailure) as failure:
        collections.discover_profile("https://example.org/private-creator-id")
    assert "private-creator-id" not in str(failure.value)
    assert not capsys.readouterr().err


def test_mcp_does_not_report_blocked_discovery_as_empty(monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise collections.DiscoveryFailure("browser", "Works list unavailable")

    monkeypatch.setattr(mcp, "discover_profile", fail)
    monkeypatch.setenv(mcp.TOOLSET_ENV, "full")
    mcp.run_lines([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "envoy_discover", "arguments": {"profile_url": PROFILE}}},
    ])
    result = json.loads(capsys.readouterr().out.splitlines()[-1])["result"]
    assert result["structuredContent"]["error"]["stage"] == "browser"
    assert "blocked" in result["content"][0]["text"]
    assert "0 candidate" not in result["content"][0]["text"]


def test_browser_only_gets_remaining_time_after_retries(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    now = [100.0]
    monkeypatch.setattr(collections, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(collections, "proxy_plan", lambda: [None, None])
    monkeypatch.setattr("envoy_cli.media.public_network_guard", nullcontext)
    monkeypatch.setattr("envoy_cli.media.guard_yt_dlp_client", lambda _: None)
    monkeypatch.setattr("envoy_cli.reader._is_public_http_url", lambda *_: True)

    class Extractor:
        def extract_info(self, url, download):
            now[0] += 3
            raise RuntimeError("Unsupported URL " + url)

    def browser(url, **kwargs):
        assert kwargs["max_work_seconds"] == 14
        assert kwargs["allow_visible"] is False
        return SimpleNamespace(url=url, text="服务异常，重新刷新拉取数据", html="")

    monkeypatch.setattr("envoy_cli.video._load_yt_dlp", lambda: (lambda _: nullcontext(Extractor()), []))
    monkeypatch.setattr("envoy_cli.browser.read_page", browser)
    with pytest.raises(collections.CollectionError, match="service error") as failure:
        collections._discover_profile(PROFILE, max_work_seconds=20)
    assert PROFILE not in str(failure.value)
