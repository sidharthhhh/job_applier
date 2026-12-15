"""
engine/core/config.py - Central & multi-profile configuration loader.
Loads shared infrastructure keys from root .env and optional per-user overrides
from profiles/<name>/profile.env (via --profile <name> or PROFILE env var).

Config is the one class every module reads (Config.YOUR_NAME, Config.ai_provider_chain()...). It is assembled
from the setting groups in engine/core/settings/ (candidate, job targeting, AI providers); this file keeps
profile loading, mail / MongoDB / safety settings, validation and the startup summary. Where the data folder
is (BASE_DIR, data_path) lives in engine/core/paths.py.
"""

import os

from dotenv import dotenv_values

from engine.core.log import get_logger
from engine.core.paths import BASE_DIR
from engine.core.settings.ai import AISettings
from engine.core.settings.candidate import CandidateProfile
from engine.core.settings.profile_env import ProfileEnv
from engine.core.settings.targeting import JobTargeting

log = get_logger(__name__)

ROOT_ENV_PATH = os.path.join(BASE_DIR, ".env")
PROFILES_DIR = os.path.join(BASE_DIR, "profiles")

# Snapshot shell-exported env vars before reading .env files so shell overrides still win.
# A value identical to the root .env is NOT a shell override: it was copied into os.environ by some
# load_dotenv() call, and treating it as one would push the root (default person's) data over a
# named profile — e.g. sending as the wrong person.
_ROOT_FILE_VALS = dotenv_values(ROOT_ENV_PATH) if os.path.isfile(ROOT_ENV_PATH) else {}
_INITIAL_SHELL_ENV = {k: v for k, v in os.environ.items()
                      if not (k in _ROOT_FILE_VALS and (_ROOT_FILE_VALS[k] or "") == v)}


def _stdin_is_tty() -> bool:
    """
    True only when a person can type into this process. Separate function so tests can simulate one.
    On Windows, isatty() is also True for the NUL device (Task Scheduler, redirected/automated runs),
    so ask the OS whether stdin is a real console instead.
    """
    import sys
    try:
        if not (sys.stdin and sys.stdin.isatty()):
            return False
    except (AttributeError, ValueError):
        return False
    if sys.platform.startswith("win"):
        try:
            import ctypes
            import msvcrt
            handle = msvcrt.get_osfhandle(sys.stdin.fileno())
            mode = ctypes.c_uint32()
            return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
        except (OSError, ValueError, AttributeError):
            return False
    return True


def list_available_profiles() -> list[str]:
    """Return profile names found under profiles/ (excluding _template)."""
    if not os.path.isdir(PROFILES_DIR):
        return []
    profiles = []
    for entry in sorted(os.listdir(PROFILES_DIR)):
        if entry.startswith("_"):
            continue
        env_file = os.path.join(PROFILES_DIR, entry, "profile.env")
        if os.path.isfile(env_file):
            profiles.append(entry)
    return profiles


