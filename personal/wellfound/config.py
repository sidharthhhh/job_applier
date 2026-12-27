"""
personal/wellfound/config.py
Wellfound settings, read through the shared root loader (`config.Config`: root .env < profiles/<name>/profile.env
< shell env), the same way as Naukri, Remote Radar and Company Intel. This module reads no file itself.
  · per-person keys (login, search, your answers) come only from the active profile — never the default person's .env
  · WF_* knobs (limits, delays, collections, on/off switches) may also come from the root .env
"""

import re

from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger
from engine.core.recency import DEFAULT_SORT, sort_setting

log = get_logger(__name__)


def _yes(value: str | None, default: bool) -> bool:
    """A yes/no answer to a profile question; left empty → the default."""
    value = (value or "").strip().lower()
    return default if not value else value in ("true", "1", "yes", "y", "on")


def _switch(key: str, default: bool) -> bool:
    """An on/off knob (WF_AUTO_APPLY…): not set → the default; set → on only for true/1/yes, so a blank value is off."""
    raw = BaseConfig.raw_setting(key)
    return default if raw is None else raw.strip().lower() in ("true", "1", "yes")


def _int(key: str, default: int, per_person: bool = False) -> int:
    get = BaseConfig.profile_setting if per_person else BaseConfig.setting
    try:
        return int(get(key, str(default)))
    except ValueError:
        return default


