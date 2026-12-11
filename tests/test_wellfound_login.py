"""
Wellfound login: a run that applies starts logged in, or stops. Headless Chromium against a local copy of
wellfound.com (never fetched): saved session → used; expired → the saved details log in; a captcha / email code
→ a visible window waits for you; nobody to log in → the run stops with what to do.
"""

from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

RIGHT = "right-" + "pass"

OUT_PAGE = '<header><a href="/login">Log In</a> <a href="/join">Sign Up</a></header><main>Find your next job</main>'
IN_PAGE = '<header><a href="/jobs">Jobs</a> <a href="/logout">Log out</a></header><main>Jobs for you</main>'
QUIET_PAGE = "<main>Jobs for you</main>"                              # logged in, no sign either way
BUTTON_PAGE = "<header><button>Log in</button></header>"
CAPTCHA_PAGE = '<iframe src="https://geo.captcha-delivery.com/captcha/?x=1"></iframe>'
VERIFY_PAGE = "<main>Enter the code we emailed you</main>"
LOGIN_PAGE = """<form id="f"><input type="email" id="user_email"><input type="password" id="user_password">
<button type="submit">Log in</button></form>
<script>
document.getElementById('f').onsubmit = (e) => {
  e.preventDefault();
  if (document.getElementById('user_password').value !== '%(right)s') {
    document.body.insertAdjacentHTML('beforeend', '<p>Wrong email or password</p>'); return;
  }
  if ('%(mode)s' === 'code') { location.href = '/login/verify'; return; }
  document.cookie = 'wf_test=1; path=/'; location.href = '/jobs';
};
</script>"""


def serve(route, site):
    path = urlparse(route.request.url).path
    logged_in = "wf_test=1" in (route.request.all_headers().get("cookie") or "")
    if path.startswith("/login/verify"):
        body = VERIFY_PAGE
    elif path.startswith("/login"):
        body = LOGIN_PAGE % {"right": RIGHT, "mode": site.mode}
    elif path in site.pages:
        body = site.pages[path]
    elif site.captcha and not logged_in:                                # gone once you have solved it
        body = CAPTCHA_PAGE
    else:
        body = IN_PAGE if logged_in else OUT_PAGE
    route.fulfill(status=200, content_type="text/html", body=body)


@pytest.fixture
def site(monkeypatch, tmp_path):
    """(session_manager, site): every browser it opens is headless and answered by `serve`."""
    sync_api = pytest.importorskip("playwright.sync_api")
    from personal.wellfound.session import session_manager as sm

    monkeypatch.setattr(sm, "SESSION_DIR", tmp_path)
    monkeypatch.setattr(sm, "SESSION_FILE", tmp_path / "wf_cookies.json")
    monkeypatch.setattr(sm, "POLL_SECONDS", 0.1)
    monkeypatch.setattr(sm, "LOGIN_WAIT_SECONDS", 20)
    monkeypatch.setattr(sm, "SUBMIT_WAIT_MS", 1500)
    monkeypatch.setattr(sm.BaseConfig, "is_non_interactive", classmethod(lambda cls: False))
    st = SimpleNamespace(mode="direct", captcha=False, pages={}, opened=[], user=None)
    real_open = sm._open

    def fake_open(playwright, headless, profile):
        st.opened.append("hidden" if headless else "visible")
        try:
            browser, context, page = real_open(playwright, True, profile)     # never a real window in tests
        except sync_api.Error as e:
            pytest.skip(f"Chromium is not installed: {str(e).splitlines()[0]}")
        context.route("https://wellfound.com/**", lambda route: serve(route, st))
        context.route("https://geo.captcha-delivery.com/**", lambda route: route.fulfill(status=200, body=""))
        return browser, context, page

    monkeypatch.setattr(sm, "_open", fake_open)
    monkeypatch.setattr(sm, "_show_banner", lambda page: st.user(page) if st.user else None)   # "you", in the window
    return sm, st


def close(result):
    playwright, browser, _context, _page = result
    browser.close()
    playwright.stop()


def saved_cookie(sm, profile="test"):
    path = sm.get_target_save_file(profile)
    return path.exists() and "wf_test" in path.read_text(encoding="utf-8")


