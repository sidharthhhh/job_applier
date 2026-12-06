"""
engine/research/search.py
Optional web search with YOUR OWN API key. Nothing is searched unless you add a key.

  CI_SEARCH_PROVIDER = auto (default) | exa | tavily | brave | serper | off
    auto: the first provider whose key is set, in this order: Exa (EXA_API_KEY), Tavily (TAVILY_API_KEY),
          Brave (BRAVE_SEARCH_API_KEY). Serper (SERPER_API_KEY) resells Google results, so it is used only when
          you choose it by name.

What it is used for:
  1. Finding a company's website when only its name is known (after apply links and Wikidata, before
     Clearbit). The homepage is still crawled and must name the company before the domain is accepted.
  2. Press and web mentions from the last 12 months, shown in the export (not with Brave: its terms forbid
     keeping search results, so Brave is used for website lookups only).

Rules: queries contain only a company name, never a person's name or an address; at most CI_SEARCH_MAX_PER_RUN
searches per run (default 50), so a run can't spend your credits unexpectedly; keys are sent only to their own
provider and never logged.
"""

from __future__ import annotations

import re
import threading
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

PROVIDERS = ("exa", "tavily", "brave", "serper")
KEY_NAMES = {"exa": "EXA_API_KEY", "tavily": "TAVILY_API_KEY", "brave": "BRAVE_SEARCH_API_KEY", "serper": "SERPER_API_KEY"}
AUTO_ORDER = ("exa", "tavily", "brave")         # serper only when chosen by name
NO_STORAGE = {"brave"}                          # terms: no storing or caching results beyond transient use

# Sites that are never "the company's own website" and never count as press about it (directories, social,
# job sites, data brokers)
_NOT_COMPANY_HOSTS = ("linkedin.com", "x.com", "twitter.com", "facebook.com", "instagram.com", "youtube.com", "wikipedia.org",
                      "crunchbase.com", "glassdoor.com", "indeed.com", "wellfound.com", "ycombinator.com", "github.com",
                      "medium.com", "reddit.com", "tracxn.com", "pitchbook.com", "zoominfo.com", "apollo.io", "rocketreach.co",
                      "dnb.com", "owler.com", "craft.co", "cbinsights.com", "g2.com", "capterra.com", "producthunt.com",
                      "apps.apple.com", "play.google.com", "naukri.com", "ambitionbox.com", "signalhire.com", "lusha.com")
_NOT_COMPANY_PATHS = ("bloomberg.com/profile",)


def choose_provider(choice: str, keys: dict[str, str]) -> tuple[str | None, str]:
    """(provider, key), or (None, "") when search is off or no usable key is set."""
    choice = (choice or "auto").strip().lower()
    if choice in ("off", "none", "false", "no", ""):
        return None, ""
    if choice in PROVIDERS:
        return (choice, keys[choice]) if keys.get(choice) else (None, "")
    return next(((p, keys[p]) for p in AUTO_ORDER if keys.get(p)), (None, ""))


def _host(url: str) -> str:
    return urlparse(url or "").netloc.lower().split(":")[0].removeprefix("www.")


def _is_listing_site(url: str) -> bool:
    host = _host(url)
    return (any(host == h or host.endswith("." + h) for h in _NOT_COMPANY_HOSTS)
            or any(p in (url or "").lower() for p in _NOT_COMPANY_PATHS))


