"""
engine/radar/enrich.py
The company behind a discovery, researched once, and one or two sentences on why the post matters to you.

  company    taken only from what was shown: the company website the analysis kept (code checked the post shows
             it), the post's careers link, a company link whose name matches, or the author's website when it
             matches the company name or the bio names it. Job boards, link-in-bio pages, blogs and news sites are
             never taken as the company.
  research   Company Intel's own research (website, job boards, funding mentions, team size, fit with your profile),
             shared with --company-intel through its `company_profiles` collection: a company researched in the
             last X_RADAR_RESEARCH_DAYS (30) days — by X Radar or Company Intel — is not researched again, and within
             a run each company is researched once however many posts name it.
  status     company: verified (its website answers and names the company) / claimed / unknown.
             author ↔ company: verified (the bio names it, or the company site links the author's X account) /
             claimed (only the post says so) / unknown.
  why        the AI writes it from a list of facts only; numbers it didn't get, links, emails or phones → the
             sentence written by code from the same facts is used instead.

Platform-neutral: the research function and the AI are passed in.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime

from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize, output_problems
from engine.research.open_signals import registrable_domain
from engine.research.resolver import NOT_COMPANY_HOSTS, _label_is_name, norm_name
from engine.research.sources import normalize_domain

VERSION = 1
PRIORITY_CLASSES = ("confirmed_opening", "hiring_signal", "collaboration_request")
# Never a company's own site: link-in-bio / site builders, blogs, news and launch sites (on top of job boards)
NOT_COMPANY_EXTRA = (
    "x.com", "twitter.com", "youtube.com", "youtu.be", "instagram.com", "facebook.com", "medium.com", "substack.com",
    "dev.to", "hashnode.dev", "linktr.ee", "bio.link", "beacons.ai", "carrd.co", "bento.me", "notion.site",
    "super.site", "framer.website", "webflow.io", "vercel.app", "netlify.app", "github.io", "pages.dev",
    "herokuapp.com", "techcrunch.com", "yourstory.com", "inc42.com", "entrackr.com", "economictimes.indiatimes.com",
    "producthunt.com", "peerlist.io", "crunchbase.com", "lu.ma", "eventbrite.com", "discord.gg", "discord.com",
    "t.me", "chat.whatsapp.com", "wa.me", "apple.com", "play.google.com", "bit.ly", "lnkd.in",
)


def _company_host(raw: str) -> str:
    """The registrable domain of a link when it can be a company's own site, else ''."""
    host = normalize_domain(raw or "")
    if not host or "." not in host:
        return ""
    domain = registrable_domain(host)
    blocked = NOT_COMPANY_HOSTS + NOT_COMPANY_EXTRA
    if any(host == h or host.endswith("." + h) or domain == h for h in blocked):
        return ""
    return domain


def _names_match(domain: str, name: str) -> bool:
    key = norm_name(name)
    return len(key) >= 3 and _label_is_name(domain, key)


def _mentions(text: str, domain: str, name: str) -> bool:
    """The text names the company: its domain, or its name as a word (names under 3 letters never count)."""
    low = (text or "").lower()
    if domain and domain.lower() in low:
        return True
    key = norm_name(name)
    return len(key) >= 3 and key in norm_name(low.replace(" ", ""))


def company_candidate(post: dict, person: dict | None = None) -> dict | None:
    """{domain, name, source} for the company behind a post, from what was shown; None when nothing shows it."""
    analysis = post.get("analysis") or {}
    author = analysis.get("author") or {}
    name = (author.get("company_name") or "").strip()
    bio = (person or {}).get("bio") or (post.get("author") or {}).get("bio") or ""
    found: list[tuple[str, str]] = []
    shown = _company_host(author.get("company_domain") or "")
    if shown:
        found.append((shown, "post"))
    for link in (post.get("extracted") or {}).get("links") or []:
        if link.get("dead"):
            continue
        kind = link.get("resolved_kind") or link.get("kind")
        domain = _company_host(link.get("resolved_url") or link.get("url") or "")
        if not domain:
            continue
        if kind == "careers" or (kind == "company" and name and _names_match(domain, name)):
            found.append((domain, "post link"))
    site = _company_host(((person or {}).get("website") or {}).get("resolved") or "")
    if site and ((name and _names_match(site, name)) or (not name and _mentions(bio, site, ""))):
        found.append((site, "author's website"))
    if not found:
        return None
    if name:                                            # the one that matches the company's name first
        found.sort(key=lambda f: not _names_match(f[0], name))
    domain, source = found[0]
    return {"domain": domain, "name": name, "source": source}


# ── research, once per company ───────────────────────────────────


