from __future__ import annotations

from .netpolicy import detected_proxy, explicit_proxy, proxy_plan

import os
import random
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse


# Playwright's default UA says `HeadlessChrome`, which several Chinese
# marketplaces answer with a 35-character 「非法访问」 block page regardless of
# whether a real page would have rendered. The browser here *is* desktop
# Chromium, so it presents itself as one.
_DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# A matching UA alone is not enough: the automation surface is read from
# `navigator.webdriver` before any text renders, and the answer is the same
# short block page. These are the automation tells this browser actually has,
# removed at document start so a page sees a plain desktop Chrome.
# `webdriver` lives on Navigator.prototype, so an own-property getter would
# still leave `'webdriver' in navigator` true and a detector reads that as
# "automated" whatever the getter returns. Deleting the prototype member is the
# only form that answers the question the way a plain browser does. Everything
# else a page checks here is already real (locale, plugins, UA) because the
# launch passes them to Chromium; overriding a real PluginArray with a plain
# array is itself the tell, so this script leaves those alone.
_STEALTH_INIT_SCRIPT = """
// Three things separate headless Chromium from the desktop Chrome its UA
// claims, and each is read before any text renders.
//
// `webdriver` lives on Navigator.prototype, so an own-property getter leaves
// `'webdriver' in navigator` true and a detector reads that as automated
// whatever the getter returns; the prototype member is deleted instead.
//
// Headless ships no PDF plugins while a real desktop Chrome has five, and
// replacing `navigator.plugins` with a plain array fails the type check that
// looks for a PluginArray. Filling the real object's prototype keeps both the
// type and the count right.
//
// A single-entry `languages` is what a bare `--lang` produces; a zh-CN desktop
// Chrome reports the language and its fallbacks.
try {
  var navProto = Object.getPrototypeOf(navigator);
  try { delete navProto.webdriver; } catch (e) {}
  if ('webdriver' in navigator) {
    Object.defineProperty(navigator, 'webdriver', {get: () => undefined, configurable: true});
  }
  if (!navigator.languages || navigator.languages.length < 2) {
    Object.defineProperty(navProto, 'languages', {
      get: () => ['zh-CN', 'zh', 'en'], configurable: true
    });
  }
  var plugins = navigator.plugins;
  if (plugins && plugins.length === 0) {
    var names = [
      ['PDF Viewer', 'internal-pdf-viewer'],
      ['Chrome PDF Viewer', 'internal-pdf-viewer'],
      ['Chromium PDF Viewer', 'internal-pdf-viewer'],
      ['Microsoft Edge PDF Viewer', 'internal-pdf-viewer'],
      ['WebKit built-in PDF', 'internal-pdf-viewer']
    ];
    // A page tells a real plugin from a stand-in by the tag its entries report:
    // `plugins[0].toString()` has to be '[object Plugin]', not '[object Object]'.
    var fake = names.map(function (pair) {
      return {
        name: pair[0], filename: pair[1],
        description: 'Portable Document Format', length: 1,
        [Symbol.toStringTag]: 'Plugin'
      };
    });
    var pluginProto = Object.getPrototypeOf(plugins);
    Object.defineProperty(pluginProto, 'length', {get: () => fake.length, configurable: true});
    Object.defineProperty(pluginProto, 'item', {
      value: function (i) { return fake[i] || null; }, configurable: true
    });
    Object.defineProperty(pluginProto, 'namedItem', {
      value: function (n) {
        for (var i = 0; i < fake.length; i++) { if (fake[i].name === n) { return fake[i]; } }
        return null;
      }, configurable: true
    });
    fake.forEach(function (plugin, i) {
      Object.defineProperty(pluginProto, i, {get: () => plugin, configurable: true});
    });
  }
  window.chrome = window.chrome || {runtime: {}};
} catch (e) {}
"""

