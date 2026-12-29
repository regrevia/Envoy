"""Tests for burned-in subtitle extraction (OCR of the frame strip)."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _path in (
    ROOT / "packages" / "envoy-core" / "src",
    ROOT / "packages" / "envoy-cli" / "src",
):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from envoy_cli import burned_subtitles as bs


# --------------------------------------------------------------------- merging


def test_merge_cues_merges_repeated_readings():
    frame_cues = [
        {"frame": 0, "time": 0.0, "text": "第一句字幕", "score": 0.90},
        {"frame": 1, "time": 2.0, "text": "第一句字幕", "score": 0.95},
        {"frame": 2, "time": 4.0, "text": "第二句字幕", "score": 0.80},
    ]
    cues = bs.merge_cues(frame_cues, interval=2.0)
    assert [cue["text"] for cue in cues] == ["第一句字幕", "第二句字幕"]
    assert cues[0]["start"] == 0.0
    # end is pulled back to the next cue's start instead of overlapping it
    assert cues[0]["end"] == 4.0
    assert cues[1]["start"] == 4.0
    assert cues[1]["end"] == 6.0


def test_merge_cues_drops_empty_readings():
    frame_cues = [
        {"frame": 0, "time": 0.0, "text": "", "score": 0.0},
        {"frame": 1, "time": 2.0, "text": "有字", "score": 0.9},
        {"frame": 2, "time": 4.0, "text": "", "score": 0.0},
    ]
    cues = bs.merge_cues(frame_cues, interval=2.0)
    assert [cue["text"] for cue in cues] == ["有字"]


def test_merge_cues_splits_when_gap_exceeds_threshold():
    frame_cues = [
        {"frame": 0, "time": 0.0, "text": "同一句", "score": 0.9},
        {"frame": 1, "time": 10.0, "text": "同一句", "score": 0.9},
    ]
    cues = bs.merge_cues(frame_cues, gap=3.0, interval=2.0)
    assert len(cues) == 2


def test_merge_cues_end_is_always_after_start():
    frame_cues = [{"frame": 0, "time": 5.0, "text": "单帧", "score": 0.9}]
    cues = bs.merge_cues(frame_cues, interval=2.0)
    assert cues[0]["end"] > cues[0]["start"]


# --------------------------------------------------------------------- gating


def test_looks_like_subtitles_accepts_real_prose():
    cues = [{"text": f"这是第{i}句口播字幕内容"} for i in range(6)]
    ok, _why = bs.looks_like_subtitles(cues)
    assert ok


def test_looks_like_subtitles_rejects_game_hud():
    hud = [
        {"text": "HP 8308/9999 | 12% | ATK+45 >>"}
        for _ in range(10)
    ]
    ok, why = bs.looks_like_subtitles(hud)
    assert not ok
    assert "UI" in why or "symbols" in why


def test_looks_like_subtitles_rejects_too_few_cues():
    ok, why = bs.looks_like_subtitles([{"text": "只有一句"}])
    assert not ok
    assert "cues" in why


def test_looks_like_subtitles_rejects_overlong_cues():
    cues = [{"text": "字" * 100} for _ in range(6)]
    ok, why = bs.looks_like_subtitles(cues)
    assert not ok
    assert "long" in why


# --------------------------------------------------------------------- regions


def test_merge_regions_reads_top_to_bottom_then_left_to_right():
    regions = [
        {"text": "第二行", "bbox": [0.1, 0.6, 0.5, 0.7], "confidence": 0.9},
        {"text": "第一行", "bbox": [0.1, 0.2, 0.5, 0.3], "confidence": 0.9},
    ]
    assert bs._merge_regions(regions) == "第一行\n第二行"


def test_merge_regions_joins_cjk_without_spaces():
    regions = [
        {"text": "你好", "bbox": [0.1, 0.2, 0.3, 0.3], "confidence": 0.9},
        {"text": "世界", "bbox": [0.3, 0.2, 0.5, 0.3], "confidence": 0.9},
    ]
    assert bs._merge_regions(regions) == "你好世界"


# --------------------------------------------------------------------- end to end


def test_extract_burned_subtitles_returns_ready(monkeypatch, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    frames = [(tmp_path / f"{i:06d}.jpg", i * 2.0) for i in range(6)]

    monkeypatch.setattr(bs, "extract_strip_frames", lambda *a, **k: frames)
    # every strip differs, so every frame is OCR'd and no dedup collapses them
    counter = {"n": 0}

    def fake_hash(_path):
        counter["n"] += 1
        # 16 bytes that all flip, so the Hamming distance exceeds HASH_HAMMING_LIMIT
        return bytes([counter["n"] % 256] * 16)

    monkeypatch.setattr(bs, "_average_hash", fake_hash)

    texts = iter(f"这是第{i}句字幕" for i in range(6))

    def fake_ocr(path, *, profile, language, backend):
        return {
            "backend": "fake",
            "regions": [
                {"text": next(texts), "bbox": [0.1, 0.2, 0.9, 0.3], "confidence": 0.92}
            ],
        }

    result = bs.extract_burned_subtitles(video, ocr_fn=fake_ocr, workers=1)
    assert result["status"] == "ready", result["reason"]
    assert result["backend"] == "fake"
    assert result["frames"] == 6
    assert len(result["cues"]) == 6
    assert all(cue["end"] > cue["start"] for cue in result["cues"])


def test_extract_burned_subtitles_dedups_identical_strips(monkeypatch, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    frames = [(tmp_path / f"{i:06d}.jpg", i * 2.0) for i in range(5)]

    monkeypatch.setattr(bs, "extract_strip_frames", lambda *a, **k: frames)
    monkeypatch.setattr(bs, "_average_hash", lambda _p: b"\x01" * 16)
    calls = []

    def fake_ocr(path, *, profile, language, backend):
        calls.append(path)
        return {
            "backend": "fake",
            "regions": [{"text": "只有一句字幕", "bbox": [0.1, 0.2, 0.9, 0.3], "confidence": 0.9}],
        }

    result = bs.extract_burned_subtitles(video, ocr_fn=fake_ocr, workers=1)
    # identical strips: OCR must run once, not five times
    assert len(calls) == 1
    assert result["frames_ocrd"] == 1
    # one cue for five frames is too little evidence to trust -> rejected
    assert result["status"] == "rejected"


def test_extract_burned_subtitles_reports_no_text(monkeypatch, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    frames = [(tmp_path / f"{i:06d}.jpg", i * 2.0) for i in range(5)]
    monkeypatch.setattr(bs, "extract_strip_frames", lambda *a, **k: frames)
    monkeypatch.setattr(bs, "_average_hash", lambda _p: b"\x01" * 16)

    def fake_ocr(path, *, profile, language, backend):
        return {"backend": "fake", "regions": []}

    result = bs.extract_burned_subtitles(video, ocr_fn=fake_ocr, workers=1)
    assert result["status"] == "no_subtitles"
    assert result["cues"] == []


def test_extract_burned_subtitles_rejects_hud(monkeypatch, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    frames = [(tmp_path / f"{i:06d}.jpg", i * 2.0) for i in range(6)]

    monkeypatch.setattr(bs, "extract_strip_frames", lambda *a, **k: frames)
    monkeypatch.setattr(bs, "_average_hash", lambda _p: bytes([id(frames) % 255] * 4))

    seq = {"i": 0}

    def fake_ocr(path, *, profile, language, backend):
        seq["i"] += 1
        return {
            "backend": "fake",
            "regions": [
                {"text": f"HP {seq['i']}000/9999 | 45% | ATK+12 >>", "bbox": [0.1, 0.2, 0.9, 0.3], "confidence": 0.9}
            ],
        }

    result = bs.extract_burned_subtitles(video, ocr_fn=fake_ocr, workers=1)
    assert result["status"] == "rejected"
    assert result["cues"] == []


def test_extract_burned_subtitles_no_frames(monkeypatch, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    monkeypatch.setattr(bs, "extract_strip_frames", lambda *a, **k: [])
    result = bs.extract_burned_subtitles(video, ocr_fn=lambda *a, **k: {}, workers=1)
    assert result["status"] == "no_subtitles"


def test_extract_burned_subtitles_missing_video(tmp_path):
    from envoy_cli.media import MediaProcessingError

    with pytest.raises(MediaProcessingError):
        bs.extract_burned_subtitles(tmp_path / "missing.mp4")


# --------------------------------------------------------------------- reader wiring


def _fake_request(max_work_seconds=120):
    from types import SimpleNamespace
    import pytest
    pytest.importorskip("jieba")

    return SimpleNamespace(
        budget=SimpleNamespace(max_work_seconds=max_work_seconds, max_download_bytes=10_000_000),
        ocr_backend=None,
        ocr_profile=None,
        ocr_language=None,
        scope=SimpleNamespace(start_seconds=0.0, end_seconds=None),
    )


def test_reader_crosscheck_uses_burned_subtitles(monkeypatch, tmp_path):
    from envoy_cli import reader

    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    request = _fake_request()

    monkeypatch.setattr(reader, "select_ocr_backend", lambda *_a, **_k: "rapidocr")
    monkeypatch.setattr(reader, "probe_media_streams", lambda *_a, **_k: {"video", "audio"})
    monkeypatch.setattr(
        reader,
        "extract_burned_subtitles",
        lambda *_a, **_k: {
            "status": "ready",
            "reason": "ok",
            "cues": [{"start": 0.0, "end": 2.0, "text": "荒坂公司"}],
            "backend": "fake",
        },
    )
    monkeypatch.setattr(
        reader,
        "crosscheck_cues",
        lambda asr, subs: {
            "status": "ready",
            "cues": [{"start": 0.0, "end": 2.0, "text": "荒坂公司"}],
            "term_map": {"荒板": {"to": "荒坂", "count": 2}},
            "replacements": 2,
            "diff": [{"start": 0.0, "before": "荒板公司", "after": "荒坂公司"}],
            "samples": [],
        },
    )

    cues, report = reader._crosscheck_burned_subtitles(
        request,
        {"path": str(video)},
        "https://example.test/video",
        str(tmp_path),
        [{"start": 0.0, "end": 2.0, "text": "荒板公司"}],
    )
    assert report["status"] == "ready"
    assert report["replacements"] == 2
    assert report["burned_cues"] == 1
    assert cues[0]["text"] == "荒坂公司"


def test_reader_crosscheck_failure_keeps_asr_cues(monkeypatch, tmp_path):
    from envoy_cli import reader
    from envoy_cli.media import MediaCapabilityMissing

    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    request = _fake_request()

    monkeypatch.setattr(reader, "select_ocr_backend", lambda *_a, **_k: "rapidocr")
    monkeypatch.setattr(reader, "probe_media_streams", lambda *_a, **_k: {"video", "audio"})

    def boom(*_a, **_k):
        raise MediaCapabilityMissing("no OCR engine")

    monkeypatch.setattr(reader, "extract_burned_subtitles", boom)

    original = [{"start": 0.0, "end": 2.0, "text": "荒板公司"}]
    cues, report = reader._crosscheck_burned_subtitles(
        request, {"path": str(video)}, "https://example.test/video", str(tmp_path), original
    )
    assert cues == original
    assert report["status"] == "unavailable"
    assert "no OCR engine" in report["reason"]


def test_reader_crosscheck_skips_when_no_ocr_backend(monkeypatch, tmp_path):
    from envoy_cli import reader

    request = _fake_request()

    def no_backend(*_a, **_k):
        raise RuntimeError("No OCR backend is installed")

    monkeypatch.setattr(reader, "select_ocr_backend", no_backend)

    original = [{"start": 0.0, "end": 2.0, "text": "荒板公司"}]
    cues, report = reader._crosscheck_burned_subtitles(
        request, {"path": str(tmp_path / "v.mp4")}, "https://example.test/v", str(tmp_path), original
    )
    assert cues == original
    assert report["status"] == "unavailable"


def test_reader_crosscheck_local_audio_only_skips_download(monkeypatch, tmp_path):
    from envoy_cli import reader

    request = _fake_request()
    monkeypatch.setattr(reader, "select_ocr_backend", lambda *_a, **_k: "rapidocr")
    monkeypatch.setattr(reader, "probe_media_streams", lambda *_a, **_k: {"audio"})

    def fail_download(*_a, **_k):
        raise AssertionError("local files must not trigger a download")

    monkeypatch.setattr(reader, "_download_media", fail_download)
    original = [{"start": 0.0, "end": 2.0, "text": "荒板公司"}]
    cues, report = reader._crosscheck_burned_subtitles(
        request,
        {"path": str(tmp_path / "audio.m4a")},
        "envoy-local-video://sha256/abc/audio.m4a",
        str(tmp_path),
        original,
        allow_download=False,
    )
    assert cues == original
    assert report["status"] == "skipped"


def test_reader_crosscheck_fetches_video_when_download_was_audio_only(monkeypatch, tmp_path):
    from envoy_cli import reader

    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")
    request = _fake_request()

    monkeypatch.setattr(reader, "select_ocr_backend", lambda *_a, **_k: "rapidocr")
    monkeypatch.setattr(reader, "probe_media_streams", lambda *_a, **_k: {"audio"})
    request.ocr_profile = "quality"
    fetched = {}

    def fake_download(_request, kind, url, destination, **_kw):
        assert _kw["max_download_bytes"] == 9999990
        fetched["kind"] = kind
        return {"path": str(video)}

    monkeypatch.setattr(reader, "_download_media", fake_download)
    monkeypatch.setattr(
        reader,
        "extract_burned_subtitles",
        lambda *_a, **_k: {"status": "rejected", "reason": "looks like UI", "cues": [], "backend": "fake"},
    )

    original = [{"start": 0.0, "end": 2.0, "text": "荒板公司"}]
    cues, report = reader._crosscheck_burned_subtitles(
        request, {"path": str(tmp_path / "audio.m4a"), "downloaded_bytes": 10}, "https://example.test/v", str(tmp_path), original
    )
    assert fetched["kind"] == "video"
    assert cues == original
    assert report["status"] == "rejected"
