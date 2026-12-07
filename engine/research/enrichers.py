"""
engine/research/enrichers.py
Public, official APIs used to enrich a company:
  • Job boards: the public posting APIs / feeds that applicant-tracking systems publish for career pages
    (Greenhouse, Lever incl. EU, Ashby, Workable, Personio, Teamtailor, Pinpoint, Gem, Polymer), plus the
    schema.org JobPosting data on a careers page, so "is this company hiring for my role?" is answered from the
    company's own listings. Only job fields are kept (never the recruiter names some feeds include).
  • Wikidata (CC0 open data): founders + their X / LinkedIn / GitHub, inception, employees, market cap
  • GitHub public org API: blog, X handle, repos (its public email is context only, never an outreach address)
"""

from __future__ import annotations

import html as html_lib
import json
import re

from engine.research.extractors import JSONLD_RE, html_to_text
from engine.research.places import COUNTRIES, norm, workplace_of

# ── Job boards ──────────────────────────────────────────────
_SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|head|director|vp|manager|architect|chief)\b", re.I)
# Titles that are usually NOT the role a candidate searched for, even when they contain words such as
# "platform" or "cloud" ("Cloud Partner Manager"). Nothing about any field is built in: a term that is part of
# the candidate's own job keywords never rejects a title (a support specialist keeps "Support Specialist").
_OFF_TARGET = re.compile(
    r"\b(account executive|account manager|sales|business development|bdr|sdr|marketing|recruiter|recruiting|"
    r"talent|customer success|success manager|partner manager|partnerships|counsel|legal|finance|accountant|"
    r"designer|product manager|program manager|solutions consultant|support specialist|operations associate|"
    r"intern|internship|apprentice|working student)\b", re.I)
_EXP = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|to)?\s*(?:\d{1,2})?\s*\+?\s*years?", re.I)


def _job(title, location, url, department="", posted=None, remote=None, text="", salary="",
         locations=None, workplace=None, country=None) -> dict:
    # every location the feed lists (a role open in Noida, Mumbai and Bengaluru is kept for all three), the feed's
    # own work mode (onsite / hybrid / remote) and country code when it gives them; places.py reads the rest
    locs = list(dict.fromkeys(str(x).strip() for x in [location, *(locations or [])] if x and str(x).strip()))
    mode = workplace_of(workplace)
    code = str(country or "").strip().upper()
    exp = _EXP.search(text or "")
    return {"title": (title or "").strip(), "location": locs[0] if locs else "", "url": url,
            "department": department or "", "posted_at": posted,
            "remote": remote if remote is not None or mode is None else mode == "remote",
            "locations": locs, "workplace": mode, "country": code if len(code) == 2 else None,
            "min_experience": int(exp.group(1)) if exp else None, "salary": salary or ""}


def _country_code(name) -> str | None:
    value = str(name or "").strip()
    return value.upper() if len(value) == 2 else COUNTRIES.get(norm(value))


def _truthy(value) -> bool | None:
    """Feeds send booleans as true / "True" / "true"; None when the feed doesn't say."""
    if value is None or value == "":
        return None
    return str(value).strip().lower() in ("true", "1", "yes")


def fetch_greenhouse(client, token: str) -> list[dict]:
    data = client.get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", params={"content": "true"}) or {}
    jobs = []
    for j in data.get("jobs", []):
        text = html_to_text(html_lib.unescape(j.get("content") or ""))
        offices = [o.get("location") or o.get("name") for o in j.get("offices") or [] if isinstance(o, dict)]
        jobs.append(_job(j.get("title"), (j.get("location") or {}).get("name"), j.get("absolute_url"),
                         ", ".join(d.get("name", "") for d in j.get("departments", [])), j.get("updated_at"), None, text,
                         locations=offices))
    return jobs


