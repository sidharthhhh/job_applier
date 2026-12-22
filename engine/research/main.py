"""
engine/research/main.py
─────────────────────────────────────────────────────────────────
Company Intel — research startups for job outreach.
For each company: basic info, founders + their LinkedIn/X/GitHub, public emails, company socials,
funding/valuation mentions and open job posts (from the company's own job board).

Only public, official or openly-licensed sources are used:
  YC open dataset (yc-oss) · company websites (robots.txt respected) · Greenhouse / Lever / Ashby
  public job-board APIs · Wikidata (CC0) · GitHub public org API.
Emails are only those publicly shown by the company — nothing is guessed.

Usage:
  python main.py --company-intel --profile sidharth                      # YC startups matching your field
  python main.py --company-intel --profile sidharth --limit 50 --regions Remote,India
  python main.py --company-intel --profile you --city Bengaluru --source all   # startups in one city
  python main.py --company-intel --domain supabase.com --domain posthog.com
  python main.py --company-intel --domains-file companies.txt
  python main.py --company-intel --status
─────────────────────────────────────────────────────────────────
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from engine.core.log import get_logger, setup_logging
from engine.core.paths import data_path
from engine.research.config import CompanyIntelConfig as Config
from engine.research.database import CompanyIntelDB
from engine.research.enrichers import relevant_jobs
from engine.research.fit import assess, sort_key
from engine.research.hn_hiring import hn_companies
from engine.research.places import (
    Matcher,
    company_city,
    find_metro,
    hq_texts,
    load_metros,
    prior,
    shared_gazetteer,
    workplace_mix,
)
from engine.research.polite_client import PoliteClient
from engine.research.research import research_company
from engine.research.resolver import DomainResolver, norm_name
from engine.research.sources import (
    LIST_SOURCES,
    board_companies,
    domain_companies,
    getro_companies,
    metro_geonames,
    mnc_companies,
    oss_companies,
    remoteintech_companies,
    techstars_companies,
    wellfound_companies,
    wikidata_city_companies,
    yc_companies,
    yc_in_city,
)

SOURCE_CHOICES = ["yc", "wellfound", "boards", "hn", *LIST_SOURCES, "vc", "wikidata", "trends", "mnc", "all"]


def trend_companies() -> list[dict]:
    """The companies behind the news of the last --tech-trends run (none when there is no recent run)."""
    from engine.trends.main import for_company_intel
    return for_company_intel()
CITY_SOURCES = ("vc", "wikidata")          # part of --source all only when --city is set

log = get_logger(__name__)

EXPORT_DIR = Path(data_path("exports"))
CSV_FIELDS = [
    "name", "domain", "website", "description", "sources", "domain_found_by", "wellfound", "yc_batch", "yc_stage", "team_size", "founded",
    "fit_score", "fit_level", "fit_reasons",
    "location", "regions", "hq_city", "city_match", "city_evidence", "founders", "founder_linkedins", "founder_x", "emails", "role_emails",
    "linkedin", "x", "github", "instagram", "crunchbase", "funding_rounds", "valuation", "market_cap_usd",
    "careers_url", "job_boards", "open_jobs", "relevant_jobs", "relevant_job_links", "job_locations", "workplace_mix",
    # company & product information
    "tagline", "industries", "overview", "products", "key_features", "pricing_model", "plans", "price_points",
    "open_source", "product_page", "pricing_page", "docs_page", "target_customers", "use_cases",
    "business_model", "tech_keywords", "candidate_fit",
    # signals (see COMPANY_INTEL.md): growth, legitimacy, news
    "open_roles_trend", "domain_age_years", "mail_provider", "dmarc", "email_services", "tranco_rank",
    "funding_news", "news", "web_mentions",
]


def _yc_locations(yc: dict) -> str:
    locs = yc.get("locations")
    if isinstance(locs, list):
        return ", ".join(str(x) for x in locs[:2])
    return ", ".join(x.strip() for x in str(locs or "").split(";")[:2] if x.strip())


def _flat_company(p: dict) -> dict:
    """Company & product columns: AI summary first, falling back to what was extracted from the site."""
    company = p.get("company") or {}
    product = p.get("product") or {}
    ai = p.get("ai_summary") or {}
    pricing = product.get("pricing") or {}
    pages = product.get("pages") or {}
    products = ai.get("products") or product.get("products") or []
    features = [f for pr in ai.get("products") or [] for f in pr.get("key_features", [])] or product.get("features") or []
    return {
        "tagline": company.get("tagline", ""),
        "industries": ", ".join(ai.get("industries") or company.get("industries") or []),
        "overview": (ai.get("overview") or company.get("overview") or "")[:500],
        "products": "; ".join(f"{x.get('name')}: {x.get('description') or ''}".strip(": ") for x in products)[:600],
        "key_features": "; ".join(features[:10]),
        "pricing_model": ai.get("pricing_model") or ", ".join(pricing.get("model") or []),
        "plans": ", ".join(pricing.get("plans") or []),
        "price_points": ", ".join(pricing.get("price_points") or []),
        "open_source": "; ".join(f"{r['name']} ({r.get('stars', 0)}★)" for r in product.get("open_source") or []),
        "product_page": pages.get("product", ""),
        "pricing_page": pages.get("pricing", ""),
        "docs_page": pages.get("docs", ""),
        "target_customers": ai.get("target_customers", ""),
        "use_cases": "; ".join(ai.get("use_cases") or []),
        "business_model": ai.get("business_model", ""),
        "tech_keywords": ", ".join(ai.get("tech_keywords") or []),
        # written for one profile's role — only shown to that profile
        "candidate_fit": ai.get("candidate_fit", "") if ai.get("candidate_profile") == Config.PROFILE_NAME else "",
    }


def _city_columns(p: dict, metro_key: str | None) -> dict:
    """Where the company is based and, in a --city run, whether it belongs there (with the evidence)."""
    match = (p.get("city_matches") or {}).get(metro_key) or {} if metro_key else {}
    jobs = p.get("relevant_jobs") or p.get("jobs") or []
    locs = list(dict.fromkeys(loc for j in jobs for loc in (j.get("locations") or [j.get("location")]) if loc))
    hq = match.get("hq") or p.get("wikidata_hq") or next((t for _, t in hq_texts(p)), "")
    return {"hq_city": hq, "city_match": match.get("match", ""), "city_evidence": match.get("evidence", ""),
            "job_locations": " | ".join(locs[:8]) + (f" (+{len(locs) - 8} more)" if len(locs) > 8 else ""),
            "workplace_mix": match.get("workplace_mix") or workplace_mix(jobs)}


def add_fit(p: dict, metro_key: str | None = None) -> dict:
    p["fit"] = assess(p, Config, metro_key)
    return p


def _flat(p: dict, metro_key: str | None = None) -> dict:
    fit = (p.get("fit") or add_fit(p, metro_key)["fit"])
    yc = p.get("yc") or {}
    founders = p.get("founders") or []
    rounds = (p.get("funding") or {}).get("rounds") or []
    val = (p.get("funding") or {}).get("valuation") or {}
    rel = p.get("relevant_jobs") or []
    return {
        "name": p.get("name"), "domain": p.get("domain"), "website": p.get("website"),
        "description": (p.get("description") or "")[:200],
        "sources": ", ".join(x for x in (p.get("sources") or [p.get("source")]) if x),
        "domain_found_by": p.get("domain_resolved_by") or "",
        "wellfound": (p.get("socials") or {}).get("wellfound", ""),
        "yc_batch": yc.get("batch"), "yc_stage": yc.get("stage"),
        "team_size": yc.get("team_size") or p.get("employees"), "founded": p.get("founded"),
        "fit_score": fit["score"], "fit_level": fit["level"], "fit_reasons": "; ".join(fit["reasons"]),
        "location": p.get("location") or _yc_locations(yc),
        "regions": ", ".join(yc.get("regions") or []),
        "founders": "; ".join(f"{f['name']} ({f.get('title', '')})" for f in founders),
        "founder_linkedins": "; ".join(f["links"]["linkedin"] for f in founders if f.get("links", {}).get("linkedin")),
        "founder_x": "; ".join(f["links"]["x"] for f in founders if f.get("links", {}).get("x")),
        "emails": "; ".join(e["email"] for e in p.get("emails", [])),
        "role_emails": "; ".join(e["email"] for e in p.get("emails", []) if e["type"] == "role"),
        **{k: (p.get("socials") or {}).get(k, "") for k in ("linkedin", "x", "github", "instagram", "crunchbase")},
        "funding_rounds": "; ".join(f"{r['round']} {r['amount']:,.0f}" for r in rounds),
        "valuation": f"{val['amount']:,.0f}" if val else "",
        "market_cap_usd": (p.get("funding") or {}).get("market_cap_usd") or "",
        "careers_url": p.get("careers_url") or "",
        "job_boards": ", ".join(f"{k}:{v}" for k, v in (p.get("job_boards") or {}).items()),
        "open_jobs": len(p.get("jobs") or []), "relevant_jobs": len(rel),
        "relevant_job_links": " | ".join(f"{j['title']} → {j['url']}" for j in rel[:5]),
        **_city_columns(p, metro_key),
        **_flat_company(p),
        **_flat_signals(p),
    }


def trend_text(t: dict | None) -> str:
    """{'open_now': 18, 'open_before': 12, 'since': '2026-10-01', 'new_roles': 7} → '12 → 18 open roles since 2026-10-01 (7 new)'."""
    if not t:
        return ""
    new = f" ({t['new_roles']} new)" if t.get("new_roles") else ""
    return f"{t['open_before']} → {t['open_now']} open roles since {t['since']}{new}"


def _flat_signals(p: dict) -> dict:
    s = p.get("signals") or {}
    dns = s.get("dns") or {}
    news = lambda items: " | ".join(f"{i.get('date', '')} {i.get('title', '')} ({i.get('site', '')}) → {i.get('url', '')}"  # noqa: E731
                                    for i in (items or [])[:3])
    return {
        "open_roles_trend": trend_text(p.get("job_trend")),
        "domain_age_years": (s.get("domain_age") or {}).get("age_years", ""),
        "mail_provider": dns.get("mail_provider", ""),
        "dmarc": dns.get("dmarc", ""),
        "email_services": ", ".join(dns.get("spf_services") or []),
        "tranco_rank": s.get("tranco_rank", ""),
        "funding_news": news(s.get("funding_news")),
        "news": news(s.get("news")),
        "web_mentions": news(s.get("web_mentions")),
    }


JOB_CSV_FIELDS = ["company", "domain", "title", "location", "all_locations", "workplace", "min_experience_years",
                  "level", "posted", "board", "apply_url", "careers_url"]


def job_rows(profiles: list[dict]) -> list[dict]:
    """One row per open role that fits you, newest first: where to apply on the company's own site."""
    rows = []
    for p in profiles:
        for j in p.get("relevant_jobs") or []:
            exp = j.get("min_experience")
            rows.append({
                "company": p.get("name") or p.get("domain") or "", "domain": p.get("domain") or "",
                "title": j.get("title") or "", "location": j.get("location") or "",
                "all_locations": "; ".join(j.get("locations") or []), "workplace": j.get("workplace") or
                ("remote" if j.get("remote") else ""), "min_experience_years": "" if exp is None else exp,
                "level": j.get("level") or "", "posted": str(j.get("posted_at") or "")[:10], "board": j.get("board") or "",
                "apply_url": j.get("url") or "", "careers_url": p.get("careers_url") or "",
            })
    rows.sort(key=lambda r: r["posted"], reverse=True)
    return rows


