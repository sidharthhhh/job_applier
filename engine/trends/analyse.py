"""
engine/trends/analyse.py
Items → categories, trend terms, ranked trends, companies and searches. Plain rules, no AI, every number explainable.

Categories (an item can have several): skills, ai_products, startups, funding, saas, discoveries, economy.

A trend is a term (a skill like "rust" or "mcp", a tag, or a name in the headlines like "DeepSeek-v4.1") with:
  score     the sum of its items' weights (Hacker News points, GitHub stars, dev.to reactions on a log scale; a news
            article counts 1.5), × 1.25 for every other source that mentions it too
  momentum  new / rising / steady / cooling: mentions in the last 7 days against the 7 before
  hashtag   for X and LinkedIn searches
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

CATEGORIES = ("skills", "ai_products", "startups", "funding", "saas", "discoveries", "economy")
CATEGORY_LABELS = {
    "skills": "Trending skills & tools", "ai_products": "AI products & models", "startups": "New startups & launches",
    "funding": "Funding", "saas": "SaaS", "discoveries": "Discoveries & research", "economy": "Economy & markets",
}

_RULES = {
    "funding": r"\b(?:raises?|raised|raising|secures?|secured|bags?|lands?|closes?|nabs?)\b[^.]{0,60}?"
               r"(?:[$₹€£]\s?\d|\b\d[\d.,]*\s?(?:million|billion|crore|mn|bn|m|b)\b|\bseries [a-f]\b|\bseed\b)"
               r"|\bseries [a-f]\b|\bpre-?seed\b|\bseed (?:round|funding)\b|\bvaluation\b|\bunicorns?\b"
               r"|\bfunding round\b|\bipo\b|\bventure (?:capital|fund)\b|\bvc fund\b",
    "ai_products": r"\b(?:gpt-?\d[\w.-]*|chatgpt|openai|anthropic|claude|gemini|llama\s?\d*|deepseek[\w.-]*|qwen\w*|"
                   r"mistral|grok|copilot|llms?|large language model|ai models?|open[- ]weights?|ai agents?|agentic|"
                   r"mcp|model context protocol|diffusion|text-to-\w+|voice ai|ai assistant|reasoning model)\b",
    "startups": r"\b(?:startups?|show hn|launch hn|\(yc [wsf]\d{2}\)|y combinator|stealth mode|"
                r"emerges? from stealth)\b",
    "saas": r"\b(?:saas|b2b|arr\b|annual recurring revenue|subscriptions?|crm|erp|self-?hosted|"
            r"open[- ]source alternative|pricing|per seat|churn)\b",
    "discoveries": r"\b(?:research(?:ers)?|paper|arxiv|breakthrough|discover(?:y|ies|ed|s)?|quantum|zero-?day|"
                   r"vulnerabilit(?:y|ies)|cve-\d+|study finds|scientists?|benchmark|exploit|reverse[- ]engineer\w*)\b",
    "economy": r"\b(?:econom(?:y|ic|ics|ist)|gdp|inflation|tariffs?|trade (?:deal|war|pact)|free trade|interest rates?|"
               r"rbi|federal reserve|recession|layoffs?|laid off|jobs report|unemployment|stock market|sensex|nifty|"
               r"nasdaq|dow jones|s&p 500|rupee|union budget|gst|income tax|ipo|central bank|bond yields?)\b",
}
_RULE_RE = {k: re.compile(v, re.IGNORECASE) for k, v in _RULES.items()}

# Skills, tools and tech words worth tracking (whole-word matches). Aliases map to one display form.
SKILLS = (
    "python", "go", "golang", "rust", "typescript", "javascript", "node.js", "nodejs", "deno", "bun", "java", "kotlin",
    "swift", "c++", "zig", "elixir", "ruby", "php", "scala", "webassembly", "wasm", "react", "next.js", "vue",
    "svelte", "htmx", "tailwind", "flutter", "react native", "django", "fastapi", "rails", "spring boot",
    "kubernetes", "k8s", "docker", "terraform", "opentofu", "ansible", "helm", "aws", "gcp", "azure", "serverless",
    "cloudflare", "vercel", "supabase", "linux", "ebpf", "nix", "devops", "sre", "platform engineering",
    "observability", "opentelemetry", "prometheus", "grafana", "ci/cd", "github actions", "gitops", "argo cd",
    "postgres", "postgresql", "mysql", "sqlite", "redis", "valkey", "kafka", "clickhouse", "duckdb", "mongodb",
    "elasticsearch", "graphql", "grpc", "microservices", "distributed systems", "system design", "data engineering",
    "spark", "airflow", "dbt", "snowflake", "databricks", "llm", "llms", "rag", "ai agents", "agents", "agentic",
    "mcp", "vector database", "embeddings", "fine-tuning", "inference", "gpu", "cuda", "pytorch", "jax",
    "transformers", "computer vision", "mlops", "langchain", "llamaindex", "prompt engineering", "evals",
    "cryptography", "post-quantum", "passkeys", "zero trust", "security", "privacy", "open source", "local-first",
    "edge computing", "robotics", "quantum computing", "blockchain", "machine learning", "generative ai",
)
ALIASES = {
    "nodejs": "node.js", "golang": "go", "llms": "llm", "k8s": "kubernetes", "postgresql": "postgres",
    "agents": "ai agents", "agentic": "ai agents", "ai-agents": "ai agents", "ai-agent": "ai agents",
    "agent": "ai agents", "aiagents": "ai agents", "machinelearning": "machine learning", "ml": "machine learning",
    "genai": "generative ai", "opensource": "open source", "open-source": "open source", "wasm": "webassembly",
    "js": "javascript", "ts": "typescript", "reactjs": "react", "nextjs": "next.js", "vuejs": "vue",
    "model-context-protocol": "mcp", "llm-agents": "ai agents", "large-language-models": "llm",
}
# Tags that say nothing about a topic
GENERIC_TAGS = {
    "discuss", "watercooler", "community", "beginners", "programming", "tutorial", "productivity", "learning",
    "showdev", "news", "help", "meta", "ask", "practices", "devchallenge", "challenge", "writing", "motivation",
    "career", "webdev", "ai", "tech", "technology", "software", "coding", "development", "web", "beginner",
    "opinion", "culture", "show", "release", "releases", "video", "pdf", "book", "books", "person", "historical",
    "interview", "hiring", "codenewbie", "todayilearned", "devjournal", "frontend", "backend", "testing",
}
# Words that start headlines but aren't names
_NOT_NAMES = {
    "the", "a", "an", "how", "why", "what", "when", "where", "who", "which", "i", "we", "you", "my", "your", "our",
    "this", "that", "these", "is", "are", "was", "in", "on", "for", "with", "to", "of", "and", "or", "but", "new",
    "show", "hn", "ask", "tell", "launch", "from", "after", "before", "about", "into", "over", "it", "its", "as",
    "at", "by", "be", "can", "will", "do", "does", "did", "not", "no", "yes", "all", "more", "most", "now", "just",
    "here", "there", "one", "two", "three", "first", "last", "best", "top", "big", "inside", "meet", "says", "said",
    "report", "reports", "update", "today", "week", "year", "years", "day", "days", "us", "uk", "eu", "ceo",
    "cto", "ai", "llm", "api", "app", "apps", "open", "source", "free", "online", "india", "indian", "china", "chinese",
    "american", "european", "global", "world", "people", "company", "companies", "startup", "startups", "funding",
    "series", "seed", "million", "billion", "crore", "inc", "ltd", "llc", "co", "corp", "via", "vs", "q1", "q2", "q3",
    "q4", "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday", "exclusive", "breaking", "watch", "video", "live",
    "trump", "biden", "government", "court", "police", "minister", "pm", "president", "state", "states",
    "introducing", "announcing", "launching", "unpopular", "opinion", "thread", "excited", "proud", "hot",
    "take", "daily", "reminder", "please", "thanks", "thank", "congrats", "happy", "rt", "lol", "imo", "if", "so",
}
_NAME_RE = re.compile(r"\b[A-Z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*(?:\s+[A-Z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*){0,2}\b")
_SKILL_RE = {s: re.compile(rf"(?<![\w.+#/-]){re.escape(s)}(?![\w+#/-])", re.IGNORECASE) for s in SKILLS}

# News sites, aggregators and code hosts: their links are about a company, never the company's own site
NOT_COMPANY_HOSTS = (
    "techcrunch.com", "crunchbase.com", "news.crunchbase.com", "theverge.com", "arstechnica.com", "inc42.com",
    "yourstory.com", "economictimes.indiatimes.com", "indiatimes.com", "news.ycombinator.com", "ycombinator.com",
    "github.com", "github.io", "gitlab.com", "dev.to", "lobste.rs", "medium.com", "substack.com", "youtube.com",
    "youtu.be", "x.com", "twitter.com", "linkedin.com", "reddit.com", "wikipedia.org", "bloomberg.com",
    "reuters.com", "nytimes.com", "wsj.com", "ft.com", "bbc.co.uk", "bbc.com", "cnbc.com", "forbes.com",
    "businessinsider.com", "wired.com", "venturebeat.com", "google.com", "apple.com", "arxiv.org", "archive.org",
    "huggingface.co", "npmjs.com", "pypi.org", "blogspot.com", "wordpress.com", "notion.site",
)
# Free app hosts: a Show HN there is a side project, not a company
HOBBY_HOSTS = (
    "workers.dev", "pages.dev", "vercel.app", "netlify.app", "fly.dev", "herokuapp.com", "onrender.com",
    "replit.app", "glitch.me", "surge.sh", "itch.io", "streamlit.app", "web.app", "firebaseapp.com",
    "railway.app", "deno.dev", "codeberg.page", "neocities.org", "sourceforge.net",
)


def canon(term: str) -> str:
    t = re.sub(r"\s+", " ", (term or "").strip().lower().replace("_", " "))
    return ALIASES.get(t, ALIASES.get(t.replace(" ", "-"), t))


def categories_of(item: dict) -> list[str]:
    text = f"{item.get('title', '')} {item.get('text', '')} {' '.join(item.get('tags') or [])}"
    cats = [c for c, rx in _RULE_RE.items() if rx.search(text)]
    hint = (item.get("extra") or {}).get("hint")
    if hint in CATEGORIES and hint not in cats and hint != "funding":      # a funding feed also carries other news
        cats.append(hint)
    if item.get("kind") == "launch" and "startups" not in cats:
        cats.append("startups")
    if skills_of(item):
        cats.append("skills")
    return [c for c in CATEGORIES if c in cats]


def skills_of(item: dict) -> list[str]:
    text = f"{item.get('title', '')} {item.get('text', '')}"
    found = {canon(s) for s, rx in _SKILL_RE.items() if rx.search(text)}
    found |= {canon(t) for t in item.get("tags") or [] if canon(t) in {canon(s) for s in SKILLS}}
    if "go" in found and not re.search(r"\bgo(?:lang)?\b(?! (?:to|back|ahead|away|for|on|out|up|down|through))",
                                        item.get("title", ""), re.I):
        found.discard("go")                                              # "go" the verb
    return sorted(found)


def names_of(item: dict) -> list[str]:
    """Names in a headline: 'DeepSeek-v4.1-Flash', 'GPT-6.3 Astra', 'Amazon Ergo' (not 'The', 'Show HN', …)."""
    title = re.sub(r"^(?:show|launch|ask|tell) hn:\s*", "", item.get("title", ""), flags=re.I)
    if item.get("source") == "github":
        title = title.split(":", 1)[-1]                                  # the description, not owner/repo
    out = []
    for m in _NAME_RE.finditer(title):
        words = [w for w in m.group(0).split() if w.lower() not in _NOT_NAMES]
        name = " ".join(words)
        if len(name) < 3 or name.lower() in _NOT_NAMES or name.isdigit():
            continue
        if len(words) == 1 and not re.search(r"[A-Z].*[A-Z0-9]|\d|-", name[1:] or "") and m.start() == 0:
            continue                                                     # a plain capitalised first word
        out.append(name)
    return list(dict.fromkeys(out))


def tags_of(item: dict) -> list[str]:
    return [canon(t) for t in item.get("tags") or [] if canon(t) not in GENERIC_TAGS and len(canon(t)) >= 2]


def weight(item: dict) -> float:
    """How much one item counts: points / stars / reactions on a log scale; a news article 1.5."""
    s = max(0.0, float(item.get("score") or 0))
    if item.get("source") == "news":
        return 1.5
    if item.get("source") == "github":
        return 1.0 + math.log10(1 + s) * 0.8
    return 1.0 + math.log10(1 + s)


def hashtag(term: str) -> str:
    tag = re.sub(r"[^0-9a-zA-Z]", "", term.replace("+", "plus").replace("#", "sharp"))
    return f"#{tag.lower()}" if len(tag) >= 2 and not tag.isdigit() else ""


def momentum(recent: int, before: int) -> str:
    if before == 0:
        return "new" if recent >= 2 else "steady"
    if recent >= 1.5 * before + 1:
        return "rising"
    if recent * 1.5 + 1 <= before:
        return "cooling"
    return "steady"


def build_trends(items: list[dict], now: datetime | None = None, days: int = 14) -> list[dict]:
    """Ranked trends over the window (best first). Every item is annotated with its categories."""
    now = now or datetime.now(UTC)
    since, half = now - timedelta(days=days), now - timedelta(days=min(7, max(1, days // 2)))
    stats: dict[str, dict] = defaultdict(lambda: {"score": 0.0, "items": [], "sources": set(), "recent": 0,
                                                  "before": 0, "kinds": Counter(), "cats": Counter(), "label": Counter()})
    for it in items:
        when = it.get("created_at")
        if not isinstance(when, datetime):
            continue
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
        if when < since:
            continue
        it["categories"] = categories_of(it)
        terms = {canon(s): ("skill", s) for s in skills_of(it)}
        for t in tags_of(it):
            terms.setdefault(t, ("tag", t))
        for name in names_of(it):
            terms.setdefault(canon(name), ("name", name))
        w = weight(it)
        for key, (kind, label) in terms.items():
            st = stats[key]
            st["score"] += w
            st["items"].append(it)
            st["sources"].add(it["source"])
            st["kinds"][kind] += 1
            st["label"][label if kind == "name" else key] += 1
            st["cats"].update(c for c in it["categories"] if c != "skills")
            st["recent" if when >= half else "before"] += 1
    out = []
    for key, st in stats.items():
        n = len(st["items"])
        kind = st["kinds"].most_common(1)[0][0]
        if kind == "name" and n < 2 and st["score"] < 4.0:      # a name in one small headline is not a trend
            continue
        score = st["score"] * (1 + 0.25 * (len(st["sources"]) - 1))
        best = sorted(st["items"], key=weight, reverse=True)
        cats = [c for c, _ in st["cats"].most_common()]
        if kind == "name" and not _RULE_RE["ai_products"].search(st["label"].most_common(1)[0][0]):
            cats = [c for c in cats if c != "ai_products"]               # "Android" in AI news is not an AI product
        cats = cats[:2]
        out.append({
            "key": key, "term": st["label"].most_common(1)[0][0], "kind": kind,
            "category": "skills" if kind == "skill" else (cats[0] if cats else "skills" if kind == "tag" else "discoveries"),
            "categories": cats, "score": round(score, 1), "mentions": n, "sources": sorted(st["sources"]),
            "momentum": momentum(st["recent"], st["before"]), "hashtag": hashtag(key),
            "examples": [{"title": e["title"], "url": e["url"], "source": e["source"]} for e in best[:3]],
        })
    out.sort(key=lambda t: (-t["score"], t["key"]))
    return out


# ── Companies behind the news ───────────────────────────────────
_MONEY = (r"(?:[$₹€£]\s?[\d.,]+\s?(?:[kmb]n?|million|billion|crore|cr|lakh)?"
          r"|(?:rs\.?|inr|usd)\s?[\d.,]+\s?(?:crore|cr|lakh|million|billion|mn|bn)?"
          r"|[\d.,]+\s?(?:million|billion|crore|cr|lakh|mn|bn))")
_COMPANY = r"(?P<name>[A-Z0-9][\w&.'’+-]*(?:\s+[A-Z0-9][\w&.'’+-]*){0,3}?)"
_FUNDING_RES = (
    re.compile(rf"^(?:[\w-]+-based\s+|ai startup\s+|startup\s+|fintech\s+|saas\s+)?{_COMPANY}(?:,[^,]{{2,60}},)?\s+"
               rf"(?:raises|raised|secures|secured|bags|lands|closes|nabs|gets|picks up|scores)\s+(?P<amount>{_MONEY})",
               re.IGNORECASE),
    re.compile(rf"^{_COMPANY}[’']s?\s+valuation\b.*?(?P<amount>{_MONEY})", re.IGNORECASE),
)
_ROUND = re.compile(r"\b(pre-seed|seed|series [a-f]|bridge|growth|debt)\b", re.IGNORECASE)
_LAUNCH_HN = re.compile(r"^Launch HN:\s*(?P<name>[^(–—:|]+?)\s*\((?P<batch>YC [WSFX]\d{2})\)", re.IGNORECASE)
_SHOW_HN = re.compile(r"^Show HN:\s*(?P<name>[^–—:|,]{2,40}?)\s*(?:[–—:|-]|,)\s", re.IGNORECASE)


def _domain(url: str) -> str:
    host = (urlparse(url or "").netloc or "").lower().split(":")[0]
    host = host[4:] if host.startswith("www.") else host
    if not host or any(host == h or host.endswith("." + h) for h in NOT_COMPANY_HOSTS):
        return ""
    return host


_DESCRIPTOR = re.compile(r"^.*?\b(?:startup|start-up|company|firm|platform|unicorn|maker|player|provider|brand)\s+",
                         re.IGNORECASE)


def _clean_name(name: str) -> str:
    name = re.sub(r"^(?:the|a|an)\s+", "", (name or "").strip(" .,'’\"-"), flags=re.I)
    name = _DESCRIPTOR.sub("", name)                                     # "Deeptech Startup Dynolt" → "Dynolt"
    words = name.split()
    if not name or not (name[0].isupper() or name[0].isdigit()):          # "crypto wunderkind" is a description
        return ""
    return name if 1 <= len(words) <= 4 and len(name) >= 2 and name.lower() not in _NOT_NAMES else ""


def companies_from(items: list[dict], min_stars: int = 300) -> list[dict]:
    """Companies behind funding news, Launch HN / Show HN launches and fast-growing GitHub orgs. Name always;
    website only when the link is the company's own (never a news site)."""
    found: dict[str, dict] = {}

    def add(name: str, kind: str, why: str, item: dict, website: str = "") -> None:
        name = _clean_name(name)
        if not name:
            return
        key = re.sub(r"[^a-z0-9]", "", name.lower())
        if not key or (key in found and found[key]["kind"] == "funding"):
            return
        found[key] = {"name": name, "domain": _domain(website), "kind": kind, "why": why[:200],
                      "url": item.get("url", ""), "source": item.get("source", ""),
                      "date": item["created_at"].date().isoformat() if isinstance(item.get("created_at"), datetime) else ""}

    for it in items:
        title = it.get("title", "")
        for rx in _FUNDING_RES:
            m = rx.search(title)
            if m:
                rnd = _ROUND.search(title)
                feed = (it.get("extra") or {}).get("feed") or it.get("source")
                add(m.group("name"), "funding", f"raised {m.group('amount').strip()}"
                    + (f" ({rnd.group(1)})" if rnd else "") + f" — {feed}", it)
                break
        else:
            m = _LAUNCH_HN.search(title)
            if m:
                add(m.group("name"), "launch", f"Launch HN ({m.group('batch')})", it, it.get("url", ""))
                continue
            m = _SHOW_HN.search(title)
            host = _domain(it.get("url", ""))
            if m and host and not any(host == h or host.endswith("." + h) for h in HOBBY_HOSTS):
                add(m.group("name"), "launch", f"Show HN, {int(it.get('score') or 0)} points", it, it.get("url", ""))
                continue
            ex = it.get("extra") or {}
            if it.get("source") == "github" and ex.get("owner_type") == "Organization" \
                    and (it.get("score") or 0) >= min_stars and _domain(ex.get("homepage") or ""):
                add(ex.get("owner") or "", "oss_org", f"new repo {ex.get('repo')} with {int(it['score'])} stars",
                    it, ex.get("homepage") or "")
    return list(found.values())


