"""
engine/atsapply/zoho.py — apply on a Zoho Recruit job page (https://<company>.zohorecruit.<in|com|eu>/jobs/Careers/<id>).

    result = apply_zoho(page, job, candidate, note=..., dry_run=False, wait_s=180)

Zoho Recruit career pages share one layout: "I'm interested" opens the application form on the page. Its fields
are named rec-form_<id> with the question in a label before them; picklists are Zoho's own <lyte-dropdown>
(some with a search box, e.g. City); uploads are Resume (required), Photo, and an optional "Autofill" box that
would re-read your resume over the answers. So:
  - text boxes are filled by the shared form filler (the picklists' search boxes and the skills box are locked
    while it runs, the Autofill and Photo uploads are switched off)
  - each empty picklist is opened and answered: from your profile when it has a search box (city, postal code,
    country, state), else the options are answered like any list question (AI only for required ones)
  - Zoho wants plain numbers: "Experience in Years" gets your years, salaries are written in rupees
    (9 LPA → 900000), and the mobile number goes without +91 when the country code is shown next to it
  - the resume goes into the Resume upload; consent boxes ("I agree to the privacy policy") are ticked
  - before Submit every starred question is checked; a form with one still empty is never sent
  - a captcha is yours to tick; the bot presses Submit straight after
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
from engine.atsapply.forms import _ZOHO_JOB, _errors, _text, is_done, job_key, wait_for_you
from engine.atsapply.popups import tidy
from engine.core.log import get_logger
from engine.forms.filler import best_match, fill_form, run_memory

log = get_logger("ats_apply")

FORM = "form:has([name^='rec-form_'])"
_OPEN = re.compile(r"^\s*(?:i'?m interested|apply(?: now| for this job)?)\s*$", re.I)
_SUBMIT = re.compile(r"^\s*submit(?: (?:my )?application)?\s*$", re.I)
_CONSENT = re.compile(r"agree|consent|privacy|terms|accept", re.I)

# the label before each element, in page order (Zoho puts the question in a <label> ahead of the field)
_LABELS_JS = r"""(f) => {
  const labels = [...f.querySelectorAll('label')].filter(l => (l.innerText || '').trim());
  const before = el => { let hit = ''; for (const l of labels) {
      if (l.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) hit = l.innerText; else break; }
    return hit.replace(/\s+/g, ' ').trim(); };
  let n = 0;
  const out = [];
  for (const el of f.querySelectorAll('lyte-dropdown, input[name^="rec-form_"], lyte-checkbox')) {
    if (!(el.offsetParent || el.getClientRects().length)) continue;
    const id = 'z' + (++n);
    el.setAttribute('data-ja-z', id);
    const tag = el.tagName.toLowerCase();
    const kind = tag === 'lyte-dropdown' ? 'dropdown' : tag === 'lyte-checkbox' ? 'checkbox' : 'text';
    out.push({id, kind, label: before(el), value: kind === 'text' ? el.value : (el.innerText || '').trim(),
              search: kind === 'dropdown' && !!el.querySelector('input'),
              checked: kind === 'checkbox' && !!(el.querySelector('input') || {}).checked,
              text: kind === 'checkbox' ? (el.innerText || '').trim().slice(0, 120) : ''});
  }
  return out; }"""

# starred questions still empty: in each label's row, every text box must hold a value (or, with no text box,
# the picklist must not say -None-, the upload must hold a file)
_EMPTY_REQUIRED_JS = r"""(f) => {
  const labels = [...f.querySelectorAll('label')].filter(l => /\*\s*$/.test((l.innerText || '').trim()));
  const all = [...f.querySelectorAll('label')];
  const out = [];
  for (const l of labels) {
    const next = all[all.indexOf(l) + 1];
    const inRow = el => (l.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) &&
                        (!next || (next.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_PRECEDING));
    const TEXT = 'input[type="text"], input:not([type]), input[type="email"], input[type="tel"], input[type="number"], textarea';
    const texts = [...f.querySelectorAll(TEXT)]
      .filter(e => inRow(e) && !e.closest('lyte-dropdown') && !e.closest('lyte-drop-box') && (e.offsetParent || e.getClientRects().length));
    const drops = [...f.querySelectorAll('lyte-dropdown')].filter(inRow);
    const files = [...f.querySelectorAll('input[type="file"]')].filter(inRow);
    let ok;
    if (texts.length) ok = texts.every(e => (e.value || '').trim());
    else if (drops.length) ok = drops.every(d => !/^\s*(-+\s*none\s*-+)?\s*$/i.test(d.innerText || ''));
    else if (files.length) ok = files.some(e => e.files && e.files.length) ||
                                !/browse|no file/i.test(((files[0].closest('div') || {}).innerText || ''));
    else ok = true;
    if (!ok) out.push((l.innerText || '').replace(/\s*\*\s*$/, '').trim());
  }
  return out; }"""

_OPEN_ITEMS_JS = r"""() => [...document.querySelectorAll('lyte-drop-box lyte-drop-item, lyte-drop-box [role="option"]')]
  .filter(e => (e.offsetParent || e.getClientRects().length) && !e.closest('.lyteDropdownHidden'))
  .map((e, i) => { e.setAttribute('data-ja-zi', String(i)); return (e.innerText || '').trim(); })"""


def _rupees(value) -> str:
    """'9 LPA' → '900000', '12.5 lakh' → '1250000', '900000' → '900000'; '' when it can't be read."""
    text = str(value or "").lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(lpa|lakhs?|lacs?|l\b)", text)
    if m:
        return str(round(float(m.group(1)) * 100000))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:cr|crore)", text)
    if m:
        return str(round(float(m.group(1)) * 10000000))
    m = re.search(r"\d{4,}", text)
    return m.group(0) if m else ""


