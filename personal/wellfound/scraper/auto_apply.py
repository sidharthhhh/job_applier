"""
personal/wellfound/scraper/auto_apply.py
Automates the Wellfound native "Apply" button + modal submission.

One job, step by step:
1. Open the job page and wait for it to settle. Wellfound sometimes reloads or redirects a job page right
   after it loads (a bot check, a route change); reading it at that moment fails with "Execution context was
   destroyed". Every read of the page is retried once the page has settled, and if the page keeps moving
   the whole job is tried a second time. If it still fails the job is saved as "retry" and comes back in the
   next run (up to 3 runs) instead of being skipped for the whole cooldown.
2. A captcha (bot check), being logged out, Wellfound's application limit or a closed browser window stops
   the run: checked on the job page, after clicking Apply and after sending. A captcha is never bypassed.
3. Click Apply (JS click: the React modal overlay intercepts pointer events) and wait for the modal's form.
4. Ineligible (visa / location) → skipped. A modal or Apply link that sends you to the company's own site →
   external ATS (a relative link is Wellfound's own page, not another site).
5. Answer the questions (engine/forms/: shared with other sites): text and rich-text boxes, dates, radios,
   checkboxes, dropdowns, searchable dropdowns and the resume upload box. Answers come from the profile
   (engine/ai/form_answers.py), then one AI request for the rest; AI answers to option questions are
   remembered for the run. A form in steps ("Next") is filled one step at a time (up to MAX_STEPS).
6. Submit, then confirm: confirmation text, "Applied"/"Undo" on the page, or the modal closing. If the form
   is still open, its error messages are logged, anything still empty is answered, and it is sent once more
   only if something new went in.
7. A form the bot could not finish is saved (modal HTML + screenshot) to logs/wellfound_debug/ so the
   cause can be seen and fixed. Only the newest 30 are kept.
"""

import os
import random
import re
import sys
import time
from datetime import datetime
from urllib.parse import urlparse

import requests
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from engine.core.log import get_logger
from engine.forms.filler import FillReport, fill_form, is_nav_error, run_memory
from engine.forms.scripts import (  # noqa: F401 (EXTRACT_QUESTIONS_JS, FILL_ANSWERS_JS: used by tests)
    EXTERNAL_APPLY_JS,
    EXTRACT_QUESTIONS_JS,
    FILL_ANSWERS_JS,
    FORM_BUTTONS_JS,
    FORM_ERRORS_JS,
    GOES_ELSEWHERE_JS,
)
from personal.wellfound.session.session_manager import _on_login_page

log = get_logger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ── Page selectors ──────────────────────────────────────────
APPLY_SEL = ("button:has-text('Apply'):not([disabled]), button:has-text('Easy Apply'):not([disabled]), "
             "[data-test='apply-button']:not([disabled]), a:has-text('Apply'):not([disabled]), "
             "a[href*='/jobs/'][href*='/apply']:not([disabled])")
JOB_PAGE_READY_SEL = ("button:has-text('Apply'), a:has-text('Apply'), [data-test='apply-button'], "
                      "button:has-text('Applied')")
CLOSED_SEL = ("div:has-text('no longer accepting applications'), div:has-text('This job is closed'), "
              "span:has-text('Job Closed')")
ALREADY_SEL = ("button:has-text('Undo'), div:has-text('Undo ·'), button[disabled]:has-text('Applied'), "
               "div:has-text('You applied on'), div:has-text('Application submitted')")
MODAL_SEL = ".ReactModal__Content"
SENT_IN_MODAL_SEL = (".ReactModal__Content :has-text('Application sent'), "
                     ".ReactModal__Content :has-text('Your application was sent'), "
                     ".ReactModal__Content :has-text('Application submitted')")
APPLIED_ON_PAGE_SEL = ("button:has-text('Undo'), div:has-text('Undo ·'), button[disabled]:has-text('Applied'), "
                       "div:has-text('You applied on')")
CAPTCHA_SEL = 'iframe[src*="captcha-delivery.com"]'     # Wellfound's bot check (same as the login step)

