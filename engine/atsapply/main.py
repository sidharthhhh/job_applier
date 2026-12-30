"""
engine/atsapply/main.py — apply on companies' own career sites (--ats-apply [all|intel|links|naukri]).

Which jobs:
  intel   the open roles Company Intel found on Greenhouse, Lever and Workday boards (e.g. --source mnc)
  links   Greenhouse / Lever links from your saved hiring posts that --apply-links found open and fitting you
  naukri  Naukri's "Apply on company site" jobs (the links listed at the end of a Naukri run): any career site
Each is re-checked for this profile: your job keywords and experience, the role guardrail (your roles or similar
ones; strict for Naukri, so a title must name your role family) and your countries. One job is applied to once,
whatever link it came from.

How: Greenhouse / Lever with their public forms (forms.py), Workday with an account on the company's site
(workday.py), BambooHR (bamboohr.py) and Zoho Recruit (zoho.py) job pages with their own handlers, any other site
step by step (career_site.py). Accounts use CAREER_ACCOUNT_EMAIL with a unique password per
site (accounts.py), and "verify your email" messages are read from your mailbox (inbox.py). A browser window is
visible by default, so a captcha or a question your profile can't answer can be finished by you. A company page
that leads to Workday / Greenhouse / Lever is handed to that platform's handler. Jobs that need you are left
open and brought back one by one after the automatic ones (ATS_HUMAN_LAST), with a sound. For every job not
applied, the page is saved under exports/ats_debug/ (evidence.py; ATS_SAVE_EVIDENCE).
Limits: ATS_MAX_APPLIES_PER_DAY (15), ATS_MAX_PER_COMPANY (2 within 30 days), ATS_MAX_NEW_ACCOUNTS_PER_DAY (10).
--dry-run fills forms without sending and creates no account. --latest [DAYS]: only jobs posted in the last 24 hours
(or DAYS days; a job with no posting date waits for a normal run); a Naukri --latest run passes it on to its
company-site step.

    python main.py --ats-apply naukri --profile you --limit 5 --dry-run
"""

from __future__ import annotations

import csv
import os
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger("ats_apply")

COLLECTION = "ats_applications"
EXPORT_DIR = Path(data_path("exports"))
COMPANY_WINDOW_DAYS = 30
FIELDS = ["when", "status", "company", "title", "location", "board", "via", "message", "missing", "form_url", "job_url",
          "evidence"]
# Big Indian cities, so "Bengaluru" counts as India without the place lookup (the GeoNames copy, when downloaded,
# answers for every other city)
_IN_CITIES = {"bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "navi mumbai", "thane", "chennai", "delhi",
              "new delhi", "gurugram", "gurgaon", "noida", "greater noida", "kolkata", "ahmedabad", "jaipur", "kochi",
              "cochin", "coimbatore", "indore", "chandigarh", "mohali", "trivandrum", "thiruvananthapuram", "nagpur",
              "bhubaneswar", "vadodara", "surat", "lucknow", "mysuru", "mysore", "mangaluru", "visakhapatnam", "goa"}


_TZ_NAMES = {"ist": "Asia/Kolkata", "india": "Asia/Kolkata", "utc+5:30": "Asia/Kolkata", "utc+05:30": "Asia/Kolkata",
             "gmt+5:30": "Asia/Kolkata", "utc": "UTC", "gmt": "UTC", "sgt": "Asia/Singapore", "gst": "Asia/Dubai",
             "bst": "Europe/London", "cet": "Europe/Berlin", "cest": "Europe/Berlin", "est": "America/New_York",
             "edt": "America/New_York", "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles"}


def browser_timezone(value) -> str:
    """A timezone ID the browser accepts, from YOUR_TIMEZONE as people write it ("IST (UTC+5:30)" → Asia/Kolkata)."""
    text = str(value or "").strip()
    whole = re.search(r"\b[A-Z][A-Za-z]+/[A-Z][A-Za-z_]+(?:/[A-Z][A-Za-z_]+)?\b", text)
    if whole:                                       # "Asia/Kolkata", "America/Argentina/Buenos_Aires"
        return whole.group(0)
    for token in re.findall(r"[A-Za-z]{3}[+-]\d{1,2}:\d{2}|[A-Za-z]+", text):
        hit = _TZ_NAMES.get(token.lower())
        if hit:
            return hit
    return "Asia/Kolkata"


# ── Which sites get your data ───────────────────────────────
# Career platforms companies use for their official applications (a site on one of these is the company's own form)
KNOWN_PLATFORMS = ("myworkdayjobs.com", "myworkdaysite.com", "greenhouse.io", "lever.co", "ashbyhq.com",
                   "smartrecruiters.com", "workable.com", "zohorecruit.com", "zohorecruit.in", "zohorecruit.eu", "keka.com",
                   "freshteam.com", "darwinbox.in", "darwinbox.com", "icims.com", "taleo.net", "successfactors.com",
                   "successfactors.eu", "sapsf.com", "sapsf.eu", "oraclecloud.com", "jobvite.com", "recruitee.com",
                   "bamboohr.com", "breezy.hr", "teamtailor.com", "personio.de", "personio.com", "jobdiva.com",
                   "eightfold.ai", "avature.net", "phenompeople.com", "brassring.com", "ultipro.com", "careers-page.com",
                   "turbohire.co", "hire.trakstar.com", "applytojob.com", "rippling-ats.com", "rippling.com")
_GENERIC_WORDS = {"technologies", "technology", "tech", "solutions", "solution", "software", "systems", "services",
                  "consulting", "consultancy", "global", "india", "private", "limited", "pvt", "ltd", "inc", "llc", "llp",
                  "group", "labs", "the", "and", "infotech", "info", "data", "digital", "enterprises", "company", "bpo",
                  "corp", "corporation", "international", "careers", "jobs"}


def _host(url: str) -> str:
    host = urlparse(str(url or "")).netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _on(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains if d)


