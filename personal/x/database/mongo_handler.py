"""
personal/x/database/mongo_handler.py
X Radar's raw store in the profile's MongoDB database (additive: new collections only).

  x_posts         one per post: id, link, author, time, text, links, hashtags, mentions; which searches found it
  x_people        one per person (saved once, however they were found): handle, name, bio, website, followers,
                  emails / phones written in the bio (with their status), role / company from the AI analysis,
                  which searches found them or which of their posts were saved, first / last seen
  x_search_state  one per profile + tab + search: newest post id seen, last run, cards read
  x_usage         one per profile + day: cards read and searches opened (the daily caps)
  x_settings      one per profile + key: the scoring weights refit by --calibrate
  x_entities      one per company (by domain): name, the posts and authors that named it, first / last seen;
                  its research lives in Company Intel's company_profiles (shared, 30-day cache)
  x_forgotten     one per person you asked X Radar to forget (--forget): never saved again
  x_engagement    one per post replied to (or considered): the reply, its angle and checks, status (drafted /
                  approved / posted / failed / rejected / skipped / expired), when it was posted and its link

Post text is the only long field: it is deleted after X_KEEP_TEXT_DAYS (contacts, links and scores are kept).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient, UpdateOne

from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)


def _re_escape(text: str) -> str:
    import re
    return re.escape(text or "")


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
        self.entities = self.db["x_entities"]
        self.settings = self.db["x_settings"]
        self.engagement = self.db["x_engagement"]
        self.forgotten = self.db["x_forgotten"]
        self.runs = self.db["x_runs"]             # one record per run on the X account (the live trial, trial.py)
        self._forgotten_cache: set[str] | None = None
        self.profile = (Config.PROFILE_NAME or "default").lower()
        self._create_indexes()

    def _create_indexes(self) -> None:
        self.posts.create_index([("post_id", ASCENDING)], unique=True)
        self.posts.create_index([("created_at", DESCENDING)])
        self.people.create_index([("handle_lc", ASCENDING)], unique=True)
        self.searches.create_index([("profile", ASCENDING), ("key", ASCENDING)], unique=True)
        self.usage.create_index([("profile", ASCENDING), ("day", ASCENDING)], unique=True)
        self.entities.create_index([("kind", ASCENDING), ("key", ASCENDING)], unique=True)
        self.posts.create_index([("company.domain", ASCENDING)])
        self.posts.create_index([("hiring_class", ASCENDING)])
        self.posts.create_index([("bucket", ASCENDING), ("scores.priority", DESCENDING)])
        self.settings.create_index([("profile", ASCENDING), ("key", ASCENDING)], unique=True)
        self.engagement.create_index([("profile", ASCENDING), ("post_id", ASCENDING)], unique=True)
        self.engagement.create_index([("profile", ASCENDING), ("status", ASCENDING)])
        self.engagement.create_index([("posted_at", DESCENDING)])
        self.runs.create_index([("profile", ASCENDING), ("started_at", DESCENDING)])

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

    def forgotten_handles(self) -> set[str]:
        if self._forgotten_cache is None:
            self._forgotten_cache = set(self.forgotten.distinct("handle_lc"))
        return self._forgotten_cache

    def save_posts(self, posts: list[dict], query: str, tags: dict | None = None) -> int:
        """Save posts found by `query`; returns how many were new. A post seen again only gains the search."""
        gone = self.forgotten_handles()
        posts = [p for p in posts if ((p.get("author") or {}).get("handle") or "").lower() not in gone]
        if not posts:
            return 0
        now = _utcnow()
        ops = [UpdateOne({"post_id": p["post_id"]},
                         {"$setOnInsert": {**p, "first_seen": now, "source": "x"},
                          "$set": {"last_seen": now},
                          "$addToSet": {**self._tag_sets(query, tags), "seen_by": self.profile}},
                         upsert=True) for p in posts]
        new = self.posts.bulk_write(ops, ordered=False).upserted_count
        self._save_authors(posts, now)
        return new

    def _save_authors(self, posts: list[dict], now: datetime) -> None:
        """Each post's author in x_people, once (by lower-case handle), with the ids of their saved posts."""
        by_handle: dict[str, dict] = {}
        for p in posts:
            author = p.get("author") or {}
            handle = author.get("handle") or ""
            if not handle:
                continue
            rec = by_handle.setdefault(handle.lower(), {"author": author, "ids": []})
            rec["ids"].append(p["post_id"])
        ops = [UpdateOne({"handle_lc": key},
                         {"$setOnInsert": {"handle": r["author"]["handle"], "first_seen": now,
                                           "name": r["author"].get("name") or r["author"]["handle"],
                                           "profile_url": r["author"].get("profile_url")
                                           or f"https://x.com/{r['author']['handle']}"},
                          "$set": {"last_seen": now},
                          "$addToSet": {"found_by": "post author", "seen_by": self.profile,
                                        "post_ids": {"$each": r["ids"]}}},
                         upsert=True) for key, r in by_handle.items()]
        if ops:
            self.people.bulk_write(ops, ordered=False)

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
        # a new analysis can change the class, so the contacts / links are looked at again on the next extraction
        ops = [UpdateOne({"post_id": pid}, {"$set": {"analysis": a, "hiring_class": a.get("hiring_class")},
                                            "$unset": {"extracted": "", "enriched": ""}})
               for pid, a in analyses.items()]
        return self.posts.bulk_write(ops, ordered=False).modified_count

    def known_handles(self) -> set[str]:
        """People a People search already saved (post authors alone don't count: their card still adds a bio)."""
        return {d["handle_lc"] for d in self.people.find({"found_by": {"$regex": "^search: "}}, {"handle_lc": 1})}

    def save_people(self, people: list[dict], query: str, tags: dict | None = None) -> int:
        """Save people found by a People search; returns how many were new. The bio is refreshed when seen again."""
        gone = self.forgotten_handles()
        people = [p for p in people if p["handle"].lower() not in gone]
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

    def add_usage(self, read: int = 0, searches: int = 0, profiles: int = 0, trend_read: int = 0,
                  trend_searches: int = 0) -> None:
        inc = {"read": read, "searches": searches, "profiles": profiles}
        if trend_read or trend_searches:                 # X Trends (Top tab) has its own daily cap
            inc |= {"trend_read": trend_read, "trend_searches": trend_searches}
        self.usage.update_one({"profile": self.profile, "day": _today()},
                              {"$inc": inc,
                               "$set": {"updated_at": _utcnow()}},
                              upsert=True)

    # ── author profiles, contacts and links ───────────────────
    def profiles_to_read(self, limit: int, cache_days: float, classes: tuple[str, ...]) -> list[str]:
        """
        Handles whose profile page is worth opening: authors of analysed posts in `classes` (in that order, newest
        post first), not opened in the last `cache_days` days.
        """
        if limit <= 0:
            return []
        rank = {c: i for i, c in enumerate(classes)}
        best: dict[str, tuple[int, float]] = {}
        names: dict[str, str] = {}
        for d in self.posts.find({"analysis.status": "analysed", "analysis.hiring_class": {"$in": list(classes)}},
                                 {"author.handle": 1, "analysis.hiring_class": 1, "created_at": 1}):
            handle = (d.get("author") or {}).get("handle") or ""
            if not handle:
                continue
            when = d.get("created_at")
            key = (rank[d["analysis"]["hiring_class"]], -when.timestamp() if isinstance(when, datetime) else 0.0)
            if handle.lower() not in best or key < best[handle.lower()]:
                best[handle.lower()] = key
                names[handle.lower()] = handle
        since = _utcnow() - timedelta(days=cache_days)
        fresh = {d["handle_lc"] for d in self.people.find({"handle_lc": {"$in": list(best)},
                                                          "profile_read_at": {"$gte": since}}, {"handle_lc": 1})}
        order = sorted((h for h in best if h not in fresh), key=lambda h: best[h])
        return [names[h] for h in order[:limit]]

    def save_profiles(self, records: list[dict]) -> int:
        """Store what each opened profile showed (or why it couldn't be read); returns how many were read."""
        now, read = _utcnow(), 0
        for r in records:
            key = {"handle_lc": r["handle"].lower()}
            insert = {"handle": r["handle"], "first_seen": now}
            if r.get("missing"):
                self.people.update_one(key, {"$set": {"profile_read_at": now, "profile_missing": r["missing"]},
                                             "$setOnInsert": insert}, upsert=True)
                continue
            read += 1
            fields = {k: r[k] for k in ("name", "bio", "website", "followers") if r.get(k) not in (None, "", {})}
            self.people.update_one(key, {"$set": {**fields, "profile_read_at": now, "last_seen": now},
                                         "$unset": {"profile_missing": ""}, "$setOnInsert": insert}, upsert=True)
        return read

    def posts_to_extract(self, limit: int, version: int) -> list[dict]:
        """Kept posts the AI has looked at (newest first) with no extraction yet, or one from an older version."""
        fields = {"_id": 0, "post_id": 1, "text": 1, "author": 1, "links": 1, "analysis": 1}
        flt = {"prefilter.keep": True, "analysis": {"$exists": True},
               "$or": [{"extracted": {"$exists": False}}, {"extracted.version": {"$lt": version}}]}
        return list(self.posts.find(flt, fields).sort("created_at", DESCENDING).limit(max(0, limit)))

    def save_extracted(self, post: dict, extracted: dict) -> None:
        """A post's contacts and checked links; its author's role / company from the analysis go on x_people."""
        self.posts.update_one({"post_id": post["post_id"]}, {"$set": {"extracted": extracted},
                                                            "$unset": {"enriched": ""}})
        handle = (post.get("author") or {}).get("handle") or ""
        author = (post.get("analysis") or {}).get("author") or {}
        fields = {k: v for k, v in (("role", author.get("person_role")), ("company", author.get("company_name")),
                                    ("company_domain", author.get("company_domain"))) if v and v != "unknown"}
        if handle and fields:
            self.people.update_one({"handle_lc": handle.lower()}, {"$set": fields})

    def people_to_check(self, limit: int, bio_hash: Callable[[str], str]) -> list[dict]:
        """People whose bio changed since its contacts were read, or whose website link isn't followed yet."""
        out: list[dict] = []
        for d in self.people.find({"$or": [{"bio": {"$nin": [None, ""]}}, {"website.url": {"$exists": True}}]},
                                  {"_id": 0, "handle_lc": 1, "bio": 1, "website": 1, "contacts.bio_hash": 1}):
            if len(out) >= limit:
                break
            changed = bio_hash(d.get("bio") or "") != (d.get("contacts") or {}).get("bio_hash")
            site = d.get("website") or {}
            if changed or (site.get("url") and "resolved" not in site):
                out.append(d)
        return out

    def save_person_contacts(self, handle_lc: str, contacts: dict | None, website_resolved: str | None) -> None:
        """Bio contacts (emails / phones with their status) and where the website link goes ('' = couldn't follow)."""
        fields: dict = {}
        if contacts is not None:
            fields.update(contacts=contacts, emails=contacts.get("emails") or [], phones=contacts.get("phones") or [])
        if website_resolved is not None:
            fields["website.resolved"] = website_resolved
        if fields:
            self.people.update_one({"handle_lc": handle_lc}, {"$set": fields})

    # ── company research and why it matters ───────────────────
    def posts_to_enrich(self, limit: int, version: int, classes: tuple[str, ...]) -> list[dict]:
        """Analysed, extracted posts in `classes` (newest first) not enriched yet, or by an older version."""
        fields = {"_id": 0, "post_id": 1, "text": 1, "author": 1, "analysis": 1, "extracted": 1, "created_at": 1}
        flt = {"prefilter.keep": True, "analysis.status": "analysed", "analysis.hiring_class": {"$in": list(classes)},
               "extracted": {"$exists": True},
               "$or": [{"enriched": {"$exists": False}}, {"enriched.version": {"$lt": version}}]}
        return list(self.posts.find(flt, fields).sort("created_at", DESCENDING).limit(max(0, limit)))

    def people_for(self, handles: list[str]) -> dict[str, dict]:
        """handle_lc → the person's bio and website (for the company and the author's link to it)."""
        keys = list({h.lower() for h in handles if h})
        return {d["handle_lc"]: d for d in self.people.find({"handle_lc": {"$in": keys}},
                                                            {"_id": 0, "handle_lc": 1, "bio": 1, "website": 1,
                                                             "emails": 1})}

    def save_enrichment(self, post: dict, company: dict, why: dict, version: int) -> None:
        now = _utcnow()
        self.posts.update_one({"post_id": post["post_id"]},
                              {"$set": {"company": company, "why_it_matters": why,
                                        "enriched": {"version": version, "at": now}}})
        domain = company.get("domain")
        if not domain:
            return
        handle = (post.get("author") or {}).get("handle") or ""
        add: dict = {"post_ids": post["post_id"]}
        if handle:
            add["handles"] = handle.lower()
        self.entities.update_one({"kind": "company", "key": domain},
                                 {"$setOnInsert": {"first_seen": now},
                                  "$set": {"last_seen": now, "status": company.get("status"),
                                           **({"name": company["name"]} if company.get("name") else {})},
                                  "$addToSet": add}, upsert=True)

    def enrichment_counts(self) -> dict:
        """For --status: discoveries with a company, verified ones, companies, and who wrote the 'why'."""
        p = self.posts
        return {"enriched": p.count_documents({"enriched": {"$exists": True}}),
                "with_company": p.count_documents({"company.domain": {"$exists": True}}),
                "verified": p.count_documents({"company.status": "verified"}),
                "companies": self.entities.count_documents({"kind": "company"}),
                "why_ai": p.count_documents({"why_it_matters.by": "ai"}),
                "why_rules": p.count_documents({"why_it_matters.by": "rules"})}

    # ── scores, buckets, calibration ──────────────────────────
    def posts_to_score(self, days: float) -> list[dict]:
        """Analysed, kept posts never scored, or first seen in the last `days` (freshness changes their score)."""
        since = _utcnow() - timedelta(days=days)
        fields = {"_id": 0, "post_id": 1, "text": 1, "created_at": 1, "topics": 1, "analysis": 1, "extracted": 1,
                  "company": 1, "metrics": 1}
        return list(self.posts.find({"prefilter.keep": True, "analysis.status": "analysed",
                                     "$or": [{"scores": {"$exists": False}}, {"first_seen": {"$gte": since}}]},
                                    fields))

    def save_scores(self, scored: list[tuple[str, dict]]) -> int:
        if not scored:
            return 0
        from personal.x.trial import USEFUL_BUCKETS

        ops = [UpdateOne({"post_id": pid}, {"$set": {"scores": sc, "bucket": sc["bucket"]}}) for pid, sc in scored]
        matched = self.posts.bulk_write(ops, ordered=False).matched_count
        # the first time a post reaches a useful bucket (the live trial counts it then, even if it drops later)
        useful = [UpdateOne({"post_id": pid, "useful_at": {"$exists": False}}, {"$set": {"useful_at": _utcnow()}})
                  for pid, sc in scored if sc.get("bucket") in USEFUL_BUCKETS]
        if useful:
            self.posts.bulk_write(useful, ordered=False)
        return matched

    def in_bucket(self, bucket: str, limit: int) -> list[dict]:
        """A bucket's discoveries, highest priority first."""
        flt = {"bucket": bucket} if bucket != "all" else {"bucket": {"$exists": True}}
        return list(self.posts.find(flt, {"_id": 0}).sort("scores.priority", DESCENDING).limit(max(1, limit)))

    def bucket_counts(self) -> dict[str, int]:
        return {str(d["_id"]): d["n"] for d in self.posts.aggregate([
            {"$match": {"bucket": {"$exists": True}}}, {"$group": {"_id": "$bucket", "n": {"$sum": 1}}}])}

    def for_calibration(self, n: int, buckets: tuple[str, ...]) -> list[dict]:
        """Up to `n` scored discoveries you haven't marked yet, taken in turn from each bucket (newest first)."""
        pools = [list(self.posts.find({"bucket": b, "feedback": {"$exists": False}}, {"_id": 0})
                      .sort("first_seen", DESCENDING).limit(n)) for b in buckets]
        out: list[dict] = []
        while len(out) < n and any(pools):
            for pool in pools:
                if pool and len(out) < n:
                    out.append(pool.pop(0))
        return out

    def save_feedback(self, post_id: str, up: bool) -> None:
        self.posts.update_one({"post_id": post_id},
                              {"$set": {"feedback": {"label": "up" if up else "down", "at": _utcnow()}}})

    def labelled_rows(self) -> list[tuple[dict, int]]:
        """(part fractions, 1 = 👍 / 0 = 👎) for every marked, scored discovery."""
        return [(d["scores"].get("fractions") or {}, 1 if d["feedback"]["label"] == "up" else 0)
                for d in self.posts.find({"feedback.label": {"$in": ["up", "down"]}, "scores.fractions": {"$exists": True}},
                                         {"scores.fractions": 1, "feedback": 1})]

    def get_weights(self) -> dict | None:
        doc = self.settings.find_one({"profile": self.profile, "key": "weights"})
        return doc.get("value") if doc else None

    def save_weights(self, weights: dict, labels: int) -> None:
        self.settings.update_one({"profile": self.profile, "key": "weights"},
                                 {"$set": {"value": weights, "labels": labels, "updated_at": _utcnow()}}, upsert=True)

    # ── hand-offs (email drafts, apply links, Company Intel) ───
    def posts_for_handoff(self, buckets: list[str]) -> list[dict]:
        """Scored discoveries in `buckets` (best first)."""
        return list(self.posts.find({"bucket": {"$in": buckets}}, {"_id": 0}).sort("scores.priority", DESCENDING))

    def save_handoff(self, post_id: str, kind: str, data: dict) -> None:
        self.posts.update_one({"post_id": post_id}, {"$set": {f"handoff.{kind}": {**data, "at": _utcnow()}}})

    def handoff_counts(self) -> dict:
        p = self.posts
        return {"drafted": p.count_documents({"handoff.email.status": {"$in": ["drafted", "sent"]}}),
                "skipped": p.count_documents({"handoff.email.status": "skipped_duplicate"})}

    def extraction_counts(self) -> dict:
        """For --status: posts with emails / phones / apply links / dead links, people with profiles and contacts."""
        p, pe = self.posts, self.people
        return {"extracted": p.count_documents({"extracted": {"$exists": True}}),
                "with_email": p.count_documents({"extracted.emails.0": {"$exists": True}}),
                "with_phone": p.count_documents({"extracted.phones.0": {"$exists": True}}),
                "with_apply": p.count_documents({"extracted.apply_urls.0": {"$exists": True}}),
                "dead_links": p.count_documents({"extracted.dead_links": {"$gt": 0}}),
                "profiles_read": pe.count_documents({"profile_read_at": {"$exists": True},
                                                     "profile_missing": {"$exists": False}}),
                "people_with_email": pe.count_documents({"emails.0": {"$exists": True}}),
                "people_with_phone": pe.count_documents({"phones.0": {"$exists": True}}),
                "profiles_today": int(self.usage_today().get("profiles") or 0)}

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

    # ── replies (--x-engage) ──────────────────────────────────
    def get_setting(self, key: str) -> dict | None:
        return self.settings.find_one({"profile": self.profile, "key": key}, {"_id": 0})

    def set_setting(self, key: str, value, **extra) -> None:
        self.settings.update_one({"profile": self.profile, "key": key},
                                 {"$set": {"value": value, **extra, "updated_at": _utcnow()}}, upsert=True)

    def posts_to_engage(self, hours: float, limit: int) -> list[dict]:
        """Analysed posts first seen in the last `hours` that have no reply record yet (newest first)."""
        since = _utcnow() - timedelta(hours=hours)
        done = self.engagement.distinct("post_id", {"profile": self.profile})
        fields = {"_id": 0, "post_id": 1, "post_url": 1, "text": 1, "author": 1, "created_at": 1, "first_seen": 1,
                  "analysis": 1, "bucket": 1, "scores.priority": 1}
        return list(self.posts.find({"first_seen": {"$gte": since}, "analysis.status": "analysed",
                                     "post_id": {"$nin": done}}, fields).sort("first_seen", DESCENDING).limit(limit))

    def engaged_authors(self, days: int) -> set[str]:
        """Authors with a reply posted in the last `days`, or one waiting (drafted / approved)."""
        since = _utcnow() - timedelta(days=days)
        return set(self.engagement.distinct("author_lc", {"profile": self.profile, "$or": [
            {"status": {"$in": ["drafted", "approved"]}}, {"posted_at": {"$gte": since}}]}))

    def posted_authors(self, days: int) -> set[str]:
        since = _utcnow() - timedelta(days=days)
        return set(self.engagement.distinct("author_lc", {"profile": self.profile, "status": "posted",
                                                          "posted_at": {"$gte": since}}))

    def recent_replies(self, n: int = 50) -> list[str]:
        cur = self.engagement.find({"profile": self.profile, "status": {"$in": ["posted", "approved", "drafted"]}},
                                   {"_id": 0, "text": 1}).sort("updated_at", DESCENDING).limit(n)
        return [d["text"] for d in cur if d.get("text")]

    def save_replies(self, records: list[dict]) -> int:
        now = _utcnow()
        ops = [UpdateOne({"profile": self.profile, "post_id": r["post_id"]},
                         {"$setOnInsert": {**r, "profile": self.profile, "created_at": now, "updated_at": now}},
                         upsert=True) for r in records]
        return self.engagement.bulk_write(ops, ordered=False).upserted_count if ops else 0

    def replies(self, statuses: list[str], ids: list[str] | None = None) -> list[dict]:
        flt: dict = {"profile": self.profile, "status": {"$in": statuses}}
        if ids is not None:
            flt["post_id"] = {"$in": ids}
        return list(self.engagement.find(flt, {"_id": 0}).sort([("quality", DESCENDING), ("created_at", ASCENDING)]))

    def set_reply(self, post_id: str, **fields) -> None:
        self.engagement.update_one({"profile": self.profile, "post_id": post_id},
                                   {"$set": {**fields, "updated_at": _utcnow()}})

    def replies_posted_since(self, hours: float = 24.0) -> int:
        since = _utcnow() - timedelta(hours=hours)
        return self.engagement.count_documents({"profile": self.profile, "status": "posted",
                                                "posted_at": {"$gte": since}})

    def reply_times(self) -> tuple[datetime | None, datetime | None]:
        """(first, last) time a reply was posted."""
        flt = {"profile": self.profile, "status": "posted", "posted_at": {"$ne": None}}
        first = self.engagement.find_one(flt, {"posted_at": 1}, sort=[("posted_at", ASCENDING)])
        last = self.engagement.find_one(flt, {"posted_at": 1}, sort=[("posted_at", DESCENDING)])
        return (first or {}).get("posted_at"), (last or {}).get("posted_at")

    # ── the live trial (personal/x/trial.py) ───────────────────
    def save_run(self, rec: dict) -> None:
        self.runs.insert_one({k: v for k, v in rec.items() if k != "_id"})

    def all_runs(self) -> list[dict]:
        return list(self.runs.find({"profile": self.profile}, {"_id": 0}).sort("started_at", ASCENDING))

    def read_by_day(self, since: datetime) -> dict[str, dict]:
        """Posts read per UTC day: X Radar's (the daily cap's own count) and X Trends' own."""
        return {d["day"]: {"read": int(d.get("read") or 0), "trend_read": int(d.get("trend_read") or 0)}
                for d in self.usage.find({"profile": self.profile, "day": {"$gte": since.strftime("%Y-%m-%d")}},
                                         {"_id": 0, "day": 1, "read": 1, "trend_read": 1})}

    def useful_by_day(self, since: datetime, buckets: tuple[str, ...] = ()) -> dict[str, int]:
        """Posts first seen per UTC day that ever reached a useful bucket (useful_at, stamped by save_scores)."""
        pipe: list[dict[str, Any]] = [
            {"$match": {"first_seen": {"$gte": since}, "useful_at": {"$exists": True}}},
            {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$first_seen"}}, "n": {"$sum": 1}}}]
        return {str(d["_id"]): d["n"] for d in self.posts.aggregate(pipe)}

    def replies_since(self, since: datetime) -> list[dict]:
        return list(self.engagement.find({"profile": self.profile, "created_at": {"$gte": since}},
                                         {"_id": 0, "status": 1, "approved_by": 1, "created_at": 1}))

    def reply_counts(self) -> dict:
        pipe: list[dict[str, Any]] = [{"$match": {"profile": self.profile}},
                                      {"$group": {"_id": "$status", "n": {"$sum": 1}}}]
        return {d["_id"]: d["n"] for d in self.engagement.aggregate(pipe)}

    # ── digest, trends, entities, export, forget ──────────────
    def posts_since(self, days: float) -> list[dict]:
        """Analysed posts first seen in the last `days` (the digest, the trends, the export)."""
        since = _utcnow() - timedelta(days=days)
        return list(self.posts.find({"first_seen": {"$gte": since}, "analysis.status": "analysed"}, {"_id": 0}))

    def people_all(self) -> list[dict]:
        return list(self.people.find({}, {"_id": 0}))

    def posts_by_author(self, handle: str) -> list[dict]:
        return list(self.posts.find({"author.handle": {"$regex": f"^{_re_escape(handle)}$", "$options": "i"}},
                                    {"_id": 0}).sort("first_seen", DESCENDING))

    def posts_by_company(self, key: str) -> list[dict]:
        """Discoveries naming a company, by domain or (case-insensitive) name."""
        rx = {"$regex": f"^{_re_escape(key)}$", "$options": "i"}
        return list(self.posts.find({"$or": [{"company.domain": key.lower()}, {"company.name": rx}]},
                                    {"_id": 0}).sort("first_seen", DESCENDING))

    def person(self, handle: str) -> dict | None:
        return self.people.find_one({"handle_lc": handle.lower()}, {"_id": 0})

    def company_entity(self, key: str) -> dict | None:
        rx = {"$regex": f"^{_re_escape(key)}$", "$options": "i"}
        return self.entities.find_one({"kind": "company", "$or": [{"key": key.lower()}, {"name": rx}]}, {"_id": 0})

    def replies_to(self, handle: str) -> list[dict]:
        return list(self.engagement.find({"author_lc": handle.lower()}, {"_id": 0}).sort("created_at", DESCENDING))

    def forget(self, handle: str, reason: str = "") -> dict:
        """Delete a person, their posts and their reply records (your posted reply keeps only its own link), and
        never save them again. Emails already sent stay in the shared send ledger, so they are never emailed again."""
        key = handle.lstrip("@").lower()
        rx = {"$regex": f"^{_re_escape(key)}$", "$options": "i"}
        ids = [d["post_id"] for d in self.posts.find({"author.handle": rx}, {"post_id": 1})]
        out = {"people": self.people.delete_many({"handle_lc": key}).deleted_count,
               "posts": self.posts.delete_many({"author.handle": rx}).deleted_count,
               "replies": self.engagement.delete_many({"author_lc": key, "status": {"$ne": "posted"}}).deleted_count}
        self.engagement.update_many({"author_lc": key, "status": "posted"},
                                    {"$unset": {"post_text": "", "author.name": ""}})
        if ids:
            self.entities.update_many({"post_ids": {"$in": ids}}, {"$pull": {"post_ids": {"$in": ids}}})
        self.entities.update_many({"handles": key}, {"$pull": {"handles": key}})
        self.forgotten.update_one({"handle_lc": key}, {"$set": {"handle_lc": key, "reason": reason, "at": _utcnow()}},
                                  upsert=True)
        self._forgotten_cache = None
        return out

    def drop_old_text(self, days: float) -> int:
        """Delete the text of posts first seen more than `days` ago (X_KEEP_TEXT_DAYS); contacts, links, scores stay."""
        if days <= 0:
            return 0
        before = _utcnow() - timedelta(days=days)
        n = self.posts.update_many({"first_seen": {"$lt": before}, "text": {"$exists": True}},
                                   {"$unset": {"text": ""}, "$set": {"text_dropped_at": _utcnow()}}).modified_count
        self.engagement.update_many({"created_at": {"$lt": before}, "post_text": {"$exists": True}},
                                    {"$unset": {"post_text": ""}})
        return n

    def close(self) -> None:
        self.client.close()
