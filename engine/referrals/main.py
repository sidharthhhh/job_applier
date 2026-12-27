"""
engine/referrals/main.py — Referral Radar: who you know at the companies with openings for you.

    python main.py --import-connections ~/Downloads/Connections.csv --profile you   # LinkedIn's export, once a month
    python main.py --referrals --profile you          # openings ↔ your connections: score, draft asks, export a CSV
    python main.py --referrals "Razorpay"             # one company
    python main.py --referrals --mark 12 sent         # you sent ask 12 (followed_up, replied, referred, interview,
                                                      # declined, skip)
    python main.py --referrals --status               # people, asks by status, follow-ups due
    python main.py --referrals --open                 # also open LinkedIn people searches (2nd-degree) in your
                                                      # browser for companies where you know nobody
    python main.py --referrals --find-people "Razorpay"   # the bot finds people at ONE company on LinkedIn (find.py)

Openings: the jobs already saved by Company Intel, --apply-links and Naukri (company-site jobs), re-checked for your
role, experience and countries as --ats-apply does; closed ones and those older than REFERRAL_MAX_JOB_AGE_DAYS are
left out. People, joined into one entry each (people.merge_people): LinkedIn's own export of your connections, your
own list (contacts.py), the authors of hiring posts the LinkedIn bot saved (hiring_posts.py) and your GitHub network
(github.py). Nothing is scraped and nothing is sent. For each company, the best REFERRAL_PEOPLE_PER_COMPANY people
(score.py) get a short message you review and send yourself (draft.py). Someone you asked isn't suggested again
for REFERRAL_COOLDOWN_DAYS, and nobody on your do-not-contact list is suggested.

2nd-degree, with you in the loop: for companies where you know nobody, the run lists LinkedIn people searches
(2nd-degree, your field; --open opens them in your browser). A normal run never reads LinkedIn: you look, and add the
people you like to your list with "via <mutual connection>". Only --find-people COMPANY has the bot read LinkedIn,
one company per run, capped (find.py). Their ask is written to that mutual connection, asking
for an intro, and counts as an ask of the mutual for the cooldown.
"""

from __future__ import annotations

import csv
import os
import re
import webbrowser
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from engine.core.log import get_logger
from engine.core.paths import data_path
from engine.referrals.companies import CompanyMatcher, company_key, near_misses, read_aliases, site_name
from engine.referrals.connections import read_connections
from engine.referrals.contacts import contacts_path, read_contacts
from engine.referrals.people import merge_people, person_ties, resolve_mutuals, seniority
from engine.referrals.score import best_tie, score
from engine.referrals.store import ASKED, EXPIRED, OPEN, STATUSES, ReferralStore

log = get_logger("referrals")

EXPORT_DIR = Path(data_path("exports"))
FIELDS = ["id", "status", "score", "name", "title", "company", "via", "via_url", "send_as", "why", "roles",
          "follow_up", "profile_url", "email", "message", "written_by", "updated"]
SEARCH_FIELDS = ["company", "openings", "roles", "search"]
_STATUS_WORDS = {"skip": "skipped", "followup": "followed_up", "followed-up": "followed_up", "follow_up": "followed_up",
                 "interviewing": "interview", "decline": "declined", "no": "declined", "introduced": "referred"}


def _int(cfg, key: str, default: int) -> int:
    try:
        return int(str(cfg.setting(key, str(default)) or default))
    except ValueError:
        return default


def _aware(value) -> datetime | None:
    """A datetime (naive = UTC) or an ISO date string → aware datetime; None when unknown."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00")[:25])
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _days_ago(value) -> float | None:
    when = _aware(value)
    return (datetime.now(UTC) - when).total_seconds() / 86400 if when else None


def _cell(value) -> str:
    """A CSV cell that can't run as a spreadsheet formula (names, titles and job titles are other people's text)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _shown(path: str) -> str:
    try:
        return os.path.relpath(path)
    except ValueError:                                  # another drive (Windows)
        return path


def aliases_path(cfg) -> str:
    from engine.core.config import PROFILES_DIR

    return os.path.join(PROFILES_DIR, cfg.PROFILE_NAME or "default", "company_aliases.txt")


