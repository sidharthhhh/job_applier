"""Company Intel --source hn: Hacker News "Who is hiring?" posts → companies (offline; all posts are made up)."""

from types import SimpleNamespace

import pytest

from engine.research import hn_hiring as hn
from engine.research.places import Matcher, find_metro


class FakeClient:
    """Answers get_json by URL substring (longest key first); records every call."""

    def __init__(self, json=None):
        self.json, self.calls = json or {}, []

    def get_json(self, url, params=None, headers=None, **_):
        self.calls.append((url, params))
        return next((v for k, v in sorted(self.json.items(), key=lambda kv: -len(kv[0])) if k in url), None)

    def get_page(self, url):
        self.calls.append((url, None))
        return None


def comment(cid, text, created="2026-12-01T16:00:00Z"):
    return {"id": cid, "type": "comment", "text": text, "created_at": created, "children": []}


ACME = ('Acme Robotics (<a href="https:&#x2F;&#x2F;acmerobotics.dev" rel="nofollow">https:&#x2F;&#x2F;acmerobotics.dev</a>) '
        '| Backend Engineer, SRE &amp; Product Designer | Bengaluru, India; HYBRID | Full-time | ₹30-45 LPA'
        '<p>We build warehouse robots. 2+ years of Python.'
        '<p>Apply: <a href="https:&#x2F;&#x2F;jobs.lever.co&#x2F;acmerobotics&#x2F;123" rel="nofollow">'
        'https:&#x2F;&#x2F;jobs.lever.co&#x2F;acmerobotics&#x2F;123</a> or write to jobs@acmerobotics.dev')
BETA = ('Beta Labs | Multiple roles | REMOTE (worldwide) | Full-time'
        '<p>We are hiring:<p>- Senior Frontend Engineer (React)<p>- Data Engineer'
        '<p>- All roles, compensation and applications: <a href="https:&#x2F;&#x2F;careers.betalabs.io&#x2F;jobs" '
        'rel="nofollow">careers.betalabs.io</a><p>Read our story at <a href="https:&#x2F;&#x2F;medium.com&#x2F;x">'
        'medium</a>')


# ── One post ────────────────────────────────────────────────
def test_a_company_post_gives_roles_place_website_job_board_and_address():
    post = hn.parse_post(ACME)
    assert post["company"] == "Acme Robotics" and post["domain"] == "acmerobotics.dev"
    assert post["roles"] == ["Backend Engineer", "SRE", "Product Designer"]
    assert post["location"] == "Bengaluru, India; HYBRID" and post["workplace"] == "hybrid" and post["remote"] is False
    assert post["salary"] == "₹30-45 LPA"
    assert post["ats"] == {"lever": "acmerobotics"}
    assert post["emails"] == ["jobs@acmerobotics.dev"]


def test_multiple_roles_are_read_from_the_body_and_the_website_from_a_named_link():
    post = hn.parse_post(BETA)
    assert post["company"] == "Beta Labs" and post["remote"] is True and post["workplace"] == "remote"
    assert post["roles"] == ["Senior Frontend Engineer (React)", "Data Engineer"]     # not "All roles, compensation…"
    assert post["domain"] == "betalabs.io"                                             # careers.betalabs.io → betalabs.io
    assert post["location"] == "REMOTE (worldwide)"


@pytest.mark.parametrize("first, domain", [
    ("Gamma | Platform Engineer | Remote<p>See <a href=\"https:&#x2F;&#x2F;getgamma.com&#x2F;jobs\">jobs</a>", "getgamma.com"),
    ("Delta (delta.ai) | ML Engineer | Remote", "delta.ai"),
    ("Zeta -- <a href=\"https:&#x2F;&#x2F;zeta.dev&#x2F;\">https:&#x2F;&#x2F;zeta.dev&#x2F;</a> -- Pune, India -- "
     "Backend Engineer", "zeta.dev"),
    ("Omega | Backend Engineer | Remote<p><a href=\"https:&#x2F;&#x2F;github.com&#x2F;omega\">code</a>", ""),
])
def test_the_website_is_a_link_named_like_the_company(first, domain):
    assert hn.parse_post(first)["domain"] == domain


