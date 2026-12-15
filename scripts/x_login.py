"""
scripts/x_login.py
─────────────────────────────────────────────────────────────
Save the X login for the X Radar bot, once per profile. Use a SEPARATE X account, not your main one.

  python scripts/x_login.py --profile NAME            # a window opens: log in, the script sees it by itself
  python scripts/x_login.py --profile NAME --check    # is the saved login still good? (its window, no waiting)
  python scripts/x_login.py --profile NAME --open     # open the bot's X account in a window; close it when done
  python scripts/x_login.py --profile NAME --switch   # use another X account: the old login is set aside

The login lives in session/<profile>/x_chrome_profile (+ a backup copy in session/<profile>/x_cookies.json).
If X shows a captcha or "unusual activity" page, you deal with it in the window: the bot never does.
─────────────────────────────────────────────────────────────
"""

from __future__ import annotations

import argparse
import sys
import time

from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)
OPEN_POLL_SECONDS = 1.0
SAVE_EVERY_SECONDS = 15.0


def check() -> int:
    """0 when the saved login is good, 1 otherwise. Never waits. The window shows (hidden with X_HEADLESS=true or
    NON_INTERACTIVE=true)."""
    from playwright.sync_api import sync_playwright

    from personal.x.config import XConfig
    from personal.x.scraper import session_manager as xs

    hidden = XConfig.load().HEADLESS or Config.is_non_interactive()
    with sync_playwright() as p:
        context, page = xs._open(p, hidden)
        try:
            if not xs.has_login_cookie(context):
                xs.load_cookies(context)
            state, reason = xs._check(page)
            if state == "in":
                handle = xs.current_handle(page)
                xs.save_cookies(context)
                log.info(f"✅ Logged in to X{(' as ' + handle) if handle else ''} (profile {Config.PROFILE_NAME}).")
                return 0
            if state == "blocked":
                log.warning(f"⚠️  {reason}. Run {xs.login_command()} and deal with it in the window.")
            else:
                log.warning(f"❌ Not logged in to X ({state}). Run {xs.login_command()} to log in.")
            return 1
        finally:
            context.close()


def open_window() -> int:
    """
    The bot's X account in a visible window, to look at it or use it by hand (scroll, post, fix a setting). It stays
    open until you close it (or press Ctrl+C here). The login is saved while it is open. The bot does nothing in it.
    """
    from playwright.sync_api import sync_playwright

    from personal.x.scraper import session_manager as xs

    with sync_playwright() as p:
        context, page = xs._open(p, False)
        closed = {"yes": False}
        context.on("close", lambda *_a: closed.update(yes=True))
        try:
            if not xs.has_login_cookie(context):
                xs.load_cookies(context)
            state, reason = xs._check(page)
            if state == "in":
                handle = xs.current_handle(page)
                xs.save_cookies(context)
                log.info(f"✅ Logged in to X{(' as ' + handle) if handle else ''} (profile {Config.PROFILE_NAME}).")
                banner = "X Radar's account (the bot does nothing here) — close this window when you're done"
            elif state == "blocked":
                log.warning(f"⚠️  {reason}. Deal with it in the window: the bot never solves it.")
                banner = f"⚠️ {reason} — deal with it here yourself, then close the window"
            else:
                log.warning("Not logged in to X: log in with your SEPARATE X account in the window.")
                xs.resilient_goto(page, xs.LOGIN_URL, timeout_ms=45000, tag=xs.TAG)
                banner = "LOG IN HERE with your SEPARATE X account — close the window when you're done"
            xs._show_banner(page, banner)
            try:
                page.bring_to_front()
            except Exception:
                pass
            log.info("The window stays open. Close it (or press Ctrl+C here) when you're done.")
            last_save = time.monotonic()
            logged_in = state == "in"
            try:
                while not closed["yes"]:
                    pages = [pg for pg in context.pages if not pg.is_closed()]
                    if not pages:
                        break
                    if time.monotonic() - last_save >= SAVE_EVERY_SECONDS:
                        logged_in = _save_quietly(xs, context) or logged_in
                        last_save = time.monotonic()
                    time.sleep(OPEN_POLL_SECONDS)
            except KeyboardInterrupt:
                pass
            if not closed["yes"]:
                logged_in = _save_quietly(xs, context) or logged_in
            log.info("Window closed." + ("" if logged_in else
                                         f" No X login seen: run {xs.login_command()} to log in."))
            return 0
        finally:
            if not closed["yes"]:
                try:
                    context.close()
                except Exception:
                    pass


