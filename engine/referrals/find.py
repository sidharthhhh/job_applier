"""
engine/referrals/find.py — Referral Radar's --find-people: the people at ONE company, from LinkedIn, scored, with
an ask drafted for the best of them (you send it yourself).

    python main.py --referrals --find-people "Razorpay" --profile you
    python main.py --referrals --find-people https://www.linkedin.com/company/razorpay --profile you   # exact page
    python main.py --referrals --find-people "Razorpay" --refresh       # search again before the 30 days are up
    python main.py --referrals --find-people "Razorpay" --dry-run       # what it would search; LinkedIn not opened

One company per run. Before LinkedIn is opened: at most REFERRAL_FIND_PER_DAY searches a day (10), at least
REFERRAL_FIND_GAP_MINUTES between two (3), and a company searched in the last REFERRAL_FIND_CACHE_DAYS (30) is
answered from the people saved then. The page is read by personal/linkedin/people_search.py (one results page; it
stops at any login, check or search-limit page). Each person becomes a referral_people entry (source "linkedin
search"):
  1st-degree        a connection: asked directly
  2nd-degree        the mutual connection the card shows is asked for an intro (when they're among your saved
                    connections or your list)
  3rd / no mutual   not connected: a short connection-request note (tie "search")
Then the usual Referral Radar run for that company scores them and drafts the asks. When no saved opening fits there,
your saved Naukri / Wellfound jobs at that company are used, else one opening in your own role.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

from engine.core.log import get_logger
from engine.referrals.companies import company_key
from engine.referrals.people import first_name

log = get_logger("referrals")

SEARCHES = "referral_people_searches"
SOURCE = "linkedin search"
_COMPANY_LINK = re.compile(r"linkedin\.com/company/([^/?#\s]+)", re.I)


def company_people_url(slug: str, words: str = "") -> str:
    """A company's People tab on LinkedIn, searched for `words` (people who work there now)."""
    base = f"https://www.linkedin.com/company/{quote(slug, safe='-_.')}/people/"
    return base + (f"?{urlencode({'keywords': words})}" if words.strip() else "")


def company_search_url(name: str) -> str:
    return "https://www.linkedin.com/search/results/companies/?" + urlencode({"keywords": name})


def _int(config, key: str, default: int, low: int = 0) -> int:
    try:
        return max(low, int(float(str(config.setting(key, str(default)) or default))))
    except ValueError:
        return default


def find_settings(config, candidate: dict) -> dict:
    from engine.referrals.main import _field_word

    return {"per_day": _int(config, "REFERRAL_FIND_PER_DAY", 10), "gap": _int(config, "REFERRAL_FIND_GAP_MINUTES", 3),
            "cache_days": _int(config, "REFERRAL_FIND_CACHE_DAYS", 30),
            "max_people": _int(config, "REFERRAL_FIND_MAX_PEOPLE", 12, 1),
            "words": str(config.setting("REFERRAL_FIND_WORDS", "") or "").strip() or _field_word(candidate)}


def parse_target(value: str) -> tuple[str, str]:
    """(company name, LinkedIn company slug): a company link gives the slug; a name gives the name."""
    value = " ".join(str(value or "").split())
    m = _COMPANY_LINK.search(value)
    if m:
        slug = m.group(1).strip()
        return slug.replace("-", " "), slug
    return value, ""


class SearchLog:
    """One record per search (profile, company): when, the company page used, what was found, how it ended."""

    def __init__(self, db, profile: str):
        self.col = db[SEARCHES]
        self.profile = profile or "default"
        try:
            self.col.create_index([("profile", 1), ("at", -1)])
        except Exception:
            pass

    def add(self, doc: dict) -> None:
        self.col.insert_one({**doc, "profile": self.profile, "at": datetime.now(UTC)})

    def _since(self, when: datetime) -> list[dict]:
        return [d for d in self.col.find({"profile": self.profile}, {"_id": 0}) if _at(d) >= when]

    def searched_today(self) -> int:
        start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return sum(1 for d in self._since(start) if d.get("opened"))

    def this_month(self) -> int:
        start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return sum(1 for d in self._since(start) if d.get("opened"))

    def last_opened(self) -> datetime | None:
        times = [t for t in (_aware(d.get("at")) for d in self.col.find({"profile": self.profile, "opened": True},
                                                                         {"at": 1})) if t is not None]
        return max(times) if times else None

    @staticmethod
    def _is(doc: dict, ckey: str) -> bool:
        """This search was for that company: by the name you typed or LinkedIn's name for it."""
        return bool(ckey) and ckey in (doc.get("keys") or [doc.get("company_key")])

    def recent(self, ckey: str, days: int) -> dict | None:
        """The last search of this company within `days` that found people (they are reused)."""
        if days <= 0:
            return None
        done = [d for d in self._since(datetime.now(UTC) - timedelta(days=days))
                if self._is(d, ckey) and d.get("status") == "ok"]
        return max(done, key=_at) if done else None

    def slug_for(self, ckey: str) -> str:
        """The LinkedIn company page used for this company before (no company search needed again)."""
        hits = [d for d in self.col.find({"profile": self.profile}, {"_id": 0}) if d.get("slug") and self._is(d, ckey)]
        return str(max(hits, key=_at)["slug"]) if hits else ""


