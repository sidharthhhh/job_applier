"""
engine/research/research.py
Research one company: crawl a few public pages of its website (robots.txt-respecting), then enrich
with job-board APIs, Wikidata and GitHub. Produces one merged, source-attributed profile.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from engine.research import extractors as ex
from engine.research import signals
from engine.research.enrichers import (
    BOARD_NAME_URLS,
    JOB_FETCHERS,
    SEARCHABLE_BOARDS,
    github_org,
    jobs_from_jsonld,
    relevant_jobs,
    wikidata_lookup,
)

PAGE_PRIORITY = ("team", "about", "product", "pricing", "careers", "contact", "customers", "press")
MAX_SITE_FOUNDERS = 4


def _same_site(url: str, domain: str) -> bool:
    host = urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")
    return host == domain or host.endswith("." + domain)


def _probe_is_this_company(client, board: str, token: str, domain: str, name: str | None) -> bool:
    """
    A guessed board token (e.g. 'acme') may belong to a DIFFERENT company. Greenhouse and Workable expose
    the board's company name, so check it. Ashby/Lever don't — accept those only when the website's domain
    AND the company name both point at the same token.
    """
    from engine.research.resolver import norm_name

    base = norm_name(domain.split(".")[0])
    key = norm_name(name or "") or base
    if board in BOARD_NAME_URLS:
        meta = client.get_json(BOARD_NAME_URLS[board].format(token=token)) or {}
        board_name = norm_name(meta.get("name", "")) if isinstance(meta, dict) else ""
        return bool(board_name) and board_name in (key, base)
    return norm_name(token) == base and (not name or key == base)


def _security_txt_hiring(client, site_url: str) -> list[str]:
    """'Hiring:' links from the site's /.well-known/security.txt (robots-checked, tiny, optional)."""
    from urllib.parse import urljoin

    get_text = getattr(client, "get_text", None)
    if get_text is None:
        return []
    try:
        return ex.security_txt_hiring(get_text(urljoin(site_url, "/.well-known/security.txt")) or "")
    except Exception:
        return []


def _ats_candidates(domain: str, name: str | None) -> list[str]:
    """Board tokens to try when the careers page loads jobs with JavaScript (link not in HTML)."""
    base = domain.split(".")[0]
    cands = [base]
    if name:
        slug = "".join(ch for ch in name.lower() if ch.isalnum())
        cands += [slug, name.lower().replace(" ", "-")]
    return [c for c in dict.fromkeys(cands) if c and len(c) > 1]


