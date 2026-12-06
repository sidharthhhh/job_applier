"""
engine/research/signals.py
What a company is doing NOW, and its founders in their own words — from public, polite sources:

  · the company's own blog / changelog feed (RSS or Atom), found the way browsers find it
    (<link rel="alternate" type="application/rss+xml">), robots.txt respected
  · Hacker News via its official public search API (hn.algolia.com): "Launch HN" / "Show HN" posts are usually
    written by the founders themselves ("Hi HN, we're Priya and Rahul, founders of …")

Everything here is untrusted third-party text: it is neutralised and fenced before any AI sees it.
Feeds are parsed with simple patterns (no XML parser → no XML entity attacks on untrusted input).
"""

from __future__ import annotations

import html as htmllib
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse

FEED_LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
COMMON_FEED_PATHS = ("/feed", "/rss.xml", "/blog/rss.xml", "/blog/feed", "/feed.xml", "/atom.xml",
                     "/blog/index.xml", "/changelog/rss.xml")
MAX_FEED_PROBES = 4
HN_SEARCH = "https://hn.algolia.com/api/v1/search"


# ── Company blog / changelog feed ───────────────────────────
def discover_feed_urls(base_url: str, home_html: str) -> list[str]:
    """Feeds the homepage itself advertises first, then a few common locations on the same site."""
    found = []
    for tag in FEED_LINK_RE.findall(home_html or ""):
        low = tag.lower()
        if "alternate" in low and ("rss+xml" in low or "atom+xml" in low):
            m = re.search(r'href\s*=\s*["\']([^"\']+)["\']', tag, re.I)
            if m:
                url = urljoin(base_url, htmllib.unescape(m.group(1)))
                if _same_site(url, base_url):
                    found.append(url)
    root = f"{urlparse(base_url).scheme}://{urlparse(base_url).netloc}"
    found += [root + path for path in COMMON_FEED_PATHS]
    return list(dict.fromkeys(found))


def _same_site(url: str, base: str) -> bool:
    a, b = urlparse(url).netloc.lower(), urlparse(base).netloc.lower()
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    return strip(a) == strip(b) or strip(a).endswith("." + strip(b)) or strip(b).endswith("." + strip(a))


def _text(raw: str) -> str:
    raw = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", raw or "", flags=re.S)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", htmllib.unescape(raw)).strip()


def _date(raw: str) -> datetime | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        d = parsedate_to_datetime(raw)                      # RSS: "Tue, 02 Dec 2026 10:00:00 GMT"
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(raw.replace("Z", "+00:00"))   # Atom: ISO 8601
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse_feed(xml_text: str) -> list[dict]:
    """RSS <item> or Atom <entry> → [{title, date, url}], newest first."""
    out = []
    for block in re.findall(r"<(?:item|entry)\b.*?</(?:item|entry)>", xml_text or "", re.S | re.I)[:50]:
        title = _text((re.search(r"<title\b[^>]*>(.*?)</title>", block, re.S | re.I) or [None, ""])[1])
        when = _date(_text((re.search(r"<(?:pubDate|published|updated|dc:date)\b[^>]*>(.*?)</(?:pubDate|published|updated|dc:date)>",
                                      block, re.S | re.I) or [None, ""])[1]))
        link = re.search(r"<link\b[^>]*href\s*=\s*[\"']([^\"']+)[\"']", block, re.I)  # Atom
        url = link.group(1) if link else _text((re.search(r"<link>(.*?)</link>", block, re.S | re.I) or [None, ""])[1])
        if title and when:
            out.append({"title": title[:160], "date": when.date().isoformat(), "url": url[:300], "_when": when})
    out.sort(key=lambda p: p["_when"], reverse=True)
    return out


def recent_posts(client, base_url: str, home_html: str, months: int = 12, limit: int = 5) -> tuple[list[dict], str | None]:
    """The company's newest blog/changelog posts from the last `months` months, and the feed URL used."""
    since = datetime.now(timezone.utc) - timedelta(days=30 * months)
    for url in discover_feed_urls(base_url, home_html)[:MAX_FEED_PROBES]:     # advertised feeds come first
        text = client.get_feed(url)
        if not text:
            continue
        posts = [p for p in parse_feed(text) if p["_when"] >= since]
        if posts:
            return [{k: v for k, v in p.items() if k != "_when"} for p in posts[:limit]], url
    return [], None


# ── Hacker News (official public API) ───────────────────────
def _host_matches(url: str, domain: str) -> bool:
    host = urlparse(url or "").netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return bool(host) and (host == domain or host.endswith("." + domain))


def hacker_news(client, domain: str, name: str | None, years: int = 4, limit: int = 3) -> list[dict]:
    """
    Stories ABOUT this company: links to its site, or Launch/Show HN posts that mention its domain.
    Launch/Show HN text is kept as `founder_text` (the founders introducing themselves and the product).
    """
    domain = domain.lower().removeprefix("www.")
    since = int((datetime.now(timezone.utc) - timedelta(days=365 * years)).timestamp())
    hits: dict[str, dict] = {}
    queries = [{"query": domain, "restrictSearchableAttributes": "url", "tags": "story",
                "numericFilters": f"created_at_i>{since}", "hitsPerPage": 20}]
    if name:
        # Launch HN posts are usually text posts with NO link (the site is inside the founders' text), so search
        # the dedicated launch_hn / show_hn tags by name and keep only posts that mention this company's domain
        queries.append({"query": name, "tags": "(launch_hn,show_hn)", "numericFilters": f"created_at_i>{since}",
                        "hitsPerPage": 20})
    for params in queries:
        data = client.get_json(HN_SEARCH, params=params) or {}
        for h in data.get("hits") or []:
            title, story = h.get("title") or "", _text(h.get("story_text") or "")
            launch = re.match(r"(launch|show) hn\b", title, re.I)
            # the domain as a whole host name: "acme.dev" must not match "notacme.dev" or "acme.dev.evil.io"
            mentions = re.search(r"(?<![a-z0-9.-])(?:www\.)?" + re.escape(domain) + r"(?![a-z0-9-]|\.[a-z])",
                                 story.lower())
            about_us = _host_matches(h.get("url"), domain) or (launch and mentions)
            if not about_us or not h.get("objectID"):
                continue
            hits[h["objectID"]] = {
                "title": title[:160],
                "points": int(h.get("points") or 0),
                "date": (h.get("created_at") or "")[:10],
                "hn_url": f"https://news.ycombinator.com/item?id={h['objectID']}",
                "kind": launch.group(1).lower() if launch else "story",
                "founder_text": story[:900] if launch else "",
            }
    ranked = sorted(hits.values(), key=lambda x: (x["kind"] == "story", -x["points"]))
    return ranked[:limit]
