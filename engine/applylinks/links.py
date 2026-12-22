"""
engine/applylinks/links.py
Find the links in a hiring post and say what each one is. Pure text work: no network.

Kinds:
  ats            a company's job board (Greenhouse, Lever, Ashby, Workable, …): job details can be read (enrich.py)
  form           an application form (Google Forms, Typeform, Tally, Microsoft / Zoho / Jotform forms)
  careers        a careers / jobs page on a company's own site
  company        any other page on a company's site
  job_site       a job portal listing (Naukri, Indeed, Wellfound, …)
  linkedin_job   a LinkedIn job (linkedin.com/jobs/view/…): apply on LinkedIn yourself
  short          a short link (lnkd.in, bit.ly, …) that still has to be followed
  document       a shared file (Google Docs / Drive, PDF): usually the job description
  social         social / chat / profile links: not apply links, left out
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from engine.research.extractors import ATS_PATTERNS, ats_token

# Short-link hosts. LinkedIn's own (lnkd.in) are never followed automatically: its robots.txt forbids it.
SHORTENERS = {
    "lnkd.in", "bit.ly", "bitly.com", "rb.gy", "rebrand.ly", "shorturl.at", "ow.ly", "buff.ly", "tinyurl.com",
    "t.co", "cutt.ly", "is.gd", "hubs.ly", "hubs.la", "t.ly", "tiny.cc", "s.id", "surl.li", "shorturl.ae", "goo.gl",
    "t.mercor.com", "smrtr.io", "bl.ink", "short.io", "v.gd", "qr.ae", "trib.al", "dlvr.it", "spr.ly",
}
NO_AUTOMATION_HOSTS = {"lnkd.in", "linkedin.com"}

_SHORT_BARE = "|".join(re.escape(h) for h in sorted(SHORTENERS, key=len, reverse=True))
URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s<>\"'`|]+"
    rf"|\b(?:{_SHORT_BARE}|forms\.gle)/[A-Za-z0-9_\-./?=&%#]+",
    re.I,
)
_TRAILING = ".,;:!?)]}'\"…»>*"
_TRACKING_PARAMS = re.compile(r"^(utm_\w+|fbclid|gclid|mc_cid|mc_eid|trk|trkInfo|trackingId|refId|lipi|li_fat_id|"
                              r"originalSubdomain|_hsenc|_hsmi|igshid|si)$", re.I)
_HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")

FORM_PATTERNS = (
    re.compile(r"^forms\.gle$"),
    re.compile(r"^docs\.google\.com$"), re.compile(r"(^|\.)typeform\.com$"), re.compile(r"^tally\.so$"),
    re.compile(r"^forms\.(office|microsoft)\.com$"), re.compile(r"(^|\.)jotform\.com$"),
    re.compile(r"^forms\.zohopublic\.(com|in|eu)$"), re.compile(r"^zfrmz\.(com|in|eu)$"),
    re.compile(r"^(airtable\.com)$"), re.compile(r"^form\.jotform\.com$"), re.compile(r"^(www\.)?cognitoforms\.com$"),
)
# Job boards without a public feed here: the link is still labelled as a job board (no details read)
OTHER_ATS = {
    "smartrecruiters": re.compile(r"(^|\.)smartrecruiters\.com$"),        # a link with no board name in it
    "workday": re.compile(r"\.myworkdayjobs\.com$|\.myworkdaysite\.com$"),
    "keka": re.compile(r"\.keka\.com$"),
    "darwinbox": re.compile(r"\.darwinbox\.(in|com)$"),
    "zoho_recruit": re.compile(r"\.zohorecruit\.(com|in|eu)$"),
    "freshteam": re.compile(r"\.freshteam\.com$"),
    "bamboohr": re.compile(r"\.bamboohr\.com$"),
    "breezy": re.compile(r"\.breezy\.hr$"),
    "recruitee": re.compile(r"\.recruitee\.com$"),
    "jazzhr": re.compile(r"\.applytojob\.com$"),
    "icims": re.compile(r"\.icims\.com$"),
    "successfactors": re.compile(r"\.successfactors\.(com|eu)$|jobs\.sap\.com$"),
    "oracle": re.compile(r"\.oraclecloud\.com$"),
    "rippling": re.compile(r"^ats\.rippling\.com$"),
    "dover": re.compile(r"^app\.dover\.(io|com)$"),
    "hirist": re.compile(r"(^|\.)hirist\.(com|tech)$"),
}
JOB_SITES = re.compile(
    r"(^|\.)(naukri\.com|indeed\.(com|co\.in|in)|glassdoor\.(com|co\.in)|foundit\.in|monsterindia\.com|instahyre\.com|"
    r"cutshort\.io|wellfound\.com|angel\.co|iimjobs\.com|internshala\.com|apna\.co|workindia\.in|shine\.com|"
    r"timesjobs\.com|hirect\.in|weworkremotely\.com|remoteok\.com|remotive\.com|himalayas\.app|ycombinator\.com|"
    r"workatastartup\.com|otta\.com|welcometothejungle\.com|jobicy\.com|arc\.dev|turing\.com|toptal\.com|"
    r"upwork\.com|contra\.com|unstop\.com|hackerearth\.com|freshersworld\.com|uplers\.com|crossover\.com)$")
SOCIAL = re.compile(
    r"(^|\.)(instagram\.com|facebook\.com|fb\.me|fb\.com|youtube\.com|youtu\.be|x\.com|twitter\.com|t\.me|telegram\.me|"
    r"wa\.me|whatsapp\.com|walink\.me|linktr\.ee|tr\.ee|calendly\.com|github\.com|medium\.com|substack\.com|"
    r"tiktok\.com|threads\.net|discord\.gg|discord\.com|reddit\.com|quora\.com|google\.com|goo\.gl|bing\.com|"
    r"zoom\.us|meet\.google\.com|topmate\.io|razorpay\.me|rzp\.io|paypal\.me|play\.google\.com|apps\.apple\.com)$")
DOCUMENT = re.compile(r"(^|\.)(drive\.google\.com|dropbox\.com|onedrive\.live\.com|1drv\.ms|notion\.site|notion\.so)$")
CAREERS_PATH = re.compile(r"/(careers?|jobs?|join(-us|-our-team)?|work-with-us|openings?|vacanc(y|ies)|hiring|"
                          r"apply|positions?|opportunities|current-openings|life-at|we-are-hiring)(/|\.|$|-)", re.I)
CAREERS_HOST = re.compile(r"^(careers?|jobs?|apply|hiring|join|talent|recruit(ing|ment)?)\.", re.I)

# The job's own id in a job-board link, to find that one job in the board's feed
JOB_ID_PATTERNS = {
    "greenhouse": re.compile(r"/jobs/(\d+)|[?&]gh_jid=(\d+)", re.I),
    "lever": re.compile(r"lever\.co/[^/]+/([0-9a-f\-]{20,})", re.I),
    "lever_eu": re.compile(r"lever\.co/[^/]+/([0-9a-f\-]{20,})", re.I),
    "ashby": re.compile(r"ashbyhq\.com/[^/]+/([0-9a-f\-]{20,})", re.I),
    "workable": re.compile(r"workable\.com/[^/]+/j/([A-Z0-9]{6,})", re.I),
    "personio": re.compile(r"/job/(\d+)", re.I),
    "teamtailor": re.compile(r"/jobs/(\d+)", re.I),
    "pinpoint": re.compile(r"/postings/([0-9a-f\-]{20,})", re.I),
    "gem": re.compile(r"jobs\.gem\.com/[^/]+/([A-Za-z0-9\-]{8,})", re.I),
    "polymer": re.compile(r"jobs\.polymer\.co/[^/]+/(\d+)", re.I),
    "smartrecruiters": re.compile(r"smartrecruiters\.com/[^/]+/(\d{6,})", re.I),
    "workday": re.compile(r"/job/[^?#]*_([A-Za-z0-9\-]+)(?:[/?#]|$)", re.I),
}


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def _is_host(host: str, *names: str) -> bool:
    return any(host == n or host.endswith("." + n) for n in names)


def normalize(raw: str) -> str | None:
    """A cleaned, comparable URL (https, no tracking parameters, no fragment), or None when it isn't one."""
    url = (raw or "").strip()
    while url:                       # trailing punctuation; a ")" only when it closes nothing in the URL
        if url[-1] == ")" and url.count("(") >= url.count(")"):
            break
        if url[-1] not in _TRAILING:
            break
        url = url[:-1]
    if not url:
        return None
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    try:
        p = urlparse(url)
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    if not _HOST_RE.match(host) or "." not in host.removeprefix("www.") or "@" in p.netloc:
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING_PARAMS.match(k)])
    path = p.path if p.path not in ("", "/") else ""
    if path.endswith("/") and len(path) > 1:
        path = path.rstrip("/")
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    return urlunparse(("https", host + port, path, "", query, ""))


