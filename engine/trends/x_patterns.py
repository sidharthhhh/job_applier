"""
engine/trends/x_patterns.py
X Trends: what goes viral on X and what people engage with most. Plain rules, no AI: every number is explainable.

Posts come from X's Top search (the most popular posts first) for topic groups (AI, dev tools, DevOps & cloud,
startups & funding, launches, science & research, tech news & economy, connections & community) and your own
keywords. Each post keeps its public numbers: replies, reposts, likes, quotes, bookmarks, views, and its author's
followers.

  engagement   likes + reposts + replies + quotes + bookmarks
  lift         a group's median engagement ÷ the median of all posts (2.0× = twice the typical post)
  viral        the top 10% of posts by engagement
  what kind    the share of engagement that is reposts (people pass it on), bookmarks (they save it to come back
               to), replies (it starts a conversation) or likes (quiet approval), against all posts

Patterns are measured three ways: by kind of post (AI products, discoveries, tutorials, opinions, connection posts…),
by format (threads, video, images, links, questions, lists, long posts) and by term (skills, tags, names).
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from engine.trends import analyse

# Topic groups searched on X's Top tab: name → (label, query). Kept broad: Top ranks by popularity itself.
X_TOPICS: dict[str, tuple[str, str]] = {
    "ai": ("AI & LLMs", '(AI OR LLM OR "AI agents" OR OpenAI OR Anthropic OR Claude OR Gemini OR GPT)'),
    "dev": ("Programming & dev tools",
            '(programming OR developer OR "open source" OR github OR rust OR python OR typescript OR javascript)'),
    "devops": ("DevOps & cloud",
               '(devops OR kubernetes OR "cloud native" OR AWS OR terraform OR SRE OR "platform engineering")'),
    "startups": ("Startups & funding",
                 '(startup OR "seed round" OR "series a" OR "raised" OR "y combinator" OR founders OR VC)'),
    "launches": ("Product launches",
                 '("just launched" OR "we launched" OR "launching today" OR introducing OR "now available" OR '
                 '"product hunt")'),
    "science": ("Science & research",
                '(research OR "new paper" OR arxiv OR breakthrough OR scientists OR discovery OR physics OR biology)'),
    "news": ("Tech news & economy",
             '("tech news" OR layoffs OR economy OR IPO OR tariffs OR "interest rates" OR "stock market")'),
    "connect": ("Connections & community",
                '("building in public" OR "let\'s connect" OR "tech twitter" OR networking OR "who is building" OR '
                '"looking for a cofounder")'),
}

# Kinds of post on top of Tech Trends' categories (an item can have several)
_X_KINDS = {
    "tutorial": r"\b(?:how to|here'?s how|guide|tips?|step[- ]by[- ]step|tutorial|cheat ?sheet|resources|"
                r"learn(?:ing)?|roadmap|explained|lessons?)\b",
    "opinion": r"\b(?:unpopular opinion|hot take|controversial|overrated|underrated|imo|imho|i think|i believe|"
               r"rant|nobody talks about|stop (?:using|doing))\b",
    "connection": r"\b(?:let'?s connect|connect with|follow (?:me|for)|networking|community|building in public|"
                  r"who(?:'s| is) building|reply with|drop your|introduce yourself|looking for (?:a )?co-?founder|"
                  r"tech twitter|dm me|share your)\b",
    "career": r"\b(?:hiring|job|jobs|interview(?:s|ing)?|resume|salary|career|promotion|laid off|layoffs?|"
              r"internship|offer letter)\b",
    "news": r"\b(?:breaking|just announced|announces?|announced|according to|reports?|reportedly|confirmed|"
            r"officially)\b",
    "humor": r"(?:\b(?:lol|lmao|meme|joke)\b|😂|🤣|💀)",
}
_X_KIND_RE = {k: re.compile(v, re.IGNORECASE) for k, v in _X_KINDS.items()}
KINDS = analyse.CATEGORIES + tuple(_X_KINDS)
KIND_LABELS = {**analyse.CATEGORY_LABELS, "skills": "Skills & tools", "tutorial": "Tutorials & tips",
               "opinion": "Opinions & hot takes", "connection": "Connection & community posts",
               "career": "Careers & jobs", "news": "Breaking news", "humor": "Humor & memes", "other": "Everything else"}

FORMATS = ("thread", "video", "image", "link", "question", "list", "long", "short", "quote", "text_only")
FORMAT_LABELS = {"thread": "Threads", "video": "Video", "image": "Images", "link": "Posts with a link",
                 "question": "Questions", "list": "Lists", "long": "Long posts (over 280 characters)",
                 "short": "Short posts (under 100 characters)", "quote": "Quote posts", "text_only": "Plain text"}
_THREAD = re.compile(r"🧵|\bthread\b|(?:^|\s)1/\d*\b|\(1/\d+\)|^\s*1[.)]\s", re.IGNORECASE | re.MULTILINE)
_LIST_LINE = re.compile(r"^\s*(?:\d{1,2}[.)]|[-•▪→✅✔️❌🔹🔸👉]|[\U0001F300-\U0001FAFF])\s*\S", re.MULTILINE)

MIN_GROUP = 3                     # a group with fewer posts is not compared (too few to say anything)
SMALL_ACCOUNT = 5000              # followers: "a small account" for "the topic carried it"
METRIC_KEYS = ("likes", "reposts", "replies", "quotes", "bookmarks", "views")


# ── One post ────────────────────────────────────────────────────
def engagement(metrics: dict | None) -> int:
    m = metrics or {}
    return sum(int(m.get(k) or 0) for k in ("likes", "reposts", "replies", "quotes", "bookmarks"))


def _when(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        d = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def formats_of(text: str, media: list[str] | None, links: list | None, is_quote: bool = False) -> list[str]:
    text = text or ""
    media = [m.lower() for m in media or []]
    out = []
    if _THREAD.search(text):
        out.append("thread")
    if any(m in ("video", "animated_gif") for m in media):
        out.append("video")
    if "photo" in media or (media and not any(m in ("video", "animated_gif") for m in media)):
        out.append("image")
    if links:
        out.append("link")
    first = text.strip().splitlines()[0] if text.strip() else ""
    if text.rstrip().endswith("?") or first.endswith("?"):
        out.append("question")
    if len(_LIST_LINE.findall(text)) >= 3:
        out.append("list")
    if len(text) > 280:
        out.append("long")
    elif len(text) < 100:
        out.append("short")
    if is_quote:
        out.append("quote")
    if not (set(out) & {"video", "image", "link", "quote"}):
        out.append("text_only")
    return out


def x_item(post: dict, topic: str, label: str, query: str) -> dict | None:
    """A post from X's Top search as a Tech Trends item (source "x"), with its numbers and formats in extra."""
    when = _when(post.get("created_at"))
    pid = str(post.get("post_id") or "")
    if not pid or when is None:
        return None
    text = (post.get("text") or "").strip()
    metrics = {k: int((post.get("metrics") or {}).get(k) or 0) for k in METRIC_KEYS}
    author = post.get("author") or {}
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    title = first if len(first) <= 200 else first[:197] + "…"
    links = [lk.get("url") for lk in post.get("links") or [] if lk.get("url")]
    return {
        "key": f"x:{pid}", "source": "x", "kind": "post", "title": title or f"@{author.get('handle', '')}",
        "url": post.get("post_url") or "", "text": text[:2000], "score": engagement(metrics),
        "comments": metrics["replies"], "created_at": when,
        "tags": list(post.get("hashtags") or []),
        "extra": {"topic": topic, "topic_label": label, "query": query, "metrics": metrics,
                  "handle": author.get("handle", ""), "followers": int(author.get("followers") or 0),
                  "verified": bool(author.get("verified")), "media": list(post.get("media") or []),
                  "links": links[:5], "lang": post.get("lang") or "",
                  "formats": formats_of(text, post.get("media"), links, bool(post.get("is_quote"))),
                  "read_at": datetime.now(UTC)},
    }


