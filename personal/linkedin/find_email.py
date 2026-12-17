"""
personal/linkedin/find_email.py
--find-email: the email a LinkedIn member shows, one profile at a time, with your logged-in LinkedIn bot.
No LinkedIn API, no paid service, nothing guessed: an email is kept only where it is written.

  python main.py --profile NAME --find-email https://www.linkedin.com/in/jane-doe
  python main.py --profile NAME --find-email jane-doe john-smith            # several: one after another
  python main.py --profile NAME --find-email-file people.txt               # one link per line
  python main.py --profile NAME --find-email jane-doe --refresh            # look again (ignore the 30-day memory)

For each profile, in the bot's window, like a person would, stopping once their own email is found:
  1. open the profile: name, headline, connection degree, current company, About, and whether LinkedIn offers a
     Message or Connect button
  2. open Contact info (LinkedIn shows the email mostly to connections; also phone, websites, X, WhatsApp…)
  3. their GitHub's public email (GitHub's public API, no key), when they list a GitHub
  4. their own website (home, /contact, /about)
  5. their recent posts ("send your CV to …", phone numbers they wrote)
  6. their company: its LinkedIn page gives the website, whose careers@ / hr@ / contact addresses (or one with the
     person's name) are kept, for people with nothing public of their own
Phones, WhatsApp, X, booking pages and the like are kept as written, never guessed or contacted, and one line says
the best way to approach the person. Each email is checked (syntax, a mail server for its domain, throwaway /
system addresses) and against your do-not-contact list, then saved in your database (linkedin_email_lookups) and
exports/linkedin_emails[_profile].csv.

Pace and caps (profile.env, all optional): LI_FIND_EMAIL_PER_DAY=30 profiles a day, LI_FIND_EMAIL_GAP_MIN=20 /
LI_FIND_EMAIL_GAP_MAX=60 seconds between two profiles, LI_FIND_EMAIL_CACHE_DAYS=30 (a profile looked up this recently
is answered from the database without opening it), LI_FIND_EMAIL_WEBSITES / _GITHUB / _POSTS / _COMPANY=true (each
step), LI_FIND_EMAIL_PHONE_REGION=IN. A login / checkpoint / captcha page stops the run: what was found is kept, the
rest waits for the next run.
"""

from __future__ import annotations

import random
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from engine.core.config import Config
from engine.core.log import CONSOLE_ONLY, get_logger
from engine.core.paths import data_path
from engine.linkedin import profile_email as pe

log = get_logger(__name__)
TAG = "[Find email]"
COLLECTION = "linkedin_email_lookups"
COMPANY_COLLECTION = "linkedin_company_sites"            # company page → website, reused for 30 days
STOP_PATHS = ("/login", "/authwall", "/checkpoint", "/challenge", "/uas/")
CSV_FIELDS = ("looked_up_at", "profile_url", "name", "headline", "degree", "company", "email", "kind", "source",
              "check", "note", "phones", "ways_to_reach", "best_way", "websites", "company_website", "status")

