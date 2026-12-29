# -*- coding: utf-8 -*-
"""Clear cookies from the dedicated browser profile (used for Douyin only)."""
import json

from browser_ctx import launch_persistent, profile_path


def main():
    profile = profile_path()
    out = {"ok": False, "cookie_count_after": 0, "error": None}
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            ctx = launch_persistent(p, profile, headless=True)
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
