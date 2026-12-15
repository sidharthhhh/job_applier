"""
X Radar, Phase 5: contacts, links and author profiles. All posts, people, domains and numbers are made up; the web is
a fake client, X is a local copy of a profile page in headless Chromium. Checks that nothing is guessed, dead links are
flagged, and a person is saved once however often they are found.
"""

import os
import uuid
from types import SimpleNamespace

import pytest
import requests
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from engine.core.config import Config
from engine.radar import extract as ex
from personal.x.config import XConfig

# ── emails ──────────────────────────────────────────────────────


def fake_verify(email):
    domain = email.split("@", 1)[1]
    if domain == "nimbuscloud.io":
        return False, "Domain 'nimbuscloud.io' has no active Mail (MX) server (will bounce)"
    if domain == "dnsdown.dev":
        raise OSError("DNS timeout")
    if email.startswith("postmaster@"):
        return False, "System/Trap username: postmaster"
    return True, "Email syntax & DNS MX records verified"


def fake_blocked(email):
    return "blockedco.dev" if email.endswith("@blockedco.dev") else None


def test_only_written_emails_are_found_with_their_status():
    text = ("Send your CV to jobs@acmerobotics.dev or hr [at] nimbuscloud [dot] io. Questions: Priya at Acme, "
            "postmaster@acmerobotics.dev, hello@blockedco.dev, team@dnsdown.dev")
    recs = {r["email"]: r for r in ex.email_records(text, "post", fake_verify, fake_blocked, "acmerobotics.dev")}
    assert list(recs) == ["jobs@acmerobotics.dev", "postmaster@acmerobotics.dev", "hello@blockedco.dev",
                          "team@dnsdown.dev", "hr@nimbuscloud.io"]                   # "Priya at Acme" is no address
    assert recs["jobs@acmerobotics.dev"]["status"] == "public_verified"
    assert recs["jobs@acmerobotics.dev"]["kind"] == "role"
    assert recs["hr@nimbuscloud.io"]["status"] == "no_mail_server"
    assert recs["postmaster@acmerobotics.dev"]["status"] == "invalid"
    assert recs["hello@blockedco.dev"]["status"] == "do_not_contact"
    assert recs["team@dnsdown.dev"]["status"] == "public_unverified" and "DNS timeout" in recs["team@dnsdown.dev"]["note"]
    assert all(r["source"] == "post" for r in recs.values())


def test_the_ai_s_contacts_are_never_used():
    """The analysis may name an address; only what the post itself says is saved."""
    post = {"post_id": "1", "text": "We're hiring an SRE at Acme. DM me!", "links": [],
            "analysis": {"hiring_class": "confirmed_opening", "author": {"company_domain": "acmerobotics.dev"},
                         "job": {"contact_emails": ["careers@acmerobotics.dev"], "contact_phones": ["+919876543210"]}}}
    rec = ex.extract_post(post, verify=fake_verify, blocked=fake_blocked)
    assert rec["emails"] == [] and rec["phones"] == []


# ── phones ──────────────────────────────────────────────────────


@pytest.mark.parametrize(("text", "number", "status"), [
    ("WhatsApp me at 98765 43210 for details", "+919876543210", "valid"),
    ("call +91-98765-43210", "+919876543210", "valid"),
    ("Contact: 0 98765 43210", "+919876543210", "valid"),
    ("Office ph: 022 2345 6789", "+912223456789", "valid"),
    ("+1 (415) 555-0134 any time", "+14155550134", "valid"),
    ("raised 1.5 crore, 9876543210 is my number", "+919876543210", "valid"),
    ("mobile: 12345 678", "12345678", "invalid"),
    ("call +91 12345 67890", "+911234567890", "invalid"),
])
def test_phone_numbers_as_written(text, number, status):
    found = ex.find_phones(text, "post")
    assert [(p["number"], p["status"]) for p in found] == [(number, status)]


