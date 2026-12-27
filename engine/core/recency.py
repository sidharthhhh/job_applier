"""
engine/core/recency.py
Newest jobs first, for any job board: order jobs by when they were posted, and say how long ago that was.

Each board reads its own posting time (Naukri: the card's "3 Days Ago" label; Wellfound: the listing's
liveStartAt) and passes it in. Its *_SORT setting picks latest (the default) or relevance (the board's order).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

SORTS = ("latest", "relevance")
DEFAULT_SORT = "latest"
LATEST_HOURS = 24                   # --latest: only jobs posted in the last day (--latest 2: the last 2 days)
MAX_LATEST_DAYS = 30
_ALIASES = {"newest": "latest", "date": "latest", "recent": "latest", "fresh": "latest", "freshness": "latest",
            "relevant": "relevance", "best": "relevance"}


def sort_setting(raw: str | None) -> str:
    """NAUKRI_SORT / WF_SORT → latest | relevance. Empty or unknown → latest."""
    value = (raw or "").strip().lower()
    value = _ALIASES.get(value, value)
    return value if value in SORTS else DEFAULT_SORT


def aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)   # MongoDB hands back naive UTC datetimes


def latest_days_arg(text: str) -> int:
    """argparse type for --latest DAYS: a whole number of days, 1 to 30."""
    try:
        days = int(str(text).strip())
    except ValueError:
        raise argparse.ArgumentTypeError(f"use a number of days from 1 to {MAX_LATEST_DAYS} (not {text!r})") from None
    if not 1 <= days <= MAX_LATEST_DAYS:
        raise argparse.ArgumentTypeError(f"use a number of days from 1 to {MAX_LATEST_DAYS} (not {days})")
    return days


def latest_days(value) -> int:
    """The --latest value → days: no number (True) = 1, a number = that many, off (None / False / 0) = 0."""
    if value is True:
        return 1
    if not value:
        return 0
    return max(1, min(MAX_LATEST_DAYS, int(value)))


def latest_span(days: int) -> str:
    """'24 hours' for 1 day, else '2 days (48 hours)'."""
    return "24 hours" if days == 1 else f"{days} days ({days * LATEST_HOURS} hours)"


def latest_flag(days: int) -> str:
    return "--latest" if days == 1 else f"--latest {days}"


def as_datetime(value) -> datetime | None:
    """A saved posting time (a datetime, or ISO text like '2026-12-27T10:00:00Z') → aware datetime, else None."""
    if isinstance(value, datetime):
        return aware(value)
    if isinstance(value, str) and value.strip():
        try:
            return aware(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def within_hours(when: datetime | None, hours: float, now: datetime | None = None,
                 keep_unknown: bool = False) -> bool:
    """Posted in the last `hours`? An unknown time → keep_unknown."""
    if when is None:
        return keep_unknown
    now = aware(now) if now else datetime.now(UTC)
    return now - aware(when) <= timedelta(hours=hours)


def newest_first(jobs: list[dict], posted: Callable[[dict], datetime | None]) -> list[dict]:
    """Jobs ordered by posted(job), newest first; jobs without a date keep their order at the end."""
    dated = [(posted(j), j) for j in jobs]
    known = sorted(((t, j) for t, j in dated if t is not None), key=lambda tj: tj[0], reverse=True)
    return [j for _, j in known] + [j for t, j in dated if t is None]


def ago(when: datetime | None, now: datetime | None = None) -> str:
    """'posted 3 days ago' for logs ('' when unknown)."""
    if when is None:
        return ""
    now = aware(now) if now else datetime.now(UTC)
    hours = max(0.0, (now - aware(when)).total_seconds() / 3600)
    if hours < 1:
        return "posted under an hour ago"
    if hours < 24:
        return f"posted {int(hours)} hour{'s' if int(hours) != 1 else ''} ago"
    days = int(hours // 24)
    return f"posted {days} day{'s' if days != 1 else ''} ago"
