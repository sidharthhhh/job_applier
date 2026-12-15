"""
personal/x/scraper/x_scraper.py
Read one X search: open it, scroll in small steps like a person, read the post cards (Latest tab) or person cards
(People tab). Only search is used, never the home feed. The bot reads; it never likes, follows or reposts.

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
from personal.x.scraper.session_manager import XBlockedError, XSessionError, ensure_not_blocked, login_command

log = get_logger(__name__)
TAG = "[X]"

TABS = {"latest": "live", "people": "user"}

CARD_SELECTORS = {
    "post": 'article[data-testid="tweet"]',
    "post_text": '[data-testid="tweetText"]',
    "user_name": '[data-testid="User-Name"]',
    "social_context": '[data-testid="socialContext"]',
    "card_link": '[data-testid="card.wrapper"] a[href]',
    "person": '[data-testid="UserCell"]',
    "empty": '[data-testid="emptyState"]',
    "column": '[data-testid="primaryColumn"]',
}
# X's timeline error ("Something went wrong. Try reloading." + Retry): usually a rate limit. Never retried in a loop.
_ERROR_TEXT = re.compile(r"something went wrong\.?\s*try reloading|rate limit exceeded", re.IGNORECASE)
_STATUS = re.compile(r"^/([A-Za-z0-9_]{1,15})/status/(\d{5,25})")
_HANDLE_PATH = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/?$", re.IGNORECASE)
_HASHTAG_PATH = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/hashtag/([^/?#]+)", re.IGNORECASE)
_RESERVED = {"home", "explore", "search", "i", "settings", "messages", "notifications", "compose", "hashtag"}
_PERSON_NOISE = {"follow", "following", "follows you", "click to follow", "unfollow", "subscribe", "verified"}

# One evaluate() per batch: the raw text of every card. Python turns it into posts (normalize_post), so the parsing
# is testable without a browser.
_READ_POSTS_JS = """(sel) => Array.from(document.querySelectorAll(sel.post)).map((a) => {
  const t = a.querySelector('time');
  const link = t ? t.closest('a') : null;
  const user = a.querySelector(sel.user_name);
  const text = a.querySelector(sel.post_text);
  const social = a.querySelector(sel.social_context);
  const links = text ? Array.from(text.querySelectorAll('a[href]')).map((x) => ({href: x.href, text: x.innerText}))
                     : [];
  const cards = Array.from(a.querySelectorAll(sel.card_link)).map((x) => ({href: x.href, text: x.innerText}));
  const names = user ? Array.from(user.querySelectorAll('a[href]')).map((x) => x.innerText) : [];
  return {names: names, status_href: link ? link.getAttribute('href') : '', datetime: t ? t.getAttribute('datetime') : '',
          user_text: user ? user.innerText : '', text: text ? text.innerText : '',
          social: social ? social.innerText : '', links: links, cards: cards,
          ad: !t && /(^|\\n)\\s*(Ad|Promoted)\\s*(\\n|$)/.test(a.innerText)};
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


def search_url(query: str, tab: str = "latest") -> str:
    """The x.com search page for `query` on the Latest (f=live) or People (f=user) tab."""
    return f"https://x.com/search?q={quote(query, safe='')}&src=typed_query&f={TABS[tab]}"


# ── Turning card text into records (no browser) ─────────────────
def _iso(value: str) -> str:
    try:
        return datetime.fromisoformat((value or "").replace("Z", "+00:00")).astimezone(UTC).isoformat()
    except ValueError:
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
    return {
        "post_id": post_id,
        "post_url": f"https://x.com/{handle}/status/{post_id}",
        "author": {"handle": handle, "name": _author(raw.get("names") or [], raw.get("user_text", ""), handle),
                   "profile_url": f"https://x.com/{handle}"},
        "created_at": _iso(raw.get("datetime", "")),
        "text": (raw.get("text") or "").strip(),
        "links": list(unique.values()),
        "hashtags": sorted(set(hashtags)),
        "mentions": sorted(set(mentions), key=str.lower),
    }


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


def _wait_for_results(page: Page, card: str, wait_s: float) -> bool:
    """True when cards are on the page, False when X shows its empty state / nothing came."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if page.locator(CARD_SELECTORS[card]).count():
            return True
        _check_page(page)
        if page.locator(CARD_SELECTORS["empty"]).count():
            return False
        time.sleep(0.3)
    return False


def _scroll(page: Page) -> None:
    """One small scroll step, like a person reading (a random 500-900 px)."""
    try:
        page.mouse.wheel(0, random.randint(500, 900))
    except Exception:
        page.evaluate("window.scrollBy(0, 700)")


def read_search(page: Page, query: str, tab: str = "latest", limit: int = 25, known: set[str] | None = None,
                since_id: int = 0, stop_after_known: int = 3, delay: tuple[float, float] = (3.0, 8.0),
                max_idle_scrolls: int = 3, wait_s: float = 12.0) -> SearchResult:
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
    query, tab = result.query, result.tab
    if not resilient_goto(page, search_url(query, tab), timeout_ms=45000, tag=TAG):
        result.stopped = "page did not load"
        return
    show_status(page, f"X Radar 🔎 reading the {'People' if tab == 'people' else 'Latest'} search: {query[:90]}"
                      f" (up to {limit}; it only reads)")
    _pause(delay)
    card = "post" if tab == "latest" else "person"
    if not _wait_for_results(page, card, wait_s):
        _check_page(page)
        result.stopped = "no results"
        return

    seen: set[str] = set()
    streak = idle = 0
    first_batch = True
    while True:
        raw_cards = page.evaluate(_READ_POSTS_JS if tab == "latest" else _READ_PEOPLE_JS, CARD_SELECTORS)
        _check_page(page)                    # after the snapshot: cards that came with a check are never used
        records = [normalize_post(r) if tab == "latest" else normalize_person(r) for r in raw_cards]
        if first_batch and raw_cards and not any(records) and tab == "latest" and \
                not any(r.get("ad") or r.get("social") for r in raw_cards):
            raise XMarkupError(f"0 posts read from a page showing {len(raw_cards)}: X changed its page markup. "
                               "Update CARD_SELECTORS in personal/x/scraper/x_scraper.py.")
        first_batch = False
        new_here = 0
        for rec in records:
            if not rec:
                continue
            key = rec["post_id"] if tab == "latest" else rec["handle"].lower()
            if key in seen:
                continue
            seen.add(key)
            new_here += 1
            result.read += 1
            if tab == "latest":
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