def _aware(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None


_EPOCH = datetime.min.replace(tzinfo=UTC)


def _at(doc: dict) -> datetime:
    return _aware(doc.get("at")) or _EPOCH


def person_from_card(card: dict, company: str, now: datetime) -> dict:
    """A parsed result card → a referral_people entry. Its key ("lis:<slug>") never overwrites your connections
    export ("li:<slug>"); people.merge_people joins the two."""
    name = card["name"]
    parts = name.split()
    degree, mutual = str(card.get("degree") or ""), str(card.get("mutual") or "").strip()
    if degree == "1st":
        tie = {"kind": "1st"}
    elif degree == "2nd" and mutual:
        tie = {"kind": "2nd", "detail": mutual}
    else:
        tie = {"kind": "search", "detail": f"{degree}-degree" if degree else "not connected"}
    return {"key": f"lis:{card['slug']}", "li_slug": card["slug"], "name": name,
            "first_name": first_name({"name": name}), "last_name": " ".join(parts[1:]),
            "url": f"https://www.linkedin.com/in/{card['slug']}/", "company": company,
            "company_key": company_key(company), "title": card.get("headline", ""), "ties": [tie],
            "source": SOURCE, "degree": degree, "mutual": mutual, "searched_at": now}


def saved_jobs_at(mongo_db, ckey: str, limit: int = 3) -> list[dict]:
    """Your saved Naukri / Wellfound jobs at this company (newest first): the openings to write about when no
    saved opening of Referral Radar's own fits there."""
    out: list[dict] = []
    for col, url_field in (("naukri_scraped_jobs", "apply_url"), ("wf_scraped_jobs", "apply_url")):
        try:
            for d in mongo_db[col].find({}, {"_id": 0, "title": 1, "company": 1, url_field: 1, "posted_at": 1,
                                             "scraped_at": 1, "job_id": 1}):
                if company_key(str(d.get("company") or "")) == ckey and d.get("title"):
                    out.append({"title": d["title"], "company": d.get("company") or "", "url": d.get(url_field) or "",
                                "key": f"{col}:{d.get('job_id') or d['title']}",
                                "posted_at": d.get("posted_at") or d.get("scraped_at")})
        except Exception:
            continue
    out.sort(key=lambda j: str(j.get("posted_at") or ""), reverse=True)
    return out[:limit]


def fallback_openings(mongo_db, company: str, candidate: dict, job_url: str = "") -> list[dict]:
    """Openings for the asks when Referral Radar has none at this company: your saved jobs there, else your role."""
    from engine.referrals.draft import _role

    saved = saved_jobs_at(mongo_db, company_key(company))
    if saved:
        return saved
    return [{"title": _role(candidate), "company": company, "url": job_url, "key": f"manual:{company_key(company)}"}]


def _show_people(people: list[dict]) -> None:
    for p in people:
        tie = p["ties"][0]
        how = {"1st": "1st-degree (you can message them)",
               "2nd": f"2nd-degree via {tie.get('detail')} (intro)"}.get(tie["kind"], f"{p.get('degree') or '3rd+'}"
                                                                                   "-degree (connection note)")
        log.info(f"[Find people]    • {p['name']} — {p.get('title') or 'no headline'} · {how}")


def find_people_command(store, intel, mongo_db, cfg, config, value: str, refresh: bool = False,
                        dry_run: bool = False, job_url: str = "", searcher=None) -> dict:
    """--referrals --find-people COMPANY: find (or reuse) the people at one company, then draft asks for it."""
    from engine.referrals.main import build

    name, slug = parse_target(value)
    if not name:
        log.error("[Find people] ❌ Give a company: --find-people \"Razorpay\" (or its LinkedIn company link)")
        return {}
    candidate = config.screening_profile()
    st = find_settings(config, candidate)
    ckey = company_key(name)
    searches = SearchLog(mongo_db, config.PROFILE_NAME)
    slug = slug or searches.slug_for(ckey)
    out: dict = {"company": name, "searched": False, "found": 0}
    recent = None if refresh else searches.recent(ckey, st["cache_days"])
    if recent:
        when = _aware(recent.get("at"))
        log.info(f"[Find people] 💾 {recent.get('company') or name} was searched on {when:%d %b} "
                 f"(REFERRAL_FIND_CACHE_DAYS={st['cache_days']}): using the {recent.get('found', 0)} people saved then "
                 "(--refresh searches again)")
        company = recent.get("company") or name
    elif dry_run:
        where = company_people_url(slug, st["words"]) if slug else company_search_url(name) + "  → its People tab"
        log.info(f"[Find people] 👀 Dry run: would open {where} (one results page), then draft asks. LinkedIn not "
                 "opened, nothing saved")
        company = name
    else:
        used, cap = searches.searched_today(), st["per_day"]
        if used >= cap:
            log.warning(f"[Find people] ⏸️  {used} companies searched today (REFERRAL_FIND_PER_DAY={cap}): the next "
                        "one tomorrow")
            return out
        last = searches.last_opened()
        wait = (last + timedelta(minutes=st["gap"]) - datetime.now(UTC)) if last else None
        if wait is not None and wait.total_seconds() > 0:
            mins = max(1, round(wait.total_seconds() / 60))
            log.warning(f"[Find people] ⏳ The last search was under {st['gap']} minutes ago "
                        f"(REFERRAL_FIND_GAP_MINUTES): run this again in about {mins} minute{'s' if mins != 1 else ''}")
            return out
        log.info(f"[Find people] 🔎 {name}: one LinkedIn search ({used + 1}/{cap} today, {searches.this_month()} this "
                 "month; LinkedIn's free accounts have a monthly search limit)")
        if searcher is None:                    # engine/cli.py hands in the LinkedIn bot's reader
            log.error("[Find people] ❌ This needs the LinkedIn bot (personal/linkedin), which this install doesn't have")
            return out
        try:
            res = searcher(name, slug=slug, words=st["words"], max_people=st["max_people"])
        except Exception as err:                    # the browser or the page failed: say so, count it, stop
            res = {"stopped": f"LinkedIn couldn't be read ({type(err).__name__}: {str(err)[:160]})", "kind": "error"}
        company = res.get("company") or name
        opened = True                               # LinkedIn was opened: it counts for the cap and the gap
        # 3) a search that found nobody isn't remembered: you can try another word without --refresh
        status = (res.get("kind") or "stopped") if res.get("stopped") else ("ok" if res.get("people") else "empty")
        people = [person_from_card(c, company, datetime.now(UTC)) for c in res.get("people") or []]
        searches.add({"company": company, "company_key": company_key(company) or ckey,
                      "keys": sorted({ckey, company_key(company)} - {""}), "slug": res.get("slug") or "",
                      "words": st["words"], "found": len(people), "cards": res.get("cards", 0), "status": status,
                      "stopped": res.get("stopped", ""), "opened": opened})
        out.update(searched=True, found=len(people))
        if res.get("candidates"):
            log.warning(f"[Find people] ❔ No LinkedIn company page is named exactly \"{name}\". Run again with the "
                        "one you mean:")
            for c in res["candidates"]:
                log.info(f"[Find people]    {c.get('name')}: --find-people https://www.linkedin.com/company/{c.get('slug')}")
            return out
        if res.get("stopped"):
            log.warning(f"[Find people] 🛑 Stopped: {res['stopped']}")
            if not people:
                return out
        for p in people:
            store.save_person(p)
        log.info(f"[Find people] 👥 {len(people)} people at {company} saved (from {res.get('cards', 0)} cards)"
                 + ("" if people else ": try REFERRAL_FIND_WORDS with another word, e.g. \"engineering\""))
        _show_people(people)
    openings = fallback_openings(mongo_db, company, candidate, job_url)
    result = build(store, intel, mongo_db, cfg, config, only=company, dry_run=dry_run,
                   fallback_openings=openings, show_searches=False) or {}
    out.update(result)
    return out
