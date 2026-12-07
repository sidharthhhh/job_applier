"""
engine/research/outreach/recipients.py
Who gets the email: ONE recipient per company, a founder's own address (matched to a known founder)
or the company's hiring / founders / general inbox; never support, sales, press, legal…
An address the company published in a job listing is an invitation to apply, so it comes first.
Addresses seen only on GitHub are never used: GitHub's terms forbid using them for unsolicited email.
"""

from __future__ import annotations

import re

HIRING_INBOXES = ("careers", "career", "jobs", "job", "hiring", "talent", "recruiting", "recruitment", "people", "hr", "work")


FOUNDER_INBOXES = ("founders", "founder", "ceo", "cto", "cofounders")


GENERAL_INBOXES = ("hello", "hi", "hey", "team", "contact", "info", "howdy")


NEVER_EMAIL = ("support", "help", "helpdesk", "sales", "press", "media", "pr", "security", "abuse", "privacy", "legal",
               "billing", "invoice", "invoices", "accounts", "accounting", "finance", "noreply", "no-reply", "donotreply",
               "partnerships", "partners", "marketing", "ads", "compliance", "dmca", "admin", "webmaster", "postmaster",
               "devrel", "community", "events", "investors", "ir", "status", "bugs", "feedback", "orders", "returns")


EMAIL_SAFE_RE = re.compile(r"^[a-z0-9._%+\-]{1,64}@[a-z0-9.\-]{1,190}\.[a-z]{2,24}$")


# Where an address was seen that never makes it a recipient (context only)
NEVER_FROM = ("github",)


INVITED_FROM = ("hn hiring post", "job listing")


def _letters(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def founder_for_email(local_part: str, founders: list[dict]) -> dict | None:
    """Match an address like priya@, priya.sharma@, psharma@, priyas@ to a known founder."""
    local = _letters(local_part.split("+")[0])
    if len(local) < 2:
        return None
    for f in founders or []:
        parts = [_letters(x) for x in f.get("name", "").split() if _letters(x)]
        if len(parts) < 2:
            continue
        first, last = parts[0], parts[-1]
        patterns = {first, first + last, first[0] + last, first + last[0], last + first, last}
        if local in patterns and (local != last or len(last) >= 4):
            return f
    return None


def still_published(fetch_page, email: str, found_on: str | None) -> bool | None:
    """
    Just before sending: is the address still on the page it was found on?
    True = still there · False = the page loads but the address is gone (don't send) · None = can't tell
    (found in a job listing / schema.org, or the page didn't load), so the research-time check stands.
    """
    page = str(found_on or "")
    if not page.startswith(("https://", "http://")):
        return None
    got = fetch_page(page)
    if not got:
        return None
    from engine.research.extractors import extract_emails
    return email.strip().lower() in extract_emails(got[1])


def select_recipient(profile: dict, target: str = "auto") -> dict | None:
    """
    Returns {"email", "kind": "founder"|"company", "greeting_name", "founder", "reason", "found_on"} or None.
    auto: an address given in a job listing first, then a founder's own matched address, founders@,
    hiring inbox, general inbox.
    """
    domain = profile.get("domain") or ""
    founders = profile.get("founders") or []
    founder_hits, hiring, founder_inbox, general, invited = [], [], [], [], []
    seen_on: dict[str, str] = {}
    for e in profile.get("emails") or []:
        email = str(e.get("email") or "").strip().lower()
        source = str(e.get("found_on") or "")
        if not EMAIL_SAFE_RE.match(email) or e.get("mx_valid") is False or source in NEVER_FROM:
            continue
        seen_on.setdefault(email, source)
        local, _, edomain = email.partition("@")
        if not (edomain == domain or edomain.endswith("." + domain) or domain.endswith("." + edomain)):
            continue                     # only the company's own domain
        base = local.split("+")[0]
        if base in NEVER_EMAIL or any(base.startswith((n + ".", n + "-")) for n in NEVER_EMAIL):
            continue
        if source in INVITED_FROM:
            invited.append(email)
        if base in HIRING_INBOXES:
            hiring.append(email)
        elif base in FOUNDER_INBOXES:
            founder_inbox.append(email)
        elif base in GENERAL_INBOXES:
            general.append(email)
        else:
            f = founder_for_email(local, founders)
            if f:                        # personal address of a KNOWN founder only
                founder_hits.append((email, f))

    # Greeting names for a founders@ inbox only from reliable sources (Wikidata / the site's own schema.org);
    # names guessed from page text can be a quoted customer. A matched personal address is its own evidence.
    reliable = [f for f in founders if f.get("name") and set(f.get("sources") or []) & {"wikidata", "schema.org"}]
    first_names = [f["name"].split()[0] for f in reliable]

    def pick(email: str, kind: str, greet: str, founder, why: str) -> dict:
        return {"email": email, "kind": kind, "greeting_name": greet, "founder": founder, "reason": why,
                "found_on": seen_on.get(email, "")}

    for email in invited:
        hit = next((f for e, f in founder_hits if e == email), None)
        if hit and target in ("auto", "founder"):
            return pick(email, "founder", hit["name"].split()[0], hit["name"], "founder's address from a job listing")
        if email in founder_inbox and target in ("auto", "founder"):
            return pick(email, "founder", " & ".join(first_names[:2]), None, "founders inbox from a job listing")
        if not hit and email not in founder_inbox and target in ("auto", "company"):
            return pick(email, "company", "", None, "address given in a job listing")
    if target in ("auto", "founder") and founder_hits:
        email, f = founder_hits[0]
        return pick(email, "founder", f["name"].split()[0], f["name"], "founder's own address")
    if target in ("auto", "founder") and founder_inbox:
        return pick(founder_inbox[0], "founder", " & ".join(first_names[:2]), None, "founders inbox")
    if target in ("auto", "company"):
        for group, why in ((hiring, "hiring inbox"), (general, "general inbox")):
            if group:
                return pick(group[0], "company", "", None, why)
    return None
