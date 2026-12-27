"""
personal/wellfound/main.py
─────────────────────────────────────────────────────────────────
Wellfound AI Job Application Automator
Scrape → Filter → Auto-Apply (native) + Recruiter Cold Outreach
─────────────────────────────────────────────────────────────────

Features & CLI Modes:
  --apply-only   Apply directly to unapplied jobs already in MongoDB (skips scraping)
  --scrape-only  Scrape new listings into MongoDB without applying
  --status       Show MongoDB backlog, application breakdown, and next unapplied jobs
  --limit N      Apply to at most N jobs in this run (e.g. --limit 20)
  --dry-run      Preview application notes and screening without submitting
  --no-email     Skip recruiter email extraction & SMTP cold emailing
  --all-roles    Apply to all unapplied jobs (bypass keyword filters)
  --profile P    Load candidate profile from profiles/<P>/profile.env (e.g. --profile devops)
  --headed       Show visible browser window (default uses HEADLESS from .env)

Examples:
  python main.py --wellfound --apply-only
  python main.py --wellfound --apply-only --limit 20
  python main.py --wellfound --apply-only --dry-run
  python main.py --wellfound --status
  python main.py --wellfound --profile devops --apply-only
─────────────────────────────────────────────────────────────────
"""

import argparse
import random
import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

# Ensure UTF-8 output to prevent Windows cp1252 charmap encoding errors
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Reuse shared AI + mailer modules
from engine.ai.email_writer import generate_email_content
from engine.ai.router import check_llm_status
from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger, setup_logging
from engine.core.recency import latest_days, latest_days_arg, latest_flag, latest_span
from engine.mail.email_verifier import verify_email
from engine.mail.smtp_handler import SMTPHandler
from personal.wellfound.config import WellfoundConfig as Config
from personal.wellfound.database.mongo_handler import MISREAD_FORM_MESSAGES, WellfoundMongoHandler
from personal.wellfound.recency import ago, newest_first
from personal.wellfound.scraper.auto_apply import auto_apply_to_job
from personal.wellfound.scraper.job_scraper import scrape_wellfound_jobs
from personal.wellfound.session.session_manager import WellfoundLoginError, get_authenticated_browser

log = get_logger(__name__)


# ── Helpers & Banners ────────────────────────────────────────────
def print_banner():
    log.info("""
╔══════════════════════════════════════════════════════════╗
║        Wellfound AI Job Application Automator            ║
║        Scrape → Filter → Auto-Apply + Email → Send       ║
╚══════════════════════════════════════════════════════════╝
    """)


def print_step(n: int, label: str):
    log.info(f"\n{'=' * 55}")
    log.info(f"  STEP {n}: {label}")
    log.info(f"{'=' * 55}")


def print_mode_banner(scrape_mode: bool):
    if scrape_mode:
        log.info("┌─────────────────────────────────────────────────────┐")
        log.info("│  🟢 MODE: FULL PIPELINE                             │")
        log.info("│     Scrape ➜ Filter ➜ Auto-Apply ➜ AI Email         │")
        log.info("└─────────────────────────────────────────────────────┘")
    else:
        log.info("┌─────────────────────────────────────────────────────┐")
        log.info("│  🟡 MODE: BACKLOG MODE (MongoDB Jobs)               │")
        log.info("│     Skip Scrape ➜ Apply to Saved Jobs ➜ AI Email    │")
        log.info("└─────────────────────────────────────────────────────┘")


def print_apply_only_banner(max_applies: int, dry_run: bool = False):
    dry_tag = " [DRY-RUN SIMULATION]" if dry_run else ""
    log.info(f"""┌─────────────────────────────────────────────────────┐
│  ⚡ MODE: APPLY-ONLY (MongoDB Unapplied Backlog){dry_tag:<4}│
│     Skip Scrape ➜ Load DB ➜ AI Note ➜ Auto-Apply    │
│     Batch Limit : {max_applies:<34}│
└─────────────────────────────────────────────────────┘""")


def print_scrape_only_banner():
    log.info("""┌─────────────────────────────────────────────────────┐
│  🔍 MODE: SCRAPE-ONLY                               │
│     Scrape Wellfound ➜ Extract Jobs ➜ Save to DB    │
│     (Applications skipped)                          │
└─────────────────────────────────────────────────────┘""")


def desired_title_keywords() -> list[str]:
    """WF_TITLE_KEYWORDS from the profile, or words derived from the role pages you scrape."""
    from personal.wellfound.role_filter import title_keywords_from_slugs
    return Config.TITLE_KEYWORDS or title_keywords_from_slugs(Config.ROLE_SLUGS)


def _role_rules() -> dict:
    return {"title_keywords": desired_title_keywords(), "search_terms": Config.search_terms(),
            "any_tech": Config.ANY_TECH_JOB, "tech_except": Config.TECH_EXCEPT or None}


