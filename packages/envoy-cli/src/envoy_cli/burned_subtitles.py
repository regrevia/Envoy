"""Read burned-in subtitles from the video frame strip.

Many Chinese short-video creators burn their script into the frame. Those
glyphs are human-typed, so they outrank any ASR output on homophones — but
they are also self-censored (創作者 type ``hg`` for 合规 to survive platform
review). This module only *reads* them; cross-checking them against ASR is
left to the caller.

Sampling choices and why:

* **2 seconds between frames** — a subtitle cue stays on screen 1–2 seconds, so
  a 2 s interval cannot miss a cue entirely.
* **bottom 20% of the frame** — burned-in subtitles sit around y 78%–98%;
  cropping keeps OCR away from the scene itself (which is where the garbage
  text comes from on game footage).
* **average-hash dedup** — consecutive frames whose strip has not changed are
  OCR'd once. On talking-head video this roughly halves the work.
* **text-shape gate** — if the result looks like a game HUD or a slide
  (digits/symbols > 18% of characters, or average cue longer than 80 chars),
  the whole source is rejected rather than allowed to corrupt the transcript.
  That is a *refusal*, and refusing is the point: bad "ground truth" is worse
  than no ground truth.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from .media import MediaCapabilityMissing, MediaProcessingError

__all__ = [
    "extract_burned_subtitles",
    "merge_cues",
    "looks_like_subtitles",
]

CROP_BOTTOM_RATIO = 0.20
DEFAULT_INTERVAL_SECONDS = 2.0
DEFAULT_MAX_WORK_SECONDS = 120
DEFAULT_MAX_FRAMES = 900
JUNK_CHARS = set("/&%:°×·•|*#@~^")
JUNK_RATIO_LIMIT = 0.18
AVG_CUE_LENGTH_LIMIT = 80
MIN_SUBTITLE_CUES = 5
HASH_HAMMING_LIMIT = 6


# ------------------------------------------------------------------ time math


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (
        0x2E80 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFFEF
        or 0x3000 <= code <= 0x303F
    )


# ------------------------------------------------------------------ frame strip


def _ffmpeg() -> str:
    binary = shutil.which(os.getenv("FFMPEG_BIN", "ffmpeg"))
    if not binary:
        raise MediaCapabilityMissing("Burned-in subtitle OCR requires FFmpeg")
    return binary


def extract_strip_frames(
    video_path: str | Path,
    frame_dir: str | Path,
    *,
    interval: float = DEFAULT_INTERVAL_SECONDS,
    crop_bottom: float = CROP_BOTTOM_RATIO,
    max_work_seconds: int = DEFAULT_MAX_WORK_SECONDS,
    max_frames: int = DEFAULT_MAX_FRAMES,
    start_seconds: float = 0.0,
    end_seconds: float | None = None,
) -> list[tuple[Path, float]]:
    """Cut the bottom strip out of frames sampled every ``interval`` seconds.

    One ffmpeg process does the whole range: per-frame seeking would spawn one
    process per sample and dominate the runtime on a 20-minute video.

    Returns ``[(path, timestamp_seconds), ...]``; timestamps are approximate to
    half an interval, which is fine because a cue lasts 1–2 seconds.
    """
    root = Path(frame_dir)
    root.mkdir(parents=True, exist_ok=True)
    if any(root.glob("*.jpg")):
        raise MediaProcessingError("Subtitle frame directory must not contain existing JPEGs")

    start = max(float(start_seconds), 0.0)
    command = [
        _ffmpeg(),
        "-nostdin", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}",
        "-i", str(video_path),
    ]
    if end_seconds is not None and float(end_seconds) > start:
        command += ["-t", f"{float(end_seconds) - start:.3f}"]
    command += [
        "-vf",
        f"fps={1.0 / max(interval, 0.05):.6f},"
        f"crop=iw:ih*{crop_bottom:.4f}:0:ih*{1.0 - crop_bottom:.4f}",
        "-frames:v", str(max(int(max_frames), 1)),
        "-q:v", "2",
        str(root / "%06d.jpg"),
    ]
    try:
        subprocess.run(
            command,
            capture_output=True,
            timeout=max(int(max_work_seconds), 1),
            check=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaProcessingError(
            "Burned-in subtitle frame extraction exceeded max_work_seconds"
        ) from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b"").decode("utf-8", "replace").strip()[:200]
        raise MediaProcessingError(f"FFmpeg failed while cutting subtitle strips: {detail}") from exc

    frames = sorted(root.glob("*.jpg"))
    return [
        (frame, start + index * interval)
        for index, frame in enumerate(frames)
    ]


# ------------------------------------------------------------------ dedup hashes


def _average_hash(path: Path, size: int = 16) -> bytes | None:
    """Cheap average hash of the strip; ``None`` when Pillow is absent."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as image:
            small = image.convert("L").resize((size, size))
            pixels = list(small.getdata())
    except Exception:
        return None
    mean = sum(pixels) / max(len(pixels), 1)
    return bytes(1 if value > mean else 0 for value in pixels)