RESTRICTIONS = [
    "does not offer visa sponsorship",
    "requires all remote workers to be in-country",
    "not accepting applications from your current location",
    "Your profile indicates you require sponsorship",
]

PAGE_WAIT_MS = 6000          # how long a job page gets to show its Apply button (or its status)
DEBUG_SUBDIR = "wellfound_debug"
DEBUG_KEEP = 30
MAX_TRIES_PER_RUN = 2        # a job whose page keeps moving is opened this many times before it waits for the next run


# ── Errors that are about the page, not the job ─────────────
_NET_ERRORS = ("timeout", "net::err_", "connection reset", "connection refused")
_CLOSED_ERRORS = ("has been closed", "browser has disconnected", "target closed")
_is_nav_error = is_nav_error          # the page navigated (reloaded / redirected) while it was being read


def _is_transient(err) -> bool:
    msg = str(err).lower()
    return _is_nav_error(err) or any(s in msg for s in _NET_ERRORS)


def _is_closed(err) -> bool:
    msg = str(err).lower()
    return any(s in msg for s in _CLOSED_ERRORS)


class _Stop(Exception):
    """Something that stops the whole run, not just this job (captcha, logged out, application limit)."""


def _settle(page: Page, timeout_ms: int = 15000) -> None:
    """Wait for a page that reloaded or redirected itself to finish loading again."""
    time.sleep(0.5)
    try:
        page.wait_for_load_state("load", timeout=timeout_ms)
    except PlaywrightError:
        pass


def _with_retry(page: Page, read, tries: int = 3):
    """Run read(); if the page navigated underneath it, wait for the page to settle and read it again."""
    for attempt in range(tries):
        try:
            return read()
        except PlaywrightError as e:
            if not _is_nav_error(e) or attempt == tries - 1:
                raise
            log.info("[WF Apply] ↻ The page reloaded itself — waiting for it to settle")
            _settle(page)
    return None


def _js_click_el(page: Page, element) -> None:
    """Click an element via JavaScript (bypasses the overlay). Exactly one click: a second one could
    send a form twice or close a modal that the first click opened."""
    try:
        element.evaluate("""el => {
            if (typeof el.click === 'function') el.click();
            else el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));
        }""")
    except PlaywrightError:
        pass


def _close_any_blocking_modal(page: Page):
    """Dismiss any modal or overlay via Escape key and close buttons."""
    try:
        page.keyboard.press("Escape")
        time.sleep(0.4)
    except Exception:
        pass

    try:
        close_btns = page.query_selector_all(
            "button[aria-label='Close'], "
            "button[aria-label='Dismiss'], "
            "button:has-text('Cancel'), "
            "[class*='close-button'], "
            "[class*='modal-close']"
        )
        for btn in close_btns:
            try:
                _js_click_el(page, btn)
                time.sleep(0.2)
            except Exception:
                pass
    except Exception:
        pass


# ── Intro note ──────────────────────────────────────────────
def intro_note_is_safe(text: str, max_words: int = 80) -> bool:
    """Guardrails before an AI intro note is typed into the Wellfound apply form."""
    from engine.ai.guardrails import output_problems
    if not text:
        return False
    # small allowance over the requested length; anything far longer is not what was asked for
    problems = output_problems(text.strip(), min_words=10, max_words=int(max_words * 1.5))
    if problems:
        log.info(f"[Wellfound] 🛡️  Guardrail rejected AI intro note ({'; '.join(problems)}) — using profile note")
        return False
    return True