def _national(mobile: str) -> str:
    digits = re.sub(r"\D", "", mobile or "")
    return digits[2:] if len(digits) == 12 and digits.startswith("91") else digits[-10:] if len(digits) > 10 else digits


def _number_fixes(page, form, cand: dict) -> list[str]:
    """Zoho's number fields: years and rupees as plain numbers, the mobile without the country code."""
    logs = []
    for f in form.evaluate(_LABELS_JS) or []:
        if f["kind"] != "text":
            continue
        label = f["label"].lower()
        value = ""
        if re.search(r"experience in years|total experience|years of experience|^experience\b", label):
            years = cand.get("exp_years")
            value = f"{float(years):g}" if years not in (None, "") else ""
        elif re.search(r"current (?:salary|ctc)", label):
            value = _rupees(cand.get("current_ctc"))
        elif re.search(r"expected (?:salary|ctc)", label):
            value = _rupees(cand.get("expected_salary") or cand.get("expected_ctc"))
        elif re.search(r"mobile|phone", label):
            row = form.query_selector(f'[data-ja-z="{f["id"]}"]')
            code_shown = "+91" in (row.evaluate("e => (e.closest('div') || e).parentElement.innerText") or "") if row else False
            if code_shown and str(cand.get("country") or "").lower() == "india":
                value = _national(str(cand.get("mobile") or ""))
        if value and value != (f["value"] or "").strip():
            el = form.query_selector(f'[data-ja-z="{f["id"]}"]')
            try:
                el.fill(value, timeout=5000)
                logs.append(f"[rule] {f['label'].rstrip(' *')} → {value if 'mobile' not in label else '(mobile, no +91)'}")
            except Exception:
                pass
    return logs


def _search_value(label: str, cand: dict) -> str:
    low = label.lower()
    if re.search(r"\bcity\b|home ?town", low):
        return str(cand.get("city") or "")
    if re.search(r"zip|postal|pin ?code", low):
        return str(cand.get("postal_code") or "")
    if re.search(r"country", low):
        return str(cand.get("country") or "")
    if re.search(r"state|province", low):
        return str(cand.get("state") or "")
    if re.search(r"location", low):
        return str(cand.get("current_location") or "").split(",")[0]
    return ""