def is_role_for_profile(job: dict) -> tuple[bool, str]:
    """
    Is this one of YOUR roles? The broad check used WHILE SCRAPING: the title only (your titles / tech jobs,
    the role you search for). Extra jobs saved are fine — only is_job_relevant() decides what is applied to.
    """
    from personal.wellfound.role_filter import role_match
    return role_match(job, **_role_rules())


def is_job_relevant(job: dict) -> tuple[bool, str]:
    """
    Should we APPLY? Your role (is_role_for_profile) plus every answer in your profile: kinds of post
    (co-founder, equity-only, volunteer, internship, contract), exclusions, seniority, experience, remote.
    Returns (is_relevant, reason).
    """
    from personal.wellfound.role_filter import is_desired_job
    ok, why = is_desired_job(
        job,
        exclude=Config.EXCLUDE_TITLE_KEYWORDS,
        max_experience=Config.MAX_TARGET_EXPERIENCE,
        remote_only=Config.LOCATION_SLUG.lower() in ("remote", "worldwide_remote"),
        allow=Config.allow(),
        **_role_rules(),
    )
    if ok:
        ok_role, why_role = role_guardrail(job.get("title") or "")
        if not ok_role:
            return False, why_role
        too_old = job_too_old(job)
        if too_old:
            return False, too_old
    return ok, why


def job_too_old(job: dict) -> str:
    """Why a job is too old to apply to (posted more than WF_MAX_JOB_AGE_DAYS ago), or ''. A job without a posting
    date is at least as old as when it was saved (it can't be newer than that); with neither it isn't too old."""
    from datetime import UTC, datetime

    from engine.core.recency import aware
    from personal.wellfound.recency import posted_at
    if not Config.MAX_JOB_AGE_DAYS:
        return ""
    when, how = posted_at(job), "posted"
    if when is None and isinstance(job.get("scraped_at"), datetime):
        when, how = aware(job["scraped_at"]), "saved"
    if when is None:
        return ""
    days = (datetime.now(UTC) - when).total_seconds() / 86400
    if days <= Config.MAX_JOB_AGE_DAYS:
        return ""
    # the window, not the exact age, so the skip summary groups them on one line
    window = "24 hours" if Config.MAX_JOB_AGE_DAYS == 1 else f"{Config.MAX_JOB_AGE_DAYS} days"
    rule = latest_flag(Config.LATEST_DAYS) if Config.LATEST_DAYS else f"WF_MAX_JOB_AGE_DAYS={Config.MAX_JOB_AGE_DAYS}"
    return f"{how} more than {window} ago ({rule})"


def known_jobs(db, rescrape: bool = False) -> dict:
    """{job_id: posted_at} of the jobs this profile already saved: the scraper skips them (latest only).
    --rescrape reads every page again."""
    if rescrape:
        log.info("[WF Scraper] 🔁 --rescrape: reading every page again, saved jobs included")
        return {}
    try:
        return {d["job_id"]: d.get("posted_at")
                for d in db.jobs.find({"scraped_for": Config.PROFILE_NAME}, {"_id": 0, "job_id": 1, "posted_at": 1})
                if d.get("job_id")}
    except Exception:
        return {}


def role_guardrail(title: str) -> tuple[bool, str]:
    """
    The role guardrail (shared with LinkedIn): the title must be your role or a similar one: "Software Engineer,
    Frontend" or "AWS Sales Executive" isn't, for a DevOps profile. WF_ANY_TECH_JOB=yes means any tech title is yours:
    then only non-tech titles (sales, HR, hardware… as is_tech_title judges them) stay out.
    """
    from engine.ai.relevance_filter import role_title_check
    ok, why = role_title_check(title, extra_titles=desired_title_keywords())
    if ok or not Config.ANY_TECH_JOB:
        return ok, why
    from personal.wellfound.role_filter import is_tech_title
    return (True, "a tech job (WF_ANY_TECH_JOB=yes)") if is_tech_title(title, Config.TECH_EXCEPT or None) else (ok, why)


def relevant_pending_emails(pending: list[dict]) -> list[dict]:
    """Recruiter emails waiting to be sent, checked again right before sending: only those for a job title that is
    your role or a similar one (a backlog saved under older rules or another profile's roles is never emailed)."""
    kept: list[dict] = []
    skipped: list[tuple[str, str, str]] = []
    for rec in pending:
        title = (rec.get("job_title") or "").strip()
        ok, why = role_guardrail(title) if title else (False, "no job title saved to check")
        if ok:
            kept.append(rec)
        else:
            skipped.append((rec.get("email", "?"), title or "?", why))
    if skipped:
        log.info(f"[Pipeline] 🛡️  Role guardrail: {len(kept)}/{len(pending)} recruiter email(s) are for your roles "
                 f"({len(skipped)} skipped)")
        for email, title, why in skipped[:5]:
            log.info(f"[Pipeline]     ⏭️  Skipped {email} ({title[:60]}): {why}")
        if len(skipped) > 5:
            log.info(f"[Pipeline]     … and {len(skipped) - 5} more")
    return kept


