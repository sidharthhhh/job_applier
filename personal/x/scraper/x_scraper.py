"""
personal/x/scraper/x_scraper.py
Read one X search: open it, scroll in small steps like a person, read the post cards (Latest tab) or person cards
(People tab). Only search is used, never the home feed. The bot reads; it never likes, follows or reposts.

  - Top tab (f=top) is X's most popular posts first: X Trends reads it for what is going viral (--x-trends).
    Each post's numbers (replies, reposts, likes, bookmarks, views, quotes) and its author's followers come from
    X's own page data, else from the action bar's labels.
  - Latest tab (f=live) is newest first, so a search stops after X_STOP_AFTER_KNOWN saved posts in a row: everything
    below is older and was read before. --rescrape reads the top N again.
  - Reposts and ads are skipped (a repost isn't the author's own post; the original turns up in its own search).
  - After every page and every scroll, a captcha / locked-account / "Something went wrong" page stops the run.
  - X changes its page markup often: every selector is in CARD_SELECTORS, and a page that shows posts but yields
    none raises XMarkupError ("0 posts read from a page showing 8") instead of silently reading nothing.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote

from playwright.sync_api import Page

from engine.browser.chrome import resilient_goto, show_status
from engine.core.log import get_logger
from engine.core.paths import data_path
from personal.x.scraper.session_manager import (
    XBlockedError,
    XSessionError,
    _path,
    ensure_not_blocked,
    login_command,
)

log = get_logger(__name__)
TAG = "[X]"

TABS = {"latest": "live", "people": "user", "top": "top"}

# Each entry covers X's new page code (Dec 2026: a post is div[role=article] with data-href, its parts named in
# aria-labelledby: -author, -time, -text, -social, -promoted, -attachments) and the older one (data-testid).
CARD_SELECTORS = {
    "post": 'article[data-testid="tweet"], [role="article"][data-href*="/status/"]',
    "post_text": '[data-testid="tweetText"], div[dir="auto"][lang]',
    "user_name": '[data-testid="User-Name"]',
    "social_context": '[data-testid="socialContext"]',
    "card_link": '[data-testid="card.wrapper"] a[href], a[href^="https://t.co/"]',
    "person": '[data-testid="UserCell"], main li [role="link"][data-href]',
    "empty": '[data-testid="emptyState"]',
    "column": '[data-testid="primaryColumn"], main',
}
# X's "No results for "…"" (the new page code has no marker for it, only the words)
_NO_RESULTS_TEXT = re.compile(r'no results for\s+["\u201c]', re.IGNORECASE)
_SHOW_MORE = re.compile(r"\s*\bShow more\s*$")
# X's timeline error ("Something went wrong. Try reloading." + Retry): usually a rate limit. Never retried in a loop.
_ERROR_TEXT = re.compile(r"something went wrong\.?\s*try reloading|rate limit exceeded", re.IGNORECASE)
_STATUS = re.compile(r"^/([A-Za-z0-9_]{1,15})/status/(\d{5,25})")
_HANDLE_PATH = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/?$", re.IGNORECASE)
_HASHTAG_PATH = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/hashtag/([^/?#]+)", re.IGNORECASE)
_RESERVED = {"home", "explore", "search", "i", "settings", "messages", "notifications", "compose", "hashtag"}
_PERSON_NOISE = {"follow", "following", "follows you", "click to follow", "unfollow", "subscribe", "verified"}

# One evaluate() per batch: the raw text of every card. Python turns it into posts (normalize_post), so the parsing
# is testable without a browser.
_READ_POSTS_JS = """(sel) => Array.from(document.querySelectorAll(sel.post))
 .filter((a) => !(a.parentElement && a.parentElement.closest(sel.post)))      // a quoted post is part of its card
 .map((a) => {
  const ids = (a.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean);
  const part = (suffix) => { const id = ids.find((i) => i.endsWith(suffix));
                             const e = id ? document.getElementById(id) : null; return e && a.contains(e) ? e : null; };
  const t = a.querySelector('time');
  const link = t ? t.closest('a') : null;
  const statusHref = link ? link.getAttribute('href') : (a.getAttribute('data-href') || '');
  const handle = (statusHref.match(/^\\/([A-Za-z0-9_]{1,15})\\/status\\//) || [])[1] || '';
  const user = a.querySelector(sel.user_name) || part('-author');
  const text = part('-text') || a.querySelector(sel.post_text);
  const social = a.querySelector(sel.social_context) || part('-social');
  const promoted = part('-promoted');
  const links = text ? Array.from(text.querySelectorAll('a[href]')).map((x) => ({href: x.href, text: x.innerText}))
                     : [];
  const cards = Array.from(a.querySelectorAll(sel.card_link)).filter((x) => !(text && text.contains(x)))
                     .map((x) => ({href: x.href, text: x.innerText}));
  let names = user ? Array.from(user.querySelectorAll('a[href]')).map((x) => x.innerText) : [];
  if (!names.length && handle) {
    names = Array.from(a.querySelectorAll('a[href]')).filter((x) => x.getAttribute('href') === '/' + handle)
                 .map((x) => x.innerText);
  }
  const bar = Array.from(a.querySelectorAll('[role="group"][aria-label]')).pop();
  return {names: names, status_href: statusHref, datetime: t ? t.getAttribute('datetime') : '',
          stats: bar ? bar.getAttribute('aria-label') : '', media: Boolean(part('-attachments')),
          user_text: user ? user.innerText : '', text: text ? text.innerText : '',
          social: social ? social.innerText : '', links: links, cards: cards,
          ad: Boolean(promoted && promoted.innerText.trim()) ||
              (!t && !a.getAttribute('data-href') && /(^|\\n)\\s*(Ad|Promoted)\\s*(\\n|$)/.test(a.innerText))};
})"""

_READ_PEOPLE_JS = """(sel) => Array.from(document.querySelectorAll(sel.person)).map((c) => {
  const a = Array.from(c.querySelectorAll('a[href]')).find((x) => /^\\/[A-Za-z0-9_]{1,15}$/.test(x.getAttribute('href')));
  return {href: a ? a.getAttribute('href') : '', text: c.innerText};
})"""


class XMarkupError(XSessionError):
    """X's page markup changed: posts are on the page but none could be read. CARD_SELECTORS needs updating."""


@dataclass
class SearchResult:
    query: str
    tab: str
    items: list[dict] = field(default_factory=list)     # posts (latest) or people (people), new ones only
    read: int = 0                                       # cards read, new + already saved (counts toward caps)
    known: int = 0                                      # already saved
    stopped: str = ""                                   # why reading ended
    newest_id: int = 0                                  # newest post id seen (latest tab)
    error: XSessionError | None = None                  # a check page / markup change ended it: stop the run
    blank: bool = False                                 # the page showed nothing at all (no posts, no "No results")


def search_url(query: str, tab: str = "latest") -> str:
    """The x.com search page for `query` on the Latest (f=live) or People (f=user) tab."""
    return f"https://x.com/search?q={quote(query, safe='')}&src=typed_query&f={TABS[tab]}"


# ── Turning card text into records (no browser) ─────────────────
def _iso(value: str) -> str:
    try:
        return datetime.fromisoformat((value or "").replace("Z", "+00:00")).astimezone(UTC).isoformat()
    except ValueError:
        return ""


def id_time(post_id: str) -> str:
    """When a post was made, from its id (X ids carry the time: ms since X's epoch in the high bits)."""
    try:
        ms = (int(post_id) >> 22) + 1288834974657
        return datetime.fromtimestamp(ms / 1000, UTC).isoformat() if ms > 1288834974657 else ""
    except (ValueError, OverflowError, OSError):
        return ""


def _author(names: list[str], user_text: str, handle: str) -> str:
    """The display name: the profile link's text (not the @handle or the time), else the first plain line."""
    for name in names or []:
        name = " ".join((name or "").split())
        if name and not name.startswith("@") and not re.fullmatch(r"\d+[smhd]|\w{3} \d{1,2}(, \d{4})?", name):
            return name
    for line in (user_text or "").splitlines():
        line = line.strip()
        if line and not line.startswith("@") and line not in ("·", "Verified account"):
            return line
    return handle


_STAT_WORDS = {"repl": "replies", "repost": "reposts", "retweet": "reposts", "like": "likes", "bookmark": "bookmarks",
               "view": "views", "quote": "quotes"}
_STAT_RE = re.compile(r"([\d][\d.,]*)\s*([KMB])?\s+(repl\w*|reposts?|retweets?|likes?|bookmarks?|views?|quotes?)",
                      re.IGNORECASE)


def _count(number: str, unit: str | None = None) -> int:
    """'1,234' → 1234, '1.2' + 'K' → 1200."""
    try:
        value = float(number.replace(",", ""))
    except ValueError:
        return 0
    return int(value * {"K": 1e3, "M": 1e6, "B": 1e9}.get((unit or "").upper(), 1))


def parse_stats(label: str) -> dict[str, int]:
    """The action bar's label ('12 replies, 34 reposts, 567 likes, 8 bookmarks, 9101 views') → numbers."""
    out: dict[str, int] = {}
    for num, unit, word in _STAT_RE.findall(label or ""):
        key = next((v for k, v in _STAT_WORDS.items() if word.lower().startswith(k)), "")
        if key:
            out[key] = _count(num, unit)
    return out


def normalize_post(raw: dict) -> dict | None:
    """A post record from one card's raw text, or None for reposts, ads and cards without their own link."""
    if raw.get("ad") or re.search(r"\breposted\b", raw.get("social") or "", re.IGNORECASE):
        return None
    m = _STATUS.match(raw.get("status_href") or "")
    if not m:
        return None
    handle, post_id = m.group(1), m.group(2)
    links, hashtags, mentions = [], [], []
    for link in list(raw.get("links") or []) + list(raw.get("cards") or []):
        href, text = (link.get("href") or "").strip(), (link.get("text") or "").strip()
        if not href:
            continue
        tag, person = _HASHTAG_PATH.match(href), _HANDLE_PATH.match(href)
        if tag:
            hashtags.append(tag.group(1).lower())
        elif person and person.group(1).lower() not in _RESERVED:
            mentions.append(person.group(1))
        elif not re.match(r"^https?://(?:www\.)?(?:x|twitter)\.com/", href, re.IGNORECASE):
            # t.co short links keep what X shows ("acme.example/jobs/12…"); Phase 5 follows them
            links.append({"url": href, "shown": text.replace("…", "").strip()})
    unique: dict[str, dict] = {}
    for lk in links:
        unique.setdefault(lk["url"], lk)                 # each link once, in the order shown
    extra: dict = {}
    stats = parse_stats(raw.get("stats") or "")
    if stats:
        extra["metrics"] = stats
    if raw.get("media"):
        extra["media"] = ["attachment"]
    return extra | {
        "post_id": post_id,
        "post_url": f"https://x.com/{handle}/status/{post_id}",
        "author": {"handle": handle, "name": _author(raw.get("names") or [], raw.get("user_text", ""), handle),
                   "profile_url": f"https://x.com/{handle}"},
        "created_at": _iso(raw.get("datetime", "")) or id_time(post_id),
        "text": _SHOW_MORE.sub("", (raw.get("text") or "").strip()),
        "links": list(unique.values()),
        "hashtags": sorted(set(hashtags)),
        "mentions": sorted(set(mentions), key=str.lower),
    }


def extract_graphql_tweets(payload) -> dict[str, dict]:
    """Walk an X SearchTimeline GraphQL JSON payload and return {post_id: {text, links, created_at, metrics,
    followers, verified, media, is_quote, lang}}."""
    tweets: dict[str, dict] = {}

    def _walk(node) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
            return
        if not isinstance(node, dict):
            return
        if node.get("__typename") == "Tweet" or ("rest_id" in node and "legacy" in node):
            pid = str(node.get("rest_id") or "")
            legacy = node.get("legacy") or {}
            if pid and isinstance(legacy, dict) and legacy.get("full_text"):
                note = (((node.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {})
                full_text = note.get("text") or legacy.get("full_text") or ""
                ent_sets = [legacy.get("entities") or {}, note.get("entity_set") or {}]
                expanded_links = []
                for ents in ent_sets:
                    for u in ents.get("urls") or []:
                        exp = (u.get("expanded_url") or u.get("url") or "").strip()
                        if exp and not re.match(r"^https?://(?:www\.)?(?:x|twitter)\.com/", exp, re.I):
                            expanded_links.append({"url": exp, "shown": (u.get("display_url") or "").strip()})
                created = ""
                raw_dt = legacy.get("created_at") or ""
                if raw_dt:
                    try:
                        created = datetime.strptime(raw_dt, "%a %b %d %H:%M:%S %z %Y").astimezone(UTC).replace(
                            tzinfo=None).isoformat(timespec="seconds") + "Z"
                    except ValueError:
                        created = ""
                tweets[pid] = {"text": full_text.strip(), "links": expanded_links, "created_at": created,
                               **_graphql_numbers(node, legacy)}
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v)

    _walk(payload)
    return tweets


def _graphql_numbers(node: dict, legacy: dict) -> dict:
    """A post's public numbers from X's page data, and its author's followers."""
    def num(value) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    metrics = {"replies": num(legacy.get("reply_count")), "reposts": num(legacy.get("retweet_count")),
               "likes": num(legacy.get("favorite_count")), "quotes": num(legacy.get("quote_count")),
               "bookmarks": num(legacy.get("bookmark_count")), "views": num((node.get("views") or {}).get("count"))}
    user = (((node.get("core") or {}).get("user_results") or {}).get("result") or {})
    media = [m.get("type", "") for m in ((legacy.get("extended_entities") or {}).get("media") or []) if m.get("type")]
    return {"metrics": metrics, "followers": num((user.get("legacy") or {}).get("followers_count")),
            "verified": bool(user.get("is_blue_verified")), "media": media,
            "is_quote": bool(legacy.get("is_quote_status")), "lang": legacy.get("lang") or ""}


def _merge_graphql(rec: dict, gql: dict) -> dict:
    """Enrich a DOM-normalized post with untruncated GraphQL text, expanded URLs, and exact timestamp."""
    if len(gql.get("text") or "") > len(rec.get("text") or ""):
        rec["text"] = gql["text"]
    if gql.get("created_at") and not rec.get("created_at"):
        rec["created_at"] = gql["created_at"]
    if any((gql.get("metrics") or {}).values()):
        rec["metrics"] = gql["metrics"]                  # X's own numbers beat the action bar's labels
    if gql.get("followers"):
        rec["author"] = {**(rec.get("author") or {}), "followers": gql["followers"],
                         "verified": bool(gql.get("verified"))}
    for key in ("media", "is_quote", "lang"):
        if gql.get(key):
            rec[key] = gql[key]
    if gql.get("links"):
        existing = {lk["url"]: lk for lk in rec.get("links") or []}
        for lk in gql["links"]:
            existing.setdefault(lk["url"], lk)
        # Drop t.co short links if we now have expanded URLs for the tweet
        expanded = [lk for lk in existing.values() if not lk["url"].startswith("https://t.co/")]
        rec["links"] = expanded if expanded else list(existing.values())
    return rec


def normalize_person(raw: dict) -> dict | None:
    """A person record from one People-tab card: handle, name, bio (as shown). None without a handle."""
    m = re.match(r"^/([A-Za-z0-9_]{1,15})$", raw.get("href") or "")
    if not m or m.group(1).lower() in _RESERVED:
        return None
    handle = m.group(1)
    lines = [ln.strip() for ln in (raw.get("text") or "").splitlines() if ln.strip()]
    name = next((ln for ln in lines if not ln.startswith("@") and ln.lower() not in _PERSON_NOISE), handle)
    rest = [ln for ln in lines if ln != name and ln.lower() != f"@{handle.lower()}" and ln.lower() not in _PERSON_NOISE]
    return {"handle": handle, "name": name, "profile_url": f"https://x.com/{handle}", "bio": "\n".join(rest)}


# ── The browser part ────────────────────────────────────────────
def _pause(delay: tuple[float, float]) -> None:
    low, high = delay
    if high > 0:
        time.sleep(random.uniform(low, high))


def _check_page(page: Page) -> None:
    """Stop on a check page or X's timeline error (usually a rate limit: never hammered)."""
    ensure_not_blocked(page)
    try:
        column = page.locator(CARD_SELECTORS["column"])
        text = (column.first.inner_text(timeout=500) if column.count() else
                page.locator("body").inner_text(timeout=500))
    except Exception:
        return
    if page.locator(CARD_SELECTORS["post"]).count() == 0 and _ERROR_TEXT.search(text or ""):
        raise XBlockedError("X says \"Something went wrong. Try reloading.\" (usually too many requests). The run "
                            f"stopped; wait a few hours before the next one. {login_command()} --check shows the login.")


def _screenshot(page: Page, name: str) -> str:
    """Save what the window shows into the logs folder (stays on this PC); the file path, or ""."""
    try:
        import os
        folder = data_path("logs")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{datetime.now():%Y-%m-%d_%H%M%S}_{name}.png")
        page.screenshot(path=path)
        return path
    except Exception:
        return ""


def _no_results(page: Page, result: SearchResult, wait_s: float) -> None:
    """No cards came: say why, in words. Another page than the search stops the run (XSessionError)."""
    _check_page(page)                                   # a check / locked / sign-up page stops the run
    path = _path(page.url)
    if path and not path.startswith("/search"):
        raise XSessionError(f"X showed {path} instead of the search page. Look at the window with "
                            f"{login_command()} --open, then run again.")
    if _says_no_results(page):
        result.stopped = "no results (X says no post matches)"
        return
    result.blank = True
    shot = _screenshot(page, "x_search_blank")
    result.stopped = (f"nothing loaded in {wait_s:g}s: no posts and no \"No results\" from X"
                      + (f" (what the window showed: {shot})" if shot else ""))


def _says_no_results(page: Page) -> bool:
    """X shows its "No results for …" (a marker in the old page code, only the words in the new one)."""
    if page.locator(CARD_SELECTORS["empty"]).count():
        return True
    try:
        column = page.locator(CARD_SELECTORS["column"])
        text = column.first.inner_text(timeout=500) if column.count() else ""
    except Exception:
        return False
    return bool(_NO_RESULTS_TEXT.search(text or ""))


def _wait_for_results(page: Page, card: str, wait_s: float) -> bool:
    """True when cards are on the page, False when X shows its empty state / nothing came."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if page.locator(CARD_SELECTORS[card]).count():
            return True
        _check_page(page)
        if _says_no_results(page):
            return False
        time.sleep(0.4)
    return False


def _scroll(page: Page) -> None:
    """Smooth continuous auto-scroll: small micro-wheel steps so X lazy-loads cards naturally."""
    total = random.randint(550, 950)
    try:
        done = 0
        while done < total:
            step = min(total - done, random.randint(40, 90))
            page.mouse.wheel(0, step)
            done += step
            time.sleep(random.uniform(0.03, 0.08))
    except Exception:
        page.evaluate("window.scrollBy({top: 700, behavior: 'smooth'})")


HOME_URL = "https://x.com/home"


def warm_up(page: Page, scrolls: int, delay: tuple[float, float] = (1.5, 4.0)) -> None:
    """Scroll the home feed a little before the searches, like a person opening X. Reads and saves nothing.
    A check / locked / sign-up page stops the run (XBlockedError)."""
    if scrolls <= 0:
        return
    if not resilient_goto(page, HOME_URL, timeout_ms=45000, tag=TAG):
        return
    show_status(page, f"X Radar 🏠 scrolling the home feed first ({scrolls} scrolls; it reads nothing here)")
    ensure_not_blocked(page)
    log.info(f"{TAG} 🏠 Scrolling the home feed first ({scrolls} scrolls, reads nothing)")
    _pause(delay)
    for _ in range(scrolls):
        _scroll(page)
        _pause(delay)
        ensure_not_blocked(page)


def read_search(page: Page, query: str, tab: str = "latest", limit: int = 25, known: set[str] | None = None,
                since_id: int = 0, stop_after_known: int = 3, delay: tuple[float, float] = (3.0, 8.0),
                max_idle_scrolls: int = 3, wait_s: float = 20.0) -> SearchResult:
    """
    Open one search and read up to `limit` cards. `known` = ids (latest) or lower-case handles (people) already
    saved; on the Latest tab `stop_after_known` of them in a row (or ids <= since_id) end the search.
    """
    result = SearchResult(query=query, tab=tab)
    try:
        _read(page, result, limit, known or set(), since_id, stop_after_known, delay, max_idle_scrolls, wait_s)
    except XSessionError as e:                          # what was read before it is kept
        result.error = e
        result.stopped = "stopped by X (see the message)"
    return result


def _read(page: Page, result: SearchResult, limit: int, known: set[str], since_id: int, stop_after_known: int,
          delay: tuple[float, float], max_idle_scrolls: int, wait_s: float) -> None:
    tab = result.tab
    gql_tweets: dict[str, dict] = {}

    def _on_response(resp) -> None:
        if tab == "people":
            return
        try:
            url = resp.url or ""
            if "SearchTimeline" in url and resp.status == 200:
                gql_tweets.update(extract_graphql_tweets(resp.json()))
        except Exception:
            pass

    if hasattr(page, "on"):
        try:
            page.on("response", _on_response)
        except Exception:
            pass
    try:
        _read_loop(page, result, limit, known, since_id, stop_after_known, delay, max_idle_scrolls, wait_s, gql_tweets)
    finally:
        if hasattr(page, "remove_listener"):
            try:
                page.remove_listener("response", _on_response)
            except Exception:
                pass


def _read_loop(page: Page, result: SearchResult, limit: int, known: set[str], since_id: int, stop_after_known: int,
               delay: tuple[float, float], max_idle_scrolls: int, wait_s: float, gql_tweets: dict[str, dict]) -> None:
    query, tab = result.query, result.tab
    if not resilient_goto(page, search_url(query, tab), timeout_ms=45000, tag=TAG):
        result.stopped = "page did not load"
        return
    posts_tab = tab != "people"
    show_status(page, f"X Radar 🔎 reading the {tab.capitalize()} search: {query[:90]}"
                      f" (up to {limit}; it only reads)")
    _pause(delay)
    card = "post" if posts_tab else "person"
    if not _wait_for_results(page, card, wait_s):
        _no_results(page, result, wait_s)
        return

    seen: set[str] = set()
    streak = idle = 0
    first_batch = True
    while True:
        raw_cards = page.evaluate(_READ_POSTS_JS if posts_tab else _READ_PEOPLE_JS, CARD_SELECTORS)
        _check_page(page)                    # after the snapshot: cards that came with a check are never used
        records = [normalize_post(r) if posts_tab else normalize_person(r) for r in raw_cards]
        if posts_tab and gql_tweets:
            records = [_merge_graphql(r, gql_tweets[r["post_id"]]) if r and r["post_id"] in gql_tweets else r
                       for r in records]
        if first_batch and raw_cards and not any(records) and posts_tab and \
                not any(r.get("ad") or r.get("social") for r in raw_cards):
            raise XMarkupError(f"0 posts read from a page showing {len(raw_cards)}: X changed its page markup. "
                               "Update CARD_SELECTORS in personal/x/scraper/x_scraper.py.")
        first_batch = False
        new_here = 0
        for rec in records:
            if not rec:
                continue
            key = rec["post_id"] if posts_tab else rec["handle"].lower()
            if key in seen:
                continue
            seen.add(key)
            new_here += 1
            result.read += 1
            if posts_tab:
                result.newest_id = max(result.newest_id, int(key))
            if key in known or (since_id and tab == "latest" and int(key) <= since_id):
                result.known += 1
                streak += 1
                if tab == "latest" and streak >= stop_after_known:
                    result.stopped = f"reached {streak} saved posts in a row (the rest is older)"
                    return
            else:
                streak = 0
                result.items.append(rec)
            if result.read >= limit:
                result.stopped = f"read {limit} (the limit)"
                return
        idle = 0 if new_here else idle + 1
        if idle >= max_idle_scrolls:
            result.stopped = "end of results"
            return
        _scroll(page)
        _pause(delay)
        _check_page(page)
