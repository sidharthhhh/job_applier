"""
engine/research/resolver.py
Find a company's website domain from its NAME (job boards and Wellfound list names, not websites).

Order: 1) apply links that point at the company's own site  2) Wikidata label search (open data)
3) web search, when you set up a search key (CI_SEARCH_PROVIDER)  4) Clearbit's public autocomplete
(name → domain, no key; unofficial, so it is tried last). Candidates from 3) and 4) are verified by checking
that the homepage actually mentions the company name. Results (including misses) are cached in MongoDB.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from engine.research.extractors import html_to_text
from engine.research.sources import normalize_domain

CLEARBIT_SUGGEST = "https://autocomplete.clearbit.com/v1/companies/suggest"

# Hosts that are job boards / ATS / link shorteners, never a company's own site
NOT_COMPANY_HOSTS = (
    "wellfound.com", "angel.co", "himalayas.app", "weworkremotely.com", "remotive.com", "jobicy.com", "remoteok.com",
    "remoteok.io", "workingnomads.com", "arbeitnow.com", "news.ycombinator.com", "ycombinator.com", "linkedin.com",
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com", "bamboohr.com", "breezy.hr",
    "recruitee.com", "teamtailor.com", "personio.de", "personio.com", "jobvite.com", "icims.com", "myworkdayjobs.com",
    "workday.com", "rippling.com", "notion.site", "notion.so", "google.com", "forms.gle", "typeform.com",
    "bit.ly", "t.co", "github.com", "gitlab.com", "docs.google.com", "airtable.com", "calendly.com", "indeed.com",
    "glassdoor.com", "naukri.com", "otta.com", "welcometothejungle.com", "dover.com", "jobs.ashbyhq.com",
)
_SUFFIXES = re.compile(r"\b(inc|llc|ltd|limited|gmbh|corp|corporation|co|technologies|technology|labs|hq|ai|io|"
                       r"software|solutions|systems|group|pvt|private)\b\.?", re.I)


def norm_name(name: str) -> str:
    """'Acme Labs, Inc.' → 'acme' (for matching the same company across sources)."""
    n = _SUFFIXES.sub(" ", (name or "").lower())
    return re.sub(r"[^a-z0-9]+", "", n)


def _is_company_host(host: str) -> bool:
    host = host.lower().removeprefix("www.")
    return bool(host) and not any(host == h or host.endswith("." + h) for h in NOT_COMPANY_HOSTS)


def domain_from_links(links: list[str], name: str) -> str | None:
    """An apply link on the company's own site (e.g. acme.com/careers/123) reveals its domain."""
    key = norm_name(name)
    if len(key) < 4:          # "ab" would match part of almost any host
        return None
    for link in links or []:
        host = urlparse(link or "").netloc.lower().removeprefix("www.")
        labels = [lab.replace("-", "") for lab in host.split(".")]
        if _is_company_host(host) and any(lab.startswith(key[:5]) for lab in labels):
            return normalize_domain(host)
    return None


_DOMAIN_PREFIXES = ("get", "use", "try", "join", "go", "with", "hey", "meet", "hello", "its", "the")
_DOMAIN_SUFFIXES = ("hq", "app", "ai", "io", "labs", "tech", "dev", "inc", "co", "team", "online")


def _label_is_name(domain: str, key: str) -> bool:
    """acme.com / getacme.com / acmehq.io all 'are' Acme; tryhackme.com is not 'acme'."""
    label = re.sub(r"[^a-z0-9]", "", domain.split(".")[0].lower())
    if label == key:
        return True
    return any(label == p + key for p in _DOMAIN_PREFIXES) or any(label == key + s for s in _DOMAIN_SUFFIXES)


def base_name(name: str) -> str:
    """'EdgeQ Technologies Pvt Ltd' → 'EdgeQ' (display form without legal/industry suffixes)."""
    return re.sub(r"\s+", " ", _SUFFIXES.sub(" ", name or "")).strip(" ,.-") or (name or "").strip()


def _homepage_mentions(client, domain: str, name: str) -> bool:
    """The homepage must mention the company as a whole word ("Tyk" ≠ "Tyke")."""
    got = client.get_page(f"https://{domain}")
    if not got:
        return False
    text = html_to_text(got[1][:200_000]).lower()
    words = base_name(name).lower().split()
    if not words:
        return False
    pattern = r"\b" + r"[\s\-]*".join(re.escape(w) for w in words) + r"\b"
    return re.search(pattern, text) is not None


