# -*- coding: utf-8 -*-
"""Shared Playwright browser launcher for the Douyin scripts.

Browser selection comes from DOUYIN_BROWSER_CHANNEL:
  msedge (default) -> system Microsoft Edge (Playwright channel "msedge")
  chrome           -> system Google Chrome (Playwright channel "chrome")
  chromium         -> Playwright's bundled Chromium (no channel argument)

Profile dir comes from DOUYIN_BROWSER_PROFILE, falling back to the legacy
DOUYIN_EDGE_PROFILE and then DOUYIN_TOOLS_DIR/edge-profile.
"""
import os


def browser_channel():
    raw = (os.environ.get("DOUYIN_BROWSER_CHANNEL") or "").strip().lower()
    if raw in ("chromium", "bundled", "playwright"):
        return None
    if raw in ("chrome", "google-chrome", "googlechrome"):
        return "chrome"
    # msedge / edge / empty keep the historical default
    return "msedge"


def profile_path():
    env = (os.environ.get("DOUYIN_BROWSER_PROFILE") or os.environ.get("DOUYIN_EDGE_PROFILE") or "").strip()
    if env:
        return env
    tools = os.environ.get("DOUYIN_TOOLS_DIR", "")
    return os.path.join(tools, "edge-profile") if tools else ""


def launch_persistent(p, profile, *, headless, viewport=None, maximized=False):
    args = ["--disable-blink-features=AutomationControlled"]
    if maximized:
        args.append("--start-maximized")
    kwargs = {
        "headless": headless,
        "ignore_default_args": ["--enable-automation"],
        "args": args,
    }
    if viewport:
        kwargs["viewport"] = viewport
    channel = browser_channel()
    if channel:
        kwargs["channel"] = channel
    return p.chromium.launch_persistent_context(profile, **kwargs)
