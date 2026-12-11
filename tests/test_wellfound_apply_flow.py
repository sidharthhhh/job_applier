"""
Wellfound apply flow, end to end in headless Chromium against local pages that copy the apply modal: no network,
no login. Each test pins one failure seen in real runs:
  - "Execution context was destroyed": the job page reloaded itself while it was being read
  - a field labelled with ANOTHER question's text ("Email*" on the LinkedIn box, radio options that were the
    whole question block), so the wrong answer went in
  - "Submit button not found": modals that send you to the company's own site, or that are not a form at all
  - a send button that starts disabled (wrongly reported as "employer disabled")
  - a send the form rejects: its errors are read, the missing answer filled, and it is sent again
  - searchable dropdowns (react-select style, location typeahead) that were never answered
and the harder forms: steps ("Next"), resume uploads, dates, rich-text boxes, a captcha or a logout mid-run,
Wellfound's application limit, and answers remembered across jobs.
Skipped when Playwright's Chromium is not installed (`python -m playwright install chromium`).
"""

import json
import os
import re
import time
import types
import uuid
from datetime import date, datetime
from types import SimpleNamespace

import pytest

JOB = {"job_id": "1", "title": "DevOps Engineer", "company": "Acme", "description": "Kubernetes on AWS.",
       "apply_url": "https://wellfound.com/jobs/1-devops-engineer"}
NOTE = "I run Kubernetes on AWS with Terraform and would bring that straight to Acme's platform team."

PAGE = """<!doctype html><html><body>
<div id="job"><h1>DevOps Engineer</h1>__APPLY__</div>
<div id="root"></div>
<template id="modal">__MODAL__</template>
<script>
function openModal() {
  document.getElementById('root').innerHTML = '<div class="ReactModal__Overlay ReactModal__Overlay--after-open">' +
      '<div class="ReactModal__Content">' + document.getElementById('modal').innerHTML + '</div></div>';
  if (window.onModal) window.onModal(document.querySelector('.ReactModal__Content'));
}
function send() {                      // what Wellfound does with the form
  const m = document.querySelector('.ReactModal__Content');
  window.sends = (window.sends || 0) + 1;
  const empty = Array.from(m.querySelectorAll('[data-req]')).filter(el =>
      el.type === 'radio' ? !m.querySelector('input[name="' + el.name + '"]:checked') : !el.value.trim());
  window.sent = {};
  for (const el of m.querySelectorAll('[id]'))
      window.sent[el.id] = el.type === 'radio' || el.type === 'checkbox' ? el.checked :
                           ('value' in el ? el.value : el.textContent.trim());
  if (!empty.length) {
    document.getElementById('root').innerHTML = '';
    document.getElementById('job').insertAdjacentHTML('beforeend', '<button disabled>Applied</button>');
    return;
  }
  for (const el of m.querySelectorAll('[data-later]')) el.hidden = false;    // shows up after a failed send
  if (!m.querySelector('[role=alert]'))
    m.insertAdjacentHTML('beforeend', '<div role="alert">Please answer all required questions</div>');
}
__SCRIPT__
</script></body></html>"""
APPLY_BUTTON = '<button onclick="openModal()">Apply</button>'
SEND = '<button type="submit" id="send" onclick="send()">Send application</button>'


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True)
        except sync_api.Error as e:
            pytest.skip(f"Chromium is not installed: {str(e).splitlines()[0]}")
        yield b
        b.close()


def _no_wait():
    fake = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("_")})
    fake.sleep = lambda s: None
    return fake


def answers_by_question(prompt: str, wanted: dict) -> str:
    """A fake AI: answers each question in the prompt whose text contains one of `wanted`'s keys."""
    out = {}
    for qid, question in re.findall(r"- id: (\w+) \| kind: \w+ \| required: \w+\n  question: (.*)", prompt):
        for key, value in wanted.items():
            if key.lower() in question.lower():
                out[qid] = value
    return json.dumps(out)


