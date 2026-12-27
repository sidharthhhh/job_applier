"""
personal/naukri/scraper/job_scraper.py
Scrapes job listings from Naukri.com using Playwright.
Extracts job metadata, experience requirements, salary, and application links.
"""

import random
import re
import sys
import time
import urllib.parse
from datetime import UTC, datetime, timedelta

from playwright.sync_api import Page

from engine.core.log import get_logger
from personal.naukri.recency import DEFAULT_SORT, SORT_PARAM, posted_age_hours

log = get_logger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _extract_exp_range(exp_text: str) -> tuple[float, float]:
    """Parse experience strings like '1-3 Yrs', '0-2 Yrs', '2 Yrs' into (min_exp, max_exp)."""
    if not exp_text:
        return 0.0, 99.0
    matches = re.findall(r"(\d+(?:\.\d+)?)", exp_text)
    if len(matches) >= 2:
        return float(matches[0]), float(matches[1])
    elif len(matches) == 1:
        val = float(matches[0])
        return val, val
    return 0.0, 99.0


def _build_search_url(
    keyword: str,
    location: str = "",
    page_num: int = 1,
    max_exp: float = 3.0,
    freshness_days: int = 15,
    sort: str = DEFAULT_SORT,
) -> str:
    """Build canonical Naukri search URL with experience, freshness, location and sort (latest = by date)."""
    kw_slug = re.sub(r"[^a-zA-Z0-9]+", "-", keyword.strip().lower()).strip("-")
    loc_slug = re.sub(r"[^a-zA-Z0-9]+", "-", location.strip().lower()).strip("-") if location else ""

    remote = loc_slug in ("remote", "wfh", "work-from-home")
    # If location is provided and not global/all (remote: Naukri's work-from-home filter, not a city page)
    if loc_slug and not remote and loc_slug not in ("all", "global", "worldwide"):
        base = f"https://www.naukri.com/{kw_slug}-jobs-in-{loc_slug}"
    else:
        base = f"https://www.naukri.com/{kw_slug}-jobs"

    params = [f"k={urllib.parse.quote(keyword.strip())}"]

    if loc_slug and not remote and loc_slug not in ("all", "global", "worldwide"):
        params.append(f"l={urllib.parse.quote(loc_slug)}")
    if remote:
        params.append("wfhType=2")

    # Experience filter
    if max_exp is not None and max_exp > 0:
        params.append(f"experience={int(max_exp)}")

    # Freshness filter (only if > 0)
    if freshness_days and int(freshness_days) > 0:
        params.append(f"jobAge={int(freshness_days)}")

    # Newest first (Naukri's "Sort by: Date"); relevance keeps Naukri's default ranking, so no parameter
    if sort == "latest":
        params.append(f"sort={SORT_PARAM['latest']}")

    # Pagination
    if page_num > 1:
        params.append(f"pageNo={page_num}")

    return f"{base}?{'&'.join(params)}"


# Naukri's sort control reads "Sort by : Date" / "Sort by : Relevance" on the results page. Only the text nodes
# that say "sort by" (and up to 3 elements above each) are read, never the whole page.
_SORT_LABEL_JS = r"""() => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        if (!/sort\s*by/i.test(n.nodeValue)) continue;
        for (let el = n.parentElement, up = 0; el && up < 3; el = el.parentElement, up++) {
            const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
            const m = t.length < 40 && t.match(/^sort\s*by\s*:?\s*([a-z]+)/i);
            if (m) return m[1];
        }
    }
    return '';
}"""
_DATE_SORT_LABELS = {"date", "freshness", "recent", "newest", "latest"}


def _warn_if_not_sorted_by_date(page: Page) -> bool:
    """Say so when Naukri's results page isn't sorted by date. True once a sort label was found (checked once)."""
    try:
        shown = (page.evaluate(_SORT_LABEL_JS) or "").strip()
    except Exception:
        return False
    if not shown:
        return False            # not rendered yet: look again on the next results page
    if shown.lower() not in _DATE_SORT_LABELS:
        log.warning(f"[Naukri Scraper] ⚠️ Naukri shows 'Sort by: {shown}', not Date: results may not be newest "
                    "first. Applying still goes newest first (from each job's posted date).")
    return True


