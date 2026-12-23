"""
engine/atsapply/forms.py — apply to one Greenhouse or Lever job in a browser.

    result = apply_to_job(page, job, candidate, note=..., dry_run=False, wait_s=180)

The form is the company's own public application form (no login). Every question is answered by the shared form
filler (engine/forms/filler.py: profile rules → AI → honest fallback). It is sent only when every required
question has an answer. A captcha, an email code or an unanswered question is never worked around: with a visible
window the run waits for you to finish and press Submit yourself, otherwise the job is left for you (needs_you).

status: applied | dry_run | needs_you | closed | failed | stopped (the browser window was closed)
"""

from __future__ import annotations

import os
import re
import time
from datetime import UTC, datetime
from urllib.parse import urlparse

from engine.core.log import get_logger
from engine.forms.filler import FillReport, fill_form, is_nav_error, run_memory
from engine.forms.scripts import FORM_ERRORS_JS

log = get_logger("ats_apply")

BOARDS = ("greenhouse", "lever", "workday", "bamboohr", "zoho", "site")
BOARD_NAMES = {"greenhouse": "Greenhouse", "lever": "Lever", "workday": "Workday", "bamboohr": "BambooHR",
               "zoho": "Zoho Recruit", "site": "the company site"}
_GH_ID = re.compile(r"/jobs/(\d+)|[?&]gh_jid=(\d+)|[?&]token=(\d+)", re.I)
_WD_JOB = re.compile(r"/job/[^?#]*_([A-Za-z0-9\-]+)/?$")
_BAMBOO_JOB = re.compile(r"https?://([a-z0-9\-]+)\.bamboohr\.com/(?:careers/|jobs/view\.php\?id=)(\d+)", re.I)
_ZOHO_JOB = re.compile(r"https?://([a-z0-9\-]+)\.zohorecruit\.[a-z.]+/jobs/[^/]+/(\d{6,})", re.I)
_LEVER_JOB = re.compile(r"https?://jobs(?:\.eu)?\.lever\.co/[^/?#]+/[0-9a-f\-]{20,}", re.I)
_DONE_TEXT = re.compile(r"thank you for (?:applying|your application)|thanks for applying|application (?:has been )?"
                        r"(?:received|submitted)|we(?:'ve| have) received your application|your application was sent",
                        re.I)
_CLOSED_TEXT = re.compile(r"no longer (?:accepting applications|available|open)|job (?:is )?not found|"
                          r"position has been filled|this job (?:has been )?closed|page (?:you.re looking for )?"
                          r"(?:can.t be|could not be|was not) found", re.I)
# A check that only you can pass: shown challenge frames (not the invisible badges every form carries) and the
# email code Greenhouse may ask for before it takes an application
_CHALLENGE_FRAMES = ('iframe[src*="hcaptcha.com"][src*="frame=challenge"]', 'iframe[src*="recaptcha"][src*="bframe"]',
                     'iframe[src*="challenges.cloudflare.com"]')
_CODE_GATE = re.compile(r"security code|verification code|enter the code|code (?:was )?sent to your email", re.I)
_SUBMIT = ('button[type="submit"]:has-text("Submit")', 'button:has-text("Submit application")',
           'button:has-text("Submit Application")', '#btn-submit', 'input[type="submit"]', 'button[type="submit"]')


# ── Which page holds the form ───────────────────────────────
def board_of(job: dict) -> str:
    """greenhouse | lever | workday | bamboohr | zoho | site (any other company career site) | '' (no link), for a
    job from Company Intel (its 'board'), an apply link or a Naukri "apply on company site" job."""
    board = str(job.get("board") or job.get("ats") or "").lower()
    if board in ("lever", "lever_eu"):
        return "lever"
    if board in ("greenhouse", "workday", "bamboohr", "zoho"):
        return board
    url = str(job.get("url") or "")
    host = urlparse(url).netloc.lower()
    if host.endswith("greenhouse.io"):
        return "greenhouse"
    if host.endswith("lever.co"):
        return "lever"
    if host.endswith(("myworkdayjobs.com", "myworkdaysite.com")):
        return "workday"
    if _BAMBOO_JOB.match(url):                      # a BambooHR job page (not the list of openings)
        return "bamboohr"
    if _ZOHO_JOB.match(url):                        # a Zoho Recruit job page
        return "zoho"
    return "site" if url.startswith("http") and host else ""


