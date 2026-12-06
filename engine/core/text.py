"""
engine/core/text.py
Small text helpers shared by the job sources (Wellfound pages, remote job boards).
"""

import re

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")


def extract_emails(text: str) -> list[str]:
    """Email addresses found in text (each once, in no particular order)."""
    return list(set(_EMAIL_RE.findall(text)))


def parse_experience(text: str) -> tuple[int, int]:
    """(min, max) years of experience a job asks for; (0, 99) when it doesn't say."""
    text = text.lower()
    m = re.search(r'(\d+)\s*[-–to]+\s*(\d+)\s*years?', text)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r'(\d+)\+\s*years?', text)
    if m:
        return int(m.group(1)), int(m.group(1)) + 3
    m = re.search(r'(\d+)\s*years?\s*of\s*exp', text)
    if m:
        y = int(m.group(1))
        return y, y
    return 0, 99
