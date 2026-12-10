"""
engine/research/hn_hiring.py
Hacker News "Ask HN: Who is hiring?" as a Company Intel source (--source hn).

Read through the official HN Search API (Algolia), never the HN website: the monthly threads posted by the
`whoishiring` account, top-level comments only (each one is a company's own post). From each post:

  · company name, roles, location, remote / hybrid / onsite, salary text
  · the company's website domain (a link in the post whose host is the company's name)
  · job-board links (Greenhouse, Lever, Ashby, …): research then reads that board's official API
  · addresses the post gives for applying (posters must be "committed to replying to applicants")

Skipped: job-seeker posts, posts marked filled, posts not written as "Company | Role | Location | …", and
(unless they are open to your regions or your --city) onsite jobs elsewhere and region-locked remote jobs.
A company that posts every month is read from its newest post only.
"""

from __future__ import annotations

import html as htmllib
import re

from engine.core.text import extract_emails, parse_experience

HN_API = "https://hn.algolia.com/api/v1"
HN_ITEM = "https://news.ycombinator.com/item?id={}"
HN_SOURCE = "hn"

_WORKPLACE = re.compile(r"\b(remote|hybrid|on[- ]?site|in[- ]office|in[- ]person|office[- ]based)\b", re.I)
_NO_REMOTE = re.compile(r"\b(?:no|not|non)[- ]remote\b|\bremote\s*:\s*no\b", re.I)
_SALARY = re.compile(r"[$€£₹]|\b\d{2,3}\s?k\b|\b(?:salary|equity|lpa|ctc|per (?:hour|year|annum))\b", re.I)
_JOB_TYPE = re.compile(r"^(?:full[- ]?time|part[- ]?time|contract(?:or)?|freelance|permanent|temporary|ft|pt|"
                       r"visa(?: sponsorship)?|no visa|interns?(?:hips?)?)\b", re.I)
_ROLE = re.compile(r"\b(?:engineers?|engineering|developers?|programmers?|designers?|scientists?|researchers?|"
                   r"architects?|analysts?|managers?|leads?|head of|directors?|vp|cto|sre|devops|interns?|"
                   r"internships?|founding|full[- ]?stack|front[- ]?end|back[- ]?end|recruiters?|writers?|"
                   r"specialists?|consultants?|administrators?|representatives?|reps?|executives?|coordinators?|"
                   r"associates?|advocates?|marketers?|accountants?|counsel|strategists?|operators?|"
                   r"technicians?|machinists?|roles|positions|openings)\b", re.I)
_GENERIC_WORDS = {"roles", "positions", "openings"}
_GENERIC_ROLES = re.compile(r"^(?:multiple|various|several|many|all|open|\d+)?\s*(?:open\s+)?(?:roles|positions|openings)$",
                            re.I)
_TITLE_NOUN = re.compile(r"\b(?:engineers?|developers?|designers?|scientists?|managers?|analysts?|architects?|"
                         r"interns?|recruiters?)\b", re.I)          # a "company" named like this is a job title
_STATE = re.compile(r"\b[A-Z][A-Za-z .'-]+,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|"
                    r"MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC|ON|BC|QC|"
                    r"AB|MB|NS)\b")                         # "San Francisco, CA" / "Toronto, ON"
_SEEKER = re.compile(r"^\s*(?:i'?m\b|i am\b|hi\b|hello\b|hey\b|my name\b|seeking\b|looking for (?:a |an )?(?:job|role|"
                     r"work|position|opportunit))", re.I)
_FILLED = re.compile(r"\b(?:no longer (?:hiring|accepting)|(?:position|role|job)s?\s+(?:(?:has|have)\s+been\s+|"
                     r"(?:is|are)\s+(?:now\s+)?)filled|(?:edit|update)\s*:?\s*(?:\w+\s+){0,3}filled)\b", re.I)
