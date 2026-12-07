"""
engine/research/open_signals.py
Is the company real, growing, in the news? Free, keyless signals (each one optional, CI_USE_* switches):

  · News: GDELT DOC 2.0 (free, commercial use with citation; rolling 3 months; ~20 s per query, so off by default)
  · Funding news: five startup-funding RSS feeds, read once per run and matched to the company by name or domain
  · DNS profile: mail provider (MX), services named in SPF, DMARC policy, verification records (TXT)
  · Domain age: RDAP, the registries' official lookup, found through IANA's bootstrap file (RFC 9224)
  · Tranco rank: the daily top-1M domain list, downloaded at most once a day and read locally (never republished)

A missing signal means little for a small startup: presence is evidence, absence is neutral.
Funding items are export-only context: they are never given to the outreach AI.
"""

from __future__ import annotations

import io
import os
import re
import threading
import time
import zipfile
from datetime import UTC, datetime

from engine.research.signals import parse_feed

# ── News (GDELT) ────────────────────────────────────────────
GDELT_DOC = "https://api.gdeltproject.org/api/v2/doc/doc"


def _name_re(name: str) -> re.Pattern | None:
    """Whole-word, case-insensitive company name; None for names too short to match safely."""
    name = (name or "").strip()
    if len(name) < 4 and " " not in name:
        return None
    return re.compile(r"(?<![\w-])" + r"[\s\-]*".join(re.escape(w) for w in name.split()) + r"(?![\w-])", re.I)


def _gdelt_date(raw: str) -> str:
    try:
        return datetime.strptime(raw[:15], "%Y%m%dT%H%M%S").date().isoformat()
    except (TypeError, ValueError):
        return ""


def gdelt_news(client, name: str | None, limit: int = 5) -> list[dict]:
    """Recent articles (last 3 months) whose headline names the company. Slow (~20 s), so it is opt-in."""
    pattern = _name_re(name or "")
    if pattern is None:
        return []
    data = client.get_json(GDELT_DOC, params={"query": f'"{name}"', "mode": "artlist", "format": "json",
                                              "maxrecords": 25, "timespan": "3m", "sort": "datedesc"},
                           timeout=45, retry=False) or {}
    out, seen = [], set()
    for a in data.get("articles") or [] if isinstance(data, dict) else []:
        title = re.sub(r"\s+", " ", str(a.get("title") or "")).strip()
        if not title or not pattern.search(title) or title.lower() in seen:
            continue
        seen.add(title.lower())
        out.append({"title": title[:160], "url": str(a.get("url") or "")[:300], "site": a.get("domain") or "",
                    "date": _gdelt_date(str(a.get("seendate") or "")), "source": "GDELT"})
    return out[:limit]


# ── Funding news (RSS) ──────────────────────────────────────
FUNDING_FEEDS = {
    "TechCrunch": "https://techcrunch.com/category/venture/feed/",
    "Inc42": "https://inc42.com/tag/funding/feed/",
    "Entrackr": "https://entrackr.com/rss",
    "YourStory": "https://yourstory.com/category/funding/feed",
    "Crunchbase News": "https://news.crunchbase.com/sections/venture/feed/",
}   # EU-Startups' feed sits behind a bot challenge, so it is left out rather than worked around


class FundingNews:
    """The funding feeds, read once (on first use) and shared by every company of the run."""

    def __init__(self, feeds: dict[str, str] | None = None):
        self.feeds = FUNDING_FEEDS if feeds is None else feeds
        self._items: list[dict] | None = None
        self._lock = threading.Lock()

    def _load(self, client) -> list[dict]:
        with self._lock:
            if self._items is None:
                items = []
                for site, url in self.feeds.items():
                    try:
                        posts = parse_feed(client.get_feed(url) or "")
                    except Exception:
                        posts = []
                    items += [{"title": p["title"], "url": p["url"], "date": p["date"], "site": site} for p in posts]
                self._items = items
            return self._items

    def for_company(self, client, name: str | None, domain: str = "") -> list[dict]:
        pattern = _name_re(name or "")
        dom = (domain or "").lower()
        if pattern is None and not dom:
            return []
        return [i for i in self._load(client)
                if (pattern and pattern.search(i["title"])) or (dom and dom in (i["title"] + " " + i["url"]).lower())][:5]


