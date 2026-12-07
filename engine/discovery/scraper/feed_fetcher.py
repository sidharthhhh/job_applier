"""
engine/discovery/scraper/feed_fetcher.py
Fetches worldwide remote, contract, and freelance jobs from public APIs, for any field.
Nothing about a field is built in: Himalayas searches the profile's own search terms, and the boards with
categories (Remotive, Jobicy, RemoteOK, WeWorkRemotely) use the categories the profile chose in
RR_BOARD_CATEGORIES, or else one general request each. Working Nomads, Arbeitnow and HN "Who is hiring?"
always give their latest listings. The Remote Radar filter then keeps only the profile's own titles.
"""

import hashlib
import html
import re
import xml.etree.ElementTree as ET
from datetime import UTC
from urllib.parse import quote

import requests

from engine.core.log import get_logger
from engine.core.text import extract_emails as _extract_emails
from engine.core.text import parse_experience as _parse_experience

log = get_logger(__name__)

HEADERS = {"User-Agent": "JobRadar/1.0"}

# Search terms for boards that support keyword search (set per run from the profile / --k8s)
SEARCH_KEYWORDS: list[str] = []
# Board categories chosen by the profile (RR_BOARD_CATEGORIES), e.g. {"remotive": ["customer-support"]};
# a board without any gets one general request (its latest listings in every field)
BOARD_CATEGORIES: dict[str, list[str]] = {}

# Indicators that a role is open to a candidate in India / Worldwide
GLOBAL_ACCEPT_TERMS = (
    "worldwide", "anywhere", "global", "everywhere", "remote anywhere",
    "100% remote", "india", "apac", "asia", "international", "all countries",
)

# Regions that exclude India when not paired with a GLOBAL_ACCEPT_TERM
RESTRICTED_REGIONS = (
    "usa only", "us only", "u.s. only", "united states", "us-only", "north america",
    "canada", "uk only", "united kingdom", "europe", "eu only", "emea", "latam",
    "latin america", "americas", "germany", "france", "australia", "philippines",
    "mexico", "brazil", "argentina", "colombia", "poland", "spain", "netherlands",
    "est only", "pst only", "cet only", "in person", "on-site", "onsite", "(eu)",
)

IGNORED_EMAIL_PREFIXES = (
    "privacy@", "security@", "securityreporting@", "legal@", "abuse@",
    "noreply@", "no-reply@", "donotreply@", "support@", "dmca@", "compliance@",
)


def _clean_html(raw: str) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>|</div>|</li>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _normalize_job_type(raw_type: str, text: str = "") -> str:
    t = f"{raw_type} {text[:300]}".lower()
    if "freelance" in t:
        return "freelance"
    if "contract" in t or "contractor" in t or "b2b" in t:
        return "contract"
    if "part_time" in t or "part-time" in t or "part time" in t:
        return "part_time"
    if "intern" in t:
        return "internship"
    return "full_time"


def is_globally_eligible(location_str: str, desc_text: str = "") -> bool:
    """Return True if role allows Worldwide / Anywhere / India / APAC applicants."""
    loc_low = (location_str or "").strip().lower()
    desc_head = (desc_text or "")[:800].lower()

    if any(ok in loc_low for ok in GLOBAL_ACCEPT_TERMS):
        return True
    if loc_low and any(r in loc_low for r in RESTRICTED_REGIONS):
        return False
    # Exact country/region codes like "USA", "US", "UK", "EEA"
    if re.search(r"\b(?:usa|us|u\.s\.|uk|eea)\b", loc_low):
        return False

    # Check description opening for strict residency blockers
    return not re.search(
        r"\b(?:us citizens? only|must reside in the (?:us|u\.s\.|united states|uk|canada|eu)|"
        r"work authorized in the (?:us|u\.s\.|united states) without sponsorship|"
        r"only hiring in (?:the )?(?:us|united states|uk|canada|europe))\b",
        desc_head,
    )


def _make_record(
    job_id: str,
    source: str,
    title: str,
    company: str,
    job_type: str,
    location: str,
    desc: str,
    apply_url: str,
    salary: str = "",
    posted_at: str = "",
) -> dict:
    clean_desc = _clean_html(desc)
    min_exp, max_exp = _parse_experience(f"{title}\n{clean_desc}")
    emails = [
        em for em in _extract_emails(clean_desc)
        if not em.startswith(IGNORED_EMAIL_PREFIXES)
    ]
    return {
        "job_id":      job_id,
        "source":      source,
        "title":       title.strip(),
        "company":     (company or "Startup").strip(),
        "job_type":    _normalize_job_type(job_type, clean_desc),
        "location":    (location or "Worldwide").strip(),
        "description": clean_desc,
        "apply_url":   (apply_url or "").strip(),
        "salary":      (salary or "").strip(),
        "posted_at":   str(posted_at or ""),
        "min_exp":     float(min_exp),
        "max_exp":     float(max_exp),
        "emails":      emails,
        "eligible":    is_globally_eligible(location, clean_desc),
    }


