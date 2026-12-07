"""
personal/wellfound/scraper/auto_apply.py
Automates the Wellfound native "Apply" button + modal submission.

Key Features:
1. Waits for React to mount the Apply button.
2. Detects and dismisses any blocking modal/overlay before and after actions.
3. React modal overlay intercepts pointer events, so we use
   JavaScript element.click() / dispatchEvent instead of Playwright .click()
   to bypass overlay blocking.
4. Detects ineligibility early:
   - Visa sponsorship not offered & candidate outside country
   - Location / timezone restrictions
   - Form submit button disabled by Wellfound
5. Handles custom screening questions inside the modal:
   - Textareas: Tailored pitch / intro note / 'Why us' answers
   - Text inputs: Phone, LinkedIn, GitHub, Portfolio, Salary, Experience
   - Radio buttons: Work auth (Yes), Sponsorship required (No), Relocation (Yes)
   - Checkboxes: Terms / consent acknowledgments
6. Accurate success verification:
   - Success = Modal closes OR confirmation text ('Application sent') OR main page 'Applied'
   - Clean dismissal: Uses 'Escape' key and close buttons so next job starts cleanly
"""

import random
import sys
import time

import requests
from playwright.sync_api import Page

from engine.core.log import get_logger

log = get_logger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _js_click_el(page: Page, element) -> None:
    """Click a Playwright element handle via JavaScript — bypasses overlay."""
    try:
        element.evaluate("""el => {
            try { el.click(); } catch (e) {}
            el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));
        }""")
    except Exception:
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