def export_jobs(profiles: list[dict], tag: str, stamp: str) -> Path | None:
    """company_intel_jobs_<tag>_<stamp>.csv: the roles that fit you with their apply links (None when there are none)."""
    rows = job_rows(profiles)
    if not rows:
        return None
    path = EXPORT_DIR / f"company_intel_jobs_{tag}_{stamp}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=JOB_CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)
    return path


def export(profiles: list[dict], tag: str, metro_key: str | None = None) -> tuple[Path, Path]:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    csv_path = EXPORT_DIR / f"company_intel_{tag}_{stamp}.csv"
    json_path = EXPORT_DIR / f"company_intel_{tag}_{stamp}.json"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig: opens cleanly in Excel
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for p in profiles:
            w.writerow(_flat(p, metro_key))
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(profiles, f, indent=2, default=str, ensure_ascii=False)
    jobs_path = export_jobs(profiles, tag, stamp)
    if jobs_path:
        log.info(f"[Company Intel] 🔗 {sum(len(p.get('relevant_jobs') or []) for p in profiles)} roles that fit you, "
                 f"with apply links → {jobs_path}")
    return csv_path, json_path


# ── --city ──────────────────────────────────────────────────
_PRIOR_RANK = {"in": 0, "state": 1, "unknown": 2, "elsewhere": 3}
CITY_EXPORT = ("yes", "likely")