def _save_quietly(xs, context) -> bool:
    """Keep the backup copy of the login fresh while the window is open. True when logged in."""
    try:
        if xs.has_login_cookie(context):
            xs.save_cookies(context)
            return True
    except Exception:
        pass
    return False


def login(switch: bool = False) -> int:
    from playwright.sync_api import sync_playwright

    from personal.x.scraper import session_manager as xs

    if switch:
        for path in (Config.get_x_chrome_profile_dir(), Config.get_x_cookie_file()):
            moved = xs.set_aside(path)
            if moved:
                log.info(f"Old X login set aside (not deleted) → {moved}")

    with sync_playwright() as p:
        context, page = xs._open(p, False)
        try:
            if not xs.has_login_cookie(context):
                xs.load_cookies(context)
            state, reason = xs._check(page)
            if state != "in":
                if state == "blocked":
                    log.warning(f"⚠️  {reason}. Deal with it in the browser window: the bot never solves it.")
                    ok = xs.wait_for_you(context, page, "", f"⚠️ {reason} — deal with it here, the script waits")
                else:
                    log.info("Log in to your SEPARATE X account in the browser window that opened.")
                    log.info("Finish any code or check X asks for. This terminal sees the login by itself.")
                    ok = xs.wait_for_you(context, page, xs.LOGIN_URL,
                                         "LOG IN HERE with your SEPARATE X account — the script waits")
                if not ok:
                    log.warning(f"❌ No X login saved. Run {xs.login_command()} again when you are ready.")
                    return 1
                xs.human_pause(1.0, 2.0)
            handle = xs.current_handle(page)
            xs.save_cookies(context)
            log.info(f"\n✅ X login saved{(' for ' + handle) if handle else ''} (profile {Config.PROFILE_NAME}).")
            log.info(f"   Browser folder: {Config.get_x_chrome_profile_dir()}")
            if state == "in":
                log.info(f"   It was already logged in. Wrong account? Run {xs.login_command()} --switch")
            return 0
        finally:
            context.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save the X login for the X Radar bot (a separate X account)")
    parser.add_argument("--profile", type=str, default=None, help="Profile name (e.g., devops)")
    parser.add_argument("--check", action="store_true", help="only check the saved login (no waiting)")
    parser.add_argument("--switch", action="store_true", help="use another X account: set the old login aside")
    parser.add_argument("--open", "--show", dest="open", action="store_true",
                        help="open the bot's X account in a visible window; it stays open until you close it")
    args = parser.parse_args(argv)
    if sum((args.check, args.switch, args.open)) > 1:
        parser.error("use only one of --check, --switch and --open")
    if args.profile:
        Config.load(args.profile)
    if not args.check and Config.is_non_interactive():                # --open and logging in need you
        log.warning("❌ Logging in needs a browser window and you at the keyboard (NON_INTERACTIVE=true here). "
                    "Run this on your PC; session/ is kept for the container.")
        return 1

    from engine.core.run_lock import hold_run_lock
    hold_run_lock("x", Config.PROFILE_NAME)         # its browser folder can't be open in a running X run

    log.info("=" * 55)
    log.info(f"  X login (profile: {Config.PROFILE_NAME})")
    log.info("=" * 55)
    if args.open:
        return open_window()
    return check() if args.check else login(switch=args.switch)


if __name__ == "__main__":
    sys.exit(main())