@pytest.fixture
def site(browser, candidate, monkeypatch, tmp_path):
    """site.run(modal_html, ...) -> result. The job page is served at JOB['apply_url']; AI and waits are faked."""
    from engine.ai import router
    from engine.core.config import Config
    from engine.forms import filler
    from personal.wellfound.scraper import auto_apply

    monkeypatch.setattr(auto_apply, "time", _no_wait())
    monkeypatch.setattr(filler, "time", _no_wait())
    filler.forget_answers()                      # answers remembered by an earlier test are not this one's
    monkeypatch.setattr(auto_apply, "PAGE_WAIT_MS", 1500)
    monkeypatch.setattr(auto_apply, "_debug_dir", lambda: str(tmp_path / "wellfound_debug"))
    st = SimpleNamespace(notes=0, prompts=[], ai={}, page_html="", page=None, logs=[], tmp=tmp_path)

    def fake_note(*a, **k):
        st.notes += 1
        return NOTE

    def fake_ai(prompt, **kw):
        st.prompts.append(prompt)
        return answers_by_question(prompt, st.ai)

    monkeypatch.setattr(auto_apply, "_generate_intro_note", fake_note)
    monkeypatch.setattr(router, "generate_text", fake_ai)
    for level in ("info", "warning"):
        monkeypatch.setattr(auto_apply.log, level, lambda msg, *a, **k: st.logs.append(str(msg)))

    context = browser.new_context()
    context.route("https://wellfound.com/**", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body="<h1>Log in to Wellfound</h1>" if "/login" in route.request.url else st.page_html))
    context.route("https://geo.captcha-delivery.com/**", lambda route: route.fulfill(status=200, body=""))
    st.page = context.new_page()

    def run(modal: str, script: str = "", apply: str = APPLY_BUTTON, page=None, dry_run=False):
        st.page_html = PAGE.replace("__APPLY__", apply).replace("__MODAL__", modal).replace("__SCRIPT__", script)
        return auto_apply.auto_apply_to_job(
            page or st.page, dict(JOB), Config.YOUR_NAME, Config.YOUR_ROLE, Config.YOUR_SKILLS,
            Config.YOUR_EXPERIENCE, "http://localhost:11434", "none", 80, your_mobile=Config.YOUR_MOBILE,
            your_linkedin=Config.YOUR_LINKEDIN, your_github=Config.YOUR_GITHUB, dry_run=dry_run)

    def opened(modal: str, script: str = ""):
        """The page with the modal open (for reading the questions directly)."""
        st.page_html = PAGE.replace("__APPLY__", APPLY_BUTTON).replace("__MODAL__", modal).replace("__SCRIPT__", script)
        st.page.goto(JOB["apply_url"])
        st.page.evaluate("openModal()")
        return st.page.query_selector(".ReactModal__Content")

    st.run, st.opened = run, opened
    yield st
    context.close()


# ── questions are read from each field's own block ────────────
# Wellfound shows the employer's own questions like this: the label is a <p>, not a <label>; radios sit flat
# next to their texts; the email box is filled in already.
CUSTOM_QUESTIONS = """
<div class="hdr"><h2>Apply to Acme</h2><div>DevOps Engineer · $120k – $150k · Remote (US)</div></div>
<div class="note"><div>Your hiring contact is Kelly Shea</div>
  <p>What interests you about working for this company?</p><textarea id="interest" data-req></textarea></div>
<div class="qs">
  <div><p>Full Name*</p><input type="text" id="name" data-req></div>
  <div><p>Email*</p><input type="email" id="email" value="already.there@example.com"></div>
  <div><p>Linkedin URL*</p><input type="text" id="linkedin" placeholder="https://" data-req></div>
  <div><p>Phone Number*</p><input type="text" id="phone" data-req></div>
  <div><p>Desired Salary*</p><input type="text" id="salary" data-req><small>Include the currency</small></div>
  <div><p>Do you live in the listed location for this position?*</p>
    <input type="radio" name="live" id="live-y" data-req><span>Yes</span>
    <input type="radio" name="live" id="live-n"><span>No</span></div>
  <div><p>Are you legally authorized to work in the United States without requiring sponsorship?*</p>
    <div><input type="radio" name="auth" id="auth-y" data-req><span>Yes</span></div>
    <div><input type="radio" name="auth" id="auth-n"><span>No</span></div></div>
  <div><span>US work authorization</span><span>*</span>
    <select id="us-auth" data-req><option value="">Select...</option><option>US citizen</option>
      <option>Green card holder</option><option>I need sponsorship</option></select></div>
</div>
""" + SEND


