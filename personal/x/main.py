"""
personal/x/main.py
Run a list of X searches inside the caps, and save what they find. Phase 3 builds the searches from your profile
and adds the --x-radar command; this is the part that drives the browser.

Caps (per profile = per X account): X_MAX_SEARCHES_PER_RUN searches per run, X_MAX_POSTS_PER_DAY post cards per
day across all runs, X_POSTS_PER_SEARCH / X_PEOPLE_PER_SEARCH per search. A search done in the last
X_QUERY_COOLDOWN_HOURS is skipped. --rescrape [N] searches again, top N of each, ignoring the cooldown and the
"stop at saved posts" rule. A captcha / check / rate-limit page stops the whole run; what was read is kept.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from engine.core.config import Config
from engine.core.log import get_logger
from personal.x.config import XConfig
from personal.x.database.mongo_handler import search_key
from personal.x.scraper.x_scraper import SearchResult, read_search

log = get_logger(__name__)
TAG = "[X]"


BLANK_STOP = 2                                # searches in a row that show nothing at all end the run


def _login_command() -> str:
    from personal.x.scraper.session_manager import login_command
    return login_command()


@dataclass
class RunSummary:
    searched: int = 0
    skipped_recent: int = 0
    read: int = 0
    new_posts: int = 0
    new_people: int = 0
    stopped: str = ""                         # why the run ended early ("" = all searches done)
    blocked: bool = False                     # X showed a check / error page: nothing more is opened this run
    results: list[SearchResult] = field(default_factory=list)


def rescrape_limit(value) -> int:
    """--rescrape N reads the top N of each search; a bare --rescrape uses X_RESCRAPE_MAX_POSTS."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return XConfig.RESCRAPE_MAX_POSTS


def run_searches(page, searches: list[tuple], store, rescrape=None,
                 reader: Callable[..., SearchResult] = read_search, max_per_tab: dict[str, int] | None = None,
                 prepare: Callable[[list[dict], dict], list[dict]] | None = None) -> RunSummary:
    """
    Run (tab, query[, tags]) searches in order ('latest' or 'people') on a logged-in page, saving into `store`
    (XStore) after each search. `max_per_tab` caps each tab's searches inside X_MAX_SEARCHES_PER_RUN; `prepare(posts,
    tags)` marks posts before they are saved (the prefilter). Never goes over the caps; stops at the first check page.
    """
    cfg = XConfig
    summary = RunSummary()
    redo = rescrape is not None and rescrape is not False
    recent = set() if redo else store.recently_searched(cfg.QUERY_COOLDOWN_HOURS)
    used = store.usage_today()
    left_today = max(0, cfg.MAX_POSTS_PER_DAY - int(used.get("read") or 0))
    delay = (cfg.DELAY_MIN, cfg.DELAY_MAX)
    known_ids = store.known_post_ids()
    known_handles = store.known_handles()

    per_tab: dict[str, int] = {}
    blank_in_a_row = 0
    for item in searches:
        tab, query = item[0], item[1]
        tags = item[2] if len(item) > 2 else {}
        if summary.searched >= cfg.MAX_SEARCHES_PER_RUN:
            summary.stopped = f"{cfg.MAX_SEARCHES_PER_RUN} searches (X_MAX_SEARCHES_PER_RUN) done for this run"
            break
        if search_key(tab, query) in recent:
            summary.skipped_recent += 1
            continue
        if max_per_tab is not None and per_tab.get(tab, 0) >= max_per_tab.get(tab, cfg.MAX_SEARCHES_PER_RUN):
            continue
        per_search = cfg.POSTS_PER_SEARCH if tab == "latest" else cfg.PEOPLE_PER_SEARCH
        if redo:
            per_search = min(per_search, rescrape_limit(rescrape))
        if tab == "latest":
            if left_today <= 0:
                summary.stopped = f"{cfg.MAX_POSTS_PER_DAY} posts read today (X_MAX_POSTS_PER_DAY): the rest tomorrow"
                break
            per_search = min(per_search, left_today)
        since_id = 0 if redo or tab != "latest" else int(store.search_state(tab, query).get("newest_id") or 0)

        log.info(f"{TAG} 🔎 {tab}: {query[:80]} (up to {per_search})")
        res = reader(page, query, tab=tab, limit=per_search,
                     known=set() if redo else (known_ids if tab == "latest" else known_handles),
                     since_id=since_id, stop_after_known=cfg.STOP_AFTER_KNOWN, delay=delay)
        summary.searched += 1
        per_tab[tab] = per_tab.get(tab, 0) + 1
        summary.read += res.read
        summary.results.append(res)
        if getattr(res, "blank", False) and not res.read:   # nothing loaded: not done, so not skipped next run
            log.info(f"{TAG}    0 read — {res.stopped}")
            blank_in_a_row += 1
            if blank_in_a_row >= BLANK_STOP:
                summary.stopped = (f"{BLANK_STOP} searches in a row showed nothing (no posts, no \"No results\"). "
                                   f"Look at the bot's window with {_login_command()} --open: X may want something "
                                   "from the account first. Then run again.")
                log.warning(f"{TAG} 🛑 {summary.stopped}")
                from personal.x.trial import note_current
                note_current(check=f"X showed nothing for {BLANK_STOP} searches in a row")
                break
            continue
        blank_in_a_row = 0
        if tab == "latest":
            items = prepare(res.items, tags) if prepare else res.items
            new = store.save_posts(items, query, tags)
            summary.new_posts += new
            known_ids.update(p["post_id"] for p in res.items)
            left_today -= res.read
            store.add_usage(read=res.read, searches=1)
        else:
            new = store.save_people(res.items, query, tags)
            summary.new_people += new
            known_handles.update(p["handle"].lower() for p in res.items)
            store.add_usage(searches=1)
        store.mark_search(tab, query, res.newest_id, res.read, new)
        log.info(f"{TAG}    {res.read} read, {new} new — {res.stopped or 'done'}")
        if res.error is not None:
            summary.stopped = str(res.error)
            summary.blocked = True
            log.warning(f"{TAG} 🛑 {res.error}")
            break

    if summary.skipped_recent:
        log.info(f"{TAG} ⏭️  {summary.skipped_recent} searches done in the last {cfg.QUERY_COOLDOWN_HOURS:g}h skipped "
                 "(--rescrape searches them again)")
    return summary


