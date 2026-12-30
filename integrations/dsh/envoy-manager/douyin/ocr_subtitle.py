"""Extract burned-in subtitles from a video via OCR.

Douyin creators usually burn their own subtitles into the frame. Those are
author-written text, so they outrank any ASR result. This script pulls frames
at a fixed interval, crops the strip where subtitles usually sit, OCRs it, and
merges identical consecutive lines into a cue timeline.

Two speed tricks, because plain sequential OCR is ~1.8s/frame:
  * perceptual-hash dedup: consecutive frames showing the same subtitle are
    OCR'd once (halves the work on typical talking-head video)
  * thread pool: the remaining frames are OCR'd N workers at a time

Layout notes (measured on real Douyin videos):
  * burned-in subtitles sit around y 73%-88% of the frame, not only the very
    bottom 20% -- a bottom-only strip often clips the subtitle and instead
    picks up static scene text (box labels, mascots, channel watermarks)
  * bilingual videos stack 3-4 lines (Chinese + English); boxes must be grouped
    into visual lines by vertical position before reading order is applied
  * a static label/watermark that recurs at the same spot with similar text in
    many frames is dropped before cues are built

Usage:
    python ocr_subtitle.py <video> <outdir> [--interval 1.0] [--workers 8]
                           [--limit N] [--no-dedup] [--transcript ASR.txt]

    When <outdir>/transcript.txt (or --transcript) exists, ~10 probe frames are
    OCR'd with full-frame results to locate the subtitle band via ASR overlap;
    without it the fixed band y 71%-90% is used.

Outputs (in <outdir>):
    subtitle_ocr.txt   cue timeline: [mm:ss - mm:ss] text
    subtitle_ocr.json  raw per-frame cues + confidence + per-box detail
"""
import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path


def _resolve_ffmpeg():
    """FFMPEG_BIN / DOUYIN_FFMPEG_BIN > ffmpeg on PATH > imageio-ffmpeg's bundled copy."""
    configured = os.environ.get("FFMPEG_BIN") or os.environ.get("DOUYIN_FFMPEG_BIN")
    if configured:
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


FFMPEG = _resolve_ffmpeg()

# Subtitles usually sit around y 73%-88% (the old 78%-98% strip cut their top
# off and picked up bottom scene text instead). y 71%-90% keeps the whole
# subtitle block while staying clear of the whiteboard/scene text above it.
CROP = "crop=iw:ih*0.19:0:ih*0.71"

# Boxes below this recognition score are usually hallucinated glyphs on frames
# without any real subtitle (e.g. "S" at 0.54 / "微心" at 0.56 / "2" at 0.66),
# while real subtitle boxes on the test videos score >= 0.85.
MIN_BOX_SCORE = 0.7

_ENGINE = None

_STATS_LOCK = threading.Lock()
_OCR_STATS = None


def _reset_ocr_stats():
    global _OCR_STATS
    with _STATS_LOCK:
        _OCR_STATS = {
            "frames": 0,
            "full_calls": 0,
            "retry_calls": 0,
            "errors": 0,
            "engine_calls": 0,
            "frame_seconds": [],
            "engine_seconds": [],
        }


def _stat_add(key, value=1):
    with _STATS_LOCK:
        if _OCR_STATS is not None:
            _OCR_STATS[key] += value


def _stat_append(key, value):
    with _STATS_LOCK:
        if _OCR_STATS is not None:
            _OCR_STATS[key].append(round(float(value), 4))


def _engine_timed(img):
    """Run the OCR engine and record its wall time without changing the result."""
    t0 = time.perf_counter()
    try:
        return _ENGINE(img)
    finally:
        _stat_add("engine_calls")
        _stat_append("engine_seconds", time.perf_counter() - t0)


def _init_engine():
    global _ENGINE
    # onnxruntime defaults to one thread per core; with a thread pool that
    # oversubscribes the CPU and everything gets slower. Pin it low.
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("ORT_NUM_THREADS", "2")
    cv_threads = os.environ.get("DOUYIN_OCR_CV_THREADS", "").strip()
    if cv_threads:
        try:
            import cv2
            cv2.setNumThreads(max(1, int(cv_threads)))
        except (TypeError, ValueError):
            pass
    from rapidocr_onnxruntime import RapidOCR
    _ENGINE = RapidOCR()


