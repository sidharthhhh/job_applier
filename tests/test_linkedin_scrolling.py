"""
LinkedIn scrolling: every round scrolls (mouse wheel, like a person) to the bottom of the loaded posts, where the
next batch loads — also when the results sit in their own scrolling panel or behind a "Show more results" button.
Real headless Chromium against a local stand-in page (tests/linkedin_fake_search.py): no LinkedIn involved.
Browser tests are skipped when Playwright's Chromium isn't installed. Also: a closed browser window stops the run
cleanly, and an unreachable MongoDB gives a plain message.
"""

import argparse
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from personal.linkedin.scraper import linkedin_scraper as ls
from tests.linkedin_fake_search import fake_search_page


class _Server(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)                   # /<mode>?total=<posts>
        total = int(parse_qs(url.query).get("total", ["60"])[0])
        body = fake_search_page(url.path.strip("/") or "window", total).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        pw = sync_api.sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
    except Exception as err:
        server.shutdown()
        server.server_close()
        pytest.skip(f"Chromium not available: {err}")
    yield browser, f"http://127.0.0.1:{server.server_address[1]}"
    browser.close()
    pw.stop()
    server.shutdown()
    server.server_close()


@pytest.fixture
def search(chromium, monkeypatch):
    """A fresh tab + a scraper with short pauses. search(mode) opens that kind of results page."""
    browser, base = chromium
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    for attr, value in (("LINKEDIN_SORT", ""), ("LINKEDIN_SMART_PARTS", ()), ("LINKEDIN_CONTENT_TYPE", ""),
                        ("LINKEDIN_SCRAPE_DAYS", 7), ("SCROLL_PAUSE_TIME", 1.0), ("LINKEDIN_BLOCK_MEDIA", False)):
        monkeypatch.setattr(ls.Config, attr, value)
    monkeypatch.setattr(ls, "human_pause", lambda *a, **k: None)
    monkeypatch.setattr(ls, "random_idle_behaviour", lambda page: None)
    monkeypatch.setattr(ls, "_sleep", lambda s: page.wait_for_timeout(min(s, 0.15) * 1000))   # time to scroll
    monkeypatch.setattr(ls, "_NOTCH", 300)                  # bigger wheel steps: same path, fewer events
    wait = ls._wait_for_more
    monkeypatch.setattr(ls, "_wait_for_more", lambda p, b, s: wait(p, b, 2.0))    # the page loads in 0.7s
    direct = []                                    # scrolls done without the mouse wheel (fallback)
    state = ls._results_state
    monkeypatch.setattr(ls, "_results_state", lambda p, dy=0: (direct.append(dy) if dy else None) or state(p, dy))
    opened = SimpleNamespace(page=page, direct=direct, mode="window", total=60)

    def navigate(p, url):
        p.goto(f"{base}/{opened.mode}?total={opened.total}")
        return True
    monkeypatch.setattr(ls, "_navigate_like_human", navigate)
    monkeypatch.setattr(ls, "_PUMP_PAGE", page)
    yield opened
    if not page.is_closed():
        page.close()


@pytest.mark.parametrize("mode", ["window", "inner", "button"])
def test_every_batch_is_reached(search, monkeypatch, mode):
    """window: the page scrolls · inner: only a results panel scrolls · button: "Show more results" after 30."""
    monkeypatch.setattr(ls.Config, "MAX_POSTS_PER_SEARCH", 40)
    search.mode = mode
    clicks = []
    click = ls._click_show_more
    monkeypatch.setattr(ls, "_click_show_more", lambda p: click(p) and not clicks.append(1))
    posts = ls.scrape_posts_for_hashtag(search.page, "#devops")
    assert len(posts) == 40 and search.page.evaluate("window.__loaded") == 40
    assert len({p["post_url"] for p in posts}) == 40
    assert "Mail jobs40@example.com" in posts[-1]["post_text"]
    assert search.direct == []                      # the mouse wheel did the scrolling
    assert bool(clicks) == (mode == "button")


def test_the_end_of_the_results_ends_the_query(search, monkeypatch):
    monkeypatch.setattr(ls.Config, "MAX_POSTS_PER_SEARCH", 50)
    search.total = 15
    posts = ls.scrape_posts_for_hashtag(search.page, "#devops")
    assert len(posts) == 15                         # all there is, then it stops on its own


def test_a_popup_under_the_mouse_doesnt_stop_scrolling(search, monkeypatch):
    """Something fixed covers the results column (a chat window, a banner): the scroll still gets to the bottom."""
    monkeypatch.setattr(ls.Config, "MAX_POSTS_PER_SEARCH", 25)
    search.mode = "inner"                         # here a wheel over the popup scrolls nothing
    real_goto = ls._navigate_like_human

    def goto_with_popup(p, url):
        real_goto(p, url)
        p.evaluate("""() => { const d = document.createElement('div');
            d.style.cssText = 'position:fixed;left:0;top:0;width:100%;height:100%;z-index:9;background:transparent';
            document.body.appendChild(d); }""")
        return True
    monkeypatch.setattr(ls, "_navigate_like_human", goto_with_popup)
    assert len(ls.scrape_posts_for_hashtag(search.page, "#devops")) == 25
    assert search.direct                            # no spot for the wheel → the results were scrolled directly