# LinkedIn changes its profile layout often, so nothing here depends on one: the name falls back to the page title,
# the top card and About to the page's text, and Contact info is accepted only in a popup that says "Contact info".
_PROFILE_JS = r"""() => {
  const main = document.querySelector('main') || document.body;
  const text = (main.innerText || '');
  const h = main.querySelector('h1') || document.querySelector('h1');
  const title = (document.title || '').replace(/^\(\d+\+?\)\s*/, '').split('|')[0].trim();
  const name = (h && h.innerText.trim()) || (title.toLowerCase() === 'linkedin' ? '' : title);
  let top = '';
  if (h) { const s = h.closest('section'); top = s ? s.innerText : ((h.parentElement || h).parentElement || h).innerText; }
  if (!top) { const i = name ? text.indexOf(name) : -1; top = text.slice(Math.max(0, i), Math.max(0, i) + 1500); }
  const secs = Array.from(main.querySelectorAll('section'));
  const sec = secs.find((s) => s.querySelector('#about'))
           || secs.find((s) => { const t = s.querySelector('h2, h3'); return t && /^\s*about\s*$/i.test(t.innerText); });
  let about = sec ? sec.innerText : '';
  if (!about) {                                   // no About section element: the text between "About" and the next heading
    const next = '(Activity|Featured|Experience|Education|Skills|Licenses|Projects|Recommendations|Interests|Languages)';
    const m = text.match(new RegExp('\\n\\s*About\\s*\\n([\\s\\S]{0,5000}?)\\n\\s*' + next + '\\s*\\n'));
    about = m ? m[1] : '';
  }
  const scope = (h && h.closest('section')) || main;
  const buttons = Array.from(scope.querySelectorAll('button, a[role="button"], a[href*="/messaging/"]')).slice(0, 25)
    .map((b) => ((b.innerText || '').trim() || b.getAttribute('aria-label') || '').slice(0, 60)).filter(Boolean);
  const co = Array.from(scope.querySelectorAll('a[href*="/company/"]')).concat(Array.from(main.querySelectorAll('a[href*="/company/"]')))
    .map((a) => ({href: a.href, text: (a.innerText || '').trim().split('\n')[0].slice(0, 120)}))[0] || null;
  return {name: name, top: (top || '').slice(0, 2000), about: about.slice(0, 5000), head: text.slice(0, 3000),
          buttons: buttons, company: co,
          has_h1: Boolean(h), has_contact: Boolean(document.querySelector('a[href*="overlay/contact-info"]')),
          missing: /page doesn.t exist|profile is not available|this page isn.t available/i.test(text)};
}"""

_CONTACT_JS = r"""() => {
  const all = Array.from(document.querySelectorAll('[role="dialog"], .artdeco-modal, dialog[open]'));
  const d = all.find((x) => /contact info/i.test(x.innerText || ''));
  if (!d) return null;
  return {text: (d.innerText || '').slice(0, 6000),
          links: Array.from(d.querySelectorAll('a[href]')).map((a) => ({href: a.href, text: (a.innerText || '').trim()}))};
}"""

_TEXT_JS = r"""() => ((document.querySelector('main') || document.body).innerText || '').slice(0, 30000)"""

_COMPANY_JS = r"""() => {
  const main = document.querySelector('main') || document.body;
  const t = main.innerText || '';
  const m = t.match(/\n\s*Website\s*\n\s*(\S+)/i);
  const h = main.querySelector('h1');
  return {name: h ? h.innerText.trim().slice(0, 120) : (document.title || '').split('|')[0].trim().slice(0, 120),
          website: m ? m[1] : '', links: Array.from(main.querySelectorAll('a[href]')).slice(0, 400).map((a) => a.href)};
}"""

_HAS_CONTACT_JS = r"""() => Array.from(document.querySelectorAll('[role="dialog"], .artdeco-modal, dialog[open]'))
  .some((x) => /contact info/i.test(x.innerText || ''))"""

# LI_FIND_EMAIL_DEBUG=true: the page as the bot saw it (no scripts, styles or images), to fix the reader when LinkedIn
# changes its layout. Saved only on your machine, in logs/find_email_debug/ (gitignored).
_SNAPSHOT_JS = r"""() => {
  const c = document.documentElement.cloneNode(true);
  c.querySelectorAll('script, style, svg, img, video, link, noscript, iframe').forEach((n) => n.remove());
  return c.outerHTML.slice(0, 3000000);
}"""


_UA = "job-applier-find-email/1.0 (+https://github.com/sidharthhhh/job_applier)"


class StopRun(Exception):
    """LinkedIn showed a login / checkpoint / captcha page: stop, never try to get past it."""


# ── Settings ────────────────────────────────────────────────────
def _int(key: str, default: int, low: int = 0) -> int:
    try:
        return max(low, int(float(Config.setting(key, str(default)))))
    except (TypeError, ValueError):
        return default


