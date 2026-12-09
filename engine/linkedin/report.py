"""
engine/linkedin/report.py
  --query-report    which of your LinkedIn search queries pay off: per query, the posts it found, how many match
                    your profile (the same relevance filter as the email flow), how many had an email, the new
                    emails saved, sent and replied, plus a verdict. CSV: exports/linkedin_queries[_<profile>].csv
  --preview-search  the exact search (and URL) each query runs with your current settings: paste one into your
                    browser to check it before a run. No browser is opened, nothing is scraped.
Read-only: nothing in the database is changed. Posts saved before this report existed don't record their query
and are counted apart.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger(__name__)

MIN_POSTS_FOR_VERDICT = 20
WEAK_RELEVANT_SHARE = 0.30
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def verdict(row: dict) -> str:
    if row["posts"] < MIN_POSTS_FOR_VERDICT:
        return "not enough data yet"
    share = row["relevant"] / row["posts"]
    if share < WEAK_RELEVANT_SHARE:
        return "weak: mostly posts that don't fit you (narrow it or drop it)"
    if not row["new_emails"]:
        return "no emails: try adding an email / resume phrase, or LINKEDIN_SMART_QUERY=all"
    return "good"


def _key(query: str) -> str:
    return " ".join(query.lower().split())              # the key the scraper saves its progress under


def query_rows(queries: list[str], posts_col, emails_col, state_col, profile: str, is_relevant) -> tuple[list[dict], int]:
    """One row per query (configured first, then others this profile searched before) and the untracked post count.
    Only posts this profile (or its --k8s mode) found count: another profile sharing the database is left out.
    Three reads in all, whatever the number of queries."""
    scopes = [profile, profile + ":k8s"]
    state: dict[str, dict] = {}
    for d in state_col.find({"profile": {"$in": scopes}}):
        if d.get("profile") == profile or d.get("query_key") not in state:      # normal mode first
            state[d.get("query_key", "")] = d
    texts_by: dict[str, list[str]] = {}
    for d in posts_col.find({"search_query": {"$nin": [None, ""]}, "seen_by": {"$in": scopes}},
                            {"search_query": 1, "post_text": 1, "_id": 0}):
        texts_by.setdefault(d["search_query"], []).append(d.get("post_text") or "")
    seen = list(dict.fromkeys(q.strip() for q in queries if q.strip()))
    seen += [q for q in texts_by if q not in seen and _key(q) in state]
    emails_by: dict[str, list[dict]] = {}
    for d in emails_col.find({"search_query": {"$in": seen}}, {"search_query": 1, "status": 1, "_id": 0}):
        emails_by.setdefault(d["search_query"], []).append(d)
    rows = []
    for q in seen:
        texts, emails, st = texts_by.get(q, []), emails_by.get(q, []), state.get(_key(q), {})
        row = {"query": q, "configured": q in queries, "posts": len(texts),
               "relevant": sum(1 for t in texts if is_relevant(t)),
               "posts_with_email": sum(1 for t in texts if _EMAIL.search(t)),
               "new_emails": len(emails),
               "sent": sum(1 for e in emails if e.get("status") in ("sent", "replied")),
               "replied": sum(1 for e in emails if e.get("status") == "replied"),
               "times_searched": st.get("times_searched", 0), "last_found": st.get("last_posts_found", "")}
        row["verdict"] = verdict(row)
        rows.append(row)
    untracked = posts_col.count_documents({"search_query": {"$in": [None, ""]}})
    return rows, untracked


def export_rows(rows: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = ["query", "configured", "posts", "relevant", "relevant_share", "posts_with_email", "new_emails", "sent",
            "replied", "times_searched", "last_found", "verdict"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            share = f"{r['relevant'] / r['posts']:.0%}" if r["posts"] else ""
            w.writerow([r["query"], "yes" if r["configured"] else "no", r["posts"], r["relevant"], share,
                        r["posts_with_email"], r["new_emails"], r["sent"], r["replied"], r["times_searched"],
                        r["last_found"], r["verdict"]])
    return path


def run_query_report(args) -> dict:
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from engine.ai.relevance_filter import is_job_relevant
    from engine.core.config import Config

    Config.load(args.profile)
    client: MongoClient = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=8000)
    try:
        client.admin.command("ping")
    except PyMongoError as err:
        log.error(f"[Queries] ❌ MongoDB not reachable ({err})")
        return {}
    try:
        db = client[Config.MONGO_DB]
        rows, untracked = query_rows(Config.LINKEDIN_SEARCH_QUERIES, db[Config.MONGO_POSTS_COLLECTION],
                                     db[Config.MONGO_EMAILS_COLLECTION], db["scrape_query_state"],
                                     Config.PROFILE_NAME, lambda t: is_job_relevant(t)[0])
    finally:
        client.close()
    rows.sort(key=lambda r: (-r["new_emails"], -(r["relevant"] / r["posts"] if r["posts"] else 0), r["query"]))
    suffix = "" if Config.PROFILE_NAME == "default" else f"_{Config.PROFILE_NAME}"
    path = export_rows(rows, Path(data_path("exports", f"linkedin_queries{suffix}.csv")))
    log.info(f"[Queries] 📊 {len(rows)} search quer{'y' if len(rows) == 1 else 'ies'} — database {Config.MONGO_DB}")
    log.info(f"  {'posts':>5} {'fit':>4} {'w/email':>7} {'emails':>6} {'sent':>4} {'reply':>5}  query → verdict")
    for r in rows:
        share = f"{r['relevant'] / r['posts']:.0%}" if r["posts"] else "-"
        log.info(f"  {r['posts']:>5} {share:>4} {r['posts_with_email']:>7} {r['new_emails']:>6} {r['sent']:>4} "
                 f"{r['replied']:>5}  {r['query'][:60]}{'' if r['configured'] else ' (no longer configured)'}"
                 f" → {r['verdict']}")
    if untracked:
        log.info(f"[Queries] ℹ️  {untracked} older post(s) were saved before queries were recorded: not counted above. "
                 "The numbers fill in from your next LinkedIn runs.")
    log.info(f"[Queries] CSV: {path}")
    return {"queries": len(rows), "untracked": untracked, "csv": str(path)}


def run_preview_search(args) -> list[dict]:
    from engine.core.config import Config
    from engine.linkedin.query import SORTS, search_url, smart_query

    Config.load(args.profile)
    days, date_filter = Config.LINKEDIN_SCRAPE_DAYS, Config.get_linkedin_date_filter()
    order = "newest first" if SORTS.get(Config.LINKEDIN_SORT) == "date_posted" else "LinkedIn's ranking"
    log.info(f"[Search] Settings: LINKEDIN_SMART_QUERY={','.join(Config.LINKEDIN_SMART_PARTS) or 'off'} · "
             f"LINKEDIN_SORT={Config.LINKEDIN_SORT} ({order}) · "
             f"LINKEDIN_CONTENT_TYPE={Config.LINKEDIN_CONTENT_TYPE or 'all posts'} · "
             f"LINKEDIN_SCRAPE_DAYS={days} ({date_filter})")
    out = []
    for q in dict.fromkeys(q.strip() for q in Config.LINKEDIN_SEARCH_QUERIES if q.strip()):
        searched = smart_query(q, Config.LINKEDIN_SMART_PARTS, Config.own_title_words(), Config.MAX_TARGET_EXPERIENCE)
        url = search_url(searched, date_filter, Config.LINKEDIN_SORT, Config.LINKEDIN_CONTENT_TYPE)
        out.append({"query": q, "searched": searched, "url": url})
        log.info(f"\n  {q}" + (f"\n    searched as: {searched}" if searched != q else "") + f"\n    {url}")
    if Config.LINKEDIN_INCREMENTAL:
        log.info("\n[Search] ℹ️  LINKEDIN_INCREMENTAL is on: a query searched recently runs with a shorter date filter "
                 "(past 24 hours or past week) than the URLs above. The words are the same.")
    log.info("\n[Search] Paste a URL into your browser (signed in to LinkedIn) to check the results before a run.")
    return out
