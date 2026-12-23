"""
engine/forms/filler.py — fill in an application form in a browser page.

    report = fill_form(page, form_root, candidate, job, note=write_note)
    report.logs     one line per question: "[rule] Full Name* → Test Candidate", "[missing] Salary* → — (set …)"
    report.missing  required questions still empty (the form will not send without them)
    report.changed  fields whose value really changed (0 → a second pass has nothing new to send)

Every kind of field: text boxes, rich-text boxes, dates, radios, checkboxes, dropdowns, searchable dropdowns
(react-select and similar; country / location pickers are typed into), button dropdowns that open a list
(Workday's; long lists such as countries are matched to your profile without AI) and resume uploads. Answers come from
engine/ai/form_answers.py: profile rules → one AI request for the rest → an honest fallback. AI answers to
option questions are remembered for the run (run_memory), so repeated questions cost no AI call.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field

from playwright.sync_api import Error as PlaywrightError

from engine.forms.scripts import (
    DROPDOWN_OPTIONS_JS,
    DROPDOWN_VALUE_JS,
    EXTRACT_DROPDOWNS_JS,
    EXTRACT_QUESTIONS_JS,
    EXTRACT_UPLOADS_JS,
    FILL_ANSWERS_JS,
)

LISTED_OPTIONS_LIMIT = 80        # a dropdown showing more than this (countries…) is typed into when it can be
_NAV_ERRORS = ("execution context was destroyed", "because of a navigation", "frame was detached",
               "cannot find context with specified id", "interrupted by another navigation")
_COUNTRY_Q = re.compile(r"\bcountry\b|country code|dial(?:ling)? code", re.I)
_LOCATION_Q = re.compile(r"\b(?:location|city|where (?:are|do) you (?:currently |presently |now )?(?:based|live|located)|based in|"
                         r"current(?:ly)? (?:located|living|residing))\b", re.I)
_RESUME_Q = re.compile(r"resume|résumé|\bcv\b|curriculum vitae", re.I)
_NOT_RESUME_Q = re.compile(r"cover letter|portfolio|transcript|certificate|photo|id proof|passport", re.I)


def is_nav_error(err) -> bool:
    """The page navigated (reloaded / redirected) while it was being read."""
    msg = str(err).lower()
    return any(s in msg for s in _NAV_ERRORS)


@dataclass
class FillReport:
    logs: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    changed: int = 0


# ── Answers remembered for the run ──────────────────────────
_RUN_MEMORY: dict[str, dict] = {}


def run_memory(candidate: dict) -> dict:
    """The answer memory for this candidate in this run (one per person: profiles never share answers)."""
    who = f"{candidate.get('name', '')}|{candidate.get('email', '')}"
    return _RUN_MEMORY.setdefault(who, {})


def forget_answers() -> None:
    _RUN_MEMORY.clear()


# ── Searchable dropdowns ────────────────────────────────────
def typed_values(question: str, p: dict) -> list[str]:
    """What to type into a country / location picker: the city, then the region, then the country."""
    country = str(p.get("country") or "").strip()
    if _COUNTRY_Q.search(question or ""):
        return [country] if country else []
    if _LOCATION_Q.search(question or ""):
        parts = [s.strip() for s in re.split(r"[,()]", str(p.get("current_location") or "")) if s.strip()]
        nearby = [str(x) for x in p.get("location_nearby") or []]
        return list(dict.fromkeys(parts + nearby + ([country] if country else [])))
    return []


def best_match(value: str, options: list[str]) -> int | None:
    """Index of the option that best matches what was typed: exact, then starts with it, then the whole word,
    then anywhere ("India" picks "India", not "British Indian Ocean Territory" or "Indianapolis")."""
    v = value.strip().lower()
    if not v:
        return None
    low = [o.strip().lower() for o in options]
    word = re.compile(r"(?<![a-z0-9])" + re.escape(v) + r"(?![a-z0-9])")
    for test in (lambda o: o == v, lambda o: o.startswith(v) and word.search(o) is not None,
                 lambda o: word.search(o) is not None, lambda o: v in o):
        hit = next((i for i, o in enumerate(low) if test(o)), None)
        if hit is not None:
            return hit
    return None


def _blur(el) -> None:
    try:
        el.evaluate("e => e.blur()")      # closes the menu without choosing (Tab would choose; Escape could close a modal)
    except PlaywrightError:
        pass


def _click(el) -> None:
    try:
        el.evaluate("""el => {
            if (typeof el.click === 'function') el.click();
            else el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));
        }""")
    except PlaywrightError:
        pass


def _open_menu(page, el, click: bool = False) -> list[str]:
    """Open the dropdown (a button-style one by clicking it) and read its options."""
    try:
        if click:
            try:
                el.click(timeout=3000)
            except PlaywrightError as e:
                if is_nav_error(e):
                    raise
                _click(el)
        else:
            el.focus()
            page.keyboard.press("ArrowDown")
        options: list[str] = []
        for _ in range(4):
            time.sleep(0.2)
            options = el.evaluate(DROPDOWN_OPTIONS_JS) or []
            if options:
                break
        return options
    except PlaywrightError as e:
        if is_nav_error(e):
            raise
        return []


def _choose(page, el, index: int) -> str:
    """Click option `index` of the open menu; returns what the dropdown shows afterwards ('' if nothing)."""
    opt = page.query_selector(f'[data-ja-ddopt="{index}"]')
    if not opt:
        return ""
    label = (opt.inner_text() or "").strip()
    _click(opt)
    time.sleep(0.3)
    try:
        shown = el.evaluate(DROPDOWN_VALUE_JS) or ""
    except PlaywrightError:
        shown = ""
    menu_open = bool(page.query_selector(f'[data-ja-ddopt="{index}"]:visible'))
    return shown or ("" if menu_open else label)   # no value shown but the menu closed: taken as chosen


def _close_menu(page, el, click: bool) -> None:
    """Close a menu opened only to read it. A button-style one is clicked again (never Escape: that can close the
    whole apply dialog); a text one loses focus."""
    if not click:
        _blur(el)
        return
    try:
        if page.query_selector("[data-ja-ddopt]:visible"):
            el.click(timeout=2000)
    except PlaywrightError:
        pass


def _pick(page, el, choice: str, click: bool = False) -> str:
    options = _open_menu(page, el, click)
    shown = _choose(page, el, options.index(choice)) if choice in options else ""
    if not shown:
        _close_menu(page, el, click)
    elif not click:
        _blur(el)
    return shown


def _type_and_pick(page, el, values: list[str]) -> str:
    """Type into a search-as-you-type dropdown and pick the best match (see best_match)."""
    for value in values:
        options: list[str] = []
        try:
            el.fill("", timeout=3000)
            el.focus()
            page.keyboard.type(value, delay=40)
            for _ in range(6):                   # results are fetched as you type
                time.sleep(0.25)
                options = el.evaluate(DROPDOWN_OPTIONS_JS) or []
                if options:
                    break
        except PlaywrightError as e:
            if is_nav_error(e):
                raise
            options = []
        hit = best_match(value, options)
        if hit is not None:
            shown = _choose(page, el, hit)
            if shown:
                _blur(el)
                return shown
    try:
        el.fill("", timeout=3000)
    except PlaywrightError:
        pass
    _blur(el)
    return ""


def _read_dropdowns(page, root, p: dict) -> list[dict]:
    """Empty searchable dropdowns, each with its options (opened to look) and, for a country / location picker
    whose list is empty or too long to show, what to type instead."""
    try:
        found = root.evaluate(EXTRACT_DROPDOWNS_JS) or []
    except PlaywrightError as e:
        if is_nav_error(e):
            raise
        return []
    out = []
    for d in found:
        el = root.query_selector(f'[data-ja-dd="{d["id"]}"]') if d.get("id") else None
        if not el:
            out.append({**d, "options": [], "typed": []})
            continue
        click = bool(d.get("custom"))
        options = _open_menu(page, el, click)
        _close_menu(page, el, click)
        typed = typed_values(d.get("question") or "", p)
        if typed and (not options or len(options) > LISTED_OPTIONS_LIMIT):
            # a button list can't be typed into: the long list (countries…) is matched to the profile here
            out.append({**d, "options": [], "typed": typed, "all_options": options if click else []})
        else:
            out.append({**d, "options": options, "typed": []})
    return out


# ── File uploads ────────────────────────────────────────────
def _accepts_pdf(accept: str) -> bool:
    a = (accept or "").lower()
    return not a or "pdf" in a or "*" in a or "application/" in a


def _uploads(root, p: dict, report: FillReport) -> None:
    """A resume / CV box gets the profile's resume; any other required upload is reported as missing."""
    try:
        boxes = root.evaluate(EXTRACT_UPLOADS_JS) or []
    except PlaywrightError as e:
        if is_nav_error(e):
            raise
        return
    resume = str(p.get("resume_path") or "")
    for box in boxes:
        label = (box.get("question") or "File upload").strip()[:60]
        q = box.get("question") or ""
        el = root.query_selector(f'[data-ja-file="{box["id"]}"]')
        if el and _RESUME_Q.search(q) and not _NOT_RESUME_Q.search(q) and resume and os.path.isfile(resume) \
                and _accepts_pdf(box.get("accept", "")):
            try:
                el.set_input_files(resume, timeout=10000)
                report.logs.append(f"[profile] {label} → {os.path.basename(resume)}")
                report.changed += 1
                continue
            except PlaywrightError as e:
                if is_nav_error(e):
                    raise
        if box.get("required"):
            why = "set RESUME_PATH in your profile" if _RESUME_Q.search(q) else "file upload, left for you"
            report.logs.append(f"[missing] {label} → — ({why})")
            report.missing.append(label)


