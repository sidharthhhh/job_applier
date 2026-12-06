"""
personal/naukri/scraper/auto_apply.py
Automates the Naukri native "Apply" flow, one step at a time: job page checks (already applied, closed,
company-site apply), the Apply click, 1-click success, the screening chatbot / questionnaire (answers from
screening.py, static fields from screening_form.py) and the final confirmation. Naukri's daily limit notice is
checked at every step.
"""

import random
import re
import time

from playwright.sync_api import Page

from engine.core.log import get_logger
from personal.naukri.scraper.screening import generate_ai_screening_answer, resolve_skill_experience
from personal.naukri.scraper.screening_form import fill_form_fields

log = get_logger(__name__)


EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")


IGNORE_DOMAINS = {
    "naukri.com", "infoedge.com", "example.com", "company.com", "domain.com", "w3.org"
}


def extract_emails_from_text(text: str) -> list[str]:
    raw = EMAIL_REGEX.findall(text)
    clean = []
    for e in raw:
        d = e.split("@")[-1].lower()
        if d not in IGNORE_DOMAINS and len(e) < 60:
            clean.append(e.lower())
    return list(set(clean))


# Specific Naukri quota wording. Generic "limit exceeded" / "daily limit" also appear in job
# descriptions (rate limits, SLAs...), so they must NOT count on their own.
_LIMIT_RE = re.compile(
    r"(?:daily|application|apply|form[\s-]*fill)\s*(?:quota|limit)\s*(?:is\s*|has\s*(?:been\s*)?)?"
    r"(?:reached|exceeded|expired|exhausted|over)"
    r"|(?:your|daily)\s+quota\s+(?:is\s+|has\s+)?(?:expired|exhausted|exceeded|over)"
    r"|(?:reached|exceeded)\s+(?:your|the)\s+(?:daily|maximum)\s+(?:application|apply)?\s*(?:limit|quota)?"
    r"|maximum\s+application\s+limit",
    re.IGNORECASE,
)


# Candidate elements for Naukri's limit notice (apply banners, chatbot, toasts, error boxes).
_LIMIT_MSG_SELECTORS = (
    ".chatbot_Drawer .botMsg, .botMsg, .apply-message, [class*='apply-message'], "
    "[class*='bot-message'], [class*='server-err'], [class*='err-msg'], .err-msg, .toast, "
    "[class*='toast'], [class*='limit-exceeded'], [class*='limitExceeded'], "
    "[class*='quota-exhausted'], [class*='daily-limit'], [role='alert'], [class*='alert']"
)


def _check_naukri_limit_reached(page: Page) -> tuple[bool, str]:
    """
    Detect Naukri's daily application / form-fill limit notice.
    Only short, visible message elements (< 300 chars) with specific quota wording count,
    so job descriptions mentioning "rate limit exceeded" etc. are never a false positive.
    """
    try:
        for el in page.query_selector_all(_LIMIT_MSG_SELECTORS):
            try:
                if not el.is_visible():
                    continue
                txt = (el.inner_text() or "").strip()
                if txt and len(txt) < 300 and _LIMIT_RE.search(txt):
                    return True, f"Naukri limit notice: {txt[:150]}"
            except Exception:
                continue
    except Exception:
        pass

    # Short standalone text nodes anywhere (Naukri sometimes renders the notice in a plain div/p/span)
    try:
        hit = page.evaluate(r"""(src) => {
            const re = new RegExp(src, 'i');
            for (const el of document.querySelectorAll('div, p, span')) {
                if (el.children.length > 2) continue;          // skip containers
                const t = (el.innerText || '').trim();
                if (!t || t.length > 300) continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;  // not visible
                if (el.closest("[class*='job-desc'], [class*='JDC'], [class*='dang-inner-html'], .job-desc")) continue;
                if (re.test(t)) return t.slice(0, 150);
            }
            return '';
        }""", _LIMIT_RE.pattern)
        if hit:
            return True, f"Naukri limit notice: {hit}"
    except Exception:
        pass

    return False, ""


def _js_click_el(page: Page, element) -> None:
    """Click a Playwright element handle via JavaScript."""
    try:
        element.evaluate("""el => {
            try { el.click(); } catch (e) {}
            el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));
        }""")
    except Exception:
        pass


