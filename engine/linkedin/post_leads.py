"""
engine/linkedin/post_leads.py
Extract structured job-post details (job title, poster, experience, location,
phones, emails, and filtered apply links) from scraped LinkedIn hiring posts,
print them cleanly, and export them to CSV.
"""

from __future__ import annotations

import csv
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from engine.ai.relevance_filter import extract_required_experience
from engine.applylinks.links import links_from_post
from engine.core.log import get_logger
from engine.core.paths import data_path
from engine.core.text import extract_emails
from engine.linkedin.incremental import content_hash

log = get_logger(__name__)

# Phone numbers: optional +country code, 9-15 digits total with optional separators
_PHONE_CANDIDATE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.\-]?)?(?:\(?\d{2,5}\)?[\s.\-]?){2,4}\d{2,5}(?!\w)"
)
_PHONE_LABEL_RE = re.compile(
    r"(?:phone|mobile|mob|contact|call|whatsapp|wa|reach(?:\s+out)?(?:\s+at)?|tel)\s*[:\-]?\s*$",
    re.I,
)
_YEAR_RANGE_RE = re.compile(r"^(?:19|20)\d{2}[\s\-–]+(?:19|20)\d{2}$")
_EXP_PLUS_RE = re.compile(r"(?:min(?:imum)?\s*)?\d+\s*\+\s*(?:years?|yrs?|yr|yoe)\b", re.I)
_URL_STRIP_RE = re.compile(r"https?://\S+|www\.\S+", re.I)

_TITLE_LINE_RE = re.compile(
    r"^(?:role|position|job\s*title|title|hiring\s*for|looking\s*for|opening(?:s)?\s*(?:for)?)\s*[:\-–]\s*(.+)$",
    re.I | re.M,
)
_HIRING_PHRASE_RE = re.compile(
    r"\b(?:we(?:'re|\s+are)\s+hiring|hiring\s+(?:for|a|an)|looking\s+for\s+(?:a|an)|"
    r"open\s+position\s*(?:for)?|job\s+opening\s*(?:for)?)\s+([A-Za-z0-9/+&.,\- ]{3,70})",
    re.I,
)

_LOC_LINE_RE = re.compile(
    r"^(?:location|work\s*mode|workplace|city|based\s+in)\s*[:\-–]\s*(.+)$",
    re.I | re.M,
)
_KNOWN_LOCATIONS = (
    "Remote", "Hybrid", "On-site", "Onsite", "Work from home",
    "Bengaluru", "Bangalore", "Hyderabad", "Pune", "Mumbai", "Chennai",
    "Gurugram", "Gurgaon", "Noida", "Delhi", "NCR", "Kolkata", "Ahmedabad",
    "India", "USA", "United States", "UK", "United Kingdom", "Canada",
    "Europe", "Germany", "Singapore", "Dubai", "UAE", "Worldwide", "Global",
)
_KNOWN_LOC_RE = re.compile(
    r"\b(" + "|".join(re.escape(loc) for loc in _KNOWN_LOCATIONS) + r")\b",
    re.I,
)

CSV_COLUMNS = [
    "job_title",
    "poster_name",
    "company",
    "experience_required",
    "location",
    "emails",
    "phones",
    "job_links",
    "link_kinds",
    "post_url",
    "poster_profile_url",
    "scraped_at",
]


