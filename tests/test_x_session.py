"""
X Radar, Phase 1: the X bot's login. Headless Chromium against a local, made-up copy of x.com (never fetched):
saved login → used; logged out → a window waits for you, or the run stops; a captcha / locked-account page →
the run stops (never solved by the bot); the login script; LinkedIn keeps its helpers after the move.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

from engine.core.config import Config

TOKEN = "t" * 12                         # made-up login cookie value

NAV = ('<nav><a data-testid="AppTabBar_Home_Link" href="/home">Home</a>'
       '<button data-testid="SideNav_AccountSwitcher_Button"><span>Radar Test</span><span>@radar_test</span>'
       "</button></nav>")
IN_PAGE = NAV + '<main data-testid="primaryColumn">Explore</main>'
IN_QUOTING_PAGE = NAV + "<main><article>We saw unusual activity in our cluster logs today</article></main>"
OUT_PAGE = '<main>Happening now <a href="/i/flow/signup">Create account</a> <a href="/login">Sign in</a></main>'
LOGIN_PAGE = "<main><h1>Sign in to X</h1><input name='text'></main>"
LOCKED_PAGE = "<main>Your account has been locked. <a href='#'>Start</a></main>"
CAPTCHA_PAGE = '<main><iframe src="https://client-api.arkoselabs.com/fc/gc/?x=1"></iframe></main>'
UNUSUAL_PAGE = "<main>We noticed unusual login activity. Verify it's you.</main>"
BLANK_PAGE = "<main></main>"
SIGNUP_PAGE = "<main><h1>What do you want to see on X?</h1><button>Next</button></main>"


def serve(route, st):
    path = urlparse(route.request.url).path.rstrip("/") or "/"
    cookie = route.request.all_headers().get("cookie") or ""
    logged_in, solved = "auth_token=" in cookie, "solved=1" in cookie
    if logged_in and path in st.signup and "setup=1" not in cookie:   # a new account: its sign-up steps first
        body = "<script>location.replace('/i/jf/onboarding/web')</script>"
        route.fulfill(status=200, content_type="text/html", body=body)
        return
    if path.startswith("/i/jf/onboarding"):
        body = SIGNUP_PAGE
    elif path in st.pages:
        body = st.pages[path]
    elif path.startswith("/i/flow/login"):
        body = LOGIN_PAGE
    elif path.startswith("/account/access"):
        body = LOCKED_PAGE
    elif st.captcha and not solved:                       # gone once you dealt with it
        body = CAPTCHA_PAGE
    else:
        body = IN_PAGE if logged_in else OUT_PAGE
    route.fulfill(status=200, content_type="text/html", body=body)


@pytest.fixture
def site(monkeypatch, tmp_path):
    """(session_manager, site): every browser it opens is headless and answered by `serve`."""
    sync_api = pytest.importorskip("playwright.sync_api")
    from personal.x.scraper import session_manager as sm

    monkeypatch.setattr(Config, "PROFILE_NAME", "test")
    monkeypatch.setattr(Config, "get_x_chrome_profile_dir", classmethod(lambda cls: str(tmp_path / "x_chrome_profile")))
    monkeypatch.setattr(Config, "get_x_cookie_file", classmethod(lambda cls: str(tmp_path / "x_cookies.json")))
    monkeypatch.setattr(sm, "POLL_SECONDS", 0.1)
    monkeypatch.setattr(sm, "LOGIN_WAIT_SECONDS", 15)
    monkeypatch.setattr(sm, "human_pause", lambda *a, **k: None)
    st = SimpleNamespace(captcha=False, pages={}, opened=[], user=None, interactive=True, banners=[], signup=set())
    monkeypatch.setattr(Config, "is_non_interactive", classmethod(lambda cls: not st.interactive))
    real_open = sm._open

    def fake_open(playwright, headless):
        st.opened.append("hidden" if headless else "visible")
        try:
            context, page = real_open(playwright, True)              # never a real window in tests
        except sync_api.Error as e:
            pytest.skip(f"Chromium is not installed: {str(e).splitlines()[0]}")
        context.route("https://x.com/**", lambda route: serve(route, st))
        context.route("https://client-api.arkoselabs.com/**", lambda route: route.fulfill(status=200, body=""))
        return context, page

    def fake_banner(page, text, color="#1d9bf0"):
        st.banners.append(text)
        if st.user:
            st.user(page)                                            # "you", in the window

    monkeypatch.setattr(sm, "_open", fake_open)
    monkeypatch.setattr(sm, "_show_banner", fake_banner)
    return sm, st


def saved_login(tmp_path):
    path = tmp_path / "x_cookies.json"
    return path.exists() and any(c["name"] == "auth_token" for c in json.loads(path.read_text(encoding="utf-8")))


def save_a_login(tmp_path):
    (tmp_path / "x_cookies.json").write_text(json.dumps(
        [{"name": "auth_token", "value": TOKEN, "domain": ".x.com", "path": "/"}]), encoding="utf-8")


def you_log_in(page):
    page.evaluate(f"() => {{ document.cookie = 'auth_token={TOKEN}; path=/'; location.href = '/home'; }}")


def you_finish_the_signup_steps(page):
    page.wait_for_url("**/i/jf/onboarding/**")                     # you see the steps, then do them
    page.evaluate("() => { document.cookie = 'setup=1; path=/'; location.href = '/explore'; }")


def you_deal_with_the_check(page):
    page.evaluate("() => { document.cookie = 'solved=1; path=/'; location.href = '/explore'; }")


# ── reading the page ──────────────────────────────────────────
def test_page_state_reads_x_pages(site, tmp_path):
    sm, st = site
    save_a_login(tmp_path)
    st.pages = {"/in": IN_PAGE, "/quoting": IN_QUOTING_PAGE, "/out": OUT_PAGE, "/bot": CAPTCHA_PAGE,
                "/unusual": UNUSUAL_PAGE, "/blank": BLANK_PAGE}
    pw, context, page = sm.get_authenticated_browser(headless=True)
    try:
        for path, expected in (("/in", "in"), ("/quoting", "in"), ("/out", "out"), ("/i/flow/login", "out"),
                               ("/bot", "blocked"), ("/account/access", "blocked"), ("/unusual", "blocked"),
                               ("/blank", "unknown"), ("/i/jf/onboarding/web", "blocked")):
            page.goto(f"https://x.com{path}")
            assert sm.page_state(page, wait=0.5)[0] == expected, path
        page.goto("https://x.com/in")
        assert sm.current_handle(page) == "@radar_test"
    finally:
        sm.close_browser(pw, context)


def test_ensure_not_blocked_stops_only_on_check_pages(site, tmp_path):
    sm, st = site
    save_a_login(tmp_path)
    st.pages = {"/quoting": IN_QUOTING_PAGE, "/bot": CAPTCHA_PAGE}
    pw, context, page = sm.get_authenticated_browser(headless=True)
    try:
        page.goto("https://x.com/quoting")
        sm.ensure_not_blocked(page)                                 # a post quoting the words is not a check
        for path in ("/bot", "/account/access"):
            page.goto(f"https://x.com{path}")
            with pytest.raises(sm.XBlockedError, match=r"scripts/x_login\.py --profile test"):
                sm.ensure_not_blocked(page)
    finally:
        sm.close_browser(pw, context)


def test_path_reading():
    from personal.x.scraper.session_manager import _path
    assert _path("https://x.com/account/access?x=1") == "/account/access"
    assert _path("https://twitter.com/i/flow/login") == "/i/flow/login"
    assert _path("https://x.com") == "/"
    assert _path("https://example.com/account/access") == ""


# ── the run's login ───────────────────────────────────────────
def test_saved_login_is_used_without_a_window(site, tmp_path):
    sm, st = site
    save_a_login(tmp_path)
    pw, context, page = sm.get_authenticated_browser(headless=True)
    try:
        assert sm.page_state(page, wait=1)[0] == "in"
        assert "/explore" in page.url                                 # never the home feed
        assert st.opened == ["hidden"] and not st.banners
        assert saved_login(tmp_path)
    finally:
        sm.close_browser(pw, context)


def test_logged_out_without_a_person_stops_with_what_to_do(site):
    sm, st = site
    st.interactive = False
    with pytest.raises(sm.XLoginError, match=r"python scripts/x_login\.py --profile test"):
        sm.get_authenticated_browser(headless=True)
    assert st.opened == ["hidden"]


def test_logged_out_you_log_in_in_the_window(site, tmp_path):
    sm, st = site
    st.user = you_log_in
    pw, context, page = sm.get_authenticated_browser(headless=True)
    try:
        assert st.opened == ["hidden", "visible", "hidden"]           # back to hidden with the fresh login
        assert any("SEPARATE X account" in b for b in st.banners)
        assert saved_login(tmp_path)
        assert sm.page_state(page, wait=1)[0] == "in"
    finally:
        sm.close_browser(pw, context)


def test_nobody_logs_in_the_wait_runs_out(site, monkeypatch):
    sm, st = site
    monkeypatch.setattr(sm, "LOGIN_WAIT_SECONDS", 1)
    with pytest.raises(sm.XLoginError, match="after the wait"):
        sm.get_authenticated_browser(headless=False)
    assert st.opened == ["visible"]


def test_a_check_page_stops_the_run_without_a_person(site, tmp_path):
    sm, st = site
    save_a_login(tmp_path)
    st.captcha, st.interactive = True, False
    with pytest.raises(sm.XBlockedError, match="captcha"):
        sm.get_authenticated_browser(headless=True)


def test_a_check_page_waits_for_you_and_is_never_solved_by_the_bot(site, tmp_path, monkeypatch):
    sm, st = site
    save_a_login(tmp_path)
    st.captcha = True
    monkeypatch.setattr(sm, "LOGIN_WAIT_SECONDS", 1)
    with pytest.raises(sm.XBlockedError, match="still there"):          # nobody dealt with it: stop
        sm.get_authenticated_browser(headless=False)
    monkeypatch.setattr(sm, "LOGIN_WAIT_SECONDS", 15)
    st.user = you_deal_with_the_check
    pw, context, _page = sm.get_authenticated_browser(headless=False)
    try:
        assert any("deal with it here yourself" in b for b in st.banners)
    finally:
        sm.close_browser(pw, context)


# ── the login script ──────────────────────────────────────────
def _x_login(monkeypatch, tmp_path):
    import engine.core.run_lock as rl
    monkeypatch.setattr(rl, "LOCK_DIR", tmp_path / "locks")
    monkeypatch.setattr(rl, "_held", {})
    spec = importlib.util.spec_from_file_location("x_login", Path(__file__).parents[1] / "scripts" / "x_login.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_x_login_check(site, tmp_path, monkeypatch):
    _sm, st = site
    x_login = _x_login(monkeypatch, tmp_path)
    assert x_login.main(["--check"]) == 1                               # nothing saved yet, never waits
    assert st.opened == ["visible"] and not st.banners                 # you see it (X_HEADLESS=false)
    save_a_login(tmp_path)
    assert x_login.main(["--check"]) == 0


def test_x_login_logs_in_and_switch_keeps_the_old_login(site, tmp_path, monkeypatch):
    _sm, st = site
    x_login = _x_login(monkeypatch, tmp_path)
    st.user = you_log_in
    assert x_login.main([]) == 0
    assert saved_login(tmp_path) and st.opened == ["visible"]
    assert x_login.main(["--switch"]) == 0                              # old folder + cookies set aside first
    kept = sorted(p.name.split(".old-")[0] for p in tmp_path.iterdir() if ".old-" in p.name)
    assert kept == ["x_chrome_profile", "x_cookies.json"]


def test_x_login_needs_a_person(monkeypatch, tmp_path):
    x_login = _x_login(monkeypatch, tmp_path)
    monkeypatch.setattr(Config, "is_non_interactive", classmethod(lambda cls: True))
    assert x_login.main([]) == 1


# ── paths, lock, LinkedIn after the move ──────────────────────
def test_x_has_its_own_browser_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "PROFILE_NAME", "someone")
    monkeypatch.delenv("X_CHROME_PROFILE_DIR", raising=False)
    monkeypatch.delenv("LINKEDIN_CHROME_PROFILE_DIR", raising=False)
    monkeypatch.setattr(Config, "setting", classmethod(lambda cls, key, default="": default))
    x_dir = Path(Config.get_x_chrome_profile_dir())
    assert x_dir.parts[-2:] == ("someone", "x_chrome_profile")
    assert x_dir != Path(Config.get_chrome_profile_dir())               # never the LinkedIn account's folder
    assert Path(Config.get_x_cookie_file()).parts[-2:] == ("someone", "x_cookies.json")
    monkeypatch.setenv("X_CHROME_PROFILE_DIR", str(tmp_path))
    assert Config.get_x_chrome_profile_dir() == str(tmp_path / "someone")


def test_run_lock_names_x():
    from engine.core import run_lock
    assert run_lock._NAMES["x"] == "X"


def test_linkedin_keeps_its_helpers_after_the_move():
    from engine.browser import chrome
    from personal.linkedin.scraper import session_manager as li

    assert li.resilient_goto is chrome.resilient_goto
    assert li._human_pause is chrome.human_pause
    assert li.STEALTH_JS == chrome.STEALTH_JS and "webdriver" in li.STEALTH_JS
    assert callable(li._build_persistent_context) and callable(li.get_authenticated_browser)
    assert li.get_random_user_agent().startswith("Mozilla/5.0")


# ── X changed its layout: the login cookie still counts ──────────
NEW_LAYOUT_PAGE = "<div id='react-root'><main><section>Home timeline in a layout the bot does not know</section></main></div>"


def test_a_login_in_a_layout_the_bot_does_not_know_is_still_seen(site, tmp_path):
    sm, st = site
    st.pages["/home"] = st.pages["/explore"] = NEW_LAYOUT_PAGE
    st.user = you_log_in
    pw, context, page = sm.get_authenticated_browser(headless=False)
    try:
        assert sm.page_state(page, wait=1) == ("in", "X's login cookie is there (the page layout was not recognised)")
        assert saved_login(tmp_path)
    finally:
        sm.close_browser(pw, context)


def test_an_old_cookie_on_the_login_page_is_not_a_login(site, tmp_path):
    sm, st = site
    save_a_login(tmp_path)
    st.pages["/explore"] = OUT_PAGE                         # X logged the account out: the cookie is stale
    st.interactive = False
    with pytest.raises(sm.XLoginError):
        sm.get_authenticated_browser(headless=True)


def test_the_wait_says_what_each_tab_shows(site, monkeypatch, caplog):
    import logging
    sm, _st = site
    monkeypatch.setattr(sm, "LOGIN_WAIT_SECONDS", 1.5)
    monkeypatch.setattr(sm, "NOTE_SECONDS", 0.3)
    with caplog.at_level(logging.INFO), pytest.raises(sm.XLoginError):
        sm.get_authenticated_browser(headless=False)
    text = caplog.text
    assert "X login cookie: no" in text and "not your usual browser" in text


def test_x_login_open_shows_the_account_until_you_close_it(site, tmp_path, monkeypatch):
    _sm, st = site
    x_login = _x_login(monkeypatch, tmp_path)
    monkeypatch.setattr(x_login, "OPEN_POLL_SECONDS", 0.05)
    save_a_login(tmp_path)
    st.user = lambda page: page.close()                                 # you look, then close the window
    assert x_login.main(["--open"]) == 0
    assert st.opened == ["visible"] and "the bot does nothing here" in st.banners[0]
    assert saved_login(tmp_path)


def test_x_login_open_when_logged_out_shows_the_login_page(site, tmp_path, monkeypatch):
    _sm, st = site
    x_login = _x_login(monkeypatch, tmp_path)
    monkeypatch.setattr(x_login, "OPEN_POLL_SECONDS", 0.05)
    seen = []
    st.user = lambda page: (seen.append(page.url), page.close())
    assert x_login.main(["--show"]) == 0
    assert seen and "/i/flow/login" in seen[0] and "LOG IN HERE" in st.banners[0]


def test_x_login_open_needs_a_person_and_one_option(monkeypatch, tmp_path):
    x_login = _x_login(monkeypatch, tmp_path)
    monkeypatch.setattr(Config, "is_non_interactive", classmethod(lambda cls: True))
    assert x_login.main(["--open"]) == 1
    with pytest.raises(SystemExit):
        x_login.main(["--open", "--check"])