_CHALLENGE_MARKERS = (
    "验证码",
    "安全验证",
    "人机验证",
    "访问验证",
    "当前环境异常",
    "访问受限",
    "访问异常",
    "操作频繁",
    "访问过于频繁",
    "滑动验证",
    "登录后继续",
    "sign in to continue",
    "log in to continue",
    "login required",
    "sign in to confirm you're not a bot",
    "sign in to confirm you’re not a bot",
    "confirm you're not a bot",
    "confirm you’re not a bot",
    "access denied",
    "unusual traffic",
    "security check",
    "verify you are human",
    "checking your browser",
    "captcha",
)
_LOGIN_OVERLAY_MARKERS = (
    "login|sign in to continue|log in to continue|login required|"
    "登录后免费畅享|扫码登录|手机号登录|手机登录|验证码登录|"
    "请登录后继续观看"
)
_DISMISS_LOGIN_OVERLAY_SCRIPT = r"""
/* dismiss-login-overlay */
() => {
  const loginMarkers = /login|sign in|log in|登录|扫码|手机号|手机登录/i;
  const loginOverlayMarkers = /__LOGIN_OVERLAY_MARKERS__/i;
  const closeMarkers = /^(close|dismiss|关闭|关闭弹窗|×|✕|x)$/i;
  const overlays = [...document.querySelectorAll(
    'dialog,[role="dialog"],[class*="modal" i],[class*="popup" i],' +
    '[class*="login" i],[data-e2e*="login" i]'
  )];
  const viewportArea = Math.max(
    document.documentElement.clientWidth * document.documentElement.clientHeight,
    1
  );
  const viewportWidth = Math.max(document.documentElement.clientWidth, 1);
  const viewportHeight = Math.max(document.documentElement.clientHeight, 1);
  const loginTextNodes = [...document.querySelectorAll("body *")]
    .filter(node => {
      const text = (node.innerText || "").trim();
      return text.length > 0 && text.length <= 1200 &&
        loginOverlayMarkers.test(text);
    })
    .sort((left, right) =>
      (left.innerText || "").length - (right.innerText || "").length
    )
    .slice(0, 100);
  for (const node of loginTextNodes) {
    let ancestor = node;
    let panelAdded = false;
    for (let depth = 0; ancestor && depth < 8; depth += 1, ancestor = ancestor.parentElement) {
      const style = getComputedStyle(ancestor);
      const box = ancestor.getBoundingClientRect();
      const area = box.width * box.height;
      const centeredDialogCard =
        area >= viewportArea * 0.1 &&
        area < viewportArea * 0.8 &&
        box.width >= Math.min(viewportWidth * 0.35, 320) &&
        box.height >= Math.min(viewportHeight * 0.3, 200) &&
        Math.abs((box.left + box.right) / 2 - viewportWidth / 2) <
          viewportWidth * 0.2 &&
        Math.abs((box.top + box.bottom) / 2 - viewportHeight / 2) <
          viewportHeight * 0.25;
      if (!panelAdded && area >= viewportArea * 0.12 &&
          area < viewportArea * 0.98 &&
          (style.position !== "static" || centeredDialogCard)) {
        overlays.push(ancestor);
        panelAdded = true;
      }
      if (["fixed", "absolute"].includes(style.position)) {
        if (!panelAdded) overlays.push(ancestor);
        break;
      }
    }
  }
  for (const overlay of [...new Set(overlays)]) {
    const rect = overlay.getBoundingClientRect();
    const style = getComputedStyle(overlay);
    if (!rect.width || !rect.height || style.display === "none" ||
        style.visibility === "hidden" || Number(style.opacity) === 0) continue;
    const text = overlay.innerText || "";
    const identity = [
      overlay.getAttribute("aria-label") || "",
      overlay.getAttribute("class") || "",
      overlay.getAttribute("data-e2e") || ""
    ].join(" ");
    if (!loginMarkers.test(text) && !loginMarkers.test(identity)) continue;

    const controls = [...overlay.querySelectorAll(
      'button,[role="button"],[aria-label],[title],svg'
    )];
    const visible = controls.filter(control => {
      const box = control.getBoundingClientRect();
      const controlStyle = getComputedStyle(control);
      return box.width && box.height && controlStyle.display !== "none" &&
        controlStyle.visibility !== "hidden";
    });
    const labeledClose = visible.find(control => {
      const label = [
        control.innerText || "",
        control.getAttribute("aria-label") || "",
        control.getAttribute("title") || "",
        control.getAttribute("data-e2e") || "",
        control.getAttribute("class") || ""
      ].join(" ").trim();
      return closeMarkers.test(label) || /close|dismiss|关闭/i.test(label);
    });
    const topRightClose = visible.find(control => {
      const box = control.getBoundingClientRect();
      return box.width <= 64 && box.height <= 64 &&
        box.right >= rect.right - Math.min(rect.width * 0.12, 72) &&
        box.top <= rect.top + Math.min(rect.height * 0.2, 96);
    });
    const close = labeledClose || topRightClose;
    if (!close) continue;
    close.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      view: window
    }));
    return 1;
  }
  return 0;
}
"""
_DISMISS_LOGIN_OVERLAY_SCRIPT = _DISMISS_LOGIN_OVERLAY_SCRIPT.replace(
    "__LOGIN_OVERLAY_MARKERS__",
    _LOGIN_OVERLAY_MARKERS,
)
# Consent walls, app-download banners, newsletter/subscribe dialogs and
# notification prompts all sit above the content and all have a dismiss control.
# The login script above is tuned for identity dialogs and skips them, so a
# second pass handles everything else: it clicks a bounded number of dismissal
# controls and restores scrolling that the overlay locked, then reports how many
# clicks it made so the caller can loop until the page settles.
_GENERIC_OVERLAY_SCRIPT = r"""
/* dismiss-generic-overlay */
() => {
  const overlayIdentity =
    /modal|popup|overlay|mask|dialog|consent|cookie|gdpr|banner|notice|notification|subscribe|paywall|newsletter|download|app-guide|guide/i;
  const dismissLabels =
    /^(×|✕|✖|╳|x|close|close dialog|close popup|dismiss|no thanks|not now|maybe later|later|skip|skip ad|got it|continue|continue in browser|continue on web|stay on web|accept|accept all|accept all cookies|accept cookies|agree|i agree|allow|allow all|关闭|关闭弹窗|关闭窗口|关闭广告|我知道了|知道了|跳过|跳过广告|暂不|暂不开启|暂不打开|以后再说|稍后|稍后再说|取消|继续浏览|继续浏览网页|继续在网页|接受|接受全部|接受所有|同意|同意并继续|同意并关闭|允许|允许全部)$/i;
  const skipLabels = /登录|登陆|sign in|log in|验证码|立即下载|马上安装|install now/i;
  const viewportWidth = Math.max(document.documentElement.clientWidth, 1);
  const viewportHeight = Math.max(document.documentElement.clientHeight, 1);
  const viewportArea = viewportWidth * viewportHeight;

  const unlockScrolling = () => {
    for (const node of [document.documentElement, document.body]) {
      if (!node) continue;
      const style = getComputedStyle(node);
      if (["hidden", "clip"].includes(style.overflowY) ||
          ["hidden", "clip"].includes(style.overflow)) {
        node.style.setProperty("overflow-y", "auto", "important");
        node.style.setProperty("overflow-x", "auto", "important");
      }
    }
  };

  const isVisible = (node) => {
    const box = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    return box.width > 0 && box.height > 0 &&
      style.display !== "none" && style.visibility !== "hidden" &&
      Number(style.opacity || 1) > 0.01;
  };

  const isPageChrome = (node) => {
    if (node.querySelector("video,audio")) return true;
    if (node.querySelector("article,main")) return true;
    return (node.innerText || "").length > 2500;
  };

  const controls = (node) => [...node.querySelectorAll(
    'button,[role="button"],a,[aria-label],[title],svg,span,div'
  )].filter(control => control !== node && isVisible(control));

  const label = (control) => [
    control.innerText || "",
    control.getAttribute("aria-label") || "",
    control.getAttribute("title") || "",
    control.getAttribute("data-e2e") || ""
  ].join(" ").replace(/\s+/g, " ").trim();

  const candidates = [...document.querySelectorAll(
    'dialog,[role="dialog"],[role="alertdialog"],[aria-modal="true"],' +
    '[class*="modal" i],[class*="popup" i],[class*="overlay" i],[class*="mask" i],' +
    '[class*="consent" i],[class*="cookie" i],[class*="gdpr" i],[class*="banner" i],' +
    '[class*="notice" i],[class*="subscribe" i],[class*="paywall" i],' +
    '[class*="newsletter" i],[class*="download" i],[id*="cookie" i],[id*="consent" i],' +
    '[aria-label*="consent" i],.cmp-container,#onetrust-banner-sdk,.qc-cmp2-container'
  )];
  let clicked = 0;
  for (const candidate of candidates) {
    if (clicked >= 3) break;
    if (!isVisible(candidate) || isPageChrome(candidate)) continue;
    const box = candidate.getBoundingClientRect();
    const style = getComputedStyle(candidate);
    const positioned = style.position === "fixed" || style.position === "absolute";
    const area = box.width * box.height;
    const identity = [
      candidate.getAttribute("class") || "",
      candidate.getAttribute("id") || "",
      candidate.getAttribute("role") || "",
      candidate.getAttribute("aria-label") || ""
    ].join(" ");
    if (!positioned && area < viewportArea * 0.02) continue;
    if (!overlayIdentity.test(identity) && area < viewportArea * 0.08) continue;

    const visibleControls = controls(candidate);
    let target = visibleControls.find(control => {
      const text = label(control);
      if (!text || text.length > 48) return false;
      if (skipLabels.test(text)) return false;
      return dismissLabels.test(text);
    });
    if (!target) {
      target = visibleControls.find(control => {
        const controlBox = control.getBoundingClientRect();
        return controlBox.width <= 64 && controlBox.height <= 64 &&
          controlBox.right >= box.right - Math.min(box.width * 0.12, 72) &&
          controlBox.top <= box.top + Math.min(box.height * 0.2, 96);
      });
    }
    if (!target) continue;
    target.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      view: window
    }));
    clicked += 1;
  }
  unlockScrolling();
  return clicked;
}
"""

_EXPAND_SCRIPT = r"""
() => {
  const labels = new Set([
    "展开", "展开全文", "阅读全文", "继续阅读",
    "read more", "show more", "continue reading"
  ]);
  const candidates = [...document.querySelectorAll(
    'button,[role="button"],[aria-expanded="false"],a'
  )];
  let clicked = 0;
  for (const element of candidates) {
    const label = (element.innerText || element.getAttribute("aria-label") || "")
      .replace(/\s+/g, " ").trim().toLowerCase();
    if (!labels.has(label) || label.length > 40) continue;
    if (element.tagName === "A") {
      try {
        if (new URL(element.href, location.href).origin !== location.origin) continue;
      } catch (_) {
        continue;
      }
    }
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) continue;
    element.click();
    clicked += 1;
    if (clicked >= 3) break;
  }
  return clicked;
}
"""


class BrowserRuntimeUnavailable(RuntimeError):
    """The browser runtime cannot start yet.

    ``setup_required`` marks the recoverable case: Playwright is installed but
    the Chromium binary is not. The caller can then tell the user to run
    ``envoy browser setup`` once instead of reporting a page-level failure, and
    ``next_action`` carries that command (or the reason none exists).
    """

    def __init__(self, message: str, *, setup_required: bool = False) -> None:
        super().__init__(message)
        self.setup_required = setup_required

    @property
    def next_action(self) -> str | None:
        """The command that fetches Chromium, or None when it would not help.

        Kept as a property so callers never have to parse the message to tell a
        missing browser (recoverable, one command) from a broken runtime.
        """
        return setup_command() if self.setup_required else None


