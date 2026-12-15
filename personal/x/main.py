"""
personal/x/main.py
Run a list of X searches inside the caps, and save what they find. Phase 3 builds the searches from your profile
and adds the --x-radar command; this is the part that drives the browser.

Caps (per profile = per X account): X_MAX_SEARCHES_PER_RUN searches per run, X_MAX_POSTS_PER_DAY post cards per
day across all runs, X_POSTS_PER_SEARCH / X_PEOPLE_PER_SEARCH per search. A search done in the last
X_QUERY_COOLDOWN_HOURS is skipped. --rescrape [N] searches again, top N of each, ignoring the cooldown and the
"stop at saved posts" rule. A captcha / check / rate-limit page stops the whole run; what was read is kept.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from engine.core.config import Config
from engine.core.log import get_logger
from personal.x.config import XConfig
from personal.x.database.mongo_handler import search_key
from personal.x.scraper.x_scraper import SearchResult, read_search

log = get_logger(__name__)
TAG = "[X]"


@dataclass
class RunSummary:
    searched: int = 0
    skipped_recent: int = 0
    read: int = 0
    new_posts: int = 0
    new_people: int = 0
    stopped: str = ""                         # why the run ended early ("" = all searches done)
    results: list[SearchResult] = field(default_factory=list)


def rescrape_limit(value) -> int:
    """--rescrape N reads the top N of each search; a bare --rescrape uses X_RESCRAPE_MAX_POSTS."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return XConfig.RESCRAPE_MAX_POSTS


def run_searches(page, searches: list[tuple[str, str]], store, rescrape=None,
                 reader: Callable[..., SearchResult] = read_search) -> RunSummary:
    """
    Run (tab, query) searches in order ('latest' or 'people') on a logged-in page, saving into `store` (XStore)
    after each search. Never goes over the caps; stops at the first check page.
    """
    cfg = XConfig
    summary = RunSummary()
    redo = rescrape is not None and rescrape is not False
    recent = set() if redo else store.recently_searched(cfg.QUERY_COOLDOWN_HOURS)
    used = store.usage_today()
    left_today = max(0, cfg.MAX_POSTS_PER_DAY - int(used.get("read") or 0))
    delay = (cfg.DELAY_MIN, cfg.DELAY_MAX)
    known_ids = store.known_post_ids()
    known_handles = store.known_handles()

    for tab, query in searches:
        if summary.searched >= cfg.MAX_SEARCHES_PER_RUN:
            summary.stopped = f"{cfg.MAX_SEARCHES_PER_RUN} searches (X_MAX_SEARCHES_PER_RUN) done for this run"
            break
        if search_key(tab, query) in recent:
            summary.skipped_recent += 1
            continue
        per_search = cfg.POSTS_PER_SEARCH if tab == "latest" else cfg.PEOPLE_PER_SEARCH
        if redo:
            per_search = min(per_search, rescrape_limit(rescrape))
        if tab == "latest":
            if left_today <= 0:
                summary.stopped = f"{cfg.MAX_POSTS_PER_DAY} posts read today (X_MAX_POSTS_PER_DAY): the rest tomorrow"
                break
            per_search = min(per_search, left_today)
        since_id = 0 if redo or tab != "latest" else int(store.search_state(tab, query).get("newest_id") or 0)

        log.info(f"{TAG} 🔎 {tab}: {query[:80]} (up to {per_search})")
        res = reader(page, query, tab=tab, limit=per_search,
                     known=set() if redo else (known_ids if tab == "latest" else known_handles),
                     since_id=since_id, stop_after_known=cfg.STOP_AFTER_KNOWN, delay=delay)
        summary.searched += 1
        summary.read += res.read
        summary.results.append(res)
        if tab == "latest":
            new = store.save_posts(res.items, query)
            summary.new_posts += new
            known_ids.update(p["post_id"] for p in res.items)
            left_today -= res.read
            store.add_usage(read=res.read, searches=1)
        else:
            new = store.save_people(res.items, query)
            summary.new_people += new
            known_handles.update(p["handle"].lower() for p in res.items)
            store.add_usage(searches=1)
        store.mark_search(tab, query, res.newest_id, res.read, new)
        log.info(f"{TAG}    {res.read} read, {new} new — {res.stopped or 'done'}")
        if res.error is not None:
            summary.stopped = str(res.error)
            log.warning(f"{TAG} 🛑 {res.error}")
            break

    if summary.skipped_recent:
        log.info(f"{TAG} ⏭️  {summary.skipped_recent} searches done in the last {cfg.QUERY_COOLDOWN_HOURS:g}h skipped "
                 "(--rescrape searches them again)")
    return summary


def run(searches: list[tuple[str, str]], rescrape=None) -> RunSummary:
    """Open the logged-in X browser (one X run per profile at a time), run the searches, close it."""
    from engine.core.run_lock import hold_run_lock
    from personal.x.database.mongo_handler import XStore
    from personal.x.scraper.session_manager import close_browser, get_authenticated_browser

    XConfig.load()
    hold_run_lock("x", Config.PROFILE_NAME)
    store = XStore()
    playwright = context = None
    try:
        playwright, context, page = get_authenticated_browser(headless=XConfig.HEADLESS)
        summary = run_searches(page, searches, store, rescrape=rescrape)
        log.info(f"{TAG} ✅ {summary.searched} searches, {summary.read} read, {summary.new_posts} new posts, "
                 f"{summary.new_people} new people" + (f" — stopped: {summary.stopped}" if summary.stopped else ""))
        return summary
    finally:
        close_browser(playwright, context)
        store.close()