_YC_BATCH = re.compile(r"\(\s*YC\s*([WSFX]\d{2}|(?:Winter|Summer|Fall|Spring)\s*\d{2,4})\s*\)", re.I)
_URL = re.compile(r"https?://[^\s<>\"'|)]+", re.I)
_BARE_DOMAIN = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|io|ai|co|dev|app|org|net|so|xyz|tech|inc|us|uk|de|in|eu|sh|gg|"
                          r"to|fm|me|cc|health|bio|world|work|tools|systems|software|cloud|run|build|studio|money|"
                          r"finance|capital|energy|space|security|global|team|hq|tv|ly|is|it|nl|fr|ca|ch|se|be|at|"
                          r"es|pl|au|nz|sg|jp|ventures|vc))\b", re.I)
_SEPARATORS = re.compile(r"\s+(?:--|[-–—·•])\s+")
_NOT_A_ROLE = re.compile(r"\b(?:roles|positions|openings|compensation|applications?|apply|benefits|salary|salaries|"
                         r"hiring process|interview)\b", re.I)


# ── Reading the threads (official API) ──────────────────────
def hiring_threads(client, months: int = 2) -> list[dict]:
    """The newest monthly 'Ask HN: Who is hiring?' stories (newest first)."""
    data = client.get_json(f"{HN_API}/search_by_date", params={"tags": "story,author_whoishiring", "hitsPerPage": 12})
    hits = data.get("hits") if isinstance(data, dict) else None
    threads = [{"id": str(h.get("objectID")), "title": h.get("title") or "", "created_at": h.get("created_at") or ""}
               for h in hits or [] if "who is hiring" in (h.get("title") or "").lower()]
    return threads[:max(1, months)]


def thread_posts(client, story_id: str) -> list[dict]:
    """The thread's top-level comments: one company post each (replies are discussion, not posts)."""
    data = client.get_json(f"{HN_API}/items/{story_id}", timeout=60)
    children = data.get("children") if isinstance(data, dict) else None
    return [c for c in children or [] if c.get("text") and c.get("type", "comment") == "comment"]


# ── Parsing one post ────────────────────────────────────────
def post_text(raw_html: str) -> tuple[str, list[str]]:
    """HN comment HTML → (plain text with paragraph breaks, the links' full URLs)."""
    raw = raw_html or ""
    links = [htmllib.unescape(h) for h in re.findall(r'<a\b[^>]*href="([^"]+)"', raw, re.I)]
    text = re.sub(r"<p>|<br\s*/?>", "\n", raw, flags=re.I)
    text = htmllib.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"[ \t]+", " ", text).strip()
    links += [u.rstrip(".,;:") for u in _URL.findall(text)]
    return text, list(dict.fromkeys(links))


def _company_host(host: str) -> bool:
    from engine.research.resolver import NOT_COMPANY_HOSTS

    host = host.lower().removeprefix("www.")
    return bool(host) and not any(host == h or host.endswith("." + h) for h in NOT_COMPANY_HOSTS)


def _parts(first_line: str) -> list[str]:
    parts = [p.strip(" -–—") for p in first_line.split("|")]
    if len([p for p in parts if p]) < 2:
        parts = [p.strip() for p in _SEPARATORS.split(first_line)]
        if len([p for p in parts if p]) < 3:          # "Acme - Remote" is too loose to trust
            return []
    out = [parts[0]]
    for p in parts[1:]:
        # a first line with no paragraph break runs into the description: keep each part's first phrase
        p = (_URL.split(p)[0].strip(" ;,") or p) if not _URL.match(p.strip()) else p
        out.append(re.split(r"(?<=[a-z0-9)])\.\s+(?=[A-Z])", p)[0].strip())
    return [p for p in out if p]


def _top_level_pieces(part: str) -> list[str]:
    """Split on , ; & + and ' and ', but never inside brackets: 'Engineer (Python, Go)' stays whole."""
    pieces, depth, cur, i = [], 0, "", 0
    while i < len(part):
        ch = part[i]
        depth += 1 if ch in "([" else -1 if ch in ")]" else 0
        if depth <= 0 and (ch in ",;&+" or part[i:i + 5].lower() == " and "):
            pieces.append(cur)
            cur, i = "", i + (5 if ch == " " else 1)
            continue
        cur += ch
        i += 1
    return [p.strip(" .") for p in [*pieces, cur] if p.strip(" .")]


