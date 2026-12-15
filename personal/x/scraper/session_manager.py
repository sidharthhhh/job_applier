"""
personal/x/scraper/session_manager.py
The X bot's login: a persistent Chrome profile logged in to a SEPARATE X account, like the LinkedIn bot.

  1. The profile's browser folder (session/<profile>/x_chrome_profile) keeps the login between runs. If it has
     no X login cookie yet, the backup copy (session/<profile>/x_cookies.json) is loaded into it.
  2. The login is checked on x.com/explore. The home feed is never read: it refills by itself with whatever X
     picks, so the bot only ever uses search.
  3. Logged in → the cookies are saved again (kept fresh) and the run goes on.
  4. Logged out → a visible window opens on X's login page and waits up to LOGIN_WAIT_SECONDS for you
     (python scripts/x_login.py does the same on purpose). Nobody to log in (NON_INTERACTIVE=true: Docker,
     cron) or the wait ran out → XLoginError: the run stops with what to do.
  5. X shows a captcha, "unusual activity", a locked-account page or a login check → the run stops at once
     (XBlockedError). With you at the keyboard, a visible window opens on that page and waits for you to deal
     with it. It is never solved or bypassed by the bot.

Later phases call ensure_not_blocked(page) after every page they open, so a check met mid-run stops it too.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from engine.browser.chrome import human_pause, open_persistent_context, resilient_goto, show_banner
from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)

CHECK_URL = "https://x.com/explore"
LOGIN_URL = "https://x.com/i/flow/login"
AUTH_COOKIE = "auth_token"           # X's login cookie: present only while logged in
LOGIN_WAIT_SECONDS = 300             # how long a visible window waits for you
POLL_SECONDS = 2.0
NOTE_SECONDS = 30.0                      # how often the login wait says what the window shows
TAG = "[X]"

# Everything the bot reads from X's page markup, in one place: X changes its markup often.
SELECTORS = {
    # shown only to a logged-in account (the left navigation)
    "logged_in": ('[data-testid="SideNav_AccountSwitcher_Button"], [data-testid="AppTabBar_Profile_Link"], '
                  '[data-testid="SideNav_NewTweet_Button"], a[data-testid="AppTabBar_Home_Link"]'),
    "account_switcher": '[data-testid="SideNav_AccountSwitcher_Button"]',
    # a way to log in / sign up = logged out
    "logged_out": ('a[href="/login"], a[href^="/i/flow/login"], a[href^="/i/flow/signup"], '
                   '[data-testid="loginButton"], [data-testid="login"]'),
    # a bot check (Arkose captcha)
    "captcha": 'iframe[src*="arkoselabs"], iframe[src*="funcaptcha"], iframe[title*="captcha" i]',
}
_LOGIN_PATHS = ("/login", "/i/flow/login", "/i/flow/signup", "/logout", "/i/flow/logout")
# X sends a locked / restricted / checked account to one of these
_BLOCK_PATHS = {
    "/account/access": "X locked the account or wants a check (\"Your account has been locked\")",
    "/account/login_challenge": "X wants to verify the login",
    "/account/login_verification": "X wants to verify the login",
    "/account/suspended": "the X account is suspended",
    "/i/flow/consent_flow": "X wants you to accept something first",
    # a new account is sent here until its sign-up steps are done; searches show nothing meanwhile
    "/i/jf/onboarding": "X wants the new account's sign-up steps finished first (topics, accounts to follow)",
    "/i/flow/onboarding": "X wants the new account's sign-up steps finished first (topics, accounts to follow)",
}
# Words of a check page. Only read when the page has no logged-in navigation, so a post that quotes them never
# stops a run.
_BLOCK_TEXT = re.compile(
    r"unusual (?:login )?activity|suspicious activity|your account (?:has been|is) (?:locked|suspended|"
    r"temporarily restricted)|verify (?:that )?you(?:'re| are) (?:a )?human|prove you(?:'re| are) not a robot|"
    r"rate limit exceeded",
    re.IGNORECASE,
)


class XSessionError(RuntimeError):
    """The X bot cannot go on (the message says what to do)."""


class XLoginError(XSessionError):
    """Not logged in to X, and nobody logged in."""


class XBlockedError(XSessionError):
    """X showed a captcha / check / locked-account page: the run stops, you deal with it in a window."""


def _profile_flag() -> str:
    return f" --profile {Config.PROFILE_NAME}" if Config.PROFILE_NAME and Config.PROFILE_NAME != "default" else ""


def login_command() -> str:
    return f"python scripts/x_login.py{_profile_flag()}"


# ── Reading the page ────────────────────────────────────────────
def _path(url: str) -> str:
    m = re.match(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com(/[^?#]*)?", url or "", re.IGNORECASE)
    return (m.group(1) or "/").rstrip("/").lower() or "/" if m else ""


def _block_reason(page: Page) -> str:
    path = _path(page.url)
    for prefix, reason in _BLOCK_PATHS.items():
        if path.startswith(prefix):
            return reason
    if page.locator(SELECTORS["captcha"]).count():
        return "X shows a captcha (bot check)"
    return ""


def _signals(page: Page) -> tuple[str, str]:
    """(state, reason): state 'blocked' / 'in' / 'out', or '' when the page says nothing (yet)."""
    reason = _block_reason(page)
    if reason:
        return "blocked", reason
    if page.locator(SELECTORS["logged_in"]).count():
        return "in", ""
    path = _path(page.url)
    if any(path.startswith(p) for p in _LOGIN_PATHS) or page.locator(SELECTORS["logged_out"]).count():
        return "out", ""
    try:
        text = page.locator("body").inner_text(timeout=1000)
    except Exception:
        text = ""
    m = _BLOCK_TEXT.search(text or "")
    if m:
        return "blocked", f"X says \"{m.group(0)}\""
    # X changes its page markup often: its login cookie on a loaded X page that shows no way to log in is "in" too
    if len((text or "").strip()) >= 20 and _is_x_page(page) and _has_login_cookie_safe(page):
        return "in", "X's login cookie is there (the page layout was not recognised)"
    return "", ""


def _is_x_page(page: Page) -> bool:
    return bool(re.match(r"^https://(?:[a-z0-9-]+\.)?(?:x|twitter)\.com(?:/|$)", page.url or ""))


def _has_login_cookie_safe(page: Page) -> bool:
    try:
        return has_login_cookie(page.context)
    except Exception:
        return False


def _seen(page: Page) -> str:
    """What a tab shows, in words (for the waiting messages). No cookie values, no page text."""
    try:
        state, reason = page_state(page, wait=0)
        path = _path(page.url) or "/"
    except Exception:
        return "a tab that is loading"
    words = {"in": "logged in", "out": "the login page", "blocked": reason or "a check page"}
    return f"{path} → {words.get(state, 'a page the bot does not recognise')}"


def page_state(page: Page, wait: float = 8.0) -> tuple[str, str]:
    """
    ('in' | 'out' | 'blocked' | 'unknown', reason) for the page as it is now. Waits up to `wait` seconds for the
    page to show a sign (X builds its pages with JavaScript). 'unknown' = it never did: not loaded / not X.
    """
    deadline = time.monotonic() + wait
    while True:
        try:
            state, reason = _signals(page)
        except Exception:                       # mid-navigation or closed
            state, reason = "", ""
        if state:
            return state, reason
        if time.monotonic() >= deadline:
            return "unknown", ""
        time.sleep(0.4)


def ensure_not_blocked(page: Page) -> None:
    """Stop the run (XBlockedError) when X shows a check / locked-account page. Call after every page opened."""
    reason = _block_reason(page)
    if not reason and not page.locator(SELECTORS["logged_in"]).count():
        state, reason = _signals(page)
        if state != "blocked":
            reason = ""
    if reason:
        raise XBlockedError(f"{reason}. The run stopped and nothing more was read. Open the window with "
                            f"{login_command()} and deal with it there yourself, then run again.")


def current_handle(page: Page) -> str:
    """'@name' of the logged-in account (from the account button), or '' if the page doesn't show it."""
    try:
        text = page.locator(SELECTORS["account_switcher"]).first.inner_text(timeout=2000)
    except Exception:
        return ""
    m = re.search(r"@\w{1,15}", text or "")
    return m.group(0) if m else ""