@pytest.mark.parametrize("text", [
    "we raised $12000000 last week", "from 2019-2024 at Acme", "see https://acmerobotics.dev/jobs/9876543210 now",
    "order 1234567890123 shipped", "call me on 12345", "version 10.2.3.4567 is out", "post 1867000000000000000",
    "email 9876543210@acmerobotics.dev", "acmerobotics.dev/r/98765-43210", "₹9876543210 budget", "1,234,567,890 users",
])
def test_numbers_that_are_not_phones_are_skipped(text):
    assert ex.find_phones(text, "post") == []


def test_numbers_without_country_code_follow_the_region():
    assert ex.find_phones("call 98765 43210", "bio", region="US")[0]["status"] == "invalid"   # worded: kept, invalid
    assert ex.find_phones("ping 98765 43210", "bio", region="US") == []                       # no phone word, no +


# ── links ───────────────────────────────────────────────────────


class FakeWeb:
    """A polite client stand-in: t.co redirects, readable pages, HTTP statuses. Records every call."""

    def __init__(self, redirects=None, pages=None, statuses=None):
        self.redirects, self.pages, self.statuses = redirects or {}, pages or {}, statuses or {}
        self.calls = []

    def allowed(self, url):
        return True

    def redirect_target(self, url):
        self.calls.append(("redirect", url))
        return self.redirects.get(url)

    def get_page(self, url):
        self.calls.append(("page", url))
        return (url, self.pages[url]) if url in self.pages else None

    def status_of(self, url):
        self.calls.append(("status", url))
        return self.statuses.get(url, 200)


def hiring_post(pid, links, text="We're hiring a platform engineer, apply below", hiring_class="confirmed_opening"):
    return {"post_id": pid, "text": text, "author": {"handle": "acme_hiring"},
            "links": [{"url": u, "shown": s} for u, s in links],
            "analysis": {"status": "analysed", "hiring_class": hiring_class,
                         "author": {"person_role": "recruiter", "company_name": "Acme Robotics",
                                    "company_domain": "acmerobotics.dev"}}}


def test_links_are_followed_checked_and_dead_ones_flagged():
    web = FakeWeb(redirects={"https://t.co/aaa": "https://acmerobotics.dev/careers?utm_source=x"},
                  pages={"https://acmerobotics.dev/careers": "<html><h1>Careers at Acme</h1></html>"},
                  statuses={"https://nimbuscloud.io/careers": 404, "https://forms.gle/gone": 410,
                            "https://olddomain.dev/jobs": 0})
    post = hiring_post("1", [("https://t.co/aaa", "acmerobotics.dev/careers"),
                             ("https://nimbuscloud.io/careers", "nimbuscloud.io/careers"),
                             ("https://forms.gle/gone", "forms.gle/gone"),
                             ("https://olddomain.dev/jobs", "olddomain.dev/jobs"),
                             ("https://www.linkedin.com/jobs/view/123", "linkedin.com/jobs/view/123"),
                             ("https://github.com/acme", "github.com/acme"),
                             ("https://t.co/aaa", "acmerobotics.dev/careers")])     # the same link twice: once
    links = ex.LinkChecker(web, [], 99.0, budget=10)
    rec = ex.extract_post(post, verify=fake_verify, blocked=fake_blocked, links=links)
    by = {r["url"]: r for r in rec["links"]}
    assert len(rec["links"]) == 6
    tco = by["https://t.co/aaa"]
    assert tco["resolved_url"] == "https://acmerobotics.dev/careers" and tco["state"] == "page" and not tco["dead"]
    assert tco["shown"] == "acmerobotics.dev/careers"
    assert by["https://nimbuscloud.io/careers"]["state"] == "dead" and "404" in by["https://nimbuscloud.io/careers"]["note"]
    assert by["https://forms.gle/gone"]["dead"] and "410" in by["https://forms.gle/gone"]["note"]
    assert by["https://olddomain.dev/jobs"]["dead"] and "does not answer" in by["https://olddomain.dev/jobs"]["note"]
    assert by["https://www.linkedin.com/jobs/view/123"]["state"] == "listed"
    assert by["https://github.com/acme"]["state"] == "not_apply"
    assert rec["dead_links"] == 3 and rec["links_checked"]
    assert rec["careers_page"] == "https://acmerobotics.dev/careers"
    assert rec["apply_urls"] == ["https://acmerobotics.dev/careers", "https://www.linkedin.com/jobs/view/123"]
    # LinkedIn is never opened (its robots.txt forbids it), social links are not checked at all
    assert not any("linkedin" in url or "github" in url for _, url in web.calls)


