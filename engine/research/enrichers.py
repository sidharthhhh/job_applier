"""
engine/research/enrichers.py
Public, official APIs used to enrich a company:
  • Job boards: Greenhouse, Lever, Ashby public posting APIs (made for career pages)
  • Wikidata (CC0 open data): founders + their X / LinkedIn / GitHub, inception, employees, market cap
  • GitHub public org API: public email, blog, X handle, repos
"""

from __future__ import annotations

import html as html_lib
import re

from engine.research.extractors import html_to_text

# ── Job boards ──────────────────────────────────────────────
_SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|head|director|vp|manager|architect|chief)\b", re.I)
# Non-engineering roles that can contain words like "platform" / "cloud" / "infrastructure"
_NON_ENGINEERING = re.compile(
    r"\b(account executive|account manager|sales|business development|bdr|sdr|marketing|recruiter|recruiting|"
    r"talent|customer success|success manager|partner manager|partnerships|counsel|legal|finance|accountant|"
    r"designer|product manager|program manager|solutions consultant|support specialist|operations associate|"
    r"intern|internship|apprentice|working student)\b", re.I)
_EXP = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|to)?\s*(?:\d{1,2})?\s*\+?\s*years?", re.I)


def _job(title, location, url, department="", posted=None, remote=None, text="") -> dict:
    exp = _EXP.search(text or "")
    return {"title": (title or "").strip(), "location": (location or "").strip(), "url": url,
            "department": department or "", "posted_at": posted, "remote": remote,
            "min_experience": int(exp.group(1)) if exp else None}


def fetch_greenhouse(client, token: str) -> list[dict]:
    data = client.get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", params={"content": "true"}) or {}
    jobs = []
    for j in data.get("jobs", []):
        text = html_to_text(html_lib.unescape(j.get("content") or ""))
        jobs.append(_job(j.get("title"), (j.get("location") or {}).get("name"), j.get("absolute_url"),
                         ", ".join(d.get("name", "") for d in j.get("departments", [])), j.get("updated_at"), None, text))
    return jobs


def fetch_lever(client, token: str) -> list[dict]:
    data = client.get_json(f"https://api.lever.co/v0/postings/{token}", params={"mode": "json"}) or []
    return [_job(j.get("text"), (j.get("categories") or {}).get("location"), j.get("hostedUrl"),
                 (j.get("categories") or {}).get("team", ""), j.get("createdAt"),
                 (j.get("workplaceType") == "remote") if j.get("workplaceType") else None,
                 j.get("descriptionPlain") or "") for j in data if isinstance(j, dict)]


def fetch_ashby(client, token: str) -> list[dict]:
    data = client.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}") or {}
    return [_job(j.get("title"), j.get("location"), j.get("jobUrl"), j.get("department", ""), j.get("publishedAt"),
                 j.get("isRemote"), j.get("descriptionPlain") or "") for j in data.get("jobs", [])]


JOB_FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}


def relevant_jobs(jobs: list[dict], keywords: list[str], max_experience: float) -> list[dict]:
    """Keep roles matching your keywords, skip senior titles and roles asking for more experience."""
    out = []
    for j in jobs:
        title = j["title"].lower()
        if _NON_ENGINEERING.search(title):
            continue
        if keywords and not any(re.search(r"\b" + re.escape(k) + r"\b", title) for k in keywords):
            continue
        if max_experience <= 3 and _SENIOR.search(j["title"]) and not re.search(r"\b(junior|jr|associate|entry|new grad|i)\b", title):
            continue
        if j.get("min_experience") is not None and j["min_experience"] > max_experience:
            continue
        out.append(j)
    return out


# ── Wikidata ────────────────────────────────────────────────
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"


def wikidata_lookup(client, domain: str) -> dict:
    """Match the company by its official website (P856) and pull founders with their social handles."""
    variants = " ".join(f'<{s}://{w}{domain}{t}>' for s in ("https", "http") for w in ("", "www.") for t in ("", "/"))
    query = f"""
    SELECT ?co ?coLabel ?inception ?employees ?mcap ?founder ?founderLabel ?x ?li ?gh WHERE {{
      VALUES ?site {{ {variants} }}
      ?co wdt:P856 ?site .
      OPTIONAL {{ ?co wdt:P571 ?inception }}
      OPTIONAL {{ ?co wdt:P1128 ?employees }}
      OPTIONAL {{ ?co wdt:P2226 ?mcap }}
      OPTIONAL {{ ?co wdt:P112 ?founder .
                 OPTIONAL {{ ?founder wdt:P2002 ?x }}
                 OPTIONAL {{ ?founder wdt:P6634 ?li }}
                 OPTIONAL {{ ?founder wdt:P2037 ?gh }} }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }} LIMIT 30"""
    data = client.get_json(WIKIDATA_SPARQL, params={"format": "json", "query": query},
                           headers={"Accept": "application/sparql-results+json"}) or {}
    rows = data.get("results", {}).get("bindings", [])
    if not rows:
        return {}
    val = lambda r, k: r.get(k, {}).get("value")  # noqa: E731
    out = {"wikidata_id": val(rows[0], "co").rsplit("/", 1)[-1], "name": val(rows[0], "coLabel"),
           "inception": (val(rows[0], "inception") or "")[:10] or None,
           "employees": val(rows[0], "employees"), "market_cap_usd": val(rows[0], "mcap"), "founders": []}
    seen = set()
    for r in rows:
        name = val(r, "founderLabel")
        if not name or name in seen or re.fullmatch(r"Q\d+", name):
            continue
        seen.add(name)
        links = {}
        if val(r, "x"):
            links["x"] = f"https://x.com/{val(r, 'x')}"
        if val(r, "li"):
            links["linkedin"] = f"https://www.linkedin.com/in/{val(r, 'li')}"
        if val(r, "gh"):
            links["github"] = f"https://github.com/{val(r, 'gh')}"
        out["founders"].append({"name": name, "title": "Founder", "links": links, "source": "wikidata"})
    return out


# ── GitHub ──────────────────────────────────────────────────
def github_org(client, org: str, token: str = "") -> dict:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    d = client.get_json(f"https://api.github.com/orgs/{org}", headers=headers) or {}
    if not d:
        return {}
    out = {k: d.get(k) for k in ("login", "name", "blog", "email", "twitter_username", "location",
                                 "public_repos", "followers", "html_url") if d.get(k) not in (None, "")}
    # Open-source products: the org's most-starred public repos (one extra request)
    repos = client.get_json(f"https://api.github.com/orgs/{org}/repos", headers=headers,
                            params={"per_page": 100, "type": "public", "sort": "updated"}) or []
    top = sorted((r for r in repos if isinstance(r, dict) and not r.get("fork") and not r.get("archived")),
                 key=lambda r: r.get("stargazers_count") or 0, reverse=True)[:5]
    if top:
        out["top_repos"] = [{"name": r.get("name"), "description": (r.get("description") or "")[:200],
                             "stars": r.get("stargazers_count") or 0, "language": r.get("language"),
                             "url": r.get("html_url"), "topics": (r.get("topics") or [])[:6]} for r in top]
    return out