@pytest.mark.parametrize("text", [
    "SEEKING WORK | Remote | Python developer<p>Hi, I build APIs.",
    "I'm a backend engineer looking for my next role | Remote",
    "Acme | Backend Engineer | Remote<p>UPDATE: position filled, thank you all!",
    "Software Engineer, Platform | We're Hiring (100% US Remote)",
    "We are a small team building tools for teachers and we would love to hear from you.",
])
def test_seekers_filled_posts_job_titles_and_prose_are_not_companies(text):
    assert hn.parse_post(text) is None


# ── Who can apply ───────────────────────────────────────────
INDIA = ["Remote", "Fully Remote", "India", "South Asia"]


@pytest.mark.parametrize("first, regions, open_", [
    ("Acme | Backend Engineer | Bangalore, India; ONSITE", INDIA, True),
    ("Acme | Backend Engineer | REMOTE (worldwide)", INDIA, True),
    ("Acme | Backend Engineer | REMOTE (APAC)", INDIA, True),
    ("Acme | Backend Engineer | REMOTE (US only)", INDIA, False),
    ("Acme | Backend Engineer | Remote (U.S. Eastern Time)", INDIA, False),
    ("Acme | Backend Engineer | Berlin; ONSITE", INDIA, False),
    ("Acme | Backend Engineer | Bangalore, India; ONSITE", ["India"], True),
    ("Acme | Backend Engineer | REMOTE (worldwide)", ["India"], False),        # remote not asked for
    ("Acme | Backend Engineer | Berlin; ONSITE", [], True),                   # no regions: anywhere
])
def test_posts_are_kept_when_open_to_your_regions(first, regions, open_):
    assert hn.open_to_you(hn.parse_post(first), regions) is open_


@pytest.mark.parametrize("place, open_", [
    ("Bengaluru, India; ONSITE", True),
    ("Pune, India; ONSITE", True),                 # in your country: ranked after the city
    ("REMOTE (India)", True),
    ("Remote", True),
    ("London, UK; ONSITE", False),
    ("REMOTE (EU)", False),
    ("REMOTE (US only)", False),
])
def test_with_a_city_posts_in_the_city_or_open_remote_are_kept(place, open_):
    matcher = Matcher(find_metro("Bengaluru"))
    assert hn.open_to_you(hn.parse_post(f"Acme | Backend Engineer | {place}"), [], matcher) is open_


# ── The source ──────────────────────────────────────────────
THREADS = {"hits": [
    {"objectID": "300", "title": "Ask HN: Who is hiring? (December 2026)", "created_at": "2026-12-01T16:00:00Z"},
    {"objectID": "299", "title": "Ask HN: Who wants to be hired? (December 2026)", "created_at": "2026-12-01T16:00:00Z"},
    {"objectID": "200", "title": "Ask HN: Who is hiring? (November 2026)", "created_at": "2026-11-02T16:00:00Z"},
]}
DECEMBER = {"id": 300, "children": [
    comment(301, ACME), comment(302, BETA),
    comment(303, "Kappa | Backend Engineer | REMOTE (US only)"),
    comment(304, "SEEKING WORK | Remote | Rust"),
]}
NOVEMBER = {"id": 200, "children": [
    comment(201, "Acme Robotics | Old Role Engineer | Bengaluru, India", "2026-11-02T16:00:00Z"),
    comment(202, "Lambda | QA Engineer | Remote (worldwide)", "2026-11-02T16:00:00Z"),
]}


def test_hn_companies_reads_the_newest_threads_once_per_company():
    client = FakeClient(json={"search_by_date": THREADS, "items/300": DECEMBER, "items/200": NOVEMBER})
    stats: dict = {}
    got = {c["name"]: c for c in hn.hn_companies(client, 2, INDIA, stats=stats)}
    assert set(got) == {"Acme Robotics", "Beta Labs", "Lambda"}                 # Kappa is US-only; seeker skipped
    acme = got["Acme Robotics"]
    assert acme["domain"] == "acmerobotics.dev" and acme["website"] == "https://acmerobotics.dev"
    assert acme["sources"] == ["hn"]
    assert [j["title"] for j in acme["listed_jobs"]] == ["Backend Engineer", "SRE", "Product Designer"]  # not "Old Role"
    assert {j["url"] for j in acme["listed_jobs"]} == {"https://news.ycombinator.com/item?id=301"}
    assert acme["listed_jobs"][0]["min_experience"] is None and acme["listed_jobs"][0]["workplace"] == "hybrid"
    info = acme["board_info"]
    assert info["hn_post_url"] == "https://news.ycombinator.com/item?id=301"
    assert info["hn_post_emails"] == ["jobs@acmerobotics.dev"] and info["ats_boards"] == {"lever": "acmerobotics"}
    assert stats == {"threads": 2, "posts": 6, "skipped": 1, "not_open": 1}
    assert [u for u, _ in client.calls] == ["https://hn.algolia.com/api/v1/search_by_date",
                                            "https://hn.algolia.com/api/v1/items/300",
                                            "https://hn.algolia.com/api/v1/items/200"]
    assert client.calls[0][1]["tags"] == "story,author_whoishiring"


