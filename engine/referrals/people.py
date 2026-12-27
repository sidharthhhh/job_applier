"""
engine/referrals/people.py — what a job title says about someone (how senior, by rules only: no AI), and one entry
per person from every source (merge_people).

    seniority("Sr. Site Reliability Engineer")  → "senior"
    seniority("Engineering Manager - Platform") → "manager"
    split_headline("Senior SRE at Razorpay | K8s") → ("Senior SRE", "Razorpay")

Sources, most trusted first: your LinkedIn export, your own list (contacts.py), hiring-post authors
(hiring_posts.py), your GitHub network (github.py). Each person carries `ties`: how you know them
({"kind": "1st" | "colleague" | "alumni" | "friend" | "known" | "hiring_post" | "github_mutual" | "github", ...}).
"""

from __future__ import annotations

import re

LEVELS = ("exec", "manager", "lead", "senior", "mid", "junior")
LEVEL_NAMES = {"exec": "director or above", "manager": "manager", "lead": "lead / staff", "senior": "senior",
               "mid": "mid-level", "junior": "junior"}

_EXEC = re.compile(r"\b(?:chief|c[teoif]o|vp|svp|evp|avp|vice[\s-]president|director|president|founder|co-?founder|"
                   r"managing partner|general manager)\b", re.I)
_MANAGER = re.compile(r"\b(?:manager|mgr|head)\b", re.I)
_LEAD = re.compile(r"\b(?:lead|leader|staff|principal|architect|distinguished|fellow)\b", re.I)
_SENIOR = re.compile(r"\b(?:senior|sr|iii|iv|sde[\s-]?(?:3|iii|iv)|l[5-7]|e[5-7])\b", re.I)
_JUNIOR = re.compile(r"\b(?:junior|jr|intern|internship|trainee|graduate|fresher|apprentice|entry[\s-]level|"
                     r"associate (?:software|engineer|developer|consultant|cloud|devops))\b", re.I)


def seniority(title: str) -> str:
    """exec | manager | lead | senior | mid | junior, from the words of a job title (mid when it says nothing)."""
    t = re.sub(r"[._/|,()]+", " ", str(title or ""))
    for level, pattern in (("exec", _EXEC), ("manager", _MANAGER), ("lead", _LEAD), ("senior", _SENIOR),
                           ("junior", _JUNIOR)):
        if pattern.search(t):
            return level
    return "mid"


def first_name(person: dict) -> str:
    name = str(person.get("first_name") or person.get("name") or "").strip()
    name = re.sub(r"^(?:dr|mr|mrs|ms|er|prof)\.?\s+", "", name, flags=re.I)
    return name.split()[0] if name else "there"


def split_headline(text: str) -> tuple[str, str]:
    """(job title, company) from a headline or bio: 'Senior SRE at Razorpay | K8s' → ('Senior SRE', 'Razorpay'),
    'DevOps @razorpay. Ex-Zeta' → ('DevOps', 'razorpay'); no 'at' / '@' → (the first part, '')."""
    text = re.sub(r"\S+@\S+|https?://\S+|www\.\S+", " ", str(text or ""))     # never an email or a link
    first = re.sub(r"\s+(?:at|@)\s*$", "", re.split(r"\s*[|•·]\s*|\n", text.strip())[0].strip())
    m = re.match(r"^(.*?)(?:\s+at\s+|\s*@\s*)(.+)$", first, re.I)
    if not m:
        return first[:120], ""
    company = re.split(r"[.,;(]|\s[-–]\s|\s+and\s+", m.group(2))[0]
    return m.group(1).strip(" ,-–")[:120], company.strip(" @")[:80]


def person_ties(person: dict) -> list[dict]:
    """How you know someone; a person saved before ties existed is a LinkedIn connection."""
    ties = [t for t in person.get("ties") or [] if isinstance(t, dict) and t.get("kind")]
    return ties or [{"kind": str(person.get("degree") or "1st"), "since": str(person.get("connected_on") or "")[:4]}]


_SOURCE_ORDER = {"linkedin export": 0, "your list": 1, "hiring post": 2, "github": 3, "linkedin search": 4}


def _li_key(key: str) -> str:
    """A LinkedIn search's key ("lis:<slug>") joins like the export's ("li:<slug>")."""
    return "li:" + key[4:] if key.startswith("lis:") else key


def _full_name(p: dict) -> str:
    return " ".join(re.sub(r"[^a-z\s]", " ", str(p.get("name") or "").lower()).split())


