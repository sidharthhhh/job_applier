"""
engine/trends/config.py
Tech Trends settings (root .env < profile.env < shell). Every setting has a working default: nothing is required.

  TRENDS_DAYS=14                     how far back "trending" looks
  TRENDS_SOURCES=hn,github,devto,lobsters,news
  TRENDS_FEEDS=name|https://…/feed;… extra RSS/Atom feeds, added to the built-in ones
  TRENDS_SKIP_FEEDS=yourstory,…      built-in feeds to leave out
  TRENDS_TOP=15                      trends shown per section of the report
  TRENDS_HN_MIN_POINTS=100           Hacker News stories below this are left out
  TRENDS_MAX_AGE_DAYS=7              X / LinkedIn / Company Intel use the last run's trends up to this old
  TRENDS_FOR_X=true                  X Radar also searches the top trends
  TRENDS_X_TERMS=6 / TRENDS_X_HASHTAGS=4
  TRENDS_FOR_LINKEDIN=true           LinkedIn also searches "#hiring #<trend>" for the top skill trends
  TRENDS_LINKEDIN_QUERIES=3
  TRENDS_KEEP_DAYS=60                stored items older than this are deleted
"""

from __future__ import annotations

from engine.core.config import Config as BaseConfig

DEFAULT_SOURCES = ("hn", "github", "devto", "lobsters", "news")

# Public RSS/Atom feeds (name, url, what they mostly carry). robots.txt is checked before each read.
DEFAULT_FEEDS: tuple[tuple[str, str, str], ...] = (
    ("techcrunch_startups", "https://techcrunch.com/category/startups/feed/", "startups"),
    ("techcrunch_venture", "https://techcrunch.com/category/venture/feed/", "funding"),
    ("techcrunch_ai", "https://techcrunch.com/category/artificial-intelligence/feed/", "ai_products"),
    ("crunchbase_news", "https://news.crunchbase.com/feed/", "funding"),
    ("the_verge_ai", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "ai_products"),
    ("arstechnica", "https://feeds.arstechnica.com/arstechnica/index", "discoveries"),
    ("inc42", "https://inc42.com/feed/", "startups"),
    ("yourstory", "https://yourstory.com/feed", "startups"),
    ("et_tech", "https://economictimes.indiatimes.com/tech/rssfeeds/13357270.cms", "startups"),
    ("et_economy", "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms", "economy"),
)


def _list(value: str, sep: str = ",") -> list[str]:
    return [v.strip() for v in (value or "").split(sep) if v.strip()]


def _bool(value: str, default: bool) -> bool:
    v = (value or "").strip().lower()
    return default if not v else v not in ("0", "false", "no", "off")


def _int(value: str, default: int, low: int = 0) -> int:
    try:
        return max(low, int(float(value)))
    except (TypeError, ValueError):
        return default


class TrendsConfig:
    DAYS: int = 14
    SOURCES: list[str] = list(DEFAULT_SOURCES)
    FEEDS: list[tuple[str, str, str]] = list(DEFAULT_FEEDS)
    TOP: int = 15
    HN_MIN_POINTS: int = 100
    MAX_AGE_DAYS: int = 7
    FOR_X: bool = True
    X_TERMS: int = 6
    X_HASHTAGS: int = 4
    FOR_LINKEDIN: bool = True
    LINKEDIN_QUERIES: int = 3
    KEEP_DAYS: int = 60
    USER_AGENT: str = "job-applier-tech-trends/1.0 (+https://github.com/sidharthhhh/job_applier)"
    REQUEST_TIMEOUT: int = 20
    DELAY: float = 1.0
    MONGO_URI: str = ""
    MONGO_DB: str = ""
    GITHUB_TOKEN: str = ""

    @classmethod
    def load(cls, profile: str | None = None) -> type[TrendsConfig]:
        """Load the profile (when given and not loaded yet), then read the TRENDS_* settings."""
        if profile and profile != BaseConfig.PROFILE_NAME:
            BaseConfig.load(profile)
        return cls.refresh()

    @classmethod
    def refresh(cls) -> type[TrendsConfig]:
        s = BaseConfig.setting
        cls.DAYS = _int(s("TRENDS_DAYS", "14"), 14, 1)
        cls.SOURCES = [x.lower() for x in _list(s("TRENDS_SOURCES", ",".join(DEFAULT_SOURCES)))
                       if x.lower() in DEFAULT_SOURCES] or list(DEFAULT_SOURCES)
        skip = {x.lower() for x in _list(s("TRENDS_SKIP_FEEDS", ""))}
        feeds = [f for f in DEFAULT_FEEDS if f[0] not in skip]
        for entry in _list(s("TRENDS_FEEDS", ""), ";"):
            name, _, url = entry.partition("|")
            if url.strip().startswith(("http://", "https://")):
                feeds.append((name.strip() or url.strip(), url.strip(), ""))
        cls.FEEDS = feeds
        cls.TOP = _int(s("TRENDS_TOP", "15"), 15, 1)
        cls.GITHUB_TOKEN = s("GITHUB_TOKEN", "")                          # optional, same token Company Intel uses
        cls.HN_MIN_POINTS = _int(s("TRENDS_HN_MIN_POINTS", "100"), 100, 0)
        cls.MAX_AGE_DAYS = _int(s("TRENDS_MAX_AGE_DAYS", "7"), 7, 1)
        cls.FOR_X = _bool(s("TRENDS_FOR_X", ""), True)
        cls.X_TERMS = _int(s("TRENDS_X_TERMS", "6"), 6, 0)
        cls.X_HASHTAGS = _int(s("TRENDS_X_HASHTAGS", "4"), 4, 0)
        cls.FOR_LINKEDIN = _bool(s("TRENDS_FOR_LINKEDIN", ""), True)
        cls.LINKEDIN_QUERIES = _int(s("TRENDS_LINKEDIN_QUERIES", "3"), 3, 0)
        cls.KEEP_DAYS = _int(s("TRENDS_KEEP_DAYS", "60"), 60, 7)
        cls.MONGO_URI = BaseConfig.MONGO_URI
        cls.MONGO_DB = BaseConfig.MONGO_DB
        return cls