def settings() -> dict[str, Any]:
    gap_min = _int("LI_FIND_EMAIL_GAP_MIN", 20, 5)
    return {"per_day": _int("LI_FIND_EMAIL_PER_DAY", 30, 0), "gap_min": gap_min,
            "gap_max": max(gap_min, _int("LI_FIND_EMAIL_GAP_MAX", 60, 5)),
            "cache_days": _int("LI_FIND_EMAIL_CACHE_DAYS", 30, 0),
            "websites": Config.setting("LI_FIND_EMAIL_WEBSITES", "true").strip().lower() not in ("false", "0", "no"),
            "github": _on("LI_FIND_EMAIL_GITHUB"), "posts": _on("LI_FIND_EMAIL_POSTS"),
            "company": _on("LI_FIND_EMAIL_COMPANY"),
            "region": (Config.setting("LI_FIND_EMAIL_PHONE_REGION", Config.setting("X_PHONE_REGION", "IN")) or "IN").upper(),
            "debug": Config.setting("LI_FIND_EMAIL_DEBUG", "false").strip().lower() in ("true", "1", "yes")}


def _on(key: str) -> bool:
    return Config.setting(key, "true").strip().lower() not in ("false", "0", "no", "off")


# ── Storage ─────────────────────────────────────────────────────
class LookupStore:
    """One document per profile (slug) in your profile's database."""

    def __init__(self, client=None):
        from pymongo import ASCENDING, MongoClient
        self.client = client or MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=5000)
        self.client.admin.command("ping")
        self.col = self.client[Config.MONGO_DB][COLLECTION]
        self.col.create_index([("slug", ASCENDING)], unique=True)
        self.col.create_index([("looked_up_at", ASCENDING)])
        self.companies = self.client[Config.MONGO_DB][COMPANY_COLLECTION]
        self.companies.create_index([("slug", ASCENDING)], unique=True)

    def recent(self, slug: str, days: int) -> dict | None:
        if days <= 0:
            return None
        since = datetime.now(UTC) - timedelta(days=days)
        return self.col.find_one({"slug": slug, "looked_up_at": {"$gte": since}}, {"_id": 0})

    def opened_today(self) -> int:
        start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return self.col.count_documents({"opened_at": {"$gte": start}})

    def company(self, slug: str, days: int = 30) -> dict | None:
        since = datetime.now(UTC) - timedelta(days=max(1, days))
        return self.companies.find_one({"slug": slug, "at": {"$gte": since}}, {"_id": 0})

    def save_company(self, doc: dict) -> None:
        self.companies.update_one({"slug": doc["slug"]}, {"$set": {**doc, "at": datetime.now(UTC)}}, upsert=True)

    def save(self, doc: dict) -> None:
        self.col.update_one({"slug": doc["slug"]}, {"$set": doc, "$inc": {"lookups": 1}}, upsert=True)

    def all(self) -> list[dict]:
        return list(self.col.find({}, {"_id": 0}).sort("looked_up_at", -1))

    def close(self) -> None:
        self.client.close()


# ── Reading one profile in the browser ──────────────────────────
def _check(page) -> None:
    url = (page.url or "").lower()
    if any(p in url for p in STOP_PATHS):
        raise StopRun(f"LinkedIn showed {url.split('linkedin.com')[-1][:60]} (a login / check page). The run stopped; "
                      "open LinkedIn in the bot's window (python scripts/linkedin_login.py) and run again.")


def _pause(low: float, high: float) -> None:
    time.sleep(random.uniform(low, high))


def _degree(top_text: str) -> str:
    m = re.search(r"\b(1st|2nd|3rd\+?)\b", top_text or "")
    return m.group(1) if m else ""


def _headline(name: str, top_text: str) -> str:
    for line in (top_text or "").splitlines():
        line = line.strip()
        if (not line or line == name or re.fullmatch(r"[·•\s]*(1st|2nd|3rd\+?)?|\(?(he|she|they)/\w+\)?", line, re.I)
                or len(line) < 4):
            continue
        return line[:200]
    return ""


def _snapshot(page, slug: str, step: str) -> None:
    try:
        from engine.core.paths import data_path as _dp
        folder = Path(_dp("logs", "find_email_debug"))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{slug}-{step}.html"
        path.write_text(page.evaluate(_SNAPSHOT_JS) or "", encoding="utf-8")
        log.info(f"{TAG}    debug: saved the {step} page to {path}")
    except Exception as e:
        log.warning(f"{TAG}    debug: could not save the {step} page ({type(e).__name__})")


