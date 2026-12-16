"""
engine/trends/sources.py
Public, keyless sources of what tech people talk about. Each reader returns items in one shape:

  {key, source, kind, title, url, text, score, comments, created_at (datetime, UTC), tags [..], extra {..}}

  hn        Hacker News via its Algolia search API: top stories, Show HN and Launch HN of the window
  github    GitHub search API: repositories created in the window, most starred first (topics = skills)
  devto     dev.to API: top articles of the window (tags = skills)
  lobsters  Lobsters: the hottest stories (tags)
  news      RSS / Atom feeds (startups, funding, AI products, discoveries, economy), robots.txt-checked

A source that fails is logged and skipped: the others still count.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from engine.core.log import get_logger
from engine.research.signals import parse_feed

log = get_logger(__name__)
TAG = "[Tech Trends]"

HN_SEARCH = "https://hn.algolia.com/api/v1/search"
GITHUB_SEARCH = "https://api.github.com/search/repositories"
DEVTO_ARTICLES = "https://dev.to/api/articles"
LOBSTERS_HOTTEST = "https://lobste.rs/hottest.json"


def _when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC)
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _item(source: str, kind: str, key: str, title: str, url: str, created: Any, score: float = 0, comments: int = 0,
          tags: list[str] | None = None, text: str = "", **extra) -> dict | None:
    when = _when(created)
    title = " ".join((title or "").split())
    if not title or when is None:
        return None
    return {"key": f"{source}:{key}", "source": source, "kind": kind, "title": title[:300], "url": (url or "")[:500],
            "text": " ".join((text or "").split())[:600], "score": float(score or 0), "comments": int(comments or 0),
            "created_at": when, "tags": [str(t).strip().lower() for t in tags or [] if str(t).strip()][:12],
            "extra": {k: v for k, v in extra.items() if v not in (None, "", [], {})}}


# ── Hacker News (Algolia) ───────────────────────────────────────
def hacker_news(client, days: int, min_points: int = 100, pages: int = 3) -> list[dict]:
    """Top stories of the window (points ≥ min_points), plus Show HN / Launch HN with a lower bar."""
    since = int((datetime.now(UTC) - timedelta(days=days)).timestamp())
    asks = [({"tags": "story", "numericFilters": f"created_at_i>{since},points>{min_points}"}, pages),
            ({"tags": "show_hn", "numericFilters": f"created_at_i>{since},points>{max(10, min_points // 4)}"}, 1),
            ({"query": "Launch HN", "tags": "story", "restrictSearchableAttributes": "title",
              "numericFilters": f"created_at_i>{since},points>10"}, 1)]
    out: dict[str, dict] = {}
    for params, n in asks:
        for page in range(n):
            data = client.get_json(HN_SEARCH, params={**params, "hitsPerPage": 100, "page": page}) or {}
            hits = data.get("hits") or []
            for h in hits:
                title = h.get("title") or ""
                kind = "launch" if title.lower().startswith(("show hn", "launch hn")) else "story"
                it = _item("hn", kind, str(h.get("objectID")), title,
                           h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                           h.get("created_at_i"), h.get("points") or 0, h.get("num_comments") or 0,
                           discussion=f"https://news.ycombinator.com/item?id={h.get('objectID')}")
                if it:
                    out[it["key"]] = it
            if len(hits) < 100:
                break
    return list(out.values())


# ── GitHub ──────────────────────────────────────────────────────
def github_new_repos(client, days: int, per_page: int = 50, token: str = "") -> list[dict]:
    """Repositories created in the window, most starred first (no key: 10 searches a minute is plenty)."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    day = (datetime.now(UTC) - timedelta(days=days)).date().isoformat()
    data = client.get_json(GITHUB_SEARCH, params={"q": f"created:>{day}", "sort": "stars", "order": "desc",
                                                  "per_page": per_page},
                           headers=headers) or {}
    out = []
    for r in data.get("items") or []:
        owner = r.get("owner") or {}
        it = _item("github", "repo", str(r.get("id")), f"{r.get('full_name')}: {r.get('description') or ''}".strip(": "),
                   r.get("html_url") or "", r.get("created_at"), r.get("stargazers_count") or 0,
                   r.get("open_issues_count") or 0, r.get("topics") or [], r.get("description") or "",
                   repo=r.get("full_name"), owner=owner.get("login"), owner_type=owner.get("type"),
                   homepage=r.get("homepage"), language=r.get("language"))
        if it:
            out.append(it)
    return out


