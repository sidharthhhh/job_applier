"""
personal/linkedin/people_search.py — people who work at one company, from LinkedIn, for Referral Radar
(--referrals --find-people COMPANY). One company per run, in the LinkedIn bot's logged-in window.

    found = search_company_people("Razorpay", words="devops")              # or slug="razorpay"

  1. the company's LinkedIn page: its link when you gave one, else LinkedIn's company search (the first results;
     one whose name is the company's is used, otherwise the candidates are returned for you to pick)
  2. its People tab with your field's word (/company/<slug>/people/?keywords=devops): people who work there now
  3. one page of result cards (a short scroll): name, headline, connection degree and the mutual connection a card
     shows. Nothing else is opened: no profile, no Connect, no message.
A login, checkpoint or captcha page, or LinkedIn's "you've reached the search limit" notice, stops at once: it is
never worked around. The caller (engine/referrals/find.py) keeps the daily cap, the gap between searches and the
30-day memory.
"""

from __future__ import annotations

import random
import re
import time

from engine.core.config import Config
from engine.core.log import get_logger
from engine.referrals.find import company_people_url, company_search_url

__all__ = ["StopSearch", "company_people_url", "company_search_url", "parse_card", "pick_company",
           "search_company_people"]

log = get_logger(__name__)
TAG = "[Find people]"
STOP_PATHS = ("/login", "/authwall", "/checkpoint", "/challenge", "/uas/")
_LIMIT = re.compile(r"reached (?:the|your) (?:monthly |commercial use )?(?:limit|search limit)|commercial use limit|"
                    r"monthly limit for (?:profile )?searches", re.I)
_BUTTONS = re.compile(r"^(?:connect|follow|message|pending|view profile|view .{1,80}'s profile|send inmail|more|"
                      r"\d+(?:st|nd|rd|th)?\+?(?: degree connection)?|·|status is (?:online|offline|reachable))$",
                      re.I)
_DEGREE = re.compile(r"\b(1st|2nd|3rd\+?)(?!\w)")        # "3rd+" keeps its plus
_MUTUAL = re.compile(r"(.+?)(?:,|\s+and\s+|\s+is\s+(?:a\s+)?mutual|\s+are\s+mutual)", re.I)

# Every link to a profile in the page's main part, with the text of the card around it
_CARDS_JS = r"""() => {
  const main = document.querySelector('main') || document.body;
  const out = [], seen = new Set();
  for (const a of main.querySelectorAll('a[href*="/in/"]')) {
    const m = (a.href || '').match(/linkedin\.com\/in\/([^/?#]+)/i);
    if (!m || seen.has(m[1].toLowerCase())) continue;
    seen.add(m[1].toLowerCase());
    let card = a.closest('li, section, article, [class*="profile-card"], [class*="artdeco-card"]') || a.parentElement;
    for (let up = 0; card && (card.innerText || '').length < 25 && up < 4; up++) card = card.parentElement;
    out.push({href: a.href, link: (a.innerText || '').trim().slice(0, 200),
              text: ((card && card.innerText) || '').trim().slice(0, 800)});
    if (out.length >= 40) break;
  }
  return out;
}"""
_COMPANIES_JS = r"""() => {
  const main = document.querySelector('main') || document.body;
  const out = [], seen = new Set();
  for (const a of main.querySelectorAll('a[href*="/company/"]')) {
    const m = (a.href || '').match(/linkedin\.com\/company\/([^/?#]+)/i);
    const name = (a.innerText || '').trim().split('\n')[0].trim();
    if (!m || !name || seen.has(m[1].toLowerCase())) continue;
    seen.add(m[1].toLowerCase());
    out.push({slug: m[1], name: name.slice(0, 120)});
    if (out.length >= 6) break;
  }
  return out;
}"""
_TITLE_JS = r"""() => {
  const h = document.querySelector('main h1') || document.querySelector('h1');
  return {name: h ? h.innerText.trim().slice(0, 120) : '',
          text: ((document.querySelector('main') || document.body).innerText || '').slice(0, 4000)};
}"""


class StopSearch(Exception):
    """LinkedIn showed a login / check page or its search-limit notice: stop, never get past it."""

    def __init__(self, message: str, kind: str = "check"):
        super().__init__(message)
        self.kind = kind


def _pause(low: float, high: float) -> None:
    time.sleep(random.uniform(low, high))


def _check(page, text: str = "") -> None:
    url = (page.url or "").lower()
    if any(p in url for p in STOP_PATHS):
        raise StopSearch(f"LinkedIn showed {url.split('linkedin.com')[-1][:60]} (a login / check page). Nothing more "
                         "was opened; open LinkedIn in the bot's window (python scripts/linkedin_login.py) and run "
                         "again later.", "check")
    if text and _LIMIT.search(text):
        raise StopSearch("LinkedIn says you've reached its search limit for now. Nothing more was opened; try again "
                         "another day (or next month for the monthly limit).", "limit")