def _hamming(a: bytes | None, b: bytes | None) -> int:
    if a is None or b is None:
        return 999
    return sum(x != y for x, y in zip(a, b))


# ------------------------------------------------------------------ OCR text


def _merge_regions(regions: list[dict]) -> str:
    """Join OCR regions into readable text, keeping CJK tight and line breaks.

    Port of ``reader._merge_ocr_region_text`` so this module stays importable
    without pulling in the reader (which imports us, not the other way round).
    """
    rows: list[tuple[float, float, float, float, str]] = []
    for region in regions:
        text = str(region.get("text") or "").strip()
        bbox = region.get("bbox")
        if not text or not isinstance(bbox, list) or len(bbox) != 4:
            continue
        try:
            left, top, right, bottom = (float(value) for value in bbox)
        except (TypeError, ValueError):
            continue
        if right <= left or bottom <= top:
            continue
        rows.append((top, left, right, bottom, text))
    if not rows:
        return ""
    rows.sort(key=lambda row: (row[0], row[1]))

    lines: list[dict] = []
    for top, left, right, bottom, text in rows:
        height = bottom - top
        target = None
        for line in reversed(lines[-6:]):
            overlap = min(bottom, line["bottom"]) - max(top, line["top"])
            if overlap > 0.5 * min(height, line["bottom"] - line["top"]):
                target = line
                break
        if target is None:
            lines.append({"top": top, "bottom": bottom, "items": [(left, text)]})
        else:
            target["top"] = min(target["top"], top)
            target["bottom"] = max(target["bottom"], bottom)
            target["items"].append((left, text))

    rendered: list[str] = []
    for line in sorted(lines, key=lambda item: (item["top"], item["items"][0][0])):
        pieces: list[str] = []
        for _left, text in sorted(line["items"], key=lambda entry: entry[0]):
            if not pieces:
                pieces.append(text)
            elif _is_cjk(text[0]) or _is_cjk(pieces[-1][-1]):
                pieces.append(text)
            else:
                pieces.append(" " + text)
        rendered.append("".join(pieces))
    return "\n".join(rendered).strip()


class _OcrSession:
    """One OCR backend for the whole run, so the engine is built once.

    ``ocr.extract_image_ocr`` constructs a fresh RapidOCR engine on every call.
    For 600 sampled frames that turns a one-minute job into half an hour, so
    the session keeps the engine alive and routes each strip through it.

    A custom ``ocr_fn`` bypasses the engine entirely (the seam tests use), and
    any other backend keeps going through ``extract_image_ocr`` untouched.
    """

    def __init__(
        self,
        *,
        profile: str,
        language: str,
        backend: str,
        ocr_fn: Callable[..., dict] | None,
    ) -> None:
        self._profile = profile
        self._language = language
        self._backend = backend
        self._ocr_fn = ocr_fn
        self._lock = threading.Lock()
        self._rapid_engine = None
        self._selected: str | None = None

    def read(self, path: Path) -> tuple[list[dict], str]:
        try:
            if self._ocr_fn is not None:
                result = self._ocr_fn(
                    path,
                    profile=self._profile,
                    language=self._language,
                    backend=self._backend,
                )
                if not isinstance(result, dict):
                    return [], ""
                return list(result.get("regions") or []), str(result.get("backend") or "")
            from . import ocr as ocr_mod

            if self._selected is None:
                self._selected = ocr_mod.select_ocr_backend(self._backend)
            if self._selected == "rapidocr":
                return self._read_rapidocr(ocr_mod, path), "rapidocr"
            result = ocr_mod.extract_image_ocr(
                path,
                profile=self._profile,
                language=self._language,
                backend=self._selected,
            )
            return list(result.get("regions") or []), str(result.get("backend") or self._selected)
        except (RuntimeError, ModuleNotFoundError) as exc:
            raise MediaCapabilityMissing(
                f"OCR is unavailable for burned-in subtitles: {exc}"
            ) from exc

    def _read_rapidocr(self, ocr_mod: Any, path: Path) -> list[dict]:
        if self._rapid_engine is None:
            with self._lock:
                if self._rapid_engine is None:
                    resolved = ocr_mod.resolve_ocr_language("rapidocr", self._language)
                    self._rapid_engine = ocr_mod._create_rapidocr_engine(
                        language=resolved, profile=self._profile
                    )
        try:
            width, height = ocr_mod._image_size(path)
            output = self._rapid_engine(str(path))
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"RapidOCR failed to process the image ({type(exc).__name__})"
            ) from exc
        return ocr_mod._parse_rapidocr_result(output, width=width, height=height)