def _contact_open(page, wait_ms: int) -> bool:
    try:
        page.wait_for_function(_HAS_CONTACT_JS, timeout=wait_ms)
        return True
    except Exception:
        return False


def read_profile(page, url: str, goto=None, debug: bool = False, region: str = "IN") -> dict:
    """Open one profile and read what it shows: {name, headline, degree, emails: [(email, source)], websites,
    status, read}. Raises StopRun on a login / checkpoint page."""
    from engine.browser.chrome import resilient_goto
    goto = goto or resilient_goto
    slug = pe.slug_of(url) or "profile"
    if not goto(page, url, timeout_ms=45000):
        return {"status": "page did not load", "emails": [], "websites": []}
    _pause(2.5, 5.0)
    _check(page)
    info = page.evaluate(_PROFILE_JS) or {}
    if info.get("missing") or "/404" in (page.url or ""):
        return {"status": "profile not found", "emails": [], "websites": []}
    for _ in range(random.randint(2, 4)):                  # read down the page a little, like a person
        page.mouse.wheel(0, random.randint(300, 650))
        _pause(0.8, 1.8)
    _check(page)
    info = page.evaluate(_PROFILE_JS) or info
    if debug:
        _snapshot(page, slug, "profile")
    name = info.get("name", "")
    result: dict[str, Any] = {"name": name, "headline": _headline(name, info.get("top", "")),
                              "degree": _degree(info.get("top", "")) or _degree(info.get("head", "")),
                              "emails": [], "websites": [], "status": "ok"}
    for e in pe.emails_in_text(info.get("about", "")):
        result["emails"].append((e, "about section"))
    buttons = [b.strip().lower() for b in info.get("buttons") or []]
    result["can_message"] = any(b == "message" or b.startswith("message ") for b in buttons)
    result["can_connect"] = any(b == "connect" or b.endswith("to connect") for b in buttons)
    co = info.get("company") or {}
    slug_co = pe.company_slug(co.get("href", ""))
    result["company"] = {"slug": slug_co, "name": co.get("text", "")} if slug_co else {}
    result["phones"] = pe.phones_in_text(info.get("about", ""), "about section", region)
    about_urls = pe.urls_in_text(info.get("about", ""))

    contact = None
    how = ""
    try:
        link = page.locator('a[href*="overlay/contact-info"]').first
        if link.count():
            try:
                link.click(timeout=8000)
                how = "link"
            except Exception:
                how = ""
        if not (how and _contact_open(page, 8000)):            # no link, or it opened nothing: LinkedIn's own address
            goto(page, url.rstrip("/") + "/overlay/contact-info/", timeout_ms=30000)
            how = "address" if _contact_open(page, 10000) else ""
        _check(page)
        if how:
            _pause(1.2, 2.5)
            contact = page.evaluate(_CONTACT_JS)
            if debug:
                _snapshot(page, slug, "contact")
    except StopRun:
        raise
    except Exception:
        contact = None
    finally:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
    if contact is None:
        result["status"] = "contact info did not open"
        if debug:
            _snapshot(page, slug, "contact-missing")
    links = (contact or {}).get("links") or []
    result["read"] = (f"name {'✓' if name else '✗'}, degree {result['degree'] or '✗'}, "
                      f"about {'✓' if info.get('about') else '✗'}, contact info "
                      + (f"✓ ({len(links)} link{'s' if len(links) != 1 else ''}, "
                         f"{sum(1 for x in links if (x.get('href') or '').lower().startswith('mailto:'))} email)"
                         if contact is not None else "✗"))
    for e in pe.emails_from_contact(contact):
        if e not in [x for x, _ in result["emails"]]:
            result["emails"].insert(0, (e, "contact info"))
    result["websites"] = pe.own_websites(contact)
    urls = [x.get("href", "") for x in links] + about_urls
    result["reach"] = pe.reach_links(urls)
    phones = (pe.phones_in_text((contact or {}).get("text", ""), "contact info", region) + result["phones"]
              + pe.whatsapp_phones(result["reach"], region))
    result["phones"] = [p for i, p in enumerate(phones) if all(p["number"] != q["number"] for q in phones[:i])]
    return result