class Config(CandidateProfile, JobTargeting, AISettings):
    PROFILE_NAME: str = "default"
    _ENV: dict = {}
    _PROFILE_VALS: dict[str, str] = {}

    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_EMAIL: str = ""
    SMTP_PASSWORD: str = ""
    EMAIL_SUBJECT_PREFIX: str = "Application for"

    MONGO_URI: str = "mongodb://localhost:27017"
    MONGO_DB: str = "linkedin_scraper"
    MONGO_POSTS_COLLECTION: str = "scraped_posts"
    MONGO_EMAILS_COLLECTION: str = "extracted_emails"
    MONGO_SENT_COLLECTION: str = "sent_emails"
    MONGO_RESPONSES_COLLECTION: str = "email_responses"

    EMAIL_COOLDOWN_DAYS: int = 15
    MAX_EMAILS_PER_DAY: int = 30
    DELAY_BETWEEN_EMAILS: int = 60
    SKIP_PERSONAL_EMAILS: bool = False
    SCRAPE_MODE: bool = True
    DRY_RUN: bool = False

    @classmethod
    def load(cls, profile: str | None = None):
        """Load configuration from root .env and optional profiles/<profile>/profile.env."""
        requested = (profile or _INITIAL_SHELL_ENV.get("PROFILE") or "default").strip().lower()
        root_vals = {k: (v or "") for k, v in dotenv_values(ROOT_ENV_PATH).items()} if os.path.isfile(ROOT_ENV_PATH) else {}

        profile_vals: dict[str, str] = {}
        if requested and requested != "default":
            profile_env_path = os.path.join(PROFILES_DIR, requested, "profile.env")
            if not os.path.isfile(profile_env_path):
                avail = ", ".join(list_available_profiles()) or "(none)"
                raise ValueError(
                    f"[CONFIG ERROR] Profile '{requested}' not found at: {profile_env_path}\n"
                    f"Available profiles: {avail}"
                )
            profile_vals = {k: (v or "") for k, v in dotenv_values(profile_env_path).items()}

        env = {**root_vals, **profile_vals, **_INITIAL_SHELL_ENV}
        cls._ENV = env
        cls._PROFILE_VALS = profile_vals
        s = ProfileEnv(requested, profile_vals, env, shell=_INITIAL_SHELL_ENV)

        cls.PROFILE_NAME = requested or "default"
        cls._load_candidate(s)
        cls._load_targeting(s)          # after the candidate: role keywords default to YOUR_ROLE
        cls._load_ai(s)

        # ─── SMTP ───────────────────────────────────────────
        cls.SMTP_HOST = s.personal("SMTP_HOST", "smtp.gmail.com").strip()
        cls.SMTP_PORT = int(s.personal("SMTP_PORT", "587") or "587")
        cls.SMTP_EMAIL = s.personal("SMTP_EMAIL", "").strip()
        raw_smtp_pw = s.personal("SMTP_PASSWORD", "").strip()
        cls.SMTP_PASSWORD = raw_smtp_pw.replace(" ", "") if "gmail" in cls.SMTP_HOST.lower() else raw_smtp_pw
        cls.EMAIL_SUBJECT_PREFIX = s.personal("EMAIL_SUBJECT_PREFIX", "Application for").strip()

        # ─── MONGODB (Isolated per profile by default) ─────
        cls.MONGO_URI = s.get("MONGO_URI", "mongodb://localhost:27017").strip()
        default_db = "linkedin_scraper" if cls.PROFILE_NAME == "default" else f"job_applier_{cls.PROFILE_NAME}"
        if "MONGO_DB" in s.profile_vals and s.profile_vals["MONGO_DB"].strip():
            cls.MONGO_DB = s.profile_vals["MONGO_DB"].strip()
        elif cls.PROFILE_NAME == "default":
            cls.MONGO_DB = s.get("MONGO_DB", default_db).strip()
        else:
            cls.MONGO_DB = default_db

        cls.MONGO_POSTS_COLLECTION = s.get("MONGO_POSTS_COLLECTION", "scraped_posts").strip()
        cls.MONGO_EMAILS_COLLECTION = s.get("MONGO_EMAILS_COLLECTION", "extracted_emails").strip()
        cls.MONGO_SENT_COLLECTION = s.get("MONGO_SENT_COLLECTION", "sent_emails").strip()
        cls.MONGO_RESPONSES_COLLECTION = s.get("MONGO_RESPONSES_COLLECTION", "email_responses").strip()

        # ─── FILTERS & SAFETY ───────────────────────────────
        cls.EMAIL_COOLDOWN_DAYS = int(s.get("EMAIL_COOLDOWN_DAYS", "15") or "15")
        cls.MAX_EMAILS_PER_DAY = int(s.get("MAX_EMAILS_PER_DAY", "30") or "30")
        cls.DELAY_BETWEEN_EMAILS = int(s.get("DELAY_BETWEEN_EMAILS", "60") or "60")
        cls.SKIP_PERSONAL_EMAILS = s.get("SKIP_PERSONAL_EMAILS", "false").lower() == "true"

        # ─── PIPELINE MODE ──────────────────────────────────
        cls.SCRAPE_MODE = s.get("SCRAPE_MODE", "true").lower() == "true"
        cls.DRY_RUN = s.get("DRY_RUN", "false").lower() == "true"

    @classmethod
    def setting(cls, key: str, default: str = "") -> str:
        """Read any raw setting (root .env < profile.env < shell env) for the active profile."""
        val = cls._ENV.get(key)
        return default if val is None or str(val).strip() == "" else str(val).strip()

    @classmethod
    def raw_setting(cls, key: str) -> str | None:
        """A setting exactly as written (None = not set anywhere; "" = set but blank), for the active profile."""
        val = cls._ENV.get(key)
        return None if val is None else str(val)

    @classmethod
    def profile_setting(cls, key: str, default: str = "") -> str:
        """
        A PER-PERSON setting (logins, search keywords, locations…): for a named profile it comes only from
        that profile.env or the shell — never from the root .env, which belongs to the default person.
        """
        if cls.PROFILE_NAME == "default":
            return cls.setting(key, default)
        val = _INITIAL_SHELL_ENV.get(key, getattr(cls, "_PROFILE_VALS", {}).get(key))
        return default if val is None or str(val).strip() == "" else str(val).strip()

    @classmethod
    def assisted_available(cls) -> bool:
        """Assisted mode needs a person at the keyboard: never in Docker/cron/CI or without a terminal."""
        if cls.is_non_interactive():
            return False
        return _stdin_is_tty()

    @classmethod
    def is_non_interactive(cls) -> bool:
        """True in Docker/CI/cron: never wait for a manual browser login or keyboard input."""
        raw = os.environ.get("NON_INTERACTIVE") or (getattr(cls, "_ENV", None) or {}).get("NON_INTERACTIVE") or ""
        return raw.strip().lower() in ("1", "true", "yes")

    @classmethod
    def get_session_dir(cls) -> str:
        """Return isolated session directory for the active profile."""
        base_session = os.path.join(BASE_DIR, "session")
        if cls.PROFILE_NAME and cls.PROFILE_NAME != "default":
            return os.path.join(base_session, cls.PROFILE_NAME)
        return base_session

    @classmethod
    def get_cookie_file(cls) -> str:
        return os.path.join(cls.get_session_dir(), "cookies.json")

    @classmethod
    def get_chrome_profile_dir(cls) -> str:
        """
        Persistent browser profile for LinkedIn. LINKEDIN_CHROME_PROFILE_DIR overrides the base
        (used in Docker so Linux Chromium never writes into the host's Windows Chrome profile).
        """
        override = cls.setting("LINKEDIN_CHROME_PROFILE_DIR", os.environ.get("LINKEDIN_CHROME_PROFILE_DIR", "")).strip()
        if override:
            return os.path.join(override, cls.PROFILE_NAME or "default")
        return os.path.join(cls.get_session_dir(), "chrome_profile")

    @classmethod
    def get_x_chrome_profile_dir(cls) -> str:
        """
        Persistent browser profile for the X bot (logged in to its own, separate X account):
        session/<profile>/x_chrome_profile. X_CHROME_PROFILE_DIR overrides the base, like LinkedIn's.
        """
        override = cls.setting("X_CHROME_PROFILE_DIR", os.environ.get("X_CHROME_PROFILE_DIR", "")).strip()
        if override:
            return os.path.join(override, cls.PROFILE_NAME or "default")
        return os.path.join(cls.get_session_dir(), "x_chrome_profile")

    @classmethod
    def get_x_cookie_file(cls) -> str:
        """Backup copy of the X login cookies (the browser profile above is the real session)."""
        return os.path.join(cls.get_session_dir(), "x_cookies.json")

    @classmethod
    def validate(cls, check_smtp: bool = True, check_resume: bool = True):
        """Validate required configs are set."""
        errors = cls._ai_setting_errors()
        if check_smtp:
            if not cls.SMTP_EMAIL:
                errors.append("SMTP_EMAIL is required in profile/env config")
            if not cls.SMTP_PASSWORD:
                errors.append("SMTP_PASSWORD is required in profile/env config (Gmail App Password)")
        if check_resume:
            if not cls.YOUR_MOBILE:
                errors.append("YOUR_MOBILE is required in profile/env config (shown in every email signature)")
            if not os.path.exists(cls.RESUME_PATH):
                errors.append(f"Resume not found at: {cls.RESUME_PATH}")
            elif os.path.getsize(cls.RESUME_PATH) == 0:
                errors.append(f"Resume file is empty (0 bytes) at: {cls.RESUME_PATH} — replace with a valid PDF")
        if errors:
            raise ValueError("\n".join(["[CONFIG ERROR]", *errors]))
        return True

    @classmethod
    def display(cls, scrape_only: bool = False):
        """Print current config (masks passwords/keys)."""
        log.info("=" * 50)
        log.info("📋 CURRENT CONFIGURATION")
        log.info("=" * 50)
        if scrape_only:
            mode_label = "🔍 SCRAPE-ONLY (LinkedIn ➜ Extract ➜ MongoDB)"
        elif cls.SCRAPE_MODE:
            mode_label = "🟢 FULL PIPELINE (Scrape + Email)"
        else:
            mode_label = "🟡 EMAIL-ONLY MODE (MongoDB Backlog)"
        log.info(f"  Active Profile   : {cls.PROFILE_NAME}")
        log.info(f"  Pipeline Mode    : {mode_label}")
        if cls.KUBERNETES_MODE:
            log.info("  Role Focus       : ☸️  KUBERNETES ONLY (--kubernetes)")
        log.info(f"  Scrape Days      : {cls.LINKEDIN_SCRAPE_DAYS}")
        log.info(f"  Search Queries   : {len(cls.LINKEDIN_HASHTAGS)} configured")
        cls.display_ai_providers()
        log.info(f"  SMTP Email       : {cls.SMTP_EMAIL}")
        log.info(f"  MongoDB DB       : {cls.MONGO_DB}")
        log.info(f"  Session Dir      : {cls.get_session_dir()}")
        log.info(f"  Candidate        : {cls.YOUR_NAME} ({cls.YOUR_ROLE})")
        log.info(f"  Target Max Exp   : <= {cls.MAX_TARGET_EXPERIENCE} years")
        log.info(f"  Role Keywords    : {', '.join(cls.TARGET_ROLE_KEYWORDS[:5])}...")
        log.info(f"  Your Mobile      : {cls.YOUR_MOBILE}")
        if cls.YOUR_LOCATION:
            log.info(f"  Location         : {cls.YOUR_LOCATION}")
        if cls.YOUR_LINKEDIN:
            log.info(f"  Your LinkedIn    : {cls.YOUR_LINKEDIN}")
        if cls.YOUR_GITHUB:
            log.info(f"  Your GitHub      : {cls.YOUR_GITHUB}")
        if cls.YOUR_PORTFOLIO:
            log.info(f"  Your Portfolio   : {cls.YOUR_PORTFOLIO}")
        log.info(f"  Cooldown Days    : {cls.EMAIL_COOLDOWN_DAYS}")
        log.info(f"  Max Emails/Day   : {cls.MAX_EMAILS_PER_DAY}")
        log.info(f"  Skip Personal    : {cls.SKIP_PERSONAL_EMAILS}")
        log.info(f"  Dry Run          : {cls.DRY_RUN}")
        log.info(f"  Resume           : {cls.RESUME_PATH}")
        log.info("=" * 50)


# Load default configuration on import so module-level access remains seamless
Config.load()
