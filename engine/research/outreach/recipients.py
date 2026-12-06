"""
engine/research/outreach/recipients.py
Who gets the email: ONE recipient per company, a founder's own address (matched to a known founder)
or the company's hiring / founders / general inbox; never support, sales, press, legal…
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


def select_recipient(profile: dict, target: str = "auto") -> dict | None:
    """
    Returns {"email", "kind": "founder"|"company", "greeting_name", "founder", "reason"} or None.
    auto: a founder's own matched address first, then hiring inbox, founders@, general inbox.
    """
    domain = profile.get("domain") or ""
    founders = profile.get("founders") or []
    founder_hits, hiring, founder_inbox, general = [], [], [], []
    for e in profile.get("emails") or []:
        email = str(e.get("email") or "").strip().lower()
        if not EMAIL_SAFE_RE.match(email) or e.get("mx_valid") is False:
            continue
        local, _, edomain = email.partition("@")
        if not (edomain == domain or edomain.endswith("." + domain) or domain.endswith("." + edomain)):
            continue                     # only the company's own domain
        base = local.split("+")[0]
        if base in NEVER_EMAIL or any(base.startswith(n + ".") or base.startswith(n + "-") for n in NEVER_EMAIL):
            continue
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
    if target in ("auto", "founder") and founder_hits:
        email, f = founder_hits[0]
        return {"email": email, "kind": "founder", "greeting_name": f["name"].split()[0], "founder": f["name"],
                "reason": "founder's own address"}
    if target in ("auto", "founder") and founder_inbox:
        greet = " & ".join(first_names[:2]) if first_names else ""
        return {"email": founder_inbox[0], "kind": "founder", "greeting_name": greet, "founder": None,
                "reason": "founders inbox"}
    if target in ("auto", "company"):
        for group, why in ((hiring, "hiring inbox"), (general, "general inbox")):
            if group:
                return {"email": group[0], "kind": "company", "greeting_name": "", "founder": None, "reason": why}
    return None