def extract_phones(text: str) -> list[str]:
    """Extract unique phone numbers from text while ignoring URLs, year ranges, and IDs."""
    if not text:
        return []

    clean_text = _URL_STRIP_RE.sub(" ", text)
    phones: list[str] = []
    seen_digits: set[str] = set()

    for m in _PHONE_CANDIDATE_RE.finditer(clean_text):
        raw = m.group(0).strip(" .-\t\r\n")
        if not raw or _YEAR_RANGE_RE.match(raw):
            continue

        digits = re.sub(r"\D", "", raw)
        # Standard phone numbers have 10-15 digits (or 8-9 if explicitly prefixed with + or phone label)
        prefix = clean_text[max(0, m.start() - 25) : m.start()]
        has_label = bool(_PHONE_LABEL_RE.search(prefix)) or raw.startswith("+")
        min_digits = 8 if has_label else 10
        if not (min_digits <= len(digits) <= 15):
            continue
        # Reject repeated identical digits like 0000000000
        if len(set(digits)) <= 2:
            continue

        canon = digits[-10:] if len(digits) >= 10 else digits
        if canon in seen_digits:
            continue
        seen_digits.add(canon)
        phones.append(re.sub(r"\s+", " ", raw))

    return phones


def extract_job_title(text: str) -> str:
    """Extract a concise job post title/name from LinkedIn post text."""
    if not text:
        return "Hiring Post"

    m = _TITLE_LINE_RE.search(text)
    if m:
        title = re.split(r"[|\n\r]", m.group(1))[0].strip(" .:-•")
        if 3 <= len(title) <= 80:
            return title

    m2 = _HIRING_PHRASE_RE.search(text)
    if m2:
        raw = re.split(r"[.\n\r|!]|(?:\s+(?:in|at|with|who|for|having|experience|location)\b)", m2.group(1), maxsplit=1)[0]
        title = raw.strip(" .:-•,")
        if 3 <= len(title) <= 80:
            return title

    for line in text.splitlines():
        clean = re.sub(r"#\w+", "", line).strip(" .:-•🚀🔥✨💼📌")
        if len(clean) >= 6 and not clean.lower().startswith(("http", "www.")):
            return clean[:77] + "..." if len(clean) > 80 else clean

    return "Hiring Post"


def extract_experience_text(text: str) -> str:
    """Format extracted experience requirement from post text."""
    if not text:
        return ""
    info = extract_required_experience(text)
    min_y = info.get("min_years")
    max_y = info.get("max_years")
    if info.get("is_fresher"):
        return "Fresher (0-1 yrs)"
    if min_y is None:
        return ""
    min_s = str(int(min_y)) if float(min_y).is_integer() else str(min_y)
    if max_y is not None and max_y != min_y:
        max_s = str(int(max_y)) if float(max_y).is_integer() else str(max_y)
        return f"{min_s}-{max_s} yrs"
    return f"{min_s}+ yrs" if _EXP_PLUS_RE.search(text) else f"{min_s} yrs"


def extract_location(text: str) -> str:
    """Extract location / work-mode hints from post text."""
    if not text:
        return ""
    m = _LOC_LINE_RE.search(text)
    if m:
        loc = re.split(r"[\n\r|]", m.group(1))[0].strip(" .:-•")
        if 2 <= len(loc) <= 60:
            return loc

    found: list[str] = []
    seen: set[str] = set()
    for match in _KNOWN_LOC_RE.finditer(text):
        token = match.group(1)
        low = token.lower()
        if low == "work from home":
            norm = "Remote"
        elif low == "onsite":
            norm = "On-site"
        else:
            norm = token.title() if token.islower() else token
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            found.append(norm)
    return ", ".join(found[:4])


def build_post_lead(post: dict, emails: list[str] | None = None) -> dict:
    """Build a structured lead dictionary from a scraped LinkedIn post."""
    text = post.get("post_text") or ""
    link_records = links_from_post(post)
    found_emails = list(emails) if emails is not None else extract_emails(text)
    phones = extract_phones(text)

    return {
        "job_title": extract_job_title(text),
        "poster_name": (post.get("poster_name") or "Recruiter").strip(),
        "poster_profile_url": (post.get("poster_profile_url") or "").strip(),
        "company": (post.get("company") or "").strip(),
        "experience_required": extract_experience_text(text),
        "location": extract_location(text),
        "emails": found_emails,
        "phones": phones,
        "apply_links": link_records,
        "job_links": [r["url"] for r in link_records],
        "link_kinds": [f"{r['kind']} ({r['ats']})" if r.get("ats") else r["kind"] for r in link_records],
        "post_url": (post.get("post_url") or "").strip(),
        "search_query": (post.get("search_query") or "").strip(),
        "content_hash": content_hash(text),
        "scraped_at": datetime.now(UTC).isoformat(),
    }