def site_trust(url: str, company: str, trusted: list[str], skip: list[str]) -> str:
    """skip (ATS_SKIP_DOMAINS) | known (a career platform or ATS_TRUSTED_DOMAINS) | company (the company's own domain:
    the site's name matches the company's) | unknown (a third-party site: you check it first)."""
    from engine.atsapply.inbox import base_domain

    host = _host(url)
    if _on(host, skip):
        return "skip"
    if _on(host, KNOWN_PLATFORMS) or _on(host, trusted):
        return "known"
    label = re.sub(r"[^a-z0-9]", "", base_domain(host).split(".")[0])
    words = [w for w in re.findall(r"[a-z0-9]+", str(company or "").lower()) if w not in _GENERIC_WORDS]
    compact = "".join(re.findall(r"[a-z0-9]+", str(company or "").lower()))
    if label and (any(len(w) >= 4 and w in label for w in words) or (len(label) >= 4 and label in compact)):
        return "company"
    return "unknown"


# ── The browser ─────────────────────────────────────────────
def live_page(context, page):
    """The tab for the next job: `page`, or a new tab when a site (or you) closed it. None when the browser itself
    is gone (you closed the window)."""
    try:
        if page is not None and not page.is_closed():
            return page
        return context.new_page()
    except Exception:
        return None


def close_other_tabs(context, keep) -> None:
    """Close the tabs a career site opened, keeping `keep` (a tab, or several: the next job's and those waiting
    for you)."""
    kept = keep if isinstance(keep, (list, tuple, set)) else [keep]
    for extra in list(getattr(context, "pages", []) or []):
        if not any(extra is k for k in kept):
            try:
                extra.close()
            except Exception:
                pass


def job_tab(context, before: list, page):
    """The tab a job ended on: the newest tab it opened that is still open, else `page`."""
    opened = [t for t in list(getattr(context, "pages", []) or []) if not any(t is b for b in before) and not t.is_closed()]
    return opened[-1] if opened else page


def browser_profile_dir(cfg) -> str:
    """The bot's own browser profile: ATS_BROWSER_PROFILE, else profiles/<profile>/ats_browser (never committed)."""
    from engine.core.config import PROFILES_DIR
    from engine.core.paths import resolve_data_path

    own = str(cfg.setting("ATS_BROWSER_PROFILE", "") or "").strip()
    return resolve_data_path(own) if own else os.path.join(PROFILES_DIR, cfg.PROFILE_NAME or "default", "ats_browser")


def _rel(path: str) -> str:
    try:
        return os.path.relpath(path)
    except ValueError:                          # another drive (Windows)
        return path


def open_browser(pw, profile_dir: str, headless: bool, timezone: str):
    """(context, first page, browser or None). With `profile_dir`: a saved profile, so cookies, career-site logins and
    security checks you passed are kept between runs (the browser BROWSER names, else Chromium).
    A plain browser: nothing changes its fingerprint or hides that it is automated. Without `profile_dir`, or when
    the saved profile can't open (e.g. still open in another window): a fresh browser, as before."""
    from engine.browser.choice import launch_browser, launch_persistent

    if profile_dir:
        base: dict = {"headless": headless, "locale": "en-US"}
        if not headless:
            base.update(no_viewport=True, args=["--start-maximized"])
        last: Exception | None = None
        # the browser you chose (BROWSER), in its own profile folder; India time when your timezone isn't known
        for zone in (timezone, "Asia/Kolkata"):
            try:
                context, label, folder = launch_persistent(pw, profile_dir, tag="[ATS Apply]", timezone_id=zone, **base)
                log.info(f"[ATS Apply] Browser: saved profile ({label}, {_rel(folder)}): passed checks and logins are "
                         "kept between runs")
                return context, (context.pages[0] if context.pages else context.new_page()), None
            except Exception as err:
                last = err
        log.warning(f"[ATS Apply] ⚠️  The saved browser profile could not open ({type(last).__name__}: is it open in "
                    "another window?). Using a fresh browser for this run.")
    browser, _label = launch_browser(pw, tag="[ATS Apply]", headless=headless)
    try:
        context = browser.new_context(locale="en-US", timezone_id=timezone)
    except Exception:                           # a timezone the browser doesn't know: India time
        context = browser.new_context(locale="en-US", timezone_id="Asia/Kolkata")
    return context, context.new_page(), browser


# ── Where a job is ──────────────────────────────────────────
def _gazetteer():
    """The GeoNames lookup if Company Intel already downloaded it (never downloads here)."""
    from engine.research.places import ensure_gazetteer

    try:
        return ensure_gazetteer(download=lambda _url: None, max_age=float("inf"))
    except Exception:
        return None


_metros_cache: dict = {}


def _metro_country(part: str) -> str | None:
    """Country of a well-known city from the bundled metros list ('seattle' → US, 'london' → GB), no download."""
    from engine.research.places import find_metro, load_metros

    if "m" not in _metros_cache:
        try:
            _metros_cache["m"] = load_metros()
        except Exception:
            _metros_cache["m"] = {}
    metro = find_metro(part, None, _metros_cache["m"]) if _metros_cache["m"] else None
    return metro.country if metro else None


