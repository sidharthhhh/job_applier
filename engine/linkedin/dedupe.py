"""
engine/linkedin/dedupe.py
  --dedupe-posts   remove repeat copies of the same LinkedIn post from the profile's database (--dry-run: count only)

Before the duplicate check was fixed, a post without a link was saved again whenever LinkedIn's age label had changed
("15m •" → "16m •"). Copies are found with the fingerprint the scraper now uses (engine/linkedin/incremental.py):
  · per post the OLDEST copy is kept; it gets every profile that saw a copy (seen_by), plus the query that found it
    and a link when only a copy had them
  · every stored fingerprint is brought up to date, so the database's own duplicate check recognises older posts too
  · the removed copies are written to exports/duplicate_posts_backup_<database>_<time>.json first
Only the posts collection changes: emails, sent history and replies are never touched. Run it while no LinkedIn run
is going. A database shared by several profiles is cleaned once for all of them.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.log import get_logger
from engine.linkedin.incremental import content_hash

log = get_logger(__name__)

_BATCH = 500


def find_copies(docs: list[dict]) -> tuple[list[tuple[Any, dict]], list[Any], int]:
    """(updates for the kept posts: (_id, fields to set), _ids of the copies to remove, posts that had copies).
    Posts without text are left alone."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for d in docs:
        h = content_hash(d.get("post_text") or "")
        if h:
            groups[h].append(d)
    updates: list[tuple[Any, dict]] = []
    remove: list[Any] = []
    with_copies = 0
    for h, copies in groups.items():
        copies.sort(key=lambda d: d["_id"])                  # ObjectIds grow with insert time: oldest first
        keep, rest = copies[0], copies[1:]
        change: dict[str, Any] = {}
        if keep.get("content_hash") != h:
            change["content_hash"] = h
        if rest:
            with_copies += 1
            remove += [d["_id"] for d in rest]
            seen = sorted({s for d in copies for s in (d.get("seen_by") or [])})
            if seen != sorted(keep.get("seen_by") or []):
                change["seen_by"] = seen
            for field in ("search_query", "post_url"):
                if not keep.get(field):
                    value = next((d[field] for d in rest if d.get(field)), None)
                    if value:
                        change[field] = value
        if change:
            updates.append((keep["_id"], change))
    return updates, remove, with_copies


def dedupe_collection(col, backup_dir: Path, label: str, apply: bool) -> dict:
    """Plan (and with apply=True, carry out) the clean-up of one posts collection."""
    from bson import json_util
    from pymongo import UpdateOne
    from pymongo.errors import BulkWriteError

    docs = list(col.find({}))
    updates, remove, with_copies = find_copies(docs)
    stats: dict[str, Any] = {"posts": len(docs), "copies": len(remove), "posts_with_copies": with_copies,
                             "kept": len(docs) - len(remove), "fingerprints_updated": len(updates), "backup": ""}
    if not apply or not (remove or updates):
        return stats
    if remove:
        by_id = {d["_id"]: d for d in docs}
        backup_dir.mkdir(parents=True, exist_ok=True)
        path = backup_dir / f"duplicate_posts_backup_{label}_{datetime.now():%Y%m%d_%H%M%S}.json"
        path.write_text(json_util.dumps([by_id[i] for i in remove], indent=1), encoding="utf-8")
        stats["backup"] = str(path)
        for i in range(0, len(remove), _BATCH):            # copies first: the kept post may take over their link
            col.delete_many({"_id": {"$in": remove[i:i + _BATCH]}})
    failed = 0
    for i in range(0, len(updates), _BATCH):
        ops = [UpdateOne({"_id": _id}, {"$set": fields}) for _id, fields in updates[i:i + _BATCH]]
        try:
            col.bulk_write(ops, ordered=False)
        except BulkWriteError as err:                      # e.g. a run saved the same post meanwhile: keep going
            failed += len(err.details.get("writeErrors", []))
    stats["failed_updates"] = failed
    return stats


def run_dedupe(args) -> dict:
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from engine.core.config import Config
    from engine.core.paths import data_path

    Config.load(args.profile)
    client: MongoClient = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=8000)
    try:
        client.admin.command("ping")
    except PyMongoError as err:
        log.error(f"[Dedupe] ❌ MongoDB not reachable ({err})")
        return {}
    apply = not getattr(args, "dry_run", False)
    try:
        col = client[Config.MONGO_DB][Config.MONGO_POSTS_COLLECTION]
        stats = dedupe_collection(col, Path(data_path("exports")), Config.MONGO_DB, apply)
    finally:
        client.close()
    log.info(f"[Dedupe] 🧹 Database {Config.MONGO_DB}: {stats['posts']} saved posts, {stats['posts_with_copies']} of "
             f"them saved more than once → {stats['copies']} repeat copies")
    if not apply:
        log.info(f"[Dedupe] 🧪 Dry run: nothing changed. Without --dry-run, {stats['copies']} copies are removed "
                 f"(backup first), {stats['kept']} posts stay and {stats['fingerprints_updated']} get an up-to-date "
                 "fingerprint.")
    elif stats["copies"] or stats["fingerprints_updated"]:
        log.info(f"[Dedupe] ✅ Removed {stats['copies']} copies; {stats['kept']} posts left; "
                 f"{stats['fingerprints_updated']} fingerprints updated"
                 + (f" ({stats['failed_updates']} could not be updated)" if stats.get("failed_updates") else ""))
        if stats["backup"]:
            log.info(f"[Dedupe] 💾 Removed copies backed up to {stats['backup']}")
    else:
        log.info("[Dedupe] ✅ Nothing to clean: no repeat copies.")
    return stats
