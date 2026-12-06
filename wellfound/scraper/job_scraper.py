"""
wellfound/scraper/job_scraper.py
Scrapes Wellfound job listings using Apollo GraphQL cache from __NEXT_DATA__.

Structure confirmed from debug:
  __NEXT_DATA__.props.pageProps.apolloState.data  →  flat dict of Apollo cache objects
    Keys like "JobListingSearchResult:1922156"     →  full job details
    Keys like "StartupResult:8383094"              →  company + job refs
    Key  "ROOT_QUERY"                              →  search result refs (page 1 only)

Apply URL: https://wellfound.com/jobs/<id>-<slug>
Pagination: page param in URL → /role/r/<slug>?page=2 etc.
"""

import json
import time
import random
import re
from collections import Counter
from typing import Callable

from playwright.sync_api import Page

from applog import get_logger

log = get_logger(__name__)

WELLFOUND_BASE = "https://wellfound.com"


# ─── Helpers ──────────────────────────────────────────────────────

def _extract_emails(text: str) -> list[str]:
    """Extract email addresses from text."""
    return list(set(re.findall(
        r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", text
    )))


def _parse_experience(text: str) -> tuple[int, int]:
    text = text.lower()
    m = re.search(r'(\d+)\s*[-–to]+\s*(\d+)\s*years?', text)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r'(\d+)\+\s*years?', text)
    if m:
        return int(m.group(1)), int(m.group(1)) + 3
    m = re.search(r'(\d+)\s*years?\s*of\s*exp', text)
    if m:
        y = int(m.group(1)); return y, y
    return 0, 99


def _wait_for_react(page: Page, seconds: int = 8):
    """Wait for React/Apollo to hydrate, then scroll to trigger lazy load."""
    time.sleep(seconds)
    for _ in range(4):
        page.evaluate("window.scrollBy(0, 600)")
        time.sleep(random.uniform(1.2, 2.0))
    page.evaluate("window.scrollTo(0, 0)")
    time.sleep(1)


# ─── Apollo Cache Parser ──────────────────────────────────────────

def _parse_apollo_state(page: Page) -> list[dict]:
    """
    Extract all jobs from Wellfound's Apollo GraphQL cache in __NEXT_DATA__.

    The cache is a flat dict where:
      "JobListingSearchResult:1922156" → job details
      "StartupResult:8383094"          → company + list of job refs
    """
    try:
        raw = page.evaluate(
            "() => { const e = document.getElementById('__NEXT_DATA__'); "
            "return e ? e.textContent : null; }"
        )
        if not raw:
            return []

        data      = json.loads(raw)
        apollo    = (data.get("props", {})
                        .get("pageProps", {})
                        .get("apolloState", {})
                        .get("data", {}))
        if not apollo:
            return []

        # Build company lookup: StartupResult id → company info
        companies: dict[str, dict] = {}
        for key, val in apollo.items():
            if not key.startswith("StartupResult:"):
                continue
            sid = key.split(":", 1)[1]
            job_refs = [
                r.get("__ref", "") for r in val.get("highlightedJobListings", [])
            ]
            companies[sid] = {
                "name":     val.get("name", ""),
                "slug":     val.get("slug", ""),
                "size":     val.get("companySize", ""),
                "concept":  val.get("highConcept", ""),
                "job_refs": job_refs,     # e.g. ["JobListingSearchResult:1922156"]
            }

        # Build reverse map: job cache key → company
        job_to_company: dict[str, dict] = {}
        for sid, cinfo in companies.items():
            for ref in cinfo["job_refs"]:
                job_to_company[ref] = cinfo

        # Extract all JobListingSearchResult objects
        jobs: list[dict] = []
        for key, val in apollo.items():
            if not key.startswith("JobListingSearchResult:"):
                continue

            jid     = str(val.get("id", key.split(":", 1)[1]))
            slug    = val.get("slug", "")
            title   = val.get("title", "")
            desc    = val.get("description", "") or ""
            comp    = val.get("compensation", "") or ""
            remote  = bool(val.get("remote", False))
            jtype   = val.get("jobType", "")
            locs    = val.get("locationNames", [])
            min_exp = val.get("yearsExperienceMin") or 0
            max_exp = val.get("yearsExperienceMax") or 99

            # Apply URL: wellfound.com/jobs/<id>-<slug>
            apply_url = f"{WELLFOUND_BASE}/jobs/{jid}-{slug}" if slug else f"{WELLFOUND_BASE}/jobs/{jid}"

            # Company info
            cinfo   = job_to_company.get(key, {})
            company = cinfo.get("name", "")

            # Extract emails from description
            emails = _extract_emails(desc)

            if title:
                jobs.append({
                    "job_id":      jid,
                    "title":       title,
                    "company":     company,
                    "company_size":cinfo.get("size", ""),
                    # Startup details already in the same page data (used by Company Intel)
                    "company_slug":    cinfo.get("slug", ""),
                    "company_concept": cinfo.get("concept", ""),
                    "description": desc,
                    "compensation":comp,
                    "location":    ", ".join(locs) if locs else "",
                    "remote":      remote,
                    "job_type":    jtype,
                    "apply_url":   apply_url,
                    "min_exp":     int(min_exp) if min_exp else 0,
                    "max_exp":     int(max_exp) if max_exp != 99 else 99,
                    "emails":      emails,
                    "source":      "wellfound_apollo",
                })

        return jobs

    except Exception as e:
        log.info(f"[WF Scraper] Apollo parse error: {e}")
        return []


# ─── Paginated Role Scraper ───────────────────────────────────────