def apply_queue(candidates: list[dict], limit: int, sort: str = "latest") -> list[dict]:
    """The jobs to apply to in this run. WF_SORT=latest orders them newest first BEFORE the limit, so the limit
    goes to the freshest jobs; relevance keeps the order they came in (from MongoDB: the order saved)."""
    ordered = newest_first(candidates) if sort == "latest" else list(candidates)
    return ordered[:max(0, limit)]


def _age(job: dict) -> str:
    when = ago(job)
    return f" · {when}" if when else ""


def print_skip_summary(skipped, top: int = 4, label: str = "Not your profile") -> None:
    """Why listings were skipped (the most common reasons)."""
    if not skipped:
        return
    parts = [f"{reason} ({count})" for reason, count in skipped.most_common(top)]
    log.info(f"[Filter] 🚫 {label}: {sum(skipped.values())} — " + "; ".join(parts))


# ── Status Inspection ─────────────────────────────────────────────
def print_status_report(cooldown_days: int = 30):
    print_banner()
    log.info("┌─────────────────────────────────────────────────────┐")
    log.info("│  📊 WELLFOUND DATABASE & APPLICATION STATUS         │")
    log.info("└─────────────────────────────────────────────────────┘")
    try:
        db = WellfoundMongoHandler(
            uri=Config.MONGO_URI,
            db_name=Config.MONGO_DB,
            jobs_col=Config.WF_JOBS_COLLECTION,
            applied_col=Config.WF_APPLIED_COLLECTION,
            emails_col=Config.WF_EMAILS_COLLECTION,
            sent_col=Config.WF_SENT_COLLECTION,
        )
    except Exception as e:
        log.warning(f"[Status] ❌ Could not connect to MongoDB: {e}")
        return

    stats = db.stats()
    unapplied = db.get_jobs_not_applied(cooldown_days)
    relevant = [j for j in unapplied if is_job_relevant(j)[0]]
    if Config.SORT == "latest":
        relevant = newest_first(relevant)

    applied_breakdown = Counter(d.get("status", "unknown") for d in db.applied.find({}, {"status": 1}))

    log.info(f"\n  👤 Candidate Profile         : '{Config.PROFILE_NAME}' ({Config.YOUR_NAME} | {Config.YOUR_ROLE})")
    log.info(f"  🗄️ Target Database           : {Config.MONGO_DB}")
    log.info(f"  📄 Resume Path               : {Config.RESUME_PATH}")
    log.info(f"  🎯 Target Role Slugs         : {', '.join(Config.ROLE_SLUGS[:4])} ({len(Config.ROLE_SLUGS)} total)")
    titles = desired_title_keywords()
    log.info(f"  🏷️  Desired Job Titles        : {', '.join(titles[:8])}{'…' if len(titles) > 8 else ''} ({len(titles)})")
    from personal.wellfound.role_filter import searched_roles
    roles = sorted(searched_roles(Config.search_terms()))
    log.info(f"  🧭 Roles You Search For      : {', '.join(roles) if roles else '(any: your search names no role)'}")
    log.info(f"  ✅ Your Answers              : {Config.answers_line()}")
    log.info("  ──────────────────────────────────────────")
    log.info(f"  📦 Total Scraped Jobs in DB  : {stats['total_jobs_scraped']}")
    log.info(f"     • scraped for this profile: {db.jobs.count_documents({'scraped_for': Config.PROFILE_NAME})}")
    log.info(f"  📋 Total History Records      : {stats['total_applied']}")
    for st, count in sorted(applied_breakdown.items()):
        log.info(f"     • {st:<18}: {count}")
    log.info("  ──────────────────────────────────────────")
    log.info(f"  ⚡ Unapplied Jobs in Backlog : {len(unapplied)}")
    log.info(f"  🎯 Your Roles (will apply)   : {len(relevant)}")
    log.info(f"  📧 Recruiter Emails Stored   : {stats['total_emails_found']}")
    log.info(f"  📤 Cold Emails Sent          : {stats['total_emails_sent']}")

    if relevant:
        order = " (newest first)" if Config.SORT == "latest" else ""
        log.info(f"\n  🔍 Next 5 Relevant Unapplied Jobs Ready to Apply{order}:")
        for idx, j in enumerate(relevant[:5], 1):
            title = j.get("title", "Unknown")
            comp = j.get("company", "Unknown")
            url = j.get("apply_url", "")
            log.info(f"     {idx}. {title} @ {comp}{_age(j)}\n        Apply URL: {url}")

    log.info("\n  💡 Action Commands:")
    log.info("     • Apply to unapplied jobs : python main.py --wellfound --apply-only")
    log.info("     • Apply with custom limit : python main.py --wellfound --apply-only --limit 20")
    log.info("     • Preview apply (dry-run) : python main.py --wellfound --apply-only --dry-run")
    log.info("     • Apply to all roles      : python main.py --wellfound --apply-only --all-roles")
    log.info("=" * 55)
    db.close()


