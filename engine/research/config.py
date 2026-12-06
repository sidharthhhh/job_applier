"""
engine/research/config.py
Settings for Company Intel. Candidate/profile data, MongoDB and keywords come from the shared
root `config.Config` (root .env < profiles/<name>/profile.env < shell env); CI_* knobs live here.
"""

from __future__ import annotations

from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger

log = get_logger(__name__)


def _list(raw: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _int(raw: str, default: int) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _bool(raw: str, default: bool) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes")


# YC tags/industries/one-liner terms that mark an infra / DevOps / backend company
DEFAULT_COMPANY_KEYWORDS = (
    "devops,infrastructure,developer tools,kubernetes,observability,monitoring,ci/cd,sre,"
    "cloud computing,cloud infrastructure,platform engineering,devsecops,containers,serverless,"
    "databases,data engineering,open source,infrastructure as code,ai infrastructure"
)
DEFAULT_BOARDS = "himalayas,weworkremotely,remotive,jobicy,remoteok,workingnomads,arbeitnow,hn_hiring"
# Job titles worth showing from company job boards
DEFAULT_JOB_KEYWORDS = (
    "devops,sre,site reliability,platform engineer,infrastructure,cloud,kubernetes,backend,software engineer,"
    "full stack,node,python,golang,observability,security engineer,data engineer"
)


class CompanyIntelConfig:
    PROFILE_NAME: str = "default"
    SOURCE: str = "yc"                      # yc | domains
    COMPANY_KEYWORDS: list[str] = []
    REGIONS: list[str] = []                 # e.g. Remote, India (YC "regions")
    MAX_TEAM_SIZE: int = 0                  # 0 = any
    ONLY_HIRING: bool = True
    LIMIT: int = 25                         # companies per run
    JOB_KEYWORDS: list[str] = []
    MAX_JOB_EXPERIENCE: float = 3.0
    BOARDS: list[str] = []                  # remote job boards used by --source boards/all
    BOARD_SEARCH_KEYWORDS: list[str] = []   # search terms for boards that support search (Himalayas)

    MAX_PAGES_PER_SITE: int = 10
    REQUEST_TIMEOUT: int = 15
    DELAY_PER_REQUEST: float = 1.0          # politeness delay between requests to the same site
    WORKERS: int = 6                        # companies researched in parallel
    REFRESH_DAYS: int = 14                  # skip companies researched more recently (unless --refresh)
    VERIFY_EMAIL_MX: bool = True
    USE_WIKIDATA: bool = True
    USE_GITHUB: bool = True
    USE_FEEDS: bool = True                  # company blog / changelog RSS-Atom feed (recent updates)
    USE_HN: bool = True                     # Hacker News launches (founders in their own words)
    AI_SUMMARY: bool = True                 # AI company & product summary (shared AI chain)
    CANDIDATE_ROLE: str = ""
    CANDIDATE_SKILLS: str = ""

    # ── Outreach (AI emails to founders / companies) ──────────
    OUTREACH_MAX_PER_RUN: int = 20          # emails per run (the global MAX_EMAILS_PER_DAY also applies)
    OUTREACH_DELAY_MIN: float = 35.0        # random delay between sends, seconds (never below 30)
    OUTREACH_DELAY_MAX: float = 60.0
    OUTREACH_AI_CONCURRENCY: int = 2        # drafts written in parallel
    OUTREACH_RECONTACT_DAYS: int = 0        # 0 = never email the same company twice
    OUTREACH_REQUIRE_RELEVANT_JOB: bool = False   # only companies with an open role matching you
    OUTREACH_TARGET: str = "auto"           # auto | founder | company
    GITHUB_TOKEN: str = ""                  # optional: raises GitHub API limit from 60 to 5000/h
    USER_AGENT: str = "job-applier-company-intel/1.0 (+https://github.com/sidharthhhh/job_applier)"

    MONGO_URI: str = "mongodb://localhost:27017"
    MONGO_DB: str = "linkedin_scraper"
    COLLECTION: str = "company_profiles"

    @classmethod
    def load(cls, profile: str | None = None):
        """(Re)load for one person (the root Config too). Call once at pipeline start."""
        BaseConfig.load(profile)
        cls.refresh()

    @classmethod
    def refresh(cls):
        """Take the settings from the root Config as it is loaded right now (no file is read here)."""
        s = BaseConfig.setting
        ps = BaseConfig.profile_setting  # per-person keys: never from root .env
        cls.PROFILE_NAME = BaseConfig.PROFILE_NAME
        cls.SOURCE = s("CI_SOURCE", "yc").lower()
        # CI_* settings > DevOps defaults (DevOps profiles) > the active profile's own role terms.
        # Non-DevOps profiles get no YC industry filter: every startup hires support / analysts / backend.
        devops = BaseConfig.is_devops_track()
        cls.COMPANY_KEYWORDS = [k.lower() for k in _list(ps("CI_COMPANY_KEYWORDS", DEFAULT_COMPANY_KEYWORDS if devops else ""))]
        cls.REGIONS = _list(s("CI_REGIONS", "Remote,Fully Remote,India,South Asia"))
        cls.MAX_TEAM_SIZE = _int(s("CI_MAX_TEAM_SIZE", "0"), 0)
        cls.ONLY_HIRING = _bool(s("CI_ONLY_HIRING"), True)
        cls.LIMIT = _int(s("CI_LIMIT", "25"), 25)
        cls.JOB_KEYWORDS = [k.lower() for k in _list(ps("CI_JOB_KEYWORDS",
                                                       DEFAULT_JOB_KEYWORDS if devops else ",".join(BaseConfig.role_terms())))]
        cls.MAX_JOB_EXPERIENCE = float(s("CI_MAX_JOB_EXPERIENCE", str(BaseConfig.MAX_TARGET_EXPERIENCE)))
        cls.BOARDS = [b.lower() for b in _list(s("CI_BOARDS", s("RR_SOURCES", DEFAULT_BOARDS)))]
        cls.BOARD_SEARCH_KEYWORDS = _list(ps("CI_BOARD_SEARCH_KEYWORDS", ps("RR_SEARCH_KEYWORDS",
            "devops,kubernetes,site reliability,cloud engineer,platform engineer" if devops
            else ",".join(BaseConfig.search_terms(8)))))
        cls.MAX_PAGES_PER_SITE = _int(s("CI_MAX_PAGES_PER_SITE", "10"), 10)
        cls.AI_SUMMARY = _bool(s("CI_AI_SUMMARY"), True)
        cls.CANDIDATE_ROLE = BaseConfig.YOUR_ROLE
        cls.CANDIDATE_SKILLS = BaseConfig.YOUR_SKILLS
        cls.OUTREACH_MAX_PER_RUN = _int(s("CI_OUTREACH_MAX_PER_RUN", "20"), 20)
        cls.OUTREACH_DELAY_MIN = max(30.0, float(s("CI_OUTREACH_DELAY_MIN", "35")))
        cls.OUTREACH_DELAY_MAX = max(cls.OUTREACH_DELAY_MIN + 1, float(s("CI_OUTREACH_DELAY_MAX", "60")))
        cls.OUTREACH_AI_CONCURRENCY = max(1, _int(s("CI_OUTREACH_AI_CONCURRENCY", "2"), 2))
        cls.OUTREACH_RECONTACT_DAYS = _int(s("CI_OUTREACH_RECONTACT_DAYS", "0"), 0)
        cls.OUTREACH_REQUIRE_RELEVANT_JOB = _bool(s("CI_OUTREACH_REQUIRE_RELEVANT_JOB"), False)
        cls.OUTREACH_TARGET = s("CI_OUTREACH_TARGET", "auto").lower()
        cls.REQUEST_TIMEOUT = _int(s("CI_REQUEST_TIMEOUT", "15"), 15)
        cls.DELAY_PER_REQUEST = float(s("CI_DELAY_PER_REQUEST", "1.0"))
        cls.WORKERS = max(1, _int(s("CI_WORKERS", "6"), 6))
        cls.REFRESH_DAYS = _int(s("CI_REFRESH_DAYS", "14"), 14)
        cls.VERIFY_EMAIL_MX = _bool(s("CI_VERIFY_EMAIL_MX"), True)
        cls.USE_WIKIDATA = _bool(s("CI_USE_WIKIDATA"), True)
        cls.USE_GITHUB = _bool(s("CI_USE_GITHUB"), True)
        cls.USE_FEEDS = _bool(s("CI_USE_FEEDS"), True)
        cls.USE_HN = _bool(s("CI_USE_HN"), True)
        cls.GITHUB_TOKEN = s("GITHUB_TOKEN", "")
        cls.MONGO_URI = BaseConfig.MONGO_URI
        cls.MONGO_DB = BaseConfig.MONGO_DB

    @classmethod
    def display(cls):
        log.info("=" * 55)
        log.info("🏢 COMPANY INTEL CONFIGURATION")
        log.info("=" * 55)
        log.info(f"  Active Profile   : {cls.PROFILE_NAME}")
        log.info(f"  Source           : {cls.SOURCE}")
        if cls.SOURCE in ("boards", "all"):
            log.info(f"  Job boards       : {', '.join(cls.BOARDS)}")
        if cls.SOURCE in ("yc", "all"):
            log.info(f"  Company keywords : {', '.join(cls.COMPANY_KEYWORDS[:8])}{'…' if len(cls.COMPANY_KEYWORDS) > 8 else ''}")
            log.info(f"  Regions          : {', '.join(cls.REGIONS) or 'any'}")
            log.info(f"  Hiring only      : {cls.ONLY_HIRING} | Max team size: {cls.MAX_TEAM_SIZE or 'any'}")
        log.info(f"  Companies/run    : {cls.LIMIT} | Workers: {cls.WORKERS} | Pages/site: {cls.MAX_PAGES_PER_SITE}")
        log.info(f"  Job keywords     : {', '.join(cls.JOB_KEYWORDS[:8])}{'…' if len(cls.JOB_KEYWORDS) > 8 else ''}")
        log.info(f"  Wikidata/GitHub  : {cls.USE_WIKIDATA}/{cls.USE_GITHUB} | MX check: {cls.VERIFY_EMAIL_MX} "
                 f"| AI summary: {cls.AI_SUMMARY}")
        log.info(f"  MongoDB          : {cls.MONGO_DB}.{cls.COLLECTION}")
        log.info("=" * 55)


# The person the root Config loaded at import (never reloads it); run_pipeline loads --profile
CompanyIntelConfig.refresh()
