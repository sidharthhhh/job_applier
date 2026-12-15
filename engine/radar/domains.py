"""
engine/radar/domains.py
Domain packs (engine/radar/data/domains.json) → X searches.

Each search = a field's words combined with an intent (hiring, looking_for, launch, funding, problem), so a search
goes after posts that are useful, not just posts that mention "kubernetes". People-tab searches come from each
pack's `people` list. Your own searches (X_SEARCH_QUERIES / X_PEOPLE_QUERIES) always come first.

Searches are ordered so that a run's search slots follow the intent weights (hiring 50%, looking for 20%, launch
10%, funding 10%, problem 10%), and inside each intent the search that ran longest ago goes first, so every search
gets its turn over the days.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

DATA_FILE = Path(__file__).with_name("data") / "domains.json"
DEFAULT_DOMAINS = ("cloud_devops_infra", "ai_ml", "ai_agents_llm")
MAX_QUERY_CHARS = 500


@dataclass(frozen=True)
class Search:
    tab: str            # "latest" (posts, newest first) or "people"
    query: str
    domain: str = ""    # pack name, "" for your own searches
    intent: str = ""    # hiring / looking_for / launch / funding / problem / people / custom

    def as_run_item(self) -> tuple[str, str, dict]:
        """(tab, query, tags) for personal.x.main.run_searches."""
        return self.tab, self.query, {"domain": self.domain, "intent": self.intent}

    @property
    def url(self) -> str:
        return f"https://x.com/search?q={quote(self.query, safe='')}&src=typed_query&f={'live' if self.tab == 'latest' else 'user'}"


@lru_cache(maxsize=1)
def load_packs() -> dict:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def pack_names() -> list[str]:
    return list(load_packs()["packs"])


def intent_names() -> list[str]:
    return list(load_packs()["intents"])


def resolve(names: list[str], known: list[str], what: str) -> tuple[list[str], list[str]]:
    """(valid names in order, unknown names) — a typo is reported, never silently searched for."""
    names = [n.strip().lower().replace("-", "_").replace(" ", "_") for n in names if n.strip()]
    good = [n for n in dict.fromkeys(names) if n in known]
    return good, [n for n in names if n not in known]


def _or(words: list[str]) -> str:
    return " OR ".join(words)


def _fit(query: str) -> str:
    """X's search box takes about 500 characters: drop OR-words from the end of the longest group until it fits."""
    while len(query) > MAX_QUERY_CHARS:
        groups = re.findall(r"\(([^()]*)\)", query)
        longest = max(groups, key=len, default="")
        words = longest.split(" OR ")
        if len(words) <= 1:
            return query[:MAX_QUERY_CHARS]
        query = query.replace(f"({longest})", f"({_or(words[:-1])})", 1)
    return query


def build_query(pack: dict, intent: dict, filters: str) -> str:
    body = intent["template"].format(words=_or(intent["words"]), asks=_or(intent.get("asks", [])),
                                     roles=_or(pack["roles"]), terms=_or(pack["terms"]))
    return _fit(f"{body} {filters}".strip())


def post_searches(domains: list[str], intents: list[str], custom: list[str] | None = None) -> list[Search]:
    data = load_packs()
    filters = data.get("filters", "")
    out = [Search("latest", q.strip(), "", "custom") for q in (custom or []) if q.strip()]
    for intent in intents:
        for domain in domains:
            out.append(Search("latest", build_query(data["packs"][domain], data["intents"][intent], filters),
                              domain, intent))
    return out


KEYWORDS_PER_SEARCH = 5


def split_list(value) -> list[str]:
    """'devops, "site reliability",kubernetes' or a list → clean items, each once (case kept, order kept)."""
    items = value if isinstance(value, list) else str(value or "").split(",")
    out: dict[str, str] = {}
    for item in items:
        word = " ".join(str(item).strip().strip('"').split())
        if word:
            out.setdefault(word.lower(), word)
    return list(out.values())