def test_a_closed_job_counts_as_dead_and_checks_stay_inside_the_budget():
    calls = []

    def check(rec, client, boards, keywords, max_exp):
        calls.append(rec["url"])
        return {"state": "closed", "note": "this job is no longer on the company's job board"}

    links = ex.LinkChecker(FakeWeb(), [], 99.0, budget=1, check=check, boards=object())
    one = ex.extract_post(hiring_post("1", [("https://boards.greenhouse.io/acme/jobs/1", "")]), links=links)
    two = ex.extract_post(hiring_post("2", [("https://boards.greenhouse.io/acme/jobs/1", ""),
                                            ("https://jobs.lever.co/nimbus/2", "")]), links=links)
    assert one["links"][0]["dead"] and one["apply_urls"] == []
    assert two["links"][0]["dead"]                                   # same link: from the run's cache, not again
    assert two["links"][1]["state"] == "unchecked" and "limit" in two["links"][1]["note"]
    assert calls == ["https://boards.greenhouse.io/acme/jobs/1"]


def test_links_of_posts_not_about_an_opening_are_not_checked():
    web = FakeWeb()
    rec = ex.extract_post(hiring_post("1", [("https://acmerobotics.dev/blog", "")], hiring_class="discussion"),
                          links=ex.LinkChecker(web, [], 99.0, budget=10))
    assert web.calls == [] and rec["links"][0]["state"] == "unchecked" and not rec["links_checked"]


def test_a_check_that_blows_up_never_stops_the_run():
    def check(*a, **k):
        raise RuntimeError("boom")
    rec = ex.extract_post(hiring_post("1", [("https://acmerobotics.dev/careers", "")]),
                          links=ex.LinkChecker(FakeWeb(), [], 99.0, budget=5, check=check, boards=object()))
    assert rec["links"][0]["state"] == "unchecked" and "boom" in rec["links"][0]["note"]


def test_status_of_follows_the_site_politely(monkeypatch):
    from engine.research.polite_client import PoliteClient

    class Resp:
        def __init__(self, code):
            self.status_code = code

        def close(self):
            pass

    class Session:
        def __init__(self, answers):
            self.answers, self.methods = list(answers), []

        def request(self, method, url, **kw):
            self.methods.append(method)
            a = self.answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return Resp(a)

    client = PoliteClient("test-agent", delay=0)
    monkeypatch.setattr(client, "allowed", lambda url: True)
    for answers, expected, methods in (([404], 404, ["HEAD"]), ([405, 200], 200, ["HEAD", "GET"]),
                                       ([requests.exceptions.ConnectionError("no such host")], 0, ["HEAD"])):
        client._local.session = Session(answers)
        assert client.status_of(f"https://site{expected}.dev/x") == expected
        assert client._local.session.methods == methods
    monkeypatch.setattr(client, "allowed", lambda url: False)
    assert client.status_of("https://private.dev/x") is None                    # robots.txt says no: not opened


def test_website_links_are_followed_but_never_guessed():
    web = FakeWeb(redirects={"https://t.co/site": "https://acmerobotics.dev"})
    assert ex.resolve_website(web, "https://t.co/site") == "https://acmerobotics.dev"
    assert ex.resolve_website(web, "https://t.co/unknown") == ""
    assert ex.resolve_website(web, "https://nimbuscloud.io/") == "https://nimbuscloud.io"


# ── MongoDB: a person saved once, profiles, extraction end to end ──────