def parse_card(card: dict) -> dict | None:
    """One result card → {slug, name, headline, degree, mutual}; None for a hidden "LinkedIn Member" or no name."""
    m = re.search(r"linkedin\.com/in/([^/?#]+)", str(card.get("href") or ""), re.I)
    if not m:
        return None
    slug = m.group(1).strip().lower()
    text = str(card.get("text") or "")
    lines = [" ".join(x.split()) for x in text.splitlines() if x.strip()]
    link_line = next((x.strip() for x in str(card.get("link") or "").splitlines() if x.strip()), "")
    name = re.sub(r"^view\s+|['’]s\s+profile$", "", link_line, flags=re.I).strip()
    if not name or _DEGREE.fullmatch(name) or len(name) > 80:
        name = next((x for x in lines if not _BUTTONS.match(x) and not _DEGREE.fullmatch(x.strip("· ")) and
                     "mutual connection" not in x.lower()), "")
    name = re.sub(r"\s*[·•]\s*(1st|2nd|3rd\+?).*$", "", name).strip()
    if not name or name.lower() == "linkedin member":
        return None
    degree = (_DEGREE.search(text) or _DEGREE.search(link_line))
    mutual_line = next((x for x in lines if "mutual connection" in x.lower()), "")
    mutual = ""
    if mutual_line:
        mm = _MUTUAL.match(mutual_line)
        mutual = (mm.group(1) if mm else "").strip()
        if len(mutual) > 80 or mutual.lower().startswith(("1 ", "2 ", "3 ")):
            mutual = ""
    headline = ""
    for x in lines:
        low = x.lower()
        if (x == name or (x.startswith(name + " ") and len(x) < len(name) + 12) or _BUTTONS.match(x)
                or _DEGREE.fullmatch(x.strip("· ")) or "mutual connection" in low or low == "linkedin member"
                or (low.startswith(("· ", "• ")) and len(x) < 8)):
            continue
        headline = x[:200]
        break
    return {"slug": slug, "name": name, "headline": headline, "degree": degree.group(1) if degree else "",
            "mutual": mutual}


def pick_company(results: list[dict], wanted: str) -> dict | None:
    """The search result whose name is the company (same company key), else None."""
    from engine.referrals.companies import company_key

    want = company_key(wanted)
    hits = [r for r in results if want and company_key(r.get("name", "")) == want]
    return hits[0] if len(hits) >= 1 else None


def search_company_people(company: str, slug: str = "", words: str = "", max_people: int = 12,
                          browser=None) -> dict:
    """Open LinkedIn for one company and read its People tab. Returns {slug, company, people: [parse_card…], cards,
    candidates (when the company name isn't clear), stopped, kind}. browser: () → (playwright, context, page) for
    tests; else the LinkedIn bot's logged-in window."""
    from engine.browser.chrome import resilient_goto
    from engine.core.run_lock import hold_run_lock

    out: dict = {"slug": slug, "company": company, "people": [], "cards": 0, "candidates": [], "stopped": "",
                 "kind": ""}
    hold_run_lock("linkedin", Config.PROFILE_NAME)      # the same browser profile as the LinkedIn bot: one at a time
    playwright = context = None
    try:
        if browser is not None:
            playwright, context, page = browser()
        else:
            from personal.linkedin.scraper.session_manager import get_authenticated_browser
            playwright, _handle, context, page = get_authenticated_browser()
        if not slug:
            log.info(f"{TAG} 🔎 Finding {company}'s LinkedIn page…")
            if not resilient_goto(page, company_search_url(company), timeout_ms=45000):
                out["stopped"] = "LinkedIn's company search didn't load"
                return out
            _pause(2.5, 4.5)
            _check(page, (page.evaluate(_TITLE_JS) or {}).get("text", ""))
            results = page.evaluate(_COMPANIES_JS) or []
            hit = pick_company(results, company)
            if hit is None:
                out["candidates"] = results[:5]
                out["stopped"] = "no LinkedIn company page with exactly this name"
                return out
            out["slug"] = slug = hit["slug"]
            out["company"] = hit.get("name") or company
            _pause(3.0, 6.0)
        log.info(f"{TAG} 👥 Opening {out['company']}'s People tab" + (f" ({words})" if words else ""))
        if not resilient_goto(page, company_people_url(slug, words), timeout_ms=45000):
            out["stopped"] = "the company's People tab didn't load"
            return out
        _pause(3.0, 5.0)
        info = page.evaluate(_TITLE_JS) or {}
        _check(page, info.get("text", ""))
        if info.get("name"):
            out["company"] = info["name"]
        for _ in range(3):                               # a short scroll: the first page of cards only
            page.mouse.wheel(0, random.randint(500, 900))
            _pause(1.2, 2.4)
        _check(page)
        cards = page.evaluate(_CARDS_JS) or []
        out["cards"] = len(cards)
        people = [p for p in (parse_card(c) for c in cards) if p]
        out["people"] = people[:max(1, max_people)]
        return out
    except StopSearch as err:
        out["stopped"], out["kind"] = str(err), err.kind
        log.warning(f"{TAG} 🛑 {err}")
        return out
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                pass
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                pass