class WebSearch:
    def __init__(self, client, provider: str, key: str, max_per_run: int = 50):
        self.client, self.provider, self._key = client, provider, key
        self.max_per_run, self.used = max_per_run, 0
        self._lock = threading.Lock()

    @property
    def can_store(self) -> bool:
        return self.provider not in NO_STORAGE

    def _take(self) -> bool:
        with self._lock:
            if self.used >= self.max_per_run:
                return False
            self.used += 1
            return True

    # ── one query, normalised to [{title, url, snippet, date}] ──
    def search(self, query: str, count: int = 8, recent_days: int | None = None, kind: str = "web") -> list[dict]:
        if not self._take():
            return []
        since = (datetime.now(UTC) - timedelta(days=recent_days)) if recent_days else None
        p, key = self.provider, self._key
        if p == "exa":
            body: dict = {"query": query, "numResults": count, "type": "auto"}
            if kind == "company":
                body["category"] = "company"            # date filters aren't allowed with this category
            elif since:
                body["startPublishedDate"] = since.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            data = self.client.post_json("https://api.exa.ai/search", body, headers={"x-api-key": key}) or {}
            rows = [(r.get("title"), r.get("url"), r.get("text") or r.get("summary"), r.get("publishedDate"))
                    for r in data.get("results") or []]
        elif p == "tavily":
            body = {"query": query, "max_results": count, "search_depth": "basic"}
            if since:
                body.update(topic="news", days=recent_days)
            data = self.client.post_json("https://api.tavily.com/search", body,
                                         headers={"Authorization": f"Bearer {key}"}) or {}
            rows = [(r.get("title"), r.get("url"), r.get("content"), r.get("published_date"))
                    for r in data.get("results") or []]
        elif p == "brave":
            params: dict = {"q": query, "count": min(count, 20)}
            if since:
                params["freshness"] = "py"
            data = self.client.get_json("https://api.search.brave.com/res/v1/web/search", params=params,
                                        headers={"X-Subscription-Token": key, "Accept": "application/json"}) or {}
            rows = [(r.get("title"), r.get("url"), r.get("description"), r.get("page_age") or r.get("age"))
                    for r in (data.get("web") or {}).get("results") or []]
        elif p == "serper":
            body = {"q": query, "num": count}
            if since:
                body["tbs"] = "qdr:y"
            data = self.client.post_json("https://google.serper.dev/search", body, headers={"X-API-KEY": key}) or {}
            site = (data.get("knowledgeGraph") or {}).get("website")
            rows = ([("knowledge graph", site, "", None)] if site else []) + [
                (r.get("title"), r.get("link"), r.get("snippet"), r.get("date")) for r in data.get("organic") or []]
        else:
            return []
        out = []
        for title, url, snippet, date in rows:
            if url and str(url).startswith(("http://", "https://")):
                out.append({"title": re.sub(r"\s+", " ", str(title or "")).strip()[:160], "url": str(url)[:300],
                            "snippet": re.sub(r"\s+", " ", str(snippet or "")).strip()[:300], "date": str(date or "")[:10]})
        return out

    # ── uses ────────────────────────────────────────────────
    def find_domains(self, name: str) -> list[str]:
        """Candidate websites for a company name (the resolver verifies each one by crawling its homepage)."""
        results = self.search(name if self.provider == "exa" else f'"{name}" official website', count=6, kind="company")
        hosts = [_host(r["url"]) for r in results if not _is_listing_site(r["url"])]
        return [h for h in dict.fromkeys(hosts) if h]

    def mentions(self, name: str | None, domain: str, limit: int = 5) -> list[dict]:
        """Press and web mentions from the last 12 months (other sites only, the name must appear)."""
        if not self.can_store or not name or len(name.strip()) < 3:
            return []
        pattern = re.compile(r"(?<![\w-])" + r"[\s\-]*".join(re.escape(w) for w in name.split()) + r"(?![\w-])", re.I)
        out = []
        for r in self.search(f'"{name}"', count=10, recent_days=365):
            host = _host(r["url"])
            if not host or host == domain or host.endswith("." + domain) or _is_listing_site(r["url"]):
                continue
            if pattern.search(r["title"] + " " + r["snippet"]):
                out.append({"title": r["title"], "url": r["url"], "site": host, "date": r["date"], "source": self.provider})
        return out[:limit]


def from_config(client, cfg) -> WebSearch | None:
    """The configured search, or None (no key set / CI_SEARCH_PROVIDER=off)."""
    provider, key = choose_provider(getattr(cfg, "SEARCH_PROVIDER", "auto"), getattr(cfg, "SEARCH_KEYS", {}) or {})
    if not provider:
        return None
    return WebSearch(client, provider, key, int(getattr(cfg, "SEARCH_MAX_PER_RUN", 50) or 50))