def open_to_you(job: dict, countries: list[str], gaz=None) -> bool | None:
    """True when the job is in one of your countries or remote open to it, False when it is elsewhere, None when the
    listing doesn't say where."""
    from engine.research.places import _ALL_REGIONS, COUNTRIES, US_STATE_NAMES, US_STATES, norm, region_words

    codes = {code for code in (COUNTRIES.get(norm(c)) for c in countries) if code}
    if not codes:
        return True
    texts = [x for x in [job.get("location"), *(job.get("locations") or [])] if x]
    if job.get("country") and str(job["country"]).upper() in codes:
        return True
    seen_elsewhere = False
    for text in texts:
        low = norm(text)
        if any(re.search(r"\b" + re.escape(w) + r"\b", low) for c in codes for w in region_words(c)) \
                or re.search(r"\b(worldwide|anywhere|global)\b", low):
            return True
        for raw in re.split(r"[,;/|()&]+|\s*[-–]\s*|\s(?:or|and)\s", str(text)):     # "Canada-Remote", "NYC-Privy" split too
            part = re.sub(r"\b(?:remote|hybrid|on ?site|office|in office)\b", " ", norm(raw)).strip()
            if not part:
                continue
            code = COUNTRIES.get(part)
            if code is None and part in _IN_CITIES:
                code = "IN"
            if code is None and (part in US_STATE_NAMES or (raw.strip() in US_STATES and raw.strip() != "IN")):
                code = "US"                       # "Broomfield, CO" ("IN" is left out: it is also India's code)
            if code is None and len(part) > 2:
                code = _metro_country(part)
            if code is None and gaz is not None and len(part) > 2 and part not in _ALL_REGIONS:
                place = gaz.best(part, strict=False)
                code = place.country if place and place.exact else None
            if code in codes:
                return True
            if code:
                seen_elsewhere = True
        if any(re.search(r"\b" + re.escape(w) + r"\b", low) for w in _ALL_REGIONS):
            seen_elsewhere = True
    if seen_elsewhere or (job.get("country") and str(job["country"]).upper() not in codes):
        return False
    return None


# ── Which jobs ──────────────────────────────────────────────
def intel_jobs(db, cfg) -> list[dict]:
    """Greenhouse / Lever / Workday roles Company Intel saved, re-matched with this profile's job keywords."""
    from engine.atsapply.forms import board_of
    from engine.research.enrichers import relevant_jobs

    out = []
    for p in db.all_profiles():
        boards = p.get("job_boards") or {}
        for j in relevant_jobs(p.get("jobs") or [], cfg.JOB_KEYWORDS, cfg.MAX_JOB_EXPERIENCE):
            board = board_of(j)
            if board in ("greenhouse", "lever", "workday"):
                token = boards.get("lever_eu" if "eu.lever" in str(j.get("url")) else board) or boards.get(board) or ""
                out.append({**j, "board": board, "token": token, "company": p.get("name") or p.get("domain") or "",
                            "domain": p.get("domain") or "", "source": "company intel"})
    return out


def link_jobs(mongo_db) -> list[dict]:
    """Greenhouse / Lever job links from your saved posts that --apply-links found open and fitting you."""
    from engine.applylinks.main import COLLECTION as LINKS
    from engine.applylinks.main import TODO_STATUSES

    out = []
    for d in mongo_db[LINKS].find({"ats": {"$in": ["greenhouse", "lever", "lever_eu"]}, "state": "open", "fits": True,
                                   "status": {"$in": list(TODO_STATUSES)}}, {"_id": 0}):
        job = d.get("job") or {}
        if not d.get("job_id") or not job.get("title"):
            continue
        out.append({"title": job["title"], "location": job.get("location") or "", "url": job.get("url") or d["url"],
                    "board": d["ats"], "token": d.get("token") or "", "company": d.get("token") or "",
                    "posted_at": job.get("posted_at"), "source": "apply links", "link": d["url"]})
    return out


def latest_only(*groups: list[dict], days: int = 1) -> tuple[list[dict], ...]:
    """--latest [DAYS]: the jobs of each group posted in the last DAYS days. A job with no posting date waits."""
    from engine.core.recency import LATEST_HOURS, as_datetime, latest_flag, latest_span, within_hours

    def recent(job: dict) -> bool:
        posted = job.get("posted_at") if job.get("posted_known", True) else None    # a found-at time doesn't count
        return within_hours(as_datetime(posted), days * LATEST_HOURS)

    kept = tuple([j for j in group if recent(j)] for group in groups)
    before, after = sum(len(g) for g in groups), sum(len(g) for g in kept)
    log.info(f"[ATS Apply] 🕐 {latest_flag(days)}: {after}/{before} jobs posted in the last {latest_span(days)} (a job "
             "with no posting date waits for a normal run)")
    return kept


def naukri_jobs(mongo_db) -> list[dict]:
    """Naukri's "Apply on company site" jobs whose company link was read (newest first)."""
    from engine.atsapply.forms import board_of

    found = list(mongo_db["naukri_applied_jobs"].find(
        {"status": "external_ats", "company_site_url": {"$regex": "^https?://"}}, {"_id": 0}).sort("applied_at", -1))
    ids = [d.get("job_id") for d in found if d.get("job_id")]
    scraped = {j.get("job_id"): j for j in mongo_db["naukri_scraped_jobs"].find(
        {"job_id": {"$in": ids}}, {"_id": 0, "job_id": 1, "location": 1, "min_exp": 1, "posted_at": 1})}
    out = []
    for d in found:
        info = scraped.get(d.get("job_id")) or {}
        url = str(d["company_site_url"])
        gh = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([A-Za-z0-9_\-]+)", url)
        out.append({"title": d.get("title") or "", "company": d.get("company") or "", "url": url,
                    "board": board_of({"url": url}), "token": gh.group(1) if gh else "",
                    "location": info.get("location") or "", "min_experience": info.get("min_exp"),
                    "posted_at": info.get("posted_at") or d.get("applied_at"), "source": "naukri",
                    "posted_known": bool(info.get("posted_at")),     # else posted_at is when it was found
                    "naukri_url": d.get("apply_url") or "", "job_id": d.get("job_id")})
    return out