def _ocr_strip(path: Path, session: _OcrSession) -> tuple[str, float, str]:
    regions, backend_name = session.read(path)
    text = _merge_regions(regions)
    scores = [
        float(region.get("confidence") or 0)
        for region in regions
        if str(region.get("text") or "").strip()
    ]
    mean_score = sum(scores) / len(scores) if scores else 0.0
    return text, round(mean_score, 3), backend_name


# ------------------------------------------------------------------ cue merging


def merge_cues(
    frame_cues: list[dict],
    *,
    gap: float = 3.0,
    interval: float = DEFAULT_INTERVAL_SECONDS,
) -> list[dict]:
    """Merge identical consecutive frame readings into a cue timeline.

    A cue stays on screen for several sampled frames; without merging you get
    the same sentence eleven times and no idea when it started or stopped.

    Empty frames are dropped but count toward the gap: a cue resumes if it is
    seen again within ``gap`` seconds, otherwise it starts a new cue.
    """
    merged: list[dict] = []
    for item in frame_cues:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        when = float(item.get("time") or 0.0)
        score = float(item.get("score") or 0.0)
        if (
            merged
            and merged[-1]["text"] == text
            and (when - merged[-1]["last"]) <= gap
        ):
            merged[-1]["last"] = when
            merged[-1]["score"] = max(merged[-1]["score"], score)
        else:
            merged.append({"start": when, "last": when, "text": text, "score": score})

    cues: list[dict] = []
    for index, item in enumerate(merged):
        end = item["last"] + interval
        if index + 1 < len(merged):
            end = min(end, merged[index + 1]["start"])
        if end <= item["start"]:
            end = item["start"] + max(interval, 1.0)
        cues.append(
            {
                "start": round(item["start"], 3),
                "end": round(end, 3),
                "text": item["text"],
                "score": item["score"],
            }
        )
    return cues


# ------------------------------------------------------------------ authenticity gate


def looks_like_subtitles(
    cues: list[dict],
    *,
    min_cues: int = MIN_SUBTITLE_CUES,
) -> tuple[bool, str]:
    """Decide whether the OCR output really is subtitles.

    Game footage, screen recordings and slides carry plenty of text that is not
    a subtitle: HUD numbers, labels, tables. Feeding that in as "the correct
    text" would silently corrupt the transcript, so gate on simple statistics —
    subtitles are prose: few digits, few symbols, moderate line length.
    """
    texts = [
        str(cue.get("text") or "").strip()
        for cue in cues
        if str(cue.get("text") or "").strip()
    ]
    if len(texts) < min_cues:
        return False, f"only {len(texts)} cues"

    def junk_ratio(value: str) -> float:
        return sum(
            1 for char in value if char.isdigit() or char in JUNK_CHARS
        ) / max(len(value), 1)

    junk = sum(junk_ratio(text) for text in texts) / len(texts)
    avg_len = sum(len(text) for text in texts) / len(texts)
    if junk > JUNK_RATIO_LIMIT:
        return (
            False,
            f"digits/symbols {junk * 100:.0f}% - looks like UI, not subtitles",
        )
    if avg_len > AVG_CUE_LENGTH_LIMIT:
        return False, f"average cue {avg_len:.0f} chars - too long for subtitles"
    return True, f"digits {junk * 100:.0f}%, average {avg_len:.0f} chars"


# ------------------------------------------------------------------ top level