# ── Import ──────────────────────────────────────────────────
def import_connections(store: ReferralStore, path: str, dry_run: bool = False) -> dict:
    """Read LinkedIn's Connections.csv into referral_people (field and seniority worked out once, here)."""
    from engine.ai.relevance_filter import person_role_fit

    try:
        people, skipped = read_connections(os.path.expanduser(path))
    except (OSError, ValueError) as err:
        log.error(f"[Referrals] ❌ Can't read {path}: {err}")
        return {}
    fits: Counter = Counter()
    levels: Counter = Counter()
    new = 0
    for p in people:
        p["company_key"] = company_key(p["company"])
        p["fit"] = person_role_fit(p["title"])
        p["seniority"] = seniority(p["title"])
        fits[p["fit"]] += 1
        levels[p["seniority"]] += 1
        if not dry_run:
            new += store.save_person(p)
    gone = store.mark_gone({p["key"] for p in people}) if not dry_run and people else 0
    with_email = sum(1 for p in people if p.get("email"))
    log.info(f"[Referrals] 📇 {len(people)} connections read from {os.path.basename(path)}"
             + (f" ({new} new, {len(people) - new} updated)" if not dry_run else " (dry run: nothing saved)")
             + (f"; {skipped} row(s) without a name or company skipped" if skipped else ""))
    log.info(f"[Referrals]    Field: {fits['same']} in your field · {fits['engineering']} other engineers · "
             f"{fits['recruiting']} recruiters / HR · {fits['other']} other")
    log.info(f"[Referrals]    Seniority: {levels['senior'] + levels['lead']} senior / lead · {levels['manager']} managers · "
             f"{levels['exec']} director+ · {levels['mid']} mid · {levels['junior']} junior · {with_email} shared an email")
    if gone:
        log.info(f"[Referrals]    {gone} people from your earlier export aren't in this one (not connected any more): "
                 "they won't be suggested")
    return {"read": len(people), "new": new, "skipped": skipped, "gone": gone}


# ── People, from every source ───────────────────────────────
SOURCE_NAMES = {"linkedin export": "connections", "your list": "from your list", "hiring post": "hiring-post authors",
                "github": "from GitHub", "linkedin search": "found with --find-people"}


def _do_not_contact(mongo_db):
    """is_blocked(email): the address or its domain is on your do-not-contact list (--do-not-contact)."""
    from engine.mail.sent_registry import DNC_COLLECTION

    try:
        entries = {str(d.get("entry") or "").strip().lower() for d in mongo_db[DNC_COLLECTION].find({}, {"entry": 1})}
    except Exception:
        entries = set()

    def blocked(email: str) -> bool:
        e = str(email or "").strip().lower()
        if "@" not in e or not entries:
            return False
        parts = e.split("@", 1)[1].split(".")
        return e in entries or any(".".join(parts[i:]) in entries for i in range(len(parts) - 1))
    return blocked


def github_settings(config) -> tuple[str, bool]:
    """(your GitHub login, on): REFERRAL_GITHUB_USER or YOUR_GITHUB; REFERRAL_GITHUB=false turns it off."""
    from engine.referrals.github import github_login

    login = github_login(str(config.setting("REFERRAL_GITHUB_USER", "") or getattr(config, "YOUR_GITHUB", "") or ""))
    on = str(config.setting("REFERRAL_GITHUB", "true")).strip().lower() not in ("0", "false", "no")
    return login, bool(login) and on


def gather_people(store: ReferralStore, mongo_db, config) -> tuple[list[dict], Counter]:
    """Everyone you could ask, one entry per person and company, with field and seniority worked out; and how many
    came from each source."""
    from engine.ai.relevance_filter import person_role_fit
    from engine.referrals.hiring_posts import poster_people

    blocked = _do_not_contact(mongo_db)
    people = store.all_people()
    keep = _int(config, "REFERRAL_FIND_KEEP_DAYS", 120)      # people found by a search: they may move on
    people = [p for p in people if p.get("source") != "linkedin search" or (_days_ago(p.get("searched_at")) or 0) <= keep]
    path = contacts_path(config)
    listed, problems = read_contacts(path)
    for problem in problems[:5]:
        log.warning(f"[Referrals] ⚠ {os.path.basename(path)} {problem}")
    posters: list[dict] = []
    try:
        posters = poster_people(mongo_db, config.PROFILE_NAME, _int(config, "REFERRAL_POST_DAYS", 60), blocked,
                                getattr(config, "MONGO_SENT_COLLECTION", "sent_emails") or "sent_emails")
    except Exception as err:
        log.debug(f"[Referrals] hiring posts not read: {err}")
    everyone = [p for p in people + listed + posters if p.get("company_key")]
    counts = Counter(str(p.get("source") or "linkedin export") for p in everyone)
    merged = merge_people(everyone)
    counts["joined"] = len(everyone) - len(merged)
    out = []
    for p in merged:
        if any(blocked(e) for e in p.get("emails") or []):
            counts["do-not-contact"] += 1
            continue
        title = str(p.get("title") or "")
        if title:
            p["fit"], p["seniority"] = person_role_fit(title), seniority(title)
        else:
            for_you = any(t.get("kind") == "hiring_post" and t.get("for_you") for t in person_ties(p))
            p["fit"] = "hiring" if for_you else "other"
            p["seniority"] = "mid"
        out.append(p)
    for warning in resolve_mutuals(out)[:5]:
        log.warning(f"[Referrals] ⚠ {warning}")
    out = [p for p in out if best_tie(p).get("kind") != "2nd" or p.get("via")]
    counts["2nd"] = sum(1 for p in out if best_tie(p).get("kind") == "2nd")
    return out, counts


