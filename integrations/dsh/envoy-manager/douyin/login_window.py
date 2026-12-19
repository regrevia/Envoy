# -*- coding: utf-8 -*-
"""Open a visible Edge window on the dedicated profile so the user can sign in
to Douyin (QR / password). The window stays open until a session cookie shows
up, the user closes it, or the timeout (DOUYIN_LOGIN_TIMEOUT_SECONDS, default
600) expires. Prints simple status lines the host can read from stdout.
"""
import os
import sys
import time


def profile_path():
    env = os.environ.get("DOUYIN_EDGE_PROFILE")
    if env:
        return env
    tools = os.environ.get("DOUYIN_TOOLS_DIR", "")
    return os.path.join(tools, "edge-profile") if tools else ""


def main():
    profile = profile_path()
    if not profile or not os.path.isdir(profile):
        print("NO_PROFILE", flush=True)
        sys.exit(2)
    timeout = float(os.environ.get("DOUYIN_LOGIN_TIMEOUT_SECONDS") or 600)
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            profile,
            channel="msedge",
            headless=False,
            viewport={"width": 1366, "height": 900},
            ignore_default_args=["--enable-automation"],
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=60000)
            except Exception as e:
                print("goto warn: %s: %s" % (type(e).__name__, str(e)[:160]), flush=True)
            print("WINDOW_OPEN", page.url, flush=True)

            deadline = time.time() + timeout
            signed = False
            while time.time() < deadline:
                time.sleep(2.0)
                try:
                    if not ctx.pages:
                        print("WINDOW_CLOSED", flush=True)
                        break
                    names = {
                        c.get("name")
                        for c in ctx.cookies()
                        if "douyin" in (c.get("domain") or "")
                    }
                    if {"sessionid", "sessionid_ss"} & names:
                        print("SIGNED_IN", flush=True)
                        signed = True
                        break
                except Exception as e:
                    print("loop warn: %s: %s" % (type(e).__name__, str(e)[:120]), flush=True)
                    break
            if signed:
                time.sleep(4.0)
                print("LOGIN_OK_CLOSING", flush=True)
            else:
                print("NO_LOGIN", flush=True)
        finally:
            try:
                ctx.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
