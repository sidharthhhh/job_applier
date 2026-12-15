"""
personal/x/database/mongo_handler.py
X Radar's raw store in the profile's MongoDB database (additive: new collections only).

  x_posts         one per post: id, link, author, time, text, links, hashtags, mentions; which searches found it
  x_people        one per person: handle, name, bio as shown, which searches found them, first / last seen
  x_search_state  one per profile + tab + search: newest post id seen, last run, cards read
  x_usage         one per profile + day: cards read and searches opened (the daily caps)

Post text is the only long field; later phases delete it after X_KEEP_TEXT_DAYS.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient, UpdateOne

from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)


def _utcnow() -> datetime:
    """Naive UTC, like every other timestamp in this database."""
    return datetime.now(UTC).replace(tzinfo=None)


def _today() -> str:
    return _utcnow().strftime("%Y-%m-%d")


def search_key(tab: str, query: str) -> str:
    return hashlib.sha1(f"{tab}|{' '.join(query.lower().split())}".encode()).hexdigest()


class XStore:
    def __init__(self, client: MongoClient | None = None):
        self.client: MongoClient[dict[str, Any]] = client or MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=5000)
        self.client.admin.command("ping")
        self.db = self.client[Config.MONGO_DB]
        self.posts = self.db["x_posts"]
        self.people = self.db["x_people"]
        self.searches = self.db["x_search_state"]
        self.usage = self.db["x_usage"]
        self.profile = (Config.PROFILE_NAME or "default").lower()
        self._create_indexes()

    def _create_indexes(self) -> None:
        self.posts.create_index([("post_id", ASCENDING)], unique=True)
        self.posts.create_index([("created_at", DESCENDING)])
        self.people.create_index([("handle_lc", ASCENDING)], unique=True)
        self.searches.create_index([("profile", ASCENDING), ("key", ASCENDING)], unique=True)
        self.usage.create_index([("profile", ASCENDING), ("day", ASCENDING)], unique=True)

    # ── posts and people ──────────────────────────────────────
    def known_post_ids(self, ids: list[str] | None = None) -> set[str]:
        """Post ids already saved (all of them, or those among `ids`)."""
        flt = {"post_id": {"$in": list(ids)}} if ids is not None else {}
        return {d["post_id"] for d in self.posts.find(flt, {"post_id": 1})}

    @staticmethod
    def _tag_sets(query: str, tags: dict | None) -> dict:
        """$addToSet for the search that found a record: its query, and its field / intent when it has them."""
        add: dict = {"found_by": query}
        for field, key in (("domains", "domain"), ("intents", "intent")):
            if (tags or {}).get(key):
                add[field] = tags[key]                          # type: ignore[index]
        return add

    def save_posts(self, posts: list[dict], query: str, tags: dict | None = None) -> int:
        """Save posts found by `query`; returns how many were new. A post seen again only gains the search."""
        if not posts:
            return 0
        now = _utcnow()
        ops = [UpdateOne({"post_id": p["post_id"]},
                         {"$setOnInsert": {**p, "first_seen": now, "source": "x"},
                          "$set": {"last_seen": now},
                          "$addToSet": {**self._tag_sets(query, tags), "seen_by": self.profile}},
                         upsert=True) for p in posts]
        return self.posts.bulk_write(ops, ordered=False).upserted_count

    def known_text_hashes(self) -> set[str]:
        """Text fingerprints of the posts kept so far (the prefilter drops the same text posted again)."""
        return {h for h in self.posts.distinct("text_hash", {"prefilter.keep": True}) if h}

    def posts_to_analyse(self, limit: int, again: bool = False) -> list[dict]:
        """Kept posts with no analysis yet (newest first); `again` = also those analysed before, after the new ones.
        Each post gets its author's bio when a People search saved that person."""
        flt: dict = {"prefilter.keep": True}
        fields = {"_id": 0, "post_id": 1, "text": 1, "author": 1, "links": 1}
        fresh = list(self.posts.find({**flt, "analysis.status": {"$ne": "analysed"}}, fields)
                     .sort("created_at", DESCENDING).limit(limit))
        if again and len(fresh) < limit:
            fresh += list(self.posts.find({**flt, "analysis.status": "analysed"}, fields)
                          .sort("created_at", DESCENDING).limit(limit - len(fresh)))
        handles = {(p.get("author") or {}).get("handle", "").lower() for p in fresh}
        bios = {d["handle_lc"]: d.get("bio", "") for d in self.people.find({"handle_lc": {"$in": list(handles)}},
                                                                          {"handle_lc": 1, "bio": 1})}
        for p in fresh:
            author = p.setdefault("author", {})
            if bios.get(author.get("handle", "").lower()):
                author["bio"] = bios[author["handle"].lower()]
        return fresh

    def save_analyses(self, analyses: dict[str, dict]) -> int:
        """Store each post's analysis (replacing an older one); returns how many were saved."""
        if not analyses:
            return 0
        ops = [UpdateOne({"post_id": pid}, {"$set": {"analysis": a, "hiring_class": a.get("hiring_class")}})
               for pid, a in analyses.items()]
        return self.posts.bulk_write(ops, ordered=False).modified_count

    def known_handles(self) -> set[str]:
        return {d["handle_lc"] for d in self.people.find({}, {"handle_lc": 1})}

    def save_people(self, people: list[dict], query: str, tags: dict | None = None) -> int:
        """Save people found by a People search; returns how many were new. The bio is refreshed when seen again."""
        if not people:
            return 0
        now = _utcnow()
        ops = []
        for p in people:
            fresh = {k: v for k, v in p.items() if k in ("name", "bio", "profile_url") and v}
            ops.append(UpdateOne({"handle_lc": p["handle"].lower()},
                                 {"$setOnInsert": {"handle": p["handle"], "first_seen": now},
                                  "$set": {**fresh, "last_seen": now},
                                  "$addToSet": {**self._tag_sets(f"search: {query}", tags),
                                                "seen_by": self.profile}},
                                 upsert=True))
        return self.people.bulk_write(ops, ordered=False).upserted_count

    # ── searches and caps ─────────────────────────────────────
    def search_state(self, tab: str, query: str) -> dict:
        return self.searches.find_one({"profile": self.profile, "key": search_key(tab, query)}) or {}

    def recently_searched(self, hours: float) -> set[str]:
        """Keys of this profile's searches finished in the last `hours`."""
        if hours <= 0:
            return set()
        since = _utcnow() - timedelta(hours=hours)
        return {d["key"] for d in self.searches.find({"profile": self.profile, "last_run": {"$gte": since}}, {"key": 1})}

    def last_runs(self) -> dict[str, datetime]:
        """search key → when this profile last ran it (orders searches: longest ago first)."""
        return {d["key"]: d["last_run"] for d in self.searches.find({"profile": self.profile}, {"key": 1, "last_run": 1})
                if d.get("last_run")}

    def mark_search(self, tab: str, query: str, newest_id: int, read: int, new: int) -> None:
        state = self.search_state(tab, query)
        newest = max(int(state.get("newest_id") or 0), int(newest_id or 0))
        self.searches.update_one(
            {"profile": self.profile, "key": search_key(tab, query)},
            {"$set": {"tab": tab, "query": query, "newest_id": newest, "last_run": _utcnow(),
                      "last_read": read, "last_new": new},
             "$inc": {"runs": 1, "total_read": read, "total_new": new}},
            upsert=True)

    def usage_today(self) -> dict:
        return self.usage.find_one({"profile": self.profile, "day": _today()}) or {}

    def add_usage(self, read: int = 0, searches: int = 0) -> None:
        self.usage.update_one({"profile": self.profile, "day": _today()},
                              {"$inc": {"read": read, "searches": searches}, "$set": {"updated_at": _utcnow()}},
                              upsert=True)

    def stats(self) -> dict:
        today = self.usage_today()
        return {"posts": self.posts.count_documents({}), "people": self.people.count_documents({}),
                "searches": self.searches.count_documents({"profile": self.profile}),
                "read_today": int(today.get("read") or 0), "searches_today": int(today.get("searches") or 0)}

    def analysis_counts(self) -> dict:
        """For --status: analysed posts per hiring class, and how many wait for (or failed) the analysis."""
        classes = {str(d["_id"]): d["n"] for d in self.posts.aggregate([
            {"$match": {"analysis.status": "analysed"}},
            {"$group": {"_id": "$analysis.hiring_class", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}])}
        return {"classes": classes,
                "unanalysed": self.posts.count_documents({"analysis.status": "unanalysed"}),
                "waiting": self.posts.count_documents({"prefilter.keep": True, "analysis": {"$exists": False}})}

    def breakdown(self) -> dict:
        """For --status: kept vs dropped posts with the top drop reasons, posts per field and per intent."""
        def count(pipeline: list[dict]) -> dict[str, int]:
            return {str(d["_id"]): d["n"] for d in self.posts.aggregate(pipeline) if d["_id"] not in (None, "")}
        return {
            "kept": self.posts.count_documents({"prefilter.keep": True}),
            "dropped": self.posts.count_documents({"prefilter.keep": False}),
            "reasons": count([{"$match": {"prefilter.keep": False}},
                              {"$group": {"_id": "$prefilter.reason", "n": {"$sum": 1}}},
                              {"$sort": {"n": -1}}, {"$limit": 5}]),
            "topics": count([{"$unwind": "$topics"}, {"$group": {"_id": "$topics", "n": {"$sum": 1}}},
                             {"$sort": {"n": -1}}]),
            "intents": count([{"$unwind": "$intents"}, {"$group": {"_id": "$intents", "n": {"$sum": 1}}},
                              {"$sort": {"n": -1}}]),
        }

    def close(self) -> None:
        self.client.close()
