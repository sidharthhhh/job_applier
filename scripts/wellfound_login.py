"""
scripts/wellfound_login.py
────────────────────────────────────────────────────────
Log in to Wellfound and save the session for a profile.

The Wellfound pipeline does this by itself when a run needs a login; this script is for logging in ahead of
time (e.g. before a Docker / cron run, which can't wait for you).

A browser window opens. When the profile's saved session is still logged in, it says so. Otherwise it sends
WELLFOUND_EMAIL / WELLFOUND_PASSWORD from the profile's settings and waits for you to finish in the window
(a captcha, an email code, Google sign-in). The cookies are saved to session/wellfound/.

Usage:
    python scripts/wellfound_login.py --profile <name>
────────────────────────────────────────────────────────
"""

import argparse
import sys

from engine.core.log import get_logger
from personal.wellfound.config import WellfoundConfig
from personal.wellfound.session.session_manager import (
    WellfoundLoginError,
    get_authenticated_browser,
    get_target_save_file,
)

log = get_logger(__name__)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Log in to Wellfound and save the session for a profile")
    parser.add_argument("--profile", type=str, default="default",
                        help="Profile name (profiles/<name>/profile.env); default = the root .env person")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        WellfoundConfig.load(args.profile)
    except ValueError as e:                     # unknown --profile: the message lists the ones that exist
        log.info(f"\n{e}")
        return 1
    profile = WellfoundConfig.PROFILE_NAME
    from engine.core.run_lock import hold_run_lock
    hold_run_lock("wellfound", profile)                         # not while a Wellfound run uses this login
    log.info(f"\n[Wellfound Login] Profile '{profile}' → {get_target_save_file(profile)}")
    try:
        playwright, browser, _context, _page = get_authenticated_browser(
            WellfoundConfig.EMAIL, WellfoundConfig.PASSWORD, headless=False, profile=profile)
    except WellfoundLoginError as e:
        log.warning(f"\n[Wellfound Login] ❌ {e}")
        return 1
    browser.close()
    playwright.stop()
    run = "python main.py --wellfound" + (f" --profile {profile}" if profile != "default" else "")
    log.info(f"\n[Wellfound Login] ✅ Session saved. Next runs start logged in: {run}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
