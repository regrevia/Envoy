"""Extract burned-in subtitles from a video via OCR.

Douyin creators usually burn their own subtitles into the frame. Those are
author-written text, so they outrank any ASR result. This script pulls frames
at a fixed interval, crops the bottom strip where the subtitle sits, OCRs it,
and merges identical consecutive lines into a cue timeline.

Two speed tricks, because plain sequential OCR is ~1.8s/frame:
  * perceptual-hash dedup: consecutive frames showing the same subtitle are
    OCR'd once (halves the work on typical talking-head video)
  * process pool: the remaining frames are OCR'd N workers at a time

Usage:
    python ocr_subtitle.py <video> <outdir> [--interval 2.0] [--workers 8]
                           [--limit N] [--no-dedup]

Outputs (in <outdir>):
    subtitle_ocr.txt   cue timeline: [mm:ss - mm:ss] text
    subtitle_ocr.json  raw per-frame cues + confidence
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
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

# crop the bottom 20% of the frame; burned-in subs sit around y 78%-98%
CROP = "crop=iw:ih*0.20:0:ih*0.78"

_ENGINE = None


def _init_engine():
    global _ENGINE
    # onnxruntime defaults to one thread per core; with a process pool that
    # oversubscribes the CPU and everything gets slower. Pin it low.
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("ORT_NUM_THREADS", "2")
    from rapidocr_onnxruntime import RapidOCR
    _ENGINE = RapidOCR()


def _ocr_one(path):
    """Runs inside a worker process. Returns (text, score)."""
    global _ENGINE
    if _ENGINE is None:
        _init_engine()
    try:
        res, _ = _ENGINE(path)
    except Exception:
        return "", 0.0
    if not res:
        return "", 0.0
    items = sorted(res, key=lambda r: (round(r[0][0][1] / 20), r[0][0][0]))
    text = "".join(it[1] for it in items).strip()
    score = sum(it[2] for it in res) / len(res)
    return text, round(float(score), 3)


def _phash(path, size=16):
    """Cheap average hash; returns a bytes of 0/1."""
    import cv2
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    img = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
    mean = img.mean()
    return bytes((img > mean).astype("uint8").flatten())


def _hamming(a, b):
    if a is None or b is None:
        return 999
    return sum(x != y for x, y in zip(a, b))


def extract_frames(video, frame_dir, interval, limit=None):
    os.makedirs(frame_dir, exist_ok=True)
    for old in Path(frame_dir).glob("*.jpg"):
        old.unlink()
    fps = 1.0 / interval
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-i", video,
           "-vf", "fps=%s,%s" % (fps, CROP),
           "-q:v", "2"]
    if limit:
        cmd += ["-frames:v", str(limit)]
    cmd.append(os.path.join(frame_dir, "%06d.jpg"))
    subprocess.run(cmd, check=True)
    frames = sorted(Path(frame_dir).glob("*.jpg"))
    return frames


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
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--no-dedup", action="store_true")
    a = ap.parse_args()

    t_all = time.time()
    frame_dir = os.path.join(a.outdir, "subs_frames")
    print("[1/4] extracting frames  interval=%.1fs" % a.interval, flush=True)
    frames = extract_frames(a.video, frame_dir, a.interval, a.limit)
    print("      %d frames" % len(frames), flush=True)

    # ---- dedup: only OCR frames whose subtitle strip changed ----
    if a.no_dedup:
        todo = list(enumerate(frames))
        print("[2/4] dedup skipped", flush=True)
    else:
        t0 = time.time()
        hashes = [_phash(f) for f in frames]
        todo = []
        prev = None
        for i, h in enumerate(hashes):
            if prev is None or _hamming(h, prev) > 6:
                todo.append((i, frames[i]))
                prev = h
        print("[2/4] dedup: %d -> %d frames (%.1fs)" % (
            len(frames), len(todo), time.time() - t0), flush=True)

    # ---- OCR: threads, not processes ----
    # onnxruntime releases the GIL during inference, so threads actually run in
    # parallel here. A process pool was slower: on Windows each worker re-imports
    # the runtime and the fork/serialise overhead ate the gain.
    print("[3/4] OCR with %d threads" % a.workers, flush=True)
    t0 = time.time()
    texts = {}
    from concurrent.futures import ThreadPoolExecutor
    _init_engine()
    if a.workers <= 1:
        for i, f in todo:
            texts[i] = _ocr_one(str(f))
    else:
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for (i, f), r in zip(todo, ex.map(_ocr_one, [str(f) for _, f in todo])):
                texts[i] = r
                if len(texts) % 50 == 0:
                    print("      %d/%d  %.1fs" % (len(texts), len(todo), time.time() - t0), flush=True)
    print("      OCR done in %.1fs (%.2fs/frame)" % (time.time() - t0, (time.time() - t0) / max(len(todo), 1)), flush=True)

    # ---- rebuild per-frame cue list, filling deduped frames ----
    frame_cues = []
    last_text, last_score = "", 0.0
    for i, f in enumerate(frames):
        if i in texts:
            last_text, last_score = texts[i]
        frame_cues.append({"frame": i, "time": round(i * a.interval, 2),
                           "text": last_text, "score": last_score})

    print("[4/4] merging cues", flush=True)
    cues = merge_cues(frame_cues)

    os.makedirs(a.outdir, exist_ok=True)
    with open(os.path.join(a.outdir, "subtitle_ocr.json"), "w", encoding="utf-8") as fh:
        json.dump({"interval": a.interval, "frames": frame_cues, "cues": cues}, fh,
                  ensure_ascii=False, indent=1)
    lines = ["# burned-in subtitle timeline (OCR)"]
    for c in cues:
        lines.append("[%s - %s] %s" % (fmt(c["start"]), fmt(c["end"]), c["text"]))
    out_txt = os.path.join(a.outdir, "subtitle_ocr.txt")
    with open(out_txt, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    print("")
    print("frames with text : %d / %d" % (sum(1 for c in frame_cues if c["text"]), len(frame_cues)))
    print("merged cues      : %d" % len(cues))
    print("total            : %.1fs" % (time.time() - t_all))
    print("output           : %s" % out_txt)


if __name__ == "__main__":
    main()