def _epoch_to_iso(val) -> str:
    """Himalayas returns pubDate as a Unix timestamp; make it a readable UTC date."""
    try:
        from datetime import datetime
        return datetime.fromtimestamp(int(val), tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OverflowError, OSError):
        return str(val or "")


def fetch_himalayas() -> list[dict]:
    jobs = []
    seen = set()
    # NOTE: Himalayas search uses `q=` (`keyword=` is silently ignored) and pages with `page=` (`offset=` is
    # ignored, so it returned page 1 twice). Max 20 per page.
    endpoints = ["https://himalayas.app/jobs/api?limit=20"]
    for kw in SEARCH_KEYWORDS:
        for page in (1, 2):
            endpoints.append(f"https://himalayas.app/jobs/api/search?q={quote(kw)}&limit=20&page={page}")
    for url in endpoints:
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                continue
            for item in r.json().get("jobs", []):
                guid = str(item.get("guid") or item.get("applicationLink") or item.get("title") or "")
                jid = f"himalayas_{hashlib.md5(guid.encode('utf-8', 'ignore')).hexdigest()[:12]}"
                if jid in seen:
                    continue
                seen.add(jid)
                locs = item.get("locationRestrictions") or []
                loc_str = ", ".join(locs) if isinstance(locs, list) and locs else "Worldwide"
                sal_min, sal_max = item.get("minSalary"), item.get("maxSalary")
                sal = f"{sal_min}-{sal_max} {item.get('currency', '')}".strip() if sal_min else ""
                rec = _make_record(
                    job_id=jid,
                    source="Himalayas",
                    title=item.get("title", ""),
                    company=item.get("companyName", ""),
                    job_type=item.get("employmentType", ""),
                    location=loc_str,
                    desc=item.get("description") or item.get("excerpt") or "",
                    apply_url=item.get("applicationLink") or item.get("guid") or "",
                    salary=sal,
                    posted_at=_epoch_to_iso(item.get("pubDate", "")),
                )
                # Himalayas gives an exact country list: eligible only if worldwide or India is listed
                if isinstance(locs, list) and locs:
                    rec["eligible"] = any(str(x).strip().lower() == "india" for x in locs)
                    if rec["eligible"]:
                        rec["location"] = "India" if len(locs) == 1 else f"India + {len(locs) - 1} countries"
                jobs.append(rec)
        except Exception as e:
            log.info(f"[RR Fetch] Himalayas error: {e}")
    return jobs


def fetch_remotive() -> list[dict]:
    jobs = []
    seen = set()
    urls = [f"https://remotive.com/api/remote-jobs?category={quote(c)}&limit=50"
            for c in BOARD_CATEGORIES.get("remotive", [])] or ["https://remotive.com/api/remote-jobs?limit=50"]
    for url in urls:
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                continue
            for item in r.json().get("jobs", []):
                jid = f"remotive_{item.get('id')}"
                if jid in seen:
                    continue
                seen.add(jid)
                jobs.append(_make_record(
                    job_id=jid,
                    source="Remotive",
                    title=item.get("title", ""),
                    company=item.get("company_name", ""),
                    job_type=item.get("job_type", ""),
                    location=item.get("candidate_required_location", "Worldwide"),
                    desc=item.get("description", ""),
                    apply_url=item.get("url", ""),
                    salary=item.get("salary", ""),
                    posted_at=item.get("publication_date", ""),
                ))
        except Exception as e:
            log.info(f"[RR Fetch] Remotive error: {e}")
    return jobs


def fetch_jobicy() -> list[dict]:
    jobs = []
    seen = set()
    base = "https://jobicy.com/api/v2/remote-jobs?count=50"
    urls = ([f"{base}&industry={quote(i)}" for i in BOARD_CATEGORIES.get("jobicy-industry", [])]
            + [f"{base}&tag={quote(t)}" for t in BOARD_CATEGORIES.get("jobicy", [])]) or [base]
    for url in urls:
      try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for item in r.json().get("jobs", []):
                if item.get("id") in seen:
                    continue
                seen.add(item.get("id"))
                jtype = item.get("jobType", "")
                if isinstance(jtype, list):
                    jtype = ", ".join(str(x) for x in jtype)
                jobs.append(_make_record(
                    job_id=f"jobicy_{item.get('id')}",
                    source="Jobicy",
                    title=item.get("jobTitle", ""),
                    company=item.get("companyName", ""),
                    job_type=str(jtype),
                    location=item.get("jobGeo", "Worldwide"),
                    desc=item.get("jobDescription") or item.get("jobExcerpt") or "",
                    apply_url=item.get("url", ""),
                    posted_at=item.get("pubDate", ""),
                ))
      except Exception as e:
        log.info(f"[RR Fetch] Jobicy error: {e}")
    return jobs