def test_hn_companies_reads_one_thread_when_asked_and_survives_an_api_outage():
    client = FakeClient(json={"search_by_date": THREADS, "items/300": DECEMBER, "items/200": NOVEMBER})
    assert "Lambda" not in {c["name"] for c in hn.hn_companies(client, 1, INDIA)}
    assert len(client.calls) == 2
    assert hn.hn_companies(FakeClient(), 2, INDIA) == []


def test_research_reads_the_job_board_linked_in_the_hn_post():
    from engine.research.research import research_company

    cfg = SimpleNamespace(MAX_PAGES_PER_SITE=1, USE_FEEDS=False, USE_WIKIDATA=False, USE_GITHUB=False, USE_HN=False,
                          JOB_KEYWORDS=["backend engineer"], MAX_JOB_EXPERIENCE=3, VERIFY_EMAIL_MX=False,
                          GITHUB_TOKEN="")
    client = FakeClient(json={"api.lever.co/v0/postings/acmerobotics": [
        {"text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/acmerobotics/1",
         "categories": {"location": "Bengaluru"}, "descriptionPlain": "Python"}]})
    company = {"name": "Acme Robotics", "domain": "acmerobotics.dev",
               "board_info": {"ats_boards": {"lever": "acmerobotics"}}}
    profile = research_company(company, client, cfg)
    assert profile["job_boards"] == {"lever": "acmerobotics"}
    assert profile["job_board_found_by"] == "hn hiring post"
    assert [j["title"] for j in profile["relevant_jobs"]] == ["Backend Engineer"]


# ── Wiring ──────────────────────────────────────────────────
def test_hn_is_a_cli_source_and_part_of_all(monkeypatch):
    from engine.cli import parse_args
    from engine.research import main
    from engine.research.config import CompanyIntelConfig as Config

    assert "hn" in main.SOURCE_CHOICES
    assert parse_args(["--company-intel", "--source", "hn"]).source == "hn"

    boards_asked: list = []
    hn_args: list = []
    empty = lambda *a, **k: []  # noqa: E731
    for name in ("yc_companies", "yc_in_city", "wellfound_companies", "remoteintech_companies", "oss_companies",
                 "techstars_companies", "trend_companies"):
        monkeypatch.setattr(main, name, empty)
    monkeypatch.setattr(main, "board_companies", lambda boards, **k: boards_asked.append(boards) or [])
    job = {"title": "Backend Engineer", "url": "https://news.ycombinator.com/item?id=1", "min_experience": None}
    monkeypatch.setattr(main, "hn_companies", lambda *a: hn_args.append(a) or [
        {"name": "Acme Robotics", "domain": "acmerobotics.dev", "source": "hn", "sources": ["hn"],
         "listed_jobs": [job], "board_info": {}}])
    for key, value in (("SOURCE", "all"), ("BOARDS", ["remotive", "hn_hiring"]), ("HN_MONTHS", 1),
                       ("REGIONS", INDIA), ("JOB_KEYWORDS", ["backend engineer"]), ("MAX_JOB_EXPERIENCE", 3.0),
                       ("MONGO_DB", "db"), ("COMPANY_KEYWORDS", []), ("ONLY_HIRING", True), ("MAX_TEAM_SIZE", 0)):
        monkeypatch.setattr(Config, key, value)
    db = SimpleNamespace(client={"db": {"wf_scraped_jobs": None}})
    got = main.collect_companies(None, db, SimpleNamespace(sources=None))
    assert boards_asked == [["remotive"]]                      # the HN source replaces the thinner board pass
    assert hn_args[0][1:3] == (1, INDIA)
    assert [c["name"] for c in got] == ["Acme Robotics"] and got[0]["matched_jobs"] == 1
