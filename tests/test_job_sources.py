"""Company Intel: more job boards (Personio, Teamtailor, Pinpoint, Gem, Polymer, schema.org) and company lists (offline)."""

from types import SimpleNamespace

from engine.research import enrichers, sources
from engine.research import extractors as ex
from engine.research.outreach import drafts, recipients


class FakeClient:
    """Answers by URL substring; records calls. get_xml / get_feed / get_text / get_page / get_json."""

    def __init__(self, xml=None, feeds=None, text=None, pages=None, json=None, allowed=True):
        self.xml, self.feeds, self.text = xml or {}, feeds or {}, text or {}
        self.pages, self.json, self._allowed, self.calls = pages or {}, json or {}, allowed, []

    @staticmethod
    def _find(table, url):
        return next((v for k, v in table.items() if k in url), None)

    def get_xml(self, url, params=None, max_bytes=0):
        self.calls.append(url)
        return self._find(self.xml, url)

    def get_feed(self, url):
        self.calls.append(url)
        return self._find(self.feeds, url)

    def get_text(self, url, max_bytes=0):
        self.calls.append(url)
        return self._find(self.text, url)

    def get_page(self, url):
        self.calls.append(url)
        html = self.pages.get(url)
        return (url, html) if html is not None else None

    def get_json(self, url, params=None, headers=None):
        self.calls.append(url)
        return self._find(self.json, url)

    def allowed(self, url):
        return self._allowed


# ── Job boards ──────────────────────────────────────────────
PERSONIO = """<?xml version="1.0" encoding="UTF-8"?>
<workzag-jobs>
  <position>
    <id>1234</id><subcompany>Acme GmbH</subcompany><office>Remote (Germany)</office>
    <department>Engineering</department><name>DevOps Engineer (m/w/d)</name>
    <jobDescriptions><jobDescription><name>Your contact</name><value><![CDATA[Ask Jane Doe, our recruiter]]></value>
    </jobDescription></jobDescriptions>
    <employmentType>permanent</employmentType><yearsOfExperience>2-5</yearsOfExperience>
    <createdAt>2026-11-02T10:00:00+00:00</createdAt>
  </position>
  <position><id>99</id><office>Berlin</office><name>Office Manager &amp; Events</name></position>
</workzag-jobs>"""


def test_personio_feed_keeps_job_fields_only_and_tries_com():
    client = FakeClient(xml={"acme.jobs.personio.com/xml": PERSONIO})        # .de has nothing: falls back to .com
    jobs = enrichers.fetch_personio(client, "acme")
    assert client.calls == ["https://acme.jobs.personio.de/xml", "https://acme.jobs.personio.com/xml"]
    assert [j["title"] for j in jobs] == ["DevOps Engineer (m/w/d)", "Office Manager & Events"]
    assert jobs[0]["url"] == "https://acme.jobs.personio.com/job/1234" and jobs[0]["remote"] is True
    assert jobs[0]["min_experience"] == 2 and jobs[0]["department"] == "Engineering"
    assert "Jane" not in str(jobs)                                      # job text that may name people is dropped
    assert enrichers.fetch_personio(FakeClient(), "nobody") == []


TEAMTAILOR = """<?xml version="1.0"?><rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel>
<item><title>Site Reliability Engineer</title><link>https://acme.teamtailor.com/jobs/1-sre</link>
<pubDate>Mon, 30 Nov 2026 09:00:00 +0100</pubDate><remoteStatus>fully</remoteStatus><tt:department>Platform</tt:department>
<tt:locations><tt:location><tt:city>Stockholm</tt:city><tt:country>Sweden</tt:country></tt:location></tt:locations></item>
<item><title>Designer</title><link>https://acme.teamtailor.com/jobs/2</link><remoteStatus>hybrid</remoteStatus></item>
</channel></rss>"""


def test_teamtailor_rss_feed():
    jobs = enrichers.fetch_teamtailor(FakeClient(feeds={"acme.teamtailor.com/jobs.rss": TEAMTAILOR}), "acme")
    assert jobs[0]["title"] == "Site Reliability Engineer" and jobs[0]["location"] == "Stockholm, Sweden"
    assert jobs[0]["remote"] is True and jobs[0]["department"] == "Platform"
    assert jobs[1]["remote"] is False