# ── DNS profile ─────────────────────────────────────────────
MAIL_PROVIDERS = (("google.com", "Google Workspace"), ("googlemail.com", "Google Workspace"),
                  ("outlook.com", "Microsoft 365"), ("zoho", "Zoho Mail"), ("protonmail", "Proton Mail"),
                  ("messagingengine.com", "Fastmail"), ("mimecast", "Mimecast"), ("pphosted.com", "Proofpoint"),
                  ("secureserver.net", "GoDaddy"), ("awsapps.com", "Amazon WorkMail"), ("yandex", "Yandex"),
                  ("titan.email", "Titan"), ("icloud.com", "iCloud Mail"))
SPF_SERVICES = (("_spf.google.com", "Google Workspace"), ("protection.outlook.com", "Microsoft 365"),
                ("zoho", "Zoho"), ("sendgrid.net", "SendGrid"), ("mailgun.org", "Mailgun"), ("amazonses.com", "Amazon SES"),
                ("mcsv.net", "Mailchimp"), ("mandrillapp.com", "Mailchimp Transactional"), ("salesforce.com", "Salesforce"),
                ("hubspotemail.net", "HubSpot"), ("zendesk.com", "Zendesk"), ("freshdesk.com", "Freshdesk"),
                ("mktomail.com", "Marketo"), ("mtasv.net", "Postmark"), ("intercom", "Intercom"), ("sparkpostmail", "SparkPost"))
TXT_SERVICES = (("google-site-verification", "Google"), ("ms=", "Microsoft 365"), ("atlassian-domain-verification", "Atlassian"),
                ("docusign", "DocuSign"), ("stripe-verification", "Stripe"), ("facebook-domain-verification", "Meta"),
                ("apple-domain-verification", "Apple"), ("openai-domain-verification", "OpenAI"), ("zoom_verify", "Zoom"),
                ("miro-verification", "Miro"), ("adobe-idp-site-verification", "Adobe"), ("hubspot", "HubSpot"),
                ("notion", "Notion"), ("slack", "Slack"), ("figma", "Figma"), ("canva", "Canva"))


def _labels(table, text: str) -> list[str]:
    low = text.lower()
    return list(dict.fromkeys(label for key, label in table if key in low))


def dns_profile(domain: str, resolve=None) -> dict:
    """Which mail and SaaS services the domain's DNS names. Best-effort: {} when DNS can't be read."""
    if resolve is None:
        import dns.resolver

        def resolve(name, rtype):
            try:
                return [r.to_text() for r in dns.resolver.resolve(name, rtype, lifetime=6.0)]
            except Exception:
                return []
    mx = " ".join(resolve(domain, "MX"))
    txt = [t.strip('"').replace('" "', "") for t in resolve(domain, "TXT")]
    spf = next((t for t in txt if t.lower().startswith("v=spf1")), "")
    dmarc_txt = next((t.strip('"') for t in resolve(f"_dmarc.{domain}", "TXT") if "v=dmarc1" in t.lower()), "")
    policy = re.search(r"\bp=(\w+)", dmarc_txt, re.I)
    out = {"mail_provider": next(iter(_labels(MAIL_PROVIDERS, mx)), "other" if mx else ""),
           "spf_services": _labels(SPF_SERVICES, spf),
           "dmarc": policy.group(1).lower() if policy else ("none" if dmarc_txt else ""),
           "verified_services": _labels(TXT_SERVICES, " ".join(t for t in txt if not t.lower().startswith("v=spf1")))}
    return {k: v for k, v in out.items() if v}


# ── Domain age (RDAP) ───────────────────────────────────────
IANA_RDAP_DNS = "https://data.iana.org/rdap/dns.json"
_SECOND_LEVEL = {"co", "com", "net", "org", "ac", "gov", "edu", "ltd", "plc", "gen", "firm", "ind"}


def registrable_domain(host: str) -> str:
    """about.gitlab.com → gitlab.com; shop.acme.co.in → acme.co.in (a short list, not the full public suffix list)."""
    parts = (host or "").lower().strip(".").split(".")
    keep = 3 if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL else 2
    return ".".join(parts[-keep:])