@pytest.fixture
def mongo(monkeypatch):
    uri = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")
    probe = MongoClient(uri, serverSelectionTimeoutMS=1500)
    try:
        probe.admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {uri}")
    finally:
        probe.close()
    name = f"job_applier_test_{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(Config, "MONGO_URI", uri)
    monkeypatch.setattr(Config, "MONGO_DB", name)
    monkeypatch.setattr(Config, "PROFILE_NAME", "me")
    yield name
    MongoClient(uri).drop_database(name)


def saved_post(pid, handle, text="We're hiring", when=None, **extra):
    from datetime import datetime
    return {"post_id": pid, "post_url": f"https://x.com/{handle}/status/{pid}", "text": text,
            "author": {"handle": handle, "name": handle.title(), "profile_url": f"https://x.com/{handle}"},
            "created_at": when or datetime(2026, 12, 14, 10), "links": [], "prefilter": {"keep": True}, **extra}


def test_a_person_is_saved_once_however_they_are_found(mongo):
    from personal.x.database.mongo_handler import XStore
    store = XStore()
    try:
        store.save_posts([saved_post("1", "Acme_Hiring"), saved_post("2", "acme_hiring")], "hiring sre")
        store.save_posts([saved_post("2", "acme_hiring"), saved_post("3", "ACME_HIRING")], "hiring devops")
        assert store.known_handles() == set()               # authors alone: a People search still reads their card
        store.save_people([{"handle": "acme_Hiring", "name": "Acme Robotics", "bio": "Hiring at Acme"}], "devops")
        assert store.people.count_documents({}) == 1
        acme = store.people.find_one({"handle_lc": "acme_hiring"})
        assert acme["handle"] == "Acme_Hiring" and sorted(acme["post_ids"]) == ["1", "2", "3"]
        assert set(acme["found_by"]) == {"post author", "search: devops"}
        assert acme["name"] == "Acme Robotics" and acme["bio"] == "Hiring at Acme"
        assert store.known_handles() == {"acme_hiring"}
        store.save_profiles([{"handle": "ACME_hiring", "name": "Acme Robotics", "bio": "Hiring SREs",
                              "website": {"url": "https://t.co/site", "shown": "acmerobotics.dev"}, "followers": 1200}])
        assert store.people.count_documents({}) == 1
    finally:
        store.close()


def test_profiles_worth_opening_come_first_and_are_opened_once_a_month(mongo):
    from datetime import datetime, timedelta

    from personal.x.database.mongo_handler import XStore
    store = XStore()
    try:
        t = datetime(2026, 12, 14, 10)
        store.save_posts([saved_post("1", "old_opening", when=t - timedelta(days=1)),
                          saved_post("2", "new_opening", when=t), saved_post("3", "signal", when=t),
                          saved_post("4", "seeker", when=t), saved_post("5", "collab", when=t)], "q")
        classes = {"1": "confirmed_opening", "2": "confirmed_opening", "3": "hiring_signal", "4": "job_seeker",
                   "5": "collaboration_request"}
        store.save_analyses({pid: {"status": "analysed", "hiring_class": c} for pid, c in classes.items()})
        order = store.profiles_to_read(10, 30, ex.PRIORITY_CLASSES)
        assert order == ["new_opening", "old_opening", "signal", "collab"]            # job seekers are not opened
        assert store.profiles_to_read(2, 30, ex.PRIORITY_CLASSES) == ["new_opening", "old_opening"]
        assert store.save_profiles([{"handle": "new_opening", "name": "New", "bio": "", "followers": 5},
                                    {"handle": "signal", "missing": "This account doesn't exist"}]) == 1
        assert store.profiles_to_read(10, 30, ex.PRIORITY_CLASSES) == ["old_opening", "collab"]
        assert store.people.find_one({"handle_lc": "signal"})["profile_missing"] == "This account doesn't exist"
        assert store.profiles_to_read(10, 0, ex.PRIORITY_CLASSES)[0] == "new_opening"  # cache off: again
    finally:
        store.close()


