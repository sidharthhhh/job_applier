"""
personal/wellfound/session/session_manager.py
Wellfound login: a run that applies starts logged in, or it stops.

  1. The profile's saved cookies (session/wellfound/wf_cookies_<profile>.json) are loaded and checked on a
     Wellfound page: logged in → the cookies are saved again (kept fresh) and the run goes on.
  2. Not logged in → log in with WELLFOUND_EMAIL / WELLFOUND_PASSWORD from the profile's settings.
  3. Still not (a captcha, an email code, a wrong password, a Google sign-in) → a visible browser opens on the
     login page with your details filled in, and waits up to LOGIN_WAIT_SECONDS for you to finish there.
     The run goes on by itself once you are logged in; the cookies are saved for the next runs.
  4. Nobody to log in (NON_INTERACTIVE=true: Docker / cron), the wait ran out, or the window was closed →
     WellfoundLoginError: the run stops with what to do, instead of scraping and applying logged out.

A captcha or bot check is never solved or bypassed here: you solve it yourself in the visible window.
Runs that don't apply (--scrape-only, WF_AUTO_APPLY=false) don't need a login: Wellfound's role pages are
public. They still use your session or try the saved login details, but never wait for you.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger(__name__)

# All saved logins live in session/ (LinkedIn, session/naukri/, session/wellfound/).
# WELLFOUND_SESSION_DIR lets Docker keep cookies on a mounted volume instead.
SESSION_DIR = Path(os.environ.get("WELLFOUND_SESSION_DIR") or data_path("session", "wellfound"))
SESSION_FILE = SESSION_DIR / "wf_cookies.json"
LOGIN_URL = "https://wellfound.com/login"
JOBS_URL = "https://wellfound.com/jobs"
LOGIN_WAIT_SECONDS = 300          # how long a visible login window waits for you
POLL_SECONDS = 2.0
SUBMIT_WAIT_MS = 15000            # after sending the login form: how long to wait to leave the login page

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# What a page shows: a bot check, a way to log in (logged out) or a way to log out (logged in)
_CAPTCHA = 'iframe[src*="captcha-delivery.com"]'
_LOGIN_LINKS = 'a[href="/login"], a[href^="/login?"], a[href*="wellfound.com/login"]'
_LOGIN_TEXT = re.compile(r"^\s*(?:log\s*in|sign\s*in|sign\s*up)\s*$", re.IGNORECASE)
_LOGOUT_LINKS = 'a[href*="logout"], a[href*="sign_out"], a[href*="signout"]'
_LOGIN_PATHS = {"login", "join", "signup", "sign_in", "sign_up"}

_EMAIL_INPUT = 'input[type="email"], input[name="user[email]"], #user_email'
_PASSWORD_INPUT = 'input[type="password"], input[name="user[password]"], #user_password'
_SUBMIT = 'button[type="submit"], input[type="submit"]'


class WellfoundLoginError(RuntimeError):
    """No logged-in Wellfound session: the run stops (the message says what to do)."""


def get_session_file(profile: str = "default") -> Path:
    """The profile's own cookie file. A named profile never uses another person's (the default) session."""
    return get_target_save_file(profile)


def get_target_save_file(profile: str = "default") -> Path:
    """Where the profile's session cookies are saved: wf_cookies_<profile>.json, or wf_cookies.json (default)."""
    prof = (profile or "default").strip().lower()
    if prof not in ("default", ""):
        return SESSION_DIR / f"wf_cookies_{prof}.json"
    return SESSION_FILE


def _login_command(profile: str) -> str:
    prof = (profile or "default").strip().lower()
    return "python scripts/wellfound_login.py" + (f" --profile {prof}" if prof != "default" else "")


# ── Is this page logged in? ───────────────────────────────────────
def _on_login_page(url: str) -> bool:
    parts = urlparse(url or "")
    return "wellfound.com" in parts.netloc and any(p in _LOGIN_PATHS for p in parts.path.lower().split("/"))


def _signals(page: Page) -> str | None:
    """'blocked' / 'out' / 'in' when the page says so, None when it says nothing (yet)."""
    if page.locator(_CAPTCHA).count():
        return "blocked"
    if _on_login_page(page.url):
        return "out"
    if page.locator(_LOGOUT_LINKS).count():
        return "in"
    if page.locator(_LOGIN_LINKS).count() or page.locator("a, button").filter(has_text=_LOGIN_TEXT).count():
        return "out"
    return None