def _people_line(counts: Counter) -> str:
    parts = [f"{counts[s]} {name}" for s, name in SOURCE_NAMES.items() if counts[s]]
    parts += [f"{counts['2nd']} of them 2nd-degree (intro via a mutual)"] if counts["2nd"] else []
    return (" · ".join(parts) + (f" ({counts['joined']} the same person in two places, joined)" if counts["joined"] else "")
            + (f" · {counts['do-not-contact']} on your do-not-contact list left out" if counts["do-not-contact"] else ""))


# ── Openings ────────────────────────────────────────────────
def fitting_openings(intel, mongo_db, cfg, config) -> tuple[list[dict], dict]:
    """Saved openings that fit this profile (as --ats-apply picks them), newest first, and why others were left out."""
    from engine.atsapply.main import COLLECTION as APPLICATIONS
    from engine.atsapply.main import _gazetteer, intel_jobs, link_jobs, naukri_jobs, queue

    jobs = intel_jobs(intel, cfg)
    if not intel.local:
        for source in (link_jobs, naukri_jobs):
            try:
                jobs += source(mongo_db)
            except Exception:
                pass
    closed: set[str] = set()
    applied: set[str] = set()
    try:
        for d in mongo_db[APPLICATIONS].find({"profile": config.PROFILE_NAME,
                                              "status": {"$in": ["closed", "applied", "already_applied"]}},
                                             {"key": 1, "status": 1}):
            (closed if d.get("status") == "closed" else applied).add(d.get("key"))
    except Exception:
        pass
    s = config.setting
    words = [w.strip().lower() for w in str(s("ATS_TITLE_KEYWORDS", "")).split(",") if w.strip()]
    not_words = [w.strip().lower() for w in str(s("ATS_TITLE_EXCLUDE", "")).split(",") if w.strip()]
    todo, skipped = queue(jobs, closed, cfg.JOB_COUNTRIES, True, _gazetteer(),
                          max_years=getattr(cfg, "MAX_JOB_EXPERIENCE", None), title_words=words, title_not=not_words)
    skipped["closed"] = skipped.pop("already handled", 0)
    max_age = _int(config, "REFERRAL_MAX_JOB_AGE_DAYS", 45)
    fresh = []
    for j in todo:
        age = _days_ago(j.get("posted_at"))
        if max_age and age is not None and age > max_age:
            skipped[f"older than {max_age} days"] = skipped.get(f"older than {max_age} days", 0) + 1
            continue
        fresh.append({**j, "applied": j["key"] in applied})
    return fresh, skipped


def _company_keys(matcher: CompanyMatcher, job: dict) -> tuple[str, set[str]]:
    """(the key a job's company is grouped by, every key it is known by): its name, an acronym in brackets and its
    website's name (Company Intel's domain, or a job link on the company's own site)."""
    from engine.atsapply.main import site_trust

    extra = []
    if job.get("domain"):
        extra.append(site_name(job["domain"]))
    elif job.get("url") and site_trust(job["url"], job.get("company", ""), [], []) == "company":
        extra.append(site_name(job["url"]))
    name_key = matcher.canon(company_key(job.get("company", "")))
    keys = matcher.keys(job.get("company", ""), tuple(e for e in extra if e))
    return (name_key or (sorted(keys)[0] if keys else "")), keys


# ── Matching ────────────────────────────────────────────────
def _job_line(job: dict) -> dict:
    return {"title": job.get("title") or "", "url": job.get("url") or job.get("naukri_url") or "",
            "key": job.get("key") or "", "applied": bool(job.get("applied"))}