def test_pinpoint_gem_and_polymer_feeds():
    pinpoint = {"data": [{"title": "Platform Engineer", "path": "/postings/abc", "url": "https://acme.com/jobs/abc",
                          "location": {"name": "London"}, "department": {"name": "Infra"}, "workplace_type": "remote",
                          "compensation_visible": True, "compensation_minimum": 60000, "compensation_maximum": 80000,
                          "compensation_currency": "GBP", "compensation_frequency": "year",
                          "description": "<p>3+ years of Terraform</p>"},
                         {"title": "Hidden Pay", "url": "u2", "compensation_visible": False, "compensation_minimum": 1}]}
    jobs = enrichers.fetch_pinpoint(FakeClient(json={"acme.pinpointhq.com/postings.json": pinpoint}), "acme")
    assert jobs[0]["url"] == "https://acme.pinpointhq.com/postings/abc" and jobs[0]["remote"] is True
    assert jobs[0]["salary"] == "60000 - 80000 GBP year" and jobs[0]["min_experience"] == 3
    assert jobs[1]["salary"] == ""                                      # pay the company hides stays hidden

    gem = [{"title": "SRE", "absolute_url": "https://jobs.gem.com/acme/1", "location": {"name": "Remote"},
            "location_type": "remote", "departments": [{"name": "Ops"}], "first_published_at": "2026-11-01"}]
    g = enrichers.fetch_gem(FakeClient(json={"api.gem.com/job_board/v0/acme/job_posts/": gem}), "acme")
    assert g[0]["title"] == "SRE" and g[0]["remote"] is True and g[0]["department"] == "Ops"

    polymer = {"items": [{"title": "DevOps", "job_post_url": "https://jobs.polymer.co/acme/1", "display_location": "NYC",
                          "remoteness_pretty": "Remote (US)", "salary_pretty": "$150k"},
                         {"title": "PM", "job_post_url": "u", "remoteness_pretty": "Hybrid remote"}]}
    p = enrichers.fetch_polymer(FakeClient(json={"api.polymer.co/v1/hire/organizations/acme/jobs": polymer}), "acme")
    assert p[0]["remote"] is True and p[0]["salary"] == "$150k" and p[1]["remote"] is False


def test_new_boards_are_detected_but_not_their_own_hosts():
    html = ('<a href="https://acme.jobs.personio.de/">x</a><a href="https://acme.teamtailor.com/jobs">x</a>'
            '<a href="https://acme.pinpointhq.com/">x</a><a href="https://jobs.gem.com/acme">x</a>'
            '<a href="https://jobs.polymer.co/acme">x</a>')
    assert ex.detect_ats(html) == {"personio": "acme", "teamtailor": "acme", "pinpoint": "acme", "gem": "acme",
                                   "polymer": "acme"}
    assert ex.detect_ats('<script src="https://scripts.teamtailor.com/x.js"></script>'
                         '<a href="https://www.teamtailor.com/">Powered by</a>') == {}
    assert set(enrichers.JOB_FETCHERS) >= {"personio", "teamtailor", "pinpoint", "gem", "polymer", "workable"}


JSONLD = """<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [
  {"@type": "Organization", "name": "Acme"},
  {"@type": "JobPosting", "title": "Cloud Engineer", "url": "https://acme.dev/careers/cloud",
   "datePosted": "2026-11-20", "jobLocationType": "TELECOMMUTE", "description": "<p>2+ years with AWS</p>",
   "jobLocation": {"@type": "Place", "address": {"addressLocality": "Pune", "addressCountry": "IN"}}},
  {"@type": "JobPosting", "title": "Cloud Engineer", "url": "https://acme.dev/careers/cloud"}
]}</script>"""


def test_schema_org_job_postings():
    jobs = enrichers.jobs_from_jsonld(JSONLD)
    assert len(jobs) == 1                                               # duplicates merged
    assert jobs[0]["title"] == "Cloud Engineer" and jobs[0]["location"] == "Pune, IN"
    assert jobs[0]["remote"] is True and jobs[0]["min_experience"] == 2
    assert enrichers.jobs_from_jsonld("<script type='application/ld+json'>{broken</script>") == []


def test_research_falls_back_to_the_careers_page_job_data():
    from engine.research.research import research_company

    cfg = SimpleNamespace(MAX_PAGES_PER_SITE=3, USE_FEEDS=False, USE_WIKIDATA=False, USE_GITHUB=False, USE_HN=False,
                          JOB_KEYWORDS=["cloud engineer"], MAX_JOB_EXPERIENCE=3, VERIFY_EMAIL_MX=False, GITHUB_TOKEN="")
    client = FakeClient(pages={"https://acme.dev": "<title>Acme</title><a href='/careers'>Careers</a>",
                               "https://acme.dev/careers": "<h1>Jobs</h1>" + JSONLD})
    profile = research_company({"name": "Acme", "domain": "acme.dev"}, client, cfg)
    assert [j["title"] for j in profile["relevant_jobs"]] == ["Cloud Engineer"]
    assert profile["jobs"][0]["board"] == "website"


# ── Company lists ───────────────────────────────────────────
RIT = """<div class="list">
<div data-region="worldwide" data-name="acme" class="company-item"><article class="company-card">
<h3 class="company-card__name"><a href="/companies/acme/">Acme &amp; Co</a></h3><p class="company-card__region">Worldwide</p>
<p class="company-card__website"><a href="https://www.acme.dev/careers/" target="_blank">acme.dev/careers/</a></p></article></div>
<div data-region="americas" data-name="beta" class="company-item"><article class="company-card">
<h3 class="company-card__name"><a href="/companies/beta/">Beta</a></h3>
<p class="company-card__website"><a href="https://beta.io/">beta.io</a></p></article></div>
<div data-region="asia" data-name="gamma" class="company-item"><article class="company-card">
<h3 class="company-card__name"><a href="/companies/gamma/">Gamma</a></h3>
<p class="company-card__website"><a href="https://gamma.in/">gamma.in</a></p></article></div>
</div>"""


