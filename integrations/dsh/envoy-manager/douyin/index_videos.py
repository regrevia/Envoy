"""Scan the videos folder and build INDEX.md - the entry point for a new session.

A discussion session has no memory of the collecting session. This index is how
it finds out what has already been digested: one line per video plus a short
auto-summary taken from the creator's own subtitles.

Usage:
    python index_videos.py [--root DIR]
"""
import argparse
import json
import os
import re
import time
from pathlib import Path


def load_json(p):
    """Tolerant read: PowerShell's Set-Content adds a UTF-8 BOM, which
    json.loads rejects outright."""
    try:
        raw = Path(p).read_bytes()
    except Exception:
        return {}
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return json.loads(raw.decode(enc))
        except Exception:
            continue
    return {}


def size_kb(p):
    try:
        return os.path.getsize(p) / 1024
    except Exception:
        return 0


def ocr_gate_ok(digest):
    gate = load_json(digest / "ocr-gate.json")
    return bool(gate and gate.get("ok") is True)


def pick_text(digest):
    """Prefer the subtitle text only when the OCR gate passed; a missing gate
    record (old archive / --skip-ocr) counts as unverified -> corrected ASR."""
    names = ("transcript-subtitle.txt", "transcript-corrected.txt", "transcript.txt")
    if not ocr_gate_ok(digest):
        names = ("transcript-corrected.txt", "transcript.txt")
    for name in names:
        p = digest / name
        if p.exists() and p.stat().st_size > 40:
            return p, name
    return None, None


def clean_cue(line):
    return re.sub(r"^\[[^\]]*\]\s*", "", line).strip()


def summarize(path, n=3, limit=60):
    """First few cues, joined and clipped. Long summaries defeat the purpose of
    an index - one line per video is what makes it scannable."""
    try:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.startswith("#")]
    except Exception:
        return ""
    parts = [clean_cue(line).rstrip("，。、；：,.;:") for line in lines[:n]]
    parts = [p for p in parts if p]
    text = "，".join(parts)
    return (text[:limit] + "…") if len(text) > limit else text


def text_status(digest):
    """What text is actually usable here? 'no transcript' and 'no speech at all'
    are different things and the index must not blur them."""
    sub = digest / "transcript-subtitle.txt"
    cor = digest / "transcript-corrected.txt"
    asr = digest / "transcript.txt"
    ocr = digest / "subtitle_ocr.txt"

    def size(p):
        try:
            return p.stat().st_size
        except Exception:
            return 0

    n_cues = 0
    if ocr.exists():
        n_cues = sum(1 for line in ocr.read_text(encoding="utf-8").splitlines()
                     if line.strip() and not line.startswith("#"))

    if ocr_gate_ok(digest) and size(sub) > 300:
        return "字幕 %d 条" % n_cues, "subtitle"
    if size(cor) > 300:
        return "仅 ASR（+校正）", "corrected"
    if size(asr) > 100:
        return "仅 ASR（短）", "asr"
    if n_cues > 0:
        return "⚠ 无口播，仅画面文字 %d 条" % n_cues, None
    return "⚠ 无可用文本", None


def fmt_dur(sec):
    m, s = divmod(int(sec), 60)
    return "%d分%02d秒" % (m, s) if m else "%d秒" % s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.environ.get("DOUYIN_VIDEOS_ROOT") or str(Path.home() / "envoy-videos"))
    a = ap.parse_args()

    root = Path(a.root)
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    for d in sorted(root.glob("dy-*")):
        digest = d / "digest"
        if not digest.exists():
            continue
        meta = load_json(d / "meta.json")
        video = meta.get("video", {}) or {}
        dur = (video.get("duration") or 0) / 1000.0
        desc = (meta.get("desc") or "").replace("\n", " ").strip()
        author = (meta.get("author") or {}).get("nickname") or ""
        ts = time.strftime("%Y-%m-%d", time.localtime(d.stat().st_mtime))
        txt, txt_name = pick_text(digest)
        status, _kind = text_status(digest)
        sub_ocr = digest / "subtitle_ocr.txt"
        n_cues = 0
        if sub_ocr.exists():
            n_cues = sum(1 for line in sub_ocr.read_text(encoding="utf-8").splitlines()
                         if line.strip() and not line.startswith("#"))
        frames = digest / "frames"
        n_frames = len(list(frames.glob("*.jpg"))) if frames.exists() else 0
        rows.append({
            "id": d.name,
            "dir": d,
            "digest": digest,
            "desc": desc or "(无标题)",
            "author": author,
            "dur": dur,
            "date": ts,
            "summary": summarize(txt) if txt else "",
            "status": status,
            "text_file": txt_name,
            "cues": n_cues,
            "frames": n_frames,
            "res": "%sx%s" % (video.get("width"), video.get("height")),
        })

    rows.sort(key=lambda r: r["date"], reverse=True)

    lines = ["# 视频档案索引", "",
             "> 由 `index_videos.py` 自动生成，共 %d 条。" % len(rows),
             "> 讨论某条视频前，先看 `digest/ocr-gate.json`：通过闸门时 `transcript-subtitle.txt` 是作者字幕原文；",
             "> 否则读 `transcript-corrected.txt`（ASR + 字幕校正）。", ""]

    if not rows:
        lines.append("（还没有处理过任何视频）")
    else:
        lines += ["| # | 日期 | 时长 | 摘要 | 文本 | 目录 |", "|---|---|---|---|---|---|"]
        for i, r in enumerate(rows, 1):
            desc = r["desc"].replace("|", "/")[:36]
            summ = r["summary"].replace("|", "/")
            body = (desc + " — " + summ).rstrip(" —") if summ else desc
            lines.append("| %d | %s | %s | %s | %s | `%s` |" % (
                i, r["date"], fmt_dur(r["dur"]), body[:70], r["status"], r["id"]))
        lines.append("")
        lines.append("## 详情")
        lines.append("")
        for r in rows:
            lines.append("### %s" % r["desc"])
            lines.append("- 目录：`%s`" % r["dir"])
            lines.append("- 作者：%s　时长：%s　分辨率：%s　处理于 %s" % (
                r["author"] or "?", fmt_dur(r["dur"]), r["res"], r["date"]))
            lines.append("- 可用文本：%s　关键帧：%d 张" % (r["status"], r["frames"]))
            lines.append("- 打开：`%s`" % r["digest"])
            if r["summary"]:
                lines.append("- 开头：%s" % r["summary"])
            lines.append("")

    out = root / "INDEX.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("已生成 %s（%d 条视频）" % (out, len(rows)))
    for r in rows:
        print("   %s  %-10s  %s" % (r["id"], fmt_dur(r["dur"]), r["desc"][:30]))


if __name__ == "__main__":
    main()
