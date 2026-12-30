"""
scripts/naukri_login.py
One-time interactive manual login for Naukri.com.
Saves session cookies to session/naukri/ in your data folder for automated runs.

Usage:
    python scripts/naukri_login.py
    python scripts/naukri_login.py --profile <name>
"""

import argparse
import sys
import time

from playwright.sync_api import sync_playwright

from engine.core.log import get_logger
from personal.naukri.config import NaukriConfig
from personal.naukri.session.session_manager import USER_AGENT, save_cookies, session_file

log = get_logger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def login_interactively():
    log.info("=" * 60)
    log.info("🔑 NAUKRI.COM MANUAL LOGIN & SESSION SAVER")
    log.info("=" * 60)
    log.info("1. A visible Chrome browser will open at the Naukri login page.")
    log.info("2. Enter your Email / Mobile and Password / OTP to log in.")
    log.info("3. Once you reach your homepage or profile dashboard, your")
    log.info("   session cookies will be saved automatically.")
    log.info("=" * 60)

    with sync_playwright() as p:
        from engine.browser.choice import launch_browser

        browser, _label = launch_browser(p, tag="[Naukri login]", headless=False,
                                         args=["--disable-blink-features=AutomationControlled", "--start-maximized"])
        context = browser.new_context(
            user_agent=USER_AGENT,
            no_viewport=True,
            locale="en-IN",
            timezone_id="Asia/Kolkata",
        )

        # Anti-detection script
        context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.navigator.chrome = { runtime: {} };
        """)

        page = context.new_page()

        log.info("\n[Naukri] Opening Naukri login page...")
        page.goto("https://www.naukri.com/nlogin/login", wait_until="load", timeout=45000)

        # Pre-fill email/password if available in .env
        try:
            if NaukriConfig.EMAIL:
                email_input = page.query_selector("input#usernameField, input[placeholder*='Email']")
                if email_input:
                    email_input.fill(NaukriConfig.EMAIL)
                    log.info(f"[Naukri] Pre-filled email from .env: {NaukriConfig.EMAIL}")
            if NaukriConfig.PASSWORD:
                pwd_input = page.query_selector("input#passwordField, input[type='password']")
                if pwd_input:
                    pwd_input.fill(NaukriConfig.PASSWORD)
                    log.info("[Naukri] Pre-filled password from .env")
        except Exception:
            pass

        log.info("\n👉 Please complete login in the browser window now (enter OTP if prompted)...")

        # Actively poll for successful login
        logged_in = False
        start_time = time.time()
        max_wait = 300  # 5 minutes

        def _has_auth_cookie() -> bool:
            try:
                names = {c.get("name", "").lower() for c in context.cookies()}
            except Exception:
                return False
            return bool(names & {"nauk_at", "nauk_rt", "nauk_sid"})

        while time.time() - start_time < max_wait:
            try:
                current_url = page.url.lower()
                if "homepage" in current_url or "mnjuser" in current_url:
                    logged_in = True
                    break

                # Also check for profile avatar / dashboard elements
                profile_el = page.query_selector(".user-name, [class*='user-info'], a[href*='/mnjuser/profile'], .nI-gNb-drawer")
                if profile_el:
                    logged_in = True
                    break
            except Exception as e:
                # The page is mid-navigation (e.g. right after you click Login / submit OTP),
                # or the window was closed. Navigation errors are normal — just poll again.
                if "closed" in str(e).lower():
                    logged_in = _has_auth_cookie()
                    if not logged_in:
                        log.warning("\n⚠️  Browser window was closed before login completed.")
                    break

            if _has_auth_cookie() and "login" not in (page.url or "").lower():
                logged_in = True
                break

            time.sleep(2)

        if logged_in:
            time.sleep(3)  # Let post-login cookies settle
            save_cookies(context, session_file())
            log.info("\n" + "=" * 60)
            log.info("🎉 SUCCESS: Naukri login detected and session cookies saved!")
            log.info(f"📁 Cookie file: {session_file()}")
            profile_flag = f" --profile {NaukriConfig.PROFILE_NAME}" if NaukriConfig.PROFILE_NAME != "default" else ""
            log.info("You can now run: python main.py --naukri" + profile_flag)
            log.info("=" * 60)
        else:
            log.warning("\n❌ Login timed out (5 minutes). Please try running again.")

        try:
            browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Naukri manual login & session saver")
    parser.add_argument("--profile", type=str, default=None, help="Profile name under profiles/<name>/")
    args = parser.parse_args()
    NaukriConfig.load(args.profile)
    from engine.core.run_lock import hold_run_lock
    hold_run_lock("naukri", NaukriConfig.PROFILE_NAME)          # not while a Naukri run uses this login
    login_interactively()
