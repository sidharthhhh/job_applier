"""
engine/discovery/main.py
─────────────────────────────────────────────────────────────────
Global Remote, Contract & Freelance Radar
Fetch Public APIs → Filter (your own titles + Exp + Worldwide/India) →
  1) AI Cold Email Founders/Recruiters (MX verified + Resume PDF)
  2) Export Contract/Freelance Apply Links → exports/remote_contract_jobs.csv

Usage:
    python main.py --remote-radar                    # = job-applier --remote-radar
    python main.py --remote-radar --profile sidharth
    python main.py --remote-radar --profile sidharth --k8s --dry-run
    python -m engine.discovery.main --profile sidharth   # this module alone (Remote Radar flags only)
"""

import argparse
import csv
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from engine.ai.relevance_filter import K8S_ROLE_REGEX
from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger, setup_logging
from engine.core.paths import data_path
from engine.discovery.config import RemoteRadarConfig as Config
from engine.discovery.database.mongo_handler import RemoteRadarMongoHandler
from engine.discovery.scraper.feed_fetcher import FETCHERS, fetch_all_remote_feeds
from engine.mail.email_verifier import verify_email

log = get_logger(__name__)

EXPORT_CSV = Path(data_path("exports", "remote_contract_jobs.csv"))
EXPORT_CSV_K8S = Path(data_path("exports", "remote_contract_jobs_k8s.csv"))


_TITLE_SUFFIX = ""    # set by --title so a narrow run never overwrites the full CSV
_SOURCES_SUFFIX = ""  # set when --sources limits the run, so the full CSV is never overwritten


def _export_path() -> Path:
    base = EXPORT_CSV_K8S if Config.KUBERNETES_MODE else EXPORT_CSV
    if _TITLE_SUFFIX:
        base = base.with_name(base.stem + _TITLE_SUFFIX + base.suffix)
    if _SOURCES_SUFFIX:
        base = base.with_name(base.stem + _SOURCES_SUFFIX + base.suffix)
    # A named profile gets its own file, so profiles running at the same time never overwrite each other's export
    profile = (Config.PROFILE_NAME or "default").strip().lower()
    return base if profile == "default" else base.with_name(f"{base.stem}_{profile}{base.suffix}")


_TITLE_GEO_LOCK = re.compile(
    r"\b(?:usa|us only|u\.s\.|united states|uk|united kingdom|canada|ireland|spain|portugal|germany|france|"
    r"poland|bulgaria|romania|netherlands|brazil|mexico|argentina|colombia|latam|emea|europe|eu|"
    r"australia|new zealand|philippines|japan|singapore|eligible in)\b"
)


_NON_TARGET_TITLES = (
    "account executive", "corporate counsel", "counsel", "executive assistant",
    "renewals manager", "revenue operations", "region head", "audio transcription",
    "sales", "recruiter", "talent acquisition", "marketing", "customer support",
    "technical support", "product support", "campus ambassador", "legal",
)
_SENIOR_TITLE_TERMS = (
    "senior", "sr.", "sr ", "lead", "principal", "staff",
    "director", "vp", "head of", "architect", "founding", "manager",
)


def _word_in(term: str, text: str) -> bool:
    term = term.strip().lower()
    if not term:
        return False
    return re.search(r"\b" + re.escape(term) + r"\b", text) is not None


