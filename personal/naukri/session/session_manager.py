"""
personal/naukri/session/session_manager.py
Manages Playwright browser sessions and cookie persistence for Naukri.com.
"""

import os
import sys
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, Playwright, Browser, BrowserContext, Page

from engine.core.paths import data_path

from engine.core.log import get_logger

log = get_logger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# All saved logins live in session/ (LinkedIn, session/naukri/, session/wellfound/).
# NAUKRI_SESSION_DIR lets Docker keep cookies on a mounted volume instead.
SESSION_DIR = Path(os.environ.get("NAUKRI_SESSION_DIR") or data_path("session", "naukri"))
SESSION_FILE = SESSION_DIR / "naukri_cookies.json"  # default profile


def session_file(profile: str | None = None) -> Path:
    """Cookie file for a profile: naukri_cookies.json (default) or naukri_cookies_<profile>.json."""
    if profile is None:
        try:
            from personal.naukri.config import NaukriConfig
            profile = NaukriConfig.PROFILE_NAME
        except Exception:
            profile = "default"
    if not profile or profile == "default":
        return SESSION_FILE
    return SESSION_DIR / f"naukri_cookies_{profile}.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)


def save_cookies(context: BrowserContext, path: Path | None = None) -> None:
    """Save browser context cookies to JSON."""
    path = path or session_file()
    cookies = context.cookies()
    path.parent.mkdir(parents=True, exist_ok=True)      # a new data folder has no session/naukri/ yet
    path.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
    log.info(f"[Naukri Session] 💾 Saved {len(cookies)} cookies to {path.name}")


def load_cookies(context: BrowserContext, path: Path | None = None) -> bool:
    """Load cookies into context. Returns True if file existed."""
    path = path or session_file()
    if not path.exists():
        return False
    try:
        cookies = json.loads(path.read_text(encoding="utf-8"))
        if cookies:
            context.add_cookies(cookies)
            log.info(f"[Naukri Session] ✅ Loaded {len(cookies)} cookies from {path.name}")
            return True
    except Exception as e:
        log.warning(f"[Naukri Session] ⚠️  Could not load cookies: {e}")
    return False


def is_authenticated(page: Page) -> bool:
    """Check if the current session on Naukri is authenticated."""
    try:
        page.goto("https://www.naukri.com/mnjuser/homepage", wait_until="load", timeout=30000)
        # Check for profile name or logout or dashboard elements
        selector = page.wait_for_selector(
            ".user-name, [class*='user-info'], a[href*='/mnjuser/profile'], .nI-gNb-drawer",
            timeout=8000
        )
        return selector is not None
    except Exception:
        # Check if URL redirected to login
        return "login" not in page.url.lower() and "nlogin" not in page.url.lower()


def get_authenticated_browser(headless: bool = False) -> tuple[Playwright, Browser, BrowserContext, Page]:
    """
    Launch Chromium / Google Chrome with stealth headers and restored cookies.
    Defaults to headless=False because Naukri's Akamai Bot Manager intercepts headless requests with 403.
    Returns: (playwright, browser, context, page)
    """
    p = sync_playwright().start()
    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--window-size=1366,768",
    ]
    from engine.browser.choice import launch_browser, lighten

    browser, _label = launch_browser(p, tag="[Naukri Session]", headless=headless, args=launch_args)

    context = browser.new_context(
        user_agent=USER_AGENT,
        viewport={"width": 1366, "height": 768},
        locale="en-IN",
        timezone_id="Asia/Kolkata",
        extra_http_headers={
            "accept-language": "en-IN,en;q=0.9",
        }
    )
    lighten(context, tag="[Naukri Session]")        # BROWSER_BLOCK_IMAGES=true: no images or video

    # Anti-detection script
    context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        window.navigator.chrome = { runtime: {} };
    """)

    # Try loading existing session
    has_cookies = load_cookies(context)
    page = context.new_page()

    if has_cookies:
        log.info("[Naukri Session] ✅ Session initialized via saved cookies")
    else:
        log.info("[Naukri Session] ℹ️  No saved session found. Please run 'python scripts/naukri_login.py --profile <name>' first.")

    return p, browser, context, page