def _generate_intro_note(job: dict, your_name: str, your_role: str,
                          your_skills: str, your_exp: str,
                          ollama_base: str, ollama_model: str,
                          max_words: int = 80) -> str:
    """Generate a short AI intro note for the Wellfound apply modal using unified AI or fallback."""
    from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize
    prompt = (
        f"You are {your_name}, a {your_role} with {your_exp} of experience.\n"
        f"Skills: {your_skills}\n\n"
        f"Write a SHORT (under {max_words} words), confident, professional intro note "
        f"for a job application to '{neutralize(job.get('title') or 'this role', 120)}' at "
        f"'{neutralize(job.get('company') or 'this company', 80)}'.\n"
        f"Job context:\n{fence('job_description', job.get('description', ''), 500)}\n\n"
        f"{UNTRUSTED_NOTE}\n"
        "Note: 2-3 sentences only. No greetings, no sign-off, no links or contact details. Just the pitch. "
        "Be direct, articulate, and emphasize your matching skills, measurable impact, or relevant domain expertise."
    )

    # 1. Shared AI chain (honours ENABLE_* switches and --ai)
    ollama_on = False
    try:
        from engine.ai.router import generate_with_provider
        from engine.core.config import Config as _Base
        ollama_on = "ollama" in _Base.ai_provider_chain()
        text, _ = generate_with_provider(prompt, max_tokens=150, temperature=0.7, purpose="intro_note")
        if text and intro_note_is_safe(text, max_words):
            return text.strip()
    except Exception:
        pass

    # 2. Wellfound's own Ollama model — only when Ollama is switched on (ENABLE_OLLAMA / --ai)
    try:
        if not ollama_on:
            raise RuntimeError("ollama disabled")
        resp = requests.post(
            f"{ollama_base}/api/generate",
            json={"model": ollama_model, "prompt": prompt,
                  "stream": False, "options": {"num_predict": 150}},
            timeout=10,
        )
        text = (resp.json().get("response") or "").strip()
        if intro_note_is_safe(text, max_words):
            return text
    except Exception:
        pass

    # 3. High-converting dynamic fallback tailored to candidate's domain
    role_lower = your_role.lower()
    skills_list = [s.strip() for s in your_skills.split(",") if s.strip()]
    top_skills = ", ".join(skills_list[:4]) if skills_list else "analytics, stakeholder communication, and business solutions"

    if any(k in role_lower for k in ["analyst", "business", "data", "product", "account", "customer", "operations", "success"]):
        return (
            f"I'm a {your_role} with {your_exp} of experience combining analytical rigor ({top_skills}) "
            f"with exceptional stakeholder communication, executive presentation, and cross-functional leadership. "
            f"I specialize in translating complex business metrics into actionable insights, driving client retention, "
            f"and accelerating operational growth. "
            f"I look forward to discussing how I can add immediate value to your team."
        )

    return (
        f"I'm a {your_role} with {your_exp} of hands-on experience and a strong technical background in {top_skills}. "
        f"I specialize in building resilient systems, automating workflows, and bridging software engineering with modern reliability. "
        f"I look forward to discussing how my experience directly aligns with your goals."
    )


# ── The apply form ──────────────────────────────────────────
# Reading and filling the form is shared with other sites (engine/forms/); what is Wellfound's own is here.
# YOUR limit (a job that "reached its limit of applicants" is about the job, not you: that is not a reason to stop)
_LIMIT_RE = re.compile(r"\byou(?:'ve|\s+have)?\s+(?:reached|hit|exceeded|used up)\b.{0,40}\blimit\b"
                       r"|\byour\s+(?:daily\s+|weekly\s+|monthly\s+)?(?:application|apply)\s+limit\b"
                       r"|\byou(?:'ve|\s+have)\s+(?:sent|submitted|made)\s+too many applications", re.I)

# ready: a form (fields or a send / next button), an eligibility message, or a link to the company's own site
MODAL_READY_JS = r"""(m) => {
    const text = (m.innerText || '').trim();
    if (text.length < 10) return false;
    const goes = """ + GOES_ELSEWHERE_JS + r""";
    return !!m.querySelector('textarea, input:not([type="hidden"]), select, button[type="submit"], [contenteditable="true"]') ||
        /sponsorship|in-country|your (?:current )?location|limit\b/i.test(text) ||
        Array.from(m.querySelectorAll('a[href], button')).some(e => goes.test(e.innerText || '') || /^next\b/i.test(e.innerText || ''));
}"""