class BrowserReadError(RuntimeError):
    """A read that produced no page, carrying what the last page actually showed.

    A message alone made two different refusals indistinguishable to the caller:
    the site's edge refusing this network exit, and the site redirecting a
    signed-out visit to its own sign-in page. The second one has a final URL and
    a page category, and saying "change your network" for it sends the reader
    after the wrong fix. These fields are set only when a page was observed;
    a transport failure leaves them empty rather than guessing.
    """

    def __init__(
        self,
        message: str,
        *,
        final_url: str | None = None,
        page_kind: str | None = None,
        failure_kind: str | None = None,
    ) -> None:
        super().__init__(message)
        self.final_url = final_url
        self.page_kind = page_kind
        self.failure_kind = failure_kind

    @property
    def diagnostics(self) -> dict:
        """The evidence fields that were actually observed, ready for details."""

        observed = {}
        if self.failure_kind:
            observed["failure_kind"] = self.failure_kind
        if self.final_url:
            observed["final_url"] = self.final_url
        if self.page_kind:
            observed["final_page_kind"] = self.page_kind
        return observed


class BrowserRegionUnavailable(BrowserReadError):
    pass


class BrowserChallengeRequired(BrowserReadError):
    pass


@dataclass(frozen=True)
class BrowserPage:
    url: str
    title: str
    text: str
    html: str
    media_urls: tuple[str, ...] = ()
    page_video_urls: tuple[str, ...] = ()
    screenshot_path: str = ""
    comments: tuple[dict, ...] = ()


def browser_profile_dir(*, create: bool = True) -> Path:
    configured = os.getenv("ENVOY_BROWSER_PROFILE_DIR", "").strip()
    profile = (
        Path(configured).expanduser()
        if configured
        else Path.home() / ".envoy" / "browser-profile"
    )
    if create:
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            try:
                profile.chmod(0o700)
            except OSError:
                pass
    return profile


# A picture of a rendered page is evidence for one read, not an archive: it
# expires on the same clock as the rest of the material.
SCREENSHOT_TTL_SECONDS = 7 * 24 * 60 * 60


def screenshot_dir(*, create: bool = True) -> Path:
    """Where a read keeps the picture of the page it rendered.

    Beside the other material rather than inside the browser profile: this is
    evidence for a single read, it carries whatever the page showed, and it
    must be pruned on a clock the way the material is.
    """

    from . import storage

    root = storage.resolve_material_root() / "browser-screenshots"
    if create:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _prune_screenshots(root)
    return root


def _prune_screenshots(root: Path) -> None:
    cutoff = time.time() - SCREENSHOT_TTL_SECONDS
    try:
        entries = list(root.glob("page-*.png"))
    except OSError:
        return
    for entry in entries:
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
        except OSError:
            continue


def _credential_form_present(page, url: str, title: str, text: str) -> bool:
    """Reject credential/account-picker surfaces before text or pixels escape."""

    if _looks_like_login_route(url):
        return True
    try:
        if page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        pass
    probe = f"{title}\n{text}".lower()
    return any(marker in probe for marker in (
        "choose an account", "select an account", "选择账号", "选择帐户", "切换账号",
    ))


def _page_screenshot(page, source_url: str) -> str:
    """A picture of the page Envoy actually rendered, for a human to look at.

    A platform that fills its body only inside a signed-in browser leaves the
    reader with an empty shell and the host with nothing to describe from. The
    picture is the evidence: it shows whether the page is a sign-in gate, an
    app-only notice, or a layout the HTML never carried. Never fatal -- the
    text and the diagnosis remain the answer when no picture can be taken.
    """

    try:
        if _credential_form_present(page, str(page.url or source_url), page.title(), page.inner_text("body", timeout=1000)):
            return ""
    except AttributeError:
        # Minimal test doubles have no DOM API; normal screenshot checks apply.
        pass
    except Exception:
        # A real renderer that cannot be classified fails closed, not to pixels.
        return ""
    try:
        root = screenshot_dir()
    except OSError:
        return ""
    host = re.sub(r"[^a-z0-9.-]+", "", (urlparse(source_url).hostname or "page").lower())
    target = root / f"page-{host or 'page'}-{time.time_ns()}.png"
    try:
        page.screenshot(path=str(target))
    except Exception:  # noqa: BLE001 - a missing picture must not fail the read
        return ""
    try:
        return str(target) if target.is_file() and target.stat().st_size > 0 else ""
    except OSError:
        return ""


def _browser_proxy_server() -> str | None:
    return explicit_proxy() or detected_proxy()


def _playwright_cache_dir() -> Path | None:
    override = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if override and override != "0":
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            return None
        return Path(base) / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def _dir_size(path: Path) -> int:
    total = 0
    for entry in path.rglob("*"):
        try:
            if entry.is_file() and not entry.is_symlink():
                total += entry.stat().st_size
        except OSError:
            continue
    return total


