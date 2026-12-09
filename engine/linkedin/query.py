"""
engine/linkedin/query.py
The LinkedIn post-search query and URL. Pure functions: no network, no browser.

LINKEDIN_SMART_QUERY narrows each of your queries with LinkedIn's Boolean search (AND / OR / NOT in capitals,
"exact phrases", ( ) for groups: https://www.linkedin.com/help/linkedin/answer/75814). Parts:
  senior    NOT (senior OR principal OR "tech lead" OR "head of" …)   — never a word of your own titles or the query
  seekers   NOT ("open to work" OR opentowork)    — people looking for a job, not hiring
  hiring    AND (hiring OR "job opening" OR …)    — added only when the query has no hiring word already
  email     AND ("send your resume" OR …)         — added only when the query has no email / resume word already
  true = senior,seekers,hiring · all = every part · off (default) = your queries exactly as written.
A query you already wrote with AND / OR / NOT or ( ) is never changed.

Searches open on LinkedIn's "Latest" sort (sortBy="date_posted", newest posts first) unless LINKEDIN_SORT=relevance
(LinkedIn's own ranking). LINKEDIN_CONTENT_TYPE=jobs keeps only "Job posts". LINKEDIN_SCRAPE_DAYS=1 searches the past
24 hours. With relevance and nothing else set, the URL is the same as before this module existed.
"""

from __future__ import annotations

import re
import urllib.parse

SMART_PARTS = ("senior", "seekers", "hiring", "email")
DEFAULT_SMART = ("senior", "seekers", "hiring")
# Title words / phrases only: plain "lead", "staff", "head" also appear in ordinary sentences ("you will lead…")
SENIOR_WORDS = ("senior", "principal", '"staff engineer"', '"tech lead"', '"team lead"', '"lead engineer"',
                '"head of"', "director", "vp", "architect")
SENIOR_WORDS_MID = ("principal", '"staff engineer"', '"head of"', "director", "vp")   # 3–5 years: the clearly senior
# The seniority word of each phrase: a profile whose own titles say "lead" keeps "Team Lead" posts
_SENIORITY_KEY = {'"staff engineer"': "staff", '"tech lead"': "lead", '"team lead"': "lead", '"lead engineer"': "lead",
                  '"head of"': "head"}
SEEKER_TERMS = ('"open to work"', "opentowork")
HIRING_TERMS = ("hiring", '"job opening"', "vacancy", '"we are looking for"')
EMAIL_TERMS = ('"send your resume"', '"share your resume"', '"send your CV"', '"share your CV"', '"drop your CV"',
               '"email your resume"')
MAX_QUERY_LENGTH = 400          # long queries are trimmed part by part (email terms first)

SORTS = {"": "", "relevance": "", "top": "", "latest": "date_posted", "date": "date_posted", "recent": "date_posted",
         "newest": "date_posted"}
DEFAULT_SORT = "latest"
CONTENT_TYPES = {"": "", "all": "", "jobs": "jobs", "job_posts": "jobs", "job-posts": "jobs"}

_BOOLEAN = re.compile(r"\b(AND|OR|NOT)\b|[()]")
_HAS_HIRING = re.compile(r"hiring|vacanc|opening|recruit", re.I)
_HAS_EMAIL = re.compile(r"\b(e-?mail|mail|resume|cv)\b", re.I)


def smart_parts(raw: str | None) -> tuple[str, ...]:
    """LINKEDIN_SMART_QUERY → the parts to apply ('' / off → none)."""
    value = (raw or "").strip().lower()
    if value in ("", "0", "false", "off", "no", "none"):
        return ()
    if value in ("1", "true", "on", "yes", "default"):
        return DEFAULT_SMART
    if value == "all":
        return SMART_PARTS
    return tuple(p for p in SMART_PARTS if p in {x.strip() for x in value.split(",")})


def sort_setting(raw: str | None) -> str:
    """LINKEDIN_SORT → the sort to use: newest first unless it asks for LinkedIn's own ranking (relevance / top).
    Empty or unknown → the default, latest."""
    value = (raw or "").strip().lower()
    return value if value and value in SORTS else DEFAULT_SORT


def has_boolean(query: str) -> bool:
    return bool(_BOOLEAN.search(query or ""))


def senior_exclusions(own_words: set[str], max_experience: float, query: str = "") -> list[str]:
    """Seniority words to leave out: none above 5 years; never a word of your own titles or of the query."""
    if max_experience > 5:
        return []
    terms = SENIOR_WORDS if max_experience <= 3 else SENIOR_WORDS_MID
    keep = {w.lower() for w in own_words} | set(re.findall(r"[a-z]+", (query or "").lower()))
    return [t for t in terms if _SENIORITY_KEY.get(t, t) not in keep]


def _group(terms) -> str:
    terms = list(terms)
    return terms[0] if len(terms) == 1 else "(" + " OR ".join(terms) + ")"


def smart_query(query: str, parts: tuple[str, ...], own_words: set[str] | None = None,
                max_experience: float = 3.0) -> str:
    """Your query narrowed with the chosen parts; unchanged when no parts are on or it already uses Boolean."""
    q = (query or "").strip()
    if not parts or not q or has_boolean(q):
        return q
    must: list[str] = []
    if "hiring" in parts and not _HAS_HIRING.search(q):
        must.append(_group(HIRING_TERMS))
    email = _group(EMAIL_TERMS) if "email" in parts and not _HAS_EMAIL.search(q) else ""
    exclude: list[str] = []
    if "senior" in parts:
        exclude += senior_exclusions(own_words or set(), max_experience, q)
    if "seekers" in parts:
        exclude += list(SEEKER_TERMS)
    if not must and not email and not exclude:
        return q                                    # nothing to add: search exactly what you wrote
    single_phrase = q.startswith('"') and q.endswith('"') and q.count('"') == 2
    base = q if single_phrase or " " not in q else f"({q})"

    def build(with_email: bool, excl: list[str]) -> str:
        out = " AND ".join([base, *must, *([email] if with_email and email else [])])
        return out + (f" NOT {_group(excl)}" if excl else "")

    out = build(True, exclude)
    if len(out) > MAX_QUERY_LENGTH:
        out = build(False, exclude)
    while len(out) > MAX_QUERY_LENGTH and exclude:
        exclude = exclude[:-1]
        out = build(False, exclude)
    return out


def search_url(query: str, date_filter: str, sort: str = "", content_type: str = "") -> str:
    """The content-search URL. sort / content_type empty = exactly the URL used before (LinkedIn's own ranking).
    An unknown date filter becomes past week, as it always did."""
    from engine.linkedin.incremental import FILTER_DAYS

    if date_filter not in FILTER_DAYS:
        date_filter = "past-week"
    date_param = urllib.parse.quote('["' + date_filter + '"]')
    url = (
        "https://www.linkedin.com/search/results/content/"
        f"?keywords={urllib.parse.quote(query.strip())}"
        "&origin=GLOBAL_SEARCH_HEADER"
        f"&datePosted={date_param}"
    )
    sort_value = SORTS.get((sort or "").strip().lower(), "")
    if sort_value:
        url += "&sortBy=" + urllib.parse.quote('"' + sort_value + '"')
    content = CONTENT_TYPES.get((content_type or "").strip().lower(), "")
    if content:
        url += "&contentType=" + urllib.parse.quote('["' + content + '"]')
    return url
