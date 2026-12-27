"""
personal/naukri/recency.py
Newest jobs first.

NAUKRI_SORT=latest (the default) searches Naukri sorted by date and applies to the newest jobs first, so the
daily apply quota goes to the jobs posted most recently. NAUKRI_SORT=relevance keeps Naukri's own ranking and
applies in the order jobs were saved (the old behaviour).

When a job was posted comes from its card label ("Just Now", "Few Hours Ago", "3 Days Ago", "30+ Days Ago"),
counted back from when the card was read, so a job saved days ago still sorts correctly.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from engine.core import recency as _core
from engine.core.recency import DEFAULT_SORT, LATEST_HOURS, sort_setting

NAUKRI_JOB_AGES = (1, 3, 7, 15, 30)                  # the "posted within" choices Naukri's search offers (days)

__all__ = ["DEFAULT_SORT", "LATEST_HOURS", "NAUKRI_JOB_AGES", "SORT_PARAM", "ago", "job_age_for", "newest_first",
           "posted_age_hours", "posted_at", "posted_within", "sort_setting"]

SORT_PARAM = {"latest": "f", "relevance": "r"}      # Naukri's search URL: sort=f (date), sort=r (relevance)

_UNIT_HOURS = (("min", 1 / 60), ("mo", 720.0), ("h", 1.0), ("d", 24.0), ("w", 168.0))   # first matching prefix
_AGO = re.compile(r"(\d+)\s*(\+)?\s*(minutes?|mins?|hours?|hrs?|h|days?|d|weeks?|wks?|w|months?|mos?)\b")


def posted_age_hours(label: str | None) -> float | None:
    """Naukri's "posted" label → hours since posting (None when the label says nothing usable)."""
    t = re.sub(r"\s+", " ", (label or "").strip().lower())
    t = re.sub(r"\ban? (hour|day|week|month)\b", r"1 \1", t)          # "an hour ago", "a day ago"
    if not t:
        return None
    if "just now" in t or re.search(r"\bfew (?:seconds|minutes)\b", t):
        return 0.0
    if "few hours" in t:
        return 3.0
    if "today" in t:
        return 12.0
    if "yesterday" in t:
        return 24.0
    m = _AGO.search(t)
    if not m:
        return None
    unit = m.group(3)
    per = next(h for prefix, h in _UNIT_HOURS if unit.startswith(prefix))
    return int(m.group(1)) * per + (1.0 if m.group(2) else 0.0)     # "30+ days" is older than "30 days"


def posted_at(job: dict, now: datetime | None = None) -> datetime | None:
    """When the job was posted: its saved posted_at, else its label counted back from when it was read."""
    if isinstance(job.get("posted_at"), datetime):
        return _core.aware(job["posted_at"])
    age = posted_age_hours(job.get("posted_date"))
    if age is None:
        return None
    seen = job.get("scraped_at")
    if not isinstance(seen, datetime):
        seen = now or datetime.now(UTC)
    return _core.aware(seen) - timedelta(hours=age)


def job_age_for(days: int) -> int:
    """Naukri's smallest "posted within" choice that covers `days` (2 → 3); each card's label then keeps the exact
    window."""
    return next((a for a in NAUKRI_JOB_AGES if a >= days), NAUKRI_JOB_AGES[-1])


def posted_within(job: dict, hours: float = LATEST_HOURS, now: datetime | None = None,
                  keep_unknown: bool = False) -> bool:
    """--latest: was the job posted in the last `hours`? A job with no readable posting time → keep_unknown."""
    return _core.within_hours(posted_at(job, now), hours, now, keep_unknown)


def newest_first(jobs: list[dict], now: datetime | None = None) -> list[dict]:
    """Jobs ordered by posting time, newest first; jobs without a usable date keep their order at the end."""
    now = now or datetime.now(UTC)
    return _core.newest_first(jobs, lambda j: posted_at(j, now))


def ago(job: dict, now: datetime | None = None) -> str:
    """'posted 3 days ago' for logs ('' when unknown). Counted from now, not from the card's old label."""
    return _core.ago(posted_at(job, now), now)
