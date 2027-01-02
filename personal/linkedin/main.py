"""
personal/linkedin/main.py
LinkedIn hiring posts → email extractor → MongoDB dedup → AI email → SMTP sender.

Run: job-applier [--profile NAME] [--scrape-only | --email-only] [--dry-run] [--status]
     (`job-applier` parses the flags and calls run() here)
"""

import argparse
import sys
import time
from datetime import datetime

from engine.ai.email_writer import generate_email_content
from engine.ai.relevance_filter import is_job_relevant
from engine.ai.router import check_llm_status
from engine.core.config import Config
from engine.core.log import get_logger
from engine.linkedin.post_leads import build_post_lead, export_leads_csv, leads_csv_path, log_post_leads
from engine.mail.email_verifier import is_personal_email, verify_email
from engine.mail.smtp_handler import SMTPHandler
from personal.linkedin.database.mongo_handler import MongoHandler
from personal.linkedin.scraper.email_extractor import extract_emails_from_posts
from personal.linkedin.scraper.linkedin_scraper import BrowserClosedError, run_scraper
from personal.linkedin.scraper.session_manager import get_authenticated_browser

log = get_logger(__name__)


def add_trend_queries() -> list[str]:
    """Add the last --tech-trends run's "#hiring #<skill>" searches (TRENDS_FOR_LINKEDIN, on by default)."""
    try:
        from engine.trends.main import for_linkedin
        extra = for_linkedin()
    except Exception:                                # trends are a bonus: never a reason to stop
        return []
    have = {q.strip().lower() for q in Config.LINKEDIN_HASHTAGS}
    added = [q for q in extra if q.lower() not in have]
    Config.LINKEDIN_HASHTAGS.extend(added)           # the same list as LINKEDIN_SEARCH_QUERIES
    if added:
        log.info(f"[Scraper] 🔥 Tech Trends adds {len(added)} searches: {', '.join(added)} (TRENDS_FOR_LINKEDIN=false "
                 "turns this off)")
    return added


