"""
tests/test_x_improvements.py
Hermetic tests for X Radar improvements:
  1. Profile-first role_searches() when X_DOMAINS is unset
  2. GraphQL SearchTimeline tweet extraction & DOM enrichment (_merge_graphql)
  3. Post-run show_top_discoveries() screen summary + CSV export
  4. analyse_saved(store=...) reusing an existing store without closing it
  5. handoff_saved() actionable --gmail-drafts hint with profile & preview
"""

from __future__ import annotations

import csv
import logging
from types import SimpleNamespace

import engine.core.paths as paths
from engine.core.config import Config
from engine.radar import collect
from engine.radar import domains as dm
from personal.x import main as x_main
from personal.x import views as x_views
from personal.x.scraper.x_scraper import _merge_graphql, extract_graphql_tweets


def test_role_searches_derived_ahead_of_default_domains(monkeypatch):
    def fake_prof(cls, k, d=""):
        if k == "YOUR_ROLE":
            return "Business Analyst"
        if k == "TARGET_ROLE_KEYWORDS":
            return "sql, power bi, customer support"
        return d

    monkeypatch.setattr(Config, "profile_setting", classmethod(fake_prof))
    monkeypatch.setattr(Config, "role_terms", classmethod(lambda cls: ["Business Analyst", "Customer Support"]))
    cfg = SimpleNamespace(DOMAINS=[], INTENTS=["hiring"], SEARCH_QUERIES=[], PEOPLE_QUERIES=[],
                          KEYWORDS=[], HASHTAGS=[])
    posts, _, warnings = collect.plan_searches(cfg, jobs=True, people=False)
    assert warnings == []
    ordered = dm.order_searches(posts)
    assert [s.intent for s in ordered[:5]] == ["custom"] * 5                # one role / keyword per search
    assert ordered[0].query.startswith('hiring "Business Analyst" ')
    assert ordered[1].query.startswith('hiring "Customer Support" ')
    assert ordered[2].query.startswith("sql ") and " OR " not in ordered[2].query
    assert any(s.domain in dm.DEFAULT_DOMAINS for s in ordered[5:])


def test_one_off_keyword_search_cli():
    args = SimpleNamespace(keywords="devops, site reliability, #kubernetes", hashtags="")
    searches = collect.one_off(args)
    assert len(searches) == 3                                              # one key per search
    assert {s.tab for s in searches} == {"latest"} and {s.intent for s in searches} == {"custom"}
    assert [s.query.split(" lang:")[0] for s in searches] == ["devops", '"site reliability"', "#kubernetes"]


def test_extract_graphql_tweets_and_merge_replaces_tco_and_truncation():
    payload = {
        "data": {"search_by_raw_query": {"search_timeline": {"timeline": {"instructions": [{"entries": [
            {"content": {"itemContent": {"tweet_results": {"result": {
                "__typename": "Tweet",
                "rest_id": "1900000000000000123",
                "legacy": {
                    "full_text": "Short text https://t.co/abc",
                    "created_at": "Mon Dec 15 10:00:00 +0000 2026",
                    "entities": {"urls": [{"url": "https://t.co/abc", "expanded_url": "https://jobs.lever.co/acme/1",
                                           "display_url": "jobs.lever.co/acme/1"}]},
                },
                "note_tweet": {"note_tweet_results": {"result": {
                    "text": "Full long-form hiring post for DevOps Engineer with full details https://t.co/abc",
                    "entity_set": {"urls": []},
                }}},
            }}}}}
        ]}]}}}}
    }
    gql = extract_graphql_tweets(payload)
    assert "1900000000000000123" in gql
    dom_rec = {
        "post_id": "1900000000000000123",
        "text": "Full long-form hiring post...",
        "created_at": "",
        "links": [{"url": "https://t.co/abc", "shown": "jobs.lever.co/acme/1"}],
    }
    merged = _merge_graphql(dom_rec, gql["1900000000000000123"])
    assert "DevOps Engineer with full details" in merged["text"]
    assert merged["created_at"] == "2026-12-15T10:00:00Z"
    assert merged["links"] == [{"url": "https://jobs.lever.co/acme/1", "shown": "jobs.lever.co/acme/1"}]