def form_url(job: dict) -> str:
    """The page with the application form, or '' when it can't be known from the job's link."""
    url = str(job.get("url") or "")
    board = board_of(job)
    if board == "lever":
        m = _LEVER_JOB.match(url)
        return m.group(0) + "/apply" if m else ""
    if board == "greenhouse":
        host = urlparse(url).netloc.lower()
        if host.endswith("greenhouse.io") and _GH_ID.search(url):
            return url
        m = _GH_ID.search(url)
        token = job.get("token") or ""
        if m and token:      # a job shown on the company's own site: Greenhouse's hosted form for it
            eu = ".eu" if ".eu." in host else ""
            return f"https://job-boards{eu}.greenhouse.io/embed/job_app?for={token}&token={next(g for g in m.groups() if g)}"
    return ""


def job_key(job: dict) -> str:
    """The job's id on its board, so one job is never applied to twice whatever link it came from."""
    url = str(job.get("url") or "")
    board = board_of(job)
    if board == "lever":
        m = _LEVER_JOB.match(url)
        return ("lever:" + m.group(0).rsplit("/", 1)[1].lower()) if m else url
    if board == "greenhouse":
        m = _GH_ID.search(url)
        return f"greenhouse:{next(g for g in m.groups() if g)}" if m else url
    parts = urlparse(url)
    host = parts.netloc.lower()
    if board == "workday":
        m = _WD_JOB.search(parts.path)
        if m:
            return f"workday:{host.split('.')[0]}:{m.group(1).lower()}"
    if board in ("bamboohr", "zoho"):
        m = (_BAMBOO_JOB if board == "bamboohr" else _ZOHO_JOB).match(url)
        if m:
            return f"{board}:{m.group(1).lower()}:{m.group(2)}"
    query = "&".join(q for q in parts.query.split("&") if q and not q.lower().startswith(("utm_", "src", "source", "ref")))
    return ("site:" + host.removeprefix("www.") + parts.path.rstrip("/") + (f"?{query}" if query else "")
            + (f"#{parts.fragment}" if parts.fragment else ""))


# ── Page state ──────────────────────────────────────────────
def _closed_url(url: str, asked: str) -> bool:
    """The page went somewhere that means "no such job": an error flag, or back to the board's job list."""
    if re.search(r"[?&]error=true\b", url):
        return True
    path = url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if path.endswith(("/jobs", ".lever.co")):
        return True
    # job-boards.greenhouse.io/<token>/jobs/<id> → job-boards.greenhouse.io/<token>; jobs.lever.co/<co>/<id> → /<co>
    return path != asked.split("?", 1)[0].rstrip("/") and bool(
        re.fullmatch(r"https?://(?:job-boards(?:\.eu)?|boards)\.greenhouse\.io/[^/]+|https?://jobs\.lever\.co/[^/]+", path))


def _text(page) -> str:
    try:
        return page.inner_text("body", timeout=5000) or ""
    except Exception:
        return ""


def is_done(page) -> bool:
    url = page.url.lower()
    return "/confirmation" in url or url.rstrip("/").endswith("/thanks") or bool(_DONE_TEXT.search(_text(page)))


def blocked_by(page, codes: bool = True) -> str:
    """What only you can do on the page now ('' when nothing): a captcha challenge or (codes) an emailed code."""
    for sel in _CHALLENGE_FRAMES:
        try:
            for frame in page.query_selector_all(sel):
                box = frame.bounding_box()
                if box and box["width"] > 50 and box["height"] > 50 and frame.is_visible():
                    return "a captcha check"
        except Exception:
            continue
    if not codes:
        return ""
    try:
        if page.query_selector('input[id^="security-input"]') or _CODE_GATE.search(_text(page)):
            return "an email code"
    except Exception:
        pass
    return ""


def _form(page, board: str):
    for sel in (("#application-form", "form.application-form", "form[action*='apply']", "form")
                if board == "lever" else ("#application-form", "#application_form", "form#application", "form")):
        el = page.query_selector(sel)
        if el:
            return el
    return None