def _list(raw: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


class WellfoundConfig:
    PROFILE_NAME: str = "default"

    # ── Wellfound login (per person) ─────────────────────────────
    EMAIL: str = ""
    PASSWORD: str = ""

    # ── Job search (per person; nothing about any field is built in) ──
    # Role pages from wellfound.com/role/<slug>. Empty → built from the person's search (see role_pages_from_search).
    ROLE_SLUGS: list[str] = []
    MAX_ROLE_PAGES: int = 12                 # most role pages built from a search (each costs a few minutes)
    LOCATION_SLUG: str = "worldwide"         # "worldwide", "remote", or a country/city slug e.g. "india"
    MAX_TARGET_EXPERIENCE: float = 3.0
    # The person's search: their TARGET_ROLE_KEYWORDS + YOUR_ROLE titles (from the root Config)
    TARGET_ROLE_KEYWORDS: list[str] = []
    ROLE_PHRASES: list[str] = []
    TITLE_KEYWORDS: list[str] = []           # job TITLE must contain one (whole words). Empty → from ROLE_SLUGS.
    EXCLUDE_TITLE_KEYWORDS: list[str] = []   # never applied to (plus seniority words when you target <= 3 years)

    # ── Your answers (the questions in profile.env) ─────────────
    ANY_TECH_JOB: bool = False               # also any software/tech job (engineer, developer, SRE, DevOps…)?
    TECH_EXCEPT: list[str] = []              # more non-tech title words (added to role_filter.DEFAULT_TECH_EXCEPT)
    COFOUNDER_JOBS: bool = False             # kinds of post: yes = apply to them too (role_filter.POST_KINDS)
    EQUITY_ONLY_JOBS: bool = False
    VOLUNTEER_JOBS: bool = False
    INTERNSHIPS: bool = False
    CONTRACT_JOBS: bool = True

    # ── Pipeline ─────────────────────────────────────────────────
    SCRAPE_MODE: bool = True                 # false = backlog mode: apply to jobs already saved in MongoDB
    AUTO_APPLY: bool = True                  # click Apply on Wellfound itself
    SORT: str = DEFAULT_SORT                 # latest = apply to the newest jobs first | relevance = saved order
    MAX_JOB_AGE_DAYS: int = 7                # only jobs posted in the last N days are scraped / applied to (0 = any)
    LATEST_DAYS: int = 0                     # --latest [DAYS]: this run's window instead of WF_MAX_JOB_AGE_DAYS
    APPLY_NOTE_MAX_WORDS: int = 80           # intro note sent with the application
    HEADLESS: bool = True

    # ── Safety limits ────────────────────────────────────────────
    MAX_APPLIES_PER_DAY: int = 40
    APPLY_COOLDOWN_DAYS: int = 30
    EMAIL_COOLDOWN_DAYS: int = 15
    MAX_EMAILS_PER_DAY: int = 30
    DELAY_BETWEEN_ACTIONS: int = 4           # seconds

    # ── Candidate, SMTP, Ollama (intro-note retry) and MongoDB: the root Config's values ──
    YOUR_NAME: str = "Candidate"
    YOUR_ROLE: str = ""
    YOUR_SKILLS: str = ""
    YOUR_EXPERIENCE: str = ""
    YOUR_EDUCATION: str = ""
    YOUR_LOCATION: str = ""
    YOUR_VALUE_PROPOSITION: str = ""
    YOUR_MOBILE: str = ""
    YOUR_LINKEDIN: str = ""
    YOUR_GITHUB: str = ""
    YOUR_PORTFOLIO: str = ""
    RESUME_PATH: str = ""
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_EMAIL: str = ""
    SMTP_PASSWORD: str = ""
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "gemma3:12b"
    MONGO_URI: str = "mongodb://localhost:27017"
    MONGO_DB: str = "linkedin_scraper"
    WF_JOBS_COLLECTION: str = "wf_scraped_jobs"
    WF_APPLIED_COLLECTION: str = "wf_applied_jobs"
    WF_EMAILS_COLLECTION: str = "wf_extracted_emails"
    WF_SENT_COLLECTION: str = "wf_sent_emails"

    _FROM_ROOT = ("YOUR_NAME", "YOUR_ROLE", "YOUR_SKILLS", "YOUR_EXPERIENCE", "YOUR_EDUCATION", "YOUR_LOCATION",
                  "YOUR_VALUE_PROPOSITION", "YOUR_MOBILE", "YOUR_LINKEDIN", "YOUR_GITHUB", "YOUR_PORTFOLIO",
                  "RESUME_PATH", "SMTP_HOST", "SMTP_PORT", "SMTP_EMAIL", "SMTP_PASSWORD", "OLLAMA_BASE_URL",
                  "OLLAMA_MODEL", "MONGO_URI", "MONGO_DB", "MAX_TARGET_EXPERIENCE", "EMAIL_COOLDOWN_DAYS",
                  "MAX_EMAILS_PER_DAY")
    _COLLECTIONS = {"WF_JOBS_COLLECTION": "wf_scraped_jobs", "WF_APPLIED_COLLECTION": "wf_applied_jobs",
                    "WF_EMAILS_COLLECTION": "wf_extracted_emails", "WF_SENT_COLLECTION": "wf_sent_emails"}

    @classmethod
    def load(cls, profile: str | None = None) -> None:
        """
        (Re)load for one person (None / "default" = the root .env person). Loads the root Config for the same
        person too: the mailer and the AI writer read it, so emails never go out with another person's identity.
        Raises ValueError when the profile does not exist.
        """
        BaseConfig.load(profile)
        cls.refresh()
        if cls.PROFILE_NAME != "default":
            log.info(f"[Config] 👤 Loaded candidate profile: '{cls.PROFILE_NAME}' ({cls.YOUR_NAME} | {cls.YOUR_ROLE})")
            log.info(f"[Config] 🎯 Wellfound roles ({len(cls.ROLE_SLUGS)}): {', '.join(cls.ROLE_SLUGS[:4])}...")
            log.info(f"[Config] 🗄️ Database: {cls.MONGO_DB} | Resume: {cls.RESUME_PATH}")

    @classmethod
    def refresh(cls) -> None:
        """Take every setting from the root Config as it is loaded right now (no file is read here)."""
        s, ps = BaseConfig.setting, BaseConfig.profile_setting
        cls.PROFILE_NAME = BaseConfig.PROFILE_NAME
        for attr in cls._FROM_ROOT:
            setattr(cls, attr, getattr(BaseConfig, attr))
        for attr, default in cls._COLLECTIONS.items():
            setattr(cls, attr, s(attr, default))

        cls.EMAIL = ps("WELLFOUND_EMAIL")
        cls.PASSWORD = ps("WELLFOUND_PASSWORD")
        cls.LOCATION_SLUG = ps("WELLFOUND_LOCATION", "worldwide")
        cls.TARGET_ROLE_KEYWORDS = list(BaseConfig.TARGET_ROLE_KEYWORDS)
        cls.ROLE_PHRASES = list(BaseConfig.role_phrases())
        cls.MAX_ROLE_PAGES = _int("WF_MAX_ROLE_PAGES", 12, per_person=True)
        # The person's own WELLFOUND_ROLE_SLUGS, else pages built from THEIR search. Never the default
        # person's root .env pages (for a named profile) and never a built-in list.
        cls.ROLE_SLUGS = _list(ps("WELLFOUND_ROLE_SLUGS")) or cls.role_pages_from_search()
        cls.TITLE_KEYWORDS = _list(ps("WF_TITLE_KEYWORDS"))
        cls.EXCLUDE_TITLE_KEYWORDS = _list(ps("WF_EXCLUDE_TITLE_KEYWORDS") or ps("EXCLUDE_TITLE_KEYWORDS"))

        # The person's own answers; unanswered → the defaults
        cls.ANY_TECH_JOB = _yes(ps("WF_ANY_TECH_JOB"), False)
        cls.TECH_EXCEPT = _list(ps("WF_TECH_EXCEPT"))
        cls.COFOUNDER_JOBS = _yes(ps("WF_COFOUNDER_JOBS"), False)
        cls.EQUITY_ONLY_JOBS = _yes(ps("WF_EQUITY_ONLY_JOBS"), False)
        cls.VOLUNTEER_JOBS = _yes(ps("WF_VOLUNTEER_JOBS"), False)
        cls.INTERNSHIPS = _yes(ps("WF_INTERNSHIPS"), False)
        cls.CONTRACT_JOBS = _yes(ps("WF_CONTRACT_JOBS"), True)

        cls.SCRAPE_MODE = _switch("WF_SCRAPE_MODE", True)
        cls.AUTO_APPLY = _switch("WF_AUTO_APPLY", True)
        cls.SORT = sort_setting(s("WF_SORT", DEFAULT_SORT))
        cls.MAX_JOB_AGE_DAYS = _int("WF_MAX_JOB_AGE_DAYS", 7, per_person=True)
        cls.LATEST_DAYS = 0
        cls.HEADLESS = _switch("HEADLESS", True)
        cls.APPLY_NOTE_MAX_WORDS = _int("WF_APPLY_NOTE_MAX_WORDS", 80)
        cls.MAX_APPLIES_PER_DAY = _int("WF_MAX_APPLIES_PER_DAY", 40)
        cls.APPLY_COOLDOWN_DAYS = _int("WF_APPLY_COOLDOWN_DAYS", 30)
        cls.DELAY_BETWEEN_ACTIONS = _int("WF_DELAY_BETWEEN_ACTIONS", 4)

    @classmethod
    def role_pages_from_search(cls) -> list[str]:
        """
        Wellfound role pages built from the person's own search: their YOUR_ROLE titles, then the job titles
        in TARGET_ROLE_KEYWORDS ("site reliability engineer", "customer success manager"). Skills and single
        words ("kubernetes", "excel") are not titles and are skipped. Nothing built in.
        """
        from personal.wellfound.role_filter import ends_with_role
        titles = list(cls.ROLE_PHRASES) + [k for k in cls.TARGET_ROLE_KEYWORDS if ends_with_role(k)]
        slugs = [re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") for title in titles]
        return list(dict.fromkeys(s for s in slugs if s))[:max(1, cls.MAX_ROLE_PAGES)]

    @classmethod
    def allow(cls) -> dict[str, bool]:
        """Your yes/no answers per kind of post (role_filter.POST_KINDS)."""
        return {"cofounder": cls.COFOUNDER_JOBS, "equity_only": cls.EQUITY_ONLY_JOBS,
                "volunteer": cls.VOLUNTEER_JOBS, "internship": cls.INTERNSHIPS, "contract": cls.CONTRACT_JOBS}

    @classmethod
    def answers_line(cls) -> str:
        """'any tech job: no · co-founder: no · equity-only: no · volunteer: no · internships: no · contract: yes'"""
        yn = {True: "yes", False: "no"}
        a = cls.allow()
        return (f"any tech job: {yn[cls.ANY_TECH_JOB]} · co-founder: {yn[a['cofounder']]} · "
                f"equity-only: {yn[a['equity_only']]} · volunteer: {yn[a['volunteer']]} · "
                f"internships: {yn[a['internship']]} · contract: {yn[a['contract']]}")

    @classmethod
    def search_terms(cls) -> list[str]:
        """Everything this person searches for: title keywords, role pages, YOUR_ROLE titles, TARGET_ROLE_KEYWORDS."""
        terms = (list(cls.TITLE_KEYWORDS) + [s.replace("-", " ") for s in cls.ROLE_SLUGS]
                 + list(cls.ROLE_PHRASES) + list(cls.TARGET_ROLE_KEYWORDS))
        return list(dict.fromkeys(x.strip() for x in terms if x and x.strip()))

    @classmethod
    def display(cls, apply_only: bool = False, scrape_only: bool = False, limit: int | None = None, dry_run: bool = False):
        if scrape_only:
            mode = "🔍 SCRAPE-ONLY (Scrape Wellfound ➜ Save to MongoDB)"
        elif apply_only:
            mode = "⚡ APPLY-ONLY (Skip Scrape ➜ Apply Directly to Unapplied DB Jobs)"
        elif cls.SCRAPE_MODE:
            mode = "🟢 FULL PIPELINE (Scrape + Apply + Email)"
        else:
            mode = "🟡 BACKLOG MODE (Skip Scrape ➜ Apply to DB Jobs + Email)"

        max_app = limit if limit is not None else cls.MAX_APPLIES_PER_DAY
        log.info("=" * 55)
        log.info("📋 WELLFOUND CONFIGURATION")
        log.info("=" * 55)
        log.info(f"  Pipeline Mode    : {mode}")
        if dry_run:
            log.info("  Dry Run Mode     : 🧪 YES (Simulate applications without submitting)")
        log.info(f"  Profile          : {cls.PROFILE_NAME}")
        log.info(f"  Candidate        : {cls.YOUR_NAME} ({cls.YOUR_ROLE})")
        log.info(f"  Role Pages       : {cls.ROLE_SLUGS[:3]}... ({len(cls.ROLE_SLUGS)} total)")
        from personal.wellfound.role_filter import searched_roles
        roles = sorted(searched_roles(cls.search_terms()))
        log.info(f"  Roles You Search : {', '.join(roles) if roles else '(any — your search names no role)'}")
        log.info(f"  Your Answers     : {cls.answers_line()}")
        log.info(f"  Location         : {cls.LOCATION_SLUG}")
        log.info(f"  Auto Apply       : {'✅ Yes' if cls.AUTO_APPLY else '❌ No'}")
        order = ("Newest first (newest posted jobs applied first)" if cls.SORT == "latest"
                 else "Order saved, oldest first (WF_SORT=relevance)")
        log.info(f"  Order            : {order}")
        if cls.LATEST_DAYS:
            from engine.core.recency import latest_flag, latest_span
            log.info(f"  Job Age          : posted in the last {latest_span(cls.LATEST_DAYS)} only "
                     f"({latest_flag(cls.LATEST_DAYS)})")
        else:
            log.info(f"  Job Age          : "
                     f"{f'posted in the last {cls.MAX_JOB_AGE_DAYS} days' if cls.MAX_JOB_AGE_DAYS else 'any'}"
                     " (WF_MAX_JOB_AGE_DAYS)")
        log.info(f"  Max Applies/Run  : {max_app}")
        log.info(f"  Apply Cooldown   : {cls.APPLY_COOLDOWN_DAYS} days")
        log.info(f"  Target Max Exp   : <= {cls.MAX_TARGET_EXPERIENCE} years")
        log.info(f"  AI chain         : {BaseConfig.ai_chain_label()}")
        log.info(f"  Database         : {cls.MONGO_DB}")
        log.info(f"  MongoDB URI      : {cls.MONGO_URI}")
        log.info(f"  Resume           : {cls.RESUME_PATH}")
        log.info("=" * 55)

    @classmethod
    def validate(cls, scrape_mode: bool | None = None, check_smtp: bool = True, check_auth: bool = True) -> bool:
        errors = []
        where = "your profile.env" if cls.PROFILE_NAME != "default" else ".env"
        if check_auth:
            if not cls.EMAIL:
                errors.append(f"WELLFOUND_EMAIL is required in {where}")
            if not cls.PASSWORD:
                errors.append(f"WELLFOUND_PASSWORD is required in {where}")
        if check_smtp:
            if not cls.SMTP_EMAIL:
                errors.append("SMTP_EMAIL is required (or pass --no-email)")
            if not cls.SMTP_PASSWORD:
                errors.append("SMTP_PASSWORD is required (or pass --no-email)")
        if errors:
            log.warning("\n[Config] ❌ Missing required settings:")
            for e in errors:
                log.info(f"   • {e}")
            return False
        return True


# The person the root Config loaded at import (the root .env, or PROFILE=<name>); run_pipeline loads --profile
WellfoundConfig.refresh()