def match(people: list[dict], openings: list[dict], asks: list[dict], matcher: CompanyMatcher, per_company: int,
          min_score: int, cooldown_days: int, only: str = "") -> dict:
    """New asks to draft (best first), drafted asks to refresh, companies with openings, and near-miss names."""
    index: dict[str, list[dict]] = defaultdict(list)
    names: dict[str, str] = {}
    for p in people:
        for k in matcher.keys(p.get("company", "")):
            index[k].append(p)
            names.setdefault(k, p.get("company", ""))
    groups: dict[str, dict] = {}
    want = matcher.keys(only) if only else set()
    for job in openings:
        gkey, keys = _company_keys(matcher, job)
        if not gkey or (want and not keys & want):
            continue
        g = groups.setdefault(gkey, {"name": job.get("company") or gkey, "jobs": [], "keys": set()})
        g["jobs"].append(job)
        g["keys"] |= keys
    by_pair = {(a.get("person_key"), a.get("company_key")): a for a in asks}
    # one open draft per person: none new while one waits for you, and one new per run (two names, one website).
    # An intro is an ask of the mutual connection too: they aren't asked twice either.
    chosen: set[str] = set()
    recently: set[str] = set()
    for a in asks:
        keys = {str(k) for k in [a.get("person_key"), *(a.get("send_to_keys") or [])] if k}
        if a.get("status") == "drafted":
            chosen |= keys
        elif a.get("status") in ASKED and (_days_ago(a.get("sent_at") or a.get("updated_at")) or 0) < cooldown_days:
            recently |= keys
    new: list[dict] = []
    refresh: list[dict] = []
    near: list[tuple[str, list[str]]] = []
    with_people = 0
    unreached: list[dict] = []
    known = list(index)
    for gkey, g in groups.items():
        found = {p["key"]: p for k in g["keys"] for p in index.get(k, [])}
        open_here = sum(1 for a in asks if a.get("company_key") == gkey and a.get("status") in OPEN)
        if not found:
            hints = near_misses(g["keys"], known)
            if hints:
                near.append((g["name"], [names.get(h, h) for h in hints]))
            if not open_here:
                unreached.append({"key": gkey, **g})
            continue
        with_people += 1
        ranked = []
        for p in found.values():
            scored = sorted(((score(p, j), j) for j in g["jobs"]), key=lambda x: -x[0][0])
            (pts, why), best = scored[0]
            jobs = [_job_line(best)] + [_job_line(j) for (_s, j) in scored[1:3]]
            ranked.append((pts, why, p, jobs))
        ranked.sort(key=lambda r: -r[0])
        slots = per_company - open_here
        reached = len(new) + len(refresh)
        for pts, why, p, jobs in ranked:
            item = {"person": p, "company_key": gkey, "company": g["name"], "score": pts, "why": why, "jobs": jobs}
            pkeys = p.get("keys") or [p["key"]]         # every key they're known by (a link added later, GitHub…)
            existing = next((by_pair[(k, gkey)] for k in pkeys if (k, gkey) in by_pair), None)
            if existing is not None and existing.get("status") != EXPIRED:
                if existing.get("status") == "drafted":
                    refresh.append({**item, "ask": existing})
                continue
            if existing is not None:                    # an expired draft comes back, under its old number
                item["id"] = existing.get("id")
            # whom the message goes to: the mutual connection for a 2nd-degree person, else themselves
            to = list((p.get("via") or {}).get("keys") or []) if best_tie(p).get("kind") == "2nd" else list(pkeys)
            item["send_to_keys"] = to
            if pts < min_score or slots <= 0 or {*pkeys, *to} & (recently | chosen):
                continue
            slots -= 1
            chosen.update(pkeys, to)
            new.append(item)
        if not open_here and len(new) + len(refresh) == reached:
            unreached.append({"key": gkey, **g})       # people known there, but nobody to ask: search too
    new.sort(key=lambda x: -x["score"])
    unreached.sort(key=lambda g: -len(g["jobs"]))
    return {"new": new, "refresh": refresh, "companies": len(groups), "with_people": with_people, "near": near,
            "openings": sum(len(g["jobs"]) for g in groups.values()), "unreached": unreached}


# ── 2nd-degree: LinkedIn searches you open yourself ─────────
def search_url(company_key: str, name: str, words: str) -> str:
    """LinkedIn's people search: 2nd-degree connections whose profile mentions your field and the company (its
    short name in quotes, 'DevOps "razorpay"'; the name as written when that's too short to be telling)."""
    from urllib.parse import urlencode

    from engine.referrals.companies import plain_name

    term = f'"{company_key}"' if len(company_key.replace(" ", "")) >= 4 else plain_name(name) or company_key
    keywords = f"{words} {term}".strip()
    return "https://www.linkedin.com/search/results/people/?" + urlencode(
        {"keywords": keywords, "network": '["S"]', "origin": "FACETED_SEARCH"})


