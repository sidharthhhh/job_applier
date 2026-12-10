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

SORT_PARAM = {"latest": "f", "relevance": "r"}      # Naukri's search URL: sort=f (date), sort=r (relevance)
DEFAULT_SORT = "latest"
_ALIASES = {"newest": "latest", "date": "latest", "recent": "latest", "fresh": "latest", "freshness": "latest",
            "relevant": "relevance", "best": "relevance"}

_UNIT_HOURS = (("min", 1 / 60), ("mo", 720.0), ("h", 1.0), ("d", 24.0), ("w", 168.0))   # first matching prefix
_AGO = re.compile(r"(\d+)\s*(\+)?\s*(minutes?|mins?|hours?|hrs?|h|days?|d|weeks?|wks?|w|months?|mos?)\b")


def sort_setting(raw: str | None) -> str:
    """NAUKRI_SORT → latest | relevance. Empty or unknown → latest."""
    value = (raw or "").strip().lower()
    value = _ALIASES.get(value, value)
    return value if value in SORT_PARAM else DEFAULT_SORT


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


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)   # MongoDB hands back naive UTC datetimes


def posted_at(job: dict, now: datetime | None = None) -> datetime | None:
    """When the job was posted: its saved posted_at, else its label counted back from when it was read."""
    if isinstance(job.get("posted_at"), datetime):
        return _aware(job["posted_at"])
    age = posted_age_hours(job.get("posted_date"))
    if age is None:
        return None
    seen = job.get("scraped_at")
    if not isinstance(seen, datetime):
        seen = now or datetime.now(UTC)
    return _aware(seen) - timedelta(hours=age)


def newest_first(jobs: list[dict], now: datetime | None = None) -> list[dict]:
    """Jobs ordered by posting time, newest first; jobs without a usable date keep their order at the end."""
    now = now or datetime.now(UTC)
    dated = [(posted_at(j, now), j) for j in jobs]
    known = sorted(((t, j) for t, j in dated if t is not None), key=lambda tj: tj[0], reverse=True)
    return [j for _, j in known] + [j for t, j in dated if t is None]


def ago(job: dict, now: datetime | None = None) -> str:
    """'posted 3 days ago' for logs ('' when unknown). Counted from now, not from the card's old label."""
    when = posted_at(job, now)
    if when is None:
        return ""
    hours = max(0.0, ((now or datetime.now(UTC)) - when).total_seconds() / 3600)
    if hours < 1:
        return "posted under an hour ago"
    if hours < 24:
        return f"posted {int(hours)} hour{'s' if int(hours) != 1 else ''} ago"
    days = int(hours // 24)
    return f"posted {days} day{'s' if days != 1 else ''} ago"
