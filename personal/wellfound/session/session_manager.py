"""
personal/wellfound/session/session_manager.py
Session management for Wellfound.
Handles cookie saving/loading and authentication.
"""

import json
import os
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

from engine.core.config import data_path

from engine.core.log import get_logger

log = get_logger(__name__)

# WELLFOUND_SESSION_DIR lets Docker keep cookies on a mounted volume (default: wellfound/session/ in your data folder)
SESSION_DIR = Path(os.environ.get("WELLFOUND_SESSION_DIR") or data_path("wellfound", "session"))
SESSION_FILE = SESSION_DIR / "wf_cookies.json"
LOGIN_URL = "https://wellfound.com/login"
JOBS_URL = "https://wellfound.com/jobs"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def get_session_file(profile: str = "default") -> Path:
    """Find the best matching cookie file for the active profile."""
    prof = (profile or "default").strip().lower()
    if prof not in ("default", ""):
        # Check profile-specific session in wellfound/session/
        p_file = SESSION_DIR / f"wf_cookies_{prof}.json"
        if p_file.exists():
            return p_file
        # Check session/<profile>/wf_cookies.json
        root_prof_file = Path(data_path("session", prof, "wf_cookies.json"))
        if root_prof_file.exists():
            return root_prof_file
    # Fallback to default wf_cookies.json
    return SESSION_FILE


def get_target_save_file(profile: str = "default") -> Path:
    """Determine where to save newly acquired session cookies."""
    prof = (profile or "default").strip().lower()
    if prof not in ("default", ""):
        return SESSION_DIR / f"wf_cookies_{prof}.json"
    return SESSION_FILE


def get_authenticated_browser(email: str = "", password: str = "", headless: bool = True, profile: str = "default"):
    """
    Launches browser and authenticates with Wellfound.
    Supports profile-isolated session cookies (e.g. devops, analyst).
    Returns: (playwright, browser, context, page)
    """
    session_file = get_session_file(profile)
    save_file = get_target_save_file(profile)

    playwright = sync_playwright().start()

    browser = playwright.chromium.launch(
        headless=headless,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
        ],
    )

    context = browser.new_context(
        user_agent=USER_AGENT,
        viewport={"width": 1366, "height": 768},
        locale="en-US",
        timezone_id="Asia/Kolkata",
    )

    context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        window.chrome = { runtime: {} };
    """)

    # 1. Try saved cookies
    if session_file.exists():
        try:
            cookies = json.loads(session_file.read_text())
            context.add_cookies(cookies)
            log.info(f"[Wellfound Session] Loaded {len(cookies)} saved cookies from {session_file.name} (profile: {profile})")
        except Exception as e:
            log.warning(f"[Wellfound Session] ⚠️ Could not load cookies from {session_file.name}: {e}")

    page = context.new_page()

    # 2. Verify login by navigating to jobs page
    try:
        page.goto(JOBS_URL, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2)
        if "login" not in page.url.lower():
            log.info(f"[Wellfound Session] ✅ Authenticated via existing session ({session_file.name})!")
            return playwright, browser, context, page
    except Exception as e:
        log.warning(f"[Wellfound Session] ⚠️ Session check error: {e}")

    # 3. If not logged in and credentials provided, attempt automated login
    log.warning(f"[Wellfound Session] ⚠️ Not logged in or session expired for profile '{profile}'.")
    if email and password:
        log.info(f"[Wellfound Session] Attempting login with {email}...")
        try:
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
            time.sleep(2)
            page.fill('input[type="email"], input[name="user[email]"], #user_email', email)
            page.fill('input[type="password"], input[name="user[password]"], #user_password', password)
            page.click('button[type="submit"], input[type="submit"]')
            page.wait_for_load_state("domcontentloaded", timeout=30000)
            time.sleep(3)

            if "login" not in page.url.lower():
                cookies = context.cookies()
                save_file.parent.mkdir(parents=True, exist_ok=True)
                save_file.write_text(json.dumps(cookies, indent=2))
                log.info(f"[Wellfound Session] ✅ Logged in and saved {len(cookies)} cookies to {save_file.name}")
                return playwright, browser, context, page
        except Exception as err:
            log.info(f"[Wellfound Session] Automated login attempt error: {err}")

    # If headless is True and not logged in, warn user to run save_session.py
    if headless:
        prof_flag = f" --profile {profile}" if profile != "default" else ""
        log.warning(f"[Wellfound Session] ❌ Headless session not authenticated for profile '{profile}'.")
        log.info(f"[Wellfound Session] 💡 Tip: Run 'python scripts/wellfound_login.py{prof_flag}' in visible mode first.")

    return playwright, browser, context, page
