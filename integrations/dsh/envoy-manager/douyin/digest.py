#!/usr/bin/env python
"""One command: Douyin link -> complete digest folder.

Pipeline:
    1. Playwright drives a real Edge, intercepts aweme/detail, gets play_addr
    2. curl downloads the mp4 (UA + Referer required, else 403)
    3. yueying transcribes on GPU and extracts keyframes
    4. ocr_subtitle.py reads the creator's burned-in subtitles
    5. correct_transcript.py aligns subtitles against ASR and fixes terms

Usage:
    python digest.py <url> [--out DIR] [--interval 2.0] [--workers 12]
                            [--skip-ocr] [--wait 20]

Everything lands in <out>/<aweme_id>/:
    src.mp4  meta.json  digest/{transcript-corrected.txt, subtitle_ocr.txt, ...}

Environment overrides (all optional; defaults are relative to this script / home):
    DOUYIN_TOOLS_DIR, DOUYIN_YUEYING_PYTHON, DOUYIN_YUEYING_BIN,
    DOUYIN_WHISPER_MODEL, DOUYIN_EDGE_PROFILE, DOUYIN_OCR_PY,
    DOUYIN_FIX_PY, DOUYIN_INDEX_PY, DOUYIN_OUT_ROOT
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"
VENV_BIN_DIR = "Scripts" if IS_WIN else "bin"
PYTHON_NAME = "python.exe" if IS_WIN else "python"
YUEYING_NAME = "yueying.exe" if IS_WIN else "yueying"
CURL = "curl.exe" if IS_WIN else "curl"
TOOLS = os.environ.get("DOUYIN_TOOLS_DIR") or str(HERE)
VENV_PY = os.environ.get("DOUYIN_YUEYING_PYTHON") or os.path.join(TOOLS, "uv", "tools", "yueying", VENV_BIN_DIR, PYTHON_NAME)
YUEYING = os.environ.get("DOUYIN_YUEYING_BIN") or os.path.join(TOOLS, "uv", "bin", YUEYING_NAME)
MODEL = os.environ.get("DOUYIN_WHISPER_MODEL") or os.path.join(TOOLS, "models", "faster-whisper-large-v3-turbo")
PROFILE = os.environ.get("DOUYIN_EDGE_PROFILE") or os.path.join(TOOLS, "edge-profile")
OCR_PY = os.environ.get("DOUYIN_OCR_PY") or os.path.join(TOOLS, "ocr_subtitle.py")
FIX_PY = os.environ.get("DOUYIN_FIX_PY") or os.path.join(TOOLS, "correct_transcript.py")
INDEX_PY = os.environ.get("DOUYIN_INDEX_PY") or os.path.join(TOOLS, "index_videos.py")
OUT_ROOT = os.environ.get("DOUYIN_OUT_ROOT") or str(Path.home() / "envoy-videos")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0")


def log(msg=""):
    print(msg, flush=True)


def step(n, total, title):
    log("")
    log("=" * 60)
    log("[%d/%d] %s" % (n, total, title))
    log("=" * 60)


# ---------------------------------------------------------------- 1. metadata

def resolve_url(url):
    """Follow v.douyin.com short links without a browser.

    Opening a short link lets Douyin's JS do the redirect, and the aweme/detail
    XHR fires during that hop — easy to miss from Playwright's response hook.
    Resolving to the canonical /video/<id> URL first makes the page load
    deterministic.
    """
    try:
        r = subprocess.run(
            [CURL, "-s", "-L", "-o", os.devnull, "-w", "%{url_effective}",
             "-H", "User-Agent: " + UA, "--max-time", "25", url],
            capture_output=True, text=True)
        final = (r.stdout or "").strip()
    except Exception:
        final = ""
    m = re.search(r"/video/(\d+)", final) or re.search(r"modal_id=(\d+)", final)
    return final, (m.group(1) if m else None)


# Runs inside the page: the browser supplies the cookie + a_bogus signature,
# so this passes the Argus check that blocks plain HTTP clients.
FETCH_JS = """async (awemeId) => {
    const q = new URLSearchParams({
        device_platform: 'webapp', aid: '6383', channel: 'channel_pc_web',
        aweme_id: awemeId, request_source: '600', origin_type: 'video_page'
    });
    const r = await fetch('/aweme/v1/web/aweme/detail/?' + q.toString(),
                          {credentials: 'include'});
    return await r.text();
}"""


def fetch_detail(url, wait, aweme_id=None):
    """Open the video page in a real Edge, then ask the page itself for the JSON.

    Intercepting the response event works most of the time but is racy: the
    detail XHR can fire during the page's own load and the handler may miss it
    (or hit the response after the context closed). Fetching from inside the
    page is deterministic - same cookies, same signature, no event timing.
    """
    from playwright.sync_api import sync_playwright

    if not aweme_id:
        m = re.search(r"/video/(\d+)", url) or re.search(r"modal_id=(\d+)", url)
        aweme_id = m.group(1) if m else None
    if not aweme_id:
        raise SystemExit("URL 里找不到 aweme_id，无法请求 detail 接口")

    detail = None
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            PROFILE,
            channel="msedge",
            headless=False,
            viewport={"width": 1366, "height": 900},
            ignore_default_args=["--enable-automation"],
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            log("   goto warning: %s" % e)
        time.sleep(3.5)  # let the page finish booting before borrowing its fetch
        try:
            text = page.evaluate(FETCH_JS, aweme_id)
            j = json.loads(text)
            detail = j.get("aweme_detail")
            if detail:
                log("   页面内 fetch 成功，%d 字节" % len(text))
            else:
                log("   fetch 返回了 JSON 但没有 aweme_detail（status_code=%s）"
                    % j.get("status_code"))
        except Exception as e:
            log("   页面内 fetch 失败：%s: %s" % (type(e).__name__, e))
        ctx.close()

    if not detail:
        raise SystemExit(
            "拿不到 aweme_detail。可能原因：视频已删除/私密、需要登录、或抖音改了接口。\n"
            "试试：手动在 Edge 里打开这个链接，确认能正常播放，再重跑。")
    return detail


# ---------------------------------------------------------------- 2. download

def download(detail, dst):
    urls = detail["video"]["play_addr"]["url_list"]
    last = None
    for u in urls:
        r = subprocess.run(
            [CURL, "-s", "-L", "-H", "User-Agent: " + UA,
             "-H", "Referer: https://www.douyin.com/",
             "-o", dst, "--max-time", "900", u],
            capture_output=True)
        last = r
        if os.path.exists(dst) and os.path.getsize(dst) > 1024 * 100:
            return os.path.getsize(dst)
    raise SystemExit("下载失败：所有直链都没拿到有效文件")


# ---------------------------------------------------------------- helpers

def run(cmd, title=None):
    if title:
        log("   $ " + title)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        log(r.stdout[-2000:] if r.stdout else "")
        log(r.stderr[-2000:] if r.stderr else "")
        raise SystemExit("命令失败，退出码 %d" % r.returncode)
    return r.stdout or ""


def count_hits(path, words):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except Exception:
        return {}
    return {w: text.count(w) for w in words}


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--out", default=OUT_ROOT)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--wait", type=float, default=20.0)
    ap.add_argument("--skip-ocr", action="store_true")
    ap.add_argument("--keep-video", action="store_true")
    a = ap.parse_args()

    t_all = time.time()
    step(1, 5, "解析链接 + 抓取视频元数据（会弹出 Edge 窗口）")
    final, aweme_id_hint = resolve_url(a.url)
    if aweme_id_hint:
        target = "https://www.douyin.com/video/" + aweme_id_hint
        log("   短链 -> %s" % target)
    else:
        target = a.url
        log("   未能解析短链，直接用原链接")
    detail = fetch_detail(target, a.wait, aweme_id_hint)
    aweme_id = detail["aweme_id"]
    dur = detail["video"].get("duration", 0) / 1000.0
    desc = (detail.get("desc") or "").replace("\n", " ")[:80]
    log("   aweme_id : %s" % aweme_id)
    log("   时长     : %.1f 分钟" % (dur / 60))
    log("   分辨率   : %sx%s" % (detail["video"].get("width"), detail["video"].get("height")))
    log("   标题     : %s" % desc)

    work = os.path.join(a.out, "dy-" + aweme_id)
    digest = os.path.join(work, "digest")
    os.makedirs(digest, exist_ok=True)
    mp4 = os.path.join(work, "src.mp4")

    step(2, 5, "下载视频")
    t0 = time.time()
    size = download(detail, mp4)
    log("   %.1f MB / %.1f 秒" % (size / 1048576, time.time() - t0))
    Path(os.path.join(work, "meta.json")).write_text(
        json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8")

    step(3, 5, "转写（GPU）")
    t0 = time.time()
    yue_args = [YUEYING, mp4, "--out", digest, "--lang", "zh",
                "--model", MODEL, "--ui-lang", "zh", "--json"]
    # yueying scales the keyframe interval with duration: a 23-minute video gets
    # one frame every 12s, which is too sparse to catch the 文献卡片 that essay
    # videos flash for a second or two. Force a denser grid on long videos.
    if dur > 600:
        yue_args += ["--interval", "6"]
        log("   长视频：关键帧间隔强制 6 秒（默认会拉到 12 秒，文献卡片会漏）")
    run(yue_args, "yueying <mp4> --lang zh")
    log("   %.0f 秒" % (time.time() - t0))

    if a.skip_ocr:
        log("")
        log("--skip-ocr：跳过字幕校正")
    else:
        step(4, 5, "提取烧录字幕（OCR）")
        t0 = time.time()
        run([VENV_PY, OCR_PY, mp4, digest, "--interval", str(a.interval),
             "--workers", str(a.workers)],
            "ocr_subtitle.py --interval %.1f --workers %d" % (a.interval, a.workers))
        log("   %.0f 秒" % (time.time() - t0))

        sub_txt = os.path.join(digest, "subtitle_ocr.txt")
        ok = False
        if os.path.exists(sub_txt):
            n = sum(1 for _ in open(sub_txt, encoding="utf-8"))
            ok = n > 10
            if not ok:
                log("   [!] 只读到 %d 行字幕，可能这条视频没有烧录字幕，或字幕不在底部" % n)
        if ok:
            step(5, 5, "用字幕校正转写")
            run([VENV_PY, FIX_PY, digest], "correct_transcript.py")

    # ---- summary ----
    log("")
    log("=" * 60)
    log("完成，总耗时 %.0f 秒" % (time.time() - t_all))
    log("=" * 60)
    log("目录: %s" % work)
    for f in sorted(os.listdir(digest)):
        p = os.path.join(digest, f)
        if os.path.isfile(p):
            log("   %-28s %8.1f KB" % (f, os.path.getsize(p) / 1024))
        else:
            log("   %-28s %8d 个文件" % (f + "/", len(os.listdir(p))))

    final = os.path.join(digest, "transcript-corrected.txt")
    if not os.path.exists(final):
        final = os.path.join(digest, "transcript.txt")
    terms = [t.strip() for t in os.environ.get("DOUYIN_TERM_CHECK", "").split(",") if t.strip()]
    if terms and os.path.exists(final):
        hits = count_hits(final, terms)
        log("")
        log("术语抽检: " + "  ".join("%s=%d" % (k, v) for k, v in hits.items() if v))
    log("")
    log("主要文件（存在才列出）：")
    for name in ("transcript-corrected.txt", "transcript-subtitle.txt",
                 "transcript.txt", "subtitle_ocr.txt", "05-diff.md", "report.md"):
        p = os.path.join(digest, name)
        if os.path.exists(p):
            log("   " + p)

    # keep the folder index in sync so a later session can find this video
    try:
        subprocess.run([VENV_PY, INDEX_PY, "--root", a.out],
                       capture_output=True, timeout=120)
        log("")
        log("索引已更新： " + os.path.join(a.out, "INDEX.md"))
    except Exception as e:
        log("索引更新失败（不影响本次结果）：%s" % e)


if __name__ == "__main__":
    main()
