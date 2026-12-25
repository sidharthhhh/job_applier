"""
engine/atsapply/career_site.py — apply on any other company career site (best effort).

    result = apply_site(page, job, candidate, accounts, inbox, note=..., dry_run=False, wait_s=180)

Every company site is different, so this works step by step on what the page shows:
  - an application form → filled by the shared form filler (resume from RESUME_PATH), then Next / Submit
  - an "Apply" button or link → clicked (a new tab is followed)
  - a sign-in form → signed in with the saved account for this site; with none, its "Sign up / Register" link
  - a sign-up form → an account is created: CAREER_ACCOUNT_EMAIL and a new unique password (career_accounts.json),
    the rest from your profile. A "verify your email" link or code is read from your mailbox (inbox.py).
  - a one-time code (OTP) the site emailed you → read from your mailbox and typed in (otp.py); a code sent by SMS
    waits for you
  - ad tabs, cookie banners and newsletter / offer pop-ups → closed (popups.py)
  - the company page leads to Workday, Greenhouse or Lever (the page itself, or a form embedded in a frame) →
    handed back as status "handoff" so that platform's own, more reliable handler finishes it
  - a form inside an embedded frame (Zoho Recruit, BambooHR, Freshteam… widgets) → filled there
  - sent → confirmed by a thank-you text, or by the site accepting the form (a successful POST, then the form
    gone, the page changed or the form cleared). A form is never sent twice.
Hidden bot-trap boxes are never filled. A captcha, a question the profile can't answer, or a page this can't make
sense of is left to you in the visible window (it waits), otherwise listed as 🙋 with its link. --dry-run fills
without sending and never creates an account.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from urllib.parse import urlparse

from engine.atsapply.accounts import site_key
from engine.atsapply.forms import (
    BOARD_NAMES,
    _errors,
    _text,
    alert_you,
    blocked_by,
    board_of,
    is_done,
    wait_for_you,
)
from engine.atsapply.otp import asks_for_code, fill_code, fill_email_code
from engine.atsapply.popups import is_ad_url, new_tab_is_ad, tidy
from engine.core.log import get_logger
from engine.forms.filler import fill_form, run_memory

log = get_logger("ats_apply")

_APPLY = re.compile(r"^\s*(?:apply(?: now| online| here| for (?:this|the) (?:job|position|role))?|i'?m interested|"
                    r"easy apply|quick apply|apply to (?:this )?job)\s*[›»>→]?\s*$", re.I)
_NEXT = re.compile(r"^\s*(?:next|continue|save (?:and|&) continue|proceed|next step)\s*[›»>→]?\s*$", re.I)
_SEND = re.compile(r"^\s*(?:submit(?: (?:my |your )?(?:application|details|form|resume|cv|profile))?|"
                   r"send(?: (?:my )?application)?|apply(?: now| for (?:this|the) (?:job|position|role))?|finish|"
                   r"complete(?: (?:my )?application)?|save (?:and|&) submit|submit (?:and|&) apply)\s*[›»>→]?\s*$", re.I)
_BUTTONS = ('button, a, input[type="submit"], input[type="button"], input[type="image"], [role="button"], '
            'div[onclick], span[onclick], [class*="submit" i], [class*="btn" i]')
# requests that are not the form being sent (analytics, chat widgets, error trackers…)
_NOT_FORM_POST = re.compile(r"google-analytics|googletagmanager|analytics|segment\.|mixpanel|hotjar|clarity\.ms|facebook|"
                            r"sentry|newrelic|nr-data|datadog|amplitude|intercom|hubspot|hs-analytics|crisp|tawk|"
                            r"zopim|zendesk|freshchat|/collect\b|/track|/log\b|/logs\b|beacon|telemetry|metrics|pixel|"
                            r"recaptcha|hcaptcha|cloudflare", re.I)
_NOT_JOB_FORM = re.compile(r"subscribe|newsletter|job alert|search jobs|keyword|sign up for (?:our )?updates", re.I)
_SIGN_UP = re.compile(r"sign ?up|register|create (?:an |your |new )?(?:account|profile)|new (?:user|candidate)|"
                      r"join (?:now|us)", re.I)
_SIGN_IN = re.compile(r"^\s*(?:log ?in|sign ?in|login|continue)\s*$", re.I)
_VERIFY_ASKED = re.compile(r"verif|activat|check your (?:e-?mail|inbox)|sent (?:you )?(?:an? )?(?:e-?mail|code|otp|link)|"
                           r"enter (?:the )?(?:otp|code)", re.I)
_HUMAN_CHECK = re.compile(r"confirm (?:that )?you'?re (?:a )?human|verify (?:that )?you(?: are|'re) (?:a )?human|"
                          r"quick security check|are you a robot|i'?m not a robot|checking your browser|"
                          r"press (?:&|and) hold", re.I)
_CLOSED = re.compile(r"no longer (?:accepting applications|available|open)|job (?:is )?(?:not found|closed|expired)|"
                     r"position has been filled|this (?:job|position|vacancy) (?:has been |is )?(?:closed|filled|expired)|"
                     r"page (?:you.re looking for )?(?:can.t be|could not be|was not) found", re.I)
_EMAILISH = ('input[type="email"]', 'input[autocomplete="email"]', 'input[autocomplete="username"]',
             'input[name*="email" i]', 'input[id*="email" i]', 'input[placeholder*="email" i]',
             'input[name*="user" i]', 'input[id*="user" i]', 'input[name*="login" i]')
_FIELDS = ('input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="search"])'
           ':not([type="checkbox"]):not([type="radio"])', "textarea", "select")
_HONEYPOT_JS = """e => { const r = e.getBoundingClientRect(), st = getComputedStyle(e);
    const n = [e.name, e.id, e.getAttribute('data-automation-id'), e.getAttribute('autocomplete')].join(' ');
    return r.width < 4 || r.height < 4 || r.right + scrollX <= 0 || r.bottom + scrollY <= 0 || st.opacity === '0' ||
        st.visibility === 'hidden' || /honey|beecatcher|bot.?trap|leave.?(?:this.?)?(?:field.?)?(?:blank|empty)/i.test(n); }"""


def _shown(page, sel: str) -> list:
    out = []
    try:
        for el in page.query_selector_all(sel):
            if el.is_visible() and not el.evaluate(_HONEYPOT_JS):
                out.append(el)
    except Exception:
        pass
    return out


def _clickable(page, pattern: re.Pattern, root=None):
    """The first visible button / link whose text (or value / aria-label) matches."""
    scope = root or page
    try:
        for el in scope.query_selector_all(_BUTTONS):
            if not el.is_visible() or el.is_disabled():
                continue
            label = (el.inner_text() or el.get_attribute("value") or el.get_attribute("aria-label") or "").strip()
            if label and len(label) < 60 and pattern.search(label):
                return el
    except Exception:
        pass
    return None


def _click_maybe_new_tab(page, el):
    """Click; when it opens a new tab, that tab is where the flow continues."""
    try:
        with page.context.expect_page(timeout=4000) as info:
            el.click(timeout=5000)
        tab = info.value
        tab.wait_for_load_state("domcontentloaded", timeout=20000)
        if new_tab_is_ad(tab):                  # an ad opened instead of the next page
            log.info("[ATS Apply]     🧹 Closed an ad tab")
            tab.close()
            return page
        return tab
    except Exception:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass
        return page


def _form_in(scope):
    """(form, fields) with the most fields in one document (a page or a frame): a <form>, else its body."""
    best, most = None, 0
    try:
        for form in scope.query_selector_all("form"):
            if not form.is_visible():
                continue
            n = sum(len([e for e in form.query_selector_all(sel) if e.is_visible()]) for sel in _FIELDS)
            has_file = bool(form.query_selector('input[type="file"]'))
            n += int(has_file)
            if not has_file and n < 4 and _NOT_JOB_FORM.search((form.inner_text() or "")[:600]):
                continue                                  # a newsletter / job-alert / search box, not the application
            if n > most:
                best, most = form, n
    except Exception:
        pass
    if best is not None and most >= 2:
        return best, most
    try:
        loose = sum(len(_shown(scope, sel)) for sel in _FIELDS) + len(scope.query_selector_all('input[type="file"]'))
    except Exception:
        return None, 0
    return (scope.query_selector("body"), loose) if loose >= 3 else (None, 0)


def _frames(page) -> list:
    """Embedded frames big enough to hold a form (job-platform widgets on a company page)."""
    out = []
    for frame in page.frames[1:]:
        try:
            if frame.is_detached() or is_ad_url(frame.url) or _NOT_FORM_POST.search(frame.url):
                continue
            box = frame.frame_element().bounding_box()
            if box and box["width"] >= 250 and box["height"] >= 150:
                out.append(frame)
        except Exception:
            continue
    return out


def _form_root(page):
    """(form, fields, frame): the form with the most fields on the page or in an embedded frame (frame None = the
    page itself)."""
    root, most = _form_in(page)
    frame = None
    for f in _frames(page):
        r, n = _form_in(f)
        if r is not None and n > most:
            root, most, frame = r, n, f
    return root, most, frame


class _FramePage:
    """A frame that looks like a page to the form filler: everything from the frame, the keyboard from the page."""

    def __init__(self, page, frame):
        self._page, self._frame = page, frame

    @property
    def keyboard(self):
        return self._page.keyboard

    @property
    def mouse(self):
        return self._page.mouse

    def __getattr__(self, name):
        return getattr(self._frame, name)


_WD_JOB_PATH = re.compile(r"/job/", re.I)
_GH_EMBED = re.compile(r"greenhouse\.io/embed/job_app\?(?:.*&)?for=([A-Za-z0-9_\-]+).*?[?&]token=(\d+)|"
                       r"greenhouse\.io/embed/job_app\?(?:.*&)?token=(\d+).*?[?&]for=([A-Za-z0-9_\-]+)", re.I)


_CAPTCHA_BOX = ('iframe[src*="recaptcha/api2/anchor"]', 'iframe[src*="recaptcha/enterprise/anchor"]',
                'iframe[src*="hcaptcha.com"][src*="frame=checkbox"]', 'iframe[src*="challenges.cloudflare.com"]')
_CAPTCHA_SOLVED_JS = """() => [...document.querySelectorAll('textarea[name="g-recaptcha-response"], '
    + 'textarea[name="h-captcha-response"], input[name="cf-turnstile-response"]')].some(e => (e.value || '').length > 20)"""


def captcha_pending(page) -> bool:
    """A visible "I'm not a robot" box on the page that hasn't been ticked yet (invisible badges don't count)."""
    try:
        if page.evaluate(_CAPTCHA_SOLVED_JS):
            return False
        for sel in _CAPTCHA_BOX:
            for frame in page.query_selector_all(sel):
                box = frame.bounding_box()
                if box and box["width"] > 30 and box["height"] > 30 and frame.is_visible():
                    return True
    except Exception:
        pass
    return False


def submit_after_captcha(page, root, wait_s: int, frame=None) -> tuple[str, str]:
    """You tick "I'm not a robot" (the bot never does); then the bot presses Submit and checks it was sent.
    (status, message): applied / needs_you."""
    from engine.browser import show_banner

    alert_you(page)
    show_banner(page, "🙋 Job Applier: tick “I'm not a robot” on the form; the bot sends the application right after. "
                      f"Waiting {wait_s // 60} min…", "#b35900")
    log.info(f"[ATS Apply]   🙋 Tick “I'm not a robot” in the window: the bot sends it right after (waiting up to {wait_s}s)")
    end = time.time() + wait_s
    while time.time() < end:
        time.sleep(2)
        try:
            if page.is_closed():
                return "needs_you", "the tab was closed before the captcha was ticked"
        except Exception:
            return "needs_you", "the tab was closed before the captcha was ticked"
        if _done(page, frame):
            return "applied", "sent by you"
        if not captcha_pending(page):
            break
    else:
        return "needs_you", "tick “I'm not a robot” on the form, then press Submit: open the link"
    if _gone(root):
        return ("applied", "sent by you") if _done(page, frame) else ("needs_you", "the form changed after the captcha: check it")
    button, _inside = _submit_for(root, frame or page)
    if button is None:
        return "needs_you", "captcha ticked, but no Submit button found: press it yourself"
    before = page.url
    posts, stop_watch = _post_watch(page)
    filled = _filled_count(root)
    try:
        button.click(timeout=5000)
        outcome = _after_send(page, frame, root, before, posts, filled)
    finally:
        stop_watch()
    if outcome:
        return "applied", outcome + " (after you ticked the captcha)"
    errors = [] if _gone(root) else _errors(root)
    return "needs_you", ("Fix what the form marked: " + "; ".join(errors)[:150]) if errors else \
        "sent after the captcha, but the site showed no confirmation: check it"


def platform_target(page) -> dict | None:
    """{'board', 'url'} when the application continues on Workday, Greenhouse or Lever: the page itself, or a form
    embedded in a frame. None otherwise."""
    candidates = [page.url] + [f.url for f in _frames(page)]
    for url in candidates:
        board = board_of({"url": url})
        if board == "workday" and _WD_JOB_PATH.search(url):
            return {"board": "workday", "url": url.split("?")[0].rstrip("/").removesuffix("/apply")}
        if board == "greenhouse":
            m = _GH_EMBED.search(url)
            if m:                                         # canonical job page: its questions come from Greenhouse's API
                board_token, job_id = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
                eu = ".eu" if ".eu." in url else ""
                return {"board": "greenhouse", "url": f"https://job-boards{eu}.greenhouse.io/{board_token}/jobs/{job_id}"}
            if re.search(r"/jobs/\d+", url):
                return {"board": "greenhouse", "url": url}
        if board == "lever" and re.search(r"lever\.co/[^/?#]+/[0-9a-f\-]{20,}", url, re.I):
            return {"board": "lever", "url": url}
        if board in ("bamboohr", "zoho"):                # a job page on BambooHR / Zoho Recruit
            return {"board": board, "url": url}
    return None


def _post_watch(page):
    """Start noting successful form sends (POST / PUT answered 2xx-3xx, not analytics). Returns (list, stop())."""
    seen: list[str] = []

    def on_response(response):
        try:
            req = response.request
            if req.method in ("POST", "PUT") and 200 <= response.status < 400 \
                    and req.resource_type in ("xhr", "fetch", "document") \
                    and not is_ad_url(response.url) and not _NOT_FORM_POST.search(response.url):
                seen.append(response.url)
        except Exception:
            pass

    page.on("response", on_response)

    def stop():
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    return seen, stop


def _filled_count(root) -> int:
    try:
        return int(root.evaluate("""r => [...r.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio])'
            + ':not([type=submit]):not([type=button]), textarea')].filter(e => (e.value || '').trim()).length""") or 0)
    except Exception:
        return 0


def _gone(root) -> bool:
    try:
        return not root.is_visible()
    except Exception:
        return True                                       # detached: the page replaced the form


def _submit_for(root, page):
    """(button, inside_form): the form's Submit (also just outside the <form>, as React forms often have it), else
    its Next, else a Submit anywhere on the page."""
    button = _clickable(root, _SEND)
    if button is not None:
        return button, True
    try:
        parent = root
        for _ in range(3):                                # buttons placed next to the <form>, not in it
            parent = parent.evaluate_handle("e => e.parentElement").as_element()
            if parent is None:
                break
            button = _clickable(parent, _SEND)
            if button is not None:
                return button, True
    except Exception:
        pass
    button = _clickable(root, _NEXT)
    if button is not None:
        return button, True
    button = _clickable(page, _SEND)
    return button, False


def _fill(el, value: str) -> bool:
    try:
        el.click(timeout=3000)
        el.fill(value, timeout=5000)
        return True
    except Exception:
        return False


_FORGOT = re.compile(r"forgot(?:ten)? (?:your )?password|reset (?:your )?password|can.t (?:log|sign) ?in|trouble (?:logging|signing)",
                     re.I)
_SAVE_PASSWORD = re.compile(r"reset|submit|save|change|update|set (?:new )?password|continue|confirm|done", re.I)
_EXISTS = re.compile(r"already (?:exists|registered|in use|taken|associated)|account (?:with this|for this) email|"
                     r"email (?:is )?already", re.I)


def set_new_password(page, password: str) -> bool:
    """On a "choose a new password" page: every visible password box (not a bot trap) gets it, then Save / Reset."""
    boxes = _shown(page, 'input[type="password"]')
    if not boxes:
        return False
    for box in boxes:
        if not _fill(box, password):
            return False
    button = _clickable(page, _SAVE_PASSWORD)
    if button is None:
        return False
    button.click(timeout=5000)
    time.sleep(4)
    return not _errors(page.query_selector("body")) if page.query_selector("body") else True


def _domains(job: dict, page) -> set[str]:
    hosts = {urlparse(page.url).netloc, urlparse(str(job.get("url") or "")).netloc, str(job.get("domain") or "")}
    return {h for h in hosts if h}


def _verify(page, inbox, job: dict, since: datetime):
    """Finish an email check after signing up: a code typed in, or the link opened. Returns the page to go on with."""
    if inbox is None or not _VERIFY_ASKED.search(_text(page)):
        return page, False
    log.info("[ATS Apply]     ✉️  Waiting for the site's verification email…")
    found = inbox.wait_for(_domains(job, page), since, names=(str(job.get("company") or ""),), timeout=180)
    if not found:
        return page, False
    if found.get("code"):
        if fill_code(page, str(found["code"])):
            button = _clickable(page, re.compile(r"verify|confirm|submit|continue|next", re.I))
            if button:
                button.click(timeout=5000)
                time.sleep(3)
            log.info("[ATS Apply]     ✉️  Code from the verification email entered")
            return page, True
        return page, False
    if found.get("link"):
        try:
            page.goto(found["link"], wait_until="domcontentloaded", timeout=45000)
            time.sleep(3)
            log.info("[ATS Apply]     ✉️  Email verified from the link the site sent")
            return page, True
        except Exception:
            return page, False
    return page, False


def _reset(page, job: dict, accounts, inbox, site: str):
    """Forgot password → the reset email (link or code) → a new unique password, saved. Returns (page, '' | why)."""
    if inbox is None:
        return page, f"the password for {site} isn't saved and the reset email can't be read (CAREER_ACCOUNT_EMAIL is not SMTP_EMAIL)"
    link = _clickable(page, _FORGOT)
    if link is None:
        return page, f"{site} has no 'forgot password' link the bot could find"
    page = _click_maybe_new_tab(page, link)
    time.sleep(2)
    box = next((b for sel in _EMAILISH for b in _shown(page, sel)), None)
    if box is None or not _fill(box, accounts.email):
        return page, f"the password-reset form on {site} has no email box the bot could find"
    since = datetime.now(UTC)
    send = _clickable(page, re.compile(r"reset|send|submit|continue|next|recover", re.I))
    if send is None:
        return page, f"no button to send the password-reset form on {site}"
    send.click(timeout=5000)
    time.sleep(3)
    log.info(f"[ATS Apply]     🔑 No working saved password for {site}: resetting it (waiting for the reset email)…")
    found = inbox.wait_for(_domains(job, page), since, names=(str(job.get("company") or ""),), timeout=180)
    if not found:
        return page, f"the password-reset email from {site} did not arrive"
    acct = accounts.new_password_for(site, url=page.url)
    if found.get("link"):
        page.goto(found["link"], wait_until="domcontentloaded", timeout=45000)
        time.sleep(3)
    elif found.get("code") and not fill_code(page, str(found["code"])):
        accounts.update(site, status="reset_failed")
        return page, f"the reset code for {site} could not be entered"
    if not set_new_password(page, acct["password"]):
        accounts.update(site, status="reset_failed")
        return page, f"the new password could not be set on {site}"
    accounts.update(site, status="active")
    log.info(f"[ATS Apply]     🔑 New unique password set on {site} and saved")
    page.goto(str(job.get("url")), wait_until="domcontentloaded", timeout=45000)
    return page, ""


def _auth(page, job: dict, cand: dict, accounts, inbox, dry_run: bool, can_create: bool, generate, memory):
    """Deal with a sign-in / sign-up page. Returns (page, '' to carry on | why it stopped)."""
    site = site_key(page.url)
    passwords = _shown(page, 'input[type="password"]')
    form = passwords[0].evaluate_handle("e => e.closest('form') || document.body").as_element() or page
    heading = (form.inner_text() if hasattr(form, "inner_text") else "")[:400]
    signing_up = len(passwords) >= 2 or bool(_SIGN_UP.search(heading) and not _SIGN_IN.search(heading.split("\n")[0]))
    acct = accounts.get(site)
    email_box = next((b for sel in _EMAILISH for b in _shown(form, sel)), None)
    if not signing_up:
        if acct and email_box:
            _fill(email_box, acct["email"])
            _fill(passwords[0], acct["password"])
            button = _clickable(form, re.compile(r"log ?in|sign ?in|continue|submit", re.I))
            if button:
                button.click(timeout=5000)
            time.sleep(4)
            if _shown(page, 'input[type="password"]') and site_key(page.url) == site:
                if dry_run or not can_create:      # a reset changes the account: never in a dry run
                    return page, f"could not sign in to {site} with the saved password"
                return _reset(page, job, accounts, inbox, site)
            accounts.update(site, status="active")
            return page, ""
        if accounts.known(site) and not dry_run and can_create:   # an account whose password isn't saved
            return _reset(page, job, accounts, inbox, site)
        link = _clickable(page, _SIGN_UP)
        if link is None:
            return page, f"{site} asks you to sign in and has no sign-up link the bot could find"
        return _click_maybe_new_tab(page, link), ""
    if acct and acct.get("status") in ("active", "verified"):
        link = _clickable(page, re.compile(r"log ?in|sign ?in|already have an account", re.I))
        if link is None:
            return page, f"{site} shows a sign-up form but you already have an account there"
        return _click_maybe_new_tab(page, link), ""
    if dry_run:
        return page, f"dry run: an account would be created on {site}"
    if not can_create:
        return page, "today's limit for new career-site accounts is used up (ATS_MAX_NEW_ACCOUNTS_PER_DAY)"
    if not accounts.email or email_box is None:
        return page, f"the sign-up form on {site} has no email box the bot could find"
    acct = accounts.create(site, url=page.url)
    since = datetime.now(UTC)
    for box in [b for sel in _EMAILISH[:6] for b in _shown(form, sel)]:
        _fill(box, acct["email"])                       # email and "confirm email"
    for box in passwords:
        _fill(box, acct["password"])                    # password and "confirm password"
    report = fill_form(page, form, cand, job, generate=generate, memory=memory)   # name, phone…; skips passwords
    for line in report.logs:
        log.info(f"[ATS Apply]     {line}")
    gate = blocked_by(page, codes=False)
    if report.missing or gate:
        accounts.update(site, status="needs_you")
        return page, (f"the sign-up form on {site} needs {gate}" if gate else
                      f"the sign-up form on {site} asks what the profile can't answer: {', '.join(report.missing[:3])}")
    button = _clickable(form, re.compile(r"sign ?up|register|create|submit|continue|next|join", re.I))
    if button is None:
        accounts.update(site, status="needs_you")
        return page, f"no button to send the sign-up form on {site}"
    log.info(f"[ATS Apply]     🔐 Creating an account on {site} ({acct['email']}, a new unique password saved)")
    button.click(timeout=5000)
    time.sleep(5)
    if _EXISTS.search(_text(page)[:3000]):          # you have an account there already: reset its password
        accounts.update(site, status="exists_already")
        login = _clickable(page, re.compile(r"log ?in|sign ?in", re.I))
        if login is not None and not _clickable(page, _FORGOT):
            page = _click_maybe_new_tab(page, login)
            time.sleep(2)
        return _reset(page, job, accounts, inbox, site)
    page, verified = _verify(page, inbox, job, since)
    accounts.update(site, status="verified" if verified else "active")
    if verified and site_key(page.url) != site_key(str(job.get("url") or "")):
        page.goto(str(job.get("url")), wait_until="domcontentloaded", timeout=45000)
    return page, ""


def _wait_human_check(page, seconds: int) -> bool:
    """A "confirm you're human" page: only you can pass it. Waits until it is gone (True) or time is up."""
    from engine.browser import show_banner

    alert_you(page)
    show_banner(page, f"🙋 Job Applier: pass the security check yourself (the bot never does). Waiting {seconds // 60} min…",
                "#b35900")
    log.info(f"[ATS Apply]   🙋 The site shows a security check: pass it in the window (waiting up to {seconds}s)")
    end = time.time() + seconds
    clear = 0
    while time.time() < end:
        time.sleep(2)
        try:
            if page.is_closed():
                return False
        except Exception:
            return False
        text = _text(page)[:3000]
        # gone for two looks in a row on a page with text: a page reloading (no text yet) is not "passed"
        if text.strip() and not _HUMAN_CHECK.search(text) and not blocked_by(page, codes=False):
            clear += 1
            if clear >= 2:
                return True
        else:
            clear = 0
    return False


def _wait_code_gone(page, need: str, seconds: int) -> bool:
    """Enter `need` yourself: waits until the code box is gone (True) or time is up."""
    from engine.browser import show_banner

    alert_you(page)
    show_banner(page, f"🙋 Job Applier: enter {need}. Waiting {seconds // 60} min…", "#b35900")
    log.info(f"[ATS Apply]   🙋 Enter {need} in the window (waiting up to {seconds}s)")
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(2)
        if not asks_for_code(page):
            time.sleep(2)
            return True
    return False


def _done(page, frame=None) -> bool:
    """A thank-you page, on the page or in the frame that held the form."""
    if is_done(page):
        return True
    try:
        return frame is not None and not frame.is_detached() and is_done(frame)
    except Exception:
        return False


def _after_send(page, frame, root, before: str, posts: list, filled_before: int, seconds: int = 15) -> str:
    """After pressing Submit: how the site showed it took the application, or '' when it didn't (yet)."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(1)
        if _done(page, frame):
            return "sent"
        if not posts:
            continue
        if _gone(root) or page.url != before:
            new_root = _form_root(page)[0]
            if new_root is not None and _errors(new_root):
                return ""                                 # the same form came back with errors
            return "sent (the site accepted the form; no thank-you text)"
        if filled_before >= 2 and _filled_count(root) == 0 and not _errors(root):
            return "sent (the site accepted the form and cleared it)"
    return ""