def test_each_question_is_read_from_its_own_block(site):
    from personal.wellfound.scraper.auto_apply import EXTRACT_QUESTIONS_JS

    questions = site.opened(CUSTOM_QUESTIONS).evaluate(EXTRACT_QUESTIONS_JS)
    got = {q["question"]: (q["kind"], q["options"], q["required"]) for q in questions}
    note_box = next(q for q in questions if q["kind"] == "textarea")["question"]
    assert note_box.endswith("What interests you about working for this company?")
    assert "$120k" not in note_box and "Apply to Acme" not in note_box            # never the modal's header
    assert got["Full Name*"][0] == "text"
    assert got["Linkedin URL*"][0] == "text"                    # was labelled "Email*" (the prefilled box above)
    assert "Email*" not in got                                  # filled in already: left alone
    assert got["Phone Number*"][0] == "text" and got["Desired Salary*"][0] == "text"
    assert got["Do you live in the listed location for this position?*"] == ("radio", ["Yes", "No"], True)
    assert got["Are you legally authorized to work in the United States without requiring sponsorship?*"][1] == \
        ["Yes", "No"]
    assert got["US work authorization *"] == ("select", ["US citizen", "Green card holder", "I need sponsorship"], True)


def test_the_right_answer_goes_in_each_box_and_the_form_is_sent(site, candidate):
    site.ai = {"interests you": "Acme's platform work is exactly what I do: I run Kubernetes on AWS, automate it "
                                "with Terraform and keep it observable, and I want to grow that at a product startup.",
               "listed location": "No", "US work authorization": "I need sponsorship"}
    result = site.run(CUSTOM_QUESTIONS)
    assert result["status"] == "applied", result
    sent = site.page.evaluate("window.sent")
    assert sent["name"] == candidate["name"]
    assert sent["linkedin"] == candidate["socials"]["linkedin"]       # the LinkedIn box gets the LinkedIn link
    assert sent["email"] == "already.there@example.com"                # untouched
    assert sent["phone"] == candidate["mobile"] and sent["salary"] == "6 LPA"
    assert sent["live-n"] and not sent["live-y"]
    assert sent["auth-n"] and not sent["auth-y"]          # India only: NOT authorized in the US without sponsorship
    assert sent["us-auth"] == "I need sponsorship"
    assert "Kubernetes" in sent["interest"]
    assert site.notes == 0                              # no box for the intro note here: no AI call spent on one
    assert len(site.prompts) == 1                       # one AI request for the whole form


# ── a job page that reloads itself ────────────────────────────
NOTE_FORM = '<p>Why do you want to join Acme?</p><textarea id="why" data-req></textarea>' + SEND


class Reloading:
    """The page, except that its first `fail` reads hit Wellfound reloading the page."""

    def __init__(self, page, fail):
        self._page, self.fail = page, fail

    def __getattr__(self, name):
        return getattr(self._page, name)

    def query_selector(self, selector):
        from playwright.sync_api import Error

        if self.fail:
            self.fail -= 1
            raise Error("Page.query_selector: Execution context was destroyed, most likely because of a navigation")
        return self._page.query_selector(selector)


def test_a_page_that_reloads_while_being_read_is_read_again(site):
    result = site.run(NOTE_FORM, page=Reloading(site.page, fail=1))
    assert result["status"] == "applied", result
    assert site.page.evaluate("window.sent")["why"] == NOTE
    assert site.notes == 1


def test_a_page_that_keeps_reloading_is_opened_once_more(site):
    result = site.run(NOTE_FORM, page=Reloading(site.page, fail=3))       # every read of the first visit fails
    assert result["status"] == "applied", result
    assert any("opening this job once more" in line for line in site.logs)


def test_a_page_that_never_settles_is_kept_for_the_next_run(site):
    result = site.run(NOTE_FORM, page=Reloading(site.page, fail=99))
    assert result["status"] == "retry"                     # not "failed": it comes back next run
    assert "Execution context was destroyed" in result["message"]


def test_a_captcha_stops_the_run(site):
    result = site.run("", apply='<iframe src="https://geo.captcha-delivery.com/captcha/?initialCid=x"></iframe>')
    assert result["status"] == "stopped" and "captcha" in result["message"]


# ── modals that are not a form ────────────────────────────────
def test_a_modal_that_sends_you_to_the_company_site_is_external(site):
    result = site.run('<p>Acme takes applications on its own careers site.</p>'
                      '<a href="https://careers.acme.example/jobs/1">Apply on company website</a>')
    assert result["status"] == "external_ats" and result["is_external"]
    assert result["message"] == "External ATS: https://careers.acme.example/jobs/1"


def test_an_unknown_modal_is_saved_for_a_look(site):
    result = site.run('<p>Finish your profile before you apply. Call +1 415 555 0100 or write to hr@acme.example</p>'
                      '<a href="https://wellfound.com/profile/edit">Edit profile</a>'
                      '<button>Go back to the job page</button>')          # not a link to another site
    assert result["status"] == "failed"                    # failed, not "not available": --retry-failed retries it
    assert result["message"].startswith("Apply form not recognised (no send button). Modal says: 'Finish your profile")
    assert "hr@acme.example" not in result["message"] and "555" not in result["message"]
    saved = os.listdir(site.tmp / "wellfound_debug")
    assert any(n.endswith(".html") for n in saved) and any(n.endswith(".png") for n in saved)


