"""
engine/research/sources.py
Where companies come from:
  • YC open dataset (yc-oss, open-source JSON published on GitHub Pages, updated daily)
  • Remote In Tech (remoteintech.company): ~900 remote-friendly tech companies, one public page
  • Awesome-OSS-Companies (Cossmology): ~1,200 commercial open-source companies (CC BY-NC: personal use only)
  • Techstars' public job board: the company sitemap it publishes (names only; websites are resolved later)
  • VC portfolio job boards on Getro (Accel, Antler, 3one4…): sitemap + each company's page (city + website)
  • Wikidata (CC0): companies whose headquarters (P159) is in your --city
  • Your own list of domains (--domain / --domains-file)
  • Large companies and well-known product companies hiring in India, with their job boards (--source mnc:
    data/mnc_india.txt, or your own list in CI_MNC_FILE)
List sources say who exists, not who is hiring: every company still goes through the job-board check.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

YC_HIRING_URL = "https://yc-oss.github.io/api/companies/hiring.json"
YC_ALL_URL = "https://yc-oss.github.io/api/companies/all.json"
REMOTEINTECH_URL = "https://remoteintech.company/companies/"
OSS_COMPANIES_URL = "https://raw.githubusercontent.com/Chinstrap-Community/Awesome-OSS-Companies/main/docs/index.html"
TECHSTARS_SITEMAP = "https://jobs.techstars.com/sitemap_companies.xml"
LIST_SOURCES = ("remoteintech", "oss", "techstars")
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
VC_CACHE_DAYS = 30


def normalize_domain(value: str) -> str:
    v = (value or "").strip().lower()
    if not v:
        return ""
    if "://" not in v:
        v = "https://" + v
    host = urlparse(v).netloc.split(":")[0]
    return host.removeprefix("www.")


def _matches(company: dict, keywords: list[str]) -> list[str]:
    hay = " ".join([*(company.get("tags") or []), *(company.get("industries") or []),
                    company.get("industry") or "", company.get("subindustry") or "",
                    company.get("one_liner") or "", company.get("long_description") or ""]).lower()
    return [k for k in keywords if re.search(r"\b" + re.escape(k) + r"\b", hay)]


def yc_companies(client, keywords: list[str], regions: list[str], only_hiring: bool = True,
                 max_team_size: int = 0) -> list[dict]:
    data = client.get_json(YC_HIRING_URL if only_hiring else YC_ALL_URL) or []
    wanted_regions = {r.lower() for r in regions}
    out = []
    for c in data:
        website = c.get("website") or ""
        domain = normalize_domain(website)
        if not domain or c.get("status", "Active") not in ("Active", "Public"):
            continue
        matched = _matches(c, keywords) if keywords else []
        if keywords and not matched:
            continue
        if wanted_regions and not wanted_regions.intersection(r.lower() for r in (c.get("regions") or [])):
            continue
        if max_team_size and (c.get("team_size") or 0) > max_team_size:
            continue
        out.append({
            "domain": domain,
            "name": c.get("name"),
            "website": website,
            "source": "yc",
            "matched_keywords": matched,
            "yc": {
                "slug": c.get("slug"), "url": c.get("url"), "batch": c.get("batch"), "stage": c.get("stage"),
                "status": c.get("status"), "team_size": c.get("team_size"), "is_hiring": c.get("isHiring"),
                "regions": c.get("regions"), "locations": c.get("all_locations"),
                "industries": c.get("industries"), "tags": c.get("tags"),
                "one_liner": c.get("one_liner"), "description": c.get("long_description"),
                "logo": c.get("small_logo_thumb_url"), "top_company": c.get("top_company"),
            },
        })
    # Most relevant first (matches more infra keywords), then teams big enough to hire but small
    # enough that founders are reachable (sweet spot ~5–200 people)
    def rank(x):
        size = x["yc"].get("team_size") or 0
        size_penalty = 0 if 5 <= size <= 200 else 1
        return (-len(x["matched_keywords"]), size_penalty, size or 10_000)

    out.sort(key=rank)
    return out


WELLFOUND_SIZE = {"SIZE_1_10": "1-10", "SIZE_11_50": "11-50", "SIZE_51_200": "51-200", "SIZE_201_500": "201-500",
                  "SIZE_501_1000": "501-1000", "SIZE_1001_5000": "1001-5000", "SIZE_5001_PLUS": "5000+"}


def _board_job(title, url, source, location="", salary="", remote=None, min_exp=None) -> dict:
    return {"title": (title or "").strip(), "url": url, "board": source, "location": location or "",
            "salary": salary or "", "remote": remote, "min_experience": min_exp}


def group_by_company(rows: list[dict]) -> list[dict]:
    """Merge job rows into one entry per company (matched by normalised name)."""
    from engine.research.resolver import norm_name

    groups: dict[str, dict] = {}
    for r in rows:
        key = norm_name(r["name"])
        if not key:
            continue
        g = groups.setdefault(key, {"name": r["name"], "domain": "", "website": "", "source": r["source"],
                                    "sources": [], "listed_jobs": [], "links": [], "board_info": {}})
        if r["source"] not in g["sources"]:
            g["sources"].append(r["source"])
        # one HN post can list several roles under the same link: a job is its link and its title
        if r.get("job") and (r["job"]["url"], r["job"]["title"]) not in {(j["url"], j["title"]) for j in g["listed_jobs"]}:
            g["listed_jobs"].append(r["job"])
        g["links"].extend(x for x in r.get("links", []) if x)
        for k, v in (r.get("info") or {}).items():
            if v not in (None, "", [], {}):
                g["board_info"].setdefault(k, v)
    return list(groups.values())


def wellfound_companies(wf_jobs_collection) -> list[dict]:
    """Startups from jobs your Wellfound automator already scraped (no extra Wellfound requests)."""
    rows = []
    for d in wf_jobs_collection.find({}, {"_id": 0, "description": 0}):
        if not d.get("company"):
            continue
        slug = d.get("company_slug") or ""
        rows.append({
            "name": d["company"], "source": "wellfound",
            "job": _board_job(d.get("title"), d.get("apply_url"), "wellfound", d.get("location"),
                              d.get("compensation"), d.get("remote") in (True, "True", "true"),
                              int(d["min_exp"]) if str(d.get("min_exp", "")).isdigit() else None),
            "info": {"wellfound_url": f"https://wellfound.com/company/{slug}" if slug else None,
                     "team_size": WELLFOUND_SIZE.get(d.get("company_size"), d.get("company_size")),
                     "pitch": d.get("company_concept")},
        })
    return group_by_company(rows)


def board_companies(sources: list[str], keywords: list[str] | None = None,
                    categories: dict[str, list[str]] | None = None) -> list[dict]:
    """Companies hiring on remote job boards (Himalayas, WeWorkRemotely, Remotive, Jobicy, RemoteOK, …)."""
    from engine.discovery.scraper.feed_fetcher import fetch_all_remote_feeds

    rows = []
    for j in fetch_all_remote_feeds(sources, keywords=keywords, categories=categories):
        # skip jobs Remote Radar already found region-locked (e.g. "US only") — not open to you
        if not j.get("company") or j.get("eligible") is False:
            continue
        src = (j.get("source") or "board").lower().replace(" ", "")
        # An address in the company's own post in this month's HN "Who is hiring?" thread is an explicit
        # invitation (posters must be "committed to replying to applicants"): keep where it came from.
        email_key = "hn_post_emails" if src == "hnhiring" else "listing_emails"
        rows.append({
            "name": j["company"], "source": src,
            "job": _board_job(j.get("title"), j.get("apply_url"), src, j.get("location"), j.get("salary"),
                              True, j.get("min_exp")),
            "links": [j.get("apply_url")],
            "info": {"remote_eligible": j.get("eligible"), email_key: list(j.get("emails") or [])},
        })
    return group_by_company(rows)


def _listed(name: str, url: str, source: str, **info) -> dict | None:
    domain = normalize_domain(url)
    if not name or not domain or domain.endswith(("github.com", "github.io", "gitlab.com")):
        return None
    return {"domain": domain, "name": name, "website": f"https://{domain}", "source": source, "sources": [source],
            "board_info": {k: v for k, v in info.items() if v}}


_RIT_CARD = re.compile(r'<div data-region="([^"]*)" data-name="[^"]*" class="company-item">(.*?)</article>', re.S)


def _region_ok(region: str, regions: list[str]) -> bool:
    """Remote In Tech regions (worldwide, europe, americas-europe…) against your CI_REGIONS."""
    words = {r.lower() for r in regions} - {"remote", "anywhere"}
    words |= {"asia"} if "india" in words else set()
    return not words or "worldwide" in region or any(w in region for w in words)


def remoteintech_companies(client, regions: list[str] | None = None) -> list[dict]:
    """Remote In Tech's company directory: one public page (robots.txt allows it) with name, region and site."""
    got = client.get_page(REMOTEINTECH_URL)
    out = []
    for region, card in _RIT_CARD.findall(got[1] if got else ""):
        name = re.search(r'company-card__name"><a [^>]*>(.*?)</a>', card, re.S)
        site = re.search(r'company-card__website"><a href="([^"]+)"', card)
        if not (name and site) or not _region_ok(region, regions or []):
            continue
        c = _listed(html_lib.unescape(name.group(1)).strip(), site.group(1), "remoteintech",
                    region=region.replace("-", " & "), careers_hint=site.group(1))
        if c:
            out.append(c)
    return out