def apply_site(page, job: dict, candidate: dict, accounts, inbox, note=None, dry_run: bool = False, wait_s: int = 0,
               generate=None, can_create: bool = True) -> dict:
    """Apply to one job on a company's own career site (statuses as in forms.py)."""
    from engine.atsapply.forms import job_key

    url = str(job.get("url") or "")
    result = {"key": job_key(job), "title": job.get("title", ""), "company": job.get("company", ""), "board": "site",
              "job_url": url, "form_url": url, "status": "failed", "message": "", "missing": []}
    cand = {**candidate, "email": accounts.email or candidate.get("email", "")}
    memory = run_memory(cand)
    sent = False
    filled_once = False
    frame = None
    code_tries = 0
    check_tries = 0                       # "confirm you're human" pages met on this job
    acted_at = datetime.now(UTC)          # an emailed code must be newer than this
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass
        for _ in range(12):
            time.sleep(1.5)
            tidy(page)
            if sent and _done(page, frame):
                result.update(status="applied", message="sent")
                return result
            target = platform_target(page) if not filled_once else None
            if target:                        # Workday / Greenhouse / Lever / BambooHR / Zoho: their own handler does it better
                name = BOARD_NAMES.get(target["board"], target["board"])
                log.info(f"[ATS Apply]     ↪ The application continues on {name}: handing it over")
                result.update(status="handoff", message=f"continues on {target['board']}", handoff=target)
                return result
            if not filled_once and _CLOSED.search(_text(page)[:3000]) and not _shown(page, 'input[type="file"]'):
                result.update(status="closed", message="the job is no longer open")
                return result
            if _HUMAN_CHECK.search(_text(page)[:3000]):
                check_tries += 1              # one try per job: a check that comes back doesn't hold up the run
                if wait_s and check_tries == 1 and _wait_human_check(page, wait_s):
                    try:
                        page.wait_for_load_state("networkidle", timeout=12000)
                    except Exception:
                        pass
                    continue
                again = "kept showing" if check_tries > 1 else "shows"
                result.update(status="needs_you", check_site=site_key(page.url),
                              message=f"the site {again} a security check only you can pass: open the link")
                return result
            how = asks_for_code(page) if code_tries < 2 else ""
            if how:                           # a one-time code: from your email, or you type it (SMS)
                code_tries += 1
                if how == "email" and fill_email_code(page, inbox, _domains(job, page), acted_at,
                                                      names=(str(job.get("company") or ""),)):
                    acted_at = datetime.now(UTC)
                    button = _clickable(page, re.compile(r"verify|confirm|submit|continue|next|proceed|sign ?in|log ?in",
                                                         re.I))
                    if button is not None:
                        button.click(timeout=5000)
                    time.sleep(3)
                    continue
                need = "the code sent to your phone" if how == "sms" else "the code the site emailed you"
                if wait_s and _wait_code_gone(page, need, wait_s):
                    continue
                result.update(status="needs_you", message=f"the site asked for {need}: open it to finish")
                return result
            gate = blocked_by(page, codes=False)
            if gate:
                if not dry_run and wait_s and wait_for_you(page, f"Pass {gate}", wait_s):
                    result.update(status="applied", message=f"sent after you passed {gate}")
                    return result
                result.update(status="needs_you", message=f"the site asked for {gate}: open it to finish")
                return result
            if _shown(page, 'input[type="password"]'):
                acted_at = datetime.now(UTC)          # signing in may send a one-time code
                page, why = _auth(page, job, cand, accounts, inbox, dry_run, can_create, generate, memory)
                if why:
                    result.update(status="dry_run" if why.startswith("dry run") else "needs_you", message=why)
                    return result
                continue
            root, _fields, frame = _form_root(page)
            if root is not None:
                if frame is not None and not filled_once:
                    log.info("[ATS Apply]     🧩 The form is inside an embedded frame: filling it there")
                scope = frame if frame is not None else page
                report = fill_form(_FramePage(page, frame) if frame is not None else page, root, cand, job, note=note,
                                   generate=generate, memory=memory)
                filled_once = True
                for line in report.logs:
                    log.info(f"[ATS Apply]     {line}")
                result["missing"] = report.missing
                result["asked"] = [{"question": line.split("] ", 1)[-1].split(" → ")[0], "answered_by": line[1:line.index("]")],
                                    "answer": line.split(" → ", 1)[-1], "options": ""}
                                   for line in report.logs if line.startswith(("[ai", "[missing", "[fallback"))]
                if dry_run:
                    result.update(status="dry_run", message="filled, not sent (dry run)"
                                  + (f"; {len(report.missing)} question(s) left for you" if report.missing else ""))
                    return result
                if report.missing:
                    why = f"Answer {len(report.missing)} question(s) the profile can't"
                    if wait_s and wait_for_you(page, why, wait_s):
                        result.update(status="applied", message="sent after you finished it")
                        return result
                    result.update(status="needs_you", message=why.lower() + ": open the page to finish it")
                    return result
                if captcha_pending(page):           # "I'm not a robot": you tick it, the bot sends right after
                    if wait_s:
                        status, message = submit_after_captcha(page, root, wait_s, frame)
                        result.update(status=status, message=message)
                        return result
                    result.update(status="needs_you", resume="captcha_submit",
                                  message="tick “I'm not a robot” on the form, then the bot sends it: open the link")
                    return result
                button, in_form = _submit_for(root, scope)
                if button is None:
                    if wait_s and wait_for_you(page, "Filled: check it and press Submit", wait_s):
                        result.update(status="applied", message="sent by you")
                        return result
                    result.update(status="needs_you", message="filled, but no Submit button found: open it to send")
                    return result
                before = page.url
                label = (button.inner_text() or button.get_attribute("value") or "").strip()
                is_send = in_form and bool(_SEND.search(label))
                acted_at = datetime.now(UTC)
                posts, stop_watch = _post_watch(page)
                filled_before = _filled_count(root)
                try:
                    button.click(timeout=5000)
                    outcome = _after_send(page, frame, root, before, posts, filled_before) if is_send else ""
                    if not is_send:
                        time.sleep(4)
                finally:
                    stop_watch()
                if is_send:
                    sent = True
                    if outcome:
                        result.update(status="applied", message=outcome)
                        return result
                    current = _form_root(page)[0] if _gone(root) else root   # the form may have come back
                    errors = _errors(current) if current is not None else []
                    if errors:
                        why = "Fix what the form marked: " + "; ".join(errors)[:150]
                        if wait_s and wait_for_you(page, why, wait_s):
                            result.update(status="applied", message="sent after you fixed it")
                            return result
                        result.update(status="needs_you", message=why)
                        return result
                    break                         # never sent twice: it is checked below, or left to you
                if page.url == before and _errors(root):
                    why = "Fix what the form marked: " + "; ".join(_errors(root))[:150]
                    if wait_s and wait_for_you(page, why, wait_s):
                        result.update(status="applied", message="sent after you fixed it")
                        return result
                    result.update(status="needs_you", message=why)
                    return result
                continue
            apply = _clickable(page, _APPLY)
            if apply is not None:
                acted_at = datetime.now(UTC)
                page = _click_maybe_new_tab(page, apply)
                continue
            break
        if sent:
            if wait_s and wait_for_you(page, "The site did not confirm it was sent: check it", wait_s):
                result.update(status="applied", message="sent by you")
                return result
            result.update(status="needs_you", message="sent, but the site showed no confirmation: check it")
            return result
        if wait_s and not dry_run and wait_for_you(page, "Find the application form and send it", wait_s):
            result.update(status="applied", message="sent by you")
            return result
        result.update(status="needs_you", message="no application form the bot could find: open the link")
        return result
    except Exception as err:
        short = str(err).splitlines()[0][:160] if str(err) else type(err).__name__
        closed = "closed" in short.lower() and ("target" in short.lower() or "browser" in short.lower())
        result.update(status="stopped" if closed else "failed", message=short)
        return result