# ── Looking further, step by step, until their own email turns up ───────────
_CHECKED: dict[str, bool] = {}


def _has_own_email(found: list[tuple[str, str]]) -> bool:
    """True once one of the person's own emails (not a company address) passes the check: an address that would
    bounce doesn't stop the search."""
    from engine.mail.email_verifier import verify_email
    for e, src in found:
        if src == "company website":
            continue
        if e not in _CHECKED:
            try:
                _CHECKED[e] = bool(verify_email(e)[0])
            except Exception:
                _CHECKED[e] = True
        if _CHECKED[e]:
            return True
    return False


def read_posts(page, url: str, goto=None) -> str:
    """The text of the person's recent activity (their posts), a few screens down."""
    from engine.browser.chrome import resilient_goto
    goto = goto or resilient_goto
    if not goto(page, url.rstrip("/") + "/recent-activity/all/", timeout_ms=45000):
        return ""
    _pause(2.5, 4.5)
    _check(page)
    for _ in range(random.randint(2, 4)):
        page.mouse.wheel(0, random.randint(500, 900))
        _pause(1.0, 2.2)
    _check(page)
    return page.evaluate(_TEXT_JS) or ""


def company_website(page, company: dict, store, goto=None) -> str:
    """The company's own website from its LinkedIn page (About tab), remembered for 30 days."""
    from engine.browser.chrome import resilient_goto
    goto = goto or resilient_goto
    slug = company.get("slug", "")
    if not slug:
        return ""
    known = store.company(slug) if store is not None else None
    if known is not None:
        return known.get("website", "")
    website = ""
    if goto(page, pe.company_about_url(slug), timeout_ms=45000):
        _pause(2.0, 4.0)
        _check(page)
        info = page.evaluate(_COMPANY_JS) or {}
        website = pe.website_from_text(info.get("website", ""))
        if not website:
            website = next((u for u in (pe.external_url(h) for h in info.get("links") or []) if u), "")
        if store is not None:
            store.save_company({"slug": slug, "name": info.get("name") or company.get("name", ""), "website": website})
    return website


def read_company_site(website: str, person_name: str, region: str, client=None) -> tuple[list, list]:
    """(emails [(email, 'company website')], phones) from the company's own site: its careers@ / hr@ / contact
    addresses and an address with the person's name; the phone on its contact page."""
    from engine.research.extractors import html_to_text
    from engine.research.polite_client import PoliteClient
    client = client or PoliteClient(_UA, timeout=12, delay=1.0)
    emails: list[tuple[str, str]] = []
    phones: list[dict] = []
    for page_url in pe.company_pages(website):
        got = pe.safe_fetch(client, page_url)
        if not got:
            continue
        final, html = got
        for e, _kind in pe.company_emails(html, final, person_name):
            if e not in [x for x, _ in emails]:
                emails.append((e, "company website"))
        if not phones and "contact" in final.lower():
            phones = pe.phones_in_text(html_to_text(html)[:20000], "company website", region)[:2]
        if len(emails) >= 3:
            break
    return emails, phones


