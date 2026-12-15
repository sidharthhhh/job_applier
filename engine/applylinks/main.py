"""
engine/applylinks/main.py
`job-applier --apply-links`: the apply links in your saved LinkedIn hiring posts, as a checked to-do list.

  1. Collect   every link in your saved posts that match your profile (same relevance filter as the email flow),
               labelled: job board, form, careers page, job portal, LinkedIn job, short link, document.
               Read from MongoDB only: the LinkedIn run itself is not changed and no browser is opened.
  2. Check     new links (--limit N per run, default 40): short links followed (not LinkedIn's own), job-board
               links read from the company's public feed: title, location, work mode, still open, fits you.
  3. Export    exports/apply_links[_<profile>].csv, best first: open roles that fit you, then apply links.
  4. Act       --open opens the top 10 in your browser (marked "opened"); --applied URL / --skip-link URL record
               what you did, so they leave the list.
Nothing is applied for you and nothing is submitted.
"""

from __future__ import annotations

import csv
import re
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pymongo import ASCENDING, MongoClient
from pymongo.errors import PyMongoError

from engine.applylinks.enrich import BoardCache, check_link
from engine.applylinks.links import NO_AUTOMATION_HOSTS, links_from_post, normalize
from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger(__name__)

COLLECTION = "apply_links"
TODO_STATUSES = ("new", "opened")
HIDDEN_STATES = ("closed", "not_apply")
DEFAULT_CHECKS = 40
CHECK_WORKERS = 6
OPEN_COUNT = 10
RECHECK_DAYS = 7
_LINK_HINT = re.compile(r"https?://|www\.|lnkd\.in/|forms\.gle/|bit\.ly/|rb\.gy/|rebrand\.ly/|shorturl\.at/", re.I)
_KIND_ORDER = {"ats": 0, "form": 1, "careers": 2, "job_site": 3, "linkedin_job": 4, "company": 5, "short": 6, "document": 7}


class ApplyLinkStore:
    """apply_links: one document per link (the cleaned URL), with the posts it came from and what you did."""

    def __init__(self, db):
        self.col = db[COLLECTION]
        self.col.create_index([("url", ASCENDING)], unique=True)
        self.col.create_index([("status", ASCENDING)])

    def add(self, rec: dict, profile: str) -> bool:
        """Insert a newly found link (True) or remember one more post for a known link (False)."""
        now = datetime.now(UTC)
        fields = {k: v for k, v in rec.items() if k not in ("post_url", "url")}
        if rec.get("kind") == "short" and rec.get("host") in NO_AUTOMATION_HOSTS:
            # LinkedIn's own short links are never followed (its robots.txt forbids it): listed for you to open
            fields.update(state="short_unresolved", checked_at=now,
                          note="LinkedIn short link: open it yourself (LinkedIn does not allow automated access)")
        update: dict = {"$setOnInsert": {**fields, "status": "new", "profile": profile, "first_seen": now}}
        if rec.get("post_url"):
            update["$addToSet"] = {"post_urls": rec["post_url"]}
        res = self.col.update_one({"url": rec["url"]}, update, upsert=True)
        return res.upserted_id is not None

    def to_check(self, limit: int, recheck_days: int = RECHECK_DAYS) -> list[dict]:
        stale = datetime.now(UTC) - timedelta(days=recheck_days)
        docs = list(self.col.find({"status": {"$in": list(TODO_STATUSES)},
                                   "$or": [{"checked_at": {"$exists": False}},
                                           {"checked_at": {"$lt": stale}, "state": {"$in": ["open", "unchecked"]}}]},
                                  {"_id": 0}))
        docs.sort(key=lambda d: (d.get("checked_at") is not None, d.get("hint") != "apply",
                                 _KIND_ORDER.get(d.get("kind", ""), 9)))
        return docs[:limit]

    def save_check(self, url: str, fields: dict) -> None:
        self.col.update_one({"url": url}, {"$set": fields})

    def todo(self) -> list[dict]:
        docs = list(self.col.find({"status": {"$in": list(TODO_STATUSES)}, "state": {"$nin": list(HIDDEN_STATES)}},
                                  {"_id": 0}))
        return sorted(docs, key=rank)

    def set_status(self, url: str, status: str) -> int:
        clean = normalize(url) or url
        res = self.col.update_many({"$or": [{"url": clean}, {"resolved_url": clean}]},
                                   {"$set": {"status": status, f"{status}_at": datetime.now(UTC)}})
        return res.modified_count

    def counts(self) -> dict[str, int]:
        return {d["_id"] or "unchecked": d["n"] for d in
                self.col.aggregate([{"$group": {"_id": "$state", "n": {"$sum": 1}}}])}


