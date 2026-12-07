from __future__ import annotations

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen


def _write(payload: dict):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _public_url(value: str, *, origin_only: bool = False) -> str:
    """Return a display URL without credentials, signatures, or fragments."""
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        try:
            port = parsed.port
        except ValueError:
            port = None
        if port is not None:
            host = f"{host}:{port}"
        path = "" if origin_only else parsed.path
        return urlunsplit((parsed.scheme, host, path, "", ""))
    except (TypeError, ValueError):
        return ""


_AUTH_GUIDANCE = (
    "请仅在浏览器地址栏所示站点的官方登录页输入登录信息，不要向聊天或接口发送密码、"
    "Cookie、验证码；完成登录或账号选择后重试。"
)
_AUTH_MARKERS = (
    "captcha",
    "challenge",
    "choose an account",
    "select an account",
    "account chooser",
    "sign in",
    "log in",
    "login",
    "verify you are human",
    "验证码",
    "安全验证",
    "登录",
    "选择账号",
    "选择帐户",
    "切换账号",
    "切换帐户",
)


def _auth_gate_payload(page) -> dict | None:
    """Inspect private page text locally, but never return it on auth pages."""
    try:
        current_url = str(page.url or "")
    except Exception:
        current_url = ""
    try:
        title = str(page.title() or "")
        body_text = page.locator("body").inner_text(timeout=5000)[:12000]
    except Exception:
        return {
            "status": "auth_required",
            "auth_required": True,
            "requires_user_action": True,
            "url": _public_url(current_url, origin_only=True),
            "message": _AUTH_GUIDANCE,
        }
    page_text = f"{title}\n{body_text}".lower()
    url_markers = ("/login", "/signin", "/sign-in", "/accounts.", "accountchooser")
    if not any(marker in page_text for marker in _AUTH_MARKERS) and not any(
        marker in current_url.lower() for marker in url_markers
    ):
        return None
    return {
        "status": "auth_required",
        "auth_required": True,
        "requires_user_action": True,
        "url": _public_url(current_url, origin_only=True),
        "message": _AUTH_GUIDANCE,
    }


def _download_error(exc: Exception) -> str:
    if isinstance(exc, subprocess.TimeoutExpired):
        return "media_download_timeout"
    if isinstance(exc, subprocess.CalledProcessError):
        return "media_process_failed"
    if isinstance(exc, (ImportError, FileNotFoundError)):
        return "media_download_unavailable"
    if isinstance(exc, TimeoutError) or exc.__class__.__name__ in {
        "ConnectTimeout", "ReadTimeout", "Timeout",
    }:
        return "media_download_timeout"
    if isinstance(exc, OSError) and exc.__class__.__module__ == "builtins":
        return "media_download_io_error"
    if exc.__class__.__module__.startswith(("requests.", "urllib.")):
        return "media_download_network_error"
    return "media_download_failed"


def _cookie_header_for_url(cookies: list[dict], target: str) -> str:
    """Select only cookies valid for this exact upstream request."""

    parts = urlsplit(target)
    host = (parts.hostname or "").lower()
    path = parts.path or "/"
    if not host:
        return ""
    selected = []
    for cookie in cookies:
        domain = str(cookie.get("domain") or "").lstrip(".").lower()
        name = str(cookie.get("name") or "")
        value = str(cookie.get("value") or "")
        if not domain or not name or not value:
            continue
        if not (host == domain or host.endswith("." + domain)):
            continue
        cookie_path = str(cookie.get("path") or "/")
        if not cookie_path.startswith("/"):
            cookie_path = "/" + cookie_path
        if not (
            path == cookie_path
            or (
                path.startswith(cookie_path)
                and (cookie_path.endswith("/") or path[len(cookie_path):].startswith("/"))
            )
        ):
            continue
        if cookie.get("secure") and parts.scheme != "https":
            continue
        try:
            expires = float(cookie.get("expires") or 0)
        except (TypeError, ValueError):
            expires = 0
        if 0 < expires <= time.time():
            continue
        selected.append(f"{name}={value}")
    return "; ".join(selected)