def test_extract_saved_end_to_end(mongo, monkeypatch):
    import personal.x.main as xm
    from personal.x.database.mongo_handler import XStore

    monkeypatch.setattr(XConfig, "load", classmethod(lambda cls: cls))
    monkeypatch.setattr(XConfig, "MAX_LINK_CHECKS", 10)
    monkeypatch.setattr(XConfig, "MAX_EXTRACT", 50)
    monkeypatch.setattr(XConfig, "PHONE_REGION", "IN")
    store = XStore()
    store.save_posts([
        {**saved_post("1", "acme_hiring", text="Hiring an SRE! Mail jobs@acmerobotics.dev or WhatsApp 98765 43210"),
         "links": [{"url": "https://nimbuscloud.io/careers", "shown": "nimbuscloud.io/careers"}]},
        saved_post("2", "someone", text="Hot take: interviews are broken. Reach me at hello@blockedco.dev"),
        {**saved_post("3", "dropped", text="spam jobs@acmerobotics.dev"), "prefilter": {"keep": False}},
    ], "q")
    store.save_analyses({"1": {"status": "analysed", "hiring_class": "confirmed_opening",
                               "author": {"person_role": "recruiter", "company_name": "Acme Robotics",
                                          "company_domain": "acmerobotics.dev"}},
                         "2": {"status": "analysed", "hiring_class": "discussion", "author": {}},
                         "3": {"status": "analysed", "hiring_class": "confirmed_opening", "author": {}}})
    store.save_profiles([{"handle": "acme_hiring", "name": "Acme", "bio": "Talent at Acme · ph +91 98765 43210",
                          "website": {"url": "https://t.co/site", "shown": "acmerobotics.dev"}}])
    store.close()

    web = FakeWeb(redirects={"https://t.co/site": "https://acmerobotics.dev"},
                  statuses={"https://nimbuscloud.io/careers": 404})
    counts = xm.extract_saved(verify=fake_verify, blocked=fake_blocked, client=web)
    assert counts["posts"] == 2 and counts["dead_links"] == 1 and counts["people"] == 1

    store = XStore()
    try:
        one = store.posts.find_one({"post_id": "1"})["extracted"]
        assert [(e["email"], e["status"]) for e in one["emails"]] == [("jobs@acmerobotics.dev", "public_verified")]
        assert [(p["number"], p["status"]) for p in one["phones"]] == [("+919876543210", "valid")]
        assert one["links"][0]["dead"] and one["apply_urls"] == []
        two = store.posts.find_one({"post_id": "2"})["extracted"]
        assert two["emails"][0]["status"] == "do_not_contact" and not two["links_checked"]
        assert "extracted" not in store.posts.find_one({"post_id": "3"})           # dropped by the prefilter
        acme = store.people.find_one({"handle_lc": "acme_hiring"})
        assert (acme["role"], acme["company"], acme["company_domain"]) == ("recruiter", "Acme Robotics",
                                                                           "acmerobotics.dev")
        assert [p["number"] for p in acme["phones"]] == ["+919876543210"] and acme["phones"][0]["source"] == "bio"
        assert acme["website"]["resolved"] == "https://acmerobotics.dev"
        assert store.extraction_counts()["dead_links"] == 1
    finally:
        store.close()

    # nothing new: no post or bio is looked at again, no site is opened again
    web.calls.clear()
    assert xm.extract_saved(verify=fake_verify, blocked=fake_blocked, client=web) == \
        {"posts": 0, "emails": 0, "phones": 0, "apply_links": 0, "dead_links": 0, "people": 0}
    assert web.calls == []

    # a new analysis looks at the post again
    store = XStore()
    store.save_analyses({"2": {"status": "analysed", "hiring_class": "hiring_signal", "author": {}}})
    store.close()
    assert xm.extract_saved(verify=fake_verify, blocked=fake_blocked, client=web)["posts"] == 1


# ── reading author profiles (caps; the run hook) ──────────────────


class ProfileStore:
    def __init__(self, used=0, handles=("a", "b", "c")):
        self.used, self.handles, self.saved, self.asked = used, list(handles), [], None

    def usage_today(self):
        return {"profiles": self.used}

    def profiles_to_read(self, limit, cache_days, classes):
        self.asked = (limit, cache_days, classes)
        return self.handles[:limit]

    def save_profiles(self, records):
        self.saved += records
        return len(records)

    def add_usage(self, profiles=0, **k):
        self.used += profiles


