"""
engine/core/config.py - Central & multi-profile configuration loader.
Loads shared infrastructure keys from root .env and optional per-user overrides
from profiles/<name>/profile.env (via --profile <name> or PROFILE env var).
"""

import os
from dotenv import dotenv_values

from engine.core.log import get_logger

log = get_logger(__name__)

CODE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # project root
# Your data folder (BASE_DIR) holds .env, profiles/, session/, exports/ and assets/: this project folder, or the
# folder named by JOB_APPLIER_HOME. Set that in the shell (it says where .env is), e.g. to keep your data outside
# the code or after a non-editable `pip install .`.
BASE_DIR = os.path.abspath(os.path.expanduser(os.environ.get("JOB_APPLIER_HOME", "").strip() or CODE_DIR))
ROOT_ENV_PATH = os.path.join(BASE_DIR, ".env")
PROFILES_DIR = os.path.join(BASE_DIR, "profiles")


def data_path(*parts: str) -> str:
    """A path inside your data folder (BASE_DIR), e.g. data_path("exports", "jobs.csv")."""
    return os.path.join(BASE_DIR, *parts)


def resolve_data_path(path: str) -> str:
    """A relative path from your settings (RESUME_PATH=assets/resume.pdf) means inside the data folder, from any cwd."""
    path = os.path.expanduser((path or "").strip())
    return os.path.normpath(path if os.path.isabs(path) else data_path(path)) if path else ""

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