def _read_image(path):
    """cv2.imread chokes on non-ANSI paths (e.g. emoji in archive folder names)."""
    import cv2
    import numpy as np
    data = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _ocr_one(path):
    """Runs inside a worker thread. Returns a list of text boxes."""
    global _ENGINE
    if _ENGINE is None:
        _init_engine()
    frame_t0 = time.perf_counter()
    try:
        def collect(res, k=1.0):
            boxes = []
            for poly, txt, score in res or []:
                txt = str(txt).strip()
                if not txt or float(score) < MIN_BOX_SCORE:
                    continue
                xs = [float(p[0]) / k for p in poly]
                ys = [float(p[1]) / k for p in poly]
                boxes.append({
                    "text": txt,
                    "score": float(score),
                    "x0": min(xs), "y0": min(ys),
                    "x1": max(xs), "y1": max(ys),
                })
            return boxes

        try:
            _stat_add("full_calls")
            res, _ = _engine_timed(path)
        except Exception:
            _stat_add("errors")
            return []
        boxes = collect(res)
        if boxes:
            return boxes
        # Big glyphs in a short crop band can make the detector return nothing at
        # full size (e.g. a 1080x220 crop). Half-size retry recovers those frames.
        try:
            import cv2
            img = _read_image(path)
            if img is None:
                return []
            small = cv2.resize(img, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            _stat_add("retry_calls")
            res, _ = _engine_timed(small)
            return collect(res, k=0.5)
        except Exception:
            _stat_add("errors")
            return []
    finally:
        _stat_add("frames")
        _stat_append("frame_seconds", time.perf_counter() - frame_t0)


def _phash(path, size=16):
    """Cheap average hash; returns bytes of 0/1."""
    import cv2
    img = _read_image(path)
    if img is None:
        return None
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    img = cv2.resize(gray, (size, size), interpolation=cv2.INTER_AREA)
    mean = img.mean()
    return bytes((img > mean).astype("uint8").flatten())


def _hamming(a, b):
    if a is None or b is None:
        return 999
    return sum(x != y for x, y in zip(a, b))


MASK_HAMMING_MAX = 5


def _gray_of(path):
    import cv2
    try:
        img = _read_image(path)
    except OSError:
        return None
    if img is None:
        return None
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def _mask_hash(path):
    """Text-mask signature for subtitle-band dedup (an extra skip gate over pHash)."""
    import cv2
    gray = _gray_of(path)
    if gray is None:
        return None
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    mask = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                 cv2.THRESH_BINARY, 15, -8)
    small = cv2.resize(mask, (64, 16), interpolation=cv2.INTER_AREA)
    return (small > 80).astype("uint8").flatten()


def _blank_frame_features(path):
    """Cheap visual features for the conservative blank-frame prefilter."""
    import cv2
    gray = _gray_of(path)
    if gray is None:
        return None
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    bw = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                               cv2.THRESH_BINARY, 15, -8)
    _n, _labels, stats, _cent = cv2.connectedComponentsWithStats(bw, 8)
    h, _w = gray.shape
    tall = 0
    for x, y, ww, hh, area in stats[1:]:
        if area >= 15 and hh >= 10 and hh <= h * 0.4 and ww >= 3:
            tall += 1
    return {
        "tall": tall,
        "bw_ratio": round(float((bw > 0).mean()), 5),
        "bright_ratio": round(float((gray > 200).mean()), 5),
    }


def _is_blank_frame(path):
    """Conservative blank test calibrated on the 6-video eval set (zero misses)."""
    f = _blank_frame_features(path)
    if f is None:
        return False, None
    return (f["tall"] < 3 and f["bw_ratio"] < 0.02
            and f["bright_ratio"] < 0.003), f


_NORM_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]")


def _norm_text(s):
    return _NORM_RE.sub("", s or "")


def _similar_text(a, b):
    if a == b:
        return True
    if len(a) >= 2 and len(b) >= 2 and (a in b or b in a):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


def find_static_overlays(frame_boxes, frame_w, frame_h, min_fraction=0.2, min_frames=3):
    """Find boxes that recur at the same spot with similar text across frames.

    Watermarks, mascots and fixed background labels stay in one place and keep
    the same wording; subtitles change text from frame to frame. A cluster
    that shows up in >= max(min_frames, min_fraction * frames) frames is treated
    as a static overlay.
    """
    if frame_w <= 0 or frame_h <= 0 or not frame_boxes:
        return []
    clusters = []
    for fi, boxes in enumerate(frame_boxes):
        for b in boxes:
            t = _norm_text(b["text"])
            if not t:
                continue
            cx = (b["x0"] + b["x1"]) / 2.0 / frame_w
            cy = (b["y0"] + b["y1"]) / 2.0 / frame_h
            hit = None
            for cl in clusters:
                if abs(cl["cx"] - cx) <= 0.06 and abs(cl["cy"] - cy) <= 0.12 \
                        and _similar_text(cl["rep"], t):
                    hit = cl
                    break
            if hit is None:
                hit = {"cx": cx, "cy": cy, "rep": t, "frames": set(), "texts": set()}
                clusters.append(hit)
            hit["frames"].add(fi)
            hit["texts"].add(t)
    threshold = max(min_frames, int(round(len(frame_boxes) * min_fraction)))
    overlays = [cl for cl in clusters if len(cl["frames"]) >= threshold]
    overlays.sort(key=lambda cl: -len(cl["frames"]))
    return overlays


