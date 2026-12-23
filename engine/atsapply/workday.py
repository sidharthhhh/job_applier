"""
engine/atsapply/workday.py — apply on a company's Workday career site (*.myworkdayjobs.com).

    result = apply_workday(page, job, candidate, accounts, inbox, note=..., dry_run=False, wait_s=180)

Workday needs an account on each company's site:
  1. job page → Apply → "Use My Last Application" / "Autofill with Resume" / "Apply Manually"
  2. sign in with the saved account, or create one (CAREER_ACCOUNT_EMAIL and a new unique password, kept in
     career_accounts.json). If Workday asks you to verify the email, the link is read from your mailbox (inbox.py).
  3. each step (resume, My Information, My Experience, Application Questions, Voluntary Disclosures, Self Identify)
     is filled by the shared form filler, then "Save and Continue"; Review → Submit.
The sign-in form is filled only in its email / password boxes. Its hidden "beecatcher" box is a bot trap and is
never touched. Whatever the profile can't answer, a captcha or an error message is left to you in the visible
window, and the run carries on once the step moves on. --dry-run stops before an account is created and never
presses Save and Continue.
"""

from __future__ import annotations

import os
import re
import time
from datetime import UTC, datetime
from urllib.parse import urlparse

from engine.atsapply.forms import _errors, _text, blocked_by, wait_for_you
from engine.core.log import get_logger
from engine.forms.filler import fill_form, run_memory

log = get_logger("ats_apply")


def _a(name: str) -> str:
    return f'[data-automation-id="{name}"]'


APPLY = _a("adventureButton")
STARTS = (_a("useMyLastApplication"), _a("autofillWithResume"), _a("applyManually"))
SIGN_IN_BOX = _a("signInContent")
EMAIL, PASSWORD, VERIFY = (f"{SIGN_IN_BOX} input{_a(x)}" for x in ("email", "password", "verifyPassword"))
CREATE_BUTTON, SIGN_IN_BUTTON = _a("createAccountSubmitButton"), _a("signInSubmitButton")
TO_SIGN_IN, TO_CREATE, FORGOT = _a("signInLink"), _a("createAccountLink"), _a("forgotPasswordLink")
TERMS = f'{SIGN_IN_BOX} {_a("createAccountCheckbox")}'
FLOW = _a("applyFlowPage")
STEP = _a("progressBarActiveStep")
NEXT = (_a("bottom-navigation-next-button"), 'button:has-text("Save and Continue")', 'button:has-text("Continue")',
        'button:has-text("Submit")')
FILE = f'{FLOW} input[type="file"]'
UPLOADED = (_a("file-upload-successful"), _a("delete-file"), _a("file-upload-item"))
PROMPT = _a("multiselectInputContainer")

_DONE = re.compile(r"application (?:has been |was )?submitted|congratulations|thank you for (?:applying|your application)|"
                   r"successfully (?:applied|submitted)", re.I)
_ALREADY = re.compile(r"(?:you(?:'ve| have) )?already applied", re.I)
_CLOSED = re.compile(r"no longer (?:available|accepting|open)|page you are looking for doesn.t exist|job .{0,20}closed|"
                     r"position has been filled", re.I)
_VERIFY_ASKED = re.compile(r"verif|activat|check your (?:e-?mail|inbox)|sent (?:you )?an? (?:e-?mail|link)", re.I)
_EXISTS = re.compile(r"already (?:exists|in use|registered|associated)|account with this email", re.I)
_BAD_LOGIN = re.compile(r"(?:wrong|invalid|incorrect) (?:email|password|credentials|sign)|could not sign you in|locked",
                        re.I)
_HOW_HEARD = re.compile(r"how did you (?:hear|find|learn)|source", re.I)


def is_workday(url: str) -> bool:
    host = urlparse(str(url or "")).netloc.lower()
    return host.endswith(("myworkdayjobs.com", "myworkdaysite.com"))


def _visible(page, sel: str):
    try:
        el = page.query_selector(sel)
        return el if el and el.is_visible() else None
    except Exception:
        return None