def rescrape_limit(value) -> int:
    """--rescrape N reads the top N posts of each query; bare --rescrape uses LINKEDIN_RESCRAPE_MAX_POSTS."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return Config.LINKEDIN_RESCRAPE_MAX_POSTS


def incremental_options(db) -> dict:
    """LINKEDIN_INCREMENTAL (on by default, off with --rescrape): each query searches only the period since its last
    finished search, and posts you already saved are skipped while scrolling. {} = the full search, as before."""
    if not Config.LINKEDIN_INCREMENTAL:
        return {}
    from pymongo.errors import PyMongoError

    from engine.linkedin.incremental import date_filter_since, known_window_days, label
    from personal.linkedin.database.mongo_handler import _utcnow

    configured = Config.get_linkedin_date_filter()
    try:
        last = db.last_searched()
        known = db.known_post_keys(known_window_days(configured))
    except PyMongoError as err:
        log.warning(f"[Scraper] ⚠️  Couldn't read earlier searches ({err}) — searching the full {label(configured)}.")
        return {}

    def date_filter_for(query: str) -> str:
        # measured when the query is actually searched: a full run can take hours (and a login before it)
        return date_filter_since(last.get(db.query_key(query)), configured, _utcnow())

    queries = list(dict.fromkeys(q.strip() for q in Config.LINKEDIN_HASHTAGS if q.strip()))
    narrower = sum(1 for q in queries if date_filter_for(q) != configured)
    saved = sum(1 for k in known if k.startswith("hash:"))        # one text hash per post (links are extra keys)
    log.info(f"[Scraper] 📅 Only new posts: {narrower}/{len(queries)} queries were searched recently and use a "
             f"shorter date filter (the rest: {label(configured)}). {saved} posts you already saved are skipped "
             "while scrolling. Full search: --rescrape or LINKEDIN_INCREMENTAL=false")
    return {"date_filter_for": date_filter_for, "known": known}


def relevant_pending(pending: list[dict]) -> list[dict]:
    """
    The role guardrail before sending: only leads whose post hires for your role or a similar one (and fits your
    years, seniority and --k8s) are kept. Checked again right before sending, so a backlog saved under older rules,
    or a post without its text, is never emailed.
    """
    kept: list[dict] = []
    skipped: list[tuple[str, str]] = []
    for r in pending:
        ok, reason = is_job_relevant(r.get("post_text", ""))
        if ok:
            kept.append(r)
        else:
            skipped.append((r.get("email", "?"), reason))
    if skipped:
        label = "Kubernetes filter" if Config.KUBERNETES_MODE else "Role guardrail"
        log.info(f"[Pipeline] 🛡️  {label}: {len(kept)}/{len(pending)} pending email(s) fit your roles "
                 f"({len(skipped)} skipped: other roles, seniority or years)")
        for email, reason in skipped[:5]:
            log.info(f"[Pipeline]     ⏭️  Skipped {email}: {reason}")
        if len(skipped) > 5:
            log.info(f"[Pipeline]     … and {len(skipped) - 5} more")
    return kept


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


def run_pipeline(scrape_only: bool = False) -> bool:
    """Main pipeline execution. True when it ended with the final summary (which shows the replies), False when it
    stopped early (nothing to send, daily limit, ...): then run() shows the replies on their own."""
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
                log.warning(f"[Init] ⚠️  Fallback {fb_name} not ready ({fb_status.get('note', '')}) — "
                            "DevOps templates will be used if primary fails.")
        elif not llm_status["running"]:
            log.info("[Init] ℹ️  Will use DevOps fallback email templates.")

    # ── Connect to MongoDB ─────────────────────────────────
    log.info("\n[Init] Connecting to MongoDB...")
    db = MongoHandler()

    # ── Track totals for summary (initialized here so always defined) ──────
    # Posts are saved, filtered and mined for emails after EACH search query (see process_batch), so an
    # interrupted run keeps everything already scraped and RAM never holds more than one query's posts.
    scrape_stats = {"posts": 0, "new_posts": 0, "relevant": 0, "skipped": 0, "emails_found": 0, "new_emails": 0, "leads": 0}
    newly_saved_emails: set[str] = set()
    run_leads: list[dict] = []
    seen_lead_keys: set[str] = set()
    # The leads CSV is written after EVERY search (not only at the end), so a run that stops early keeps it
    csv_out = leads_csv_path(Config.PROFILE_NAME)
    csv_state = {"failed": False, "written": 0}

    def save_leads_csv() -> bool:
        """Merge this run's leads into the CSV. False when it couldn't be written (e.g. open in Excel): the leads
        are in MongoDB already, and the next search (or the end of the run) tries again. Never stops the run."""
        if not run_leads:
            return True
        try:
            export_leads_csv(run_leads, csv_out)
        except Exception as err:
            if not csv_state["failed"]:
                log.warning(f"[Leads] ⚠️  Couldn't write {csv_out} ({type(err).__name__}: {err}). Close it if it's "
                            "open in Excel: it's written again after the next search. The leads are saved in MongoDB.")
            csv_state["failed"] = True
            return False
        csv_state["failed"] = False
        csv_state["written"] = len(run_leads)
        return True

    if Config.SCRAPE_MODE:
        # ─────────────────────────────────────────────────────────
        # STEP 1: Scrape LinkedIn Posts
        # ─────────────────────────────────────────────────────────
        print_step(1, "SCRAPE LINKEDIN POSTS")

        log.info(f"[Filter] Target Keywords: {', '.join(Config.TARGET_ROLE_KEYWORDS[:5])}... | "
              f"Max Target Exp: <= {Config.MAX_TARGET_EXPERIENCE} years")

        def process_batch(posts: list[dict]) -> None:
            """STEP 1-3 for one search query: save posts → filter → extract leads, phones, links & emails."""
            scrape_stats["posts"] += len(posts)
            relevant = []
            for post in posts:
                lead = build_post_lead(post)
                # Enrich post document so scraped_posts in MongoDB also stores extracted metadata
                post["job_title"] = lead["job_title"]
                post["experience_required"] = lead["experience_required"]
                post["location"] = lead["location"]
                post["phones"] = lead["phones"]
                post["emails"] = lead["emails"]
                post["job_links"] = lead["job_links"]
                post["apply_links"] = lead["apply_links"]

                if db.save_post(post):
                    scrape_stats["new_posts"] += 1
                if is_job_relevant(post.get("post_text", ""))[0]:
                    relevant.append(post)
                    if hasattr(db, "save_job_lead"):
                        db.save_job_lead(lead)
                    lkey = lead["post_url"] or lead["content_hash"] or f"{lead['poster_name']}|{lead['job_title']}"
                    if lkey not in seen_lead_keys:
                        seen_lead_keys.add(lkey)
                        run_leads.append(lead)
                        scrape_stats["leads"] += 1
            if len(run_leads) != csv_state["written"] or csv_state["failed"]:
                save_leads_csv()                     # new leads (or a failed write) → CSV now, not only at the end
            scrape_stats["relevant"] += len(relevant)
            scrape_stats["skipped"] += len(posts) - len(relevant)
            found = extract_emails_from_posts(relevant) if relevant else []
            scrape_stats["emails_found"] += len(found)
            new_here = 0
            for record in found:
                if db.save_email(record, waiting=True):     # waiting to be sent: kept even if this run stops
                    new_here += 1
                    newly_saved_emails.add(record["email"].lower().strip())
            scrape_stats["new_emails"] += new_here
            log.info(f"[Pipeline] 💾 Query saved: {len(posts)} posts ({len(relevant)} relevant) → "
                  f"{new_here} new emails | run total: {scrape_stats['posts']} posts, {scrape_stats['new_emails']} new emails")

        # Resume after a restart: queries finished within LINKEDIN_QUERY_COOLDOWN_HOURS are not searched again
        recent = db.recently_searched(Config.LINKEDIN_QUERY_COOLDOWN_HOURS)
        incremental = incremental_options(db)

        playwright, browser, _context, page = get_authenticated_browser()
        try:
            run_scraper(page, on_batch=process_batch,
                        skip_query=lambda q: db.query_key(q) in recent,
                        on_query_done=db.mark_query_done, **incremental)
        except (KeyboardInterrupt, BrowserClosedError) as stop:
            how = "the browser window was closed" if isinstance(stop, BrowserClosedError) else "by you"
            log.warning(f"\n[Pipeline] ⚠️  Stopped ({how}) — everything from completed queries is already saved "
                  f"({scrape_stats['posts']} posts, {scrape_stats['new_emails']} new emails). The next run sends "
                  "these emails too.")
            if run_leads and save_leads_csv():
                log.info(f"[Leads] 💾 {len(run_leads)} job lead(s) from this run are in the CSV: {csv_out}")
            raise
        except Exception:
            save_leads_csv()                         # any other stop: keep the CSV current, then show the error
            raise
        finally:
            try:
                browser.close()             # already gone when the window was closed: never hide the real error
            except Exception:
                pass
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

        # ─────────────────────────────────────────────────────────
        # STEP 3: Print Job Links, Phones, Details & Export CSV
        # ─────────────────────────────────────────────────────────
        print_step(3, "EXTRACTED JOB POSTS, LINKS & PHONES → CSV + MONGODB")
        if run_leads:
            # already written after each search: this only retries a failed write
            saved = save_leads_csv() if csv_state["failed"] or csv_state["written"] != len(run_leads) else True
            log_post_leads(run_leads, csv_path=csv_out if saved else None)
        else:
            log.info("[Leads] ℹ️  No relevant job leads collected in this scrape.")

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
ℹ️  Emails saved as pending: the next normal run sends them. Or send every saved pending email (once SMTP is set):
   python main.py{profile_flag} --email-only
""")
            db.close()
            return False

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

    def settle(before: list[dict], after: list[dict]) -> None:
        """Emails dropped for good (other roles, emailed already, personal address) stop waiting to be sent."""
        if Config.DRY_RUN:
            return
        kept = {str(r.get("email", "")).lower().strip() for r in after}
        db.done_waiting([r.get("email", "") for r in before if str(r.get("email", "")).lower().strip() not in kept])

    if Config.SCRAPE_MODE:
        # this run's new emails, plus the unsent ones a run left waiting when it stopped before sending (and unsent
        # ones found again in a new post); the older saved backlog stays for --email-only
        pending_emails = db.get_pending_emails(waiting=True)
        if not pending_emails:
            log.info("[Pipeline] ℹ️  No new emails scraped in this run (skipping already-saved emails in DB).")
            log.info("[Pipeline]    Run with --email-only if you want to send unsent pending backlog.")
            db.close()
            return False
        earlier = sum(1 for r in pending_emails if str(r.get("email", "")).lower().strip() not in newly_saved_emails)
        log.info(f"[Pipeline] 🆕 {len(pending_emails) - earlier} newly scraped email(s) queued"
                 + (f" + {earlier} saved earlier and not sent yet (a run stopped before sending, or found again)"
                    if earlier else "") + " (older saved backlog skipped)")
    else:
        pending_emails = db.get_pending_emails()

    if pending_emails:
        before = pending_emails
        pending_emails = relevant_pending(pending_emails)
        settle(before, pending_emails)

    # Never email an address that was already emailed by ANY platform/profile (before spending AI calls)
    if pending_emails:
        from engine.mail.sent_registry import SentRegistry
        registry = SentRegistry(Config.MONGO_URI, [Config.MONGO_DB])
        repaired = registry.mark_extracted_as_sent()
        before = pending_emails
        pending_emails, dup_count = registry.filter_unsent(pending_emails)
        registry.close()
        settle(before, pending_emails)
        if dup_count or repaired:
            log.info(f"[Pipeline] 🛡️  Skipped {dup_count} already-emailed address(es) "
                  f"(marked {repaired} stale record(s) as sent)")

    if not pending_emails:
        log.info("[Pipeline] ✅ No unsent pending emails to process.")
        db.close()
        return False

    # ─────────────────────────────────────────────────────────
    # STEP 5: Validate Email Addresses (DNS MX & Anti-Bounce Check)
    # ─────────────────────────────────────────────────────────
    print_step(5, "VERIFY RECIPIENT EMAILS (DNS & MX RECORDS)")

    sent_today = db.get_sent_count_today()
    remaining_quota = max(0, Config.MAX_EMAILS_PER_DAY - sent_today)
    if remaining_quota == 0:
        log.warning(f"[Pipeline] ⚠️  Daily limit already reached ({sent_today}/{Config.MAX_EMAILS_PER_DAY} sent today). Stopping.")
        db.close()
        return False

    verified_emails = []
    personal: list[dict] = []
    for record in pending_emails:
        target_email = record.get("email", "")

        if Config.SKIP_PERSONAL_EMAILS and is_personal_email(target_email):
            log.info(f"[Verifier] ⏭️  Skipping personal email (SKIP_PERSONAL_EMAILS=true): {target_email}")
            personal.append(record)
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

    settle(personal, [])
    if not verified_emails:
        log.warning("[Pipeline] ⚠️  No valid emails with active mail servers found. Stopping.")
        db.close()
        return False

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

        # Local Ollama benefits from brief cooldown; Bedrock pacing is managed in engine/ai/providers/transport.py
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
            return False

        # Test connection first
        if not mailer.test_connection():
            log.warning("[Pipeline] ❌ SMTP connection failed. Check your .env SMTP settings.")
            db.close()
            return False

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
                    message_id=result.get("message_id", ""),
                )
            elif result["status"] == "drafted":
                # Saved to your Drafts folder (EMAIL_DELIVERY=drafts): not sent yet, but no longer pending
                db.emails.update_one({"email": result["email"].lower().strip()}, {"$set": {"status": "drafted"}})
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
    replies = gather_replies_safely(db)            # read the mailbox first, so the reply numbers below are current
    stats = db.get_stats()
    replied = stats["replied"]                     # emails that got a reply (a person counts once per email)
    new_people = len({str(r.get("sent_id")) for r in replies["new"]}) if replies else 0
    reply_line = str(replied)
    if replies and replies.get("checked"):
        reply_line += f" (+{new_people} found, not saved)" if Config.DRY_RUN else f" ({new_people} new)"
    reply_rate = f"{replied / stats['total_sent'] * 100:.1f}%" if stats["total_sent"] else "0%"

    mode_str = "🟢 FULL PIPELINE" if Config.SCRAPE_MODE else "🟡 EMAIL-ONLY MODE"
    posts_scraped_display = scrape_stats["posts"] if Config.SCRAPE_MODE else "(skipped)"
    emails_extracted_display = scrape_stats["emails_found"] if Config.SCRAPE_MODE else "(skipped)"

    log.info(f"""
╔══════════════════════════════════════════════════════════╗
║                   PIPELINE COMPLETE ✅                   ║
╠══════════════════════════════════════════════════════════╣
║  Run Mode               : {mode_str:<30}║
║  Posts Scraped Today    : {posts_scraped_display!s:<30}║
║  Emails Extracted       : {emails_extracted_display!s:<30}║
║  Emails Sent Today      : {sum(1 for r in results if r['status']=='sent'):<30}║
║  Failed                 : {sum(1 for r in results if r['status']=='failed'):<30}║
╠══════════════════════════════════════════════════════════╣
║  ALL TIME STATS                                          ║
║  Total Posts in DB      : {stats['total_posts_scraped']:<30}║
║  Total Emails in DB     : {stats['total_emails_extracted']:<30}║
║  Total Sent             : {stats['total_sent']:<30}║
║  Replies Received       : {reply_line:<30}║
║  Reply Rate             : {reply_rate:<30}║
╠══════════════════════════════════════════════════════════╣
║  Time Taken             : {f"{elapsed}s":<30}║
╚══════════════════════════════════════════════════════════╝
    """)
    if replies is not None:
        try:
            from engine.linkedin.replies import show_replies
            show_replies(db, replies, save=not Config.DRY_RUN)       # who replied, under the summary
        except Exception as err:
            log.warning(f"[Replies] ⚠️  Couldn't list the replies: {type(err).__name__}: {err}")

    db.close()
    return True