def leads_csv_path(profile: str = "default") -> Path:
    suffix = "" if profile in ("", "default") else f"_{profile}"
    return Path(data_path("exports", f"linkedin_leads{suffix}.csv"))


def _lead_key(row: dict) -> str:
    url = (row.get("post_url") or "").strip()
    if url:
        return f"url:{url}"
    return f"meta:{row.get('job_title', '')}|{row.get('poster_name', '')}|{row.get('emails', '')}|{row.get('phones', '')}"


def export_leads_csv(leads: list[dict], path: Path) -> Path:
    """Save/merge structured LinkedIn leads to a CSV file (deduplicated). Called after every search, so a run that
    stops early keeps its leads. Written to a temporary file first and then swapped in: a stop in the middle of a
    write never leaves a half-written file. OSError (e.g. the file is open in Excel on Windows) goes to the caller."""
    path.parent.mkdir(parents=True, exist_ok=True)
    merged: dict[str, dict[str, str]] = {}

    if path.is_file():
        try:
            with open(path, newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    merged[_lead_key(row)] = row
        except Exception:
            pass

    for lead in leads:
        row = {
            "job_title": lead.get("job_title", ""),
            "poster_name": lead.get("poster_name", ""),
            "company": lead.get("company", ""),
            "experience_required": lead.get("experience_required", ""),
            "location": lead.get("location", ""),
            "emails": ", ".join(lead.get("emails") or []),
            "phones": ", ".join(lead.get("phones") or []),
            "job_links": " | ".join(lead.get("job_links") or []),
            "link_kinds": ", ".join(lead.get("link_kinds") or []),
            "post_url": lead.get("post_url", ""),
            "poster_profile_url": lead.get("poster_profile_url", ""),
            "scraped_at": str(lead.get("scraped_at") or "")[:19],
        }
        merged[_lead_key(row)] = row

    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(merged.values())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass

    return path


def log_post_leads(leads: list[dict], csv_path: Path | None = None) -> None:
    """Print extracted job post details (title, poster, exp, location, phone, email, links)."""
    if not leads:
        log.info("[Leads] ℹ️  No relevant job leads collected in this scrape.")
        return

    log.info(f"\n[Leads] 📋 {len(leads)} Relevant Job Post(s) Collected:")
    for idx, lead in enumerate(leads, 1):
        company = f" ({lead['company']})" if lead.get("company") else ""
        exp = lead.get("experience_required") or "Not specified"
        loc = lead.get("location") or "Not specified"
        emails = ", ".join(lead.get("emails") or []) or "—"
        phones = ", ".join(lead.get("phones") or []) or "—"

        log.info(f"  [{idx}] {lead.get('job_title', 'Hiring Post')}")
        log.info(f"      👤 Posted by : {lead.get('poster_name', 'Recruiter')}{company}")
        log.info(f"      🧭 Details   : Exp: {exp} | Location: {loc}")
        log.info(f"      📧 Email(s)  : {emails}")
        log.info(f"      📞 Phone(s)  : {phones}")

        apply_links = lead.get("apply_links") or []
        if apply_links:
            for link in apply_links:
                kind = f"{link['kind']} ({link['ats']})" if link.get("ats") else link["kind"]
                log.info(f"      🔗 Job Link  : [{kind}] {link['url']}")
        if lead.get("post_url"):
            log.info(f"      📰 Post Link : {lead['post_url']}")

    if csv_path is not None:
        log.info(f"[Leads] 💾 Saved {len(leads)} lead(s) to CSV: {csv_path}")