@pytest.fixture
def x_caps(monkeypatch):
    monkeypatch.setattr(XConfig, "load", classmethod(lambda cls: cls))
    for k, v in {"MAX_PROFILES_PER_DAY": 40, "PROFILES_PER_RUN": 15, "PROFILE_CACHE_DAYS": 30.0, "DELAY_MIN": 0,
                 "DELAY_MAX": 0}.items():
        monkeypatch.setattr(XConfig, k, v)
    return XConfig


def test_author_profiles_stay_inside_the_daily_cap(x_caps):
    import personal.x.main as xm
    reader = lambda page, handle, delay=None: {"handle": handle, "name": handle, "bio": ""}  # noqa: E731
    store = ProfileStore(used=38)
    assert xm.read_authors(None, store, reader=reader) == 2 and store.asked[0] == 2 and store.used == 40
    assert xm.read_authors(None, store, reader=reader) == 0 and len(store.saved) == 2
    x_caps.PROFILES_PER_RUN = 1
    assert xm.read_authors(None, ProfileStore(), reader=reader) == 1


def test_a_check_page_stops_the_profile_reading(x_caps):
    import personal.x.main as xm
    from personal.x.scraper.session_manager import XBlockedError

    def reader(page, handle, delay=None):
        if handle == "b":
            raise XBlockedError("X shows a captcha (bot check)")
        return {"handle": handle, "name": handle}

    store = ProfileStore()
    assert xm.read_authors(None, store, reader=reader) == 1 and [r["handle"] for r in store.saved] == ["a"]


def test_the_run_reads_profiles_only_after_a_clean_search(monkeypatch):
    import personal.x.database.mongo_handler as mh
    import personal.x.main as xm

    class Store:
        def __init__(self): pass
        def last_runs(self): return {}
        def known_text_hashes(self): return set()
        def close(self): pass

    calls = []

    def fake_run(searches, rescrape=None, max_per_tab=None, prepare=None, after=None):
        summary = xm.RunSummary(searched=1, blocked=blocked)
        after("page", "store", summary)
        return summary

    monkeypatch.setattr(mh, "XStore", Store)
    monkeypatch.setattr(xm, "run", fake_run)
    monkeypatch.setattr(xm, "analyse_saved", lambda **k: calls.append("analyse"))
    monkeypatch.setattr(xm, "read_authors", lambda page, store: calls.append(f"profiles:{page}"))
    monkeypatch.setattr(xm, "extract_saved", lambda **k: calls.append("extract"))
    monkeypatch.setattr(xm, "enrich_saved", lambda **k: calls.append("enrich"))
    monkeypatch.setattr(xm, "score_saved", lambda **k: calls.append("score"))
    monkeypatch.setattr(xm, "handoff_saved", lambda **k: calls.append("handoff"))
    monkeypatch.setattr(xm, "drop_old_text", lambda: 0)
    args = {"jobs": False, "people": False, "rescrape": None, "preview_search": False, "status": False}
    blocked = False
    xm.run_x_radar(SimpleNamespace(**args, scrape_only=False))
    assert calls == ["analyse", "profiles:page", "extract", "enrich", "score", "handoff"]
    calls.clear()
    blocked = True                                          # X showed a check page during the searches
    xm.run_x_radar(SimpleNamespace(**args, scrape_only=False))
    assert calls == ["analyse", "extract", "enrich", "score", "handoff"]
    calls.clear()
    blocked = False
    xm.run_x_radar(SimpleNamespace(**args, scrape_only=True))
    assert calls == []


# ── the profile page (headless Chromium, made-up local page) ──────────
NAV = '<nav><a data-testid="AppTabBar_Home_Link" href="/home">Home</a></nav>'