# ── the send button ───────────────────────────────────────────
ENABLE_ON_INPUT = """window.onModal = m => m.querySelector('textarea').addEventListener('input',
    e => { m.querySelector('#send').disabled = !e.target.value.trim(); });"""
DISABLED_SEND = SEND.replace('type="submit"', 'type="submit" disabled')


def test_a_send_button_that_waits_for_the_form_is_used_once_filled(site):
    result = site.run('<p>Why do you want to join Acme?</p><textarea id="why"></textarea>' + DISABLED_SEND,
                      ENABLE_ON_INPUT)
    assert result["status"] == "applied", result            # used to be "ineligible: employer disabled"


def test_a_send_button_that_stays_disabled_is_ineligible(site):
    result = site.run('<p>Why do you want to join Acme?</p><textarea id="why"></textarea>' + DISABLED_SEND)
    assert (result["status"], result["message"]) == (
        "ineligible", "Ineligible: Employer disabled application from candidate's location/profile")


def test_a_rejected_send_is_fixed_and_sent_again(site):
    result = site.run(NOTE_FORM.replace(SEND, "") + '<div data-later hidden><p>Phone Number*</p>'
                      '<input type="tel" id="late-phone" data-req></div>' + SEND)
    assert result["status"] == "applied", result
    assert site.page.evaluate("window.sends") == 2
    assert any("Please answer all required questions" in line for line in site.logs)


def test_a_send_that_still_fails_says_why(site, monkeypatch):
    from engine.core.config import Config

    monkeypatch.setattr(Config, "EXPECTED_CTC", "")
    result = site.run('<div><p>Desired Salary (USD)*</p><input type="number" id="sal" data-req></div>' + SEND)
    assert result["status"] == "failed"
    assert result["message"] == ("Modal submission incomplete (required screening question or error): "
                                 "Please answer all required questions")
    assert any("set EXPECTED_SALARY in your profile" in line for line in site.logs)
    assert any("left empty: Desired Salary (USD)*" in line for line in site.logs)
    assert site.page.evaluate("window.sends") == 1        # nothing new to fill: not sent again blindly


REJECT_ALWAYS = """window.onModal = m => { m.querySelector('#send').onclick = () => {
  window.sends = (window.sends || 0) + 1;
  if (!m.querySelector('[role=alert]')) m.insertAdjacentHTML('beforeend', '<div role="alert">Something went wrong</div>');
}; };"""


def test_a_failed_send_with_nothing_new_to_fill_is_not_sent_again(site):
    result = site.run(NOTE_FORM, REJECT_ALWAYS)          # every box is filled; the site still says no
    assert result["status"] == "failed"
    assert result["message"].endswith(": Something went wrong")
    assert site.page.evaluate("window.sends") == 1       # the same form again would only be rejected again


def test_dry_run_fills_but_never_sends(site):
    result = site.run(NOTE_FORM, dry_run=True)
    assert result["status"] == "dry_run"
    assert site.page.evaluate("window.sends") is None


# ── searchable dropdowns ──────────────────────────────────────
DROPDOWNS = """
<div><p>How did you hear about this job?*</p>
  <div class="select__control" id="src"><div class="select__placeholder">Select...</div>
    <input role="combobox" aria-autocomplete="list" id="src-input"></div>
  <div class="select__menu" id="src-menu" hidden>
    <div role="option">LinkedIn</div><div role="option">Wellfound (AngelList)</div><div role="option">A friend</div></div>
</div>
<div><p>Where are you located?*</p>
  <div class="loc__control" id="loc"><input role="combobox" aria-autocomplete="list" id="loc-input"></div>
  <div id="loc-menu"></div>
</div>
""" + SEND
DROPDOWN_SCRIPT = """
window.onModal = m => {
  const pick = (control, text) => control.insertAdjacentHTML('afterbegin', '<div class="x__single-value">' + text + '</div>');
  const src = m.querySelector('#src-input'), menu = m.querySelector('#src-menu');
  src.addEventListener('keydown', e => { if (e.key === 'ArrowDown') menu.hidden = false; });
  src.addEventListener('blur', () => { menu.hidden = true; });
  for (const o of menu.querySelectorAll('[role=option]')) o.addEventListener('click', () => {
    m.querySelector('#src .select__placeholder').remove(); pick(m.querySelector('#src'), o.textContent); menu.hidden = true; });
  const loc = m.querySelector('#loc-input'), locMenu = m.querySelector('#loc-menu');
  const places = ['Bahadurgarh, Haryana, India', 'Delhi, India', 'Bengaluru, Karnataka, India'];
  loc.addEventListener('input', () => {
    const q = loc.value.toLowerCase();
    locMenu.innerHTML = q ? places.filter(p => p.toLowerCase().includes(q)).map(p => '<div role="option">' + p + '</div>').join('') : '';
    for (const o of locMenu.querySelectorAll('[role=option]')) o.addEventListener('click', () => {
      loc.value = ''; pick(m.querySelector('#loc'), o.textContent); locMenu.innerHTML = ''; });
  });
};"""


