"""
personal/naukri/main.py
─────────────────────────────────────────────────────────────────
Naukri AI Job Application Automator
Scrape → Filter → Auto-Apply (Native) + Recruiter Email → Send
─────────────────────────────────────────────────────────────────

All candidate data (name, contacts, CTC, notice period, location, skills...)
comes from the active profile: root .env or profiles/<name>/profile.env.

Usage:
  python main.py --naukri                       # = job-applier --naukri
  python main.py --naukri --profile sidharth
  python main.py --naukri --profile sidharth --k8s --dry-run
  python -m personal.naukri.main --profile sidharth   # this module alone (Naukri flags only)
"""

import argparse
import random
import re
import sys
import time
from datetime import UTC, datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

from engine.ai.relevance_filter import K8S_ROLE_REGEX
from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger, setup_logging
from engine.core.recency import latest_days, latest_days_arg, latest_flag, latest_span
from engine.mail.email_verifier import verify_email
from personal.naukri.config import NaukriConfig as Config
from personal.naukri.database.mongo_handler import NaukriMongoHandler
from personal.naukri.recency import LATEST_HOURS, ago, job_age_for, newest_first, posted_within
from personal.naukri.session.session_manager import get_authenticated_browser, session_file

log = get_logger(__name__)


def print_banner():
    mode_desc = "🟢 MODE: LIVE SCRAPING & APPLY" if Config.SCRAPE_MODE else "🟡 MODE: BACKLOG MODE (MongoDB Jobs)"
    log.info("""
╔══════════════════════════════════════════════════════════╗
║         Naukri AI Job Application Automator              ║
║         Scrape → Filter → Auto-Apply + Email → Send      ║
╚══════════════════════════════════════════════════════════╝
    """)
    log.info(f"┌{'─' * 53}┐")
    log.info(f"│  {mode_desc:<51}│")
    log.info(f"└{'─' * 53}┘")


def print_step(step_num: int, title: str):
    log.info(f"\n{'=' * 55}")
    log.info(f"  STEP {step_num}: {title.upper()}")
    log.info(f"{'=' * 55}")


def _kw_match(kw: str, text: str) -> bool:
    kw = kw.lower().strip()
    if not kw:
        return False
    if len(kw) <= 4:
        return re.search(r"\b" + re.escape(kw) + r"\b", text) is not None
    return kw in text


def is_job_relevant(job: dict, target_keywords: list[str], max_exp: float) -> bool:
    """Filter by role keywords, seniority, max experience (and Kubernetes role in --k8s mode)."""
    return not relevance_problem(job, target_keywords, max_exp)


def relevance_problem(job: dict, target_keywords: list[str], max_exp: float) -> str:
    """Why a job is left out ('' when it fits): not your role, a senior title, more experience, not Kubernetes."""
    title = (job.get("title") or "").strip()
    title_lower = title.lower()
    text = f"{title} {job.get('description', '')} {job.get('post_text', '')}".lower()

    if not any(_kw_match(kw, text) for kw in target_keywords):
        return "not your role"

    if Config.KUBERNETES_MODE:
        normalized = re.sub(r"[/_\-&]+", " ", text)
        if not K8S_ROLE_REGEX.search(normalized):
            return "not a Kubernetes role"

    if max_exp <= 3.0:
        senior = ["senior", "sr.", "sr", "lead", "principal", "staff", "director", "vp", "head of", "chief", "architect", "manager"]
        senior = [w for w in senior if w not in BaseConfig.own_title_words()]   # e.g. a manager's own "manager"
        junior = ["junior", "jr", "intern", "associate", "entry", "fresher", "trainee"]
        has_jun = any(re.search(r"\b" + re.escape(i) + r"\b", title_lower) for i in junior)
        has_sen = any(re.search(r"\b" + re.escape(i) + r"\b", title_lower) for i in senior)
        if has_sen and not has_jun:
            return "senior title"

    min_exp = job.get("min_exp") or 0.0
    try:
        if float(min_exp) > max_exp:
            return "needs more experience"
    except (TypeError, ValueError):
        pass
    return ""


EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
IGNORE_EMAIL_DOMAINS = {"naukri.com", "infoedge.com", "example.com", "company.com", "domain.com", "w3.org"}