def oss_companies(client, keywords: list[str] | None = None) -> list[dict]:
    """Awesome-OSS-Companies: the data list embedded in its generated index page (one file on GitHub)."""
    raw = client.get_text(OSS_COMPANIES_URL, max_bytes=3_000_000) or ""
    start = raw.find("const COMPANIES = [")
    try:
        data, _ = json.JSONDecoder().raw_decode(raw, start + len("const COMPANIES = ")) if start >= 0 else ([], 0)
    except ValueError:
        data = []
    out = []
    for c in data if isinstance(data, list) else []:
        if not isinstance(c, dict):
            continue
        tags = [c.get("category") or "", *(c.get("tech_tags") or [])]
        matched = _matches({"tags": tags, "one_liner": c.get("description") or ""}, keywords) if keywords else []
        if keywords and not matched:
            continue
        item = _listed(str(c.get("name") or "").strip(), c.get("website_url") or "", "oss",
                       pitch=c.get("description"), open_source_repo=c.get("oss_url"), category=c.get("category"))
        if item:
            item["matched_keywords"] = matched
            out.append(item)
    out.sort(key=lambda x: -len(x["matched_keywords"]))
    return out


_UUID_TAIL = re.compile(r"(?:-\d+)?-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def techstars_companies(client) -> list[dict]:
    """Company names from the sitemap Techstars' job board publishes (robots.txt allows it, 1 request/second).
    Websites are found by the resolver; the board's undocumented JSON is never used."""
    if hasattr(client, "allowed") and not client.allowed(TECHSTARS_SITEMAP):
        return []
    xml = client.get_xml(TECHSTARS_SITEMAP) or ""
    out, seen = [], set()
    for slug in re.findall(r"<loc>https://jobs\.techstars\.com/companies/([^<]+)</loc>", xml):
        slug = slug.strip().strip("/")
        name = " ".join(w.capitalize() for w in _UUID_TAIL.sub("", slug).split("-") if w)
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append({"name": name, "domain": "", "website": "", "source": "techstars", "sources": ["techstars"],
                        "listed_jobs": [], "links": [],
                        "board_info": {"techstars_url": f"https://jobs.techstars.com/companies/{slug}"}})
    return out


def domain_companies(domains: list[str], domains_file: str | None = None) -> list[dict]:
    values = list(domains or [])
    if domains_file:
        for line in Path(domains_file).read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip()
            if line:
                values.extend(x.strip() for x in line.split(",") if x.strip())
    out, seen = [], set()
    for v in values:
        d = normalize_domain(v)
        if d and d not in seen:
            seen.add(d)
            out.append({"domain": d, "name": None, "website": f"https://{d}", "source": "domains"})
    return out


MNC_FILE = Path(__file__).parent / "data" / "mnc_india.txt"
_BOARD_ENTRY = re.compile(r"^(workday|smartrecruiters|greenhouse|lever|lever_eu|ashby|workable|personio|teamtailor|"
                          r"pinpoint|gem|polymer):([A-Za-z0-9_.:\-]+)$")


def mnc_companies(path: str | Path | None = None) -> list[dict]:
    """Companies from a list with their job boards ('Name | domain | workday:tenant:wd5:Site'), so research reads
    the board straight away: a big company's careers page rarely links its board in plain HTML."""
    file = Path(path) if path else MNC_FILE
    out, seen = [], set()
    for line in file.read_text(encoding="utf-8").splitlines():
        parts = [x.strip() for x in line.split("#")[0].split("|")]
        if len(parts) < 2 or not parts[0]:
            continue
        domain = normalize_domain(parts[1])
        if not domain or domain in seen:
            continue
        boards: dict[str, str] = {}
        for entry in parts[2:]:
            m = _BOARD_ENTRY.match(entry)
            if m:
                boards.setdefault(m.group(1), m.group(2))
        seen.add(domain)
        out.append({"domain": domain, "name": parts[0], "website": f"https://{domain}", "source": "mnc",
                    "board_info": {"ats_boards": boards}})
    return out


# ── City sources ────────────────────────────────────────────
def yc_in_city(companies: list[dict], matcher) -> list[dict]:
    """YC companies with an office in the metro, or only a state that contains it ("MH, India" for Mumbai).
    all_locations looks like "Bengaluru, KA, India; San Francisco, CA, USA"."""
    from engine.research.places import hq_texts

    return [c for c in companies if any(matcher.where(t) in ("in", "state") for _, t in hq_texts(c))]


# Wikidata classes a company's "instance of" (P31) may be: business, company, startup, software company…
WIKIDATA_BUSINESS_TYPES = ("Q4830453", "Q783794", "Q6881511", "Q1058914", "Q1589009", "Q891723", "Q129238",
                           "Q18388277", "Q1194970", "Q20057897", "Q17376040", "Q658255", "Q1254596")


def _sparql(client, query: str) -> list[dict]:
    data = client.get_json(WIKIDATA_SPARQL, params={"format": "json", "query": query}, timeout=60, retry=False,
                           headers={"Accept": "application/sparql-results+json"}) or {}
    return data.get("results", {}).get("bindings", []) if isinstance(data, dict) else []


def metro_geonames(metro, gaz=None, matcher=None, limit: int = 40) -> list[int]:
    """GeoNames ids of the metro's cities: the curated list plus every 15k+ town inside it (Potsdam for Berlin)."""
    ids = list(metro.geonames)
    if gaz is not None and matcher is not None:
        for place in gaz.near(metro.lat, metro.lon, metro.radius_km, metro.country):
            if place.id not in ids and matcher.inside(place.lat, place.lon, place.country, place.state):
                ids.append(place.id)
    return ids[:limit]


def wikidata_city_companies(client, metro, geonames: list[int], limit: int = 500) -> list[dict]:
    """Companies on Wikidata (CC0) headquartered (P159) in the metro's cities, with a website (P856).
    Two small queries: GeoNames ids → city items, then the companies (newest first: startups before old firms)."""
    if not geonames:
        return []
    ids = " ".join(f'"{int(g)}"' for g in geonames)
    cities = _sparql(client, f"SELECT ?city WHERE {{ VALUES ?gn {{ {ids} }} ?city wdt:P1566 ?gn . }}")
    qids = sorted({r["city"]["value"].rsplit("/", 1)[-1] for r in cities if r.get("city", {}).get("value")})
    if not qids:
        return []
    hqs = " ".join(f"wd:{q}" for q in qids if re.fullmatch(r"Q\d+", q))
    types = " ".join(f"wd:{t}" for t in WIKIDATA_BUSINESS_TYPES)
    query = f"""
    SELECT ?co ?coLabel ?site ?hqLabel (MAX(?inc) AS ?inception) WHERE {{
      VALUES ?hq {{ {hqs} }}
      VALUES ?type {{ {types} }}
      ?co wdt:P159 ?hq ; wdt:P856 ?site ; wdt:P31 ?type .
      FILTER NOT EXISTS {{ ?co wdt:P576 ?dissolved }}
      OPTIONAL {{ ?co wdt:P571 ?inc }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }} GROUP BY ?co ?coLabel ?site ?hqLabel ORDER BY DESC(?inception) LIMIT {int(limit)}"""
    def val(row: dict, key: str) -> str:
        return (row.get(key) or {}).get("value") or ""

    out, seen = [], set()
    for r in _sparql(client, query):
        name, hq = val(r, "coLabel"), val(r, "hqLabel")
        if re.fullmatch(r"Q\d+", name):        # no English label
            continue
        item = _listed(name, val(r, "site"), "wikidata", wikidata_id=val(r, "co").rsplit("/", 1)[-1],
                       wikidata_hq=f"{hq}, {metro.country_name}" if hq else "", founded=val(r, "inception")[:10])
        if item and item["domain"] not in seen:
            seen.add(item["domain"])
            out.append(item)
    return out


# Getro (the job-board platform behind many VC portfolio boards): public sitemap + server-rendered company pages
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', re.S)
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")


def getro_company_urls(client, board: str) -> list[str]:
    """/companies/<slug> URLs from a Getro board's sitemap (flat, or an index with sitemap_companies.xml)."""
    root = f"https://{board}"
    if hasattr(client, "allowed") and not client.allowed(root + "/sitemap.xml"):
        return []
    xml = client.get_xml(root + "/sitemap.xml") or ""
    locs = _LOC.findall(xml)
    for sub in [u for u in locs if u.endswith(".xml") and "compan" in u][:3]:
        if hasattr(client, "allowed") and not client.allowed(sub):
            continue
        locs += _LOC.findall(client.get_xml(sub) or "")
    pat = re.compile(r"https?://" + re.escape(board) + r"/companies/([^/?#]+)/?$")
    return list(dict.fromkeys(f"{root}/companies/{m.group(1)}" for u in locs if (m := pat.match(u))))


def parse_getro_company(html: str) -> dict | None:
    m = _NEXT_DATA.search(html or "")
    try:
        c = json.loads(m.group(1))["props"]["pageProps"]["company"] if m else None
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(c, dict) or not c.get("name"):
        return None
    locs = [str(x.get("name") if isinstance(x, dict) else x).strip() for x in c.get("locations") or []]
    return {"name": str(c["name"]).strip(), "website": c.get("websiteUrl") or c.get("domain") or "",
            "locations": [x for x in locs if x and x != "None"], "industries": list(c.get("industryTags") or []),
            "stage": c.get("stage") or "", "team_size": c.get("headCount") or "",
            "open_jobs": c.get("activeJobsCount")}


def getro_companies(client, boards: list[str], cache=None, budget: int = 400, matcher=None,
                    stats: dict | None = None) -> list[dict]:
    """Companies on VC portfolio boards that run on Getro. Reads each board's sitemap, then each company page
    (robots.txt-checked, Crawl-delay honoured, one board per thread). Pages are cached for 30 days in `cache`
    (a Mongo collection) and at most `budget` new pages are read per run, so a big board fills in over a few runs.
    With a city matcher, only companies with a location in (or the state of) the city are returned.
    `stats` (optional) gets {"pages_read": n, "seconds": s, "companies": n} for the log."""
    fresh_after = datetime.now(UTC) - timedelta(days=VC_CACHE_DAYS)
    left = [max(0, int(budget))]
    lock = threading.Lock()

    def take() -> bool:
        with lock:
            if left[0] <= 0:
                return False
            left[0] -= 1
            return True

    def one_board(board: str) -> list[tuple[str, str, dict]]:
        found, misses = [], 0
        for url in getro_company_urls(client, board):
            doc = cache.find_one({"_id": url}) if cache is not None else None
            if doc and _aware(doc.get("fetched_at")) >= fresh_after:
                if doc.get("company"):
                    found.append((board, url, doc["company"]))
                continue
            if not take():
                break
            got = client.get_page(url)
            company = parse_getro_company(got[1]) if got else None
            misses = 0 if company else misses + 1
            if cache is not None and got:          # a failed fetch is retried next run, not cached
                cache.replace_one({"_id": url}, {"_id": url, "board": board, "company": company,
                                                 "fetched_at": datetime.now(UTC)}, upsert=True)
            if company:
                found.append((board, url, company))
            if misses >= 5 and not found:      # a board that moved or closed: stop spending requests on it
                break
            if board in getattr(client, "blocked", ()):
                break
        return found

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, min(len(boards), 4))) as pool:
        rows = [r for part in pool.map(one_board, boards) for r in part]
    out, seen = [], set()
    for board, url, c in rows:
        if matcher is not None and not any(matcher.where(loc) in ("in", "state") for loc in c["locations"]):
            continue
        item = _listed(c["name"], c["website"], "vc", vc_board=board, vc_url=url, vc_locations=c["locations"],
                       industries=c["industries"], stage=c["stage"], team_size=c["team_size"],
                       vc_open_jobs=c["open_jobs"])
        if item and item["domain"] not in seen:
            seen.add(item["domain"])
            out.append(item)
    out.sort(key=lambda x: -(x["board_info"].get("vc_open_jobs") or 0))
    if stats is not None:
        stats.update(pages_read=max(0, int(budget)) - left[0], seconds=round(time.monotonic() - started),
                     companies=len(rows))
    return out


def _aware(dt) -> datetime:
    if not isinstance(dt, datetime):
        return datetime.min.replace(tzinfo=UTC)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