def gather_replies_safely(db) -> dict | None:
    """New replies from your mailbox for the final summary; None when CHECK_REPLIES=false or the check failed."""
    from engine.linkedin.replies import gather_replies, replies_enabled

    if not replies_enabled():
        return None
    try:
        return gather_replies(db, save=not Config.DRY_RUN)
    except KeyboardInterrupt:                # the emails are sent and saved: skip only the check, keep the summary
        log.info("\n[Replies] ⏭️  Reply check skipped (Ctrl+C). The next run checks again.")
        return None
    except Exception as err:                 # never let the report turn a finished run into a failed one
        log.warning(f"[Replies] ⚠️  Couldn't check replies: {type(err).__name__}: {err}")
        return None


def report_replies(force: bool = False) -> None:
    """Who replied to your emails: reads your mailbox (read-only) and lists them. For a run that stopped before the
    final summary (CHECK_REPLIES=false turns it off; --check-replies runs it on its own). A dry run saves nothing."""
    from engine.linkedin.replies import replies_enabled, run_reply_check

    if not (force or replies_enabled()):
        return
    try:
        db = MongoHandler()
    except Exception as err:
        log.warning(f"[Replies] ⚠️  Couldn't check replies: MongoDB isn't reachable ({type(err).__name__})")
        return
    try:
        run_reply_check(db, save=not Config.DRY_RUN)
    except Exception as err:                 # never let the report turn a finished run into a failed one
        log.warning(f"[Replies] ⚠️  Couldn't check replies: {type(err).__name__}: {err}")
    finally:
        db.close()