SELECT_SCRIPT = """
window.onModal = m => {
  const src = m.querySelector('#src-input'), menu = m.querySelector('#src-menu');
  src.addEventListener('keydown', e => { if (e.key === 'ArrowDown') menu.hidden = false; });
  for (const o of menu.querySelectorAll('[role=option]')) o.addEventListener('click', () => {
    m.querySelector('#src .select__placeholder').remove();
    m.querySelector('#src').insertAdjacentHTML('afterbegin', '<div class="x__single-value">' + o.textContent + '</div>');
    menu.hidden = true; });
};"""
YES_NO_LOCATION = """
<div><p>Are you currently located in the United States?*</p>
  <div class="select__control" id="src"><div class="select__placeholder">Select...</div>
    <input role="combobox" aria-autocomplete="list" id="src-input"></div>
  <div class="select__menu" id="src-menu" hidden><div role="option">Yes</div><div role="option">No</div></div>
</div>""" + SEND


def test_searchable_dropdowns_are_answered(site):
    result = site.run(DROPDOWNS, DROPDOWN_SCRIPT)
    assert result["status"] == "applied", result
    sent = site.page.evaluate("window.sent")
    assert sent["src"] == "Wellfound (AngelList)"          # rule: how you heard about it
    assert sent["loc"] == "Bahadurgarh, Haryana, India"     # typed from the profile's location, first match picked
    assert site.prompts == []                              # both answered by rules


def test_yes_no_dropdown_about_location_is_answered_from_its_list(site):
    # "located in …" looks like a location question, but its list is Yes / No: the list is used, nothing typed
    site.ai = {"located in": "No"}
    result = site.run(YES_NO_LOCATION, SELECT_SCRIPT)
    assert result["status"] == "applied", result
    assert site.page.evaluate("window.sent")["src"] == "No"


def test_a_dropdown_choice_that_does_not_stick_is_reported_missing(site, candidate):
    from engine.forms.filler import fill_form

    site.ai = {"located in": "No"}
    modal = site.opened(YES_NO_LOCATION, SELECT_SCRIPT.replace("o.addEventListener('click'", "o.addEventListener('x'"))
    report = fill_form(site.page, modal, candidate, JOB, generate=lambda prompt, **kw: answers_by_question(prompt, site.ai))
    assert report.missing == ["Are you currently located in the United States?*"]
    assert any("could not pick 'No'" in line for line in report.logs)
    assert report.changed == 0


STICKY_MENUS = """
<div><p>Preferred team*</p>
  <div class="select__control" id="team"><input role="combobox" aria-autocomplete="list" id="team-input"></div>
  <div class="select__menu" hidden><div role="option">Platform</div><div role="option">Data</div></div></div>
<div><p>How did you hear about this job?*</p>
  <div class="select__control" id="src"><input role="combobox" aria-autocomplete="list" id="src-input"></div>
  <div class="select__menu" hidden><div role="option">LinkedIn</div><div role="option">Wellfound (AngelList)</div></div>
</div>""" + SEND
STICKY_SCRIPT = """window.onModal = m => {          // menus open on ArrowDown and never close
  for (const input of m.querySelectorAll('input[role=combobox]'))
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') input.parentElement.nextElementSibling.hidden = false; });
};"""


def test_each_dropdown_reads_only_its_own_menu(site, candidate):
    from engine.forms import filler

    modal = site.opened(STICKY_MENUS, STICKY_SCRIPT)
    read = filler._read_dropdowns(site.page, modal, candidate)
    # the first menu is still open when the second dropdown is read: its options are not the second one's
    assert [(d["question"], d["options"]) for d in read] == [
        ("Preferred team*", ["Platform", "Data"]),
        ("How did you hear about this job?*", ["LinkedIn", "Wellfound (AngelList)"])]