# ── CLI Argument Parser ───────────────────────────────────────────
def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Wellfound AI Job Application Automator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Apply directly to unapplied jobs already in MongoDB:
  python main.py --wellfound --apply-only

  # Apply to top 20 unapplied jobs without scraping:
  python main.py --wellfound --apply-only --limit 20

  # Preview application notes and screening without submitting:
  python main.py --wellfound --apply-only --dry-run

  # Check MongoDB stats (scraped, applied, pending unapplied) and exit:
  python main.py --wellfound --status

  # Scrape new jobs only into DB without applying:
  python main.py --wellfound --scrape-only

  # Run with visible browser window:
  python main.py --wellfound --apply-only --headed
        """,
    )
    parser.add_argument(
        "--apply-only", "--unapplied", "--backlog-only",
        dest="apply_only",
        action="store_true",
        help="Skip web scraping and directly apply to unapplied jobs in MongoDB",
    )
    parser.add_argument(
        "--scrape-only",
        action="store_true",
        help="Scrape job listings and save to MongoDB without applying",
    )
    parser.add_argument(
        "--status", "--stats",
        action="store_true",
        help="Display MongoDB statistics (total scraped, applied, pending unapplied) and exit",
    )
    parser.add_argument(
        "--limit", "--max",
        type=int,
        default=None,
        help="Maximum number of applications to submit in this run (overrides WF_MAX_APPLIES_PER_DAY)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate apply flow & generate intro notes without submitting applications",
    )
    parser.add_argument(
        "--no-email",
        action="store_true",
        help="Skip extracting recruiter emails and sending SMTP cold emails",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Re-attempt jobs previously marked as failed (otherwise failed jobs are skipped), "
             "and forms an older version could not read (\"Submit button not found\")",
    )
    parser.add_argument(
        "--all-roles", "--no-filter",
        action="store_true",
        help="Apply to all unapplied jobs without filtering by target keywords",
    )
    parser.add_argument(
        "--cooldown",
        type=int,
        default=None,
        help="Days before re-applying to a job (overrides WF_APPLY_COOLDOWN_DAYS)",
    )
    parser.add_argument(
        "--headed", "--no-headless",
        dest="headed",
        action="store_true",
        help="Run browser in visible mode (default uses HEADLESS setting from .env)",
    )
    parser.add_argument(
        "--profile",
        type=str,
        default=None,
        help="Profile name (e.g. devops) to load from profiles/<name>/profile.env",
    )
    parser.add_argument(
        "--latest",
        nargs="?", const=1, default=None, type=latest_days_arg, metavar="DAYS",
        help="Only jobs posted in the last DAYS days this run (default 1 = the last 24 hours; 1-30), for the scrape "
             "and for applying (--apply-only too); WF_MAX_JOB_AGE_DAYS isn't used",
    )
    return parser.parse_args(argv)


# ── Main Pipeline ─────────────────────────────────────────────────
def run_pipeline(args=None):
    if args is None:
        args = parse_args()

    # One person's settings everywhere: Config.load also loads the root Config that the shared mailer and
    # AI writer read (sender, signature, pitch, Mongo URI), so emails never go out with another identity.
    try:
        Config.load(getattr(args, "profile", None))
    except ValueError as e:                     # unknown --profile: the message lists the ones that exist
        log.info(f"\n{e}")
        sys.exit(1)
    if Config.PROFILE_NAME == "default" and not getattr(args, "status", False):
        # the default person's own search (root .env): role pages from it when WELLFOUND_ROLE_SLUGS isn't set
        log.info(f"[Config] ℹ️  No --profile: using the root .env search ({len(Config.ROLE_SLUGS)} role pages). "
              "Pass --profile <name> to search that person's roles.")

    days = latest_days(getattr(args, "latest", None))      # --latest [DAYS]: 1 = the last 24 hours
    if days:                                   # this run's window for the scrape and for applying
        Config.LATEST_DAYS = days
        Config.MAX_JOB_AGE_DAYS = days
        Config.SORT = "latest"
        log.info(f"[Wellfound] 🕐 {latest_flag(days)}: only jobs posted in the last {latest_span(days)} this run "
                 "(WF_MAX_JOB_AGE_DAYS isn't used; older saved jobs wait for a normal run)")

    cooldown_days = args.cooldown if getattr(args, "cooldown", None) is not None else Config.APPLY_COOLDOWN_DAYS
    max_applies = args.limit if getattr(args, "limit", None) is not None else Config.MAX_APPLIES_PER_DAY
    headless = not args.headed if getattr(args, "headed", False) else Config.HEADLESS

    if getattr(args, "status", False):
        print_status_report(cooldown_days=cooldown_days)
        return

    apply_only = getattr(args, "apply_only", False)
    scrape_only = getattr(args, "scrape_only", False)
    dry_run = getattr(args, "dry_run", False)
    no_email = getattr(args, "no_email", False)
    all_roles = getattr(args, "all_roles", False)
    retry_failed = getattr(args, "retry_failed", False)

    # Scrape mode resolution: CLI flags take precedence over .env
    if apply_only:
        scrape_mode = False
    elif scrape_only:
        scrape_mode = True
    else:
        scrape_mode = Config.SCRAPE_MODE

    print_banner()
    if apply_only:
        print_apply_only_banner(max_applies=max_applies, dry_run=dry_run)
    elif scrape_only:
        print_scrape_only_banner()
    else:
        print_mode_banner(scrape_mode)

    start_time = datetime.now()

    # Validate config
    Config.display(apply_only=apply_only, scrape_only=scrape_only, limit=max_applies, dry_run=dry_run)
    if not Config.validate(
        scrape_mode=scrape_mode,
        check_smtp=not no_email and not scrape_only and not dry_run and not apply_only,
        check_auth=not scrape_only,
    ):
        log.warning("\n[Pipeline] ❌ Fix config errors above and retry.")
        return

    # AI Provider check
    log.info("\n[Init] Checking AI Provider status...")
    try:
        llm = check_llm_status()
        if llm.get("running"):
            log.info(f"[Init] ✅ Primary AI ({llm.get('provider', 'active')}) is ready")
        elif llm.get("fallback", {}).get("running"):
            log.info("[Init] ↪ Primary AI unavailable — Fallback AI is ready")
        else:
            log.info("[Init] ℹ️ AI provider offline or using local/direct templates")
    except Exception as e:
        log.info(f"[Init] ℹ️ AI check notice: {e}")

    # MongoDB
    log.info("\n[Init] Connecting to MongoDB...")
    db = WellfoundMongoHandler(
        uri=Config.MONGO_URI,
        db_name=Config.MONGO_DB,
        jobs_col=Config.WF_JOBS_COLLECTION,
        applied_col=Config.WF_APPLIED_COLLECTION,
        emails_col=Config.WF_EMAILS_COLLECTION,
        sent_col=Config.WF_SENT_COLLECTION,
    )
    db.clean_false_already_applied()

    all_jobs: list[dict] = []
    apply_results: list[dict] = []
    relevant: list[dict] = []

    # ── STEP 1: Job Discovery (Scrape or Direct Unapplied Backlog) ─
    if scrape_mode:
        print_step(1, "SCRAPE WELLFOUND JOB LISTINGS")
        if not Config.ROLE_SLUGS:
            log.warning(f"[Scrape] ⚠️  Profile '{Config.PROFILE_NAME}' has no Wellfound role pages to search: set "
                  "WELLFOUND_ROLE_SLUGS, or job titles in YOUR_ROLE / TARGET_ROLE_KEYWORDS (e.g. 'devops engineer').")
        if all_roles:
            log.info(f"[Scrape] 🌐 --all-roles: every listing on {len(Config.ROLE_SLUGS)} role pages is kept")
        else:
            log.info(f"[Scrape] 👤 Profile '{Config.PROFILE_NAME}': searching {len(Config.ROLE_SLUGS)} role pages "
                  f"({', '.join(Config.ROLE_SLUGS[:5])}{'…' if len(Config.ROLE_SLUGS) > 5 else ''})")
            extra = " + any tech job" if Config.ANY_TECH_JOB else ""
            log.info(f"[Scrape] 🎯 Saving your roles: {', '.join(desired_title_keywords()[:8])}…{extra}")
            log.info(f"[Scrape] ✅ Applying only to jobs that fit your answers: {Config.answers_line()}")
        # A run that applies checks the login FIRST (before a long scrape); a scrape-only run can go on logged out
        try:
            playwright, browser, _context, page = get_authenticated_browser(
                Config.EMAIL, Config.PASSWORD, headless, profile=Config.PROFILE_NAME,
                required=Config.AUTO_APPLY and not scrape_only,
            )
        except WellfoundLoginError as e:
            log.warning(f"\n[Pipeline] ❌ {e}")
            db.close()
            return
        scrape_stats: dict = {}
        try:
            # The broad role check runs WHILE scraping (unless --all-roles): other roles' posts are never saved.
            # Your other answers (co-founder, equity-only, seniority, experience…) are applied in step 2.
            all_jobs = scrape_wellfound_jobs(
                page,
                role_slugs=Config.ROLE_SLUGS,
                location_slug=Config.LOCATION_SLUG,
                keep=None if all_roles else is_role_for_profile,
                stats=scrape_stats,
                max_age_days=Config.MAX_JOB_AGE_DAYS,
                known=known_jobs(db, rescrape=getattr(args, "rescrape", None) is not None),
            )
        finally:
            browser.close()
            playwright.stop()

        if not all_roles and scrape_stats.get("listings"):
            fit = sum(1 for j in all_jobs if is_job_relevant(j)[0])
            log.info(f"[Filter] 🎯 {len(all_jobs)}/{scrape_stats['listings']} listings are your roles — saved; "
                  f"{fit} fit all your answers and can be applied to")
            print_skip_summary(scrape_stats.get("skipped"))
        if not all_jobs:
            why = "No new jobs for your profile" if scrape_stats.get("listings") else "No jobs scraped"
            log.warning(f"[Pipeline] ⚠️  {why} — falling back to MongoDB backlog...")
            all_jobs = list(db.jobs.find({}))
        else:
            new_jobs = sum(1 for j in all_jobs if db.save_job(j, profile=Config.PROFILE_NAME))
            log.info(f"[Pipeline] 💾 {new_jobs} new jobs saved ({len(all_jobs) - new_jobs} duplicates)")

        if scrape_only:
            log.info("\n[Pipeline] 🏁 --scrape-only complete. Saved scraped jobs to MongoDB.")
            db.close()
            return
    elif apply_only:
        print_step(1, "LOAD UNAPPLIED JOBS FROM MONGODB (SCRAPING SKIPPED)")
        log.info("\n[Pipeline] ⚡ --apply-only active: Skipping web scrape")
        all_unapplied = db.get_jobs_not_applied(cooldown_days, include_failed=retry_failed)
        log.info(f"[Pipeline] 📂 Found {len(all_unapplied)} unapplied jobs in MongoDB backlog")
        all_jobs = all_unapplied
    else:
        print_step(1, "LOAD JOBS FROM MONGODB (SCRAPING SKIPPED)")
        log.info("\n[Pipeline] ⏭️  WF_SCRAPE_MODE=false — Skipping web scrape")
        all_jobs = list(db.jobs.find({}))
        log.info(f"[Pipeline] 📂 Loaded {len(all_jobs)} existing jobs from MongoDB backlog")

    if not all_jobs:
        log.warning("[Pipeline] ⚠️  No jobs found in MongoDB backlog. "
                    "Set WF_SCRAPE_MODE=true or run without --apply-only to scrape new jobs.")
        db.close()
        return

    # ── STEP 2: Relevance Filter ─────────────────────────────
    print_step(2, "FILTER BY RELEVANCY & EXPERIENCE")
    if all_roles:
        relevant = all_jobs
        log.info(f"[Filter] 🌐 --all-roles enabled: Bypassing keyword filter ({len(relevant)} jobs queued)")
    else:
        skip_reasons: Counter = Counter()
        for j in all_jobs:
            ok, reason = is_job_relevant(j)
            if ok:
                relevant.append(j)
            else:
                skip_reasons[reason] += 1
        log.info(f"[Filter] 🎯 {len(relevant)} jobs fit your roles and answers ({sum(skip_reasons.values())} skipped)")
        print_skip_summary(skip_reasons, label="Not applying")

    # Check already-applied status for clarity
    applied_cutoff_aware = datetime.now(UTC) - timedelta(days=cooldown_days)
    applied_cutoff_naive = datetime.utcnow() - timedelta(days=cooldown_days)

    terminal_statuses = [
        "applied",
        "already_applied",
        "external_ats",
        "closed",
        "ineligible",
        "not_available",
        "unavailable",
    ]
    if not retry_failed:
        terminal_statuses.append("failed")

    handled_query: dict = {
        "status": {"$in": terminal_statuses},
        "$or": [
            {"applied_at": {"$gte": applied_cutoff_naive}},
            {"applied_at": {"$gte": applied_cutoff_aware}},
            {"applied_at": {"$exists": False}},
        ],
    }
    if retry_failed:                       # also forms an older version misread ("Submit button not found")
        handled_query["message"] = {"$nin": MISREAD_FORM_MESSAGES}
    already_applied_ids = {d["job_id"] for d in db.applied.find(handled_query, {"job_id": 1})}
    relevant_ids = {j.get("job_id") for j in relevant if j.get("job_id")}
    already_done = len(relevant_ids.intersection(already_applied_ids))
    pending_new  = len(relevant) - already_done
    log.info(f"[Filter] 📊 Breakdown: {already_done} already handled | {pending_new} pending new application")

    # ── STEP 3: Auto-Apply (native Wellfound) ────────────────
    auto_apply_enabled = Config.AUTO_APPLY or apply_only
    if auto_apply_enabled and relevant and not scrape_only:
        print_step(3, f"AUTO-APPLY TO WELLFOUND JOBS (limit: {max_applies})")
        if apply_only:
            candidates = [j for j in relevant if j.get("job_id") not in already_applied_ids]
        else:
            jobs_to_apply = db.get_jobs_not_applied(cooldown_days, include_failed=retry_failed)
            candidates = [j for j in jobs_to_apply if j.get("job_id") in relevant_ids]
        pending = apply_queue(candidates, max_applies, Config.SORT)

        if pending:
            order = ", newest first" if Config.SORT == "latest" else ""
            log.info(f"[Apply] 📋 {len(pending)} jobs queued for application "
                     f"(out of {pending_new} remaining unapplied{order})")
            try:
                playwright2, browser2, _context2, page2 = get_authenticated_browser(
                    Config.EMAIL, Config.PASSWORD, headless, profile=Config.PROFILE_NAME
                )
            except WellfoundLoginError as e:
                log.warning(f"\n[Pipeline] ❌ {e}")
                log.warning("[Pipeline] No applications were sent.")
                db.close()
                return
            applied_count, external_count, ineligible_count, not_avail_count, failed_count = 0, 0, 0, 0, 0
            queued_at = datetime.now(UTC)
            try:
                for i, job in enumerate(pending, 1):
                    try:
                        title_clean   = job.get("title", "")
                        company_clean = job.get("company", "")
                        log.info(f"\n[Apply] [{i}/{len(pending)}] {title_clean} @ {company_clean}{_age(job)}")
                        if db.handled_since(job.get("job_id", ""), queued_at):
                            log.info("[Apply] ⏭️  Already handled by another run (other profile / terminal) — skipping")
                            continue
                        result = auto_apply_to_job(
                            page2, job,
                            Config.YOUR_NAME, Config.YOUR_ROLE,
                            Config.YOUR_SKILLS, Config.YOUR_EXPERIENCE,
                            Config.OLLAMA_BASE_URL, Config.OLLAMA_MODEL,
                            Config.APPLY_NOTE_MAX_WORDS,
                            your_mobile=Config.YOUR_MOBILE,
                            your_linkedin=Config.YOUR_LINKEDIN,
                            your_github=Config.YOUR_GITHUB,
                            dry_run=dry_run,
                        )
                        if not dry_run and result.get("status") != "stopped":
                            db.save_application(result)

                        st = result.get("status")
                        if st == "applied":
                            log.info(f"[Apply] ✅ Applied: {result['message']}")
                            applied_count += 1
                        elif st == "external_ats":
                            log.info(f"[Apply] 🔗 External ATS → {result['message'][:80]}")
                            external_count += 1
                        elif st == "ineligible":
                            log.info(f"[Apply] 🚫 Ineligible — {result['message'][:80]}")
                            ineligible_count += 1
                        elif st == "not_available":
                            log.warning(f"[Apply] ⚠️  Not Available — {result['message'][:80]}")
                            not_avail_count += 1
                        elif st == "already_applied":
                            log.info("[Apply] ⏭️  Already applied — skipping")
                        elif st == "closed":
                            log.info(f"[Apply] 🔒 Job Closed — {result['message']}")
                        elif st == "dry_run":
                            log.info(f"[Apply] 🧪 Dry Run: {result['message']}")
                            applied_count += 1
                        elif st == "retry":
                            log.warning(f"[Apply] ↻ The page would not load properly — tried again next run "
                                        f"({result['message'][:80]})")
                        elif st == "stopped":
                            log.warning(f"[Apply] ⛔ {result['message']}")
                            break
                        else:
                            log.warning(f"[Apply] ❌ Failed: {result['message']}")
                            failed_count += 1

                        apply_results.append(result)
                    except KeyboardInterrupt:
                        log.info("\n[Apply] ⏸️  Process paused by user (Ctrl+C). Successfully saved completed applications.")
                        break
                    except Exception as loop_err:
                        log.warning(f"[Apply] ⚠️  Error on job {i}: {loop_err}")

                    time.sleep(random.uniform(Config.DELAY_BETWEEN_ACTIONS,
                                             Config.DELAY_BETWEEN_ACTIONS + 2))
            finally:
                browser2.close()
                playwright2.stop()

            retry_count = sum(1 for r in apply_results if r.get("status") == "retry")
            log.info(f"\n[Apply] 🏁 Applications Finished: Applied: {applied_count} | External ATS: {external_count} | "
                     f"Ineligible: {ineligible_count} | Not Available: {not_avail_count} | Failed: {failed_count}"
                     + (f" | Retry next run: {retry_count}" if retry_count else ""))
        else:
            log.info("[Apply] ✅ All relevant jobs already applied or on cooldown!")
    elif not auto_apply_enabled:
        log.info("\n[Apply] ⏭️  WF_AUTO_APPLY=false — Skipping native apply step")

    # ── STEP 4-6: Recruiter Cold Outreach (Skipped if --no-email or apply-only focus) ─
    if no_email or apply_only:
        log.info("\n[Pipeline] ⏭️  Email outreach skipped (--no-email or apply-only active).")
        _print_summary(start_time, all_jobs, apply_results, [], 0, db)
        db.close()
        return

    # ── STEP 4: Extract Emails from Descriptions ─────────────
    print_step(4, "EXTRACT RECRUITER EMAILS FROM JOB DESCRIPTIONS")
    email_records_new = 0
    for job in relevant:
        for em in job.get("emails", []):
            record = {
                "email":       em,
                "company":     job.get("company", ""),
                "job_title":   job.get("title", ""),
                "post_text":   job.get("description", "")[:1500],
                "source":      "wellfound",
                "apply_url":   job.get("apply_url", ""),
            }
            if db.save_email(record):
                email_records_new += 1
    log.info(f"[Pipeline] 💾 {email_records_new} new recruiter emails saved to MongoDB")

    # ── STEP 5: DNS Verify Emails ─────────────────────────────────
    print_step(5, "VERIFY RECIPIENT EMAILS (DNS & MX RECORDS)")
    pending_emails = relevant_pending_emails(db.get_pending_emails(Config.EMAIL_COOLDOWN_DAYS))

    # Never email an address already emailed by ANY platform/profile (checks every relevant DB)
    if pending_emails:
        from engine.mail.sent_registry import SentRegistry
        registry = SentRegistry(BaseConfig.MONGO_URI, [BaseConfig.MONGO_DB, Config.MONGO_DB])
        repaired = registry.mark_extracted_as_sent()
        pending_emails, dup_count = registry.filter_unsent(pending_emails)
        registry.close()
        if dup_count or repaired:
            log.info(f"[Pipeline] 🛡️  Skipped {dup_count} already-emailed address(es) "
                  f"(marked {repaired} stale record(s) as sent)")

    if not pending_emails:
        log.info("[Pipeline] ✅ No new emails to send (every saved recruiter was already emailed)")
        _print_summary(start_time, all_jobs, apply_results, [], 0, db)
        db.close()
        return

    verified = []
    for rec in pending_emails:
        em = rec.get("email", "")
        ok, _ = verify_email(em)
        if ok:
            log.info(f"[Verifier] ✅ {em} → Active Mail Server confirmed")
            verified.append(rec)
        else:
            log.warning(f"[Verifier] ❌ {em} → MX not found — skipped")

    log.info(f"[Pipeline] 🎯 {len(verified)} verified emails ready to send")

    # ── STEP 6: AI Email Generation + Send ───────────────────────
    print_step(6, f"GENERATE EMAILS WITH AI ({BaseConfig.ai_chain_label()})")
    to_send    = verified[:Config.MAX_EMAILS_PER_DAY]
    sent_count = 0
    mailer     = SMTPHandler(source="wellfound", extra_dbs=[Config.MONGO_DB])
    if mailer.registry is None:
        log.warning("[Pipeline] ❌ Duplicate guard unavailable (MongoDB) — not sending to avoid repeat emails.")
        to_send = []
    elif to_send and mailer.delivery == "drafts" and not mailer.test_connection():
        log.warning("[Pipeline] ❌ Drafts folder unavailable (IMAP login) — no emails drafted.")
        to_send = []

    for i, rec in enumerate(to_send, 1):
        email   = rec["email"]
        company = rec.get("company", "")
        post    = rec.get("post_text", "")

        log.info(f"\n[AI Mailer] [{i}/{len(to_send)}] Generating email for: {email}")
        # one AI call for subject + body (same as LinkedIn/Naukri/Remote Radar; one paste in assisted mode)
        subject, body = generate_email_content(post, company, source="Wellfound")

        # ── STEP 7: Send ─────────────────────────────────────────
        result = mailer.send_email(
            to_email=email,
            subject=subject,
            body=body,
        )

        if result.get("status") == "sent":
            db.log_sent_email(email, subject, company)
            sent_count += 1
            log.info(f"[Mailer] ✅ Sent → {email}")
        elif result.get("status") == "drafted":
            db.emails.update_one({"email": email}, {"$set": {"status": "drafted"}})
            continue                                    # saved to Drafts — no send, no pause
        elif result.get("status") == "skipped_duplicate":
            db.emails.update_one({"email": email}, {"$set": {"status": "sent"}})
            continue
        else:
            log.warning(f"[Mailer] ❌ Failed → {email} | {result.get('error', '')}")

        time.sleep(random.uniform(3, 6))

    _print_summary(start_time, all_jobs, apply_results, to_send, sent_count, db)
    db.close()


def _print_summary(start_time, all_jobs, apply_results, emails_sent_list,
                   sent_count, db):
    elapsed = datetime.now() - start_time
    stats   = db.stats()
    applied_ok    = sum(1 for r in apply_results if r.get("status") in ("applied", "dry_run"))
    external      = sum(1 for r in apply_results if r.get("status") == "external_ats")
    not_available = sum(1 for r in apply_results if r.get("status") in ("not_available", "closed", "ineligible"))

    log.info(f"""
{'=' * 55}
  ✅ WELLFOUND PIPELINE COMPLETE
{'=' * 55}
  Jobs In Backlog  : {len(all_jobs)}
  Native Applied   : {applied_ok}
  External ATS     : {external}
  Not Available    : {not_available}
  Emails Sent      : {sent_count}
  Time Elapsed     : {str(elapsed).split('.')[0]}
─────────────────────────────────────
  DB: Total Jobs   : {stats['total_jobs_scraped']}
  DB: Total Applied: {stats['total_applied']}
  DB: Emails Found : {stats['total_emails_found']}
  DB: Emails Sent  : {stats['total_emails_sent']}
{'=' * 55}
""")


if __name__ == "__main__":
    args = parse_args()
    setup_logging("wellfound", args.profile, to_file=not getattr(args, "status", False))
    run_pipeline(args)
