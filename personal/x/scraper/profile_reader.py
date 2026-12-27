"""
personal/x/scraper/profile_reader.py
Open a post author's X profile page and read what it shows: name, bio, website link and follower count.
Location, pinned posts and anything else are not read. Each profile is opened at most once per X_PROFILE_CACHE_DAYS,
and at most X_MAX_PROFILES_PER_DAY a day (per profile = per X account). A check page stops the reading.
"""

from __future__ import annotations

import random
import re
import time

from playwright.sync_api import Page

from engine.browser.chrome import resilient_goto, show_status
from engine.core.log import get_logger
from personal.x.scraper.session_manager import XSessionError, ensure_not_blocked

log = get_logger(__name__)
TAG = "[X]"

# The old page code (data-testid) first; X's new one (Dec 2026) is read by position in _READ_PROFILE_JS
PROFILE_SELECTORS = {
    "name": '[data-testid="UserName"]',
    "bio": '[data-testid="UserDescription"]',
    "website": '[data-testid="UserUrl"]',
    "empty": '[data-testid="emptyState"]',
    "column": '[data-testid="primaryColumn"], main',
    "new_name": 'main h1[dir="auto"]',
}
_GONE = re.compile(r"this account doesn.t exist|account suspended|these posts are protected|try searching for another",
                   re.IGNORECASE)
_HANDLE = re.compile(r"^[A-Za-z0-9_]{1,15}$")

_READ_PROFILE_JS = """([sel, handle]) => {
  let name = document.querySelector(sel.name);
  let bio = document.querySelector(sel.bio);
  let site = document.querySelector(sel.website);
  const h1 = name ? null : document.querySelector(sel.new_name);
  if (h1) {                                    // X's new page code: the name in an h1, the bio right after its block
    name = h1;
    let e = h1;
    for (let i = 0; i < 5 && e && !bio; i++, e = e.parentElement) {
      const next = e.nextElementSibling;
      if (next && next.matches('div[dir="auto"]')) bio = next;
    }
    const block = bio ? bio.parentElement : null;
    site = block ? Array.from(block.querySelectorAll('a[href^="https://t.co/"]'))
                     .find((x) => !x.closest('section') && !(bio && bio.contains(x))) || null : null;
  }
  const a = site ? (site.matches('a') ? site : site.querySelector('a[href]')) : null;
  const h = handle.toLowerCase();
  const followers = Array.from(document.querySelectorAll('a[href]')).find((x) => {
    const p = (x.getAttribute('href') || '').toLowerCase();
    return p === '/' + h + '/verified_followers' || p === '/' + h + '/followers';
  });
  const column = document.querySelector(sel.column);
  return {name: name ? name.innerText : '', bio: bio ? bio.innerText : '',
          website_href: a ? a.href : '', website_text: site ? site.innerText : '',
          followers: followers ? followers.innerText : '', page: column ? column.innerText.slice(0, 600) : ''};
}"""


def parse_count(text: str) -> int | None:
    """'1,234 Followers' → 1234, '12.5K Followers' → 12500, '3M' → 3000000; None when there's no number."""
    m = re.search(r"(\d[\d,.]*)\s*([KkMm])?", text or "")
    if not m:
        return None
    raw, unit = m.group(1).replace(",", ""), (m.group(2) or "").upper()
    try:
        value = float(raw)
    except ValueError:
        return None
    return round(value * {"K": 1_000, "M": 1_000_000}.get(unit, 1))


def normalize_profile(raw: dict, handle: str) -> dict:
    """A profile record from the page's raw text. The website keeps X's link (often t.co) and what X shows."""
    shown = (raw.get("name") or "").replace(f"@{handle}", "\n").replace(f"@{handle.lower()}", "\n")
    lines = [ln.strip() for ln in shown.splitlines() if ln.strip()]
    name = next((ln for ln in lines if not ln.startswith("@")), handle)
    site_text = (raw.get("website_text") or "").strip()
    return {
        "handle": handle,
        "name": name[:100],
        "bio": (raw.get("bio") or "").strip()[:1000],
        "website": {"url": raw.get("website_href") or "", "shown": site_text[:200]} if raw.get("website_href") else {},
        "followers": parse_count(raw.get("followers") or ""),
    }


def read_profile(page: Page, handle: str, wait_s: float = 12.0, delay: tuple[float, float] = (3.0, 8.0)) -> dict:
    """
    One author's profile: {handle, name, bio, website, followers} or {handle, missing: reason} when the account is
    gone / protected / did not load. Raises XBlockedError on a check page (the caller stops).
    """
    if not _HANDLE.match(handle or ""):
        return {"handle": handle, "missing": "not an X handle"}
    if not resilient_goto(page, f"https://x.com/{handle}", timeout_ms=45000, tag=TAG):
        return {"handle": handle, "missing": "page did not load"}
    show_status(page, f"X Radar 👤 reading @{handle}'s profile: name, bio, website (it only reads)")
    low, high = delay
    if high > 0:
        time.sleep(random.uniform(low, high))
    deadline = time.monotonic() + wait_s
    raw: dict = {}
    while time.monotonic() < deadline:
        ensure_not_blocked(page)
        raw = page.evaluate(_READ_PROFILE_JS, [PROFILE_SELECTORS, handle])
        if raw.get("name"):
            break
        if _GONE.search(raw.get("page") or ""):
            break
        time.sleep(0.3)
    ensure_not_blocked(page)
    if not raw.get("name"):
        gone = _GONE.search(raw.get("page") or "")
        return {"handle": handle, "missing": gone.group(0) if gone else "profile did not show"}
    return normalize_profile(raw, handle)


def read_profiles(page: Page, handles: list[str], limit: int, delay: tuple[float, float] = (3.0, 8.0),
                  reader=read_profile) -> tuple[list[dict], str]:
    """Read up to `limit` profiles in order. Returns (records, why it stopped early or '')."""
    out: list[dict] = []
    for handle in handles[:max(0, limit)]:
        try:
            rec = reader(page, handle, delay=delay)
        except XSessionError as err:                     # check page / rate limit: stop, keep what was read
            from personal.x.trial import note_current
            note_current(err)                            # the live trial counts it for this run
            return out, str(err)
        out.append(rec)
        log.info(f"{TAG}    👤 @{handle}: " + (f"skipped ({rec['missing']})" if rec.get("missing") else
                                              f"{(rec.get('followers') or 0):,} followers"
                                              + (", website" if rec.get("website") else "")))
    return out, ""
