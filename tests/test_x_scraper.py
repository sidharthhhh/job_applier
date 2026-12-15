"""
X Radar, Phase 2: reading X searches. Headless Chromium against made-up local copies of x.com search pages that
load more posts as you scroll (never fetched). Post and person cards, reposts/ads skipped, stop at saved posts,
caps, cooldown, --rescrape, and a check page / rate limit / markup change stopping the run.
"""

import os
import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from engine.core.config import Config
from personal.x.config import XConfig
from personal.x.scraper import x_scraper as xs

NAV = '<nav><a data-testid="AppTabBar_Home_Link" href="/home">Home</a></nav>'
BASE_ID = 1_870_000_000_000_000_000


def post(n, handle="acme_cloud", name="Acme Cloud", text="We're hiring a DevOps engineer", links="", social="",
         when="2026-12-14T10:00:00.000Z", quote=""):
    pid = BASE_ID + n
    ctx = f'<div data-testid="socialContext">{social}</div>' if social else ""
    return (f'<article data-testid="tweet" style="min-height:260px">{ctx}<div data-testid="User-Name">'
            f'<a href="/{handle}"><span>{name}</span></a><a href="/{handle}"><span>@{handle}</span></a>'
            f'<a href="/{handle}/status/{pid}"><time datetime="{when}">2h</time></a></div>'
            f'<div data-testid="tweetText"><span>{text}</span> {links}</div>{quote}</article>')


AD = ('<article data-testid="tweet" style="min-height:260px"><div data-testid="User-Name"><a href="/brand">'
      '<span>Brand</span></a></div><div data-testid="tweetText">Buy our thing</div><span>Ad</span></article>')


def person(handle, name, bio):
    return (f'<div data-testid="UserCell" style="min-height:200px"><a href="/{handle}" role="link"><span>{name}</span>'
            f'</a><a href="/{handle}"><span>@{handle}</span></a><div><span>Follow</span></div>'
            f'<div dir="auto">{bio}</div></div>')


def page_html(batches, extra=""):
    """The first batch is on the page; the others arrive one by one as you scroll near the bottom."""
    import json
    first, rest = (batches[0], batches[1:]) if batches else ("", [])
    return (f'<html><body>{NAV}<main data-testid="primaryColumn"><div id="tl">{first}</div>{extra}</main>'
            f"<script>window.__more = {json.dumps(rest)};"
            "window.addEventListener('scroll', () => {"
            "  if (window.innerHeight + window.scrollY >= document.body.scrollHeight - 400 && window.__more.length)"
            "    document.getElementById('tl').insertAdjacentHTML('beforeend', window.__more.shift());"
            "});</script></body></html>")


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
    """(page, pages): `pages[query]` is the HTML x.com/search?q=query answers with."""
    context = browser.new_context()
    pages: dict[str, str] = {}

    def serve(route):
        q = parse_qs(urlparse(route.request.url).query).get("q", [""])[0]
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=pages.get(q, page_html([])))

    context.route("https://x.com/**", serve)
    context.route("https://client-api.arkoselabs.com/**", lambda route: route.fulfill(status=200, body=""))
    yield context.new_page(), pages
    context.close()


def read(page, query, **kw):
    kw.setdefault("delay", (0, 0))
    kw.setdefault("wait_s", 3)
    return xs.read_search(page, query, **kw)


# ── no browser: urls and card text ──────────────────────────────
def test_search_urls():
    assert xs.search_url('hiring devops "remote"') == \
        "https://x.com/search?q=hiring%20devops%20%22remote%22&src=typed_query&f=live"
    assert xs.search_url("ai founder", "people").endswith("&f=user")