def you_finish_the_login(page):
    page.evaluate("() => { document.cookie = 'wf_test=1; path=/'; location.href = '/jobs'; }")


# ── reading the page ──────────────────────────────────────────
def test_login_state_reads_the_page(site):
    sm, st = site
    st.pages = {"/out": OUT_PAGE, "/in": IN_PAGE, "/quiet": QUIET_PAGE, "/button": BUTTON_PAGE, "/bot": CAPTCHA_PAGE}
    result = sm.get_authenticated_browser(profile="test", required=False)
    page = result[3]
    try:
        for path, expected in (("/out", "out"), ("/in", "in"), ("/quiet", "in"), ("/button", "out"),
                               ("/bot", "blocked"), ("/login", "out"), ("/join", "out")):
            page.goto(f"https://wellfound.com{path}")
            assert sm.login_state(page, wait=0.3) == expected, path
    finally:
        close(result)


def test_login_pages_are_recognised():
    from personal.wellfound.session.session_manager import _on_login_page

    assert _on_login_page("https://wellfound.com/login?after=/jobs") and _on_login_page("https://wellfound.com/jobs/login")
    assert not _on_login_page("https://wellfound.com/jobs") and not _on_login_page("https://accounts.google.com/login")


def test_a_named_profile_never_uses_the_default_persons_session(site):
    sm, _st = site
    sm.SESSION_FILE.write_text('[{"name": "wf_test", "value": "1", "domain": "wellfound.com", "path": "/"}]')
    assert sm.get_session_file("test").name == "wf_cookies_test.json"
    assert sm.get_session_file("default") == sm.SESSION_FILE


# ── logging in ────────────────────────────────────────────────
def test_a_saved_session_is_used_and_kept_fresh(site):
    sm, st = site
    sm.get_target_save_file("test").write_text('[{"name": "wf_test", "value": "1", "domain": "wellfound.com", "path": "/"}]')
    close(sm.get_authenticated_browser(profile="test"))
    assert st.opened == ["hidden"] and saved_cookie(sm)


def test_an_expired_session_logs_in_with_the_saved_details(site):
    sm, st = site
    close(sm.get_authenticated_browser("me@example.com", RIGHT, profile="test"))
    assert st.opened == ["hidden"] and saved_cookie(sm)                 # no window needed


def test_nobody_to_log_in_stops_the_run(site, monkeypatch):
    sm, st = site
    monkeypatch.setattr(sm.BaseConfig, "is_non_interactive", classmethod(lambda cls: True))
    with pytest.raises(sm.WellfoundLoginError) as stop:
        sm.get_authenticated_browser("me@example.com", "wrong", profile="test")
    assert "NON_INTERACTIVE" in str(stop.value) and "scripts/wellfound_login.py --profile test" in str(stop.value)
    assert st.opened == ["hidden"] and not saved_cookie(sm)


def test_a_scrape_only_run_goes_on_logged_out(site):
    sm, st = site
    result = sm.get_authenticated_browser(profile="test", required=False)
    try:
        assert sm.login_state(result[3], wait=0) == "out"
    finally:
        close(result)
    assert st.opened == ["hidden"]                                       # never waits for you


@pytest.mark.parametrize("trouble", ["email code", "captcha", "no saved details"])
def test_a_visible_window_waits_for_you(site, trouble):
    sm, st = site
    st.mode = "code" if trouble == "email code" else "direct"
    st.captcha = trouble == "captcha"
    st.user = you_finish_the_login
    details = ("", "") if trouble == "no saved details" else ("me@example.com", RIGHT)
    close(sm.get_authenticated_browser(*details, profile="test"))
    assert st.opened == ["hidden", "visible", "hidden"]               # back to a hidden browser, logged in
    assert saved_cookie(sm)


def test_a_headed_run_waits_in_its_own_window_without_sending_the_form_again(site, monkeypatch):
    sm, st = site
    st.mode, st.user = "code", you_finish_the_login
    sent = []
    real_submit = sm._submit_login
    monkeypatch.setattr(sm, "_submit_login", lambda page, e, p: sent.append(1) or real_submit(page, e, p))
    close(sm.get_authenticated_browser("me@example.com", RIGHT, headless=False, profile="test"))
    assert st.opened == ["visible"] and len(sent) == 1 and saved_cookie(sm)    # one email code, not two


