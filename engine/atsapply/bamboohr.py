"""
engine/atsapply/bamboohr.py — apply on a BambooHR job page (https://<company>.bamboohr.com/careers/<id>).

    result = apply_bamboohr(page, job, candidate, note=..., dry_run=False, wait_s=180)

BambooHR pages all work the same way: "Apply for This Job" opens #job-application-form on the page, with the
usual fields (name, email, phone, address, desired pay, website, LinkedIn, referral), the company's own
questions, a resume upload and usually a reCAPTCHA "I'm not a robot" box. So:
  - the form is filled by the shared form filler; the resume goes into the Resume upload by name (its file box
    has no label), and the file name showing on the form is checked
  - the hidden "Please leave this field blank" bot trap is locked so nothing can type into it
  - the captcha is yours: the window shows it, you tick it, and the bot presses Submit straight after
    (wait_s = 0: the job is kept for you with the form filled)
  - sent = BambooHR's thank-you text, or the site accepting the form (career_site._after_send)
Statuses as in forms.py; --dry-run fills without sending.
"""

from __future__ import annotations

import os
import re
import time

from engine.atsapply.career_site import (
    _CLOSED,
    _after_send,
    _clickable,
    _filled_count,
    _gone,
    _post_watch,
    captcha_pending,
    submit_after_captcha,
)
from engine.atsapply.forms import _BAMBOO_JOB, _errors, _text, is_done, job_key, wait_for_you
from engine.atsapply.popups import tidy
from engine.core.log import get_logger
from engine.forms.filler import fill_form, run_memory

log = get_logger("ats_apply")

FORM = "#job-application-form, form:has(input[name='firstName'])"
_OPEN = re.compile(r"^\s*apply(?: for this job| now)?\s*$", re.I)
_SUBMIT = re.compile(r"^\s*submit(?: application)?\s*$", re.I)
_LOCK_TRAP_JS = r"""f => { let n = 0;
  for (const e of f.querySelectorAll('input')) {
    const lab = e.id ? f.querySelector(`label[for="${CSS.escape(e.id)}"]`) : null;
    const p = e.parentElement;               // its own wrapper only: never a block holding other fields
    const own = p && p.querySelectorAll('input, textarea, select').length === 1 ? (p.innerText || '') : '';
    const said = [(lab && lab.innerText) || '', e.getAttribute('aria-label') || '', e.placeholder || '', own].join(' ');
    if (/^nickname_/i.test(e.name || '') || /leave (?:this )?(?:field )?blank/i.test(said)) { e.readOnly = true; e.tabIndex = -1; n++; }
  }
  return n; }"""
# the Resume upload: the file box in the block that says "Resume" (not "Cover Letter")
_RESUME_BOX_JS = r"""f => {
  const boxes = [...f.querySelectorAll('input[type="file"]')];
  const near = e => { let p = e; for (let i = 0; i < 6 && p; i++) { p = p.parentElement; const t = (p && p.innerText) || '';
    if (/resume|\bcv\b/i.test(t) && !/cover letter/i.test(t)) return true; if (/cover letter/i.test(t)) return false; } return false; };
  const i = boxes.findIndex(near);
  const pick = i >= 0 ? i : (boxes.length ? 0 : -1);
  if (pick >= 0) boxes[pick].setAttribute('data-ja-resume', '1');
  return pick; }"""


def job_page(url: str) -> str:
    """https://<company>.bamboohr.com/careers/<id>, from any BambooHR job link (old /jobs/view.php?id= too)."""
    m = _BAMBOO_JOB.match(url or "")
    return f"https://{m.group(1).lower()}.bamboohr.com/careers/{m.group(2)}" if m else url


def _upload_resume(page, form, resume: str) -> bool:
    if not (resume and os.path.isfile(resume)):
        return False
    try:
        if form.evaluate(_RESUME_BOX_JS) < 0:
            return False
        page.set_input_files('[data-ja-resume="1"]', resume, timeout=10000)
    except Exception:
        return False
    name = os.path.basename(resume)
    end = time.time() + 12
    while time.time() < end:                        # the form shows the file once BambooHR has taken it
        time.sleep(1)
        if name.lower() in (form.inner_text() or "").lower():
            return True
    return "no file selected" not in (form.inner_text() or "").lower()