# Page script 1: list every unanswered question in the apply modal (text boxes, radios, checkboxes, dropdowns),
# tagging each field with data-ja-qid so the answers can be put back exactly where they belong.
EXTRACT_QUESTIONS_JS = r"""(m) => {
    const qs = [];
    let n = 0;
    // a retry must never reuse markers from an earlier pass (answers would land in the wrong field)
    for (const old of m.querySelectorAll('[data-ja-qid]')) {
        old.removeAttribute('data-ja-qid'); old.removeAttribute('data-ja-opt'); old.removeAttribute('data-ja-index');
    }
    const textOf = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
    const esc = s => (window.CSS && CSS.escape) ? CSS.escape(s) : s.replace(/"/g, '\\"');
    const visible = el => !!(el.offsetParent || el.getClientRects().length);
    function labelFor(el, exclude) {
        // for a radio/checkbox, its own <label for> / aria-label is the OPTION text, not the question
        const isOption = el.type === 'radio' || el.type === 'checkbox';
        if (el.id && !isOption) {
            const l = m.querySelector(`label[for="${esc(el.id)}"]`);
            if (l && textOf(l)) return textOf(l);
        }
        const al = isOption ? '' : el.getAttribute('aria-label');
        if (al && al.trim()) return al.trim();
        const lb = el.getAttribute('aria-labelledby');
        if (lb) {
            const t = lb.split(/\s+/).map(id => textOf(document.getElementById(id))).join(' ').trim();
            if (t) return t;
        }
        const fs = el.closest('fieldset');
        if (fs) { const lg = fs.querySelector('legend'); if (lg && textOf(lg)) return textOf(lg); }
        const wrap = el.closest('label');
        if (wrap && el.type !== 'radio' && el.type !== 'checkbox' && textOf(wrap)) return textOf(wrap);
        let p = el.parentElement;
        for (let i = 0; i < 6 && p && p !== m; i++) {
            for (const h of p.querySelectorAll('label, legend, [class*="label"], [class*="title"], [class*="question"]')) {
                if (h.contains(el) || h.querySelector('input, textarea, select')) continue;
                const t = textOf(h);
                if (t && !(exclude || []).includes(t)) return t;
            }
            p = p.parentElement;
        }
        return '';
    }
    const required = (el, q) => !!(el.required || el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(q || ''));

    for (const el of m.querySelectorAll('textarea, input')) {
        const t = (el.type || 'text').toLowerCase();
        if (el.tagName !== 'TEXTAREA' &&
            ['hidden', 'submit', 'button', 'file', 'radio', 'checkbox', 'password', 'search', 'image', 'reset'].includes(t)) continue;
        if (el.disabled || el.readOnly || !visible(el) || (el.value && el.value.trim())) continue;
        // searchable dropdowns (react-select, location typeahead) are not free-text questions: typing an answer
        // into them would only filter the list, so they are left for the site's own default / the person
        if (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete') ||
            el.closest('[role="combobox"], [class*="select__"], [class*="Select-"]')) continue;
        const qid = 'q' + (++n);
        el.setAttribute('data-ja-qid', qid);
        const q = labelFor(el) || '';
        const kind = el.tagName === 'TEXTAREA' ? 'textarea' : (['email', 'tel', 'url', 'number'].includes(t) ? t : 'text');
        qs.push({qid, kind, question: q, placeholder: el.placeholder || '', options: [],
                 required: required(el, q), maxlength: el.maxLength > 0 ? el.maxLength : null});
    }

    const groups = {};
    let anon = 0;
    for (const el of m.querySelectorAll('input[type="radio"], input[type="checkbox"]')) {
        if (el.disabled) continue;
        const key = el.type + ':' + (el.name || ('__anon' + (++anon)));
        (groups[key] = groups[key] || []).push(el);
    }
    const optText = e => textOf(e.closest('label')) ||
        (e.id && textOf(m.querySelector(`label[for="${esc(e.id)}"]`))) || textOf(e.parentElement) || e.value || '';
    for (const key in groups) {
        const els = groups[key];
        if (els[0].type === 'radio' && els.some(e => e.checked)) continue;
        if (els[0].type === 'checkbox' && els.every(e => e.checked)) continue;
        const qid = 'q' + (++n);
        els.forEach((e, i) => { e.setAttribute('data-ja-qid', qid); e.setAttribute('data-ja-opt', String(i)); });
        const options = els.map(optText);
        let kind = els[0].type === 'radio' ? 'radio' : (els.length > 1 ? 'checkboxes' : 'checkbox');
        let q = labelFor(els[0], options);
        if (kind === 'checkbox' && (!q || q === options[0])) q = options[0];
        qs.push({qid, kind, question: q, placeholder: '', options: kind === 'checkbox' ? [] : options,
                 required: els.some(e => e.required), maxlength: null});
    }

    for (const sel of m.querySelectorAll('select')) {
        if (sel.disabled || (sel.selectedIndex > 0 && sel.value)) continue;
        const qid = 'q' + (++n);
        sel.setAttribute('data-ja-qid', qid);
        const options = [], index = [];
        for (let i = 0; i < sel.options.length; i++) {
            const o = sel.options[i], t = (o.text || '').trim();
            if (i === 0 && (!o.value || /^(select|choose|please|--|-)/i.test(t))) continue;
            options.push(t); index.push(i);
        }
        sel.setAttribute('data-ja-index', JSON.stringify(index));
        qs.push({qid, kind: 'select', question: labelFor(sel), placeholder: '', options,
                 required: !!sel.required, maxlength: null});
    }
    return qs;
}"""

# Page script 2: apply the decided answers (option answers arrive as option indexes, never as free text).
FILL_ANSWERS_JS = r"""(m, plan) => {
    const done = [];
    function setVal(el, val) {
        const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
        if (setter) setter.call(el, val); else el.value = val;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        el.dispatchEvent(new Event('blur', { bubbles: true }));
    }
    function tick(e) {
        if (e.checked) return;
        try { (e.closest('label') || e).click(); } catch (x) {}
        if (!e.checked) { e.checked = true; e.dispatchEvent(new Event('change', { bubbles: true })); }
    }
    for (const step of plan) {
        const els = Array.from(m.querySelectorAll(`[data-ja-qid="${step.qid}"]`));
        if (!els.length) continue;
        if (step.kind === 'select') {
            const sel = els[0];
            const map = JSON.parse(sel.getAttribute('data-ja-index') || '[]');
            const real = map[step.indexes[0]];
            if (real !== undefined) {
                sel.selectedIndex = real;
                sel.dispatchEvent(new Event('change', { bubbles: true }));
                done.push(step.qid);
            }
        } else if (step.kind === 'radio' || step.kind === 'checkboxes' || step.kind === 'checkbox') {
            for (const e of els) {
                if (step.indexes.includes(Number(e.getAttribute('data-ja-opt') || '0'))) tick(e);
            }
            done.push(step.qid);
        } else {
            setVal(els[0], step.value);
            done.push(step.qid);
        }
    }
    return done;
}"""