def _fill_experience(job: dict) -> None:
    """Parse experience from the description when Wellfound didn't give it (the profile filter needs it)."""
    if job.get("min_exp", 0) == 0 and job.get("max_exp", 99) == 99 and job.get("description"):
        job["min_exp"], job["max_exp"] = _parse_experience(job["description"])


def _new_stats() -> dict:
    return {"pages": 0, "listings": 0, "kept": 0, "skipped": Counter()}


def _scrape_role_pages(
    page: Page,
    slug: str,
    max_pages: int = 3,
    location_slug: str = "",
    keep: Callable[[dict], tuple[bool, str]] | None = None,
    seen_ids: set | None = None,
    stats: dict | None = None,
) -> list[dict]:
    """
    Scrape multiple pages of a role listing.
    Supports global worldwide feed (/role/r/<slug>) as well as remote-specific feed (/role/l/remote/<slug>).

    keep(job) -> (ok, reason): the profile's broad role check, applied WHILE scraping. A Wellfound page also
    lists the startups' other openings (sales, design…): those are dropped here. Every page is still read:
    saving a few extra jobs is fine, missing one of yours is not.
    """
    all_jobs: list[dict] = []
    seen_ids = set() if seen_ids is None else seen_ids
    stats = _new_stats() if stats is None else stats

    loc = (location_slug or "").strip().lower()

    # Determine URL prefixes based on location preference
    url_prefixes = []
    if loc in ("", "worldwide", "global", "all"):
        # Worldwide: scrape global feed (which includes worldwide & remote)
        url_prefixes.append(f"{WELLFOUND_BASE}/role/r/{slug}")
        # Also include remote-specific route for 100% remote coverage
        url_prefixes.append(f"{WELLFOUND_BASE}/role/l/remote/{slug}")
    elif loc == "remote":
        url_prefixes.append(f"{WELLFOUND_BASE}/role/l/remote/{slug}")
    else:
        url_prefixes.append(f"{WELLFOUND_BASE}/role/l/{loc}/{slug}")

    for base_url in url_prefixes:
        for pg in range(1, max_pages + 1):
            if pg == 1:
                url = base_url
            else:
                url = f"{base_url}?page={pg}"

            log.info(f"[WF Scraper]   Page {pg}: {url}")
            try:
                page.goto(url, wait_until="load", timeout=40000)
                _wait_for_react(page, seconds=7)

                jobs = _parse_apollo_state(page)
                new  = [j for j in jobs if j["job_id"] not in seen_ids]
                seen_ids.update(j["job_id"] for j in new)
                stats["pages"] += 1
                stats["listings"] += len(new)
                kept = []
                for j in new:
                    j["role_slug"] = slug
                    _fill_experience(j)
                    ok, reason = keep(j) if keep else (True, "")
                    if ok:
                        kept.append(j)
                    else:
                        stats["skipped"][reason] += 1
                stats["kept"] += len(kept)
                all_jobs.extend(kept)
                if keep:
                    log.info(f"[WF Scraper]   → {len(new)} listings on page {pg}, "
                          f"{len(kept)} match your profile ({len(all_jobs)} kept)")
                else:
                    log.info(f"[WF Scraper]   → {len(new)} jobs on page {pg} ({len(all_jobs)} total)")

                # An empty page = no more pages. A page of jobs already seen (on another role page or the
                # worldwide feed) is NOT the end: later pages can still hold new ones, so keep going.
                if not jobs:
                    break

            except Exception as e:
                log.info(f"[WF Scraper]   Page {pg} error: {e}")
                break

            time.sleep(random.uniform(2, 4))

    return all_jobs


# ─── Main Entry Point ─────────────────────────────────────────────

def scrape_wellfound_jobs(
    page: Page,
    role_slugs: list[str],
    location_slug: str = "worldwide",
    max_per_role: int = 60,      # jobs per role (3 pages × 20)
    keep: Callable[[dict], tuple[bool, str]] | None = None,
    stats: dict | None = None,
) -> list[dict]:
    """
    Scrape Wellfound jobs for all given role slugs.
    Returns deduplicated list of job dicts with full descriptions.

    keep: the profile filter (see _scrape_role_pages); None keeps every listing (--all-roles).
    stats: optional dict filled with pages / listings / kept / skipped-reason counts.
    """
    all_jobs: list[dict] = []
    seen_ids: set        = set()
    stats = _new_stats() if stats is None else stats
    for k, v in _new_stats().items():
        stats.setdefault(k, v)

    for slug in role_slugs:
        log.info(f"\n[WF Scraper] Scraping role: '{slug}' | Location: '{location_slug or 'worldwide'}'")

        # Scrape up to 3 pages per role (deduplicated across roles through the shared seen_ids)
        max_pages = max(1, min(3, max_per_role // 20))
        jobs      = _scrape_role_pages(page, slug, max_pages=max_pages, location_slug=location_slug,
                                       keep=keep, seen_ids=seen_ids, stats=stats)
        all_jobs.extend(jobs)

        status = "📌" if jobs else "⚠️ "
        log.info(f"[WF Scraper] {status} {len(jobs)} {'matching' if keep else 'unique'} jobs added from '{slug}'")
        time.sleep(random.uniform(2, 3))

    if keep:
        log.info(f"\n[WF Scraper] Total: {len(all_jobs)} jobs for your profile, from {stats['listings']} listings "
              f"on {stats['pages']} pages across {len(role_slugs)} roles")
    else:
        log.info(f"\n[WF Scraper] Total: {len(all_jobs)} jobs across {len(role_slugs)} roles")
    return all_jobs