def rank(doc: dict) -> tuple:
    """Best first: open roles that fit you, then links the post calls apply links, by kind, newest first."""
    fits = doc.get("fits") is True and doc.get("state") == "open"
    first = doc.get("first_seen")
    newest = -first.timestamp() if isinstance(first, datetime) else 0
    return (not fits, doc.get("hint") != "apply", doc.get("state") == "short_unresolved",
            _KIND_ORDER.get(doc.get("resolved_kind") or doc.get("kind", ""), 9), newest)


def open_url(doc: dict) -> str:
    job = doc.get("job") or {}
    return job.get("url") or doc.get("resolved_url") or doc["url"]


X_POSTS = "x_posts"                      # X Radar's discoveries (same database)


def collect_x(db, store: ApplyLinkStore, profile: str, min_bucket: str = "watch") -> dict:
    """X Radar's discoveries in `min_bucket` or better: their working apply links, already checked by X Radar."""
    from engine.radar.handoff import buckets_from, collect_apply_links
    posts = list(db[X_POSTS].find({"bucket": {"$in": buckets_from(min_bucket)}, "extracted.links.0": {"$exists": True}},
                                  {"_id": 0, "post_url": 1, "text": 1, "author": 1, "analysis.author": 1,
                                   "company": 1, "why_it_matters": 1, "extracted.links": 1}))
    return collect_apply_links(posts, store, profile)


def collect(posts_col, store: ApplyLinkStore, is_relevant, profile: str) -> dict:
    """Step 1: links from saved posts that match the profile. Re-running only adds what is new."""
    stats = {"posts": 0, "relevant": 0, "links": 0, "new": 0}
    cursor = posts_col.find({"post_text": {"$regex": _LINK_HINT.pattern, "$options": "i"}},
                            {"_id": 0, "post_text": 1, "post_url": 1, "poster_name": 1, "company": 1})
    for post in cursor:
        stats["posts"] += 1
        if not is_relevant(post.get("post_text") or ""):
            continue
        stats["relevant"] += 1
        for rec in links_from_post(post):
            stats["links"] += 1
            stats["new"] += store.add(rec, profile)
    return stats


def check(store: ApplyLinkStore, client, keywords: list[str], max_exp: float, limit: int,
          workers: int = CHECK_WORKERS) -> dict[str, int]:
    """Step 2: check up to `limit` links that are new or due a re-check (several sites at once; each site is
    still paced and robots.txt-checked by the client)."""
    boards = BoardCache(client)
    done: dict[str, int] = {}
    docs = store.to_check(limit)
    if not docs:
        return done
    log.info(f"[ApplyLinks] 🔎 Checking {len(docs)} link(s)…")
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(check_link, doc, client, boards, keywords, max_exp): doc for doc in docs}
        for i, fut in enumerate(as_completed(futures), 1):
            doc, fields = futures[fut], fut.result()          # check_link never raises
            store.save_check(doc["url"], fields)
            state = fields.get("state", "unchecked")
            done[state] = done.get(state, 0) + 1
            job = (fields.get("job") or {}).get("title") or fields.get("note") or ""
            log.info(f"  [{i}/{len(docs)}] {state:<16} {(fields.get('resolved_url') or doc['url'])[:70]}  {job[:60]}")
    return done


CSV_COLUMNS = ["status", "fits_you", "state", "kind", "job_title", "job_location", "work_mode", "posted",
               "open_this", "link_in_post", "post_says", "company", "poster", "post_url", "note", "roles_that_fit",
               "first_seen"]