# what tells one step of a form from the next: its visible fields and buttons (not its error messages)
STEP_SIGNATURE_JS = r"""(m) => {
    const vis = e => !!(e.offsetParent || e.getClientRects().length);
    const fields = Array.from(m.querySelectorAll('input:not([type="hidden"]), textarea, select, [contenteditable="true"]'))
        .filter(vis).map(e => [e.tagName, e.type || '', e.name || '', e.id || '', e.placeholder || ''].join(':'));
    const buttons = Array.from(m.querySelectorAll('button')).filter(vis).map(b => (b.innerText || '').trim());
    const noise = '[role="alert"], [aria-live], [class*="error" i], [class*="invalid" i]';
    const labels = Array.from(m.querySelectorAll('label, legend, h1, h2, h3, h4, p'))
        .filter(e => vis(e) && !e.closest(noise)).map(e => (e.innerText || '').trim().slice(0, 40));
    return fields.join('|') + '#' + buttons.join('|') + '#' + labels.join('|');
}"""

# notices Wellfound shows outside the modal (toasts, banners)
NOTICES_JS = r"""() => Array.from(document.querySelectorAll('[role="alert"], [role="status"], [role="dialog"], ' +
    '[class*="toast" i], [class*="notification" i], [class*="banner" i]'))
    .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).join(' | ').slice(0, 2000)"""

MAX_STEPS = 4                # a form in more steps than this ("Next", "Next", …) is left for you

CAPTCHA_STOP = ("Wellfound is showing a captcha (bot check), so applying stopped. Open a window with "
                "`python scripts/wellfound_login.py` (add --profile NAME for a profile), solve it, then run again.")
LOGGED_OUT_STOP = ("Wellfound logged you out during the run, so applying stopped. Run again: the login is "
                   "checked at the start (or log in with `python scripts/wellfound_login.py`).")
LIMIT_STOP = "Wellfound says you have reached its application limit, so applying stopped. Try again later"


def _stop_if_blocked(page: Page, text: str = "") -> None:
    """Stop the run (not just this job) on a captcha, a logged-out page or Wellfound's application limit."""
    if page.query_selector(CAPTCHA_SEL):
        raise _Stop(CAPTCHA_STOP)
    if _on_login_page(page.url):
        raise _Stop(LOGGED_OUT_STOP)
    limit = _LIMIT_RE.search(text or "")
    if limit:
        raise _Stop(f"{LIMIT_STOP} ('{_snippet(limit.group(0), 60)}').")


def _fill_form(page: Page, modal, candidate: dict, job: dict | None = None, note=None, generate=None,
               remember: bool = True) -> FillReport:
    """Answer every empty question in the modal (engine/forms/filler.py): rules (contact, links, salary, notice,
    experience, work authorization, consent, EEO) → AI for the rest (one request per form) → honest fallback."""
    return fill_form(page, modal, candidate, job, note=note, generate=generate,
                     memory=run_memory(candidate) if remember else None)


def _handle_screening_questions(modal, candidate: dict, job: dict | None = None, generate=None) -> list[str]:
    """Answer the modal's questions from the candidate profile (see _fill_form); returns the log lines."""
    try:
        page = modal.owner_frame().page
    except Exception:
        page = None
    return _fill_form(page, modal, candidate, job, generate=generate, remember=False).logs


def _buttons(modal) -> dict:
    """The form's send and next-step buttons: {send, next, sendDisabled, nextDisabled, sendText}."""
    return modal.evaluate(FORM_BUTTONS_JS) or {}


def _log_report(report: FillReport, prefix: str = "") -> None:
    for entry in report.logs:
        log.info(f"[WF Apply] 📝 {prefix}{entry}")
    if report.missing:
        log.warning(f"[WF Apply] ⚠️  Required question(s) left empty: {'; '.join(report.missing)}")


def _next_step(page: Page, modal, seconds: float = 6.0):
    """Click "Next" and wait for the form's next step; None if the form did not move on."""
    before = modal.evaluate(STEP_SIGNATURE_JS)
    button = modal.query_selector('[data-ja-btn="next"]')
    if not button:
        return None
    _js_click_el(page, button)
    for _ in range(int(seconds / 0.5)):
        time.sleep(0.5)
        now = page.query_selector(MODAL_SEL)
        if now is None:
            return None
        if now.evaluate(STEP_SIGNATURE_JS) != before:
            time.sleep(0.5)               # let the new step render
            return page.query_selector(MODAL_SEL)
    return None


