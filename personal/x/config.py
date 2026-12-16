"""
personal/x/config.py
X Radar's browser settings, read through the shared loader (root .env < profiles/<name>/profile.env < shell env).
All optional; the defaults keep the separate X account at a human pace with small daily caps.
"""

from __future__ import annotations

from engine.core.config import Config as BaseConfig


def _int(key: str, default: int, low: int = 0) -> int:
    try:
        return max(low, int(BaseConfig.setting(key, str(default))))
    except ValueError:
        return default


def _float(key: str, default: float, low: float = 0.0) -> float:
    try:
        return max(low, float(BaseConfig.setting(key, str(default))))
    except ValueError:
        return default


def use_assisted_for_radar() -> bool:
    """--ai assisted (or AI_PROVIDERS=assisted,...) on an X command: X Radar's AI steps (analysis, why it matters,
    replies) go through your chat website too, without also editing ASSISTED_FOR. True when that applies."""
    if "assisted" not in [p.strip().lower() for p in getattr(BaseConfig, "AI_PROVIDERS", []) or []]:
        return False
    current = set(getattr(BaseConfig, "ASSISTED_FOR", set()) or set())
    if "radar" not in current:
        BaseConfig.ASSISTED_FOR = current | {"radar"}
    return True


def _list(raw: str, sep: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(sep) if x.strip()]