def _split_roles(part: str) -> list[str]:
    """'Backend Engineer, SRE & Product Designer' → three roles; 'Search, Ranking & Recommendations Engineer' → one."""
    pieces = _top_level_pieces(part)
    named = sum(1 for p in pieces if _ROLE.search(p))
    mostly = named == len(pieces) or (len(pieces) >= 3 and named * 3 >= len(pieces) * 2)
    if len(pieces) > 1 and mostly and all(len(p.split()) <= 8 for p in pieces):
        return pieces
    return [part.strip(" .")]


def _clean_role(role: str) -> str:
    role = re.sub(r"^\s*(?:\w+\s+)?(?:open\s+)?(?:roles?|positions?|openings?)\s*:\s*", "", _URL.sub("", role), flags=re.I)
    role = re.split(r"\s+[|]\s+|\s+[-–—]\s+(?=remote|onsite|hybrid|\$)", role, maxsplit=1, flags=re.I)[0]
    return re.sub(r"\s+", " ", role).strip(" -–—:;,.*•[]")[:120]


def _body_roles(text: str) -> list[str]:
    """Role titles listed under the first line ('- Senior Backend Engineer (Remote)'), at most 8."""
    out: list[str] = []
    for line in text.split("\n")[1:]:
        line = line.strip().lstrip("-*•·> ").strip()
        head = line.split("|")[0].strip()
        if not head or len(head) > 90 or len(head.split()) > 10 or head.endswith((".", "?", "!", ":")):
            continue
        if _ROLE.search(head) and not _NOT_A_ROLE.search(head) and not _WORKPLACE.search(head.split("(")[0]) \
                and not _URL.match(head):
            out += [_clean_role(r) for r in _split_roles(head)]
        if len(out) >= 8:
            break
    return [r for r in dict.fromkeys(out) if r][:8]


def _pick_domain(name: str, head_urls: list[str], links: list[str]) -> str:
    """The company's website: a URL in the company part itself ('Acme (acme.com)'), else a link in the post
    whose host is the company's name (acme.com, careers.acme.com → acme.com, getacme.com)."""
    from engine.research.open_signals import registrable_domain
    from engine.research.resolver import _label_is_name, norm_name
    from engine.research.sources import normalize_domain

    key = norm_name(name)

    def named(host: str) -> str:
        base = registrable_domain(host)
        label = base.split(".")[0].replace("-", "")
        return base if (len(key) >= 4 and label.startswith(key[:5])) or (key and _label_is_name(base, key)) else ""

    for cand in head_urls:
        host = normalize_domain(cand)
        if host and _company_host(host):
            return named(host) or host
    for link in links:
        host = normalize_domain(link)
        if host and _company_host(host) and named(host):
            return named(host)
    return ""


def _words_re(words) -> re.Pattern | None:
    words = {w for w in words if w}
    if not words:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")\b")


_PLACES: list[re.Pattern] = []


def _place_words() -> re.Pattern:
    """Countries, world regions and every curated metro's names, as one pattern over normalised text."""
    if not _PLACES:
        from engine.research.places import _ALL_REGIONS, COUNTRIES, load_metros, norm

        words = {c for c in COUNTRIES if len(c) > 2} | set(_ALL_REGIONS) | {"nyc", "sf", "bay area", "worldwide",
                                                                             "anywhere", "global"}
        words |= {a for m in load_metros().values() for a in (norm(m.name), *m.aliases) if len(a) > 3}
        _PLACES.append(_words_re(words) or re.compile(r"(?!x)x"))
    return _PLACES[0]


def _is_place(part: str) -> bool:
    from engine.research.places import norm

    if _WORKPLACE.search(part) or _STATE.search(part):
        return True
    return bool(_place_words().search(norm(part)))


def _specific_role(text: str) -> bool:
    """Names a job ("Backend Engineer"), not just "roles" / "positions"."""
    return any(m.lower() not in _GENERIC_WORDS for m in _ROLE.findall(text))


def _classify(piece: str, roles: list[str], places: list[str], salary: list[str]) -> bool:
    """File one piece of the first line; True when it only says "multiple roles" (read the body for them)."""
    bare = piece.strip()
    if _GENERIC_ROLES.match(bare) or (not _specific_role(bare) and _ROLE.search(bare) and not _is_place(bare)):
        return True
    if _specific_role(bare):
        roles += [_clean_role(r) for r in _split_roles(bare)]
    elif _SALARY.search(bare):
        salary.append(bare)
    elif _JOB_TYPE.match(bare):
        pass
    elif _is_place(bare):
        places.append(bare)
    return False


