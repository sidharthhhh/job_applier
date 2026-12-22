"""
engine/atsapply/career_site.py — apply on any other company career site (best effort).

    result = apply_site(page, job, candidate, accounts, inbox, note=..., dry_run=False, wait_s=180)

Every company site is different, so this works step by step on what the page shows:
  - an application form → filled by the shared form filler (resume from RESUME_PATH), then Next / Submit
  - an "Apply" button or link → clicked (a new tab is followed)
  - a sign-in form → signed in with the saved account for this site; with none, its "Sign up / Register" link
  - a sign-up form → an account is created: CAREER_ACCOUNT_EMAIL and a new unique password (career_accounts.json),
    the rest from your profile. A "verify your email" link or code is read from your mailbox (inbox.py).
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
from engine.atsapply.forms import _errors, _text, blocked_by, is_done, wait_for_you
from engine.core.log import get_logger
from engine.forms.filler import fill_form, run_memory

log = get_logger("ats_apply")

_APPLY = re.compile(r"^\s*(?:apply(?: now| online| here| for (?:this|the) (?:job|position|role))?|i'?m interested|"
                    r"easy apply|quick apply|apply to (?:this )?job)\s*[›»>→]?\s*$", re.I)
_NEXT = re.compile(r"^\s*(?:next|continue|save (?:and|&) continue|proceed|next step)\s*[›»>→]?\s*$", re.I)
_SEND = re.compile(r"^\s*(?:submit(?: (?:my )?application)?|send(?: (?:my )?application)?|apply(?: now)?|finish|"
                   r"complete(?: application)?)\s*$", re.I)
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
_CODE_BOX = ('input[autocomplete="one-time-code"]', 'input[name*="otp" i]', 'input[id*="otp" i]',
             'input[name*="code" i]', 'input[id*="code" i]', 'input[placeholder*="code" i]', 'input[placeholder*="otp" i]')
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
        for el in scope.query_selector_all('button, a, input[type="submit"], input[type="button"], [role="button"]'):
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
        return tab
    except Exception:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass
        return page


def _form_root(page):
    """The form with the most fields to fill (or the page when the fields aren't in a <form>)."""
    best, most = None, 0
    try:
        for form in page.query_selector_all("form"):
            if not form.is_visible():
                continue
            n = sum(len([e for e in form.query_selector_all(sel) if e.is_visible()]) for sel in _FIELDS)
            n += len(form.query_selector_all('input[type="file"]'))
            if n > most:
                best, most = form, n
    except Exception:
        pass
    if best is not None and most >= 2:
        return best, most
    loose = sum(len(_shown(page, sel)) for sel in _FIELDS) + len(page.query_selector_all('input[type="file"]'))
    return (page.query_selector("body"), loose) if loose >= 3 else (None, 0)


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
        box = next((b for sel in _CODE_BOX for b in _shown(page, sel)), None)
        if box and _fill(box, found["code"]):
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
    elif found.get("code"):
        code_box = next((b for sel in _CODE_BOX for b in _shown(page, sel)), None)
        if code_box is None or not _fill(code_box, found["code"]):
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

    show_banner(page, f"🙋 Job Applier: pass the security check yourself (the bot never does). Waiting {seconds // 60} min…",
                "#b35900")
    log.info(f"[ATS Apply]   🙋 The site shows a security check: pass it in the window (waiting up to {seconds}s)")
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(2)
        if not _HUMAN_CHECK.search(_text(page)[:3000]) and not blocked_by(page, codes=False):
            time.sleep(2)
            return True
    return False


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
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass
        for _ in range(10):
            time.sleep(1.5)
            if sent and is_done(page):
                result.update(status="applied", message="sent")
                return result
            if not filled_once and _CLOSED.search(_text(page)[:3000]) and not _shown(page, 'input[type="file"]'):
                result.update(status="closed", message="the job is no longer open")
                return result
            if _HUMAN_CHECK.search(_text(page)[:3000]):
                if wait_s and _wait_human_check(page, wait_s):
                    try:
                        page.wait_for_load_state("networkidle", timeout=12000)
                    except Exception:
                        pass
                    continue
                result.update(status="needs_you", message="the site shows a security check only you can pass: open the link")
                return result
            gate = blocked_by(page, codes=False)
            if gate:
                if not dry_run and wait_s and wait_for_you(page, f"Pass {gate}", wait_s):
                    result.update(status="applied", message=f"sent after you passed {gate}")
                    return result
                result.update(status="needs_you", message=f"the site asked for {gate}: open it to finish")
                return result
            if _shown(page, 'input[type="password"]'):
                page, why = _auth(page, job, cand, accounts, inbox, dry_run, can_create, generate, memory)
                if why:
                    result.update(status="dry_run" if why.startswith("dry run") else "needs_you", message=why)
                    return result
                continue
            root, _fields = _form_root(page)
            if root is not None:
                report = fill_form(page, root, cand, job, note=note, generate=generate, memory=memory)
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
                button = _clickable(root, _SEND) or _clickable(root, _NEXT) or _clickable(page, _SEND)
                if button is None:
                    if wait_s and wait_for_you(page, "Filled: check it and press Submit", wait_s):
                        result.update(status="applied", message="sent by you")
                        return result
                    result.update(status="needs_you", message="filled, but no Submit button found: open it to send")
                    return result
                before = page.url
                label = (button.inner_text() or button.get_attribute("value") or "").strip()
                button.click(timeout=5000)
                sent = sent or bool(_SEND.search(label))
                time.sleep(4)
                if sent and is_done(page):
                    result.update(status="applied", message="sent")
                    return result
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