def fetch_lever(client, token: str, host: str = "api.lever.co") -> list[dict]:
    data = client.get_json(f"https://{host}/v0/postings/{token}", params={"mode": "json"}) or []
    jobs = []
    for j in data if isinstance(data, list) else []:
        if not isinstance(j, dict):
            continue
        cats = j.get("categories") or {}
        # live feeds send onsite / hybrid / remote (the docs say on-site / unspecified)
        jobs.append(_job(j.get("text"), cats.get("location"), j.get("hostedUrl"), cats.get("team", ""), j.get("createdAt"),
                         (j.get("workplaceType") == "remote") if j.get("workplaceType") else None,
                         j.get("descriptionPlain") or "", locations=cats.get("allLocations") or [],
                         workplace=j.get("workplaceType"), country=j.get("country")))
    return jobs


def fetch_lever_eu(client, token: str) -> list[dict]:
    """Lever's EU instance (jobs.eu.lever.co) is a separate board on its own API host."""
    return fetch_lever(client, token, host="api.eu.lever.co")


def fetch_ashby(client, token: str) -> list[dict]:
    data = client.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}",
                           params={"includeCompensation": "true"}) or {}
    jobs = []
    for j in data.get("jobs", []):
        if not isinstance(j, dict) or j.get("isListed") is False:     # unlisted = meant for direct links only
            continue
        # isRemote is also true for hybrid roles; workplaceType (OnSite / Remote / Hybrid) is exact
        wp = str(j.get("workplaceType") or "").lower()
        remote = (wp == "remote") if wp else j.get("isRemote")
        pay = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        place = ", ".join(str(addr[k]) for k in ("addressLocality", "addressRegion", "addressCountry") if addr.get(k))
        more = [s.get("location") for s in j.get("secondaryLocations") or [] if isinstance(s, dict)]
        jobs.append(_job(j.get("title"), j.get("location"), j.get("jobUrl"), j.get("department", ""),
                         j.get("publishedAt"), remote, j.get("descriptionPlain") or "", pay,
                         locations=[place, *more], workplace=j.get("workplaceType"),
                         country=_country_code(addr.get("addressCountry"))))
    return jobs


def fetch_workable(client, token: str) -> list[dict]:
    """Workable's documented public account feed (the widget API behind apply.workable.com/<account>)."""
    data = client.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{token}", params={"details": "true"}) or {}
    jobs = []
    for j in data.get("jobs", []) if isinstance(data, dict) else []:
        place = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        extra = [loc for loc in j.get("locations") or [] if isinstance(loc, dict)]
        more = [", ".join(str(x) for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x) for loc in extra]
        text = html_to_text(html_lib.unescape(j.get("description") or "")) + " " + str(j.get("experience") or "")
        remote = _truthy(j.get("telecommuting"))
        jobs.append(_job(j.get("title"), place, j.get("url") or j.get("shortlink"), j.get("department", ""),
                         j.get("published_on") or j.get("created_at"), remote, text, locations=more,
                         workplace="remote" if remote else None,
                         country=(extra[0].get("countryCode") if extra else None) or _country_code(j.get("country"))))
    return jobs


# XML feeds are read with simple patterns (no XML parser → no entity attacks on untrusted input)
def _plain(raw: str | None) -> str:
    raw = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", raw or "", flags=re.S)
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def _xml_blocks(xml: str | None, tag: str) -> list[str]:
    return re.findall(rf"<{re.escape(tag)}\b[^>]*>(.*?)</{re.escape(tag)}>", xml or "", re.S | re.I)


def _xml_value(block: str, tag: str) -> str:
    found = _xml_blocks(block, tag)
    return _plain(found[0]) if found else ""


def _named(value) -> dict:
    """{'name': …} whether the feed sent an object or a plain string."""
    return value if isinstance(value, dict) else {"name": value or ""}


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def _items(data, *keys) -> list[dict]:
    """A JSON feed's job list, whether it is the top-level list or under one of `keys`."""
    if isinstance(data, dict):
        data = next((data[k] for k in keys if isinstance(data.get(k), list)), [])
    return [j for j in data if isinstance(j, dict)] if isinstance(data, list) else []