def apply_bamboohr(page, job: dict, candidate: dict, note=None, dry_run: bool = False, wait_s: int = 0,
                   generate=None) -> dict:
    """Apply to one BambooHR job (statuses as in forms.py)."""
    url = job_page(str(job.get("url") or ""))
    result = {"key": job_key(job), "title": job.get("title", ""), "company": job.get("company", ""), "board": "bamboohr",
              "job_url": job.get("url", ""), "form_url": url, "status": "failed", "message": "", "missing": []}
    resume = str(candidate.get("resume_path") or "")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        tidy(page)
        job_id = url.rsplit("/", 1)[-1]
        if _CLOSED.search(_text(page)[:3000]) or f"/careers/{job_id}" not in page.url:
            result.update(status="closed", message="the job is no longer open")
            return result
        form = page.query_selector(FORM)
        if form is None or not form.is_visible():
            button = _clickable(page, _OPEN)
            if button is None:
                result.update(status="needs_you", message="no 'Apply for This Job' button on the BambooHR page")
                return result
            button.click(timeout=5000)
            end = time.time() + 15
            while time.time() < end and (form is None or not form.is_visible()):
                time.sleep(1)
                form = page.query_selector(FORM)
        if form is None or not form.is_visible():
            result.update(status="needs_you", message="the BambooHR application form did not open")
            return result
        time.sleep(1.5)
        if form.evaluate(_LOCK_TRAP_JS):
            log.info("[ATS Apply]     🪤 Bot-trap box left empty (locked)")
        attached = _upload_resume(page, form, resume)
        log.info(f"[ATS Apply]     [profile] Resume/CV → {os.path.basename(resume) if attached else '— NOT attached'}")
        report = fill_form(page, form, {**candidate}, job, note=note, generate=generate, memory=run_memory(candidate))
        for line in report.logs:
            log.info(f"[ATS Apply]     {line}")
        missing = list(report.missing)
        if not attached:
            missing.append("Resume (could not attach the file)")
        result["missing"] = missing
        result["asked"] = [{"question": line.split("] ", 1)[-1].split(" → ")[0], "answered_by": line[1:line.index("]")],
                            "answer": line.split(" → ", 1)[-1], "options": ""}
                           for line in report.logs if line.startswith(("[ai", "[missing", "[fallback"))]
        if dry_run:
            result.update(status="dry_run", message="filled, not sent (dry run)"
                          + (f"; {len(missing)} question(s) left for you" if missing else ""))
            return result
        if missing:
            why = f"Answer {len(missing)} question(s) the profile can't"
            if wait_s and wait_for_you(page, why, wait_s):
                result.update(status="applied", message="sent after you finished it")
                return result
            result.update(status="needs_you", message=why.lower() + ": open the page to finish it")
            return result
        if captcha_pending(page):                     # BambooHR's "I'm not a robot": yours to tick
            if not wait_s:
                result.update(status="needs_you", resume="captcha_submit",
                              message="tick “I'm not a robot” on the form, then the bot sends it: open the link")
                return result
            status, message = submit_after_captcha(page, form, wait_s)
            result.update(status=status, message=message)
            return result
        button = _clickable(form, _SUBMIT) or _clickable(page, _SUBMIT)
        if button is None:
            result.update(status="needs_you", message="filled, but no Submit Application button found: open it to send")
            return result
        before = page.url
        posts, stop_watch = _post_watch(page)
        filled = _filled_count(form)
        try:
            button.click(timeout=5000)
            outcome = _after_send(page, None, form, before, posts, filled)
        finally:
            stop_watch()
        if outcome or is_done(page):
            result.update(status="applied", message=outcome or "sent")
            return result
        errors = [] if _gone(form) else _errors(form)
        if captcha_pending(page) and wait_s:          # the captcha appeared only after Submit
            status, message = submit_after_captcha(page, form, wait_s)
            result.update(status=status, message=message)
            return result
        why = ("Fix what the form marked: " + "; ".join(errors)[:150]) if errors else \
            "sent, but BambooHR showed no confirmation: check it"
        if wait_s and wait_for_you(page, why, wait_s):
            result.update(status="applied", message="sent by you")
            return result
        result.update(status="needs_you", message=why)
        return result
    except Exception as err:
        short = str(err).splitlines()[0][:160] if str(err) else type(err).__name__
        closed = "closed" in short.lower() and ("target" in short.lower() or "browser" in short.lower())
        result.update(status="stopped" if closed else "failed", message=short)
        return result
