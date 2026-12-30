import json
import shutil
import subprocess

import pytest

from envoy_cli import cli, replay_plan
from envoy_cli.local_watch import watch
from envoy_cli.replay_metrics import minute_cards


def export(path, rows, **overrides):
    payload = {"schema": "envoy.snapshot/1", "status": "ok", "scope": "room-1/day-1",
               "complete": True, "count": len(rows), "records": rows}
    path.write_text(json.dumps({**payload, **overrides}), encoding="utf-8")


def test_watch_only_reports_changes_and_retries_stably(tmp_path):
    path = tmp_path / "rows.json"
    rows = [{"id": str(i), "fields": {"comments": i, "topic": "hidden baseline"}} for i in range(100)]
    export(path, rows)
    baseline = watch({"path": str(path)})
    assert baseline["baseline"] and not baseline["events"]
    request = {"path": str(path), "cursor": baseline["next_cursor"]}
    export(path, rows[::-1])
    assert watch(request)["events"] == []
    rows[0]["fields"]["comments"] = 5
    rows.append({"id": "new-work", "fields": {"title": "a clip"}})
    export(path, rows)
    delta = watch(request)
    assert [e["changes"] for e in delta["events"]] == [{"comments": 5}, {"title": "a clip"}]
    assert watch(request) == delta
    assert not watch({**request, "cursor": delta["next_cursor"]})["events"]
    for file in (tmp_path / "watch-cursors").glob("*.json"):
        assert "hidden baseline" not in file.read_text(encoding="utf-8")


@pytest.mark.parametrize("changes", [{"complete": False}, {"status": "error"}, {"scope": "room-2"},
                                    {"count": 10}, {"records": [], "count": 0}])
def test_no_false_deletion_or_account_mix(tmp_path, changes):
    path = tmp_path / "export.json"
    rows = [{"id": "a", "fields": {"online": None}}]
    export(path, rows)
    old = watch({"path": str(path)})
    request = {"path": str(path), "cursor": old["next_cursor"]}
    export(path, rows, **changes)
    with pytest.raises(ValueError):
        watch(request)
    export(path, rows)
    assert watch(request)["events"] == []


def test_partial_file_returns_blocked_without_cursor(tmp_path, capsys):
    path = tmp_path / "report.json"
    path.write_bytes(b'{"records":[')
    assert cli.main(["watch", "--once", "--request-json", "-"], stdin=json.dumps({"path": str(path)})) == 2
    response = json.loads(capsys.readouterr().out)
    assert response["result"] == "blocked" and "next_cursor" not in response


def test_window_budget_cache_and_original_clock(tmp_path, monkeypatch):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"media")
    calls = []
    def scan(*args, **kwargs):
        calls.append(1)
        return 7200, "audio_rise_db", [[t, 15] for t in (1, 2, 1800, 3600, 5400, 7199, 7000)]
    monkeypatch.setattr(replay_plan, "_scan", scan)
    request = {"path": str(path)}
    assert replay_plan.plan(request)["kind"] == "video" and not calls
    request.update(scan=True, budget={"max_visual_inputs": 3, "max_response_tokens": 900})
    result = replay_plan.plan(request)
    assert result["planned_seconds"] == 250
    assert len(result["windows"]) == 5 and result["asr_seconds_used"] == 0
    assert sum(w["max_visual_inputs"] for w in result["windows"]) == 3
    assert result["windows"][1]["scope"] == {"start_seconds": 1775, "end_seconds": 1825}
    assert sum(b-a for a,b in result["unselected_seconds"]) == 6950
    assert replay_plan.plan({**request, "max_asr_seconds": 72})["planned_seconds"] == 72
    assert calls == [1]
    path.write_bytes(b"updated")
    assert not replay_plan.plan(request)["scan_cache_hit"]
    with pytest.raises(ValueError, match="max_download_bytes"):
        replay_plan.plan({**request, "budget": {"max_download_bytes": 2}})


def test_report_maps_midnight_and_disconnected_minutes(tmp_path):
    path = tmp_path / "metrics.json"
    export(path, [
        {"id": "first", "fields": {"minute": "2026-12-16T23:59:00+08:00", "gifters": 1, "online": 9}},
        {"id": "second", "fields": {"minute": "2026-12-17T00:00:00+08:00", "gifters": 2, "topic": "问答"}},
        {"id": "third", "fields": {"minute": "2026-12-17T00:01:00+08:00", "comments": 12}},
    ])
    report = {"path": str(path), "scope": "room-1/day-1", "metric": "gifters", "segments": [
        {"start": "2026-12-16T23:59:40+08:00", "end": "2026-12-17T00:00:15+08:00", "source_seconds": 0},
        {"start": "2026-12-17T00:00:30+08:00", "end": "2026-12-17T00:01:00+08:00", "source_seconds": 40},
    ]}
    cards, details = minute_cards(report, 70)
    assert [card["mapped_seconds"] for card in cards] == [[20,35], [40,70], [0,20]]
    assert cards[0]["previous"] == 1 and cards[0]["next"] is None
    assert cards[0]["partial_minute"] and cards[0]["topic"] == "问答"
    assert details["missing_minutes"] == 1
    assert details["clock_error_seconds"] is None
    assert "online" in cards[0]["missing_metrics"]
    assert minute_cards({**report, "clock_error_seconds": 1.5}, 70)[1]["clock_error_seconds"] == 1.5
    with pytest.raises(ValueError, match="uncertainty"):
        minute_cards({**report, "clock_error_seconds": -1}, 70)
    with pytest.raises(ValueError, match="scope"):
        minute_cards({**report, "scope": "another session"}, 70)
    with pytest.raises(ValueError, match="calibration"):
        minute_cards(report, 20)


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="requires FFmpeg")
def test_actual_embedded_subtitles_win_over_audio(tmp_path):
    srt = tmp_path / "clip.srt"
    srt.write_text("1\n00:00:05,000 --> 00:00:06,000\nreview me\n", encoding="utf-8")
    media = tmp_path / "clip.mkv"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=10",
                    "-i", str(srt), "-c:a", "pcm_s16le", "-c:s", "srt", str(media)], check=True)
    result = replay_plan.plan({"path": str(media), "scan": True})
    assert result["selection"] == "subtitle"
    assert result["windows"][0]["trigger_seconds"] == 5