def run(args: argparse.Namespace) -> None:
    """LinkedIn (`job-applier` with no platform flag): --status, --test-smtp, or scrape → AI email → send."""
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
        waiting = len(db.get_pending_emails(waiting=True))       # per profile and mode, like the search checkpoints
        queries = {db.query_key(q) for q in Config.LINKEDIN_HASHTAGS if q.strip()}
        recent = db.recently_searched(Config.LINKEDIN_QUERY_COOLDOWN_HOURS) & queries
        from engine.linkedin.replies import status_lines
        latest = status_lines(db)
        db.close()
        log.info(f"\n📊 LINKEDIN STATUS (profile: {Config.PROFILE_NAME} | DB: {Config.MONGO_DB})")
        log.info(f"  Queries searched   : {len(recent)}/{len(queries)} in the last {Config.LINKEDIN_QUERY_COOLDOWN_HOURS:g}h"
                 f" (next run searches the other {len(queries) - len(recent)}; --rescrape = all)")
        log.info(f"  Only new posts     : {'on' if Config.LINKEDIN_INCREMENTAL else 'off'} (LINKEDIN_INCREMENTAL: each "
                 "query searches only since its last search; --rescrape = full search)")
        log.info(f"  Posts scraped      : {stats['total_posts_scraped']}")
        log.info(f"  Emails extracted   : {stats['total_emails_extracted']}")
        log.info(f"  Pending (sendable) : {pending}")
        log.info(f"  Waiting to send    : {waiting} (scraped but not sent yet, e.g. a run stopped early: the next run "
                 "sends them)")
        log.info(f"  Sent total / today : {stats['total_sent']} / {stats['sent_today']} (max {Config.MAX_EMAILS_PER_DAY}/day)")
        log.info(f"  Replied / bounced  : {stats['replied']} / {stats['bounced']} (reply rate {stats['reply_rate']})")
        for i, line in enumerate(latest):
            log.info(f"  {'Latest replies' if i == 0 else '':<19}: {line}")
        log.info("  (each run checks your mailbox for replies at the end; --check-replies checks it now)")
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
    if getattr(args, "check_replies", False):
        try:
            report_replies(force=True)
        except KeyboardInterrupt:
            log.info("\n[Replies] ⏹️  Stopped.")
            sys.exit(130)
        sys.exit(0)
    rescrape = getattr(args, "rescrape", None)
    if rescrape is not None and rescrape is not False:
        Config.LINKEDIN_QUERY_COOLDOWN_HOURS = 0
        Config.LINKEDIN_INCREMENTAL = False          # full date window, and posts you have are read again
        Config.MAX_POSTS_PER_SEARCH = min(Config.MAX_POSTS_PER_SEARCH, rescrape_limit(rescrape))
        log.info(f"[Scraper] 🔁 --rescrape: every query again, top {Config.MAX_POSTS_PER_SEARCH} posts of each")
    if args.kubernetes:
        Config.enable_kubernetes_mode()
    if args.email_only:
        Config.SCRAPE_MODE = False
    elif args.scrape or args.scrape_only:
        Config.SCRAPE_MODE = True
    if Config.SCRAPE_MODE:
        add_trend_queries()
    try:
        if not run_pipeline(scrape_only=args.scrape_only):
            report_replies()                 # no final summary (the run ended early): the replies on their own
    except KeyboardInterrupt:
        # completed queries are already saved; a restart resumes with the remaining ones
        log.info("\n[Pipeline] ⏹️  Stopped. Run the same command again to continue where you left off.")
        sys.exit(130)
    except BrowserClosedError:
        # like Ctrl+C: nothing is generated or sent after the browser was closed mid-scrape
        log.info("\n[Pipeline] ⏹️  The browser window was closed, so the run stopped (no emails were sent). "
                 "Run the same command again to continue where you left off.")
        sys.exit(1)