def test_an_open_chat_window_is_not_what_gets_scrolled(search, monkeypatch):
    """A chat window (outside <main>, after the results) with its own "React" buttons and scrollbar."""
    monkeypatch.setattr(ls.Config, "MAX_POSTS_PER_SEARCH", 25)
    real_goto = ls._navigate_like_human

    def goto_with_chat(p, url):
        real_goto(p, url)
        p.evaluate("""() => { const chat = document.createElement('aside');
            chat.style.cssText = 'position:fixed;right:0;bottom:0;width:300px;height:300px;overflow-y:auto';
            chat.innerHTML = Array.from({length: 40}, (_, i) =>
                `<p>message ${i}</p><button aria-label="React to message">React</button>`).join("");
            document.body.appendChild(chat); }""")
        return True
    monkeypatch.setattr(ls, "_navigate_like_human", goto_with_chat)
    assert len(ls.scrape_posts_for_hashtag(search.page, "#devops")) == 25
    assert search.direct == []


def test_closing_the_browser_stops_the_run_and_keeps_finished_queries(search, monkeypatch):
    monkeypatch.setattr(ls.Config, "MAX_POSTS_PER_SEARCH", 20)
    monkeypatch.setattr(ls.Config, "LINKEDIN_HASHTAGS", ["#devops", "#sre"])
    loads = []
    load = ls._load_more_results

    def close_on_second_query(page, *a, **k):
        loads.append(1)
        if len(loads) == 2:                         # query 1 needed one load; this is query 2
            page.close()
        return load(page, *a, **k)
    monkeypatch.setattr(ls, "_load_more_results", close_on_second_query)
    saved, done = [], []
    with pytest.raises(ls.BrowserClosedError):
        ls.run_scraper(search.page, on_batch=saved.extend, on_query_done=lambda q, n: done.append(q))
    assert len(saved) == 20 and done == ["#devops"]   # #sre is searched again next run


# ── without a browser ────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,is_button", [("Show more results", True), ("See more results", True),
                                            ("Load more posts", True), ("…more", False), ("see more", False),
                                            ("Show more results for Kubernetes", False)])
def test_only_the_show_more_results_button_is_clicked(name, is_button):
    assert bool(ls._SHOW_MORE_NAME.match(name)) == is_button


def test_a_closed_window_is_recognised():
    class TargetClosedError(Exception):
        pass

    class PlaywrightError(Exception):
        pass
    PlaywrightError.__module__ = "playwright._impl._errors"

    alive = SimpleNamespace(is_closed=lambda: False)
    assert ls._browser_gone(alive, TargetClosedError("gone"))
    assert ls._browser_gone(alive, PlaywrightError("Page.query_selector: Target page, context or browser has been closed"))
    assert not ls._browser_gone(alive, PlaywrightError("Timeout 30000ms exceeded"))
    assert not ls._browser_gone(alive, RuntimeError("Cannot send a request, as the client has been closed."))  # not us
    assert ls._browser_gone(SimpleNamespace(is_closed=lambda: True), RuntimeError("anything"))
    assert not ls._browser_gone(object(), None)


@pytest.mark.parametrize("closed", [True, False])
def test_a_window_closed_while_a_search_loads_is_not_counted_as_searched(monkeypatch, closed):
    for attr, value in (("LINKEDIN_SORT", ""), ("LINKEDIN_SMART_PARTS", ()), ("LINKEDIN_CONTENT_TYPE", "")):
        monkeypatch.setattr(ls.Config, attr, value)
    monkeypatch.setattr(ls, "_navigate_like_human", lambda page, url: False)      # the page didn't load
    page = SimpleNamespace(is_closed=lambda: closed)
    if closed:                                      # stops the run: the query isn't checkpointed
        with pytest.raises(ls.BrowserClosedError):
            ls.scrape_posts_for_hashtag(page, "#devops", date_filter="past-week")
    else:                                           # just slow: skipped as before
        assert ls.scrape_posts_for_hashtag(page, "#devops", date_filter="past-week") == []


def test_other_errors_still_surface(monkeypatch):
    monkeypatch.setattr(ls.Config, "LINKEDIN_HASHTAGS", ["#a"])
    monkeypatch.setattr(ls.Config, "LINKEDIN_BLOCK_MEDIA", False)

    def scrape(page, q):
        raise ValueError("bug")
    monkeypatch.setattr(ls, "scrape_posts_for_hashtag", scrape)
    with pytest.raises(ValueError):
        ls.run_scraper(SimpleNamespace(is_closed=lambda: False), on_batch=lambda posts: None)


def test_closed_browser_ends_the_linkedin_run_without_sending(monkeypatch):
    import personal.linkedin.main as main

    def closed(**kwargs):
        raise ls.BrowserClosedError("the browser window was closed")
    monkeypatch.setattr(main, "run_pipeline", closed)
    args = argparse.Namespace(profile=None, status=False, test_smtp=False, dry_run=False, rescrape=False,
                              kubernetes=False, email_only=False, scrape=False, scrape_only=False)
    with pytest.raises(SystemExit) as stop:
        main.run(args)
    assert stop.value.code == 1


def test_mongodb_not_running_gives_a_plain_message(monkeypatch, capsys):
    from pymongo.errors import ServerSelectionTimeoutError

    import engine.cli as cli

    def route(args):
        raise ServerSelectionTimeoutError("localhost:27017: [WinError 10061] connection refused")
    monkeypatch.setattr(cli, "_route", route)
    with pytest.raises(SystemExit) as stop:
        cli.cli([])
    assert stop.value.code == 1
    assert "Can't reach MongoDB" in capsys.readouterr().out