def fetch_personio(client, token: str) -> list[dict]:
    """Personio's documented XML feed (the employer switches it on); .de and .com hosts."""
    for host in (f"https://{token}.jobs.personio.de", f"https://{token}.jobs.personio.com"):
        xml = client.get_xml(f"{host}/xml", params={"language": "en"})
        if xml:
            break
    else:
        return []
    jobs = []
    for pos in _xml_blocks(xml, "position"):
        pos = re.sub(r"<jobDescriptions\b.*?</jobDescriptions>", " ", pos, flags=re.S | re.I)   # free text: may name people
        more = [_plain(o) for block in _xml_blocks(pos, "additionalOffices") for o in _xml_blocks(block, "office")]
        main = re.sub(r"<additionalOffices\b.*?</additionalOffices>", " ", pos, flags=re.S | re.I)
        office, years = _xml_value(main, "office"), _xml_value(pos, "yearsOfExperience")
        url = _xml_value(pos, "applyUrl") or f"{host}/job/{_xml_value(pos, 'id')}"
        jobs.append(_job(_xml_value(pos, "name"), office, url, _xml_value(pos, "department"), _xml_value(pos, "createdAt") or None,
                         True if "remote" in office.lower() else None, f"{years} years" if years[:1].isdigit() else "",
                         locations=more))
    return jobs


def fetch_teamtailor(client, token: str) -> list[dict]:
    """Teamtailor's public RSS feed of a careers site (robots.txt-checked)."""
    xml = client.get_feed(f"https://{token}.teamtailor.com/jobs.rss") or ""
    jobs = []
    for item in _xml_blocks(xml, "item"):
        places = [", ".join(x for x in (_xml_value(loc, "tt:city") or _xml_value(loc, "tt:name"), _xml_value(loc, "tt:country")) if x)
                  for loc in _xml_blocks(item, "tt:location")]
        status = _xml_value(item, "remoteStatus").lower()            # none | hybrid | temporary | fully
        mode = {"fully": "remote", "hybrid": "hybrid", "none": "onsite"}.get(status)
        jobs.append(_job(_xml_value(item, "title"), places[0] if places else "", _xml_value(item, "link"),
                         _xml_value(item, "tt:department"), _xml_value(item, "pubDate") or None,
                         (status == "fully") if status else None, locations=places, workplace=mode))
    return jobs


def fetch_pinpoint(client, token: str) -> list[dict]:
    """Pinpoint's documented postings.json (jobs.json is deprecated)."""
    jobs = []
    for j in _items(client.get_json(f"https://{token}.pinpointhq.com/postings.json"), "data", "postings"):
        loc, dept = _named(j.get("location")), _named(j.get("department"))
        url = f"https://{token}.pinpointhq.com{j['path']}" if str(j.get("path") or "").startswith("/") else j.get("url")
        wp = str(j.get("workplace_type") or "").lower()
        pay = ""
        if j.get("compensation_visible") and j.get("compensation_minimum"):
            pay = " ".join(str(x) for x in (j.get("compensation_minimum"), "-", j.get("compensation_maximum") or "",
                                            j.get("compensation_currency") or "", j.get("compensation_frequency") or "") if x)
        jobs.append(_job(j.get("title"), loc.get("name") or loc.get("city") or "", url, dept.get("name") or "",
                         j.get("published_at") or j.get("created_at"), (wp == "remote") if wp else None,
                         html_to_text(j.get("description") or ""), pay, workplace=wp))
    return jobs


def fetch_gem(client, token: str) -> list[dict]:
    """Gem's job-board API (documented in Gem's help centre)."""
    jobs = []
    for j in _items(client.get_json(f"https://api.gem.com/job_board/v0/{token}/job_posts/"), "job_posts", "data"):
        loc = _named(j.get("location"))
        lt = str(j.get("location_type") or "").lower()
        depts = ", ".join(d.get("name", "") for d in j.get("departments") or [] if isinstance(d, dict))
        offices = [_named(o.get("location")).get("name") or o.get("name") for o in j.get("offices") or [] if isinstance(o, dict)]
        jobs.append(_job(j.get("title"), loc.get("name") or "", j.get("absolute_url"), depts, j.get("first_published_at"),
                         (lt == "remote") if lt else None, j.get("content_plain") or "", locations=offices, workplace=lt))
    return jobs