def _submit_button(form):
    for sel in _SUBMIT:
        try:
            btn = form.query_selector(sel)
            if btn and btn.is_visible():
                return btn
        except Exception:
            continue
    return None


def _errors(form) -> list[str]:
    try:
        return form.evaluate(FORM_ERRORS_JS) or []
    except Exception:
        return []


_RESUME_INPUT = {"lever": ('input[type="file"][name="resume"]',),
                 "greenhouse": ('input[type="file"]#resume', 'input[type="file"][name="resume"]',
                                'input[type="file"][id*="resume" i]')}


def _resume_input(page, board: str):
    for sel in _RESUME_INPUT.get(board, ()):    # never "any file box": that may be the cover-letter one
        el = page.query_selector(f"#application-form {sel}") or page.query_selector(sel)
        if el:
            return el
    return None


def resume_attached(page, board: str, resume: str) -> bool:
    """The form shows the resume: the file box holds it, or (Greenhouse swaps the box for the file name) the name shows."""
    name = os.path.basename(resume).lower()
    try:
        el = _resume_input(page, board)
        if el is not None and el.evaluate("e => e.files && e.files.length > 0"):
            return True
        text = (page.inner_text("#application-form", timeout=3000) if page.query_selector("#application-form")
                else _text(page)).lower()
        return bool(name) and name in text
    except Exception:
        return False


def attach_resume(page, board: str, resume: str, tries: int = 3) -> bool:
    """Upload the resume and check the form kept it. A page still starting up can drop a file chosen too early,
    so it is checked and tried again (Lever / Greenhouse also read it into the fields: done before filling)."""
    if not resume or not os.path.isfile(resume):
        return False
    for attempt in range(1, tries + 1):
        if resume_attached(page, board, resume):
            return True
        el = _resume_input(page, board)
        if el is None:
            time.sleep(2)
            continue
        try:
            el.set_input_files(resume, timeout=15000)
        except Exception as err:
            if is_nav_error(err):
                raise
            log.info(f"[ATS Apply]     resume upload try {attempt} failed: {str(err).splitlines()[0][:120]}")
        for _ in range(20):                  # Lever shows "Analyzing resume..." while it reads the file
            time.sleep(0.5)
            if not page.query_selector(".resume-upload-working:visible, .resume-upload-loading:visible") \
                    and resume_attached(page, board, resume):
                return True
    return resume_attached(page, board, resume)


# ── Greenhouse: the board's own question list ───────────────
# Greenhouse publishes every question of a job's form (label, required, the options of each list) on its public
# job-board API, and the form's fields carry the same ids. Answering from that list avoids reading labels off the
# page (its phone-country list is hidden in every form and confuses a generic reader).
_GH_TYPES = {"input_text": "text", "textarea": "textarea", "multi_value_single_select": "select",
             "multi_value_multi_select": "select"}
_EDUCATION = (("school--0", "university", "School / university"), ("degree--0", "degree", "Degree"),
              ("discipline--0", "discipline", "Discipline / field of study"))


def greenhouse_job(job: dict) -> tuple[int | None, dict | None]:
    """(HTTP status, job data) from Greenhouse's public API; (None, None) when the board / id isn't known or the
    request failed. A 404 means the job was taken down."""
    import requests

    url = str(job.get("url") or "")
    m = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([A-Za-z0-9_\-]+)/jobs/(\d+)", url)
    token, jid = (m.group(1), m.group(2)) if m else (job.get("token") or "", "")
    if not jid:
        hit = _GH_ID.search(url)
        jid = next((g for g in hit.groups() if g), "") if hit else ""
    if not (token and jid):
        return None, None
    try:
        r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{jid}", params={"questions": "true"},
                         headers={"User-Agent": "job-applier/1.0"}, timeout=20)
        data = r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None, None
    return r.status_code, data if isinstance(data, dict) else None


