"""
personal/wellfound/recency.py
Newest jobs first.

WF_SORT=latest (the default) applies to the newest jobs first, so the per-run apply limit goes to the jobs
posted most recently. WF_SORT=relevance keeps the old order: the order jobs were saved in, oldest first.

Wellfound's role pages have no "newest first" option, so the scraper reads the same pages as before (the first
3 of each role) and the order is set here. Each listing's liveStartAt (when it went live, in Unix seconds) is
saved as posted_at. A job without one counts as posted when it was saved (it can't be newer than that), so it
is ordered among the dated jobs instead of waiting behind all of them. A job saved before posted_at existed
gets it the next time a scrape sees it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from engine.core import recency as _core

_EARLIEST = datetime(2010, 1, 1, tzinfo=UTC)        # older than Wellfound (AngelList Talent): not a real date
_NUMBER = re.compile(r"\d+(?:\.\d+)?", re.ASCII)


def live_start(value: object, now: datetime | None = None) -> datetime | None:
    """Wellfound's liveStartAt → a UTC datetime. Unix seconds (milliseconds and ISO text also read); None if unusable."""
    when: datetime | None = None
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, int | float) or (isinstance(value, str) and _NUMBER.fullmatch(value.strip())):
            stamp = float(value)
            if stamp > 1e12:                            # milliseconds
                stamp /= 1000
            when = datetime.fromtimestamp(stamp, UTC)
        elif isinstance(value, str) and value.strip():
            when = _core.aware(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
    except (OverflowError, OSError, ValueError):
        return None
    now = _core.aware(now) if now else datetime.now(UTC)
    if when is None or when < _EARLIEST or when > now + timedelta(days=1):
        return None
    return when


def posted_at(job: dict) -> datetime | None:
    """When Wellfound says the job went live (None when it didn't say)."""
    value = job.get("posted_at")
    return _core.aware(value) if isinstance(value, datetime) else None


def _order_time(job: dict) -> datetime | None:
    """posted_at, else when the job was saved: a job can't be posted after it was saved."""
    saved = job.get("scraped_at")
    return posted_at(job) or (_core.aware(saved) if isinstance(saved, datetime) else None)


def newest_first(jobs: list[dict]) -> list[dict]:
    """Newest first (an undated job by its save time); jobs with neither keep their order at the end."""
    return _core.newest_first(jobs, _order_time)


def ago(job: dict, now: datetime | None = None) -> str:
    """'posted 3 days ago' for logs, from Wellfound's own date only ('' when unknown)."""
    return _core.ago(posted_at(job), now)
