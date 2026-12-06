"""
main.py - Master Pipeline Orchestrator
LinkedIn Post Scraper → Email Extractor → MongoDB Dedup → Ollama AI → SMTP Sender

Run: python main.py
"""

import argparse
import sys
import os
import time
from datetime import datetime

# UTF-8 output so emoji logs don't crash when piped / redirected to a file (Windows cp1252)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    import pymongo  # noqa: F401  (fail fast with a helpful message instead of a traceback)
except ModuleNotFoundError:
    print("[SETUP ERROR] Project packages not found in this Python:")  # noqa: T201  (before the packages are importable)
    print(f"   {sys.executable}")  # noqa: T201
    print("Activate the virtual environment first, then re-run:")  # noqa: T201
    print("   .venv\\Scripts\\activate          (Windows PowerShell)")  # noqa: T201
    print("   source .venv/bin/activate        (Linux / macOS)")  # noqa: T201
    print("Or run directly:  .venv\\Scripts\\python.exe main.py ...")  # noqa: T201
    sys.exit(1)


def _apply_ai_flag(argv: list[str]) -> None:
    """
    --ai claude,openai  → AI_PROVIDERS for this run (exact ordered chain, applies to every platform).
    Must run BEFORE `config` is imported: the config snapshots shell overrides at import time.
    """
    def _value(flag: str) -> str | None:
        for i, arg in enumerate(argv):
            if arg.startswith(flag + "="):
                return arg.split("=", 1)[1]
            if arg == flag and i + 1 < len(argv):
                return argv[i + 1]
        return None

    site = _value("--assisted-site")
    if site:
        os.environ["ASSISTED_SITE"] = site.strip().lower()
    value = _value("--ai")
    if value:
        known = {"bedrock", "gemini", "claude", "openai", "grok", "ollama", "assisted",
                 "chatgpt", "gpt", "anthropic", "groq", "xai", "manual", "browser"}
        unknown = [n.strip() for n in value.split(",") if n.strip() and n.strip().lower() not in known]
        if unknown:
            log.warning(f"[AI] ⚠️  --ai: ignoring unknown provider(s) {', '.join(unknown)} "
                  "(use: bedrock, gemini, claude, openai/chatgpt, grok, ollama, assisted)")
        os.environ["AI_PROVIDERS"] = value


_apply_ai_flag(sys.argv[1:])

from config import Config  # noqa: E402
from database.mongo_handler import MongoHandler
from scraper.session_manager import get_authenticated_browser
from scraper.linkedin_scraper import run_scraper
from scraper.email_extractor import extract_emails_from_posts
from ai.llm_handler import (
    check_llm_status,
    generate_email_content,
)
from ai.relevance_filter import is_job_relevant
from mailer.email_verifier import verify_email, is_personal_email
from mailer.smtp_handler import SMTPHandler

from applog import get_logger, setup_logging

log = get_logger(__name__)


def print_banner():
    log.info("""
╔══════════════════════════════════════════════════════════╗
║        LinkedIn AI Job Application Automator             ║
║        Scrape → Extract → Deduplicate → AI Email → Send  ║
╚══════════════════════════════════════════════════════════╝
    """)


def print_mode_banner(scrape_mode: bool, scrape_only: bool = False):
    if scrape_only:
        log.info("""
┌──────────────────────────────────────────────────────────┐
│  🔍 MODE: SCRAPE-ONLY (LinkedIn ➜ Extract ➜ MongoDB)     │
│     Scrape posts ➜ Extract emails ➜ Save to DB (no send) │
└──────────────────────────────────────────────────────────┘""")
    elif scrape_mode:
        log.info("""
┌──────────────────────────────────────────────────────────┐
│  🟢 MODE: FULL PIPELINE                                  │
│     LinkedIn Scrape ➜ Extract ➜ AI Email ➜ Send        │
└──────────────────────────────────────────────────────────┘""")
    else:
        log.info("""
┌──────────────────────────────────────────────────────────┐
│  🟡 MODE: EMAIL-ONLY (MongoDB Backlog)                   │
│     Skipping scrape ➜ Using saved emails ➜ AI Email ➜ Send│
└──────────────────────────────────────────────────────────┘""")