def _is_overlay(box, overlays, frame_w, frame_h):
    t = _norm_text(box["text"])
    if not t:
        return False
    cx = (box["x0"] + box["x1"]) / 2.0 / frame_w
    cy = (box["y0"] + box["y1"]) / 2.0 / frame_h
    for cl in overlays:
        if abs(cl["cx"] - cx) <= 0.08 and abs(cl["cy"] - cy) <= 0.16 \
                and _similar_text(cl["rep"], t):
            return True
    return False


def group_lines(boxes):
    """Group OCR boxes into visual lines, top-to-bottom, left-to-right.

    The old code bucketed by (y/20) which split/reordered lines whose boxes sit
    a few pixels apart (bilingual stacked subtitles, big yellow digits). Here
    boxes are merged when they overlap vertically or share a vertical center.
    """
    ordered = sorted(boxes, key=lambda b: (b["y0"] + b["y1"]) / 2.0)
    lines = []
    for b in ordered:
        yc = (b["y0"] + b["y1"]) / 2.0
        bh = max(b["y1"] - b["y0"], 1.0)
        best = None
        best_dist = None
        for ln in lines:
            lh = max(ln["y1"] - ln["y0"], 1.0)
            dist = abs(yc - ln["yc"])
            if dist <= 0.5 * min(bh, lh) and (best_dist is None or dist < best_dist):
                best, best_dist = ln, dist
        if best is None:
            lines.append({"boxes": [b], "y0": b["y0"], "y1": b["y1"], "yc": yc})
        else:
            best["boxes"].append(b)
            best["y0"] = min(best["y0"], b["y0"])
            best["y1"] = max(best["y1"], b["y1"])
            best["yc"] = sum((x["y0"] + x["y1"]) / 2.0 for x in best["boxes"]) / len(best["boxes"])
    lines.sort(key=lambda ln: ln["yc"])
    for ln in lines:
        ln["boxes"].sort(key=lambda b: b["x0"])
    return lines


def _drop_contained(boxes):
    """Drop OCR artifact boxes mostly covered by a bigger box.

    E.g. a tiny "八" detected inside a large yellow digit "4" of a subtitle.
    """
    kept = []
    for b in sorted(boxes, key=lambda b: -((b["x1"] - b["x0"]) * (b["y1"] - b["y0"]))):
        area = max((b["x1"] - b["x0"]) * (b["y1"] - b["y0"]), 1.0)
        covered = 0.0
        for k in kept:
            ix = min(b["x1"], k["x1"]) - max(b["x0"], k["x0"])
            iy = min(b["y1"], k["y1"]) - max(b["y0"], k["y0"])
            if ix > 0 and iy > 0:
                covered = max(covered, ix * iy / area)
        if covered < 0.45:
            kept.append(b)
    return kept


def _join_boxes(boxes):
    parts = []
    acc = ""
    prev_box = None
    for b in boxes:
        t = b["text"].strip()
        if not t:
            continue
        # OCR sometimes splits a line into two overlapping boxes and repeats a
        # seam glyph in both (e.g. "...watching" + "g Keith do..."). Drop the
        # repeated prefix when the boxes physically overlap.
        if prev_box is not None and prev_box["x1"] > b["x0"] + 1:
            for n in range(min(len(t), len(acc), 6), 0, -1):
                if acc.endswith(t[:n]):
                    t = t[n:].strip()
                    break
            if not t:
                continue
        if parts:
            prev = acc[-1:]
            nxt = t[:1]
            if prev.isascii() and nxt.isascii() and prev.isalnum() and nxt.isalnum():
                parts.append(" ")
                acc += " "
        parts.append(t)
        acc += t
        prev_box = b
    return "".join(parts).strip()


def rebuild_frame(boxes, overlays, frame_w, frame_h):
    """Return (text, score, kept_boxes) for one frame after overlay filtering."""
    kept = [b for b in boxes
            if b["text"].strip() and not _is_overlay(b, overlays, frame_w, frame_h)]
    kept = _drop_contained(kept)
    if not kept:
        return "", 0.0, []
    lines = group_lines(kept)
    kept_lines = []
    for ln in lines:
        txt = _join_boxes(ln["boxes"])
        nt = _norm_text(txt)
        x0 = min(b["x0"] for b in ln["boxes"])
        x1 = max(b["x1"] for b in ln["boxes"])
        cx = (x0 + x1) / 2.0 / frame_w if frame_w else 0.5
        width = (x1 - x0) / frame_w if frame_w else 1.0
        # short text parked at the far left/right edge is a watermark or a
        # corner label, not a subtitle line
        if len(nt) <= 4 and (cx < 0.2 or cx > 0.8) and width < 0.25:
            continue
        kept_lines.append((ln, txt))
    if not kept_lines:
        return "", 0.0, []
    text = " ".join(txt for _ln, txt in kept_lines if txt)
    # a lone glyph (e.g. a partial character caught during a fade) is an OCR
    # artifact, not a subtitle line
    if len(_norm_text(text)) < 2:
        return "", 0.0, []
    kept = [b for ln, _txt in kept_lines for b in ln["boxes"]]
    score = sum(b["score"] for b in kept) / len(kept)
    compact = [{"text": b["text"], "score": round(b["score"], 3),
                "x0": round(b["x0"]), "y0": round(b["y0"]),
                "x1": round(b["x1"]), "y1": round(b["y1"])} for b in kept]
    return text.strip(), round(score, 3), compact