# ── dev.to ──────────────────────────────────────────────────────
def devto_top(client, days: int, per_page: int = 100) -> list[dict]:
    data = client.get_json(DEVTO_ARTICLES, params={"top": days, "per_page": per_page}) or []
    out = []
    for a in data if isinstance(data, list) else []:
        it = _item("devto", "article", str(a.get("id")), a.get("title") or "", a.get("url") or "",
                   a.get("published_at") or a.get("published_timestamp"), a.get("positive_reactions_count") or 0,
                   a.get("comments_count") or 0, a.get("tag_list") or [], a.get("description") or "")
        if it:
            out.append(it)
    return out


# ── Lobsters ────────────────────────────────────────────────────
def lobsters_hottest(client) -> list[dict]:
    data = client.get_json(LOBSTERS_HOTTEST) or []
    out = []
    for s in data if isinstance(data, list) else []:
        it = _item("lobsters", "story", str(s.get("short_id")), s.get("title") or "",
                   s.get("url") or s.get("short_id_url") or "", s.get("created_at"), s.get("score") or 0,
                   s.get("comment_count") or 0, s.get("tags") or [], s.get("description_plain") or "",
                   discussion=s.get("short_id_url"))
        if it:
            out.append(it)
    return out


# ── News feeds (RSS / Atom) ─────────────────────────────────────
def news_feeds(client, feeds: list[tuple[str, str, str]], days: int) -> tuple[list[dict], dict[str, str]]:
    """Items of the window from each feed, and a note per feed that gave nothing (blocked / robots / empty)."""
    since = datetime.now(UTC) - timedelta(days=days)
    out, notes = [], {}
    for name, url, hint in feeds:
        try:
            xml = client.get_feed(url)
        except Exception as e:                       # never a reason to stop the run
            xml, notes[name] = None, f"error: {type(e).__name__}"
        if not xml:
            notes.setdefault(name, "no feed (robots.txt, blocked or not a feed)")
            continue
        got = 0
        for p in parse_feed(xml):
            when = p.get("_when")
            if when is None or when < since:
                continue
            it = _item("news", "news", p.get("url") or f"{name}:{p.get('title')}", p.get("title") or "",
                       p.get("url") or "", when, 0, 0, [], "", feed=name, hint=hint)
            if it:
                out.append(it)
                got += 1
        if not got:
            notes[name] = "no item in the window"
    return out, notes


def collect(client, cfg) -> tuple[list[dict], dict[str, str]]:
    """Every chosen source, each on its own (one failing never stops the others). (items, note per source)."""
    readers: dict[str, Callable[[], list[dict]]] = {
        "hn": lambda: hacker_news(client, cfg.DAYS, cfg.HN_MIN_POINTS),
        "github": lambda: github_new_repos(client, cfg.DAYS, token=cfg.GITHUB_TOKEN),
        "devto": lambda: devto_top(client, cfg.DAYS),
        "lobsters": lambda: lobsters_hottest(client),
    }
    items: list[dict] = []
    notes: dict[str, str] = {}
    for name in cfg.SOURCES:
        if name == "news":
            got, feed_notes = news_feeds(client, cfg.FEEDS, cfg.DAYS)
            notes.update({f"news:{k}": v for k, v in feed_notes.items()})
            log.info(f"{TAG}   📰 news feeds: {len(got)} items from {len(cfg.FEEDS) - len(feed_notes)} of "
                     f"{len(cfg.FEEDS)} feeds")
        else:
            try:
                got = readers[name]()
            except Exception as e:
                got, notes[name] = [], f"error: {type(e).__name__}: {str(e)[:80]}"
            log.info(f"{TAG}   {name}: {len(got)} items" + (f" ({notes[name]})" if name in notes else ""))
        items.extend(got)
    return items, notes