def _field_word(candidate: dict) -> str:
    """The first word of your role ('DevOps & Cloud Engineer' → 'DevOps'), for the searches."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9+#.\-]*", str(candidate.get("role") or ""))
    return words[0] if words else ""


def search_links(unreached: list[dict], config, candidate: dict, dry_run: bool = False,
                 open_links: bool = False) -> list[dict]:
    """Companies with openings for you but nobody to ask: a LinkedIn people search each (2nd-degree, your field),
    best first → exports/referrals_search_<you>.csv; --open opens the top REFERRAL_OPEN_MAX in your browser. The bot
    never opens or reads these pages itself."""
    cap = _int(config, "REFERRAL_SEARCH_LINKS", 10)
    if not unreached or cap <= 0:
        return []
    words = str(config.setting("REFERRAL_SEARCH_WORDS", "") or "").strip() or _field_word(candidate)
    rows = []
    for g in unreached[:cap]:
        rows.append({"company": g["name"], "openings": len(g["jobs"]),
                     "roles": "\n".join(f"{j.get('title')} — {j.get('url') or j.get('naukri_url') or ''}"
                                        for j in g["jobs"][:3]),
                     "search": search_url(str(g["key"]), str(g["name"]), words)})
    log.info(f"[Referrals] 🔎 Nobody to ask yet at {len(unreached)} compan{'y' if len(unreached) == 1 else 'ies'} with "
             "openings for you. Look for 2nd-degree people there on LinkedIn yourself, then add the ones you like to "
             f"{_shown(contacts_path(config))} as: name | company | via <mutual connection> | their title | their link")
    for r in rows[:5]:
        log.info(f"[Referrals]    {r['company']} ({r['openings']} opening{'s' if r['openings'] != 1 else ''}): "
                 f"{r['search']}")
    if not dry_run:
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = EXPORT_DIR / f"referrals_search_{config.PROFILE_NAME or 'default'}.csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=SEARCH_FIELDS)
            w.writeheader()
            for r in rows:
                w.writerow({k: _cell(v) for k, v in r.items()})
        log.info(f"[Referrals]    All {len(rows)} searches → {path}" + ("" if open_links else " (--open opens them)"))
    if open_links:
        count = min(len(rows), _int(config, "REFERRAL_OPEN_MAX", 5))
        for r in rows[:count]:
            webbrowser.open(r["search"], new=2)
        log.info(f"[Referrals] 🌐 Opened {count} LinkedIn search(es) in your browser")
    return rows


# ── Run ─────────────────────────────────────────────────────
def build(store: ReferralStore, intel, mongo_db, cfg, config, only: str = "", limit: int | None = None,
          dry_run: bool = False, redraft: bool = False, open_links: bool = False,
          fallback_openings: list[dict] | None = None, show_searches: bool = True) -> dict:
    from engine.referrals.draft import draft_ask

    login, github_on = github_settings(config)
    if github_on and not dry_run:
        from engine.referrals.github import sync_github

        try:                                            # optional: never stops the run
            sync_github(store, login, getattr(cfg, "GITHUB_TOKEN", "") or "",
                        max_lookups=_int(config, "REFERRAL_GITHUB_MAX_LOOKUPS", 50),
                        refresh_days=_int(config, "REFERRAL_GITHUB_REFRESH_DAYS", 30))
        except Exception as err:
            log.warning(f"[Referrals] GitHub network not updated ({type(err).__name__}): the saved one is used")
    people, counts = gather_people(store, mongo_db, config)
    if not people:
        log.info("[Referrals] Nobody to ask yet. Download LinkedIn's export (Settings → Data privacy → Get a copy of "
                 "your data → Connections), then: python main.py --import-connections <Connections.csv> "
                 f"--profile {config.PROFILE_NAME or 'you'}. You can also list people yourself in "
                 f"{_shown(contacts_path(config))} (name | company | how you know them)")
        return {}
    matcher = CompanyMatcher(read_aliases(aliases_path(config)))
    openings, skipped = fitting_openings(intel, mongo_db, cfg, config)
    found = match(people, openings, store.all_asks(), matcher, per_company=_int(config, "REFERRAL_PEOPLE_PER_COMPANY", 2),
                  min_score=_int(config, "REFERRAL_MIN_SCORE", 50), cooldown_days=_int(config, "REFERRAL_COOLDOWN_DAYS", 90),
                  only=only)
    if only and not found["companies"] and fallback_openings:
        # --find-people: no saved opening of ours fits there; your saved jobs there, or your own role, instead
        log.info(f"[Referrals] No saved opening that fits you at \"{only}\": asking about "
                 + ", ".join(f"\"{j.get('title')}\"" for j in fallback_openings[:3]))
        openings = [{**j, "company": j.get("company") or only} for j in fallback_openings]
        found = match(people, openings, store.all_asks(), matcher,
                      per_company=_int(config, "REFERRAL_PEOPLE_PER_COMPANY", 2),
                      min_score=_int(config, "REFERRAL_MIN_SCORE", 50),
                      cooldown_days=_int(config, "REFERRAL_COOLDOWN_DAYS", 90), only=only)
    if only and not found["companies"]:
        log.info(f"[Referrals] No saved opening that fits you at \"{only}\" right now (closed, too old, or not your role). "
                 "Run Company Intel, Naukri or --apply-links to find more")
        return {"new": 0, "refreshed": 0, "openings": 0}
    left_out = ", ".join(f"{n} {why}" for why, n in skipped.items() if n)
    log.info(f"[Referrals] {found['openings']} openings fit you at {found['companies']} companies"
             + (f" ({left_out} left out)" if left_out and not only else "")
             + f" · you know people at {found['with_people']} of them")
    log.info(f"[Referrals] People: {_people_line(counts)}")
    cap = limit or _int(config, "REFERRAL_MAX_NEW_ASKS", 10)
    todo = found["new"][:cap]
    use_ai = not dry_run and str(config.setting("REFERRAL_AI", "true")).strip().lower() not in ("0", "false", "no")
    candidate = config.screening_profile()
    now = datetime.now(UTC)
    next_id = store.next_id()
    writers: Counter = Counter()
    for item in todo:
        p = item["person"]
        message, by = draft_ask(p, item["company"], item["jobs"], candidate, use_ai=use_ai)
        writers[by] += 1
        ask_id = item.get("id")
        if not ask_id:
            ask_id, next_id = next_id, next_id + 1
        via = (p.get("via") or {}) if best_tie(p).get("kind") == "2nd" else {}
        send_as = "connection note" if best_tie(p).get("kind") == "search" else "message"
        ask = {"id": ask_id, "send_as": send_as, "person_key": p["key"], "company_key": item["company_key"],
               "company": item["company"], "name": p.get("name", ""), "first_name": p.get("first_name", ""),
               "title": p.get("title", ""), "url": p.get("url", ""),
               # an intro goes to the mutual connection: their name, link and email (when shared) are what you need
               "email": via.get("email", "") if via else p.get("email", ""),
               "via": via.get("name", ""), "via_url": via.get("url", ""), "send_to_keys": item["send_to_keys"],
               "fit": p.get("fit", ""), "seniority": p.get("seniority", ""), "degree": best_tie(p).get("kind"),
               "ties": [t.get("kind") for t in person_ties(p)], "sources": p.get("sources") or [],
               "score": item["score"], "why": item["why"], "jobs": item["jobs"], "status": "drafted",
               "message": message, "written_by": by, "created_at": now, "drafted_at": now}
        if not dry_run:
            store.save_ask(ask)
        roles = " · ".join(j["title"] + (" (applied)" if j["applied"] else "") for j in item["jobs"][:2])
        log.info(f"[Referrals] {'📝' if not dry_run else '👀'} #{ask['id']} · {item['score']} · {ask['name']} — "
                 f"{ask['title'] or 'title not listed'} @ {item['company']}"
                 + (f" · intro asked of {via.get('name') or 'your mutual connection'}" if via else "")
                 + (" · not connected: send it as a connection request note" if send_as == "connection note" else ""))
        log.info(f"[Referrals]      {' · '.join(item['why'])}")
        log.info(f"[Referrals]      for: {roles}" + (f" (+{len(item['jobs']) - 2} more)" if len(item["jobs"]) > 2 else ""))
    refreshed = 0
    for item in found["refresh"]:
        ask = {**item["ask"], "score": item["score"], "why": item["why"], "jobs": item["jobs"]}
        if redraft:                                     # a template when AI is off (REFERRAL_AI=false)
            ask["message"], ask["written_by"] = draft_ask(item["person"], item["company"], item["jobs"], candidate,
                                                          use_ai=use_ai)
            ask["drafted_at"] = now
        if not dry_run:
            store.save_ask(ask)
        refreshed += 1
    expired = 0
    if not only and openings:                          # drafts nothing matched this time: openings gone, or person
        kept = {(i["ask"].get("person_key"), i["company_key"]) for i in found["refresh"]}
        kept |= {(i["person"]["key"], i["company_key"]) for i in todo}
        for ask in store.all_asks():
            if ask.get("status") == "drafted" and (ask.get("person_key"), ask.get("company_key")) not in kept:
                expired += 1
                if not dry_run:
                    store.save_ask({**ask, "status": EXPIRED, "expired_at": now})
    if expired:
        log.info(f"[Referrals] {expired} unsent draft(s) {'would expire' if dry_run else 'expired'}: their openings "
                 "closed or got too old, or you're no longer connected (one comes back, same number, if its company has "
                 "a fitting opening again)")
    if len(found["new"]) > cap:
        log.info(f"[Referrals] {len(found['new']) - cap} more people to ask: run again later (REFERRAL_MAX_NEW_ASKS={cap}, "
                 "or --limit N)")
    searches = search_links(found["unreached"], config, candidate, dry_run=dry_run, open_links=open_links) \
        if show_searches else []                     # --find-people: the bot just looked there itself
    for company, hints in found["near"][:8]:
        log.info(f"[Referrals] ❔ Same company? opening at \"{company}\" ~ your contacts at "
                 + ", ".join(f'"{h}"' for h in hints[:3]) + f": if so, add \"{company} = {hints[0]}\" to "
                 f"{_shown(aliases_path(config))}")
    if dry_run:
        log.info(f"[Referrals] Dry run: {len(todo)} ask(s) shown with template messages, nothing saved")
        return {"new": len(todo), "refreshed": refreshed, "openings": found["openings"], "searches": len(searches)}
    path = export(store, config)
    made = ", ".join(f"{n} by {w}" for w, n in writers.items()) or "none"
    log.info(f"[Referrals] New asks: {len(todo)} ({made}) · drafts refreshed: {refreshed} → {path}")
    if todo or refreshed:
        first = min((a["id"] for a in store.all_asks() if a.get("status") == "drafted" and a.get("id")),
                    default=next_id)
        log.info("[Referrals] Next: send the messages you like yourself (LinkedIn, or email when they shared one), then "
                 f"mark them: python main.py --referrals --mark {first} sent --profile {config.PROFILE_NAME or 'you'}")
    follow_ups(store, config)
    return {"new": len(todo), "refreshed": refreshed, "openings": found["openings"], "export": str(path),
            "searches": len(searches)}


def _follow_up(ask: dict, days: int) -> str:
    if ask.get("status") not in ("sent",):
        return ""
    ago = _days_ago(ask.get("sent_at"))
    return f"follow up (sent {int(ago)} days ago)" if ago is not None and ago >= days else ""


def follow_ups(store: ReferralStore, config) -> list[dict]:
    days = _int(config, "REFERRAL_FOLLOWUP_DAYS", 5)
    due = [a for a in store.all_asks() if _follow_up(a, days)]
    for a in due:
        log.info(f"[Referrals] ⏰ #{a['id']} {a.get('name')} @ {a.get('company')}: {_follow_up(a, days)}, no reply yet. "
                 f"One short nudge, then mark it: --referrals --mark {a['id']} followed_up")
    return due


_ORDER = {s: i for i, s in enumerate(("drafted", "sent", "followed_up", "replied", "referred", "interview", "declined"))}


def export(store: ReferralStore, config) -> Path:
    """exports/referrals_<profile>.csv: every ask but skipped ones, follow-ups due first, then drafts by score."""
    days = _int(config, "REFERRAL_FOLLOWUP_DAYS", 5)
    asks = [a for a in store.all_asks() if a.get("status") not in ("skipped", EXPIRED)]
    asks.sort(key=lambda a: (not _follow_up(a, days), _ORDER.get(str(a.get("status")), 9), -int(a.get("score") or 0)))
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = EXPORT_DIR / f"referrals_{config.PROFILE_NAME or 'default'}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for a in asks:
            updated = _aware(a.get("updated_at"))
            row = {"id": a.get("id"), "status": a.get("status"), "score": a.get("score"), "name": a.get("name"),
                   "title": a.get("title"), "company": a.get("company"), "via": a.get("via"),
                   "via_url": a.get("via_url"), "send_as": a.get("send_as") or "message",
                   "why": " · ".join(a.get("why") or []),
                   "roles": "\n".join(f"{j.get('title')} — {j.get('url')}" for j in a.get("jobs") or []),
                   "follow_up": _follow_up(a, days), "profile_url": a.get("url"), "email": a.get("email"),
                   "message": a.get("message"), "written_by": a.get("written_by"),
                   "updated": updated.strftime("%Y-%m-%d %H:%M") if updated else ""}
            w.writerow({k: _cell(v) for k, v in row.items()})
    return path


def mark_asks(store: ReferralStore, marks: list[list[str]], config) -> int:
    done = 0
    for raw_id, raw_status in marks:
        status = _STATUS_WORDS.get(raw_status.strip().lower(), raw_status.strip().lower())
        if status not in STATUSES:
            log.error(f"[Referrals] ❌ Unknown status '{raw_status}': use one of {', '.join(STATUSES)}")
            continue
        try:
            ask_id = int(str(raw_id).lstrip("#"))
        except ValueError:
            log.error(f"[Referrals] ❌ '{raw_id}' isn't an ask number (see the id column of the referrals CSV)")
            continue
        ask = store.mark(ask_id, status)
        if ask is None:
            log.error(f"[Referrals] ❌ No ask #{ask_id} for this profile")
            continue
        done += 1
        log.info(f"[Referrals] ✅ #{ask_id} {ask.get('name')} @ {ask.get('company')} → {status}")
    if done:
        export(store, config)
    return done


def show_status(store: ReferralStore, config, mongo_db=None) -> dict:
    exported = store.all_people(with_gone=True, source="linkedin export")
    gone = sum(1 for p in exported if p.get("gone"))
    stamps = [d for d in (_aware(p.get("updated_at")) for p in exported) if d is not None]
    last = max(stamps) if stamps else None
    people, counts = gather_people(store, mongo_db, config) if mongo_db is not None else (
        [p for p in store.all_people() if p.get("company_key")], Counter())
    fits = Counter(p.get("fit") for p in people)
    senior = sum(1 for p in people if p.get("seniority") in ("senior", "lead", "manager"))
    log.info(f"[Referrals] People: {len(people)} you could ask"
             + (f" ({_people_line(counts)})" if counts else "")
             + f" · {fits['same']} in your field · {senior} senior / lead / manager · {fits['recruiting']} recruiters")
    if last or gone:
        log.info("[Referrals]    LinkedIn export" + (f": last import {last:%Y-%m-%d}" if last else "")
                 + (f" · {gone} no longer connected" if gone else ""))
    if last and (_days_ago(last) or 0) > 30:
        log.info("[Referrals]    Your export is over a month old: download a fresh one from LinkedIn and import it again")
    login, github_on = github_settings(config)
    if github_on:
        log.info(f"[Referrals]    GitHub network of {login}: {counts['github']} with a company (updated on --referrals runs)")
    asks = store.all_asks()
    by_status = Counter(a.get("status") for a in asks)
    log.info("[Referrals] Asks: " + (" · ".join(f"{by_status[s]} {s}" for s in (*STATUSES, EXPIRED) if by_status[s])
                                    or "none yet"))
    intros = [a for a in asks if a.get("degree") == "2nd" and a.get("status") not in ("skipped", EXPIRED)]
    if intros:
        log.info(f"[Referrals]    {len(intros)} of them intros asked of a mutual connection "
                 f"({sum(1 for a in intros if a.get('status') in ('referred', 'interview'))} introduced)")
    sent = sum(by_status[s] for s in ASKED)
    if sent:
        answered = sum(by_status[s] for s in ("replied", "referred", "interview", "declined"))
        log.info(f"[Referrals] Funnel: {sent} asked → {answered} answered → "
                 f"{by_status['referred'] + by_status['interview']} referred → {by_status['interview']} interviews")
    follow_ups(store, config)
    return {"people": len(people), **{s: by_status[s] for s in STATUSES}}


def run_referrals(args, people_searcher=None) -> dict:
    """--referrals [COMPANY] / --import-connections FILE / --referrals --mark ID STATUS / --referrals --status /
    --find-people COMPANY (people_searcher: the LinkedIn bot's reader, handed in by engine/cli.py)."""
    from engine.core.config import Config
    from engine.research.config import CompanyIntelConfig as CI
    from engine.research.database import CompanyIntelDB

    CI.load(getattr(args, "profile", None))
    dry_run = bool(getattr(args, "dry_run", False)) or bool(Config.DRY_RUN)
    try:
        intel = CompanyIntelDB(CI.MONGO_URI, CI.MONGO_DB, CI.COLLECTION, CI.STORAGE)
    except Exception as err:
        log.error(f"[Referrals] ❌ MongoDB not reachable ({err}). Start it with: docker start mongodb")
        return {}
    store = ReferralStore(intel.client[CI.MONGO_DB], Config.PROFILE_NAME)
    out: dict = {}
    try:
        if getattr(args, "import_connections", None):
            out["imported"] = import_connections(store, args.import_connections, dry_run)
            if not out["imported"]:
                return out
        if getattr(args, "mark", None):
            out["marked"] = mark_asks(store, args.mark, Config)
            return out
        if getattr(args, "status", False):
            out["status"] = show_status(store, Config, intel.client[CI.MONGO_DB])
            return out
        if getattr(args, "find_people", None):
            from engine.referrals.find import find_people_command

            out.update(find_people_command(store, intel, intel.client[CI.MONGO_DB], CI, Config, args.find_people,
                                           refresh=bool(getattr(args, "refresh", False)), dry_run=dry_run,
                                           job_url=str(getattr(args, "job_url", None) or ""),
                                           searcher=people_searcher))
            return out
        chosen = getattr(args, "referrals", None)
        if chosen:
            out.update(build(store, intel, intel.client[CI.MONGO_DB], CI, Config,
                             only="" if chosen == "all" else str(chosen), limit=getattr(args, "limit", None),
                             dry_run=dry_run, redraft=bool(getattr(args, "redraft", False)),
                             open_links=bool(getattr(args, "open", False))))
        elif out.get("imported"):
            log.info(f"[Referrals] Next: python main.py --referrals --profile {Config.PROFILE_NAME or 'you'} "
                     "(matches your connections with the openings that fit you)")
    finally:
        intel.close()
    return out
