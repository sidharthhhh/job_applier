"""
engine/referrals/companies.py — is the company on a job opening the one your contact works at?

Names are written many ways: Naukri's "IG Infotech India Pvt Ltd" is your contact's "IG Group", and "Accenture
Solutions Pvt Ltd" is "Accenture". A name's key drops legal words (Pvt, Ltd, Inc…) and, after its first word,
generic ones (India, Technologies, Solutions…): company_key("Accenture Solutions Pvt Ltd") → "accenture", while
"Tech Mahindra" stays "tech mahindra". An acronym in brackets
("… (TIAA)") and the company's own website name ("razorpay.com") count too. Only equal keys match: a near miss is
listed for you, never guessed. Tell it two names are one company in profiles/<you>/company_aliases.txt:

    IG Infotech India Pvt Ltd = IG Group
    Embitel Technologies = diconium
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

_LEGAL = {"pvt", "private", "ltd", "limited", "llp", "llc", "inc", "incorporated", "corp", "corporation", "co",
          "company", "plc", "gmbh", "ag", "sa", "bv", "pte", "pty", "sdn", "bhd", "kk", "srl", "spa", "ab", "oy", "as"}
_FILLER = {"the", "and", "of"}                     # always dropped
# dropped after a name's first word ("Tech Mahindra" keeps "tech"); "consultancy" and "digital" aren't, or
# Tata Consultancy Services, Tata Digital and Tata Technologies would all be "tata"
_GENERIC = {"india", "indian", "technologies", "technology", "tech", "solutions", "solution", "software", "services",
            "service", "systems", "system", "global", "group", "labs", "lab", "infotech", "enterprises", "enterprise",
            "international", "ventures", "holdings", "worldwide", "it"}
# well-known names written several ways (yours go in profiles/<you>/company_aliases.txt)
BUILT_IN_ALIASES = [("TCS", "Tata Consultancy Services"), ("HCLTech", "HCL Technologies"), ("HCL", "HCL Technologies"),
                    ("LTIMindtree", "LTI Mindtree"), ("LTI", "LTIMindtree"), ("Mindtree", "LTIMindtree"),
                    ("JPMorgan Chase Bank", "JPMorgan Chase"),
                    ("J.P. Morgan", "JPMorgan Chase"), ("JP Morgan", "JPMorgan Chase"), ("JPMorganChase", "JPMorgan Chase"),
                    ("Amazon Web Services", "Amazon"), ("AWS", "Amazon"), ("Google Cloud", "Google"),
                    ("Microsoft India", "Microsoft"), ("Meta Platforms", "Meta"), ("Facebook", "Meta")]
# companies people put on LinkedIn when they have none: never a match for an opening
_NOT_A_COMPANY = {"self employed", "self-employed", "freelance", "freelancer", "stealth", "stealth startup",
                  "unemployed", "student", "looking for opportunities", "open to work", "none", "na", "n/a",
                  "confidential", "leading client", "leading company", "mnc"}


def plain_name(name: str) -> str:
    """The name as written, without legal words: 'IG Infotech India Pvt Ltd' → 'IG Infotech India'."""
    words = re.sub(r"\([^)]*\)", " ", str(name or "")).replace(".", " ").split()
    return " ".join(w for w in words if re.sub(r"[^a-z0-9]", "", w.lower()) not in _LEGAL).strip(" ,&-")


def _words(name: str) -> list[str]:
    text = re.sub(r"\([^)]*\)", " ", str(name or "").lower()).replace("&", " and ")
    return [w for w in re.findall(r"[a-z0-9]+", text) if w not in _LEGAL]


def company_key(name: str) -> str:
    """'Accenture Solutions Pvt Ltd' → 'accenture'; 'IG Infotech India Pvt Ltd' → 'ig'; 'Tech Mahindra' →
    'tech mahindra' ('' for no company)."""
    if str(name or "").strip().lower() in _NOT_A_COMPANY:
        return ""
    words = [w for w in _words(name) if w not in _FILLER]
    return " ".join(words[:1] + [w for w in words[1:] if w not in _GENERIC])


def _acronyms(name: str) -> list[str]:
    """'Teachers Insurance and Annuity Association of America (TIAA)' → ['tiaa']."""
    return [company_key(m) for m in re.findall(r"\(([^)]{2,40})\)", str(name or "")) if company_key(m)]


def read_aliases(path: str | Path) -> list[tuple[str, str]]:
    """Pairs of names that are one company, from 'Name = Other name' lines (# starts a comment)."""
    p = Path(path)
    if not p.is_file():
        return []
    pairs = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.split("#", 1)[0].strip()
        parts = [x.strip() for x in re.split(r"=>|=", line) if x.strip()]
        if len(parts) >= 2:
            pairs += [(parts[0], other) for other in parts[1:]]
    return pairs


class CompanyMatcher:
    """Company keys, with the names you said are one company joined together."""

    def __init__(self, aliases: list[tuple[str, str]] | None = None):
        self._parent: dict[str, str] = {}
        for a, b in BUILT_IN_ALIASES + list(aliases or []):
            ka, kb = company_key(a), company_key(b)
            if ka and kb and self.canon(ka) != self.canon(kb):
                self._parent[self.canon(ka)] = self.canon(kb)

    def canon(self, key: str) -> str:
        seen = set()
        while key in self._parent and key not in seen:
            seen.add(key)
            key = self._parent[key]
        return key

    def keys(self, name: str, extra: tuple[str, ...] = ()) -> set[str]:
        """Every key a company is known by: its name, an acronym in brackets, and `extra` names (its website's)."""
        out = {company_key(name), *_acronyms(name), *(company_key(e) for e in extra)}
        return {self.canon(k) for k in out if k}


def site_name(url_or_domain: str) -> str:
    """'https://careers.razorpay.com/jobs/1' or 'razorpay.com' → 'razorpay' (the website's own name)."""
    from engine.atsapply.inbox import base_domain

    host = re.sub(r"^[a-z]+://", "", str(url_or_domain or "").lower()).split("/")[0].split(":")[0]
    return base_domain(host).split(".")[0] if host else ""


def near_misses(keys: set[str], known: list[str], limit: int = 2) -> list[str]:
    """People's company keys that look like one of `keys` without being equal (for you to check): same first
    word, or a close spelling."""
    out: list[str] = []
    for key in keys:
        first = key.split()[0] if key else ""
        compact = key.replace(" ", "")
        same_start = [k for k in known if k != key and first and len(first) >= 3
                      and (k.split()[0] == first or (len(compact) >= 3 and k.replace(" ", "").startswith(compact))
                           or (len(k) >= 3 and compact.startswith(k.replace(" ", ""))))]
        close = difflib.get_close_matches(key, known, n=limit, cutoff=0.85)
        out += [k for k in same_start[:limit] + close if k != key and k not in out]
    return out[:limit * 2]