def _close_any_modal(page: Page) -> None:
    """Dismiss any overlay or popup via Escape key."""
    try:
        page.keyboard.press("Escape")
        time.sleep(0.3)
    except Exception:
        pass


# What the apply page can show (Naukri's own markup)
_APPLY_BUTTON = "button#apply-button:not([disabled]), button.apply-button:not([disabled])"
_ALREADY_APPLIED_ELEMENTS = ("button, [class*='already-applied'], [class*='applied-button'], [class*='applied-status'], "
                             "[class*='applied-tag']")
_ALREADY_APPLIED_NOTICE = (
    "[class*='already-applied'], "
    "[class*='applied-status'], "
    "[class*='applied-tag'], "
    "div:has-text('You have already applied'), "
    "div:has-text('You applied on'), "
    "div:has-text('Applied on'), "
    "span:has-text('Applied on'), "
    "span:has-text('Already Applied'), "
    "span:has-text('Applied')"
)
_CLOSED = (
    "div:has-text('This job is no longer active'), "
    "div:has-text('Job has expired'), "
    "span:has-text('Job Expired')"
)
_EXTERNAL_APPLY = (
    "button:has-text('Apply on company site'), "
    "a:has-text('Apply on company site'), "
    "[class*='company-site-button']"
)
_SUCCESS = (
    "[class*='success-msg'], "
    "div:has-text('Successfully applied'), "
    "div:has-text('Application sent'), "
    "div:has-text('Applied successfully')"
)
_CHATBOT = (
    ".chatbot_Drawer, .chatbot_content, .chatbot_MessageContainer, "
    ".questContainer, form[name='chatbotForm'], [class*='apply-dialog']"
)


def _done(result: dict, status: str, message: str) -> dict:
    result["status"] = status
    result["message"] = message
    return result


def _read_description_and_emails(page: Page, result: dict) -> None:
    """Full job description and recruiter contact details from the job page."""
    try:
        desc_el = page.query_selector(
            ".styles_job-desc-container__txpYf, .dang-inner-html, [class*='job-desc'], .job-desc"
        )
        full_desc = desc_el.inner_text().strip() if desc_el else ""
        result["description"] = full_desc

        body_text = page.inner_text("body")
        result["emails"] = extract_emails_from_text(body_text)
    except Exception:
        pass


def _already_applied(page: Page) -> bool:
    for b in page.query_selector_all(_ALREADY_APPLIED_ELEMENTS):
        txt = b.inner_text().strip().lower()
        if txt in ("applied", "already applied") or txt.startswith("applied on") or "already applied" in txt:
            return True
    return bool(page.query_selector(_ALREADY_APPLIED_NOTICE))


def _find_apply_button(page: Page):
    """Naukri's own Apply button: strictly a BUTTON element, never a container. None when there is none."""
    apply_btn = page.query_selector(_APPLY_BUTTON)
    if not apply_btn:
        for b in page.query_selector_all("button:not([disabled])"):
            txt = b.inner_text().strip().lower()
            if "applied" in txt or "save" in txt:
                continue
            if "apply" in txt:
                return b
    return apply_btn


def _applied_badge(page: Page) -> bool:
    """Naukri replaces the Apply button with <span class="already-applied">Applied</span> once you have applied."""
    return any("applied" in b.inner_text().strip().lower()
               for b in page.query_selector_all(".already-applied, [class*='already-applied']"))


def _one_click_succeeded(page: Page) -> bool:
    """Right after clicking Apply: did Naukri accept the application without any questions?"""
    for el in page.query_selector_all(".already-applied, [class*='already-applied']"):
        if el.inner_text().strip().lower() in ("applied", "already applied"):
            return True
    if page.query_selector(_SUCCESS):
        return True
    msg_banner = page.query_selector(".apply-message")
    if msg_banner and msg_banner.is_visible():
        b_txt = msg_banner.inner_text().strip().lower()
        return any(ok in b_txt for ok in ("successfully", "application sent", "applied")) and not any(
            bad in b_txt for bad in ("limit", "quota", "expired", "exceeded", "error", "fail")
        )
    return False