class CompanyResearch:
    """
    Company profiles from Company Intel's store, researched only when missing or older than `days`, at most
    `budget` new researches per run. `research(company) -> profile` does the work (website, boards, fit).
    """

    def __init__(self, db, research: Callable[[dict], dict], days: int = 30, budget: int = 10):
        self.db = db
        self.research = research
        self.budget = budget
        self.done = 0
        self.fresh = db.recently_researched(days) if days > 0 else set()
        self.cache: dict[str, dict | None] = {}
        self.how: dict[str, str] = {}

    def get(self, domain: str, name: str = "") -> dict | None:
        if domain in self.cache:
            return self.cache[domain]
        profile: dict | None = None
        if domain in self.fresh:
            profile = self.db.col.find_one({"domain": domain}, {"_id": 0})
            self.how[domain] = "cached"
        if profile is None:
            if self.done >= self.budget:
                self.how[domain] = "later"                 # not cached: next run (not remembered as missing)
                return None
            self.done += 1
            try:
                profile = self.research({"domain": domain, "name": name or None, "website": f"https://{domain}",
                                         "source": "x_radar", "sources": ["x_radar"]})
                self.db.upsert(profile)
                self.how[domain] = "researched"
            except Exception as err:                       # one bad site never stops the run
                self.how[domain] = f"failed: {err}"[:120]
                profile = None
        self.cache[domain] = profile
        return profile


def company_summary(profile: dict) -> dict:
    """The few facts about a researched company kept on each discovery (the full profile stays in Company Intel)."""
    info = profile.get("company") or {}
    funding = profile.get("funding") or {}
    relevant = profile.get("relevant_jobs") or []
    fit = profile.get("fit") or {}
    return {k: v for k, v in {
        "name": profile.get("name") or "",
        "website": profile.get("website") or "",
        "description": (profile.get("description") or info.get("tagline") or "")[:240],
        "team_size": info.get("team_size"),
        "founded": info.get("founded"),
        "location": info.get("location"),
        "stage": info.get("stage"),
        "funding": [r.get("mention") for r in (funding.get("rounds") or []) if r.get("mention")][:3],
        "open_roles": len(profile.get("jobs") or []),
        "matching_roles": list(dict.fromkeys(j.get("title", "") for j in relevant if j.get("title")))[:5],
        "careers_url": profile.get("careers_url") or "",
        "fit": {"score": fit.get("score"), "level": fit.get("level"), "reasons": (fit.get("reasons") or [])[:4]}
        if fit else None,
        "researched_at": profile.get("researched_at"),
    }.items() if v not in (None, "", [], {})}


def _x_handle(url: str) -> str:
    m = re.search(r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})", url or "")
    return m.group(1).lower() if m else ""


def company_status(candidate: dict, profile: dict | None, post: dict, person: dict | None) -> dict:
    """How far the company and the author's link to it are confirmed."""
    domain, name = candidate["domain"], candidate.get("name") or ""
    status = "claimed"
    if profile is not None:
        reachable = not any("unreachable" in str(e) for e in profile.get("errors") or [])
        info = profile.get("company") or {}
        shown = " ".join(str(x or "") for x in (info.get("tagline"), info.get("overview"), info.get("meta_description"),
                                                 profile.get("description")))
        if reachable and (not name or _names_match(domain, name) or _mentions(shown, "", name)):
            status = "verified"
    handle = ((post.get("author") or {}).get("handle") or "").lower()
    bio = (person or {}).get("bio") or (post.get("author") or {}).get("bio") or ""
    site_x = _x_handle(((profile or {}).get("socials") or {}).get("x", ""))
    if (handle and site_x == handle) or _mentions(bio, domain, name):
        author_link = "verified"
    elif candidate.get("source") in ("post", "post link") and name:
        author_link = "claimed"
    else:
        author_link = "unknown"
    return {"status": status, "author_link": author_link}


# ── why it matters ──────────────────────────────────────────────
_SKILL_SPLIT = re.compile(r"[,;/|]+")


def _skills(text: str) -> list[str]:
    return [s.strip().lower() for s in _SKILL_SPLIT.split(text or "") if 1 < len(s.strip()) <= 40]


def facts_for(post: dict, company: dict | None, your_skills: str = "") -> dict:
    """Everything the 'why it matters' sentence may use, and nothing else."""
    a = post.get("analysis") or {}
    job = a.get("job") or {}
    mine = set(_skills(your_skills))
    skills = [s for s in (job.get("skills") or []) if isinstance(s, str)]
    extracted = post.get("extracted") or {}
    facts = {
        "kind": a.get("hiring_class") or "",
        "author_role": (a.get("author") or {}).get("person_role") or "",
        "company": (company or {}).get("name") or (a.get("author") or {}).get("company_name") or "",
        "role": job.get("title") or "",
        "seniority": job.get("seniority") or "",
        "employment": job.get("employment_type") if job.get("employment_type") not in (None, "unknown") else "",
        "location": job.get("location") or "",
        "remote": job.get("remote"),
        "salary": job.get("salary") or "",
        "years": [y for y in (job.get("min_years"), job.get("max_years")) if y is not None],
        "skills_asked": skills[:10],
        "your_matching_skills": [s for s in skills if s.lower() in mine][:8],
        "wants": [w.get("kind") for w in a.get("wants") or [] if w.get("kind")][:3],
        "ways_to_apply": len(extracted.get("apply_urls") or []) + len(
            [e for e in extracted.get("emails") or [] if e.get("status") in ("public_verified", "public_unverified")]),
    }
    if company:
        facts.update({k: company[k] for k in ("description", "team_size", "founded", "stage", "funding",
                                               "open_roles", "matching_roles") if company.get(k) not in (None, "", [])})
        if company.get("location"):
            facts["company_location"] = company["location"]          # the job's own location stays "location"
        if (company.get("fit") or {}).get("reasons"):
            facts["fit_reasons"] = company["fit"]["reasons"]
    return {k: v for k, v in facts.items() if v not in (None, "", [], 0) or (k == "remote" and v is not None)}