def greenhouse_questions(job: dict, data: dict | None = None) -> list[dict] | None:
    """The form's questions from Greenhouse's public API (or the already fetched `data`), or None when unknown."""
    if data is None:
        data = greenhouse_job(job)[1]
    if not isinstance(data, dict):
        return None
    blocks = list(data.get("questions") or [])
    for c in data.get("compliance") or []:          # EEO: your GENDER / ETHNICITY / ... settings, else "prefer not to say"
        blocks += c.get("questions") or []
    out = []
    for q in blocks:
        label = re.sub(r"<[^>]+>", " ", str(q.get("label") or "")).strip()
        if " " not in label:                     # "DisabilityStatus" → "Disability Status"
            label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", label)
        for f in q.get("fields") or []:
            kind = _GH_TYPES.get(str(f.get("type")))
            if not kind or not f.get("name"):
                continue
            out.append({"qid": f["name"], "kind": kind, "question": re.sub(r"\s+", " ", label), "placeholder": "",
                        "options": [str(v.get("label")) for v in f.get("values") or [] if v.get("label")],
                        "required": bool(q.get("required")), "maxlength": None})
    return out


def _by_id(page, fid: str):
    return page.query_selector(f'[id="{fid}"]')


def _pick_option(page, fid: str, value: str, type_first: bool) -> str:
    """Choose `value` in the react-select list whose input has id `fid`; returns the option chosen ('' if none)."""
    from engine.ai.form_answers import closest_option

    el = _by_id(page, fid)
    if el is None:
        return ""
    el.click()
    time.sleep(0.4)
    if type_first:
        el.type(value[:40], delay=30)
        time.sleep(1.5)
    opts = page.query_selector_all(f'[id^="react-select-{fid}-option-"]')
    texts = [(o.inner_text() or "").strip() for o in opts]
    hit = closest_option(value, texts)
    if hit is None and not type_first:          # a long list shows a part: type to narrow it
        el.type(value[:40], delay=30)
        time.sleep(1.5)
        opts = page.query_selector_all(f'[id^="react-select-{fid}-option-"]')
        texts = [(o.inner_text() or "").strip() for o in opts]
        hit = closest_option(value, texts)
    if hit is None:
        page.keyboard.press("Escape")
        return ""
    opts[texts.index(hit)].click()
    time.sleep(0.3)
    return hit


def _phone_country(page, country: str) -> None:
    """The phone box's country flag (intl-tel-input), so the number is read with the right dial code."""
    box = _by_id(page, "country")
    if box is None or not country:
        return
    try:
        box.click()
        box.type(country, delay=30)
        time.sleep(0.8)
        for o in page.query_selector_all('[id^="iti-"][id*="__item-"]'):
            if o.is_visible() and (o.inner_text() or "").strip().lower().startswith(country.lower()):
                o.click()
                return
        page.keyboard.press("Escape")
    except Exception:
        pass


def fill_greenhouse(page, form, questions: list[dict], candidate: dict, job: dict, note=None, generate=None,
                    memory=None) -> FillReport:
    """Answer Greenhouse's own question list and put each answer in the field with that id."""
    from engine.ai.form_answers import answer_questions, wants_intro_note

    report = FillReport()
    present = [q for q in questions if _by_id(page, q["qid"]) is not None]
    cand = candidate
    if note and not cand.get("intro_note") and any(wants_intro_note(q, cand) for q in present):
        cand = {**cand, "intro_note": note()}
    answers, logs = answer_questions(present, cand, job, intro_note=cand.get("intro_note", ""), generate=generate,
                                     memory=memory)
    report.logs.extend(logs)
    _phone_country(page, str(candidate.get("country") or ""))
    asked: list[dict] = []
    report.asked = asked                         # type: ignore[attr-defined]
    for q in present:
        value = (answers.get(q["qid"]) or {}).get("value")
        if isinstance(value, list):
            value = value[0] if value else ""
        if value is True:
            value = "Yes"
        label = q["question"][:60]
        done = ""
        if value not in (None, "", False):
            try:
                if q["kind"] == "select":
                    done = _pick_option(page, q["qid"], str(value), type_first=len(q["options"]) > 40)
                    if not done:
                        report.logs.append(f"[missing] {label} → — (could not pick '{str(value)[:40]}')")
                else:
                    el = _by_id(page, q["qid"])
                    el.fill(str(value))
                    done = str(value)
            except Exception as err:
                if is_nav_error(err):
                    raise
        if done:
            report.changed += 1
        elif q["required"]:
            report.missing.append(label)
        src = (answers.get(q["qid"]) or {}).get("source") or "missing"
        if src not in ("rule", "saved", "intro note", "profile") and not (src == "missing" and not q["required"]):
            asked.append({"question": q["question"], "answered_by": "missing" if not done else src,
                          "answer": str(value or "")[:300], "options": " / ".join(q["options"][:12])})
    # Education (not in the API list): from your profile, typed into its search list
    for fid, key, label in _EDUCATION:
        if _by_id(page, fid) is None:
            continue
        value = str(candidate.get(key) or (candidate.get("highest_qualification") if key == "degree" else "") or "")
        shown = ""
        if value:      # the name, then (discipline only) its first word ("Electronics"), then the list's "Other";
            # a school is never matched by one word (a common first word like "National" would pick another college)
            tries = [value, value.split()[0]] if key == "discipline" else [value]
            for attempt in [*dict.fromkeys(tries), *(["Other"] if key != "degree" else [])]:
                shown = _pick_option(page, fid, attempt, type_first=True)
                if shown:
                    break
        report.logs.append(f"[{'profile' if shown else 'missing'}] {label} → {shown or '— (set ' + key.upper() + ' in your profile)'}")
        if shown:
            report.changed += 1
    return report


