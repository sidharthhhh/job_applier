"""
LinkedIn search tuning: Boolean narrowing, sort / content type / 24 h, the per-query report and URL preview.
Pure functions and fakes: no browser, no LinkedIn, no network.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.linkedin import query as lq
from engine.linkedin import report as lr

LEGACY_URL = ("https://www.linkedin.com/search/results/content/?keywords=hiring%20%22DevOps%20Engineer%22%20email"
              "&origin=GLOBAL_SEARCH_HEADER&datePosted=%5B%22past-week%22%5D")
OWN = {"devops", "engineer", "cloud"}


# ── defaults change nothing ──────────────────────────────────────────────────
def test_default_url_is_exactly_the_old_one():
    assert lq.search_url('hiring "DevOps Engineer" email', "past-week") == LEGACY_URL
    assert lq.smart_query('hiring "DevOps Engineer" email', (), OWN) == 'hiring "DevOps Engineer" email'


def test_scraper_builds_the_old_url_with_linkedins_own_ranking_and_nothing_else_set(monkeypatch):
    pytest.importorskip("playwright")
    from engine.core.config import Config
    from personal.linkedin.scraper import linkedin_scraper as scraper

    monkeypatch.setattr(Config, "LINKEDIN_SMART_PARTS", ())
    monkeypatch.setattr(Config, "LINKEDIN_SORT", "")
    monkeypatch.setattr(Config, "LINKEDIN_CONTENT_TYPE", "")
    assert scraper.build_search_url('hiring "DevOps Engineer" email', "past-week") == LEGACY_URL

    monkeypatch.setattr(Config, "LINKEDIN_SMART_PARTS", ("seekers",))
    monkeypatch.setattr(Config, "LINKEDIN_SORT", "latest")
    url = scraper.build_search_url("devops", "past-24h")
    assert "NOT%20%28%22open%20to%20work%22%20OR%20opentowork%29" in url and "sortBy=%22date_posted%22" in url


# ── settings ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw,parts", [
    ("", ()), ("off", ()), ("false", ()),
    ("true", ("senior", "seekers", "hiring")), ("on", ("senior", "seekers", "hiring")),
    ("all", ("senior", "seekers", "hiring", "email")),
    ("seekers, email", ("seekers", "email")), ("bogus", ()),
])
def test_smart_parts(raw, parts):
    assert lq.smart_parts(raw) == parts


@pytest.mark.parametrize("raw,sort", [
    (None, "latest"), ("", "latest"), ("  ", "latest"), ("Latest", "latest"), ("newest", "newest"),
    ("relevance", "relevance"), ("TOP", "top"), ("bogus", "latest"),
])
def test_newest_posts_first_unless_you_ask_for_linkedins_ranking(raw, sort):
    assert lq.sort_setting(raw) == sort
    newest = lq.SORTS[sort] == "date_posted"
    assert ("sortBy=%22date_posted%22" in lq.search_url("devops", "past-week", sort=sort)) == newest


def test_a_profile_without_linkedin_sort_searches_newest_first():
    from engine.core.config import Config
    from engine.core.settings.profile_env import ProfileEnv

    class Throwaway(Config):                      # loading sets values on this copy only, never the shared Config
        pass

    for env, sort in (({}, "latest"), ({"LINKEDIN_SORT": ""}, "latest"), ({"LINKEDIN_SORT": "relevance"}, "relevance")):
        Throwaway._load_targeting(ProfileEnv("test", env, env, shell={}))
        assert sort == Throwaway.LINKEDIN_SORT


def test_an_unknown_date_filter_is_past_week_as_before():
    assert lq.search_url("devops", "") == lq.search_url("devops", "past-week")
    assert lq.search_url("devops", "yesterday") == lq.search_url("devops", "past-week")


def test_past_24_hours_and_sort_and_job_posts():
    url = lq.search_url("devops", "past-24h", sort="latest", content_type="jobs")
    assert url.endswith("&datePosted=%5B%22past-24h%22%5D&sortBy=%22date_posted%22&contentType=%5B%22jobs%22%5D")
    assert lq.search_url("devops", "past-week", sort="relevance", content_type="all") == lq.search_url("devops", "past-week")


def test_one_day_maps_to_past_24_hours(monkeypatch):
    from engine.core.config import Config

    monkeypatch.setattr(Config, "LINKEDIN_SCRAPE_DAYS", 1)
    assert Config.get_linkedin_date_filter() == "past-24h"
    monkeypatch.setattr(Config, "LINKEDIN_SCRAPE_DAYS", 3)
    assert Config.get_linkedin_date_filter() == "past-week"           # unknown → past week, as before


# ── Boolean narrowing ────────────────────────────────────────────────────────
def test_a_query_you_wrote_with_boolean_is_never_changed():
    for q in ['"devops" OR sre', "devops NOT senior", "(sre)"]:
        assert lq.smart_query(q, lq.SMART_PARTS, OWN) == q


def test_seekers_and_senior_are_left_out():
    out = lq.smart_query('"Site Reliability Engineer"', ("senior", "seekers"), OWN, 2)
    assert out.startswith('"Site Reliability Engineer" NOT (senior OR principal')
    assert '"open to work" OR opentowork)' in out and '"tech lead"' in out


def test_hiring_and_email_are_added_only_when_missing():
    plain = lq.smart_query("kubernetes", ("hiring", "email"), OWN)
    assert plain.startswith("kubernetes AND (hiring OR") and '"send your resume"' in plain
    worded = lq.smart_query('hiring "DevOps Engineer" email', ("hiring", "email"), OWN)
    assert worded == 'hiring "DevOps Engineer" email'                  # already says hiring + email


def test_multi_word_query_is_grouped():
    assert lq.smart_query("devops engineer", ("seekers",), OWN) == '(devops engineer) NOT ("open to work" OR opentowork)'


def test_your_own_titles_are_never_excluded():
    lead_profile = lq.senior_exclusions({"team", "lead", "devops"}, 2)
    assert '"team lead"' not in lead_profile and '"tech lead"' not in lead_profile and "senior" in lead_profile
    assert "senior" not in lq.senior_exclusions(OWN, 2, query="senior devops")   # you searched for it


def test_seniority_depends_on_your_experience():
    assert "senior" in lq.senior_exclusions(OWN, 3)
    mid = lq.senior_exclusions(OWN, 4)
    assert "senior" not in mid and "principal" in mid
    assert lq.senior_exclusions(OWN, 8) == []


def test_long_queries_are_trimmed():
    long_q = "x" * 300
    out = lq.smart_query(long_q, lq.SMART_PARTS, OWN, 2)
    assert len(out) <= lq.MAX_QUERY_LENGTH and out.startswith(long_q) and "send your resume" not in out


# ── the per-query report ─────────────────────────────────────────────────────
def _match(doc, query):
    """Equality, $in and $nin, on plain and array fields: enough MongoDB for these tests."""
    for field, cond in query.items():
        value = doc.get(field)
        values = value if isinstance(value, list) else [value]
        if isinstance(cond, dict):
            if "$in" in cond and not any(v in cond["$in"] for v in values):
                return False
            if "$nin" in cond and any(v in cond["$nin"] for v in values):
                return False
        elif cond not in values:
            return False
    return True


class Col:
    def __init__(self, docs):
        self.docs, self.reads = docs, 0

    def find(self, query, _proj=None):
        self.reads += 1
        return [d for d in self.docs if _match(d, query)]

    def count_documents(self, query):
        return len([d for d in self.docs if _match(d, query)])


def _posts(query, n, relevant, with_email=0, seen_by=("me",)):
    return [{"search_query": query, "seen_by": list(seen_by),
             "post_text": ("devops role" if i < relevant else "chef wanted") + (" mail hr@acme.dev" if i < with_email else "")}
            for i in range(n)]


def test_report_rows_and_verdicts():
    posts = Col(_posts("good q", 30, 24, 20) + _posts("weak q", 25, 5, 10) + _posts("dry q", 22, 20)
                + _posts("new q", 3, 3) + _posts("old q", 21, 21, 5, seen_by=("me:k8s",))
                + _posts("their q", 25, 25, 5, seen_by=("them",))             # another profile, same database
                + _posts("their q", 2, 2, seen_by=("them", "me"))             # found again by me, saved by them
                + [{"post_text": "untracked"}] * 4)
    emails = Col([{"search_query": "good q", "status": "sent"}, {"search_query": "good q", "status": "replied"},
                  {"search_query": "good q", "status": "pending"}, {"search_query": "weak q", "status": "pending"},
                  {"search_query": "old q", "status": "pending"}, {"search_query": "their q", "status": "sent"}])
    state = Col([{"profile": "me", "query_key": "good q", "times_searched": 4, "last_posts_found": 12},
                 {"profile": "me:k8s", "query_key": "good q", "times_searched": 1},
                 {"profile": "me:k8s", "query_key": "old q", "times_searched": 2},
                 {"profile": "them", "query_key": "weak q", "times_searched": 9},
                 {"profile": "them", "query_key": "their q", "times_searched": 3}])
    rows, untracked = lr.query_rows(["good q", "weak q", "dry q", "new q", "never ran"], posts, emails, state, "me",
                                    lambda t: "devops" in t)
    by = {r["query"]: r for r in rows}
    assert untracked == 4
    assert by["good q"] | {} == {**by["good q"], "posts": 30, "relevant": 24, "posts_with_email": 20, "new_emails": 3,
                                 "sent": 2, "replied": 1, "times_searched": 4, "last_found": 12, "verdict": "good"}
    assert by["weak q"]["verdict"].startswith("weak") and by["weak q"]["times_searched"] == 0   # not another profile's
    assert by["dry q"]["verdict"].startswith("no emails")
    assert by["new q"]["verdict"] == "not enough data yet" and by["never ran"]["posts"] == 0
    assert by["old q"]["configured"] is False and by["old q"]["times_searched"] == 2   # searched before, in --k8s
    assert "their q" not in by                                        # the other profile's query stays out
    assert posts.reads + emails.reads + state.reads == 3              # whatever the number of queries


def test_report_csv(tmp_path):
    rows = [{"query": 'hiring "SRE"', "configured": True, "posts": 10, "relevant": 5, "posts_with_email": 4,
             "new_emails": 2, "sent": 1, "replied": 0, "times_searched": 1, "last_found": 10, "verdict": "x"}]
    text = lr.export_rows(rows, tmp_path / "q.csv").read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].startswith("query,configured,posts,relevant,relevant_share")
    assert '"hiring ""SRE""",yes,10,5,50%' in text