def find_links(text: str) -> list[str]:
    """Every distinct link in a post, cleaned, in the order they appear."""
    out: list[str] = []
    for m in URL_RE.finditer(text or ""):
        url = normalize(m.group(0))
        if url and url not in out:
            out.append(url)
    return out


def ats_of(url: str) -> tuple[str, str] | None:
    """('greenhouse', 'acme') for a job-board link whose feed can be read, else None."""
    for name, pat in ATS_PATTERNS.items():
        if name in ("wellfound",):
            continue
        m = pat.search(url)
        hit = ats_token(name, m) if m else None
        if hit and hit[1]:
            return hit
    return None


def job_id_of(ats: str, url: str) -> str:
    pat = JOB_ID_PATTERNS.get(ats)
    m = pat.search(url) if pat else None
    return next((g for g in m.groups() if g), "") if m else ""


def classify(url: str) -> dict:
    """{'kind': …, 'ats': …, 'token': …, 'job_id': …} for one cleaned URL."""
    host = host_of(url)
    path = urlparse(url).path
    out = {"kind": "company", "ats": "", "token": "", "job_id": ""}
    if host in SHORTENERS:
        return {**out, "kind": "short"}
    if _is_host(host, "linkedin.com"):
        m = re.search(r"/jobs/view/(\d+)", path)
        if m:
            return {**out, "kind": "linkedin_job", "job_id": m.group(1)}
        return {**out, "kind": "social"}
    if host == "docs.google.com":
        return {**out, "kind": "form" if path.startswith("/forms") else "document"}
    if host == "airtable.com":
        return {**out, "kind": "form" if re.match(r"^/(app\w+/)?shr\w+", path) else "company"}
    if any(p.search(host) for p in FORM_PATTERNS):
        return {**out, "kind": "form"}
    found = ats_of(url)
    if found:
        return {**out, "kind": "ats", "ats": found[0], "token": found[1], "job_id": job_id_of(found[0], url)}
    for name, pat in OTHER_ATS.items():
        if pat.search(host):
            return {**out, "kind": "ats", "ats": name}
    if JOB_SITES.search(host):
        return {**out, "kind": "job_site"}
    if DOCUMENT.search(host) or path.lower().endswith((".pdf", ".doc", ".docx")):
        return {**out, "kind": "document"}
    if SOCIAL.search(host):
        return {**out, "kind": "social"}
    if CAREERS_HOST.match(host) or CAREERS_PATH.search(path) or host.endswith(".jobs"):
        return {**out, "kind": "careers"}
    return out


