"""
LinkedIn scraping saves after EACH search query (an interrupted run keeps everything already scraped, and
RAM holds one query at a time), and images/videos are skipped while scraping. No LinkedIn, no real database.
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from personal.linkedin.scraper import linkedin_scraper as ls


def _post(i):
    return {"post_url": f"https://linkedin.com/posts/{i}", "post_text": f"Hiring DevOps engineer {i} mail hr{i}@acme.dev"}


class FakeCDP:
    def __init__(self):
        self.sent, self.detached = [], False

    def send(self, method, params=None):
        self.sent.append((method, params))

    def detach(self):
        self.detached = True


class FakePage:
    def __init__(self):
        self.routes = []
        self.cdp = FakeCDP()
        self.context = SimpleNamespace(new_cdp_session=lambda page: self.cdp)

    def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    def evaluate(self, *a, **k):
        return None

    def wait_for_timeout(self, ms):
        return None


@pytest.fixture
def fast(monkeypatch):
    """Three queries; no real waiting."""
    monkeypatch.setattr(ls.Config, "LINKEDIN_HASHTAGS", ["#devops", "#sre", "#cloud"])
    monkeypatch.setattr(ls.time, "sleep", lambda s: None)
    monkeypatch.setattr(ls, "human_scroll", lambda *a, **k: None)


def test_each_query_is_handed_over_immediately_and_deduplicated(fast, monkeypatch):
    results = {"#devops": [_post(1), _post(2)], "#sre": [_post(2), _post(3)], "#cloud": [_post(4)]}
    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", lambda page, q: results[q])
    batches = []
    returned = ls.run_scraper(FakePage(), on_batch=lambda posts: batches.append([p["post_url"][-1] for p in posts]))
    assert batches == [["1", "2"], ["3"], ["4"]]      # post 2 seen twice → handed over once
    assert returned == []                              # nothing accumulated in memory


def test_stopping_mid_run_keeps_completed_queries(fast, monkeypatch):
    def scrape(page, q):
        if q == "#cloud":
            raise KeyboardInterrupt                     # user presses Ctrl+C during query 3
        return [_post(len(q))]

    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", scrape)
    saved = []
    with pytest.raises(KeyboardInterrupt):
        ls.run_scraper(FakePage(), on_batch=saved.extend)
    assert len(saved) == 2                              # queries 1 and 2 were already handed over


def test_old_behaviour_without_callback(fast, monkeypatch):
    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", lambda page, q: [_post(q)])
    assert len(ls.run_scraper(FakePage())) == 3


def test_media_blocking_is_scoped_to_the_scrape(fast, monkeypatch):
    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", lambda page, q: [])
    page = FakePage()
    monkeypatch.setattr(ls.Config, "LINKEDIN_BLOCK_MEDIA", True)
    ls.run_scraper(page)
    sent = page.cdp.sent
    assert sent[1] == ("Network.setBlockedURLs", {"urls": ls.MEDIA_URL_PATTERNS})     # on during the scrape
    assert sent[-1] == ("Network.setBlockedURLs", {"urls": []}) and page.cdp.detached  # off afterwards
    assert page.routes == []                     # never page.route(): it would switch the browser cache off
    page = FakePage()
    monkeypatch.setattr(ls.Config, "LINKEDIN_BLOCK_MEDIA", False)
    ls.run_scraper(page)
    assert page.cdp.sent == []


def test_media_blocking_is_removed_even_if_the_scrape_fails(fast, monkeypatch):
    def boom(page, q):
        raise RuntimeError("network down")

    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", boom)
    monkeypatch.setattr(ls.Config, "LINKEDIN_BLOCK_MEDIA", True)
    page = FakePage()
    with pytest.raises(RuntimeError):
        ls.run_scraper(page)
    assert page.cdp.sent[-1] == ("Network.setBlockedURLs", {"urls": []})


def test_no_blocklist_support_means_normal_scraping_not_page_route(fast, monkeypatch):
    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", lambda page, q: [_post(q)])
    monkeypatch.setattr(ls.Config, "LINKEDIN_BLOCK_MEDIA", True)
    page = FakePage()
    page.context = SimpleNamespace(new_cdp_session=lambda p: (_ for _ in ()).throw(RuntimeError("not chromium")))
    assert len(ls.run_scraper(page)) == 3
    assert page.routes == []


@pytest.mark.parametrize("url, blocked", [
    ("https://media.licdn.com/dms/image/v2/D4D03AQ/profile-displayphoto?e=1&v=beta", True),
    ("https://dms.licdn.com/playlist/vid/v2/D5605AQ/mp4-720p", True),
    ("https://static.licdn.com/aero-v1/sc/h/banner.png", True),
    ("https://static.licdn.com/aero-v1/sc/h/icon.svg", True),
    ("https://cdn.example.com/pic.jpg", False),                       # only LinkedIn's media domain
    ("https://www.linkedin.com/voyager/api/media?file=a.png", False),  # API on www.linkedin.com: never
    ("https://www.linkedin.com/voyager/api/search/dash/clusters?q=all&img=x.png&count=10", False),
    ("https://www.linkedin.com/voyager/api/feed/updates?count=10", False),
    ("https://www.linkedin.com/voyager/api/x?logo=https%3A%2F%2Fmedia.licdn.com%2Fdms%2Fimage%2Fa.png", False),
    ("https://static.licdn.com/aero-v1/sc/h/app.js", False),
    ("https://www.linkedin.com/search/results/content/?keywords=%23devops", False),
])
def test_blocklist_only_matches_media(url, blocked):
    from fnmatch import fnmatchcase
    # Chrome matches each pattern as a PREFIX (verified in test_real_browser_...): emulate with a trailing "*"
    assert any(fnmatchcase(url, pat + "*") for pat in ls.MEDIA_URL_PATTERNS) is blocked


@pytest.mark.parametrize("resource, aborted", [("image", True), ("media", True), ("script", False),
                                                ("xhr", False), ("document", False), ("stylesheet", False)])
def test_block_media_only_skips_images_and_video(resource, aborted):
    calls = []
    route = SimpleNamespace(request=SimpleNamespace(resource_type=resource),
                            abort=lambda: calls.append("abort"), continue_=lambda: calls.append("continue"))
    ls._block_media(route)
    assert calls == ["abort" if aborted else "continue"]


# ── the real main.py pipeline: per-query save survives Ctrl+C ─
class FakeDB:
    def __init__(self):
        self.posts, self.emails, self.done = [], [], {}

    @staticmethod
    def query_key(q):
        return " ".join(q.lower().split())

    def recently_searched(self, hours):
        return set(self.done) if hours and hours > 0 else set()

    def mark_query_done(self, query, posts_found):
        self.done[self.query_key(query)] = posts_found

    def last_searched(self):                  # LINKEDIN_INCREMENTAL (tests/test_linkedin_only_new.py)
        return {}

    def known_post_keys(self, days):
        return {p["post_url"] for p in self.posts}

    def save_post(self, post):
        if post["post_url"] in [p["post_url"] for p in self.posts]:
            return False
        self.posts.append(post)
        return True

    def save_email(self, record, waiting=False):
        self.emails.append(record["email"])
        return True

    def get_stats(self):
        return {"total_posts_scraped": len(self.posts), "total_emails_extracted": len(self.emails)}

    def close(self):
        pass


def test_main_pipeline_keeps_posts_and_emails_when_stopped(monkeypatch):
    import personal.linkedin.main as main

    db = FakeDB()
    closed = []
    fake_browser = SimpleNamespace(close=lambda: closed.append("browser"))
    fake_pw = SimpleNamespace(stop=lambda: closed.append("playwright"))
    monkeypatch.setattr(main, "MongoHandler", lambda: db)
    monkeypatch.setattr(main, "get_authenticated_browser", lambda: (fake_pw, fake_browser, None, FakePage()))
    monkeypatch.setattr(main, "is_job_relevant", lambda text: (True, "ok"))
    monkeypatch.setattr(main, "extract_emails_from_posts",
                        lambda posts: [{"email": p["post_text"].split()[-1]} for p in posts])
    monkeypatch.setattr(main.Config, "SCRAPE_MODE", True)
    monkeypatch.setattr(main.Config, "validate", classmethod(lambda cls, **k: True))
    monkeypatch.setattr(main.Config, "display", classmethod(lambda cls, **k: None))

    def fake_run_scraper(page, on_batch=None, skip_query=None, on_query_done=None, **incremental):
        on_batch([_post(1), _post(2)])          # query 1 done
        on_batch([_post(3)])                    # query 2 done
        raise KeyboardInterrupt                 # Ctrl+C during query 3

    monkeypatch.setattr(main, "run_scraper", fake_run_scraper)
    with pytest.raises(KeyboardInterrupt):
        main.run_pipeline(scrape_only=True)
    assert [p["post_url"][-1] for p in db.posts] == ["1", "2", "3"]
    assert db.emails == ["hr1@acme.dev", "hr2@acme.dev", "hr3@acme.dev"]   # emails saved too, not just posts
    assert closed == ["browser", "playwright"]                              # browser still closed cleanly


# ── query checkpoints: a restart resumes, never repeats a search ──
def test_skipped_queries_are_not_searched_and_finished_ones_are_checkpointed(fast, monkeypatch):
    searched, events = [], []

    def scrape(page, q):
        searched.append(q)
        return [] if q == "#cloud" else [_post(q)]          # a query with zero posts still counts as done

    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", scrape)
    ls.run_scraper(FakePage(), on_batch=lambda posts: events.append("saved"),
                   skip_query=lambda q: q == "#devops",
                   on_query_done=lambda q, n: events.append(f"done:{q}:{n}"))
    assert searched == ["#sre", "#cloud"]
    assert events == ["saved", "done:#sre:1", "done:#cloud:0"]   # checkpoint only after the save


def test_interrupted_query_is_not_checkpointed(fast, monkeypatch):
    def scrape(page, q):
        if q == "#sre":
            raise KeyboardInterrupt
        return [_post(q)]

    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", scrape)
    done = []
    with pytest.raises(KeyboardInterrupt):
        ls.run_scraper(FakePage(), on_batch=lambda p: None, on_query_done=lambda q, n: done.append(q))
    assert done == ["#devops"]                                   # #sre will be searched again next run


def test_everything_searched_recently_means_no_scraping(fast, monkeypatch, capsys):
    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", lambda page, q: pytest.fail("must not search"))
    assert ls.run_scraper(FakePage(), on_batch=lambda p: None, skip_query=lambda q: True) == []
    assert "nothing new to scrape" in capsys.readouterr().out


def test_restart_resumes_where_the_last_run_stopped(monkeypatch):
    """Run 1 is stopped during query 3; run 2 searches only queries 3 and 4 (real main.py + real scraper loop)."""
    import personal.linkedin.main as main

    db = FakeDB()
    monkeypatch.setattr(main, "MongoHandler", lambda: db)
    monkeypatch.setattr(main, "get_authenticated_browser",
                        lambda: (SimpleNamespace(stop=lambda: None), SimpleNamespace(close=lambda: None), None, FakePage()))
    monkeypatch.setattr(main, "is_job_relevant", lambda text: (True, "ok"))
    monkeypatch.setattr(main, "extract_emails_from_posts", lambda posts: [])
    monkeypatch.setattr(main.Config, "SCRAPE_MODE", True)
    monkeypatch.setattr(main.Config, "LINKEDIN_BLOCK_MEDIA", False)
    monkeypatch.setattr(main.Config, "LINKEDIN_QUERY_COOLDOWN_HOURS", 12.0)
    monkeypatch.setattr(main.Config, "LINKEDIN_HASHTAGS", ["#devops", "#sre", "#cloud", "#k8s"])
    monkeypatch.setattr(main.Config, "validate", classmethod(lambda cls, **k: True))
    monkeypatch.setattr(main.Config, "display", classmethod(lambda cls, **k: None))
    monkeypatch.setattr(ls.time, "sleep", lambda s: None)
    monkeypatch.setattr(ls, "human_scroll", lambda *a, **k: None)

    searched = []
    stop_at = {"#cloud"}

    def scrape(page, q, **incremental):
        searched.append(q)
        if q in stop_at:
            raise KeyboardInterrupt
        return [_post(q)]

    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", scrape)
    with pytest.raises(KeyboardInterrupt):
        main.run_pipeline(scrape_only=True)                     # run 1: stopped during #cloud
    assert searched == ["#devops", "#sre", "#cloud"] and set(db.done) == {"#devops", "#sre"}

    searched.clear()
    stop_at.clear()
    main.run_pipeline(scrape_only=True)                         # run 2: restart
    assert searched == ["#cloud", "#k8s"]                       # no repeated searches
    assert set(db.done) == {"#devops", "#sre", "#cloud", "#k8s"}

    searched.clear()
    monkeypatch.setattr(main.Config, "LINKEDIN_QUERY_COOLDOWN_HOURS", 0)   # --rescrape
    main.run_pipeline(scrape_only=True)
    assert searched == ["#devops", "#sre", "#cloud", "#k8s"]


def test_query_state_on_real_mongodb(monkeypatch):
    """The real MongoHandler methods on a throwaway database (skipped if MongoDB isn't running)."""
    import os
    import uuid
    from datetime import timedelta

    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from engine.core.config import Config
    from personal.linkedin.database.mongo_handler import MongoHandler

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
    # an earlier version created a unique index on query_key alone — it must be replaced, not break startup
    seed = MongoClient(uri)
    seed[name]["scrape_query_state"].create_index("query_key", unique=True)
    seed.close()
    db = MongoHandler()
    assert "query_key_1" not in db.queries.index_information()
    try:
        db.mark_query_done('  #DevOps  #Hiring ', 7)
        db.mark_query_done("#devops #hiring", 3)                 # same query, different spacing/case
        assert db.recently_searched(12) == {"#devops #hiring"}
        doc = db.queries.find_one({"query_key": "#devops #hiring"})
        assert doc["times_searched"] == 2 and doc["last_posts_found"] == 3
        assert db.recently_searched(0) == set()                  # 0 = search everything
        from personal.linkedin.database.mongo_handler import _utcnow
        # another track of the same person (shared DB) still searches it: it filters with different keywords
        monkeypatch.setattr(Config, "PROFILE_NAME", "other_track")
        assert db.recently_searched(12) == set()
        db.mark_query_done("#devops #hiring", 5)
        assert db.recently_searched(12) == {"#devops #hiring"}
        monkeypatch.setattr(Config, "PROFILE_NAME", "default")
        db.queries.update_one({"query_key": "#devops #hiring", "profile": "default"},
                              {"$set": {"completed_at": _utcnow() - timedelta(hours=13)}})
        assert db.recently_searched(12) == set()                 # cooldown over → searched again
        assert db.queries.count_documents({}) == 2               # one checkpoint per profile
        # --k8s filters posts more strictly: a query done in normal mode is still searched in k8s mode (and back)
        db.mark_query_done("#kubernetes #hiring", 4)
        monkeypatch.setattr(Config, "KUBERNETES_MODE", True)
        assert "#kubernetes #hiring" not in db.recently_searched(12)
        db.mark_query_done("#kubernetes #hiring", 2)
        assert db.recently_searched(12) == {"#kubernetes #hiring"}
        monkeypatch.setattr(Config, "KUBERNETES_MODE", False)
        assert "#kubernetes #hiring" in db.recently_searched(12)
    finally:
        db.client.drop_database(name)
        db.close()


# ── real Chromium: images are never downloaded while blocked ──
class _Server(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):
        _Server.hits.append(self.path)
        if self.path.endswith(".png"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(b"\x89PNG\r\n\x1a\n")
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<html><body><p id="post">Hiring DevOps</p><img src="/photo.png"></body></html>')

    def log_message(self, *a):
        pass


class _FeedServer(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):
        _FeedServer.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/html" if self.path == "/" else "application/json")
        self.end_headers()
        if self.path == "/":     # like LinkedIn's feed: asks for more posts shortly after loading
            self.wfile.write(b"<script>setTimeout(()=>fetch('/more-posts'),300)</script><p>feed</p>")
        else:
            self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


def test_feed_requests_keep_flowing_during_scraper_pauses():
    """Regression: with media blocking on, a time.sleep() pause froze ALL page requests (incl. 'load more posts')."""
    sync_api = pytest.importorskip("playwright.sync_api")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FeedServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        pw = sync_api.sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
    except Exception as err:
        server.shutdown()
        server.server_close()
        pytest.skip(f"Chromium not available: {err}")
    try:
        page = browser.new_page()
        page.route("**/*", ls._block_media)
        _FeedServer.hits = []
        ls._PUMP_PAGE = page                        # what run_scraper sets for the duration of a scrape
        page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
        ls._sleep(2.0)                              # a scraper reading pause
        assert "/more-posts" in _FeedServer.hits    # reached the server DURING the pause
    finally:
        ls._PUMP_PAGE = None
        browser.close()
        pw.stop()
        server.shutdown()
        server.server_close()


def test_run_scraper_registers_and_clears_the_pause_page(fast, monkeypatch):
    seen = []
    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", lambda page, q: seen.append(ls._PUMP_PAGE) or [])
    page = FakePage()
    ls.run_scraper(page)
    assert seen and all(p is page for p in seen) and ls._PUMP_PAGE is None


class _CacheServer(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):
        _CacheServer.hits.append(self.path)
        self.send_response(200)
        if self.path.startswith("/app.js"):
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(b"fetch('/api?img=photo.png&count=10');")
        elif self.path.startswith("/api"):
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")
        elif self.path.startswith("/media/"):
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(b"\x89PNG\r\n\x1a\n")
        else:
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<script src="/app.js"></script><p id="post">Hiring DevOps</p><img src="/media/photo.png">')

    def log_message(self, *a):
        pass


def test_real_browser_blocklist_skips_images_but_keeps_cache_and_api_calls():
    sync_api = pytest.importorskip("playwright.sync_api")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CacheServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        pw = sync_api.sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
    except Exception as err:
        server.shutdown()
        server.server_close()
        pytest.skip(f"Chromium not available: {err}")
    try:
        page = browser.new_context().new_page()
        # same mechanism, pointed at the local server: "/media/" plays the role of LinkedIn's media domain
        stop = ls._start_media_block(page, ["*://127.0.0.1*/media/*"])
        _CacheServer.hits = []
        for i in range(3):                                    # three "searches"
            page.goto(f"{base}/search?q={i}")
            page.wait_for_load_state("networkidle")
        assert page.inner_text("#post") == "Hiring DevOps"
        assert _CacheServer.hits.count("/media/photo.png") == 0     # images never downloaded
        assert _CacheServer.hits.count("/app.js") == 1        # cache still works (page.route would make this 3)
        assert any(h.startswith("/api?img=photo.png") for h in _CacheServer.hits)   # API with ".png" param passes
        stop()
        _CacheServer.hits = []
        page.goto(f"{base}/search?q=after")
        page.wait_for_load_state("networkidle")
        assert "/media/photo.png" in _CacheServer.hits        # back to normal after the scrape
    finally:
        browser.close()
        pw.stop()
        server.shutdown()
        server.server_close()


def test_real_browser_never_downloads_images_while_blocked():
    sync_api = pytest.importorskip("playwright.sync_api")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/feed"
    try:
        pw = sync_api.sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
    except Exception as err:
        server.shutdown()
        pytest.skip(f"Chromium not available: {err}")
    try:
        page = browser.new_page()
        _Server.hits = []
        page.route("**/*", ls._block_media)
        page.goto(url)
        page.wait_for_load_state("networkidle")
        assert page.inner_text("#post") == "Hiring DevOps"          # text still loads
        assert "/photo.png" not in _Server.hits                     # image never requested
        page.unroute("**/*", ls._block_media)
        _Server.hits = []
        page.goto(url)
        page.wait_for_load_state("networkidle")
        assert "/photo.png" in _Server.hits                          # normal again after the scrape
    finally:
        browser.close()
        pw.stop()
        server.shutdown()
        server.server_close()
