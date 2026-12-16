"""
engine/trends/main.py
The --tech-trends command, and what X Radar, LinkedIn and Company Intel read from its last run.

  python main.py --profile NAME --tech-trends            read the sources, rank the trends, write the report
  python main.py --profile NAME --tech-trends --status   the last run's trends (nothing is fetched)

Run it once a day or so: news feeds only hold a few days, and every run keeps what it read.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from engine.core.config import Config
from engine.core.log import get_logger
from engine.core.paths import data_path
from engine.trends import analyse, report, sources
from engine.trends.config import TrendsConfig

log = get_logger(__name__)
TAG = "[Tech Trends]"
SNAPSHOT_TRENDS = 100


def _store(cfg):
    from engine.trends.store import TrendStore
    return TrendStore(cfg.MONGO_URI, cfg.MONGO_DB)


def _run_hint() -> str:
    prof = "" if Config.PROFILE_NAME == "default" else f" --profile {Config.PROFILE_NAME}"
    return f"python main.py{prof} --tech-trends"


def _stem() -> str:
    profile = Config.PROFILE_NAME
    suffix = "" if not profile or profile == "default" else f"_{profile}"
    return f"tech_trends{suffix}_{datetime.now():%Y-%m-%d}"


def run_tech_trends(args) -> dict | None:
    try:
        cfg = TrendsConfig.load(getattr(args, "profile", None))
    except ValueError as e:
        log.error(str(e))
        sys.exit(1)
    if getattr(args, "status", False):
        return status(cfg)

    from engine.research.polite_client import PoliteClient
    client = PoliteClient(cfg.USER_AGENT, cfg.REQUEST_TIMEOUT, cfg.DELAY)
    log.info(f"{TAG} 🔭 Reading {', '.join(cfg.SOURCES)} for the last {cfg.DAYS} days (public sources, no login)...")
    fetched, notes = sources.collect(client, cfg)

    store = None
    try:
        store = _store(cfg)
    except Exception as e:
        log.warning(f"{TAG} ⚠️  MongoDB is not reachable ({type(e).__name__}): this run's report uses only what was "
                    "just read, and X / LinkedIn / Company Intel won't see these trends. Start MongoDB to keep them.")
    try:
        if store is not None:
            new = store.save_items(fetched)
            items = store.items_since(cfg.DAYS)
            log.info(f"{TAG} 💾 {len(fetched)} items read ({new} new); {len(items)} in the last {cfg.DAYS} days")
        else:
            items = fetched
        if not items:
            log.warning(f"{TAG} Nothing was read. Check your internet connection, then run again.")
            return None

        trends = analyse.build_trends(items, days=cfg.DAYS)
        companies = analyse.companies_from([it for it in items if it.get("categories")])
        kw, tags = analyse.search_terms(trends, cfg.X_TERMS, cfg.X_HASHTAGS) if cfg.FOR_X else ([], [])
        li = analyse.linkedin_queries(trends, cfg.LINKEDIN_QUERIES) if cfg.FOR_LINKEDIN else []
        uses = {"x_keywords": kw, "x_hashtags": tags, "linkedin": li}
        secs = report.sections(trends, items, cfg.TOP, cfg.DAYS)
        report.show(trends, secs, companies, uses, cfg.DAYS, cfg.TOP)
        files = report.write_files(Path(data_path("exports")), _stem(), trends, secs, companies, uses, cfg.DAYS,
                                   cfg.TOP)
        log.info(f"{TAG} 📄 Report: {files['html']}")
        log.info(f"{TAG}    CSV: {files['trends'].name}, {files['headlines'].name}, {files['companies'].name}")

        if store is not None:
            store.save_snapshot({
                "profile": Config.PROFILE_NAME, "days": cfg.DAYS, "trends": trends[:SNAPSHOT_TRENDS],
                "companies": companies, "x_keywords": kw, "x_hashtags": tags, "linkedin_queries": li,
                "counts": {"items": len(items), "read": len(fetched), "trends": len(trends)}, "notes": notes,
            })
            dropped = store.drop_older_than(cfg.KEEP_DAYS)
            if dropped:
                log.info(f"{TAG} 🧹 {dropped} items older than {cfg.KEEP_DAYS} days deleted")
        quiet = [k for k in notes if k.startswith("news:")]
        if quiet:
            log.info(f"{TAG} ℹ️  Feeds with nothing this run: {', '.join(k[5:] for k in quiet)}")
        return {"trends": trends, "companies": companies, "uses": uses, "files": files}
    finally:
        if store is not None:
            store.close()


def status(cfg) -> dict | None:
    snap = latest(cfg, max_age_days=None)
    if not snap:
        log.info(f"{TAG} No run yet: {_run_hint()}")
        return None
    log.info(f"{TAG} Last run {snap['created_at']:%d %b %Y %H:%M} UTC ({snap.get('days')} days, "
             f"{(snap.get('counts') or {}).get('items', 0)} items)")
    for i, t in enumerate(snap.get("trends", [])[:cfg.TOP], 1):
        log.info(f"{TAG}  {i:>2}. {report.ARROW.get(t['momentum'], '')} {t['term']}  score {t['score']:g}")
    log.info(f"{TAG} X Radar also searches: {', '.join(snap.get('x_keywords', []) + snap.get('x_hashtags', [])) or '-'}")
    log.info(f"{TAG} LinkedIn also searches: {', '.join(snap.get('linkedin_queries', [])) or '-'}")
    log.info(f"{TAG} Companies for Company Intel: {len(snap.get('companies', []))}")
    return snap


# ── For the other tools (they never fetch: they read the last run) ──────
def latest(cfg=None, max_age_days: float | None = -1) -> dict | None:
    """The last --tech-trends run (None when there is none, it's too old, or MongoDB is down)."""
    cfg = cfg or TrendsConfig.refresh()
    age = cfg.MAX_AGE_DAYS if max_age_days == -1 else max_age_days
    try:
        store = _store(cfg)
    except Exception:
        return None
    try:
        return store.latest_snapshot(age)
    finally:
        store.close()


def for_x() -> tuple[list[str], list[str]]:
    """(keywords, hashtags) X Radar adds to its searches; ([], []) when off or there's no recent run."""
    cfg = TrendsConfig.refresh()
    if not cfg.FOR_X:
        return [], []
    snap = latest(cfg)
    if not snap:
        log.info(f"{TAG} ℹ️  No Tech Trends run in the last {cfg.MAX_AGE_DAYS} days, so X Radar searches only your "
                 f"own words. Run: {_run_hint()}")
        return [], []
    return list(snap.get("x_keywords") or [])[:cfg.X_TERMS], list(snap.get("x_hashtags") or [])[:cfg.X_HASHTAGS]


def for_linkedin() -> list[str]:
    cfg = TrendsConfig.refresh()
    if not cfg.FOR_LINKEDIN:
        return []
    snap = latest(cfg)
    return list(snap.get("linkedin_queries") or [])[:cfg.LINKEDIN_QUERIES] if snap else []


def for_company_intel() -> list[dict]:
    """Companies of the last run in Company Intel's shape (name always; domain when the link was their own site)."""
    cfg = TrendsConfig.refresh()
    snap = latest(cfg)
    if not snap:
        log.info(f"{TAG} ℹ️  No Tech Trends run in the last {cfg.MAX_AGE_DAYS} days, so --source trends adds no "
                 f"companies. Run: {_run_hint()}")
    out = []
    for c in (snap or {}).get("companies") or []:
        domain = c.get("domain") or None
        out.append({"domain": domain, "name": c["name"], "website": f"https://{domain}" if domain else None,
                    "source": "trends", "sources": ["trends"], "links": [c["url"]] if c.get("url") else [],
                    "board_info": {"trend": c.get("why", ""), "trend_kind": c.get("kind", ""),
                                   "trend_url": c.get("url", "")}})
    return out