def kinds_of(item: dict) -> list[str]:
    text = f"{item.get('title', '')} {item.get('text', '')}"
    kinds = list(item.get("categories") or analyse.categories_of(item))
    kinds += [k for k, rx in _X_KIND_RE.items() if rx.search(text)]
    return [k for k in KINDS if k in kinds] or ["other"]


def terms_of(item: dict) -> set[str]:
    return ({analyse.canon(s) for s in analyse.skills_of(item)} | set(analyse.tags_of(item))
            | {analyse.canon(n) for n in analyse.names_of(item)})


# ── Groups ──────────────────────────────────────────────────────
def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def _mix(posts: list[dict]) -> dict[str, float]:
    """The share of engagement that is reposts, bookmarks, replies, quotes and likes."""
    total = sum(p["eng"] for p in posts) or 1
    return {k: sum(p["m"][k] for p in posts) / total for k in ("reposts", "bookmarks", "replies", "quotes", "likes")}


def _group(posts: list[dict], base: float, base_mix: dict[str, float], viral: set[str]) -> dict:
    mix = _mix(posts)
    rates = [p["rate"] for p in posts if p["rate"] is not None]
    return {
        "posts": len(posts), "median": round(_median([p["eng"] for p in posts]), 1),
        "lift": round(_median([p["eng"] for p in posts]) / base, 2) if base else 0.0,
        "rate": round(_median(rates) * 100, 2) if rates else None,          # % of views that engaged
        "viral": sum(1 for p in posts if p["key"] in viral),
        "mix": {k: round(v, 3) for k, v in mix.items()},
        "vs_mix": {k: round(mix[k] / base_mix[k], 2) if base_mix.get(k) else 0.0 for k in mix},
        "best": [p["key"] for p in sorted(posts, key=lambda p: -p["eng"])[:3]],
    }