def _hashtag(word: str) -> str:
    """'#DevOpsJobs' / 'devopsjobs' → '#DevOpsJobs'; '' for something that can't be a hashtag."""
    tag = re.sub(r"[^\w]", "", word.lstrip("#"))
    return f"#{tag}" if tag else ""


def keyword_searches(keywords: list[str] | None = None, hashtags: list[str] | None = None,
                     per_search: int = KEYWORDS_PER_SEARCH) -> list[Search]:
    """
    Latest-tab searches for your keywords and hashtags, about `per_search` of them OR-ed in each search, with the
    usual filters (English, no replies, no reposts). They count as your own searches (intent 'custom'): run
    first, and the prefilter doesn't ask them for a field word.
    """
    filters = load_packs().get("filters", "")
    words = [f'"{w}"' if " " in w else w for w in split_list(keywords or [])]
    tags = [t for t in (_hashtag(w) for w in split_list(hashtags or [])) if t]
    out = []
    for group in (words, tags):
        for i in range(0, len(group), max(1, per_search)):
            chunk = group[i:i + max(1, per_search)]
            body = chunk[0] if len(chunk) == 1 else f"({_or(chunk)})"
            out.append(Search("latest", _fit(f"{body} {filters}".strip()), "", "custom"))
    return out


def people_searches(domains: list[str], custom: list[str] | None = None) -> list[Search]:
    """Your own People searches first, then each pack's, taking one from each pack in turn."""
    data = load_packs()
    out = [Search("people", q.strip(), "", "custom") for q in (custom or []) if q.strip()]
    lists = [[Search("people", q, d, "people") for q in data["packs"][d].get("people", [])] for d in domains]
    for i in range(max((len(x) for x in lists), default=0)):
        out.extend(x[i] for x in lists if i < len(x))
    return out


def order_searches(searches: list[Search], last_run: dict[str, datetime] | None = None,
                   key=None) -> list[Search]:
    """
    Your own searches first; then the others in a weighted round-robin over intents (hiring gets half the slots),
    each intent's searches oldest-run first (never run = first). `key(search)` gives the id last_run uses.
    """
    last_run = last_run or {}
    key = key or (lambda s: s.query)
    custom = [s for s in searches if s.intent in ("custom", "")]
    rest = [s for s in searches if s.intent not in ("custom", "")]
    weights = {name: max(1, int(v.get("weight", 10))) for name, v in load_packs()["intents"].items()}
    weights["people"] = weights.get("people", 10)
    queues: dict[str, list[Search]] = {}
    for s in rest:
        queues.setdefault(s.intent, []).append(s)
    for q in queues.values():
        q.sort(key=lambda s: last_run.get(key(s)) or datetime.min)
    # smooth weighted round-robin: hiring, looking_for, hiring, launch, hiring, ...
    credit = dict.fromkeys(queues, 0)
    ordered: list[Search] = []
    while any(queues.values()):
        live = [n for n in queues if queues[n]]
        total = sum(weights.get(n, 10) for n in live)
        for n in live:
            credit[n] += weights.get(n, 10)
        pick = max(live, key=lambda n: credit[n])
        credit[pick] -= total
        ordered.append(queues[pick].pop(0))
    return custom + ordered


def keyword_index() -> dict[str, list[str]]:
    """pack name → lower-case keywords that tag a post as that field. Roles are left out: "backend engineer" or
    "platform engineer" are hired for in many fields and would tag a post with all of them."""
    return {name: list(dict.fromkeys(w.lower() for w in pack.get("keywords", [])))
            for name, pack in load_packs()["packs"].items()}


def topics_of(text: str, index: dict[str, list[str]] | None = None) -> list[str]:
    """Fields a text belongs to: any whole-word keyword match ("rag" never matches "storage")."""
    index = index or keyword_index()
    low = re.sub(r"[^a-z0-9+#/.-]+", " ", (text or "").lower())
    low = f" {re.sub(r'[./-]+(?=\s|$)', '', low)} "              # "kubernetes." / "aws/" at a word's end
    found = []
    for name, words in index.items():
        if any(f" {w} " in low or (len(w) > 6 and w in low) for w in words):
            found.append(name)
    return found
