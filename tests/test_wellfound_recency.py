"""
Wellfound: newest jobs first (WF_SORT=latest, the default). Each listing's liveStartAt is saved as posted_at and
the apply queue goes newest first before the per-run limit. Offline: fake pages and a fake database.
"""

import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from personal.wellfound import recency
from personal.wellfound.scraper import job_scraper as js

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
TWO_DAYS = NOW - timedelta(days=2)
STAMP = int(TWO_DAYS.timestamp())


def job(jid, title="DevOps Engineer", **kw):
    return {"job_id": jid, "title": title, "description": "", "min_exp": 0, "max_exp": 99, "remote": True,
            "location": "", "company": "Acme", **kw}


# ── liveStartAt → posted_at ───────────────────────────────────
@pytest.mark.parametrize("value, expected", [
    (STAMP, TWO_DAYS),
    (STAMP * 1000, TWO_DAYS),                                   # milliseconds
    (str(STAMP), TWO_DAYS),
    ("2026-12-09T12:00:00Z", TWO_DAYS),
    ("2026-12-09T12:00:00", TWO_DAYS),                          # no time zone → UTC
    ("1765454400.0", datetime(2025, 12, 11, 12, 0, tzinfo=UTC)),   # decimal text
    (None, None), ("", None), ("soon", None), (0, None), (True, None), (10**30, None), ("10" * 200, None),
    ("\u00b9\u2077\u2070\u2070", None),                                  # superscript digits: not a number
    (int((NOW + timedelta(days=30)).timestamp()), None),        # in the future
    (int(datetime(2005, 1, 1, tzinfo=UTC).timestamp()), None),  # before Wellfound existed
])
def test_live_start(value, expected):
    assert recency.live_start(value, now=NOW) == expected
    assert recency.live_start(value, now=NOW.replace(tzinfo=None)) == expected   # a naive now is UTC


def apollo_page(listings):
    data = {"props": {"pageProps": {"apolloState": {"data": {
        "StartupResult:9": {"name": "Acme", "slug": "acme",
                            "highlightedJobListings": [{"__ref": f"JobListingSearchResult:{x['id']}"} for x in listings]},
        **{f"JobListingSearchResult:{x['id']}": x for x in listings},
    }}}}}
    return SimpleNamespace(evaluate=lambda script: json.dumps(data))


def test_scraped_jobs_carry_their_posting_time():
    posted = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)
    page = apollo_page([{"id": "1", "title": "DevOps Engineer", "slug": "devops", "liveStartAt": int(posted.timestamp())},
                        {"id": "2", "title": "Site Reliability Engineer", "slug": "sre"}])
    out = {j["job_id"]: j for j in js._parse_apollo_state(page)}
    assert out["1"]["posted_at"] == posted and out["1"]["company"] == "Acme"
    assert out["2"]["posted_at"] is None


# ── order ─────────────────────────────────────────────────────
def test_newest_first_an_undated_job_counts_as_posted_when_saved():
    jobs = [
        {"job_id": "old", "posted_at": datetime(2026, 11, 1)},                  # naive, as MongoDB returns it
        {"job_id": "undated-early", "scraped_at": datetime(2026, 10, 1)},
        {"job_id": "new", "posted_at": datetime(2026, 12, 10, tzinfo=UTC), "scraped_at": datetime(2026, 9, 1)},
        {"job_id": "undated-late", "scraped_at": datetime(2026, 12, 1)},
        {"job_id": "undated-unknown"},
    ]
    assert [j["job_id"] for j in recency.newest_first(jobs)] == [
        "new", "undated-late", "old", "undated-early", "undated-unknown"]
    assert recency.ago(jobs[3], now=NOW) == ""                  # the save time orders it; the log shows only real dates


def test_apply_queue_takes_the_newest_before_the_limit():
    from personal.wellfound.main import apply_queue

    jobs = [{"job_id": str(d), "posted_at": datetime(2026, 12, d, tzinfo=UTC)} for d in (3, 9, 1, 7)]
    assert [j["job_id"] for j in apply_queue(jobs, 2)] == ["9", "7"]
    assert [j["job_id"] for j in apply_queue(jobs, 2, sort="relevance")] == ["3", "9"]
    assert apply_queue(jobs, 0) == [] and apply_queue(jobs, -1) == []


def test_ago():
    assert recency.ago({"posted_at": NOW - timedelta(hours=5)}, now=NOW) == "posted 5 hours ago"
    assert recency.ago({"posted_at": (NOW - timedelta(days=3)).replace(tzinfo=None)}, now=NOW) == "posted 3 days ago"
    assert recency.ago({"scraped_at": NOW}, now=NOW) == ""
    assert recency.ago({"posted_at": NOW - timedelta(days=1)}, now=NOW.replace(tzinfo=None)) == "posted 1 day ago"


# ── the scraper reports the dates it found ────────────────────
BASE = "https://wellfound.com/role/l/remote/devops-engineer"


@pytest.fixture
def quiet_site(monkeypatch):
    site = SimpleNamespace(pages={}, url=None, warnings=[], infos=[])

    class Page:
        def goto(self, url, **kw):
            site.url = url

    monkeypatch.setattr(js, "_wait_for_react", lambda page, seconds=0: None)
    monkeypatch.setattr(js.time, "sleep", lambda s: None)
    monkeypatch.setattr(js, "_parse_apollo_state", lambda page: [dict(j) for j in site.pages.get(site.url, [])])
    monkeypatch.setattr(js.log, "warning", site.warnings.append)
    monkeypatch.setattr(js.log, "info", site.infos.append)
    site.page = Page()
    return site


