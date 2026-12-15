"""
LINKEDIN_INCREMENTAL (on by default): each query searches only the period since its last search, and posts already
saved are skipped while scrolling. No LinkedIn; the database test uses a throwaway MongoDB (skipped without one).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.linkedin.incremental import content_hash, date_filter_since, is_known, known_window_days, post_keys
from personal.linkedin.scraper import linkedin_scraper as ls

NOW = datetime(2026, 12, 8, 12, 0)


# ── which date filter ────────────────────────────────────────────────────────
@pytest.mark.parametrize("ago,configured,expected", [
    (None, "past-month", "past-month"),                 # never searched → your setting
    (timedelta(hours=20), "past-month", "past-24h"),    # daily run
    (timedelta(hours=23, minutes=30), "past-month", "past-week"),   # too close to 24 h with the safety margin
    (timedelta(days=3), "past-month", "past-week"),     # skipped a few days → nothing missed
    (timedelta(days=10), "past-month", "past-month"),
    (timedelta(hours=20), "past-week", "past-24h"),
    (timedelta(days=3), "past-week", "past-week"),
    (timedelta(days=40), "past-week", "past-week"),     # never wider than your setting
    (timedelta(hours=2), "past-24h", "past-24h"),
])
def test_date_filter_since_last_search(ago, configured, expected):
    assert date_filter_since(None if ago is None else NOW - ago, configured, NOW) == expected


def test_saved_posts_are_loaded_a_little_beyond_the_window():
    assert known_window_days("past-month") == 32 and known_window_days("past-week") == 9


BODY = "🚀 We're Hiring: Site Reliability Engineer\nShare your CV to jobs@acme.dev"


@pytest.mark.parametrize("first,later", [
    # the same post seen twice, as stored in real runs: only LinkedIn's labels around it changed
    (f"Alex Rivera\n• 2nd\nHiring for USA\n15m •\n{BODY}", f"Alex Rivera\n• 2nd\nHiring for USA\n16m •\n{BODY}"),
    (f"Sam Lee\n• 2nd\nTA specialist\n1h • Edited •\n{BODY}", f"Sam Lee\n• 1st\nTA specialist\n2d • Edited\n{BODY}"),
    (f"Priya N\n• 3rd+\nRecruiter\n3h\nFollow\n{BODY}", f"Priya N\n• 3rd+\nRecruiter\nOct 2\nFollow\n{BODY}"),
    (f"Example Staffing Group\nJane Doe • 3rd+\n23h •\nJoin\n{BODY}", f"Example Staffing Group\nJane Doe • 2nd\n1d •\nJoin\n{BODY}"),
    (f"Example Jobs Group 64,855 members\nnow •\n{BODY}\n1\n\u200b\n\u200b",
     f"Example Jobs Group 65,974 members\n1w •\n{BODY}\n12\n3 comments"),
])
def test_the_same_post_keeps_its_fingerprint_as_it_ages(first, later):
    assert content_hash(first) == content_hash(later) != ""


def test_different_posts_keep_different_fingerprints():
    header = "Example Corp Careers\n• 3rd+\n" + "Talent Acquisition | Hiring for cloud, DevOps and SRE teams | " * 6 + "\n2d •\n"
    first = header + "Interested candidates: please share your updated CV to recruiter.one@example.com"
    second = header + "Interested candidates: please share your updated CV to recruiter.two@example.com"
    assert content_hash(first) != content_hash(second)          # one template, two recruiters: both are read
    assert content_hash("Hiring SRE in Pune") != content_hash("Hiring SRE in Pune, 5 years")
    assert content_hash("   ") == "" and content_hash("15m •\n3") == ""


def test_text_that_merely_looks_like_a_label_stays():
    assert content_hash("Raised $5m •\nHiring SRE") != content_hash("Raised $9m •\nHiring SRE")   # "$5m" isn't an age


def test_a_post_is_known_by_its_link_or_its_text():
    known = set(post_keys("https://li/1", "Hiring SRE, mail jobs@acme.dev"))
    assert is_known("https://li/1", "edited text", known)
    assert is_known("https://li/repost", "hiring sre, mail jobs@acme.dev", known)     # same text, other link
    assert not is_known("https://li/2", "Hiring QA, mail qa@acme.dev", known)


# ── the scroll loop ──────────────────────────────────────────────────────────
class ScrollPage:
    url = "https://www.linkedin.com/search/results/content/"

    def __init__(self, batches):
        self.batches, self.extractions = list(batches), 0

    def wait_for_selector(self, *a, **k):
        return None

    def query_selector(self, selector):
        return None

    def evaluate(self, script, *a):
        if "actionBtns" in script:                      # the card extraction, once per scroll
            self.extractions += 1
            return self.batches.pop(0) if self.batches else []
        return None


def _card(n, text=None):
    return {"name": "Recruiter", "profile_url": "", "company": "", "post_url": f"https://li/{n}",
            "text": text or f"Hiring DevOps engineer number {n}, mail hr{n}@acme.dev"}


@pytest.fixture
def scroll(monkeypatch):
    urls = []
    monkeypatch.setattr(ls, "_navigate_like_human", lambda page, url: urls.append(url) or True)
    for name in ("human_pause", "human_scroll", "random_idle_behaviour", "_sleep"):
        monkeypatch.setattr(ls, name, lambda *a, **k: None)
    monkeypatch.setattr(ls, "_load_more_results", lambda *a, **k: "grew")    # every scroll brings a new batch
    for attr, value in (("LINKEDIN_SORT", ""), ("LINKEDIN_SMART_PARTS", ()), ("LINKEDIN_CONTENT_TYPE", ""),
                        ("LINKEDIN_SCRAPE_DAYS", 30), ("MAX_POSTS_PER_SEARCH", 50), ("SCROLL_PAUSE_TIME", 1.0)):
        monkeypatch.setattr(ls.Config, attr, value)
    return urls


def test_posts_you_have_take_no_place_in_the_50(scroll, monkeypatch):
    monkeypatch.setattr(ls.Config, "MAX_POSTS_PER_SEARCH", 3)
    repost_text = "We are hiring a Site Reliability Engineer, mail sre@acme.dev"
    known = {"https://li/k1", "hash:" + content_hash(ls._clean_post_text(repost_text))}
    page = ScrollPage([[_card("k1"), _card("n1"), _card("repost", repost_text)],
                       [_card("n2"), _card("n3"), _card("n4")]])
    posts = ls.scrape_posts_for_hashtag(page, "#devops", date_filter="past-24h", known=known)
    assert [p["post_url"][-2:] for p in posts] == ["n1", "n2", "n3"]
    assert "past-24h" in scroll[0]


def test_without_incremental_the_old_behaviour_stays(scroll, monkeypatch):
    monkeypatch.setattr(ls.Config, "MAX_POSTS_PER_SEARCH", 3)
    page = ScrollPage([[_card("k1"), _card("n1"), _card("n2")]])
    posts = ls.scrape_posts_for_hashtag(page, "#devops")
    assert [p["post_url"][-2:] for p in posts] == ["k1", "n1", "n2"]
    assert "past-month" in scroll[0]                    # LINKEDIN_SCRAPE_DAYS=30


@pytest.mark.parametrize("sort,scrolls", [("", 5), ("latest", 3)])
def test_scrolls_with_only_posts_you_have_end_the_query(scroll, monkeypatch, sort, scrolls):
    monkeypatch.setattr(ls.Config, "LINKEDIN_SORT", sort)
    page = ScrollPage([[_card("k1"), _card("k2")]])
    assert ls.scrape_posts_for_hashtag(page, "#devops", known={"https://li/k1", "https://li/k2"}) == []
    assert page.extractions == scrolls                  # newest first: older ones below were all seen


def test_each_query_gets_its_own_date_and_later_queries_skip_what_earlier_ones_saved(monkeypatch):
    monkeypatch.setattr(ls.Config, "LINKEDIN_HASHTAGS", ["#a", "#b"])
    monkeypatch.setattr(ls.Config, "LINKEDIN_BLOCK_MEDIA", False)
    monkeypatch.setattr(ls.time, "sleep", lambda s: None)
    monkeypatch.setattr(ls, "human_scroll", lambda *a, **k: None)
    calls = []

    def scrape(page, q, date_filter="", known=None):
        calls.append((q, date_filter, set(known)))
        return [{"post_url": f"https://li/{q}", "post_text": f"Hiring for {q} role, mail a@b.dev"}]

    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", scrape)
    known = {"old"}
    ls.run_scraper(object(), on_batch=lambda posts: None, known=known,
                   date_filter_for=lambda q: "past-24h" if q == "#a" else "past-month")
    assert [(q, f) for q, f, _ in calls] == [("#a", "past-24h"), ("#b", "past-month")]
    assert "https://li/#a" not in calls[0][2] and "https://li/#a" in calls[1][2]


# ── main.py: options, fallback, --rescrape ───────────────────────────────────
class DB:
    def __init__(self, last=None, known=None, fail=False):
        self.last, self.known, self.fail, self.days = last or {}, known or set(), fail, None

    @staticmethod
    def query_key(q):
        return " ".join(q.lower().split())

    def last_searched(self):
        if self.fail:
            from pymongo.errors import PyMongoError
            raise PyMongoError("down")
        return self.last

    def known_post_keys(self, days):
        self.days = days
        return self.known


@pytest.fixture
def cfg(monkeypatch):
    import personal.linkedin.main as main

    monkeypatch.setattr(main.Config, "LINKEDIN_INCREMENTAL", True)
    monkeypatch.setattr(main.Config, "LINKEDIN_SCRAPE_DAYS", 30)
    monkeypatch.setattr(main.Config, "LINKEDIN_HASHTAGS", ["#DevOps  #hiring", "#sre"])
    return main


def test_options_from_the_last_searches(cfg):
    from personal.linkedin.database.mongo_handler import _utcnow

    db = DB(last={"#devops #hiring": _utcnow() - timedelta(hours=20)}, known={"https://li/1"})
    opts = cfg.incremental_options(db)
    assert opts["date_filter_for"]("#DevOps  #hiring") == "past-24h"
    assert opts["date_filter_for"]("#sre") == "past-month"          # never searched
    assert opts["known"] is db.known and db.days == 32


def test_the_gap_is_measured_when_each_query_is_searched(cfg, monkeypatch, capsys):
    import personal.linkedin.database.mongo_handler as mh

    clock = [NOW]
    monkeypatch.setattr(mh, "_utcnow", lambda: clock[0])
    db = DB(last={"#sre": NOW - timedelta(hours=20)}, known={"https://li/1", "hash:a", "hash:b"})
    opts = cfg.incremental_options(db)
    assert "2 posts you already saved" in capsys.readouterr().out    # posts, not keys (a link + a hash each)
    assert opts["date_filter_for"]("#sre") == "past-24h"
    clock[0] += timedelta(hours=4)                                    # a long run reaches #sre 4 hours later
    assert opts["date_filter_for"]("#sre") == "past-week"            # 24 h would now miss the first hour


def test_off_or_database_trouble_means_the_full_search(cfg, monkeypatch):
    assert cfg.incremental_options(DB(fail=True)) == {}
    monkeypatch.setattr(cfg.Config, "LINKEDIN_INCREMENTAL", False)
    assert cfg.incremental_options(DB()) == {}


def test_rescrape_turns_it_off(cfg, monkeypatch):
    seen = {}
    for attr in ("LINKEDIN_QUERY_COOLDOWN_HOURS", "SCRAPE_MODE", "DRY_RUN"):
        monkeypatch.setattr(cfg.Config, attr, getattr(cfg.Config, attr))
    monkeypatch.setattr(cfg, "run_pipeline", lambda scrape_only=False: seen.update(
        incremental=cfg.Config.LINKEDIN_INCREMENTAL, cooldown=cfg.Config.LINKEDIN_QUERY_COOLDOWN_HOURS))
    args = SimpleNamespace(profile=None, status=False, test_smtp=False, dry_run=False, rescrape=True,
                           kubernetes=False, email_only=False, scrape=False, scrape_only=True)
    cfg.run(args)
    assert seen == {"incremental": False, "cooldown": 0}


# ── the database: who saw a post, what counts as "already have" ──────────────
def test_known_posts_on_real_mongodb(monkeypatch):
    import os
    import uuid

    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from engine.core.config import Config
    from personal.linkedin.database.mongo_handler import MongoHandler, _utcnow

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
    monkeypatch.setattr(Config, "PROFILE_NAME", "default")
    monkeypatch.setattr(Config, "KUBERNETES_MODE", False)
    db = MongoHandler()
    try:
        # posts saved before this version have no seen_by: who saved them is unknown, so they are read once more
        old = {"post_url": "https://li/old", "post_text": "Older post about a DevOps opening"}
        db.posts.insert_one({**old, "scraped_at": _utcnow()})
        assert "https://li/old" not in db.known_post_keys(32)
        assert db.save_post(old) is False                               # found again → now it's yours
        assert "https://li/old" in db.known_post_keys(32)

        p1 ={"post_url": "https://li/1", "post_text": "Hiring SRE, mail jobs@acme.dev"}
        assert db.save_post(p1)
        assert {"https://li/1", "hash:" + content_hash(p1["post_text"])} <= db.known_post_keys(32)
        # another track sharing this database still reads it with its own filters until it saved it itself
        monkeypatch.setattr(Config, "PROFILE_NAME", "other")
        assert "https://li/1" not in db.known_post_keys(32)
        assert db.save_post(p1) is False
        assert "https://li/1" in db.known_post_keys(32)
        assert sorted(db.posts.find_one({"post_url": "https://li/1"})["seen_by"]) == ["default", "other"]
        # a repost of the same text under another link is the same post
        assert db.save_post({"post_url": "https://li/repost", "post_text": p1["post_text"]}) is False

        assert "https://li/old" not in db.known_post_keys(32)           # only "default" found that one
        db.mark_query_done("#sre", 1)
        assert set(db.last_searched()) == {"#sre"}
        monkeypatch.setattr(Config, "PROFILE_NAME", "default")
        assert db.last_searched() == {}                                 # each profile has its own history
        db.posts.update_one({"post_url": "https://li/1"}, {"$set": {"scraped_at": _utcnow() - timedelta(days=40)}})
        assert "https://li/1" not in db.known_post_keys(32)             # too old to show up in the window
    finally:
        db.client.drop_database(name)
        db.close()


def test_rescrape_reads_only_the_top_posts(cfg, monkeypatch):
    for attr in ("LINKEDIN_QUERY_COOLDOWN_HOURS", "LINKEDIN_INCREMENTAL", "SCRAPE_MODE", "DRY_RUN",
                 "MAX_POSTS_PER_SEARCH", "LINKEDIN_RESCRAPE_MAX_POSTS"):
        monkeypatch.setattr(cfg.Config, attr, getattr(cfg.Config, attr))
    monkeypatch.setattr(cfg, "run_pipeline", lambda scrape_only=False: None)
    base = {"profile": None, "status": False, "test_smtp": False, "dry_run": False,
                "kubernetes": False, "email_only": False, "scrape": False, "scrape_only": True}
    cfg.Config.MAX_POSTS_PER_SEARCH, cfg.Config.LINKEDIN_RESCRAPE_MAX_POSTS = 50, 10
    for value, expected in ((True, 10), (0, 10), (5, 5), (80, 50)):   # bare flag, --rescrape 5, never above max
        cfg.Config.MAX_POSTS_PER_SEARCH = 50
        cfg.run(SimpleNamespace(rescrape=value, **base))
        assert expected == cfg.Config.MAX_POSTS_PER_SEARCH
    cfg.Config.MAX_POSTS_PER_SEARCH = 50
    cfg.run(SimpleNamespace(rescrape=None, **base))                      # no flag: untouched
    assert cfg.Config.MAX_POSTS_PER_SEARCH == 50