def browser_disk_usage() -> dict:
    """Report how much disk the browser runtime occupies, per download.

    The browser is by far the largest thing Envoy can put on a machine (683 MB
    on the measured Windows host: 412 MB headed Chromium plus a 267 MB headless
    shell), and an installer user has no other way to see it. Read from the same
    cache Playwright itself uses, without importing Playwright.
    """
    root = _playwright_cache_dir()
    if root is None:
        return {"path": None, "total_mb": 0.0, "total_bytes": 0, "components": {}}
    components: dict[str, float] = {}
    total = 0
    try:
        entries = sorted(root.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        try:
            if not entry.is_dir() or entry.is_symlink():
                continue
        except OSError:
            continue
        size = _dir_size(entry)
        total += size
        components[entry.name] = round(size / 1_048_576, 1)
    return {
        "path": str(root),
        # Exact bytes as well: the MB figure is rounded for display, so a test (or
        # a caller comparing two hosts) needs the number that was actually summed.
        "total_bytes": total,
        "total_mb": round(total / 1_048_576, 1),
        "components": components,
    }


_BROWSER_FAMILIES = ("chromium_headless_shell", "chromium", "ffmpeg", "firefox", "webkit")


def _browser_revision(name: str) -> tuple[str, int] | None:
    for family in _BROWSER_FAMILIES:
        prefix = f"{family}-"
        if name.startswith(prefix):
            suffix = name[len(prefix) :]
            return (family, int(suffix)) if suffix.isdigit() else None
    return None


def prune_browser_versions(*, dry_run: bool = False) -> dict:
    """Delete browser downloads the installed Playwright no longer uses.

    Playwright writes a new revision per browser release and never removes the
    previous one, so every Envoy upgrade that pulls a newer Playwright leaves
    another 200-400 MB behind (five revisions on the machine this was written
    on). Only directory names that are a known family plus a numeric revision
    are candidates; anything else in the cache is left untouched.
    """
    root = _playwright_cache_dir()
    report: dict = {
        "path": None if root is None else str(root),
        "removed": [],
        "kept": [],
        "freed_bytes": 0,
        "freed_mb": 0.0,
        "dry_run": dry_run,
    }
    if root is None:
        return report
    try:
        entries = list(root.iterdir())
    except OSError:
        return report
    families: dict[str, list[tuple[int, Path]]] = {}
    for entry in entries:
        try:
            if not entry.is_dir() or entry.is_symlink():
                continue
        except OSError:
            continue
        parsed = _browser_revision(entry.name)
        if parsed is None:
            continue
        families.setdefault(parsed[0], []).append((parsed[1], entry))
    for items in families.values():
        items.sort(key=lambda item: item[0])
        newest = items[-1][1]
        report["kept"].append({"name": newest.name, "bytes": _dir_size(newest)})
        for _revision, stale in items[:-1]:
            size = _dir_size(stale)
            if not dry_run:
                try:
                    shutil.rmtree(stale)
                except OSError:
                    # A locked directory stays reported as kept; the next setup
                    # retries it instead of failing the install.
                    report["kept"].append({"name": stale.name, "bytes": size})
                    continue
            report["removed"].append({"name": stale.name, "bytes": size})
            report["freed_bytes"] += size
    report["freed_mb"] = round(report["freed_bytes"] / 1_048_576, 1)
    return report


def _headless_shell_exists(executable: Path) -> bool:
    """Playwright --only-shell installs a sibling of the full browser."""
    for parent in executable.parents:
        match = re.fullmatch(r"chromium-([0-9]+)", parent.name)
        if match:
            shell = parent.with_name("chromium_headless_shell-" + match[1])
            return any(path.is_file() for pattern in (
                "*/chrome-headless-shell", "*/chrome-headless-shell.exe",
                "*/headless_shell", "*/headless_shell.exe",
            ) for path in shell.glob(pattern))
    return False


def browser_runtime_status() -> dict:
    disk = browser_disk_usage()
    try:
        import playwright  # noqa: F401
    except ImportError:
        return {
            "installed": False,
            "browser": "chromium",
            "ready": False,
            "profile": str(browser_profile_dir(create=False)),
            "disk": disk,
        }
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
            visible = executable.is_file()
            ready = visible or _headless_shell_exists(executable)
    except Exception:
        ready = visible = False
    return {
        "visible_ready": visible,
        "installed": True,
        "browser": "chromium",
        "ready": ready,
        "proxy_configured": _browser_proxy_server() is not None,
        "profile": str(browser_profile_dir(create=False)),
        "disk": disk,
    }


_AUTO_BROWSER_SETUP_ATTEMPTED = False


def _auto_setup_allowed() -> bool:
    """Chromium may be installed on demand, once, outside tests.

    A freshly provisioned runtime has the Playwright package but not the
    browser binary, so the first page that needs a browser would otherwise end
    in "run envoy browser setup" — a command a plugin user often has no shell
    for. Installing it here keeps the first click working; the download is
    skipped under pytest and can be turned off with
    ENVOY_DISABLE_AUTO_BROWSER_SETUP=1.
    """
    if os.environ.get("ENVOY_DISABLE_AUTO_BROWSER_SETUP"):
        return False
    return "pytest" not in sys.modules


def _chromium_executable_exists() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
            return executable.is_file() or _headless_shell_exists(executable)
    except Exception:
        return False


def ensure_browser_ready(
    *,
    timeout_seconds: float = 900.0,
    auto_setup: bool | None = None,
) -> bool:
    """Return True when a Chromium binary is present, installing it once if not.

    ``timeout_seconds`` bounds the download so a caller working inside a host
    tool deadline can stop waiting instead of burning that deadline on a
    bootstrap. ``auto_setup=None`` keeps the historical on-demand behaviour;
    read paths pass ``auto_setup=False`` and let the install step provision the
    browser up front (see ``integrations/install.sh``), because a first read
    must not spend minutes downloading.
    """
    global _AUTO_BROWSER_SETUP_ATTEMPTED
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    if _chromium_executable_exists():
        return True
    allowed = _auto_setup_allowed() if auto_setup is None else bool(auto_setup)
    if _AUTO_BROWSER_SETUP_ATTEMPTED or not allowed:
        return False
    if timeout_seconds <= 0:
        return False
    _AUTO_BROWSER_SETUP_ATTEMPTED = True
    try:
        result = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=False,
            timeout=max(1.0, float(timeout_seconds)),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except Exception:
        return False
    if int(result.returncode) != 0:
        return False
    return _chromium_executable_exists()


# A read may hand the setup at most this long before it gives up and reports a
# capability gap. The full download takes 1-2 minutes on a normal connection;
# anything slower belongs in the install step, not in a user's first click.
_READ_SETUP_BUDGET_SECONDS = 120.0


def _read_setup_budget(max_work_seconds: int) -> float:
    return max(0.0, min(_READ_SETUP_BUDGET_SECONDS, float(max_work_seconds)))


def _read_auto_setup_allowed() -> bool:
    """A read provisions Chromium only when the user opted in for this host."""
    return os.environ.get("ENVOY_AUTO_BROWSER_SETUP") == "1"


def setup_command() -> str:
    return "envoy browser setup"


def setup_browser() -> int:
    try:
        import playwright  # noqa: F401
    except ImportError:
        print(
            "Playwright is not installed. Reinstall Envoy's CLI runtime before setting up Chromium.",
            file=sys.stderr,
        )
        return 2
    result = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        check=False,
    )
    if int(result.returncode) != 0:
        return int(result.returncode)
    # A Playwright upgrade downloads a fresh revision; drop the one it replaced
    # so re-installing Envoy on a provisioned machine reuses the cache instead
    # of growing it by a few hundred MB each time.
    pruned = prune_browser_versions()
    if pruned["removed"]:
        print(
            f"envoy browser setup: removed {len(pruned['removed'])} stale browser "
            f"download(s), freed {pruned['freed_mb']} MB"
        )
    return 0


# The material lives in the main document; an identity dialogue floating on top
# of it is not the page. Both scripts below read or drop only the covering layer,
# so a readable article is never thrown away along with the prompt.
_MAIN_CONTENT_SCRIPT = r"""
/* main-content */
() => {
  if (!document.body) return "";
  const clone = document.body.cloneNode(true);
  const drop = [
    'script', 'style', 'noscript', 'template',
    'dialog', '[role="dialog"]', '[aria-modal="true"]',
    '[class*="modal" i]', '[class*="popup" i]', '[class*="mask" i]',
    '[class*="overlay" i]', '[class*="login" i]', '[id*="login" i]',
    '[class*="signin" i]', '[class*="sign-in" i]'
  ].join(',');
  for (const node of [...clone.querySelectorAll(drop)]) node.remove();
  return (clone.textContent || "").replace(/[ \t]+/g, " ").trim();
}
"""

_STRIP_WALL_DIALOG_SCRIPT = r"""
/* strip-wall-dialog */
() => {
  const loginMarkers = /login|sign in|log in|登录|登陆|扫码|验证码|手机号|password|密码/i;
  const drop = 'dialog,[role="dialog"],[aria-modal="true"],' +
    '[class*="modal" i],[class*="popup" i],[class*="mask" i],' +
    '[class*="overlay" i],[class*="login" i],[id*="login" i],' +
    '[class*="signin" i],[class*="sign-in" i]';
  let removed = 0;
  for (const node of [...document.querySelectorAll(drop)]) {
    const box = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    const covers =
      (style.position === "fixed" || style.position === "absolute" ||
       node.tagName === "DIALOG" || node.getAttribute("aria-modal") === "true") &&
      box.width >= window.innerWidth * 0.3 &&
      box.height >= window.innerHeight * 0.2;
    if (!covers) continue;
    const identity = [
      node.getAttribute("class") || "", node.getAttribute("id") || "",
      node.getAttribute("role") || "", node.getAttribute("aria-label") || "",
      (node.innerText || "").slice(0, 400)
    ].join(" ");
    if (!loginMarkers.test(identity)) continue;
    node.remove();
    removed += 1;
  }
  if (removed) {
    for (const root of [document.documentElement, document.body]) {
      if (!root) continue;
      root.style.overflow = "auto";
      root.style.position = "static";
    }
  }
  return removed;
}
"""

_MAIN_CONTENT_MIN_CHARS = 400


def _read_main_content(page) -> str:
    """The page's own text with floating dialogues taken out of the copy."""

    try:
        text = str(page.evaluate(_MAIN_CONTENT_SCRIPT) or "")
    except Exception:
        return ""
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _strip_wall_dialogs(page) -> int:
    """Remove a login layer that survived clicking, so the page behind it reads.

    Some sites ship a modal with no working close control but leave the article
    in the document underneath. Deleting that one layer is the difference
    between reporting a sign-in wall and returning the material the page
    already published; it only ever touches a positioned element that both
    covers the viewport and talks about signing in.
    """

    try:
        return int(page.evaluate(_STRIP_WALL_DIALOG_SCRIPT) or 0)
    except Exception:
        return 0