def extract_emails_from_text(text: str) -> list[str]:
    clean = []
    for e in EMAIL_REGEX.findall(text or ""):
        if e.split("@")[-1].lower() not in IGNORE_EMAIL_DOMAINS and len(e) < 60:
            clean.append(e.lower())
    return list(set(clean))


def apply_queue(not_applied: list[dict], relevant_ids: set, remaining: int, sort: str = "latest") -> list[dict]:
    """The jobs to apply to this run: relevant, not applied yet, newest posted first (sort=latest), capped."""
    pending = [j for j in not_applied if j.get("job_id") in relevant_ids]
    if sort == "latest":
        pending = newest_first(pending)
    return pending[:max(0, remaining)]


def print_status(db: NaukriMongoHandler):
    log.info("\n" + "=" * 55)
    log.info(f"  📊 NAUKRI STATUS (DB: {Config.MONGO_DB})")
    log.info("=" * 55)
    log.info(f"  Jobs in DB          : {db.jobs.count_documents({})}")
    for st in ("applied", "already_applied", "external_ats", "closed", "failed", "limit_reached"):
        log.info(f"  Applications [{st:<15}]: {db.applied.count_documents({'status': st})}")
    log.info(f"  Applied (last 24h)  : {db.get_applies_last_24h()} / {Config.MAX_APPLIES_PER_DAY}")
    log.info(f"  Unapplied backlog   : {len(db.get_jobs_not_applied(Config.APPLY_COOLDOWN_DAYS))}")
    log.info(f"  Recruiter emails    : {db.emails.count_documents({})}")
    log.info(f"  Emails sent         : {db.sent.count_documents({})}")
    log.info("=" * 55)