def _press(page, sel: str) -> bool:
    """Click a Workday button. They sit under a see-through "click_filter" layer, so that layer is clicked first."""
    el = _visible(page, sel)
    if not el:
        return False
    try:
        layer = el.evaluate_handle("""b => { const p = b.parentElement;
            return p ? p.querySelector(':scope > [data-automation-id="click_filter"]') : null; }""").as_element()
        if layer and layer.is_visible():
            layer.click(timeout=5000)
        else:
            el.click(timeout=5000)
        return True
    except Exception:
        try:
            el.click(timeout=5000, force=True)
            return True
        except Exception:
            return False


def _errs(page) -> list[str]:
    root = page.query_selector(FLOW) or page.query_selector(SIGN_IN_BOX) or page.query_selector("body")
    return _errors(root) if root else []


def _step(page) -> str:
    el = _visible(page, STEP)
    if not el:
        return ""
    try:
        return re.sub(r"^current step \d+ of \d+\s*", "", el.inner_text().strip(), flags=re.I)
    except Exception:
        return ""


def _done(page) -> bool:
    return bool(_DONE.search(_text(page)))


def _wait_for(page, test, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if test():
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _wait_for_step(page, step: str, why: str, seconds: int) -> bool:
    """Wait for you to finish this step and press Save and Continue (True when the step moved on or it was sent)."""
    from engine.browser import show_banner

    show_banner(page, f"🙋 Job Applier: {why}, then press Save and Continue. Waiting {seconds // 60} min…", "#b35900")
    log.info(f"[ATS Apply]   🙋 {why}: finish this step in the window and press Save and Continue (waiting up to {seconds}s)")
    return _wait_for(page, lambda: _done(page) or (_step(page) and _step(page) != step), seconds)


def _domains(job: dict, url: str) -> set[str]:
    out = {urlparse(url).netloc, "myworkday.com", "myworkdayjobs.com", "workday.com"}
    if job.get("domain"):
        out.add(str(job["domain"]))
    return {d for d in out if d}


# ── Sign in / create the account ────────────────────────────
def _password_rules(page) -> tuple[int, int]:
    text = _text(page)
    lo = re.search(r"minimum of (\d+)", text, re.I)
    hi = re.search(r"maximum of (\d+)", text, re.I)
    return (int(lo.group(1)) if lo else 8), (int(hi.group(1)) if hi else 64)


def _fill_box(page, sel: str, value: str) -> bool:
    el = _visible(page, sel)
    if not el:
        return False
    try:
        el.click(timeout=3000)
        el.fill(value, timeout=5000)
        return True
    except Exception:
        return False


def _verify_from_mail(page, inbox, job: dict, url: str, since: datetime) -> bool:
    if inbox is None:
        return False
    log.info("[ATS Apply]     ✉️  Waiting for Workday's verification email…")
    found = inbox.wait_for(_domains(job, url), since, names=(str(job.get("company") or ""),), timeout=180)
    if not found or not found.get("link"):
        return False
    tab = page.context.new_page()
    try:
        tab.goto(found["link"], wait_until="domcontentloaded", timeout=45000)
        time.sleep(4)
        log.info("[ATS Apply]     ✉️  Email verified from the link Workday sent")
        return True
    except Exception:
        return False
    finally:
        try:
            tab.close()
        except Exception:
            pass


def _created(acct: dict) -> datetime:
    try:
        return datetime.fromisoformat(str(acct.get("created_at")))
    except ValueError:
        return datetime.now(UTC)


def _sign_in(page, acct: dict) -> str:
    """'' when signed in, else why not."""
    # On the create-account or reset form: switch to Sign In first.
    if not _visible(page, SIGN_IN_BUTTON) and _visible(page, TO_SIGN_IN):
        _press(page, TO_SIGN_IN)
        _wait_for(page, lambda: _visible(page, SIGN_IN_BUTTON), 8)
    if not (_fill_box(page, EMAIL, acct["email"]) and _fill_box(page, PASSWORD, acct["password"])):
        return "the sign-in form could not be filled"
    _press(page, SIGN_IN_BUTTON)
    _wait_for(page, lambda: not _visible(page, SIGN_IN_BOX) or bool(_errs(page)), 20)
    if not _visible(page, SIGN_IN_BOX):
        return ""
    text = _text(page)
    if _VERIFY_ASKED.search(text):
        return "verify"
    return "bad password" if _BAD_LOGIN.search(text) else "; ".join(_errs(page))[:150] or "sign-in did not finish"


def _reset_password(page, job: dict, url: str, accounts, inbox) -> str:
    """Forgot your password? → Workday's reset email → a new unique password, saved → signed in. '' or why not."""
    from engine.atsapply.career_site import set_new_password

    site = urlparse(url).netloc
    if inbox is None:
        return "the reset email can't be read (CAREER_ACCOUNT_EMAIL is not SMTP_EMAIL)"
    if _visible(page, VERIFY) and _visible(page, TO_SIGN_IN):
        _press(page, TO_SIGN_IN)
        _wait_for(page, lambda: not _visible(page, VERIFY), 8)
    if not _press(page, FORGOT):
        return "no 'Forgot your password?' link"
    time.sleep(2)
    if not _fill_box(page, EMAIL, accounts.email):
        box = next((b for b in page.query_selector_all(f"{SIGN_IN_BOX} input[type=email], {SIGN_IN_BOX} input[type=text]")
                    if b.is_visible() and (b.bounding_box() or {}).get("height", 0) > 4), None)
        if box is None:
            return "the password-reset form could not be filled"
        box.fill(accounts.email)
    since = datetime.now(UTC)
    if not any(_press(page, _a(x)) for x in ("resetPasswordSubmitButton", "forgotPasswordSubmitButton", "submitButton")):
        button = next((b for b in page.query_selector_all(f"{SIGN_IN_BOX} button")
                       if b.is_visible() and re.search(r"reset|submit|send|continue", b.inner_text() or "", re.I)), None)
        if button is None:
            return "no button to send the password-reset form"
        button.click(timeout=5000)
    log.info(f"[ATS Apply]     🔑 No working saved password for {site}: resetting it (waiting for Workday's email)…")
    found = inbox.wait_for(_domains(job, url), since, names=(str(job.get("company") or ""),), timeout=180)
    if not found or not found.get("link"):
        return "the password-reset email did not arrive"
    lo, hi = _password_rules(page)
    acct = accounts.new_password_for(site, length=max(lo, min(16, hi)), url=url)
    tab = page.context.new_page()
    try:
        tab.goto(found["link"], wait_until="domcontentloaded", timeout=45000)
        _wait_for(tab, lambda: bool(tab.query_selector('input[type="password"]')), 25)
        ok = set_new_password(tab, acct["password"])
    finally:
        try:
            tab.close()
        except Exception:
            pass
    if not ok:
        accounts.update(site, status="reset_failed")
        return "the new password could not be set"
    log.info(f"[ATS Apply]     🔑 New unique password set on {site} and saved")
    page.reload(wait_until="domcontentloaded")
    if _wait_for(page, lambda: _visible(page, SIGN_IN_BOX), 15) and not _sign_in(page, acct):
        accounts.update(site, status="active")
        return ""
    return "" if not _visible(page, SIGN_IN_BOX) else "signing in with the new password did not work"


def signed_in(page, job: dict, url: str, accounts, inbox, dry_run: bool, wait_s: int, can_create: bool) -> tuple[bool, str]:
    """Make sure the apply flow is past Workday's sign-in (True), else (False, why)."""
    if not _wait_for(page, lambda: _visible(page, SIGN_IN_BOX) or _visible(page, FLOW) or _step(page), 25):
        return False, "the sign-in page did not load"
    if not _visible(page, SIGN_IN_BOX):
        return True, ""
    site = urlparse(url).netloc
    acct = accounts.get(site)
    if acct:
        why = _sign_in(page, acct)
        if why == "verify" and _verify_from_mail(page, inbox, job, url, _created(acct)):
            page.reload(wait_until="domcontentloaded")
            why = _sign_in(page, acct) if _wait_for(page, lambda: _visible(page, SIGN_IN_BOX), 15) else ""
        if why == "bad password" and not dry_run and can_create:     # the saved password stopped working
            why = _reset_password(page, job, url, accounts, inbox) or ""
        if not why:
            accounts.update(site, status="active")
            return True, ""
        if wait_s and _wait_for_you_sign_in(page, f"Sign in to {site} yourself ({why})", wait_s):
            return True, ""
        return False, f"could not sign in to {site}: {why}"
    if dry_run:
        return False, f"dry run: an account would be created on {site}"
    if not can_create:
        return False, "today's limit for new career-site accounts is used up (ATS_MAX_NEW_ACCOUNTS_PER_DAY)"
    if accounts.known(site):                 # an account there whose password isn't saved: reset it
        why = _reset_password(page, job, url, accounts, inbox)
        if not why:
            return True, ""
        if wait_s and _wait_for_you_sign_in(page, f"Sign in to {site} yourself ({why})", wait_s):
            return True, ""
        return False, f"could not sign in to {site}: {why}"
    if not accounts.email:
        return False, "set CAREER_ACCOUNT_EMAIL in your profile to create career-site accounts"
    if not _visible(page, VERIFY) and _visible(page, TO_CREATE):
        _press(page, TO_CREATE)
        _wait_for(page, lambda: _visible(page, VERIFY), 8)
    lo, hi = _password_rules(page)
    acct = accounts.create(site, length=max(lo, min(16, hi)), url=url)
    since = datetime.now(UTC)
    if not (_fill_box(page, EMAIL, acct["email"]) and _fill_box(page, PASSWORD, acct["password"])
            and _fill_box(page, VERIFY, acct["password"])):
        accounts.update(site, status="form_not_filled")
        return False, "the create-account form could not be filled"
    terms = _visible(page, TERMS)
    if terms:
        try:
            if terms.get_attribute("aria-checked") != "true" and not terms.is_checked():
                terms.click(timeout=3000)
        except Exception:
            pass
    log.info(f"[ATS Apply]     🔐 Creating an account on {site} ({acct['email']}, a new unique password saved)")
    _press(page, CREATE_BUTTON)
    _wait_for(page, lambda: not _visible(page, SIGN_IN_BOX) or bool(_errs(page)) or bool(blocked_by(page, False)), 25)
    if not _visible(page, SIGN_IN_BOX):
        accounts.update(site, status="active")
        return True, ""
    text = _text(page)
    gate = blocked_by(page, codes=False)
    if gate:
        if wait_s and _wait_for_you_sign_in(page, f"Pass {gate} and press Create Account", wait_s):
            accounts.update(site, status="active")
            return True, ""
        return False, f"creating the account asked for {gate}"
    if _EXISTS.search(text):                 # you have an account there already: reset its password
        accounts.update(site, status="exists_already")
        why = _reset_password(page, job, url, accounts, inbox)
        if not why:
            return True, ""
        if wait_s and _wait_for_you_sign_in(page, f"An account with this email already exists on {site} ({why}): "
                                                  "sign in yourself", wait_s):
            return True, ""
        return False, f"an account with this email already exists on {site}: {why}"
    if _VERIFY_ASKED.search(text) or _visible(page, TO_SIGN_IN) or _visible(page, SIGN_IN_BUTTON):
        verified = _verify_from_mail(page, inbox, job, url, since)
        accounts.update(site, status="verified" if verified else "unverified")
        page.reload(wait_until="domcontentloaded")
        if _wait_for(page, lambda: _visible(page, SIGN_IN_BOX), 15):
            why = _sign_in(page, acct)
            if not why:
                accounts.update(site, status="active")
                return True, ""
        elif _visible(page, FLOW):
            return True, ""
    errors = "; ".join(_errs(page))[:150]
    if wait_s and _wait_for_you_sign_in(page, "Finish creating the account" + (f" ({errors})" if errors else ""), wait_s):
        accounts.update(site, status="active")
        return True, ""
    return False, "the account was not created" + (f": {errors}" if errors else "")


def _wait_for_you_sign_in(page, why: str, seconds: int) -> bool:
    from engine.browser import show_banner

    show_banner(page, f"🙋 Job Applier: {why}. Waiting {seconds // 60} min…", "#b35900")
    log.info(f"[ATS Apply]   🙋 {why} (waiting up to {seconds}s)")
    return _wait_for(page, lambda: not _visible(page, SIGN_IN_BOX) and bool(_visible(page, FLOW) or _step(page)), seconds)


# ── The application's steps ─────────────────────────────────
def _resume_uploaded(page) -> bool:
    return any(_visible(page, s) for s in UPLOADED)


def _upload_resume(page, resume: str) -> bool:
    if _resume_uploaded(page):
        return True
    box = page.query_selector(FILE)
    if not box or not resume or not os.path.isfile(resume):
        return False
    try:
        box.set_input_files(resume, timeout=15000)
    except Exception:
        return False
    return _wait_for(page, lambda: _resume_uploaded(page), 30)


def _fill_prompts(page, candidate: dict) -> list[str]:
    """Workday's search-and-pick boxes ("How did you hear about us?"): typed into and the best match picked."""
    from engine.forms.filler import best_match

    logs = []
    for box in page.query_selector_all(f"{FLOW} {PROMPT}"):
        try:
            if not box.is_visible() or box.query_selector(_a("selectedItem")):
                continue
            field = box.evaluate_handle("b => b.closest('[data-automation-id^=\"formField\"]') || b.parentElement")
            label = (field.as_element().inner_text() if field.as_element() else "").split("\n")[0].strip()
            if not _HOW_HEARD.search(label) or not candidate.get("how_heard"):
                continue
            box_input = box.query_selector("input")
            if not box_input:
                continue
            box_input.click(timeout=3000)
            box_input.fill(str(candidate["how_heard"]), timeout=3000)
            box_input.press("Enter")
            time.sleep(1.5)
            options = [o for o in page.query_selector_all(f'{_a("promptOption")}, [role="option"]') if o.is_visible()]
            names = [(o.inner_text() or "").strip() for o in options]
            hit = best_match(str(candidate["how_heard"]), names)
            if hit is None:
                page.keyboard.press("Escape")
                continue
            options[hit].click(timeout=3000)
            time.sleep(0.8)
            logs.append(f"[rule] {label[:60]} → {names[hit]}")
        except Exception:
            continue
    return logs


def _fill_step(page, candidate: dict, job: dict, note, generate, memory) -> tuple[list[str], list[str]]:
    root = page.query_selector(FLOW) or page
    logs = _fill_prompts(page, candidate)
    # the pickers' search boxes are not questions: hidden from the form filler while it reads the step
    hidden = page.evaluate(f"""() => {{ let n = 0; for (const i of document.querySelectorAll('{PROMPT} input'))
        if (!i.readOnly) {{ i.readOnly = true; i.setAttribute('data-ja-ro', '1'); n++; }} return n; }}""")
    try:
        report = fill_form(page, root, candidate, job, note=note, generate=generate, memory=memory)
    finally:
        if hidden:
            page.evaluate("""() => { for (const i of document.querySelectorAll('[data-ja-ro]')) {
                i.readOnly = false; i.removeAttribute('data-ja-ro'); } }""")
    return logs + list(report.logs), list(report.missing)


def apply_workday(page, job: dict, candidate: dict, accounts, inbox, note=None, dry_run: bool = False,
                  wait_s: int = 0, generate=None, can_create: bool = True) -> dict:
    """Apply to one Workday job (statuses as in forms.py, plus already_applied)."""
    from engine.atsapply.forms import job_key

    url = str(job.get("url") or "").split("?")[0]
    result = {"key": job_key(job), "title": job.get("title", ""), "company": job.get("company", ""), "board": "workday",
              "job_url": job.get("url", ""), "form_url": url, "status": "failed", "message": "", "missing": []}
    cand = {**candidate, "email": accounts.email or candidate.get("email", "")}
    if cand.get("phone"):                      # the country code has its own box on Workday
        cand["phone"] = re.sub(r"^\+\d{1,3}[\s-]*", "", str(cand["phone"]))
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if not _wait_for(page, lambda: _visible(page, APPLY) or _CLOSED.search(_text(page)), 35):
            result.update(status="failed", message="the Workday page did not load")
            return result
        if not _visible(page, APPLY):
            result.update(status="closed", message="the job is no longer open")
            return result
        _press(page, APPLY)
        _wait_for(page, lambda: any(_visible(page, s) for s in STARTS) or _visible(page, SIGN_IN_BOX) or _step(page), 15)
        if _ALREADY.search(_text(page)):
            result.update(status="already_applied", message="you applied to this job before")
            return result
        for sel in STARTS:                     # last application > autofill with resume > manual
            if _visible(page, sel):
                _press(page, sel)
                break
        ok, why = signed_in(page, job, url, accounts, inbox, dry_run, wait_s, can_create)
        if not ok:
            result.update(status="dry_run" if why.startswith("dry run") else "needs_you", message=why)
            return result
        memory = run_memory(cand)
        resume = str(cand.get("resume_path") or "")
        asked: list[dict] = []
        from engine.atsapply.popups import tidy
        for _ in range(14):
            tidy(page)                                # cookie banner / pop-up over the step
            if not _wait_for(page, lambda: _step(page) or _done(page), 20):
                break
            if _done(page):
                result.update(status="applied", message="sent")
                return result
            if _ALREADY.search(_text(page)):
                result.update(status="already_applied", message="you applied to this job before")
                return result
            step = _step(page)
            log.info(f"[ATS Apply]     📄 Step: {step}")
            if page.query_selector(FILE) and not _resume_uploaded(page):
                ok_resume = _upload_resume(page, resume)
                log.info(f"[ATS Apply]     [profile] Resume/CV → {os.path.basename(resume) if ok_resume else '— NOT attached'}")
            if re.search(r"\breview\b", step, re.I):
                if dry_run:
                    result.update(status="dry_run", message="reached Review, not sent (dry run)")
                    return result
                if not _press(page, NEXT[0]):
                    _press(page, NEXT[3])
                if _wait_for(page, lambda: _done(page), 25):
                    result.update(status="applied", message="sent")
                    return result
                if wait_s and wait_for_you(page, "Check the review page and press Submit", wait_s):
                    result.update(status="applied", message="sent by you")
                    return result
                result.update(status="needs_you", message="no confirmation after Submit: open the application")
                return result
            logs, missing = _fill_step(page, cand, job, note, generate, memory)
            for line in logs:
                log.info(f"[ATS Apply]     {line}")
                if line.startswith(("[ai", "[missing", "[fallback")):
                    asked.append({"question": line.split("] ", 1)[-1].split(" → ")[0], "answered_by": line[1:line.index("]")],
                                  "answer": line.split(" → ", 1)[-1], "options": ""})
            result["asked"] = asked
            gate = blocked_by(page, codes=False)
            if dry_run:
                result.update(status="dry_run", message=f"filled step '{step}', not saved (dry run)", missing=missing)
                return result
            if missing or gate:
                why = f"answer {len(missing)} question(s) the profile can't" if missing else f"pass {gate}"
                if wait_s and _wait_for_step(page, step, why[0].upper() + why[1:], wait_s):
                    continue
                result.update(status="needs_you", message=f"{why} on step '{step}': open the application to finish it",
                              missing=missing)
                return result
            if not any(_press(page, s) for s in NEXT[:3]):
                result.update(status="needs_you", message=f"no Save and Continue button on step '{step}'")
                return result
            moved = _wait_for(page, lambda step=step: _done(page) or (_step(page) and _step(page) != step) or bool(_errs(page)), 20)
            if not moved or _step(page) == step:
                errors = "; ".join(_errs(page))[:200]
                why = "fix what Workday marked" + (f" ({errors})" if errors else "")
                if wait_s and _wait_for_step(page, step, why[0].upper() + why[1:], wait_s):
                    continue
                result.update(status="needs_you", message=f"{why} on step '{step}'")
                return result
        result.update(status="needs_you", message="the application did not reach Review: open it to finish")
        return result
    except Exception as err:
        short = str(err).splitlines()[0][:160] if str(err) else type(err).__name__
        closed = "closed" in short.lower() and ("target" in short.lower() or "browser" in short.lower())
        result.update(status="stopped" if closed else "failed", message=short)
        return result