# ── how each question is read ─────────────────────────────────
FLOATING = """<div class="hdr"><h2>Apply to Acme</h2><div>DevOps Engineer · $120k – $150k · Remote</div></div>
<div class="field"><input type="text" id="city" data-req><label>Current city*</label></div>
<div class="field"><input type="text" id="handle" placeholder="Your GitHub username"></div>""" + SEND

ARIA_COMBOBOX = """
<div><p>Which team would you like to join?*</p>
  <div role="combobox" aria-expanded="false" aria-haspopup="listbox"><input aria-autocomplete="list" id="team"></div></div>
<div><p>Anything else we should know?</p><textarea id="more"></textarea></div>""" + SEND


def test_a_first_field_never_takes_the_modal_header_as_its_question(site):
    from engine.forms.scripts import EXTRACT_QUESTIONS_JS

    questions = site.opened(FLOATING).evaluate(EXTRACT_QUESTIONS_JS)
    assert [q["question"] for q in questions] == ["Current city*", ""]       # the label after the box; no label
    assert questions[1]["placeholder"] == "Your GitHub username"


def test_a_combobox_wrapping_its_input_reads_its_own_question(site):
    from engine.forms.scripts import EXTRACT_DROPDOWNS_JS, EXTRACT_QUESTIONS_JS

    modal = site.opened(ARIA_COMBOBOX)
    dropdowns = modal.evaluate(EXTRACT_DROPDOWNS_JS)
    assert [(d["question"], d["required"], d["custom"]) for d in dropdowns] == [
        ("Which team would you like to join?*", True, False)]
    assert [q["question"] for q in modal.evaluate(EXTRACT_QUESTIONS_JS)] == ["Anything else we should know?"]


# ── more kinds of field ───────────────────────────────────────
def test_a_start_date_box_gets_a_date(site):
    result = site.run('<div><p>Earliest start date*</p><input type="date" id="start" data-req></div>' + SEND)
    assert result["status"] == "applied", result
    assert site.page.evaluate("window.sent")["start"] == date.today().isoformat()      # an immediate joiner


def test_a_rich_text_box_gets_the_note(site):
    result = site.run('<div><p>Why do you want to join Acme?</p><div contenteditable="true" id="why-rich"></div></div>'
                      + SEND)
    assert result["status"] == "applied", result
    assert site.page.evaluate("window.sent")["why-rich"] == NOTE


def test_the_resume_box_gets_the_resume_and_other_uploads_are_left(site, monkeypatch):
    from engine.core.config import Config

    resume = site.tmp / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n%fake\n")
    monkeypatch.setattr(Config, "RESUME_PATH", str(resume))
    result = site.run('<div><p>Resume / CV*</p><input type="file" id="cv" accept=".pdf,.doc" data-req></div>'
                      '<div><p>Cover letter*</p><input type="file" id="cover"></div>' + SEND)
    assert result["status"] == "applied", result
    sent = site.page.evaluate("window.sent")
    assert sent["cv"].endswith("resume.pdf") and sent["cover"] == ""
    assert any("[profile] Resume / CV* → resume.pdf" in line for line in site.logs)
    assert any("Cover letter* → — (file upload, left for you)" in line for line in site.logs)


# ── forms in steps ────────────────────────────────────────────
STEPS = """
<div id="s1"><h3>Step 1 of 2</h3>
  <div><p>Full Name*</p><input type="text" id="name" data-req></div>
  <button id="next" onclick="nextStep()">Next</button></div>
<div id="s2" hidden><h3>Step 2 of 2</h3>
  <div><p>Why do you want to join Acme?</p><textarea id="why" data-req></textarea></div>""" + SEND + "</div>"
STEPS_SCRIPT = """function nextStep() {
  const m = document.querySelector('.ReactModal__Content');
  if (Array.from(m.querySelectorAll('#s1 [data-req]')).some(e => !e.value.trim())) {
    if (!m.querySelector('[role=alert]'))
      m.insertAdjacentHTML('beforeend', '<div role="alert">Please answer the required questions</div>');
    return;
  }
  m.querySelector('#s1').hidden = true;
  m.querySelector('#s2').hidden = false;
}"""


def test_a_form_in_steps_is_filled_one_step_at_a_time(site, candidate):
    result = site.run(STEPS, STEPS_SCRIPT)
    assert result["status"] == "applied", result
    sent = site.page.evaluate("window.sent")
    assert sent["name"] == candidate["name"] and sent["why"] == NOTE
    assert any("on to the next step" in line for line in site.logs)