def run_pipeline(args=None):
    if args is None:
        args = parse_args()

    kubernetes = bool(getattr(args, "kubernetes", False))
    try:
        Config.load(getattr(args, "profile", None), kubernetes=kubernetes)
    except ValueError as e:
        log.info(f"\n{e}")
        sys.exit(1)

    dry_run = bool(getattr(args, "dry_run", False)) or BaseConfig.DRY_RUN
    BaseConfig.DRY_RUN = dry_run
    Config.DRY_RUN = dry_run
    if getattr(args, "apply_only", False) or getattr(args, "email_only", False):
        Config.SCRAPE_MODE = False
    if getattr(args, "scrape", False) or getattr(args, "scrape_only", False):
        Config.SCRAPE_MODE = True
    scrape_only = bool(getattr(args, "scrape_only", False))
    email_only = bool(getattr(args, "email_only", False))
    if getattr(args, "no_email", False):
        Config.SEND_EMAILS = False
    run_limit = getattr(args, "limit", None)  # per-run cap; the 24h quota still applies
    from personal.naukri.locations import job_in, parse_locations
    run_places = parse_locations(getattr(args, "location", None))   # --location: this run's places only
    if run_places:
        Config.LOCATIONS = run_places
        log.info(f"[Naukri] 📍 This run: jobs in {', '.join(run_places)} only (--location; NAUKRI_LOCATIONS not used)")
    if getattr(args, "headed", False):
        Config.HEADLESS = False
    days = latest_days(getattr(args, "latest", None))     # --latest [DAYS]: 1 = the last 24 hours
    latest, hours = days > 0, days * LATEST_HOURS
    if latest:                                     # Naukri's own "posted within" search, newest first, then each card
        Config.LATEST_DAYS = days
        Config.FRESHNESS_DAYS = job_age_for(days)
        Config.SORT = "latest"
        log.info(f"[Naukri] 🕐 {latest_flag(days)}: only jobs posted in the last {latest_span(days)} this run "
                 "(older saved jobs wait for a normal run)")

    if getattr(args, "status", False):
        db = NaukriMongoHandler(
            Config.MONGO_URI, Config.MONGO_DB,
            Config.NAUKRI_JOBS_COLLECTION, Config.NAUKRI_APPLIED_COLLECTION,
            Config.NAUKRI_EMAILS_COLLECTION, Config.NAUKRI_SENT_COLLECTION,
        )
        print_status(db)
        db.close()
        return

    start_time = datetime.now(UTC)
    print_banner()
    Config.display()
    candidate = Config.candidate()

    will_apply = Config.AUTO_APPLY and not scrape_only and not email_only
    if will_apply and not dry_run:
        missing = BaseConfig.missing_screening_fields()
        if missing:
            log.error("\n[CONFIG ERROR] Naukri auto-apply needs these profile fields (used to answer screening forms):")
            for k in missing:
                log.info(f"   - {k}")
            log.info("Set them in your profile env, or run with --dry-run / --scrape-only.")
            sys.exit(1)

    if not session_file().exists():
        save_cmd = ("python scripts/naukri_login.py"
                    f"{' --profile ' + Config.PROFILE_NAME if Config.PROFILE_NAME != 'default' else ''}")
        if will_apply and not dry_run:
            # Without a login Naukri never shows the Apply button — every job would just time out
            log.error("\n[SESSION ERROR] No saved Naukri login for this profile — cannot apply.")
            log.info(f"   Log in once:  {save_cmd}")
            log.info("   (Scraping works without login: add --scrape-only or --dry-run.)")
            sys.exit(1)
        log.warning("\n⚠️  No saved Naukri session cookies for this profile.")
        log.info(f"   Run: {save_cmd}\n")

    log.info("\n[Init] Connecting to MongoDB...")
    db = NaukriMongoHandler(
        Config.MONGO_URI, Config.MONGO_DB,
        Config.NAUKRI_JOBS_COLLECTION, Config.NAUKRI_APPLIED_COLLECTION,
        Config.NAUKRI_EMAILS_COLLECTION, Config.NAUKRI_SENT_COLLECTION,
    )

    scraped_jobs: list[dict] = []
    relevant: list[dict] = []
    applied_count = external_count = emails_sent_count = 0
    external_jobs: list[dict] = []             # "Apply on company site" jobs: listed at the end to apply yourself

    if not email_only:
        # ── STEP 1: Job Discovery ────────────────────────────────
        if Config.SCRAPE_MODE:
            print_step(1, "SCRAPE JOBS FROM NAUKRI.COM")
            from personal.naukri.scraper.job_scraper import scrape_naukri_jobs
            playwright, browser, _context, page = get_authenticated_browser(headless=Config.HEADLESS)
            try:
                scraped_jobs = scrape_naukri_jobs(
                    page,
                    keywords=Config.KEYWORDS,
                    locations=Config.LOCATIONS,
                    max_target_exp=Config.MAX_TARGET_EXPERIENCE,
                    freshness_days=Config.FRESHNESS_DAYS,
                    max_per_keyword=Config.MAX_POSTS_PER_KEYWORD,
                    pages_per_search=Config.PAGES_PER_SEARCH,
                    sort=Config.SORT,
                    max_age_hours=hours if latest else None,
                )
                new_saved = filtered_out = 0
                why: dict[str, int] = {}
                for j in scraped_jobs:
                    problem = relevance_problem(j, Config.TARGET_ROLE_KEYWORDS, Config.MAX_TARGET_EXPERIENCE)
                    if problem:
                        why[problem] = why.get(problem, 0) + 1
                        filtered_out += 1
                        continue
                    if db.save_job(j):
                        new_saved += 1
                    if j.get("is_already_applied"):
                        db.save_application({
                            "job_id": j.get("job_id"), "title": j.get("title"), "company": j.get("company"),
                            "status": "already_applied", "message": "Detected as already applied on search card",
                        })
                reasons = ", ".join(f"{n} {r}" for r, n in sorted(why.items(), key=lambda kv: -kv[1]))
                log.info(f"[Pipeline] 💾 {new_saved} new relevant jobs saved "
                         f"(out of {len(scraped_jobs)} scraped, {filtered_out} filtered out"
                         + (f": {reasons}" if reasons else "") + ")")
            finally:
                browser.close()
                playwright.stop()
        else:
            print_step(1, "LOAD JOBS FROM MONGODB (SCRAPING SKIPPED)")
            scraped_jobs = list(db.jobs.find())
            log.info(f"[Pipeline] 📂 Loaded {len(scraped_jobs)} existing jobs from MongoDB backlog")

        # ── STEP 2: Filter ───────────────────────────────────────
        print_step(2, "FILTER BY RELEVANCY & EXPERIENCE")
        skipped = 0
        for j in scraped_jobs:
            if is_job_relevant(j, Config.TARGET_ROLE_KEYWORDS, Config.MAX_TARGET_EXPERIENCE):
                relevant.append(j)
            else:
                skipped += 1
        if run_places:
            before = len(relevant)
            relevant = [j for j in relevant if job_in(j, run_places)]
            log.info(f"[Filter] 📍 {len(relevant)}/{before} of them are in {', '.join(run_places)} (--location)")
        if latest and not Config.SCRAPE_MODE:
            # saved jobs (--apply-only) need a posting time inside the window. This run's own jobs were checked when
            # their card was read (checking again minutes later would drop a card right at the edge, "1 Day Ago")
            before = len(relevant)
            relevant = [j for j in relevant if posted_within(j, hours)]
            log.info(f"[Filter] 🕐 {len(relevant)}/{before} saved jobs were posted in the last {latest_span(days)} "
                     f"({latest_flag(days)})")
        relevant_ids = {j.get("job_id") for j in relevant}
        log.info(f"[Filter] 🎯 {len(relevant)} jobs match your profile ({skipped} skipped)")

        # ── STEP 3: Auto-Apply ───────────────────────────────────
        if scrape_only:
            log.info("\n[Apply] ⏭️  --scrape-only — skipping apply & email")
        elif not Config.AUTO_APPLY:
            log.info("\n[Apply] ⏭️  NAUKRI_AUTO_APPLY=false — skipping native apply")
        elif relevant:
            print_step(3, f"AUTO-APPLY TO NAUKRI JOBS (max {Config.MAX_APPLIES_PER_DAY}/24h)")
            applied_24h = db.get_applies_last_24h()
            remaining = max(0, Config.MAX_APPLIES_PER_DAY - applied_24h)
            if run_limit is not None:
                remaining = min(remaining, max(0, int(run_limit)))
            pending = apply_queue(db.get_jobs_not_applied(Config.APPLY_COOLDOWN_DAYS), relevant_ids, remaining,
                                  Config.SORT)
            log.info(f"[Apply] 📊 24h quota: {applied_24h}/{Config.MAX_APPLIES_PER_DAY} used"
                  f"{f' | run limit {run_limit}' if run_limit is not None else ''} | {len(pending)} queued"
                  f"{' (newest first)' if Config.SORT == 'latest' else ''}")

            if dry_run:
                for i, job in enumerate(pending, 1):
                    when = ago(job)
                    log.info(f"  [DryRun {i}] {job.get('title')} @ {job.get('company')}"
                             f"{f' · {when}' if when else ''} | {job.get('apply_url')}")
                log.info("[Apply] 🧪 Dry run — no applications submitted")
            elif pending:
                from personal.naukri.scraper.auto_apply import auto_apply_to_job
                limit_hit = False
                queued_at = datetime.now(UTC)
                p2, browser2, _context2, page2 = get_authenticated_browser(headless=Config.HEADLESS)
                try:
                    for i, job in enumerate(pending, 1):
                        title, company = job.get("title", ""), job.get("company", "")
                        when = ago(job)
                        log.info(f"\n[Apply] [{i}/{len(pending)}] {title} @ {company}{f' · {when}' if when else ''}")
                        if db.handled_since(job.get("job_id", ""), queued_at):
                            log.info("[Apply] ⏭️  Already handled by another run (other profile / terminal) — skipping")
                            continue
                        try:
                            result = auto_apply_to_job(page2, job, candidate)
                        except Exception as err:
                            log.warning(f"[Apply] ⚠️  Error: {err}")
                            continue
                        db.save_application(result)
                        if result.get("description"):
                            db.jobs.update_one({"job_id": job.get("job_id")},
                                               {"$set": {"description": result["description"]}})
                        for em in result.get("emails", []):
                            if db.save_email({"email": em, "company": company, "title": title,
                                              "post_text": (result.get("description") or "")[:1500],
                                              "source": "naukri_job_page"}):
                                log.info(f"[Apply] 📧 Discovered recruiter email: {em}")

                        status, msg = result.get("status", ""), result.get("message", "")
                        if status == "applied":
                            applied_count += 1
                            log.info(f"[Apply] ✅ Applied: {msg}")
                        elif status == "external_ats":
                            external_count += 1
                            external_jobs.append({**job, "company_site_url": result.get("company_site_url", "")})
                            log.info(f"[Apply] 🔗 External ATS → {msg[:80]}")
                        elif status in ("limit_reached", "limit_exceeded"):
                            log.info(f"\n[Apply] 🛑 Naukri daily apply limit reached: {msg}")
                            limit_hit = True
                            break
                        elif status == "already_applied":
                            log.info("[Apply] ⏭️  Already applied")
                        elif status == "closed":
                            log.info(f"[Apply] 🔒 Job closed — {msg}")
                        else:
                            log.warning(f"[Apply] ❌ Failed: {msg}")
                        time.sleep(random.uniform(Config.DELAY_BETWEEN_ACTIONS, Config.DELAY_BETWEEN_ACTIONS + 2))
                finally:
                    browser2.close()
                    p2.stop()
                log.info(f"\n[Apply] 🏁 Applied: {applied_count} | External ATS: {external_count}")
                if limit_hit:
                    log.info("[Apply] Resume tomorrow after Naukri resets your quota.")
            else:
                log.info("[Apply] ✅ All relevant jobs already applied or on cooldown")

        # ── STEP 4: Extract recruiter emails from descriptions ───
        print_step(4, "EXTRACT RECRUITER EMAILS FROM JOB DESCRIPTIONS")
        new_emails = 0
        for job in relevant:
            for em in extract_emails_from_text(job.get("description", "")):
                if db.save_email({"email": em, "company": job.get("company", ""), "title": job.get("title", ""),
                                  "post_text": (job.get("description") or "")[:1500],
                                  "source": "naukri_description"}):
                    new_emails += 1
        log.info(f"[Pipeline] 💾 {new_emails} new recruiter emails saved")

    # ── STEP 5 & 6: Verify + AI email ────────────────────────────
    if scrape_only or not Config.SEND_EMAILS:
        log.info("\n[Email] ⏭️  Recruiter emailing skipped" + (" (--no-email)" if not Config.SEND_EMAILS else ""))
    else:
        print_step(5, "VERIFY RECIPIENT EMAILS (DNS & MX)")
        pending_emails = db.get_pending_emails(Config.EMAIL_COOLDOWN_DAYS)
        # Never email an address already emailed by ANY platform/profile
        if pending_emails:
            from engine.mail.sent_registry import SentRegistry
            _registry = SentRegistry(BaseConfig.MONGO_URI, [BaseConfig.MONGO_DB])
            _repaired = _registry.mark_extracted_as_sent()
            pending_emails, _dups = _registry.filter_unsent(pending_emails)
            _registry.close()
            if _dups or _repaired:
                log.info(f"[Email] 🛡️  Skipped {_dups} already-emailed address(es) (marked {_repaired} stale record(s) as sent)")
        if Config.KUBERNETES_MODE:
            before = len(pending_emails)
            pending_emails = [e for e in pending_emails
                              if is_job_relevant(e, Config.TARGET_ROLE_KEYWORDS, Config.MAX_TARGET_EXPERIENCE)]
            log.info(f"[Email] ☸️  Kubernetes filter: {len(pending_emails)}/{before} recruiter emails are K8s roles")
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        sent_today = db.sent.count_documents({"sent_at": {"$gte": today}})
        email_quota = max(0, Config.MAX_EMAILS_PER_DAY - sent_today)
        log.info(f"[Email] 📊 Sent today: {sent_today}/{Config.MAX_EMAILS_PER_DAY} ({email_quota} remaining)")
        verified: list[dict] = []
        for item in pending_emails:
            if len(verified) >= email_quota:
                break
            em = item.get("email")
            ok, reason = verify_email(em) if em else (False, "empty")
            if ok:
                verified.append(item)
                log.info(f"[Verifier] ✅ {em}")
            elif em:
                db.mark_email_invalid(em, reason or "invalid_mx")
                log.warning(f"[Verifier] ❌ {em} → {reason}")
        log.info(f"[Pipeline] 🎯 {len(verified)} verified emails ready")

        if verified:
            from engine.ai.email_writer import generate_email_content
            print_step(6, f"GENERATE AI EMAILS{' (DRY RUN)' if dry_run else ' & SEND'} ({len(verified)})")
            mailer = None
            if not dry_run:
                if not (Config.SMTP_EMAIL and Config.SMTP_PASSWORD):
                    log.warning("[Email] ⚠️  SMTP_EMAIL / SMTP_PASSWORD not set — skipping send")
                    verified = []
                else:
                    from engine.mail.smtp_handler import SMTPHandler
                    mailer = SMTPHandler(source="naukri")
                    if verified and mailer.delivery == "drafts" and not mailer.test_connection():
                        log.warning("[Email] ❌ Drafts folder unavailable (IMAP login) — no emails drafted")
                        verified = []
            for idx, item in enumerate(verified, 1):
                to, company = item["email"], item.get("company", "")
                role = item.get("title", "") or Config.YOUR_ROLE
                context_text = f"Job: {role} at {company} (Naukri)\n{item.get('post_text', '')}"
                subject, body = generate_email_content(context_text, company, source="Naukri.com")
                if dry_run or mailer is None:          # no mailer only on dry runs (no SMTP → nothing to send)
                    log.info(f"\n[DryRun] [{idx}] To: {to} | Subject: {subject}")
                    log.info(f"[DryRun] {body[:220].replace(chr(10), ' ')}...")
                    continue
                res = mailer.send_email(to, subject, body)
                if res.get("status") == "drafted":
                    db.emails.update_one({"email": to}, {"$set": {"status": "drafted"}})
                    continue                            # saved to Drafts — nothing sent
                if res.get("status") == "skipped_duplicate":
                    db.emails.update_one({"email": to}, {"$set": {"status": "sent"}})
                    continue
                if res.get("status") == "sent":
                    db.log_sent_email(to, subject, company)
                    emails_sent_count += 1
                    log.info(f"[Email] ✉️  Sent to {to}")
                else:
                    error = res.get("error") or ""
                    if res.get("permanent_failure"):
                        db.mark_email_invalid(to, error[:100])
                    log.warning(f"[Email] ❌ Failed {to}: {error}")
                    if "daily" in error.lower() or "auth" in error.lower():
                        break
                if idx < len(verified):
                    mailer._human_send_delay()

    elapsed = str(datetime.now(UTC) - start_time).split(".")[0]
    log.info("\n" + "=" * 55)
    log.info("  ✅ NAUKRI PIPELINE COMPLETE" + ("  (DRY RUN)" if dry_run else ""))
    log.info("=" * 55)
    log.info(f"  Jobs Scraped/Loaded : {len(scraped_jobs)}")
    log.info(f"  Relevant            : {len(relevant)}")
    log.info(f"  Native Applied      : {applied_count}")
    log.info(f"  External ATS        : {external_count}")
    log.info(f"  Emails Sent         : {emails_sent_count}")
    log.info(f"  Time Elapsed        : {elapsed}")
    log.info("=" * 55)
    show_external_jobs(external_jobs)
    if external_jobs:
        csv = export_external_jobs(db)
        if csv:
            log.info(f"  📄 Every company-site job saved so far (newest first): {csv}")
    db.close()
    if external_jobs and Config.APPLY_COMPANY_SITES:
        apply_on_company_sites(dry_run, latest_days=days)
    elif external_jobs:
        log.info("  💡 To apply on those company sites too: python main.py --ats-apply naukri "
                 f"--profile {BaseConfig.PROFILE_NAME or 'you'} (or NAUKRI_APPLY_COMPANY_SITES=true)")