class DomainAge:
    """Registration date from the registry's RDAP server (bootstrap file read once). Unknown TLDs → {}."""

    def __init__(self):
        self._servers: dict[str, str] | None = None
        self._lock = threading.Lock()

    def _server(self, client, tld: str) -> str | None:
        with self._lock:
            if self._servers is None:
                data = client.get_json(IANA_RDAP_DNS) or {}
                self._servers = {t.lower(): urls[0] for tlds, urls in
                                 (s for s in data.get("services") or [] if isinstance(s, list) and len(s) == 2)
                                 for t in tlds if urls}
            return self._servers.get(tld)

    def lookup(self, client, domain: str) -> dict:
        dom = registrable_domain(domain)
        base = self._server(client, dom.rsplit(".", 1)[-1])
        if not base:
            return {}
        data = client.get_json(base.rstrip("/") + f"/domain/{dom}", headers={"Accept": "application/rdap+json"}) or {}
        when = next((e.get("eventDate") for e in data.get("events") or []
                     if isinstance(e, dict) and e.get("eventAction") == "registration"), None) if isinstance(data, dict) else None
        try:
            registered = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
        except ValueError:
            return {}
        if registered.tzinfo is None:
            registered = registered.replace(tzinfo=UTC)
        years = (datetime.now(UTC) - registered).days / 365.25
        return {"registered": registered.date().isoformat(), "age_years": round(years, 1)}


# ── Tranco rank (local file) ────────────────────────────────
TRANCO_URL = "https://tranco-list.eu/top-1m.csv.zip"
TRANCO_MAX_AGE = 24 * 3600
TRANCO_MAX_BYTES = 40_000_000


def tranco_file() -> str:
    from engine.core.paths import data_path
    return data_path("cache", "tranco_top-1m.csv.zip")


def refresh_tranco(path: str, download=None) -> bool:
    """Download the list if the local copy is missing or older than a day. True when a usable file exists."""
    fresh = os.path.isfile(path) and time.time() - os.path.getmtime(path) < TRANCO_MAX_AGE
    if fresh:
        return True
    if download is None:
        import requests

        def download(url):
            with requests.get(url, timeout=60, stream=True, headers={"User-Agent": "job-applier-company-intel/1.0"}) as r:
                if r.status_code != 200:
                    return None
                body = r.raw.read(TRANCO_MAX_BYTES + 1, decode_content=True)
                return body if len(body) <= TRANCO_MAX_BYTES else None
    try:
        body = download(TRANCO_URL)
    except Exception:
        body = None
    if body and zipfile.is_zipfile(io.BytesIO(body)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, path)
        return True
    return os.path.isfile(path)            # keep using yesterday's list if today's download failed


def tranco_ranks(path: str, domains: set[str]) -> dict[str, int]:
    """Ranks of just these domains (one pass over the list; nothing else is kept in memory)."""
    wanted = {registrable_domain(d) for d in domains if d}
    found: dict[str, int] = {}
    if not wanted or not os.path.isfile(path):
        return found
    with zipfile.ZipFile(path) as z:
        name = next((n for n in z.namelist() if n.endswith(".csv")), None)
        if not name:
            return found
        with z.open(name) as f:
            for raw in io.TextIOWrapper(f, encoding="utf-8", errors="replace"):
                rank, _, dom = raw.strip().partition(",")
                if dom in wanted:
                    found[dom] = int(rank)
                    if len(found) == len(wanted):
                        break
    return {d: found[registrable_domain(d)] for d in domains if registrable_domain(d) in found}


# ── All per-company signals ─────────────────────────────────
FUNDING = FundingNews()
AGES = DomainAge()


def collect(client, profile: dict, cfg, funding: FundingNews | None = None, ages: DomainAge | None = None,
            dns_resolve=None) -> dict:
    """The enabled signals for one researched company (each failure is recorded, never fatal)."""
    domain, name = profile.get("domain") or "", profile.get("name")
    out: dict = {}
    steps = (
        ("dns", "USE_DNS_PROFILE", True, lambda: dns_profile(domain, dns_resolve)),
        ("domain_age", "USE_RDAP", True, lambda: (ages or AGES).lookup(client, domain)),
        ("funding_news", "USE_FUNDING_FEEDS", True, lambda: (funding or FUNDING).for_company(client, name, domain)),
        ("news", "USE_NEWS", False, lambda: gdelt_news(client, name)),
    )
    for key, switch, _default, run in steps:
        # the real config always sets every switch (defaults in config.py); an object without them runs nothing
        if not getattr(cfg, switch, False) or not domain:
            continue
        try:
            value = run()
        except Exception as err:
            profile.setdefault("errors", []).append(f"{key}: {err}")
            continue
        if value:
            out[key] = value
    return out