def merge_people(people: list[dict]) -> list[dict]:
    """One entry per person and company, from every source. Joined by LinkedIn profile link; an entry without one
    (your list, GitHub) joins the one person with the same full name at the same company (two such people: none).
    The most trusted source's name, title and link win; every tie and every key is kept (`keys`)."""
    ordered = sorted(people, key=lambda p: (not _li_key(str(p.get("key", ""))).startswith("li:"),
                                            _SOURCE_ORDER.get(str(p.get("source") or "linkedin export"), 9)))
    groups: dict[tuple[str, str], list[dict]] = {}
    by_name: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for p in ordered:
        ck = str(p.get("company_key") or "")
        key = _li_key(str(p.get("key") or ""))
        gid = (key, ck)
        named = (_full_name(p), ck)
        if not key.startswith("li:") and gid not in groups and named[0] and len(by_name.get(named, ())) == 1:
            gid = next(iter(by_name[named]))
        groups.setdefault(gid, []).append(p)
        if named[0]:
            by_name.setdefault(named, set()).add(gid)
    return [_combine(g) for g in groups.values()]


def _combine(group: list[dict]) -> dict:
    out = dict(group[0])
    ties: list[dict] = []
    for p in group:
        for tie in person_ties(p):
            if all(t["kind"] != tie["kind"] for t in ties):
                ties.append(tie)
        for field in ("title", "url", "email", "first_name", "last_name", "connected_on", "post_job_title"):
            if not out.get(field) and p.get(field):
                out[field] = p[field]
        if p.get("source") == "github" and p.get("url"):
            out["github"] = p["url"]
    out["ties"] = ties
    out["emails"] = list(dict.fromkeys(str(p["email"]).lower() for p in group if p.get("email")))
    keys = [str(p.get("key")) for p in group if p.get("key")]
    # and by name at the company, as an entry without a link is keyed: an ask stays theirs when a link is added later
    keys += [f"name:{' '.join(str(p.get('name') or '').lower().split())}|{p.get('company_key') or ''}"
             for p in group if str(p.get("name") or "").strip()]
    out["keys"] = list(dict.fromkeys(keys))
    out["key"] = next((k for k in out["keys"] if k.startswith("li:")), out["keys"][0] if out["keys"] else "")
    out["sources"] = list(dict.fromkeys(str(p.get("source") or "linkedin export") for p in group))
    return out


_CAN_MESSAGE = {"1st", "colleague", "friend", "known", "alumni"}     # ties you can write to directly


def resolve_mutuals(people: list[dict]) -> list[str]:
    """For each 2nd-degree person (your list: "via <name or LinkedIn link>"), find that mutual connection among the
    people you can write to: by LinkedIn link, else by full name when only one person has it. Sets person["via"]
    (whom the intro ask goes to) and the tie's via_name / via_found. A 2nd-degree person with no mutual named at all
    gets no "via" and isn't asked. Returns warnings to show."""
    by_li: dict[str, dict] = {}
    by_name: dict[str, dict[str, dict]] = {}
    for p in people:
        if {t.get("kind") for t in person_ties(p)} & _CAN_MESSAGE:
            for k in p.get("keys") or [p.get("key", "")]:
                if str(k).startswith("li:"):
                    by_li[str(k)] = p
            if _full_name(p):
                by_name.setdefault(_full_name(p), {})[str(p.get("key"))] = p
    warnings = []
    for p in people:
        tie = next((t for t in person_ties(p) if t.get("kind") == "2nd"), None)
        if tie is None:
            continue
        ref = str(tie.get("detail") or "").strip()
        slug = re.search(r"linkedin\.com/in/([^/?#\s]+)", ref, re.I)
        found = by_li.get("li:" + slug.group(1).lower()) if slug else None
        if found is None and not slug:
            same = by_name.get(_full_name({"name": ref}), {})
            found = next(iter(same.values())) if len(same) == 1 else None
        if found is not None:
            p["via"] = {"name": found.get("name", ""), "first_name": found.get("first_name", ""),
                        "url": found.get("url", ""), "email": found.get("email", ""),
                        "keys": found.get("keys") or [found.get("key")], "found": True}
        elif ref:
            p["via"] = {"name": "" if slug else ref, "first_name": "", "url": ref if slug else "", "email": "",
                        "keys": [f"via:{ref.lower()}"], "found": False}
            warnings.append(f"{p.get('name')}: the mutual connection '{ref}' isn't among your saved connections "
                            "(the ask is still drafted to them)")
        else:
            warnings.append(f"{p.get('name')}: 2nd-degree but no mutual connection named after 'via': not asked")
        tie["via_name"] = p.get("via", {}).get("name") or ref
        tie["via_found"] = found is not None
    return warnings