def analyse_x(items: list[dict], now: datetime | None = None, days: int = 14, top_terms: int = 25) -> dict:
    """The patterns in X posts (Tech Trends items with source "x") of the last `days` days."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    posts = []
    for it in items:
        when = _when(it.get("created_at"))
        if it.get("source") != "x" or when is None or when < since:
            continue
        ex = it.get("extra") or {}
        m = {k: int((ex.get("metrics") or {}).get(k) or 0) for k in METRIC_KEYS}
        eng = engagement(m)
        it["categories"] = analyse.categories_of(it)
        posts.append({"key": it["key"], "item": it, "m": m, "eng": eng,
                      "rate": eng / m["views"] if m["views"] >= 100 else None,
                      "followers": int(ex.get("followers") or 0), "kinds": kinds_of(it),
                      "formats": list(ex.get("formats") or []), "topic": ex.get("topic_label") or ex.get("topic") or "",
                      "terms": terms_of(it), "tags": [analyse.canon(t) for t in it.get("tags") or []]})
    if not posts:
        return {"posts": 0, "days": days}

    engs = sorted(p["eng"] for p in posts)
    base = _median(engs) or 1.0
    cut = engs[max(0, int(len(engs) * 0.9) - 1)] if len(engs) >= 10 else engs[-1]
    viral = {p["key"] for p in posts if p["eng"] >= cut and p["eng"] > 0}
    base_mix = _mix(posts)
    rates = [p["rate"] for p in posts if p["rate"] is not None]

    def grouped(keys_of) -> dict[str, dict]:
        buckets: dict[str, list[dict]] = defaultdict(list)
        for p in posts:
            for k in keys_of(p):
                buckets[k].append(p)
        out = {k: _group(v, base, base_mix, viral) for k, v in buckets.items() if len(v) >= MIN_GROUP}
        return dict(sorted(out.items(), key=lambda kv: (-kv[1]["lift"], -kv[1]["posts"])))

    kinds = grouped(lambda p: p["kinds"])
    formats = grouped(lambda p: p["formats"])
    topics = grouped(lambda p: [p["topic"]] if p["topic"] else [])
    terms = grouped(lambda p: p["terms"])
    hashtags = grouped(lambda p: [t for t in p["tags"] if t not in analyse.GENERIC_TAGS])

    # Rising terms on X alone (mentions in the last 7 days against the 7 before), from Tech Trends' ranking
    ranked = analyse.build_trends([p["item"] for p in posts], now=now, days=days)
    momentum = {t["key"]: t["momentum"] for t in ranked}
    for k, g in terms.items():
        g["momentum"] = momentum.get(k, "steady")
    terms = dict(list(terms.items())[:top_terms * 2])

    small = [p for p in posts if p["key"] in viral and 0 < p["followers"] < SMALL_ACCOUNT]
    by_key = {p["key"]: p for p in posts}
    top_posts = [_post_row(p) for p in sorted(posts, key=lambda p: -p["eng"])[:15]]
    result = {
        "posts": len(posts), "days": days, "median": round(base, 1),
        "rate": round(_median(rates) * 100, 2) if rates else None, "viral_cut": cut, "viral": len(viral),
        "mix": {k: round(v, 3) for k, v in base_mix.items()},
        "kinds": kinds, "formats": formats, "topics": topics, "terms": terms, "hashtags": hashtags,
        "top_posts": top_posts, "small_viral": [_post_row(p) for p in sorted(small, key=lambda p: -p["eng"])[:10]],
        "small_viral_kinds": _count_kinds(small), "small_viral_count": len(small),
        "rising": [t["term"] for t in ranked if t["momentum"] in ("new", "rising") and t["mentions"] >= 2][:12],
        "examples": {k: [_post_row(by_key[x]) for x in g["best"]] for k, g in kinds.items()},
    }
    result["insights"] = insights(result)
    return result


def _count_kinds(posts: list[dict]) -> dict[str, int]:
    c: dict[str, int] = defaultdict(int)
    for p in posts:
        for k in p["kinds"]:
            c[k] += 1
    return dict(sorted(c.items(), key=lambda kv: -kv[1]))


def _post_row(p: dict) -> dict:
    it = p["item"]
    return {"title": it.get("title", ""), "url": it.get("url", ""), "handle": (it.get("extra") or {}).get("handle", ""),
            "followers": p["followers"], "engagement": p["eng"], **p["m"], "kinds": p["kinds"],
            "formats": p["formats"], "topic": p["topic"],
            "date": it["created_at"].date().isoformat() if isinstance(it.get("created_at"), datetime) else ""}


# ── Findings in words ───────────────────────────────────────────
_WHY = {"reposts": "people pass it on (reposts)", "bookmarks": "people save it to come back to (bookmarks)",
        "replies": "it starts conversations (replies)", "quotes": "people quote it with their own take"}


def insights(r: dict, min_posts: int = 5) -> list[str]:
    """Plain sentences: what gets the most engagement and what kind of engagement it gets."""
    out: list[str] = []
    kinds = {k: g for k, g in r["kinds"].items() if g["posts"] >= min_posts and k != "other"}
    formats = {k: g for k, g in r["formats"].items() if g["posts"] >= min_posts}
    if kinds:
        best = list(kinds.items())[:3]
        out.append("Most engaging kinds of post: " + "; ".join(
            f"{KIND_LABELS.get(k, k)} {g['lift']:g}× the typical post ({g['posts']} posts)" for k, g in best) + ".")
        worst_k, worst = list(kinds.items())[-1]
        if len(kinds) > 3 and worst["lift"] < 1:
            out.append(f"Least engaging: {KIND_LABELS.get(worst_k, worst_k)} ({worst['lift']:g}×).")
        for metric, why in _WHY.items():
            k, g = max(kinds.items(), key=lambda kv: kv[1]["vs_mix"].get(metric, 0))
            if g["vs_mix"].get(metric, 0) >= 1.3:
                out.append(f"{KIND_LABELS.get(k, k)}: {why} {g['vs_mix'][metric]:g}× more than average.")
    if formats:
        best = list(formats.items())[:3]
        out.append("Formats that travel furthest: " + "; ".join(
            f"{FORMAT_LABELS.get(k, k)} {g['lift']:g}×" for k, g in best) + ".")
        low = [f"{FORMAT_LABELS.get(k, k)} {g['lift']:g}×" for k, g in formats.items() if g["lift"] < 0.8]
        if low:
            out.append("Formats that do worse than typical: " + "; ".join(low[-3:]) + ".")
    topics = {k: g for k, g in r["topics"].items() if g["posts"] >= min_posts}
    if len(topics) >= 2:
        ranked = list(topics.items())
        (tk, tg), (lk, lg) = ranked[0], ranked[-1]
        out.append(f"Of the topics searched, {tk} gets the most engagement ({tg['lift']:g}×) and {lk} the least "
                   f"({lg['lift']:g}×).")
    terms = [(k, g) for k, g in r["terms"].items() if g["posts"] >= 3 and g["lift"] >= 1.5][:6]
    if terms:
        out.append("Posts about these go furthest: " + ", ".join(f"{k} ({g['lift']:g}×)" for k, g in terms) + ".")
    if r.get("rising"):
        out.append("Rising on X this week: " + ", ".join(r["rising"][:8]) + ".")
    if r.get("small_viral"):
        n, total = r.get("small_viral_count", len(r["small_viral"])), r["viral"]
        kinds_txt = ", ".join(KIND_LABELS.get(k, k) for k in list(r["small_viral_kinds"])[:3])
        out.append(f"{n} of the {total} most engaging posts came from accounts under {SMALL_ACCOUNT:,} followers: "
                   f"the topic carried them, not the audience" + (f" (mostly {kinds_txt})." if kinds_txt else "."))
    return out
