#!/usr/bin/env python
"""One command: Douyin link -> complete digest folder.

Pipeline:
    1. Playwright drives a real Edge, intercepts aweme/detail, gets play_addr
    2. curl downloads the mp4 (UA + Referer required, else 403)
    3. yueying transcribes on GPU and extracts keyframes
    4. ocr_subtitle.py reads the creator's burned-in subtitles
    5. correct_transcript.py aligns subtitles against ASR and fixes terms

Usage:
    python digest.py <url> [--out DIR] [--interval 1.0] [--workers 12]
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
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs

from browser_ctx import launch_persistent, profile_path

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
PROFILE = profile_path() or os.path.join(TOOLS, "edge-profile")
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

def parse_douyin_url(url):
    """Return (kind, aweme_id) for canonical or shared Douyin URLs."""
    parsed = urlsplit(url or "")
    if parsed.hostname not in ("www.douyin.com", "douyin.com", "m.douyin.com"):
        return None, None
    match = re.fullmatch(r"/(note|video)/([0-9]+)/?", parsed.path)
    if match:
        return match.groups()
    ids = parse_qs(parsed.query).get("modal_id", [])
    if len(ids) == 1 and re.fullmatch("[0-9]+", ids[0]):
        return "video", ids[0]
    return None, None


def resolve_url(url):
    """Follow v.douyin.com short links without a browser.

    Opening a short link lets Douyin's JS do the redirect, and the aweme/detail
    XHR fires during that hop — easy to miss from Playwright's response hook.
    Resolving to the canonical URL first makes the page load deterministic.
    Image posts live at /note/<id>; video posts at /video/<id>.
    """
    try:
        r = subprocess.run(
            [CURL, "-s", "-L", "-o", os.devnull, "-w", "%{url_effective}",
             "-H", "User-Agent: " + UA, "--max-time", "25", url],
            capture_output=True, text=True)
        final = (r.stdout or "").strip()
    except Exception:
        final = ""
    kind, aweme_id = parse_douyin_url(final)
    original_kind, original_id = parse_douyin_url(url)
    if original_id and aweme_id and original_id != aweme_id:
        raise SystemExit("跳转后作品 ID 不符，已停止读取")
    if not kind:
        kind, aweme_id = original_kind, original_id
    return final, aweme_id, kind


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
        ctx = launch_persistent(
            p,
            PROFILE,
            headless=True,
            viewport={"width": 1366, "height": 900},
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


# ------------------------------------------------------- image posts (/note/)

NOTE_IMAGE_MARKERS = ("tplv-dy-aweme-images", "biz_tag=aweme_images")
NOTE_WATERMARK_MARKERS = ("tplv-dy-water-v2",)


class _NotePageParser(HTMLParser):
    """Extract cover images and the swiper slide count from a note page."""

    _void_tags = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.images = []
        self.slide_count = 0
        self.description = ""
        self.title_parts = []
        self._in_title = False
        self._stack = []
        self._slide_identities = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        t = tag.lower()
        if t == "title":
            self._in_title = True
        elif t == "meta":
            name = (a.get("name") or "").lower()
            prop = (a.get("property") or "").lower()
            if (name == "description" or prop in ("og:description", "og:title")) and not self.description:
                self.description = (a.get("content") or "").strip()
        low_cls = (a.get("class") or "").lower()
        if t not in self._void_tags:
            is_slide = (
                not self._in_title
                and ("dyswiperslide" in low_cls or "swiper-slide" in low_cls)
            )
            slide = None
            if is_slide:
                key = (a.get("data-swiper-slide-index") or a.get("data-index") or "").strip()
                slide = [key, ""]
            self._stack.append(slide)
        if t != "img":
            return
        src = (a.get("src") or a.get("data-src") or "").strip()
        if not src:
            srcset = (a.get("srcset") or "").strip()
            if srcset:
                src = srcset.split(",")[0].strip().split(" ")[0]
        if not src:
            return
        url = urljoin("https://www.douyin.com/", src)
        if any(m in url for m in NOTE_WATERMARK_MARKERS):
            return
        if not any(m in url for m in NOTE_IMAGE_MARKERS):
            return
        current = next((rec for rec in reversed(self._stack) if rec is not None), None)
        parsed = urlsplit(url)
        if current is None or parsed.scheme != "https" or not (parsed.hostname or "").endswith(".douyinpic.com"):
            return
        if not current[1]:
            current[1] = url
        if url not in self.images:
            self.images.append(url)

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self._in_title = False
        if t in self._void_tags or not self._stack:
            return
        slide = self._stack.pop()
        if slide is not None:
            key = slide[0] or slide[1] or f"__empty_slide_{len(self._slide_identities)}"
            if key not in self._slide_identities:
                self._slide_identities.append(key)
            self.slide_count = len(self._slide_identities)

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)


def parse_note_page(html):
    """Parse page HTML into {title, desc, author, images, total_count}."""
    parser = _NotePageParser()
    parser.feed(html or "")
    parser.close()
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()
    title = re.sub(r"\s*-\s*抖音\s*$", "", title).strip()
    caption = parser.description
    author = ""
    m = re.search(r"^(.*?)\s+-\s+([^<>]{1,40}?)于\d{8}发布在抖音", parser.description)
    if m:
        caption = m.group(1).strip()
        author = m.group(2).strip()
    if not title:
        title = caption or "抖音图文"
    return {
        "title": title,
        "desc": caption or title,
        "author": author,
        "images": parser.images,
        "total_count": parser.slide_count or None,
    }


def capture_note_page(url, wait=20.0):
    """Open a /note/ page in the real browser and return parsed gallery info."""
    from playwright.sync_api import sync_playwright

    html = ""
    final_url = ""
    info = None
    with sync_playwright() as p:
        ctx = launch_persistent(
            p,
            PROFILE,
            headless=True,
            viewport={"width": 1366, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception:
            ctx.close()
            raise SystemExit("图文页面未能打开，已停止读取")
        deadline = time.time() + max(4.0, min(float(wait or 0), 40.0))
        while True:
            time.sleep(1.0)
            try:
                html = page.content()
                info = parse_note_page(html)
            except Exception as e:
                log("   note page read warning: %s" % e)
                info = None
            if info and info["images"] and (not info["total_count"]
                                            or len(info["images"]) >= info["total_count"]):
                break
            if time.time() >= deadline:
                break
        try:
            final_url = page.url
        except Exception:
            pass
        ctx.close()
    if not info:
        info = {"title": "", "desc": "", "author": "", "images": [], "total_count": None}
    info["final_url"] = final_url
    return info, html


def download_note_images(urls, dst_dir):
    """Download gallery images in album order; return relative file paths."""
    os.makedirs(dst_dir, exist_ok=True)
    files = []
    for i, u in enumerate(urls, 1):
        lower = u.lower()
        ext = next((e for e in (".webp", ".jpg", ".jpeg", ".png") if e in lower), ".img")
        name = "%02d%s" % (i, ext)
        dst = os.path.join(dst_dir, name)
        transfer = subprocess.run(
            [CURL, "-f", "-s", "--globoff", "-H", "User-Agent: " + UA,
             "-H", "Referer: https://www.douyin.com/",
             "-o", dst, "--max-time", "180", u],
            capture_output=True)
        ok = False
        try:
            with open(dst, "rb") as f:
                head = f.read(16)
            ok = transfer.returncode == 0 and os.path.getsize(dst) > 1024 and (
                head.startswith(b"\xff\xd8") or head.startswith(b"\x89PNG")
                or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"))
        except Exception:
            ok = False
        if ok:
            files.append("images/" + name)
        else:
            try:
                os.remove(dst)
            except Exception:
                pass
            log("   [!] 第 %d 张图片下载失败" % i)
    return files


def run_note_flow(a, note_url, aweme_id, t_all=None):
    """Image-post pipeline: page HTML -> clean gallery URLs -> download."""
    t_all = t_all or time.time()
    step(1, 3, "读取图文帖页面（后台只读）")
    log("   图文URL  : %s" % note_url)
    info, html = capture_note_page(note_url, a.wait)
    if parse_douyin_url(info.get("final_url")) != ("note", aweme_id):
        raise SystemExit("图文页面与目标不符，可能需要登录或验证，已停止读取")
    images = info["images"]
    total = info["total_count"] or len(images)
    log("   标题     : %s" % (info["title"] or ""))
    log("   作者     : %s" % (info["author"] or "（未识别）"))
    log("   无水印图 : %d 张（slide 计数 %s）" % (len(images), info["total_count"]))
    if not images:
        raise SystemExit(
            "图文帖页面里没有找到无水印图片（tplv-dy-aweme-images）。\n"
            "可能原因：页面没加载完、需要登录/验证、或作品已删除。")

    work = os.path.join(a.out, "dy-" + aweme_id)
    os.makedirs(work, exist_ok=False)
    if html:
        Path(os.path.join(work, "page.html")).write_text(html, encoding="utf-8")
    step(2, 3, "下载无水印原图")
    t0 = time.time()
    files = download_note_images(images, os.path.join(work, "images"))
    log("   已下载 %d / %d 张，%.1f 秒" % (len(files), len(images), time.time() - t0))
    if not files:
        raise SystemExit("找到 %d 张图片链接，但全部下载失败" % len(images))

    detail = {
        "aweme_id": aweme_id,
        "image_post": True,
        "aweme_type": "image_note",
        "desc": info["desc"] or info["title"],
        "author": {"nickname": info["author"] or ""},
        "video": {"duration": 0},
        "note": {
            "type": "image_note",
            "title": info["title"],
            "album_total": total,
            "image_count": len(files),
            "image_urls": images,
            "files": files,
            "source_url": info.get("final_url") or note_url,
        },
    }
    Path(os.path.join(work, "meta.json")).write_text(
        json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8")

    step(3, 3, "完成")
    log("目录: %s" % work)
    log("图片: 计数 %d，已下载无水印原图 %d 张" % (total, len(files)))
    for f in files:
        log("   " + f)
    log("完成，总耗时 %.0f 秒" % (time.time() - t_all))
    return work, detail


# ---------------------------------------------------------------- 2. download

def download(detail, dst):
    urls = detail["video"]["play_addr"]["url_list"]
    for u in urls:
        subprocess.run(
            [CURL, "-s", "-L", "-H", "User-Agent: " + UA,
             "-H", "Referer: https://www.douyin.com/",
             "-o", dst, "--max-time", "900", u],
            capture_output=True)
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


def write_digest_timings(digest, data):
    """Merge digest-stage timings into digest/timings.json (keeps OCR timings)."""
    path = os.path.join(digest, "timings.json")
    existing = {}
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                existing = json.load(fh)
            if not isinstance(existing, dict):
                existing = {}
    except Exception:
        existing = {}
    existing["version"] = 1
    existing["digest"] = data
    existing["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, ensure_ascii=False, indent=1)
    return path


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--out", default=OUT_ROOT)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--wait", type=float, default=20.0)
    ap.add_argument("--skip-ocr", action="store_true")
    ap.add_argument("--keep-video", action="store_true")
    a = ap.parse_args()

    t_all = time.time()
    t_perf0 = time.perf_counter()
    timings = {}
    t0_perf = time.perf_counter()
    final, aweme_id_hint, link_kind = resolve_url(a.url)
    timings["resolve_s"] = round(time.perf_counter() - t0_perf, 3)
    if link_kind == "note" and aweme_id_hint:
        target = "https://www.douyin.com/note/" + aweme_id_hint
        log("   短链 -> %s（图文帖）" % target)
        run_note_flow(a, target, aweme_id_hint, t_all)
        return
    step(1, 5, "解析链接 + 抓取视频元数据（后台只读）")
    if aweme_id_hint:
        target = "https://www.douyin.com/video/" + aweme_id_hint
        log("   短链 -> %s" % target)
    else:
        target = a.url
        log("   未能解析短链，直接用原链接")
    t0_perf = time.perf_counter()
    detail = fetch_detail(target, a.wait, aweme_id_hint)
    timings["fetch_detail_s"] = round(time.perf_counter() - t0_perf, 3)
    if aweme_id_hint and str(detail.get("aweme_id")) != aweme_id_hint:
        raise SystemExit("返回的作品 ID 不符，已停止读取")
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
    timings["download_s"] = round(time.time() - t0, 3)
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
    timings["yueying_s"] = round(time.time() - t0, 3)
    log("   %.0f 秒" % (time.time() - t0))
    try:
        frames_dir = os.path.join(digest, "frames")
        timings["yueying_keyframes"] = (
            sum(1 for x in os.listdir(frames_dir)
                if os.path.isfile(os.path.join(frames_dir, x)))
            if os.path.isdir(frames_dir) else 0)
    except OSError:
        timings["yueying_keyframes"] = 0

    timings["ocr_subtitle_s"] = 0.0
    timings["correct_transcript_s"] = 0.0
    if a.skip_ocr:
        log("")
        log("--skip-ocr：跳过字幕校正")
    else:
        step(4, 5, "提取烧录字幕（OCR）")
        t0 = time.time()
        run([VENV_PY, OCR_PY, mp4, digest, "--interval", str(a.interval),
             "--workers", str(a.workers)],
            "ocr_subtitle.py --interval %.1f --workers %d" % (a.interval, a.workers))
        timings["ocr_subtitle_s"] = round(time.time() - t0, 3)
        log("   %.0f 秒" % (time.time() - t0))

        sub_txt = os.path.join(digest, "subtitle_ocr.txt")
        if os.path.exists(sub_txt):
            n = sum(1 for _ in open(sub_txt, encoding="utf-8"))
            if n <= 10:
                log("   [!] 只读到 %d 行字幕，可能这条视频没有烧录字幕；交给质量闸门判定" % n)
            step(5, 5, "用字幕校正转写")
            t0 = time.time()
            run([VENV_PY, FIX_PY, digest], "correct_transcript.py")
            timings["correct_transcript_s"] = round(time.time() - t0, 3)
        else:
            log("   [!] 没生成 subtitle_ocr.txt，跳过校正，直接使用 ASR")

    timings["total_s"] = round(time.perf_counter() - t_perf0, 3)
    write_digest_timings(digest, timings)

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
