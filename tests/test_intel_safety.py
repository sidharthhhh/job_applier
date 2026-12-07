"""Company Intel upgrades: job-board fetchers, safer recipients, provenance line, do-not-contact, resolver order (offline)."""

from types import SimpleNamespace

import pytest

from engine.research import enrichers
from engine.research import extractors as ex
from engine.research.outreach import drafts, pipeline, recipients


class JsonClient:
    """get_json answers from a {url-substring: data} map and records every call."""

    def __init__(self, answers=None, pages=None, text=None):
        self.answers, self.pages, self.text, self.calls = answers or {}, pages or {}, text or {}, []

    def get_json(self, url, params=None, headers=None):
        self.calls.append((url, params))
        return next((v for k, v in self.answers.items() if k in url), None)

    def get_page(self, url):
        html = self.pages.get(url)
        return (url, html) if html is not None else None

    def get_text(self, url):
        return self.text.get(url)


# ── Job boards ──────────────────────────────────────────────
def test_workable_feed_is_mapped():
    client = JsonClient({"apply.workable.com/api/v1/widget/accounts/acme": {"name": "Acme", "jobs": [
        {"title": "DevOps Engineer", "url": "https://apply.workable.com/j/ABC123", "city": "Berlin", "country": "Germany",
         "department": "Platform", "telecommuting": "True", "published_on": "2026-11-20",
         "description": "<p>You have 3+ years with Kubernetes.</p>", "experience": "Mid-Senior level"},
        {"title": "Office Manager", "shortlink": "https://apply.workable.com/j/XYZ", "telecommuting": False},
    ]}})
    jobs = enrichers.fetch_workable(client, "acme")
    assert client.calls[0][1] == {"details": "true"}
    assert jobs[0]["location"] == "Berlin, Germany" and jobs[0]["remote"] is True
    assert jobs[0]["min_experience"] == 3 and jobs[0]["department"] == "Platform"
    assert jobs[1]["url"] == "https://apply.workable.com/j/XYZ" and jobs[1]["remote"] is False


def test_lever_eu_boards_use_the_eu_api_host():
    client = JsonClient({"api.eu.lever.co/v0/postings/acme": [
        {"text": "SRE", "hostedUrl": "https://jobs.eu.lever.co/acme/1", "workplaceType": "remote",
         "categories": {"location": "Remote EU", "team": "Infra"}}]})
    jobs = enrichers.JOB_FETCHERS["lever_eu"](client, "acme")
    assert client.calls[0][0] == "https://api.eu.lever.co/v0/postings/acme"
    assert jobs[0]["title"] == "SRE" and jobs[0]["remote"] is True


def test_ashby_skips_unlisted_roles_and_hybrid_is_not_remote():
    client = JsonClient({"api.ashbyhq.com": {"jobs": [
        {"title": "Platform Engineer", "jobUrl": "u1", "isListed": True, "workplaceType": "Remote", "isRemote": True,
         "compensation": {"compensationTierSummary": "$120K – $150K"}},
        {"title": "Secret Role", "jobUrl": "u2", "isListed": False},
        {"title": "SRE", "jobUrl": "u3", "workplaceType": "Hybrid", "isRemote": True},
        {"title": "Old Feed Role", "jobUrl": "u4", "isRemote": True},
    ]}})
    jobs = {j["url"]: j for j in enrichers.fetch_ashby(client, "acme")}
    assert client.calls[0][1] == {"includeCompensation": "true"}
    assert set(jobs) == {"u1", "u3", "u4"}
    assert jobs["u1"]["remote"] is True and jobs["u1"]["salary"] == "$120K – $150K"
    assert jobs["u3"]["remote"] is False          # hybrid
    assert jobs["u4"]["remote"] is True           # no workplaceType: falls back to isRemote


def test_ats_detection_splits_eu_lever_and_ignores_workable_job_links():
    assert ex.detect_ats('<a href="https://jobs.eu.lever.co/acme/123">x</a>') == {"lever_eu": "acme"}
    assert ex.detect_ats('<a href="https://jobs.lever.co/acme/123">x</a>') == {"lever": "acme"}
    assert ex.detect_ats('<a href="https://apply.workable.com/j/ABC123">x</a>') == {}
    assert ex.detect_ats('<a href="https://apply.workable.com/acme/j/ABC123">x</a>') == {"workable": "acme"}


