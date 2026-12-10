"""Naukri newest-first: posted labels → posting time, date-sorted search, newest-first apply queue (offline)."""

import importlib
import time
import types
from datetime import UTC, datetime, timedelta

import pytest

from personal.naukri import recency
from personal.naukri.scraper.job_scraper import _build_search_url

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("label, hours", [
    ("Just Now", 0), ("Few Hours Ago", 3), ("5 hours ago", 5), ("Today", 12), ("1 Day Ago", 24),
    ("3 Days Ago", 72), ("30+ Days Ago", 721), ("2 weeks ago", 336), ("1 month ago", 720), ("Posted 2d ago", 48),
    ("an hour ago", 1), ("A Day Ago", 24), ("Recent", None), ("Posted on 12 Dec", None), ("", None), (None, None),
])
def test_posted_labels_become_hours_since_posting(label, hours):
    assert recency.posted_age_hours(label) == hours


@pytest.mark.parametrize("raw, sort", [(None, "latest"), ("", "latest"), ("NEWEST", "latest"), ("date", "latest"),
                                       ("relevance", "relevance"), ("Relevant", "relevance"), ("junk", "latest")])
def test_newest_first_is_the_default_sort(raw, sort):
    assert recency.sort_setting(raw) == sort


def test_search_url_sorts_by_date_unless_relevance_is_asked():
    latest = _build_search_url("devops engineer", "Bengaluru", 2, 3, 15)
    assert latest == ("https://www.naukri.com/devops-engineer-jobs-in-bengaluru?k=devops%20engineer&l=bengaluru"
                      "&experience=3&jobAge=15&sort=f&pageNo=2")
    assert "sort=" not in _build_search_url("devops engineer", "", 1, 3, 15, sort="relevance")   # Naukri's default


def test_posting_time_counts_back_from_when_the_card_was_read():
    saved = {"posted_date": "Just Now", "scraped_at": datetime(2026, 12, 5, 12, 0)}          # MongoDB: naive UTC
    assert recency.posted_at(saved, NOW) == datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    fresh = {"posted_date": "2 Days Ago"}                                                       # read just now
    assert recency.posted_at(fresh, NOW) == NOW - timedelta(days=2)
    stored = {"posted_at": datetime(2026, 12, 9, 8, 0), "posted_date": "30+ Days Ago"}
    assert recency.posted_at(stored, NOW) == datetime(2026, 12, 9, 8, 0, tzinfo=UTC)          # the saved time wins
    assert recency.posted_at({"posted_date": "Recent"}, NOW) is None


def test_newest_first_orders_by_posting_time_and_keeps_undated_jobs_last():
    jobs = [
        {"job_id": "old-backlog", "posted_date": "Just Now", "scraped_at": datetime(2026, 12, 1, 12, 0)},
        {"job_id": "undated-1", "posted_date": "Recent"},
        {"job_id": "two-days", "posted_date": "2 Days Ago", "scraped_at": NOW},
        {"job_id": "hour", "posted_at": NOW - timedelta(hours=1)},
        {"job_id": "undated-2"},
    ]
    assert [j["job_id"] for j in recency.newest_first(jobs, NOW)] == [
        "hour", "two-days", "old-backlog", "undated-1", "undated-2"]


def test_apply_queue_takes_the_newest_relevant_jobs_up_to_the_quota():
    from personal.naukri.main import apply_queue

    backlog = [{"job_id": str(i), "posted_at": NOW - timedelta(days=10 - i)} for i in range(10)]   # oldest first
    relevant = {"2", "5", "7", "9", "missing"}
    assert [j["job_id"] for j in apply_queue(backlog, relevant, 3)] == ["9", "7", "5"]
    assert [j["job_id"] for j in apply_queue(backlog, relevant, 3, "relevance")] == ["2", "5", "7"]   # saved order
    assert apply_queue(backlog, relevant, 0) == []


def test_log_label_counts_from_now():
    assert recency.ago({"posted_at": NOW - timedelta(minutes=20)}, NOW) == "posted under an hour ago"
    assert recency.ago({"posted_at": NOW - timedelta(hours=1, minutes=5)}, NOW) == "posted 1 hour ago"
    assert recency.ago({"posted_date": "Just Now", "scraped_at": NOW - timedelta(days=3)}, NOW) == "posted 3 days ago"
    assert recency.ago({}, NOW) == ""


def test_config_reads_naukri_sort(candidate, monkeypatch):
    from engine.core.config import Config as BaseConfig
    from personal.naukri.config import NaukriConfig

    for key, value in list(vars(NaukriConfig).items()):       # refresh() rewrites these: put them back afterwards
        if key.isupper():
            monkeypatch.setattr(NaukriConfig, key, value)
    monkeypatch.setattr(BaseConfig, "_ENV", {})
    NaukriConfig.refresh()
    assert NaukriConfig.SORT == "latest"
    monkeypatch.setattr(BaseConfig, "_ENV", {"NAUKRI_SORT": "relevance"})
    NaukriConfig.refresh()
    assert NaukriConfig.SORT == "relevance"