def _is_off_site(href: str) -> bool:
    host = (urlparse(href).hostname or "").lower() if href else ""
    return bool(host) and not re.search(r"(?:^|\.)(?:wellfound\.com|angel\.co)$", host)


# ── Checking the outcome ────────────────────────────────────
def _sent(page: Page) -> bool:
    if page.query_selector(SENT_IN_MODAL_SEL) or page.query_selector(APPLIED_ON_PAGE_SEL):
        return True
    return page.query_selector(MODAL_SEL + ", .ReactModal__Overlay--after-open") is None


def _wait_until_sent(page: Page, seconds: float = 8.0) -> bool:
    """True once the application shows as sent (confirmation, 'Applied' on the page, or the modal closing)."""
    time.sleep(1.5)
    for _ in range(int(seconds / 0.5)):
        try:
            if _sent(page):
                return True
        except PlaywrightError as e:
            if not _is_nav_error(e):
                raise
            _settle(page)                 # the page moved on after sending
        time.sleep(0.5)
    return False


def _wait_for_modal(page: Page, seconds: float = 8.0):
    """The apply modal once its form (or its message) has rendered; None if it never opened."""
    modal = None
    for _ in range(int(seconds / 0.5)):
        time.sleep(0.5)
        modal = page.query_selector(MODAL_SEL)
        if modal and modal.evaluate(MODAL_READY_JS):
            time.sleep(0.5)              # let the rest of the form render
            return modal
    if modal and modal.evaluate("e => (e.innerText || '').trim().length") > 10:
        return modal
    return None


def _job_page_state(page: Page):
    """('captcha' | 'login' | 'apply' | 'closed' | 'already' | 'none', apply button) for the job page as it is now."""
    if _on_login_page(page.url):
        return "login", None
    try:
        page.wait_for_selector(f"{JOB_PAGE_READY_SEL}, {CAPTCHA_SEL}", timeout=PAGE_WAIT_MS)
    except PlaywrightError as e:
        if _is_nav_error(e):
            raise
    time.sleep(1)
    if page.query_selector(CAPTCHA_SEL):
        return "captcha", None
    if _on_login_page(page.url):
        return "login", None
    btn = page.query_selector(APPLY_SEL)
    if btn:
        return "apply", btn
    if page.query_selector(CLOSED_SEL):
        return "closed", None
    if page.query_selector(ALREADY_SEL):
        return "already", None
    return "none", None


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{8,}\d")


def _snippet(text: str, limit: int = 120) -> str:
    """A short, single-line excerpt of what the modal says (contact details removed)."""
    t = _PHONE_RE.sub("<phone>", _EMAIL_RE.sub("<email>", re.sub(r"\s+", " ", text or "").strip()))
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _debug_dir() -> str:
    from engine.core.config import Config as _Base
    from engine.core.paths import data_path
    return os.path.join(_Base.setting("LOG_DIR", "") or data_path("logs"), DEBUG_SUBDIR)


def _snapshot(page: Page, job: dict, why: str) -> str:
    """Save the apply modal (HTML) and a screenshot of a form the bot could not finish; returns the HTML path.
    Saved only on this computer (logs/ is never committed); the newest DEBUG_KEEP are kept."""
    try:
        folder = _debug_dir()
        os.makedirs(folder, exist_ok=True)
        jid = re.sub(r"[^A-Za-z0-9_-]", "", str(job.get("job_id") or "job"))[:24] or "job"
        stem = os.path.join(folder, f"{datetime.now():%Y-%m-%d_%H%M%S}_{jid}")
        html = page.evaluate(f"() => (document.querySelector('{MODAL_SEL}') || document.body).outerHTML")
        note = re.sub(r"-{2,}", "-", f"{why} | {job.get('title', '')} @ {job.get('company', '')} | {job.get('apply_url', '')}")
        with open(stem + ".html", "w", encoding="utf-8") as f:
            f.write(f"<!-- {note} -->\n{html}")
        try:
            page.screenshot(path=stem + ".png")
        except PlaywrightError:
            pass
        pages = sorted(n for n in os.listdir(folder) if n.endswith(".html"))
        for old in pages[:-DEBUG_KEEP]:
            for ext in (".html", ".png"):
                try:
                    os.remove(os.path.join(folder, old[:-5] + ext))
                except OSError:
                    pass
        return stem + ".html"
    except Exception:
        return ""


