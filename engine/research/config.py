"""
engine/research/config.py
Settings for Company Intel. Candidate/profile data, MongoDB and keywords come from the shared
root `config.Config` (root .env < profiles/<name>/profile.env < shell env); CI_* knobs live here.
"""

from __future__ import annotations

from typing import Any

from engine.core.config import Config as BaseConfig
from engine.core.log import get_logger
from engine.discovery.config import parse_board_categories

log = get_logger(__name__)


def _list(raw: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _int(raw: str, default: int) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def job_countries(values: list[str]) -> list[str]:
    """The country names among CI_REGIONS-style values ('Remote, India, South Asia' → ['India']); a two-letter code
    becomes its name, as job boards' location filters are named."""
    from engine.research.places import COUNTRIES, norm

    names = {code: name.title() for name, code in reversed(list(COUNTRIES.items()))}
    out = []
    for v in values:
        key = norm(v)
        if key in COUNTRIES:
            out.append(v.strip().title() if len(v.strip()) > 3 else names.get(COUNTRIES[key], v.strip()))
        elif len(v.strip()) == 2 and v.strip().upper() in names:
            out.append(names[v.strip().upper()])
    return list(dict.fromkeys(out))


def _bool(raw: str, default: bool) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes")


DEFAULT_BOARDS = "himalayas,weworkremotely,remotive,jobicy,remoteok,workingnomads,arbeitnow,hn_hiring"
# VC portfolio job boards run on Getro (robots.txt allows crawling at 1 request/second): each company page gives its
# website and office locations. Boards on Consider (Peak XV, Lightspeed…) can't be read without a browser session.
DEFAULT_VC_BOARDS = "jobs.accel.com,careers.antler.co,jobs.3one4capital.com"


class CompanyIntelConfig:
    PROFILE_NAME: str = "default"
    SOURCE: str = "yc"                      # yc | wellfound | boards | hn | remoteintech | oss | techstars | vc | wikidata | all
    STORAGE: str = "auto"                  # auto (MongoDB, else a local file) | mongo | local
    CITY: str = ""                          # --city: companies based or hiring in this city ("" = anywhere)
    CITY_MODE: str = "any"                  # any | hq (based there) | jobs (your roles open there)
    INCLUDE_REMOTE: bool = False            # count remote roles open to your country as "in the city"
    METROS_FILE: str = ""                   # your own copy of engine/research/data/metros.json ("" = built in)
    VC_BOARDS: list[str] = []               # VC portfolio job boards on Getro (--source vc)
    VC_PAGES_PER_RUN: int = 400             # new company pages read per run (pages read are cached for 30 days)
    COMPANY_KEYWORDS: list[str] = []
    REGIONS: list[str] = []                 # e.g. Remote, India (YC "regions")
    MAX_TEAM_SIZE: int = 0                  # 0 = any
    ONLY_HIRING: bool = True
    LIMIT: int = 25                         # companies per run
    JOB_KEYWORDS: list[str] = []
    MAX_JOB_EXPERIENCE: float = 3.0
    JOB_COUNTRIES: list[str] = []
    MNC_FILE: str = ""
    BOARDS: list[str] = []                  # remote job boards used by --source boards/all
    HN_MONTHS: int = 2                      # --source hn: monthly "Who is hiring?" threads read, newest first
    BOARD_SEARCH_KEYWORDS: list[str] = []   # search terms for boards that support search (Himalayas)
    BOARD_CATEGORIES: dict[str, list[str]] = {}  # categories of Remotive/Jobicy/RemoteOK/WWR (RR_BOARD_CATEGORIES)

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
    USE_DNS_PROFILE: bool = True            # mail provider, SPF services, DMARC, verification records
    USE_RDAP: bool = True                   # domain registration date (official registry lookup)
    USE_FUNDING_FEEDS: bool = True          # startup-funding RSS feeds + Inc42's weekly roundup, matched by name/domain
    USE_NEWS: bool = False                  # GDELT news (last 3 months; slow, so opt-in)
    USE_TRANCO: bool = False                # Tranco top-1M rank (downloads ~10 MB once a day; opt-in)
    TRACK_JOBS: bool = True                 # dated job snapshots → "open roles 12 → 18 since …"
    SEARCH_PROVIDER: str = "auto"           # web search with your own key: auto | exa | tavily | brave | serper | off
    SEARCH_KEYS: dict[str, str] = {}        # provider → key (never logged)
    SEARCH_MAX_PER_RUN: int = 50            # searches per run at most (protects your credits)
    SEARCH_MENTIONS: bool = True            # press/web mentions from the last 12 months (not with Brave)
    WEB_SEARCH: Any = None                  # the run's WebSearch (set by main), None = no search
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
        cls.STORAGE = s("CI_STORAGE", "auto").strip().lower()
        if cls.STORAGE not in ("auto", "mongo", "local"):
            cls.STORAGE = "auto"
        cls.CITY = ps("CI_CITY", "").strip()
        cls.CITY_MODE = s("CI_CITY_MODE", "any").strip().lower()
        if cls.CITY_MODE not in ("any", "hq", "jobs"):
            cls.CITY_MODE = "any"
        cls.INCLUDE_REMOTE = _bool(s("CI_INCLUDE_REMOTE"), False)
        cls.METROS_FILE = s("CI_METROS_FILE", "").strip()
        cls.VC_BOARDS = [b.lower().removeprefix("https://").strip("/") for b in _list(s("CI_VC_BOARDS", DEFAULT_VC_BOARDS))]
        cls.VC_PAGES_PER_RUN = max(0, _int(s("CI_VC_PAGES_PER_RUN", "400"), 400))
        # Nothing about any field is built in: CI_* settings > the active profile's own role terms.
        # No CI_COMPANY_KEYWORDS → no YC industry filter (every startup hires support / analysts / engineers).
        cls.COMPANY_KEYWORDS = [k.lower() for k in _list(ps("CI_COMPANY_KEYWORDS", ""))]
        cls.REGIONS = _list(s("CI_REGIONS", "Remote,Fully Remote,India,South Asia"))
        cls.MAX_TEAM_SIZE = _int(s("CI_MAX_TEAM_SIZE", "0"), 0)
        cls.ONLY_HIRING = _bool(s("CI_ONLY_HIRING"), True)
        cls.LIMIT = _int(s("CI_LIMIT", "25"), 25)
        cls.JOB_KEYWORDS = [k.lower() for k in _list(ps("CI_JOB_KEYWORDS", ",".join(BaseConfig.role_terms())))]
        cls.MAX_JOB_EXPERIENCE = float(s("CI_MAX_JOB_EXPERIENCE", str(BaseConfig.MAX_TARGET_EXPERIENCE)))
        # Big job boards (Workday, SmartRecruiters) are read for these countries only: the countries in CI_REGIONS
        cls.JOB_COUNTRIES = job_countries(_list(s("CI_JOB_COUNTRIES", "")) or cls.REGIONS)
        cls.MNC_FILE = s("CI_MNC_FILE", "").strip()
        cls.BOARDS = [b.lower() for b in _list(s("CI_BOARDS", s("RR_SOURCES", DEFAULT_BOARDS)))]
        cls.HN_MONTHS = min(6, max(1, _int(s("CI_HN_MONTHS", "2"), 2)))
        cls.BOARD_SEARCH_KEYWORDS = _list(ps("CI_BOARD_SEARCH_KEYWORDS", ps("RR_SEARCH_KEYWORDS",
                                                                     ",".join(BaseConfig.search_terms(8)))))
        cls.BOARD_CATEGORIES = parse_board_categories(ps("CI_BOARD_CATEGORIES", ps("RR_BOARD_CATEGORIES", "")))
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
        cls.USE_DNS_PROFILE = _bool(s("CI_USE_DNS"), True)
        cls.USE_RDAP = _bool(s("CI_USE_RDAP"), True)
        cls.USE_FUNDING_FEEDS = _bool(s("CI_USE_FUNDING_NEWS"), True)
        cls.USE_NEWS = _bool(s("CI_USE_NEWS"), False)
        cls.USE_TRANCO = _bool(s("CI_USE_TRANCO"), False)
        cls.TRACK_JOBS = _bool(s("CI_TRACK_JOBS"), True)
        cls.SEARCH_PROVIDER = s("CI_SEARCH_PROVIDER", "auto").lower()
        cls.SEARCH_KEYS = {"exa": s("EXA_API_KEY"), "tavily": s("TAVILY_API_KEY"), "brave": s("BRAVE_SEARCH_API_KEY"),
                           "serper": s("SERPER_API_KEY")}
        cls.SEARCH_MAX_PER_RUN = _int(s("CI_SEARCH_MAX_PER_RUN", "50"), 50)
        cls.SEARCH_MENTIONS = _bool(s("CI_SEARCH_MENTIONS"), True)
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
        if cls.CITY:
            log.info(f"  City             : {cls.CITY} (match: {cls.CITY_MODE}"
                     f"{', remote roles open to your country count' if cls.INCLUDE_REMOTE else ''})")
        if cls.SOURCE in ("vc", "all"):
            log.info(f"  VC boards        : {', '.join(cls.VC_BOARDS)} | new pages/run: {cls.VC_PAGES_PER_RUN}")
        if cls.SOURCE in ("boards", "all"):
            log.info(f"  Job boards       : {', '.join(cls.BOARDS)}")
        if cls.SOURCE in ("hn", "all"):
            log.info(f"  HN Who is hiring : last {cls.HN_MONTHS} monthly thread(s), open to "
                     f"{'the city (or remote)' if cls.CITY else ', '.join(cls.REGIONS) or 'anywhere'}")
        if cls.SOURCE in ("yc", "oss", "remoteintech", "all"):
            log.info(f"  Company keywords : {', '.join(cls.COMPANY_KEYWORDS[:8])}{'…' if len(cls.COMPANY_KEYWORDS) > 8 else ''}")
            log.info(f"  Regions          : {'(replaced by the city)' if cls.CITY else ', '.join(cls.REGIONS) or 'any'}")
            log.info(f"  Hiring only      : {cls.ONLY_HIRING} | Max team size: {cls.MAX_TEAM_SIZE or 'any'}")
        log.info(f"  Companies/run    : {cls.LIMIT} | Workers: {cls.WORKERS} | Pages/site: {cls.MAX_PAGES_PER_SITE}")
        log.info(f"  Job keywords     : {', '.join(cls.JOB_KEYWORDS[:8])}{'…' if len(cls.JOB_KEYWORDS) > 8 else ''}"
                 f"{'⚠️ none: set YOUR_ROLE or CI_JOB_KEYWORDS' if not cls.JOB_KEYWORDS else ''}")
        log.info(f"  Wikidata/GitHub  : {cls.USE_WIKIDATA}/{cls.USE_GITHUB} | MX check: {cls.VERIFY_EMAIL_MX} "
                 f"| AI summary: {cls.AI_SUMMARY}")
        from engine.research.search import choose_provider
        provider, _ = choose_provider(cls.SEARCH_PROVIDER, cls.SEARCH_KEYS)
        log.info(f"  Web search       : {provider or 'off (no search key set)'}"
                 + (f" | max {cls.SEARCH_MAX_PER_RUN} searches/run" if provider else ""))
        log.info(f"  Signals          : DNS {cls.USE_DNS_PROFILE} | domain age {cls.USE_RDAP} | funding news "
                 f"{cls.USE_FUNDING_FEEDS} | news {cls.USE_NEWS} | Tranco {cls.USE_TRANCO} | job trend {cls.TRACK_JOBS}")
        log.info(f"  MongoDB          : {cls.MONGO_DB}.{cls.COLLECTION}")
        log.info("=" * 55)


# The person the root Config loaded at import (never reloads it); run_pipeline loads --profile
CompanyIntelConfig.refresh()