def extract_frames(video, frame_dir, interval, limit=None, crop=None):
    os.makedirs(frame_dir, exist_ok=True)
    for old in Path(frame_dir).glob("*.jpg"):
        old.unlink()
    fps = 1.0 / interval
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-i", video,
           "-vf", "fps=%s,%s" % (fps, crop or CROP),
           "-q:v", "2"]
    if limit:
        cmd += ["-frames:v", str(limit)]
    cmd.append(os.path.join(frame_dir, "%06d.jpg"))
    subprocess.run(cmd, check=True)
    frames = sorted(Path(frame_dir).glob("*.jpg"))
    return frames


ASR_RE = re.compile(r"^\[(\d+):(\d+)\]\s*(.+)$")
SRT_TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_transcript_segments(path):
    """Rough ASR segments from transcript.txt ([mm:ss] text), end = next start."""
    segs = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                m = ASR_RE.match(line.strip())
                if m:
                    segs.append({"start": int(m.group(1)) * 60 + int(m.group(2)),
                                 "text": m.group(3).strip()})
    except OSError:
        return []
    for i, s in enumerate(segs):
        s["end"] = segs[i + 1]["start"] if i + 1 < len(segs) else s["start"] + 30
    return segs


def parse_srt_segments(path):
    """Sentence-level ASR segments from transcript.srt (start/end + text).

    transcript.txt merges 30-40s paragraphs, which is too coarse to check
    whether a given frame's on-screen text matches what is spoken at that
    moment; the .srt produced by yueying has proper timings.
    """
    segs = []
    try:
        with open(path, encoding="utf-8") as fh:
            blocks = fh.read().strip().split("\n\n")
    except OSError:
        return segs
    for b in blocks:
        lines = [x for x in b.splitlines() if x.strip()]
        if len(lines) < 3:
            continue
        m = SRT_TIME_RE.search(lines[1])
        if not m:
            continue
        t0 = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0
        t1 = int(m.group(5)) * 3600 + int(m.group(6)) * 60 + int(m.group(7)) + int(m.group(8)) / 1000.0
        segs.append({"start": t0, "end": t1, "text": "".join(lines[2:]).strip()})
    return segs


def _norm_text(s):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", s or "")


def _cjk_coverage(text, asr_text):
    t = _norm_text(text)
    cjk = [ch for ch in t if "\u4e00" <= ch <= "\u9fff"]
    if not cjk:
        return 0.0
    return sum(1 for ch in cjk if ch in asr_text) / len(cjk)