def show_external_jobs(jobs: list[dict]) -> None:
    """The jobs Naukri can't apply to for you ("Apply on company site"), with the links to apply yourself."""
    if not jobs:
        return
    log.info(f"\n  🔗 APPLY ON THE COMPANY SITE YOURSELF ({len(jobs)})")
    log.info("  " + "-" * 53)
    for i, j in enumerate(jobs, 1):
        when = ago(j)
        place = f" · {j['location']}" if j.get("location") else ""
        log.info(f"  {i:>2}. {j.get('title', '')} @ {j.get('company', '')}{place}{f' · {when}' if when else ''}")
        if j.get("company_site_url"):
            log.info(f"      Company site : {j['company_site_url']}")
        log.info(f"      Naukri page  : {j.get('apply_url', '')}")
    log.info("  " + "-" * 53)


def apply_on_company_sites(dry_run: bool, latest_days: int = 0) -> None:
    """NAUKRI_APPLY_COMPANY_SITES=true: apply on the company sites now, as `--ats-apply naukri` (its own run, log and
    limits; Workday and other sites get an account with CAREER_ACCOUNT_EMAIL). latest_days (--latest [DAYS]): only
    jobs posted in that window there too."""
    import subprocess
    from pathlib import Path

    cmd = [sys.executable, str(Path(__file__).resolve().parents[2] / "main.py"), "--ats-apply", "naukri"]
    if BaseConfig.PROFILE_NAME and BaseConfig.PROFILE_NAME != "default":
        cmd += ["--profile", BaseConfig.PROFILE_NAME]
    if Config.COMPANY_SITES_LIMIT > 0:
        cmd += ["--limit", str(Config.COMPANY_SITES_LIMIT)]
    if dry_run:
        cmd.append("--dry-run")
    if latest_days:
        cmd += ["--latest", str(latest_days)]
    log.info("\n  🌐 Applying on the company sites (--ats-apply naukri"
             + (f" {latest_flag(latest_days)}" if latest_days else "") + ")…")
    try:
        proc = subprocess.Popen(cmd)
    except Exception as e:
        log.warning(f"[Naukri] ⚠️  Could not start the company-site applies: {type(e).__name__}")
        return
    try:
        proc.wait()
    except KeyboardInterrupt:
        # Ctrl+C reaches both runs: give the company-site run time to stop cleanly (it saves as it goes)
        try:
            proc.wait(timeout=60)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            proc.kill()
        log.info("  ⏹  Company-site applies stopped (Ctrl+C): the jobs handled so far are saved.")


