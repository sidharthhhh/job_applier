"""
engine/research/extractors.py
Pure HTML/text extractors (no network): emails, social links, JSON-LD organization data,
founder mentions, careers / ATS links and funding mentions. Fully unit-testable.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

# ── Emails ──────────────────────────────────────────────────
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}\b")
MAILTO_RE = re.compile(r'href=["\']mailto:([^"\'?#]+)', re.I)
# Common anti-spam spellings: "jobs [at] acme [dot] com"
OBFUSCATED_RE = re.compile(
    r"\b([A-Za-z0-9._%+\-]{1,64})\s*[\[\(\{]\s*at\s*[\]\)\}]\s*([A-Za-z0-9\-]{1,63})\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*([A-Za-z]{2,24})\b",
    re.I,
)
_BAD_EMAIL_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".ico")
_BAD_EMAIL_DOMAINS = ("example.com", "domain.com", "email.com", "yourcompany.com", "sentry.io", "sentry-next.wixpress.com",
                      "wixpress.com", "godaddy.com", "w3.org", "schema.org")
_NOISE_LOCALPARTS = ("noreply", "no-reply", "donotreply", "do-not-reply", "example", "user", "name", "email", "you", "your")
ROLE_LOCALPARTS = ("careers", "career", "jobs", "job", "hiring", "recruiting", "recruitment", "talent", "hr", "people",
                   "hello", "hi", "hey", "contact", "info", "team", "founders", "founder", "ceo", "press", "sales",
                   "support", "partnerships", "business", "admin", "office", "general")


# Leftovers of escaped characters glued to an address: ">sales@…" → "u003esales@…"
_ESCAPE_PREFIX = re.compile(r"^(?:u00[0-9a-f]{2}|x3[ce]|%3[ce])+", re.I)


def _clean_email(raw: str) -> str | None:
    e = html_lib.unescape(raw).strip().strip(".,;:()[]<>\"'").lower()
    e = _ESCAPE_PREFIX.sub("", e)
    if not EMAIL_RE.fullmatch(e):
        return None
    local, _, domain = e.partition("@")
    if e.endswith(_BAD_EMAIL_SUFFIX) or any(domain == d or domain.endswith("." + d) for d in _BAD_EMAIL_DOMAINS):
        return None
    if domain.split(".")[0] in ("example", "test", "sample") or ".example." in f".{domain}.":
        return None
    if local in _NOISE_LOCALPARTS or re.fullmatch(r"[0-9a-f]{16,}", local):  # tracking hashes
        return None
    return e


def extract_emails(html: str) -> list[str]:
    """Publicly displayed emails only (mailto links, plain text, common [at]/[dot] obfuscation)."""
    found: list[str] = []
    candidates = MAILTO_RE.findall(html) + EMAIL_RE.findall(html)
    candidates += [f"{a}@{b}.{c}" for a, b, c in OBFUSCATED_RE.findall(html)]
    for raw in candidates:
        e = _clean_email(raw)
        if e and e not in found:
            found.append(e)
    return found


def classify_email(email: str, company_domain: str) -> str:
    """'role' (careers@, hello@…), 'personal' (on the company domain) or 'external' (other domain)."""
    local, _, domain = email.partition("@")
    base = company_domain.lower().removeprefix("www.")
    if not (domain == base or domain.endswith("." + base) or base.endswith("." + domain)):
        return "external"
    return "role" if local.split("+")[0] in ROLE_LOCALPARTS else "personal"


# ── Social links ────────────────────────────────────────────
SOCIAL_PATTERNS = {
    "linkedin": re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(?:company|school|showcase)/[A-Za-z0-9\-_%.]+", re.I),
    "x": re.compile(r"https?://(?:www\.)?(?:twitter|x)\.com/(?!intent|share|home|hashtag|search|i/)[A-Za-z0-9_]{1,15}\b", re.I),
    "github": re.compile(r"https?://(?:www\.)?github\.com/(?!features|about|pricing|login|sponsors|topics)[A-Za-z0-9\-]{1,39}\b", re.I),
    "instagram": re.compile(r"https?://(?:www\.)?instagram\.com/(?!p/|reel/|explore)[A-Za-z0-9_.]{1,30}\b", re.I),
    "youtube": re.compile(r"https?://(?:www\.)?youtube\.com/(?:@|c/|channel/|user/)[A-Za-z0-9_\-.]+", re.I),
    "facebook": re.compile(r"https?://(?:www\.)?facebook\.com/(?!sharer|share|dialog|tr\b)[A-Za-z0-9.\-]{2,}\b", re.I),
    "crunchbase": re.compile(r"https?://(?:www\.)?crunchbase\.com/organization/[A-Za-z0-9\-]+", re.I),
    "wellfound": re.compile(r"https?://(?:www\.)?(?:wellfound|angel)\.co/company/[A-Za-z0-9\-]+", re.I),
}
PERSON_LINKEDIN_RE = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+/?", re.I)
PERSON_X_RE = re.compile(r"https?://(?:www\.)?(?:twitter|x)\.com/[A-Za-z0-9_]{1,15}\b", re.I)


def extract_socials(html: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, pat in SOCIAL_PATTERNS.items():
        m = pat.search(html)
        if m:
            out[name] = m.group(0).rstrip("/").split("?")[0]
    return out


# ── JSON-LD (schema.org Organization) ───────────────────────
JSONLD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def extract_jsonld_org(html: str) -> dict:
    """Organization facts published by the site itself: founders, founding date, socials, email, address."""
    org: dict = {}
    for block in JSONLD_RE.findall(html):
        try:
            data = json.loads(html_lib.unescape(block.strip()))
        except (ValueError, TypeError):
            continue
        for node in _walk(data):
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if not any(t in ("Organization", "Corporation", "LocalBusiness", "OnlineBusiness") for t in types if t):
                continue
            org.setdefault("name", node.get("name"))
            org.setdefault("description", node.get("description"))
            org.setdefault("founding_date", node.get("foundingDate"))
            org.setdefault("email", (node.get("email") or "").replace("mailto:", "") or None)
            n_emp = node.get("numberOfEmployees")
            if isinstance(n_emp, dict):
                n_emp = n_emp.get("value") or n_emp.get("maxValue")
            org.setdefault("employees", n_emp)
            addr = node.get("address")
            if isinstance(addr, dict):
                org.setdefault("location", ", ".join(x for x in (addr.get("addressLocality"), addr.get("addressCountry")
                                                                 if isinstance(addr.get("addressCountry"), str) else None) if x))
            same = node.get("sameAs") or []
            org.setdefault("same_as", same if isinstance(same, list) else [same])
            founders = node.get("founder") or node.get("founders") or []
            founders = founders if isinstance(founders, list) else [founders]
            for f in founders:
                name = f.get("name") if isinstance(f, dict) else f if isinstance(f, str) else None
                if name:
                    links = f.get("sameAs", []) if isinstance(f, dict) else []
                    links = links if isinstance(links, list) else [links]
                    org.setdefault("founders", []).append({"name": name.strip(), "links": links})
    return {k: v for k, v in org.items() if v}


# ── Founders from team / about pages ────────────────────────
_TAG_RE = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>|<[^>]+>", re.I | re.S)
# Upper/lower-case Latin letters incl. accents (François, José, Zoë)
_UP, _LO = "A-ZÀ-ÖØ-Þ", "a-zß-öø-ÿ"
_WORD = rf"[{_UP}][{_LO}]+(?:[\-'][{_UP}][{_LO}]+)?"
_NAME = rf"({_WORD}(?:\s+[{_UP}]\.)?(?:\s+{_WORD}){{1,2}})"
_TITLE = r"(Co-?\s?[Ff]ounder|[Ff]ounder|CEO|CTO|Chief Executive Officer|Chief Technology Officer)"
FOUNDER_PATTERNS = (
    re.compile(_NAME + r"\s*(?:[,|\-–—:(]|\s)\s*(?:and\s+|&\s+)?(?:the\s+)?" + _TITLE),        # "Jane Doe, Co-founder & CEO"
    re.compile(_TITLE + r"(?:\s*(?:&|and)\s*(?:CEO|CTO))?\s*[,:\-–—|]?\s*" + _NAME),          # "CEO: Jane Doe"
    re.compile(r"(?:founded|started|co-founded)\s+(?:in\s+\d{4}\s+)?by\s+" + _NAME + r"(?:\s*(?:and|&)\s*" + _NAME + r")?"),
)
_NOT_A_NAME = {"Our Team", "The Team", "Meet The", "Read More", "Learn More", "Our Story", "Join Us", "Contact Us",
               "Get Started", "Privacy Policy", "Terms Of", "Sign Up", "Log In", "Book Demo", "Y Combinator", "Backed By"}


_TITLE_WORDS = {"co", "co-founder", "cofounder", "founder", "founders", "ceo", "cto", "chief", "and", "the",
                "our", "meet", "team", "executive", "officer", "technology", "head", "lead", "president",
                "read", "more", "view", "learn", "see", "watch", "story", "case", "study", "profile"}


# Capitalised everyday words that sit next to names on startup sites ("Rohan Minocha Software")
_COMMON_WORDS = {"software", "engineer", "engineering", "agencies", "agency", "new", "product", "design", "growth",
                 "operations", "sales", "marketing", "ai", "tech", "technology", "labs", "inc", "llc", "ltd", "data",
                 "platform", "cloud", "payments", "health", "studio", "partner", "partners", "capital", "ventures",
                 "investor", "advisor", "board", "member", "former", "previously", "ex", "at", "of", "in", "with",
                 "corp", "corporation", "company", "playing", "bad", "good", "great", "best", "first", "built", "by"}


def _clean_name(raw: str) -> str | None:
    """Trim title / common words the name regex can swallow ("Rahul Verma Co-Founder" → "Rahul Verma")."""
    kept = []
    for t in raw.split():
        if t.lower().rstrip(".,") in _TITLE_WORDS:
            break
        kept.append(t)
    while kept and kept[-1].lower().rstrip(".,") in _COMMON_WORDS:   # trailing common words
        kept.pop()
    while kept and kept[0].lower().rstrip(".,") in _COMMON_WORDS:    # leading ones ("Corp Ali Ghodsi")
        kept.pop(0)
    if any(t.lower() in _COMMON_WORDS for t in kept):                # "Agencies New" is not a person
        return None
    return " ".join(kept) if 2 <= len(kept) <= 4 else None


def html_to_text(html: str) -> str:
    text = _TAG_RE.sub(" ", html)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def extract_founders(html: str) -> list[dict]:
    """Heuristic founder/CEO/CTO mentions from page text, with LinkedIn/X links that appear right after the name."""
    text = html_to_text(html)
    people: dict[str, dict] = {}
    for pat in FOUNDER_PATTERNS:
        for m in pat.finditer(text):
            groups = [g for g in m.groups() if g]
            names = [g for g in groups if re.fullmatch(_NAME, g)]
            titles = [g for g in groups if re.fullmatch(_TITLE, g)]
            for name in names:
                name = _clean_name(name.strip())
                if not name or name in _NOT_A_NAME or len(name) > 40 or any(w in name for w in ("Inc", "Labs", "Technologies")):
                    continue
                p = people.setdefault(name, {"name": name, "title": titles[0] if titles else "Founder", "links": {}})
                if titles and p["title"] == "Founder":
                    p["title"] = titles[0]
    # Title = role words right after the name in the text ("Rahul Verma Co-founder & CTO")
    title_re = re.compile(r"\b(co-?\s?founder|founder|ceo|cto|chief executive officer|chief technology officer)\b", re.I)
    for name, p in people.items():
        i = text.find(name)
        if i == -1:
            continue
        roles = []
        window = text[i + len(name): i + len(name) + 60]
        for other in people:  # stop where the next person's name starts
            if other != name and other in window:
                window = window[: window.index(other)]
        for m in title_re.finditer(window):
            r = m.group(1).lower().replace(" ", "")
            label = {"co-founder": "Co-founder", "cofounder": "Co-founder", "founder": "Founder", "ceo": "CEO", "cto": "CTO",
                     "chiefexecutiveofficer": "CEO", "chieftechnologyofficer": "CTO"}.get(r, m.group(1))
            if label not in roles and not (label == "Founder" and "Co-founder" in roles):
                roles.append(label)
        if roles:
            p["title"] = " & ".join(roles)

    # Attach person LinkedIn / X links that appear in the HTML shortly after the name
    for name, p in people.items():
        idx = html.find(name)
        if idx == -1:
            continue
        window = html[idx: idx + 1500]
        li = PERSON_LINKEDIN_RE.search(window)
        if li:
            p["links"]["linkedin"] = li.group(0).rstrip("/")
        xm = PERSON_X_RE.search(window)
        if xm and not any(b in xm.group(0).lower() for b in ("/intent", "/share", "/home")):
            p["links"]["x"] = xm.group(0)
    return list(people.values())


# ── Careers pages & ATS (job board) detection ───────────────
ATS_PATTERNS = {
    "greenhouse": re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_\-]+)", re.I),
    "lever": re.compile(r"jobs\.lever\.co/([A-Za-z0-9_\-.]+)", re.I),
    "lever_eu": re.compile(r"jobs\.eu\.lever\.co/([A-Za-z0-9_\-.]+)", re.I),      # separate EU board + API host
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_\-.%]+)", re.I),
    "workable": re.compile(r"apply\.workable\.com/([A-Za-z0-9_\-]+)", re.I),
    "personio": re.compile(r"\b([a-z0-9][a-z0-9\-]*)\.jobs\.personio\.(?:de|com)", re.I),
    "teamtailor": re.compile(r"\b([a-z0-9][a-z0-9\-]*)\.teamtailor\.com", re.I),
    "pinpoint": re.compile(r"\b([a-z0-9][a-z0-9\-]*)\.pinpointhq\.com", re.I),
    "gem": re.compile(r"jobs\.gem\.com/([A-Za-z0-9_\-]+)", re.I),
    "polymer": re.compile(r"jobs\.polymer\.co/([A-Za-z0-9_\-]+)", re.I),
    "smartrecruiters": re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_\-]+)", re.I),
    # tenant.wdN.myworkdayjobs.com/[en-US/]Site and wdN.myworkdaysite.com/[en-US/]recruiting/tenant/Site
    "workday": re.compile(r"\b([a-z0-9][a-z0-9\-]*)\.(wd\d{1,3})\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Za-z]{2}/)?"
                          r"(?!wday/)([A-Za-z0-9_\-]+)", re.I),
    "workday_site": re.compile(r"\b(wd\d{1,3})\.myworkdaysite\.com/(?:[a-z]{2}-[A-Za-z]{2}/)?recruiting/"
                               r"([a-z0-9][a-z0-9\-]*)/([A-Za-z0-9_\-]+)", re.I),
    "wellfound": re.compile(r"(?:wellfound|angel)\.co/company/([A-Za-z0-9_\-]+)/jobs", re.I),
}
# j = a Workable job link; www/app/cdn/scripts… = the ATS's own hosts, not a company's board
_ATS_NOISE = {"embed", "js", "jobs", "job", "j", "api", "v1", "careers", "static", "assets", "www", "app", "cdn", "scripts",
              "help", "support", "developers", "status"}


_HIRING_LINE = re.compile(r"^\s*Hiring:\s*(https://\S+)\s*$", re.I | re.M)


def security_txt_hiring(text: str) -> list[str]:
    """Careers links from a security.txt 'Hiring:' field (RFC 9116). Its 'Contact:' is for security reports only,
    so it is never read as an outreach address."""
    return list(dict.fromkeys(m.group(1).rstrip(".,;") for m in _HIRING_LINE.finditer(text or "")))[:3]


def ats_token(name: str, m: re.Match) -> tuple[str, str] | None:
    """(board, token) for one ATS_PATTERNS match, or None for an ATS's own pages. Workday boards need three parts:
    tenant:wdN:site (wdN.myworkdaysite.com boards add ':myworkdaysite')."""
    if name == "workday":
        tenant, wd, site = m.groups()
        return ("workday", f"{tenant.lower()}:{wd.lower()}:{site}") if site.lower() not in _ATS_NOISE else None
    if name == "workday_site":
        wd, tenant, site = m.groups()
        return "workday", f"{tenant.lower()}:{wd.lower()}:{site}:myworkdaysite"
    token = m.group(1).strip("/").split("/")[0]
    return (name, token) if token.lower() not in _ATS_NOISE else None


def detect_ats(html: str) -> dict[str, str]:
    """{'greenhouse': 'acme', ...} — job board systems linked from the site."""
    out: dict[str, str] = {}
    for name, pat in ATS_PATTERNS.items():
        for m in pat.finditer(html):
            hit = ats_token(name, m)
            if hit:
                out.setdefault(*hit)
                break
    return out


LINK_RE = re.compile(r'<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', re.I | re.S)
_PAGE_HINTS = {
    "about": ("about", "company", "our-story", "who-we-are"),
    "team": ("team", "people", "leadership", "founders"),
    "careers": ("careers", "jobs", "join", "work-with-us", "hiring", "open-roles", "positions"),
    "contact": ("contact", "get-in-touch", "support"),
    "press": ("press", "news", "blog/funding", "announcing"),
    "product": ("product", "products", "platform", "features", "solutions", "how-it-works", "overview"),
    "pricing": ("pricing", "plans", "price"),
    "docs": ("docs", "documentation", "developers", "api-reference"),
    "customers": ("customers", "case-studies", "case-study", "testimonials", "use-cases"),
}


_CAREERS_LABEL = re.compile(r"(careers?|jobs|join us|join the team|we'?re hiring|hiring|open roles|"
                            r"work with us|open positions)!?")


def discover_pages(base_url: str, html: str) -> dict[str, list[str]]:
    """Same-site links grouped by purpose (about/team/careers/contact/press)."""
    base_host = urlparse(base_url).netloc.lower().removeprefix("www.")
    found: dict[str, list[str]] = {k: [] for k in _PAGE_HINTS}
    for href, label in LINK_RE.findall(html):
        url = urljoin(base_url, href.strip())
        parts = urlparse(url)
        if parts.scheme not in ("http", "https"):
            continue
        host = parts.netloc.lower().removeprefix("www.")
        if host != base_host and not host.endswith("." + base_host):
            continue
        path = parts.path.lower()
        segments = [seg for seg in re.split(r"[/_.\-]+", path) if seg]
        label_text = html_to_text(label).lower().strip()
        short_label = label_text if len(label_text.split()) <= 4 else ""
        for kind, hints in _PAGE_HINTS.items():
            path_hit = any(h in segments or h in path.split("/") for h in hints)
            label_hit = bool(short_label) and any(
                re.search(r"\b" + re.escape(h.replace("-", " ")) + r"\b", short_label) for h in hints)
            # A label like "Cron jobs" is not a careers page: for careers, the label alone must be a careers label
            if kind == "careers" and label_hit and not path_hit and not _CAREERS_LABEL.fullmatch(short_label):
                label_hit = False
            if (path_hit or label_hit) and url.split("#")[0] not in found[kind]:
                found[kind].append(url.split("#")[0])
    return found


# ── Funding / valuation mentions ────────────────────────────
_MONEY = r"(?:US\s?)?(?:\$|USD\s?|€|£|₹|INR\s?)\s?(\d+(?:\.\d+)?)\s?(billion|million|bn|mn|m|b|k|crore|cr|lakh)\b"
FUNDING_RE = re.compile(
    r"(?:raised|raises|secured|closes?|closed|announc\w+)\b[^.]{0,80}?" + _MONEY + r"[^.]{0,80}?"
    r"(pre-seed|seed|series\s+[a-h]\b|growth|round|funding|investment)",
    re.I,
)
VALUATION_RE = re.compile(r"valu(?:ed|ation)\s+(?:of|at)\s+" + _MONEY, re.I)
_UNIT = {"billion": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "mn": 1e6, "m": 1e6, "k": 1e3, "crore": 1e7, "cr": 1e7, "lakh": 1e5}


def _amount(num: str, unit: str) -> float:
    return float(num) * _UNIT.get(unit.lower(), 1)


def extract_funding(text: str) -> dict:
    """Funding rounds / valuation the company itself mentions (e.g. 'raised $20M Series A')."""
    rounds, seen = [], set()
    for m in FUNDING_RE.finditer(text):
        amount = _amount(m.group(1), m.group(2))
        rnd = m.group(3).strip().title()
        if amount < 100_000 or (amount, rnd) in seen:   # ignore demo/UI numbers and repeated mentions
            continue
        seen.add((amount, rnd))
        rounds.append({"amount": amount, "round": rnd, "mention": re.sub(r"\s+", " ", m.group(0))[:160]})
    valuation = None
    v = VALUATION_RE.search(text)
    if v:
        valuation = {"amount": _amount(v.group(1), v.group(2)), "mention": re.sub(r"\s+", " ", v.group(0))[:120]}
    return {"rounds": rounds[:5], "valuation": valuation}


# ── Company & product information ───────────────────────────
_META_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r'([a-zA-Z:_-]+)\s*=\s*(["\'])(.*?)\2', re.S)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def extract_meta(html: str) -> dict:
    """Title, tagline and description the company publishes in its page head (meta / Open Graph)."""
    meta: dict[str, str] = {}
    for tag in _META_RE.findall(html[:300_000]):
        attrs = {k.lower(): html_lib.unescape(v).strip() for k, _q, v in _ATTR_RE.findall(tag)}
        key = (attrs.get("name") or attrs.get("property") or "").lower()
        if key and attrs.get("content"):
            meta.setdefault(key, attrs["content"])
    title = _TITLE_RE.search(html)
    title_text = re.sub(r"\s+", " ", html_lib.unescape(title.group(1))).strip() if title else ""
    description = meta.get("description") or meta.get("og:description") or meta.get("twitter:description") or ""
    keywords = [k.strip() for k in meta.get("keywords", "").split(",") if k.strip()][:15]
    return {k: v for k, v in {
        "title": title_text[:200] or None,
        "site_name": meta.get("og:site_name"),
        "tagline": (meta.get("og:title") or title_text)[:200] or None,
        "description": description[:600] or None,
        "keywords": keywords or None,
        "image": meta.get("og:image"),
    }.items() if v}


_PRODUCT_TYPES = ("Product", "SoftwareApplication", "WebApplication", "MobileApplication", "Service", "SoftwareSourceCode")


def extract_jsonld_products(html: str) -> list[dict]:
    """schema.org Product / SoftwareApplication entries the site publishes about its own products."""
    products: list[dict] = []
    for block in JSONLD_RE.findall(html):
        try:
            data = json.loads(html_lib.unescape(block.strip()))
        except (ValueError, TypeError):
            continue
        for node in _walk(data):
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if not any(t in _PRODUCT_TYPES for t in types if isinstance(t, str)) or not node.get("name"):
                continue
            offers: Any = node.get("offers") or {}
            offers = offers[0] if isinstance(offers, list) and offers else offers
            if not isinstance(offers, dict):
                offers = {}
            price = offers.get("price")
            item = {
                "name": str(node.get("name")).strip()[:120],
                "description": (str(node.get("description") or "").strip()[:400]) or None,
                "category": node.get("applicationCategory") or node.get("category"),
                "platform": node.get("operatingSystem"),
                "price": f"{offers.get('priceCurrency', '')} {price}".strip() if price not in (None, "") else None,
                "source": "schema.org",
            }
            if item["name"].lower() not in {p["name"].lower() for p in products}:
                products.append({k: v for k, v in item.items() if v})
    return products[:10]


_HEADING_RE = re.compile(r"<h([23])[^>]*>(.*?)</h\1>", re.I | re.S)
_GENERIC_HEADINGS = {
    "features", "pricing", "faq", "faqs", "frequently asked questions", "customers", "testimonials", "blog",
    "resources", "company", "about", "about us", "contact", "contact us", "get started", "sign up", "log in",
    "login", "products", "product", "solutions", "integrations", "careers", "newsletter", "subscribe",
    "trusted by", "our customers", "what our customers say", "footer", "menu", "navigation", "legal",
    "privacy", "terms", "security", "documentation", "docs", "community", "support", "pricing plans",
}


def extract_features(html: str, limit: int = 12) -> list[str]:
    """Short product/feature headings (h2/h3) from product or features pages."""
    out: list[str] = []
    for _lvl, raw in _HEADING_RE.findall(html):
        text = re.sub(r"\s+", " ", html_to_text(raw)).strip(" :-–—|")
        low = text.lower()
        if not (3 <= len(text) <= 90) or low in _GENERIC_HEADINGS or len(text.split()) > 12:
            continue
        if re.fullmatch(r"[\W\d]+", text) or low.startswith(("©", "copyright")):
            continue
        if low not in {o.lower() for o in out}:
            out.append(text)
        if len(out) >= limit:
            break
    return out


_PRICE_RE = re.compile(r"(?:\$|€|£|₹|USD\s?)\s?(\d{1,5}(?:[.,]\d{1,2})?)\s*(?:/|per)\s*(month|mo|year|yr|user|seat|host|node)", re.I)
_PLAN_RE = re.compile(r"\b(free|hobby|starter|basic|developer|pro|professional|team|teams|business|growth|scale|"
                      r"premium|plus|enterprise|startup)\s+(?:plan|tier|edition)?\b", re.I)


def extract_pricing(text: str) -> dict:
    """Pricing model signals from a pricing page: free tier / trial / open source / plan names / price points."""
    low = text.lower()
    signals = {
        "free_tier": bool(re.search(r"\bfree (?:plan|tier|forever)\b|\bfree to (?:start|use)\b|\$0\b|\bstart for free\b", low)),
        "free_trial": bool(re.search(r"\bfree trial\b|\b\d{1,2}-day trial\b|\btrial for \d", low)),
        "open_source": bool(re.search(r"\bopen[- ]source\b|\bself[- ]host(?:ed|ing)?\b", low)),
        "contact_sales": bool(re.search(r"\bcontact (?:sales|us)\b|\btalk to sales\b|\bcustom pricing\b|\brequest a quote\b", low)),
        "usage_based": bool(re.search(r"\bpay as you go\b|\busage[- ]based\b|\bper (?:request|gb|hour|minute|event|api call)\b", low)),
    }
    plans: list[str] = []
    for m in _PLAN_RE.finditer(text):
        name = m.group(1).title()
        if name not in plans:
            plans.append(name)
    prices = []
    for amount, period in _PRICE_RE.findall(text):
        p = f"${amount}/{period.lower()}"
        if p not in prices:
            prices.append(p)
    model = []
    if signals["free_tier"]:
        model.append("freemium")
    if signals["open_source"]:
        model.append("open source")
    if signals["usage_based"]:
        model.append("usage-based")
    if prices or plans:
        model.append("subscription")
    if signals["contact_sales"]:
        model.append("enterprise sales")
    return {**signals, "plans": plans[:8], "price_points": prices[:8], "model": model}