def _dropdowns(page, form, cand: dict, job: dict, generate, memory) -> tuple[list[str], list[str]]:
    """Answer each empty Zoho picklist. Returns (log lines, required ones left empty)."""
    from engine.ai.form_answers import answer_questions

    logs, missing = [], []
    for f in form.evaluate(_LABELS_JS) or []:
        if f["kind"] != "dropdown":
            continue
        label = f["label"]
        required = label.rstrip().endswith("*")
        if re.search(r"first name|last name|mobile|phone", label, re.I):
            continue                                   # salutation / dialling code next to a name or number
        if f["value"] and not re.fullmatch(r"-+\s*none\s*-+", f["value"].strip(), re.I):
            continue                                   # already chosen
        dd = form.query_selector(f'[data-ja-z="{f["id"]}"]')
        if dd is None:
            continue
        try:
            (dd.query_selector(".lyteDummyEventContainer, lyte-drop-button") or dd).click(timeout=4000)
            time.sleep(0.8)
            chosen, logged = "", False
            if f["search"]:
                value = _search_value(label, cand)
                box = next((b for b in page.query_selector_all("lyte-drop-box input, lyte-dropdown input")
                            if b.is_visible()), None)
                if value and box is not None:
                    box.fill(value, timeout=4000)
                    time.sleep(1.5)
                    items = page.evaluate(_OPEN_ITEMS_JS) or []
                    hit = best_match(value, items)
                    if hit is not None:
                        page.click(f'[data-ja-zi="{hit}"]', timeout=4000)
                        chosen = items[hit]
            else:
                shown = page.evaluate(_OPEN_ITEMS_JS) or []          # index = data-ja-zi
                items = [t for t in shown if t and not re.fullmatch(r"-+\s*none\s*-+", t, re.I)]
                if items:
                    q = {"qid": "z", "kind": "select", "question": label.rstrip(" *"), "options": items,
                         "required": required, "placeholder": "", "maxlength": None}
                    answers, lines = answer_questions([q], cand, job, generate=generate if required else None, memory=memory)
                    picked = (answers.get("z") or {}).get("value")
                    if isinstance(picked, str) and picked in shown:
                        page.click(f'[data-ja-zi="{shown.index(picked)}"]', timeout=4000)
                        chosen = picked
                    said = [ln for ln in lines if not ln.startswith("[missing")]
                    logs += said
                    logged = bool(said)
            if chosen:
                if not logged:
                    logs.append(f"[rule] {label.rstrip(' *')} → {chosen}")
            else:
                page.keyboard.press("Escape")         # close the list, nothing picked
                if required:
                    missing.append(label.rstrip(" *"))
        except Exception:
            if required:
                missing.append(label.rstrip(" *"))
    return logs, missing


def _upload_resume(form, resume: str) -> bool:
    """The resume into the Resume upload (not Photo, not the Autofill box)."""
    if not (resume and os.path.isfile(resume)):
        return False
    for f in form.query_selector_all('input[type="file"]'):
        try:
            near = f.evaluate("e => { let p = e; for (let i = 0; i < 5 && p; i++) { p = p.parentElement; "
                              "const t = (p && p.innerText) || ''; if (t.trim()) return t.slice(0, 200); } return ''; }")
            if re.search(r"resume|\bcv\b", near, re.I) and not re.search(r"autofill|drag and drop|photo|in seconds", near, re.I):
                f.set_input_files(resume, timeout=10000)
                return True
        except Exception:
            continue
    return False


def _tick_consent(form) -> list[str]:
    logs = []
    for f in form.evaluate(_LABELS_JS) or []:
        if f["kind"] == "checkbox" and not f["checked"] and _CONSENT.search(f["text"] or f["label"]):
            el = form.query_selector(f'[data-ja-z="{f["id"]}"]')
            try:
                el.click(timeout=4000)
                logs.append(f"[rule] {(f['text'] or f['label'])[:60]} → ticked")
            except Exception:
                pass
    return logs


_LOCK_JS = r"""(f, on) => {
  for (const e of f.querySelectorAll('lyte-dropdown input, lyte-drop-box input, input.skillset-input, input[name="-add-skills"]')) {
    if (on) { e.dataset.jaWas = e.readOnly ? '1' : '0'; e.readOnly = true; }
    else if (e.dataset.jaWas) { e.readOnly = e.dataset.jaWas === '1'; }
  }
  for (const e of f.querySelectorAll('input[type="file"]')) {
    const t = (((e.closest('div') || e).parentElement || e).innerText || '');
    if (/autofill|drag and drop|in seconds|photo/i.test(t) || /easyresume/i.test(e.name || '')) {
      if (on) { e.dataset.jaWasOff = e.disabled ? '1' : '0'; e.disabled = true; }
      else if (e.dataset.jaWasOff) { e.disabled = e.dataset.jaWasOff === '1'; }
    }
  }
}"""