def _page_state(page) -> tuple[str, str, bool]:
    title = str(page.title() or "").strip()
    try:
        text = str(page.locator("body").inner_text(timeout=5000) or "").strip()
    except Exception:
        text = ""
    haystack = f"{title}\n{text[:5000]}".lower()
    if title.lower() == "sina visitor system":
        return title, text, True
    challenge = any(marker in haystack for marker in _CHALLENGE_MARKERS)
    if challenge:
        # A dismissible prompt left in the DOM puts "登录" into the body text.
        # When the document itself has real material and none of the challenge
        # wording, this is an overlay on a readable page, not a gate.
        main = _read_main_content(page)
        if len(main) >= _MAIN_CONTENT_MIN_CHARS:
            main_haystack = f"{title}\n{main[:5000]}".lower()
            if not any(marker in main_haystack for marker in _CHALLENGE_MARKERS):
                return title, main, False
    return title, text, challenge


# Wording a site uses when it refuses this network exit rather than the reader:
# no login form, no article, and the only fix is a different exit. Kept apart
# from the reader's wider challenge list because markers such as
# `请求存在异常 / 限制本次访问` are also what a login-resolvable challenge says.
_EGRESS_CONTROL_MARKERS = (
    "安全限制",
    "ip存在风险",
    "ip 存在风险",
    "切换可靠网络",
    "访问过于频繁",
    "请求过于频繁",
    "too many requests",
    "300012",
)


def _egress_blocked(title: str, text: str) -> bool:
    """True when the page is the site refusing our network, not our reader.

    Xiaohongshu answers a suspicious egress with a 41-character
    `安全限制 / 300012` page. Capturing it reports a wall the page never had,
    and paging the user to sign in would be wrong.
    """
    haystack = f"{title}\n{text[:5000]}".lower()
    return any(marker in haystack for marker in _EGRESS_CONTROL_MARKERS)


# A URL that names the sign-in route itself. Xiaohongshu's share short link
# lands on `https://www.xiaohongshu.com/login` after two redirects, and that
# path is the whole evidence: the page it serves there also happens to contain
# `安全限制` wording, so content markers alone cannot tell the two apart.
_LOGIN_PATH_RE = re.compile(
    r"^/(?:login|signin|sign_in|sign-in|log-in|log_in|passport|auth)(?:/|$)"
    r"|^/(?:user/)?(?:login|signin)/",
    re.IGNORECASE,
)
_LOGIN_HOST_PREFIXES = ("login.", "signin.", "sign-in.", "passport.", "auth.")