def parse_post(raw_html: str) -> dict | None:
    """One top-level comment → {company, roles, location, workplace, remote, salary, domain, links, ats, emails,
    yc_batch, text}; None for job-seeker posts, filled posts and posts not in the "Company | Role | …" format."""
    from engine.discovery.scraper.feed_fetcher import IGNORED_EMAIL_PREFIXES
    from engine.research.extractors import detect_ats
    from engine.research.sources import normalize_domain

    text, links = post_text(raw_html)
    first = text.split("\n", 1)[0].strip()
    if not first or _SEEKER.match(first) or _FILLED.search(text[:2000]):
        return None
    parts = _parts(first)
    if not parts:
        return None
    head = parts[0]
    yc = _YC_BATCH.search(head)
    head_urls = _URL.findall(head) + [m.group(1) for m in _BARE_DOMAIN.finditer(_URL.sub(" ", head))]
    name = re.sub(r"\(.*?\)|\[.*?\]", " ", _URL.sub(" ", head))
    name = re.sub(r"\s+", " ", name).strip(" -–—:,.")
    if not name and head_urls:
        name = normalize_domain(head_urls[0])
    if not name or len(name) > 60 or len(name.split()) > 6 or _TITLE_NOUN.search(name):
        return None

    roles: list[str] = []
    places: list[str] = []
    salary: list[str] = []
    generic = False
    for part in parts[1:]:
        if _URL.fullmatch(part.strip()):
            continue
        # "INTERNS, HYBRID/REMOTE, Zurich" names a role and places: file each piece on its own
        pieces = _top_level_pieces(part) if _specific_role(part) and _is_place(part) else [part]
        for piece in pieces if len(pieces) > 1 else [part]:
            generic = _classify(piece, roles, places, salary) or generic
    roles = [r for r in dict.fromkeys(roles) if r]
    if not roles or generic:
        roles += [r for r in _body_roles(text) if r not in roles]
    location = "; ".join(places)

    modes = {m.lower().replace(" ", "").replace("-", "") for m in _WORKPLACE.findall(first)}
    modes = {"onsite" if m in ("onsite", "inoffice", "inperson", "officebased") else m for m in modes}
    remote = "remote" in modes and not _NO_REMOTE.search(first)
    if not remote:
        modes.discard("remote")
    workplace = next(iter(modes)) if len(modes) == 1 else None

    domain = _pick_domain(name, head_urls, links)
    ats: dict[str, str] = {}
    for link in links:
        for board, token in detect_ats(link).items():
            ats.setdefault(board, token)
    emails =sorted(e for e in extract_emails(text) if not e.lower().startswith(IGNORED_EMAIL_PREFIXES))
    return {"company": name, "roles": roles, "location": location, "workplace": workplace, "remote": remote,
            "salary": "; ".join(salary)[:120], "domain": domain, "links": links, "ats": ats, "emails": emails,
            "yc_batch": yc.group(1).upper() if yc else "", "first_line": first[:300], "rest": " | ".join(parts[1:]),
            "text": text}


# ── Who can apply ───────────────────────────────────────────
def home_places(regions: list[str]) -> tuple[re.Pattern | None, re.Pattern | None]:
    """Your CI_REGIONS as two patterns over normalised text: places (India → india, bharat and its metros'
    names) and, for remote posts only, the world regions that include them (APAC, South Asia, …)."""
    from engine.research.places import COUNTRIES, load_metros, norm, region_words

    places: set[str] = set()
    areas: set[str] = set()
    countries: set[str] = set()
    for r in regions:
        n = norm(r)
        if not n or n in ("remote", "fully remote"):
            continue
        (areas if not COUNTRIES.get(n) else places).add(n)
        if COUNTRIES.get(n):
            countries.add(COUNTRIES[n])
    for code in countries:
        places |= {k for k, v in COUNTRIES.items() if v == code and len(k) > 2}
        areas |= region_words(code)
    for m in load_metros().values():
        if m.country in countries:
            places |= {norm(m.name), *m.aliases}
    return _words_re(places), _words_re(areas)