def why_from_facts(f: dict) -> str:
    """The sentence written by code (also the fallback for a bad AI answer)."""
    kind = f.get("kind")
    who = f.get("company") or "A company"
    if kind == "confirmed_opening":
        role = f.get("role") or "a role"
        head = f"{who} is hiring {role}" + (f" ({f['employment'].replace('_', '-')})" if f.get("employment") else "")
    elif kind == "hiring_signal":
        head = f"{who} is growing (no named opening yet)"
    else:
        head = f"{who}: someone is looking for " + (", ".join(w.replace("_", " ") for w in f.get("wants") or [])
                                                     or "collaborators")
    parts = [head]
    if f.get("your_matching_skills"):
        parts.append(f"you have {', '.join(f['your_matching_skills'][:4])}")
    if f.get("remote") is True:
        parts.append("remote")
    elif f.get("location"):
        parts.append(str(f["location"]))
    if f.get("team_size"):
        parts.append(f"team of {f['team_size']}")
    if f.get("matching_roles"):
        parts.append(f"{len(f['matching_roles'])} open role(s) there match your titles")
    if f.get("ways_to_apply"):
        parts.append("a way to apply is in the post")
    return "; ".join(parts)[:300] + "."


WHY_PROMPT = """You write why an X post matters to a job seeker, in one or two short sentences per post (at most 45 words).
{untrusted_note}

The person: {profile}

Rules:
- Use ONLY the facts given for that post. No company, name, number, place or claim that is not in its facts.
- No links, email addresses or phone numbers.
- Plain words; say plainly when it does not fit the person.

Answer with JSON only: {{"results": [{{"id": "<post id>", "why": "..."}}]}}

Posts:
{posts}
"""
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def why_problems(text: str, facts: dict) -> list[str]:
    """Why an AI sentence can't be used: the usual output checks, and numbers that are not in the facts."""
    problems = output_problems(text, min_words=4, max_words=60)
    given = json.dumps(facts, default=str)
    invented = [n for n in _NUMBER.findall(text or "") if n not in given and n.replace(",", "") not in given]
    if invented:
        problems.append(f"numbers not in the facts: {', '.join(invented[:3])}")
    return problems


def write_why(items: list[tuple[str, dict]], profile: str, generate: Callable[[str], tuple[str | None, str]] | None,
              batch: int = 10) -> dict[str, dict]:
    """{post id: {text, by: ai|rules, note}} for (post id, facts) items; the AI only when `generate` is given."""
    from engine.radar.analyse import parse_answer
    out = {pid: {"text": why_from_facts(f), "by": "rules"} for pid, f in items}
    if generate is None:
        return out
    facts = dict(items)
    for i in range(0, len(items), max(1, batch)):
        chunk = items[i:i + batch]
        blocks = "\n\n".join(f"id: {neutralize(pid, 40)}\n{fence('facts', json.dumps(f, default=str), 1500)}"
                             for pid, f in chunk)
        try:
            raw, _provider = generate(WHY_PROMPT.format(untrusted_note=UNTRUSTED_NOTE, profile=profile, posts=blocks))
        except Exception:
            continue                                        # the code-written sentences stay
        for pid, r in parse_answer(raw).items():
            text = re.sub(r"\s+", " ", str(r.get("why") or "")).strip()
            if pid not in facts or not text:
                continue
            problems = why_problems(text, facts[pid])
            if problems:
                out[pid]["note"] = "AI sentence not used: " + "; ".join(problems)[:160]
            else:
                out[pid] = {"text": text[:400], "by": "ai"}
    return out


def enriched_record(candidate: dict | None, profile: dict | None, how: str, status: dict | None) -> dict:
    """The `company` field of a discovery."""
    if candidate is None:
        return {"status": "unknown", "author_link": "unknown", "note": "no company website shown in the post or bio"}
    rec = {"domain": candidate["domain"], "name": candidate.get("name") or (profile or {}).get("name") or "",
           "source": candidate["source"], "research": how, **(status or {})}
    if profile is not None:
        rec["profile"] = company_summary(profile)
    return rec


def now() -> datetime:
    return datetime.now(UTC)