def run(searches: list[tuple], rescrape=None, max_per_tab: dict[str, int] | None = None,
        prepare: Callable[[list[dict], dict], list[dict]] | None = None,
        after: Callable[..., None] | None = None) -> RunSummary:
    """Open the logged-in X browser (one X run per profile at a time), run the searches, then `after(page, store,
    summary)` while the browser is still open (analysis, author profiles), close it."""
    from engine.core.run_lock import hold_run_lock
    from personal.x.database.mongo_handler import XStore
    from personal.x.scraper.session_manager import close_browser, get_authenticated_browser
    from personal.x.trial import note_error, track_run

    hold_run_lock("x", Config.PROFILE_NAME)
    store = XStore()
    playwright = context = None
    try:
        with track_run("radar", store) as rec:          # x_runs: the live trial's record of this run
            playwright, context, page = get_authenticated_browser(headless=XConfig.HEADLESS)
            if XConfig.SKIP_MEDIA:
                from personal.x.scraper.session_manager import skip_media
                skip_media(context)
                log.info(f"{TAG} 🖼️  Pictures and videos are not loaded (X_SKIP_MEDIA=false loads them)")
            from personal.x.scraper.x_scraper import warm_up
            warm_up(page, XConfig.WARMUP_SCROLLS)
            summary = run_searches(page, searches, store, rescrape=rescrape, max_per_tab=max_per_tab,
                                   prepare=prepare)
            rec.update(searched=summary.searched, read=summary.read, new_posts=summary.new_posts,
                       new_people=summary.new_people, stopped=summary.stopped)
            note_error(rec, next((r.error for r in summary.results if r.error is not None), None))
            log.info(f"{TAG} ✅ {summary.searched} searches, {summary.read} read, {summary.new_posts} new posts, "
                     f"{summary.new_people} new people" + (f" — stopped: {summary.stopped}" if summary.stopped else ""))
            if after is not None:
                after(page, store, summary)
            return summary
    finally:
        close_browser(playwright, context)
        store.close()


# ── The --x-radar command (searches from engine/radar, read here in the browser) ─────
def preview(args) -> list:
    from engine.radar import collect
    if getattr(args, "profile", None) and args.profile != Config.PROFILE_NAME:
        Config.load(args.profile)
    return collect.preview(XConfig.load(), args)


def status(args) -> dict:
    from personal.x.database.mongo_handler import XStore
    cfg = XConfig.load()
    store = XStore()
    try:
        st, br = store.stats(), store.breakdown()
        store_counts = {"analysis": store.analysis_counts(), "extraction": store.extraction_counts(),
                        "enrichment": store.enrichment_counts(), "buckets": store.bucket_counts(),
                        "handoff": store.handoff_counts(), "replies": store.reply_counts()}
    finally:
        store.close()
    log.info(f"\n[X Radar] Profile {Config.PROFILE_NAME} — database {Config.MONGO_DB}")
    log.info(f"  Posts saved        : {st['posts']} (kept {br['kept']}, dropped by the prefilter {br['dropped']})")
    for reason, n in br["reasons"].items():
        log.info(f"      dropped — {reason}: {n}")
    an = store_counts.get("analysis") or {}
    if an:
        log.info("  AI analysis        : " + (", ".join(f"{k} {v}" for k, v in an["classes"].items()) or "none yet")
                 + f" — waiting {an['waiting']}, failed {an['unanalysed']}")
    buckets = store_counts.get("buckets") or {}
    if buckets:
        from engine.radar.score import BUCKET_NAMES
        log.info("  Buckets            : " + ", ".join(f"{b} {buckets.get(b, 0)}" for b in BUCKET_NAMES)
                 + "  (--list BUCKET shows them)")
    ho = store_counts.get("handoff") or {}
    if ho.get("drafted") or ho.get("skipped"):
        log.info(f"  Email drafts       : {ho['drafted']} saved, {ho['skipped']} skipped (already emailed / drafted / "
                 "do-not-contact)")
    rc = store_counts.get("replies") or {}
    if rc:
        log.info("  Replies (--x-engage): " + ", ".join(f"{k} {rc[k]}" for k in ("drafted", "approved", "posted",
                                                                                "failed", "rejected", "skipped",
                                                                                "expired") if rc.get(k)))
    log.info(f"  People saved       : {st['people']}")
    ex = store_counts.get("extraction") or {}
    if ex:
        log.info(f"  Contacts and links : {ex['extracted']} posts looked at — with an email {ex['with_email']}, a phone "
                 f"{ex['with_phone']}, an apply link {ex['with_apply']}, a dead link {ex['dead_links']}")
        en = store_counts.get("enrichment") or {}
        if en:
            log.info(f"  Companies          : {en['companies']} — {en['with_company']} discoveries with a company "
                     f"({en['verified']} verified); why it matters by AI {en['why_ai']}, by rules {en['why_rules']}")
        log.info(f"  Author profiles    : {ex['profiles_read']} read ({ex['profiles_today']}/{cfg.MAX_PROFILES_PER_DAY} "
                 f"today) — with an email {ex['people_with_email']}, a phone {ex['people_with_phone']}")
    log.info(f"  Today              : {st['read_today']}/{cfg.MAX_POSTS_PER_DAY} posts read, "
             f"{st['searches_today']} searches")
    if br["topics"]:
        log.info("  By field           : " + ", ".join(f"{k} {v}" for k, v in br["topics"].items()))
    if br["intents"]:
        log.info("  By search intent   : " + ", ".join(f"{k} {v}" for k, v in br["intents"].items()))
    return {**st, **br, **store_counts}