def fetch_remoteok() -> list[dict]:
    jobs = []
    seen = set()
    urls = [f"https://remoteok.com/api?tag={quote(t)}"
            for t in BOARD_CATEGORIES.get("remoteok", [])] or ["https://remoteok.com/api"]
    for url in urls:
      try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            data = r.json()
            for item in data[1:] if isinstance(data, list) else []:
                if item.get("id") in seen:
                    continue
                seen.add(item.get("id"))
                tags = " ".join(item.get("tags") or [])
                sal = ""
                if item.get("salary_min"):
                    sal = f"${item.get('salary_min')}-${item.get('salary_max', '')}"
                jobs.append(_make_record(
                    job_id=f"remoteok_{item.get('id')}",
                    source="RemoteOK",
                    title=item.get("position", ""),
                    company=item.get("company", ""),
                    job_type=tags,
                    location=item.get("location") or "Worldwide",
                    desc=f"{tags}\n{item.get('description', '')}",
                    apply_url=item.get("apply_url") or item.get("url") or "",
                    salary=sal,
                    posted_at=item.get("date", ""),
                ))
      except Exception as e:
        log.info(f"[RR Fetch] RemoteOK error: {e}")
    return jobs


def fetch_hn_hiring() -> list[dict]:
    jobs: list[dict] = []
    try:
        r = requests.get(
            "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5",
            headers=HEADERS,
            timeout=15,
        )
        if r.status_code != 200:
            return jobs
        hits = r.json().get("hits", [])
        story_id = next((h.get("objectID") for h in hits if "who is hiring" in (h.get("title") or "").lower()), None)
        if not story_id:
            return jobs

        item_resp = requests.get(f"https://hn.algolia.com/api/v1/items/{story_id}", headers=HEADERS, timeout=20)
        if item_resp.status_code != 200:
            return jobs

        for child in item_resp.json().get("children", []):
            raw_text = child.get("text") or ""
            clean_text = _clean_html(raw_text)
            if not clean_text or len(clean_text) < 40:
                continue
            low_head = clean_text[:160].lower()
            # Skip job-seeker self-intro posts inside the thread
            if any(low_head.startswith(p) for p in ("i'm ", "i am ", "hi, i'm", "hello, i'm", "hi! i'm", "my name is ")):
                continue
            first_line = clean_text.splitlines()[0]
            # Strip embedded URLs / salary from title cleanly
            parts = [p.strip() for p in first_line.split("|") if p.strip()]
            company = parts[0][:60] if parts else "HN Startup"
            raw_title = parts[1] if len(parts) > 1 else first_line
            title = re.split(r"https?://|\$|£", raw_title)[0].strip(" -·|")[:90] or raw_title[:90]
            has_remote = "remote" in first_line.lower() or "remote" in clean_text[:300].lower()
            loc = next(
                (p for p in parts[1:] if any(k in p.lower() for k in ("remote", "india", "worldwide", "anywhere", "us", "eu", "uk"))),
                "Remote" if has_remote else "Onsite",
            )
            if not has_remote and "india" not in clean_text[:300].lower():
                loc = "Onsite (US/EU)"
            cid = child.get("id")
            url_match = re.search(r"https?://[^\s<>\"']+", clean_text)
            apply_url = url_match.group(0) if url_match else f"https://news.ycombinator.com/item?id={cid}"
            jobs.append(_make_record(
                job_id=f"hn_{cid}",
                source="HN Hiring",
                title=title,
                company=company,
                job_type=first_line,
                location=loc,
                desc=clean_text,
                apply_url=apply_url,
                posted_at=child.get("created_at", ""),
            ))
    except Exception as e:
        log.info(f"[RR Fetch] HN Hiring error: {e}")
    return jobs


