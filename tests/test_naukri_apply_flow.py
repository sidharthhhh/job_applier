"""
Naukri apply flow, end to end in headless Chromium against small local pages that copy Naukri's markup:
no network, no login. Each test pins what auto_apply_to_job reports for one branch (already applied, closed,
external site, 1-click, screening chatbot, daily limit), so the flow can be restructured safely.

Skipped when Playwright's Chromium is not installed (`python -m playwright install chromium`).
"""

import importlib
import pkgutil
import time
import types

import pytest

AI_ANSWER = "I built a Kubernetes autoscaler on AWS that cut infrastructure cost"
JOB = {"job_id": "1", "title": "DevOps Engineer", "company": "Acme"}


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


@pytest.fixture
def apply(browser, candidate, monkeypatch, tmp_path):
    """apply(body_html) -> (result, page). Waits are skipped and the AI chain answers with AI_ANSWER."""
    import personal.naukri.scraper as scraper
    from engine.ai import router

    no_wait = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("_")})
    no_wait.sleep = lambda s: None
    for info in pkgutil.iter_modules(scraper.__path__):
        mod = importlib.import_module(f"{scraper.__name__}.{info.name}")
        if getattr(mod, "time", None) is time:
            monkeypatch.setattr(mod, "time", no_wait)
    monkeypatch.setattr(router, "generate_text", lambda *a, **k: AI_ANSWER)
    from personal.naukri.scraper.auto_apply import auto_apply_to_job

    page = browser.new_page()

    def run(body: str, url: str | None = "page"):
        job = dict(JOB)
        if url:
            f = tmp_path / "job.html"
            f.write_text(f"<!doctype html><html><body>{body}</body></html>", encoding="utf-8")
            job["apply_url"] = f.as_uri()
        return auto_apply_to_job(page, job, candidate), page

    yield run
    page.close()


APPLY_OPENS_BOT = """<button id="apply-button" onclick="document.getElementById('bot').style.display='block'">Apply</button>"""


def test_no_apply_url(apply):
    result, _ = apply("", url=None)
    assert (result["status"], result["message"]) == ("failed", "No apply URL")


def test_already_applied(apply):
    result, _ = apply("<button>Applied</button>")
    assert result["status"] == "already_applied"


def test_closed_job(apply):
    result, _ = apply("<div>This job is no longer active</div><button id='apply-button'>Apply</button>")
    assert result["status"] == "closed"


def test_external_company_site(apply):
    result, _ = apply("<button>Apply on company site</button>")
    assert result["status"] == "external_ats" and result["is_external"] is True


def test_no_apply_button(apply):
    result, _ = apply("<p>Senior DevOps Engineer</p><p>Contact: hr@acme-jobs.dev</p>")
    assert (result["status"], result["message"]) == ("failed", "Apply button not found on page")
    assert result["emails"] == ["hr@acme-jobs.dev"]                    # recruiter email read from the page


def test_one_click_apply(apply):
    result, _ = apply("""<button id="apply-button"
        onclick="this.outerHTML='<span class=&quot;already-applied&quot;>Applied</span>'">Apply</button>""")
    assert (result["status"], result["message"]) == ("applied", "Applied successfully via 1-click apply")


def test_daily_limit_after_clicking_apply(apply):
    result, _ = apply("""<button id="apply-button" onclick="document.getElementById('m').style.display='block'">Apply</button>
        <div id="m" class="apply-message" style="display:none">Your daily quota has expired. Please try tomorrow.</div>""")
    assert result["status"] == "limit_reached" and "daily quota has expired" in result["message"]


def test_screening_chatbot_radio_then_open_question(apply):
    """Turn 1: a 'previously interviewed?' radio (answer No). Turn 2: an open question, answered by the AI chain."""
    result, page = apply(APPLY_OPENS_BOT + """
        <div id="bot" class="chatbot_Drawer" style="display:none">
          <div class="botMsg" id="q">Have you previously interviewed with us?</div>
          <div id="opts">
            <label class="ssrc__label" onclick="document.body.dataset.radio='Yes'">Yes</label>
            <label class="ssrc__label" onclick="document.body.dataset.radio='No'">No</label>
          </div>
          <div class="sendMsg" onclick="send()">Send</div>
        </div>
        <script>
          let step = 0;
          function send() {
            step++;
            if (step === 1) {
              document.getElementById('q').textContent = 'Describe your strongest project';
              document.getElementById('opts').innerHTML = '<div class="textArea" contenteditable="true"></div>';
            } else {
              document.body.dataset.typed = document.querySelector('.textArea').innerText;
              document.getElementById('bot').style.display = 'none';
              document.body.insertAdjacentHTML('beforeend', '<span class="already-applied">Applied</span>');
            }
          }
        </script>""")
    assert (result["status"], result["message"]) == ("applied", "Successfully applied via Naukri")
    assert page.evaluate("document.body.dataset.radio") == "No"
    assert page.evaluate("document.body.dataset.typed") == AI_ANSWER


def test_daily_limit_inside_the_chatbot(apply):
    result, _ = apply(APPLY_OPENS_BOT + """
        <div id="bot" class="chatbot_Drawer" style="display:none">
          <div class="botMsg">Are you willing to relocate?</div>
          <label class="ssrc__label">Yes</label>
          <div class="sendMsg" onclick="document.getElementById('bot').insertAdjacentHTML('beforeend',
               '<div class=&quot;botMsg&quot;>You have reached your daily application limit</div>')">Send</div>
        </div>""")
    assert result["status"] == "limit_reached"


def test_chatbot_that_never_finishes_is_incomplete(apply):
    result, _ = apply(APPLY_OPENS_BOT + """
        <div id="bot" class="chatbot_Drawer" style="display:none">
          <div class="botMsg">Are you willing to relocate?</div>
          <label class="ssrc__label">Yes</label>
          <div class="sendMsg">Send</div>
        </div>""")
    assert (result["status"], result["message"]) == (
        "failed", "Application incomplete — screening questions required manual response")
