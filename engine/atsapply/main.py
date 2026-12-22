"""
engine/atsapply/main.py — apply on companies' own Greenhouse and Lever job boards (--ats-apply).

Which jobs: the open roles Company Intel found on Greenhouse / Lever boards (any --source, e.g. --source mnc), and
the Greenhouse / Lever links from your saved hiring posts that --apply-links checked as open and fitting you. Each
is re-checked for this profile: your job keywords and experience, the role guardrail (your roles or similar ones)
and your countries (an office there, or remote open to it). One job is applied to once, whatever link it came from.

How: the company's public form in a browser window (visible by default, so a captcha or a question your profile
can't answer can be finished by you). Limits: ATS_MAX_APPLIES_PER_DAY (default 15) and ATS_MAX_PER_COMPANY
(default 2 within 30 days, so one company doesn't get every role from you). --dry-run fills forms without sending.

    python main.py --ats-apply --profile you --limit 5 --dry-run
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger("ats_apply")

COLLECTION = "ats_applications"
EXPORT_DIR = Path(data_path("exports"))
COMPANY_WINDOW_DAYS = 30
FIELDS = ["when", "status", "company", "title", "location", "board", "message", "missing", "form_url", "job_url"]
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
    """Greenhouse / Lever roles Company Intel saved, re-matched with this profile's job keywords."""
    from engine.atsapply.forms import board_of
    from engine.research.enrichers import relevant_jobs

    out = []
    for p in db.all_profiles():
        boards = p.get("job_boards") or {}
        for j in relevant_jobs(p.get("jobs") or [], cfg.JOB_KEYWORDS, cfg.MAX_JOB_EXPERIENCE):
            board = board_of(j)
            if board:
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