APPLY_KINDS = ("ats", "form", "careers", "job_site", "linkedin_job", "short", "company", "document")


def links_from_post(post: dict) -> list[dict]:
    """The apply-link records of one saved post (social links left out)."""
    text = post.get("post_text") or ""
    out = []
    for url in find_links(text):
        info = classify(url)
        if info["kind"] == "social":
            continue
        before, after = _around(text, url)
        snippet = f"{'…' if len(before) >= 80 else ''}{before[-80:]}{_display(url)}{after[:40]}".strip()
        out.append({"url": url, **info, "host": host_of(url), "hint": purpose_hint(before, after, info["kind"]),
                    "post_url": post.get("post_url") or "", "poster": post.get("poster_name") or "",
                    "company": post.get("company") or "", "snippet": snippet})
    return out


_APPLY_WORDS = re.compile(r"\b(apply|applying|application|register|registration|form|fill|jd|job description|careers?|"
                          r"openings?|vacanc(y|ies)|submit|walk-?in|drive)\b", re.I)
_OTHER_WORDS = re.compile(r"\b(follow|subscribe|newsletter|webinar|podcast|course|blog|article|read more|our website|"
                          r"templates?|download|ebook|e-book|guide|cheat ?sheet|masterclass|bootcamp|"
                          r"youtube|community|group|channel|telegram|whatsapp)\b", re.I)


def purpose_hint(before: str, after: str, kind: str) -> str:
    """
    'apply' when the words next to a link say it is for applying, 'other' when they say it isn't, else ''.
    The words just before the link count first ("Apply here: lnkd.in/…"), then the few words after it.
    """
    if kind in ("ats", "form", "linkedin_job", "job_site", "careers"):
        return "apply"
    lead = _last_clause(before)
    apply_end = max((m.end() for m in _APPLY_WORDS.finditer(lead)), default=-1)
    other_end = max((m.end() for m in _OTHER_WORDS.finditer(lead)), default=-1)
    if apply_end >= 0 or other_end >= 0:                  # the word closest before the link decides
        return "apply" if apply_end > other_end else "other"
    trail = (after or "")[:40]
    apply_start = min((m.start() for m in _APPLY_WORDS.finditer(trail)), default=10**6)
    other_start = min((m.start() for m in _OTHER_WORDS.finditer(trail)), default=10**6)
    if apply_start < 10**6 or other_start < 10**6:        # else the first word after it
        return "apply" if apply_start < other_start else "other"
    return ""


def _last_clause(before: str) -> str:
    """The end of the sentence or line that leads into the link."""
    tail = (before or "")[-80:]
    parts = re.split(r"[.!?\n]\s", tail)
    return parts[-1] if parts else tail


def _display(url: str) -> str:
    return re.sub(r"^https://(www\.)?", "", url)


def _around(text: str, url: str) -> tuple[str, str]:
    """(text before, text after) the link in the post, on one line."""
    flat = re.sub(r"\s+", " ", text or "")
    bare = _display(url).split("?")[0].lower()
    low = flat.lower()
    i = low.find(bare)
    if i < 0:
        i = low.find(bare[: max(8, len(bare) // 2)])
    if i < 0:
        return "", ""
    return flat[:i], flat[i + len(bare):]