def _handle_screening_questions(modal, candidate: dict, job: dict | None = None, generate=None) -> list[str]:
    """
    Answer the apply modal's questions from the candidate profile:
    rules (contact, social links, salary, notice, experience, work authorization, consent, EEO)
    → AI for the rest (one request per form, options only) → sensible fallback (never a bare "Yes").
    """
    from engine.ai.form_answers import answer_questions, fill_plan

    questions = modal.evaluate(EXTRACT_QUESTIONS_JS) or []
    if not questions:
        return []
    answers, logs = answer_questions(questions, candidate, job or {}, intro_note=candidate.get("intro_note", ""),
                                     generate=generate)
    modal.evaluate(FILL_ANSWERS_JS, fill_plan(questions, answers))
    return logs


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
    Uses JS click to bypass React modal overlay blocking.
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
        # Clean up any leftover overlay before navigation
        _close_any_blocking_modal(page)

        url = job.get("apply_url", "")
        if not url:
            result["status"]  = "not_available"
            result["message"] = "No apply URL"
            return result

        page.goto(url, wait_until="load", timeout=35000)

        # Wait up to 6 seconds for Apply button or status to mount in React DOM
        try:
            page.wait_for_selector(
                "button:has-text('Apply'), "
                "a:has-text('Apply'), "
                "[data-test='apply-button'], "
                "button:has-text('Applied')",
                timeout=6000
            )
        except Exception:
            pass
        time.sleep(1)

        # ── Find Active Apply button first ────────────────────────
        apply_btn = page.query_selector(
            "button:has-text('Apply'):not([disabled]), "
            "button:has-text('Easy Apply'):not([disabled]), "
            "[data-test='apply-button']:not([disabled]), "
            "a:has-text('Apply'):not([disabled]), "
            "a[href*='/jobs/'][href*='/apply']:not([disabled])"
        )

        if not apply_btn:
            # Check if job is closed / expired
            closed_el = page.query_selector(
                "div:has-text('no longer accepting applications'), "
                "div:has-text('This job is closed'), "
                "span:has-text('Job Closed')"
            )
            if closed_el:
                result["status"]  = "closed"
                result["message"] = "Job is closed / no longer accepting applications"
                return result

            # If no active Apply button, check if it's already applied or shows Undo
            already = page.query_selector(
                "button:has-text('Undo'), "
                "div:has-text('Undo ·'), "
                "button[disabled]:has-text('Applied'), "
                "div:has-text('You applied on'), "
                "div:has-text('Application submitted')"
            )
            if already:
                result["status"]  = "already_applied"
                result["message"] = "Already applied to this job"
                return result

            result["status"]  = "not_available"
            result["message"] = "Apply button not found on page (job unavailable or closed)"
            return result

        # Check if external ATS link
        tag  = apply_btn.evaluate("el => el.tagName.toLowerCase()")
        href = apply_btn.get_attribute("href") or ""
        if tag == "a" and href and "wellfound.com" not in href:
            result["status"]      = "external_ats"
            result["is_external"] = True
            result["message"]     = f"External ATS: {href}"
            return result

        # ── Click Apply via JS (bypasses overlay) ─────────────────
        apply_btn.scroll_into_view_if_needed()
        time.sleep(0.5)
        _js_click_el(page, apply_btn)

        # ── Wait for modal content to render (innerText > 0) ──────
        modal = None
        for _ in range(12):
            time.sleep(0.5)
            modal = page.query_selector(".ReactModal__Content")
            if modal:
                text_len = modal.evaluate("e => (e.innerText || '').trim().length")
                if text_len > 10:
                    break

        if not modal:
            result["status"]  = "not_available"
            result["message"] = "Apply modal did not open (unresponsive or closed)"
            return result

        # ── Check for Ineligibility / Location Restrictions ───────
        modal_text = modal.evaluate("e => e.innerText")
        restriction_match = None
        for phrase in [
            "does not offer visa sponsorship",
            "requires all remote workers to be in-country",
            "not accepting applications from your current location",
            "Your profile indicates you require sponsorship",
        ]:
            if phrase.lower() in modal_text.lower():
                restriction_match = phrase
                break

        submit_btn = modal.query_selector(
            "button[type='submit'], "
            "button:has-text('Send application'), "
            "button:has-text('Submit application'), "
            "button:has-text('Submit'), "
            "button:has-text('Send')"
        )

        # If restricted or submit button disabled from start
        if restriction_match or (submit_btn and submit_btn.get_attribute("disabled") is not None):
            reason = restriction_match or "Employer disabled application from candidate's location/profile"
            log.info(f"[WF Apply] 🚫 Ineligible: {reason}")
            result["status"]  = "ineligible"
            result["message"] = f"Ineligible: {reason}"
            _close_any_blocking_modal(page)
            return result

        # ── Prepare Candidate Information for Screening ───────────
        intro_note = _generate_intro_note(
            job, your_name, your_role, your_skills, your_exp,
            ollama_base, ollama_model, max_note_words
        )

        from engine.core.config import Config as _Base
        candidate_data = {**_Base.screening_profile()}
        candidate_data.update({k: v for k, v in {
            "name": your_name, "role": your_role, "skills": your_skills, "exp": your_exp,
            "mobile": your_mobile,
        }.items() if v})
        socials = dict(candidate_data.get("socials") or {})
        if your_linkedin:
            socials.setdefault("linkedin", your_linkedin)
        if your_github:
            socials.setdefault("github", your_github)
        candidate_data["socials"] = socials
        candidate_data["intro_note"] = intro_note

        # ── Auto-fill screening questions & textareas ─────────────
        screening_logs = _handle_screening_questions(modal, candidate_data, job)
        for entry in screening_logs:
            log.info(f"[WF Apply] 📝 {entry}")

        time.sleep(random.uniform(1.0, 1.8))

        # Re-query submit button
        submit_btn = modal.query_selector(
            "button[type='submit'], "
            "button:has-text('Send application'), "
            "button:has-text('Submit application'), "
            "button:has-text('Submit'), "
            "button:has-text('Send')"
        )

        if not submit_btn:
            result["status"]  = "not_available"
            result["message"] = "Submit button not found in modal"
            _close_any_blocking_modal(page)
            return result

        # Check if submit button is still disabled
        if submit_btn.get_attribute("disabled") is not None:
            log.warning("[WF Apply] ⚠️  Submit button remained disabled after filling form")
            result["status"]  = "ineligible"
            result["message"] = "Ineligible or unfilled custom constraint"
            _close_any_blocking_modal(page)
            return result

        # ── Click Submit (or preview in dry-run) ──────────────────
        if dry_run:
            log.info(f"[WF Apply] 🧪 DRY-RUN: Skipping submit click. "
                     f"Intro note preview ({len(intro_note.split())} words):\n    \"{intro_note}\"")
            result["status"]  = "dry_run"
            result["message"] = f"Dry run: simulated application for {job.get('title')}"
            _close_any_blocking_modal(page)
            return result

        _js_click_el(page, submit_btn)
        time.sleep(random.uniform(2.5, 3.5))

        # ── Accurate Success / Failure Verification ───────────────
        # 1. Success confirmation text inside modal
        modal_success = page.query_selector(
            ".ReactModal__Content :has-text('Application sent'), "
            ".ReactModal__Content :has-text('Your application was sent'), "
            ".ReactModal__Content :has-text('Application submitted')"
        )

        # 2. Main page Apply button switched to 'Applied' or shows 'Undo'
        page_success = page.query_selector(
            "button:has-text('Undo'), "
            "div:has-text('Undo ·'), "
            "button[disabled]:has-text('Applied'), "
            "div:has-text('You applied on')"
        )

        # 3. Modal closed completely (.ReactModal__Content is gone)
        modal_still_open = page.query_selector(".ReactModal__Content, .ReactModal__Overlay--after-open") is not None

        if modal_success or page_success or not modal_still_open:
            result["status"]  = "applied"
            result["message"] = "Successfully applied via Wellfound"
            _close_any_blocking_modal(page)
        else:
            result["status"]  = "failed"
            result["message"] = "Modal submission incomplete (required screening question or error)"
            _close_any_blocking_modal(page)

    except Exception as e:
        result["status"]  = "failed"
        result["message"] = str(e)[:200]
        _close_any_blocking_modal(page)

    return result
