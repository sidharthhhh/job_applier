"""
X Radar, Phase 3: domain packs → searches, the prefilter, and the --x-radar command (no browser, no network:
the X bot is replaced by a fake; the store test uses a throwaway MongoDB and is skipped without one).
"""

import os
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.core.config import Config
from engine.radar import domains as dm
from engine.radar import prefilter as pf


@pytest.fixture
def settings(monkeypatch):
    """X_* settings for the test (everything else at its default)."""
    vals: dict[str, str] = {}
    monkeypatch.setattr(Config, "setting", classmethod(lambda cls, key, default="": vals.get(key, default)))
    monkeypatch.setattr(Config, "profile_setting", classmethod(lambda cls, key, default="": vals.get(key, default)))
    monkeypatch.setattr(Config, "PROFILE_NAME", "test")
    yield vals
    vals.clear()
    from personal.x.config import XConfig
    XConfig.load()                                        # back to the defaults for later tests


# ── domain packs ────────────────────────────────────────────────
def test_every_pack_and_intent_is_complete():
    data = dm.load_packs()
    assert set(dm.DEFAULT_DOMAINS) <= set(data["packs"])
    for name, pack in data["packs"].items():
        for key in ("label", "terms", "roles", "keywords", "people"):
            assert pack.get(key), (name, key)
    assert sum(i["weight"] for i in data["intents"].values()) == 100
    assert data["intents"]["hiring"]["weight"] == 50


def test_every_search_fits_x_and_skips_replies_and_reposts():
    searches = dm.post_searches(dm.pack_names(), dm.intent_names())
    assert len(searches) == len(dm.pack_names()) * len(dm.intent_names())
    for s in searches:
        assert len(s.query) <= dm.MAX_QUERY_CHARS and s.query.endswith("lang:en -filter:replies -filter:retweets")
        assert s.query.count("(") == s.query.count(")")
    hiring = next(s for s in searches if s.domain == "cloud_devops_infra" and s.intent == "hiring")
    assert '"we\'re hiring"' in hiring.query and '"platform engineer"' in hiring.query
    assert hiring.url.startswith("https://x.com/search?q=") and hiring.url.endswith("&f=live")


def test_a_long_query_is_cut_to_fit():
    pack = {"terms": ["x"], "roles": [f'"role number {i}"' for i in range(60)]}
    intent = {"template": "({words}) ({roles})", "words": ["hiring"]}
    q = dm.build_query(pack, intent, "lang:en")
    assert len(q) <= dm.MAX_QUERY_CHARS and q.startswith("(hiring) (") and q.endswith(") lang:en")


def test_unknown_names_are_reported():
    good, bad = dm.resolve(["AI-ML", "cloud devops infra", "kubernets"], dm.pack_names(), "domain")
    assert good == ["ai_ml", "cloud_devops_infra"] and bad == ["kubernets"]


def test_people_searches_take_turns_across_packs():
    people = dm.people_searches(["cloud_devops_infra", "ai_ml"], custom=["hiring manager devops"])
    assert people[0] == dm.Search("people", "hiring manager devops", "", "custom")
    assert [s.domain for s in people[1:4]] == ["cloud_devops_infra", "ai_ml", "cloud_devops_infra"]


def test_order_follows_the_intent_weights_and_oldest_first():
    searches = [dm.Search("latest", f"{i}-{n}", "d", i) for i in dm.intent_names() for n in range(10)]
    searches.insert(7, dm.Search("latest", "mine", "", "custom"))
    first = dm.order_searches(searches)[:11]
    assert first[0].query == "mine"
    counts = {i: sum(1 for s in first[1:] if s.intent == i) for i in dm.intent_names()}
    assert counts == {"hiring": 5, "looking_for": 2, "launch": 1, "funding": 1, "problem": 1}
    now = datetime(2026, 12, 15)
    last = {"hiring-0": now, "hiring-1": now - timedelta(days=2)}            # hiring-2.. never ran
    hiring = [s.query for s in dm.order_searches(searches, last) if s.intent == "hiring"]
    assert hiring[:2] == ["hiring-2", "hiring-3"] and hiring[-2:] == ["hiring-1", "hiring-0"]


def test_topics_match_whole_words():
    idx = dm.keyword_index()
    assert "cloud_devops_infra" in dm.topics_of("We run Kubernetes. Hiring!", idx)
    assert "cloud_devops_infra" in dm.topics_of("own our ci/cd and aws/", idx)
    assert "ai_agents_llm" in dm.topics_of("Building RAG pipelines", idx)
    assert "ai_agents_llm" not in dm.topics_of("Cheap storage and fragrance", idx)


# ── the prefilter ───────────────────────────────────────────────
GOOD = "We're hiring a platform engineer to run our Kubernetes clusters on AWS. Remote, India friendly."


def one(text, seen=None, intent="hiring", domains=None, **extra):
    return pf.mark([{"post_id": "1", "text": text, **extra}], set() if seen is None else seen,
                   domains=domains, intent=intent)[0]


