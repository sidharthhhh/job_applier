"""
engine/research/open_signals.py
Is the company real, growing, in the news? Free, keyless signals (each one optional, CI_USE_* switches):

  · News: GDELT DOC 2.0 (free, commercial use with citation; rolling 3 months; ~20 s per query, so off by default)
  · Funding news: startup-funding RSS feeds, a weekly Indian roundup table and two news feeds filtered to funding
    headlines (newest year only), read once per run and matched to the company by name or domain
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
from datetime import UTC, datetime, timedelta

from engine.core.log import get_logger
from engine.research.signals import _date, _text, parse_feed

log = get_logger(__name__)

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
FUNDING_FEEDS = {       # feeds that carry only funding stories
    "TechCrunch": "https://techcrunch.com/category/venture/feed/",
    "YourStory": "https://yourstory.com/category/funding/feed",
    "Crunchbase News": "https://news.crunchbase.com/sections/venture/feed/",
}   # EU-Startups' feed sits behind a bot challenge, so it is left out rather than worked around
NEWS_FEEDS = {          # whole-site news feeds: only headlines that read like a funding story are kept
    "Inc42": "https://inc42.com/buzz/feed/",          # inc42.com/tag/funding/feed/ stopped updating in July 2023
    "Entrackr": "https://entrackr.com/rss",
}
ROUNDUP_FEEDS = {       # weekly tables of every round: one item per funded company
    "Inc42": "https://inc42.com/tag/funding-galore/feed/",
}
FUNDING_MAX_AGE_DAYS = 365      # older stories are history, not "recent funding"
STALE_FEED_DAYS = 120           # a feed whose newest item is older than this has probably moved

FUNDING_HEADLINE = re.compile(
    r"\b(?:rais(?:e|es|ed|ing)|secures?|secured|bags?|bagged|nets?|netted|closes?|closed|mops?\s+up|garners?|"
    r"snags?|lands?|receives?|gets?|announces?|invests?|invested)\b[^.]{0,60}?"
    r"(?:[$₹€£]|\brs\.?\s|\binr\b|\busd\b|\b(?:mn|million|bn|billion|cr|crore|lakh)\b|\bfunding\b|\bround\b|"
    r"\bseed\b|\bseries\b|\bcapital\b|\bfunds?\b)"
    r"|\b(?:pre-?seed|seed round|seed funding|series\s+[a-h]|pre-series|funding round|fundraise|bridge round|"
    r"invests?\s+in)\b",
    re.I)

_DASH = {"", "-", "–", "—", "na", "n/a", "undisclosed"}


def _cell(raw: str) -> str:
    return re.sub(r"\s+", " ", _text(raw)).strip()


def _row_date(raw: str) -> datetime | None:
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw.strip(), fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _column(header: list[str], *words: str) -> int | None:
    """The first column whose heading contains the first word, else the second, and so on (headings are lower-case)."""
    for word in words:
        at = next((i for i, h in enumerate(header) if word in h), None)
        if at is not None:
            return at
    return None


def parse_roundup(xml_text: str) -> list[dict]:
    """A weekly funding-roundup feed (Inc42 "Funding Galore") → one item per funded company in each post's table.

    The columns are found by their headings, so a reordered table still reads right. Investors are left out on
    purpose: that column names individual angels, and only the company matters here."""
    def tag(block: str, name: str) -> str:
        m = re.search(rf"<{name}>(.*?)</{name}>", block, re.S | re.I)
        return m.group(1) if m else ""

    out = []
    for block in re.findall(r"<item\b.*?</item>", xml_text or "", re.S | re.I)[:30]:
        link, posted = _text(tag(block, "link")), _date(_text(tag(block, "pubDate")))
        body = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", tag(block, "content:encoded"), flags=re.S)
        for table in re.findall(r"<table\b.*?</table>", body, re.S | re.I):
            rows = [[_cell(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
                    for tr in re.findall(r"<tr\b.*?</tr>", table, re.S | re.I)]
            if not rows:
                continue
            header = [h.lower() for h in rows[0]]
            name_at = _column(header, "name")
            if name_at is None:
                continue
            date_at, amount_at = _column(header, "date"), _column(header, "size", "amount")
            round_at, sector_at = _column(header, "type", "stage"), _column(header, "subsector", "sector")

            def get(row, at):
                value = row[at] if at is not None and at < len(row) else ""
                return "" if value.lower() in _DASH else value

            for row in rows[1:]:
                company = get(row, name_at)
                if not company or len(row) < len(header) - 2:     # footnote rows ("Source: …") are one wide cell
                    continue
                when = _row_date(get(row, date_at))
                if when is None or (posted and not posted - timedelta(days=60) <= when <= posted + timedelta(days=2)):
                    when = posted                           # a typo in the table ("2926") falls back to the post date
                if when is None:
                    continue
                amount, stage, sector = get(row, amount_at).rstrip("*").strip(), get(row, round_at), get(row, sector_at)
                title = f"{company} raised {amount or 'funding'}" + (f" ({stage})" if stage else "")
                title += (f" · {sector}" if sector else "") + " — weekly funding roundup"
                out.append({"title": title[:160], "date": when.date().isoformat(), "url": link[:300],
                            "company": company, "_when": when})
    out.sort(key=lambda p: p["_when"], reverse=True)
    return out


class FundingNews:
    """The funding feeds, read once (on first use) and shared by every company of the run.

    Three kinds: funding-only feeds (every item kept), whole-site news feeds (only funding headlines kept) and
    weekly roundup tables (one item per company). Items older than `max_age_days` are dropped."""

    def __init__(self, feeds: dict[str, str] | None = None, news: dict[str, str] | None = None,
                 roundups: dict[str, str] | None = None, max_age_days: int = FUNDING_MAX_AGE_DAYS):
        defaults = feeds is None and news is None and roundups is None
        self.feeds = FUNDING_FEEDS if defaults else (feeds or {})
        self.news = NEWS_FEEDS if defaults else (news or {})
        self.roundups = ROUNDUP_FEEDS if defaults else (roundups or {})
        self.max_age_days = max_age_days
        self.stale: list[str] = []          # feeds that answered but have published nothing for months
        self._items: list[dict] | None = None
        self._lock = threading.Lock()

    def _read(self, client, kind: str, url: str) -> list[dict]:
        try:
            text = client.get_feed(url) or ""
            return parse_roundup(text) if kind == "roundup" else parse_feed(text)
        except Exception:
            return []

    def _load(self, client) -> list[dict]:
        with self._lock:
            if self._items is None:
                now = datetime.now(UTC)
                since, stale = now - timedelta(days=self.max_age_days), now - timedelta(days=STALE_FEED_DAYS)
                items = []
                for kind, feeds in (("topic", self.feeds), ("news", self.news), ("roundup", self.roundups)):
                    for site, url in feeds.items():
                        posts = self._read(client, kind, url)
                        if posts and max(p["_when"] for p in posts) < stale:
                            self.stale.append(f"{site} ({url})")
                        for p in posts:
                            if p["_when"] < since or (kind == "news" and not FUNDING_HEADLINE.search(p["title"])):
                                continue
                            item = {"title": p["title"], "url": p["url"], "date": p["date"], "site": site}
                            if p.get("company"):
                                item["company"] = p["company"]
                            items.append(item)
                if self.stale:
                    log.warning("[Company Intel] Funding feeds with nothing new for %d+ days (the URL may have "
                                "moved): %s", STALE_FEED_DAYS, ", ".join(self.stale))
                items.sort(key=lambda i: i["date"], reverse=True)
                self._items = items
            return self._items

    def for_company(self, client, name: str | None, domain: str = "") -> list[dict]:
        """Up to five funding items about the company, newest first. A roundup row matches on its company name only."""
        pattern = _name_re(name or "")
        dom = (domain or "").lower()
        if pattern is None and not dom:
            return []
        out = []
        for i in self._load(client):
            if "company" in i:
                hit = bool(pattern and pattern.search(i["company"]))
            else:
                hit = bool((pattern and pattern.search(i["title"])) or (dom and dom in (i["title"] + " " + i["url"]).lower()))
            if hit:
                out.append({k: v for k, v in i.items() if k != "company"})
        return out[:5]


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