@pytest.mark.parametrize(("keywords", "title", "kept"), [
    (["devops"], "Support Specialist", False),
    (["support specialist"], "Support Specialist", True),            # your own field is never off-target
    (["customer success"], "Customer Success Associate", True),
    (["customer success"], "Customer Success Manager", False),       # "manager" is senior unless your titles say it
    (["customer success manager"], "Customer Success Manager", True),
    (["devops"], "DevOps Sales Engineer", False),
    (["lead devops"], "Lead DevOps Engineer", True),                 # "lead" is in your own titles
    (["devops"], "Lead DevOps Engineer", False),
    (["designer"], "Product Designer", True),
])
def test_relevance_never_holds_your_own_keywords_against_you(keywords, title, kept):
    got = enrichers.relevant_jobs([{"title": title, "min_experience": None}], keywords, 2)
    assert bool(got) is kept


def test_guessed_workable_token_is_checked_against_the_company_name():
    from engine.research.research import _probe_is_this_company

    same = JsonClient({"apply.workable.com/api/v1/widget/accounts/acme": {"name": "Acme Inc."}})
    other = JsonClient({"apply.workable.com/api/v1/widget/accounts/acme": {"name": "Acme Plumbing Supplies"}})
    assert _probe_is_this_company(same, "workable", "acme", "acme.com", "Acme") is True
    assert _probe_is_this_company(other, "workable", "acme", "acme.com", "Acme") is False


def test_workable_gets_a_slower_pace(monkeypatch):
    from engine.research import polite_client

    sleeps = []
    monkeypatch.setattr(polite_client.time, "sleep", sleeps.append)
    client = polite_client.PoliteClient("ua", delay=0.0)
    for host in ("apply.workable.com", "apply.workable.com", "example.com", "example.com"):
        client._throttle(host)
    assert len(sleeps) == 1 and 4.5 < sleeps[0] <= 5.0


def test_security_txt_hiring_links_but_never_its_contact():
    text = ("Contact: mailto:security@acme.com\nExpires: 2027-01-01T00:00:00Z\n"
            "Hiring: https://acme.com/careers\nHiring: https://jobs.lever.co/acme\n")
    assert ex.security_txt_hiring(text) == ["https://acme.com/careers", "https://jobs.lever.co/acme"]
    assert ex.security_txt_hiring("Contact: mailto:security@acme.com") == []


def test_research_uses_security_txt_when_the_homepage_has_no_careers_link():
    from engine.research.research import research_company

    cfg = SimpleNamespace(MAX_PAGES_PER_SITE=4, USE_FEEDS=False, USE_WIKIDATA=False, USE_GITHUB=False, USE_HN=False,
                          JOB_KEYWORDS=["devops"], MAX_JOB_EXPERIENCE=3, VERIFY_EMAIL_MX=False, GITHUB_TOKEN="")
    client = JsonClient(
        pages={"https://acme.dev": "<title>Acme</title><a href='/about'>About</a>",
               "https://acme.dev/about": "<p>About Acme</p>",
               "https://acme.dev/join-us": "<p>Open roles. Write to careers@acme.dev</p>"},
        text={"https://acme.dev/.well-known/security.txt": "Contact: mailto:security@acme.dev\n"
                                                            "Hiring: https://acme.dev/join-us\n"})
    profile = research_company({"name": "Acme", "domain": "acme.dev"}, client, cfg)
    assert profile["careers_url"] == "https://acme.dev/join-us"
    found = {e["email"] for e in profile["emails"]}
    assert "careers@acme.dev" in found and "security@acme.dev" not in found


# ── Recipients ──────────────────────────────────────────────
def prof(*emails, founders=({"name": "Priya Sharma"},)):
    return {"name": "Acme", "domain": "acme.dev", "founders": list(founders),
            "emails": [{"email": e, "found_on": src, "mx_valid": True} for e, src in emails]}


def test_github_addresses_are_context_only():
    assert recipients.select_recipient(prof(("careers@acme.dev", "github"))) is None
    r = recipients.select_recipient(prof(("hello@acme.dev", "github"), ("jobs@acme.dev", "https://acme.dev/careers")))
    assert r["email"] == "jobs@acme.dev" and r["found_on"] == "https://acme.dev/careers"


def test_an_address_given_in_a_job_listing_comes_first():
    p = prof(("priya@acme.dev", "https://acme.dev/team"), ("talent.team@acme.dev", "job listing"))
    r = recipients.select_recipient(p)
    assert r["email"] == "talent.team@acme.dev" and r["kind"] == "company"
    assert r["reason"] == "address given in a job listing" and r["found_on"] == "job listing"
    assert recipients.select_recipient(p, "founder")["email"] == "priya@acme.dev"     # target still respected
    founder_listed = recipients.select_recipient(prof(("priya@acme.dev", "job listing")))
    assert founder_listed["kind"] == "founder" and founder_listed["greeting_name"] == "Priya"
    # a listing address is still never support/sales/…
    assert recipients.select_recipient(prof(("support@acme.dev", "job listing"))) is None