def city_matcher(city: str) -> Matcher:
    """The metro for --city: the built-in list first (Bengaluru, Delhi NCR, …), then any city on GeoNames."""
    try:
        metros = load_metros(Config.METROS_FILE or None)
    except (OSError, ValueError, KeyError) as err:
        log.error(f"[CLI ERROR] Could not read the metro list {Config.METROS_FILE or ''} ({err})")
        sys.exit(2)
    log.info("[Company Intel] Loading the place list (GeoNames, refreshed monthly)...")
    gaz = shared_gazetteer()
    if gaz is None:
        log.warning("[Company Intel] ⚠️ Place list unavailable (download failed): only the built-in cities and "
                    "their area names are matched this run")
    metro = find_metro(city, gaz, metros)
    if metro is None:
        log.error(f"[CLI ERROR] Unknown city: {city!r}. Use its English name, or add a country, e.g. --city 'Cambridge, US'")
        sys.exit(2)
    states = f", state: {', '.join(s.title() for s in metro.states)}" if metro.states else ""
    log.info(f"[Company Intel] 📍 City: {metro.name}, {metro.country_name} ({metro.radius_km:.0f} km around the centre{states})")
    return Matcher(metro, gaz)


def decide_city(p: dict, matcher: Matcher) -> dict:
    """company_city() plus the job mix, as stored on the profile under city_matches[<metro>]."""
    out = company_city(p, matcher, Config.CITY_MODE, Config.INCLUDE_REMOTE)
    out["workplace_mix"] = workplace_mix(p.get("relevant_jobs") or p.get("jobs") or p.get("listed_jobs") or [], matcher)
    out["mode"], out["checked_at"] = Config.CITY_MODE, datetime.now(UTC)
    return out


def rank_by_city(companies: list[dict], matcher: Matcher) -> list[dict]:
    """Before research: companies the sources place in the city first, then the state, then unknown.
    Companies the sources place elsewhere are dropped (kept with --city-mode jobs: they may hire there)."""
    counts: dict[str, int] = {}
    kept = []
    for c in companies:
        c["city_prior"] = prior(c, matcher)
        counts[c["city_prior"]] = counts.get(c["city_prior"], 0) + 1
        if c["city_prior"] != "elsewhere" or Config.CITY_MODE == "jobs":
            kept.append(c)
    kept.sort(key=lambda c: _PRIOR_RANK[c["city_prior"]])
    city = matcher.metro.name
    log.info(f"[Company Intel] 📍 {counts.get('in', 0)} in {city}, {counts.get('state', 0)} in the state, "
             f"{counts.get('unknown', 0)} unknown (checked after research), {counts.get('elsewhere', 0)} elsewhere"
             f"{' (kept: --city-mode jobs)' if Config.CITY_MODE == 'jobs' else ' (skipped)'}")
    return kept


def _print_profile(i: int, n: int, p: dict, metro_key: str | None = None) -> None:
    founders = ", ".join(f["name"] for f in p["founders"][:3]) or "—"
    emails = ", ".join(e["email"] for e in p["emails"][:3]) or "—"
    jobs = len(p["relevant_jobs"])
    fit = (p.get("fit") or {}).get("score")
    log.info(f"[{i:>3}/{n}] {p.get('name') or p['domain']:<28} | founders: {founders[:40]:<40} | "
          f"emails: {emails[:45]:<45} | relevant jobs: {jobs}" + (f" | fit {fit}" if fit is not None else ""))
    what = (p.get("ai_summary") or {}).get("one_liner") or (p.get("company") or {}).get("tagline") or p.get("description")
    if what:
        log.info(f"          ↳ {what[:150]}")
    match = (p.get("city_matches") or {}).get(metro_key) if metro_key else None
    if match:
        icon = {"yes": "📍", "likely": "❔"}.get(match["match"], "✖")
        log.info(f"          {icon} {match['match']}: {match.get('evidence') or 'no sign of ' + match['city']}")


