"""
engine/trends/store.py
MongoDB storage for Tech Trends (your profile's database):

  trend_items      every item read (one per source + id / link), so news feeds that only hold a few days still
                   build the full window over several runs
                   (X Trends saves X's popular posts here too, source "x", with their numbers)
  trend_snapshots  one per run: the ranked trends, the companies, and what X / LinkedIn should search
                   (kind "x": an X Trends run's patterns; Tech Trends' own snapshots have no kind)

X Radar, LinkedIn and Company Intel read the newest snapshot; they never fetch anything themselves.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import DESCENDING, MongoClient, UpdateOne


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(d: Any) -> Any:
    return d.replace(tzinfo=UTC) if isinstance(d, datetime) and d.tzinfo is None else d


class TrendStore:
    def __init__(self, uri: str, db_name: str, client: MongoClient | None = None):
        self.client: MongoClient[dict[str, Any]] = client or MongoClient(uri, serverSelectionTimeoutMS=5000)
        self.client.admin.command("ping")
        db = self.client[db_name]
        self.items = db["trend_items"]
        self.snapshots = db["trend_snapshots"]
        self.items.create_index("key", unique=True)
        self.items.create_index([("created_at", DESCENDING)])
        self.snapshots.create_index([("created_at", DESCENDING)])

    def close(self) -> None:
        self.client.close()

    def save_items(self, items: list[dict]) -> int:
        """Upsert by key (scores and comments are refreshed). Returns how many were new."""
        if not items:
            return 0
        now = _utcnow()
        ops = [UpdateOne({"key": it["key"]},
                         {"$set": {k: v for k, v in it.items() if k not in ("categories",)} | {"seen_at": now},
                          "$setOnInsert": {"first_seen": now}}, upsert=True) for it in items]
        res = self.items.bulk_write(ops, ordered=False)
        return res.upserted_count

    def items_since(self, days: int, source: str | None = None) -> list[dict]:
        since = _utcnow() - timedelta(days=days)
        query: dict[str, Any] = {"created_at": {"$gte": since}}
        if source:
            query["source"] = source
        rows = list(self.items.find(query, {"_id": 0}))
        for r in rows:
            r["created_at"] = _aware(r.get("created_at"))
        return rows

    def drop_older_than(self, days: int) -> int:
        return self.items.delete_many({"created_at": {"$lt": _utcnow() - timedelta(days=days)}}).deleted_count

    @staticmethod
    def _kind(kind: str) -> dict:
        return {"kind": kind} if kind != "tech" else {"kind": {"$exists": False}}

    def save_snapshot(self, snapshot: dict, kind: str = "tech") -> None:
        self.snapshots.insert_one({**snapshot, "created_at": _utcnow()} | ({"kind": kind} if kind != "tech" else {}))
        old = [d["_id"] for d in self.snapshots.find(self._kind(kind), {"_id": 1}).sort("created_at", DESCENDING)
               .skip(30)]
        if old:
            self.snapshots.delete_many({"_id": {"$in": old}})

    def latest_snapshot(self, max_age_days: float | None = None, kind: str = "tech") -> dict | None:
        """The newest snapshot of a kind, or None when there is none (or it is older than max_age_days)."""
        doc = self.snapshots.find_one(self._kind(kind), {"_id": 0}, sort=[("created_at", DESCENDING)])
        if not doc:
            return None
        doc["created_at"] = _aware(doc.get("created_at"))
        if max_age_days is not None and doc["created_at"] < _utcnow() - timedelta(days=max_age_days):
            return None
        return doc