def open_to_you(post: dict, regions: list[str], matcher=None, home=None) -> bool:
    """Is this post for someone where you are? --city decides by the city; otherwise CI_REGIONS
    ('India' = posts placed in India; 'Remote' = remote posts not locked to another region)."""
    if matcher is not None:
        from engine.research.places import classify_job

        job = {"location": post["location"], "remote": post["remote"], "workplace": post["workplace"]}
        label = classify_job(job, matcher)
        if label in ("in_city_onsite", "hybrid_in_city", "remote_in_country", "remote_worldwide", "country_only"):
            return True
        if label == "elsewhere":
            return False
        # unclear ("Remote", or a city the place list doesn't know): the city's country, or remote open to it
        return open_to_you(post, [matcher.metro.country_name, "Remote"])
    if not regions:
        return True
    from engine.discovery.scraper.feed_fetcher import is_globally_eligible
    from engine.research.places import norm

    places, areas = home if home is not None else home_places(regions)
    where = norm(post["location"] or post["rest"])
    if places is not None and places.search(where):
        return True
    if not post["remote"]:
        return False
    if areas is not None and areas.search(where):
        return True
    wants_remote = any(norm(r) in ("remote", "fully remote") for r in regions)
    location = re.sub(r"\bu\.\s?s\.(?:\s?a\.)?", "us ", post["location"], flags=re.I)     # "U.S. only" → "us only"
    return bool(wants_remote and is_globally_eligible(location, post["text"]))


# ── The source ──────────────────────────────────────────────
def _rows(post: dict, comment: dict) -> list[dict]:
    from engine.research.sources import _board_job

    url = HN_ITEM.format(comment.get("id"))
    info = {"hn_post_url": url, "hn_post_emails": post["emails"], "remote_eligible": post["remote"] or None,
            "ats_boards": post["ats"], "yc_batch": post["yc_batch"], "hn_location": post["location"]}
    roles = post["roles"] or [_clean_role(" | ".join(p for p in post["first_line"].split("|")[1:]))]
    rows = []
    for role in roles:
        lo, hi = parse_experience(role)
        if (lo, hi) == (0, 99) and len(roles) == 1:
            lo, hi = parse_experience(post["text"])
        job = _board_job(role, url, HN_SOURCE, post["location"], post["salary"], post["remote"],
                         None if (lo, hi) == (0, 99) else lo)
        job["workplace"] = post["workplace"]
        job["posted_at"] = comment.get("created_at") or ""
        rows.append({"name": post["company"], "source": HN_SOURCE, "job": job, "links": post["links"],
                     "info": info, "domain": post["domain"]})
    return rows


def hn_companies(client, months: int = 2, regions: list[str] | None = None, matcher=None,
                 stats: dict | None = None) -> list[dict]:
    """Companies posting in the last `months` "Who is hiring?" threads that are open to you, one entry each."""
    from engine.research.resolver import norm_name
    from engine.research.sources import group_by_company

    stats = stats if stats is not None else {}
    regions = regions or []
    home = home_places(regions) if matcher is None else None
    rows, seen = [], set()
    for thread in hiring_threads(client, months):
        posts = thread_posts(client, thread["id"])
        stats["threads"] = stats.get("threads", 0) + 1
        stats["posts"] = stats.get("posts", 0) + len(posts)
        for comment in posts:
            post = parse_post(comment.get("text") or "")
            if post is None:
                stats["skipped"] = stats.get("skipped", 0) + 1
                continue
            key = norm_name(post["company"])
            if not key or key in seen:          # newest thread first: an older repost adds nothing
                continue
            seen.add(key)
            if not open_to_you(post, regions, matcher, home):
                stats["not_open"] = stats.get("not_open", 0) + 1
                continue
            rows += _rows(post, comment)
    groups = group_by_company(rows)
    domains = {norm_name(r["name"]): r["domain"] for r in rows if r.get("domain")}
    for g in groups:
        dom = domains.get(norm_name(g["name"]))
        if dom:
            g["domain"], g["website"] = dom, f"https://{dom}"
    return groups
