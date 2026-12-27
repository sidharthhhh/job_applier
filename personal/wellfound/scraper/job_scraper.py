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

Only the latest jobs: a listing posted more than max_age_days ago is dropped, a job this profile already saved is
skipped (unless Wellfound re-posted it with a newer date), and a role's feed stops at a page that brings nothing
new and recent: at once when it shows old jobs, from page 2 when it shows only saved ones (pages aren't by date).
"""

import json
import random
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime

from playwright.sync_api import Page

from engine.core.log import get_logger
from engine.core.recency import aware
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
    return {"pages": 0, "listings": 0, "dated": 0, "kept": 0, "old": 0, "known": 0, "stopped_early": 0,
            "remote_empty": 0, "remote_found": 0, "skipped": Counter()}


def _window(days: int) -> str:
    return "24 hours" if days == 1 else f"{days} days"


def _age_days(job: dict, now: datetime) -> float | None:
    p = job.get("posted_at")
    return (now - aware(p)).total_seconds() / 86400 if isinstance(p, datetime) else None


def _is_known(job: dict, known: dict) -> bool:
    """Saved before by this profile, and not re-posted since (a newer posting date makes it new again)."""
    if job["job_id"] not in known:
        return False
    before, now_posted = known[job["job_id"]], job.get("posted_at")
    if isinstance(before, datetime) and isinstance(now_posted, datetime):
        return aware(now_posted) <= aware(before)
    return True


def _scrape_role_pages(
    page: Page,
    slug: str,
    max_pages: int = 3,
    location_slug: str = "",
    keep: Callable[[dict], tuple[bool, str]] | None = None,
    seen_ids: set | None = None,
    stats: dict | None = None,
    max_age_days: int = 0,
    known: dict | None = None,
) -> list[dict]:
    """
    Scrape multiple pages of a role listing.
    max_age_days: drop listings posted longer ago (0 = any age; a listing without a date is kept).
    known: {job_id: posted_at} this profile already saved: skipped, and a page with nothing new and recent ends
    this feed.
    Supports global worldwide feed (/role/r/<slug>) as well as remote-specific feed (/role/l/remote/<slug>).

    keep(job) -> (ok, reason): the profile's broad role check, applied WHILE scraping. A Wellfound page also
    lists the startups' other openings (sales, design…): those are dropped here. Every page is still read:
    saving a few extra jobs is fine, missing one of yours is not.
    """
    all_jobs: list[dict] = []
    seen_ids = set() if seen_ids is None else seen_ids
    stats = _new_stats() if stats is None else stats
    known = known or {}
    now = datetime.now(UTC)

    loc = (location_slug or "").strip().lower()

    # Determine URL prefixes based on location preference
    url_prefixes = []
    if loc in ("", "worldwide", "global", "all"):
        # Worldwide: scrape global feed (which includes worldwide & remote)
        url_prefixes.append(f"{WELLFOUND_BASE}/role/r/{slug}")
        # Also the remote-specific route, unless it came back empty twice this run (and never had a job): the
        # worldwide feed already lists remote jobs, so an empty extra feed is only a wasted page per role.
        if not (stats.get("remote_empty", 0) >= 2 and not stats.get("remote_found")):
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
                if pg == 1 and "/role/l/remote/" in base_url and loc in ("", "worldwide", "global", "all"):
                    stats["remote_found" if jobs else "remote_empty"] = stats.get(
                        "remote_found" if jobs else "remote_empty", 0) + 1
                    if not jobs and stats["remote_empty"] == 2 and not stats.get("remote_found"):
                        log.info("[WF Scraper]   The remote feed is empty again: the worldwide feed (which lists "
                                 "remote jobs too) is read alone for the other roles")
                new  = [j for j in jobs if j["job_id"] not in seen_ids]
                seen_ids.update(j["job_id"] for j in new)
                stats["pages"] += 1
                stats["listings"] += len(new)
                stats["dated"] += sum(1 for j in new if j.get("posted_at"))
                old = [j for j in new if max_age_days and (_age_days(j, now) or 0) > max_age_days]
                saved = [j for j in new if j not in old and _is_known(j, known)]
                todo = [j for j in new if j not in old and j not in saved]
                stats["old"] += len(old)
                stats["known"] += len(saved)
                kept = []
                for j in todo:
                    j["role_slug"] = slug
                    _fill_experience(j)
                    ok, reason = keep(j) if keep else (True, "")
                    if ok:
                        kept.append(j)
                    else:
                        stats["skipped"][reason] += 1
                stats["kept"] += len(kept)
                all_jobs.extend(kept)
                skipped_txt = ", ".join(t for t in (
                    f"{len(old)} older than {_window(max_age_days)}" if old else "",
                    f"{len(saved)} already saved" if saved else "") if t)
                log.info(f"[WF Scraper]   → {len(new)} listings on page {pg}"
                         + (f" ({skipped_txt})" if skipped_txt else "")
                         + (f", {len(kept)} new for your profile" if keep else f", {len(kept)} new")
                         + f" ({len(all_jobs)} kept)")

                # An empty page = no more pages. A page of jobs already seen in this run (on another role page
                # or the worldwide feed) is NOT the end: later pages can still hold new ones, so keep going.
                if not jobs:
                    break
                # Listings, but none both new and recent: the rest of this feed is old or already saved. Old ones
                # end it at once; a page of saved ones gets one more page (the order isn't by date).
                if new and not todo and (old or pg >= 2):
                    stats["stopped_early"] += 1
                    log.info("[WF Scraper]   ⏭️  Nothing new and recent on this page: next feed")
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
    max_age_days: int = 0,
    known: dict | None = None,
) -> list[dict]:
    """
    Scrape Wellfound jobs for all given role slugs (only the latest: see max_age_days / known in _scrape_role_pages).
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
                                       keep=keep, seen_ids=seen_ids, stats=stats, max_age_days=max_age_days,
                                       known=known)
        all_jobs.extend(jobs)

        status = "📌" if jobs else "⚠️ "
        log.info(f"[WF Scraper] {status} {len(jobs)} {'matching' if keep else 'unique'} jobs added from '{slug}'")
        time.sleep(random.uniform(2, 3))

    if keep:
        log.info(f"\n[WF Scraper] Total: {len(all_jobs)} jobs for your profile, from {stats['listings']} listings "
              f"on {stats['pages']} pages across {len(role_slugs)} roles")
    else:
        log.info(f"\n[WF Scraper] Total: {len(all_jobs)} jobs across {len(role_slugs)} roles")
    if stats["old"] or stats["known"]:
        log.info(f"[WF Scraper] 🆕 Latest only: {stats['old']} listings older than {_window(max_age_days)} and "
                 f"{stats['known']} already saved were skipped; {stats['stopped_early']} feeds stopped early "
                 "(WF_MAX_JOB_AGE_DAYS or --latest; --rescrape reads everything again)")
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