def _check_tiktok_region(url: str, text: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if host != "tiktok.com" and not host.endswith(".tiktok.com"):
        return
    normalized = " ".join(text.lower().split())
    if normalized.startswith("page not available this page is not available in your area"):
        raise BrowserRegionUnavailable(
            "TikTok reports that this page is unavailable in your area",
            final_url=_redacted(url),
            page_kind="region_unavailable",
            failure_kind="source_blocked",
        )


def _looks_like_login_route(url: str) -> bool:
    """True when the page Envoy landed on is the site's own sign-in route.

    Only the URL answers this. The path is checked, and so is a subdomain such
    as `login.example.com`, because both are what a redirect-to-login leaves
    behind; the body is deliberately not consulted here.
    """

    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower()
    if host.startswith(_LOGIN_HOST_PREFIXES):
        return True
    if host == "accounts.google.com" and re.match(
        r"^/(?:v\d+/)?(?:signin|servicelogin|accountchooser)(?:/|$)",
        parsed.path,
        re.IGNORECASE,
    ):
        return True
    return bool(_LOGIN_PATH_RE.match(parsed.path or "/"))


def _page_category(url: str) -> str:
    """A short label for where a read actually landed.

    Reported next to a failure so a caller can see the landing page without the
    URL's query string: the platform bucket Envoy already classifies links
    into, or the sign-in route when the site redirected there.
    """

    if _looks_like_login_route(url):
        return "login_page"
    try:
        from .platforms import classify_public_url

        return classify_public_url(url)
    except Exception:
        return "unknown"


def _redacted(value: str) -> str:
    """A URL safe to publish in an error: no query tokens, no fragment."""

    from .reader import _redact_url

    return _redact_url(str(value or ""))


def _guard_route(route, dns_cache: dict[str, str]) -> None:
    from .reader import _is_public_http_url

    request_url = str(route.request.url)
    scheme = urlparse(request_url).scheme.lower()
    if scheme in {"data", "blob", "about"}:
        route.continue_()
    elif _is_public_http_url(request_url, dns_cache):
        route.continue_()
    else:
        route.abort("blockedbyclient")


def _dwell_like_a_person(page, timeout_ms: int) -> None:
    """Land on a page the way a person's browser does.

    A tab that opens and is read inside one frame is the cheapest signal a feed
    can use against a caller: no pointer movement, no scroll, no time spent.
    This adds the three gestures that always come with a real arrival — a
    pointer travelling to the content, one small scroll, a pause — and never
    fails a read when the page cannot play them.
    """

    try:
        box = page.viewport_size or {"width": 1280, "height": 900}
        width, height = int(box["width"]), int(box["height"])
    except Exception:
        width, height = 1280, 900
    try:
        page.mouse.move(width * 0.5, height * 0.32)
        page.mouse.move(width * 0.44, height * 0.58, steps=12)
    except Exception:
        pass
    try:
        page.wait_for_timeout(random.randint(140, 320))
    except Exception:
        pass
    try:
        page.mouse.wheel(0, random.randint(140, 520))
    except Exception:
        pass
    try:
        page.wait_for_timeout(min(max(timeout_ms // 8, 200), 900))
    except Exception:
        pass


def _navigate(context, page, url: str, dns_cache: dict[str, str], timeout_ms: int) -> None:
    context.route("**/*", lambda route: _guard_route(route, dns_cache))
    page.goto(url, wait_until="commit", timeout=timeout_ms)
    try:
        page.wait_for_load_state(
            "domcontentloaded",
            timeout=min(max(timeout_ms // 3, 1000), 5000),
        )
    except Exception as exc:
        if type(exc).__name__ != "TimeoutError":
            raise
    try:
        page.wait_for_load_state(
            "networkidle",
            timeout=min(max(timeout_ms // 6, 500), 1500),
        )
    except Exception:
        pass
    _dwell_like_a_person(page, timeout_ms)


def _dismiss_overlays(page) -> int:
    """Clear identity dialogs and every other blocking overlay, silently.

    Two passes because they target different things: the login script is tuned
    for identity dialogs (and would ignore a cookie wall), the generic script
    closes consent/app-download/subscribe prompts and restores scrolling. Both
    run in the main frame and in same-process iframes, and both report the
    number of clicks so the caller can stop as soon as nothing changes.
    """

    dismissed = 0
    scripts = (_DISMISS_LOGIN_OVERLAY_SCRIPT, _GENERIC_OVERLAY_SCRIPT)
    for script in scripts:
        try:
            dismissed += int(page.evaluate(script) or 0)
        except Exception:
            pass
    try:
        frames = list(page.frames)
    except Exception:
        frames = []
    for frame in frames[:20]:
        for script in scripts:
            try:
                dismissed += int(frame.evaluate(script) or 0)
            except Exception:
                continue
    return dismissed


# Older call sites and tests use the login name; the behaviour is now general.
_dismiss_login_overlays = _dismiss_overlays


def work_page(context):
    """Even about:blank can hold live input or another task awaiting navigation."""
    return context.new_page()


def _close_extra_pages(context, keep_page) -> int:
    """Close popups a page opened in a new tab; they never show useful content."""

    try:
        pages = list(context.pages)
    except Exception:
        return 0
    closed = 0
    for candidate in pages:
        if candidate is keep_page:
            continue
        try:
            if candidate.opener() is not keep_page:
                continue
            candidate.close()
            closed += 1
        except Exception:
            continue
    return closed


def _watch_for_popups(context, keep_page) -> None:
    try:
        context.on("page", lambda page: _close_extra_pages(context, keep_page))
    except Exception:
        pass


def _scroll_once(page, *, wheel: bool) -> None:
    """Advance a feed by one screen.

    A virtualised feed (Douyin favourites, Xiaohongshu profile) paginates on the
    real wheel event and ignores `scrollTo`, so the wheel path is what makes a
    second page of cards exist at all. `scrollTo` stays the default because it
    is cheaper and works on ordinary pages.
    """

    if wheel:
        try:
            box = page.viewport_size or {"width": 1280, "height": 900}
            page.mouse.move(int(box["width"]) / 2, int(box["height"]) / 2)
            page.mouse.wheel(0, 1400)
            return
        except Exception:
            pass
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")


def _click_load_more(page, labels) -> bool:
    """Open a tab that only exists after a click (Douyin's `收藏` tab)."""

    for label in labels or ():
        try:
            target = page.get_by_text(str(label), exact=True)
            if target.count() and target.first.is_visible():
                target.first.click(timeout=3_000)
                page.wait_for_timeout(900)
                return True
        except Exception:
            continue
    return False


def _load_visible_content(
    page,
    *,
    rounds: int = 4,
    wheel: bool = False,
    click_labels=None,
) -> tuple[str, str]:
    if click_labels:
        _click_load_more(page, click_labels)
    for _ in range(3):
        dismissed = _dismiss_login_overlays(page)
        if not dismissed:
            break
        page.wait_for_timeout(300)

    for _ in range(max(int(rounds), 0)):
        try:
            _scroll_once(page, wheel=wheel)
            page.wait_for_timeout(350)
            page.evaluate(_EXPAND_SCRIPT)
            page.wait_for_timeout(250)
            _dismiss_login_overlays(page)
            page.wait_for_timeout(300)
        except Exception:
            break
    try:
        _dismiss_login_overlays(page)
        page.wait_for_timeout(300)
    except Exception:
        pass
    title, text, _challenge = _page_state(page)
    if _looks_like_wall_text(title, text) and _strip_wall_dialogs(page):
        # The prompt had no usable close control. Removing the layer answers the
        # only question that matters: is there a readable page behind it? The
        # capture below is taken from that same DOM, so it carries the material
        # and not the prompt.
        page.wait_for_timeout(250)
        try:
            _dismiss_login_overlays(page)
        except Exception:
            pass
        title, text, _challenge = _page_state(page)
    return title, text


def _looks_like_wall_text(title: str, text: str) -> bool:
    """True when the page reads like a sign-in prompt rather than material."""

    from .reader import _looks_like_login_wall

    return _looks_like_login_wall(title, text)


def _visible_browser_allowed(override: bool | None) -> bool:
    """Visible browser mode is opt-in, and only for the local user's terminal.

    Envoy normally runs behind an MCP host whose stdio is a pipe. Launching a
    visible window there raises a login prompt on a screen nobody is watching
    and hands the model a foreground action it must not take on its own, so
    the opt-in only takes effect when a human is at an interactive terminal.
    """

    enabled = (
        bool(override)
        if override is not None
        else os.environ.get("ENVOY_VISIBLE_BROWSER", "").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    if not enabled:
        return False
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def _is_http_media_url(value: str) -> bool:
    return str(value or "").strip().lower().startswith(("http://", "https://"))


# A feed page publishes a short muted teaser clip next to the real player
# (Douyin serves it from `lf-douyin-pc-web.douyinstatic.com`). The teaser is a
# legal HTTPS video URL that autoplays, so a player which has not mounted yet
# looks resolved: capture downloads a 2.6 s silent preview and every later
# stage reports "no audio" instead of "the player never loaded".
_PREVIEW_MEDIA_HOSTS = ("douyinstatic.com",)


def _is_preview_media_url(value: str) -> bool:
    host = (urlparse(str(value or "")).hostname or "").lower()
    return any(host == suffix or host.endswith("." + suffix) for suffix in _PREVIEW_MEDIA_HOSTS)


def _await_page_video_url(page, timeout_seconds: float = 12.0) -> list[str]:
    """Give a lazy player a bounded chance to publish a real media URL.

    Feed pages reveal the player when a login overlay goes away: the element
    first appears with an empty ``src`` (or an MSE ``blob:`` source) and only
    binds the signed CDN URL once it starts loading. Waiting on an unstarted
    element is cheap; waiting on one that is already playing (bilibili-style
    MSE, which keeps ``blob:`` forever) is not, so a playing element returns
    immediately. A bound teaser URL does not count as resolved: it keeps the
    wait alive until the real source appears or the window closes.
    """

    deadline = time.monotonic() + max(float(timeout_seconds), 0.0)
    while True:
        urls = [url for url in _page_video_urls(page) if _is_http_media_url(url)]
        playable = [url for url in urls if not _is_preview_media_url(url)]
        if playable:
            return playable
        if time.monotonic() >= deadline:
            return []
        if urls:
            # Only a teaser is bound, which is proof the player is still mounting.
            stalled = True
        else:
            try:
                stalled = bool(page.evaluate(
                    """() => [...document.querySelectorAll('video')].some(node =>
                         Number(node.readyState || 0) < 2 || Number(node.currentTime || 0) <= 0)"""
                ))
            except Exception:
                return []
        if not stalled:
            return []
        _dismiss_login_overlays(page)
        page.wait_for_timeout(300)


def _capture(
    page,
    source_url: str,
    *,
    capture_screenshot: bool = False,
    scroll_rounds: int = 4,
    wheel: bool = False,
    click_labels=None,
    observed: tuple[str, str] | None = None,
) -> BrowserPage:
    from .comments import target, visible_comments

    # Comment reads need the current thread, never a lazy video player.
    comment = target(source_url)
    title, text = observed or _load_visible_content(
        page, rounds=scroll_rounds, wheel=wheel, click_labels=click_labels
    )
    if _credential_form_present(page, str(page.url or source_url), title, text):
        # Do not serialize account names, input values, body text or a screenshot.
        raise BrowserChallengeRequired(
            "The site asks for credentials; enter them only in its visible sign-in window",
            final_url=_redacted(str(page.url or source_url)),
            failure_kind="login_required",
        )
    try:
        html = str(page.content())
    except Exception as exc:
        raise BrowserReadError(f"Could not capture the visible page ({type(exc).__name__})") from exc
    page_video_urls = tuple(_page_video_urls(page))
    if not comment and observed is None and not any(_is_http_media_url(url) for url in page_video_urls):
        # A player that is still hidden or loading has no downloadable source
        # yet; without this window the capture records `blob:` internals only.
        page_video_urls = tuple(_await_page_video_url(page) or page_video_urls)
    media_urls = tuple(dict.fromkeys([*page_video_urls, *_captured_media_urls(page)]))
    if len(page_video_urls) > 1:
        current = _douyin_detail_source(page, source_url)
        if current in page_video_urls:
            page_video_urls = (current,)

    return BrowserPage(
        comments=visible_comments(page, source_url),
        url=str(page.url or source_url),
        title=title,
        text=text,
        html=html,
        media_urls=media_urls,
        page_video_urls=page_video_urls,
        screenshot_path=_page_screenshot(page, source_url) if capture_screenshot else "",
    )


def _douyin_detail_source(page, source_url: str) -> str | None:
    """Only the mounted detail player can disambiguate alternate CDN sources."""
    landed = urlparse(str(page.url))
    if landed.hostname not in {"www.douyin.com", "douyin.com"}:
        return None
    work = re.fullmatch(r"/video/(\d+)/?", landed.path)
    if not work:
        return None
    original = urlparse(source_url)
    requested = re.fullmatch(r"/video/(\d+)/?", original.path)
    if requested and requested[1] != work[1]:
        return None
    try:
        current = page.evaluate(
            """() => {
                const players = document.querySelectorAll(
                    '[data-e2e="video-detail"] [data-e2e="player-container"] video'
                );
                if (players.length !== 1) return null;
                const player = players[0];
                const rect = player.getBoundingClientRect();
                if (player.readyState < 2 || !player.videoWidth || !rect.width || !rect.height ||
                    rect.bottom <= 0 || rect.top >= innerHeight ||
                    rect.right <= 0 || rect.left >= innerWidth) return null;
                return player.currentSrc;
            }"""
        )
    except Exception:
        return None
    if isinstance(current, str) and _is_http_media_url(current) and not _is_preview_media_url(current):
        return current
    return None


def _page_video_urls(page) -> list[str]:
    urls: list[str] = []
    try:
        values = page.evaluate(
            """() => [...document.querySelectorAll('video,video source')]
              .flatMap(node => [node.currentSrc, node.src])
              .filter(Boolean)"""
        )
        if isinstance(values, list):
            urls.extend(str(value) for value in values if str(value).strip())
    except Exception:
        pass
    return list(dict.fromkeys(urls))


def _captured_media_urls(page) -> list[str]:
    captured = getattr(page, "_envoy_media_urls", ())
    return list(dict.fromkeys(
        str(value) for value in captured if str(value).strip()
    ))


def _page_media_urls(page) -> list[str]:
    return list(dict.fromkeys([
        *_page_video_urls(page),
        *_captured_media_urls(page),
    ]))


def _apply_imported_cookies(context, source_url: str) -> int:
    """Load the cookies the user imported for this site, if any.

    Injection is scoped to the requested host, so the isolated profile never
    picks up unrelated sessions, and a missing store is a no-op: anonymous
    pages keep reading exactly as before. Credential reuse itself is opt-in:
    with the switch off (the default) a stored session is never attached.
    """

    from . import features

    if not features.credential_handoff_enabled():
        return 0
    try:
        from .cookies import load_cookies_for

        cookies = load_cookies_for(source_url)
    except Exception:
        return 0
    if not cookies:
        return 0
    try:
        context.add_cookies(cookies)
    except Exception:
        return 0
    return len(cookies)


def persistent_context_kwargs(headless: bool, proxy_server: str | None = None) -> dict:
    """The launch arguments every Envoy browser shares.

    Three legs open this profile -- the isolated reader, the sign-in window and
    the sign-in worker -- and they all reach the same hosts. A leg that
    presented a different UA, locale or timezone from the others handed the
    page an inconsistency to score, so the properties live here once and each
    caller passes the result to `launch_persistent_context`.
    """

    browser_args = ["--disable-dev-shm-usage"]
    if proxy_server:
        browser_args.append(f"--proxy-server={proxy_server}")
    else:
        # Signing in has to happen on the same egress the later read uses, so
        # the direct path is explicit rather than inherited from the shell.
        browser_args.append("--no-proxy-server")
    kwargs = {
        "headless": headless,
        "args": browser_args,
        "service_workers": "block",
        "user_agent": _DESKTOP_USER_AGENT,
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
    }
    if not headless:
        kwargs["args"].append("--new-window")
    return kwargs


def harden_context(context) -> None:
    """Install the automation tells remover on an already-created context."""

    try:
        context.add_init_script(_STEALTH_INIT_SCRIPT)
    except Exception:
        pass


def read_page(
    source_url: str,
    *,
    profile_dir: Path | None = None,
    max_work_seconds: int = 180,
    playwright_factory=None,
    on_user_action: Callable[[str], None] | None = None,
    only_proxy: bool = False,
    allow_visible: bool | None = None,
    capture_screenshot: bool = False,
    scroll_rounds: int = 4,
    wheel: bool = False,
    click_labels=None,
) -> BrowserPage:
    try:
        if playwright_factory is None:
            from playwright.sync_api import sync_playwright
            playwright_factory = sync_playwright
    except ImportError as exc:
        raise BrowserRuntimeUnavailable(
            "Playwright is missing from this Envoy runtime, so Chromium cannot be "
            "set up or launched. Reinstall the CLI with the browser extra: "
            "`pip install 'envoy-cli[browser]'` (installer users: rerun it with "
            "`--profile standard`), then run `envoy browser setup` once."
        ) from exc

    from .reader import _is_public_http_url

    dns_cache: dict[str, str] = {}
    if not _is_public_http_url(source_url, dns_cache):
        raise BrowserReadError("Browser reading is limited to public HTTP(S) addresses")

    # Bootstrap is judged here, not performed: a read that downloads Chromium
    # inside the host's tool deadline turns a 300 s timeout into "page failed".
    # The install step provisions the browser; a user who opted in with
    # ENVOY_AUTO_BROWSER_SETUP=1 still gets one bounded attempt.
    if not ensure_browser_ready(
        timeout_seconds=_read_setup_budget(max_work_seconds),
        auto_setup=_read_auto_setup_allowed(),
    ):
        raise BrowserRuntimeUnavailable(
            "Envoy's browser is not installed yet; run "
            f"`{setup_command()}` once (one-time download of about 683 MB, "
            "1-2 minutes) and retry. Reading did not start, so nothing was "
            "downloaded and this was not marked as a page failure.",
            setup_required=True,
        )
    profile = profile_dir or browser_profile_dir()
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        try:
            profile.chmod(0o700)
        except OSError:
            pass
    work_seconds = max(int(max_work_seconds), 1)
    deadline = time.monotonic() + work_seconds
    timeout_ms = min(work_seconds * 1000, 30_000)

    with playwright_factory() as playwright:
        def launch(headless: bool, proxy_server: str | None):
            kwargs = persistent_context_kwargs(headless, proxy_server)
            try:
                context = playwright.chromium.launch_persistent_context(str(profile), **kwargs)
            except Exception as exc:
                mode = "headless" if headless else "visible"
                raise BrowserRuntimeUnavailable(
                    f"Could not start the {mode} Envoy browser ({type(exc).__name__})"
                ) from exc
            _apply_imported_cookies(context, source_url)
            harden_context(context)
            return context

        challenge_proxy: str | None = None
        challenge_url: str | None = None
        challenge_kind: str | None = None
        last_error: Exception | None = None
        egress_title: str | None = None
        egress_url: str | None = None
        egress_kind: str | None = None
        if only_proxy:
            selected = explicit_proxy() or detected_proxy()
            if not selected:
                raise BrowserRuntimeUnavailable(
                    "No proxy is available for a second attempt"
                )
            attempts: list[str | None] = [selected]
        else:
            attempts = proxy_plan()
        for proxy_server in attempts:
            try:
                context = launch(True, proxy_server)
            except BrowserRuntimeUnavailable as exc:
                last_error = exc
                continue
            try:
                page = work_page(context)
                _watch_for_popups(context, page)
                _install_media_capture(page)
                _navigate(context, page, source_url, dns_cache, timeout_ms)
                _load_visible_content(
                    page, rounds=scroll_rounds, wheel=wheel, click_labels=click_labels
                )
                # A login dialog carries text such as `验证码登录`; leaving it in
                # the DOM made a dismissible overlay look like a security
                # challenge and escalate to a window the user never asked for.
                _dismiss_overlays(page)
                _close_extra_pages(context, page)
                landed_url = str(page.url or source_url)
                title, text, challenge = _page_state(page)
                _check_tiktok_region(landed_url, text)
                if not challenge and _looks_like_login_route(landed_url):
                    # The site redirected a signed-out visit to its own sign-in
                    # route. Its body may also carry risk-control wording, so
                    # content alone cannot classify it; the URL can, and a
                    # different egress will not lift this.
                    challenge = True
                if not challenge:
                    if _egress_blocked(title, text):
                        # Risk control is per egress, so the next entry in
                        # `proxy_plan()` is a different network and may pass.
                        if egress_title is None:
                            egress_title = title or text[:60]
                            egress_url = landed_url
                            egress_kind = _page_category(landed_url)
                        continue
                    from .comments import discussion_excerpt, open_discussion, target

                    locator = target(source_url)
                    if locator and locator["platform"] == "douyin":
                        if not discussion_excerpt(text):
                            open_discussion(page, locator)
                            title, text, challenge = _page_state(page)
                            if challenge or _looks_like_login_route(page.url):
                                raise BrowserChallengeRequired("Comment access requires verification",
                                                               failure_kind="login_required")
                            if _egress_blocked(title, text):
                                raise BrowserReadError("Comment access restricted", failure_kind="source_blocked")
                        return _capture(page, source_url, observed=(title, text))
                    return _capture(
                        page,
                        source_url,
                        capture_screenshot=capture_screenshot,
                        scroll_rounds=scroll_rounds,
                        wheel=wheel,
                        click_labels=click_labels,
                    )
                challenge_proxy = proxy_server
                challenge_url = landed_url
                challenge_kind = _page_category(landed_url)
                break
            except BrowserRegionUnavailable:
                raise
            except (BrowserReadError, TimeoutError) as exc:
                if getattr(exc, "failure_kind", None) in {"login_required", "source_blocked"}:
                    raise
                last_error = exc
            finally:
                context.close()
        else:
            if egress_title is not None:
                # Every egress Envoy has was refused. Which refusal it was is
                # decided by the page's own address: a sign-in route is the
                # site's redirect, not its network risk control, and telling
                # the reader to change networks for it sends them the wrong way.
                login_landing = bool(egress_url) and _looks_like_login_route(egress_url)
                safe_url = _redacted(egress_url) if egress_url else None
                kind = "login_page" if login_landing else egress_kind
                if login_landing:
                    raise BrowserChallengeRequired(
                        "The site redirected this link to its own sign-in page "
                        f"({safe_url}), so there was no content to read",
                        final_url=safe_url,
                        page_kind=kind,
                        failure_kind="login_required",
                    )
                # Risk control is an egress problem, so it must not become
                # `challenge_required` and ask for a sign-in the page never
                # requested.
                raise BrowserReadError(
                    "The site refused every route Envoy tried with its network "
                    f"risk control ({egress_title}); retry from another network",
                    final_url=safe_url,
                    page_kind=kind,
                    failure_kind="source_blocked",
                )
            if last_error is not None:
                raise last_error
            raise BrowserReadError("The page could not be opened")

        if time.monotonic() >= deadline:
            raise BrowserReadError("Browser access challenge exceeded the work-time budget")

        if not _visible_browser_allowed(allow_visible):
            safe_url = _redacted(challenge_url) if challenge_url else None
            raise BrowserChallengeRequired(
                "The page blocks isolated headless reading with login or "
                "security verification; Envoy does not open a window from a "
                "non-interactive session. Run the read yourself in a terminal "
                "with visible browser mode enabled, or import cookies.",
                final_url=safe_url,
                page_kind=challenge_kind,
                failure_kind="login_required",
            )

        context = launch(headless=False, proxy_server=challenge_proxy)
        try:
            page = work_page(context)
            _navigate(
                context,
                page,
                source_url,
                dns_cache,
                max(1000, int((deadline - time.monotonic()) * 1000)),
            )
            if on_user_action:
                on_user_action(str(page.url or source_url))
            else:
                print(
                    "Envoy opened its isolated browser. Complete the page's normal "
                    "login or verification action there; Envoy will resume automatically.",
                    file=sys.stderr,
                    flush=True,
                )

            while time.monotonic() < deadline:
                page.wait_for_timeout(500)
                # Once handed over, never click, scroll, dismiss or capture a different page.
                if page.url != source_url:
                    continue
                title, text, challenge = _page_state(page)
                if page.url != source_url:
                    continue
                _check_tiktok_region(source_url, text)
                if not challenge and len(text) >= 20:
                    result = _capture(page, source_url, observed=(title, text))
                    if result.url == source_url:
                        return result
            safe_url = _redacted(challenge_url) if challenge_url else None
            raise BrowserChallengeRequired(
                "The visible page still requires login or security verification; "
                "complete it in Envoy's browser and retry the link",
                final_url=safe_url,
                page_kind=challenge_kind,
                failure_kind="login_required",
            )
        finally:
            context.close()


def _install_media_capture(page) -> None:
    captured: list[str] = []
    setattr(page, "_envoy_media_urls", captured)

    def on_response(response) -> None:
        try:
            content_type = str(response.headers.get("content-type") or "").lower()
            url = str(response.url or "")
        except Exception:
            return
        if (
            content_type.startswith("video/")
            or "mpegurl" in content_type
            or "dash" in content_type
            or re.search(r"\.(mp4|webm|m3u8|mpd|mov|m4v|ogv)(?:[?#]|$)", url, re.I)
        ):
            if url not in captured:
                captured.append(url)

    try:
        page.on("response", on_response)
    except Exception:
        pass


_COOKIE_HEADER_CACHE: dict[str, str] = {}
_COOKIE_ROW_CACHE: dict[str, list[dict]] = {}


def _profile_cookie_matches(domain: str, host: str) -> bool:
    value = str(domain or "").strip().lower().lstrip(".")
    return bool(value) and (host == value or host.endswith("." + value))


def profile_cookie_rows(host: str) -> list[dict]:
    """The cookies Envoy's own profile holds for one host, as cookie dicts.

    The in-chat sign-in is the only writer of this profile: the user scans a
    code, the session lands here, and every later leg that needs it -- the page
    fetch, the isolated browser, yt-dlp's cookie jar -- asks this function
    instead of keeping a stale second copy. A profile that will not open (or
    has no session) is an empty answer, never an error.

    Only cookies already scoped to the requested host are returned, so a
    session for one site is never handed to another.
    """

    key = str(host or "").strip().lower()
    if not key:
        return []
    if key in _COOKIE_ROW_CACHE:
        return _COOKIE_ROW_CACHE[key]
    rows: list[dict] = []
    profile = browser_profile_dir(create=False)
    if profile.is_dir():
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return []
        try:
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    str(profile),
                    headless=True,
                    args=["--disable-dev-shm-usage", "--no-proxy-server"],
                )
                try:
                    rows = [
                        dict(item)
                        for item in context.cookies()
                        if item.get("value") and _profile_cookie_matches(item.get("domain"), key)
                    ]
                finally:
                    context.close()
        except Exception:  # noqa: BLE001 - a profile that will not open is no session
            rows = []
    _COOKIE_ROW_CACHE[key] = rows
    return rows


def profile_cookie_header(url: str) -> str:
    """The Cookie header Envoy's own profile holds for one complete URL.

    The cache key excludes query and userinfo but retains scheme and path: a
    Secure or path-scoped session must never be reused on the wrong endpoint.
    """

    parts = urlparse(str(url or "").strip())
    host = (parts.hostname or "").lower()
    if not host:
        return ""
    key = f"{parts.scheme.lower()}://{host}{parts.path or '/'}"
    if key in _COOKIE_HEADER_CACHE:
        return _COOKIE_HEADER_CACHE[key]
    from .cookies import cookie_matches_url

    selected = []
    for item in profile_cookie_rows(host):
        if not item.get("name"):
            continue
        try:
            if cookie_matches_url(item, url):
                selected.append(item)
        except Exception:  # noqa: BLE001 - an invalid scope is never an allowance
            continue
    header = "; ".join(f"{item['name']}={item['value']}" for item in selected)
    _COOKIE_HEADER_CACHE[key] = header
    return header


def reset_profile_cookie_cache() -> None:
    """Forget cached profile cookies after a sign-in changed them."""

    _COOKIE_HEADER_CACHE.clear()
    _COOKIE_ROW_CACHE.clear()