def login_state(page: Page, wait: float = 6.0) -> str:
    """
    'in', 'out' or 'blocked' (a captcha / bot check is showing) for the page as it is now. Waits up to `wait`
    seconds for the page to show a sign; a Wellfound page that never offers a login is logged in.
    """
    deadline = time.monotonic() + wait
    while True:
        try:
            state = _signals(page)
        except Exception:                              # mid-navigation or closed
            state = None
        if state:
            return state
        if time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    url = page.url or ""
    return "in" if "wellfound.com" in urlparse(url).netloc and not _on_login_page(url) else "out"


def check_login(page: Page) -> str:
    """Open a Wellfound page and say whether this browser is logged in ('in' / 'out' / 'blocked')."""
    try:
        page.goto(JOBS_URL, wait_until="load", timeout=40000)
    except Exception as e:
        log.warning(f"[Wellfound Session] ⚠️  Could not open Wellfound: {str(e).splitlines()[0]}")
        return "out"
    return login_state(page)


# ── Browser and cookies ──────────────────────────────────────────
def _open(playwright: Playwright, headless: bool, profile: str) -> tuple[Browser, BrowserContext, Page]:
    """A browser with the profile's saved cookies (if any)."""
    args = ["--disable-blink-features=AutomationControlled", "--no-sandbox"]
    if not headless:
        args.append("--start-maximized")
    from engine.browser.choice import launch_browser, lighten

    browser, _label = launch_browser(playwright, tag="[Wellfound Session]", headless=headless, args=args)
    size: dict = {"viewport": {"width": 1366, "height": 768}} if headless else {"no_viewport": True}
    context = browser.new_context(user_agent=USER_AGENT, locale="en-US", timezone_id="Asia/Kolkata", **size)
    lighten(context, tag="[Wellfound Session]")     # BROWSER_BLOCK_IMAGES=true: no images or video
    context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        window.chrome = { runtime: {} };
    """)
    cookie_file = get_session_file(profile)
    if cookie_file.exists():
        try:
            cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
            context.add_cookies(cookies)
            log.info(f"[Wellfound Session] Loaded {len(cookies)} saved cookies ({cookie_file.name})")
        except Exception as e:
            log.warning(f"[Wellfound Session] ⚠️  Could not load {cookie_file.name}: {e}")
    return browser, context, context.new_page()


def _save_cookies(context: BrowserContext, profile: str) -> None:
    path = get_target_save_file(profile)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(context.cookies(), indent=2), encoding="utf-8")
    except Exception as e:
        log.warning(f"[Wellfound Session] ⚠️  Could not save the session to {path.name}: {e}")


def _close(browser: Browser | None) -> None:
    try:
        if browser is not None:
            browser.close()
    except Exception:
        pass


# ── Logging in ───────────────────────────────────────────────────
def _submit_login(page: Page, email: str, password: str) -> bool:
    """Open the login page and send the saved details. True when the form was sent (not that it worked)."""
    try:
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
        page.locator(_EMAIL_INPUT).first.wait_for(state="visible", timeout=15000)
        page.locator(_EMAIL_INPUT).first.fill(email)
        page.locator(_PASSWORD_INPUT).first.fill(password)
        page.locator(_SUBMIT).first.click()
    except Exception as e:
        log.info(f"[Wellfound Session] The login form could not be filled: {str(e).splitlines()[0]}")
        return False
    try:
        page.wait_for_url(lambda url: not _on_login_page(url), timeout=SUBMIT_WAIT_MS)
    except Exception:
        pass                                           # still on the login page: a code, a captcha or an error
    return True


def _show_banner(page: Page) -> None:
    try:
        page.evaluate("""() => {
            if (document.getElementById('job-applier-banner')) return;
            const b = document.createElement('div');
            b.id = 'job-applier-banner';
            b.textContent = 'Log in to Wellfound here. The job run goes on by itself once you are logged in.';
            b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;padding:12px;' +
                'background:#c00;color:#fff;font:bold 16px sans-serif;text-align:center';
            document.body.prepend(b);
        }""")
        page.bring_to_front()
    except Exception:
        pass


def _wait_for_you(page: Page, context: BrowserContext, profile: str, email: str, password: str,
                  submit: bool = True) -> Page:
    """
    A visible login window: your details sent (unless `submit` is False: they already were, in this window, and
    sending them again could ask for a second email code), then wait for you to finish. Returns a logged-in page.
    """
    minutes = max(1, round(LOGIN_WAIT_SECONDS / 60))
    log.info("\n" + "=" * 60)
    log.info("🔐  WELLFOUND LOGIN NEEDED")
    log.info("=" * 60)
    log.info("  A browser window opened on Wellfound's login page.")
    if email and password and submit:
        log.info("  Your WELLFOUND_EMAIL and WELLFOUND_PASSWORD are filled in and sent for you.")
    log.info("  Finish the login in THAT window: a captcha, an email code, or Google sign-in.")
    log.info(f"  This run goes on by itself once you are logged in (waiting up to {minutes} min).")
    log.info("=" * 60 + "\n")

    if submit and not (email and password and _submit_login(page, email, password)):
        try:
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
        except Exception:
            pass
    _show_banner(page)

    deadline = time.monotonic() + LOGIN_WAIT_SECONDS
    last_note = time.monotonic()
    while time.monotonic() < deadline:
        open_pages = [p for p in context.pages if not p.is_closed()]
        if not open_pages:
            raise WellfoundLoginError("The Wellfound login window was closed before the login finished. "
                                      "Run again and log in, or run: " + _login_command(profile))
        for candidate in open_pages:
            looks_in = "wellfound.com" in (candidate.url or "") and login_state(candidate, wait=0) == "in"
            if looks_in and check_login(candidate) == "in":     # confirmed on a fresh page load
                return candidate
        if time.monotonic() - last_note >= 30:
            left = int(deadline - time.monotonic())
            log.info(f"[Wellfound Session] Still waiting for the login… ({left}s left)")
            last_note = time.monotonic()
            _show_banner(page)
        time.sleep(POLL_SECONDS)
    raise WellfoundLoginError(f"Wellfound login was not finished within {minutes} min. "
                              "Run again and log in in the window that opens, or run: " + _login_command(profile))


def get_authenticated_browser(email: str = "", password: str = "", headless: bool = True,
                              profile: str = "default", required: bool = True):
    """
    A browser logged in to Wellfound as this profile. Returns (playwright, browser, context, page).

    required=True (runs that apply): logs in with the saved details or waits for you in a visible window;
    raises WellfoundLoginError when no login is possible. required=False (scrape-only runs): uses the session
    or the saved details when it can, and otherwise goes on logged out (role pages are public).
    """
    playwright = sync_playwright().start()
    browser: Browser | None = None
    try:
        browser, context, page = _open(playwright, headless, profile)
        state = check_login(page)
        if state == "in":
            _save_cookies(context, profile)
            log.info(f"[Wellfound Session] ✅ Logged in (saved session, profile '{profile}')")
            return playwright, browser, context, page

        reason = "a captcha / bot check is showing" if state == "blocked" else "not logged in or the session expired"
        log.warning(f"[Wellfound Session] ⚠️  Profile '{profile}': {reason}.")
        tried = bool(email and password and state != "blocked")
        if tried:
            log.info("[Wellfound Session] Logging in with WELLFOUND_EMAIL / WELLFOUND_PASSWORD from your settings…")
            if _submit_login(page, email, password) and check_login(page) == "in":
                _save_cookies(context, profile)
                log.info("[Wellfound Session] ✅ Logged in and saved the session for the next runs")
                return playwright, browser, context, page
            log.warning("[Wellfound Session] ⚠️  The automatic login did not finish (captcha, email code, or wrong details?).")

        if not required:
            log.warning("[Wellfound Session] ⚠️  Going on logged out: role pages are public; applying needs a login "
                        f"({_login_command(profile)}).")
            return playwright, browser, context, page
        if BaseConfig.is_non_interactive():
            raise WellfoundLoginError("Wellfound is not logged in and NON_INTERACTIVE=true (Docker / cron), so nobody "
                                      f"can log in here. On your PC run: {_login_command(profile)} and then run again.")
        if not email or not password:
            log.info("[Wellfound Session] ℹ️  WELLFOUND_EMAIL / WELLFOUND_PASSWORD are not set: log in yourself.")

        if headless:                                   # a person needs to see the login window
            _close(browser)
            browser, context, page = _open(playwright, False, profile)
            tried = False                              # a new window: send the details there
        page = _wait_for_you(page, context, profile, email, password, submit=not tried)
        _save_cookies(context, profile)
        log.info("[Wellfound Session] ✅ Logged in and saved the session — next runs start logged in")

        if headless:                                   # back to a hidden browser with the new session
            _close(browser)
            browser, context, page = _open(playwright, True, profile)
            if check_login(page) != "in":
                raise WellfoundLoginError("Logged in in the visible window, but the hidden browser is not "
                                          "(Wellfound may be blocking hidden browsers). Run again with --headed.")
        return playwright, browser, context, page
    except BaseException:
        _close(browser)
        try:
            playwright.stop()
        except Exception:
            pass
        raise