class _LoopbackMediaServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self, media_url: str, headers: dict[str, str], cookies: list[dict]):
        self.media_url = media_url
        self.upstream_headers = headers
        self.cookies = cookies
        self.access_path = "/" + secrets.token_urlsafe(32)
        self.resources: dict[str, str] = {}
        self.resources_lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _LoopbackMediaHandler)

    @property
    def local_origin(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    @property
    def entry_url(self) -> str:
        return f"{self.local_origin}{self.access_path}/"

    def target_for(self, request_path: str) -> str:
        if request_path in {self.access_path, self.access_path + "/"}:
            return self.media_url
        with self.resources_lock:
            return self.resources.get(request_path, "")

    def register(self, target: str) -> str:
        with self.resources_lock:
            resource_id = str(len(self.resources) + 1)
            path = f"{self.access_path}/resource/{resource_id}"
            self.resources[path] = target
        return f"{self.local_origin}{path}"


class _LoopbackMediaHandler(BaseHTTPRequestHandler):
    server: _LoopbackMediaServer

    def log_message(self, _format, *args):
        return

    def do_HEAD(self):
        self._serve_media(send_body=False)

    def do_GET(self):
        self._serve_media(send_body=True)

    def _serve_media(self, send_body: bool):
        target = self.server.target_for(self.path)
        if not target.startswith(("http://", "https://")):
            self._empty_response(404)
            return
        headers = dict(self.server.upstream_headers)
        cookie = _cookie_header_for_url(self.server.cookies, target)
        if cookie:
            headers["Cookie"] = cookie
        if self.headers.get("Range"):
            headers["Range"] = self.headers["Range"]
        response = None
        headers_sent = False
        try:
            response = urlopen(Request(target, headers=headers), timeout=300)
            playlist = _is_playlist(target, response.headers.get("Content-Type", ""))
            body = response.read() if playlist else None
            if playlist:
                text = body.decode("utf-8-sig")
                body = _rewrite_playlist(text, response.geturl(), self.server).encode("utf-8")
            self.send_response(response.status)
            for name in ("Content-Type", "Accept-Ranges", "Content-Range"):
                value = response.headers.get(name)
                if value:
                    self.send_header(name, value)
            content_length = str(len(body)) if body is not None else response.headers.get("Content-Length")
            if content_length is not None:
                self.send_header("Content-Length", str(content_length))
            self.send_header("Connection", "close")
            self.end_headers()
            headers_sent = True
            if send_body:
                if body is not None:
                    self.wfile.write(body)
                else:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            if not headers_sent:
                self._empty_response(502)
        finally:
            self.close_connection = True
            if response is not None:
                response.close()

    def _empty_response(self, status: int):
        try:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True


def _is_playlist(url: str, content_type: str) -> bool:
    return "mpegurl" in content_type.lower() or urlsplit(url).path.lower().endswith(".m3u8")


def _rewrite_playlist(text: str, base_url: str, server: _LoopbackMediaServer) -> str:
    def absolute_target(reference: str) -> str:
        target = urljoin(base_url, reference.strip())
        if not target.startswith(("http://", "https://")):
            return reference
        return server.register(target)

    text = re.sub(
        r'URI=(["\'])(.*?)\1',
        lambda match: f'URI={match.group(1)}{absolute_target(match.group(2))}{match.group(1)}',
        text,
    )
    lines = []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            ending = line[len(line.rstrip("\r\n")):]
            lines.append(absolute_target(stripped) + ending)
        else:
            lines.append(line)
    return "".join(lines)


@contextmanager
def _loopback_media_proxy(media_url: str, headers: dict[str, str], cookies: list[dict]):
    server = _LoopbackMediaServer(media_url, headers, cookies)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.entry_url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _download_hls(
    ffmpeg: str,
    media_url: str,
    output_path: str,
    headers: dict[str, str],
    cookies: list[dict],
):
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with _loopback_media_proxy(media_url, headers, cookies) as local_url:
        subprocess.run(
            [ffmpeg, "-y", "-i", local_url, "-c", "copy", output_path],
            check=True,
            capture_output=True,
            text=True,
            timeout=600,
        )


def _executable_path() -> str | None:
    configured = os.getenv("ENVOY_BROWSER_EXECUTABLE", "").strip()
    candidates = [
        configured,
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    return next((path for path in candidates if path and Path(path).is_file()), None)


def _extract_records(page):
    return page.eval_on_selector_all(
        "a[href]",
        """anchors => anchors.map(anchor => {
          const rect = anchor.getBoundingClientRect();
          const style = window.getComputedStyle(anchor);
          let text = (anchor.innerText || anchor.getAttribute('aria-label') || anchor.getAttribute('title') || '').trim();
          if (!text && anchor.parentElement) text = (anchor.parentElement.innerText || '').trim();
          return {
            href: anchor.href,
            text: text.slice(0, 240),
            aria_label: anchor.getAttribute('aria-label') || '',
            title: anchor.getAttribute('title') || '',
            visible: rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none'
          };
        })""",
    )


def _video_urls_from_payload(payload):
    urls = []
    preferred_keys = {
        "play_addr", "download_addr", "url_list",
        "contenturl", "content_url", "videourl", "video_url",
        "playurl", "play_url", "src", "file",
    }

    def visit(value, key=""):
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                visit(child_value, str(child_key))
        elif isinstance(value, list):
            for child_value in value:
                visit(child_value, key)
        elif isinstance(value, str) and value.startswith(("http://", "https://")):
            lowered = value.lower()
            if key.lower() in preferred_keys and (
                any(host in lowered for host in ("douyinvod", "bytev", "bytedance"))
                or re.search(r"\.(mp4|m3u8|mpd|webm)(?:[?#]|$)", lowered)
            ):
                urls.append(value)

    visit(payload)
    return list(dict.fromkeys(urls))


def _media_url_candidates(page, captured_urls, captured_responses, payload_urls=None):
    urls = []
    urls.extend((110, url, True) for url in payload_urls or [])
    for item in captured_responses:
        if isinstance(item, dict):
            content_type = str(item.get("content_type") or "")
            resource_type = str(item.get("resource_type") or "")
            score = 100 if "mpegurl" in content_type or "dash" in content_type else 80
            is_media_response = (
                content_type.startswith(("video/", "audio/"))
                or "mpegurl" in content_type
                or "dash" in content_type
            )
            if is_media_response:
                urls.append((score, item.get("url"), True))
            elif resource_type == "document":
                urls.append((40, item.get("url"), False))
    urls.extend((60, item, False) for item in captured_urls)
    try:
        urls.extend((130, url, True) for url in page.locator("video").evaluate_all(
            """videos => videos.flatMap(video => [video.currentSrc, video.src]).filter(Boolean)"""
        ))
    except Exception:
        pass
    for selector in ("video source", 'meta[property="og:video"]', 'meta[property="og:video:url"]', 'meta[name="twitter:player:stream"]'):
        try:
            urls.extend((70, url, True) for url in page.locator(selector).evaluate_all(
                """nodes => nodes.map(node => node.src || node.content).filter(Boolean)"""
            ))
        except Exception:
            pass
    try:
        urls.extend((70, url, True) for url in page.evaluate(
            """() => {
              const values = [];
              for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
                try {
                  const parsed = JSON.parse(script.textContent || '');
                  const stack = Array.isArray(parsed) ? [...parsed] : [parsed];
                  while (stack.length) {
                    const item = stack.pop();
                    if (!item || typeof item !== 'object') continue;
                    for (const [key, value] of Object.entries(item)) {
                      if (['contentUrl', 'content_url', 'videoUrl', 'video_url', 'playUrl', 'play_url'].includes(key) && typeof value === 'string') values.push(value);
                      if (value && typeof value === 'object') stack.push(value);
                    }
                  }
                } catch (_) {}
              }
              return values;
            }"""
        ))
    except Exception:
        pass
    try:
        urls.extend((50, url, False) for url in page.evaluate(
            """() => performance.getEntriesByType('resource').map(entry => entry.name)"""
        ))
    except Exception:
        pass
    result = []
    seen = set()
    for _score, url, is_media_response in sorted(urls, key=lambda item: item[0], reverse=True):
        value = str(url or "").strip()
        if not value.startswith(("http://", "https://")) or value in seen:
            continue
        lowered = value.lower()
        if not is_media_response and not (
            re.search(r"\.(mp4|m3u8|mpd|m4s|ts)(?:[?#]|$)", lowered)
            or any(host in lowered for host in ("douyinvod", "aweme", "bytev", "bytedance"))
        ):
            continue
        seen.add(value)
        result.append(value)
    return list(dict.fromkeys(result))


def _dismiss_login_overlays(page):
    selectors = [
        '[aria-label="关闭"]',
        '[aria-label="Close"]',
        '[aria-label="关闭弹窗"]',
        '[data-testid*="close" i]',
        '[data-e2e*="close" i]',
        'button:has-text("关闭")',
        'button:has-text("暂不登录")',
        'button:has-text("稍后再说")',
        'button:has-text("以后再说")',
        'button:has-text("跳过")',
        'button:has-text("Not now")',
        'button:has-text("Maybe later")',
        'button:has-text("×")',
        '[class*="close"]',
        '[class*="Close"]',
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector)
            for index in range(min(locator.count(), 3)):
                item = locator.nth(index)
                if item.is_visible():
                    item.click(timeout=1000)
        except Exception:
            continue
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass


def _start_video_playback(page):
    try:
        page.locator("video").evaluate_all(
            """videos => videos.map(video => {
              video.muted = true;
              video.play().catch(() => {});
              return {paused: video.paused, currentSrc: video.currentSrc};
            })"""
        )
    except Exception:
        pass
    for selector in (
        'button[aria-label*="play" i]',
        '[role="button"][aria-label*="play" i]',
        'button:has-text("播放")',
        '[class*="play" i]',
    ):
        try:
            locator = page.locator(selector)
            for index in range(min(locator.count(), 3)):
                item = locator.nth(index)
                if item.is_visible():
                    item.click(timeout=1000)
        except Exception:
            continue


def _media_diagnostics(page, captured_media_urls, captured_media_responses, captured_payloads):
    try:
        video_sources = page.locator("video").evaluate_all(
            """videos => videos.flatMap(video => [{
              src: video.src || "",
              currentSrc: video.currentSrc || "",
              paused: video.paused,
              readyState: video.readyState,
              duration: Number.isFinite(video.duration) ? video.duration : null
            }])"""
        )
    except Exception:
        video_sources = []
    for source in video_sources:
        if isinstance(source, dict):
            for key in ("src", "currentSrc"):
                source[key] = _public_url(str(source.get(key) or ""), origin_only=True)
    payload_urls = []
    for payload in captured_payloads:
        payload_urls.extend(_video_urls_from_payload(payload))
    return {
        "request_count": len(captured_media_urls),
        "response_count": len(captured_media_responses),
        "response_types": sorted(set(str(item.get("content_type") or "") for item in captured_media_responses)),
        "video_sources": video_sources,
        "payload_url_count": len(payload_urls),
        "candidate_count": len(_media_url_candidates(
            page, captured_media_urls, captured_media_responses, payload_urls
        )),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--profile-dir", required=True)
    args = parser.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _write({"status": "failed", "error": "browser_dependency_unavailable"})
        return 1

    with sync_playwright() as playwright:
        executable = _executable_path()
        launch_kwargs = {
            "headless": False,
            "user_data_dir": args.profile_dir,
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        if executable:
            launch_kwargs["executable_path"] = executable
        try:
            context = playwright.chromium.launch_persistent_context(**launch_kwargs)
            page = context.pages[0] if context.pages else context.new_page()
            captured_media_urls = []
            captured_media_responses = []
            captured_payloads = []
            page.on(
                "request",
                lambda request: captured_media_urls.append(request.url)
                if request.resource_type in {"media", "xhr", "fetch"} and (
                    re.search(r"\.(mp4|m3u8|mpd)(?:[?#]|$)", request.url, re.I)
                    or "douyinvod.com" in request.url
                )
                else None,
            )
            def capture_response(response):
                resource_type = response.request.resource_type
                if resource_type not in {"media", "xhr", "fetch"}:
                    return
                content_type = str(response.headers.get("content-type") or "").lower()
                is_media = (
                    content_type.startswith(("video/", "audio/"))
                    or "mpegurl" in content_type
                    or "dash" in content_type
                    or "octet-stream" in content_type
                    or "mp2t" in content_type
                    or "mp4" in content_type
                    or "webm" in content_type
                )
                if is_media:
                    captured_media_responses.append({
                        "url": response.url,
                        "content_type": content_type,
                        "resource_type": resource_type,
                    })
                if "json" in content_type:
                    try:
                        captured_payloads.append(response.json())
                    except Exception:
                        pass

            page.on("response", capture_response)
            navigation_error = ""
            navigation_urls = [args.url]
            if args.platform == "vimeo":
                match = re.search(r"vimeo\.com/(?:video/)?(\d+)", args.url)
                if match:
                    navigation_urls.append(f"https://player.vimeo.com/video/{match.group(1)}")
            for navigation_url in navigation_urls:
                try:
                    page.goto(navigation_url, wait_until="domcontentloaded", timeout=60000)
                    navigation_error = ""
                    break
                except Exception:
                    # Keep the visible session alive so the user can refresh,
                    # solve a challenge, or navigate manually.
                    navigation_error = "navigation_failed"
            page.wait_for_timeout(5000)
            _dismiss_login_overlays(page)
            _start_video_playback(page)
            auth_gate = _auth_gate_payload(page)
            _write({
                "status": "ready",
                "title": "" if auth_gate else page.title(),
                "url": _public_url(page.url),
                "navigation_error": navigation_error or None,
                "auth_required": bool(auth_gate),
                "message": (auth_gate or {}).get("message"),
            })
        except Exception:
            _write({"status": "failed", "error": "browser_start_failed"})
            return 1

        try:
            for line in sys.stdin:
                command = json.loads(line).get("command")
                if command == "status":
                    auth_gate = _auth_gate_payload(page)
                    if auth_gate is not None:
                        _write(auth_gate)
                        continue
                    _write({
                        "status": "page",
                        "title": page.title(),
                        "url": _public_url(page.url),
                        "body_text": page.locator("body").inner_text(timeout=5000)[:4000],
                        "media": _media_diagnostics(
                            page, captured_media_urls, captured_media_responses, captured_payloads
                        ),
                    })
                elif command == "extract":
                    auth_gate = _auth_gate_payload(page)
                    if auth_gate is not None:
                        _write(auth_gate)
                        continue
                    for _ in range(6):
                        page.mouse.wheel(0, 900)
                        page.wait_for_timeout(700)
                    _write({
                        "status": "extracted",
                        "title": page.title(),
                        "url": _public_url(page.url),
                        "body_text": page.locator("body").inner_text(timeout=5000)[:4000],
                        "records": _extract_records(page),
                    })
                elif command == "cookies":
                    _write({"status": "cookies", "cookies": context.cookies()})
                elif command == "download_media":
                    request_payload = json.loads(line)
                    page.wait_for_timeout(4000)
                    _dismiss_login_overlays(page)
                    _start_video_playback(page)
                    page.wait_for_timeout(5000)
                    output_path = str(request_payload.get("output_path") or "")
                    payload_urls = []
                    for payload in captured_payloads:
                        payload_urls.extend(_video_urls_from_payload(payload))
                    candidates = _media_url_candidates(
                        page,
                        captured_media_urls,
                        captured_media_responses,
                        payload_urls,
                    )
                    if not output_path or not candidates:
                        _write({"status": "failed", "error": "media_url_not_found"})
                        continue
                    try:
                        import requests

                        user_agent = page.evaluate("navigator.userAgent")
                        browser_cookies = context.cookies()
                        media_url = candidates[0]
                        if ".m3u8" in media_url.lower() or "mpegurl" in media_url.lower():
                            ffmpeg = shutil.which(os.getenv("FFMPEG_BIN", "ffmpeg"))
                            if not ffmpeg:
                                raise RuntimeError("ffmpeg is required to download the browser media playlist")
                            headers = {
                                "Referer": _public_url(page.url),
                                "User-Agent": user_agent,
                            }
                            _download_hls(
                                ffmpeg, media_url, output_path, headers, browser_cookies
                            )
                            _write({
                                "status": "downloaded",
                                "path": output_path,
                                "url": _public_url(media_url, origin_only=True),
                                "title": page.title(),
                            })
                            continue
                        with requests.Session() as request_session:
                            for cookie in context.cookies():
                                request_session.cookies.set(
                                    cookie.get("name"),
                                    cookie.get("value"),
                                    domain=cookie.get("domain"),
                                    path=cookie.get("path", "/"),
                                )
                            response = request_session.get(
                                candidates[0],
                                headers={"Referer": _public_url(page.url), "User-Agent": user_agent},
                                stream=True,
                                timeout=(20, 300),
                            )
                            response.raise_for_status()
                            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
                            temp_path = f"{output_path}.part"
                            with open(temp_path, "wb") as output:
                                for chunk in response.iter_content(chunk_size=1024 * 1024):
                                    if chunk:
                                        output.write(chunk)
                            os.replace(temp_path, output_path)
                        _write({
                            "status": "downloaded",
                            "path": output_path,
                            "url": _public_url(candidates[0], origin_only=True),
                            "title": page.title(),
                        })
                    except Exception as exc:
                        _write({"status": "failed", "error": _download_error(exc)})
                elif command == "close":
                    _write({"status": "closed"})
                    break
                else:
                    _write({"status": "failed", "error": "unknown_browser_command"})
        finally:
            context.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