@pytest.mark.parametrize("text, reason", [
    ("Huge GIVEAWAY! Follow & RT to win, kubernetes devs welcome to join", "spam"),
    ("Airdrop live for devops builders, claim now on our kubernetes chain", "spam"),
    ("Earn $500 daily working from home, no experience, devops friends", "spam"),
    ("Hiring devops " + " ".join(f"#tag{i}" for i in range(9)), "hashtag stuffing"),
    ("Hiring devops engineers " + " ".join(f"@user{i}" for i in range(9)), "mass mentions"),
    ("#hiring #devops https://t.co/abc", "too little text"),
    ("We're hiring a pastry chef for our bakery in town, apply in person today", "none of your fields"),
])
def test_prefilter_drops(text, reason):
    post = one(text)
    assert post["prefilter"]["keep"] is False and reason in post["prefilter"]["reason"]


def test_prefilter_keeps_a_real_post_and_tags_it():
    post = one(GOOD)
    assert post["prefilter"] == {"keep": True, "reason": ""}
    assert post["topics"] == ["cloud_devops_infra"] and len(post["text_hash"]) == 40


def test_same_text_posted_again_is_dropped():
    seen: set[str] = set()
    a = one(GOOD + " https://t.co/one @acme #devops", seen)
    b = one("  " + GOOD.upper() + "!! https://t.co/two @other ", seen)       # same words, other links/case
    assert a["prefilter"]["keep"] and not b["prefilter"]["keep"]
    assert b["prefilter"]["reason"] == "same text as another post" and a["text_hash"] == b["text_hash"]


def test_your_own_searches_need_no_field_word_and_fields_follow_your_domains():
    assert one("We're hiring a pastry chef for our bakery in town, apply today", intent="custom")["prefilter"]["keep"]
    llm = "We're hiring an engineer to build RAG pipelines and AI agents for our customers"
    assert one(llm, domains=["ai_agents_llm"])["prefilter"]["keep"]
    assert not one(llm, domains=["fintech"])["prefilter"]["keep"]


# ── the run: tags, slots, prefilter before saving ───────────────
class FakeStore:
    def __init__(self):
        self.saved, self.people, self.usage = [], [], 0

    def recently_searched(self, hours): return set()
    def usage_today(self): return {"read": self.usage}
    def known_post_ids(self): return set()
    def known_handles(self): return set()
    def search_state(self, tab, query): return {}
    def add_usage(self, read=0, searches=0): self.usage += read
    def mark_search(self, *a): pass

    def save_posts(self, posts, query, tags=None):
        self.saved.append((query, tags, [dict(p) for p in posts]))
        return len(posts)

    def save_people(self, people, query, tags=None):
        self.people.append((query, tags))
        return len(people)


def reader_with(texts):
    from personal.x.scraper.x_scraper import SearchResult

    def reader(page, query, tab="latest", limit=25, **kw):
        if tab == "people":
            return SearchResult(query, tab, items=[{"handle": f"p_{query[:3]}"}], read=1)
        items = [{"post_id": f"{query}-{i}", "text": t} for i, t in enumerate(texts)]
        return SearchResult(query, tab, items=items, read=len(items))
    return reader


def test_run_tags_posts_marks_them_and_keeps_people_slots(settings):
    from personal.x.config import XConfig
    from personal.x.main import run_searches
    XConfig.load()
    store = FakeStore()
    seen: set[str] = set()
    searches = [dm.Search("latest", f"post {i}", "cloud_devops_infra", "hiring").as_run_item() for i in range(12)]
    searches += [dm.Search("people", f"people {i}", "ai_ml", "people").as_run_item() for i in range(5)]
    s = run_searches(None, searches, store, reader=reader_with([GOOD, "Airdrop! follow & rt kubernetes fam"]),
                     max_per_tab={"latest": 8, "people": 2},
                     prepare=lambda items, tags: pf.mark(items, seen, intent=tags.get("intent", "")))
    assert len(store.saved) == 8 and len(store.people) == 2 and s.searched == 10
    _query, tags, posts = store.saved[0]
    assert tags == {"domain": "cloud_devops_infra", "intent": "hiring"}
    assert [p["prefilter"]["keep"] for p in posts] == [True, False]
    assert not store.saved[1][2][0]["prefilter"]["keep"]                  # same text as search 1's post