def export(docs: list[dict], path: Path) -> Path:
    """Step 3: the to-do list as a CSV (opens in Excel / Sheets)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for d in docs:
            job = d.get("job") or {}
            roles = " | ".join(f"{r['title']} ({r.get('location') or r.get('workplace') or '?'}) → {r['url']}"
                               for r in d.get("fit_roles") or [])
            kind = d.get("resolved_kind") or d.get("kind", "")
            ats = d.get("resolved_ats") or d.get("ats") or ""
            first = d.get("first_seen")
            fits = "yes" if d.get("fits") is True else "no" if d.get("fits") is False else ""
            w.writerow([d.get("status", ""), fits, d.get("state", "unchecked"),
                        f"{kind} ({ats})" if ats else kind, job.get("title", ""), job.get("location", ""),
                        job.get("workplace", ""), job.get("posted_at", ""), open_url(d), d["url"], d.get("snippet", ""),
                        d.get("company", ""), d.get("poster", ""), " ".join((d.get("post_urls") or [])[:3]),
                        d.get("note", ""), roles, f"{first:%Y-%m-%d}" if isinstance(first, datetime) else ""])
    return path


def export_path(profile: str) -> Path:
    suffix = "" if profile in ("", "default") else f"_{profile}"
    return Path(data_path("exports", f"apply_links{suffix}.csv"))


def _line(d: dict) -> str:
    job = d.get("job") or {}
    what = job.get("title") or (f"{len(d.get('fit_roles') or [])} role(s) that fit you" if d.get("fit_roles") else "")
    where = job.get("location") or job.get("workplace") or ""
    tag = "✅" if d.get("fits") and d.get("state") == "open" else "👉" if d.get("hint") == "apply" else "•"
    kind = d.get("resolved_kind") or d.get("kind", "")
    context = d.get("snippet", "") if d.get("state") in ("short_unresolved", "page", "open") else d.get("note", "")
    label = " — ".join(x for x in (what, where) if x) or (context or d.get("note") or "")[:70]
    return f"  {tag} [{kind}] {open_url(d)[:80]}  {label}"


def run_apply_links(args) -> dict:
    """CLI entry: --apply-links [--limit N] [--open] [--dry-run], --applied URL, --skip-link URL."""
    from engine.ai.relevance_filter import is_job_relevant
    from engine.core.config import Config
    from engine.research.config import CompanyIntelConfig as CI
    from engine.research.polite_client import PoliteClient

    CI.load(args.profile)
    client: MongoClient = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=8000)
    try:
        client.admin.command("ping")
    except PyMongoError as err:
        log.error(f"[ApplyLinks] ❌ MongoDB not reachable ({err}) — your saved posts are in MongoDB.")
        return {}
    try:
        db = client[Config.MONGO_DB]
        store = ApplyLinkStore(db)

        marks = [(u, "applied") for u in args.applied or []] + [(u, "skipped") for u in args.skip_link or []]
        if marks:
            for url, status in marks:
                n = store.set_status(url, status)
                log.info(f"[ApplyLinks] {'✅' if n else 'ℹ️  not in your list:'} {status}: {url}")
            return {"marked": len(marks)}

        stats = collect(db[Config.MONGO_POSTS_COLLECTION], store, lambda t: is_job_relevant(t)[0], Config.PROFILE_NAME)
        log.info(f"[ApplyLinks] 🔗 {stats['relevant']} of {stats['posts']} saved posts with links match your profile → "
                 f"{stats['links']} link(s), {stats['new']} new")
        xs = collect_x(db, store, Config.PROFILE_NAME, Config.setting("X_RADAR_MIN_BUCKET_LINKS", "watch").lower())
        if xs["links"]:
            log.info(f"[ApplyLinks] 🐦 X Radar: {xs['discoveries']} discoveries → {xs['links']} link(s), {xs['new']} new")

        checked: dict[str, int] = {}
        if not args.dry_run:
            limit = args.limit or DEFAULT_CHECKS
            web = PoliteClient(CI.USER_AGENT, CI.REQUEST_TIMEOUT, CI.DELAY_PER_REQUEST)
            checked = check(store, web, CI.JOB_KEYWORDS, CI.MAX_JOB_EXPERIENCE, limit)
            if checked:
                log.info("[ApplyLinks] 🔎 Checked: " + ", ".join(f"{k} ×{v}" for k, v in sorted(checked.items())))

        todo = store.todo()
        path = export(todo, export_path(Config.PROFILE_NAME))
        fits = sum(1 for d in todo if d.get("fits") and d.get("state") == "open")
        linkedin_short = sum(1 for d in todo if d.get("state") == "short_unresolved")
        log.info(f"\n[ApplyLinks] 📋 {len(todo)} link(s) to look at ({fits} open role(s) that fit you) → {path}")
        for d in todo[:15]:
            log.info(_line(d))
        if linkedin_short:
            log.info(f"[ApplyLinks] ℹ️  {linkedin_short} are LinkedIn short links (lnkd.in): LinkedIn doesn't allow "
                     "following them automatically, so open them yourself (--open opens the top ones)")

        if getattr(args, "open", False) and todo:
            for d in todo[:OPEN_COUNT]:
                webbrowser.open(open_url(d), new=2)
                if d.get("status") == "new":
                    store.set_status(d["url"], "opened")
            log.info(f"[ApplyLinks] 🌐 Opened {min(OPEN_COUNT, len(todo))} link(s) in your browser")
        profile_flag = f" --profile {Config.PROFILE_NAME}" if Config.PROFILE_NAME != "default" else ""
        log.info(f"[ApplyLinks] Done with one? python main.py{profile_flag} --applied URL   (or --skip-link URL)")
        return {**stats, "checked": checked, "todo": len(todo), "fits": fits, "csv": str(path)}
    finally:
        client.close()