def _merge(groups: list[list[dict]]) -> list[dict]:
    """One entry per company across YC / Wellfound / boards (matched by domain or normalised name)."""
    by_key: dict[str, dict] = {}
    unique: list[dict] = []
    for group in groups:
        for c in group:
            name_key = "name:" + norm_name(c.get("name", ""))
            cur = (by_key.get(c["domain"]) if c.get("domain") else None) or by_key.get(name_key)
            if cur is None:
                c.setdefault("sources", [c.get("source")])
                unique.append(c)
                by_key[name_key] = c
                if c.get("domain"):
                    by_key[c["domain"]] = c
                continue
            for src in c.get("sources") or [c.get("source")]:
                if src not in cur.setdefault("sources", [cur.get("source")]):
                    cur["sources"].append(src)
            urls = {j.get("url") for j in cur.setdefault("listed_jobs", [])}
            cur["listed_jobs"].extend(j for j in c.get("listed_jobs", []) if j.get("url") not in urls)
            cur.setdefault("links", []).extend(c.get("links", []))
            for k, v in (c.get("board_info") or {}).items():
                cur.setdefault("board_info", {}).setdefault(k, v)
            cur["matched_jobs"] = max(cur.get("matched_jobs", 0), c.get("matched_jobs", 0))
            if not cur.get("domain") and c.get("domain"):
                cur.update(domain=c["domain"], website=c.get("website"))
                by_key[c["domain"]] = cur
    return unique


def add_tranco_ranks(profiles: list[dict], db=None, path: str | None = None, download=None) -> int:
    """Tranco top-1M rank for this run's companies (list read locally, refreshed at most once a day)."""
    from engine.research import open_signals

    path = path or open_signals.tranco_file()
    if not open_signals.refresh_tranco(path, download):
        log.info("[Company Intel] Tranco list unavailable (download failed); ranks skipped")
        return 0
    ranks = open_signals.tranco_ranks(path, {p["domain"] for p in profiles if p.get("domain")})
    for p in profiles:
        if p.get("domain") in ranks:
            p.setdefault("signals", {})["tranco_rank"] = ranks[p["domain"]]
            if db is not None:
                db.upsert(p)
    log.info(f"[Company Intel] Tranco list (tranco-list.eu): {len(ranks)} of {len(profiles)} companies in the top 1M")
    return len(ranks)


def collect_companies(client, db, args, matcher: Matcher | None = None) -> list[dict]:
    want = Config.SOURCE
    if want == "all":
        use = {"yc", "wellfound", "boards", "hn", *LIST_SOURCES, "trends", *(CITY_SOURCES if matcher else ())}
    else:
        use = {want}
    if "wikidata" in use and matcher is None:
        log.error("[CLI ERROR] --source wikidata lists the companies based in one city: add --city, e.g. --city Bengaluru")
        sys.exit(2)
    city = matcher.metro.name if matcher else ""
    groups = []
    if "yc" in use:
        log.info("")
        log.info("[Company Intel] Loading YC open dataset (yc-oss)...")
        # with a city, the city replaces CI_REGIONS
        yc = yc_companies(client, Config.COMPANY_KEYWORDS, [] if matcher else Config.REGIONS, Config.ONLY_HIRING,
                          Config.MAX_TEAM_SIZE)
        if matcher:
            yc = yc_in_city(yc, matcher)
            log.info(f"[Company Intel]   YC: {len(yc)} companies with an office in {city} (or its state) match your keywords")
        else:
            log.info(f"[Company Intel]   YC: {len(yc)} companies match your keywords/regions")
        groups.append(yc)
    if "vc" in use:
        boards = Config.VC_BOARDS
        log.info(f"[Company Intel]   Reading VC portfolio boards ({', '.join(boards)}), 1 page/second per board...")
        stats: dict = {}
        vc = getro_companies(client, boards, db.client[Config.MONGO_DB]["getro_companies"], Config.VC_PAGES_PER_RUN,
                             matcher, stats)
        log.info(f"[Company Intel]   VC boards: {len(vc)} companies{' in ' + city if matcher else ''} "
                 f"(of {stats.get('companies', 0)} read; {stats.get('pages_read', 0)} new pages this run, "
                 f"the rest from the 30-day cache)")
        groups.append(vc)
    if "wikidata" in use and matcher is not None:
        log.info(f"[Company Intel]   Asking Wikidata for companies headquartered in {city}...")
        wd = wikidata_city_companies(client, matcher.metro, metro_geonames(matcher.metro, matcher.gaz, matcher))
        log.info(f"[Company Intel]   Wikidata: {len(wd)} companies based in {city} (newest first)")
        groups.append(wd)
    if "mnc" in use:          # not part of --source all: big companies, many jobs each
        mnc = mnc_companies(Config.MNC_FILE or None)
        log.info(f"[Company Intel]   Large companies ({Config.MNC_FILE or 'the built-in India list'}): {len(mnc)}, each "
                 f"with its job board; big boards are read for {', '.join(Config.JOB_COUNTRIES) or 'every country'}")
        groups.append(mnc)
    if "trends" in use:
        tr = trend_companies()
        log.info(f"[Company Intel]   Tech Trends: {len(tr)} startups / funded companies from the last --tech-trends run"
                 + ("" if tr else " (none: run --tech-trends first)"))
        groups.append(tr)
    # Company lists (who exists, not who is hiring): research checks each one's job board afterwards
    for name, label, load in (
        ("remoteintech", "Remote In Tech (remote-friendly companies)", lambda: remoteintech_companies(
            client, [] if matcher else Config.REGIONS)),
        ("oss", "Awesome-OSS-Companies (commercial open source)", lambda: oss_companies(client, Config.COMPANY_KEYWORDS)),
        ("techstars", "Techstars job board (company sitemap)", lambda: techstars_companies(client)),
    ):
        if name in use:
            found = load()
            log.info(f"[Company Intel]   {label}: {len(found)} companies")
            groups.append(found)
    hiring_groups = []
    if "wellfound" in use:
        wf = wellfound_companies(db.client[Config.MONGO_DB]["wf_scraped_jobs"])
        log.info(f"[Company Intel]   Wellfound (already scraped by the Wellfound automator): {len(wf)} companies")
        hiring_groups.append(wf)
    if "boards" in use:
        from engine.discovery.scraper.feed_fetcher import FETCHERS

        raw = getattr(args, "sources", None) or ",".join(Config.BOARDS)
        boards = [b.strip().lower() for b in raw.split(",") if b.strip()]
        unknown = [b for b in boards if b not in FETCHERS]
        if unknown:
            log.error(f"[CLI ERROR] Unknown job board(s): {', '.join(unknown)}. Available: {', '.join(FETCHERS)}")
            sys.exit(2)
        if "hn" in use:       # the HN source reads the same threads in full: no second, thinner pass
            boards = [b for b in boards if b != "hn_hiring"]
        if boards:
            log.info(f"[Company Intel]   Fetching remote job boards: {', '.join(boards)}")
            bc = board_companies(boards, keywords=Config.BOARD_SEARCH_KEYWORDS, categories=Config.BOARD_CATEGORIES)
            log.info(f"[Company Intel]   Boards: {len(bc)} companies")
            hiring_groups.append(bc)
    if "hn" in use:
        months = Config.HN_MONTHS
        log.info(f'[Company Intel]   Reading Hacker News "Who is hiring?" (last {months} monthly '
                 f"thread{'s' if months != 1 else ''}, official HN Search API)...")
        hn_stats: dict = {}
        hn = hn_companies(client, months, [] if matcher else Config.REGIONS, matcher, hn_stats)
        where = f"in or near {city}, or remote open to you" if matcher else ", ".join(Config.REGIONS) or "anywhere"
        log.info(f"[Company Intel]   HN Who is hiring: {len(hn)} companies open to you ({where}) "
                 f"of {hn_stats.get('posts', 0)} posts; {sum(1 for c in hn if c.get('domain'))} with their website "
                 f"in the post")
        hiring_groups.append(hn)
    # Wellfound / board companies: keep only those hiring for YOUR roles, most relevant openings first
    for g in hiring_groups:
        kept = []
        for c in g:
            c["matched_jobs"] = len(relevant_jobs(c.get("listed_jobs", []), Config.JOB_KEYWORDS, Config.MAX_JOB_EXPERIENCE))
            if c["matched_jobs"]:
                kept.append(c)
        groups.append(kept)
    merged = _merge(groups)
    merged.sort(key=lambda c: (-c.get("matched_jobs", 0), -len(c.get("sources") or []), -len(c.get("matched_keywords") or [])))
    log.info(f"[Company Intel] {len(merged)} companies after merging sources (hiring for your roles first)")
    if matcher is not None:
        merged = rank_by_city(merged, matcher)
    return merged


