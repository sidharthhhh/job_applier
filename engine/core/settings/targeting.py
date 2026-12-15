"""
engine/core/settings/targeting.py - Which jobs to look for: LinkedIn search queries and scrape knobs, the role
keywords that decide relevance, Kubernetes-only mode, and role terms derived from the profile's own YOUR_ROLE.
"""

import re as _re

from engine.core.settings.profile_env import ProfileEnv


class JobTargeting:
    # provided by Config
    YOUR_ROLE: str

    # Date filter map for LinkedIn URL param
    SCRAPE_DAYS_TO_LINKEDIN_FILTER: dict = {
        1: "past-24h",
        7: "past-week",
        14: "past-2-weeks",
        30: "past-month",
    }

    LINKEDIN_SEARCH_QUERIES: list[str] = []
    LINKEDIN_HASHTAGS: list[str] = []
    LINKEDIN_SCRAPE_DAYS: int = 7
    LINKEDIN_BLOCK_MEDIA: bool = True
    LINKEDIN_QUERY_COOLDOWN_HOURS: float = 12.0
    # Only what's new since each query's last search (engine/linkedin/incremental.py). --rescrape turns it off.
    LINKEDIN_INCREMENTAL: bool = True
    # --rescrape reads only the top (newest) posts of each query: a quick refresh, not a full re-read
    LINKEDIN_RESCRAPE_MAX_POSTS: int = 10
    # Search tuning (engine/linkedin/query.py). All off by default = the search URL exactly as before.
    LINKEDIN_SMART_PARTS: tuple[str, ...] = ()
    LINKEDIN_SORT: str = "latest"       # newest posts first; "relevance" = LinkedIn's own ranking
    LINKEDIN_CONTENT_TYPE: str = ""
    MAX_POSTS_PER_SEARCH: int = 50
    SCROLL_PAUSE_TIME: float = 3.0
    HEADLESS: bool = False

    MAX_TARGET_EXPERIENCE: float = 3.0
    TARGET_ROLE_KEYWORDS: list[str] = []
    EXCLUDE_TITLE_KEYWORDS: list[str] = []

    # ─── KUBERNETES-ONLY MODE (--kubernetes / --k8s) ────────
    KUBERNETES_MODE: bool = False
    KUBERNETES_SEARCH_QUERIES: list[str] = []
    KUBERNETES_KEYWORDS: list[str] = []

    @classmethod
    def _load_targeting(cls, s: ProfileEnv) -> None:
        """
        Runs after the candidate part. Nothing about any field is built in: what the profile leaves out is
        derived from its own job titles in YOUR_ROLE (e.g. "data analyst", "support specialist").
        """
        # ─── LINKEDIN SEARCH QUERIES ────────────────────────
        own_queries = ",".join(f'hiring "{phrase.title()}" email' for phrase in cls.role_phrases())
        raw_queries = s.personal("LINKEDIN_SEARCH_QUERIES") or s.personal("LINKEDIN_HASHTAGS", own_queries)
        cls.LINKEDIN_SEARCH_QUERIES = [q.strip() for q in raw_queries.split(",") if q.strip()]
        cls.LINKEDIN_HASHTAGS = cls.LINKEDIN_SEARCH_QUERIES
        cls.LINKEDIN_SCRAPE_DAYS = int(s.get("LINKEDIN_SCRAPE_DAYS", "7") or "7")
        # Skip images & videos while scraping post text (not during login / security checks)
        cls.LINKEDIN_BLOCK_MEDIA = s.get("LINKEDIN_BLOCK_MEDIA", "true").strip().lower() in ("1", "true", "yes", "on")
        # A search query finished within this many hours is skipped on restart (0 = always search everything)
        try:
            cls.LINKEDIN_QUERY_COOLDOWN_HOURS = float(s.get("LINKEDIN_QUERY_COOLDOWN_HOURS", "12") or "12")
        except ValueError:
            cls.LINKEDIN_QUERY_COOLDOWN_HOURS = 12.0
        cls.LINKEDIN_INCREMENTAL = s.get("LINKEDIN_INCREMENTAL", "true").strip().lower() not in ("0", "false", "no", "off")
        try:
            cls.LINKEDIN_RESCRAPE_MAX_POSTS = max(1, int(s.get("LINKEDIN_RESCRAPE_MAX_POSTS", "10") or "10"))
        except ValueError:
            cls.LINKEDIN_RESCRAPE_MAX_POSTS = 10
        from engine.linkedin.query import smart_parts, sort_setting
        cls.LINKEDIN_SMART_PARTS = smart_parts(s.get("LINKEDIN_SMART_QUERY", ""))
        cls.LINKEDIN_SORT = sort_setting(s.get("LINKEDIN_SORT", ""))          # default: latest (newest first)
        cls.LINKEDIN_CONTENT_TYPE = s.get("LINKEDIN_CONTENT_TYPE", "").strip().lower()
        cls.MAX_POSTS_PER_SEARCH = int(s.get("MAX_POSTS_PER_SEARCH", "50") or "50")
        cls.SCROLL_PAUSE_TIME = float(s.get("SCROLL_PAUSE_TIME", "3") or "3")
        cls.HEADLESS = s.get("HEADLESS", "false").lower() == "true"

        cls.MAX_TARGET_EXPERIENCE = float(s.personal("MAX_TARGET_EXPERIENCE", "3") or "3")

        raw_keywords = s.personal("TARGET_ROLE_KEYWORDS", ",".join(cls.role_phrases()))
        cls.TARGET_ROLE_KEYWORDS = [
            kw.strip().rstrip(".,;").lower()
            for kw in raw_keywords.split(",")
            if kw.strip().rstrip(".,;")
        ]

        raw_excludes = s.personal(
            "EXCLUDE_TITLE_KEYWORDS",
            "director,vp,vice president,principal,staff engineer,head of,lead architect,associate director,chief",
        )
        cls.EXCLUDE_TITLE_KEYWORDS = [
            kw.strip().lower() for kw in raw_excludes.split(",") if kw.strip()
        ]

        # ─── KUBERNETES-ONLY MODE ───────────────────────────
        raw_k8s_queries = s.personal(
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
        raw_k8s_keywords = s.personal(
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

    # ── Profile-derived role terms (the defaults of LinkedIn, Naukri, Remote Radar and Company Intel) ──
    # Every module falls back to the ACTIVE profile's own role, so a profile in any field (support, analytics,
    # backend, DevOps…) works without copying anyone's lists. A module's own settings still win.
    _WORK_MODE_TERMS = {"remote", "work from home", "wfh", "anywhere", "distributed", "global", "worldwide",
                        "hybrid", "onsite", "on-site", "contract", "freelance", "full time", "full-time",
                        "part time", "part-time", "immediate joiner", "india"}
    _ROLE_NOUNS = ("engineer", "developer", "analyst", "specialist", "manager", "designer", "scientist", "architect",
                   "consultant", "associate", "executive", "administrator", "representative", "coordinator",
                   "writer", "marketer", "recruiter", "accountant", "agent", "officer", "strategist", "lead")

    @classmethod
    def role_phrases(cls) -> list[str]:
        """
        Job-title phrases from YOUR_ROLE, e.g. "Business & Data Analyst | Customer Operations & Support Specialist"
        → business analyst, data analyst, customer operations specialist, support specialist.
        Segments without a role noun (skills, "Remote Worldwide") are ignored.
        """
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
    def own_title_words(cls) -> set[str]:
        """Every word of the profile's own job titles (YOUR_ROLE). The built-in off-target and seniority word lists
        skip these: a support profile keeps "Customer Support" jobs, a manager keeps "Manager" titles."""
        return {word for phrase in cls.role_phrases() for word in phrase.split()}

    @classmethod
    def get_linkedin_date_filter(cls) -> str:
        return cls.SCRAPE_DAYS_TO_LINKEDIN_FILTER.get(
            cls.LINKEDIN_SCRAPE_DAYS, "past-week"
        )
