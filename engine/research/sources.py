"""
engine/research/sources.py
Where companies come from:
  • YC open dataset (yc-oss, open-source JSON published on GitHub Pages, updated daily)
  • Your own list of domains (--domain / --domains-file)
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse

YC_HIRING_URL = "https://yc-oss.github.io/api/companies/hiring.json"
YC_ALL_URL = "https://yc-oss.github.io/api/companies/all.json"


def normalize_domain(value: str) -> str:
    v = (value or "").strip().lower()
    if not v:
        return ""
    if "://" not in v:
        v = "https://" + v
    host = urlparse(v).netloc.split(":")[0]
    return host.removeprefix("www.")


def _matches(company: dict, keywords: list[str]) -> list[str]:
    hay = " ".join([*(company.get("tags") or []), *(company.get("industries") or []),
                    company.get("industry") or "", company.get("subindustry") or "",
                    company.get("one_liner") or "", company.get("long_description") or ""]).lower()
    return [k for k in keywords if re.search(r"\b" + re.escape(k) + r"\b", hay)]


def yc_companies(client, keywords: list[str], regions: list[str], only_hiring: bool = True,
                 max_team_size: int = 0) -> list[dict]:
    data = client.get_json(YC_HIRING_URL if only_hiring else YC_ALL_URL) or []
    wanted_regions = {r.lower() for r in regions}
    out = []
    for c in data:
        website = c.get("website") or ""
        domain = normalize_domain(website)
        if not domain or c.get("status", "Active") not in ("Active", "Public"):
            continue
        matched = _matches(c, keywords) if keywords else []
        if keywords and not matched:
            continue
        if wanted_regions and not wanted_regions.intersection(r.lower() for r in (c.get("regions") or [])):
            continue
        if max_team_size and (c.get("team_size") or 0) > max_team_size:
            continue
        out.append({
            "domain": domain,
            "name": c.get("name"),
            "website": website,
            "source": "yc",
            "matched_keywords": matched,
            "yc": {
                "slug": c.get("slug"), "url": c.get("url"), "batch": c.get("batch"), "stage": c.get("stage"),
                "status": c.get("status"), "team_size": c.get("team_size"), "is_hiring": c.get("isHiring"),
                "regions": c.get("regions"), "locations": c.get("all_locations"),
                "industries": c.get("industries"), "tags": c.get("tags"),
                "one_liner": c.get("one_liner"), "description": c.get("long_description"),
                "logo": c.get("small_logo_thumb_url"), "top_company": c.get("top_company"),
            },
        })
    # Most relevant first (matches more infra keywords), then teams big enough to hire but small
    # enough that founders are reachable (sweet spot ~5–200 people)
    def rank(x):
        size = x["yc"].get("team_size") or 0
        size_penalty = 0 if 5 <= size <= 200 else 1
        return (-len(x["matched_keywords"]), size_penalty, size or 10_000)

    out.sort(key=rank)
    return out


WELLFOUND_SIZE = {"SIZE_1_10": "1-10", "SIZE_11_50": "11-50", "SIZE_51_200": "51-200", "SIZE_201_500": "201-500",
                  "SIZE_501_1000": "501-1000", "SIZE_1001_5000": "1001-5000", "SIZE_5001_PLUS": "5000+"}


def _board_job(title, url, source, location="", salary="", remote=None, min_exp=None) -> dict:
    return {"title": (title or "").strip(), "url": url, "board": source, "location": location or "",
            "salary": salary or "", "remote": remote, "min_experience": min_exp}


def group_by_company(rows: list[dict]) -> list[dict]:
    """Merge job rows into one entry per company (matched by normalised name)."""
    from engine.research.resolver import norm_name

    groups: dict[str, dict] = {}
    for r in rows:
        key = norm_name(r["name"])
        if not key:
            continue
        g = groups.setdefault(key, {"name": r["name"], "domain": "", "website": "", "source": r["source"],
                                    "sources": [], "listed_jobs": [], "links": [], "board_info": {}})
        if r["source"] not in g["sources"]:
            g["sources"].append(r["source"])
        if r.get("job") and r["job"]["url"] not in {j["url"] for j in g["listed_jobs"]}:
            g["listed_jobs"].append(r["job"])
        g["links"].extend(x for x in r.get("links", []) if x)
        for k, v in (r.get("info") or {}).items():
            if v not in (None, "", [], {}):
                g["board_info"].setdefault(k, v)
    return list(groups.values())


def wellfound_companies(wf_jobs_collection) -> list[dict]:
    """Startups from jobs your Wellfound automator already scraped (no extra Wellfound requests)."""
    rows = []
    for d in wf_jobs_collection.find({}, {"_id": 0, "description": 0}):
        if not d.get("company"):
            continue
        slug = d.get("company_slug") or ""
        rows.append({
            "name": d["company"], "source": "wellfound",
            "job": _board_job(d.get("title"), d.get("apply_url"), "wellfound", d.get("location"),
                              d.get("compensation"), d.get("remote") in (True, "True", "true"),
                              int(d["min_exp"]) if str(d.get("min_exp", "")).isdigit() else None),
            "info": {"wellfound_url": f"https://wellfound.com/company/{slug}" if slug else None,
                     "team_size": WELLFOUND_SIZE.get(d.get("company_size"), d.get("company_size")),
                     "pitch": d.get("company_concept")},
        })
    return group_by_company(rows)


def board_companies(sources: list[str], keywords: list[str] | None = None,
                    categories: dict[str, list[str]] | None = None) -> list[dict]:
    """Companies hiring on remote job boards (Himalayas, WeWorkRemotely, Remotive, Jobicy, RemoteOK, …)."""
    from engine.discovery.scraper.feed_fetcher import fetch_all_remote_feeds

    rows = []
    for j in fetch_all_remote_feeds(sources, keywords=keywords, categories=categories):
        # skip jobs Remote Radar already found region-locked (e.g. "US only") — not open to you
        if not j.get("company") or j.get("eligible") is False:
            continue
        src = (j.get("source") or "board").lower().replace(" ", "")
        rows.append({
            "name": j["company"], "source": src,
            "job": _board_job(j.get("title"), j.get("apply_url"), src, j.get("location"), j.get("salary"),
                              True, j.get("min_exp")),
            "links": [j.get("apply_url")],
            "info": {"remote_eligible": j.get("eligible"), "listing_emails": list(j.get("emails") or [])},
        })
    return group_by_company(rows)


def domain_companies(domains: list[str], domains_file: str | None = None) -> list[dict]:
    values = list(domains or [])
    if domains_file:
        for line in Path(domains_file).read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip()
            if line:
                values.extend(x.strip() for x in line.split(",") if x.strip())
    out, seen = [], set()
    for v in values:
        d = normalize_domain(v)
        if d and d not in seen:
            seen.add(d)
            out.append({"domain": d, "name": None, "website": f"https://{d}", "source": "domains"})
    return out