# ── Cookies (backup copy of the login) ──────────────────────────
def _x_cookies(context: BrowserContext) -> list[dict]:
    return [dict(c) for c in context.cookies() if re.search(r"(?:^|\.)(?:x|twitter)\.com$", c.get("domain", "") or "")]


def has_login_cookie(context: BrowserContext) -> bool:
    return any(c.get("name") == AUTH_COOKIE and c.get("value") for c in _x_cookies(context))


def save_cookies(context: BrowserContext, quiet: bool = False) -> None:
    cookies = _x_cookies(context)
    if not cookies:
        return
    path = Config.get_x_cookie_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cookies, f, indent=2)
    if not quiet:
        log.info(f"{TAG} ✅ Login saved → {path}")


def load_cookies(context: BrowserContext) -> bool:
    path = Config.get_x_cookie_file()
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            cookies = json.load(f)
        if not isinstance(cookies, list) or not cookies:
            return False
        context.add_cookies(cookies)
        log.info(f"{TAG} Loaded the saved login ({Config.PROFILE_NAME})")
        return True
    except Exception as e:
        log.warning(f"{TAG} ⚠️  The saved login could not be read ({e}): ignored")
        return False


# Never blocked: a captcha / check page must show its pictures so you can deal with it
_MEDIA_ALLOWED_HOSTS = re.compile(r"(?:^|\.)(?:arkoselabs\.com|funcaptcha\.com|hcaptcha\.com|recaptcha\.net|"
                                  r"google\.com|gstatic\.com)$", re.IGNORECASE)