def _probe_duration(video):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", video],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def detect_subtitle_band(video, asr_segs, workdir, timings=None, probe_workers=1):
    """Find the vertical band that holds the burned-in subtitles.

    Probe ~10 full frames, OCR each, and score text lines against what whisper
    heard at that timestamp. Subtitle lines match the speech; slides, document
    pages, whiteboards and UI labels usually match much less (or sit at a
    different height). A 20%-tall band is slid over the frame and the band with
    the most ASR-supported characters wins; then adjacent lines of the same
    subtitle block (e.g. the English line under the Chinese one) are pulled in.

    Returns (y0, y1) fractions of frame height, or None to keep the default.
    """
    global _ENGINE
    if not asr_segs:
        return None
    dur = _probe_duration(video)
    if dur <= 0:
        return None
    if _ENGINE is None:
        _init_engine()
    probe_dir = os.path.join(workdir, "probe_frames")
    os.makedirs(probe_dir, exist_ok=True)
    fractions = (0.08, 0.18, 0.28, 0.38, 0.48, 0.58, 0.68, 0.78, 0.88, 0.95)
    times = sorted({round(dur * f, 1) for f in fractions})
    supported = []
    all_boxes = []
    t_probe0 = time.perf_counter()
    probe_frames = []
    probe_workers = max(1, int(probe_workers or 1))

    def _probe_one(t):
        img_path = os.path.join(probe_dir, "probe_%08.2f.jpg" % t)
        t_seek = time.perf_counter()
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                        "-ss", str(t), "-i", video, "-frames:v", "1",
                        "-q:v", "3", img_path], check=False)
        seek_s = time.perf_counter() - t_seek
        if not os.path.exists(img_path):
            return None
        img = _read_image(img_path)
        if img is None:
            return None
        img_h, img_w = img.shape[:2]
        t_ocr = time.perf_counter()
        try:
            res, _ = _ENGINE(img)
        except Exception:
            return {"t": t, "seek_s": seek_s, "ocr_s": time.perf_counter() - t_ocr,
                    "res": None, "error": True, "dims": (img_h, img_w)}
        return {"t": t, "seek_s": seek_s, "ocr_s": time.perf_counter() - t_ocr,
                "res": res, "error": False, "dims": (img_h, img_w)}

    try:
        if probe_workers > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(probe_workers, len(times))) as ex:
                results = list(ex.map(_probe_one, times))
        else:
            results = [_probe_one(t) for t in times]
        for r in results:
            if not r:
                continue
            t = r["t"]
            if r["error"]:
                probe_frames.append({"t": t, "seek_s": round(r["seek_s"], 3),
                                     "ocr_s": round(r["ocr_s"], 3),
                                     "boxes": 0, "error": True})
                continue
            res = r["res"]
            probe_frames.append({"t": t, "seek_s": round(r["seek_s"], 3),
                                 "ocr_s": round(r["ocr_s"], 3),
                                 "boxes": len(res or [])})
            img_h, img_w = r["dims"]
            win = "".join(s["text"] for s in asr_segs
                          if s["start"] <= t + 2 and s["end"] >= t - 2)
            aw = _norm_text(win)
            for poly, txt, score in res or []:
                txt = str(txt).strip()
                if not txt or float(score) < MIN_BOX_SCORE:
                    continue
                ys = [float(p[1]) for p in poly]
                xs = [float(p[0]) for p in poly]
                b = {"t": t, "text": txt, "len": len(_norm_text(txt)),
                     "y0": min(ys) / img_h, "y1": max(ys) / img_h,
                     "x0": min(xs) / img_w, "x1": max(xs) / img_w}
                all_boxes.append(b)
                cov = _cjk_coverage(txt, aw)
                if cov >= 0.5 and b["len"] >= 2:
                    b["cov"] = cov
                    supported.append(b)
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)
    if timings is not None:
        timings["probe"] = {
            "total_s": round(time.perf_counter() - t_probe0, 3),
            "frame_count": len(probe_frames),
            "seek_s": round(sum(f["seek_s"] for f in probe_frames), 3),
            "ocr_s": round(sum(f["ocr_s"] for f in probe_frames), 3),
            "frames": probe_frames,
        }
    if len(supported) < 3:
        return None
    # Keep the search window shorter than subtitle-to-graphic spacing: a 0.20
    # window can swallow an on-screen table/label row above the subtitle (and
    # those labels sometimes also match the narration), pulling that text into
    # every cue. 0.12 still fits a single subtitle line.
    band_h = 0.12
    best = None
    y0 = 0.30
    while y0 <= 0.80 + 1e-9:
        y1 = y0 + band_h
        score = sum(b["len"] * b["cov"] for b in supported
                    if b["y0"] >= y0 - 0.005 and b["y1"] <= y1 + 0.005)
        if best is None or score > best[0]:
            best = (score, round(y0, 2), round(y1, 2))
        y0 = round(y0 + 0.01, 2)
    if best is None or best[0] < 8:
        return None
    _score, by0, by1 = best
    core = [b for b in supported
            if b["cov"] >= 0.7 and b["len"] >= 5
            and b["y0"] >= by0 - 0.005 and b["y1"] <= by1 + 0.005]
    if not core:
        return None
    by_t = {}
    for b in all_boxes:
        by_t.setdefault(b["t"], []).append(b)
    gap = 0.035
    g_y0, g_y1 = 1.0, 0.0
    used = 0
    for t, boxes in by_t.items():
        cb = [b for b in core if b["t"] == t]
        if not cb:
            continue
        fy0 = min(b["y0"] for b in cb)
        fy1 = max(b["y1"] for b in cb)
        centers = sorted((b["x0"] + b["x1"]) / 2.0 for b in cb)
        cx = centers[len(centers) // 2]
        # pull in vertically adjacent lines of this frame's subtitle block
        # (e.g. the English translation under the Chinese line), but only lines
        # that are near the same horizontal center and not 2-4 char labels --
        # otherwise whiteboard / slide / watermark text chains in and the band
        # balloons.
        changed = True
        while changed:
            changed = False
            for b in boxes:
                if b["y0"] >= fy0 and b["y1"] <= fy1:
                    continue
                # only grow downward (translation lines sit under the main
                # subtitle); growing up lets UI labels above the subtitle in.
                if b["y0"] < fy0 - 0.005:
                    continue
                if b["y1"] < fy0 - gap or b["y0"] > fy1 + gap:
                    continue
                if abs((b["x0"] + b["x1"]) / 2.0 - cx) > 0.22:
                    continue
                if b["len"] < 6:
                    continue
                ny0 = min(fy0, b["y0"])
                ny1 = max(fy1, b["y1"])
                if ny1 - ny0 > 0.28:
                    continue
                fy0, fy1 = ny0, ny1
                changed = True
        g_y0 = min(g_y0, fy0)
        g_y1 = max(g_y1, fy1)
        used += 1
    if used == 0:
        return None
    pad_top = 0.03
    pad_bottom = 0.04
    y0 = max(0.0, round(g_y0 - pad_top, 3))
    y1 = min(1.0, round(g_y1 + pad_bottom, 3))
    if y1 - y0 < 0.07:
        mid = (y0 + y1) / 2.0
        y0 = max(0.0, round(mid - 0.035, 3))
        y1 = min(1.0, round(mid + 0.035, 3))
    return y0, y1


def make_crop(band):
    y0, y1 = band
    return "crop=iw:ih*%.3f:0:ih*%.3f" % (y1 - y0, y0)


def fmt(t):
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return "%02d:%02d:%02d" % (h, m, s) if h else "%02d:%02d" % (m, s)


def merge_cues(frame_cues, gap=3.0):
    merged = []
    for c in frame_cues:
        txt = c["text"]
        if not txt:
            continue
        if merged and txt == merged[-1]["text"] and (c["time"] - merged[-1]["end"]) <= gap:
            merged[-1]["end"] = c["time"]
        else:
            merged.append({"start": c["time"], "end": c["time"], "text": txt, "score": c["score"]})
    return merged


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("outdir")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--no-dedup", action="store_true")
    pref_default = os.environ.get("DOUYIN_OCR_PREFILTER", "on").strip().lower()
    if pref_default not in ("off", "shadow", "on"):
        pref_default = "on"
    mask_default = os.environ.get("DOUYIN_OCR_MASK_DEDUP", "1").strip().lower() not in (
        "0", "false", "off", "no", "")
    ap.add_argument("--prefilter", choices=("off", "shadow", "on"), default=pref_default,
                    help="blank-frame prefilter: off, shadow (validate only) or on (default on)")
    ap.add_argument("--mask-dedup", action=argparse.BooleanOptionalAction, default=mask_default,
                    help="add text-mask similarity gate to pHash dedup (default on)")
    probe_default = os.environ.get("DOUYIN_OCR_PROBE_WORKERS", "10").strip()
    try:
        probe_default = max(1, int(probe_default))
    except ValueError:
        probe_default = 10
    ap.add_argument("--probe-workers", type=int, default=probe_default,
                    help="parallel probe frames (default 10; 1 = serial)")
    ap.add_argument("--transcript", default=None,
                    help="ASR transcript.txt used to locate the subtitle band "
                         "(default: <outdir>/transcript.txt if present)")
    a = ap.parse_args()

    t_all = time.time()
    t_perf0 = time.perf_counter()
    timings = {
        "video": os.path.basename(a.video),
        "interval": a.interval,
        "workers": a.workers,
        "dedup": not a.no_dedup,
        "limit": a.limit,
    }
    frame_dir = os.path.join(a.outdir, "subs_frames")

    # Try to locate the subtitle band from the ASR transcript (yueying writes
    # <outdir>/transcript.txt before this step). Falls back to the fixed crop.
    t0_perf = time.perf_counter()
    transcript = a.transcript or os.path.join(a.outdir, "transcript.txt")
    srt_path = os.path.splitext(transcript)[0] + ".srt"
    asr_segs = []
    if os.path.exists(srt_path):
        asr_segs = parse_srt_segments(srt_path)
    if not asr_segs and os.path.exists(transcript):
        asr_segs = parse_transcript_segments(transcript)
    timings["transcript_parse_s"] = round(time.perf_counter() - t0_perf, 3)
    timings["asr_segments"] = len(asr_segs)
    t0_perf = time.perf_counter()
    band = detect_subtitle_band(a.video, asr_segs, a.outdir, timings=timings,
                                probe_workers=a.probe_workers)
    timings["band_detect_s"] = round(time.perf_counter() - t0_perf, 3)
    timings.setdefault("probe", {"total_s": 0.0, "frame_count": 0, "seek_s": 0.0,
                                 "ocr_s": 0.0, "frames": []})
    timings["band"] = {"y0": band[0], "y1": band[1]} if band else None
    if band:
        crop = make_crop(band)
        print("[1/4] subtitle band detected: y %.2f-%.2f (from ASR probe)" % band, flush=True)
    else:
        crop = CROP
        print("[1/4] subtitle band: fallback fixed crop %s" % crop, flush=True)
    print("[1/4] extracting frames  interval=%.1fs" % a.interval, flush=True)
    t0_perf = time.perf_counter()
    frames = extract_frames(a.video, frame_dir, a.interval, a.limit, crop=crop)
    timings["extract_s"] = round(time.perf_counter() - t0_perf, 3)
    timings["frames_total"] = len(frames)
    print("      %d frames" % len(frames), flush=True)

    # ---- dedup: only OCR frames whose subtitle strip changed ----
    if a.no_dedup:
        todo = list(enumerate(frames))
        timings["dedup_s"] = 0.0
        timings["frames_todo"] = len(todo)
        print("[2/4] dedup skipped", flush=True)
    else:
        t0 = time.time()
        t0_perf = time.perf_counter()
        hashes = [_phash(f) for f in frames]
        timings["phash_s"] = round(time.perf_counter() - t0_perf, 3)
        mask_hashes = None
        timings["mask_hash_s"] = 0.0
        if a.mask_dedup:
            t_mask = time.perf_counter()
            mask_hashes = [_mask_hash(f) for f in frames]
            timings["mask_hash_s"] = round(time.perf_counter() - t_mask, 3)
        todo = []
        prev = None
        prev_mask = None
        mask_skips = 0
        for i, h in enumerate(hashes):
            h_diff = prev is None or _hamming(h, prev) > 6
            mask_same = (mask_hashes is not None and prev_mask is not None
                         and _hamming(mask_hashes[i], prev_mask) <= MASK_HAMMING_MAX)
            if h_diff and not mask_same:
                todo.append((i, frames[i]))
                prev = h
                if mask_hashes is not None:
                    prev_mask = mask_hashes[i]
            elif prev is not None and h_diff and mask_same:
                mask_skips += 1
        timings["dedup_s"] = round(time.perf_counter() - t0_perf, 3)
        timings["frames_todo"] = len(todo)
        timings["mask_dedup"] = bool(a.mask_dedup)
        timings["mask_dedup_extra_skips"] = mask_skips
        print("[2/4] dedup: %d -> %d frames (%.1fs)" % (
            len(frames), len(todo), time.time() - t0), flush=True)

    # ---- blank-frame prefilter: conservative visual gate before OCR ----
    prefilter_candidates = []
    prefilter_skipped = []
    prefilled_boxes = {}
    if a.prefilter != "off":
        t0_pref = time.perf_counter()
        before_n = len(todo)
        kept_todo = []
        for i, f in todo:
            is_blank, _feat = _is_blank_frame(str(f))
            if is_blank:
                prefilter_candidates.append(i)
                if a.prefilter == "on":
                    prefilter_skipped.append(i)
                    prefilled_boxes[i] = []
                    continue
            kept_todo.append((i, f))
        timings["prefilter_s"] = round(time.perf_counter() - t0_pref, 3)
        timings["prefilter_mode"] = a.prefilter
        timings["prefilter_candidates"] = len(prefilter_candidates)
        timings["prefilter_skipped"] = len(prefilter_skipped)
        timings["prefilter_candidate_indices"] = (
            prefilter_candidates if a.prefilter == "shadow" else [])
        if a.prefilter == "on":
            todo = kept_todo
            print("      prefilter: %d -> %d OCR frames (skipped %d blank)" % (
                before_n, len(todo), len(prefilter_skipped)), flush=True)
        else:
            print("      prefilter shadow: %d candidate blank frames (not skipped)" % (
                len(prefilter_candidates)), flush=True)
    else:
        timings["prefilter_s"] = 0.0
        timings["prefilter_mode"] = "off"
        timings["prefilter_candidates"] = 0
        timings["prefilter_skipped"] = 0
    timings["ocr_frames_todo"] = len(todo)

    # ---- OCR: threads, not processes ----
    # onnxruntime releases the GIL during inference, so threads actually run in
    # parallel here. A process pool was slower: on Windows each worker re-imports
    # the runtime and the fork/serialise overhead ate the gain.
    print("[3/4] OCR with %d threads" % a.workers, flush=True)
    t0 = time.time()
    t0_perf = time.perf_counter()
    _reset_ocr_stats()
    boxes_by_frame = {}
    from concurrent.futures import ThreadPoolExecutor
    _init_engine()
    if a.workers <= 1:
        for i, f in todo:
            boxes_by_frame[i] = _ocr_one(str(f))
    else:
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for (i, f), boxes in zip(todo, ex.map(_ocr_one, [str(f) for _, f in todo])):
                boxes_by_frame[i] = boxes
                if len(boxes_by_frame) % 50 == 0:
                    print("      %d/%d  %.1fs" % (len(boxes_by_frame), len(todo), time.time() - t0), flush=True)
    ocr_dt = time.time() - t0
    timings["ocr_wall_s"] = round(time.perf_counter() - t0_perf, 3)
    print("      OCR done in %.1fs (%.2fs/frame)" % (ocr_dt, ocr_dt / max(len(todo), 1)), flush=True)
    with _STATS_LOCK:
        stats = {k: (list(v) if isinstance(v, list) else v)
                 for k, v in (_OCR_STATS or {}).items()}
    frame_secs = stats.get("frame_seconds", [])
    engine_secs = stats.get("engine_seconds", [])
    timings["ocr_frames_done"] = int(stats.get("frames", 0))
    timings["ocr_full_calls"] = int(stats.get("full_calls", 0))
    timings["ocr_retry_calls"] = int(stats.get("retry_calls", 0))
    timings["ocr_engine_calls"] = int(stats.get("engine_calls", 0))
    timings["ocr_errors"] = int(stats.get("errors", 0))
    timings["ocr_frame_s_sum"] = round(sum(frame_secs), 3)
    timings["ocr_frame_s_avg"] = round(sum(frame_secs) / len(frame_secs), 3) if frame_secs else 0.0
    timings["ocr_frame_s_max"] = round(max(frame_secs), 3) if frame_secs else 0.0
    timings["ocr_engine_s_sum"] = round(sum(engine_secs), 3)
    timings["ocr_engine_s_avg"] = round(sum(engine_secs) / len(engine_secs), 3) if engine_secs else 0.0
    timings["ocr_frame_times_s"] = frame_secs
    boxes_by_frame.update(prefilled_boxes)
    if a.prefilter == "shadow":
        false_neg = [i for i in prefilter_candidates if boxes_by_frame.get(i)]
        timings["prefilter_false_negatives"] = len(false_neg)
        timings["prefilter_false_negative_indices"] = false_neg
    else:
        timings["prefilter_false_negatives"] = None

    # ---- rebuild per-frame boxes, filling deduped frames ----
    t0_perf = time.perf_counter()
    frame_boxes = []
    last = []
    for i, f in enumerate(frames):
        if i in boxes_by_frame:
            last = boxes_by_frame[i]
        frame_boxes.append(last)

    img = _read_image(frames[0]) if frames else None
    frame_h, frame_w = (img.shape[:2] if img is not None else (0, 0))
    overlays = find_static_overlays(frame_boxes, frame_w, frame_h)
    if overlays:
        print("      static overlays dropped: %d (%s)" % (
            len(overlays), " | ".join("%s x%d" % (cl["rep"], len(cl["frames"])) for cl in overlays[:6])), flush=True)

    frame_cues = []
    for i, boxes in enumerate(frame_boxes):
        text, score, kept = rebuild_frame(boxes, overlays, frame_w, frame_h)
        frame_cues.append({"frame": i, "time": round(i * a.interval, 2),
                           "text": text, "score": score, "boxes": kept})
    timings["rebuild_s"] = round(time.perf_counter() - t0_perf, 3)

    print("[4/4] merging cues", flush=True)
    t0_perf = time.perf_counter()
    cues = merge_cues(frame_cues)
    timings["merge_s"] = round(time.perf_counter() - t0_perf, 3)
    timings["cues"] = len(cues)
    timings["frames_with_text"] = sum(1 for c in frame_cues if c["text"])
    timings["elapsed_s"] = round(time.time() - t_all, 1)
    timings["total_s"] = round(time.perf_counter() - t_perf0, 3)

    os.makedirs(a.outdir, exist_ok=True)
    with open(os.path.join(a.outdir, "subtitle_ocr.json"), "w", encoding="utf-8") as fh:
        json.dump({"interval": a.interval, "crop": crop,
                   "band": {"y0": band[0], "y1": band[1]} if band else None,
                   "elapsed_s": round(time.time() - t_all, 1),
                   "static_overlays": [{"text": cl["rep"], "frames": len(cl["frames"]),
                                        "x": round(cl["cx"], 3), "y": round(cl["cy"], 3)}
                                       for cl in overlays],
                   "frames": frame_cues, "cues": cues}, fh,
                  ensure_ascii=False, indent=1)
    lines = ["# burned-in subtitle timeline (OCR)"]
    for c in cues:
        lines.append("[%s - %s] %s" % (fmt(c["start"]), fmt(c["end"]), c["text"]))
    out_txt = os.path.join(a.outdir, "subtitle_ocr.txt")
    with open(out_txt, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    timings_path = os.path.join(a.outdir, "timings.json")
    with open(timings_path, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "ocr": timings}, fh, ensure_ascii=False, indent=1)

    print("")
    print("frames with text : %d / %d" % (sum(1 for c in frame_cues if c["text"]), len(frame_cues)))
    print("merged cues      : %d" % len(cues))
    print("total            : %.1fs" % (time.time() - t_all))
    print("output           : %s" % out_txt)
    print("timings          : %s" % timings_path)


if __name__ == "__main__":
    main()