def _generate(prompt: str) -> tuple[str | None, str]:
    """One AI call for the analysis through the configured provider chain (purpose 'radar': no copy-paste mode
    unless ASSISTED_FOR includes it)."""
    from engine.ai.router import generate_with_provider
    return generate_with_provider(prompt, max_tokens=4000, temperature=0.1, purpose="radar", label="X Radar analysis")


def analyse_saved(again: bool = False, generate=None, store=None) -> dict:
    """Analyse saved, kept posts with AI (no browsing). Returns counts per result."""
    from engine.radar.analyse import analyse_posts, profile_summary
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    if cfg.MAX_ANALYSE <= 0:
        return {}
    own_store = store is None
    store = store or XStore()
    try:
        posts = store.posts_to_analyse(cfg.MAX_ANALYSE, again=again)
        if not posts:
            log.info("[X Radar] No saved posts wait for the AI analysis.")
            return {}
        log.info(f"[X Radar] 🧠 Analysing {len(posts)} posts ({cfg.AI_BATCH} per AI call)...")
        results = analyse_posts(posts, profile_summary(Config), generate or _generate, batch=cfg.AI_BATCH)
        store.save_analyses(results)
    finally:
        if own_store:
            store.close()
    counts: dict[str, int] = {}
    for a in results.values():
        key = str(a.get("hiring_class") or "none") if a.get("status") == "analysed" else "unanalysed"
        counts[key] = counts.get(key, 0) + 1
    log.info("[X Radar] Analysis: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1])))
    return counts


def raw_filter_saved(keywords: list[str] | None = None, location: str = "",
                     targets: list[str] | None = None, store=None) -> dict:
    """Pure raw-logic filtering, scoring, and sorting without calling any AI API."""
    from engine.radar.raw_filter import raw_analyse_post
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    own_store = store is None
    store = store or XStore()
    try:
        posts = store.posts_to_analyse(cfg.MAX_ANALYSE, again=False)
        if not posts:
            return {}
        analyses: dict[str, dict] = {}
        scored: list[tuple[str, dict]] = []
        bucket_counts: dict[str, int] = {}
        for post in posts:
            res = raw_analyse_post(post, keywords=keywords, location=location, targets=targets)
            pid = post["post_id"]
            analyses[pid] = res["analysis"]
            scored.append((pid, res["scores"]))
            b = res["bucket"]
            bucket_counts[b] = bucket_counts.get(b, 0) + 1
        store.save_analyses(analyses)
        store.save_scores(scored)
        log.info(f"[X Radar] ⚡ Raw filter & sort ({len(posts)} posts, no AI): "
                 + ", ".join(f"{k} {v}" for k, v in sorted(bucket_counts.items())))
        return bucket_counts
    finally:
        if own_store:
            store.close()


def evaluate_analysis(generate=None) -> dict:
    """--eval-analysis: the real AI against the labelled made-up posts (costs about 6 AI calls)."""
    from engine.radar.analyse import evaluate, profile_summary
    cfg = XConfig.load()
    report = evaluate(generate or _generate, profile_summary(Config), batch=cfg.AI_BATCH)
    log.info(f"[X Radar] Hiring class right: {report['right']}/{report['total']} ({report['accuracy']:.0%}); "
             f"job seekers / discussions called confirmed_opening: {len(report['unsafe'])}")
    for r in report["rows"]:
        if r["label"] != r["predicted"]:
            log.info(f"  ✗ {r['id']}: expected {r['label']}, got {r['predicted']}"
                     + (f" ({'; '.join(r['checks'])})" if r["checks"] else ""))
    log.info("[X Radar] " + ("✅ PASSED (≥ 90% and none unsafe)" if report["passed"] else "❌ NOT passed"))
    return report


def read_authors(page, store, reader=None) -> int:
    """Open the profile pages of the authors worth it (openings, hiring signals, collaboration requests first),
    inside X_PROFILES_PER_RUN and X_MAX_PROFILES_PER_DAY, skipping those opened in the last X_PROFILE_CACHE_DAYS."""
    from engine.radar.extract import PRIORITY_CLASSES
    from personal.x.scraper.profile_reader import read_profile, read_profiles

    cfg = XConfig.load()
    left = max(0, cfg.MAX_PROFILES_PER_DAY - int(store.usage_today().get("profiles") or 0))
    limit = min(cfg.PROFILES_PER_RUN, left)
    if limit <= 0:
        if cfg.PROFILES_PER_RUN and cfg.MAX_PROFILES_PER_DAY:
            log.info(f"{TAG} 👤 {cfg.MAX_PROFILES_PER_DAY} profiles opened today (X_MAX_PROFILES_PER_DAY): the rest "
                     "tomorrow")
        return 0
    handles = store.profiles_to_read(limit, cfg.PROFILE_CACHE_DAYS, PRIORITY_CLASSES)
    if not handles:
        return 0
    log.info(f"{TAG} 👤 Opening {len(handles)} author profiles (bio, website, followers)...")
    records, stopped = read_profiles(page, handles, limit, delay=(cfg.DELAY_MIN, cfg.DELAY_MAX),
                                     reader=reader or read_profile)
    store.save_profiles(records)
    store.add_usage(profiles=len(records))
    if stopped:
        log.warning(f"{TAG} 🛑 {stopped}")
    return len(records)


def _bio_hash(bio: str) -> str:
    import hashlib
    return hashlib.sha1(" ".join((bio or "").split()).encode()).hexdigest()[:16]


def extract_saved(verify=None, blocked=None, client=None, check=None) -> dict:
    """Contacts and links of the analysed posts, and contacts in the saved bios (no X browsing: the links are checked
    on the sites they point to, politely). Returns counts."""
    from engine.radar.extract import VERSION, LinkChecker, extract_post, person_contacts, resolve_website
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    registry = None
    if verify is None:
        from engine.mail.email_verifier import verify_email
        verify = verify_email
    if client is None:
        from engine.research.config import CompanyIntelConfig as CI
        from engine.research.polite_client import PoliteClient
        CI.load(Config.PROFILE_NAME)
        client = PoliteClient(CI.USER_AGENT, CI.REQUEST_TIMEOUT, CI.DELAY_PER_REQUEST)
        keywords, max_exp = CI.JOB_KEYWORDS, CI.MAX_JOB_EXPERIENCE
    else:
        keywords, max_exp = [], 99.0
    store = XStore()
    try:
        if blocked is None:
            from engine.mail.sent_registry import SentRegistry
            registry = SentRegistry(Config.MONGO_URI, [Config.MONGO_DB])
            blocked = registry.blocked
        links = LinkChecker(client, keywords, max_exp, budget=cfg.MAX_LINK_CHECKS, check=check)
        counts = {"posts": 0, "emails": 0, "phones": 0, "apply_links": 0, "dead_links": 0, "people": 0}
        posts = store.posts_to_extract(cfg.MAX_EXTRACT, VERSION)
        if posts:
            log.info(f"[X Radar] 🔗 Contacts and links of {len(posts)} posts (up to {cfg.MAX_LINK_CHECKS} link checks)...")
        for post in posts:
            rec = extract_post(post, verify=verify, blocked=blocked, links=links, region=cfg.PHONE_REGION)
            store.save_extracted(post, rec)
            counts["posts"] += 1
            counts["emails"] += len(rec["emails"])
            counts["phones"] += len(rec["phones"])
            counts["apply_links"] += len(rec["apply_urls"])
            counts["dead_links"] += rec["dead_links"]
        for person in store.people_to_check(cfg.MAX_EXTRACT, _bio_hash):
            bio = person.get("bio") or ""
            contacts = None
            if _bio_hash(bio) != (person.get("contacts") or {}).get("bio_hash"):
                contacts = {**person_contacts(bio, verify, blocked, cfg.PHONE_REGION), "bio_hash": _bio_hash(bio)}
                counts["emails"] += len(contacts["emails"])
                counts["phones"] += len(contacts["phones"])
            site = person.get("website") or {}
            resolved = None
            if site.get("url") and "resolved" not in site and links.checked < links.budget:
                links.checked += 1
                resolved = resolve_website(client, site["url"])
            store.save_person_contacts(person["handle_lc"], contacts, resolved)
            counts["people"] += 1
    finally:
        store.close()
        if registry is not None:
            registry.close()
    if counts["posts"] or counts["people"]:
        log.info(f"[X Radar] Contacts and links: {counts['posts']} posts, {counts['people']} people — "
                 f"{counts['emails']} emails, {counts['phones']} phones, {counts['apply_links']} apply links, "
                 f"{counts['dead_links']} dead links")
    return counts


def _research_function():
    """Company Intel's research of one company, with its fit to your profile (the same as --company-intel)."""
    from engine.research.config import CompanyIntelConfig as CI
    from engine.research.fit import assess
    from engine.research.polite_client import PoliteClient
    from engine.research.research import research_company

    CI.load(Config.PROFILE_NAME)
    client = PoliteClient(CI.USER_AGENT, CI.REQUEST_TIMEOUT, CI.DELAY_PER_REQUEST)

    def research(company: dict) -> dict:
        profile = research_company(company, client, CI)
        profile["fit"] = assess(profile, CI)
        return profile
    return research


def _company_db():
    from engine.research.config import CompanyIntelConfig as CI
    from engine.research.database import CompanyIntelDB
    CI.load(Config.PROFILE_NAME)
    return CompanyIntelDB(CI.MONGO_URI, CI.MONGO_DB, CI.COLLECTION, CI.STORAGE)


def enrich_saved(research=None, generate=None, db=None) -> dict:
    """The company behind each discovery (openings, hiring signals, collaboration requests), researched once per
    X_RADAR_RESEARCH_DAYS through Company Intel, and why each one matters to you. Returns counts."""
    from engine.radar import enrich as en
    from engine.radar.analyse import profile_summary
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    if cfg.MAX_ENRICH <= 0:
        return {}
    store = XStore()
    own_db = db is None
    try:
        posts = store.posts_to_enrich(cfg.MAX_ENRICH, en.VERSION, en.PRIORITY_CLASSES)
        if not posts:
            return {}
        people = store.people_for([(p.get("author") or {}).get("handle", "") for p in posts])
        db = db if db is not None else _company_db()
        companies = en.CompanyResearch(db, research or _research_function(), days=cfg.RESEARCH_DAYS,
                                       budget=cfg.MAX_COMPANIES)
        log.info(f"[X Radar] 🏢 Companies behind {len(posts)} discoveries (up to {cfg.MAX_COMPANIES} new researches)...")
        records, facts = {}, []
        for post in posts:
            person = people.get(((post.get("author") or {}).get("handle") or "").lower())
            cand = en.company_candidate(post, person)
            profile = companies.get(cand["domain"], cand.get("name") or "") if cand else None
            status = en.company_status(cand, profile, post, person) if cand else None
            how = companies.how.get(cand["domain"], "") if cand else ""
            if cand and how == "later":
                continue                                   # over this run's research budget: next run
            records[post["post_id"]] = (post, en.enriched_record(cand, profile, how, status))
            summary = records[post["post_id"]][1].get("profile")
            facts.append((post["post_id"], en.facts_for(post, summary, getattr(Config, "YOUR_SKILLS", "") or "")))
        ai = (generate or _generate_why) if cfg.WHY_AI else None
        whys = en.write_why(facts, profile_summary(Config), ai, batch=cfg.AI_BATCH) if facts else {}
        for pid, (post, company) in records.items():
            store.save_enrichment(post, company, whys.get(pid, {}), en.VERSION)
    finally:
        store.close()
        if own_db and db is not None:
            db.close()
    counts = {"discoveries": len(records), "with_company": sum(1 for _, c in records.values() if c.get("domain")),
              "researched": sum(1 for h in companies.how.values() if h == "researched"),
              "cached": sum(1 for h in companies.how.values() if h == "cached"),
              "why_ai": sum(1 for w in whys.values() if w.get("by") == "ai")}
    log.info(f"[X Radar] Companies: {counts['with_company']} of {counts['discoveries']} discoveries name one — "
             f"{counts['researched']} researched now, {counts['cached']} from the cache; "
             f"why it matters written by AI for {counts['why_ai']}")
    return counts


def _generate_why(prompt: str) -> tuple[str | None, str]:
    from engine.ai.router import generate_with_provider
    return generate_with_provider(prompt, max_tokens=1500, temperature=0.2, purpose="radar", label="X Radar why")


def _you():
    """Your side of the relevance score, from your profile."""
    from engine.radar import collect
    from engine.radar.score import You, place_words, split_terms
    return You(skills=split_terms(getattr(Config, "YOUR_SKILLS", "") or ""),
               roles=[r for r in Config.role_terms() if r],
               max_years=getattr(Config, "MAX_TARGET_EXPERIENCE", None),
               places=place_words(getattr(Config, "YOUR_LOCATION", "") or "", getattr(Config, "CURRENT_LOCATION", "") or ""),
               domains=collect.chosen_domains(XConfig.load()))


def score_saved(now=None) -> dict[str, int]:
    """Score the analysed posts (new ones, and those first seen in the last X_RADAR_RESCORE_DAYS: freshness changes)
    with your weights from --calibrate, or the defaults. Returns posts per bucket."""
    from engine.radar.score import WEIGHTS, score_post
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    you = _you()
    store = XStore()
    try:
        weights = store.get_weights() or WEIGHTS
        posts = store.posts_to_score(cfg.RESCORE_DAYS)
        scored = [(p["post_id"], score_post(p, you, weights, now)) for p in posts]
        store.save_scores(scored)
    finally:
        store.close()
    counts: dict[str, int] = {}
    for _, sc in scored:
        counts[sc["bucket"]] = counts.get(sc["bucket"], 0) + 1
    if scored:
        log.info(f"[X Radar] 🎯 Scored {len(scored)}: " + ", ".join(f"{b} {n}" for b, n in sorted(counts.items())))
    return counts


def _show(i: int, post: dict) -> None:
    sc = post.get("scores") or {}
    company = (post.get("company") or {}).get("name") or (post.get("company") or {}).get("domain") or ""
    why = (post.get("why_it_matters") or {}).get("text") or (post.get("analysis") or {}).get("why") or ""
    log.info(f"\n{i:>2}. [{sc.get('priority', 0):>5}] {post.get('bucket', '')} — relevance {sc.get('relevance', 0)}, "
             f"potential {sc.get('potential', 0)}" + (f" — {company}" if company else ""))
    if why:
        log.info(f"    {why}")
    log.info(f"    {post.get('post_url', '')}")
    for reason in (sc.get("reasons") or [])[:6]:
        log.info(f"      {reason}")


def list_bucket(bucket: str, limit: int = 20) -> list[dict]:
    """--list BUCKET: the discoveries in a bucket (act_now by default; 'all' = every bucket), best first."""
    from engine.radar.score import BUCKET_NAMES
    from personal.x.database.mongo_handler import XStore
    bucket = (bucket or "act_now").strip().lower()
    if bucket not in (*BUCKET_NAMES, "all"):
        log.error(f"[X Radar] --list takes one of: {', '.join(BUCKET_NAMES)}, all")
        return []
    store = XStore()
    try:
        posts = store.in_bucket(bucket, limit)
    finally:
        store.close()
    log.info(f"[X Radar] {bucket}: {len(posts)} shown (best first)")
    for i, post in enumerate(posts, 1):
        _show(i, post)
    return posts


def calibrate(ask=input, count: int = 20) -> dict | None:
    """--calibrate: mark discoveries 👍 / 👎, then refit the scoring weights from all your marks so far."""
    from engine.radar.score import BUCKET_NAMES, MIN_LABELS, WEIGHTS, fit_weights
    from personal.x.database.mongo_handler import XStore

    if Config.is_non_interactive():
        log.error("[X Radar] --calibrate asks you about each discovery: run it in a terminal (NON_INTERACTIVE=true).")
        return None
    store = XStore()
    try:
        posts = store.for_calibration(count, BUCKET_NAMES)
        if posts:
            log.info(f"[X Radar] {len(posts)} discoveries. For each: y = 👍 worth it, n = 👎 not for me, "
                     "s = skip, q = stop.")
        for i, post in enumerate(posts, 1):
            _show(i, post)
            answer = (ask("    👍 / 👎 ? [y/n/s/q] ") or "").strip().lower()
            if answer.startswith("q"):
                break
            if answer[:1] in ("y", "n"):
                store.save_feedback(post["post_id"], answer.startswith("y"))
        rows = store.labelled_rows()
        old = store.get_weights() or WEIGHTS
        ups = sum(y for _, y in rows)
        if len(rows) < MIN_LABELS or ups in (0, len(rows)):
            log.info(f"[X Radar] {len(rows)} marked so far ({ups} 👍): the weights are refit from {MIN_LABELS} marks "
                     "with both 👍 and 👎. Run --calibrate again later.")
            return old
        new = fit_weights(rows, old)
        store.save_weights(new, len(rows))
    finally:
        store.close()
    log.info(f"[X Radar] Weights refit from {len(rows)} marks ({ups} 👍):")
    for group in new:
        log.info(f"  {group}: " + ", ".join(f"{k} {old[group].get(k, 0)}→{v}" for k, v in new[group].items()))
    log.info("[X Radar] The next run scores with them.")
    score_saved()
    return new


def _write_email(post: dict) -> tuple[str, str]:
    """(subject, body) with the same writer as the LinkedIn emails (your profile's tracks, spam and safety checks)."""
    from engine.ai.email_writer import generate_email_content
    from engine.radar.handoff import email_post_text
    company = (post.get("company") or {}).get("name") or ((post.get("analysis") or {}).get("author") or {}).get(
        "company_name") or ""
    return generate_email_content(email_post_text(post), company, source="X")


def _tag_companies(cdb, posts: list[dict]) -> int:
    """Company Intel's profiles of the companies X Radar found get source 'x_radar' and the discoveries that named
    them (so --company-intel shows and exports them)."""
    from engine.radar.handoff import company_tags
    n = 0
    for domain, tag in company_tags(posts).items():
        doc = cdb.col.find_one({"domain": domain}, {"_id": 0, "sources": 1, "x_radar": 1})
        if not doc:
            continue
        sources = [s for s in doc.get("sources") or [] if s]
        if "x_radar" not in sources:
            sources.append("x_radar")
        cdb.col.update_one({"domain": domain}, {"$set": {"sources": sources,
                                                         "x_radar": {**(doc.get("x_radar") or {}), **tag}}})
        n += 1
    return n


def handoff_saved(dry_run: bool = False, mailer=None, write=None, cdb=None, outreach=None, drafts=None) -> dict:
    """
    Hand the discoveries to your other tools: apply links → --apply-links, companies → Company Intel, and (in drafts
    mode only: --gmail-drafts / EMAIL_DELIVERY=drafts) email drafts for the best confirmed openings. X Radar never
    sends an email itself; --send-drafts does, after you've looked at them.
    """
    from datetime import UTC, datetime

    from engine.applylinks.main import ApplyLinkStore
    from engine.mail.draft_queue import drafts_mode
    from engine.radar import handoff as ho
    from engine.research.outreach.storage import OutreachStore
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    store = XStore()
    own_cdb = cdb is None
    out: dict = {}
    try:
        posts = store.posts_for_handoff(ho.buckets_from("watch"))
        if not posts:
            return {}
        links = [p for p in posts if ho.bucket_at_least(p.get("bucket"), cfg.MIN_BUCKET_LINKS)]
        out["links"] = ho.collect_apply_links(links, ApplyLinkStore(store.db), Config.PROFILE_NAME)
        if out["links"]["links"]:
            log.info(f"[X Radar] 🔗 --apply-links: {out['links']['links']} links from {out['links']['discoveries']} "
                     f"discoveries ({out['links']['new']} new)")
        try:
            cdb = cdb if cdb is not None else _company_db()
            out["companies"] = _tag_companies(cdb, posts)
        except Exception as err:                       # Company Intel's store unreachable: the rest still runs
            log.warning(f"[X Radar] ⚠️  Company Intel not updated: {err}")

        if outreach is None and cdb is not None:
            from engine.research.config import CompanyIntelConfig as CI
            outreach = OutreachStore(cdb.client[CI.MONGO_DB])     # the same store --company-intel's outreach uses

        def busy(domain: str) -> str:
            if cdb is None or outreach is None:          # can't see Company Intel's outreach: don't risk a repeat
                return "Company Intel's store is unavailable"
            doc = outreach.get(domain) or {}
            if doc.get("status") in ho.OUTREACH_BUSY:
                return "Company Intel outreach already has this company"
            prof = cdb.col.find_one({"domain": domain}, {"_id": 0, "x_radar": 1})
            if ((prof or {}).get("x_radar") or {}).get("emailed_at"):
                return "this company was already emailed from X Radar"
            return ""

        people = store.people_for([(p.get("author") or {}).get("handle", "") for p in posts])
        chosen, skipped = ho.email_candidates(posts, people, cfg.MIN_BUCKET_EMAIL, cfg.MAX_EMAILS_PER_RUN, busy)
        out["emails"] = {"ready": len(chosen), "skipped": skipped}
        if not chosen:
            return out
        if not (drafts if drafts is not None else drafts_mode()):
            profile_flag = f" --profile {Config.PROFILE_NAME}" if Config.PROFILE_NAME not in ("", "default") else ""
            preview_list = ", ".join(f"{c['domain']} ({c['email']})" for c in chosen[:3])
            log.info(f"[X Radar] ✉️  {len(chosen)} confirmed openings have a checked email ({preview_list}). "
                     f"Draft them in Gmail: python main.py{profile_flag} --x-radar --gmail-drafts")
            return out
        if dry_run:
            for c in chosen:
                log.info(f"[X Radar] [dry run] would draft an email to {c['email']} for {c['post'].get('post_url')}")
            return out
        if mailer is None:
            from engine.mail.smtp_handler import SMTPHandler
            mailer = SMTPHandler(source="x_radar", delivery="drafts")
        if getattr(mailer, "registry", None) is None:
            log.warning("[X Radar] ❌ The duplicate guard is unavailable (MongoDB): no emails, to never repeat one.")
            return out
        items = []
        for c in chosen:
            subject, body = (write or _write_email)(c["post"])
            items.append({"email": c["email"], "subject": subject, "body": body, "post_url": c["post"].get("post_url"),
                          "company": c["domain"], "_choice": c})

        def saved(item: dict, result: dict) -> None:
            c = item["_choice"]
            store.save_handoff(c["post"]["post_id"], "email", {"email": c["email"], "source": c["source"],
                                                               "status": result.get("status"),
                                                               "error": result.get("error") or ""})
            if result.get("status") in ("drafted", "sent") and cdb is not None:
                doc = cdb.col.find_one({"domain": c["domain"]}, {"_id": 0, "x_radar": 1})
                if doc is not None:
                    cdb.col.update_one({"domain": c["domain"]}, {"$set": {"x_radar": {
                        **(doc.get("x_radar") or {}), "emailed_at": datetime.now(UTC), "emailed": c["email"]}}})

        results = mailer.send_batch(items, on_result=saved)
        out["emails"]["drafted"] = sum(1 for r in results if r.get("status") in ("drafted", "sent"))
        out["emails"]["already"] = sum(1 for r in results if r.get("status") == "skipped_duplicate")
        log.info(f"[X Radar] ✉️  {out['emails']['drafted']} email drafts saved, {out['emails']['already']} skipped "
                 "(already emailed / drafted / do-not-contact). Look at them in Gmail, then --send-drafts.")
        return out
    finally:
        store.close()
        if own_cdb and cdb is not None:
            cdb.close()


def run_x_radar(args) -> RunSummary | None:
    """The --x-radar command: preview, status, analysis only, or a run (searches, prefilter, save, analyse)."""
    from engine.radar import collect
    from engine.radar.prefilter import mark
    from personal.x.database.mongo_handler import XStore

    if getattr(args, "profile", None) and args.profile != Config.PROFILE_NAME:
        Config.load(args.profile)                 # this profile's login folder, database and settings
    if getattr(args, "preview_search", False):
        preview(args)
        return None
    if getattr(args, "trial", False):                 # the live trial scorecard: reads the database only
        from personal.x.trial import trial_command
        trial_command()
        return None
    from personal.x.config import use_assisted_for_radar
    if use_assisted_for_radar():
        log.info("[X Radar] 🤝 Assisted AI: each AI step opens your chat website; you paste the prompt (it's on your "
                 "clipboard) and copy the answer back. No API key is used.")
    if getattr(args, "status", False):
        status(args)
        return None
    if getattr(args, "eval_analysis", False):
        evaluate_analysis()
        return None
    if getattr(args, "x_list", None):
        list_bucket(args.x_list, getattr(args, "limit", None) or 20)
        return None
    if getattr(args, "calibrate", False):
        calibrate()
        return None
    if getattr(args, "reanalyse", False):
        analyse_saved(again=True)
        return None
    from personal.x import views
    if getattr(args, "digest", False):
        views.digest_command()
        return None
    if getattr(args, "trends", False):
        views.trends_command()
        return None
    if getattr(args, "entity", None):
        views.entity_command(args.entity)
        return None
    if getattr(args, "x_export", False):
        views.export_command()
        return None
    if getattr(args, "forget", None):
        views.forget_command(args.forget)
        return None

    cfg = XConfig.load()
    if not collect.one_off(args):                      # --keywords / --hashtags: only those, no trends
        add_trend_searches(cfg)
    store = XStore()                                   # read-only here: last runs and the kept texts
    try:
        last = store.last_runs()
        seen_hashes = store.known_text_hashes()
    finally:
        store.close()
    searches, warnings = collect.ordered(cfg, args, last, key=lambda s: search_key(s.tab, s.query))
    for w in warnings:
        log.warning(f"[X Radar] ⚠️  {w}")
    domains = collect.chosen_domains(cfg)

    def prepare(items: list[dict], tags: dict) -> list[dict]:
        return mark(items, seen_hashes, domains=domains, intent=(tags or {}).get("intent", ""))

    scrape_only = getattr(args, "scrape_only", False)
    raw_mode = bool(getattr(args, "no_ai", False)) or bool(getattr(args, "raw", False))
    assisted_mode = False if raw_mode else use_assisted_for_radar()
    targets = collect.target_flags(args)
    loc = collect.location_arg(args)
    raw_kws = [k for k in (getattr(args, "keywords", None) or "").split(",") if k.strip()] or list(Config.TARGET_ROLE_KEYWORDS)

    def after(page, store, summary: RunSummary) -> None:
        """While the browser is open: analyse/raw-filter the saved posts, then open author profiles."""
        if scrape_only or assisted_mode:
            return                                     # assisted mode runs AI after the browser closes (no idle tab)
        if raw_mode:
            raw_filter_saved(keywords=raw_kws, location=loc, targets=targets, store=store)
        else:
            analyse_saved(store=store)
        if summary.blocked:
            log.info("[X Radar] Author profiles are not opened this run: X showed a check / error page.")
        else:
            read_authors(page, store)

    summary = run([s.as_run_item() for s in searches], rescrape=getattr(args, "rescrape", None),
                  max_per_tab=collect.slots(cfg, *collect.modes(args)), prepare=prepare, after=after)
    kept = sum(1 for r in summary.results for p in r.items if (p.get("prefilter") or {}).get("keep"))
    log.info(f"[X Radar] Done: {summary.searched} searches, {summary.new_posts} new posts ({kept} kept by the "
             f"prefilter), {summary.new_people} new people.")
    if scrape_only:
        log.info("[X Radar] --scrape-only: the AI analysis, author profiles, contact / link checks and company "
                 "research wait for the next run (or --reanalyse for the analysis).")
    else:
        if assisted_mode:
            analyse_saved()
        extract_saved()
        if not raw_mode:
            enrich_saved()
            score_saved()
        handoff_saved(dry_run=bool(getattr(args, "dry_run", False)) or bool(getattr(Config, "DRY_RUN", False)))
        run_post_ids = [p["post_id"] for r in summary.results if r.tab == "latest"
                        for p in r.items if p.get("post_id")]
        views.show_top_discoveries(post_ids=run_post_ids)
    drop_old_text()
    return summary


def add_trend_searches(cfg) -> tuple[list[str], list[str]]:
    """Add the last --tech-trends run's top names / skills and hashtags to this run's keyword searches
    (TRENDS_FOR_X, on by default). They run with your own searches, first."""
    try:
        from engine.trends.main import for_x
        words, tags = for_x()
    except Exception:                                  # trends are a bonus: never a reason to stop
        return [], []
    have_w = {w.lower() for w in cfg.KEYWORDS}
    have_t = {t.lower().lstrip("#") for t in cfg.HASHTAGS}
    words = [w for w in words if w.lower() not in have_w]
    tags = [t for t in tags if t.lower().lstrip("#") not in have_t]
    cfg.KEYWORDS = list(cfg.KEYWORDS) + words
    cfg.HASHTAGS = list(cfg.HASHTAGS) + tags
    if words or tags:
        log.info(f"[X Radar] 🔥 Tech Trends adds: {', '.join(words + tags)} (TRENDS_FOR_X=false turns this off)")
    return words, tags


def drop_old_text() -> int:
    """Post text older than X_KEEP_TEXT_DAYS is deleted (contacts, links and scores are kept)."""
    from personal.x.database.mongo_handler import XStore
    cfg = XConfig.load()
    store = XStore()
    try:
        n = store.drop_old_text(cfg.KEEP_TEXT_DAYS)
    finally:
        store.close()
    if n:
        log.info(f"[X Radar] 🧹 Text of {n} posts older than {cfg.KEEP_TEXT_DAYS:g} days deleted (X_KEEP_TEXT_DAYS).")
    return n