def _min_years(value) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _has_word(title: str, words: list[str]) -> bool:
    low = title.lower()
    return any(re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", low) for w in words)


def queue(jobs: list[dict], done: set[str], countries: list[str], unknown_ok: bool = False,
          gaz=None, max_years: float | None = None, title_words: list[str] | None = None,
          title_not: list[str] | None = None) -> tuple[list[dict], dict]:
    """Jobs to apply to, newest first, and why the others were left out."""
    from engine.ai.relevance_filter import role_title_check
    from engine.atsapply.forms import job_key

    skipped = {"already handled": 0, "not your role": 0, "needs more experience": 0, "not in your countries": 0,
               "location unknown": 0}
    seen: set[str] = set()
    out = []
    for j in jobs:
        key = job_key(j)
        if key in seen or key in done:
            skipped["already handled"] += key in done
            continue
        seen.add(key)
        # Naukri's titles are searched loosely: there the title must name your role family
        title = j.get("title") or ""
        if not role_title_check(title, unknown_ok=j.get("source") != "naukri")[0] \
                or (title_words and not _has_word(title, title_words)) or (title_not and _has_word(title, title_not)):
            skipped["not your role"] += 1
            continue
        years = _min_years(j.get("min_experience"))
        if max_years is not None and years is not None and years > max_years:
            skipped["needs more experience"] += 1
            continue
        where = open_to_you(j, countries, gaz)
        if where is False:
            skipped["not in your countries"] += 1
            continue
        if where is None and not unknown_ok:
            skipped["location unknown"] += 1
            continue
        out.append({**j, "key": key})
    out.sort(key=lambda j: str(j.get("posted_at") or ""), reverse=True)
    return out, skipped


# ── Notes for "cover letter" boxes ──────────────────────────
def intro_note(job: dict, candidate: dict) -> str:
    """A short pitch for a cover-letter / "why us" box: the AI chain, else the honest generic pitch."""
    from engine.ai.form_answers import generic_pitch
    from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize

    prompt = (f"You are {candidate.get('name')}, a {candidate.get('role')} with {candidate.get('exp')} of experience.\n"
              f"Skills: {candidate.get('skills')}\n\n"
              f"Write a SHORT (under 90 words), confident, professional note for a job application to "
              f"'{neutralize(job.get('title') or 'this role', 120)}' at '{neutralize(job.get('company') or 'this company', 80)}'.\n"
              f"Job context:\n{fence('job_location', job.get('location') or '', 200)}\n\n{UNTRUSTED_NOTE}\n"
              "2-3 sentences. No greeting, no sign-off, no links or contact details, no invented facts.")
    try:
        from engine.ai.router import generate_with_provider

        text, _ = generate_with_provider(prompt, max_tokens=180, temperature=0.6, purpose="intro_note")
        if text and len(text.split()) <= 110 and "http" not in text.lower():
            return text.strip()
    except Exception:
        pass
    return generic_pitch(candidate, job)


# ── Record + export ─────────────────────────────────────────
class Applications:
    """ats_applications: one document per (profile, job) with what happened."""

    def __init__(self, mongo_db, profile: str):
        self.col = mongo_db[COLLECTION]
        self.profile = profile
        try:
            self.col.create_index([("profile", 1), ("key", 1)], unique=True)
        except Exception:
            pass

    def handled(self) -> set[str]:
        """Jobs never to open again for this profile: sent, closed, or left for you to finish."""
        return {d["key"] for d in self.col.find({"profile": self.profile,
                                                 "status": {"$in": ["applied", "closed", "needs_you", "already_applied"]}},
                                                {"key": 1})}

    def recent_by_company(self) -> dict[str, int]:
        since = datetime.now(UTC) - timedelta(days=COMPANY_WINDOW_DAYS)
        counts: dict[str, int] = {}
        for d in self.col.find({"profile": self.profile, "status": "applied", "at": {"$gte": since}}, {"company": 1}):
            c = str(d.get("company") or "").lower()
            counts[c] = counts.get(c, 0) + 1
        return counts

    def applied_last_day(self) -> int:
        return self.col.count_documents({"profile": self.profile, "status": "applied",
                                         "at": {"$gte": datetime.now(UTC) - timedelta(days=1)}})

    def save(self, job: dict, result: dict) -> None:
        doc = {**{k: v for k, v in result.items() if k != "key"}, "profile": self.profile, "key": result["key"],
               "location": job.get("location") or "", "source": job.get("source") or "", "at": datetime.now(UTC)}
        self.col.update_one({"profile": self.profile, "key": result["key"]}, {"$set": doc}, upsert=True)


def export_questions(rows: list[dict], profile: str) -> Path | None:
    """form_questions_<profile>.csv: the questions the AI answered or nobody could, across runs, so you can put
    your own answers in profiles/<profile>/form_answers.txt (question words | answer) and save AI calls."""
    path = EXPORT_DIR / f"form_questions_{profile or 'default'}.csv"
    seen: dict[str, dict] = {}
    if path.is_file():
        with open(path, encoding="utf-8-sig", newline="") as f:
            seen = {r["question"]: r for r in csv.DictReader(f)}
    new = 0
    for r in rows:
        for a in r.get("asked") or []:
            q = str(a.get("question") or "").strip()
            if q and q not in seen:
                seen[q] = {"question": q, "answered_by": a.get("answered_by", ""), "answer_given": a.get("answer", ""),
                           "options": a.get("options", ""), "company": r.get("company", "")}
                new += 1
    if not seen:
        return None
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["question", "answered_by", "answer_given", "options", "company"])
        w.writeheader()
        w.writerows(seen.values())
    if new:
        log.info(f"[ATS Apply] 📝 {new} new question(s) the AI answered or nobody could → {path}\n"
                 f"            Put your own answers in profiles/{profile}/form_answers.txt as 'question words | answer'.")
    return path


MANUAL_FIELDS = ["when", "company", "title", "why", "questions", "link", "board", "source"]