def test_x_radar_command_builds_and_runs_the_searches(settings, monkeypatch):
    import personal.x.database.mongo_handler as mh
    import personal.x.main as xm
    settings.update({"X_SEARCH_QUERIES": "hiring sre bengaluru; devops contract", "X_DOMAINS": "cloud_devops_infra,typo",
                     "X_SEARCH_MODE": "packs"})                            # your searches + the field packs

    class Store:
        def __init__(self): pass
        def last_runs(self): return {}
        def known_text_hashes(self): return set()
        def close(self): pass

    got = {}

    def fake_run(searches, rescrape=None, max_per_tab=None, prepare=None, after=None):
        got.update(searches=searches, rescrape=rescrape, slots=max_per_tab,
                   marked=prepare([{"post_id": "1", "text": GOOD}], {"intent": "hiring"}))
        return xm.RunSummary(searched=1)

    monkeypatch.setattr(mh, "XStore", Store)
    monkeypatch.setattr(xm, "run", fake_run)
    monkeypatch.setattr(xm, "analyse_saved", lambda **k: {})              # Phase 4's AI step: tested on its own
    monkeypatch.setattr(xm, "extract_saved", lambda **k: {})              # Phase 5: tested on its own
    monkeypatch.setattr(xm, "enrich_saved", lambda **k: {})               # Phase 6: tested on its own
    monkeypatch.setattr(xm, "score_saved", lambda **k: {})                # Phase 7: tested on its own
    monkeypatch.setattr(xm, "handoff_saved", lambda **k: {})              # Phase 8: tested on its own
    monkeypatch.setattr(xm, "drop_old_text", lambda: 0)                   # Phase 10: tested on its own
    xm.run_x_radar(SimpleNamespace(jobs=False, people=False, rescrape=True, preview_search=False, status=False))
    queries = [s[1] for s in got["searches"]]
    assert queries[:2] == ["hiring sre bengaluru", "devops contract"]
    assert {s[2]["domain"] for s in got["searches"]} == {"", "cloud_devops_infra"}       # the typo is skipped
    assert got["slots"] == {"latest": 8, "people": 2} and got["rescrape"] is True
    assert got["marked"][0]["prefilter"]["keep"] is True

    xm.run_x_radar(SimpleNamespace(jobs=True, people=False, rescrape=None, preview_search=False, status=False))
    assert {s[2]["intent"] for s in got["searches"]} == {"custom", "hiring"} and got["slots"]["people"] == 0
    xm.run_x_radar(SimpleNamespace(jobs=False, people=True, rescrape=None, preview_search=False, status=False))
    assert {s[0] for s in got["searches"]} == {"people"} and got["slots"] == {"latest": 0, "people": 10}


def test_preview_opens_nothing(settings, monkeypatch):
    import personal.x.main as xm
    monkeypatch.setattr(xm, "run", lambda *a, **k: pytest.fail("preview must not run searches"))
    ordered = xm.preview(SimpleNamespace(jobs=False, people=False))
    assert len(ordered) == 15 + 10 and ordered[0].intent == "hiring"


def test_cli_routes_x_radar(monkeypatch):
    from engine import cli
    args = cli.parse_args(["--x-radar", "--jobs", "--profile", "me"])
    assert args.x_radar and args.jobs and not args.people
    with pytest.raises(SystemExit) as e:
        cli._route(cli.parse_args(["--people"]))
    assert e.value.code == 2
    with pytest.raises(SystemExit) as e:
        cli._route(cli.parse_args(["--x-radar", "--naukri"]))
    assert e.value.code == 2
    called = []
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr("personal.x.main.preview", lambda args: called.append("preview"))
    with pytest.raises(SystemExit) as e:
        cli._route(cli.parse_args(["--x-radar", "--preview-search"]))
    assert e.value.code == 0 and called == ["preview"]


# ── the store additions, on a real (throwaway) MongoDB ──────────
def test_store_tags_hashes_and_breakdown(monkeypatch):
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from personal.x.database.mongo_handler import XStore, search_key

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
    store = XStore()
    try:
        kept = pf.mark([{"post_id": "1", "text": GOOD}], set(), intent="hiring")
        dropped = pf.mark([{"post_id": "2", "text": "Giveaway! follow & rt, kubernetes fans"}], set(), intent="hiring")
        store.save_posts(kept + dropped, "q1", {"domain": "cloud_devops_infra", "intent": "hiring"})
        store.save_posts(kept, "q2", {"domain": "ai_ml", "intent": "launch"})
        doc = store.posts.find_one({"post_id": "1"})
        assert sorted(doc["domains"]) == ["ai_ml", "cloud_devops_infra"] and sorted(doc["intents"]) == ["hiring", "launch"]
        assert store.known_text_hashes() == {kept[0]["text_hash"]}
        store.save_people([{"handle": "jane"}], "devops founder", {"domain": "cloud_devops_infra", "intent": "people"})
        assert store.people.find_one({"handle_lc": "jane"})["domains"] == ["cloud_devops_infra"]
        store.mark_search("latest", "q1", 5, 2, 2)
        assert set(store.last_runs()) == {search_key("latest", "q1")}
        br = store.breakdown()
        assert (br["kept"], br["dropped"]) == (1, 1) and "spam" in next(iter(br["reasons"]))
        assert br["topics"] == {"cloud_devops_infra": 2} and br["intents"] == {"hiring": 2, "launch": 1}
    finally:
        store.client.drop_database(name)
        store.close()
