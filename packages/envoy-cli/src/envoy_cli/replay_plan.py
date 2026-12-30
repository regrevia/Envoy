"""Offline routing and opt-in candidate windows. No inference or network calls."""

import json
import math
import os
import shutil
import subprocess
import time

from envoy_core.schemas.read_v1 import Budget

from . import collections
from .local_source import classify_local_source
from .local_video import _file_sha256, validate_local_video_path
from .local_watch import cache_dir, digest, local_file, stamp
from .reader import _estimated_tokens
from .video import parse_subtitle_document


def _limit(request, name, default, maximum):
    value = request.get(name, default)
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{name} must be between 1 and {maximum}")
    return value


def _scan(path, deadline, *, duration_only=False):
    def run(tool, args):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        program = shutil.which(os.getenv(tool.upper() + "_BIN", tool))
        if not program:
            raise ValueError(f"Install {tool} to scan local media")
        command = [program, "-v", "error", "-protocol_whitelist", "file",
                   "-format_whitelist", "mov,matroska,webm,wav,mp3,flac,aac,ogg,mpegts,avi,flv",
                   "-i", str(path), *args]
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=left, check=True).stdout

    probe = json.loads(run("ffprobe", ["-show_entries", "stream=codec_type,codec_name:format=duration",
                                       "-of", "json"]))
    duration = float(probe.get("format", {}).get("duration", 0))
    if not 0 < duration <= 86400:
        raise ValueError("Scan requires a known duration up to 24 hours")
    if duration_only:
        return duration, "report", []
    streams = probe.get("streams", [])
    subtitles = [s for s in streams if s.get("codec_type") == "subtitle"]
    for index, stream in enumerate(subtitles):
        if stream.get("codec_name") not in {"subrip", "mov_text", "webvtt", "ass", "ssa", "text"}:
            continue
        try:
            data = run("ffmpeg", ["-map", f"0:s:{index}", "-fs", "4194304", "-f", "srt", "-"])
        except subprocess.CalledProcessError:
            continue
        if len(data) >= 4194304:
            raise ValueError("Subtitle track exceeds scan limit")
        cues = parse_subtitle_document(data, "srt")
        if cues:
            return duration, "subtitle", [[c["start"], len(c["text"])] for c in cues if c["start"] < duration]
    if not any(s.get("codec_type") == "audio" for s in streams):
        return duration, "no_audio", []
    filters = ("aresample=8000:async=1:first_pts=0,asetnsamples=n=8000:p=0,"
               "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
               "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-")
    data = run("ffmpeg", ["-map", "0:a:0", "-t", str(duration), "-af", filters, "-f", "null", "-"])
    levels = [float(line.split(b"=")[1]) for line in data.splitlines()
              if line.startswith(b"lavfi.astats.Overall.RMS_level=")]
    if not levels:
        raise ValueError("No usable audio measurements")
    points = []
    for i, level in enumerate(levels):
        if not math.isfinite(level) or level < -55 or i >= duration:
            continue
        baseline = max([-60, *levels[max(0, i - 5):i]])
        if level - baseline >= 6:
            points.append([i, round(level - baseline, 2)])
    return duration, "audio_rise_db", points