def _choose_radio(page: Page, radios: list, question: str, candidate: dict):
    """The radio option for a chatbot question, from the profile; otherwise 'Yes', otherwise the first option."""
    chosen = None
    q_bot_lower = question.lower()
    if any(w in q_bot_lower for w in ["previously", "applied before", "interviewed", "last 6 months", "cooling", "bond",
                                      "service agreement", "ex-employee", "ex employee", "former employee",
                                      "past employee", "ex-any", "worked here before", "worked before"]):
        chosen = page.query_selector(
            ".chatbot_Drawer .ssrc__label:has-text('No'), .chatbot_Drawer label:has-text('No')"
        )
    elif any(w in q_bot_lower for w in ["having pf", "have pf", "provident fund", "pf deduction", "epf", "uan"]):
        yn = "Yes" if candidate.get("has_pf") else "No"
        chosen = page.query_selector(
            f".chatbot_Drawer .ssrc__label:has-text('{yn}'), .chatbot_Drawer label:has-text('{yn}')"
        )
    elif any(w in q_bot_lower for w in ["notice", "days", "joining"]):
        if candidate.get("immediate_joiner"):
            pats = ["immediate", "15 days or less", "0 day", "less than 15", "within 15", "15 days"]
        else:
            nd = str(candidate.get("notice_days", ""))
            month = {"30": "1 month", "60": "2 month", "90": "3 month"}.get(nd, "")
            pats = [p for p in (nd, month) if p]
        for pat in pats:
            chosen = next((r for r in radios if pat in r.inner_text().lower()), None)
            if chosen:
                break
    else:
        skill_yrs = resolve_skill_experience(q_bot_lower, candidate)
        if skill_yrs is not None:
            try:
                whole = int(float(skill_yrs))
            except ValueError:
                whole = 0
            pats = [skill_yrs, f"{whole}-{whole + 1}", f"{whole} to {whole + 1}",
                    f"{whole}+", f"{max(whole - 1, 0)}-{whole}", str(whole)]
            for pat in pats:
                chosen = next((r for r in radios if pat in r.inner_text().lower()), None)
                if chosen:
                    break
    if not chosen:
        chosen = page.query_selector(".chatbot_Drawer .ssrc__label:has-text('Yes'), .chatbot_Drawer label:has-text('Yes')")
    if not chosen and radios:
        chosen = radios[0]
    return chosen


def _answer_screening_chatbot(page: Page, job: dict, candidate: dict) -> tuple[bool, str]:
    """
    Answer Naukri's screening chatbot / questionnaire, one turn at a time (at most 8): radio options and text
    answers from the profile (+ the shared AI chain for open questions), static form fields, then Send.
    Returns (finished, limit_notice). limit_notice is set when Naukri's daily limit shows up (the dialog is closed).
    """
    for turn in range(8):
        drawer = page.query_selector(".chatbot_Drawer, .chatbot_content, .questContainer, form[name='chatbotForm']")
        if not drawer or not drawer.is_visible():
            return turn > 0, ""

        # Check if limit reached during screening form
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            _close_any_modal(page)
            return False, limit_reason

        # Check what question was asked by the chatbot
        bot_msgs = page.query_selector_all(".chatbot_Drawer .botMsg, .botMsg, [class*='quest-text'], [class*='question-text']")
        latest_q = bot_msgs[-1].inner_text().strip() if bot_msgs else ""

        # Check if completion message
        if any(w in latest_q.lower() for w in ["successfully applied", "application sent", "applied successfully",
                                               "thank you for applying"]):
            return True, ""

        # 1. Answer Radio options if present
        radios = page.query_selector_all(".chatbot_Drawer .ssrc__label, .chatbot_Drawer label, .questContainer input[type='radio']")
        if radios:
            chosen = _choose_radio(page, radios, latest_q, candidate)
            if chosen:
                try:
                    chosen.click(timeout=1500)
                except Exception:
                    _js_click_el(page, chosen)
                time.sleep(0.8)

        # 2. Answer text inputs inside chatbot from profile (+ shared AI chain for open questions)
        text_input = page.query_selector(
            ".chatbot_Drawer .textArea[contenteditable='true'], "
            ".chatbot_Drawer input[type='text'], .chatbot_Drawer textarea, "
            ".questContainer input[type='text'], .questContainer textarea"
        )
        if text_input and text_input.is_visible():
            try:
                ai_answer = generate_ai_screening_answer(
                    question=latest_q,
                    candidate=candidate,
                    job=job,
                )
                log.info(f"[Naukri Apply] 🤖 Screening Answer: \"{ai_answer}\"")
                text_input.click()
                time.sleep(0.3)
                page.keyboard.type(ai_answer, delay=15)
                time.sleep(0.8)
            except Exception as err:
                log.warning(f"[Naukri Apply] ⚠️ Error typing answer: {err}")

        # Also run general form solver for static inputs if any
        for fl in fill_form_fields(page, candidate):
            log.info(f"[Naukri Apply] 📝 {fl}")

        # 3. Click Send / Save button
        send_btn = page.query_selector(
            ".chatbot_Drawer .sendMsg, .chatbot_Drawer .send, "
            ".chatbot_Drawer button:has-text('Save'), .chatbot_Drawer button:has-text('Submit'), "
            ".chatbot_content button:has-text('Submit'), .chatbot_content button:has-text('Save and Apply'), "
            ".chatbot_content button:has-text('Next'), form[name='chatbotForm'] button[type='submit']"
        )
        if send_btn:
            try:
                send_btn.click(timeout=2000)
            except Exception:
                _js_click_el(page, send_btn)
            time.sleep(random.uniform(2.5, 3.5))

        # Check if limit exceeded after sending answer
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            _close_any_modal(page)
            return False, limit_reason

        # Check if succeeded
        if _applied_badge(page) or page.query_selector(
            ".apply-message, div:has-text('Successfully applied'), "
            "div:has-text('Application sent')"
        ):
            return True, ""
    return False, ""