def test_only_an_explicit_metric_selects_report_windows(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"test")
    path = tmp_path / "metrics.json"
    export(path, [
        {"id": "one", "fields": {"minute": "2026-12-17T00:00:00Z", "comments": 8, "online": 10}},
        {"id": "two", "fields": {"minute": "2026-12-17T00:01:00Z", "comments": 1, "online": 99}},
    ])
    def scan(*args, **kwargs):
        assert kwargs["duration_only"]
        return 120, "report", []
    monkeypatch.setattr(replay_plan, "_scan", scan)
    report = {"path": str(path), "scope": "room-1/day-1", "metric": "comments", "segments": [
        {"start": "2026-12-17T00:00:00Z", "end": "2026-12-17T00:02:00Z", "source_seconds": 0}]}
    request = {"path": str(video), "report": report, "top_k": 1, "scan": True}
    assert replay_plan.plan(request)["windows"][0]["report"]["id"] == "one"
    report["metric"] = "online"
    assert replay_plan.plan(request)["windows"][0]["report"]["id"] == "two"
    report["metric"] = "gifters"
    result = replay_plan.plan(request)
    assert not result["windows"] and result["report"]["missing_minutes"] == 2
    export(path, [
        {"id": "one", "fields": {"minute": "2026-12-17T00:00:00Z", "entries": 44, "topic": "外部导流"}},
        {"id": "two", "fields": {"minute": "2026-12-17T00:01:00Z", "gifters": 1}},
    ])
    assert replay_plan.plan(request)["windows"][0]["report"]["id"] == "two"
    report["metric"] = "entries"
    card = replay_plan.plan(request)["windows"][0]["report"]
    assert card["topic"] == "外部导流" and card["counts"]["gifters"] is None


def test_review_is_explicit_scoped_and_distinguishes_missing(tmp_path):
    path = tmp_path / "sessions.json"
    request = {"path": str(path), "creator_review": {"scope": "room-1/day-1"}}
    fields = {"start": "2026-12-16T23:59:00+08:00", "duration_seconds": 120,
              "replay": "unavailable", "entries": 0, "private": "excluded"}
    export(path, [{"id": "a", "fields": fields}, {"id": "b", "fields": fields}])
    summary = replay_plan.plan(request)
    assert len(summary["sessions"]) == 2 and "private" not in str(summary)
    assert summary["sessions"][0]["replay"] == "unavailable"
    assert "entries" not in summary["sessions"][0]
    request["creator_review"]["session_id"] = "a"
    detail = replay_plan.plan(request)["sessions"][0]
    assert detail["entries"] == 0 and detail["viewers"] is None
    assert replay_plan.plan({"path": str(path)})["watch_available"]
    export(path, [])
    assert replay_plan.plan(request)["result"] == "not_found"
    request["creator_review"].pop("session_id")
    assert replay_plan.plan(request)["result"] == "no_data"
    export(path, [], scope="other")
    with pytest.raises(ValueError, match="scope"):
        replay_plan.plan(request)
    for status in ("challenge_required", "permission_denied", "unsupported"):
        export(path, [], status=status, complete=False)
        assert replay_plan.plan(request)["result"] == status


def test_null_resume_token_does_not_acknowledge_unseen_changes(tmp_path, capsys):
    path = tmp_path / "export.json"
    export(path, [{"id": "a", "fields": {"comments": 10}}])
    args = ["watch", "--once", "--request-json", "-"]
    assert cli.main(args, stdin=json.dumps({"path": str(path), "cursor": None})) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["result"] == "blocked" and "next_cursor" not in result


def test_damaged_scan_index_is_rebuilt(tmp_path, monkeypatch):
    path = tmp_path / "replay.mp4"
    path.write_bytes(b"offline replay")
    monkeypatch.setattr(replay_plan, "cache_dir", lambda _: tmp_path)
    monkeypatch.setattr(replay_plan, "_scan", lambda *_args, **_kw: (120, "audio_rise_db", [[60, 20]]))
    request = {"path": str(path), "scan": True}
    reference = replay_plan.plan(request)
    cache = next(tmp_path.glob("*.json"))
    for broken in ({"expires_at": "tomorrow"}, {"expires_at": 1e11},
                   {"expires_at": 1e11, "duration": 120, "reason": "audio_rise_db", "points": [[999, 8]]}):
        cache.write_text(json.dumps(broken), encoding="utf-8")
        rebuilt = replay_plan.plan(request)
        assert not rebuilt["scan_cache_hit"] and rebuilt["windows"] == reference["windows"]
        assert replay_plan.plan(request)["scan_cache_hit"]