def _merge_founders(*lists: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for lst in lists:
        for f in lst or []:
            key = f["name"].lower()
            cur = merged.setdefault(key, {"name": f["name"], "title": f.get("title") or "Founder",
                                          "links": {}, "sources": []})
            if f.get("title") and cur["title"] == "Founder":
                cur["title"] = f["title"]
            for k, v in (f.get("links") or {}).items():
                cur["links"].setdefault(k, v)
            for link in f.get("links_list", []):
                kind = "linkedin" if "linkedin.com/in/" in link else "x" if any(h in link for h in ("x.com/", "twitter.com/")) else None
                if kind:
                    cur["links"].setdefault(kind, link)
            src = f.get("source")
            if src and src not in cur["sources"]:
                cur["sources"].append(src)
    return list(merged.values())


def research_company(company: dict, client, cfg) -> dict:
    domain = company["domain"]
    start_url = company.get("website") or f"https://{domain}"
    profile = {
        "domain": domain,
        "name": company.get("name"),
        "website": start_url,
        "source": company.get("source"),
        "matched_keywords": company.get("matched_keywords", []),
        "yc": company.get("yc"),
        "sources": company.get("sources") or [company.get("source")],
        "domain_resolved_by": company.get("domain_resolved_by"),
        "board_info": company.get("board_info") or {},
        "listed_jobs": company.get("listed_jobs") or [],   # jobs seen on Wellfound / remote boards
        "description": (company.get("yc") or {}).get("one_liner") or (company.get("board_info") or {}).get("pitch"),
        "emails": [],
        "socials": {},
        "founders": [],
        "funding": {"rounds": [], "valuation": None, "market_cap_usd": None},
        "careers_url": None,
        "job_boards": {},
        "jobs": [],
        "relevant_jobs": [],
        "pages_crawled": [],
        "errors": [],
        "researched_at": datetime.now(UTC),
    }

    # ── 1. Website: homepage + a few purpose pages ─────────
    home = client.get_page(start_url)
    if not home:
        profile["errors"].append("website unreachable or disallowed by robots.txt")
        pages = []
    else:
        final_url, html = home
        profile["website"] = final_url
        pages = [(final_url, html, "home")]
        discovered = ex.discover_pages(final_url, html)
        queue: list[tuple[str, str]] = []
        for kind in PAGE_PRIORITY:
            for url in discovered.get(kind, [])[:2]:
                if url not in [q[0] for q in queue] and url.rstrip("/") != final_url.rstrip("/"):
                    queue.append((url, kind))
        if not discovered.get("careers"):
            # No careers link on the homepage: a security.txt "Hiring:" field may name the careers page / job board
            for url in _security_txt_hiring(client, final_url):
                for k, v in ex.detect_ats(url).items():
                    profile["job_boards"].setdefault(k, v)
                if _same_site(url, domain):
                    discovered["careers"] = [url]
                    queue.insert(0, (url, "careers"))
                    break
        if discovered.get("careers"):
            profile["careers_url"] = discovered["careers"][0]
        page_urls = {kind: next(iter(discovered.get(kind) or []), None) for kind in ("product", "pricing", "docs", "customers")}
        for url, kind in queue[: max(0, cfg.MAX_PAGES_PER_SITE - 1)]:
            got = client.get_page(url)
            # ignore redirects that leave the company's site (e.g. /discord → discord.com)
            if got and _same_site(got[0], domain):
                pages.append((got[0], got[1], kind))

    site_founders: list[dict] = []
    emails: dict[str, str] = {}
    jsonld: dict[str, Any] = {}
    full_text = []
    page_texts: dict[str, str] = {}          # first page of each kind → text (for the AI summary)
    meta: dict = {}
    products: list[dict] = []
    features: list[str] = []
    pricing: dict = {}
    site_jobs: list[dict] = []               # schema.org JobPosting on the careers page (fallback)
    if not home:
        page_urls = {}
    for url, html, kind in pages:
        profile["pages_crawled"].append(url)
        text = ex.html_to_text(html)
        page_texts.setdefault(kind, text[:6000])
        if kind == "home":
            meta = ex.extract_meta(html)
        for prod in ex.extract_jsonld_products(html):
            if prod["name"].lower() not in {p["name"].lower() for p in products}:
                products.append(prod)
        if kind == "product" or (kind == "home" and not page_urls.get("product")):
            for feat in ex.extract_features(html):
                if feat.lower() not in {f.lower() for f in features}:
                    features.append(feat)
        if kind == "pricing" and not pricing:
            pricing = ex.extract_pricing(text)
        for e in ex.extract_emails(html):
            emails.setdefault(e, url)
        for k, v in ex.extract_socials(html).items():
            profile["socials"].setdefault(k, v)
        for k, v in ex.detect_ats(html).items():
            profile["job_boards"].setdefault(k, v)
        if kind == "careers":
            site_jobs.extend(jobs_from_jsonld(html))
        org = ex.extract_jsonld_org(html)
        for k, v in org.items():
            jsonld.setdefault(k, v)
        # Founder names from page text only on team/about pages; a page "naming" more than
        # MAX_SITE_FOUNDERS founders is testimonials / case studies (customers' founders), not the team.
        if kind in ("team", "about"):
            found = ex.extract_founders(html)
            if 0 < len(found) <= MAX_SITE_FOUNDERS:
                for f in found:
                    f["source"] = "website"
                    site_founders.append(f)
        if kind in ("home", "about", "press"):
            full_text.append(text)

    if jsonld:
        profile["name"] = profile["name"] or jsonld.get("name")
        profile["description"] = profile["description"] or jsonld.get("description")
        profile["founded"] = jsonld.get("founding_date")
        profile["location"] = jsonld.get("location")
        profile["employees"] = jsonld.get("employees")
        for e in ex.extract_emails(str(jsonld.get("email") or "")):   # same cleaning as page emails
            emails.setdefault(e, "schema.org")
        for link in jsonld.get("same_as", []):
            for k, pat in ex.SOCIAL_PATTERNS.items():
                if pat.match(str(link)):
                    profile["socials"].setdefault(k, str(link).rstrip("/"))
    jsonld_founders = [{"name": f["name"], "links_list": f.get("links", []), "source": "schema.org"}
                       for f in jsonld.get("founders", [])]

    funding = ex.extract_funding(" ".join(full_text))
    profile["funding"].update(funding)

    # ── 1b. What they're doing NOW: their own blog / changelog feed ──
    if home and getattr(cfg, "USE_FEEDS", True):
        try:
            posts, feed_url = signals.recent_posts(client, profile["website"], home[1])
        except Exception as err:
            posts, feed_url = [], None
            profile["errors"].append(f"feed: {err}")
        if posts:
            profile["recent_posts"], profile["feed_url"] = posts, feed_url
            page_texts["updates"] = "Recent posts: " + "; ".join(f"{p['title']} ({p['date']})" for p in posts)

    # ── 2. Job boards (official public APIs) ───────────────
    prefetched: dict[str, list[dict]] = {}
    for board, token in (profile["board_info"].get("ats_boards") or {}).items():
        if board not in profile["job_boards"]:          # the company linked this board in its own HN post
            profile["job_boards"][board] = token
            profile["job_board_found_by"] = profile.get("job_board_found_by") or "hn hiring post"
    if not profile["job_boards"]:
        # Many careers pages render the job list with JavaScript, so the board link isn't in the HTML.
        # Try the company's likely board token directly on each public API (first hit wins).
        for token in _ats_candidates(domain, profile.get("name")):
            for board in ("greenhouse", "ashby", "lever"):
                try:
                    jobs = JOB_FETCHERS[board](client, token)
                except Exception:
                    jobs = []
                if jobs and _probe_is_this_company(client, board, token, domain, profile.get("name")):
                    profile["job_boards"][board] = token
                    profile["job_board_found_by"] = "api-probe (verified)"
                    prefetched[board] = jobs
                    break
            if profile["job_boards"]:
                break
    for board, token in profile["job_boards"].items():
        fetch = JOB_FETCHERS.get(board)
        if not fetch:
            continue
        try:
            if board in prefetched:
                jobs = prefetched[board]
            elif board in SEARCHABLE_BOARDS:      # big boards: only your countries / roles are read
                jobs = fetch(client, token, keywords=cfg.JOB_KEYWORDS, countries=getattr(cfg, "JOB_COUNTRIES", None))
            else:
                jobs = fetch(client, token)
        except Exception as err:  # never let one company break the batch
            profile["errors"].append(f"{board}: {err}")
            continue
        for j in jobs:
            j["board"] = board
        profile["jobs"].extend(jobs)
    if not profile["jobs"] and site_jobs:
        for j in site_jobs:
            j["board"] = "website"
        profile["jobs"].extend(site_jobs)
        profile["job_board_found_by"] = profile.get("job_board_found_by") or "careers page (schema.org)"
    # Jobs already seen on Wellfound / remote boards count too (deduped by URL)
    known = {j.get("url") for j in profile["jobs"]}
    profile["jobs"].extend(j for j in profile["listed_jobs"] if j.get("url") not in known)
    profile["relevant_jobs"] = relevant_jobs(profile["jobs"], cfg.JOB_KEYWORDS, cfg.MAX_JOB_EXPERIENCE)

    info = profile["board_info"]
    if info.get("wellfound_url"):
        profile["socials"].setdefault("wellfound", info["wellfound_url"])
    if info.get("team_size") and not profile.get("employees"):
        profile["employees"] = info["team_size"]
    for e in info.get("hn_post_emails") or []:
        emails.setdefault(str(e).lower(), "hn hiring post")
    for e in info.get("listing_emails") or []:
        emails.setdefault(str(e).lower(), "job listing")

    # ── 3. Wikidata (notable companies: founders + handles, market cap) ──
    wd = {}
    if cfg.USE_WIKIDATA:
        try:
            wd = wikidata_lookup(client, domain)
        except Exception as err:
            profile["errors"].append(f"wikidata: {err}")
    if wd:
        profile["wikidata_id"] = wd.get("wikidata_id")
        profile["founded"] = profile.get("founded") or wd.get("inception")
        profile["employees"] = profile.get("employees") or wd.get("employees")
        profile["funding"]["market_cap_usd"] = wd.get("market_cap_usd")
        profile["name"] = profile["name"] or wd.get("name")
        if wd.get("hq"):
            profile["wikidata_hq"] = wd["hq"]       # "Bengaluru, India": where it is based (--city)

    # ── 4. GitHub org (public email / X handle / blog) ─────
    gh_url = profile["socials"].get("github")
    if cfg.USE_GITHUB and gh_url:
        org = urlparse(gh_url).path.strip("/").split("/")[0]
        try:
            gh = github_org(client, org, cfg.GITHUB_TOKEN)
        except Exception as err:
            gh = {}
            profile["errors"].append(f"github: {err}")
        if gh:
            profile["github"] = gh
            if gh.get("email"):
                emails.setdefault(gh["email"].lower(), "github")
            if gh.get("twitter_username"):
                profile["socials"].setdefault("x", f"https://x.com/{gh['twitter_username']}")

    profile["founders"] = _merge_founders(wd.get("founders", []), jsonld_founders, site_founders)

    # ── 4a. Hacker News (official API): launches & the founders in their own words ──
    if getattr(cfg, "USE_HN", True):
        try:
            hn = signals.hacker_news(client, domain, profile.get("name"))
        except Exception as err:
            hn = []
            profile["errors"].append(f"hacker news: {err}")
        if hn:
            profile["hn"] = hn
            voice = next((h["founder_text"] for h in hn if h.get("founder_text")), "")
            if voice:
                page_texts["launch"] = f"Founders' own post on Hacker News: {voice}"

    # ── 4b. Company & product information ──────────────────
    yc = profile.get("yc") or {}
    profile["company"] = {k: v for k, v in {
        "tagline": meta.get("tagline"),
        "meta_description": meta.get("description"),
        "keywords": meta.get("keywords"),
        "overview": yc.get("description") or jsonld.get("description") or meta.get("description"),
        "industries": yc.get("industries") or None,
        "tags": yc.get("tags") or None,
        "stage": yc.get("stage"),
        "yc_batch": yc.get("batch"),
        "team_size": yc.get("team_size") or profile.get("employees"),
        "founded": profile.get("founded"),
        "location": profile.get("location") or yc.get("locations"),
        "logo": yc.get("logo") or meta.get("image"),
    }.items() if v}
    oss = [{"name": r["name"], "description": r.get("description"), "stars": r.get("stars"),
            "language": r.get("language"), "url": r.get("url"), "source": "github"}
           for r in (profile.get("github") or {}).get("top_repos", []) if (r.get("stars") or 0) >= 50]
    profile["product"] = {k: v for k, v in {
        "products": products or None,
        "features": features[:12] or None,
        "pricing": pricing or None,
        "open_source": oss or None,
        "pages": {k: v for k, v in page_urls.items() if v} or None,
    }.items() if v}
    if not profile["description"]:
        profile["description"] = meta.get("description") or meta.get("tagline")

    # ── 4c. AI company & product summary (only from the crawled material) ──
    if getattr(cfg, "AI_SUMMARY", False):
        try:
            from engine.research.summarize import ai_summary
            summary = ai_summary(profile, page_texts, cfg.CANDIDATE_ROLE, cfg.CANDIDATE_SKILLS)
        except Exception as err:
            summary = None
            profile["errors"].append(f"ai summary: {err}")
        if summary:
            # candidate_fit is written for THIS profile's role; other profiles sharing the DB must not reuse it
            summary["candidate_profile"] = getattr(cfg, "PROFILE_NAME", "default")
            profile["ai_summary"] = summary
            profile["description"] = profile["description"] or summary.get("one_liner")

    # ── 4d. Open signals: DNS profile, domain age, funding news, news (each optional, CI_USE_*) ──
    from engine.research import open_signals

    signals_found = open_signals.collect(client, profile, cfg)
    web = getattr(cfg, "WEB_SEARCH", None)          # only with your own search key (CI_SEARCH_PROVIDER)
    if web is not None and getattr(cfg, "SEARCH_MENTIONS", True):
        try:
            mentions = web.mentions(profile.get("name"), domain)
        except Exception as err:
            mentions = []
            profile["errors"].append(f"web search: {err}")
        if mentions:
            signals_found["web_mentions"] = mentions
    if signals_found:
        profile["signals"] = signals_found

    # ── 5. Emails: classify + optional MX check ────────────
    verify = None
    if cfg.VERIFY_EMAIL_MX:
        from engine.mail.email_verifier import check_domain_mx
        verify = check_domain_mx
    mx_cache: dict[str, bool] = {}
    for e, src in emails.items():
        dom = e.split("@", 1)[1]
        if verify and dom not in mx_cache:
            try:
                mx_cache[dom] = bool(verify(dom))
            except Exception:
                mx_cache[dom] = False
        profile["emails"].append({"email": e, "type": ex.classify_email(e, domain), "found_on": src,
                                  "mx_valid": mx_cache.get(dom) if verify else None})
    # company-domain addresses first, then role (careers@/jobs@) before others
    order = {"role": 0, "personal": 1, "external": 2}
    profile["emails"].sort(key=lambda x: (order.get(x["type"], 3), x["email"]))
    return profile