# ── The whole form ──────────────────────────────────────────
def _answered(a: dict | None) -> bool:
    return a is not None and a.get("value") not in (None, "", [], False)


def fill_form(page, root, candidate: dict, job: dict | None = None, note=None, generate=None,
              memory: dict | None = None) -> FillReport:
    """
    Answer every empty question under `root` (the form, e.g. an apply modal) and put the answers in.
    note: a function that writes the intro note; only called when the form has a box for it.
    memory: answers remembered for the run (run_memory(candidate)); None = remember nothing.
    """
    from engine.ai.form_answers import answer_questions, fill_plan, wants_intro_note

    job = job or {}
    report = FillReport()
    questions = root.evaluate(EXTRACT_QUESTIONS_JS) or []
    dropdowns = _read_dropdowns(page, root, candidate) if page is not None else []
    asked = questions + [{"qid": d["id"], "kind": "select", "question": d.get("question") or "", "placeholder": "",
                          "options": d["options"], "required": d.get("required", False), "maxlength": None}
                         for d in dropdowns if d.get("options")]
    answers: dict = {}
    if asked:
        # the AI intro note is only written when a box will use it
        if note and not candidate.get("intro_note") and any(wants_intro_note(q, candidate) for q in questions):
            candidate = {**candidate, "intro_note": note()}
        answers, report.logs = answer_questions(asked, candidate, job, intro_note=candidate.get("intro_note", ""),
                                                generate=generate, memory=memory)
    plan = fill_plan(questions, answers)
    report.changed = len(root.evaluate(FILL_ANSWERS_JS, plan) or []) if plan else 0
    report.missing = [(q.get("question") or q.get("placeholder") or q["kind"]).strip()[:60]
                      for q in questions if q.get("required") and not _answered(answers.get(q["qid"]))]

    for d in dropdowns:
        label = (d.get("question") or "dropdown").strip()[:60]
        el = root.query_selector(f'[data-ja-dd="{d["id"]}"]') if d.get("id") else None
        shown = ""
        if el and d.get("typed") and d.get("custom"):
            hit = next((h for h in (best_match(v, d.get("all_options") or []) for v in d["typed"]) if h is not None), None)
            shown = _pick(page, el, d["all_options"][hit], click=True) if hit is not None else ""
            if shown or d.get("required"):
                report.logs.append(f"[rule] {label} → {shown or '— (no match in the list)'}")
        elif el and d.get("typed"):
            shown = _type_and_pick(page, el, d["typed"])
            if shown or d.get("required"):
                report.logs.append(f"[rule] {label} → {shown or '— (no match in the list)'}")
        elif el and d.get("options"):
            choice = (answers.get(d["id"]) or {}).get("value")
            if isinstance(choice, str) and choice:
                shown = _pick(page, el, choice, click=bool(d.get("custom")))
                if not shown:
                    report.logs.append(f"[missing] {label} → — (could not pick '{choice[:40]}' in the list)")
        elif d.get("required"):
            why = "the list showed no options"
            report.logs.append(f"[missing] {label} → — ({why})")
        if shown:
            report.changed += 1
        elif d.get("required"):
            report.missing.append(label)

    if page is not None:
        _uploads(root, candidate, report)
    return report