def alert_you(page=None) -> None:
    """A sound (Windows) and the tab brought to the front: the bot needs you in the window."""
    import sys

    try:
        if sys.platform == "win32":                     # winsound exists only on Windows (mypy checks per platform)
            import winsound

            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        else:
            sys.stdout.write("\a")                      # the terminal bell elsewhere
            sys.stdout.flush()
    except Exception:
        pass
    try:
        if page is not None:
            page.bring_to_front()
    except Exception:
        pass


def wait_for_you(page, why: str, seconds: int) -> bool:
    """A visible window: show what is needed and wait until the application is sent (True), the tab is closed
    or time is up (False)."""
    from engine.browser import show_banner

    alert_you(page)
    show_banner(page, f"🙋 Job Applier: {why}, then press Submit. Waiting {seconds // 60} min…", "#b35900")
    log.info(f"[ATS Apply]   🙋 {why}: finish it in the browser window and press Submit (waiting up to {seconds}s)")
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(2)
        try:
            if page.is_closed():
                return False
        except Exception:
            return False
        if is_done(page):
            return True
    return False


# ── One application ─────────────────────────────────────────
def _enter_email_code(page, form, inbox, candidate: dict, job: dict, since: datetime) -> bool:
    """Greenhouse's "enter the security code we emailed you": the code is read from your mailbox (only when the
    form's email is that mailbox), typed in, and the form sent again. True once the thank-you page shows."""
    from engine.atsapply.otp import fill_email_code

    if inbox is None or str(candidate.get("email") or "").strip().lower() != str(getattr(inbox, "user", "")).lower():
        return False
    domains = {urlparse(page.url).netloc, urlparse(str(job.get("url") or "")).netloc, "greenhouse.io",
               "greenhouse-mail.io", "lever.co", str(job.get("domain") or "")}
    if not fill_email_code(page, inbox, {d for d in domains if d}, since, names=(str(job.get("company") or ""),)):
        return False
    button = _submit_button(form)
    if button is not None:
        button.click()
    for _ in range(25):
        time.sleep(1)
        if is_done(page):
            return True
    return False


