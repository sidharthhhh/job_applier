"""
scripts/linkedin_login.py
─────────────────────────────────────────────────────────────
BACKUP LOGIN METHOD — Use this if the main pipeline login needs manual help.

How to use:
  1. Run this script:
        python scripts/linkedin_login.py [--profile NAME]
  2. Login to LinkedIn in the Playwright Chrome window that opens
  3. Make sure you can see your LinkedIn feed, then press ENTER in the terminal
  4. Cookies are saved to session/cookies.json
  5. Then run: python main.py  (login will be skipped automatically!)
─────────────────────────────────────────────────────────────
"""

import argparse
import json
import os
import sys
from typing import Any

from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)


def export_via_playwright() -> bool:
    """
    Open Playwright with persistent Chrome profile, login once,
    and capture cookies into the active profile's session directory.
    """
    session_dir = Config.get_session_dir()
    cookie_file = Config.get_cookie_file()
    profile_dir = Config.get_chrome_profile_dir()

    log.info("\n" + "=" * 55)
    log.info(f"COOKIE EXPORT VIA PLAYWRIGHT ({Config.PROFILE_NAME})")
    log.info("=" * 55)
    log.info("This will open a Chrome window.")
    log.info("Login to LinkedIn, then come back here and press ENTER.")
    log.info("=" * 55 + "\n")

    try:
        from playwright.sync_api import sync_playwright

        os.makedirs(session_dir, exist_ok=True)
        os.makedirs(profile_dir, exist_ok=True)

        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": profile_dir,
                "headless": False,
                "args": ["--disable-blink-features=AutomationControlled", "--start-maximized"],
                "viewport": {"width": 1440, "height": 900},
                "locale": "en-US",
                "timezone_id": "Asia/Kolkata",
            }
            try:
                context = p.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
                log.info("[✓] Using persistent real Chrome profile")
            except Exception:
                context = p.chromium.launch_persistent_context(**launch_kwargs)
                log.info("[!] Using persistent Chromium profile (Chrome not found)")

            context.add_init_script("Object.defineProperty(navigator, 'webdriver', { get: () => undefined, configurable: true });")
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")

            # Inject banner
            try:
                page.evaluate("""
                    const b = document.createElement('div');
                    b.style.cssText = 'position:fixed;top:0;left:0;width:100%;background:#006400;color:white;' +
                                      'font-size:18px;font-weight:bold;text-align:center;padding:12px;z-index:999999;';
                    b.textContent = '✅ LOGIN HERE — Cookie Export Tool — Login then press ENTER in terminal';
                    document.body.prepend(b);
                """)
            except Exception:
                pass

            log.info("\nBrowser opened. Login to LinkedIn in that window.")
            log.info("Once on your LinkedIn FEED, press ENTER here.\n")
            input("Press ENTER after you see your LinkedIn feed → ")

            # Save cookies
            cookies = context.cookies()
            linkedin_cookies = [c for c in cookies if "linkedin" in c.get("domain", "")]

            if not linkedin_cookies:
                log.warning("❌ No LinkedIn cookies found. Make sure you logged in.")
                context.close()
                return False

            with open(cookie_file, "w", encoding="utf-8") as f:
                json.dump(linkedin_cookies, f, indent=2)

            context.close()
            log.info(f"\n✅ {len(linkedin_cookies)} LinkedIn cookies saved to:")
            log.info(f"   {cookie_file} (+ persistent profile: {profile_dir})")
            profile_flag = f" --profile {Config.PROFILE_NAME}" if Config.PROFILE_NAME != "default" else ""
            log.info(f"\n✅ Now run: python main.py{profile_flag}")
            log.info("   Login step will be skipped automatically!")
            return True

    except Exception as e:
        log.warning(f"❌ Error: {e}")
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="LinkedIn Cookie Export Tool")
    parser.add_argument("--profile", type=str, default=None, help="Profile name (e.g., devops)")
    args = parser.parse_args()
    if args.profile:
        Config.load(args.profile)
    from engine.core.run_lock import hold_run_lock
    hold_run_lock("linkedin", Config.PROFILE_NAME)     # its Chrome profile can't be open in a running LinkedIn run

    log.info("=" * 55)
    log.info(f"  LinkedIn Cookie Export Tool (profile: {Config.PROFILE_NAME})")
    log.info("  Backup login method for job_applier")
    log.info("=" * 55)

    success = export_via_playwright()
    if not success:
        log.warning("\n❌ Export failed. Please try running main.py directly.")
        sys.exit(1)