def is_remote_job_relevant(job: dict) -> tuple[bool, str]:
    loc_low = (job.get("location") or "").strip().lower()
    if not job.get("eligible", True) or re.search(r"\b(?:eea|eu only|emea)\b", loc_low):
        return False, f"Geo restricted ({job.get('location', '')})"

    title = (job.get("title") or "").strip()
    desc = (job.get("description") or "").strip()
    title_low = title.lower()
    full_text = f"{title} {desc}".lower()

    # Skip candidate self-promo / "Who wants to be hired?" posts (e.g. "I'm a software engineer...")
    if re.search(
        r"\b(?:i['’]?m|i am)\s+(?:a|an)\s+(?:software|backend|frontend|full[- ]?stack|ai|ml|machine learning|data)"
        r"\s+(?:engineer|developer|scientist)\b",
        full_text,
    ) and not re.search(r"\b(?:we['’]?re|we are|is)\s+hiring\b|\bjoin\s+(?:our|us)\b", full_text):
        return False, f"Candidate self-promo post excluded: {title}"

    # Titles that are rarely anyone's target (sales/legal/support/raters), minus any with a word of the
    # profile's own titles: a support profile keeps "Customer Support", a sales profile keeps "Sales"
    own_words = BaseConfig.own_title_words()
    non_target_titles = [
        t for t in _NON_TARGET_TITLES if not any(word in own_words for word in t.split())
    ]
    # Country lock written in the title, e.g. "(Remote, UK)", "| USA |", "Remote Eligible in Bulgaria"
    if _TITLE_GEO_LOCK.search(title_low) and not re.search(r"\b(?:india|apac|asia|worldwide|anywhere|global)\b", title_low):
        return False, f"Geo restricted in title: {title}"

    if any(nt in title_low for nt in non_target_titles):
        return False, f"Off-target title excluded: {title}"

    # Title must name one of the profile's own roles (RR_TITLE_KEYWORDS, else its YOUR_ROLE titles)
    title_norm = re.sub(r"[/_\-&|,()]+", " ", title_low)
    if not any(_word_in(t, title_norm) for t in Config.TITLE_KEYWORDS):
        return False, f"Not one of your titles (RR_TITLE_KEYWORDS): {title}"
    # RR_EXCLUDE_TITLE_KEYWORDS, unless the title also has a word of RR_EXCLUDE_UNLESS
    # (e.g. exclude "machine learning" unless "platform": "ML Platform Engineer" stays)
    if any(t in title_low for t in Config.EXCLUDE_TITLE_KEYWORDS) and not any(
            _word_in(t, title_norm) for t in Config.EXCLUDE_UNLESS):
        return False, f"Excluded title (RR_EXCLUDE_TITLE_KEYWORDS): {title}"

    matched = [
        kw for kw in Config.TARGET_ROLE_KEYWORDS
        if (
            re.search(r"\b" + re.escape(kw.lower()) + r"\b", full_text)
            if len(kw.strip()) <= 4
            else kw.lower() in full_text
        )
    ]
    if not matched:
        return False, "No target keywords"

    if Config.KUBERNETES_MODE and not K8S_ROLE_REGEX.search(re.sub(r"[/_\-&]+", " ", full_text)):
        return False, "Not a DevOps/SRE/Platform/Cloud/K8s role"

    if Config.MAX_TARGET_EXPERIENCE <= 3.0:
        # minus words of the profile's own titles (a "Team Lead" profile keeps "Lead" titles)
        senior_terms = [t for t in _SENIOR_TITLE_TERMS if not any(word in own_words for word in t.split())]
        junior_terms = ["junior", "jr", "intern", "associate", "entry", "fresher", "new grad"]
        title_and_loc = f"{title_low} {loc_low}"
        has_jun = any(re.search(r"\b" + re.escape(t) + r"\b", title_low) for t in junior_terms)
        has_sen = any(re.search(r"\b" + re.escape(t) + r"\b", title_and_loc) for t in senior_terms)
        if has_sen and not has_jun:
            return False, f"Senior title excluded: {title}"

    min_exp = float(job.get("min_exp") or 0.0)
    if min_exp > Config.MAX_TARGET_EXPERIENCE:
        return False, f"Min exp {min_exp:.0f}y > {Config.MAX_TARGET_EXPERIENCE:.0f}y"

    return True, f"Matched: {matched[:3]}"


def _export_csv(jobs: list[dict]):
    out = _export_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["source", "job_type", "company", "title", "location", "salary", "apply_url", "emails", "posted_at"],
        )
        writer.writeheader()
        for j in jobs:
            writer.writerow({
                "source":    j.get("source", ""),
                "job_type":  j.get("job_type", ""),
                "company":   j.get("company", ""),
                "title":     j.get("title", ""),
                "location":  j.get("location", ""),
                "salary":    j.get("salary", ""),
                "apply_url": j.get("apply_url", ""),
                "emails":    ", ".join(j.get("emails", [])),
                "posted_at": j.get("posted_at", ""),
            })


def _norm_source(name: str) -> str:
    """'HN Hiring' / 'hn_hiring' -> 'hnhiring' so labels and CLI keys compare equal."""
    return re.sub(r"[^a-z]", "", (name or "").lower())


def print_status(db) -> None:
    """--status: what is saved and sent. Read-only: fetches nothing, sends nothing."""
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    contract = db.jobs.count_documents({"job_type": {"$in": ["contract", "freelance"]}})
    log.info(f"\n📊 REMOTE RADAR STATUS (profile: {BaseConfig.PROFILE_NAME} | DB: {Config.MONGO_DB})")
    log.info(f"  Jobs saved         : {db.jobs.count_documents({})} ({contract} contract/freelance)")
    log.info(f"  Emails found       : {db.emails.count_documents({})}"
             f" ({db.emails.count_documents({'status': 'pending'})} pending)")
    log.info(f"  Sent total / today : {db.sent.count_documents({})} / "
             f"{db.sent.count_documents({'sent_at': {'$gte': today}})} (max {Config.MAX_EMAILS_PER_DAY}/day)")