def print_step(step: int, title: str):
    log.info(f"\n{'='*55}")
    log.info(f"  STEP {step}: {title}")
    log.info(f"{'='*55}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse optional CLI overrides for profile, dry-run, and scrape mode."""
    parser = argparse.ArgumentParser(description="LinkedIn AI Job Application Automator")
    parser.add_argument(
        "--profile",
        type=str,
        default=None,
        help="Profile folder under profiles/<name>/profile.env (e.g. --profile devops)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run scraping, filtering, verification, and AI drafting without sending SMTP emails",
    )
    parser.add_argument(
        "--test-smtp",
        action="store_true",
        help="Test SMTP login/connection with current .env settings and exit",
    )
    parser.add_argument(
        "--wellfound",
        action="store_true",
        help="Run Wellfound job automator instead of LinkedIn",
    )
    parser.add_argument(
        "--naukri",
        action="store_true",
        help="Run Naukri.com automator (scrape -> auto-apply -> recruiter email) instead of LinkedIn",
    )
    parser.add_argument(
        "--remote-radar", "--remote",
        dest="remote_radar",
        action="store_true",
        help="Run Global Remote/Contract Radar (public job APIs -> CSV + cold email) instead of LinkedIn",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Remote Radar: open every matched job link in your browser",
    )
    parser.add_argument(
        "--title",
        type=str,
        default=None,
        help="Remote Radar: job title must contain one of these words, comma-separated (e.g. devops)",
    )
    parser.add_argument(
        "--sources",
        type=str,
        default=None,
        help="Remote Radar: only these job boards, comma-separated (himalayas, remotive, jobicy, remoteok, "
             "hn_hiring, weworkremotely, workingnomads, arbeitnow)",
    )
    # ── Company Intel ──────────────────────────────────────
    parser.add_argument(
        "--company-intel",
        dest="company_intel",
        action="store_true",
        help="Research companies: founders + socials, public emails, funding, open jobs (YC open data or your domains)",
    )
    parser.add_argument("--source", choices=["yc", "wellfound", "boards", "all"], default=None,
                        help="Company Intel: where companies come from (yc, wellfound, boards = Himalayas/WWR/…, all)")
    parser.add_argument("--domain", action="append", help="Company Intel: research this domain (repeatable)")
    parser.add_argument("--domains-file", type=str, default=None, help="Company Intel: file with one domain per line")
    parser.add_argument("--regions", type=str, default=None, help="Company Intel: YC regions, e.g. Remote,India")
    parser.add_argument("--keywords", type=str, default=None, help="Company Intel: YC tag keywords, e.g. devops,infrastructure")
    parser.add_argument("--all-companies", action="store_true", help="Company Intel: include YC companies not hiring")
    parser.add_argument("--refresh", action="store_true", help="Company Intel: re-research recently researched companies")
    parser.add_argument("--export-only", action="store_true", help="Company Intel: export all stored companies and exit")
    parser.add_argument("--ai", type=str, default=None, metavar="PROVIDERS",
                        help="AI providers for this run, in order, e.g. --ai claude,openai or --ai gemini,claude "
                             "(bedrock, gemini, claude, openai/chatgpt, grok, ollama, assisted). Overrides ENABLE_* switches. "
                             "'assisted' = you paste prompts into ChatGPT/Claude/Gemini in your browser (no API key).")
    parser.add_argument("--rescrape", action="store_true",
                        help="LinkedIn: search every query again, even ones finished recently "
                             "(default: skip queries searched within LINKEDIN_QUERY_COOLDOWN_HOURS)")
    parser.add_argument("--assisted-site", choices=["chatgpt", "claude", "gemini"], default=None,
                        help="Assisted mode: which chat website to open (default ASSISTED_SITE or chatgpt)")
    parser.add_argument("--assisted-batch", choices=["export", "import"], default=None,
                        help="Company Intel --outreach: export a prompt pack for your chat app, or import its answer")
    parser.add_argument("--answers", type=str, default=None, metavar="FILE",
                        help="With --assisted-batch import: the saved chat answer (default: read the clipboard)")
    parser.add_argument("--no-ai", action="store_true", help="Company Intel: skip the AI company & product summary")
    parser.add_argument("--outreach", action="store_true",
                        help="Company Intel: AI-draft emails to researched companies for YOUR review "
                             "(never sent without approval; then --review, then --send)")
    parser.add_argument("--redraft", action="store_true", help="Company Intel outreach: rewrite saved dry-run drafts")
    parser.add_argument("--review", action="store_true",
                        help="Company Intel outreach: approve / edit / reject drafts (nothing is sent without approval)")
    parser.add_argument("--send", action="store_true",
                        help="Company Intel outreach: send ONLY the drafts you approved")
    parser.add_argument(
        "--apply-only", "--unapplied", "--backlog-only",
        dest="apply_only",
        action="store_true",
        help="Wellfound/Naukri/Remote Radar: skip scraping and use jobs already in MongoDB",
    )
    parser.add_argument(
        "--status", "--stats",
        action="store_true",
        help="Display MongoDB statistics (scraped, applied, pending unapplied) and exit",
    )
    parser.add_argument(
        "--limit", "--max",
        type=int,
        default=None,
        help="Maximum applications to submit in this run (e.g. --limit 20)",
    )
    parser.add_argument(
        "--no-email",
        action="store_true",
        help="Skip recruiter email extraction & SMTP cold emailing",
    )
    parser.add_argument(
        "--all-roles",
        action="store_true",
        help="Apply to all unapplied jobs without filtering by target keywords",
    )
    parser.add_argument(
        "--cooldown",
        type=int,
        default=None,
        help="Days before re-applying to a job",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Run browser visibly",
    )
    parser.add_argument(
        "--kubernetes", "--k8s",
        dest="kubernetes",
        action="store_true",
        help="Kubernetes roles only on LinkedIn, Naukri or Remote Radar (K8s search + strict K8s relevance filter)",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--email-only",
        action="store_true",
        help="Skip LinkedIn scraping and process the existing MongoDB backlog",
    )
    mode_group.add_argument(
        "--scrape",
        action="store_true",
        help="Force full scraping + email pipeline regardless of SCRAPE_MODE in .env",
    )
    mode_group.add_argument(
        "--scrape-only",
        action="store_true",
        help="Only scrape LinkedIn posts and save extracted emails to MongoDB (skip AI & SMTP)",
    )
    return parser.parse_args(argv)


def run_pipeline(scrape_only: bool = False):
    """Main pipeline execution"""
    print_banner()
    print_mode_banner(Config.SCRAPE_MODE, scrape_only=scrape_only)
    if Config.DRY_RUN:
        log.info("  🧪 DRY RUN ENABLED — Emails will be drafted and previewed, NOT sent.\n")
    start_time = datetime.now()

    # ── Validate Config ────────────────────────────────────
    log.info("[Init] Validating configuration...")
    try:
        Config.validate(
            check_smtp=not (Config.DRY_RUN or scrape_only),
            check_resume=not scrape_only,
        )
        Config.display(scrape_only=scrape_only)
    except ValueError as e:
        log.info(f"\n{e}")
        sys.exit(1)

    # ── Check AI Provider Status ───────────────────────────
    if not scrape_only:
        log.info(f"\n[Init] Checking AI providers: {Config.ai_chain_label()}")
        llm_status = check_llm_status()
        if llm_status["running"]:
            log.info(
                f"[Init] ✅ {str(llm_status.get('provider', Config.AI_PROVIDER)).upper()} ready | "
                f"Model '{llm_status['configured_model']}' available: {llm_status['model_available']} "
                f"({llm_status.get('note', '')})"
            )
            if not llm_status["model_available"] and llm_status.get("available_models"):
                log.warning(f"[Init] ⚠️  Available models: {llm_status['available_models']}")
        else:
            log.warning(f"[Init] ⚠️  {llm_status.get('note', 'AI provider unavailable')}.")

        fb_status = llm_status.get("fallback")
        if fb_status:
            fb_name = fb_status["provider"].upper()
            if fb_status["running"]:
                log.info(
                    f"[Init] 🔁 Fallback {fb_name} ready | "
                    f"Model '{fb_status['configured_model']}' available: {fb_status['model_available']}"
                )
            else:
                log.warning(f"[Init] ⚠️  Fallback {fb_name} not ready ({fb_status.get('note', '')}) — DevOps templates will be used if primary fails.")
        elif not llm_status["running"]:
            log.info("[Init] ℹ️  Will use DevOps fallback email templates.")

    # ── Connect to MongoDB ─────────────────────────────────
    log.info("\n[Init] Connecting to MongoDB...")
    db = MongoHandler()

    # ── Track totals for summary (initialized here so always defined) ──────
    # Posts are saved, filtered and mined for emails after EACH search query (see process_batch), so an
    # interrupted run keeps everything already scraped and RAM never holds more than one query's posts.
    scrape_stats = {"posts": 0, "new_posts": 0, "relevant": 0, "skipped": 0, "emails_found": 0, "new_emails": 0}
    newly_saved_emails: set[str] = set()

    if Config.SCRAPE_MODE:
        # ─────────────────────────────────────────────────────────
        # STEP 1: Scrape LinkedIn Posts
        # ─────────────────────────────────────────────────────────
        print_step(1, "SCRAPE LINKEDIN POSTS")

        log.info(f"[Filter] Target Keywords: {', '.join(Config.TARGET_ROLE_KEYWORDS[:5])}... | "
              f"Max Target Exp: <= {Config.MAX_TARGET_EXPERIENCE} years")

        def process_batch(posts: list[dict]) -> None:
            """STEP 1-3 for one search query: save posts → filter → extract & save emails (right away)."""
            scrape_stats["posts"] += len(posts)
            relevant = []
            for post in posts:
                if db.save_post(post):
                    scrape_stats["new_posts"] += 1
                if is_job_relevant(post.get("post_text", ""))[0]:
                    relevant.append(post)
            scrape_stats["relevant"] += len(relevant)
            scrape_stats["skipped"] += len(posts) - len(relevant)
            found = extract_emails_from_posts(relevant) if relevant else []
            scrape_stats["emails_found"] += len(found)
            new_here = 0
            for record in found:
                if db.save_email(record):
                    new_here += 1
                    newly_saved_emails.add(record["email"].lower().strip())
            scrape_stats["new_emails"] += new_here
            log.info(f"[Pipeline] 💾 Query saved: {len(posts)} posts ({len(relevant)} relevant) → "
                  f"{new_here} new emails | run total: {scrape_stats['posts']} posts, {scrape_stats['new_emails']} new emails")

        # Resume after a restart: queries finished within LINKEDIN_QUERY_COOLDOWN_HOURS are not searched again
        recent = db.recently_searched(Config.LINKEDIN_QUERY_COOLDOWN_HOURS)

        playwright, browser, context, page = get_authenticated_browser()
        try:
            run_scraper(page, on_batch=process_batch,
                        skip_query=lambda q: db.query_key(q) in recent,
                        on_query_done=db.mark_query_done)
        except KeyboardInterrupt:
            log.warning(f"\n[Pipeline] ⚠️  Stopped by you — everything from completed queries is already saved "
                  f"({scrape_stats['posts']} posts, {scrape_stats['new_emails']} new emails).")
            raise
        finally:
            browser.close()
            playwright.stop()

        if not scrape_stats["posts"]:
            log.warning("\n[Pipeline] ⚠️  No posts scraped — falling through to MongoDB backlog...")
        else:
            log.info(f"[Pipeline] 💾 Saved {scrape_stats['new_posts']} new posts to MongoDB "
                  f"({scrape_stats['posts'] - scrape_stats['new_posts']} duplicates skipped)")

        # ─────────────────────────────────────────────────────────
        # STEP 2-3 ran per query above: filter by relevancy & extract emails
        # ─────────────────────────────────────────────────────────
        print_step(2, "FILTER BY RELEVANCY & EXPERIENCE + EXTRACT EMAILS (done per query)")
        log.info(f"[Filter] 🎯 {scrape_stats['relevant']} relevant posts kept | {scrape_stats['skipped']} skipped")
        if scrape_stats["relevant"]:
            log.info(f"[Pipeline] 💾 {scrape_stats['new_emails']} new emails saved | "
                  f"{scrape_stats['emails_found'] - scrape_stats['new_emails']} already in DB")
        else:
            log.info("[Pipeline] ℹ️  No relevant posts found in this scrape.")

        if scrape_only:
            elapsed = int((datetime.now() - start_time).total_seconds())
            stats = db.get_stats()
            profile_flag = f" --profile {Config.PROFILE_NAME}" if Config.PROFILE_NAME != "default" else ""
            log.info(f"""
╔══════════════════════════════════════════════════════════╗
║                 SCRAPE-ONLY COMPLETE ✅                  ║
╠══════════════════════════════════════════════════════════╣
║  Database               : {Config.MONGO_DB:<30}║
║  Posts Scraped Today    : {scrape_stats['posts']:<30}║
║  Relevant Posts         : {scrape_stats['relevant']:<30}║
║  Emails Extracted Today : {scrape_stats['emails_found']:<30}║
║  New Emails Saved       : {len(newly_saved_emails):<30}║
╠══════════════════════════════════════════════════════════╣
║  Total Posts in DB      : {stats['total_posts_scraped']:<30}║
║  Total Emails in DB     : {stats['total_emails_extracted']:<30}║
║  Time Taken             : {f"{elapsed}s":<30}║
╚══════════════════════════════════════════════════════════╝
ℹ️  Emails saved as pending. To send later (once SMTP is set):
   python main.py{profile_flag} --email-only
""")
            db.close()
            return

    else:
        # ─────────────────────────────────────────────────────────
        # SCRAPE_MODE = false → skip Steps 1-3 entirely
        # ─────────────────────────────────────────────────────────
        log.info("\n[Pipeline] ⏭️  SCRAPE_MODE=false — Skipping Steps 1-3 (no browser launched)")
        log.info("[Pipeline] 📂 Loading unsent pending emails from MongoDB backlog...")

    # ─────────────────────────────────────────────────────────
    # STEP 4: Filter via MongoDB (Newly Scraped / Pending Only)
    # ─────────────────────────────────────────────────────────
    print_step(4, "FILTER NEWLY SCRAPED / PENDING EMAILS")

    if Config.SCRAPE_MODE:
        if not newly_saved_emails:
            log.info("[Pipeline] ℹ️  No new emails scraped in this run (skipping already-saved emails in DB).")
            log.info("[Pipeline]    Run with --email-only if you want to send unsent pending backlog.")
            db.close()
            return
        pending_emails = db.get_pending_emails(only_emails=newly_saved_emails)
        log.info(f"[Pipeline] 🆕 {len(pending_emails)} newly scraped email(s) queued (saved DB backlog skipped)")
    else:
        pending_emails = db.get_pending_emails()

    if Config.KUBERNETES_MODE and pending_emails:
        before = len(pending_emails)
        pending_emails = [
            r for r in pending_emails
            if is_job_relevant(r.get("post_text", ""))[0]
        ]
        log.info(f"[Pipeline] ☸️  Kubernetes filter: {len(pending_emails)}/{before} pending email(s) are Kubernetes roles")

    # Never email an address that was already emailed by ANY platform/profile (before spending AI calls)
    if pending_emails:
        from mailer.sent_registry import SentRegistry
        registry = SentRegistry(Config.MONGO_URI, [Config.MONGO_DB])
        repaired = registry.mark_extracted_as_sent()
        pending_emails, dup_count = registry.filter_unsent(pending_emails)
        registry.close()
        if dup_count or repaired:
            log.info(f"[Pipeline] 🛡️  Skipped {dup_count} already-emailed address(es) "
                  f"(marked {repaired} stale record(s) as sent)")

    if not pending_emails:
        log.info("[Pipeline] ✅ No unsent pending emails to process.")
        db.close()
        return

    # ─────────────────────────────────────────────────────────
    # STEP 5: Validate Email Addresses (DNS MX & Anti-Bounce Check)
    # ─────────────────────────────────────────────────────────
    print_step(5, "VERIFY RECIPIENT EMAILS (DNS & MX RECORDS)")

    sent_today = db.get_sent_count_today()
    remaining_quota = max(0, Config.MAX_EMAILS_PER_DAY - sent_today)
    if remaining_quota == 0:
        log.warning(f"[Pipeline] ⚠️  Daily limit already reached ({sent_today}/{Config.MAX_EMAILS_PER_DAY} sent today). Stopping.")
        db.close()
        return

    verified_emails = []
    for record in pending_emails:
        target_email = record.get("email", "")

        if Config.SKIP_PERSONAL_EMAILS and is_personal_email(target_email):
            log.info(f"[Verifier] ⏭️  Skipping personal email (SKIP_PERSONAL_EMAILS=true): {target_email}")
            continue

        is_valid, reason = verify_email(target_email)
        if is_valid:
            verified_emails.append(record)
            log.info(f"[Verifier] ✅ {target_email} -> Active Mail Server confirmed")
            if len(verified_emails) >= remaining_quota:
                break
        else:
            log.warning(f"[Verifier] ⚠️  Skipping {target_email}: {reason}")
            db.mark_email_invalid(target_email, reason)

    if not verified_emails:
        log.warning("[Pipeline] ⚠️  No valid emails with active mail servers found. Stopping.")
        db.close()
        return

    log.info(f"[Pipeline] 🎯 {len(verified_emails)} verified emails ready to send (remaining daily quota: {remaining_quota})")

    # ─────────────────────────────────────────────────────────
    # STEP 6: Generate AI Emails
    # ─────────────────────────────────────────────────────────
    chain = Config.ai_provider_chain()
    first_ai = chain[0] if chain else "templates"
    print_step(6, f"GENERATE EMAILS WITH {Config.ai_chain_label()}")

    email_queue = []
    for i, record in enumerate(verified_emails, 1):
        log.info(f"\n[{first_ai.upper()}] [{i}/{len(verified_emails)}] Generating email for: {record['email']}")

        post_text = record.get("post_text", f"{Config.YOUR_ROLE} job opportunity")
        company = record.get("company", "")

        subject, body = generate_email_content(post_text, company)

        email_queue.append({
            "email": record["email"],
            "subject": subject,
            "body": body,
            "post_url": record.get("post_url", ""),
            "company": company,
        })

        # Local Ollama benefits from brief cooldown; Bedrock pacing is managed in llm_handler
        if first_ai == "ollama" and i < len(verified_emails):
            time.sleep(2.0)

    # ─────────────────────────────────────────────────────────
    # STEP 7: Send Emails via SMTP (or Preview in Dry Run)
    # ─────────────────────────────────────────────────────────
    if Config.DRY_RUN:
        print_step(7, "DRY RUN PREVIEW (SMTP SKIPPED)")
        for i, item in enumerate(email_queue, 1):
            log.info(f"\n[DryRun] [{i}/{len(email_queue)}] To: {item['email']}")
            log.info(f"[DryRun] Subject: {item['subject']}")
            log.info(f"[DryRun] Body preview: {item['body'][:220].replace(chr(10), ' ')}...")
        results = [{"email": item["email"], "status": "dry_run"} for item in email_queue]
        print_step(8, "LOG RESULTS TO MONGODB (SKIPPED IN DRY RUN)")
    else:
        print_step(7, "SEND EMAILS VIA SMTP")

        mailer = SMTPHandler(source="linkedin")
        if mailer.registry is None:
            log.warning("[Pipeline] ❌ Duplicate guard unavailable (MongoDB) — not sending to avoid repeat emails.")
            db.close()
            return

        # Test connection first
        if not mailer.test_connection():
            log.warning("[Pipeline] ❌ SMTP connection failed. Check your .env SMTP settings.")
            db.close()
            return

        results = []

        def _persist_result(item: dict, result: dict):
            results.append(result)
            if result["status"] == "sent":
                db.log_sent_email(
                    email=result["email"],
                    subject=item.get("subject", ""),
                    body=item.get("body", ""),
                    post_url=result.get("post_url", ""),
                    company=result.get("company", ""),
                )
            elif result["status"] == "skipped_duplicate":
                # Only the saved lead — never touch sent_emails (would overwrite e.g. "replied")
                db.emails.update_one({"email": result["email"].lower().strip()}, {"$set": {"status": "sent"}})
            elif result["status"] == "failed":
                if result.get("permanent_failure"):
                    db.update_email_status(result["email"], "bounced")
                else:
                    log.warning(f"[Pipeline] ⚠️  Transient send failure for {result['email']} — keeping pending for retry")

        try:
            mailer.send_batch(email_queue, on_result=_persist_result)
        except KeyboardInterrupt:
            log.warning("\n[Pipeline] ⚠️  Batch interrupted — already-sent emails were saved to MongoDB.")

        # ─────────────────────────────────────────────────────────
        # STEP 8: Log Results to MongoDB (Persisted per email above)
        # ─────────────────────────────────────────────────────────
        print_step(8, "MONGODB SYNC COMPLETE")

    # ─────────────────────────────────────────────────────────
    # FINAL SUMMARY
    # ─────────────────────────────────────────────────────────
    elapsed = int((datetime.now() - start_time).total_seconds())
    stats = db.get_stats()

    mode_str = "🟢 FULL PIPELINE" if Config.SCRAPE_MODE else "🟡 EMAIL-ONLY MODE"
    posts_scraped_display = scrape_stats["posts"] if Config.SCRAPE_MODE else "(skipped)"
    emails_extracted_display = scrape_stats["emails_found"] if Config.SCRAPE_MODE else "(skipped)"

    log.info(f"""
╔══════════════════════════════════════════════════════════╗
║                   PIPELINE COMPLETE ✅                   ║
╠══════════════════════════════════════════════════════════╣
║  Run Mode               : {mode_str:<30}║
║  Posts Scraped Today    : {str(posts_scraped_display):<30}║
║  Emails Extracted       : {str(emails_extracted_display):<30}║
║  Emails Sent Today      : {sum(1 for r in results if r['status']=='sent'):<30}║
║  Failed                 : {sum(1 for r in results if r['status']=='failed'):<30}║
╠══════════════════════════════════════════════════════════╣
║  ALL TIME STATS                                          ║
║  Total Posts in DB      : {stats['total_posts_scraped']:<30}║
║  Total Emails in DB     : {stats['total_emails_extracted']:<30}║
║  Total Sent             : {stats['total_sent']:<30}║
║  Replies Received       : {stats['replied']:<30}║
║  Reply Rate             : {stats['reply_rate']:<30}║
╠══════════════════════════════════════════════════════════╣
║  Time Taken             : {f"{elapsed}s":<30}║
╚══════════════════════════════════════════════════════════╝
    """)

    db.close()


def cli(argv: list[str] | None = None) -> None:
    """Entry point of the `job-applier` command and of `python main.py` (same flags).

    `--ai` / `--assisted-site` are read from sys.argv when this module is imported, before `config` loads."""
    args = parse_args(argv)

    platforms = [n for n, on in (("--naukri", args.naukri), ("--remote-radar", args.remote_radar),
                                 ("--wellfound", args.wellfound), ("--company-intel", args.company_intel)) if on]
    if len(platforms) > 1:
        log.error(f"[CLI ERROR] Pick one platform per run, got: {' '.join(platforms)}")
        sys.exit(2)
    platform = next((name for name, on in (("naukri", args.naukri), ("remote_radar", args.remote_radar),
                                           ("company_intel", args.company_intel),
                                           ("wellfound", args.wellfound or args.apply_only)) if on), "linkedin")
    setup_logging(platform, args.profile, to_file=not args.status)     # --status is read-only: no log file

    # Route to other platforms if requested
    if args.naukri:
        from naukri.main import run_pipeline as run_naukri_pipeline
        run_naukri_pipeline(args)
        sys.exit(0)
    if args.remote_radar:
        from remote_radar.main import run_pipeline as run_remote_radar_pipeline
        run_remote_radar_pipeline(args)
        sys.exit(0)
    if args.company_intel:
        from company_intel.main import run_pipeline as run_company_intel_pipeline
        run_company_intel_pipeline(args)
        sys.exit(0)
    if args.wellfound or args.apply_only:
        from wellfound.main import run_pipeline as run_wellfound_pipeline
        run_wellfound_pipeline(args)
        sys.exit(0)

    try:
        if args.profile:
            Config.load(args.profile)
    except ValueError as e:
        log.info(f"\n{e}")
        sys.exit(1)

    if args.status:
        # LinkedIn stats only — never start a scrape/send run from --status
        db = MongoHandler()
        stats = db.get_stats()
        pending = len(db.get_pending_emails())
        if args.kubernetes:
            Config.enable_kubernetes_mode()
        queries = {db.query_key(q) for q in Config.LINKEDIN_HASHTAGS if q.strip()}
        recent = db.recently_searched(Config.LINKEDIN_QUERY_COOLDOWN_HOURS) & queries
        db.close()
        log.info(f"\n📊 LINKEDIN STATUS (profile: {Config.PROFILE_NAME} | DB: {Config.MONGO_DB})")
        log.info(f"  Queries searched   : {len(recent)}/{len(queries)} in the last {Config.LINKEDIN_QUERY_COOLDOWN_HOURS:g}h"
              f" (next run searches the other {len(queries) - len(recent)}; --rescrape = all)")
        log.info(f"  Posts scraped      : {stats['total_posts_scraped']}")
        log.info(f"  Emails extracted   : {stats['total_emails_extracted']}")
        log.info(f"  Pending (sendable) : {pending}")
        log.info(f"  Sent total / today : {stats['total_sent']} / {stats['sent_today']} (max {Config.MAX_EMAILS_PER_DAY}/day)")
        log.info(f"  Replied / bounced  : {stats['replied']} / {stats['bounced']} (reply rate {stats['reply_rate']})")
        sys.exit(0)

    if args.test_smtp:
        try:
            Config.validate()
        except ValueError as e:
            log.info(f"\n{e}")
            sys.exit(1)
        ok = SMTPHandler().test_connection()
        sys.exit(0 if ok else 1)
    if args.dry_run:
        Config.DRY_RUN = True
    if getattr(args, "rescrape", False):
        Config.LINKEDIN_QUERY_COOLDOWN_HOURS = 0
    if args.kubernetes:
        Config.enable_kubernetes_mode()
    if args.email_only:
        Config.SCRAPE_MODE = False
    elif args.scrape or args.scrape_only:
        Config.SCRAPE_MODE = True
    try:
        run_pipeline(scrape_only=args.scrape_only)
    except KeyboardInterrupt:
        # completed queries are already saved; a restart resumes with the remaining ones
        log.info("\n[Pipeline] ⏹️  Stopped. Run the same command again to continue where you left off.")
        sys.exit(130)


if __name__ == "__main__":
    cli()