# ── The scraper, in headless Chromium against a local copy of a results page ──
RESULTS = """<!doctype html><html><body>
{sort_control}
<div class="srp-jobtuple-wrapper" data-job-id="111">
  <a class="title" href="https://www.naukri.com/job-listings-devops-engineer-acme-111">DevOps Engineer</a>
  <a class="comp-name">Acme</a><span class="exp-wrap">0-2 Yrs</span><span class="loc-wrap">Bengaluru</span>
  <span class="styles_job-post-day__d20jp">Just Now</span>
</div>
<div class="srp-jobtuple-wrapper" data-job-id="222">
  <a class="title" href="https://www.naukri.com/job-listings-cloud-engineer-beta-222">Cloud Engineer</a>
  <a class="comp-name">Beta</a><span class="exp-wrap">1-3 Yrs</span><span class="loc-wrap">Pune</span>
  <span class="styles_job-post-day__d20jp">3 Days Ago</span>
</div>
</body></html>"""


@pytest.fixture
def results_page(monkeypatch):
    """(page, requested_urls, warnings, serve(sort_label)): naukri.com is answered locally, never fetched."""
    sync_api = pytest.importorskip("playwright.sync_api")
    js = importlib.import_module("personal.naukri.scraper.job_scraper")
    no_wait = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("_")})
    no_wait.sleep = lambda s: None
    monkeypatch.setattr(js, "time", no_wait)
    warnings: list[str] = []
    monkeypatch.setattr(js.log, "warning", lambda msg, *a, **k: warnings.append(msg))
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except sync_api.Error as e:
            pytest.skip(f"Chromium is not installed: {str(e).splitlines()[0]}")
        page = browser.new_page()
        urls: list[str] = []
        label = {"text": "Date", "from_request": 1}         # the sort control appears from this request on

        def handle(route):
            urls.append(route.request.url)
            control = (f'<div class="sort"><span>Sort by : </span><span>{label["text"]}</span></div>'
                       if len(urls) >= label["from_request"] else "")
            route.fulfill(status=200, content_type="text/html", body=RESULTS.format(sort_control=control))

        page.route("https://www.naukri.com/**", handle)
        yield page, urls, warnings, label
        browser.close()


def test_scraper_searches_newest_first_and_records_posting_time(results_page):
    from personal.naukri.scraper.job_scraper import scrape_naukri_jobs

    page, urls, warnings, _ = results_page
    before = datetime.now(UTC)
    jobs = scrape_naukri_jobs(page, ["devops engineer"], [], max_target_exp=3, freshness_days=15,
                              pages_per_search=1)
    assert "sort=f" in urls[0] and "jobAge=15" in urls[0]
    assert [j["job_id"] for j in jobs] == ["111", "222"]
    assert jobs[0]["posted_at"] >= before                                  # "Just Now"
    assert timedelta(days=3) - timedelta(minutes=1) < before - jobs[1]["posted_at"] < timedelta(days=3, minutes=1)
    assert warnings == []                                                  # the page says "Sort by : Date"


def test_scraper_warns_once_when_naukri_ignores_the_date_sort(results_page):
    from personal.naukri.scraper.job_scraper import scrape_naukri_jobs

    page, urls, warnings, label = results_page
    label["text"] = "Relevance"
    scrape_naukri_jobs(page, ["devops engineer", "cloud engineer"], [], max_target_exp=3, pages_per_search=1)
    assert len(urls) == 2 and len(warnings) == 1 and "Sort by: Relevance" in warnings[0]

    warnings.clear()
    scrape_naukri_jobs(page, ["devops engineer"], [], max_target_exp=3, pages_per_search=1, sort="relevance")
    assert "sort=" not in urls[-1] and warnings == []


def test_sort_check_waits_for_the_control_and_accepts_date_synonyms(results_page):
    from personal.naukri.scraper.job_scraper import scrape_naukri_jobs

    page, urls, warnings, label = results_page
    label.update(text="Relevance", from_request=2)              # not rendered on the first results page
    scrape_naukri_jobs(page, ["devops engineer", "cloud engineer"], [], max_target_exp=3, pages_per_search=1)
    assert len(urls) == 2 and len(warnings) == 1                 # checked again on the next page, then warned

    warnings.clear()
    label.update(text="Freshness", from_request=1)
    scrape_naukri_jobs(page, ["devops engineer"], [], max_target_exp=3, pages_per_search=1)
    assert warnings == []