def test_still_published_check():
    page = {"https://acme.dev/careers": "<a href='mailto:careers@acme.dev'>Email us</a>",
            "https://acme.dev/contact": "<p>Use the form below.</p>"}
    fetch = JsonClient(pages=page).get_page
    assert recipients.still_published(fetch, "careers@acme.dev", "https://acme.dev/careers") is True
    assert recipients.still_published(fetch, "careers@acme.dev", "https://acme.dev/contact") is False
    assert recipients.still_published(fetch, "careers@acme.dev", "https://acme.dev/gone") is None
    assert recipients.still_published(fetch, "careers@acme.dev", "job listing") is None


def test_drop_unpublished_skips_and_records():
    saved = {}
    store = SimpleNamespace(save=lambda d, **f: saved.setdefault(d, f))
    fetch = JsonClient(pages={"https://a.io/contact": "<p>no email</p>", "https://b.io/jobs": "jobs@b.io"}).get_page
    items = [{"profile": {"domain": "a.io"}, "recipient": {"email": "hi@a.io", "found_on": "https://a.io/contact"}},
             {"profile": {"domain": "b.io"}, "recipient": {"email": "jobs@b.io", "found_on": "https://b.io/jobs"}},
             {"profile": {"domain": "c.io"}, "recipient": {"email": "jobs@c.io", "found_on": "job listing"}}]
    kept, dropped = pipeline.drop_unpublished(items, store, fetch)
    assert [i["profile"]["domain"] for i in kept] == ["b.io", "c.io"] and dropped == 1
    assert saved["a.io"]["status"] == "skipped"


# ── Drafts ──────────────────────────────────────────────────
@pytest.mark.parametrize(("found_on", "line"), [
    ("https://acme.dev/careers", "I found this address on your careers page."),
    ("https://acme.dev/company/contact-us", "I found this address on your contact page."),
    ("https://acme.dev/about", "I found this address on your about page."),
    ("https://acme.dev/", "I found this address on your website."),
    ("job listing", "I found this address on your job listing."),
    ("schema.org", "I found this address on your website."),
    ("github", ""),
    (None, ""),
])
def test_provenance_line_names_the_page_without_a_link(found_on, line):
    assert drafts.provenance_line(found_on) == line


def test_footer_is_added_once_and_stripped_for_checks():
    body = "Hi Priya,\n\nA short note about Acme."
    final = drafts.finalize_body(body, "https://acme.dev/careers")
    assert final.endswith("I found this address on your careers page. " + drafts.OPT_OUT)
    assert drafts.finalize_body(final, "https://acme.dev/careers") == final          # idempotent
    assert drafts.strip_footer(final) == body
    assert drafts.finalize_body(body).endswith("\n\n" + drafts.OPT_OUT)              # unknown source: opt-out only


def _check(subject, body):
    return drafts.validate_draft({"subject": subject, "body": body}, {"name": "Acme", "domain": "acme.dev"},
                                 {"kind": "company", "greeting_name": ""},
                                 spam_check=lambda t: {"triggered_spam_words": [], "score": 0})


def test_fake_reply_subjects_and_long_bodies_are_rejected():
    body = "Hello Acme team, " + "I build reliable deployment pipelines and observability tooling. " * 9
    assert _check("Platform engineer for Acme", body) == []
    for subject in ("Re: Platform engineer for Acme", "FWD: Acme role", "Fw: Acme"):
        assert "subject pretends to be a reply or forward" in _check(subject, body)
    assert any(p.startswith("body length") for p in _check("Platform engineer for Acme", body * 3))


# ── Do-not-contact in planning ──────────────────────────────
def test_plan_skips_do_not_contact_entries():
    class Reg:
        def already_sent(self, e):
            return False

        def blocked(self, e):
            return "acme.dev" if e.endswith("@acme.dev") else None

    store = SimpleNamespace(contacted_recently=lambda d, days: False, get=lambda d: None)
    cfg = SimpleNamespace(OUTREACH_REQUIRE_RELEVANT_JOB=False, OUTREACH_RECONTACT_DAYS=0, OUTREACH_TARGET="auto")
    beta = {**prof(("careers@beta.io", "https://beta.io/careers")), "name": "Beta", "domain": "beta.io"}
    pairs, skipped = pipeline.plan([prof(("careers@acme.dev", "https://acme.dev/careers")), beta], store, Reg(), cfg, 10)
    assert [p["domain"] for p, _ in pairs] == ["beta.io"] and skipped == {"on your do-not-contact list": 1}