def _windows(duration, points, top_k, width, total):
    selected = []
    for second, _score in sorted(points, key=lambda point: (-point[1], point[0])):
        length = min(width, total, duration)
        if length <= 0 or len(selected) == top_k:
            break
        start = max(0, min(int(second) - length // 2, duration - length))
        end = min(duration, start + length)
        if any(start < right and end > left for left, right, _ in selected):
            continue
        selected.append((start, end, second))
        total -= length
    return selected


def _usable_scan(scan, use_report):
    if not scan:
        return False
    expires, duration, points = scan.get("expires_at"), scan.get("duration"), scan.get("points")
    if (type(expires) not in (int, float) or not time.time() < expires < math.inf
            or type(duration) not in (int, float) or not 0 < duration <= 86400
            or not isinstance(points, list)):
        return False
    reason = scan.get("reason")
    if use_report or reason == "no_audio":
        return reason == ("report" if use_report else "no_audio") and not points
    return reason in ("subtitle", "audio_rise_db") and all(
        isinstance(point, list) and len(point) == 2
        and type(point[0]) in (int, float) and 0 <= point[0] < duration
        and type(point[1]) in (int, float) and 0 <= point[1] < math.inf
        for point in points
    )


def plan(request):
    if "url" in request:
        from urllib.parse import parse_qsl, urlparse
        from .platforms import classify_public_url, is_creator_review
        from .comments import target
        from .reader import _is_sensitive_query_key

        url = request["url"]
        if set(request) != {"url"} or not isinstance(url, str):
            raise ValueError("Provide one URL for offline planning")
        parsed = urlparse(url)
        if (parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None
                or any(_is_sensitive_query_key(k) for k, _ in parse_qsl(parsed.query, keep_blank_values=True))):
            raise ValueError("Expected a public URL without credentials")
        from .release_sources import source_kind

        publication = source_kind(url)
        if publication:
            return {"result": "ready", "kind": publication, "network": False,
                    "authorization": "public", "cost": "one HTTPS request up to 8 MiB",
                    "watch_available": True, "read_method": "watch --once", "min_interval_seconds": 60,
                    "support": "public_metadata_only", "availability": "unknown"}
        review = is_creator_review(url)
        locator = target(url)
        kind = "creator_review" if review else "comment" if locator is not None else classify_public_url(url)
        return {"result": "ready", "kind": kind, "network": False, "cost": "unknown",
                "authorization": "required" if review else "unknown",
                "read_method": "local_export" if review else None if locator == {} else "envoy_read",
                "support": "export_only" if review else "ambiguous" if locator == {} else "unknown",
                "watch_available": False, "snapshot_check": "unknown" if parsed.scheme == "https" else None}

    if "creator_review" in request:
        from .replay_metrics import review_sessions

        if set(request) != {"path", "creator_review"}:
            raise ValueError("Request the session export separately from a media scan")
        return review_sessions(local_file(request["path"]), request["creator_review"])
    if set(request) - {"path", "scan", "top_k", "window_seconds", "max_asr_seconds", "budget", "report"}:
        raise ValueError("Unknown plan option")
    path = local_file(request.get("path"))
    kind = classify_local_source(path).kind
    budget = Budget.model_validate(request.get("budget", {}))
    if request.get("scan", False) is False:
        size = path.stat().st_size
        tools = [tool for tool in ("ffmpeg", "ffprobe")
                 if kind == "video" and not shutil.which(os.getenv(tool.upper() + "_BIN", tool))]
        watch_available = False
        if path.suffix.lower() == ".json" and size <= min(8_388_608, budget.max_download_bytes):
            from .local_watch import snapshot

            try:
                snapshot(path)
                watch_available = True
            except (ValueError, RecursionError, OSError):
                pass
        return {
            "watch_available": watch_available,
            "result": "ready", "kind": kind, "bytes": size,
            "read_method": "envoy_read" if kind != "unsupported" else None,
            "missing_tools": tools, "cost": "unknown",
            "scan_available": kind == "video" and not tools and 0 < size <= budget.max_download_bytes,
            "max_download_bytes": budget.max_download_bytes,
            "snapshot_check": "requires envoy.snapshot/1" if path.suffix.lower() == ".json" else None,
        }
    if request["scan"] is not True or kind != "video":
        raise ValueError("scan requires a local audio or video file")
    top_k = _limit(request, "top_k", 5, 20)
    width = _limit(request, "window_seconds", 50, 600)
    total = _limit(request, "max_asr_seconds", 250, 3600)
    deadline = time.monotonic() + budget.max_work_seconds
    validate_local_video_path(path, max_bytes=budget.max_download_bytes)
    initial = stamp(path)
    revision = _file_sha256(path, budget.max_work_seconds)
    use_report = "report" in request
    cache = cache_dir("replay-scans") / f"{digest(['scan-v1', revision, use_report])}.json"
    scan = collections._read(cache)
    hit = _usable_scan(scan, use_report)
    if not hit:
        duration, reason, points = _scan(path, deadline, duration_only=use_report)
        scan = {"duration": duration, "reason": reason, "points": points, "expires_at": time.time() + 86400}
    if stamp(path) != initial:
        raise ValueError("File changed during scan. Retry after recording finishes.")
    if not hit:
        collections._write(cache, scan)
    duration = scan["duration"]
    report_info = {}
    cards_by_start = {}
    if use_report:
        from .replay_metrics import minute_cards

        cards, report_info = minute_cards(request["report"], duration)
        picks = []
        for card in cards:
            a, b = card["mapped_seconds"]
            length = min(total, width, b - a)
            if not length or len(picks) >= top_k:
                break
            start = a + (b - a - length) / 2
            cards_by_start[start] = card
            picks.append((start, start + length, None))
            total -= length
    else:
        picks = _windows(duration, scan["points"], top_k, width, total)
    if time.monotonic() >= deadline:
        raise TimeoutError
    tokens = min(budget.max_response_tokens or 1800, budget.max_total_response_tokens or 1_000_000)
    while True:
        windows, skipped = [], []
        cursor = 0
        for i, (start, end, trigger) in enumerate(sorted(picks)):
            if cursor < start:
                skipped.append([cursor, start])
            frames = min(3, (budget.max_visual_inputs + len(picks) - 1 - i) // len(picks))
            windows.append({"scope": {"start_seconds": start, "end_seconds": end},
                            "max_visual_inputs": frames,
                            **({"report": cards_by_start[start]} if use_report else {"trigger_seconds": trigger})})
            cursor = end
        if cursor < duration:
            skipped.append([cursor, duration])
        result = {"result": "ready", "duration_seconds": duration, "source_revision": revision,
                  "scan_cache_hit": hit, "selection": scan["reason"], "windows": windows,
                  "unselected_seconds": skipped, "planned_seconds": sum(b-a for a, b, _ in picks),
                  "asr_seconds_used": 0, "frames_used": 0,
                  "note": "Candidates only. Verify speech and images before claiming a highlight."}
        if use_report:
            result["report"] = report_info
        if not windows and (scan["points"] or cards_by_start):
            raise ValueError("Response budget too small for one candidate")
        encoded = json.dumps(result, ensure_ascii=False)
        if _estimated_tokens(encoded) <= tokens and len(encoded) <= min(
            budget.max_response_chars, budget.max_total_response_chars
        ):
            return result
        if not picks:
            raise ValueError("Response budget too small for a plan")
        picks.pop()