class XConfig:
    MAX_SEARCHES_PER_RUN: int = 10       # searches opened per run
    MAX_POSTS_PER_DAY: int = 150         # post cards read per day, all searches together (per profile = per account)
    POSTS_PER_SEARCH: int = 25           # post cards read per search
    PEOPLE_PER_SEARCH: int = 20          # person cards read per People search
    QUERY_COOLDOWN_HOURS: float = 12.0   # a search done this recently is skipped (--rescrape searches again)
    RESCRAPE_MAX_POSTS: int = 10         # --rescrape reads only the top N of each search
    STOP_AFTER_KNOWN: int = 3            # this many saved posts in a row = everything below is older: stop
    DELAY_MIN: float = 3.0               # seconds between actions (random in between)
    DELAY_MAX: float = 8.0
    HEADLESS: bool = False               # visible window by default: you may need to deal with a check
    WARMUP_SCROLLS: int = 3              # scrolls of the home feed before the searches (0 = off; reads nothing)
    SKIP_MEDIA: bool = True              # don't load pictures / videos in the bot's run window (captchas keep theirs)
    # What to search (per person: from the profile only)
    DOMAINS: list[str] = []              # domain packs; empty = cloud_devops_infra, ai_ml, ai_agents_llm
    INTENTS: list[str] = []              # empty = all (hiring, looking_for, launch, funding, problem)
    SEARCH_QUERIES: list[str] = []       # your own post searches (;-separated), run first
    PEOPLE_QUERIES: list[str] = []       # your own People searches (;-separated), run first
    KEYWORDS: list[str] = []             # X_KEYWORDS: words searched on X (comma-separated), one per search
    HASHTAGS: list[str] = []             # X_HASHTAGS: hashtags searched on X (comma-separated, # optional)
    PEOPLE_SEARCHES_PER_RUN: int = 2     # People slots inside X_MAX_SEARCHES_PER_RUN when a run does both
    SEARCH_MODE: str = "auto"            # auto = only your keys when you have some, else the field packs;
                                         # keys = only your keys; packs = the field packs too
    # The AI analysis (engine/radar/analyse.py)
    AI_BATCH: int = 10                   # posts per AI call
    MAX_ANALYSE: int = 150               # posts analysed per run
    # Author profiles, contacts and links
    MAX_PROFILES_PER_DAY: int = 40       # author profile pages opened per day (per profile = per X account)
    PROFILES_PER_RUN: int = 15           # … and per run
    PROFILE_CACHE_DAYS: float = 30.0     # a profile opened this recently is not opened again
    MAX_LINK_CHECKS: int = 60            # links checked per run (robots.txt-checked, paced per site)
    MAX_EXTRACT: int = 200               # posts whose contacts / links are extracted per run
    PHONE_REGION: str = "IN"             # numbers written without +country code are read as this country's
    # Company research and why it matters
    MAX_ENRICH: int = 50                 # discoveries given a company and a 'why it matters' per run
    MAX_COMPANIES: int = 10              # companies researched per run (the rest next run; cached ones are free)
    RESEARCH_DAYS: int = 30              # a company researched this recently (here or by --company-intel) is reused
    WHY_AI: bool = True                  # the AI writes 'why it matters' from the facts (false = written by code)
    RESCORE_DAYS: float = 7.0            # posts first seen this recently are scored again each run (freshness)
    # Hand-offs
    MIN_BUCKET_EMAIL: str = "act_now"    # lowest bucket whose confirmed openings get an email draft
    MIN_BUCKET_LINKS: str = "watch"      # lowest bucket whose apply links go to --apply-links
    MAX_EMAILS_PER_RUN: int = 5          # email drafts per run (only in drafts mode: --gmail-drafts)
    # Replies (--x-engage)
    COMMENT_MODE: str = "review"         # review = you approve each reply; auto = after a week of review (engage.py)
    COMMENTS_PER_DAY: int = 5            # replies posted in any 24 hours (5 at most)
    COMMENT_GAP_MIN: float = 20.0        # minutes between two replies (random between min and max; 20 at least)
    COMMENT_GAP_MAX: float = 60.0
    ENGAGE_MAX_AGE_HOURS: float = 48.0   # only posts this recent get a reply
    ENGAGE_AUTHOR_DAYS: int = 30         # never two replies to one author within this many days
    ENGAGE_MAX_POSTS: int = 40           # saved posts the AI looks at per --x-engage
    ENGAGE_DRAFTS: int = 10              # replies waiting for your review at most
    ENGAGE_AI_JUDGE: bool = True         # a second AI call checks each reply ("would a person post this?")
    # Digest and keeping data
    DIGEST_DAYS: float = 1.0             # --digest covers the posts saved in the last N days
    KEEP_TEXT_DAYS: float = 30.0         # post text is deleted after N days (contacts, links and scores are kept)
    # X Trends (--x-trends): X's Top search for what goes viral, with each post's numbers. Its own small caps.
    TRENDS_TOPICS: list[str] = []        # topic groups; empty = all (ai, dev, devops, startups, launches, science,
                                         # news, connect)
    TRENDS_QUERIES: list[str] = []       # your own searches, "label|query" ;-separated, run first
    TRENDS_KEYS: list[str] = []          # your own keys (comma-separated, one per search): only these, no topics
    TRENDS_SEARCHES: int = 8             # Top searches per run
    TRENDS_POSTS_PER_SEARCH: int = 30    # post cards read per search
    TRENDS_POSTS_PER_DAY: int = 240      # post cards read per day by X Trends (separate from X_MAX_POSTS_PER_DAY)
    TRENDS_MIN_LIKES: int = 50           # only posts with at least this many likes (X's min_faves:)
    TRENDS_DAYS: int = 7                 # only posts from the last N days (X's since:)
    TRENDS_COOLDOWN_HOURS: float = 12.0  # a topic searched this recently is skipped (--rescrape searches again)

    @classmethod
    def load(cls) -> type[XConfig]:
        cls.MAX_SEARCHES_PER_RUN = _int("X_MAX_SEARCHES_PER_RUN", 10, 1)
        cls.MAX_POSTS_PER_DAY = _int("X_MAX_POSTS_PER_DAY", 150, 0)
        cls.POSTS_PER_SEARCH = _int("X_POSTS_PER_SEARCH", 25, 1)
        cls.PEOPLE_PER_SEARCH = _int("X_PEOPLE_PER_SEARCH", 20, 1)
        cls.QUERY_COOLDOWN_HOURS = _float("X_QUERY_COOLDOWN_HOURS", 12.0)
        cls.RESCRAPE_MAX_POSTS = _int("X_RESCRAPE_MAX_POSTS", 10, 1)
        cls.STOP_AFTER_KNOWN = _int("X_STOP_AFTER_KNOWN", 3, 1)
        cls.WARMUP_SCROLLS = _int("X_WARMUP_SCROLLS", 3, 0)
        cls.SKIP_MEDIA = BaseConfig.setting("X_SKIP_MEDIA", "true").lower() not in ("false", "0", "no", "off")
        cls.DELAY_MIN = _float("X_DELAY_MIN", 3.0)
        cls.DELAY_MAX = max(cls.DELAY_MIN, _float("X_DELAY_MAX", 8.0))
        cls.HEADLESS = BaseConfig.setting("X_HEADLESS", "false").lower() in ("true", "1", "yes")
        cls.DOMAINS = _list(BaseConfig.profile_setting("X_DOMAINS", ""), ",")
        cls.INTENTS = _list(BaseConfig.profile_setting("X_INTENTS", ""), ",")
        cls.SEARCH_QUERIES = _list(BaseConfig.profile_setting("X_SEARCH_QUERIES", ""), ";")
        cls.PEOPLE_QUERIES = _list(BaseConfig.profile_setting("X_PEOPLE_QUERIES", ""), ";")
        cls.KEYWORDS = _list(BaseConfig.profile_setting("X_KEYWORDS", ""), ",")
        cls.HASHTAGS = _list(BaseConfig.profile_setting("X_HASHTAGS", ""), ",")
        cls.PEOPLE_SEARCHES_PER_RUN = _int("X_PEOPLE_SEARCHES_PER_RUN", 2, 0)
        mode = BaseConfig.profile_setting("X_SEARCH_MODE", "auto").strip().lower()
        cls.SEARCH_MODE = mode if mode in ("auto", "keys", "packs") else "auto"
        cls.AI_BATCH = _int("X_RADAR_AI_BATCH", 10, 1)
        cls.MAX_ANALYSE = _int("X_RADAR_MAX_ANALYSE", 150, 0)
        cls.MAX_PROFILES_PER_DAY = _int("X_MAX_PROFILES_PER_DAY", 40, 0)
        cls.PROFILES_PER_RUN = _int("X_PROFILES_PER_RUN", 15, 0)
        cls.PROFILE_CACHE_DAYS = _float("X_PROFILE_CACHE_DAYS", 30.0)
        cls.MAX_LINK_CHECKS = _int("X_RADAR_MAX_LINK_CHECKS", 60, 0)
        cls.MAX_EXTRACT = _int("X_RADAR_MAX_EXTRACT", 200, 0)
        cls.PHONE_REGION = (BaseConfig.setting("X_PHONE_REGION", "IN") or "IN").strip().upper()
        cls.MAX_ENRICH = _int("X_RADAR_MAX_ENRICH", 50, 0)
        cls.MAX_COMPANIES = _int("X_RADAR_MAX_COMPANIES", 10, 0)
        cls.RESEARCH_DAYS = _int("X_RADAR_RESEARCH_DAYS", 30, 0)
        cls.WHY_AI = BaseConfig.setting("X_RADAR_WHY_AI", "true").lower() in ("true", "1", "yes")
        cls.RESCORE_DAYS = _float("X_RADAR_RESCORE_DAYS", 7.0)
        cls.MIN_BUCKET_EMAIL = BaseConfig.setting("X_RADAR_MIN_BUCKET_EMAIL", "act_now").strip().lower()
        cls.MIN_BUCKET_LINKS = BaseConfig.setting("X_RADAR_MIN_BUCKET_LINKS", "watch").strip().lower()
        cls.MAX_EMAILS_PER_RUN = _int("X_RADAR_MAX_EMAILS_PER_RUN", 5, 0)
        mode = BaseConfig.setting("X_COMMENT_MODE", "review").strip().lower()
        cls.COMMENT_MODE = mode if mode in ("review", "auto") else "review"
        cls.COMMENTS_PER_DAY = min(5, _int("X_COMMENTS_PER_DAY", 5, 0))
        cls.COMMENT_GAP_MIN = max(20.0, _float("X_COMMENT_GAP_MIN", 20.0))
        cls.COMMENT_GAP_MAX = max(cls.COMMENT_GAP_MIN, _float("X_COMMENT_GAP_MAX", 60.0))
        cls.ENGAGE_MAX_AGE_HOURS = min(48.0, _float("X_ENGAGE_MAX_AGE_HOURS", 48.0, 1.0))
        cls.ENGAGE_AUTHOR_DAYS = max(30, _int("X_ENGAGE_AUTHOR_DAYS", 30, 0))
        cls.ENGAGE_MAX_POSTS = _int("X_ENGAGE_MAX_POSTS", 40, 0)
        cls.ENGAGE_DRAFTS = _int("X_ENGAGE_DRAFTS", 10, 1)
        cls.ENGAGE_AI_JUDGE = BaseConfig.setting("X_ENGAGE_AI_JUDGE", "true").lower() in ("true", "1", "yes")
        cls.DIGEST_DAYS = _float("X_DIGEST_DAYS", 1.0, 0.1)
        cls.KEEP_TEXT_DAYS = _float("X_KEEP_TEXT_DAYS", 30.0)
        cls.TRENDS_TOPICS = [t.lower() for t in _list(BaseConfig.profile_setting("X_TRENDS_TOPICS", ""), ",")]
        cls.TRENDS_QUERIES = _list(BaseConfig.profile_setting("X_TRENDS_QUERIES", ""), ";")
        cls.TRENDS_KEYS = _list(BaseConfig.profile_setting("X_TRENDS_KEYS", ""), ",")
        cls.TRENDS_SEARCHES = _int("X_TRENDS_SEARCHES", 8, 1)
        cls.TRENDS_POSTS_PER_SEARCH = _int("X_TRENDS_POSTS_PER_SEARCH", 30, 1)
        cls.TRENDS_POSTS_PER_DAY = _int("X_TRENDS_POSTS_PER_DAY", 240, 0)
        cls.TRENDS_MIN_LIKES = _int("X_TRENDS_MIN_LIKES", 50, 0)
        cls.TRENDS_DAYS = _int("X_TRENDS_DAYS", 7, 1)
        cls.TRENDS_COOLDOWN_HOURS = _float("X_TRENDS_COOLDOWN_HOURS", 12.0)
        return cls