class Config:
    # Date filter map for LinkedIn URL param
    SCRAPE_DAYS_TO_LINKEDIN_FILTER: dict = {
        7: "past-week",
        14: "past-2-weeks",
        30: "past-month",
    }

    PROFILE_NAME: str = "default"
    LINKEDIN_SEARCH_QUERIES: list[str] = []
    LINKEDIN_HASHTAGS: list[str] = []
    LINKEDIN_SCRAPE_DAYS: int = 7
    LINKEDIN_BLOCK_MEDIA: bool = True
    LINKEDIN_QUERY_COOLDOWN_HOURS: float = 12.0
    MAX_POSTS_PER_SEARCH: int = 50
    SCROLL_PAUSE_TIME: float = 3.0
    HEADLESS: bool = False

    YOUR_NAME: str = "Candidate"
    YOUR_ROLE: str = "Software / Tech Professional"
    YOUR_SKILLS: str = ""
    YOUR_EXPERIENCE: str = "2 years"
    YOUR_EDUCATION: str = ""
    YOUR_LOCATION: str = ""
    YOUR_VALUE_PROPOSITION: str = ""
    YOUR_PROJECTS: str = ""            # "Name: what you built & impact; Name2: ..." (used in AI outreach)
    YOUR_AI_WORKFLOW: str = ""         # how you use AI tools at work (outreach emails); "none" to leave it out
    YOUR_NOTICE_PERIOD: str = ""

    # ─── SCREENING / JOB-FORM ANSWERS (Naukri & other apply forms) ───
    YOUR_ALTERNATE_MOBILE: str = ""
    YOUR_ALTERNATE_EMAIL: str = ""
    CURRENT_CTC: str = ""
    EXPECTED_CTC: str = ""
    NOTICE_PERIOD: str = ""
    HIGHEST_QUALIFICATION: str = ""
    CURRENT_COMPANY: str = ""
    GRADUATION_YEAR: str = ""
    CURRENT_LOCATION: str = ""
    OFFERS_IN_HAND: str = "0"
    RELEVANT_EXPERIENCE: str = ""
    HAS_PF: bool = True
    WILLING_TO_RELOCATE: bool = True
    OTHER_SKILL_YEARS: str = "1"

    _ENV: dict = {}
    MAX_TARGET_EXPERIENCE: float = 3.0
    TARGET_ROLE_KEYWORDS: list[str] = []
    EXCLUDE_TITLE_KEYWORDS: list[str] = []
    PROFILE_ACRONYMS: list[str] = []
    YOUR_MOBILE: str = ""
    YOUR_LINKEDIN: str = ""
    YOUR_GITHUB: str = ""
    YOUR_PORTFOLIO: str = ""
    RESUME_PATH: str = "assets/resume.pdf"

    AI_PROVIDER: str = "bedrock"
    AI_FALLBACK_PROVIDER: str = "gemini"
    AWS_BEDROCK_REGION: str = "us-east-1"
    AWS_BEARER_TOKEN_BEDROCK: str = ""
    BEDROCK_MODEL_ID: str = "us.amazon.nova-lite-v1:0"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GROK_API_KEY: str = ""
    GROK_MODEL: str = "grok-2-latest"
    GROK_BASE_URL: str = "https://api.x.ai/v1"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "gemma3:12b"            # the model the README and .env.example tell you to pull
    # Claude (Anthropic) & ChatGPT (OpenAI) — off unless ENABLE_CLAUDE / ENABLE_OPENAI=true
    ANTHROPIC_API_KEY: str = ""
    CLAUDE_MODEL: str = "claude-opus-5-5"
    CLAUDE_EFFORT: str = "low"
    CLAUDE_MAX_TOKENS: int = 16000
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4.1-mini"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    # Assisted mode: YOU paste the prompt into ChatGPT / Claude / Gemini in your browser (no API key needed)
    ASSISTED_SITE: str = "chatgpt"
    ASSISTED_FOR: set[str] = {"email", "outreach"}
    ASSISTED_OPEN_BROWSER: bool = True
    ASSISTED_INPUT: str = "clipboard"
    ASSISTED_MAX_PER_RUN: int = 25
    ASSISTED_AUTO_ACCEPT: bool = False
    ASSISTED_BATCH_SIZE: int = 10
    # Provider switches: ENABLE_<NAME>=true/false. AI_PROVIDERS (or --ai) = exact ordered chain for a run.
    AI_PROVIDERS: list[str] = []
    ENABLED_AI_PROVIDERS: dict[str, bool] = {}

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

    # ─── KUBERNETES-ONLY MODE (--kubernetes / --k8s) ────────
    KUBERNETES_MODE: bool = False
    KUBERNETES_SEARCH_QUERIES: list[str] = []
    KUBERNETES_KEYWORDS: list[str] = []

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

        def get(key: str, default: str = "") -> str:
            val = env.get(key)
            return default if val is None else str(val)

        def get_personal(key: str, default: str = "") -> str:
            """For named profiles, never leak another person's info from root .env."""
            if requested != "default":
                if key in _INITIAL_SHELL_ENV:
                    return str(_INITIAL_SHELL_ENV[key])
                val = profile_vals.get(key)
                return default if val is None else str(val)
            return get(key, default)

        cls.PROFILE_NAME = requested or "default"

        # ─── LINKEDIN SEARCH QUERIES ────────────────────────
        raw_queries = get_personal("LINKEDIN_SEARCH_QUERIES") or get_personal(
            "LINKEDIN_HASHTAGS",
            '#devops #hiring,#sre #hiring,#cloudengineer #hiring,hiring "DevOps Engineer" email',
        )
        cls.LINKEDIN_SEARCH_QUERIES = [q.strip() for q in raw_queries.split(",") if q.strip()]
        cls.LINKEDIN_HASHTAGS = cls.LINKEDIN_SEARCH_QUERIES
        cls.LINKEDIN_SCRAPE_DAYS = int(get("LINKEDIN_SCRAPE_DAYS", "7") or "7")
        # Skip images & videos while scraping post text (not during login / security checks)
        cls.LINKEDIN_BLOCK_MEDIA = get("LINKEDIN_BLOCK_MEDIA", "true").strip().lower() in ("1", "true", "yes", "on")
        # A search query finished within this many hours is skipped on restart (0 = always search everything)
        try:
            cls.LINKEDIN_QUERY_COOLDOWN_HOURS = float(get("LINKEDIN_QUERY_COOLDOWN_HOURS", "12") or "12")
        except ValueError:
            cls.LINKEDIN_QUERY_COOLDOWN_HOURS = 12.0
        cls.MAX_POSTS_PER_SEARCH = int(get("MAX_POSTS_PER_SEARCH", "50") or "50")
        cls.SCROLL_PAUSE_TIME = float(get("SCROLL_PAUSE_TIME", "3") or "3")
        cls.HEADLESS = get("HEADLESS", "false").lower() == "true"

        # ─── CANDIDATE PROFILE ──────────────────────────────
        cls.YOUR_NAME = get_personal("YOUR_NAME", "Candidate").strip()
        cls.YOUR_ROLE = get_personal("YOUR_ROLE", "Professional").strip()
        cls.YOUR_SKILLS = get_personal("YOUR_SKILLS", "").strip()
        cls.YOUR_EXPERIENCE = get_personal("YOUR_EXPERIENCE", "2 years").strip()
        cls.YOUR_EDUCATION = get_personal("YOUR_EDUCATION", "").strip()
        cls.YOUR_LOCATION = get_personal("YOUR_LOCATION", "").strip()
        cls.YOUR_VALUE_PROPOSITION = get_personal("YOUR_VALUE_PROPOSITION", "").strip()
        cls.YOUR_PROJECTS = get_personal("YOUR_PROJECTS", "").strip()
        cls.YOUR_AI_WORKFLOW = get_personal("YOUR_AI_WORKFLOW", "").strip()
        cls.YOUR_NOTICE_PERIOD = get_personal("YOUR_NOTICE_PERIOD", "").strip()

        # ─── SCREENING / JOB-FORM ANSWERS ───────────────────
        cls.YOUR_ALTERNATE_MOBILE = get_personal("YOUR_ALTERNATE_MOBILE", "").strip()
        cls.YOUR_ALTERNATE_EMAIL = get_personal("YOUR_ALTERNATE_EMAIL", "").strip()
        cls.CURRENT_CTC = get_personal("CURRENT_CTC", "").strip()
        cls.EXPECTED_CTC = get_personal("EXPECTED_CTC", "").strip()
        cls.NOTICE_PERIOD = (get_personal("NOTICE_PERIOD", "") or cls.YOUR_NOTICE_PERIOD).strip()
        cls.HIGHEST_QUALIFICATION = (get_personal("HIGHEST_QUALIFICATION", "") or cls.YOUR_EDUCATION).strip()
        cls.GRADUATION_YEAR = get_personal("GRADUATION_YEAR", "").strip()
        cls.CURRENT_COMPANY = get_personal("CURRENT_COMPANY", "").strip()
        cls.CURRENT_LOCATION = (get_personal("CURRENT_LOCATION", "") or cls.YOUR_LOCATION).strip()
        cls.OFFERS_IN_HAND = get_personal("OFFERS_IN_HAND", "0").strip() or "0"
        cls.RELEVANT_EXPERIENCE = (get_personal("RELEVANT_EXPERIENCE", "") or cls.YOUR_EXPERIENCE).strip()
        cls.HAS_PF = get_personal("HAS_PF", "true").strip().lower() in ("true", "1", "yes")
        cls.WILLING_TO_RELOCATE = get_personal("WILLING_TO_RELOCATE", "true").strip().lower() in ("true", "1", "yes")
        cls.OTHER_SKILL_YEARS = get_personal("OTHER_SKILL_YEARS", "1").strip() or "1"
        cls.MAX_TARGET_EXPERIENCE = float(get_personal("MAX_TARGET_EXPERIENCE", "3") or "3")

        # Not set by the profile → derived from its own YOUR_ROLE (e.g. "data analyst, support specialist");
        # the DevOps list is only the default for DevOps-titled or role-less profiles.
        default_keywords = "devops,sre,cloud engineer,kubernetes,aws,terraform,docker"
        if requested != "default" and cls.role_phrases() and not cls.is_devops_track():
            default_keywords = ",".join(cls.role_phrases())
        raw_keywords = get_personal("TARGET_ROLE_KEYWORDS", default_keywords)
        cls.TARGET_ROLE_KEYWORDS = [
            kw.strip().rstrip(".,;").lower()
            for kw in raw_keywords.split(",")
            if kw.strip().rstrip(".,;")
        ]

        raw_excludes = get_personal(
            "EXCLUDE_TITLE_KEYWORDS",
            "director,vp,vice president,principal,staff engineer,head of,lead architect,associate director,chief",
        )
        cls.EXCLUDE_TITLE_KEYWORDS = [
            kw.strip().lower() for kw in raw_excludes.split(",") if kw.strip()
        ]

        raw_acronyms = get_personal("PROFILE_ACRONYMS", "")
        cls.PROFILE_ACRONYMS = [
            a.strip().upper() for a in raw_acronyms.split(",") if a.strip()
        ]

        cls.YOUR_MOBILE = get_personal("YOUR_MOBILE", "").strip()
        cls.YOUR_LINKEDIN = get_personal("YOUR_LINKEDIN", "").strip()
        cls.YOUR_GITHUB = get_personal("YOUR_GITHUB", "").strip()
        cls.YOUR_PORTFOLIO = get_personal("YOUR_PORTFOLIO", "").strip()
        cls.RESUME_PATH = resolve_data_path(get_personal("RESUME_PATH", "assets/resume.pdf"))

        # ─── AI PROVIDER & FALLBACK ─────────────────────────
        _alias = {"chatgpt": "openai", "gpt": "openai", "anthropic": "claude", "groq": "grok", "xai": "grok"}
        cls.AI_PROVIDER = get("AI_PROVIDER", "bedrock").strip().lower()
        cls.AI_PROVIDER = _alias.get(cls.AI_PROVIDER, cls.AI_PROVIDER)
        cls.AI_FALLBACK_PROVIDER = get("AI_FALLBACK_PROVIDER", "gemini").strip().lower()
        cls.AI_FALLBACK_PROVIDER = _alias.get(cls.AI_FALLBACK_PROVIDER, cls.AI_FALLBACK_PROVIDER)
        cls.AWS_BEDROCK_REGION = (
            get("AWS_BEDROCK_REGION") or get("AWS_REGION") or get("AWS_DEFAULT_REGION") or "us-east-1"
        ).strip()
        cls.AWS_BEARER_TOKEN_BEDROCK = (
            get("AWS_BEARER_TOKEN_BEDROCK") or get("BEDROCK_API_KEY") or ""
        ).strip()
        cls.BEDROCK_MODEL_ID = get("BEDROCK_MODEL_ID", "us.amazon.nova-lite-v1:0").strip()

        cls.GEMINI_API_KEY = (get("GEMINI_API_KEY") or get("GOOGLE_API_KEY") or "").strip()
        cls.GEMINI_MODEL = get("GEMINI_MODEL", "gemini-2.5-flash").strip()

        raw_grok_key = (get("GROK_API_KEY") or get("GROQ_API_KEY") or get("XAI_API_KEY") or "").strip()
        cls.GROK_API_KEY = raw_grok_key
        if raw_grok_key.startswith("gsk_"):
            cls.GROK_BASE_URL = get("GROK_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
            if "api.x.ai" in cls.GROK_BASE_URL:
                cls.GROK_BASE_URL = "https://api.groq.com/openai/v1"
            cls.GROK_MODEL = get("GROK_MODEL", "openai/gpt-oss-120b").strip()
            if cls.GROK_MODEL.startswith("grok-"):
                cls.GROK_MODEL = "openai/gpt-oss-120b"
        else:
            cls.GROK_BASE_URL = get("GROK_BASE_URL", "https://api.x.ai/v1").rstrip("/")
            cls.GROK_MODEL = get("GROK_MODEL", "grok-2-latest").strip()

        cls.OLLAMA_BASE_URL = get("OLLAMA_BASE_URL", "http://localhost:11434").strip()
        cls.OLLAMA_MODEL = get("OLLAMA_MODEL", "gemma3:12b").strip()

        cls.ANTHROPIC_API_KEY = get("ANTHROPIC_API_KEY", "").strip()
        cls.CLAUDE_MODEL = get("CLAUDE_MODEL", "claude-opus-5-5").strip()
        cls.CLAUDE_EFFORT = get("CLAUDE_EFFORT", "low").strip().lower()
        try:
            cls.CLAUDE_MAX_TOKENS = max(1024, int(get("CLAUDE_MAX_TOKENS", "16000") or "16000"))
        except ValueError:
            cls.CLAUDE_MAX_TOKENS = 16000   # a typo here must not stop every platform from starting
        cls.OPENAI_API_KEY = (get("OPENAI_API_KEY") or get("CHATGPT_API_KEY") or "").strip()
        cls.OPENAI_MODEL = get("OPENAI_MODEL", "gpt-4.1-mini").strip()
        cls.OPENAI_BASE_URL = get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")

        cls.ASSISTED_SITE = get("ASSISTED_SITE", "chatgpt").strip().lower()
        if cls.ASSISTED_SITE not in ("chatgpt", "claude", "gemini"):
            cls.ASSISTED_SITE = "chatgpt"
        # live-apply steps can never wait for a human, whatever the setting says
        cls.ASSISTED_FOR = {x.strip().lower() for x in get("ASSISTED_FOR", "email,outreach").split(",") if x.strip()} \
            - {"screening", "intro_note"}
        cls.ASSISTED_OPEN_BROWSER = get("ASSISTED_OPEN_BROWSER", "true").strip().lower() in ("1", "true", "yes", "on")
        cls.ASSISTED_INPUT = get("ASSISTED_INPUT", "clipboard").strip().lower()
        if cls.ASSISTED_INPUT not in ("clipboard", "paste", "file"):
            cls.ASSISTED_INPUT = "clipboard"
        cls.ASSISTED_AUTO_ACCEPT = get("ASSISTED_AUTO_ACCEPT", "false").strip().lower() in ("1", "true", "yes", "on")
        for attr, key, default in (("ASSISTED_MAX_PER_RUN", "ASSISTED_MAX_PER_RUN", 25),
                                   ("ASSISTED_BATCH_SIZE", "ASSISTED_BATCH_SIZE", 10)):
            try:
                setattr(cls, attr, max(1, int(get(key, str(default)) or default)))
            except ValueError:
                setattr(cls, attr, default)

        # Existing providers stay on by default (used when configured); Claude & ChatGPT are opt-in.
        cls.ENABLED_AI_PROVIDERS = {
            name: get(f"ENABLE_{name.upper()}", "true" if name in cls._DEFAULT_ON else "false").strip().lower()
            in ("1", "true", "yes", "on")
            for name in cls.ALL_AI_PROVIDERS
        }
        # switches written in .env/profile/shell (vs. defaults) — see ai_provider_chain()
        cls.EXPLICIT_AI_SWITCHES = {name for name in cls.ALL_AI_PROVIDERS if get(f"ENABLE_{name.upper()}", "").strip()}
        cls.AI_PROVIDERS = cls._parse_provider_list(get("AI_PROVIDERS", ""))

        # ─── SMTP ───────────────────────────────────────────
        cls.SMTP_HOST = get_personal("SMTP_HOST", "smtp.gmail.com").strip()
        cls.SMTP_PORT = int(get_personal("SMTP_PORT", "587") or "587")
        cls.SMTP_EMAIL = get_personal("SMTP_EMAIL", "").strip()
        raw_smtp_pw = get_personal("SMTP_PASSWORD", "").strip()
        cls.SMTP_PASSWORD = raw_smtp_pw.replace(" ", "") if "gmail" in cls.SMTP_HOST.lower() else raw_smtp_pw
        cls.EMAIL_SUBJECT_PREFIX = get_personal("EMAIL_SUBJECT_PREFIX", "Application for").strip()

        # ─── MONGODB (Isolated per profile by default) ─────
        cls.MONGO_URI = get("MONGO_URI", "mongodb://localhost:27017").strip()
        default_db = "linkedin_scraper" if cls.PROFILE_NAME == "default" else f"job_applier_{cls.PROFILE_NAME}"
        if "MONGO_DB" in profile_vals and profile_vals["MONGO_DB"].strip():
            cls.MONGO_DB = profile_vals["MONGO_DB"].strip()
        elif cls.PROFILE_NAME == "default":
            cls.MONGO_DB = get("MONGO_DB", default_db).strip()
        else:
            cls.MONGO_DB = default_db

        cls.MONGO_POSTS_COLLECTION = get("MONGO_POSTS_COLLECTION", "scraped_posts").strip()
        cls.MONGO_EMAILS_COLLECTION = get("MONGO_EMAILS_COLLECTION", "extracted_emails").strip()
        cls.MONGO_SENT_COLLECTION = get("MONGO_SENT_COLLECTION", "sent_emails").strip()
        cls.MONGO_RESPONSES_COLLECTION = get("MONGO_RESPONSES_COLLECTION", "email_responses").strip()

        # ─── FILTERS & SAFETY ───────────────────────────────
        cls.EMAIL_COOLDOWN_DAYS = int(get("EMAIL_COOLDOWN_DAYS", "15") or "15")
        cls.MAX_EMAILS_PER_DAY = int(get("MAX_EMAILS_PER_DAY", "30") or "30")
        cls.DELAY_BETWEEN_EMAILS = int(get("DELAY_BETWEEN_EMAILS", "60") or "60")
        cls.SKIP_PERSONAL_EMAILS = get("SKIP_PERSONAL_EMAILS", "false").lower() == "true"

        # ─── PIPELINE MODE ──────────────────────────────────
        cls.SCRAPE_MODE = get("SCRAPE_MODE", "true").lower() == "true"
        cls.DRY_RUN = get("DRY_RUN", "false").lower() == "true"

        # ─── KUBERNETES-ONLY MODE ───────────────────────────
        raw_k8s_queries = get_personal(
            "KUBERNETES_SEARCH_QUERIES",
            # Exact role titles + hiring intent + a contact channel (email/resume) = high-precision posts
            'hiring "Kubernetes Engineer" email,hiring "Kubernetes Administrator" email,'
            'hiring "Kubernetes Admin" "share your resume",hiring "DevOps Engineer" "Kubernetes" email,'
            'hiring "SRE" "Kubernetes" email,hiring "Platform Engineer" "Kubernetes" email,'
            'hiring "Cloud Engineer" "Kubernetes" email,hiring "OpenShift Administrator" email,'
            'hiring "EKS" "Kubernetes" "send resume",hiring "AKS" "Kubernetes" email,'
            'hiring "GKE" "Kubernetes" email,hiring "Kubernetes" "Helm" "Terraform" email,'
            # Immediate-joiner demand (fast-moving openings)
            '"immediate joiner" "Kubernetes" hiring,"immediate joiners" "DevOps" "Kubernetes",'
            '"immediate joining" "Kubernetes" email,"Kubernetes" "notice period" hiring email,'
            # Hashtag discovery (filtered strictly afterwards by role + K8s keywords)
            '#kubernetes #hiring,#k8s #hiring,#cka #hiring,#openshift #hiring,#cloudnative #hiring',
        )
        cls.KUBERNETES_SEARCH_QUERIES = [q.strip() for q in raw_k8s_queries.split(",") if q.strip()]
        raw_k8s_keywords = get_personal(
            "KUBERNETES_KEYWORDS",
            "kubernetes,k8s,k3s,kubectl,eks,aks,gke,openshift,rancher,"
            "helm chart,helm charts,cka,ckad,cks,istio,argocd,argo cd,kustomize",
        )
        cls.KUBERNETES_KEYWORDS = [
            kw.strip().rstrip(".,;").lower() for kw in raw_k8s_keywords.split(",") if kw.strip().rstrip(".,;")
        ]
        cls.KUBERNETES_MODE = False

    @classmethod
    def enable_kubernetes_mode(cls):
        """Restrict scraping queries and relevance keywords to Kubernetes roles only."""
        cls.KUBERNETES_MODE = True
        if cls.KUBERNETES_SEARCH_QUERIES:
            cls.LINKEDIN_SEARCH_QUERIES = list(cls.KUBERNETES_SEARCH_QUERIES)
            cls.LINKEDIN_HASHTAGS = cls.LINKEDIN_SEARCH_QUERIES
        if cls.KUBERNETES_KEYWORDS:
            cls.TARGET_ROLE_KEYWORDS = list(cls.KUBERNETES_KEYWORDS)

    # ── Profile-derived role terms (used as defaults by Naukri / Remote Radar / Company Intel) ──
    # Every module falls back to the ACTIVE profile's own role, so a new profile (any field — support,
    # analytics, backend, DevOps…) works without copying DevOps defaults. Module settings still win.
    _WORK_MODE_TERMS = {"remote", "work from home", "wfh", "anywhere", "distributed", "global", "worldwide",
                        "hybrid", "onsite", "on-site", "contract", "freelance", "full time", "full-time",
                        "part time", "part-time", "immediate joiner", "india"}
    _ROLE_NOUNS = ("engineer", "developer", "analyst", "specialist", "manager", "designer", "scientist", "architect",
                   "consultant", "associate", "executive", "administrator", "representative", "coordinator",
                   "writer", "marketer", "recruiter", "accountant", "agent", "officer", "strategist", "lead")
    # Only infra-ENGINEERING titles: "Cloud Sales Executive" or "Platform Product Manager" are not DevOps.
    _DEVOPS_TRACK_RE = (r"\b(?:devops|devsecops|mlops|sre|site reliability|kubernetes|k8s|"
                        r"(?:platform|infrastructure|infra|cloud|systems?|reliability|production|release|build)"
                        r" (?:engineer|engineering|architect|administrator|operations|ops|specialist))\b")

    @classmethod
    def role_phrases(cls) -> list[str]:
        """
        Job-title phrases from YOUR_ROLE, e.g. "Business & Data Analyst | Customer Operations & Support Specialist"
        → business analyst, data analyst, customer operations specialist, support specialist.
        Segments without a role noun (skills, "Remote Worldwide") are ignored.
        """
        import re as _re
        out: list[str] = []
        for segment in (cls.YOUR_ROLE or "").split("|"):
            segment = _re.sub(r"\(.*?\)", " ", segment).lower()
            parts = [p.strip() for p in _re.split(r"&|,|/|\band\b", segment) if p.strip()]
            if not parts:
                continue
            head = parts[-1].split()[-1]
            if head not in cls._ROLE_NOUNS:
                continue
            for p in parts:
                phrase = p if p.split()[-1] in cls._ROLE_NOUNS else f"{p} {head}"
                out.append(_re.sub(r"\s+", " ", phrase).strip())
        return list(dict.fromkeys(out))

    @classmethod
    def role_terms(cls) -> list[str]:
        """The active profile's role phrases + TARGET_ROLE_KEYWORDS, without work-mode/location words."""
        terms = cls.role_phrases() + [k for k in cls.TARGET_ROLE_KEYWORDS if k not in cls._WORK_MODE_TERMS]
        return list(dict.fromkeys(t for t in terms if t))

    @classmethod
    def search_terms(cls, limit: int = 12) -> list[str]:
        """Search queries for job boards: the profile's job-title phrases first, then multi-word keywords."""
        phrases = cls.role_phrases()
        rest = [t for t in cls.role_terms() if t not in phrases]
        multi = [t for t in rest if " " in t]
        single = [t for t in rest if " " not in t]
        return (phrases + multi + single)[:limit]

    @classmethod
    def is_devops_track(cls) -> bool:
        """
        True when the profile's PRIMARY role (first phrase of YOUR_ROLE) is DevOps/Cloud/Platform.
        Only then do modules fall back to their built-in DevOps keyword lists. No role at all → True (legacy default).
        """
        import re as _re
        phrases = cls.role_phrases()
        if not phrases:
            return not (cls.YOUR_ROLE or "").strip() or cls.YOUR_ROLE.strip() == "Professional" or \
                bool(_re.search(cls._DEVOPS_TRACK_RE, cls.YOUR_ROLE.lower()))
        return bool(_re.search(cls._DEVOPS_TRACK_RE, phrases[0]))

    # ── AI provider chain ───────────────────────────────────────
    ALL_AI_PROVIDERS = ("bedrock", "gemini", "claude", "openai", "grok", "ollama", "assisted")
    _DEFAULT_ON = {"bedrock", "gemini", "grok", "ollama"}
    _AUTO_EXTRAS = ("grok", "ollama")      # added behind primary/fallback automatically (as before)
    EXPLICIT_AI_SWITCHES: set[str] = set()
    _PROVIDER_ALIASES = {"chatgpt": "openai", "gpt": "openai", "anthropic": "claude", "groq": "grok", "xai": "grok",
                         "manual": "assisted", "browser": "assisted"}

    @classmethod
    def _parse_provider_list(cls, raw: str) -> list[str]:
        names = [cls._PROVIDER_ALIASES.get(x.strip().lower(), x.strip().lower()) for x in (raw or "").split(",")]
        return list(dict.fromkeys(n for n in names if n in cls.ALL_AI_PROVIDERS))

    @classmethod
    def provider_configured(cls, name: str) -> bool:
        """Has what it needs to be called (key / URL)."""
        return {
            "bedrock": bool(cls.AWS_BEARER_TOKEN_BEDROCK),
            "gemini": bool(cls.GEMINI_API_KEY),
            "grok": bool(cls.GROK_API_KEY),
            "openai": bool(cls.OPENAI_API_KEY),
            "claude": cls.claude_credentials_available(),
            "ollama": bool(cls.OLLAMA_BASE_URL),
            "assisted": cls.assisted_available(),
        }.get(name, False)

    @classmethod
    def assisted_available(cls) -> bool:
        """Assisted mode needs a person at the keyboard: never in Docker/cron/CI or without a terminal."""
        if cls.is_non_interactive():
            return False
        return _stdin_is_tty()

    @classmethod
    def claude_credentials_available(cls) -> bool:
        """ANTHROPIC_API_KEY in config, or credentials the SDK finds itself (env token / `ant auth login` profile)."""
        if cls.ANTHROPIC_API_KEY or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return True
        return os.path.isdir(os.path.join(os.path.expanduser("~"), ".config", "anthropic"))

    @classmethod
    def ai_provider_chain(cls) -> list[str]:
        """
        Ordered providers to try for every AI call (first success wins, then templates).
          · AI_PROVIDERS / --ai set  → exactly that list, in that order (listing one enables it)
          · otherwise                → AI_PROVIDER, AI_FALLBACK_PROVIDER, then providers switched on with
                                       ENABLE_<NAME>=true, then Grok and Ollama (as before); ENABLE_<NAME>=false
                                       removes any of them
        Providers without their key/URL are skipped.
        """
        if cls.AI_PROVIDERS:
            order = list(cls.AI_PROVIDERS)
        else:
            # Same chain as before this feature: primary, fallback, then Grok and Ollama as automatic extras.
            # Any other provider (Claude, ChatGPT, or an extra Bedrock/Gemini) joins only if its ENABLE_<NAME>
            # switch is written in your settings — so existing setups run exactly as they did.
            extras = [p for p in cls.ALL_AI_PROVIDERS
                      if p in cls._AUTO_EXTRAS or p in getattr(cls, "EXPLICIT_AI_SWITCHES", set())]
            order = [cls.AI_PROVIDER, cls.AI_FALLBACK_PROVIDER, *extras]
            order = [p for p in order if cls.ENABLED_AI_PROVIDERS.get(p, False)]
        order = [p for p in dict.fromkeys(order) if p in cls.ALL_AI_PROVIDERS]
        return [p for p in order if cls.provider_configured(p)]

    @classmethod
    def provider_model(cls, name: str) -> str:
        return {"bedrock": cls.BEDROCK_MODEL_ID, "gemini": cls.GEMINI_MODEL, "grok": cls.GROK_MODEL,
                "openai": cls.OPENAI_MODEL, "claude": cls.CLAUDE_MODEL, "ollama": cls.OLLAMA_MODEL,
                "assisted": f"you via {cls.ASSISTED_SITE} in the browser"}.get(name, "")

    @classmethod
    def ai_chain_label(cls) -> str:
        """e.g. 'claude (claude-opus-5-5) → gemini (gemini-2.5-flash) → templates' — what AI calls will actually use."""
        chain = cls.ai_provider_chain()
        return " → ".join([*(f"{p} ({cls.provider_model(p)})" for p in chain), "templates"])

    @classmethod
    def display_ai_providers(cls):
        """AI chain + every provider's switch / key state (keys are never printed)."""
        chain = cls.ai_provider_chain()
        how = "AI_PROVIDERS / --ai" if cls.AI_PROVIDERS else "AI_PROVIDER → AI_FALLBACK_PROVIDER → ENABLE_* → grok → ollama"
        log.info(f"  AI chain         : {cls.ai_chain_label()}   [{how}]")
        unknown = cls.unknown_provider_names(cls.setting("AI_PROVIDERS"))
        if unknown:
            log.warning(f"  ⚠️  Ignored unknown AI provider name(s): {', '.join(unknown)} "
                  f"(known: {', '.join(cls.ALL_AI_PROVIDERS)}, chatgpt, anthropic)")
        key_names = {"bedrock": "AWS_BEARER_TOKEN_BEDROCK", "gemini": "GEMINI_API_KEY", "grok": "GROK_API_KEY",
                     "openai": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY", "ollama": "OLLAMA_BASE_URL",
                     "assisted": "an interactive terminal (not NON_INTERACTIVE)"}
        for name in cls.ALL_AI_PROVIDERS:
            if name in chain:
                state = f"✅ used (#{chain.index(name) + 1})"
            elif cls.AI_PROVIDERS and name not in cls.AI_PROVIDERS:
                state = "– not in --ai / AI_PROVIDERS"
            elif not cls.AI_PROVIDERS and not cls.ENABLED_AI_PROVIDERS.get(name, False):
                state = f"off (ENABLE_{name.upper()}=true to use)"
            elif not cls.provider_configured(name):
                state = f"⚠️ {key_names[name]} not set"
            else:
                state = f"standby (not primary/fallback — ENABLE_{name.upper()}=true adds it)"
            log.info(f"    {name:<8} {state}")

    @classmethod
    def unknown_provider_names(cls, raw: str) -> list[str]:
        names = [x.strip().lower() for x in (raw or "").split(",") if x.strip()]
        return [n for n in names if n not in cls.ALL_AI_PROVIDERS and n not in cls._PROVIDER_ALIASES]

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
    def screening_profile(cls) -> dict:
        """
        Candidate facts used to answer job-application screening forms (Naukri etc.).
        Built only from the active profile — never from hardcoded personal defaults.
        """
        import re as _re

        def _num(text: str, default: str = "") -> str:
            m = _re.search(r"\d+(?:\.\d+)?", text or "")
            return m.group(0) if m else default

        notice = cls.NOTICE_PERIOD or ""
        n_low = notice.lower()
        if _num(notice):
            days = float(_num(notice)) * (30 if "month" in n_low else 1)
            notice_days = str(int(days))
        elif "immediate" in n_low:
            notice_days = "0"
        else:
            notice_days = ""
        immediate = notice_days == "0"

        name_parts = cls.YOUR_NAME.split()
        skills_list = [s.strip() for s in _re.split(r",|\(|\)", cls.YOUR_SKILLS) if s.strip()]
        # Role words (e.g. "DevOps", "Cloud", "Platform", "MLOps") count as core skills too,
        # plus optional CORE_SKILLS for anything not literally in YOUR_SKILLS.
        generic = {"engineer", "engineering", "developer", "specialist", "and", "the", "of", "with", "senior", "junior"}
        role_words = [w for w in _re.split(r"[^A-Za-z0-9+#.]+", cls.YOUR_ROLE) if len(w) >= 2 and w.lower() not in generic]
        extra = [s.strip() for s in cls.setting("CORE_SKILLS", "").split(",") if s.strip()]
        skills_list = list(dict.fromkeys(skills_list + role_words + extra))
        return {
            "name": cls.YOUR_NAME,
            "first_name": name_parts[0] if name_parts else "",
            "last_name": name_parts[-1] if len(name_parts) > 1 else "",
            "email": cls.SMTP_EMAIL,
            "alternate_email": cls.YOUR_ALTERNATE_EMAIL,
            "mobile": cls.YOUR_MOBILE,
            "phone": cls.YOUR_MOBILE,
            "mobile_10": _re.sub(r"\D", "", cls.YOUR_MOBILE)[-10:],
            "alternate_mobile": cls.YOUR_ALTERNATE_MOBILE,
            "alternate_phone": cls.YOUR_ALTERNATE_MOBILE,
            "role": cls.YOUR_ROLE,
            "skills": cls.YOUR_SKILLS,
            "skills_list": skills_list,
            "value_proposition": cls.YOUR_VALUE_PROPOSITION,
            "exp": cls.YOUR_EXPERIENCE,
            "experience": cls.YOUR_EXPERIENCE,
            "exp_years": _num(cls.YOUR_EXPERIENCE, "0"),
            "relevant_exp": cls.RELEVANT_EXPERIENCE,
            "relevant_exp_years": _num(cls.RELEVANT_EXPERIENCE, _num(cls.YOUR_EXPERIENCE, "0")),
            "other_skill_years": cls.OTHER_SKILL_YEARS,
            "linkedin": cls.YOUR_LINKEDIN,
            "github": cls.YOUR_GITHUB,
            "portfolio": cls.YOUR_PORTFOLIO,
            "current_ctc": cls.CURRENT_CTC,
            "current_ctc_num": _num(cls.CURRENT_CTC),
            "expected_ctc": cls.EXPECTED_CTC,
            "expected_ctc_num": _num(cls.EXPECTED_CTC),
            "notice_period": notice,
            "notice_days": notice_days,
            "immediate_joiner": immediate,
            "highest_qualification": cls.HIGHEST_QUALIFICATION,
            "current_company": cls.CURRENT_COMPANY,
            "graduation_year": cls.GRADUATION_YEAR,
            "current_location": cls.CURRENT_LOCATION,
            "location": cls.CURRENT_LOCATION,
            "offers_in_hand": cls.OFFERS_IN_HAND,
            "has_pf": cls.HAS_PF,
            "willing_to_relocate": cls.WILLING_TO_RELOCATE,
            # application-form extras (Wellfound & other ATS forms)
            "socials": cls.social_links(),
            "country": cls.candidate_country(),
            "work_authorized_countries": cls.work_authorized_countries(),
            "expected_salary": cls.profile_setting("EXPECTED_SALARY") or cls.EXPECTED_CTC,
            "timezone": cls.profile_setting("YOUR_TIMEZONE")
                        or ("IST (UTC+5:30)" if cls.candidate_country() == "India" else ""),
        }

    # ── Links & facts for application forms ─────────────────────
    # platform → profile key. All optional; only the ACTIVE profile's own values are used (never root .env).
    SOCIAL_LINK_KEYS = {
        "linkedin": "YOUR_LINKEDIN", "github": "YOUR_GITHUB", "portfolio": "YOUR_PORTFOLIO",
        "gitlab": "YOUR_GITLAB", "twitter": "YOUR_TWITTER", "leetcode": "YOUR_LEETCODE",
        "hackerrank": "YOUR_HACKERRANK", "stackoverflow": "YOUR_STACKOVERFLOW", "kaggle": "YOUR_KAGGLE",
        "blog": "YOUR_BLOG", "dribbble": "YOUR_DRIBBBLE", "behance": "YOUR_BEHANCE", "youtube": "YOUR_YOUTUBE",
        "resume": "YOUR_RESUME_URL",
    }

    @classmethod
    def social_links(cls) -> dict[str, str]:
        """{platform: url} for every link set in the active profile (+ YOUR_OTHER_LINKS="Name=url, Name2=url")."""
        links: dict[str, str] = {}
        for platform, key in cls.SOCIAL_LINK_KEYS.items():
            val = (getattr(cls, key, "") if key in ("YOUR_LINKEDIN", "YOUR_GITHUB", "YOUR_PORTFOLIO") else "") \
                or cls.profile_setting(key)
            if val and val.strip():
                links[platform] = val.strip()
        for pair in cls.profile_setting("YOUR_OTHER_LINKS").split(","):
            name, _, url = pair.partition("=")
            if name.strip() and url.strip():
                links[name.strip().lower()] = url.strip()
        return links

    _INDIA_HINTS = ("india", "delhi", "ncr", "haryana", "mumbai", "bengaluru", "bangalore", "hyderabad", "pune",
                    "chennai", "kolkata", "noida", "gurgaon", "gurugram", "ahmedabad", "jaipur", "chandigarh")

    @classmethod
    def candidate_country(cls) -> str:
        """YOUR_COUNTRY, else inferred (an Indian city/state in the location, or a +91 mobile number)."""
        explicit = cls.profile_setting("YOUR_COUNTRY")
        if explicit:
            return explicit.strip()
        where = f"{cls.CURRENT_LOCATION} {cls.YOUR_LOCATION}".lower()
        if any(h in where for h in cls._INDIA_HINTS) or cls.YOUR_MOBILE.replace(" ", "").startswith("+91"):
            return "India"
        return ""

    @classmethod
    def work_authorized_countries(cls) -> list[str]:
        """WORK_AUTHORIZED_COUNTRIES="India, UAE", else just the candidate's own country."""
        raw = cls.profile_setting("WORK_AUTHORIZED_COUNTRIES")
        if raw:
            return [c.strip() for c in raw.split(",") if c.strip()]
        return [cls.candidate_country()] if cls.candidate_country() else []

    @classmethod
    def missing_screening_fields(cls) -> list[str]:
        """Screening facts that must be set before auto-applying on job portals."""
        required = {
            "YOUR_NAME": cls.YOUR_NAME if cls.YOUR_NAME != "Candidate" else "",
            "YOUR_MOBILE": cls.YOUR_MOBILE,
            "SMTP_EMAIL": cls.SMTP_EMAIL,
            "CURRENT_CTC": cls.CURRENT_CTC,
            "EXPECTED_CTC": cls.EXPECTED_CTC,
            "NOTICE_PERIOD": cls.NOTICE_PERIOD,
            "HIGHEST_QUALIFICATION": cls.HIGHEST_QUALIFICATION,
            "CURRENT_LOCATION": cls.CURRENT_LOCATION,
        }
        return [k for k, v in required.items() if not str(v or "").strip()]

    @classmethod
    def active_notice_period(cls) -> str:
        """Availability text (e.g. 'Immediate joiner') — only used when --kubernetes is passed."""
        return cls.YOUR_NOTICE_PERIOD if cls.KUBERNETES_MODE else ""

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
    def is_non_interactive(cls) -> bool:
        """True in Docker/CI/cron: never wait for a manual browser login or keyboard input."""
        raw = os.environ.get("NON_INTERACTIVE") or (getattr(cls, "_ENV", None) or {}).get("NON_INTERACTIVE") or ""
        return raw.strip().lower() in ("1", "true", "yes")

    @classmethod
    def get_linkedin_date_filter(cls) -> str:
        return cls.SCRAPE_DAYS_TO_LINKEDIN_FILTER.get(
            cls.LINKEDIN_SCRAPE_DAYS, "past-week"
        )

    @classmethod
    def validate(cls, check_smtp: bool = True, check_resume: bool = True):
        """Validate required configs are set."""
        errors = []
        names = ", ".join(cls.ALL_AI_PROVIDERS)
        if cls.AI_PROVIDER not in cls.ALL_AI_PROVIDERS:
            errors.append(f"Unsupported AI_PROVIDER '{cls.AI_PROVIDER}' (expected one of: {names})")
        if cls.AI_FALLBACK_PROVIDER not in ("", "none", *cls.ALL_AI_PROVIDERS):
            errors.append(f"Unsupported AI_FALLBACK_PROVIDER '{cls.AI_FALLBACK_PROVIDER}' (expected one of: {names}, none)")
        raw_chain = cls.setting("AI_PROVIDERS")
        if raw_chain and not cls.AI_PROVIDERS:
            errors.append(f"AI_PROVIDERS='{raw_chain}' names no known provider (expected: {names})")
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
            raise ValueError("\n".join(["[CONFIG ERROR]"] + errors))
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