def look_further(page, url: str, res: dict, cfg: dict, store=None, client=None) -> dict:
    """The steps after the profile, each only while the person's own email is still missing:
    GitHub's public email, their website, their recent posts, then their company's site.
    Adds to res: emails, phones, reach, websites, company['website'], steps."""
    found: list[tuple[str, str]] = list(res.get("emails") or [])
    phones: list[dict] = list(res.get("phones") or [])
    reach: list[dict] = list(res.get("reach") or [])
    websites: list[str] = list(res.get("websites") or [])
    steps: list[str] = []
    region = cfg.get("region", "IN")

    def add_phones(new: list[dict]) -> None:
        for p in new:
            if all(p["number"] != q["number"] for q in phones):
                phones.append(p)

    gh = next((r for r in reach if r["kind"] == "github"), None)
    if not _has_own_email(found) and cfg.get("github") and gh:
        from engine.research.polite_client import PoliteClient
        client = client or PoliteClient(_UA, timeout=12, delay=1.0)
        info = pe.github_public(client.session, gh["handle"])
        steps.append("github")
        if info.get("email"):
            found.append((info["email"], f"GitHub @{gh['handle']}"))
        if info.get("blog"):
            site = pe.external_url(info["blog"])
            if site and site not in websites:
                websites.append(site)
        if info.get("twitter") and not any(r["kind"] == "x" for r in reach):
            reach += pe.reach_links([f"https://x.com/{info['twitter']}"])
    if not _has_own_email(found) and cfg.get("websites") and websites:
        log.info(f"{TAG}    reading their website: {', '.join(websites)}")
        found += read_websites(websites, client)
        steps.append("website")
    if not _has_own_email(found) and cfg.get("posts"):
        log.info(f"{TAG}    reading their recent posts")
        _pause(3.0, 7.0)
        text = read_posts(page, url)
        steps.append("posts")
        for e in pe.emails_in_text(text):
            if e not in [x for x, _ in found]:
                found.append((e, "their recent posts"))
        add_phones(pe.phones_in_text(text, "their recent posts", region))
        reach += [r for r in pe.reach_links(pe.urls_in_text(text))
                  if r["kind"] in ("booking", "whatsapp") and r not in reach]
    company = dict(res.get("company") or {})
    if not _has_own_email(found) and cfg.get("company") and company.get("slug"):
        _pause(3.0, 7.0)
        company["website"] = company_website(page, company, store)
        steps.append("company")
        if company["website"]:
            log.info(f"{TAG}    reading their company's website: {company['website']}")
            emails, co_phones = read_company_site(company["website"], res.get("name", ""), region, client)
            found += [x for x in emails if x[0] not in [y for y, _ in found]]
            add_phones(co_phones)
    add_phones(pe.whatsapp_phones(reach, region))
    return {**res, "emails": found, "phones": phones, "reach": reach, "websites": websites, "company": company,
            "steps": steps}


def read_websites(websites: list[str], client=None) -> list[tuple[str, str]]:
    """Emails on the person's own websites (guarded fetch: public addresses only, robots.txt, no LinkedIn cookies)."""
    if not websites:
        return []
    from engine.research.polite_client import PoliteClient
    client = client or PoliteClient(_UA, timeout=12, delay=1.0)
    out: list[tuple[str, str]] = []
    for site in websites:
        for page_url in pe.site_pages(site):
            got = pe.safe_fetch(client, page_url)
            if not got:
                continue
            final, html = got
            for e in pe.emails_on_page(html, final):
                if e not in [x for x, _ in out]:
                    out.append((e, f"website {final[:80]}"))
            if out:
                return out
    return out


# ── Checking each email ─────────────────────────────────────────
def check_emails(found: list[tuple[str, str]], registry=None, company_site: str = "",
                 own_sites: list[str] | None = None) -> list[dict]:
    from engine.mail.email_verifier import is_personal_email, verify_email
    rows = []
    for email, source in found:
        ok, reason = verify_email(email)
        note = []
        if registry is not None:
            try:
                if registry.blocked(email):
                    note.append("on your do-not-contact list")
                elif registry.already_sent(email):
                    note.append("already emailed")
            except Exception:
                pass
        if is_personal_email(email):
            note.append("personal address")
        rows.append({"email": email, "source": source, "valid": bool(ok), "check": "ok" if ok else reason,
                     "kind": pe.email_kind(email, company_site, own_sites or []), "note": ", ".join(note)})
    return rows


# ── The command ─────────────────────────────────────────────────
def _stem() -> str:
    p = Config.PROFILE_NAME
    return "linkedin_emails" + ("" if not p or p == "default" else f"_{p}")


def _say(text: str) -> None:
    log.info(text, extra=CONSOLE_ONLY)                    # full emails: on screen, never in the log file


