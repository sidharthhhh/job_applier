"""
naukri/tools/save_session.py
One-time interactive manual login for Naukri.com.
Saves session cookies to naukri/session/naukri_cookies.json for automated runs.

Usage:
    python naukri/tools/save_session.py
    python naukri/tools/save_session.py --profile sidharth
"""

import argparse
import sys
import time

from playwright.sync_api import sync_playwright
from naukri.session.session_manager import save_cookies, session_file, USER_AGENT
from naukri.config import NaukriConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def login_interactively():
    print("=" * 60)
    print("🔑 NAUKRI.COM MANUAL LOGIN & SESSION SAVER")
    print("=" * 60)
    print("1. A visible Chrome browser will open at the Naukri login page.")
    print("2. Enter your Email / Mobile and Password / OTP to log in.")
    print("3. Once you reach your homepage or profile dashboard, your")
    print("   session cookies will be saved automatically.")
    print("=" * 60)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--window-size=1366,768",
            ]
        )
        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1366, "height": 768},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
        )

        # Anti-detection script
        context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.navigator.chrome = { runtime: {} };
        """)

        page = context.new_page()

        print("\n[Naukri] Opening Naukri login page...")
        page.goto("https://www.naukri.com/nlogin/login", wait_until="load", timeout=45000)

        # Pre-fill email/password if available in .env
        try:
            if NaukriConfig.EMAIL:
                email_input = page.query_selector("input#usernameField, input[placeholder*='Email']")
                if email_input:
                    email_input.fill(NaukriConfig.EMAIL)
                    print(f"[Naukri] Pre-filled email from .env: {NaukriConfig.EMAIL}")
            if NaukriConfig.PASSWORD:
                pwd_input = page.query_selector("input#passwordField, input[type='password']")
                if pwd_input:
                    pwd_input.fill(NaukriConfig.PASSWORD)
                    print("[Naukri] Pre-filled password from .env")
        except Exception:
            pass

        print("\n👉 Please complete login in the browser window now (enter OTP if prompted)...")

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
                        print("\n⚠️  Browser window was closed before login completed.")
                    break

            if _has_auth_cookie() and "login" not in (page.url or "").lower():
                logged_in = True
                break

            time.sleep(2)

        if logged_in:
            time.sleep(3)  # Let post-login cookies settle
            save_cookies(context, session_file())
            print("\n" + "=" * 60)
            print("🎉 SUCCESS: Naukri login detected and session cookies saved!")
            print(f"📁 Cookie file: {session_file()}")
            print("You can now run: python main.py --naukri" + (f" --profile {NaukriConfig.PROFILE_NAME}" if NaukriConfig.PROFILE_NAME != "default" else ""))
            print("=" * 60)
        else:
            print("\n❌ Login timed out (5 minutes). Please try running again.")

        try:
            browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Naukri manual login & session saver")
    parser.add_argument("--profile", type=str, default=None, help="Profile name under profiles/<name>/")
    args = parser.parse_args()
    NaukriConfig.load(args.profile)
    login_interactively()