def scrape_naukri_jobs(
    page: Page,
    keywords: list[str],
    locations: list[str],
    max_target_exp: float = 3.0,
    freshness_days: int = 15,
    max_per_keyword: int = 30,
    pages_per_search: int = 2,
    sort: str = DEFAULT_SORT,
    max_age_hours: float | None = None,
) -> list[dict]:
    """
    Search and scrape jobs on Naukri across keywords and locations (sort=latest: newest jobs first).
    Returns list of parsed job dictionaries; each has posted_at when its "posted" label could be read.
    max_age_hours (--latest): cards whose "posted" label is older are left out; a card without a readable label
    stays (the search itself asks Naukri for the last day only).
    """
    all_jobs = []
    seen_ids = set()
    sort_checked = sort != "latest"

    # If locations is empty or contains empty/all, perform global search
    active_locations = [loc for loc in locations if loc.strip()] if locations else []
    if not active_locations or any(loc.lower() in ("all", "global", "worldwide") for loc in active_locations):
        active_locations = [""]

    for kw in keywords:
        for loc in active_locations:
            loc_label = loc if loc else "Global / Worldwide"
            fresh_label = (f"posted in the last {max_age_hours:g}h" if max_age_hours is not None
                           else f"freshness: {freshness_days}d" if freshness_days > 0 else "all time")
            order = "newest first" if sort == "latest" else "Naukri relevance"
            log.info(f"\n[Naukri Scraper] 🔍 Searching: '{kw}' in [{loc_label}] ({order}, {fresh_label}, "
                     f"exp <= {max_target_exp}y)")

            kw_count = 0  # per keyword+location budget (max_per_keyword)
            for page_no in range(1, pages_per_search + 1):
                if kw_count >= max_per_keyword:
                    log.info(f"[Naukri Scraper]   Reached {max_per_keyword} jobs for '{kw}' — next keyword")
                    break
                url = _build_search_url(
                    keyword=kw,
                    location=loc,
                    page_num=page_no,
                    max_exp=max_target_exp,
                    freshness_days=freshness_days,
                    sort=sort,
                )
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    time.sleep(random.uniform(2.0, 3.0))

                    # Scroll smoothly down to trigger lazy loading of job cards
                    for _ in range(4):
                        page.evaluate("window.scrollBy(0, 800)")
                        time.sleep(0.6)

                    if not sort_checked:          # after the wait + scroll, so the sort control has rendered
                        sort_checked = _warn_if_not_sorted_by_date(page)

                    # Extract all job cards
                    card_elements = page.query_selector_all(
                        ".srp-jobtuple-wrapper, [data-job-id], .cust-job-tuple, article.jobTuple"
                    )

                    if not card_elements:
                        log.info(f"[Naukri Scraper]   No job cards found on page {page_no}")
                        break

                    page_jobs_count = too_old = over_exp = repeats = undated = 0
                    page_ids: set[str] = set()       # Naukri nests elements: one job can match twice on a page
                    for card in card_elements:
                        try:
                            # Extract job_id
                            job_id = card.get_attribute("data-job-id") or ""

                            # Title & link
                            title_el = card.query_selector("a.title, .title, [class*='title']")
                            title = title_el.inner_text().strip() if title_el else ""
                            apply_url = title_el.get_attribute("href") if title_el else ""

                            if not job_id and apply_url:
                                m = re.search(r"-(\d{6,})", apply_url)
                                if m:
                                    job_id = m.group(1)

                            if not job_id:
                                # Fallback hash
                                job_id = str(abs(hash(f"{title}_{apply_url}")))[:10]

                            if job_id in page_ids:
                                continue
                            page_ids.add(job_id)
                            if job_id in seen_ids:
                                repeats += 1            # found earlier in this run (another search or page)
                                continue

                            # Company
                            comp_el = card.query_selector("a.comp-name, .comp-name, [class*='comp-name']")
                            company = comp_el.inner_text().strip() if comp_el else "Unknown"

                            # Experience
                            exp_el = card.query_selector(".exp-wrap, span[class*='exp'], [class*='experience']")
                            exp_text = exp_el.inner_text().strip() if exp_el else "0-3 Yrs"
                            min_exp, max_exp = _extract_exp_range(exp_text)

                            # Location
                            loc_el = card.query_selector(".loc-wrap, span[class*='loc'], [class*='location']")
                            job_location = loc_el.inner_text().strip() if loc_el else loc_label

                            # Salary
                            sal_el = card.query_selector(".sal-wrap, span[class*='sal'], [class*='salary']")
                            salary = sal_el.inner_text().strip() if sal_el else "Not Disclosed"

                            # Job Description snippet & tags
                            desc_el = card.query_selector(".job-desc, [class*='job-desc'], .tags-gt")
                            desc = desc_el.inner_text().strip() if desc_el else ""

                            # Posted Date / Freshness ("Just Now", "3 Days Ago") → when it was posted
                            date_el = card.query_selector(".styles_job-post-day__d20jp, [class*='post-day'], [class*='date']")
                            posted_date = date_el.inner_text().strip() if date_el else "Recent"
                            age_hours = posted_age_hours(posted_date)
                            if max_age_hours is not None and age_hours is not None and age_hours > max_age_hours:
                                too_old += 1            # --latest: posted before the window
                                continue
                            if max_age_hours is not None and age_hours is None:
                                undated += 1            # kept: the search itself asked for the window

                            # Filter by max experience
                            if min_exp > max_target_exp:
                                over_exp += 1
                                continue

                            # Detect if card already shows "Applied" badge on search results page
                            card_applied = card.query_selector(".applied, [class*='applied'], span:has-text('Applied')")
                            is_card_applied = False
                            if card_applied:
                                badge_txt = card_applied.inner_text().strip().lower()
                                if badge_txt in ("applied", "already applied") or "applied on" in badge_txt:
                                    is_card_applied = True

                            job_doc = {
                                "job_id":       job_id,
                                "title":        title,
                                "company":      company,
                                "experience":   exp_text,
                                "min_exp":      min_exp,
                                "max_exp":      max_exp,
                                "location":     job_location,
                                "salary":       salary,
                                "posted_date":  posted_date,
                                "posted_at":    None if age_hours is None
                                                else datetime.now(UTC) - timedelta(hours=age_hours),
                                "description":  desc,
                                "apply_url":    apply_url,
                                "search_query": f"{kw} in {loc_label}",
                                "is_already_applied": is_card_applied,
                            }

                            seen_ids.add(job_id)
                            all_jobs.append(job_doc)
                            page_jobs_count += 1
                            kw_count += 1

                            if kw_count >= max_per_keyword:
                                break
                        except Exception:
                            continue

                    skipped = [f"{too_old} posted more than {max_age_hours:g}h ago" if too_old else "",
                               f"{over_exp} need more than {max_target_exp:g} yrs" if over_exp else "",
                               f"{repeats} already found earlier in this run" if repeats else ""]
                    skipped = [x for x in skipped if x]
                    log.info(f"[Naukri Scraper]   Page {page_no}: extracted {page_jobs_count} matching jobs"
                             + (f" (left out: {', '.join(skipped)})" if skipped else "")
                             + (f" — {undated} with no readable posted date kept" if undated else ""))
                    if undated and undated == len(page_ids) - repeats:
                        log.warning("[Naukri Scraper]   ⚠️  No card on this page showed a posted date: Naukri may have "
                                    "changed its page, so --latest can't check the age (only Naukri's own filter does)")
                    if too_old and not page_jobs_count and sort == "latest":
                        log.info("[Naukri Scraper]   Only older jobs from here on (newest first) — next keyword")
                        break

                    # Check if Next page exists
                    next_btn = page.query_selector("a:has-text('Next'), .styles_btn-secondary__25a_E:has-text('Next')")
                    if not next_btn:
                        break

                except Exception as e:
                    log.info(f"[Naukri Scraper]   Error loading {url}: {e}")
                    break

            time.sleep(random.uniform(2, 4))

    log.info(f"\n[Naukri Scraper] 🎯 Total scraped jobs matching <= {max_target_exp} yrs exp: {len(all_jobs)}")
    return all_jobs