def _show(i: int, n: int, url: str, doc: dict, cached: bool = False) -> None:
    """The result in the console (full emails); the log file gets masked ones."""
    head = f"{doc.get('name') or url}" + (f" · {doc['degree']}" if doc.get("degree") else "")
    when = f"  (saved result from {doc['looked_up_at']:%d %b})" if cached and doc.get("looked_up_at") else ""
    _say("")
    _say(f"[{i}/{n}] {head}{when}")
    if doc.get("headline"):
        _say(f"      {doc['headline']}")
    co = doc.get("company") or {}
    if co.get("name") or co.get("website"):
        _say(f"      🏢 {co.get('name') or co.get('slug')}" + (f" · {co['website']}" if co.get("website") else ""))
    if doc.get("emails"):
        for r in doc["emails"]:
            mark = "✅" if r["valid"] else "⚠️ "
            kind = f" [{r['kind']}]" if r.get("kind") else ""
            _say(f"   {mark} {r['email']}{kind}  — {r['source']}; {r['check']}" + (f"; {r['note']}" if r["note"] else ""))
    else:
        why = doc.get("status", "")
        hint = "" if doc.get("degree") == "1st" else " LinkedIn shows emails mostly to 1st-degree connections."
        _say(f"   ✖ no email shown{(' (' + why + ')') if why and why != 'ok' else ''}.{hint}")
    for p in doc.get("phones") or []:
        _say(f"   📞 {p['shown']} ({p['number']}, {p['status']})  — {p['source']}")
    for r in doc.get("reach") or []:
        _say(f"   🔗 {r['kind']}: {r['url']}")
    if doc.get("can_message"):
        _say("   💬 LinkedIn shows a Message button: you can message them without connecting")
    if doc.get("best_way"):
        _say(f"   👉 Best way: {doc['best_way']}")
    log.info(f"{TAG} {url}: " + (", ".join(f"{pe.mask(r['email'])} ({r['source']})" for r in doc.get("emails", []))
                                 or f"no email ({doc.get('status', '')})")
             + "".join(f", phone {pe.mask_phone(p['number'])}" for p in doc.get("phones") or [])
             + (f"; best: {doc['best_way'].split(' ')[0].lower()}" if doc.get("best_way") else ""))


def export_csv(store) -> Path:
    from engine.radar.digest import write_csv
    rows = []
    for d in store.all():
        co = d.get("company") or {}
        base = {"looked_up_at": d.get("looked_up_at").strftime("%Y-%m-%d %H:%M") if d.get("looked_up_at") else "",
                "profile_url": d.get("profile_url", ""), "name": d.get("name", ""), "headline": d.get("headline", ""),
                "degree": d.get("degree", ""), "company": co.get("name", ""), "company_website": co.get("website", ""),
                "phones": "; ".join(f"{p['number']} ({p['source']}, {p['status']})" for p in d.get("phones") or []),
                "ways_to_reach": " ".join(r["url"] for r in d.get("reach") or [])
                                 + (" linkedin-message" if d.get("can_message") else ""),
                "best_way": d.get("best_way", ""), "websites": " ".join(d.get("websites") or []),
                "status": d.get("status", "")}
        rows += [{**base, **{k: r.get(k, "") for k in ("email", "kind", "source", "check", "note")}}
                 for r in d.get("emails") or []] or [base]
    return write_csv(Path(data_path("exports")) / f"{_stem()}.csv", rows, CSV_FIELDS)