def test_remoteintech_list_with_region_filter():
    client = FakeClient(pages={sources.REMOTEINTECH_URL: RIT})
    everyone = sources.remoteintech_companies(client)
    assert [c["domain"] for c in everyone] == ["acme.dev", "beta.io", "gamma.in"]
    assert everyone[0]["name"] == "Acme & Co" and everyone[0]["board_info"]["careers_hint"].endswith("/careers/")
    india = sources.remoteintech_companies(client, ["Remote", "India"])
    assert [c["domain"] for c in india] == ["acme.dev", "gamma.in"]      # worldwide + Asia, not Americas-only
    assert sources.remoteintech_companies(FakeClient()) == []


OSS = ('<html><script>const COMPANIES = [{"name": "Bloop", "category": "Developer Tools", "description": "AI coding '
       'agents", "website_url": "https://bloop.ai", "oss_url": "https://github.com/BloopAI/vibe-kanban", "tech_tags": '
       '["AI Coding Agents", "Kubernetes"]}, {"name": "Dbco", "category": "Databases", "description": "Postgres", '
       '"website_url": "https://dbco.com", "tech_tags": []}, {"name": "Repo Only", "website_url": '
       '"https://github.com/x/y"}];\nrender(COMPANIES);</script></html>')


def test_oss_companies_list_and_keyword_filter():
    client = FakeClient(text={"Awesome-OSS-Companies": OSS})
    assert [c["domain"] for c in sources.oss_companies(client)] == ["bloop.ai", "dbco.com"]     # github-only dropped
    picked = sources.oss_companies(client, ["kubernetes"])
    assert [c["name"] for c in picked] == ["Bloop"] and picked[0]["matched_keywords"] == ["kubernetes"]
    assert picked[0]["board_info"]["open_source_repo"] == "https://github.com/BloopAI/vibe-kanban"
    assert sources.oss_companies(FakeClient(text={"Awesome": "<html>changed layout</html>"})) == []


SITEMAP = """<urlset><url><loc>https://jobs.techstars.com/companies/lux-semiconductors</loc></url>
<url><loc>https://jobs.techstars.com/companies/xairos-2-ca2f9510-1401-44f6-a5ef-4c6740eabeab</loc></url>
<url><loc>https://jobs.techstars.com/companies/xairos</loc></url></urlset>"""


def test_techstars_sitemap_gives_names_to_resolve():
    got = sources.techstars_companies(FakeClient(xml={"sitemap_companies": SITEMAP}))
    assert [c["name"] for c in got] == ["Lux Semiconductors", "Xairos"]
    assert got[1]["board_info"]["techstars_url"].endswith("xairos-2-ca2f9510-1401-44f6-a5ef-4c6740eabeab")
    assert all(c["domain"] == "" for c in got)                           # websites are found by the resolver
    assert sources.techstars_companies(FakeClient(xml={"sitemap_companies": SITEMAP}, allowed=False)) == []


def test_new_sources_are_cli_choices():
    from engine.cli import parse_args
    from engine.research.main import SOURCE_CHOICES

    assert {"remoteintech", "oss", "techstars", "all"} <= set(SOURCE_CHOICES)
    assert parse_args(["--company-intel", "--source", "oss"]).source == "oss"


# ── HN "Who is hiring?" ─────────────────────────────────────
def test_hn_hiring_post_addresses_are_invitations(monkeypatch):
    import engine.discovery.scraper.feed_fetcher as ff

    monkeypatch.setattr(ff, "fetch_all_remote_feeds", lambda *a, **k: [
        {"company": "Acme", "source": "HN Hiring", "title": "SRE", "apply_url": "https://acme.dev/jobs", "emails": ["jobs@acme.dev"]},
        {"company": "Beta", "source": "Remotive", "title": "SRE", "apply_url": "https://beta.io/j", "emails": ["hr@beta.io"]}])
    rows = {c["name"]: c for c in sources.board_companies(["hn_hiring", "remotive"])}
    assert rows["Acme"]["board_info"]["hn_post_emails"] == ["jobs@acme.dev"]
    assert rows["Beta"]["board_info"]["listing_emails"] == ["hr@beta.io"]

    profile = {"name": "Acme", "domain": "acme.dev", "founders": [],
               "emails": [{"email": "hello@acme.dev", "found_on": "https://acme.dev/contact", "mx_valid": True},
                          {"email": "jobs@acme.dev", "found_on": "hn hiring post", "mx_valid": True}]}
    r = recipients.select_recipient(profile)
    assert r["email"] == "jobs@acme.dev" and r["found_on"] == "hn hiring post"
    assert drafts.provenance_line(r["found_on"]) == "I found this address on your Hacker News hiring post."