def test_normalize_post_fields():
    raw = {"status_href": f"/acme_cloud/status/{BASE_ID + 1}", "datetime": "2026-12-14T10:00:00.000Z",
           "user_text": "Acme Cloud\n@acme_cloud\n·\n2h", "text": "Hiring! Apply below",
           "links": [{"href": "https://t.co/abc", "text": "acme.example/jobs/12…"},
                     {"href": "https://x.com/hashtag/DevOps?src=hashtag_click", "text": "#DevOps"},
                     {"href": "https://x.com/jane_builds", "text": "@jane_builds"},
                     {"href": "https://t.co/abc", "text": "acme.example/jobs/12…"}],
           "cards": [{"href": "https://t.co/card", "text": "acme.example"}], "social": "", "ad": False}
    p = xs.normalize_post(raw)
    assert p["post_id"] == str(BASE_ID + 1)
    assert p["post_url"] == f"https://x.com/acme_cloud/status/{BASE_ID + 1}"
    assert p["author"] == {"handle": "acme_cloud", "name": "Acme Cloud", "profile_url": "https://x.com/acme_cloud"}
    assert p["created_at"].startswith("2026-12-14T10:00:00")
    assert p["links"] == [{"url": "https://t.co/abc", "shown": "acme.example/jobs/12"},
                          {"url": "https://t.co/card", "shown": "acme.example"}]
    assert (p["hashtags"], p["mentions"]) == (["devops"], ["jane_builds"])


def test_reposts_ads_and_cards_without_a_link_are_skipped():
    ok = {"status_href": f"/a/status/{BASE_ID}", "text": "x"}
    assert xs.normalize_post(ok)
    assert xs.normalize_post({**ok, "social": "Acme Cloud reposted"}) is None
    assert xs.normalize_post({**ok, "ad": True}) is None
    assert xs.normalize_post({"status_href": "", "text": "x"}) is None


def test_normalize_person():
    p = xs.normalize_person({"href": "/jane_builds",
                             "text": "Jane Doe\n@jane_builds\nFollow\nFounder at Acme. Hiring DevOps.\nBengaluru"})
    assert p == {"handle": "jane_builds", "name": "Jane Doe", "profile_url": "https://x.com/jane_builds",
                 "bio": "Founder at Acme. Hiring DevOps.\nBengaluru"}
    assert xs.normalize_person({"href": "/explore", "text": "Explore"}) is None


# ── the browser: reading a search ───────────────────────────────
def test_reads_posts_across_scrolls_until_the_limit(x_page):
    page, pages = x_page
    quoted = ('<div role="link"><div data-testid="User-Name"><a href="/other"><span>Other</span></a>'
              f'<a href="/other/status/{BASE_ID + 999}"><time datetime="2026-01-01T00:00:00Z">1y</time></a></div></div>')
    batches = [
        post(20, links='<a href="https://t.co/j1">acme.example/careers…</a>') + AD +
        post(19, social="Someone reposted") + post(18, quote=quoted),
        "".join(post(n) for n in range(17, 12, -1)),
        "".join(post(n) for n in range(12, 2, -1)),
    ]
    pages["hiring devops"] = page_html(batches)
    res = read(page, "hiring devops", limit=8)
    ids = [int(p["post_id"]) - BASE_ID for p in res.items]
    assert ids == [20, 18, 17, 16, 15, 14, 13, 12]                    # ad and repost skipped, across 3 batches
    assert res.read == 8 and "limit" in res.stopped and res.error is None
    assert res.items[0]["links"] == [{"url": "https://t.co/j1", "shown": "acme.example/careers"}]
    assert res.newest_id == BASE_ID + 20
    assert res.items[0]["author"]["name"] == "Acme Cloud"


def test_stops_at_saved_posts_and_at_the_newest_seen_id(x_page):
    page, pages = x_page
    pages["q"] = page_html(["".join(post(n) for n in range(30, 20, -1))])
    known = {str(BASE_ID + n) for n in (27, 26, 25, 24)}
    res = read(page, "q", limit=25, known=known, stop_after_known=3)
    assert [int(p["post_id"]) - BASE_ID for p in res.items] == [30, 29, 28]
    assert res.known == 3 and "saved posts" in res.stopped
    res = read(page, "q", limit=25, since_id=BASE_ID + 28, stop_after_known=3)
    assert [int(p["post_id"]) - BASE_ID for p in res.items] == [30, 29]


def test_end_of_results_and_no_results(x_page):
    page, pages = x_page
    pages["few"] = page_html([post(3) + post(2)])
    res = read(page, "few", limit=25, max_idle_scrolls=2)
    assert len(res.items) == 2 and res.stopped == "end of results"
    pages["none"] = page_html([], extra='<div data-testid="emptyState">No results for "none"</div>')
    res = read(page, "none")
    assert res.items == [] and res.stopped == "no results (X says no post matches)" and res.error is None
    assert not res.blank