class DomainResolver:
    def __init__(self, client, cache_collection=None, search=None):
        """search: optional callable(name) -> candidate domains (web search); None = not used."""
        self.client = client
        self.cache = cache_collection
        self.search = search
        if self.cache is not None:
            self.cache.create_index("key", unique=True)

    def _cached(self, key: str):
        if self.cache is None:
            return None
        return self.cache.find_one({"key": key}, {"_id": 0})

    MISS_TTL_DAYS = 3   # "not found" is retried after this (sources keep improving)

    @classmethod
    def _fresh_miss(cls, hit: dict) -> bool:
        when = hit.get("resolved_at")
        if not isinstance(when, datetime):
            return False
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return datetime.now(UTC) - when < timedelta(days=cls.MISS_TTL_DAYS)

    def _store(self, key: str, name: str, domain: str | None, method: str) -> None:
        if self.cache is not None:
            self.cache.update_one({"key": key}, {"$set": {"key": key, "name": name, "domain": domain, "method": method,
                                                          "resolved_at": datetime.now(UTC)}}, upsert=True)

    def resolve(self, name: str, links: list[str] | None = None) -> tuple[str | None, str]:
        """Returns (domain or None, method). method ∈ apply-link | wikidata | web-search | clearbit | cache | not-found."""
        key = norm_name(name)
        if not key:
            return None, "not-found"
        hit = self._cached(key)
        if hit and (hit.get("domain") or self._fresh_miss(hit)):
            return hit.get("domain"), f"cache:{hit.get('method')}"

        dom = domain_from_links(links or [], name)
        if dom:
            self._store(key, name, dom, "apply-link")
            return dom, "apply-link"

        wiki = self._wikidata(name)
        if wiki:
            self._store(key, name, wiki, "wikidata")
            return wiki, "wikidata"

        for method, finder in (("web-search", self._searched), ("clearbit", self._clearbit)):
            for cand in finder(name):
                # Single everyday-word names ("everything", "pepper") appear on any homepage, so the
                # homepage check proves nothing: require the domain itself to be the name (pepper.com).
                if len(base_name(name).split()) == 1 and not _label_is_name(cand, key):
                    continue
                if _homepage_mentions(self.client, cand, name):
                    self._store(key, name, cand, method)
                    return cand, method

        self._store(key, name, None, "not-found")
        return None, "not-found"

    def _searched(self, name: str) -> list[str]:
        """Up to 3 company-looking domains from a web search (no job boards, social sites or link shorteners)."""
        if self.search is None:
            return []
        try:
            found = self.search(name) or []
        except Exception:
            return []
        out = [normalize_domain(d) for d in found if d]
        return [d for d in dict.fromkeys(out) if d and _is_company_host(d)][:3]

    def _clearbit(self, name: str) -> list[str]:
        """Ranked candidates: exact name → domain label equals name → name starts with it. Verified later."""
        key = norm_name(name)
        seen, data = set(), []
        for q in dict.fromkeys([name, base_name(name)]):
            for d in self.client.get_json(CLEARBIT_SUGGEST, params={"query": q}) or []:
                if isinstance(d, dict) and d.get("domain") and d["domain"] not in seen:
                    seen.add(d["domain"])
                    data.append(d)
        ranked: list[tuple[int, str]] = []
        for d in data:
            cand_name, dom = norm_name(d.get("name", "")), normalize_domain(d["domain"])
            label = re.sub(r"[^a-z0-9]", "", dom.split(".")[0])
            if cand_name == key:
                ranked.append((0, dom))
            elif label == key:
                ranked.append((1, dom))
            elif key and (cand_name.startswith(key) or key.startswith(cand_name)) and len(cand_name) >= 3:
                ranked.append((2, dom))
        return [dom for _, dom in sorted(ranked)[:3]]

    def _wikidata(self, name: str) -> str | None:
        safe = name.replace('"', "").replace("\\", "")[:80]
        q = f'''SELECT ?site WHERE {{ ?co rdfs:label "{safe}"@en; wdt:P856 ?site .
                 ?co wdt:P31/wdt:P279* wd:Q4830453 . }} LIMIT 1'''
        data = self.client.get_json("https://query.wikidata.org/sparql", params={"format": "json", "query": q},
                                    headers={"Accept": "application/sparql-results+json"}) or {}
        rows = data.get("results", {}).get("bindings", [])
        return normalize_domain(rows[0]["site"]["value"]) if rows else None
