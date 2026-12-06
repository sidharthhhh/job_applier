"""
engine/discovery/config.py
Configuration for the Global Remote, Contract & Freelance Radar pipeline.

Candidate identity, skills, SMTP, AI providers and MongoDB come from the shared
root `config.Config` (root .env < profiles/<name>/profile.env < shell env).
Only RR_* knobs live here. No personal data is hardcoded in this module.
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger

log = get_logger(__name__)

DEFAULT_SOURCES = "himalayas,remotive,jobicy,remoteok,hn_hiring,weworkremotely,workingnomads,arbeitnow"


def _list(raw: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _bool(raw: str, default: bool) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("true", "1", "yes")


# The boards whose API has categories, and the prefix a profile uses for each in RR_BOARD_CATEGORIES
BOARD_CATEGORY_PREFIXES = {
    "remotive": "Remotive category (remotive.com/api/remote-jobs/categories), e.g. remotive:customer-service",
    "jobicy-industry": "Jobicy industry, e.g. jobicy-industry:supporting",
    "jobicy": "Jobicy tag, e.g. jobicy:python",
    "remoteok": "RemoteOK tag, e.g. remoteok:support",
    "wwr": "We Work Remotely category feed, e.g. wwr:remote-customer-support-jobs",
}


def parse_board_categories(raw: str) -> dict[str, list[str]]:
    """
    "remotive:customer-service,remoteok:support" → {"remotive": ["customer-service"], "remoteok": ["support"]}.
    A board left out gets one general request (latest listings in every field). Unknown prefixes are skipped.
    """
    out: dict[str, list[str]] = {}
    for entry in _list(raw):
        board, _, value = (x.strip() for x in entry.partition(":"))
        if board.lower() not in BOARD_CATEGORY_PREFIXES or not value:
            log.warning(f"[Config] RR_BOARD_CATEGORIES: '{entry}' ignored (use one of "
                        f"{', '.join(p + ':<name>' for p in BOARD_CATEGORY_PREFIXES)})")
            continue
        out.setdefault(board.lower(), []).append(value)
    return out


class RemoteRadarConfig:
    PROFILE_NAME: str = "default"
    SOURCES: list[str] = []
    SCRAPE_MODE: bool = True
    CONTRACT_FIRST: bool = True
    KUBERNETES_MODE: bool = False
    SEND_EMAILS: bool = True

    MAX_TARGET_EXPERIENCE: float = 3.0
    TARGET_ROLE_KEYWORDS: list[str] = []
    SEARCH_KEYWORDS: list[str] = []
    TITLE_KEYWORDS: list[str] = []
    EXCLUDE_TITLE_KEYWORDS: list[str] = []
    EXCLUDE_UNLESS: list[str] = []
    BOARD_CATEGORIES: dict[str, list[str]] = {}

    YOUR_NAME: str = ""
    YOUR_ROLE: str = ""
    RESUME_PATH: str = ""
    SMTP_EMAIL: str = ""
    SMTP_PASSWORD: str = ""
    EMAIL_COOLDOWN_DAYS: int = 15
    MAX_EMAILS_PER_DAY: int = 30

    MONGO_URI: str = "mongodb://localhost:27017"
    MONGO_DB: str = "linkedin_scraper"
    RR_JOBS_COLLECTION = "rr_scraped_jobs"
    RR_EMAILS_COLLECTION = "rr_extracted_emails"
    RR_SENT_COLLECTION = "rr_sent_emails"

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
        cls.SOURCES = _list(s("RR_SOURCES", DEFAULT_SOURCES))
        cls.SCRAPE_MODE = _bool(s("RR_SCRAPE_MODE"), True)
        cls.CONTRACT_FIRST = _bool(s("RR_CONTRACT_FIRST"), True)
        cls.KUBERNETES_MODE = kubernetes
        cls.SEND_EMAILS = True
        cls.MAX_TARGET_EXPERIENCE = float(s("RR_MAX_TARGET_EXPERIENCE", str(BaseConfig.MAX_TARGET_EXPERIENCE)))
        # Nothing about any field is built in: RR_* settings > the active profile's own role terms (YOUR_ROLE,
        # TARGET_ROLE_KEYWORDS). Only the explicit --kubernetes mode has its own lists.
        own_terms = ",".join(BaseConfig.role_terms())
        if kubernetes:
            cls.TARGET_ROLE_KEYWORDS = list(BaseConfig.TARGET_ROLE_KEYWORDS)  # K8s keywords
        else:
            cls.TARGET_ROLE_KEYWORDS = [k.lower() for k in _list(ps("RR_TARGET_ROLE_KEYWORDS", own_terms))]
        # A job TITLE must contain one of these (word match)
        cls.TITLE_KEYWORDS = [k.lower() for k in _list(ps("RR_TITLE_KEYWORDS", own_terms))]
        # Titles with one of these words are rejected, unless they also have one of RR_EXCLUDE_UNLESS
        # (e.g. exclude "machine learning" unless "platform": "ML Platform Engineer" stays)
        cls.EXCLUDE_TITLE_KEYWORDS = [k.lower() for k in _list(ps("RR_EXCLUDE_TITLE_KEYWORDS", ""))]
        cls.EXCLUDE_UNLESS = [k.lower() for k in _list(ps("RR_EXCLUDE_UNLESS", ""))]
        cls.BOARD_CATEGORIES = parse_board_categories(ps("RR_BOARD_CATEGORIES", ""))

        default_search = ("kubernetes,k8s,openshift,platform engineer kubernetes,devops kubernetes" if kubernetes
                          else ",".join(BaseConfig.search_terms(8)))
        key = "RR_KUBERNETES_SEARCH_KEYWORDS" if kubernetes else "RR_SEARCH_KEYWORDS"
        cls.SEARCH_KEYWORDS = _list(ps(key, default_search))

        cls.YOUR_NAME = BaseConfig.YOUR_NAME
        cls.YOUR_ROLE = BaseConfig.YOUR_ROLE
        cls.RESUME_PATH = BaseConfig.RESUME_PATH
        cls.SMTP_EMAIL = BaseConfig.SMTP_EMAIL
        cls.SMTP_PASSWORD = BaseConfig.SMTP_PASSWORD
        cls.EMAIL_COOLDOWN_DAYS = BaseConfig.EMAIL_COOLDOWN_DAYS
        cls.MAX_EMAILS_PER_DAY = BaseConfig.MAX_EMAILS_PER_DAY
        cls.MONGO_URI = BaseConfig.MONGO_URI
        cls.MONGO_DB = BaseConfig.MONGO_DB

    @classmethod
    def display(cls):
        log.info("=" * 55)
        log.info("🌍 REMOTE RADAR CONFIGURATION (Global Remote/Contract)")
        log.info("=" * 55)
        log.info(f"  Active Profile   : {cls.PROFILE_NAME}")
        log.info(f"  Sources          : {', '.join(cls.SOURCES)}")
        log.info(f"  Search Keywords  : {', '.join(cls.SEARCH_KEYWORDS) or '⚠️ none: set YOUR_ROLE or RR_SEARCH_KEYWORDS'}")
        if not cls.TITLE_KEYWORDS:
            log.warning("  Title Keywords   : ⚠️ none: set YOUR_ROLE or RR_TITLE_KEYWORDS (no title can match)")
        cats = "; ".join(f"{b}: {', '.join(v)}" for b, v in cls.BOARD_CATEGORIES.items())
        log.info(f"  Board categories : {cats or 'none (latest listings of every field)'}")
        log.info(f"  Mode             : {'🟢 Live API Fetch' if cls.SCRAPE_MODE else '🟡 MongoDB Backlog'}")
        if cls.KUBERNETES_MODE:
            log.info("  Role Focus       : ☸️  KUBERNETES ONLY (--kubernetes)")
        log.info(f"  Max Target Exp   : <= {cls.MAX_TARGET_EXPERIENCE:.1f} years")
        log.info(f"  Contract Priority: {'✅ Yes' if cls.CONTRACT_FIRST else 'No'}")
        log.info(f"  AI chain         : {BaseConfig.ai_chain_label()}")
        log.info(f"  Candidate        : {cls.YOUR_NAME} ({cls.YOUR_ROLE})")
        log.info(f"  SMTP Email       : {cls.SMTP_EMAIL}")
        log.info(f"  MongoDB DB       : {cls.MONGO_DB}")
        log.info(f"  Resume           : {cls.RESUME_PATH}")
        log.info("=" * 55)


# The person the root Config loaded at import (never reloads it); run_pipeline loads --profile
RemoteRadarConfig.refresh()
