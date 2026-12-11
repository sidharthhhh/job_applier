"""
engine/core/recency.py
Newest jobs first, for any job board: order jobs by when they were posted, and say how long ago that was.

Each board reads its own posting time (Naukri: the card's "3 Days Ago" label; Wellfound: the listing's
liveStartAt) and passes it in. Its *_SORT setting picks latest (the default) or relevance (the board's order).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

SORTS = ("latest", "relevance")
DEFAULT_SORT = "latest"
_ALIASES = {"newest": "latest", "date": "latest", "recent": "latest", "fresh": "latest", "freshness": "latest",
            "relevant": "relevance", "best": "relevance"}


def sort_setting(raw: str | None) -> str:
    """NAUKRI_SORT / WF_SORT → latest | relevance. Empty or unknown → latest."""
    value = (raw or "").strip().lower()
    value = _ALIASES.get(value, value)
    return value if value in SORTS else DEFAULT_SORT


def aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)   # MongoDB hands back naive UTC datetimes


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