def test_show_top_discoveries_prints_and_writes_csv(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(paths, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(Config, "PROFILE_NAME", "analyst")

    class FakeStore:
        def in_bucket(self, bucket, limit):
            if bucket != "act_now":
                return []
            return [{
                "post_id": "101",
                "post_url": "https://x.com/acme/status/101",
                "bucket": "act_now",
                "author": {"handle": "acme", "name": "Acme Hiring"},
                "analysis": {"hiring_class": "confirmed_opening", "job": {"title": "Data Analyst"},
                             "author": {"company_name": "Acme"}},
                "scores": {"priority": 88},
                "extracted": {
                    "emails": [{"email": "jobs@example.com", "status": "public_verified"}],
                    "phones": [{"e164": "+919876543210"}],
                    "links": [{"url": "https://boards.greenhouse.io/acme/jobs/1", "dead": False}],
                },
            }]

        def close(self):
            pass

    with caplog.at_level(logging.INFO):
        res = x_views.show_top_discoveries(limit=5, out_dir=tmp_path / "exports", store=FakeStore())

    assert res["shown"] == 1
    assert res["csv"].is_file()
    assert res["csv"].name == "x_radar_analyst_leads.csv"
    with open(res["csv"], newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert "Data Analyst" in caplog.text
    assert "jobs@example.com" in caplog.text
    assert "+919876543210" in caplog.text


def test_analyse_saved_reuses_passed_store():
    closed = []

    class FakeStore:
        def posts_to_analyse(self, limit, again=False):
            return []

        def close(self):
            closed.append(True)

    assert x_main.analyse_saved(store=FakeStore()) == {}
    assert closed == []


def test_post_approved_does_not_sleep_after_failed_reply(monkeypatch):
    from contextlib import contextmanager

    from personal.x import engage as x_engage

    waits: list[float] = []
    calls: list[str] = []

    class FakeStore:
        def __init__(self):
            self.updated = []

        def posted_authors(self, days):
            return set()

        def replies(self, statuses):
            return [
                {"post_id": "1", "post_url": "https://x.com/a/status/1", "text": "Reply 1", "author_lc": "a",
                 "post_created_at": "2099-01-01T00:00:00Z"},
                {"post_id": "2", "post_url": "https://x.com/b/status/2", "text": "Reply 2", "author_lc": "b",
                 "post_created_at": "2099-01-01T00:00:00Z"},
            ]

        def replies_posted_since(self, hours):
            return 0

        def set_setting(self, *a, **k):
            pass

        def reply_times(self):
            return None, None

        def set_reply(self, pid, **fields):
            self.updated.append((pid, fields.get("status")))

    @contextmanager
    def fake_browser():
        def post(url, text):
            calls.append(url)
            if url.endswith("/1"):
                return {"status": "failed", "error": "not found"}
            return {"status": "posted", "comment_url": "https://x.com/me/status/99"}
        yield post, "me"

    cfg = SimpleNamespace(ENGAGE_AUTHOR_DAYS=30, ENGAGE_MAX_AGE_HOURS=48.0, COMMENTS_PER_DAY=5,
                          COMMENT_GAP_MIN=20.0, COMMENT_GAP_MAX=60.0)
    monkeypatch.setattr("engine.radar.engage.age_hours", lambda *a, **k: 1.0)
    stats = x_engage.post_approved(FakeStore(), cfg, browser=fake_browser, sleep=waits.append)
    assert stats == {"posted": 1, "failed": 1, "expired": 0, "waiting": 0}
    assert len(calls) == 2
    assert waits == []
