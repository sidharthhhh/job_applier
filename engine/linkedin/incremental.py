"""
engine/linkedin/incremental.py
Search only what is new since the last run (LINKEDIN_INCREMENTAL, on by default; --rescrape = a full search):
  · date filter per query: the narrowest LinkedIn date filter that still covers everything since that query's last
    finished search (past 24 hours after a daily run, past week after a few days), never wider than your setting
  · post keys: the link and a fingerprint of the opening text identify a post you already saved, so the scraper can
    skip it while scrolling instead of spending one of the query's MAX_POSTS_PER_SEARCH places on it. Most posts
    have no link in LinkedIn's current layout, and their text starts with an age label that changes every minute
    ("15m •" → "16m •"), so the fingerprint leaves out what changes between two sightings of the same post.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta

FILTER_DAYS = {"past-24h": 1, "past-week": 7, "past-2-weeks": 14, "past-month": 30}
FILTER_LABELS = {"past-24h": "past 24 hours", "past-week": "past week", "past-2-weeks": "past 2 weeks",
                 "past-month": "past month"}
# Steps used automatically. past-2-weeks is not among them: it isn't confirmed for LinkedIn's post search.
_STEPS = ("past-24h", "past-week")
# The last search *finished* at completed_at but started a few minutes earlier; post times are approximate.
SAFETY_MARGIN = timedelta(hours=1)
# Posts saved this many days beyond the window are still loaded as "already have" (time zones, approximate dates).
KNOWN_EXTRA_DAYS = 2


def label(date_filter: str) -> str:
    return FILTER_LABELS.get(date_filter, date_filter)


def date_filter_since(last_done: datetime | None, configured: str, now: datetime) -> str:
    """The narrowest date filter covering everything since this query last finished; `configured` when never searched."""
    if last_done is None:
        return configured
    gap = now - last_done + SAFETY_MARGIN
    limit = FILTER_DAYS.get(configured, 7)
    for step in _STEPS:
        if FILTER_DAYS[step] >= limit:
            break                                   # never wider than your own setting
        if gap <= timedelta(days=FILTER_DAYS[step]):
            return step
    return configured


def known_window_days(configured: str) -> int:
    """How far back saved posts can still show up in a search with your date filter."""
    return FILTER_DAYS.get(configured, 7) + KNOWN_EXTRA_DAYS


# What differs between two sightings of one post (seen in 3,300 saved posts): the age label ("15m •", "3h",
# "2d • Edited", "now •", or a date like "Oct 2" on older posts), your connection degree ("• 2nd" → "• 1st"),
# reaction / comment counts (lines with only a number), and zero-width characters.
_AGE_TOKEN = r"(?:now|\d{1,3}\s?(?:mo|yrs?|s|m|h|d|w))"
_EDITED = r"(?:\s*[•·]?\s*edited)?(?:\s*[•·])?"
_AGE_LINE = re.compile(rf"^{_AGE_TOKEN}(?:\s*[•·])?{_EDITED}$", re.I)
_DATE_LINE = re.compile(rf"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{{1,2}}(?:,?\s+\d{{4}})?"
                        rf"(?:\s*[•·])?{_EDITED}$", re.I)
# inline only after a line start, space or bullet: "Jane Doe • 3rd+ 23h •" yes, "raised $5m •" no
_AGE_INLINE = re.compile(rf"(?<![^\s•·]){_AGE_TOKEN}\s*[•·]{_EDITED}", re.I)
_DEGREE = re.compile(r"[•·]\s*(?:1st|2nd|3rd\+?)(?!\w)", re.I)
_COUNTS = r"(?:comments?|reposts?|reactions?|likes?|members|followers)"
_COUNT_LINE = re.compile(rf"^(?:[\d.,]+\s*k?\s*{_COUNTS}?\s*[•·]?\s*)+$", re.I)
_COUNT_INLINE = re.compile(r"(?<![\w.,])[\d.,]+\s*k?\s+(?:members|followers)\b", re.I)      # "Example Jobs Group 64,855 members"


def fingerprint_text(text: str) -> str:
    """The post's text without what changes between sightings; lower case, single spaces."""
    lines = []
    for line in (text or "").replace("\u200b", "").splitlines():
        line = line.strip()
        if not line or _AGE_LINE.match(line) or _DATE_LINE.match(line) or _COUNT_LINE.match(line):
            continue
        line = _COUNT_INLINE.sub(" ", _DEGREE.sub(" ", _AGE_INLINE.sub(" ", line))).strip()
        if line:
            lines.append(line)
    return " ".join(" ".join(lines).lower().split())


def content_hash(text: str) -> str:
    """The fingerprint the database's duplicate check and the scraper both use, over the WHOLE cleaned text.
    The earlier check used the first 250 characters; in LinkedIn's current layout that is mostly the header (name,
    headline, group), so it merged different posts of one template, e.g. one job with two recruiters' emails
    (16 such cases in 6,200 saved posts). On the whole text: none, and nearly every real repeat is still found."""
    sample = fingerprint_text(text)
    return hashlib.sha256(sample.encode("utf-8")).hexdigest() if sample else ""


def dedup_key(post_url: str, text: str) -> str:
    """One key per post within a run: its link, else its fingerprint."""
    if post_url:
        return post_url
    h = content_hash(text)
    return "hash:" + h if h else (text or "")[:100]


def post_keys(post_url: str, text: str) -> list[str]:
    """Keys that identify a post: its link and its text hash (a repost under another link has the same text)."""
    keys = [post_url] if post_url else []
    h = content_hash(text)
    if h:
        keys.append("hash:" + h)
    return keys


def is_known(post_url: str, text: str, known: set[str]) -> bool:
    return any(k in known for k in post_keys(post_url, text))