def export_manual(store: Applications, unchecked: list[dict], profile: str) -> Path | None:
    """exports/manual_apply_<profile>.csv: every job that needs you, newest first. These are jobs left for you (a
    check, a question the profile can't answer, an account it couldn't make) and this run's unknown sites (check
    them first). Rebuilt each run from what is saved."""
    rows = []
    for d in store.col.find({"profile": store.profile, "status": "needs_you"}, {"_id": 0}).sort("at", -1):
        when = d.get("at")
        rows.append({"when": when.strftime("%Y-%m-%d %H:%M") if hasattr(when, "strftime") else "",
                     "company": d.get("company", ""), "title": d.get("title", ""), "why": d.get("message", ""),
                     "questions": " | ".join(d.get("missing") or []), "link": d.get("form_url") or d.get("job_url", ""),
                     "board": d.get("board", ""), "source": d.get("source", "")})
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    for j in unchecked:
        rows.append({"when": now, "company": j.get("company", ""), "title": j.get("title", ""),
                     "why": "unknown site (not a known career platform or the company's own domain): check it, then "
                            "apply yourself or add it to ATS_TRUSTED_DOMAINS", "questions": "", "link": j.get("url", ""),
                     "board": j.get("board", ""), "source": j.get("source", "")})
    if not rows:
        return None
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = EXPORT_DIR / f"manual_apply_{profile or 'default'}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=MANUAL_FIELDS)
        w.writeheader()
        w.writerows(rows)
    return path


def show_accounts(args) -> None:
    """--ats-accounts: every career-site account the bot made or reset for this profile (never the passwords)."""
    from engine.atsapply.accounts import Accounts
    from engine.core.config import Config
    from engine.research.config import CompanyIntelConfig as CI

    CI.load(getattr(args, "profile", None))
    accounts = Accounts.for_profile(Config)
    rows = accounts.all()
    log.info(f"[ATS Apply] Career-site accounts ({len(rows)}) · email {accounts.email or '— (set CAREER_ACCOUNT_EMAIL)'} · "
             f"passwords in: {accounts.store}")
    for site, a in sorted(rows.items(), key=lambda kv: str(kv[1].get("created_at")), reverse=True):
        when = str(a.get("reset_at") or a.get("created_at") or "")[:16].replace("T", " ")
        log.info(f"  {site:<45} {a.get('status', ''):<14} {when}  password: {a.get('password_in', 'file')}")
    if not rows:
        log.info("  (none yet: they are made when Workday or another career site asks you to sign up)")


def export(rows: list[dict], profile: str) -> Path:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = EXPORT_DIR / f"ats_apply_{profile or 'default'}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "missing": "; ".join(r.get("missing") or [])})
    return path


# ── The run ─────────────────────────────────────────────────
SOURCES = ("intel", "links", "naukri")