def run_followups(args, db) -> bool:
    """--followups / --mark-replied / --followed-up / --stop-followup / --snooze. True when one ran (then exit)."""
    marks = [("replied", args.mark_replied), ("followed-up", args.followed_up), ("stop", args.stop_followup),
             ("snooze", args.snooze)] if hasattr(args, "mark_replied") else []
    if not (getattr(args, "followups", False) or any(v for _, v in marks)):
        return False
    from engine.core.config import Config as BaseConfig
    from engine.mail.sent_registry import SentRegistry
    from engine.research.outreach import followups
    from engine.research.outreach.storage import OutreachStore

    store = OutreachStore(db.client[Config.MONGO_DB])
    days = max(1, int(getattr(args, "followup_days", 7)))
    for action, domains in marks:
        for dom in domains or []:
            dom = dom.strip().lower()
            ok = followups.mark(store, dom, action, days)
            log.info(f"[Follow-ups] {'✅' if ok else 'ℹ️  not emailed yet:'} {dom} → {action}")
    if getattr(args, "followups", False):
        registry = SentRegistry(BaseConfig.MONGO_URI, [BaseConfig.MONGO_DB])
        try:
            items = followups.due(store, days, blocked=registry.blocked)
        finally:
            registry.close()
        log.info(f"[Follow-ups] {len(items)} sent email(s) with no reply after {days}+ days (nothing is sent by this command)")
        for d in items[:10]:
            log.info(f"  {d.get('company') or d['domain']:<28} {d.get('email', ''):<34} {d['days_waiting']}d, "
                     f"follow-up #{d['followup_number']}")
        if items:
            log.info(f"[Follow-ups] 📄 {followups.export(items, EXPORT_DIR)}  (has a note you can paste on the original thread)")
            log.info("[Follow-ups] After you reply/nudge: --mark-replied DOMAIN | --followed-up DOMAIN | --stop-followup DOMAIN")
    return True


def reuse_for_city(db, companies: list[dict], matcher: Matcher) -> list[dict]:
    """Companies researched recently (skipped this run): decide the city from their saved research, so they still
    reach this city's export. What this run's sources know (YC office, VC board city, Wikidata HQ) is added first."""
    key = matcher.metro.key
    by_domain = {c["domain"]: c for c in companies}
    out = []
    for doc in db.col.find({"domain": {"$in": list(by_domain)}}, {"_id": 0}) if by_domain else []:
        fresh = by_domain[doc["domain"]]
        info = doc.get("board_info") or {}
        doc["board_info"] = info
        for k, v in (fresh.get("board_info") or {}).items():
            info.setdefault(k, v)
        doc["yc"] = doc.get("yc") or fresh.get("yc")
        decision = decide_city(doc, matcher)
        doc["city_matches"] = {**(doc.get("city_matches") or {}), key: decision}
        db.col.update_one({"domain": doc["domain"]}, {"$set": {f"city_matches.{key}": decision, "board_info": info}})
        out.append(doc)
    return out


