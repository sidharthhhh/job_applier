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

    @classmethod
    def load(cls) -> type[XConfig]:
        cls.MAX_SEARCHES_PER_RUN = _int("X_MAX_SEARCHES_PER_RUN", 10, 1)
        cls.MAX_POSTS_PER_DAY = _int("X_MAX_POSTS_PER_DAY", 150, 0)
        cls.POSTS_PER_SEARCH = _int("X_POSTS_PER_SEARCH", 25, 1)
        cls.PEOPLE_PER_SEARCH = _int("X_PEOPLE_PER_SEARCH", 20, 1)
        cls.QUERY_COOLDOWN_HOURS = _float("X_QUERY_COOLDOWN_HOURS", 12.0)
        cls.RESCRAPE_MAX_POSTS = _int("X_RESCRAPE_MAX_POSTS", 10, 1)
        cls.STOP_AFTER_KNOWN = _int("X_STOP_AFTER_KNOWN", 3, 1)
        cls.DELAY_MIN = _float("X_DELAY_MIN", 3.0)
        cls.DELAY_MAX = max(cls.DELAY_MIN, _float("X_DELAY_MAX", 8.0))
        cls.HEADLESS = BaseConfig.setting("X_HEADLESS", "false").lower() in ("true", "1", "yes")
        return cls