def extract_burned_subtitles(
    video_path: str | Path,
    *,
    interval: float = DEFAULT_INTERVAL_SECONDS,
    crop_bottom: float = CROP_BOTTOM_RATIO,
    ocr_profile: str = "balanced",
    ocr_language: str = "auto",
    ocr_backend: str = "auto",
    max_work_seconds: int = DEFAULT_MAX_WORK_SECONDS,
    max_frames: int = DEFAULT_MAX_FRAMES,
    start_seconds: float = 0.0,
    end_seconds: float | None = None,
    workers: int = 4,
    ocr_fn: Callable[..., dict] | None = None,
) -> dict[str, Any]:
    """Sample frames, OCR the bottom strip, and return a subtitle-cue timeline.

    Returns::

        {
          "status": "ready" | "no_subtitles" | "rejected",
          "reason": "...",              # always present, human readable
          "cues": [{"start": ..., "end": ..., "text": ...}],
          "frames": int,                # frames sampled
          "frames_ocrd": int,           # frames actually passed to OCR
          "backend": "...",             # OCR backend that ran
        }

    The status is deliberately three-valued: ``no_subtitles`` means the gate
    found nothing to use, ``rejected`` means the strip looked like UI rather
    than subtitles, and ``ready`` means the cues are usable *as cues* — the
    caller still has to decide whether to trust them over ASR.
    """
    started = time.monotonic()
    deadline = started + max(int(max_work_seconds), 1)

    source = Path(video_path).expanduser().resolve()
    if not source.is_file():
        raise MediaProcessingError("Burned-in subtitle OCR needs a local video file")

    session = _OcrSession(
        profile=ocr_profile,
        language=ocr_language,
        backend=ocr_backend,
        ocr_fn=ocr_fn,
    )

    with tempfile.TemporaryDirectory(prefix="envoy-burned-subs-") as temporary_dir:
        frames = extract_strip_frames(
            source,
            Path(temporary_dir) / "strips",
            interval=interval,
            crop_bottom=crop_bottom,
            max_work_seconds=max(int(max_work_seconds), 1),
            max_frames=max_frames,
            start_seconds=start_seconds,
            end_seconds=end_seconds,
        )
        if not frames:
            return {
                "status": "no_subtitles",
                "reason": "no frames were sampled in the requested range",
                "cues": [],
                "frames": 0,
                "frames_ocrd": 0,
                "backend": "",
            }

        # --- perceptual dedup: only OCR strips that changed ---
        todo: list[tuple[int, Path, float]] = []
        previous: bytes | None = None
        for index, (frame, when) in enumerate(frames):
            if time.monotonic() >= deadline:
                raise MediaProcessingError(
                    "Burned-in subtitle OCR exceeded max_work_seconds before reading frames"
                )
            digest = _average_hash(frame)
            if previous is None or _hamming(digest, previous) > HASH_HAMMING_LIMIT:
                todo.append((index, frame, when))
                previous = digest

        # --- OCR, worker threads (onnxruntime releases the GIL) ---
        results: dict[int, tuple[str, float, str]] = {}
        backend_used = ""
        def read_strip(frame):
            if time.monotonic() >= deadline:
                raise MediaProcessingError("Subtitle OCR time budget exhausted")
            return _ocr_strip(frame, session)

        if todo and workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(read_strip, frame)
                    for _, frame, _ in todo
                ]
                for (index, _frame, _when), future in zip(todo, futures):
                    text, score, used = future.result()
                    results[index] = (text, score, used)
                    backend_used = used or backend_used
        else:
            for index, frame, _when in todo:
                text, score, used = read_strip(frame)
                results[index] = (text, score, used)
                backend_used = used or backend_used

        # --- fill deduped frames with the previous reading ---
        frame_cues: list[dict] = []
        last_text, last_score = "", 0.0
        for index, (_frame, when) in enumerate(frames):
            if index in results:
                last_text, last_score, _used = results[index]
            frame_cues.append(
                {"frame": index, "time": round(when, 3), "text": last_text, "score": last_score}
            )

    cues = merge_cues(frame_cues, interval=interval)
    if not cues:
        return {
            "status": "no_subtitles",
            "reason": "no subtitle text was read from the frame strip",
            "cues": [],
            "frames": len(frames),
            "frames_ocrd": len(todo),
            "backend": backend_used,
        }
    ok, why = looks_like_subtitles(cues)
    if not ok:
        return {
            "status": "rejected",
            "reason": why,
            "cues": [],
            "frames": len(frames),
            "frames_ocrd": len(todo),
            "backend": backend_used,
        }
    return {
        "status": "ready",
        "reason": why,
        "cues": cues,
        "frames": len(frames),
        "frames_ocrd": len(todo),
        "backend": backend_used,
    }