# ── One job ─────────────────────────────────────────────────
def _candidate(your_name, your_role, your_skills, your_exp, your_mobile, your_linkedin, your_github) -> dict:
    from engine.core.config import Config as _Base
    candidate = {**_Base.screening_profile()}
    candidate.update({k: v for k, v in {
        "name": your_name, "role": your_role, "skills": your_skills, "exp": your_exp, "mobile": your_mobile,
    }.items() if v})
    socials = dict(candidate.get("socials") or {})
    if your_linkedin:
        socials.setdefault("linkedin", your_linkedin)
    if your_github:
        socials.setdefault("github", your_github)
    candidate["socials"] = socials
    return candidate


def _apply_once(page: Page, job: dict, result: dict, note, candidate_fn, dry_run: bool, state: dict) -> dict:
    _close_any_blocking_modal(page)
    try:
        page.goto(job["apply_url"], wait_until="load", timeout=35000)
    except PlaywrightError as e:
        if not _is_nav_error(e):
            raise
        _settle(page)          # the page sent itself elsewhere (a redirect, the login page): read where it ended up

    where, apply_btn = _with_retry(page, lambda: _job_page_state(page))
    if where == "captcha":
        raise _Stop(CAPTCHA_STOP)
    if where == "login":
        raise _Stop(LOGGED_OUT_STOP)
    if where == "closed":
        result.update(status="closed", message="Job is closed / no longer accepting applications")
        return result
    if where == "already":
        result.update(status="already_applied", message="Already applied to this job")
        return result
    if where == "none":
        result.update(status="not_available", message="Apply button not found on page (job unavailable or closed)")
        return result

    # a link's full address (a relative "/jobs/1/apply" is Wellfound's own page, not another site)
    href = apply_btn.evaluate("el => el.tagName === 'A' ? (el.href || '') : ''") or ""
    if _is_off_site(href):
        result.update(status="external_ats", is_external=True, message=f"External ATS: {href}")
        return result

    # ── Open the apply modal ──────────────────────────────────
    try:
        apply_btn.scroll_into_view_if_needed(timeout=3000)   # only for show: the JS click works either way
    except PlaywrightError as e:
        if _is_nav_error(e):
            raise
    time.sleep(0.5)
    _js_click_el(page, apply_btn)
    modal = _wait_for_modal(page)
    if not modal:
        _stop_if_blocked(page, page.evaluate(NOTICES_JS) or "")     # a captcha / login / limit instead of the form
        result.update(status="not_available", message="Apply modal did not open (unresponsive or closed)")
        return result

    modal_text = modal.evaluate("e => e.innerText || ''")
    _stop_if_blocked(page)
    restriction = next((p for p in RESTRICTIONS if p.lower() in modal_text.lower()), None)
    if restriction:
        log.info(f"[WF Apply] 🚫 Ineligible: {restriction}")
        result.update(status="ineligible", message=f"Ineligible: {restriction}")
        _close_any_blocking_modal(page)
        return result

    buttons = _buttons(modal)
    if not buttons.get("send") and not buttons.get("next"):
        _stop_if_blocked(page, modal_text)          # a message instead of a form: maybe your application limit
        external = modal.evaluate(EXTERNAL_APPLY_JS)
        if external:
            where_to = external.get("href") or "the company's own site"
            log.info(f"[WF Apply] 🔗 Applies on the company's own site: {where_to}")
            result.update(status="external_ats", is_external=True,
                          message=f"External ATS: {where_to}" if external.get("href")
                          else f"External ATS (modal says: '{_snippet(external.get('text', ''), 80)}')")
            _close_any_blocking_modal(page)
            return result
    # a send button that starts disabled usually waits for the form; it is checked again after filling
    started_disabled = bool(buttons.get("send") and buttons.get("sendDisabled"))

    # ── Answer the questions, one step of the form at a time ──
    candidate = candidate_fn()
    missing: list[str] = []
    for step in range(1, MAX_STEPS + 1):
        report = _fill_form(page, modal, candidate, job, note)
        _log_report(report, f"(step {step}) " if step > 1 else "")
        missing = report.missing
        time.sleep(random.uniform(1.0, 1.8))
        buttons = _buttons(modal)
        if buttons.get("send") or not buttons.get("next") or buttons.get("nextDisabled") or step == MAX_STEPS:
            break
        log.info(f"[WF Apply] ➡️  Step {step} filled — on to the next step of the form")
        moved = _next_step(page, modal)
        if moved is None:
            current = page.query_selector(MODAL_SEL)
            if current is None and page.query_selector(APPLIED_ON_PAGE_SEL):
                result.update(status="applied", message="Successfully applied via Wellfound")
                return result
            errors = (current.evaluate(FORM_ERRORS_JS) or []) if current else []
            _stop_if_blocked(page, " ".join(errors))
            snap = _snapshot(page, job, f"stuck on step {step} of the form")
            why = "; ".join(errors[:3]) or (f"left empty: {'; '.join(missing)}" if missing else "")
            log.warning(f"[WF Apply] ⚠️  The form did not move past step {step}"
                        + (f": {why}" if why else "") + (f"\n    Saved for a look: {snap}" if snap else ""))
            result.update(status="failed", message=f"Stuck on step {step} of the apply form" + (f": {why[:150]}" if why else ""))
            _close_any_blocking_modal(page)
            return result
        modal = moved

    send_btn = modal.query_selector('[data-ja-btn="send"]') if buttons.get("send") else None
    if not send_btn:
        modal_text = modal.evaluate("e => e.innerText || ''")
        if buttons.get("next") and not buttons.get("nextDisabled"):
            why = f"Apply form has more than {MAX_STEPS} steps"
        elif buttons.get("next"):
            why = "Next step stays disabled" + (f" (left empty: {'; '.join(missing)[:120]})" if missing else "")
        else:
            why = "Apply form not recognised (no send button)"
        snap = _snapshot(page, job, why)
        log.warning(f"[WF Apply] ⚠️  {why}. It says: '{_snippet(modal_text)}'"
                    + (f"\n    Saved for a look: {snap}" if snap else ""))
        result.update(status="failed", message=f"{why}. Modal says: '{_snippet(modal_text, 100)}'")
        _close_any_blocking_modal(page)
        return result

    if buttons.get("sendDisabled"):
        if missing:
            log.warning("[WF Apply] ⚠️  Send button stays disabled — a required question has no answer")
            result.update(status="failed", message=f"Required question(s) not answered: {'; '.join(missing)[:150]}")
        elif started_disabled:
            log.info("[WF Apply] 🚫 Send button disabled by Wellfound (location / profile restriction)")
            result.update(status="ineligible", message="Ineligible: Employer disabled application from candidate's location/profile")
        else:
            log.warning("[WF Apply] ⚠️  Submit button remained disabled after filling form")
            result.update(status="ineligible", message="Ineligible or unfilled custom constraint")
        _close_any_blocking_modal(page)
        return result

    # ── Send (or preview in dry-run) ──────────────────────────
    if dry_run:
        text = note.text if note.text else "(no intro note box in this form)"
        log.info(f"[WF Apply] 🧪 DRY-RUN: Skipping submit click. Intro note preview "
                 f"({len(text.split())} words):\n    \"{text}\"")
        result.update(status="dry_run", message=f"Dry run: simulated application for {job.get('title')}")
        _close_any_blocking_modal(page)
        return result

    state["submitted"] = True
    _js_click_el(page, send_btn)
    sent = _wait_until_sent(page)

    if not sent:
        # the form is still open: read what it complains about, answer anything still empty, send once more
        modal = page.query_selector(MODAL_SEL)
        errors = (modal.evaluate(FORM_ERRORS_JS) or []) if modal else []
        # a captcha, a logged-out page or the application limit: the next run sees whether it went through
        _stop_if_blocked(page, " ".join(errors) + " " + (page.evaluate(NOTICES_JS) or ""))
        if errors:
            log.warning(f"[WF Apply] ⚠️  The form says: {' | '.join(errors)}")
        if modal:
            report = _fill_form(page, modal, candidate, job, note)
            _log_report(report, "(2nd pass) ")
            missing = report.missing
            buttons = _buttons(modal)
            # sent again only when something new went in (an unchanged form would only be rejected again)
            if report.changed and buttons.get("send") and not buttons.get("sendDisabled") and not _sent(page):
                log.info("[WF Apply] ↻ Sending again with the missing answers filled in")
                _js_click_el(page, modal.query_selector('[data-ja-btn="send"]'))
                sent = _wait_until_sent(page)
        if not sent:
            snap = _snapshot(page, job, "form still open after sending")
            why = "; ".join(errors[:3]) or (f"left empty: {'; '.join(missing)}" if missing else "")
            result.update(status="failed", message="Modal submission incomplete (required screening question or error)"
                                                   + (f": {why[:150]}" if why else ""))
            if snap:
                log.warning(f"[WF Apply] ⚠️  Saved the form for a look: {snap}")
            _close_any_blocking_modal(page)
            return result

    result.update(status="applied", message="Successfully applied via Wellfound")
    _close_any_blocking_modal(page)
    return result