_MEDIA_TYPES = ("image", "media")


def skip_media(context: BrowserContext) -> None:
    """Don't load pictures and videos in the bot's window (posts read faster, less data). Captcha pages keep
    theirs. Other requests go on as usual (route.fallback, so other routes still see them)."""
    def handle(route) -> None:
        try:
            req = route.request
            host = re.sub(r"^https?://([^/:]+).*$", r"\1", req.url or "")
            if req.resource_type in _MEDIA_TYPES and not _MEDIA_ALLOWED_HOSTS.search(host):
                route.abort()
                return
        except Exception:
            pass
        route.fallback()
    try:
        context.route("**/*", handle)
    except Exception as e:                       # never a reason to stop the run
        log.warning(f"{TAG} ⚠️  Pictures and videos will load this run ({e})")


def set_aside(path: str) -> str:
    """Rename a login folder / file to '<name>.old-<time>' (kept, never deleted). Returns the new path or ''."""
    if not os.path.exists(path):
        return ""
    target = f"{path}.old-{datetime.now():%Y%m%d-%H%M%S}"
    os.replace(path, target)
    return target


# ── Opening the browser ─────────────────────────────────────────
def _open(playwright: Playwright, headless: bool) -> tuple[BrowserContext, Page]:
    """The profile's own X browser folder (never LinkedIn's: a separate account)."""
    return open_persistent_context(playwright, Config.get_x_chrome_profile_dir(), headless=headless, tag=TAG)


def _show_banner(page: Page, text: str, color: str = "#1d9bf0") -> None:
    show_banner(page, text, color)


def wait_for_you(context: BrowserContext, page: Page, url: str, banner: str,
                 wait_seconds: float | None = None) -> bool:
    """
    Show `url` in the visible window with a banner and wait until any of its tabs is logged in to X and shows no
    check. True when it is; False when the wait ran out or the window was closed. Nothing is typed or clicked
    for you.
    """
    wait_seconds = LOGIN_WAIT_SECONDS if wait_seconds is None else wait_seconds
    if url:
        resilient_goto(page, url, timeout_ms=45000, tag=TAG)
    _show_banner(page, banner)
    try:
        page.bring_to_front()
    except Exception:
        pass
    log.info(f"{TAG} Waiting up to {int(wait_seconds) // 60 or 1} min for you in the browser window "
             "(nothing to press here)...")
    deadline = time.monotonic() + wait_seconds
    last_note = time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        try:
            pages = [p for p in context.pages if not p.is_closed()]
        except Exception:
            pages = []
        if not pages:
            log.warning(f"{TAG} The window was closed.")
            return False
        for p in pages:
            state, _reason = page_state(p, wait=0)
            if state == "in":
                return True
        if time.monotonic() - last_note >= NOTE_SECONDS:
            tabs = "; ".join(_seen(p) for p in pages[:3])
            cookie = "yes" if _has_login_cookie_safe(pages[0]) else "no"
            log.info(f"{TAG} Still waiting for you in the browser window... (tabs: {tabs}; X login cookie: {cookie})")
            if cookie == "no":
                log.info(f"{TAG}    Log in inside THIS window (the one with the blue banner), not your usual browser.")
            last_note = time.monotonic()
    log.warning(f"{TAG} No login after {int(wait_seconds)}s.")
    return False