def test_a_step_the_form_will_not_leave_is_reported(site, monkeypatch):
    from engine.core.config import Config

    monkeypatch.setattr(Config, "EXPECTED_CTC", "")
    stuck = STEPS.replace("<p>Full Name*</p>", "<p>Desired Salary (USD)*</p>").replace('type="text" id="name"',
                                                                                     'type="number" id="name"')
    result = site.run(stuck, STEPS_SCRIPT)
    assert result["status"] == "failed"
    assert result["message"] == "Stuck on step 1 of the apply form: Please answer the required questions"
    assert site.page.evaluate("window.sends") is None


# ── things that stop the run ──────────────────────────────────
def test_a_captcha_after_clicking_apply_stops_the_run(site):
    show = ("window.showCaptcha = () => document.body.insertAdjacentHTML('beforeend', "
            "'<iframe src=\"https://geo.captcha-delivery.com/captcha/?initialCid=x\"></iframe>');")
    result = site.run(NOTE_FORM, show, apply='<button onclick="showCaptcha()">Apply</button>')
    assert result["status"] == "stopped" and "captcha" in result["message"]


def test_being_logged_out_stops_the_run(site):
    result = site.run(NOTE_FORM, "location.replace('https://wellfound.com/login?redirect=jobs');")
    assert result["status"] == "stopped" and "logged you out" in result["message"]


def test_the_application_limit_stops_the_run(site):
    result = site.run("<p>You've reached your daily application limit. Come back tomorrow to apply to more jobs.</p>")
    assert result["status"] == "stopped" and "application limit" in result["message"]


@pytest.mark.parametrize("text, stops", [
    ("You've reached your daily application limit.", True),
    ("You have hit the limit for today: come back tomorrow", True),
    ("Your weekly application limit is used up", True),
    ("This job has reached its limit of applicants.", False),         # about the job, not you
    ("We get too many applications to reply to each one.", False),
    ("This job has reached the maximum number of applications.", False),
    ("Answer in 300 characters (limit).", False),
])
def test_only_your_own_application_limit_stops_the_run(text, stops):
    from personal.wellfound.scraper.auto_apply import _LIMIT_RE

    assert bool(_LIMIT_RE.search(text)) is stops


# ── the Apply link ────────────────────────────────────────────
def test_an_apply_link_to_wellfound_itself_opens_the_form(site):
    result = site.run(NOTE_FORM, apply='<a href="/jobs/1-devops-engineer/apply" onclick="openModal(); return false;">'
                                       'Apply</a>')
    assert result["status"] == "applied", result            # a relative link is not the company's own site


def test_an_apply_link_to_another_site_is_external(site):
    result = site.run(NOTE_FORM, apply='<a href="https://jobs.lever.co/acme/1">Apply</a>')
    assert (result["status"], result["message"]) == ("external_ats", "External ATS: https://jobs.lever.co/acme/1")


# ── across jobs ───────────────────────────────────────────────
SHIFT = """<div><p>Which shift do you prefer?*</p>
  <label><input type="radio" name="shift" id="shift-m" data-req>Morning</label>
  <label><input type="radio" name="shift" id="shift-e">Evening</label></div>""" + SEND


def test_an_ai_answer_is_remembered_for_the_next_job(site):
    site.ai = {"shift": "Evening"}
    assert site.run(SHIFT)["status"] == "applied"
    assert site.run(SHIFT)["status"] == "applied"
    assert site.page.evaluate("window.sent")["shift-e"]
    assert len(site.prompts) == 1                        # the second job's form needed no AI request


