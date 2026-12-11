"""
personal/wellfound/scraper/job_scraper.py
Scrapes Wellfound job listings using Apollo GraphQL cache from __NEXT_DATA__.

Structure confirmed from debug:
  __NEXT_DATA__.props.pageProps.apolloState.data  →  flat dict of Apollo cache objects
    Keys like "JobListingSearchResult:1922156"     →  full job details
    Keys like "StartupResult:8383094"              →  company + job refs
    Key  "ROOT_QUERY"                              →  search result refs (page 1 only)

Apply URL: https://wellfound.com/jobs/<id>-<slug>
Pagination: page param in URL → /role/r/<slug>?page=2 etc.
Posting time: JobListingSearchResult.liveStartAt (Unix seconds) → posted_at (see personal/wellfound/recency.py)
"""

import json
import random
import time
from collections import Counter
from collections.abc import Callable

from playwright.sync_api import Page

from engine.core.log import get_logger
from engine.core.text import extract_emails as _extract_emails
from engine.core.text import parse_experience as _parse_experience
from personal.wellfound.recency import live_start

log = get_logger(__name__)

WELLFOUND_BASE = "https://wellfound.com"


# ─── Helpers ──────────────────────────────────────────────────────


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
        for cinfo in companies.values():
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
                    "posted_at":   live_start(val.get("liveStartAt")),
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
    return {"pages": 0, "listings": 0, "dated": 0, "kept": 0, "skipped": Counter()}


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
                stats["dated"] += sum(1 for j in new if j.get("posted_at"))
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
    _log_posting_dates(stats)
    return all_jobs


def _log_posting_dates(stats: dict) -> None:
    """How many listings (before the profile filter) came with a posting date. None means the page data changed."""
    if not stats["listings"]:
        return
    if stats["dated"]:
        log.info(f"[WF Scraper] 📅 {stats['dated']}/{stats['listings']} listings have a posting date")
    else:
        log.warning("[WF Scraper] ⚠️  Wellfound gave no posting dates (liveStartAt) on these pages: jobs are "
                    "ordered by when they were saved instead of when they were posted")