class _Note:
    """Writes the AI intro note the first time a form asks for one, then reuses it."""

    def __init__(self, write):
        self._write = write
        self.text = ""

    def __call__(self) -> str:
        if not self.text:
            self.text = self._write()
        return self.text


def auto_apply_to_job(
    page: Page,
    job: dict,
    your_name: str,
    your_role: str,
    your_skills: str,
    your_exp: str,
    ollama_base: str,
    ollama_model: str,
    max_note_words: int = 80,
    your_mobile: str = "",
    your_linkedin: str = "",
    your_github: str = "",
    dry_run: bool = False,
) -> dict:
    """
    Navigate to job page, click Apply, handle screening questions, fill intro note, submit.
    status: applied | dry_run | already_applied | closed | external_ats | ineligible | not_available |
            failed | retry (the page kept failing to load: try again next run) | stopped (captcha / browser
            closed: stop the run, nothing about this job is saved)
    """
    result = {
        "job_id":      job.get("job_id", ""),
        "title":       job.get("title", ""),
        "company":     job.get("company", ""),
        "apply_url":   job.get("apply_url", ""),
        "status":      "failed",
        "message":     "",
        "is_external": False,
    }
    if not job.get("apply_url"):
        result.update(status="not_available", message="No apply URL")
        return result

    note = _Note(lambda: _generate_intro_note(job, your_name, your_role, your_skills, your_exp,
                                              ollama_base, ollama_model, max_note_words))
    profile: dict = {}

    def candidate_fn() -> dict:
        if not profile:
            profile.update(_candidate(your_name, your_role, your_skills, your_exp,
                                      your_mobile, your_linkedin, your_github))
        return profile

    state = {"submitted": False}
    for attempt in range(1, MAX_TRIES_PER_RUN + 1):
        try:
            return _apply_once(page, job, dict(result), note, candidate_fn, dry_run, state)
        except _Stop as stop:
            _close_any_blocking_modal(page)
            result.update(status="stopped", message=str(stop))
            return result
        except Exception as e:
            short = str(e).splitlines()[0][:160] if str(e) else type(e).__name__
            if _is_closed(e):
                result.update(status="stopped", message=f"The browser window was closed ({short})")
                return result
            _close_any_blocking_modal(page)
            if state["submitted"]:
                # never send twice: whether it went through is checked on the next run ("Applied" on the page)
                result.update(status="failed", message=f"Sent, but could not confirm it went through: {short}")
                return result
            if _is_transient(e) and attempt < MAX_TRIES_PER_RUN:
                log.info(f"[WF Apply] ↻ The page kept changing ({short}) — opening this job once more")
                time.sleep(2)
                continue
            result.update(status="retry" if _is_transient(e) else "failed", message=short)
            return result
    return result
