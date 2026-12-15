"""
engine/browser/chrome.py
The logged-in browser bots (LinkedIn, X) share one way to open Chrome and move around in it like a person:

  - open_persistent_context: a real Chrome profile folder that keeps the login, local storage and device tokens
    between runs, so the site does not see a new device every run. Falls back to Playwright's Chromium.
  - resilient_goto: navigate without failing on slow single-page-app assets.
  - human_pause: a random pause, like a person reading.

Nothing here solves or hides a captcha / bot check: a bot that meets one stops and asks you.
"""

from __future__ import annotations

import os
import random
import time
from typing import Any

from playwright.sync_api import BrowserContext, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from engine.core.log import get_logger

log = get_logger(__name__)

# Realistic Chrome versions (only used for the user agent of a headless browser)
CHROME_VERSIONS = [
    "131.0.0.0", "132.0.0.0", "133.0.0.0",
    "134.0.0.0", "135.0.0.0", "136.0.0.0",
]

VIEWPORTS = [
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1280, "height": 800},
    {"width": 1920, "height": 1080},
]

# Real Chrome already has authentic plugins, WebGL, CPU/RAM and languages; overriding those with made-up values
# is what bot checks look for. Only the automation flag is hidden.
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {
    get: () => undefined,
    configurable: true
});
"""

BROWSER_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--no-sandbox",
    "--disable-dev-shm-usage",
]


def get_random_user_agent() -> str:
    """A randomized but realistic Chrome user agent string."""
    version = random.choice(CHROME_VERSIONS)
    return (
        f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{version} Safari/537.36"
    )


def get_random_viewport() -> dict:
    return random.choice(VIEWPORTS)


def human_pause(min_s: float = 1.0, max_s: float = 3.0) -> None:
    """Random pause to mimic human thinking time."""
    time.sleep(random.uniform(min_s, max_s))


def resilient_goto(page: Page, url: str, timeout_ms: int = 45000, retries: int = 2, tag: str = "[Session]") -> bool:
    """
    Navigate safely without failing on slow SPA analytics/assets.
    Uses wait_until='commit' to resolve server redirects quickly, then softly waits
    for DOMContentLoaded with retries on transient timeouts.
    """
    for attempt in range(1, retries + 1):
        try:
            page.goto(url, timeout=timeout_ms, wait_until="commit")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=20000)
            except PlaywrightTimeoutError:
                pass
            return True
        except PlaywrightTimeoutError:
            log.warning(f"{tag} ⚠️  Navigation timeout ({timeout_ms // 1000}s) on attempt {attempt}/{retries}: {url[:60]}")
            if attempt < retries:
                time.sleep(2)
        except Exception as e:
            log.warning(f"{tag} ⚠️  Navigation error for {url[:60]}: {e}")
            return False
    return False


def open_persistent_context(playwright, profile_dir: str, headless: bool = False,
                            tag: str = "[Session]") -> tuple[BrowserContext, Page]:
    """
    Launch a persistent Chrome profile in `profile_dir` (created if missing). Preserves localStorage, IndexedDB,
    service workers and device tokens across runs. Returns (context, first page).
    """
    os.makedirs(profile_dir, exist_ok=True)
    args = list(BROWSER_ARGS)
    if not headless:
        args.append("--start-maximized")

    launch_kwargs: dict[str, Any] = {
        "user_data_dir": profile_dir,
        "headless": headless,
        "args": args,
        "locale": "en-US",
        "timezone_id": "Asia/Kolkata",
        "color_scheme": "light",
    }
    if headless:
        # Never expose 'HeadlessChrome' in the user agent when running headless
        launch_kwargs["viewport"] = {"width": 1440, "height": 900}
        launch_kwargs["user_agent"] = get_random_user_agent()
    else:
        launch_kwargs["no_viewport"] = True

    try:
        context = playwright.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
        log.info(f"{tag} Using persistent real Chrome profile (headless={headless})")
    except Exception:
        context = playwright.chromium.launch_persistent_context(**launch_kwargs)
        log.info(f"{tag} Using persistent Chromium profile (headless={headless})")

    context.set_default_navigation_timeout(45000)
    context.set_default_timeout(30000)
    context.add_init_script(STEALTH_JS)
    page = context.pages[0] if context.pages else context.new_page()
    return context, page


def show_status(page: Page, text: str) -> None:
    """What the bot is doing right now, in a small bar at the bottom of its window, so you can watch every step.
    Clicks pass through it (it never gets in the way), and it never breaks a run."""
    try:
        page.evaluate(
            """(text) => {
                let b = document.getElementById('job-applier-status');
                if (!b) {
                    b = document.createElement('div');
                    b.id = 'job-applier-status';
                    b.style.cssText = 'position:fixed;left:12px;bottom:12px;max-width:70%;z-index:999999;' +
                        'pointer-events:none;background:rgba(17,24,39,.92);color:#fff;font:600 14px/1.4 ' +
                        'system-ui,sans-serif;padding:8px 12px;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,.4)';
                    (document.body || document.documentElement).appendChild(b);
                }
                b.textContent = text;
            }""",
            text,
        )
    except Exception:
        pass


def show_banner(page: Page, text: str, color: str = "#cc0000") -> None:
    """A big banner at the top of the page, so you know which window the bot is waiting in."""
    try:
        page.evaluate(
            """([text, color]) => {
                const old = document.getElementById('job-applier-banner');
                if (old) old.remove();
                const b = document.createElement('div');
                b.id = 'job-applier-banner';
                b.style.cssText = 'position:fixed;top:0;left:0;width:100%;color:white;font-size:18px;' +
                    'font-weight:bold;text-align:center;padding:12px;z-index:999999;' +
                    'box-shadow:0 3px 10px rgba(0,0,0,0.4);background:' + color;
                b.textContent = text;
                document.body.prepend(b);
            }""",
            [text, color],
        )
    except Exception:
        pass