def test_preview_prints_the_searched_query_and_url(monkeypatch):
    from engine.core.config import Config

    monkeypatch.setattr(Config, "load", classmethod(lambda cls, profile=None: None))
    monkeypatch.setattr(Config, "LINKEDIN_SEARCH_QUERIES", ["kubernetes", "kubernetes", '"sre" OR devops'])
    monkeypatch.setattr(Config, "LINKEDIN_SMART_PARTS", ("seekers",))
    monkeypatch.setattr(Config, "LINKEDIN_SORT", "latest")
    monkeypatch.setattr(Config, "LINKEDIN_CONTENT_TYPE", "")
    monkeypatch.setattr(Config, "LINKEDIN_SCRAPE_DAYS", 1)
    out = lr.run_preview_search(SimpleNamespace(profile=None))
    assert [o["query"] for o in out] == ["kubernetes", '"sre" OR devops']
    assert out[0]["searched"] == 'kubernetes NOT ("open to work" OR opentowork)'
    assert "past-24h" in out[0]["url"] and out[1]["searched"] == '"sre" OR devops'


# ── the scraper records which query found each post ──────────────────────────
def test_extracted_emails_keep_the_query():
    from personal.linkedin.scraper.email_extractor import extract_emails_from_posts

    [rec] = extract_emails_from_posts([{"post_text": "Hiring SRE, mail jobs@acme.dev", "search_query": "sre"}])
    assert rec["search_query"] == "sre"


def test_cli_flags():
    from engine import cli

    assert cli.parse_args(["--query-report"]).query_report
    assert cli.parse_args(["--preview-search", "--profile", "x"]).preview_search
