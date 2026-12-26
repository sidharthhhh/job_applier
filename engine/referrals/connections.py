"""
engine/referrals/connections.py — read LinkedIn's export of your connections (Connections.csv).

Get it from LinkedIn: Settings → Data privacy → Get a copy of your data → tick only "Connections". The file starts
with a few "Notes:" lines, then the header: First Name, Last Name, URL, Email Address, Company, Position, Connected On
(older exports have no URL column). An email is there only when that person lets connections see it.
Nothing is scraped: this is your own data, read from the file you downloaded.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from pathlib import Path

from engine.referrals.companies import company_key

_DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y")


def _date(text: str) -> str:
    """'12 Jan 2024' → '2024-01-12' ('' when it can't be read)."""
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def person_key(url: str, first: str, last: str, company: str) -> str:
    """One key per person: their LinkedIn profile ("li:<id>"), else name + company."""
    slug = re.search(r"linkedin\.com/in/([^/?#]+)", url or "", re.I)
    if slug:
        return "li:" + slug.group(1).strip().lower()
    name = re.sub(r"\s+", " ", f"{first} {last}").strip().lower()
    return f"name:{name}|{company_key(company)}"


def read_connections(path: str | Path) -> tuple[list[dict], int]:
    """(people, rows skipped) from LinkedIn's Connections.csv. A row without a name or a company is skipped: there
    is nothing to match it with."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines)
                  if "first name" in line.lower() and "company" in line.lower()), None)
    if start is None:
        raise ValueError("this isn't LinkedIn's Connections.csv (no 'First Name … Company' header line)")
    people: list[dict] = []
    skipped = 0
    seen: set[str] = set()
    for row in csv.DictReader(io.StringIO("\n".join(lines[start:]))):
        r = {str(k).strip().lower(): str(v or "").strip() for k, v in row.items() if k}
        first, last = r.get("first name", ""), r.get("last name", "")
        company, title = r.get("company", ""), r.get("position", "")
        if not (first or last) or not company:
            skipped += 1
            continue
        url = r.get("url", "") or r.get("profile url", "")
        key = person_key(url, first, last, company)
        if key in seen:
            continue
        seen.add(key)
        email = r.get("email address", "") or r.get("email", "")
        people.append({"key": key, "first_name": first, "last_name": last, "name": f"{first} {last}".strip(),
                       "url": url, "email": email if "@" in email else "", "company": company, "title": title,
                       "connected_on": _date(r.get("connected on", "")), "degree": "1st",
                       "source": "linkedin export"})
    return people, skipped
