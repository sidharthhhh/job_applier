"""
engine/cli.py
The `job-applier` command (also `python main.py`): one parser for every platform, then routing.

  job-applier                        LinkedIn hiring posts → AI email → send
  job-applier --naukri               Naukri scrape → auto-apply → recruiter email
  job-applier --wellfound            Wellfound scrape → apply
  job-applier --remote-radar         public remote job boards → CSV + cold email
  job-applier --company-intel        company research + outreach you review

The LinkedIn, Naukri and Wellfound bots live in personal/ (your own logins, never packaged). This module is the
only part of engine/ that imports personal/, and only when that platform runs.
"""

import argparse
import importlib.util
import os
import sys
from collections.abc import Callable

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

from engine.core.log import get_logger, setup_logging
from engine.core.recency import latest_days_arg

log = get_logger(__name__)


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

    if any(a in ("--gmail-drafts", "--draft-only") for a in argv):
        os.environ["EMAIL_DELIVERY"] = "drafts"     # every mailer saves to Drafts instead of sending, this run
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


def _require_personal(platform: str) -> None:
    """personal/ is not in the installed package: say so instead of a ModuleNotFoundError traceback."""
    if importlib.util.find_spec("personal") is None:
        log.error(f"[CLI ERROR] The {platform} bot is in personal/, which this install doesn't include. "
                  "Run it from a clone of the repository.")
        sys.exit(2)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse optional CLI overrides for profile, dry-run, and scrape mode."""
    parser = argparse.ArgumentParser(description="Job Applier: LinkedIn (default), Naukri, Wellfound, Remote Radar, "
                                                 "Company Intel, X Radar")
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
        help="Remote Radar: open every matched job link in your browser. --referrals: open LinkedIn people "
             "searches (2nd-degree) for companies where you know nobody",
    )
    # ── Tech Trends ────────────────────────────────────────
    parser.add_argument("--tech-trends", dest="tech_trends", action="store_true",
                        help="Tech Trends: what's hot in tech, AI, startups, funding and the economy (last "
                             "TRENDS_DAYS=14 days) from Hacker News, GitHub, dev.to, Lobsters and news feeds; report "
                             "under exports/, and X Radar / LinkedIn / Company Intel (--source trends) use the trends. "
                             "--status shows the last run")
    parser.add_argument("--x-trends", dest="x_trends", action="store_true",
                        help="X Trends: read X's Top search (popular posts) for AI, dev, DevOps, startups, launches, "
                             "science, tech news and connection posts (or --keywords / --hashtags) with the X bot, and "
                             "show what people engage with most: kinds of post, formats, topics, terms. --status "
                             "analyses what was read (no browsing), --preview-search shows the searches")
    # ── X Radar ────────────────────────────────────────────
    parser.add_argument("--x-radar", dest="x_radar", action="store_true",
                        help="X Radar: read X searches (hiring posts, people) with the X bot on its separate account")
    parser.add_argument("--jobs", action="store_true", help="X Radar: only hiring searches (Latest tab)")
    parser.add_argument("--people", action="store_true", help="X Radar: only People searches")
    parser.add_argument("--hashtags", type=str, default=None,
                        help="X Radar / X Trends: search only these hashtags this run, e.g. devopsjobs,hiring "
                             "(# optional)")
    parser.add_argument("--companies", action="store_true",
                        help="X Radar: dedicated search for companies hiring & engineering teams")
    parser.add_argument("--ceo", action="store_true",
                        help="X Radar: dedicated search for CEOs & founders")
    parser.add_argument("--cto", action="store_true",
                        help="X Radar: dedicated search for CTOs & engineering leaders")
    parser.add_argument("--product", action="store_true",
                        help="X Radar: dedicated search for product launches, SaaS & #buildinpublic")
    parser.add_argument("--location", type=str, default=None,
                        help="X Radar: focus searches & scoring on a location (e.g. Bengaluru, Remote, India). "
                             "Naukri: search and apply only to jobs in these places this run "
                             "(e.g. Pune or \"Bangalore, remote\"; replaces NAUKRI_LOCATIONS)")
    parser.add_argument("--raw", action="store_true",
                        help="X Radar: use pure raw keyword/regex filtering, extraction & sorting without AI")
    parser.add_argument("--reanalyse", action="store_true",
                        help="X Radar: run the AI analysis again on saved posts (no browsing)")
    parser.add_argument("--eval-analysis", dest="eval_analysis", action="store_true",
                        help="X Radar: measure the AI analysis on made-up labelled posts (a few AI calls)")
    parser.add_argument("--list", dest="x_list", nargs="?", const="act_now", default=None, metavar="BUCKET",
                        help="X Radar: show a bucket's discoveries, best first (act_now, worth_a_look, watch, "
                             "archived, all; default act_now)")
    parser.add_argument("--calibrate", action="store_true",
                        help="X Radar: mark discoveries 👍 / 👎 and refit the scoring weights")
    parser.add_argument("--trial", action="store_true",
                        help="X Radar: the one-week live trial scorecard (last 7 days: runs, posts read, useful "
                             "finds, X checks, replies you approved) against the bar for auto replies. Never opens X")
    parser.add_argument("--digest", action="store_true",
                        help="X Radar: today's digest (act now, collaborators, launches, funding, problems, open "
                             "source) and the trends, as HTML + CSV under exports/")
    parser.add_argument("--trends", action="store_true",
                        help="X Radar: rising topics and technologies (last 7 days vs the 4 weeks before) and the "
                             "companies seen most")
    parser.add_argument("--entity", metavar="NAME", default=None,
                        help="X Radar: everything about one company (domain or name) or person (@handle): "
                             "discoveries, research, emails, replies")
    parser.add_argument("--export", dest="x_export", action="store_true",
                        help="X Radar: CSV files of the discoveries, people, emails, phones and links (exports/)")
    parser.add_argument("--forget", metavar="HANDLE", default=None,
                        help="X Radar: delete a person (@handle) and the contacts saved from their posts")
    parser.add_argument("--x-engage", dest="x_engage", action="store_true",
                        help="X replies: the AI picks recent saved posts where you can add something and drafts "
                             "replies (review mode shows them; nothing is posted without --approve)")
    parser.add_argument("--approve", nargs="?", const="all", default=None, metavar="ID[,ID]|all",
                        help="X replies: post the drafted replies you approve (max 5 a day, 20-60 min apart)")
    parser.add_argument("--reject", default=None, metavar="ID[,ID]|all", help="X replies: drop drafted replies")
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
    parser.add_argument("--source", choices=["yc", "wellfound", "boards", "hn", "remoteintech", "oss", "techstars",
                                             "vc", "wikidata", "trends", "mnc", "all"],
                        default=None,
                        help="Company Intel: where companies come from (yc, wellfound, boards = Himalayas/WWR/…, "
                             "hn = Hacker News \"Who is hiring?\", remoteintech = Remote In Tech list, "
                             "oss = open-source companies, techstars, vc = VC portfolio job boards, "
                             "wikidata = companies based in --city, trends = startups and funded companies from "
                             "the last --tech-trends run, mnc = large companies hiring in India with their "
                             "Workday / SmartRecruiters / Greenhouse job boards, all)")
    parser.add_argument("--domain", action="append", help="Company Intel: research this domain (repeatable)")
    parser.add_argument("--domains-file", type=str, default=None, help="Company Intel: file with one domain per line")
    parser.add_argument("--regions", type=str, default=None, help="Company Intel: YC regions, e.g. Remote,India")
    parser.add_argument("--city", type=str, default=None,
                        help="Company Intel: only companies based or hiring in this city, e.g. Bengaluru, Pune, "
                             "Gurugram, Berlin, 'Cambridge, US' (CI_CITY)")
    parser.add_argument("--city-mode", choices=["any", "hq", "jobs"], default=None,
                        help="Company Intel with --city: any = based there OR hiring there (default), "
                             "hq = based there, jobs = your roles open there")
    parser.add_argument("--include-remote", action="store_true",
                        help="Company Intel with --city: remote roles open to your country count as in the city")
    parser.add_argument("--keywords", type=str, default=None,
                        help="Company Intel: YC tag keywords, e.g. devops,infrastructure. "
                             "X Radar: search only these words this run, e.g. kubernetes,\"platform engineer\". "
                             "X Trends: what goes viral about these words (X's Top tab)")
    parser.add_argument("--all-companies", action="store_true", help="Company Intel: include YC companies not hiring")
    parser.add_argument("--refresh", action="store_true",
                        help="Company Intel: re-research recently researched companies. --find-email: open the "
                             "profile again instead of the saved result")
    parser.add_argument("--export-only", action="store_true", help="Company Intel: export all stored companies and exit")
    parser.add_argument("--min-fit", type=int, default=0, metavar="N",
                        help="Company Intel: leave companies with a fit score below N (0-100) out of the export")
    parser.add_argument("--followups", action="store_true",
                        help="Company Intel: list sent emails with no reply after --followup-days (sends nothing)")
    parser.add_argument("--followup-days", type=int, default=7, help="Company Intel --followups/--snooze: days (default 7)")
    parser.add_argument("--mark-replied", action="append", metavar="DOMAIN", help="Company Intel: they replied (repeatable)")
    parser.add_argument("--followed-up", action="append", metavar="DOMAIN", help="Company Intel: you sent a follow-up (repeatable)")
    parser.add_argument("--stop-followup", action="append", metavar="DOMAIN", help="Company Intel: stop reminding me (repeatable)")
    parser.add_argument("--snooze", action="append", metavar="DOMAIN", help="Company Intel: hide for --followup-days (repeatable)")
    parser.add_argument("--ai", type=str, default=None, metavar="PROVIDERS",
                        help="AI providers for this run, in order, e.g. --ai claude,openai or --ai gemini,claude "
                             "(bedrock, gemini, claude, openai/chatgpt, grok, ollama, assisted). Overrides ENABLE_* switches. "
                             "'assisted' = you paste prompts into ChatGPT/Claude/Gemini in your browser (no API key).")
    parser.add_argument("--rescrape", nargs="?", type=int, const=0, default=None, metavar="N",
                        help="LinkedIn: search every query again (even ones finished recently), reading only the "
                             "top N newest posts of each (default LINKEDIN_RESCRAPE_MAX_POSTS=10). "
                             "Wellfound: read every role page again, jobs already saved included")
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
    parser.add_argument("--redraft", action="store_true",
                        help="Company Intel outreach: rewrite saved dry-run drafts. --referrals: rewrite unsent asks")
    parser.add_argument("--review", action="store_true",
                        help="Company Intel outreach: approve / edit / reject drafts (nothing is sent without approval)")
    parser.add_argument("--send", action="store_true",
                        help="Company Intel outreach: send ONLY the drafts you approved")
    # ── LinkedIn search tuning ─────────────────────────────
    parser.add_argument("--query-report", action="store_true",
                        help="LinkedIn: which of your search queries find posts that fit you and emails (read-only, CSV)")
    parser.add_argument("--preview-search", action="store_true",
                        help="LinkedIn / X Radar: print the exact search and URL each query runs with your settings, "
                             "and exit")
    parser.add_argument("--dedupe-posts", action="store_true",
                        help="LinkedIn: remove repeat copies of the same post from the database (backup first; "
                             "--dry-run only counts)")
    parser.add_argument("--find-email", dest="find_email", nargs="+", default=None, metavar="PROFILE",
                        help="LinkedIn: the email a member shows (Contact info, About, their own website), one "
                             "profile at a time with your logged-in bot: a link or a name, e.g. "
                             "https://www.linkedin.com/in/jane-doe or jane-doe (several: one after another)")
    parser.add_argument("--find-email-file", dest="find_email_file", default=None, metavar="FILE",
                        help="LinkedIn: --find-email for every profile link in FILE (one per line, # comments)")
    # ── Drafts first: review in your mailbox, then send (every platform) ──
    parser.add_argument("--gmail-drafts", "--draft-only", dest="gmail_drafts", action="store_true",
                        help="Save every email to your mailbox's Drafts folder instead of sending it (any platform). "
                             "Edit / delete them in Gmail, then --send-drafts. Same as EMAIL_DELIVERY=drafts")
    parser.add_argument("--drafts", action="store_true",
                        help="Show the drafts waiting in your Drafts folder (and record the ones you sent or deleted)")
    parser.add_argument("--send-drafts", action="store_true",
                        help="Send every waiting draft as it is now in your mailbox (your edits included); "
                             "daily cap, gaps and duplicate checks apply. Use --limit N, --dry-run to preview")
    # ── Apply links from saved LinkedIn posts (job boards, forms, careers pages) ──
    parser.add_argument("--apply-links", action="store_true",
                        help="List the apply links (job boards, forms, careers pages) in your saved LinkedIn hiring posts, "
                             "check them (still open? fits you?) and export a CSV. Reads saved posts only; --limit N "
                             "links checked per run (default 40), --open opens the top 10, --dry-run skips the checks")
    parser.add_argument("--ats-apply", dest="ats_apply", nargs="?", const="all", default=None,
                        choices=["all", "intel", "links", "naukri"],
                        help="Apply on companies' own career sites: Greenhouse / Lever / Workday roles Company Intel "
                             "found (intel), open Greenhouse / Lever links from --apply-links (links) and Naukri's "
                             "'apply on company site' jobs (naukri); default all. Workday and other sites get an account "
                             "(CAREER_ACCOUNT_EMAIL, a unique password per site). Visible window by default (you finish "
                             "captchas / unanswerable questions); --limit N, --dry-run fills without sending, "
                             "ATS_MAX_APPLIES_PER_DAY (15), ATS_MAX_PER_COMPANY (2 per 30 days)")
    parser.add_argument("--ats-accounts", dest="ats_accounts", action="store_true",
                        help="List the career-site accounts --ats-apply made or reset for this profile (sites, status; "
                             "never the passwords, which are in Windows Credential Manager)")
    parser.add_argument("--latest", nargs="?", const=1, default=None, type=latest_days_arg, metavar="DAYS",
                        help="Naukri / Wellfound / --ats-apply: only jobs posted in the last DAYS days this run "
                             "(default 1 = the last 24 hours, up to 30; e.g. --latest 2). Naukri searches its 'posted "
                             "within' jobs and checks each card; Wellfound uses each listing's posting time; saved "
                             "older jobs wait for a normal run")
    parser.add_argument("--job-url", dest="job_url", default=None, metavar="URL",
                        help="With --ats-apply: apply to this one job link (any career site), e.g. "
                             "--ats-apply --job-url \"https://careers.example.com/jobs/42\". With --find-people: "
                             "the job's link in the asks")
    parser.add_argument("--applied", action="append", default=None, metavar="URL",
                        help="Apply links: you applied through this link (repeatable)")
    parser.add_argument("--skip-link", action="append", default=None, metavar="URL",
                        help="Apply links: not interested, hide this link (repeatable)")
    # ── Referral Radar: who you know at the companies hiring for you ──
    parser.add_argument("--referrals", nargs="?", const="all", default=None, metavar="COMPANY",
                        help="Match the saved openings that fit you (Company Intel, apply links, Naukri company-site "
                             "jobs) with the people you know (your LinkedIn connections export, your own list in "
                             "profiles/<you>/contacts.txt, authors of hiring posts the LinkedIn bot saved, your GitHub "
                             "network): the best people to ask at each company, scored, with a short message you "
                             "review and send yourself → exports/referrals_<profile>.csv. "
                             "Give a company name for just that one. --status shows the funnel, --redraft rewrites "
                             "unsent messages, --dry-run saves nothing")
    parser.add_argument("--find-people", dest="find_people", default=None, metavar="COMPANY",
                        help="Referral Radar: the bot finds people at ONE company on LinkedIn (its People tab, your "
                             "field, one results page; your logged-in LinkedIn bot), scores them and drafts asks you "
                             "send yourself. A company name, or its LinkedIn link "
                             "(https://www.linkedin.com/company/<name>). At most REFERRAL_FIND_PER_DAY a day, "
                             "REFERRAL_FIND_GAP_MINUTES apart; a company searched in the last 30 days uses the people "
                             "saved then (--refresh searches again). --job-url adds the job's link to the asks")
    parser.add_argument("--import-connections", dest="import_connections", default=None, metavar="FILE",
                        help="Import LinkedIn's export of your connections (Settings → Data privacy → Get a copy of "
                             "your data → Connections) for --referrals. Nothing is scraped")
    parser.add_argument("--mark", nargs=2, action="append", default=None, metavar=("ID", "STATUS"),
                        help="With --referrals: what happened to an ask, e.g. --mark 12 sent (sent, followed_up, "
                             "replied, referred, interview, declined, skip). Repeatable")
    # ── Do-not-contact list (every platform) ───────────────
    parser.add_argument("--do-not-contact", action="append", default=None, metavar="EMAIL_OR_DOMAIN",
                        help="Never email this address (or every address at this domain) again, on any platform. "
                             "Repeatable. Use it when someone asks you not to write again")
    parser.add_argument("--allow-contact", action="append", default=None, metavar="EMAIL_OR_DOMAIN",
                        help="Remove an address or domain from your do-not-contact list")
    parser.add_argument("--do-not-contact-list", action="store_true",
                        help="Show your do-not-contact list and exit")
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
        "--check-replies",
        action="store_true",
        help="LinkedIn: read your mailbox now for replies to the emails you sent and list who replied (sends "
             "nothing, changes nothing in the mailbox). Every LinkedIn run also does this at the end",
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
        "--retry-failed",
        action="store_true",
        help="Wellfound: re-attempt jobs previously marked as failed (otherwise failed jobs are skipped)",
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
        help="Days before re-applying to a job",
    )
    parser.add_argument(
        "--browser", default=None, metavar="NAME", choices=["chrome", "msedge", "edge", "brave", "chromium"],
        help="The browser the bots open this run: chrome (default), msedge, brave or chromium (Playwright's own). "
             "Overrides BROWSER in your profile.env; each browser keeps its own saved logins",
    )
    parser.add_argument(
        "--headed", "--no-headless",
        dest="headed",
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


def manage_do_not_contact(args: argparse.Namespace, registry_factory=None) -> bool:
    """--do-not-contact / --allow-contact / --do-not-contact-list. True when one of them ran (then exit)."""
    if not (args.do_not_contact or args.allow_contact or args.do_not_contact_list):
        return False
    from engine.core.config import Config

    Config.load(args.profile)
    if registry_factory is None:
        from engine.mail.sent_registry import SentRegistry
        registry_factory = SentRegistry
    registry = registry_factory(Config.MONGO_URI, [Config.MONGO_DB])
    try:
        for entry in args.do_not_contact or []:
            try:
                log.info(f"[Do-not-contact] ⛔ Added {registry.block(entry, reason='added with --do-not-contact')}"
                         " — it will never be emailed again, on any platform")
            except ValueError as err:
                log.error(f"[Do-not-contact] ❌ {err}")
        for entry in args.allow_contact or []:
            removed = registry.unblock(entry)
            log.info(f"[Do-not-contact] {'✅ Removed' if removed else 'ℹ️  Not on the list:'} {entry.strip()}")
        if args.do_not_contact_list:
            entries = registry.blocked_entries()
            log.info(f"[Do-not-contact] {len(entries)} entr{'y' if len(entries) == 1 else 'ies'}"
                     f" (database {Config.MONGO_DB})")
            for d in entries:
                added = d.get("added_at")
                log.info(f"  {d['entry']}" + (f"   added {added:%Y-%m-%d}" if added else ""))
    finally:
        registry.close()
    return True


def cli(argv: list[str] | None = None) -> None:
    """Entry point of the `job-applier` command and of `python main.py` (same flags).

    `--ai` / `--assisted-site` are read from sys.argv when this module is imported, before `config` loads."""
    args = parse_args(argv)
    try:
        _route(args)
    except Exception as err:
        if type(err).__name__ != "ServerSelectionTimeoutError":      # pymongo: no MongoDB server answered
            raise
        log.error("\n[MongoDB] ❌ Can't reach MongoDB — is it running? Start it (the MongoDB service, or your "
                  "MongoDB container) and run the command again. Connection: MONGO_URI in your profile.env")
        sys.exit(1)


def _route(args: argparse.Namespace) -> None:
    if getattr(args, "browser", None):
        from engine.browser.choice import set_browser
        set_browser(args.browser)                       # this run's browser, over BROWSER
    platforms = [n for n, on in (("--naukri", args.naukri), ("--remote-radar", args.remote_radar),
                                 ("--wellfound", args.wellfound), ("--company-intel", args.company_intel),
                                 ("--x-radar", args.x_radar), ("--x-engage", args.x_engage),
                                 ("--tech-trends", args.tech_trends), ("--x-trends", args.x_trends)) if on]
    if len(platforms) > 1:
        log.error(f"[CLI ERROR] Pick one platform per run, got: {' '.join(platforms)}")
        sys.exit(2)
    platform = next((name for name, on in (("naukri", args.naukri), ("remote_radar", args.remote_radar),
                                           ("company_intel", args.company_intel),
                                           ("x", args.x_radar or args.x_engage or args.x_trends),
                                           ("tech_trends", args.tech_trends),
                                           ("wellfound", args.wellfound or args.apply_only)) if on), "linkedin")
    if args.do_not_contact or args.allow_contact or args.do_not_contact_list:
        setup_logging("do_not_contact", args.profile, to_file=False)    # list upkeep: console only
        manage_do_not_contact(args)
        sys.exit(0)
    if (args.jobs or args.people or args.reanalyse or args.eval_analysis or args.x_list or args.calibrate
            or args.trial or args.digest or args.trends or args.entity or args.x_export or args.forget
            or (args.hashtags and not args.x_trends)
            or args.companies or args.ceo or args.cto or args.product or args.raw
            or (args.location and not args.naukri)) \
            and not args.x_radar:
        log.error("[CLI ERROR] --jobs / --people / --hashtags / --companies / --ceo / --cto / --product / "
                  "--raw / --reanalyse / --eval-analysis / --list / --calibrate / --trial / --digest / "
                  "--trends / --entity / --export / --forget are for X Radar: add --x-radar "
                  "(--location works with --x-radar or --naukri)")
        sys.exit(2)
    if args.latest and not (args.naukri or args.wellfound or args.apply_only or args.ats_apply):
        log.error("[CLI ERROR] --latest is for Naukri, Wellfound or --ats-apply: add --naukri or --wellfound")
        sys.exit(2)
    if (args.approve is not None or args.reject) and not args.x_engage:
        log.error("[CLI ERROR] --approve / --reject are for X replies: add --x-engage")
        sys.exit(2)
    if args.x_trends and (args.preview_search or args.status):
        setup_logging("x", args.profile, to_file=False)                     # read-only: console only
        _require_personal("X")
        from personal.x.trends import run_x_trends
        run_x_trends(args)
        sys.exit(0)
    if args.x_radar and args.trial:
        setup_logging("x", args.profile, to_file=False)                     # read-only: console only
        _require_personal("X")
        from personal.x.main import run_x_radar
        run_x_radar(args)
        sys.exit(0)
    if args.x_radar and args.preview_search:
        setup_logging("x", args.profile, to_file=False)                     # read-only: console only
        _require_personal("X")
        from personal.x.main import preview as preview_x
        preview_x(args)
        sys.exit(0)
    if args.query_report or args.preview_search or args.dedupe_posts:
        if platforms:
            log.error("[CLI ERROR] --query-report / --preview-search / --dedupe-posts are for LinkedIn: "
                      "run them without a platform flag")
            sys.exit(2)
        if args.dedupe_posts:
            setup_logging("linkedin_dedupe", args.profile)                   # changes the database: keep a log file
            from engine.linkedin.dedupe import run_dedupe
            run_dedupe(args)
            sys.exit(0)
        setup_logging("linkedin_queries", args.profile, to_file=False)       # read-only: console only
        from engine.linkedin.report import run_preview_search, run_query_report
        if args.query_report:
            run_query_report(args)
        else:
            run_preview_search(args)
        sys.exit(0)
    if (args.find_email or args.find_email_file) and platforms:
        log.error("[CLI ERROR] --find-email uses your LinkedIn bot: run it without a platform flag")
        sys.exit(2)
    if args.drafts or args.send_drafts:
        if platforms:
            log.error("[CLI ERROR] --drafts / --send-drafts work across every platform: run them without a platform flag")
            sys.exit(2)
        setup_logging("drafts", args.profile, to_file=bool(args.send_drafts and not args.dry_run))
        from engine.mail.draft_queue import run_drafts_command
        run_drafts_command(args)
        sys.exit(0)
    if args.apply_links or args.applied or args.skip_link:
        if platforms:
            log.error("[CLI ERROR] --apply-links reads your saved LinkedIn posts: run it without a platform flag")
            sys.exit(2)
        setup_logging("apply_links", args.profile, to_file=not (args.applied or args.skip_link))
        from engine.applylinks.main import run_apply_links
        run_apply_links(args)
        sys.exit(0)
    if args.referrals or args.import_connections or args.mark or args.find_people:
        if platforms:
            log.error("[CLI ERROR] --referrals / --import-connections read saved openings and your connections: run "
                      "them without a platform flag")
            sys.exit(2)
        if args.mark and not args.referrals:
            log.error("[CLI ERROR] --mark is for referral asks: add --referrals, e.g. --referrals --mark 12 sent")
            sys.exit(2)
        read_only = (args.status and not args.import_connections) or args.dry_run
        setup_logging("referrals", args.profile, to_file=not read_only)
        if not read_only:
            from engine.core.run_lock import hold_run_lock
            if not hold_run_lock("referrals", args.profile):
                sys.exit(0)
        searcher: Callable[..., dict] | None = None
        if args.find_people and not args.dry_run:           # the bot reads LinkedIn: the LinkedIn bot's own reader
            _require_personal("LinkedIn")
            from personal.linkedin.people_search import search_company_people
            searcher = search_company_people
        from engine.referrals.main import run_referrals
        run_referrals(args, people_searcher=searcher)
        sys.exit(0)
    if args.ats_accounts:
        setup_logging("ats_apply", args.profile, to_file=False)
        from engine.atsapply.main import show_accounts
        show_accounts(args)
        sys.exit(0)
    if args.ats_apply:
        if platforms:
            log.error("[CLI ERROR] --ats-apply reads saved jobs (Company Intel, apply links, Naukri): run it without a "
                      "platform flag, e.g. --ats-apply naukri")
            sys.exit(2)
        setup_logging("ats_apply", args.profile, to_file=True)
        from engine.core.run_lock import hold_run_lock
        if not hold_run_lock("ats_apply", args.profile):
            sys.exit(0)
        from engine.atsapply.main import run_ats_apply
        run_ats_apply(args)
        sys.exit(0)
    setup_logging(platform, args.profile, to_file=not args.status)     # --status is read-only: no log file
    if not args.status:
        # Other profiles / platforms run in parallel; a second run of THIS platform + profile waits for the first
        from engine.core.run_lock import hold_run_lock
        if not hold_run_lock(platform, args.profile):
            sys.exit(0)

    if args.find_email or args.find_email_file:
        _require_personal("LinkedIn")
        from personal.linkedin.find_email import run_find_email
        run_find_email(args)
        sys.exit(0)

    # Route to other platforms if requested
    if args.naukri:
        _require_personal("naukri")
        from personal.naukri.main import run_pipeline as run_naukri_pipeline
        run_naukri_pipeline(args)
        sys.exit(0)
    if args.remote_radar:
        from engine.discovery.main import run_pipeline as run_remote_radar_pipeline
        run_remote_radar_pipeline(args)
        sys.exit(0)
    if args.tech_trends:
        from engine.trends.main import run_tech_trends
        run_tech_trends(args)
        sys.exit(0)
    if args.company_intel:
        from engine.research.main import run_pipeline as run_company_intel_pipeline
        run_company_intel_pipeline(args)
        sys.exit(0)
    if args.x_radar:
        _require_personal("X")
        from personal.x.main import run_x_radar
        run_x_radar(args)
        sys.exit(0)
    if args.x_trends:
        _require_personal("X")
        from personal.x.trends import run_x_trends
        run_x_trends(args)
        sys.exit(0)
    if args.x_engage:
        _require_personal("X")
        from personal.x.engage import run_x_engage
        run_x_engage(args)
        sys.exit(0)
    if args.wellfound or args.apply_only:
        _require_personal("wellfound")
        from personal.wellfound.main import run_pipeline as run_wellfound_pipeline
        run_wellfound_pipeline(args)
        sys.exit(0)

    _require_personal("LinkedIn")
    from personal.linkedin.main import run as run_linkedin
    run_linkedin(args)


if __name__ == "__main__":
    cli()