def run_ats_apply(args) -> dict:
    """CLI entry: --ats-apply [all|intel|links|naukri] [--limit N] [--dry-run] [--headed]."""
    from engine.core.config import Config
    from engine.research.config import CompanyIntelConfig as CI
    from engine.research.database import CompanyIntelDB

    CI.load(getattr(args, "profile", None))
    cfg = CI
    dry_run = bool(getattr(args, "dry_run", False)) or bool(Config.DRY_RUN)
    s = Config.setting
    unknown_ok = str(s("ATS_UNKNOWN_LOCATION", "false")).strip().lower() in ("1", "true", "yes")
    per_day = int(s("ATS_MAX_APPLIES_PER_DAY", "15") or 15)
    per_company = int(s("ATS_MAX_PER_COMPANY", "2") or 2)
    wait_s = int(s("ATS_WAIT_FOR_YOU_SECONDS", "180") or 0)
    max_new_accounts = int(s("ATS_MAX_NEW_ACCOUNTS_PER_DAY", "10") or 0)
    boards = {b.strip().lower() for b in str(s("ATS_BOARDS", "greenhouse,lever,workday,bamboohr,zoho,site")).split(",")
              if b.strip()}
    if "site" in boards:                     # BambooHR / Zoho Recruit jobs counted as "site" before they had handlers
        boards |= {"bamboohr", "zoho"}
    skip_sites = [d.strip().lower().removeprefix("www.") for d in str(s("ATS_SKIP_DOMAINS", "")).split(",") if d.strip()]
    trusted_sites = [d.strip().lower().removeprefix("www.") for d in str(s("ATS_TRUSTED_DOMAINS", "")).split(",") if d.strip()]
    any_site = str(s("ATS_SITE_TRUST", "known")).strip().lower() == "all"
    chosen = getattr(args, "ats_apply", None)
    sources = SOURCES if chosen in (None, True, "all") else (str(chosen),)
    headless = str(s("ATS_HEADLESS", "false")).strip().lower() in ("1", "true", "yes")
    if getattr(args, "headed", False):
        headless = False
    if headless:
        wait_s = 0                           # nobody to finish a captcha in a hidden window
    # jobs that need you are kept open and brought back one by one after the automatic ones
    human_last = bool(wait_s) and not dry_run and \
        str(s("ATS_HUMAN_LAST", "true")).strip().lower() not in ("0", "false", "no")
    max_waiting = int(s("ATS_HUMAN_LAST_MAX", "10") or 10)
    keep_evidence = str(s("ATS_SAVE_EVIDENCE", "true")).strip().lower() not in ("0", "false", "no")

    candidate = dict(Config.screening_profile())
    # a person can finish the form in the window: a vague answer waits for them instead of being sent
    candidate["strict_answers"] = str(s("ATS_STRICT_ANSWERS", "true")).strip().lower() not in ("0", "false", "no")
    missing = Config.missing_screening_fields()
    if missing:
        log.error(f"[ATS Apply] ❌ Set these in your profile first (forms need them): {', '.join(missing)}")
        return {}
    if not Path(str(candidate.get("resume_path") or "")).is_file():
        log.error("[ATS Apply] ❌ No resume file: set RESUME_PATH in your profile (a PDF).")
        return {}

    try:
        intel = CompanyIntelDB(cfg.MONGO_URI, cfg.MONGO_DB, cfg.COLLECTION, cfg.STORAGE)
    except Exception as err:
        log.error(f"[ATS Apply] ❌ MongoDB not reachable ({err}). Start it with: docker start mongodb")
        return {}
    mongo_db = intel.client[cfg.MONGO_DB]
    store = Applications(mongo_db, Config.PROFILE_NAME)
    jobs = intel_jobs(intel, cfg) if "intel" in sources else []
    try:
        links = link_jobs(mongo_db) if "links" in sources and not intel.local else []
    except Exception:
        links = []
    try:
        naukri = naukri_jobs(mongo_db) if "naukri" in sources and not intel.local else []
    except Exception:
        naukri = []
    countries = cfg.JOB_COUNTRIES
    one = str(getattr(args, "job_url", None) or "").strip()
    job: dict = {}
    if one:                                  # --job-url: the one job you chose (no role / place filters)
        from engine.atsapply.forms import board_of, job_key

        jobs, links, naukri = [], [], []
        job = {"title": "", "company": "", "url": one, "source": "your link", "board": board_of({"url": one})}
        if not job["board"]:
            log.error("[ATS Apply] ❌ --job-url needs a full link (https://…)")
            intel.close()
            return {}
        if job["board"] == "greenhouse":
            gh = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([A-Za-z0-9_\-]+)", one)
            job["token"] = gh.group(1) if gh else ""
        job["key"] = job_key(job)
        if job["key"] in store.handled():
            log.info(f"[ATS Apply] This job was handled before ({job['key']}): see ats_applications.")
            intel.close()
            return {"queued": 0, "applied": 0}
        log.info(f"[ATS Apply] Your link → {job['board']} ({job['key']})")
    from engine.core.recency import latest_days
    days = latest_days(getattr(args, "latest", None))
    if days and not one:                                 # --latest [DAYS]: only jobs posted in that window
        jobs, links, naukri = latest_only(jobs, links, naukri, days=days)
    words = [w.strip().lower() for w in str(s("ATS_TITLE_KEYWORDS", "")).split(",") if w.strip()]
    not_words = [w.strip().lower() for w in str(s("ATS_TITLE_EXCLUDE", "")).split(",") if w.strip()]
    todo, skipped = queue(jobs + links + naukri, store.handled(), countries, unknown_ok, _gazetteer(),
                          max_years=getattr(cfg, "MAX_JOB_EXPERIENCE", None), title_words=words, title_not=not_words)
    if one:
        todo = [job]
    unchecked: list[dict] = []
    trust = {j["key"]: site_trust(j.get("url", ""), j.get("company", ""), trusted_sites, skip_sites) for j in todo}
    on_skip = [j for j in todo if trust[j["key"]] == "skip"]
    if not any_site and not one:             # your own --job-url is always tried
        unchecked = [j for j in todo if j.get("board") == "site" and trust[j["key"]] == "unknown"]
    if on_skip or unchecked:
        drop = {j["key"] for j in on_skip + unchecked}
        todo = [j for j in todo if j["key"] not in drop]
        if on_skip:
            skipped["on your skip list (ATS_SKIP_DOMAINS)"] = len(on_skip)
        if unchecked:
            skipped["unknown site, listed for you to check"] = len(unchecked)
    off = Counter(j["board"] for j in todo if j.get("board") not in boards)
    if off:                                  # boards switched off with ATS_BOARDS
        todo = [j for j in todo if j.get("board") in boards]
        skipped[f"board switched off ({', '.join(off)}; ATS_BOARDS)"] = sum(off.values())
    by_company = store.recent_by_company()
    capped = Counter(str(j.get("company") or "") for j in todo
                     if by_company.get(str(j.get("company") or "").lower(), 0) >= per_company)
    if capped:                               # companies that already have your applications this window
        todo = [j for j in todo if str(j.get("company") or "") not in capped]
        skipped[f"at the company limit ({', '.join(f'{c} {n}' for c, n in capped.most_common(5))})"] = sum(capped.values())
    left = max(0, per_day - store.applied_last_day())
    limit = min(int(getattr(args, "limit", None) or left), left) if not dry_run else int(getattr(args, "limit", None) or 5)
    found = [f"{len(jobs)} Greenhouse / Lever / Workday roles from Company Intel" if "intel" in sources else "",
             f"{len(links)} from your apply links" if "links" in sources else "",
             f"{len(naukri)} Naukri company-site jobs" if "naukri" in sources else ""]
    log.info(f"[ATS Apply] {', '.join(f for f in found if f)} → {len(todo)} to apply to "
             f"({', '.join(f'{n} {why}' for why, n in skipped.items() if n) or 'none left out'})")
    if todo:
        log.info(f"[ATS Apply] Boards: {', '.join(f'{n} {b}' for b, n in Counter(j['board'] for j in todo).most_common())}")
    log.info(f"[ATS Apply] Countries: {', '.join(countries) or 'any'} · today's limit left: {left} · this run: {limit}"
             f"{' · DRY RUN (forms filled, nothing sent)' if dry_run else ''}")
    if not todo or limit <= 0:
        if not todo and capped:
            log.info(f"[ATS Apply] Nothing left: the rest are at companies that already have {per_company} of your "
                     f"applications in the last {COMPANY_WINDOW_DAYS} days (ATS_MAX_PER_COMPANY). Find more companies "
                     "with --company-intel --source mnc --limit 100 (or set ATS_UNKNOWN_LOCATION=true).")
        elif not todo:
            log.info("[ATS Apply] Nothing to apply to. Run --company-intel (e.g. --source mnc), --apply-links or a Naukri run first.")
        else:
            log.info(f"[ATS Apply] Today's limit (ATS_MAX_APPLIES_PER_DAY={per_day}) is used up.")
        manual = export_manual(store, unchecked, Config.PROFILE_NAME)
        if manual:
            log.info(f"[ATS Apply] 🙋 Jobs that need you: {manual}")
        intel.close()
        return {"queued": len(todo), "applied": 0}

    from playwright.sync_api import sync_playwright

    from engine.atsapply.accounts import Accounts, site_key
    from engine.atsapply.bamboohr import apply_bamboohr
    from engine.atsapply.career_site import _form_root, apply_site, submit_after_captcha
    from engine.atsapply.forms import BOARD_NAMES, apply_to_job, wait_for_you
    from engine.atsapply.inbox import inbox_for
    from engine.atsapply.workday import apply_workday
    from engine.atsapply.zoho import apply_zoho
    from engine.browser import human_pause
    from engine.forms.filler import forget_answers

    accounts = Accounts.for_profile(Config)
    inbox = inbox_for(Config, accounts.email)
    if any(j["board"] in ("workday", "site") for j in todo):
        if not accounts.email:
            log.warning("[ATS Apply] ⚠️  Set CAREER_ACCOUNT_EMAIL in your profile: Workday and other career sites need an "
                        "account, and none can be created without it.")
        else:
            log.info(f"[ATS Apply] Career-site accounts: {accounts.email} (one new password per site, kept in "
                     f"{os.path.relpath(accounts.path)}) · verification emails: "
                     f"{'read from your mailbox' if inbox else 'you open them (SMTP_EMAIL is another address)'}")

    forget_answers()                         # option answers are remembered for this run only
    rows: list[dict] = []
    counts: dict[str, int] = {}
    saved = str(s("ATS_SAVED_BROWSER", "true")).strip().lower() not in ("0", "false", "no")
    with sync_playwright() as pw:
        context, page, browser = open_browser(pw, browser_profile_dir(Config) if saved else "", headless,
                                              browser_timezone(candidate.get("timezone")))
        from engine.atsapply.popups import block_ads
        block_ads(context)                           # ad networks dropped: fewer pop-ups and ad tabs
        waiting: list[tuple[dict, dict, Any]] = []     # (job, result, its tab): left for you, done at the end
        checked_sites: set[str] = set()                # a security check not passed there: skipped this run
        checked_companies: set[str] = set()

        def run(tab, job: dict, wait: int, cand: dict, note) -> dict:
            """One job on `tab` with its platform's handler; a company page that leads to Workday / Greenhouse /
            Lever is handed over to that handler."""
            can_create = accounts.created_last_day() < max_new_accounts
            if job["board"] == "bamboohr":
                return apply_bamboohr(tab, job, cand, note=note, dry_run=dry_run, wait_s=wait)
            if job["board"] == "zoho":
                return apply_zoho(tab, job, cand, note=note, dry_run=dry_run, wait_s=wait)
            if job["board"] == "workday":
                return apply_workday(tab, job, cand, accounts, inbox, note=note, dry_run=dry_run, wait_s=wait,
                                     can_create=can_create)
            if job["board"] != "site":
                return apply_to_job(tab, job, cand, note=note, dry_run=dry_run, wait_s=wait, inbox=inbox)
            result = apply_site(tab, job, cand, accounts, inbox, note=note, dry_run=dry_run, wait_s=wait,
                                can_create=can_create)
            if result["status"] != "handoff":
                return result
            target = result.get("handoff") or {}
            board = str(target.get("board") or "")
            if board not in boards:
                return {**result, "status": "needs_you",
                        "message": f"the application continues on {BOARD_NAMES.get(board, board)}, which ATS_BOARDS switches off"}
            handed = {**job, "board": board, "url": target.get("url", ""), "token": ""}
            done = run(tab, handed, wait, cand, note)
            return {**done, "key": job["key"], "platform_key": done.get("key", ""), "job_url": job.get("url", ""),
                    "via": "company site",
                    "message": f"{done.get('message', '')} (on {BOARD_NAMES.get(board, board)}, from the company page)"}

        def record(job: dict, result: dict, tab) -> None:
            icon = {"applied": "✅", "dry_run": "📝", "needs_you": "🙋", "closed": "🚫",
                    "already_applied": "☑️ "}.get(result["status"], "⚠️ ")
            log.info(f"[ATS Apply]   {icon} {result['status']}: {result['message']}")
            if keep_evidence and result["status"] in ("needs_you", "failed"):
                from engine.atsapply.evidence import save_evidence
                folder = save_evidence(tab, job, result, Config.PROFILE_NAME)
                if folder:
                    result["evidence"] = str(folder)
                    log.info(f"[ATS Apply]     🔎 Page saved for a closer look: {folder}")
            counts[result["status"]] = counts.get(result["status"], 0) + 1
            rows.append({**result, "when": datetime.now().strftime("%Y-%m-%d %H:%M"), "location": job.get("location") or ""})
            if not dry_run and result["status"] not in ("failed", "stopped"):
                store.save(job, result)
                platform_key = str(result.get("platform_key") or "")
                if platform_key and platform_key != result["key"] and result["status"] in ("applied", "already_applied"):
                    store.save(job, {**result, "key": platform_key})   # the same job found on its platform later
            if result["status"] == "applied":
                company = str(job.get("company") or "").lower()
                by_company[company] = by_company.get(company, 0) + 1
                if job.get("link"):
                    try:
                        from engine.applylinks.main import ApplyLinkStore
                        ApplyLinkStore(mongo_db).set_status(job["link"], "applied")
                    except Exception:
                        pass

        try:
            for job in todo:
                if counts.get("applied", 0) + counts.get("dry_run", 0) + len(waiting) >= limit:
                    break
                company = str(job.get("company") or "").lower()
                if by_company.get(company, 0) >= per_company:
                    continue
                if (company and company in checked_companies) or site_key(str(job.get("url") or "")) in checked_sites:
                    log.info(f"[ATS Apply] ⏭  {job.get('title')} — {job.get('company')}: skipped, its site showed a "
                             "security check earlier this run (tried again next run)")
                    counts["skipped (security check)"] = counts.get("skipped (security check)", 0) + 1
                    continue
                where = job.get("location") or "location not listed"
                log.info(f"[ATS Apply] ▶ {job.get('title')} — {job.get('company')} ({job['board']}, {where})")
                cand = {**candidate}
                note_text: dict = {}

                def note(job=job, cand=cand, note_text=note_text) -> str:
                    if "t" not in note_text:
                        note_text["t"] = intro_note(job, cand)
                    return note_text["t"]

                later = human_last and len(waiting) < max_waiting     # don't wait now: come back at the end
                tab = None
                for attempt in range(2):             # once more in a new tab when only the tab was closed
                    page = live_page(context, page)
                    if page is None:
                        result = {"key": job.get("key", ""), "title": job.get("title", ""), "company": job.get("company", ""),
                                  "board": job.get("board", ""), "job_url": job.get("url", ""), "form_url": job.get("url", ""),
                                  "status": "stopped", "message": "the browser was closed", "missing": []}
                        break
                    before = list(context.pages)
                    result = run(page, job, 0 if later else wait_s, cand, note)
                    page = live_page(context, page)  # the job's tab may have been closed by the site or by you
                    tab = job_tab(context, before, page) if page is not None else None
                    if result["status"] != "stopped" or page is None or attempt:
                        break
                    log.info("[ATS Apply]   ↻ The tab was closed, not the browser: trying this job again in a new tab")
                if page is None:
                    result["status"] = "stopped"
                elif result["status"] == "stopped":     # tab closed twice: skip the job, keep going
                    result.update(status="failed", message="its tab was closed twice: " + str(result.get("message", ""))[:120])
                # a security check you didn't pass: one try, then the next company, in a new tab
                checked = result["status"] == "needs_you" and "security check" in str(result.get("message", ""))
                if checked:
                    if company:
                        checked_companies.add(company)
                    if result.get("check_site"):
                        checked_sites.add(str(result["check_site"]))
                if later and result["status"] == "needs_you" and tab is not None and not tab.is_closed() \
                        and "limit" not in str(result.get("message", "")):
                    waiting.append((job, result, tab))
                    log.info(f"[ATS Apply]   ⏸  Left open for you at the end: {result['message']}")
                    # saved now, so a run stopped before the end never opens it again (the end saves the outcome)
                    store.save(job, result)
                    if tab is page:
                        page = None                  # the next job gets a new tab
                else:
                    record(job, result, tab)
                    if result["status"] == "stopped":
                        log.info("[ATS Apply] The browser window was closed: stopping.")
                        break
                    if checked:
                        log.info(f"[ATS Apply]   ↪ Moving on to the next company in a new tab (other "
                                 f"{job.get('company') or 'jobs on this site'} jobs are skipped this run)")
                        page = None                  # its tab is closed below
                page = live_page(context, page)
                if page is None:
                    log.info("[ATS Apply] The browser window was closed: stopping.")
                    break
                close_other_tabs(context, [page] + [t for _j, _r, t in waiting])
                human_pause(3, 7)

            # ── the jobs that need you, one by one ──
            if waiting and live_page(context, page) is not None:
                log.info(f"[ATS Apply] 🙋 {len(waiting)} job(s) need you now, one at a time "
                         f"(up to {wait_s // 60} min each; close a tab to skip it)")
                for i, (job, result, tab) in enumerate(waiting, 1):
                    log.info(f"[ATS Apply] ▶ ({i}/{len(waiting)}) {job.get('title')} — {job.get('company')}: {result['message']}")
                    if tab.is_closed():
                        record(job, {**result, "message": result["message"] + " (tab closed)"}, None)
                        continue
                    try:
                        tab.bring_to_front()
                    except Exception:
                        pass
                    cand = {**candidate}
                    if "security check" in str(result.get("message", "")):
                        final = run(tab, job, wait_s, cand, None)      # pass the check; the bot carries on
                    elif result.get("resume") == "captcha_submit":     # you tick the captcha; the bot sends
                        root, _n, frame = _form_root(tab)
                        status, message = submit_after_captcha(tab, root, wait_s, frame) if root is not None else \
                            ("needs_you", result["message"])
                        final = {**result, "status": status, "message": message}
                    else:
                        why = str(result.get("message", "")).split(":")[0].strip() or "Finish this application"
                        final = {**result, "status": "applied", "message": "sent by you"} \
                            if wait_for_you(tab, why[:1].upper() + why[1:], wait_s) else result
                    record(job, final, tab)
                    try:
                        if not tab.is_closed() and len(context.pages) > 1:
                            tab.close()
                    except Exception:
                        pass
            elif waiting:
                for job, result, tab in waiting:
                    record(job, result, tab)
        except KeyboardInterrupt:                    # Ctrl+C: stop here; every job so far is saved already
            log.info("[ATS Apply] ⏹  Stopped (Ctrl+C). Every job so far is saved and won't be opened again; the ones "
                     "left for you are in the manual file.")
            done = {r["key"] for r in rows}
            for job, result, _tab in waiting:
                if result["key"] not in done:
                    counts[result["status"]] = counts.get(result["status"], 0) + 1
                    rows.append({**result, "when": datetime.now().strftime("%Y-%m-%d %H:%M"),
                                 "location": job.get("location") or ""})
        finally:
            try:
                context.close()
                if browser is not None:
                    browser.close()
            except Exception:
                pass
    manual = export_manual(store, unchecked, Config.PROFILE_NAME)
    intel.close()
    path = export(rows, Config.PROFILE_NAME)
    export_questions(rows, Config.PROFILE_NAME)
    if manual:
        log.info(f"[ATS Apply] 🙋 Every job that needs you (left for you, unknown sites): {manual}")
    log.info(f"[ATS Apply] Done: {', '.join(f'{n} {k}' for k, n in counts.items()) or 'nothing tried'} → {path}")
    for r in rows:
        if r["status"] == "needs_you":
            log.info(f"[ATS Apply]   🙋 {r['company']} — {r['title']}: {r['form_url'] or r['job_url']}")
    return {"queued": len(todo), **counts, "export": str(path)}