# ── the run: retry next time, stop on a captcha ───────────────
def test_the_run_stops_on_a_captcha_and_keeps_retry_jobs(monkeypatch):
    import personal.wellfound.main as wm
    from personal.wellfound.config import WellfoundConfig as C

    backlog = [{"job_id": i, "title": "DevOps Engineer", "company": "Acme", "description": "", "min_exp": 0,
                "max_exp": 3, "posted_at": datetime(2026, 12, 10 - n)} for n, i in enumerate(["a", "b", "c"])]
    outcome = {"a": "retry", "b": "stopped", "c": "applied"}
    tried, saved = [], []

    def fake_apply(page, j, *a, **kw):
        tried.append(j["job_id"])
        return {"job_id": j["job_id"], "status": outcome[j["job_id"]], "message": "x"}

    class FakeDB:
        applied = SimpleNamespace(find=lambda *a, **k: [])
        jobs = SimpleNamespace(find=lambda *a, **k: [])

        def __init__(self, **kw):
            pass

        def clean_false_already_applied(self):
            pass

        def get_jobs_not_applied(self, *a, **k):
            return [dict(j) for j in backlog]

        def save_application(self, result):
            saved.append((result["job_id"], result["status"]))

        def handled_since(self, *a, **k):           # parallel runs: no other run handled these jobs
            return False

        def stats(self):
            return dict.fromkeys(("total_jobs_scraped", "total_applied", "total_emails_found", "total_emails_sent"), 0)

        def close(self):
            pass

    closer = SimpleNamespace(close=lambda: None, stop=lambda: None)
    monkeypatch.setattr(wm, "WellfoundMongoHandler", FakeDB)
    monkeypatch.setattr(wm, "get_authenticated_browser", lambda *a, **k: (closer, closer, None, object()))
    monkeypatch.setattr(wm, "check_llm_status", dict)
    monkeypatch.setattr(wm, "auto_apply_to_job", fake_apply)
    monkeypatch.setattr(wm.time, "sleep", lambda s: None)
    for k, v in {"PROFILE_NAME": "test", "ROLE_SLUGS": ["devops-engineer"], "SORT": "latest", "EMAIL": "a@example.com",
                 "PASSWORD": "x", "AUTO_APPLY": True, "DELAY_BETWEEN_ACTIONS": 0, "LOCATION_SLUG": "worldwide",
                 "TITLE_KEYWORDS": ["devops"], "EXCLUDE_TITLE_KEYWORDS": [], "MAX_TARGET_EXPERIENCE": 3.0,
                 "ROLE_PHRASES": ["devops engineer"], "TARGET_ROLE_KEYWORDS": ["devops"], "ANY_TECH_JOB": False,
                 "TECH_EXCEPT": [], "COFOUNDER_JOBS": False, "EQUITY_ONLY_JOBS": False, "VOLUNTEER_JOBS": False,
                 "INTERNSHIPS": False, "CONTRACT_JOBS": True}.items():
        monkeypatch.setattr(C, k, v)
    monkeypatch.setattr(C, "load", classmethod(lambda cls, profile=None: None))

    wm.run_pipeline(wm.parse_args(["--apply-only", "--limit", "3", "--profile", "test", "--no-email"]))
    assert tried == ["a", "b"]                          # stopped at the captcha: "c" waits for the next run
    assert saved == [("a", "retry")]                    # the captcha is not about the job: nothing saved for it


# ── the database ──────────────────────────────────────────────
@pytest.fixture
def mongo():
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from personal.wellfound.database.mongo_handler import WellfoundMongoHandler

    uri = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")
    try:
        MongoClient(uri, serverSelectionTimeoutMS=1500).admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {uri}")
    name = f"job_applier_test_{uuid.uuid4().hex[:8]}"
    db = WellfoundMongoHandler(uri=uri, db_name=name, jobs_col="jobs", applied_col="applied", emails_col="emails",
                               sent_col="sent")
    yield db
    db.client.drop_database(name)
    db.close()


def _ids(jobs):
    return sorted(j["job_id"] for j in jobs)


def test_a_job_whose_page_keeps_failing_comes_back_then_counts_as_failed(mongo):
    mongo.jobs.insert_one({"job_id": "1"})
    retry = {"job_id": "1", "status": "retry", "message": "Execution context was destroyed"}
    for tries in (1, 2):
        mongo.save_application(retry)
        doc = mongo.applied.find_one({"job_id": "1"})
        assert (doc["status"], doc["tries"]) == ("retry", tries)
        assert _ids(mongo.get_jobs_not_applied()) == ["1"]           # tried again next run
    last = dict(retry)
    mongo.save_application(last)
    doc = mongo.applied.find_one({"job_id": "1"})
    assert doc["status"] == "failed" and doc["message"].endswith("(gave up after 3 runs)")
    assert (last["status"], last["message"]) == (doc["status"], doc["message"])     # the run logs it as failed
    assert mongo.get_jobs_not_applied() == []
    assert _ids(mongo.get_jobs_not_applied(include_failed=True)) == ["1"]


def test_retry_failed_also_retries_forms_an_older_version_misread(mongo):
    mongo.jobs.insert_many([{"job_id": "2"}, {"job_id": "3"}])
    mongo.save_application({"job_id": "2", "status": "not_available", "message": "Submit button not found in modal"})
    mongo.save_application({"job_id": "3", "status": "not_available", "message": "Apply button not found on page"})
    assert mongo.get_jobs_not_applied() == []
    assert _ids(mongo.get_jobs_not_applied(include_failed=True)) == ["2"]