def queue(jobs: list[dict], done: set[str], countries: list[str], unknown_ok: bool = False,
          gaz=None) -> tuple[list[dict], dict]:
    """Jobs to apply to, newest first, and why the others were left out."""
    from engine.ai.relevance_filter import role_title_check
    from engine.atsapply.forms import job_key

    skipped = {"already handled": 0, "not your role": 0, "not in your countries": 0, "location unknown": 0}
    seen: set[str] = set()
    out = []
    for j in jobs:
        key = job_key(j)
        if key in seen or key in done:
            skipped["already handled"] += key in done
            continue
        seen.add(key)
        if not role_title_check(j.get("title") or "")[0]:
            skipped["not your role"] += 1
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
                                                 "status": {"$in": ["applied", "closed", "needs_you"]}}, {"key": 1})}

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
def run_ats_apply(args) -> dict:
    """CLI entry: --ats-apply [--limit N] [--dry-run] [--headed]."""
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
    headless = str(s("ATS_HEADLESS", "false")).strip().lower() in ("1", "true", "yes")
    if getattr(args, "headed", False):
        headless = False
    if headless:
        wait_s = 0                           # nobody to finish a captcha in a hidden window

    candidate = dict(Config.screening_profile())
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
    jobs = intel_jobs(intel, cfg)
    try:
        links = [] if intel.local else link_jobs(mongo_db)
    except Exception:
        links = []
    countries = cfg.JOB_COUNTRIES
    todo, skipped = queue(jobs + links, store.handled(), countries, unknown_ok, _gazetteer())
    by_company = store.recent_by_company()
    capped = Counter(str(j.get("company") or "") for j in todo
                     if by_company.get(str(j.get("company") or "").lower(), 0) >= per_company)
    if capped:                               # companies that already have your applications this window
        todo = [j for j in todo if str(j.get("company") or "") not in capped]
        skipped[f"at the company limit ({', '.join(f'{c} {n}' for c, n in capped.most_common(5))})"] = sum(capped.values())
    left = max(0, per_day - store.applied_last_day())
    limit = min(int(getattr(args, "limit", None) or left), left) if not dry_run else int(getattr(args, "limit", None) or 5)
    log.info(f"[ATS Apply] {len(jobs)} Greenhouse / Lever roles from Company Intel, {len(links)} from your apply links → "
             f"{len(todo)} to apply to ({', '.join(f'{n} {why}' for why, n in skipped.items() if n) or 'none left out'})")
    log.info(f"[ATS Apply] Countries: {', '.join(countries) or 'any'} · today's limit left: {left} · this run: {limit}"
             f"{' · DRY RUN (forms filled, nothing sent)' if dry_run else ''}")
    if not todo or limit <= 0:
        if not todo and capped:
            log.info(f"[ATS Apply] Nothing left: the rest are at companies that already have {per_company} of your "
                     f"applications in the last {COMPANY_WINDOW_DAYS} days (ATS_MAX_PER_COMPANY). Find more companies "
                     "with --company-intel --source mnc --limit 100 (or set ATS_UNKNOWN_LOCATION=true).")
        elif not todo:
            log.info("[ATS Apply] Nothing to apply to. Run --company-intel (e.g. --source mnc) or --apply-links first.")
        else:
            log.info(f"[ATS Apply] Today's limit (ATS_MAX_APPLIES_PER_DAY={per_day}) is used up.")
        intel.close()
        return {"queued": len(todo), "applied": 0}

    from playwright.sync_api import sync_playwright

    from engine.atsapply.forms import apply_to_job
    from engine.browser import human_pause
    from engine.forms.filler import forget_answers

    forget_answers()                         # option answers are remembered for this run only
    rows: list[dict] = []
    counts: dict[str, int] = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        try:
            context = browser.new_context(locale="en-US", timezone_id=browser_timezone(candidate.get("timezone")))
            page = context.new_page()
        except Exception:                       # a timezone the browser doesn't know: India time
            context = browser.new_context(locale="en-US", timezone_id="Asia/Kolkata")
            page = context.new_page()
        try:
            for job in todo:
                if counts.get("applied", 0) + counts.get("dry_run", 0) >= limit:
                    break
                company = str(job.get("company") or "").lower()
                if by_company.get(company, 0) >= per_company:
                    continue
                where = job.get("location") or "location not listed"
                log.info(f"[ATS Apply] ▶ {job.get('title')} — {job.get('company')} ({job['board']}, {where})")
                cand = {**candidate}
                note_text: dict = {}

                def note(job=job, cand=cand, note_text=note_text) -> str:
                    if "t" not in note_text:
                        note_text["t"] = intro_note(job, cand)
                    return note_text["t"]

                result = apply_to_job(page, job, cand, note=note, dry_run=dry_run, wait_s=wait_s)
                icon = {"applied": "✅", "dry_run": "📝", "needs_you": "🙋", "closed": "🚫"}.get(result["status"], "⚠️ ")
                log.info(f"[ATS Apply]   {icon} {result['status']}: {result['message']}")
                counts[result["status"]] = counts.get(result["status"], 0) + 1
                rows.append({**result, "when": datetime.now().strftime("%Y-%m-%d %H:%M"), "location": job.get("location") or ""})
                if result["status"] == "stopped":
                    log.info("[ATS Apply] The browser window was closed: stopping.")
                    break
                if not dry_run and result["status"] != "failed":
                    store.save(job, result)
                if result["status"] == "applied":
                    by_company[company] = by_company.get(company, 0) + 1
                    if job.get("link"):
                        try:
                            from engine.applylinks.main import ApplyLinkStore
                            ApplyLinkStore(mongo_db).set_status(job["link"], "applied")
                        except Exception:
                            pass
                human_pause(3, 7)
        finally:
            try:
                context.close()
                browser.close()
            except Exception:
                pass
    intel.close()
    path = export(rows, Config.PROFILE_NAME)
    export_questions(rows, Config.PROFILE_NAME)
    log.info(f"[ATS Apply] Done: {', '.join(f'{n} {k}' for k, n in counts.items()) or 'nothing tried'} → {path}")
    for r in rows:
        if r["status"] == "needs_you":
            log.info(f"[ATS Apply]   🙋 {r['company']} — {r['title']}: {r['form_url'] or r['job_url']}")
    return {"queued": len(todo), **counts, "export": str(path)}