def test_a_search_page_that_shows_nothing_says_so(x_page, tmp_path, monkeypatch):
    """No posts and no "No results": said in words, with a picture of the window in the logs folder."""
    monkeypatch.setattr(xs, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    page, pages = x_page
    pages["blank"] = page_html([])
    res = read(page, "blank")
    assert res.blank and res.error is None and res.items == []
    assert "nothing loaded" in res.stopped and "No results" in res.stopped
    shots = list((tmp_path / "logs").glob("*_x_search_blank.png"))
    assert len(shots) == 1 and str(shots[0]) in res.stopped


def test_x_sending_the_window_elsewhere_stops_the_run(x_page):
    page, pages = x_page
    pages["signup"] = page_html([], extra="<script>location.href = '/i/jf/onboarding/web';</script>")
    res = read(page, "signup")
    assert isinstance(res.error, xs.XBlockedError) and "sign-up steps" in str(res.error)
    pages["home"] = page_html([], extra="<script>location.href = '/home';</script>")
    res = read(page, "home")
    assert isinstance(res.error, xs.XSessionError) and "X showed /home instead of the search page" in str(res.error)
    assert "--open" in str(res.error)


def test_a_check_page_mid_search_stops_and_keeps_what_was_read(x_page):
    page, pages = x_page
    captcha = '<iframe src="https://client-api.arkoselabs.com/fc/gc/?x=1"></iframe>'
    pages["q"] = page_html(["".join(post(n) for n in range(30, 25, -1)), captcha + post(25)])
    res = read(page, "q", limit=25)
    assert len(res.items) == 5
    assert isinstance(res.error, xs.XBlockedError) and "captcha" in str(res.error)


def test_x_timeline_error_stops_the_run(x_page):
    page, pages = x_page
    pages["q"] = page_html([], extra="<div>Something went wrong. Try reloading.</div><button>Retry</button>")
    res = read(page, "q")
    assert isinstance(res.error, xs.XBlockedError) and "Something went wrong" in str(res.error)


def test_changed_markup_fails_loudly(x_page):
    page, pages = x_page
    pages["q"] = page_html(['<article data-testid="tweet"><div>a post in a new layout</div></article>' * 4])
    res = read(page, "q")
    assert isinstance(res.error, xs.XMarkupError) and "0 posts read from a page showing 4" in str(res.error)


def test_people_tab_reads_person_cards(x_page):
    page, pages = x_page
    pages["devops founder"] = page_html([
        person("jane_builds", "Jane Doe", "Founder @acme. Hiring DevOps.") +
        person("old_friend", "Known Person", "Already saved") +
        person("raj_infra", "Raj K", "CTO, building infra for AI agents")])
    res = read(page, "devops founder", tab="people", known={"old_friend"})
    assert [p["handle"] for p in res.items] == ["jane_builds", "raj_infra"]
    assert res.items[1]["bio"] == "CTO, building infra for AI agents"
    assert res.known == 1


# ── the run: caps, cooldown, --rescrape ─────────────────────────
class FakeStore:
    def __init__(self, read_today=0, recent=(), newest=None):
        self.read_today, self.recent, self.newest = read_today, set(recent), newest or {}
        self.posts, self.people, self.marks, self.usage_calls = {}, {}, [], []

    def recently_searched(self, hours):
        return set(self.recent)

    def usage_today(self):
        return {"read": self.read_today}

    def known_post_ids(self):
        return set(self.posts)

    def known_handles(self):
        return set(self.people)

    def search_state(self, tab, query):
        return {"newest_id": self.newest.get(query, 0)}

    def save_posts(self, posts, query, tags=None):
        new = [p for p in posts if p["post_id"] not in self.posts]
        self.posts.update({p["post_id"]: p for p in posts})
        return len(new)

    def save_people(self, people, query, tags=None):
        new = [p for p in people if p["handle"].lower() not in self.people]
        self.people.update({p["handle"].lower(): p for p in people})
        return len(new)

    def add_usage(self, read=0, searches=0):
        self.read_today += read
        self.usage_calls.append((read, searches))

    def mark_search(self, tab, query, newest_id, read, new):
        self.marks.append((tab, query, newest_id, read, new))


def fake_reader(calls, per_call=None, error_on=None, blank_on=()):
    def reader(page, query, tab="latest", limit=25, known=None, since_id=0, stop_after_known=3, delay=(0, 0)):
        calls.append(SimpleNamespace(query=query, tab=tab, limit=limit, known=known, since_id=since_id))
        n = min(limit, per_call or limit)
        items = ([{"post_id": f"{query}-{i}"} for i in range(n)] if tab == "latest"
                 else [{"handle": f"{query}_{i}"} for i in range(n)])
        res = xs.SearchResult(query=query, tab=tab, items=items, read=n, newest_id=BASE_ID)
        if query in blank_on:
            res = xs.SearchResult(query=query, tab=tab, blank=True, stopped="nothing loaded in 20s")
        if query == error_on:
            res.error = xs.XBlockedError("X shows a captcha")
        return res
    return reader


@pytest.fixture
def cfg(monkeypatch):
    for key, val in {"MAX_SEARCHES_PER_RUN": 10, "MAX_POSTS_PER_DAY": 150, "POSTS_PER_SEARCH": 25,
                     "PEOPLE_PER_SEARCH": 20, "QUERY_COOLDOWN_HOURS": 12.0, "RESCRAPE_MAX_POSTS": 10,
                     "STOP_AFTER_KNOWN": 3, "DELAY_MIN": 0.0, "DELAY_MAX": 0.0}.items():
        monkeypatch.setattr(XConfig, key, val)
    return XConfig


def test_never_more_searches_or_posts_than_the_caps(cfg):
    from personal.x.main import run_searches
    calls = []
    store = FakeStore(read_today=100)                       # 50 left today
    searches = [("latest", f"q{i}") for i in range(12)]
    s = run_searches(None, searches, store, reader=fake_reader(calls))
    assert [c.limit for c in calls] == [25, 25]             # 150/day: 100 already read
    assert s.read == 50 and store.read_today == 150 and "X_MAX_POSTS_PER_DAY" in s.stopped
    cfg.MAX_POSTS_PER_DAY = 10_000
    calls.clear()
    s = run_searches(None, searches, FakeStore(), reader=fake_reader(calls))
    assert len(calls) == 10 and "X_MAX_SEARCHES_PER_RUN" in s.stopped


def test_cooldown_and_newest_id_and_rescrape(cfg):
    from personal.x.database.mongo_handler import search_key
    from personal.x.main import run_searches
    calls = []
    store = FakeStore(recent={search_key("latest", "done today")}, newest={"again": BASE_ID + 5})
    s = run_searches(None, [("latest", "done today"), ("latest", "again")], store, reader=fake_reader(calls))
    assert [c.query for c in calls] == ["again"] and calls[0].since_id == BASE_ID + 5 and s.skipped_recent == 1
    calls.clear()
    run_searches(None, [("latest", "done today"), ("latest", "again")], store, rescrape=5, reader=fake_reader(calls))
    assert [(c.query, c.limit, c.since_id, c.known) for c in calls] == [("done today", 5, 0, set()),
                                                                         ("again", 5, 0, set())]
    calls.clear()
    run_searches(None, [("latest", "again")], store, rescrape=True, reader=fake_reader(calls))
    assert calls[0].limit == 10                              # bare --rescrape: X_RESCRAPE_MAX_POSTS


def test_people_searches_dont_use_the_post_cap(cfg):
    from personal.x.main import run_searches
    calls = []
    store = FakeStore(read_today=150)                       # no posts left today
    s = run_searches(None, [("people", "devops founder"), ("latest", "hiring")], store, reader=fake_reader(calls))
    assert [c.tab for c in calls] == ["people"] and s.new_people == 20
    assert "X_MAX_POSTS_PER_DAY" in s.stopped


def test_a_check_page_stops_the_run_and_keeps_what_was_read(cfg):
    from personal.x.main import run_searches
    calls = []
    store = FakeStore()
    s = run_searches(None, [("latest", "a"), ("latest", "b"), ("latest", "c")], store,
                     reader=fake_reader(calls, per_call=4, error_on="b"))
    assert [c.query for c in calls] == ["a", "b"]           # "c" never opened
    assert len(store.posts) == 8 and "captcha" in s.stopped
    assert [m[1] for m in store.marks] == ["a", "b"]


def test_a_search_that_showed_nothing_is_not_done_and_two_in_a_row_stop_the_run(cfg):
    from personal.x.main import run_searches
    calls = []
    store = FakeStore()
    s = run_searches(None, [("latest", q) for q in "abcde"], store, reader=fake_reader(calls, per_call=2,
                                                                                         blank_on={"b", "d"}))
    assert [c.query for c in calls] == list("abcde") and not s.stopped        # one at a time: go on
    assert [m[1] for m in store.marks] == ["a", "c", "e"]                     # b, d: not skipped next run
    assert store.usage_calls == [(2, 1)] * 3
    calls.clear()
    store = FakeStore()
    s = run_searches(None, [("latest", q) for q in "abcd"], store, reader=fake_reader(calls, blank_on={"b", "c"}))
    assert [c.query for c in calls] == ["a", "b", "c"]                        # "d" never opened
    assert "2 searches in a row showed nothing" in s.stopped and "--open" in s.stopped
    assert [m[1] for m in store.marks] == ["a"]


def test_settings_load(monkeypatch):
    vals = {"X_MAX_POSTS_PER_DAY": "60", "X_MAX_SEARCHES_PER_RUN": "0", "X_DELAY_MIN": "5", "X_DELAY_MAX": "2",
            "X_HEADLESS": "true", "X_POSTS_PER_SEARCH": "abc"}
    monkeypatch.setattr(Config, "setting", classmethod(lambda cls, key, default="": vals.get(key, default)))
    c = XConfig.load()
    assert (c.MAX_POSTS_PER_DAY, c.MAX_SEARCHES_PER_RUN, c.DELAY_MIN, c.DELAY_MAX, c.HEADLESS, c.POSTS_PER_SEARCH) \
        == (60, 1, 5.0, 5.0, True, 25)
    monkeypatch.setattr(Config, "setting", classmethod(lambda cls, key, default="": default))
    XConfig.load()                                            # back to the defaults for other tests


# ── the store, on a real (throwaway) MongoDB ────────────────────
def test_store_on_real_mongodb(monkeypatch):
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
        a = {"post_id": "1", "post_url": "https://x.com/a/status/1", "text": "first"}
        assert store.save_posts([a, {"post_id": "2", "text": "second"}], "q1") == 2
        assert store.save_posts([{**a, "text": "changed"}], "q2") == 0                 # seen again: not new
        doc = store.posts.find_one({"post_id": "1"})
        assert doc["text"] == "first" and sorted(doc["found_by"]) == ["q1", "q2"] and doc["seen_by"] == ["me"]
        assert store.known_post_ids() == {"1", "2"} and store.known_post_ids(["2", "9"]) == {"2"}

        assert store.save_people([{"handle": "Jane_Builds", "name": "Jane", "bio": "old"}], "devops founder") == 1
        assert store.save_people([{"handle": "jane_builds", "name": "Jane", "bio": "new"}], "ai founder") == 0
        jane = store.people.find_one({"handle_lc": "jane_builds"})
        assert jane["bio"] == "new" and jane["handle"] == "Jane_Builds" and len(jane["found_by"]) == 2
        assert store.known_handles() == {"jane_builds"}

        store.mark_search("latest", "Hiring  DevOps", 50, 10, 3)
        store.mark_search("latest", "hiring devops", 40, 5, 0)                          # same search, older id
        st = store.search_state("latest", "hiring devops")
        assert (st["newest_id"], st["runs"], st["total_read"]) == (50, 2, 15)
        assert search_key("latest", "hiring devops") in store.recently_searched(12)
        assert store.recently_searched(0) == set()

        store.add_usage(read=10, searches=1)
        store.add_usage(read=5, searches=1)
        assert store.stats() == {"posts": 2, "people": 1, "searches": 1, "read_today": 15, "searches_today": 2}
    finally:
        store.client.drop_database(name)
        store.close()


def test_the_window_says_what_the_bot_is_doing(x_page):
    page, pages = x_page
    pages["hiring sre"] = page_html(["".join(post(n) for n in range(5, 0, -1))])
    read(page, "hiring sre", limit=3)
    bar = page.locator("#job-applier-status")
    assert "reading the Latest search: hiring sre" in bar.inner_text()
    assert bar.evaluate("e => getComputedStyle(e).pointerEvents") == "none"     # never in the bot's way