def export_external_jobs(db) -> str:
    """exports/naukri_external_apply[_profile].csv: every company-site job saved (newest first), to work through."""
    try:
        from pathlib import Path

        from engine.core.paths import data_path
        from engine.radar.digest import write_csv
        docs = list(db.applied.find({"status": "external_ats"}, {"_id": 0}).sort("applied_at", -1))
        jobs = {j.get("job_id"): j for j in db.jobs.find({"job_id": {"$in": [d.get("job_id") for d in docs]}},
                                                          {"_id": 0, "job_id": 1, "location": 1, "posted_date": 1})}
        rows = [{"found_at": d["applied_at"].strftime("%Y-%m-%d %H:%M") if d.get("applied_at") else "",
                 "title": d.get("title", ""), "company": d.get("company", ""),
                 "location": jobs.get(d.get("job_id"), {}).get("location", ""),
                 "posted": jobs.get(d.get("job_id"), {}).get("posted_date", ""),
                 "company_site_url": d.get("company_site_url", ""), "naukri_url": d.get("apply_url", "")}
                for d in docs]
        p = Config.PROFILE_NAME
        name = "naukri_external_apply" + ("" if not p or p == "default" else f"_{p}") + ".csv"
        return str(write_csv(Path(data_path("exports")) / name, rows,
                             ("found_at", "title", "company", "location", "posted", "company_site_url", "naukri_url")))
    except Exception as e:
        log.warning(f"[Naukri] ⚠️  Could not write the company-site jobs CSV: {type(e).__name__}")
        return ""


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Naukri AI Job Application Automator")
    parser.add_argument("--profile", type=str, default=None, help="Profile under profiles/<name>/profile.env")
    parser.add_argument("--dry-run", action="store_true", help="Scrape & filter; preview applies and emails without submitting")
    parser.add_argument("--apply-only", "--backlog-only", dest="apply_only", action="store_true",
                        help="Skip scraping; apply to unapplied jobs already in MongoDB")
    parser.add_argument("--scrape-only", action="store_true", help="Scrape & save jobs only (no apply, no email)")
    parser.add_argument("--email-only", action="store_true", help="Only email pending recruiter emails from MongoDB")
    parser.add_argument("--limit", "--max", type=int, default=None, help="Max applications this run")
    parser.add_argument("--no-email", action="store_true", help="Skip recruiter cold emails")
    parser.add_argument("--headed", action="store_true", help="Show browser (default for Naukri anyway)")
    parser.add_argument("--kubernetes", "--k8s", dest="kubernetes", action="store_true",
                        help="Kubernetes roles only (K8s search keywords + K8s relevance filter)")
    parser.add_argument("--status", "--stats", action="store_true", help="Show Naukri DB stats and exit")
    parser.add_argument("--location", type=str, default=None,
                        help="Only jobs in these places this run, e.g. Pune or \"Bangalore, remote\" "
                             "(replaces NAUKRI_LOCATIONS; also limits --apply-only to saved jobs there)")
    parser.add_argument("--latest", nargs="?", const=1, default=None, type=latest_days_arg, metavar="DAYS",
                        help="Only jobs posted in the last DAYS days this run (default 1 = the last 24 hours; 1-30): "
                             "Naukri's 'posted within' search, newest first, then each card's posted label; with "
                             "--apply-only, saved jobs posted in that window")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    setup_logging("naukri", args.profile, to_file=not getattr(args, "status", False))
    run_pipeline(args)