def test_cli_manages_the_do_not_contact_list():
    from engine.cli import manage_do_not_contact, parse_args

    calls = []

    class Reg:
        def __init__(self, uri, dbs):
            calls.append(("open", dbs))

        def block(self, entry, reason=""):
            calls.append(("block", entry))
            return entry.lower()

        def unblock(self, entry):
            calls.append(("unblock", entry))
            return True

        def blocked_entries(self):
            return [{"entry": "acme.dev"}]

        def close(self):
            calls.append(("close",))

    assert manage_do_not_contact(parse_args([]), Reg) is False
    args = parse_args(["--do-not-contact", "Jane@Acme.dev", "--do-not-contact", "beta.io", "--allow-contact", "x@y.io",
                       "--do-not-contact-list"])
    assert manage_do_not_contact(args, Reg) is True
    assert [c[0] for c in calls] == ["open", "block", "block", "unblock", "close"]


# ── Null MX ─────────────────────────────────────────────────
def test_null_mx_domain_takes_no_mail(monkeypatch):
    from engine.mail import email_verifier as ev

    answers = {"nomail.example": [SimpleNamespace(exchange=".")],
               "mail.example": [SimpleNamespace(exchange="mx1.mail.example.")]}
    monkeypatch.setattr(ev.dns.resolver, "resolve", lambda domain, rtype, lifetime=0: answers[domain])
    monkeypatch.setattr(ev, "_DOMAIN_MX_CACHE", {})
    assert ev.check_domain_mx("nomail.example") is False
    assert ev.check_domain_mx("mail.example") is True


# ── Domain resolver order ───────────────────────────────────
class ResolverClient(JsonClient):
    def __init__(self, wikidata_site=None, clearbit=(), pages=None):
        super().__init__(pages=pages)
        self.wikidata_site, self.clearbit = wikidata_site, list(clearbit)

    def get_json(self, url, params=None, headers=None):
        self.calls.append((url, params))
        if "clearbit" in url:
            return self.clearbit
        rows = [{"site": {"value": self.wikidata_site}}] if self.wikidata_site else []
        return {"results": {"bindings": rows}}


def test_resolver_tries_wikidata_before_clearbit():
    from engine.research.resolver import DomainResolver

    client = ResolverClient("https://www.acme.dev/", clearbit=[{"name": "Acme", "domain": "acme.io"}])
    assert DomainResolver(client).resolve("Acme Robotics") == ("acme.dev", "wikidata")
    assert not any("clearbit" in url for url, _ in client.calls)


def test_resolver_uses_web_search_before_clearbit_and_verifies_it():
    from engine.research.resolver import DomainResolver

    client = ResolverClient(clearbit=[{"name": "Acme Robotics", "domain": "acmerobotics.net"}],
                            pages={"https://acmerobotics.com": "<title>Acme Robotics</title>",
                                   "https://acmerobotics.net": "<title>Acme Robotics</title>"})
    search = lambda name: ["https://www.linkedin.com/company/acme-robotics", "acmerobotics.com"]   # noqa: E731
    assert DomainResolver(client, search=search).resolve("Acme Robotics") == ("acmerobotics.com", "web-search")
    broken = lambda name: 1 / 0                                                                       # noqa: E731
    assert DomainResolver(client, search=broken).resolve("Acme Robotics") == ("acmerobotics.net", "clearbit")


# ── Remote Radar: Himalayas paging ──────────────────────────
def test_himalayas_search_pages_with_page_not_offset(monkeypatch):
    from engine.discovery.scraper import feed_fetcher

    urls = []

    def fake_get(url, **_):
        urls.append(url)
        return SimpleNamespace(status_code=200, json=lambda: {"jobs": []})

    monkeypatch.setattr(feed_fetcher.requests, "get", fake_get)
    monkeypatch.setattr(feed_fetcher, "SEARCH_KEYWORDS", ["devops"])
    feed_fetcher.fetch_himalayas()
    search = [u for u in urls if "/search" in u]
    assert [u.rsplit("&", 1)[1] for u in search] == ["page=1", "page=2"] and not any("offset=" in u for u in urls)