def fetch_polymer(client, token: str) -> list[dict]:
    """Polymer's public jobs API (unauthenticated, rate-limited)."""
    jobs = []
    for j in _items(client.get_json(f"https://api.polymer.co/v1/hire/organizations/{token}/jobs"), "items", "data", "jobs"):
        rem = str(j.get("remoteness_pretty") or "").lower()
        mode = "hybrid" if "hybrid" in rem else "remote" if "remote" in rem else "onsite" if rem else None
        jobs.append(_job(j.get("title"), j.get("display_location") or "", j.get("job_post_url"), "", j.get("published_at"),
                         ("remote" in rem and "hybrid" not in rem) if rem else None, "", j.get("salary_pretty") or "",
                         workplace=mode))
    return jobs


def jobs_from_jsonld(html: str) -> list[dict]:
    """schema.org JobPosting data a careers page publishes itself (a fallback when no job board is found)."""
    jobs: list[dict] = []
    for block in JSONLD_RE.findall(html or ""):
        try:
            data = json.loads(html_lib.unescape(block.strip()))
        except (ValueError, TypeError):
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
                continue
            if not isinstance(node, dict):
                continue
            stack.extend(v for k, v in node.items() if k == "@graph" or k == "itemListElement" or k == "item")
            if "JobPosting" not in _as_list(node.get("@type")) or not node.get("title"):
                continue
            places = []
            for x in _as_list(node.get("jobLocation")):
                addr = x.get("address") if isinstance(x, dict) else None
                if isinstance(addr, dict):
                    places.append(", ".join(str(addr[k]) for k in ("addressLocality", "addressRegion", "postalCode",
                                                                   "addressCountry") if isinstance(addr.get(k), str) and addr[k]))
            remote = True if str(node.get("jobLocationType") or "").upper() == "TELECOMMUTE" else None
            if remote:   # who may apply to a remote role: "India" etc.
                places += [str(_named(r).get("name") or "") for r in _as_list(node.get("applicantLocationRequirements")) if r]
            dept = node.get("occupationalCategory") if isinstance(node.get("occupationalCategory"), str) else ""
            text = html_to_text(str(node.get("description") or ""))[:4000]
            jobs.append(_job(_plain(str(node["title"])), places[0] if places else "", node.get("url"), dept,
                             node.get("datePosted"), remote, text, locations=places, workplace="remote" if remote else None))
    return list({(j["title"], j["url"]): j for j in jobs}.values())


JOB_FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "lever_eu": fetch_lever_eu,
                "ashby": fetch_ashby, "workable": fetch_workable, "personio": fetch_personio,
                "teamtailor": fetch_teamtailor, "pinpoint": fetch_pinpoint, "gem": fetch_gem, "polymer": fetch_polymer}

# Boards whose public API returns the company's own name, so a guessed board token can be verified
BOARD_NAME_URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{token}",
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{token}",
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def relevant_jobs(jobs: list[dict], keywords: list[str], max_experience: float) -> list[dict]:
    """
    Keep roles matching your keywords, skip off-target and senior titles and roles asking for more experience.
    Your own keywords are never held against you: "Customer Success" is off-target for an engineer but kept for a
    customer-success profile, and "Lead" is senior unless your own titles say lead.
    """
    own = {w for k in keywords for w in _words(k)}
    out = []
    for j in jobs:
        title = j["title"].lower()
        if any(not _words(m.group(0)) <= own for m in _OFF_TARGET.finditer(title)):
            continue
        if keywords and not any(re.search(r"\b" + re.escape(k) + r"\b", title) for k in keywords):
            continue
        senior = [m.group(0).lower().rstrip(".") for m in _SENIOR.finditer(title)]
        if (max_experience <= 3 and any(s not in own for s in senior)
                and not re.search(r"\b(junior|jr|associate|entry|new grad|i)\b", title)):
            continue
        if j.get("min_experience") is not None and j["min_experience"] > max_experience:
            continue
        out.append(j)
    return out