# ── What other tools search for ─────────────────────────────────
def search_terms(trends: list[dict], n_terms: int, n_tags: int) -> tuple[list[str], list[str]]:
    """(keywords, hashtags) for X searches: the strongest names and skills, and the strongest hashtags."""
    words: list[str] = []
    tags: list[str] = []
    for t in trends:
        if len(words) < n_terms and t["kind"] in ("name", "skill") and t["momentum"] != "cooling":
            words.append(t["term"])
        h = t.get("hashtag")
        if len(tags) < n_tags and h and t["kind"] in ("skill", "tag") and h not in tags and len(h) <= 25:
            tags.append(h)
    return words, tags


def linkedin_queries(trends: list[dict], n: int) -> list[str]:
    """'#hiring #<skill>' for the top skill trends (LinkedIn search finds hiring posts on hot topics)."""
    out: list[str] = []
    for t in trends:
        if len(out) >= n:
            break
        if t["kind"] in ("skill", "tag") and t["category"] == "skills" and t.get("hashtag") and t["momentum"] != "cooling":
            out.append(f"#hiring {t['hashtag']}")
    return out


def headlines(items: list[dict], category: str, n: int, now: datetime | None = None, days: int = 14) -> list[dict]:
    """The strongest items of one category in the window (weight, then newest)."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    rows = [it for it in items if category in (it.get("categories") or categories_of(it))
            and isinstance(it.get("created_at"), datetime) and it["created_at"] >= since]
    rows.sort(key=lambda it: (-weight(it), -it["created_at"].timestamp()))
    seen, out = set(), []
    for it in rows:
        title = re.sub(r"^(?:show|launch|ask|tell) (?:hn|dev):\s*|^\[[^\]]*\]\s*", "", it["title"].lower())
        k = " ".join(re.sub(r"[^a-z0-9 ]", "", title).split()[:4])       # near-duplicates share their first words
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
        if len(out) >= n:
            break
    return out