def apply_zoho(page, job: dict, candidate: dict, note=None, dry_run: bool = False, wait_s: int = 0,
               generate=None) -> dict:
    """Apply to one Zoho Recruit job (statuses as in forms.py)."""
    url = str(job.get("url") or "")
    result = {"key": job_key(job), "title": job.get("title", ""), "company": job.get("company", ""), "board": "zoho",
              "job_url": url, "form_url": url, "status": "failed", "message": "", "missing": []}
    cand = {**candidate}
    resume = str(cand.get("resume_path") or "")
    memory = run_memory(cand)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        tidy(page)
        m = _ZOHO_JOB.match(url)
        if _CLOSED.search(_text(page)[:3000]) or (m and m.group(2) not in page.url):
            result.update(status="closed", message="the job is no longer open")
            return result
        form = page.query_selector(FORM)
        if form is None or not form.is_visible():
            button = page.query_selector("button.cw-aply-job-action") or _clickable(page, _OPEN)
            if button is None:
                result.update(status="needs_you", message="no 'I'm interested' / Apply button on the Zoho Recruit page")
                return result
            button.click(timeout=5000)
            end = time.time() + 15
            while time.time() < end and (form is None or not form.is_visible()):
                time.sleep(1)
                form = page.query_selector(FORM)
        if form is None or not form.is_visible():
            result.update(status="needs_you", message="the Zoho Recruit application form did not open (it may ask you to sign in)")
            return result
        time.sleep(1.5)
        tidy(page)
        attached = _upload_resume(form, resume)
        log.info(f"[ATS Apply]     [profile] Resume/CV → {os.path.basename(resume) if attached else '— NOT attached'}")
        # number boxes first (years, rupees, the mobile without +91): the general filler then skips them, as
        # their labels can read only "(+91)" or "₹" to it
        logs = _number_fixes(page, form, cand)
        form.evaluate(_LOCK_JS, True)
        try:
            report = fill_form(page, form, cand, job, note=note, generate=generate, memory=memory)
        finally:
            form.evaluate(_LOCK_JS, False)
        logs = list(report.logs) + logs
        drop_logs, drop_missing = _dropdowns(page, form, cand, job, generate, memory)
        logs += drop_logs + _tick_consent(form)
        for line in logs:
            log.info(f"[ATS Apply]     {line}")
        time.sleep(0.5)
        still_empty = form.evaluate(_EMPTY_REQUIRED_JS) or []
        missing = list(dict.fromkeys(still_empty + drop_missing + ([] if attached else ["Resume (could not attach the file)"])))
        result["missing"] = missing
        result["asked"] = [{"question": line.split("] ", 1)[-1].split(" → ")[0], "answered_by": line[1:line.index("]")],
                            "answer": line.split(" → ", 1)[-1], "options": ""}
                           for line in logs if line.startswith(("[ai", "[missing", "[fallback"))]
        if dry_run:
            result.update(status="dry_run", message="filled, not sent (dry run)"
                          + (f"; {len(missing)} question(s) left for you: {', '.join(missing[:4])}" if missing else ""))
            return result
        if missing:
            why = f"Answer {len(missing)} question(s) the profile can't ({', '.join(missing[:3])})"
            if wait_s and wait_for_you(page, why, wait_s):
                result.update(status="applied", message="sent after you finished it")
                return result
            result.update(status="needs_you", message=why.lower() + ": open the page to finish it")
            return result
        if captcha_pending(page):
            if not wait_s:
                result.update(status="needs_you", resume="captcha_submit",
                              message="tick “I'm not a robot” on the form, then the bot sends it: open the link")
                return result
            status, message = submit_after_captcha(page, form, wait_s)
            result.update(status=status, message=message)
            return result
        button = _clickable(page, _SUBMIT)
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
        why = ("Fix what the form marked: " + "; ".join(errors)[:150]) if errors else \
            "sent, but Zoho Recruit showed no confirmation: check it"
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