def _check(page: Page) -> tuple[str, str]:
    loaded = resilient_goto(page, CHECK_URL, timeout_ms=45000, tag=TAG)
    human_pause(1.5, 3.0)
    if not loaded:
        return "unknown", "x.com did not load"
    return page_state(page)


def close_browser(playwright: Playwright | None, context: BrowserContext | None) -> None:
    """Close the window; the login is saved first (X renews its cookies while you use it), so it sticks."""
    try:
        if context is not None and has_login_cookie(context):
            save_cookies(context, quiet=True)
    except Exception:
        pass
    for closer in (getattr(context, "close", None), getattr(playwright, "stop", None)):
        if closer:
            try:
                closer()
            except Exception:
                pass


def get_authenticated_browser(headless: bool | None = None) -> tuple[Playwright, BrowserContext, Page]:
    """
    (playwright, context, page) logged in to the profile's X account, or an XSessionError that says what to do.
    Close with close_browser(playwright, context).
    """
    use_headless = Config.HEADLESS if headless is None else headless
    playwright = sync_playwright().start()
    context: BrowserContext | None = None
    try:
        context, page = _open(playwright, use_headless)
        if not has_login_cookie(context):
            load_cookies(context)
        state, reason = _check(page)
        if state == "out" and load_cookies(context):   # the browser folder's login went stale: the saved copy
            state, reason = _check(page)
        if state == "in":
            save_cookies(context)
            log.info(f"{TAG} ✅ Logged in{(' as ' + current_handle(page)) if current_handle(page) else ''}")
            return playwright, context, page

        if Config.is_non_interactive():
            if state == "blocked":
                raise XBlockedError(f"{reason}. NON_INTERACTIVE=true, so nobody can deal with it here: on your "
                                    f"PC run {login_command()} and deal with it in the window, then run again.")
            raise XLoginError(f"Not logged in to X ({state}). NON_INTERACTIVE=true, so nobody can log in here: "
                              f"on your PC run {login_command()} once, then run again (session/ is kept).")

        # You are here: show the page in a visible window and wait for you.
        if use_headless:
            context.close()
            context, page = _open(playwright, False)
        if state == "blocked":
            log.warning(f"{TAG} ⚠️  {reason}. Deal with it in the browser window: the bot never solves it.")
            ok = wait_for_you(context, page, CHECK_URL, f"⚠️ {reason} — deal with it here yourself, the bot waits")
            if not ok:
                raise XBlockedError(f"{reason}, and it was still there after the wait. Run {login_command()} "
                                    "when you have time to deal with it.")
        else:
            log.warning(f"{TAG} Not logged in to X: log in with your SEPARATE X account in the browser window.")
            ok = wait_for_you(context, page, LOGIN_URL, "LOG IN HERE with your SEPARATE X account — the bot waits")
            if not ok:
                raise XLoginError(f"Not logged in to X after the wait. Run {login_command()} to log in.")
            save_cookies(context)
            state, reason = _check(page)        # a new account: X may want its sign-up steps first
            if state == "blocked":
                log.warning(f"{TAG} ⚠️  {reason}. Do it in the browser window: the bot waits.")
                if not wait_for_you(context, page, CHECK_URL, f"⚠️ {reason} — do it here yourself, the bot waits"):
                    raise XBlockedError(f"{reason}, and it was still there after the wait. Open the window with "
                                        f"{login_command()} --open, finish it, then run again.")
        save_cookies(context)

        if use_headless:                        # back to a hidden window with the fresh login
            context.close()
            context, page = _open(playwright, True)
            if not has_login_cookie(context):   # a cookie that only lived for that window's session
                load_cookies(context)
            state, reason = _check(page)
            if state != "in":
                raise XLoginError(f"Logged in, but a hidden window still sees '{state}' {reason}. "
                                  "Set HEADLESS=false and run again.")
        log.info(f"{TAG} ✅ Logged in{(' as ' + current_handle(page)) if current_handle(page) else ''}")
        return playwright, context, page
    except BaseException:
        close_browser(playwright, context)
        raise
