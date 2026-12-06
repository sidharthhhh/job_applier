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

# Remote Radar targets DevOps / Cloud / SRE / Platform roles (independent of the broad
# LinkedIn TARGET_ROLE_KEYWORDS, which may include AI/ML terms).
DEFAULT_RR_KEYWORDS = (
    "devops,dev ops,sre,site reliability,platform engineer,platform engineering,cloud engineer,"
    "cloud infrastructure,cloud operations,infrastructure engineer,kubernetes,k8s,docker,terraform,"
    "ansible,helm,aws,gcp,azure,ci/cd,cicd,jenkins,github actions,gitlab ci,linux,sysadmin,"
    "system administrator,devsecops,observability,prometheus,grafana,openshift,eks,aks,gke"
)
# A job TITLE must contain one of these (word match) to count as a DevOps/Cloud role
DEFAULT_RR_TITLE_KEYWORDS = (
    "devops,dev ops,devsecops,sre,site reliability,reliability,platform,cloud,infrastructure,infra,"
    "kubernetes,k8s,openshift,sysadmin,system administrator,systems administrator,systems engineer,"
    "build engineer,release engineer,deployment engineer,aws,azure,gcp,linux,observability,"
    "production engineer,operations engineer"
)
# AI/ML/data titles are rejected unless the title is also clearly an infra role (e.g. "ML Platform Engineer")
DEFAULT_RR_EXCLUDE_TITLE = (
    "machine learning,ml engineer,ai engineer,ai/ml,ml/ai,data scientist,data science,deep learning,"
    "llm,nlp,computer vision,genai,generative ai,ai researcher,research scientist,data analyst,"
    "data engineer,prompt engineer,ai trainer,ai tutor"
)

DEFAULT_SOURCES = "himalayas,remotive,jobicy,remoteok,hn_hiring,weworkremotely,workingnomads,arbeitnow"


def _list(raw: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _bool(raw: str, default: bool) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("true", "1", "yes")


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
        # RR_* settings > DevOps defaults (DevOps profiles) > the active profile's own role terms
        devops = kubernetes or BaseConfig.is_devops_track()
        own_terms = ",".join(BaseConfig.role_terms())
        if kubernetes:
            cls.TARGET_ROLE_KEYWORDS = list(BaseConfig.TARGET_ROLE_KEYWORDS)  # K8s keywords
        else:
            cls.TARGET_ROLE_KEYWORDS = [k.lower() for k in _list(ps("RR_TARGET_ROLE_KEYWORDS",
                                                                   DEFAULT_RR_KEYWORDS if devops else own_terms))]
        cls.TITLE_KEYWORDS = [k.lower() for k in _list(ps("RR_TITLE_KEYWORDS",
                                                         DEFAULT_RR_TITLE_KEYWORDS if devops else own_terms))]
        excludes = [k.lower() for k in _list(ps("RR_EXCLUDE_TITLE_KEYWORDS", DEFAULT_RR_EXCLUDE_TITLE))]
        if not devops and not ps("RR_EXCLUDE_TITLE_KEYWORDS"):
            # never exclude the profile's own field (e.g. "data analyst" for an analyst profile)
            import re

            def _overlaps(a: str, b: str) -> bool:   # whole words, so "ai" never matches inside "maintainer"
                return bool(re.search(rf"\b{re.escape(a)}\b", b) or re.search(rf"\b{re.escape(b)}\b", a))

            mine = BaseConfig.role_terms()
            excludes = [x for x in excludes if not any(_overlaps(x, t) for t in mine)]
        cls.EXCLUDE_TITLE_KEYWORDS = excludes

        default_search = (
            "kubernetes,k8s,openshift,platform engineer kubernetes,devops kubernetes" if kubernetes
            else "devops,kubernetes,site reliability,cloud engineer,platform engineer" if devops
            else ",".join(BaseConfig.search_terms(8))
        )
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
        log.info(f"  Search Keywords  : {', '.join(cls.SEARCH_KEYWORDS)}")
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