# ── Wikidata ────────────────────────────────────────────────
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"


def wikidata_lookup(client, domain: str) -> dict:
    """Match the company by its official website (P856): founders with their social handles, and the headquarters city."""
    variants = " ".join(f'<{s}://{w}{domain}{t}>' for s in ("https", "http") for w in ("", "www.") for t in ("", "/"))
    query = f"""
    SELECT ?co ?coLabel ?inception ?employees ?mcap ?hqLabel ?hqCountryLabel ?founder ?founderLabel ?x ?li ?gh WHERE {{
      VALUES ?site {{ {variants} }}
      ?co wdt:P856 ?site .
      OPTIONAL {{ ?co wdt:P571 ?inception }}
      OPTIONAL {{ ?co wdt:P1128 ?employees }}
      OPTIONAL {{ ?co wdt:P2226 ?mcap }}
      OPTIONAL {{ ?co wdt:P159 ?hq . OPTIONAL {{ ?hq wdt:P17 ?hqCountry }} }}
      OPTIONAL {{ ?co wdt:P112 ?founder .
                 OPTIONAL {{ ?founder wdt:P2002 ?x }}
                 OPTIONAL {{ ?founder wdt:P6634 ?li }}
                 OPTIONAL {{ ?founder wdt:P2037 ?gh }} }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }} LIMIT 30"""
    data = client.get_json(WIKIDATA_SPARQL, params={"format": "json", "query": query},
                           headers={"Accept": "application/sparql-results+json"}) or {}
    rows = data.get("results", {}).get("bindings", [])
    if not rows:
        return {}
    val = lambda r, k: r.get(k, {}).get("value")  # noqa: E731
    out = {"wikidata_id": val(rows[0], "co").rsplit("/", 1)[-1], "name": val(rows[0], "coLabel"),
           "inception": (val(rows[0], "inception") or "")[:10] or None,
           "employees": val(rows[0], "employees"), "market_cap_usd": val(rows[0], "mcap"), "founders": []}
    hq = next((r for r in rows if val(r, "hqLabel") and not re.fullmatch(r"Q\d+", val(r, "hqLabel"))), None)
    if hq:
        out["hq"] = ", ".join(x for x in (val(hq, "hqLabel"), val(hq, "hqCountryLabel")) if x)
    seen = set()
    for r in rows:
        name = val(r, "founderLabel")
        if not name or name in seen or re.fullmatch(r"Q\d+", name):
            continue
        seen.add(name)
        links = {}
        if val(r, "x"):
            links["x"] = f"https://x.com/{val(r, 'x')}"
        if val(r, "li"):
            links["linkedin"] = f"https://www.linkedin.com/in/{val(r, 'li')}"
        if val(r, "gh"):
            links["github"] = f"https://github.com/{val(r, 'gh')}"
        out["founders"].append({"name": name, "title": "Founder", "links": links, "source": "wikidata"})
    return out


# ── GitHub ──────────────────────────────────────────────────
def github_org(client, org: str, token: str = "") -> dict:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    d = client.get_json(f"https://api.github.com/orgs/{org}", headers=headers) or {}
    if not d:
        return {}
    out = {k: d.get(k) for k in ("login", "name", "blog", "email", "twitter_username", "location",
                                 "public_repos", "followers", "html_url") if d.get(k) not in (None, "")}
    # Open-source products: the org's most-starred public repos (one extra request)
    repos = client.get_json(f"https://api.github.com/orgs/{org}/repos", headers=headers,
                            params={"per_page": 100, "type": "public", "sort": "updated"}) or []
    top = sorted((r for r in repos if isinstance(r, dict) and not r.get("fork") and not r.get("archived")),
                 key=lambda r: r.get("stargazers_count") or 0, reverse=True)[:5]
    if top:
        out["top_repos"] = [{"name": r.get("name"), "description": (r.get("description") or "")[:200],
                             "stars": r.get("stargazers_count") or 0, "language": r.get("language"),
                             "url": r.get("html_url"), "topics": (r.get("topics") or [])[:6]} for r in top]
    return out
