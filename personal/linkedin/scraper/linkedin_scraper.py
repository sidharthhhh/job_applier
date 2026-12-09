"""
personal/linkedin/scraper/linkedin_scraper.py
LinkedIn hashtag post scraper with FULL human-like behaviour.
Every action mimics real user: mouse moves, natural scrolling,
random pauses, typo-style timing — undetectable by LinkedIn.
"""

import math
import os
import random
import re
import time
from datetime import datetime

from playwright.sync_api import Page

from engine.core.config import Config
from engine.core.log import get_logger
from personal.linkedin.scraper.session_manager import resilient_goto

log = get_logger(__name__)


class SessionInterruptedError(Exception):
    """Raised when LinkedIn redirects an active scrape to login/checkpoint."""


class BrowserClosedError(Exception):
    """The browser window (or its tab) was closed during the run."""


def _browser_gone(page, err: BaseException | None = None) -> bool:
    """True when `err` (or the page's state) says the browser window/tab is gone."""
    if err is not None:
        if type(err).__name__ == "TargetClosedError":
            return True
        msg = str(err).lower()        # only Playwright's own errors: "client has been closed" from elsewhere isn't us
        if type(err).__module__.startswith("playwright") and ("has been closed" in msg or "target closed" in msg):
            return True
    try:
        return bool(page.is_closed())
    except Exception:
        return False


def _reraise_if_closed(page, err: BaseException) -> None:
    if _browser_gone(page, err):
        raise BrowserClosedError("the browser window was closed") from err


# ─────────────────────────────────────────────────────────────────────────────
# HUMAN BEHAVIOUR HELPERS
# ─────────────────────────────────────────────────────────────────────────────

# While scraping, a Playwright route handler (image/video skipping) only runs while Python is inside a
# Playwright call: a plain time.sleep() would freeze every network request of the page — including the
# feed's "load more posts" requests — until the next browser call. So waits use page.wait_for_timeout(),
# which keeps the browser's traffic flowing. Outside run_scraper (e.g. login) it is a normal sleep.
_PUMP_PAGE = None


def _sleep(seconds: float) -> None:
    page = _PUMP_PAGE
    if page is not None and seconds > 0:
        try:
            page.wait_for_timeout(seconds * 1000)
            return
        except Exception:
            pass
    time.sleep(max(0.0, seconds))


def human_pause(min_s: float = 0.5, max_s: float = 2.0):
    """Random pause — simulates human thinking / reading time"""
    _sleep(random.uniform(min_s, max_s))


_NOTCH = 100   # pixels one mouse-wheel notch scrolls in Chrome


def _wheel(page: Page, pixels: int) -> None:
    """Turn the mouse wheel by about `pixels` (negative = up), one notch at a time like a real wheel.
    A wheel scrolls whatever is under the mouse — also a results panel with its own scrollbar, which
    window.scrollBy() can't move."""
    sign = 1 if pixels >= 0 else -1
    for _ in range(max(1, round(abs(pixels) / _NOTCH))):
        page.mouse.wheel(0, sign * _NOTCH)
        _sleep(random.uniform(0.012, 0.035))


def human_scroll(page: Page, direction: str = "down", intensity: str = "normal"):
    """
    Short human-like scroll with the mouse wheel, wherever the mouse is.
    Intensity: 'slow' | 'normal' | 'fast'
    """
    scroll_map = {
        "slow":   (80,  150),
        "normal": (200, 400),
        "fast":   (400, 700),
    }
    step_min, step_max = scroll_map.get(intensity, (200, 400))
    total = sum(random.randint(step_min, step_max) for _ in range(random.randint(3, 6)))
    _wheel(page, -total if direction == "up" else total)

    # Brief pause after full scroll — human reads content
    human_pause(0.8, 2.0)


