"""
engine/referrals/contacts.py — the people you list yourself: ex-colleagues, college alumni, friends. LinkedIn doesn't
mark these ties, and some of them aren't LinkedIn connections at all.

One person per line in profiles/<you>/contacts.txt (never committed; read again on every --referrals run, so
editing the file is enough):

    # name | company | how you know them | job title (optional) | LinkedIn link or email (optional)
    Priya Sharma | Razorpay | colleague, Infosys | Senior SRE | https://www.linkedin.com/in/priya-sharma
    Amit Jain | Zeta | alumni, NIT Kurukshetra

"How you know them" starts with colleague, alumni or friend (anything else counts as someone you know), and what
follows it is said in the message ("we worked together at Infosys"). A .csv with a header row (name, company, how,
title, link) works too.

2nd-degree (someone LinkedIn shows you share a connection with): "via" and that mutual connection's name or
LinkedIn link. The message then goes to the mutual connection, asking for an intro:

    Ravi Kumar | Razorpay | via Priya Sharma | Senior SRE | https://www.linkedin.com/in/ravi-kumar
"""

from __future__ import annotations

import csv
import os
import re
from pathlib import Path

from engine.referrals.companies import company_key
from engine.referrals.connections import person_key

_RELATIONS = {"colleague": "colleague", "colleagues": "colleague", "ex-colleague": "colleague",
              "excolleague": "colleague", "coworker": "colleague", "co-worker": "colleague", "teammate": "colleague",
              "ex-teammate": "colleague", "worked": "colleague",
              "alumni": "alumni", "alumnus": "alumni", "alumna": "alumni", "alum": "alumni", "batchmate": "alumni",
              "classmate": "alumni", "college": "alumni", "school": "alumni", "university": "alumni",
              "friend": "friend", "friends": "friend",
              "via": "2nd", "2nd": "2nd", "2nd-degree": "2nd", "second": "2nd", "mutual": "2nd"}
_LEADING = re.compile(r"^(?:[\s,:;\-–]+|(?:at|from|of|with|in|together|via|degree|through)\b\s*)+", re.I)


def contacts_path(config) -> str:
    """REFERRAL_CONTACTS_FILE, else profiles/<you>/contacts.txt (or contacts.csv when only that exists)."""
    from engine.core.config import PROFILES_DIR

    chosen = str(config.setting("REFERRAL_CONTACTS_FILE", "") or "").strip()
    if chosen:
        return os.path.expanduser(chosen)
    folder = os.path.join(PROFILES_DIR, config.PROFILE_NAME or "default")
    txt, csv_path = os.path.join(folder, "contacts.txt"), os.path.join(folder, "contacts.csv")
    return csv_path if not os.path.exists(txt) and os.path.exists(csv_path) else txt


def relation(text: str) -> tuple[str, str]:
    """'colleague, Infosys' → ('colleague', 'Infosys'); 'via Priya Sharma' → ('2nd', 'Priya Sharma');
    'met at KubeCon' → ('known', 'met at KubeCon')."""
    text = " ".join(str(text or "").split())
    first = re.match(r"([\w\-]+)(.*)$", text)
    kind = _RELATIONS.get(first.group(1).lower(), "") if first else ""
    if not kind:
        return "known", text[:80]
    return kind, _LEADING.sub("", first.group(2) if first else "").strip()[:120 if kind == "2nd" else 80]


def _person(name: str, company: str, how: str, title: str, link: str) -> dict | None:
    name, company = " ".join(name.split()), " ".join(company.split())
    if not name or not company:
        return None
    parts = name.split()
    first, last = parts[0], " ".join(parts[1:])
    link = link.strip()
    email = link if re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", link) else ""
    url = link if re.match(r"https?://", link, re.I) else ""
    if not url and re.match(r"(?:www\.)?linkedin\.com/in/", link, re.I):
        url = "https://" + link
    kind, detail = relation(how)
    return {"key": person_key(url, first, last, company), "first_name": first, "last_name": last, "name": name,
            "url": url, "email": email, "company": company, "company_key": company_key(company),
            "title": " ".join(title.split())[:120], "ties": [{"kind": kind, "detail": detail}], "source": "your list"}


def read_contacts(path: str | Path) -> tuple[list[dict], list[str]]:
    """(people, problems) from your list; ([], []) when there's no file. A line needs at least a name and a
    company."""
    path = Path(path)
    if not path.is_file():
        return [], []
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    people: list[dict] = []
    problems: list[str] = []
    if path.suffix.lower() == ".csv":
        for n, row in enumerate(csv.DictReader(text.splitlines()), start=2):
            r = {str(k).strip().lower(): str(v or "").strip() for k, v in row.items() if k}
            name = r.get("name") or f"{r.get('first name', '')} {r.get('last name', '')}".strip()
            p = _person(name, r.get("company", ""), r.get("how") or r.get("relation") or r.get("how you know them", ""),
                        r.get("title") or r.get("position", ""),
                        r.get("link") or r.get("url") or r.get("linkedin") or r.get("email", ""))
            if p:
                people.append(p)
            elif any(r.values()):
                problems.append(f"row {n}: needs a name and a company")
        return people, problems
    for n, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cells = [c.strip() for c in line.split("|")] + [""] * 5
        p = _person(*cells[:5])
        if p:
            people.append(p)
        else:
            problems.append(f"line {n}: needs at least 'name | company'")
    return people, problems
