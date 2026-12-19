# -*- coding: utf-8 -*-
"""Clear cookies from the dedicated Edge profile (used for Douyin only)."""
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
    profile = profile_path()
    out = {"ok": False, "cookie_count_after": 0, "error": None}
    try:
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
                ctx.clear_cookies()
                dy = [c for c in ctx.cookies() if "douyin" in (c.get("domain") or "")]
                out["cookie_count_after"] = len(dy)
                out["ok"] = True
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