def apply_to_job(page, job: dict, candidate: dict, note=None, dry_run: bool = False, wait_s: int = 0,
                 generate=None, inbox=None) -> dict:
    """Open the job's form, answer it and send it (see the module docstring for the statuses)."""
    from engine.browser import resilient_goto
    from engine.browser.chrome import show_status

    result = {"key": job_key(job), "title": job.get("title", ""), "company": job.get("company", ""),
              "board": board_of(job), "job_url": job.get("url", ""), "form_url": form_url(job),
              "status": "failed", "message": "", "missing": []}
    if not result["form_url"]:
        result.update(status="needs_you", message="the application form's address could not be worked out: open the link")
        return result
    api_status, api_data = greenhouse_job(job) if result["board"] == "greenhouse" else (None, None)
    if api_status == 404:                        # taken down: no need to open the page
        result.update(status="closed", message="the job is no longer open")
        return result
    try:
        if not resilient_goto(page, result["form_url"], tag="[ATS Apply]"):
            result.update(status="failed", message="the form did not load")
            return result
        show_status(page, f"Applying: {result['title'][:60]} — {result['company'][:40]}")
        from engine.atsapply.popups import tidy
        tidy(page)                                # a cookie banner over the form
        time.sleep(2)
        form = _form(page, result["board"])
        if form is None or not form.query_selector("input, textarea, select"):
            try:                                 # a closed job redirects a moment after loading: let it finish
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            form = _form(page, result["board"])
        if form is None or not form.query_selector("input, textarea, select"):
            closed = _CLOSED_TEXT.search(_text(page)) or _closed_url(page.url, result["form_url"])
            result.update(status="closed" if closed else "failed",
                          message="the job is no longer open" if closed else "no application form on the page")
            return result
        try:                                     # let the page finish starting up before choosing a file
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        resume = str(candidate.get("resume_path") or "")
        has_resume = attach_resume(page, result["board"], resume)
        log.info(f"[ATS Apply]     [profile] Resume/CV → {os.path.basename(resume) if has_resume else '— NOT attached'}")
        memory = run_memory(candidate)          # option answers are reused across the run's forms
        questions = greenhouse_questions(job, api_data) if result["board"] == "greenhouse" else None
        if questions:
            report = fill_greenhouse(page, form, questions, candidate, job, note=note, generate=generate, memory=memory)
        else:
            report = fill_form(page, form, candidate, job, note=note, generate=generate, memory=memory)
        result["asked"] = getattr(report, "asked", None) or [
            {"question": line.split("] ", 1)[-1].split(" → ")[0], "answered_by": line[1:line.index("]")],
             "answer": line.split(" → ", 1)[-1], "options": ""}
            for line in report.logs if line.startswith(("[ai", "[missing", "[fallback"))]
        for line in report.logs:
            log.info(f"[ATS Apply]     {line}")
        # checked again at the end: never sent without the resume
        if not attach_resume(page, result["board"], resume, tries=2):
            report.missing = [*report.missing, "Resume/CV (could not attach the file)"]
        result["missing"] = report.missing
        gate = blocked_by(page, codes=False)
        if dry_run:
            result.update(status="dry_run", message="filled, not sent (dry run)"
                          + (f"; {len(report.missing)} question(s) left for you" if report.missing else ""))
            return result
        if report.missing or gate:
            why = (f"answer {len(report.missing)} question(s) the profile can't" if report.missing else f"pass {gate}")
            if wait_s and wait_for_you(page, why[0].upper() + why[1:], wait_s):
                result.update(status="applied", message="sent after you finished it")
                return result
            result.update(status="needs_you", message=why + ": open the form to finish it")
            return result
        button = _submit_button(form)
        if button is None:
            result.update(status="needs_you", message="no Submit button found: open the form to send it")
            return result
        submitted_at = datetime.now(UTC)
        button.click()
        for _ in range(20):                    # up to ~20 s for the thank-you page, a check, or errors
            time.sleep(1)
            if is_done(page):
                result.update(status="applied", message="sent")
                return result
            gate = blocked_by(page)
            if gate:
                break
        if gate == "an email code" and _enter_email_code(page, form, inbox, candidate, job, submitted_at):
            result.update(status="applied", message="sent (security code read from your email)")
            return result
        if gate:
            if wait_s and wait_for_you(page, f"Pass {gate}", wait_s):
                result.update(status="applied", message=f"sent after you passed {gate}")
                return result
            result.update(status="needs_you", message=f"the form asked for {gate}: open it to finish")
            return result
        errors = _errors(form) if not page.is_closed() else []
        if wait_s and wait_for_you(page, "The form did not confirm it was sent: check it", wait_s):
            result.update(status="applied", message="sent by you")
            return result
        result.update(status="needs_you", message="no confirmation after Submit" + (f": {'; '.join(errors)[:200]}" if errors else ""))
        return result
    except Exception as err:
        short = str(err).splitlines()[0][:160] if str(err) else type(err).__name__
        closed = "closed" in short.lower() and ("target" in short.lower() or "browser" in short.lower())
        result.update(status="stopped" if closed else "failed", message=short)
        return result