def auto_apply_to_job(page: Page, job: dict, candidate: dict, **_ignored) -> dict:
    """
    Apply to a Naukri job:
    1. Checks if already applied, closed, or applied on the company's own site (external ATS).
    2. Clicks Apply.
    3. Handles screening chatbot / questionnaire from the profile (+ shared AI chain for open questions).
    4. Confirms application.
    Naukri's daily limit notice is checked at every step (status "limit_reached").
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

    try:
        url = job.get("apply_url", "")
        if not url:
            return _done(result, "failed", "No apply URL")

        page.goto(url, wait_until="domcontentloaded", timeout=35000)
        time.sleep(random.uniform(2.0, 3.0))

        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            return _done(result, "limit_reached", limit_reason)

        _read_description_and_emails(page, result)

        if _already_applied(page):
            return _done(result, "already_applied", "Already applied to this job")
        if page.query_selector(_CLOSED):
            return _done(result, "closed", "Job has expired / no longer active")
        if page.query_selector(_EXTERNAL_APPLY):
            result["is_external"] = True
            return _done(result, "external_ats", "External ATS (Company site apply)")

        apply_btn = _find_apply_button(page)
        if not apply_btn:
            return _done(result, "failed", "Apply button not found on page")

        # Scroll into view and click
        apply_btn.scroll_into_view_if_needed()
        time.sleep(0.5)
        try:
            apply_btn.click(timeout=3000)
        except Exception:
            _js_click_el(page, apply_btn)
        time.sleep(random.uniform(2.5, 3.5))

        # 1. Check FIRST if daily application / quota / form fill limit is reached
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            return _done(result, "limit_reached", limit_reason)

        # 2. Applied in one click (no questions)?
        if _one_click_succeeded(page):
            return _done(result, "applied", "Applied successfully via 1-click apply")

        # 3. Screening questionnaire or chatbot
        chatbot_solved = False
        if page.query_selector(_CHATBOT):
            log.info("[Naukri Apply] 📝 Screening questionnaire detected — solving answers...")
            chatbot_solved, limit_reason = _answer_screening_chatbot(page, job, candidate)
            if limit_reason:
                return _done(result, "limit_reached", limit_reason)

        # Final verification
        post_applied = _applied_badge(page) or page.query_selector(
            "div:has-text('Successfully applied'), "
            "div:has-text('Application sent')"
        )
        apply_btn_still_there = _find_apply_button(page)

        # Check if daily limit reached before marking failure
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            return _done(result, "limit_reached", limit_reason)

        if post_applied:
            _done(result, "applied", "Successfully applied via Naukri")
        elif chatbot_solved:
            _done(result, "applied", "Application submitted via screening chatbot")
        elif not apply_btn_still_there:
            _done(result, "applied", "Application submitted")
        else:
            _done(result, "failed", "Application incomplete — screening questions required manual response")

    except Exception as e:
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            return _done(result, "limit_reached", limit_reason)
        result["status"]  = "failed"
        result["message"] = str(e)[:200]
        _close_any_modal(page)

    return result