def test_the_wait_runs_out(site, monkeypatch):
    sm, st = site
    st.mode = "code"
    monkeypatch.setattr(sm, "LOGIN_WAIT_SECONDS", 1)
    with pytest.raises(sm.WellfoundLoginError, match="not finished within"):
        sm.get_authenticated_browser("me@example.com", RIGHT, profile="test")
    assert st.opened == ["hidden", "visible"] and not saved_cookie(sm)


def test_closing_the_window_stops_the_wait(site):
    sm, st = site
    st.mode, st.user = "code", lambda page: page.context.close()
    with pytest.raises(sm.WellfoundLoginError, match="window was closed"):
        sm.get_authenticated_browser("me@example.com", RIGHT, profile="test")


# ── the pipeline ──────────────────────────────────────────────
def pipeline(monkeypatch, browser):
    import personal.wellfound.main as wm
    from personal.wellfound.config import WellfoundConfig as C

    calls = SimpleNamespace(login=[], scraped=0, applied=0)

    def fake_browser(*a, **kw):
        calls.login.append(kw.get("required", True))
        return browser()

    class FakeDB:
        applied = SimpleNamespace(find=lambda *a, **k: [])
        jobs = SimpleNamespace(find=lambda *a, **k: [])

        def __init__(self, **kw):
            pass

        def clean_false_already_applied(self):
            pass

        def get_jobs_not_applied(self, *a, **k):
            return [{"job_id": "1", "title": "DevOps Engineer", "description": "", "min_exp": 0, "max_exp": 99,
                     "remote": True, "location": "", "company": "Acme"}]

        def close(self):
            pass

    def fake_scrape(*a, **k):
        calls.scraped += 1
        return []

    def fake_apply(*a, **k):
        calls.applied += 1
        return {"status": "dry_run", "message": "ok"}

    monkeypatch.setattr(wm, "WellfoundMongoHandler", FakeDB)
    monkeypatch.setattr(wm, "get_authenticated_browser", fake_browser)
    monkeypatch.setattr(wm, "scrape_wellfound_jobs", fake_scrape)
    monkeypatch.setattr(wm, "auto_apply_to_job", fake_apply)
    monkeypatch.setattr(wm, "check_llm_status", dict)
    settings = {"PROFILE_NAME": "test", "ROLE_SLUGS": ["devops-engineer"], "EMAIL": "me@example.com", "PASSWORD": "x",
                "AUTO_APPLY": True, "SCRAPE_MODE": True, "LOCATION_SLUG": "worldwide", "TITLE_KEYWORDS": ["devops"],
                "EXCLUDE_TITLE_KEYWORDS": [], "MAX_TARGET_EXPERIENCE": 3.0, "ROLE_PHRASES": ["devops engineer"],
                "TARGET_ROLE_KEYWORDS": ["devops"], "ANY_TECH_JOB": False, "TECH_EXCEPT": []}
    for k, v in settings.items():
        monkeypatch.setattr(C, k, v)
    monkeypatch.setattr(C, "load", classmethod(lambda cls, profile=None: None))
    return wm, calls


def test_a_failed_login_stops_the_run_before_scraping_or_applying(monkeypatch):
    import personal.wellfound.main as wm_now

    def no_login():                                  # the class main.py catches (other tests re-import modules)
        raise wm_now.WellfoundLoginError("Wellfound login was not finished")

    wm, calls = pipeline(monkeypatch, no_login)
    wm.run_pipeline(wm.parse_args(["--profile", "test", "--no-email"]))          # full run: login checked first
    assert calls.login == [True] and calls.scraped == 0 and calls.applied == 0

    wm.run_pipeline(wm.parse_args(["--apply-only", "--dry-run", "--profile", "test"]))
    assert calls.login == [True, True] and calls.applied == 0


def test_a_scrape_only_run_does_not_require_a_login(monkeypatch):
    closer = SimpleNamespace(close=lambda: None, stop=lambda: None)
    wm, calls = pipeline(monkeypatch, lambda: (closer, closer, None, object()))
    wm.run_pipeline(wm.parse_args(["--scrape-only", "--profile", "test"]))
    assert calls.login == [False] and calls.scraped == 1