def profile_page(handle="acme_hiring", bio="Hiring SREs · jobs@acmerobotics.dev", site=True, followers="12.5K"):
    site_html = ('<div data-testid="UserProfileHeader_Items"><a data-testid="UserUrl" href="https://t.co/site">'
                 '<span>acmerobotics.dev</span></a><span data-testid="UserLocation">Bengaluru</span></div>'
                 if site else "")
    return (f'<html><body>{NAV}<main><div data-testid="primaryColumn"><div data-testid="UserName">'
            f'<span>Acme Robotics</span><span>@{handle}</span></div>'
            f'<div data-testid="UserDescription"><span>{bio}</span></div>{site_html}'
            f'<a href="/{handle}/following"><span>310</span> Following</a>'
            f'<a href="/{handle}/verified_followers"><span>{followers}</span> Followers</a></div></main></body></html>')


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    pw = sync_api.sync_playwright().start()
    try:
        b = pw.chromium.launch(headless=True)
    except sync_api.Error as e:
        pw.stop()
        pytest.skip(f"Chromium is not installed: {str(e).splitlines()[0]}")
    yield b
    b.close()
    pw.stop()


@pytest.fixture
def x_page(browser):
    context = browser.new_context()
    pages: dict[str, str] = {}

    def serve(route):
        path = route.request.url.split("x.com/", 1)[1].split("?")[0].strip("/").lower()
        route.fulfill(status=200, content_type="text/html; charset=utf-8",
                      body=pages.get(path, f"<html><body>{NAV}<div data-testid='primaryColumn'></div></body></html>"))

    context.route("https://x.com/**", serve)
    context.route("https://client-api.arkoselabs.com/**", lambda route: route.fulfill(status=200, body=""))
    yield context.new_page(), pages
    context.close()


def test_reading_a_profile_page(x_page):
    from personal.x.scraper.profile_reader import read_profile
    page, pages = x_page
    pages["acme_hiring"] = profile_page(bio="Hiring SREs — café ☕ · jobs@acmerobotics.dev")
    rec = read_profile(page, "acme_hiring", wait_s=3, delay=(0, 0))
    assert rec == {"handle": "acme_hiring", "name": "Acme Robotics", "bio": "Hiring SREs — café ☕ · jobs@acmerobotics.dev",
                   "website": {"url": "https://t.co/site", "shown": "acmerobotics.dev"}, "followers": 12500}
    assert "Bengaluru" not in str(rec)                                           # location is not read

    pages["quiet_dev"] = profile_page("quiet_dev", bio="", site=False, followers="1,234")
    rec = read_profile(page, "quiet_dev", wait_s=3, delay=(0, 0))
    assert rec["website"] == {} and rec["bio"] == "" and rec["followers"] == 1234


def test_a_missing_account_and_a_check_page(x_page):
    from personal.x.scraper.profile_reader import read_profile
    from personal.x.scraper.session_manager import XBlockedError
    page, pages = x_page
    pages["gone_acct"] = (f"<html><body>{NAV}<div data-testid='primaryColumn'><span>This account doesn’t exist"
                          "</span><span>Try searching for another.</span></div></body></html>")
    assert read_profile(page, "gone_acct", wait_s=3, delay=(0, 0))["missing"].lower().startswith("this account")
    assert read_profile(page, "not a handle!", wait_s=3, delay=(0, 0))["missing"] == "not an X handle"
    pages["checked"] = (f"<html><body>{NAV}<iframe src='https://client-api.arkoselabs.com/fc/gc/?x=1'></iframe>"
                        "</body></html>")
    with pytest.raises(XBlockedError):
        read_profile(page, "checked", wait_s=3, delay=(0, 0))


def test_counts_and_profile_text():
    from personal.x.scraper.profile_reader import normalize_profile, parse_count
    assert [parse_count(t) for t in ("1,234 Followers", "12.5K Followers", "3M", "", "Followers")] == \
        [1234, 12500, 3_000_000, None, None]
    rec = normalize_profile({"name": "Jane Builds\n@jane", "bio": " Building infra ", "website_href": "",
                             "followers": "87 Followers"}, "jane")
    assert rec == {"handle": "jane", "name": "Jane Builds", "bio": "Building infra", "website": {}, "followers": 87}
