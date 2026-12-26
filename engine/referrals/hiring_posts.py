"""
engine/referrals/hiring_posts.py — people who posted on LinkedIn that their company is hiring: the LinkedIn bot
already saved their posts (linkedin_job_leads). Nothing new is scraped here.

A poster counts only with a LinkedIn profile link and a company the post itself shows: the domain of a work email
in it (careers@razorpay.com → razorpay, never gmail.com and the like) or a link to the company's own site. Posts
older than REFERRAL_POST_DAYS are left out, and so is a post with an address on your do-not-contact list. The job
title the bot read from a post is kept only when it reads as one ("skilled DevOps Engineer to join our team…" →
"DevOps Engineer"; a person's name → nothing), and whether it's your kind of role decides how much the post counts.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from engine.referrals.companies import company_key, site_name
from engine.referrals.connections import person_key

LEADS = "linkedin_job_leads"
_NO_NAME = {"", "recruiter", "linkedin member", "linkedin user", "hiring"}
_JOB_WORD = re.compile(r"\b(?:engineer|engineers|developer|developers|architect|manager|lead|sre|devops|admin|"
                       r"administrator|analyst|consultant|specialist|scientist|designer|tester|qa|programmer|"
                       r"intern|recruiter|head|director)\b", re.I)
_FILLER = re.compile(r"^(?:(?:a|an|the|our|skilled|experienced|talented|passionate|strong|senior-level|hands-on|"
                     r"highly|motivated|dynamic|immediate|urgent(?:ly)?|multiple|hiring|looking\s+for|"
                     r"we(?:'re|\s+are)|\d+\+?)\s+)+", re.I)


def job_title(text: str) -> str:
    """The job title in what the bot read from a post, or '' when it doesn't read as one."""
    title = re.split(r"\s+(?:to|who|with|for|in|at|from|that|and\s+join)\s+|[,(:;!|\n]|\s[-–]\s",
                     " ".join(str(text or "").split()))[0]
    title = _FILLER.sub("", title).strip(" .")
    if not title or len(title.split()) > 6 or not _JOB_WORD.search(title):
        return ""
    return title[:80]


def _naive(value) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00")[:25])
    except ValueError:
        return None
    return parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed


def post_sites(lead: dict) -> list[str]:
    """The company a post shows, as website names: work-email domains first, then links to a company's own site."""
    from engine.mail.email_verifier import PERSONAL_DOMAINS

    sites: list[str] = []
    for email in lead.get("emails") or []:
        domain = str(email).rsplit("@", 1)[-1].strip().lower()
        if "@" in str(email) and domain and domain not in PERSONAL_DOMAINS:
            sites.append(site_name(domain))
    for link in lead.get("apply_links") or []:
        if isinstance(link, dict) and link.get("kind") in ("company", "careers") and link.get("host"):
            sites.append(site_name(str(link["host"])))
    return [s for s in dict.fromkeys(sites) if s]


def _for_you(title: str) -> bool:
    from engine.ai.relevance_filter import person_role_fit

    return bool(title) and person_role_fit(title) == "same"


def poster_people(mongo_db, profile: str, days: int = 60, blocked: Callable[[str], bool] | None = None,
                  sent_collection: str = "sent_emails") -> list[dict]:
    """One entry per (poster, company) from the last `days` days of saved hiring posts, newest post first."""
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
    fields = {"_id": 0, "poster_name": 1, "poster_profile_url": 1, "emails": 1, "apply_links": 1, "job_title": 1,
              "post_url": 1, "created_at": 1, "updated_at": 1}
    leads = []
    for lead in mongo_db[LEADS].find({"profile": profile}, fields):
        when = _naive(lead.get("created_at")) or _naive(lead.get("updated_at"))
        if when is None or when < since:
            continue
        if not re.search(r"linkedin\.com/in/[^/?#]+", str(lead.get("poster_profile_url") or ""), re.I):
            continue
        if str(lead.get("poster_name") or "").strip().lower() in _NO_NAME:
            continue
        if blocked and any(blocked(str(e)) for e in lead.get("emails") or []):
            continue
        sites = post_sites(lead)
        if sites:
            leads.append((when, lead, sites))
    emailed: dict[str, str] = {}
    urls = [lead.get("post_url") for _w, lead, _s in leads if lead.get("post_url")]
    if urls:
        try:
            for d in mongo_db[sent_collection].find({"post_url": {"$in": urls}}, {"post_url": 1, "sent_at": 1}):
                when = _naive(d.get("sent_at"))
                emailed[str(d.get("post_url"))] = when.strftime("%Y-%m-%d") if when else "yes"
        except Exception:
            pass
    now = datetime.now(UTC).replace(tzinfo=None)
    out: dict[tuple[str, str], dict] = {}
    for when, lead, sites in sorted(leads, key=lambda x: x[0], reverse=True):
        url = str(lead["poster_profile_url"]).split("?")[0]
        name = " ".join(str(lead["poster_name"]).split())
        parts = name.split()
        title = job_title(str(lead.get("job_title") or ""))
        for site in sites[:2]:
            key = person_key(url, parts[0], " ".join(parts[1:]), site)
            if (key, site) in out:
                continue
            out[(key, site)] = {
                "key": key, "name": name, "first_name": parts[0], "last_name": " ".join(parts[1:]), "url": url,
                "email": "", "company": site, "company_key": company_key(site), "title": "",
                "post_job_title": title, "source": "hiring post",
                "ties": [{"kind": "hiring_post", "detail": title, "for_you": _for_you(title),
                          "days": max(0, (now - when).days), "post_url": str(lead.get("post_url") or ""),
                          "emailed_on": emailed.get(str(lead.get("post_url") or ""), "")}]}
    return list(out.values())
