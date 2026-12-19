# -*- coding: utf-8 -*-
"""Check whether the dedicated Edge profile holds a signed-in Douyin session.

Prints one JSON line: {"profile", "exists", "logged_in", "cookie_count",
"has_sessionid", "has_sid_tt", "error"}.
"""
import json
import os
import sys
from pathlib import Path


def profile_path():
    env = os.environ.get("DOUYIN_EDGE_PROFILE")
    if env:
        return env
    tools = os.environ.get("DOUYIN_TOOLS_DIR", "")
    return os.path.join(tools, "edge-profile") if tools else ""


def main():
    profile = profile_path()
    out = {
        "profile": profile,
        "exists": bool(profile) and os.path.isdir(profile),
        "logged_in": False,
        "cookie_count": 0,
        "has_sessionid": False,
        "has_sid_tt": False,
        "error": None,
    }
    if not out["exists"]:
        print(json.dumps(out, ensure_ascii=False))
        return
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
                cookies = ctx.cookies()
                dy = [c for c in cookies if "douyin" in (c.get("domain") or "")]
                names = {c.get("name") for c in dy}
                out["cookie_count"] = len(dy)
                out["has_sessionid"] = bool({"sessionid", "sessionid_ss"} & names)
                out["has_sid_tt"] = "sid_tt" in names
                out["logged_in"] = bool(out["has_sessionid"] and out["has_sid_tt"])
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