def export_city(profiles: list[dict], reused: list[dict], tag: str, matcher: Matcher) -> tuple[Path, Path]:
    """A --city run exports only companies based or hiring in the city ("likely" = only the state is known)."""
    key, city = matcher.metro.key, matcher.metro.name
    every = profiles + [r for r in reused if r.get("domain") not in {p.get("domain") for p in profiles}]
    rows = [p for p in every if ((p.get("city_matches") or {}).get(key) or {}).get("match") in CITY_EXPORT]
    yes = sum(1 for p in rows if p["city_matches"][key]["match"] == "yes")
    log.info("")
    log.info(f"[Company Intel] 📍 {city}: {yes} companies based or hiring there, {len(rows) - yes} likely "
             f"(only the state is known: check them). {len(every) - len(rows)} others are saved but not exported"
             + (f"; {len(reused)} came from earlier research" if reused else ""))
    for p in rows:
        add_fit(p, key)
    rows.sort(key=lambda p: (p["city_matches"][key]["match"] != "yes", *sort_key(p)))
    csv_path, json_path = export(rows, tag, key)
    if not profiles:
        log.info(f"📄 {csv_path}\n📄 {json_path}")
    return csv_path, json_path


def run_pipeline(args=None):
    if args is None:
        args = parse_args()
    Config.load(getattr(args, "profile", None))
    if getattr(args, "limit", None):
        Config.LIMIT = int(args.limit)
    if getattr(args, "regions", None):
        Config.REGIONS = [r.strip() for r in args.regions.split(",") if r.strip()]
    if getattr(args, "keywords", None):
        Config.COMPANY_KEYWORDS = [k.strip().lower() for k in args.keywords.split(",") if k.strip()]
    if getattr(args, "all_companies", False):
        Config.ONLY_HIRING = False
    if getattr(args, "source", None):
        Config.SOURCE = args.source
    if getattr(args, "no_ai", False):
        Config.AI_SUMMARY = False
    if getattr(args, "city", None) is not None:
        Config.CITY = args.city.strip()
    if getattr(args, "city_mode", None):
        Config.CITY_MODE = args.city_mode
    if getattr(args, "include_remote", False):
        Config.INCLUDE_REMOTE = True
    # --review / --send / --assisted-batch only make sense for outreach: never start a research run by accident
    if getattr(args, "review", False) or getattr(args, "send", False) or getattr(args, "assisted_batch", None):
        args.outreach = True

    if getattr(args, "setup", False):
        from engine.core.config import Config as BaseConfig
        from engine.research.setup_check import print_report, run_checks

        rows = run_checks(BaseConfig, Config, lambda: CompanyIntelDB(Config.MONGO_URI, Config.MONGO_DB, Config.COLLECTION,
                                                                     Config.STORAGE))
        sys.exit(0 if print_report(rows, log) else 1)

    try:
        db = CompanyIntelDB(Config.MONGO_URI, Config.MONGO_DB, Config.COLLECTION, Config.STORAGE)
    except Exception as e:
        log.warning(f"[Company Intel] ❌ MongoDB not reachable ({e}). Start it with: docker start mongodb "
                    "(or set CI_STORAGE=local to research without it)")
        sys.exit(1)
    needs_mongo = (getattr(args, "outreach", False) or getattr(args, "followups", False) or getattr(args, "review", False)
                   or getattr(args, "send", False))
    if db.local and needs_mongo:
        log.error("[CLI ERROR] Emailing and follow-ups need MongoDB (its record of who you already emailed). "
                  "Start it with: docker start mongodb")
        db.close()
        sys.exit(2)

    if run_followups(args, db):
        db.close()
        return

    matcher = city_matcher(Config.CITY) if Config.CITY and not getattr(args, "status", False) else None
    metro_key = matcher.metro.key if matcher else None

    if getattr(args, "outreach", False):
        from engine.core.config import Config as BaseConfig
        from engine.research.outreach.pipeline import run_outreach

        profiles: list[dict] = list(db.col.find({"email_count": {"$gt": 0}}, {"_id": 0}).sort(
            [("relevant_job_count", -1), ("email_count", -1)]))
        log.info(f"[Outreach] {len(profiles)} researched companies have public emails (profile: {BaseConfig.PROFILE_NAME})")
        if matcher is not None:
            before = len(profiles)
            profiles = [p for p in profiles if company_city(p, matcher, Config.CITY_MODE, Config.INCLUDE_REMOTE)["match"]
                        in CITY_EXPORT]
            log.info(f"[Outreach] 📍 {len(profiles)} of {before} are based or hiring in {matcher.metro.name} (--city)")
        run_outreach(Config, BaseConfig, db.client[Config.MONGO_DB], profiles,
                     dry_run=bool(getattr(args, "dry_run", False)) or BaseConfig.DRY_RUN,
                     limit=getattr(args, "limit", None), redraft=bool(getattr(args, "redraft", False)),
                     export_dir=EXPORT_DIR, batch=getattr(args, "assisted_batch", None),
                     answers=getattr(args, "answers", None), review=bool(getattr(args, "review", False)),
                     send=bool(getattr(args, "send", False)))
        db.close()
        return
    if getattr(args, "status", False):
        s = db.stats()
        log.info(f"\n📊 COMPANY INTEL ({Config.MONGO_DB}.{Config.COLLECTION})")
        for k, v in s.items():
            log.info(f"  {k.replace('_', ' ').title():<20}: {v}")
        db.close()
        return
    if getattr(args, "export_only", False):
        profiles = db.all_profiles()
        if matcher is not None:
            for p in profiles:
                p["city_matches"] = {**(p.get("city_matches") or {}), metro_key: decide_city(p, matcher)}
            profiles = [p for p in profiles if p["city_matches"][metro_key]["match"] in CITY_EXPORT]
        for p in profiles:
            add_fit(p, metro_key)
        profiles.sort(key=sort_key)
        csv_path, json_path = export(profiles, f"all_{metro_key}" if metro_key else "all", metro_key)
        log.info(f"[Company Intel] 📄 Exported {len(profiles)} companies → {csv_path}\n                                   {json_path}")
        db.close()
        return

    Config.display()
    client = PoliteClient(Config.USER_AGENT, Config.REQUEST_TIMEOUT, Config.DELAY_PER_REQUEST)

    domains = list(getattr(args, "domain", None) or [])
    domains_file = getattr(args, "domains_file", None)
    if domains or domains_file:
        companies, tag = domain_companies(domains, domains_file), "domains"
    else:
        companies, tag = collect_companies(client, db, args, matcher), Config.SOURCE
    if metro_key:
        tag = f"{tag}_{metro_key}"

    recent = set() if getattr(args, "refresh", False) else db.recently_researched(Config.REFRESH_DAYS)
    before = len(companies)
    reused = reuse_for_city(db, [c for c in companies if c.get("domain") in recent], matcher) if matcher else []
    companies = [c for c in companies if not c.get("domain") or c["domain"] not in recent]
    if before - len(companies):
        log.info(f"[Company Intel] Skipping {before - len(companies)} researched in the last {Config.REFRESH_DAYS} days (use --refresh)"
                 + (f"; their saved research is checked against {matcher.metro.name} instead" if matcher else ""))
    companies = companies[: Config.LIMIT]
    if not companies:
        if reused and matcher is not None:
            export_city([], reused, tag, matcher)
        else:
            log.info("[Company Intel] Nothing to research.")
        db.close()
        return

    from engine.research.search import from_config as web_search_from_config

    web = web_search_from_config(client, Config)          # None unless you set a search key
    Config.WEB_SEARCH = web
    resolver = DomainResolver(client, db.client[Config.MONGO_DB]["company_domain_cache"],
                              search=web.find_domains if web else None)
    claimed: set[str] = {c["domain"] for c in companies if c.get("domain")}
    claim_lock = threading.Lock()

    def work(company: dict):
        """Find the website (if a board only gave a name), then research it."""
        if not company.get("domain"):
            dom, how = resolver.resolve(company["name"], company.get("links"))
            if not dom:
                return None
            if dom in recent:
                return "recent"
            with claim_lock:   # two board names → same website: research it once
                if dom in claimed:
                    return "duplicate"
                claimed.add(dom)
            company["domain"], company["website"], company["domain_resolved_by"] = dom, f"https://{dom}", how
        return research_company(company, client, Config)

    log.info("")
    log.info(f"[Company Intel] Researching {len(companies)} companies ({Config.WORKERS} in parallel)...")
    log.info("")
    started = datetime.now()
    profiles = []
    unresolved, skipped_recent = [], 0
    with ThreadPoolExecutor(max_workers=Config.WORKERS) as pool:
        futures = {pool.submit(work, c): c for c in companies}
        for i, fut in enumerate(as_completed(futures), 1):
            company = futures[fut]
            label = company.get("domain") or company.get("name")
            try:
                p = fut.result()
            except Exception as err:  # one bad site never stops the run
                log.info(f"[{i:>3}/{len(companies)}] {label:<28} | ERROR {err}")
                continue
            if p is None:
                unresolved.append(company)
                log.info(f"[{i:>3}/{len(companies)}] {company['name'][:28]:<28} | website not found (listed jobs kept in export)")
                continue
            if p in ("recent", "duplicate"):
                skipped_recent += 1
                continue
            if Config.TRACK_JOBS:
                try:
                    p["job_trend"] = db.record_jobs(p["domain"], p.get("jobs") or [], len(p.get("relevant_jobs") or []))
                except Exception as err:     # a trend is a nice-to-have: never lose the profile over it
                    p.setdefault("errors", []).append(f"job trend: {err}")
            if matcher is not None:          # keep the answers for other cities from earlier runs
                stored = db.col.find_one({"domain": p["domain"]}, {"_id": 0, "city_matches": 1}) or {}
                p["city_matches"] = {**(stored.get("city_matches") or {}), metro_key: decide_city(p, matcher)}
            add_fit(p, metro_key)
            db.upsert(p)          # saved as soon as it's done (safe to Ctrl+C)
            profiles.append(p)
            _print_profile(i, len(companies), p, metro_key)
    if Config.USE_TRANCO and profiles:
        add_tranco_ranks(profiles, db)
    if web is not None:
        log.info(f"[Company Intel] Web search ({web.provider}): {web.used} of {web.max_per_run} searches used this run")
    if skipped_recent:
        log.info(f"[Company Intel] Skipped {skipped_recent} whose website was researched recently or already in this run")
    if unresolved:
        log.info("")
        log.info(f"[Company Intel] {len(unresolved)} companies had no findable website; their listed jobs are in the export.")
        for c in unresolved:   # export-only rows (not stored: no domain to key on)
            rel = relevant_jobs(c.get("listed_jobs", []), Config.JOB_KEYWORDS, Config.MAX_JOB_EXPERIENCE)
            info = c.get("board_info") or {}
            row = {
                "name": c["name"], "domain": "", "website": "", "sources": c.get("sources") or [c.get("source")],
                "description": info.get("pitch"), "employees": info.get("team_size"), "domain_resolved_by": "not-found",
                "emails": [{"email": e, "type": "external", "found_on": src, "mx_valid": None}
                           for key, src in (("hn_post_emails", "hn hiring post"), ("listing_emails", "job listing"))
                           for e in info.get(key) or []],
                "socials": {"wellfound": info["wellfound_url"]} if info.get("wellfound_url") else {},
                "founders": [], "funding": {}, "jobs": c.get("listed_jobs", []), "relevant_jobs": rel,
                "job_boards": {}, "careers_url": None, "yc": c.get("yc"), "board_info": info,
            }
            if matcher is not None:
                row["city_matches"] = {metro_key: decide_city(row, matcher)}
            profiles.append(row)

    for p in profiles:
        add_fit(p, metro_key)
    profiles.sort(key=sort_key)
    min_fit = int(getattr(args, "min_fit", 0) or 0)
    if min_fit:
        dropped = [p for p in profiles if p["fit"]["score"] < min_fit]
        profiles = [p for p in profiles if p["fit"]["score"] >= min_fit]
        log.info(f"[Company Intel] --min-fit {min_fit}: {len(dropped)} weaker companies left out of the export (still saved)")
    if matcher is not None:
        csv_path, json_path = export_city(profiles, reused, tag, matcher)
    else:
        csv_path, json_path = export(profiles, tag)
    elapsed = str(datetime.now() - started).split(".")[0]
    with_founders = sum(1 for p in profiles if p["founders"])
    with_emails = sum(1 for p in profiles if p["emails"])
    with_jobs = sum(1 for p in profiles if p["relevant_jobs"])
    log.info(f"""
╔══════════════════════════════════════════════════════════╗
║               COMPANY INTEL COMPLETE ✅                  ║
╠══════════════════════════════════════════════════════════╣
║  Companies researched   : {len(profiles):<30}║
║  With founders found    : {with_founders:<30}║
║  With public emails     : {with_emails:<30}║
║  With relevant open jobs: {with_jobs:<30}║
║  Time taken             : {elapsed:<30}║
╚══════════════════════════════════════════════════════════╝
📄 {csv_path}
📄 {json_path}""")
    db.close()


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Company Intel — startup, founder, email & job research")
    p.add_argument("--profile", type=str, default=None)
    p.add_argument("--source", choices=SOURCE_CHOICES, default=None,
                   help="Where companies come from (default: CI_SOURCE, normally yc): yc, wellfound, boards, "
                        "hn (Hacker News \"Who is hiring?\"), remoteintech, oss (open-source companies), techstars, "
                        "vc (VC portfolio job boards), wikidata (companies based in --city), mnc (large companies "
                        "hiring in India, with their Workday / SmartRecruiters / Greenhouse boards), or all")
    p.add_argument("--sources", type=str, default=None,
                   help="Boards for --source boards/all, e.g. himalayas,weworkremotely")
    p.add_argument("--domain", action="append", help="Research this company domain (repeatable)")
    p.add_argument("--domains-file", type=str, default=None, help="Text file with one domain per line")
    p.add_argument("--limit", "--max", type=int, default=None, help="Max companies this run")
    p.add_argument("--regions", type=str, default=None, help="YC regions, e.g. Remote,India")
    p.add_argument("--city", type=str, default=None,
                   help="Only companies based or hiring in this city, e.g. Bengaluru, Pune, Gurugram, Berlin (CI_CITY)")
    p.add_argument("--city-mode", choices=["any", "hq", "jobs"], default=None,
                   help="With --city: any = based OR hiring there (default), hq = based there, jobs = your roles open there")
    p.add_argument("--include-remote", action="store_true",
                   help="With --city: remote roles open to your country count as in the city")
    p.add_argument("--keywords", type=str, default=None, help="YC tag/industry keywords, e.g. devops,infrastructure")
    p.add_argument("--all-companies", action="store_true", help="Include YC companies not currently hiring")
    p.add_argument("--refresh", action="store_true", help="Re-research companies done recently")
    p.add_argument("--no-ai", action="store_true", help="Skip the AI company & product summary")
    p.add_argument("--outreach", action="store_true",
                   help="AI-draft emails to researched companies for YOUR review (never sent without approval); "
                        "then --review to approve, --send to send the approved ones")
    p.add_argument("--dry-run", action="store_true", help="With --outreach: draft & save emails, send nothing")
    p.add_argument("--redraft", action="store_true", help="With --outreach: rewrite drafts saved by an earlier dry run")
    p.add_argument("--review", action="store_true",
                   help="With --outreach: approve / edit / reject the drafts waiting for review (sends nothing)")
    p.add_argument("--send", action="store_true",
                   help="With --outreach: send ONLY the drafts you approved (with --dry-run: list them)")
    p.add_argument("--assisted-batch", choices=["export", "import"], default=None,
                   help="With --outreach: export a prompt pack for ChatGPT/Claude/Gemini, or import its JSON answer")
    p.add_argument("--answers", type=str, default=None, help="With --assisted-batch import: answer file (default: clipboard)")
    p.add_argument("--followups", action="store_true",
                   help="List emails you sent that got no reply after --followup-days (sends nothing)")
    p.add_argument("--followup-days", type=int, default=7, help="With --followups / --snooze: days to wait (default 7)")
    p.add_argument("--mark-replied", action="append", metavar="DOMAIN", help="They replied: stop following up (repeatable)")
    p.add_argument("--followed-up", action="append", metavar="DOMAIN", help="You sent a follow-up: restart the wait (repeatable)")
    p.add_argument("--stop-followup", action="append", metavar="DOMAIN", help="Never remind me about this company (repeatable)")
    p.add_argument("--snooze", action="append", metavar="DOMAIN", help="Hide this company for --followup-days (repeatable)")
    p.add_argument("--min-fit", type=int, default=0, metavar="N",
                   help="Leave companies with a fit score below N (0-100) out of the export (they are still saved)")
    p.add_argument("--status", "--stats", action="store_true", help="Show stored company stats and exit")
    p.add_argument("--export-only", action="store_true", help="Export everything stored to CSV/JSON and exit")
    return p.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    setup_logging("company_intel", args.profile, to_file=not getattr(args, "status", False))
    run_pipeline(args)