def human_mouse_move(page: Page):
    """
    Move mouse in a natural curved path across the page.
    Prevents 'mouse never moved' detection.
    """
    vp = page.viewport_size or {"width": 1280, "height": 800}
    w, h = vp["width"], vp["height"]

    # Pick a random target on the page
    target_x = random.randint(100, w - 100)
    target_y = random.randint(100, h - 100)

    # Current position (simulate starting from center area)
    start_x = random.randint(w // 4, 3 * w // 4)
    start_y = random.randint(h // 4, 3 * h // 4)

    # Move in small curved steps (Bezier-like)
    steps = random.randint(8, 15)
    for i in range(steps):
        t = i / steps
        # Add slight curve via sine wave offset
        curve_x = start_x + (target_x - start_x) * t + math.sin(t * math.pi) * random.randint(-30, 30)
        curve_y = start_y + (target_y - start_y) * t

        page.mouse.move(curve_x, curve_y)
        _sleep(random.uniform(0.01, 0.04))


def human_hover_post(page: Page, element):
    """Hover over a post element briefly — like a human reading it"""
    try:
        box = element.bounding_box()
        if box:
            x = box["x"] + random.randint(10, int(box["width"]) - 10)
            y = box["y"] + random.randint(5, min(50, int(box["height"]) - 5))
            page.mouse.move(x, y)
            human_pause(0.3, 1.2)   # read time simulation
    except Exception:
        pass


def human_click(page: Page, element):
    """
    Click an element like a human — hover first, slight delay, then click.
    Avoids robotic instant-click detection.
    """
    try:
        box = element.bounding_box()
        if box:
            # Move to element with slight offset from center
            x = box["x"] + box["width"]  / 2 + random.uniform(-5, 5)
            y = box["y"] + box["height"] / 2 + random.uniform(-3, 3)
            page.mouse.move(x, y)
            human_pause(0.2, 0.6)   # hover before clicking
            page.mouse.click(x, y)
            human_pause(0.3, 0.8)   # pause after click
    except Exception:
        element.click()


def random_idle_behaviour(page: Page):
    """
    Occasionally simulate idle human behaviour:
    random mouse wiggle, scroll up a bit, pause — looks very natural.
    """
    behaviour = random.choices(
        ["wiggle", "scroll_up", "idle", "nothing"],
        weights=[20, 15, 30, 35]
    )[0]

    if behaviour == "wiggle":
        human_mouse_move(page)
    elif behaviour == "scroll_up":
        # Scroll up a tiny bit then back down — humans do this
        _wheel(page, -random.randint(1, 3) * _NOTCH)
        human_pause(0.5, 1.5)
        _wheel(page, random.randint(2, 3) * _NOTCH)
        human_pause(0.5, 1.0)
    elif behaviour == "idle":
        human_pause(1.5, 4.0)   # longer "reading" pause


# ─────────────────────────────────────────────────────────────────────────────
# URL BUILDER
# ─────────────────────────────────────────────────────────────────────────────

def effective_query(hashtag_query: str) -> str:
    """The query as searched: your own, or narrowed with Boolean terms when LINKEDIN_SMART_QUERY is set."""
    from engine.linkedin.query import smart_query
    return smart_query(hashtag_query, Config.LINKEDIN_SMART_PARTS, Config.own_title_words(),
                       Config.MAX_TARGET_EXPERIENCE)


def build_search_url(hashtag_query: str, date_filter: str) -> str:
    """LinkedIn content search URL. With LINKEDIN_SMART_QUERY / LINKEDIN_SORT / LINKEDIN_CONTENT_TYPE unset it is
    the same URL as always (the schema that returned 246 posts)."""
    from engine.linkedin.query import search_url
    return search_url(effective_query(hashtag_query), date_filter, Config.LINKEDIN_SORT, Config.LINKEDIN_CONTENT_TYPE)


# ─────────────────────────────────────────────────────────────────────────────
# MAIN SCRAPER
# ─────────────────────────────────────────────────────────────────────────────

_NOISE_LINES = {
    "like", "comment", "repost", "send", "follow", "+ follow",
    "copy", "more", "feed post", "activate to view larger image,",
}
_NOISE_SUBSTRINGS = ("subtitles", "descriptions off", "dialog", "playback", "feed post")


def _clean_post_text(raw_text: str) -> str:
    """Strip LinkedIn UI chrome and accessibility noise from extracted post text."""
    lines = []
    for line in raw_text.split("\n"):
        cleaned = line.strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if low in _NOISE_LINES or any(skip in low for skip in _NOISE_SUBSTRINGS):
            continue
        lines.append(cleaned)
    return "\n".join(lines)


def _navigate_like_human(page: Page, url: str) -> bool:
    """
    Navigate to URL with human-like pre/post behaviour.
    Avoids robotic instant navigation pattern.
    """
    # Occasionally move mouse before navigating
    if random.random() > 0.5:
        human_mouse_move(page)
        human_pause(0.3, 0.8)

    if not resilient_goto(page, url, timeout_ms=45000):
        return False

    # Simulate page load reading time
    human_pause(2.5, 4.5)

    # Initial mouse movement after page load
    human_mouse_move(page)
    human_pause(0.8, 1.8)
    return True


def scrape_posts_for_hashtag(page: Page, hashtag_query: str, date_filter: str = "",
                             known: set[str] | None = None) -> list[dict]:
    """
    Scrape LinkedIn posts for a search query (hashtag or plain text keywords) with full human behaviour.
    Uses robust action-bar anchoring that works across modern LinkedIn layouts.
    date_filter: this query's date filter (default: from LINKEDIN_SCRAPE_DAYS).
    known: links / text hashes of posts already saved (LINKEDIN_INCREMENTAL). Those are skipped while scrolling and
    don't count toward MAX_POSTS_PER_SEARCH; a few scrolls that bring only those end the query.
    """
    from engine.linkedin.incremental import dedup_key, is_known, label
    from engine.linkedin.query import SORTS

    date_filter = date_filter or Config.get_linkedin_date_filter()
    url = build_search_url(hashtag_query, date_filter)

    log.info(f"\n[Scraper] 🔍 Search Query: '{hashtag_query}' | {label(date_filter)}")
    searched = effective_query(hashtag_query)
    if searched != hashtag_query.strip():
        log.info(f"[Scraper]    searched as: {searched}")

    if not _navigate_like_human(page, url):
        if _browser_gone(page):                      # not a slow page: the window is gone (don't mark it searched)
            raise BrowserClosedError("the browser window was closed")
        log.warning(f"[Scraper] ⚠️  Timed out loading search page for '{hashtag_query}' — skipping query.")
        return []

    if any(p in page.url for p in ["/login", "/authwall", "/checkpoint", "/challenge"]):
        raise SessionInterruptedError(f"LinkedIn redirected to {page.url[:80]}")

    # Wait briefly for LinkedIn SPA search cards or 'no results' state to render
    try:
        page.wait_for_selector(
            "button[aria-label*='eaction'], button[aria-label*='ike'], .search-no-results__image",
            timeout=10000,
        )
    except Exception:
        pass

    posts_data: list[dict] = []
    seen_keys     = set()
    scroll_count  = 0
    max_scrolls   = (Config.MAX_POSTS_PER_SEARCH // 3) + 8
    no_new_streak = 0
    known_skipped = 0
    # Newest-first results: once a few scrolls bring only posts you have, everything further down is older.
    newest_first  = SORTS.get((Config.LINKEDIN_SORT or "").strip().lower()) == "date_posted"
    streak_limit  = 3 if (known is not None and newest_first) else 5
    pause_base    = max(1.0, Config.SCROLL_PAUSE_TIME)
    last_load     = "grew"        # the first look at the page counts as a fresh batch
    stalls        = 0             # rounds in a row where the bottom was reached and nothing more loaded
    notes: set[str] = set()       # one-time log notes for this query

    while len(posts_data) < Config.MAX_POSTS_PER_SEARCH and scroll_count < max_scrolls:

        if any(p in page.url for p in ["/login", "/authwall", "/checkpoint", "/challenge"]):
            raise SessionInterruptedError(f"LinkedIn redirected mid-scroll to {page.url[:80]}")

        # ── Diagnostic check on first scroll ──────────────────────────────
        if scroll_count == 0:
            try:
                debug_info = page.evaluate("""() => {
                    const btnCount = document.querySelectorAll("button").length;
                    const urnCount = document.querySelectorAll("[data-urn*='urn:li:']").length;
                    const searchResults = document.querySelectorAll("li.reusable-search__result-container, div.reusable-search__result-container").length;
                    const feedCards = document.querySelectorAll("div.feed-shared-update-v2, div[data-view-name*='feed-full-update']").length;
                    const noResults = document.querySelectorAll(".search-no-results__image, .search-reusable-search-no-results").length;
                    const reactBtns = document.querySelectorAll("button[aria-label*='react' i], button[aria-label*='like' i]").length;
                    return {
                        reactBtns,
                        title: document.title || "",
                        url: window.location.href || "",
                        btnCount,
                        urnCount,
                        searchResults,
                        feedCards,
                        noResults,
                        bodyPreview: (document.body.innerText || "").slice(0, 200).replace(/\\s+/g, " ")
                    };
                }""")
                if isinstance(debug_info, dict):
                    log.info(f"[Scraper Debug] Search page: '{debug_info.get('title', '')}' | Posts (reaction buttons): {debug_info.get('reactBtns', 0)} | ResultCards: {debug_info.get('searchResults', 0)} | FeedCards: {debug_info.get('feedCards', 0)} | Buttons: {debug_info.get('btnCount', 0)} | NoResults: {debug_info.get('noResults', 0)}")
                    if not debug_info.get('reactBtns') and debug_info.get('searchResults', 0) == 0 and debug_info.get('feedCards', 0) == 0:
                        log.info(f"[Scraper Debug] Page text preview: {debug_info.get('bodyPreview', '')[:150]}")
            except Exception as e:
                log.info(f"[Scraper Debug] Note: {e}")

        # ── 1. Expand truncated post text ('...see more' toggles only) ─
        try:
            page.evaluate("""() => {
                const toggles = new Set([
                    ...document.querySelectorAll(
                        "button.feed-shared-inline-show-more-text__see-more-less-toggle, button[aria-label*='see more' i]"
                    ),
                    ...Array.from(document.querySelectorAll("button, span")).filter(el => {
                        const txt = (el.innerText || "").trim().toLowerCase();
                        return txt.length > 0 && txt.length <= 20 && /^(?:(?:…|\\.{3})\\s*(?:see\\s+)?more|see\\s+more)$/.test(txt);
                    })
                ]);
                toggles.forEach(btn => {
                    try { btn.click(); } catch(e) {}
                });
            }""")
            human_pause(0.4, 0.8)
        except Exception as e:
            _reraise_if_closed(page, e)

        # ── 2. Extract cards anchored to the Action / Reaction bar ────────
        try:
            extracted_batch = page.evaluate(r"""() => {
                // Find reaction buttons (supports new reaction-count icon buttons and classic 'Like' text)
                const actionBtns = Array.from(document.querySelectorAll("button")).filter(b => {
                    const aria = (b.getAttribute("aria-label") || "").toLowerCase();
                    const txt = (b.innerText || "").trim().toLowerCase();
                    return aria.includes("reaction") || aria.includes("react") || aria.includes("like") || txt === "like" || txt === "react";
                });

                const uniqueCards = [];
                const seenCards = new Set();

                actionBtns.forEach(btn => {
                    let p = btn;
                    for (let i = 0; i < 20; i++) {
                        if (!p || !p.parentElement || p.parentElement.tagName === "BODY" || p.parentElement.id === "root") break;
                        if (p.matches && p.matches("[data-urn*='urn:li:activity:'], [data-id*='urn:li:activity:'], [data-urn*='urn:li:ugcPost:']")) break;
                        const parentUrns = p.parentElement.querySelectorAll("[data-urn*='urn:li:activity:'], [data-urn*='urn:li:ugcPost:']").length;
                        const countLikes = p.parentElement.querySelectorAll("button[aria-label*='eaction'], button[aria-label*='ike']").length;
                        const txt = p.parentElement.innerText || "";
                        if (parentUrns > 1 || countLikes > 8 || txt.length > 5000) break;
                        p = p.parentElement;
                    }
                    if (!p || seenCards.has(p)) return;
                    seenCards.add(p);

                    // Extract poster name
                    let name = "Recruiter";
                    const nameLink = Array.from(p.querySelectorAll("a[href*='/in/']"))
                        .find(a => a.innerText && a.innerText.trim().length > 2 && !a.innerText.toLowerCase().includes("portfolio"));
                    if (nameLink) {
                        const rawText = nameLink.innerText.trim();
                        name = rawText.split("•")[0].split(String.fromCharCode(10))[0].trim() || "Recruiter";
                    }

                    // Extract poster subtitle / company snippet
                    let company = "";
                    const actorDesc = p.querySelector(
                        ".update-components-actor__description, .feed-shared-actor__description, .update-components-actor__sub-description"
                    );
                    if (actorDesc && actorDesc.innerText) {
                        company = actorDesc.innerText.split(String.fromCharCode(10))[0].trim().slice(0, 100);
                    }

                    // Extract post link or URN fallback
                    let postUrl = "";
                    const postLink = p.querySelector("a[href*='/feed/update/'], a[href*='/posts/'], a[href*='activity:'], a[href*='/jobs/view/']");
                    if (postLink && postLink.href) {
                        postUrl = postLink.href.split("?")[0];
                    } else {
                        const urnHolder = p.closest("[data-urn*='urn:li:'], [data-id*='urn:li:']") ||
                                          p.querySelector("[data-urn*='urn:li:'], [data-id*='urn:li:']");
                        if (urnHolder) {
                            const urn = urnHolder.getAttribute("data-urn") || urnHolder.getAttribute("data-id") || "";
                            const m = urn.match(/urn:li:(?:activity|ugcPost):\d+/);
                            if (m) postUrl = `https://www.linkedin.com/feed/update/${m[0]}/`;
                        }
                    }

                    // Prefer dedicated post commentary container over full card chrome
                    let postText = "";
                    const commentarySelectors = [
                        "[data-test-id='main-feed-activity-card__commentary']",
                        ".feed-shared-update-v2__description",
                        ".update-components-text",
                        ".feed-shared-inline-show-more-text",
                        "div.update-components-update-v2__commentary",
                    ];
                    for (const sel of commentarySelectors) {
                        const el = p.querySelector(sel);
                        if (el && el.innerText && el.innerText.trim().length >= 20) {
                            postText = el.innerText.trim();
                            break;
                        }
                    }
                    if (!postText) {
                        postText = p.innerText || "";
                    }

                    uniqueCards.push({
                        name: name,
                        profile_url: nameLink ? nameLink.href.split("?")[0] : "",
                        company: company,
                        post_url: postUrl,
                        text: postText
                    });
                });

                // Secondary pass: direct card containers in case action buttons vary
                const directContainers = Array.from(document.querySelectorAll(
                    "li.reusable-search__result-container, div.reusable-search__result-container, [data-urn*='urn:li:activity:'], [data-urn*='urn:li:ugcPost:'], div.feed-shared-update-v2, div[data-view-name*='feed-full-update'], div[data-view-name*='search-entity-result']"
                ));
                directContainers.forEach(card => {
                    if (seenCards.has(card)) return;
                    seenCards.add(card);
                    let name = "Recruiter";
                    const nameLink = Array.from(card.querySelectorAll("a[href*='/in/']"))
                        .find(a => a.innerText && a.innerText.trim().length > 2 && !a.innerText.toLowerCase().includes("portfolio"));
                    if (nameLink) {
                        const rawText = nameLink.innerText.trim();
                        name = rawText.split("•")[0].split(String.fromCharCode(10))[0].trim() || "Recruiter";
                    }
                    let company = "";
                    const actorDesc = card.querySelector(".update-components-actor__description, .feed-shared-actor__description, .update-components-actor__sub-description");
                    if (actorDesc && actorDesc.innerText) {
                        company = actorDesc.innerText.split(String.fromCharCode(10))[0].trim().slice(0, 100);
                    }
                    let postUrl = "";
                    const postLink = card.querySelector("a[href*='/feed/update/'], a[href*='/posts/'], a[href*='activity:'], a[href*='/jobs/view/']");
                    if (postLink && postLink.href) {
                        postUrl = postLink.href.split("?")[0];
                    } else {
                        const urnHolder = card.closest("[data-urn*='urn:li:'], [data-id*='urn:li:']") || card.querySelector("[data-urn*='urn:li:'], [data-id*='urn:li:']");
                        if (urnHolder) {
                            const urn = urnHolder.getAttribute("data-urn") || urnHolder.getAttribute("data-id") || "";
                            const m = urn.match(/urn:li:(?:activity|ugcPost):\d+/);
                            if (m) postUrl = `https://www.linkedin.com/feed/update/${m[0]}/`;
                        }
                    }
                    let postText = "";
                    const commentarySelectors = [
                        "[data-test-id='main-feed-activity-card__commentary']",
                        ".feed-shared-update-v2__description",
                        ".update-components-text",
                        ".feed-shared-inline-show-more-text",
                        "div.update-components-update-v2__commentary",
                    ];
                    for (const sel of commentarySelectors) {
                        const el = card.querySelector(sel);
                        if (el && el.innerText && el.innerText.trim().length >= 20) {
                            postText = el.innerText.trim();
                            break;
                        }
                    }
                    if (!postText) postText = card.innerText || "";
                    if (postText.trim().length >= 20) {
                        uniqueCards.push({
                            name: name,
                            profile_url: nameLink ? nameLink.href.split("?")[0] : "",
                            company: company,
                            post_url: postUrl,
                            text: postText
                        });
                    }
                });

                return uniqueCards;
            }""")
        except Exception as e:
            _reraise_if_closed(page, e)
            log.warning(f"[Scraper] ⚠️ Extraction error: {e}")
            extracted_batch = []

        before_count = len(posts_data)

        for raw_item in extracted_batch:
            raw_text = raw_item.get("text", "").strip()
            if not raw_text or len(raw_text) < 15:
                continue

            clean_text = _clean_post_text(raw_text)
            if len(clean_text) < 15:
                continue

            # Deduplication key: the link, else a fingerprint that ignores the age label ("15m •" → "16m •")
            key = dedup_key(raw_item.get("post_url") or "", clean_text)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            if known is not None and is_known(raw_item.get("post_url") or "", clean_text, known):
                known_skipped += 1          # saved in an earlier run: no place in this query's 50
                continue

            post_record = {
                "post_text": clean_text,
                "poster_name": raw_item.get("name") or "Recruiter",
                "poster_profile_url": raw_item.get("profile_url") or "",
                "company": raw_item.get("company") or "",
                "post_url": raw_item.get("post_url") or "",
                "hashtags": re.findall(r"#\w+", clean_text),
                "scraped_at": datetime.utcnow().isoformat(),
                "search_query": hashtag_query,          # which of your queries found it (--query-report)
            }
            posts_data.append(post_record)

            display_preview = clean_text[:70].replace('\n', ' ')
            log.info(f"[Scraper] 📌 Post #{len(posts_data)} collected: {post_record['poster_name']} - '{display_preview}...'")

            if len(posts_data) >= Config.MAX_POSTS_PER_SEARCH:
                break

        # ── Check if new posts were found ─────────────────────
        # Only a freshly loaded batch can bring new posts: rounds still scrolling through a tall batch don't count.
        if len(posts_data) > before_count:
            no_new_streak = 0
        elif last_load == "grew":
            no_new_streak += 1
            if no_new_streak >= streak_limit:
                log.info("[Scraper] No new posts after several scrolls — stopping.")
                break

        log.info(f"[Scraper] 📄 Total collected so far: {len(posts_data)} posts")
        if len(posts_data) >= Config.MAX_POSTS_PER_SEARCH:
            break

        # ── Check 'no results' indicator ──────────────────────
        if page.query_selector(".search-no-results__image"):
            log.info("[Scraper] LinkedIn says: no more results.")
            break

        # ── Scroll to the bottom of the loaded results and wait for the next batch ──
        log.info("[Scraper] ⏳ Scrolling down to load more posts...")
        last_load = _load_more_results(page, pause_base, notes, retry=stalls > 0)
        if last_load == "end":
            stalls += 1
            if stalls >= 2:
                log.info("[Scraper] Reached the end of the results — no more posts load.")
                break
            log.info("[Scraper] Nothing new loaded yet — trying once more...")
        else:
            stalls = 0

        if random.random() < 0.2:
            random_idle_behaviour(page)

        scroll_count += 1

    skipped_note = f" ({known_skipped} you already have, skipped)" if known_skipped else ""
    log.info(f"[Scraper] ✅ '{hashtag_query}' → {len(posts_data)} posts scraped{skipped_note}")
    return posts_data


_MEDIA_TYPES = {"image", "media"}

# Images & videos are skipped with Chrome's own URL blocklist (DevTools Network.setBlockedURLs), NOT page.route():
#   · page.route() turns OFF the browser cache → LinkedIn's multi-MB scripts were re-downloaded on every search
#   · page.route() needs a Python callback per request → requests froze whenever the script slept
# The blocklist runs inside Chrome: cache stays on, nothing waits for Python.
# Chrome matches each pattern as a PREFIX (anything may follow — verified: "*.png" also blocks "/x.png.html" and
# "/api?file=a.png"). So every pattern is pinned to LinkedIn's MEDIA domain (licdn.com); the feed/search API lives
# on www.linkedin.com and can never match.
_MEDIA_EXTS = ("jpg", "jpeg", "png", "gif", "webp", "avif", "svg", "mp4", "webm", "m3u8")
MEDIA_URL_PATTERNS = [
    "*://media.licdn.com/dms/image/*",       # post images, avatars, company logos (no file extension)
    "*://media.licdn.com/media/*",
    "*://media-exp*.licdn.com/*",
    "*://dms.licdn.com/playlist/*",          # videos
    *(f"*://*.licdn.com/*.{ext}" for ext in _MEDIA_EXTS),
]


def _block_media(route) -> None:
    """Resource-type filter (kept for tests/other tools). The scraper itself uses _start_media_block()."""
    if route.request.resource_type in _MEDIA_TYPES:
        route.abort()
    else:
        route.continue_()


def _start_media_block(page, patterns: list[str] | None = None):
    """Turn on Chrome's media blocklist for this page. Returns a stop() function (raises if unavailable)."""
    session = page.context.new_cdp_session(page)
    session.send("Network.enable")
    session.send("Network.setBlockedURLs", {"urls": list(patterns or MEDIA_URL_PATTERNS)})

    def stop():
        try:
            session.send("Network.setBlockedURLs", {"urls": []})
            session.detach()
        except Exception:
            pass
    return stop


def run_scraper(page: Page, on_batch=None, skip_query=None, on_query_done=None,
                date_filter_for=None, known: set[str] | None = None) -> list[dict]:
    """
    Master scraper: iterates all unique configured search queries.
    on_batch(posts): called after EACH query with that query's new (globally deduplicated) posts, so the
    caller can save them immediately — then nothing is held in memory and an interrupted run loses at most
    the query in progress. Without on_batch, returns the full deduplicated list (old behaviour).
    skip_query(query) -> bool: queries already searched recently are skipped (resume after a restart).
    on_query_done(query, posts_found): called after a query's posts were handed to on_batch — the checkpoint.
    date_filter_for(query) -> str and known (LINKEDIN_INCREMENTAL): each query's date filter since its last search,
    and the posts already saved, skipped while scrolling. Posts handed over in this run are added to `known`.
    """
    # Images/videos are only skipped while reading the feed — never during login or security checks
    # (those are handled before this function, and a checkpoint mid-scrape stops the run).
    global _PUMP_PAGE
    _PUMP_PAGE = page
    stop_media_block = None
    if getattr(Config, "LINKEDIN_BLOCK_MEDIA", False):
        try:
            stop_media_block = _start_media_block(page)
            log.info("[Scraper] 🖼️  Images & videos are skipped while scraping (LINKEDIN_BLOCK_MEDIA=true)")
        except Exception as err:     # non-Chromium browser etc. — never fall back to page.route (kills the cache)
            log.info(f"[Scraper] ℹ️  Media skipping not available here ({err}) — continuing normally")
    try:
        return _scrape_queries(page, on_batch, skip_query, on_query_done, date_filter_for, known)
    finally:
        _PUMP_PAGE = None
        if stop_media_block:
            stop_media_block()


def _scrape_queries(page: Page, on_batch, skip_query=None, on_query_done=None, date_filter_for=None,
                    known: set[str] | None = None) -> list[dict]:
    from engine.linkedin.incremental import dedup_key, post_keys

    all_posts: list[dict] = []     # only filled when there is no on_batch (old behaviour)
    all_keys: set[str] = set()     # dedup keys only (~100 bytes per post) — kept across queries
    total = 0

    # Deduplicate search queries while preserving order
    unique_queries = []
    seen_queries = set()
    for q in Config.LINKEDIN_HASHTAGS:
        q_norm = q.strip()
        if q_norm and q_norm.lower() not in seen_queries:
            seen_queries.add(q_norm.lower())
            unique_queries.append(q_norm)

    # Resume: drop queries already searched recently (no waiting/scrolling for them at all)
    if skip_query is not None:
        done_before = [q for q in unique_queries if skip_query(q)]
        if done_before:
            unique_queries = [q for q in unique_queries if q not in done_before]
            log.info(f"[Scraper] ⏭️  Skipping {len(done_before)} queries already searched recently "
                  f"({len(unique_queries)} left) — use --rescrape to search them again")
        if not unique_queries:
            log.info("[Scraper] ✅ Every query was searched recently — nothing new to scrape.")
            return all_posts

    for i, hashtag_query in enumerate(unique_queries):
        extra: dict = {}                                   # only when incremental: the plain call stays as it was
        if date_filter_for is not None:
            extra["date_filter"] = date_filter_for(hashtag_query)
        if known is not None:
            extra["known"] = known
        try:
            posts = scrape_posts_for_hashtag(page, hashtag_query, **extra)
        except SessionInterruptedError as e:
            log.info(f"\n[Scraper] 🛑 LinkedIn session interrupted ({e})")
            log.info("[Scraper]    Stopping further queries cleanly instead of looping on a logged-out browser.")
            cookie_file = Config.get_cookie_file()
            if os.path.exists(cookie_file):
                try:
                    os.remove(cookie_file)
                    log.info("[Scraper]    Removed expired cookies.json — next run will re-authenticate.")
                except OSError:
                    pass
            break

        fresh = []
        for post in posts:
            key = dedup_key(post.get("post_url") or "", post["post_text"])
            if key not in all_keys:
                all_keys.add(key)
                fresh.append(post)
        total += len(fresh)
        if on_batch is not None:
            if fresh:
                on_batch(fresh)          # saved now → survives a stop/crash later in the run
        else:
            all_posts.extend(fresh)
        if known is not None:                              # handed over → later queries skip them while scrolling
            for post in fresh:
                known.update(post_keys(post.get("post_url") or "", post.get("post_text") or ""))
        if on_query_done is not None:
            on_query_done(hashtag_query, len(posts))   # checkpoint only AFTER the posts were saved
        del posts, fresh

        # Human-like gap between different searches
        if i < len(unique_queries) - 1:
            gap = random.uniform(6.0, 14.0)
            log.info(f"\n[Scraper] ⏳ Waiting {gap:.1f}s before next search query (human behaviour)...")
            human_scroll(page, intensity="slow")
            remaining = gap - 2.0
            if remaining > 0:
                _sleep(remaining)

    log.info(f"\n[Scraper] 🎯 Total unique posts: {total}")
    return all_posts