def fetch_weworkremotely() -> list[dict]:
    """Fetch listings from We Work Remotely RSS: the profile's category feeds, or the all-jobs feed."""
    jobs: list[dict] = []
    seen = set()
    urls = [f"https://weworkremotely.com/categories/{quote(feed)}.rss"
            for feed in BOARD_CATEGORIES.get("wwr", [])] or ["https://weworkremotely.com/remote-jobs.rss"]
    for url in urls:
      try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        for item in root.findall("./channel/item")[:120]:
            if (item.findtext("link") or "") in seen:
                continue
            seen.add(item.findtext("link") or "")
            raw_title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc_raw = item.findtext("description") or ""
            region = (item.findtext("region") or "").strip() or "Anywhere"
            jtype = (item.findtext("type") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            # WWR titles are formatted "Company: Role Title"
            if ":" in raw_title:
                company, title = [p.strip() for p in raw_title.split(":", 1)]
            else:
                company, title = "WeWorkRemotely", raw_title
            jid = hashlib.md5((link or raw_title).encode()).hexdigest()[:14]
            jobs.append(_make_record(
                job_id=f"wwr_{jid}",
                source="WeWorkRemotely",
                title=title,
                company=company,
                job_type=f"{jtype} {raw_title}",
                location=region,
                desc=desc_raw,
                apply_url=link,
                posted_at=pub_date,
            ))
      except Exception as e:
        log.info(f"[RR Fetch] WeWorkRemotely error: {e}")
    return jobs


def fetch_workingnomads() -> list[dict]:
    """Fetch curated global remote & contract jobs from Working Nomads API."""
    jobs: list[dict] = []
    try:
        r = requests.get(
            "https://www.workingnomads.com/api/exposed_jobs/",
            headers=HEADERS,
            timeout=20,
        )
        r.raise_for_status()
        for j in (r.json() or [])[:120]:
            url = (j.get("url") or "").strip()
            jid = hashlib.md5((url or j.get("title", "")).encode()).hexdigest()[:14]
            jobs.append(_make_record(
                job_id=f"wn_{jid}",
                source="WorkingNomads",
                title=(j.get("title") or "").strip(),
                company=(j.get("company_name") or "").strip(),
                job_type=j.get("category_name") or "",
                location=(j.get("location") or "").strip() or "Anywhere",
                desc=j.get("description") or "",
                apply_url=url,
                posted_at=j.get("pub_date", ""),
            ))
    except Exception as e:
        log.info(f"[RR Fetch] WorkingNomads error: {e}")
    return jobs


def fetch_arbeitnow() -> list[dict]:
    """Fetch remote & contract tech jobs from Arbeitnow public API."""
    jobs: list[dict] = []
    try:
        r = requests.get(
            "https://www.arbeitnow.com/api/job-board-api",
            headers=HEADERS,
            timeout=20,
        )
        r.raise_for_status()
        for j in (r.json().get("data") or []):
            if not j.get("remote"):
                continue
            slug = str(j.get("slug") or "")
            url = (j.get("url") or "").strip()
            jid = slug or hashlib.md5((url or j.get("title", "")).encode()).hexdigest()[:14]
            jtypes = " ".join(j.get("job_types") or [])
            jobs.append(_make_record(
                job_id=f"arb_{jid[:24]}",
                source="Arbeitnow",
                title=(j.get("title") or "").strip(),
                company=(j.get("company_name") or "").strip(),
                job_type=jtypes,
                location=(j.get("location") or "").strip() or "Remote",
                desc=j.get("description") or "",
                apply_url=url,
                posted_at=str(j.get("created_at", "")),
            ))
    except Exception as e:
        log.info(f"[RR Fetch] Arbeitnow error: {e}")
    return jobs


FETCHERS = {
    "himalayas":      fetch_himalayas,
    "remotive":       fetch_remotive,
    "jobicy":         fetch_jobicy,
    "remoteok":       fetch_remoteok,
    "hn_hiring":      fetch_hn_hiring,
    "weworkremotely": fetch_weworkremotely,
    "workingnomads":  fetch_workingnomads,
    "arbeitnow":      fetch_arbeitnow,
}


def fetch_all_remote_feeds(sources: list[str], keywords: list[str] | None = None,
                           categories: dict[str, list[str]] | None = None) -> list[dict]:
    """
    Latest listings from each board in `sources`. `keywords` are the search terms (Himalayas);
    `categories` the board categories per board (see BOARD_CATEGORIES). Both come from the profile.
    """
    global SEARCH_KEYWORDS, BOARD_CATEGORIES
    SEARCH_KEYWORDS = [k for k in (keywords or []) if k.strip()]
    BOARD_CATEGORIES = {board: list(values) for board, values in (categories or {}).items()}
    all_jobs: list[dict] = []
    for src in sources:
        fn = FETCHERS.get(src.lower().strip())
        if not fn:
            continue
        batch = fn()
        log.info(f"[RR Fetch] {src:12s} → {len(batch)} listings")
        all_jobs.extend(batch)
    return all_jobs