def run_pipeline(args=None):
    if args is None:
        args = parse_args()
    try:
        Config.load(getattr(args, "profile", None), kubernetes=bool(getattr(args, "kubernetes", False)))
    except ValueError as e:
        log.info(f"\n{e}")
        sys.exit(1)
    if getattr(args, "status", False):
        db = RemoteRadarMongoHandler(Config.MONGO_URI, Config.MONGO_DB,
                                     Config.RR_JOBS_COLLECTION, Config.RR_EMAILS_COLLECTION, Config.RR_SENT_COLLECTION)
        try:
            print_status(db)
        finally:
            db.close()
        return
    dry_run = bool(getattr(args, "dry_run", False)) or BaseConfig.DRY_RUN
    BaseConfig.DRY_RUN = dry_run
    if getattr(args, "apply_only", False) or getattr(args, "email_only", False):
        Config.SCRAPE_MODE = False
    if getattr(args, "scrape", False) or getattr(args, "scrape_only", False):
        Config.SCRAPE_MODE = True
    if getattr(args, "title", None):
        # --title devops  -> job TITLE must contain one of these words (overrides RR_TITLE_KEYWORDS)
        Config.TITLE_KEYWORDS = [t.strip().lower() for t in args.title.split(",") if t.strip()]
        global _TITLE_SUFFIX
        _TITLE_SUFFIX = "_title_" + "_".join(re.sub(r"[^a-z0-9]+", "", t) for t in Config.TITLE_KEYWORDS)
    only_sources = None
    if getattr(args, "sources", None):
        wanted = [x.strip().lower() for x in args.sources.split(",") if x.strip()]
        unknown = [x for x in wanted if x not in FETCHERS]
        if unknown:
            log.error(f"[CLI ERROR] Unknown source(s): {', '.join(unknown)}")
            log.info(f"            Available: {', '.join(FETCHERS)}")
            sys.exit(2)
        Config.SOURCES = wanted
        only_sources = {_norm_source(x) for x in wanted}
        global _SOURCES_SUFFIX
        _SOURCES_SUFFIX = "_" + "_".join(wanted)
    if getattr(args, "no_email", False) or getattr(args, "scrape_only", False):
        Config.SEND_EMAILS = False
    run_limit = getattr(args, "limit", None)  # per-run email cap; daily quota still applies

    start_time = datetime.now()
    Config.display()

    db = RemoteRadarMongoHandler(
        Config.MONGO_URI, Config.MONGO_DB,
        Config.RR_JOBS_COLLECTION, Config.RR_EMAILS_COLLECTION, Config.RR_SENT_COLLECTION,
    )

    # ── STEP 1: Fetch Global APIs / Load Backlog ─────────────────
    if Config.SCRAPE_MODE:
        log.info("\n[Step 1] Fetching Worldwide Remote, Contract & Freelance APIs...")
        all_jobs = fetch_all_remote_feeds(Config.SOURCES, keywords=Config.SEARCH_KEYWORDS,
                                          categories=Config.BOARD_CATEGORIES)
        eligible_fetched = [j for j in all_jobs if is_remote_job_relevant(j)[0]]
        new_saved = sum(1 for j in eligible_fetched if db.save_job(j))
        filtered_out = len(all_jobs) - len(eligible_fetched)
        log.info(
            f"[Step 1] 💾 {new_saved} new relevant jobs saved "
            f"({len(eligible_fetched) - new_saved} refreshed/duplicate, {filtered_out} filtered out)"
        )
    else:
        log.info("\n[Step 1] Loading saved jobs from MongoDB...")
        all_jobs = list(db.jobs.find({}))
        if only_sources:
            all_jobs = [j for j in all_jobs if _norm_source(j.get("source", "")) in only_sources]
        log.info(f"[Step 1] 📂 Loaded {len(all_jobs)} jobs")

    # ── STEP 2: Filter & Prioritize Contract / Freelance + Cleanup ─
    relevant = []
    rejected_ids: list[str] = []
    for j in all_jobs:
        if is_remote_job_relevant(j)[0]:
            relevant.append(j)
        elif j.get("job_id"):
            rejected_ids.append(j["job_id"])

    narrowed = Config.KUBERNETES_MODE or bool(getattr(args, "title", None))
    if Config.SCRAPE_MODE and not narrowed:
        rejected_ids.extend(
            doc["job_id"]
            for doc in db.jobs.find({})
            if doc.get("job_id") and not is_remote_job_relevant(doc)[0]
        )
    # --k8s is a narrower view: never delete normal-mode jobs just because they aren't Kubernetes roles
    cleaned_count = 0 if narrowed else db.clean_irrelevant_jobs(rejected_ids)
    if cleaned_count:
        log.info(f"[Step 2] 🧹 Cleaned {cleaned_count} irrelevant/ineligible jobs from rr_scraped_jobs")
    if Config.CONTRACT_FIRST:
        contracts = sorted([j for j in relevant if j.get("job_type") in ("contract", "freelance")],
                           key=lambda x: str(x.get("posted_at", "")), reverse=True)
        others = sorted([j for j in relevant if j.get("job_type") not in ("contract", "freelance")],
                        key=lambda x: str(x.get("posted_at", "")), reverse=True)
        relevant = contracts + others

    contract_count = sum(1 for j in relevant if j.get("job_type") in ("contract", "freelance"))
    log.info(f"\n[Step 2] 🎯 {len(relevant)} eligible global matches "
             f"({contract_count} Contract/Freelance | {len(all_jobs) - len(relevant)} skipped)")

    _export_csv(relevant)
    log.info(f"[Step 2] 📄 Exported {len(relevant)} worldwide links → {_export_path()}")

    # ── STEP 3: Save & MX-Verify Direct Recruiter Emails ─────────
    new_emails = 0
    for j in relevant:
        for em in j.get("emails", []):
            rec = {
                "email":     em,
                "company":   j.get("company", ""),
                "job_title": j.get("title", ""),
                "job_type":  j.get("job_type", ""),
                "source":    j.get("source", "Remote Job Board"),
                "post_text": j.get("description", "")[:1500],
                "apply_url": j.get("apply_url", ""),
            }
            if db.save_email(rec):
                new_emails += 1
    log.info(f"\n[Step 3] 📧 {new_emails} new direct founder/recruiter emails saved")

    verified: list[dict] = []
    if Config.SEND_EMAILS:
        pending = db.get_pending_emails(Config.EMAIL_COOLDOWN_DAYS)
        # Never email an address already emailed by ANY platform/profile
        if pending:
            from engine.mail.sent_registry import SentRegistry
            _registry = SentRegistry(BaseConfig.MONGO_URI, [BaseConfig.MONGO_DB])
            _repaired = _registry.mark_extracted_as_sent()
            pending, _dups = _registry.filter_unsent(pending)
            _registry.close()
            if _dups or _repaired:
                log.info(f"[Email] 🛡️  Skipped {_dups} already-emailed address(es) (marked {_repaired} stale record(s) as sent)")
        if only_sources:
            pending = [r for r in pending if _norm_source(r.get("source", "")) in only_sources]
        # Only email recruiters whose job still passes the DevOps/Cloud (or --k8s) filter
        pending = [r for r in pending if is_remote_job_relevant({
            "title": r.get("job_title", ""), "description": r.get("post_text", ""),
            "location": "", "eligible": True,
        })[0]]
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        sent_today = db.sent.count_documents({"sent_at": {"$gte": today}})
        email_quota = max(0, Config.MAX_EMAILS_PER_DAY - sent_today)
        if run_limit is not None:
            email_quota = min(email_quota, max(0, int(run_limit)))
        log.info(f"[Step 3] 📊 Sent today: {sent_today}/{Config.MAX_EMAILS_PER_DAY} | this run: up to {email_quota}")
        for rec in pending:
            if len(verified) >= email_quota:
                break
            em = rec.get("email", "")
            ok, reason = verify_email(em)
            if ok:
                verified.append(rec)
            elif em:
                db.mark_email_invalid(em, reason or "invalid_mx")
        log.info(f"[Step 3] ✅ {len(verified)} MX-verified emails ready (dry_run={dry_run})")
    else:
        log.info("[Step 3] ⏭️  Emailing skipped (--no-email / --scrape-only)")

    # ── STEP 4: Cold Email Dispatch ──────────────────────────────
    sent_count = 0
    if verified and not dry_run and not (Config.SMTP_EMAIL and Config.SMTP_PASSWORD):
        log.warning("[Step 4] ⚠️  SMTP_EMAIL / SMTP_PASSWORD not set — skipping send")
    elif verified and not dry_run:
        from engine.ai.email_writer import generate_email_content
        from engine.mail.smtp_handler import SMTPHandler
        mailer = SMTPHandler(source="remote_radar")
        if mailer.delivery == "drafts" and not mailer.test_connection():
            log.warning("[Step 4] ❌ Drafts folder unavailable (IMAP login) — no emails drafted")
            verified = []

        for i, rec in enumerate(verified, 1):
            em = rec["email"]
            comp = rec.get("company", "")
            jtitle = rec.get("job_title", "")
            jtype = rec.get("job_type", "")
            src = rec.get("source", "Remote Job Board")
            ctx = f"Role ({jtype}): {jtitle}\n{rec.get('post_text', '')}" if jtitle else rec.get("post_text", "")

            log.info(f"[Mailer] [{i}/{len(verified)}] Generating {src} pitch for {em}...")
            subject, body = generate_email_content(ctx, comp, source=src)
            res = mailer.send_email(em, subject, body)
            if res.get("status") == "drafted":
                db.emails.update_one({"email": em}, {"$set": {"status": "drafted"}})
                continue                                # saved to Drafts — nothing sent
            if res.get("status") == "skipped_duplicate":
                db.emails.update_one({"email": em}, {"$set": {"status": "sent"}})
                continue
            if res.get("status") == "sent":
                db.log_sent_email(em, subject, comp, source=src)
                sent_count += 1
                log.info(f"[Mailer] ✉️  Sent to {em}")
            else:
                err = res.get("error") or ""
                if res.get("permanent_failure"):
                    db.mark_email_invalid(em, err[:100])
                log.warning(f"[Mailer] ❌ Failed {em}: {err}")
            if i < len(verified):
                mailer._human_send_delay()
    elif dry_run and verified:
        from engine.ai.email_writer import generate_email_content
        for i, rec in enumerate(verified[:10], 1):
            ctx = f"Role ({rec.get('job_type', '')}): {rec.get('job_title', '')}\n{rec.get('post_text', '')}"
            subject, body = generate_email_content(ctx, rec.get("company", ""), source=rec.get("source") or "a remote job board")
            log.info(f"  [Dry-Run Email {i}] {rec['email']} | {rec.get('source')} | {rec.get('company')} — {rec.get('job_title')}")
            log.info(f"      Subject: {subject}")
            log.info(f"      {body[:200].replace(chr(10), ' ')}...")

    # Preview top 15 matches
    log.info("\n🔗 TOP WORLDWIDE REMOTE / CONTRACT / FREELANCE MATCHES:")
    for i, j in enumerate(relevant[:15], 1):
        log.info(f"  {i:2d}. [{j['source']} | {j['job_type'].upper()}] {j['company']} — {j['title']} ({j['location']})")
        log.info(f"      {j['apply_url']}")

    if getattr(args, "open", False) and relevant:
        import webbrowser
        limit = getattr(args, "limit", None)
        n = len(relevant) if not limit else min(len(relevant), int(limit))
        log.info("")
        log.info(f"🌐 Opening {n} job link(s) in your browser...")
        for j in relevant[:n]:
            if j.get("apply_url"):
                webbrowser.open_new_tab(j["apply_url"])

    elapsed = str(datetime.now() - start_time).split(".")[0]
    log.info(f"\n[Remote Radar] 🏁 Done in {elapsed} | Total matched: {len(relevant)} | Emails sent: {sent_count}")
    db.close()


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Global Remote, Contract & Freelance Job Radar")
    parser.add_argument("--profile", type=str, default=None, help="Profile under profiles/<name>/profile.env")
    parser.add_argument("--dry-run", action="store_true", help="Fetch, filter, export CSV and preview emails without sending")
    parser.add_argument("--apply-only", "--backlog-only", dest="apply_only", action="store_true",
                        help="Skip API fetch; use jobs already in MongoDB")
    parser.add_argument("--scrape-only", action="store_true", help="Fetch, filter & export CSV only (no emails)")
    parser.add_argument("--limit", "--max", type=int, default=None, help="Max emails to send this run")
    parser.add_argument("--no-email", action="store_true", help="Skip cold emails")
    parser.add_argument("--sources", type=str, default=None,
                        help=f"Only these job boards, comma-separated (e.g. himalayas). Available: {', '.join(FETCHERS)}")
    parser.add_argument("--open", action="store_true", help="Open every matched job link in your browser")
    parser.add_argument("--title", type=str, default=None,
                        help="Job title must contain one of these words, comma-separated (e.g. devops or devops,sre)")
    parser.add_argument("--kubernetes", "--k8s", dest="kubernetes", action="store_true",
                        help="Kubernetes roles only")
    parser.add_argument("--status", "--stats", action="store_true",
                        help="Show saved jobs, found emails and emails sent, then exit (fetches and sends nothing)")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    setup_logging("remote_radar", args.profile, to_file=not getattr(args, "status", False))
    run_pipeline(args)
