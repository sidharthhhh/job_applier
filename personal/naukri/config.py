"""
personal/naukri/config.py
Configuration for the Naukri Job Application Automator.

Candidate identity, screening answers (CTC, notice period, location...), SMTP,
AI providers and MongoDB all come from the shared root `config.Config`
(root .env < profiles/<name>/profile.env < shell env). Only NAUKRI_* knobs live here.
No personal data is hardcoded in this module.
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger
from personal.naukri.recency import DEFAULT_SORT, sort_setting

log = get_logger(__name__)


def _list(raw: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _bool(raw: str, default: bool) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("true", "1", "yes")


def _int(raw: str, default: int) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


# Only for the explicit --kubernetes mode; normal runs search the profile's own job titles
DEFAULT_K8S_KEYWORDS = (
    "kubernetes engineer,kubernetes administrator,kubernetes devops engineer,"
    "devops engineer kubernetes,sre kubernetes,platform engineer kubernetes,"
    "openshift administrator,eks engineer"
)


class NaukriConfig:
    PROFILE_NAME: str = "default"

    # ── Naukri credentials (used only to pre-fill the login page) ─
    EMAIL: str = ""
    PASSWORD: str = ""

    # ── Search ──────────────────────────────────────────────────
    KEYWORDS: list[str] = []
    LOCATIONS: list[str] = []
    FRESHNESS_DAYS: int = 15
    LATEST_DAYS: int = 0            # --latest [DAYS]: only jobs posted in the last DAYS days (this run; 0 = off)
    SORT: str = DEFAULT_SORT        # latest: search by date + apply newest first | relevance: Naukri's ranking
    MAX_TARGET_EXPERIENCE: float = 3.0
    TARGET_ROLE_KEYWORDS: list[str] = []
    KUBERNETES_MODE: bool = False

    # ── Pipeline ────────────────────────────────────────────────
    SCRAPE_MODE: bool = True
    AUTO_APPLY: bool = True
    SEND_EMAILS: bool = True
    DRY_RUN: bool = False
    HEADLESS: bool = False  # Naukri's Akamai WAF blocks headless browsers (403)
    APPLY_COMPANY_SITES: bool = False
    COMPANY_SITES_LIMIT: int = 0

    # ── Limits ──────────────────────────────────────────────────
    PAGES_PER_SEARCH: int = 2
    MAX_POSTS_PER_KEYWORD: int = 30
    MAX_APPLIES_PER_DAY: int = 40
    APPLY_COOLDOWN_DAYS: int = 30
    EMAIL_COOLDOWN_DAYS: int = 15
    MAX_EMAILS_PER_DAY: int = 30
    DELAY_BETWEEN_ACTIONS: int = 4

    # ── Candidate (mirrored from root Config for display/convenience) ──
    YOUR_NAME: str = ""
    YOUR_ROLE: str = ""
    YOUR_EXPERIENCE: str = ""
    RESUME_PATH: str = ""
    SMTP_EMAIL: str = ""
    SMTP_PASSWORD: str = ""

    # ── MongoDB ─────────────────────────────────────────────────
    MONGO_URI: str = "mongodb://localhost:27017"
    MONGO_DB: str = "linkedin_scraper"
    NAUKRI_JOBS_COLLECTION = "naukri_scraped_jobs"
    NAUKRI_APPLIED_COLLECTION = "naukri_applied_jobs"
    NAUKRI_EMAILS_COLLECTION = "naukri_extracted_emails"
    NAUKRI_SENT_COLLECTION = "naukri_sent_emails"

    @classmethod
    def load(cls, profile: str | None = None, kubernetes: bool = False):
        """(Re)load for one person (the root Config too). Call once at pipeline start."""
        BaseConfig.load(profile)
        if kubernetes:
            BaseConfig.enable_kubernetes_mode()
        cls.refresh(kubernetes)

    @classmethod
    def refresh(cls, kubernetes: bool = False):
        """Take the settings from the root Config as it is loaded right now (no file is read here)."""
        s = BaseConfig.setting
        ps = BaseConfig.profile_setting  # per-person keys: never from root .env

        cls.PROFILE_NAME = BaseConfig.PROFILE_NAME
        cls.EMAIL = ps("NAUKRI_EMAIL")
        cls.PASSWORD = ps("NAUKRI_PASSWORD")

        cls.KUBERNETES_MODE = kubernetes
        if kubernetes:
            cls.KEYWORDS = _list(ps("NAUKRI_KUBERNETES_KEYWORDS", DEFAULT_K8S_KEYWORDS))
        else:
            # NAUKRI_KEYWORDS > the active profile's own job titles (YOUR_ROLE) and TARGET_ROLE_KEYWORDS
            cls.KEYWORDS = _list(ps("NAUKRI_KEYWORDS", ",".join(BaseConfig.search_terms(10))))
        cls.LOCATIONS = _list(ps("NAUKRI_LOCATIONS", ""))
        cls.FRESHNESS_DAYS = _int(s("NAUKRI_FRESHNESS_DAYS", "15"), 15)
        cls.LATEST_DAYS = 0
        cls.SORT = sort_setting(s("NAUKRI_SORT", DEFAULT_SORT))
        cls.MAX_TARGET_EXPERIENCE = float(
            s("NAUKRI_MAX_TARGET_EXPERIENCE", str(BaseConfig.MAX_TARGET_EXPERIENCE))
        )
        # Kubernetes mode → BaseConfig.TARGET_ROLE_KEYWORDS already swapped to K8s keywords
        cls.TARGET_ROLE_KEYWORDS = list(BaseConfig.TARGET_ROLE_KEYWORDS)

        cls.SCRAPE_MODE = _bool(s("NAUKRI_SCRAPE_MODE"), True)
        cls.AUTO_APPLY = _bool(s("NAUKRI_AUTO_APPLY"), True)
        cls.SEND_EMAILS = True
        cls.DRY_RUN = BaseConfig.DRY_RUN
        cls.HEADLESS = _bool(s("NAUKRI_HEADLESS"), False)
        # after the run: apply on the company sites of the "Apply on company site" jobs (--ats-apply naukri)
        cls.APPLY_COMPANY_SITES = _bool(s("NAUKRI_APPLY_COMPANY_SITES"), False)
        cls.COMPANY_SITES_LIMIT = _int(s("NAUKRI_COMPANY_SITES_LIMIT"), 0)

        cls.PAGES_PER_SEARCH = _int(s("NAUKRI_PAGES_PER_SEARCH", "2"), 2)
        cls.MAX_POSTS_PER_KEYWORD = _int(s("NAUKRI_MAX_POSTS_PER_KEYWORD", "30"), 30)
        cls.MAX_APPLIES_PER_DAY = _int(s("NAUKRI_MAX_APPLIES_PER_DAY", "40"), 40)
        cls.APPLY_COOLDOWN_DAYS = _int(s("NAUKRI_APPLY_COOLDOWN_DAYS", "30"), 30)
        cls.EMAIL_COOLDOWN_DAYS = BaseConfig.EMAIL_COOLDOWN_DAYS
        cls.MAX_EMAILS_PER_DAY = BaseConfig.MAX_EMAILS_PER_DAY
        cls.DELAY_BETWEEN_ACTIONS = _int(s("NAUKRI_DELAY_BETWEEN_ACTIONS", "4"), 4)

        cls.YOUR_NAME = BaseConfig.YOUR_NAME
        cls.YOUR_ROLE = BaseConfig.YOUR_ROLE
        cls.YOUR_EXPERIENCE = BaseConfig.YOUR_EXPERIENCE
        cls.RESUME_PATH = BaseConfig.RESUME_PATH
        cls.SMTP_EMAIL = BaseConfig.SMTP_EMAIL
        cls.SMTP_PASSWORD = BaseConfig.SMTP_PASSWORD

        cls.MONGO_URI = BaseConfig.MONGO_URI
        cls.MONGO_DB = BaseConfig.MONGO_DB

    @classmethod
    def candidate(cls) -> dict:
        return BaseConfig.screening_profile()

    @classmethod
    def display(cls):
        c = cls.candidate()
        mode = (
            "🟢 FULL PIPELINE (Scrape + Apply + Email)" if cls.SCRAPE_MODE
            else "🟡 BACKLOG MODE (Skip Scrape ➜ Apply to DB Jobs + Email)"
        )
        loc_display = (
            "Global / Worldwide (All Locations)"
            if (not cls.LOCATIONS or "all" in [x.lower() for x in cls.LOCATIONS])
            else ", ".join(cls.LOCATIONS)
        )
        from engine.core.recency import latest_flag, latest_span
        fresh_display = (f"Last {latest_span(cls.LATEST_DAYS)} only ({latest_flag(cls.LATEST_DAYS)})"
                         if cls.LATEST_DAYS else f"Last {cls.FRESHNESS_DAYS} days" if cls.FRESHNESS_DAYS > 0
                         else "All Time")

        log.info("=" * 55)
        log.info("📋 NAUKRI CONFIGURATION")
        log.info("=" * 55)
        log.info(f"  Active Profile   : {cls.PROFILE_NAME}")
        log.info(f"  Pipeline Mode    : {mode}")
        if cls.KUBERNETES_MODE:
            log.info("  Role Focus       : ☸️  KUBERNETES ONLY (--kubernetes)")
        if cls.DRY_RUN:
            log.info("  Dry Run          : 🧪 YES (no applications, no emails)")
        log.info(f"  Keywords         : {', '.join(cls.KEYWORDS) or '⚠️ none: set YOUR_ROLE or NAUKRI_KEYWORDS'}")
        log.info(f"  Locations        : {loc_display}")
        log.info(f"  Freshness Filter : {fresh_display}")
        order = ("Newest first (search by date, newest jobs applied first)" if cls.SORT == "latest"
                 else "Naukri relevance (NAUKRI_SORT=relevance)")
        log.info(f"  Order            : {order}")
        log.info(f"  Target Max Exp   : <= {cls.MAX_TARGET_EXPERIENCE} years")
        log.info(f"  Browser Mode     : {'Headless' if cls.HEADLESS else 'Visible Chrome (safe from Akamai WAF)'}")
        log.info(f"  Auto Apply       : {'✅ Yes' if cls.AUTO_APPLY else '❌ No'}")
        log.info(f"  AI chain         : {BaseConfig.ai_chain_label()}")
        log.info(f"  Candidate        : {c['name']} ({c['role']})")
        log.info(f"  Total Exp        : {c['exp']} (Relevant: {c['relevant_exp']})")
        log.info(f"  Current CTC      : {c['current_ctc'] or '⚠️ not set'}")
        log.info(f"  Expected CTC     : {c['expected_ctc'] or '⚠️ not set'}")
        log.info(f"  Notice Period    : {c['notice_period'] or '⚠️ not set'}")
        log.info(f"  Location         : {c['current_location'] or '⚠️ not set'}")
        log.info(f"  Qualification    : {c['highest_qualification'] or '⚠️ not set'}")
        log.info(f"  Max Applies/Day  : {cls.MAX_APPLIES_PER_DAY}")
        log.info(f"  Apply Cooldown   : {cls.APPLY_COOLDOWN_DAYS} days")
        log.info(f"  MongoDB DB       : {cls.MONGO_DB}")
        log.info(f"  Resume           : {cls.RESUME_PATH}")
        log.info("=" * 55)


# The person the root Config loaded at import (never reloads it); run_pipeline loads --profile
NaukriConfig.refresh()


if __name__ == "__main__":
    NaukriConfig.display()