def test_scrape_says_how_many_jobs_have_a_date(quiet_site):
    quiet_site.pages[BASE] = [job("1", posted_at=NOW), job("2", "Site Reliability Engineer", posted_at=None)]
    js.scrape_wellfound_jobs(quiet_site.page, ["devops-engineer"], location_slug="remote")
    assert any("1/2 listings have a posting date" in m for m in quiet_site.infos) and quiet_site.warnings == []

    # the dated listing isn't one of your roles: the dates were still there, so no warning
    js.scrape_wellfound_jobs(quiet_site.page, ["devops-engineer"], location_slug="remote",
                             keep=lambda j: (j["job_id"] == "2", "title is not one of your roles"))
    assert quiet_site.warnings == []

    quiet_site.pages[BASE] = [job("3", posted_at=None)]
    js.scrape_wellfound_jobs(quiet_site.page, ["devops-engineer"], location_slug="remote")
    assert len(quiet_site.warnings) == 1 and "no posting dates" in quiet_site.warnings[0]


# ── a run applies newest first ────────────────────────────────
@pytest.mark.parametrize("sort, expected", [("latest", ["c", "d", "b"]), ("relevance", ["a", "b", "c"])])
def test_apply_only_run_applies_newest_first(monkeypatch, sort, expected):
    import personal.wellfound.main as wm
    from personal.wellfound.config import WellfoundConfig as C

    backlog = [job("a", posted_at=datetime(2026, 11, 1)),
               job("b", "Platform Engineer", scraped_at=datetime(2026, 12, 1)),      # saved before dates were read
               job("c", "Site Reliability Engineer", posted_at=datetime(2026, 12, 9)),
               job("d", "Cloud Engineer", posted_at=datetime(2026, 12, 5))]
    order = []

    def fake_apply(page, j, *a, **kw):
        order.append(j["job_id"])
        return {"job_id": j["job_id"], "status": "dry_run", "message": "ok"}

    class FakeDB:
        applied = SimpleNamespace(find=lambda *a, **k: [])
        jobs = SimpleNamespace(find=lambda *a, **k: [])

        def __init__(self, **kw):
            pass

        def clean_false_already_applied(self):
            pass

        def get_jobs_not_applied(self, *a, **k):
            return [dict(j) for j in backlog]

        def handled_since(self, *a):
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
    settings = {"PROFILE_NAME": "test", "ROLE_SLUGS": ["devops-engineer"], "SORT": sort, "EMAIL": "a@example.com",
                "PASSWORD": "x", "AUTO_APPLY": True, "DELAY_BETWEEN_ACTIONS": 0, "LOCATION_SLUG": "worldwide",
                "TITLE_KEYWORDS": ["devops", "site reliability", "platform engineer", "cloud engineer"],
                "EXCLUDE_TITLE_KEYWORDS": [], "MAX_TARGET_EXPERIENCE": 3.0, "ROLE_PHRASES": ["devops engineer"],
                "TARGET_ROLE_KEYWORDS": ["devops"], "ANY_TECH_JOB": False, "TECH_EXCEPT": [],
                "COFOUNDER_JOBS": False, "EQUITY_ONLY_JOBS": False, "VOLUNTEER_JOBS": False, "INTERNSHIPS": False,
                "CONTRACT_JOBS": True}
    for k, v in settings.items():
        monkeypatch.setattr(C, k, v)
    monkeypatch.setattr(C, "load", classmethod(lambda cls, profile=None: None))     # keep the settings set above

    wm.run_pipeline(wm.parse_args(["--apply-only", "--dry-run", "--limit", "3", "--profile", "test"]))
    assert order == expected


# ── settings and the database ─────────────────────────────────
def test_config_reads_wf_sort(candidate, monkeypatch):
    from engine.core.config import Config as BaseConfig
    from personal.wellfound.config import WellfoundConfig as C

    for key, value in list(vars(C).items()):                  # refresh() rewrites these: put them back afterwards
        if key.isupper():
            monkeypatch.setattr(C, key, value)
    monkeypatch.setattr(BaseConfig, "_ENV", {})
    C.refresh()
    assert C.SORT == "latest"
    monkeypatch.setattr(BaseConfig, "_ENV", {"WF_SORT": "relevance"})
    C.refresh()
    assert C.SORT == "relevance"


def test_a_saved_job_gets_its_posting_date_when_seen_again():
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
    try:
        assert db.save_job(job("1"), profile="test") is True                     # saved before dates were read
        assert db.jobs.find_one({"job_id": "1"}).get("posted_at") is None
        assert db.save_job(job("1", posted_at=TWO_DAYS), profile="other") is False
        doc = db.jobs.find_one({"job_id": "1"})
        assert doc["posted_at"] == TWO_DAYS.replace(tzinfo=None) and doc["scraped_for"] == ["test", "other"]
        assert db.save_job(job("1", posted_at=None)) is False                    # no date this time: kept
        assert db.jobs.find_one({"job_id": "1"})["posted_at"] == TWO_DAYS.replace(tzinfo=None)

        db.jobs.insert_one({"job_id": "2", "scraped_for": "test"})            # not a list: $addToSet fails
        assert db.save_job(job("2", posted_at=TWO_DAYS), profile="other") is False   # logged, the run goes on
    finally:
        db.client.drop_database(name)
        db.close()