def run_find_email(args) -> dict:
    """--find-email / --find-email-file: look up each profile in turn, within the daily cap."""
    file_text = None
    path = getattr(args, "find_email_file", None)
    if path:
        p = Path(path)
        if not p.is_file() or p.stat().st_size > 1_000_000:
            log.error(f"{TAG} ❌ {path}: not a file (or bigger than 1 MB).")
            return {"looked_up": 0}
        file_text = p.read_text(encoding="utf-8", errors="replace")
    profiles, bad = pe.read_inputs(getattr(args, "find_email", None), file_text)
    for b in bad:
        log.warning(f"{TAG} ⚠️  Not a LinkedIn profile, skipped: {b}  (use https://www.linkedin.com/in/<name> or <name>)")
    if not profiles:
        log.error(f"{TAG} ❌ No LinkedIn profile to look up. Example: --find-email https://www.linkedin.com/in/jane-doe")
        return {"looked_up": 0}
    limit = getattr(args, "limit", None)
    if limit:
        profiles = profiles[:max(1, int(limit))]

    cfg = settings()
    refresh = bool(getattr(args, "refresh", False))
    try:
        store = LookupStore()
    except Exception as e:
        log.error(f"{TAG} ❌ Could not reach your database (MONGO_URI): {type(e).__name__}. Start MongoDB and run again.")
        return {"looked_up": 0}
    summary: dict[str, Any] = {"looked_up": 0, "from_memory": 0, "with_email": 0, "left": 0, "stopped": ""}
    playwright = context = page = None
    registry = None
    try:
        from engine.mail.sent_registry import SentRegistry, registry_db_names
        try:
            registry = SentRegistry(Config.MONGO_URI, registry_db_names(Config.MONGO_DB))
        except Exception:
            registry = None
        left_today = max(0, cfg["per_day"] - store.opened_today())
        n = len(profiles)
        log.info(f"{TAG} 🔎 {n} profile{'s' if n != 1 else ''} to look up, one at a time "
                 f"({left_today} of {cfg['per_day']} left today, LI_FIND_EMAIL_PER_DAY)")
        for i, url in enumerate(profiles, 1):
            slug = pe.slug_of(url)
            known = None if refresh else store.recent(slug, cfg["cache_days"])
            if known and not (known.get("name") and known.get("status") == "ok") \
                    and known.get("status") != "profile not found":
                known = None                                     # a lookup that went wrong: look again
            if known:
                summary["from_memory"] += 1
                summary["with_email"] += bool(known.get("emails"))
                _show(i, n, url, known, cached=True)
                continue
            if left_today <= 0:
                summary["left"] = n - i + 1
                summary["stopped"] = f"{cfg['per_day']} profiles opened today (LI_FIND_EMAIL_PER_DAY): the rest tomorrow"
                log.warning(f"{TAG} ⏸️  {summary['stopped']}")
                break
            if page is None:
                from personal.linkedin.scraper.session_manager import get_authenticated_browser
                playwright, _h, context, page = get_authenticated_browser()
            elif summary["looked_up"]:
                gap = random.uniform(cfg["gap_min"], cfg["gap_max"])
                log.info(f"{TAG} ⏳ {gap:.0f}s before the next profile (LI_FIND_EMAIL_GAP_MIN / _MAX)")
                time.sleep(gap)
            log.info(f"{TAG} [{i}/{n}] opening {url}")
            try:
                res = read_profile(page, url, debug=cfg["debug"], region=cfg["region"])
                if res.get("read"):
                    log.info(f"{TAG}    read: {res['read']}")
                if res.get("status") != "profile not found":
                    res = look_further(page, url, res, cfg, store)
            except StopRun as e:
                summary["stopped"] = str(e)
                summary["left"] = n - i + 1
                log.warning(f"{TAG} 🛑 {e}")
                break
            found = list(res.get("emails") or [])
            now = datetime.now(UTC)
            company = res.get("company") or {}
            doc = {"slug": slug, "profile_url": url, "name": res.get("name", ""), "headline": res.get("headline", ""),
                   "degree": res.get("degree", ""), "websites": res.get("websites", []), "company": company,
                   "status": res.get("status", ""),
                   "emails": check_emails(found, registry, company.get("website", ""), res.get("websites", [])),
                   "phones": res.get("phones", []), "reach": res.get("reach", []),
                   "can_message": bool(res.get("can_message")), "can_connect": bool(res.get("can_connect")),
                   "steps": res.get("steps", []), "looked_up_at": now, "opened_at": now}
            doc["best_way"] = pe.best_way(doc)
            store.save(doc)
            left_today -= 1
            summary["looked_up"] += 1
            summary["with_email"] += bool(doc["emails"])
            _show(i, n, url, doc)
        csv = export_csv(store)
        log.info(f"{TAG} ✅ {summary['looked_up']} opened, {summary['from_memory']} from saved results, "
                 f"{summary['with_email']} with an email" + (f"; {summary['left']} left for later" if summary["left"]
                                                             else "") + f". All results: {csv}")
        return summary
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
        if registry is not None:
            try:
                registry.close()
            except Exception:
                pass
        store.close()
