# -*- coding: utf-8 -*-
"""Inject Playwright-style cookies (JSON list) into the dedicated Edge profile.

Usage: python inject_cookies.py <cookies.json>
Prints one JSON line with only counts/flags (never cookie values).
"""
import json
import os
import sys


def profile_path():
    env = os.environ.get("DOUYIN_EDGE_PROFILE")
    if env:
        return env
    tools = os.environ.get("DOUYIN_TOOLS_DIR", "")
    return os.path.join(tools, "edge-profile") if tools else ""


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else ""
    profile = profile_path()
    out = {"ok": False, "added": 0, "cookie_count": 0, "has_sessionid": False, "error": None}
    if not path or not os.path.isfile(path):
        out["error"] = "cookies json not found"
        print(json.dumps(out, ensure_ascii=False))
        return
    try:
        cookies = json.loads(open(path, encoding="utf-8").read())
        if not isinstance(cookies, list):
            raise ValueError("cookies json must be a list")
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                profile,
                channel="msedge",
                headless=True,
                ignore_default_args=["--enable-automation"],
                args=["--disable-blink-features=AutomationControlled"],
            )
            try:
                ctx.add_cookies(cookies)
                after = ctx.cookies()
                dy = [c for c in after if "douyin" in (c.get("domain") or "")]
                names = {c.get("name") for c in dy}
                out["ok"] = True
                out["added"] = len(cookies)
                out["cookie_count"] = len(dy)
                out["has_sessionid"] = bool({"sessionid", "sessionid_ss"} & names)
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    except Exception as e:
        out["error"] = "%s: %s" % (type(e).__name__, e)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
