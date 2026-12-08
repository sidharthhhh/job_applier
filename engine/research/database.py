"""
engine/research/database.py — MongoDB storage for company profiles (one document per domain), plus dated job
snapshots that show whether a company is growing: company_job_snapshots (open roles per day) and
company_jobs_seen (first and last time each role was seen). They stay in your own database.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient

from engine.core.log import get_logger

log = get_logger(__name__)


class CompanyIntelDB:
    def __init__(self, uri: str, db_name: str, collection: str = "company_profiles", storage: str = "auto",
                 local_path: str | None = None):
        """storage: mongo | local (one SQLite file, no MongoDB needed) | auto (MongoDB if it answers, else local)."""
        self.client: Any
        self.local = False
        if storage != "local":
            try:
                self.client = MongoClient(uri, serverSelectionTimeoutMS=8000 if storage == "mongo" else 3000)
                self.client.admin.command("ping")
            except Exception as err:
                if storage == "mongo":
                    raise
                log.info(f"[Company Intel] MongoDB not reachable ({str(err)[:60]}): using the local file database instead")
                storage = "local"
        if storage == "local":
            from engine.core.paths import data_path
            from engine.research.localdb import LocalClient
            self.client, self.local = LocalClient(local_path or data_path("local", "company_intel.sqlite")), True
        self.col = self.client[db_name][collection]
        self.col.create_index([("domain", ASCENDING)], unique=True)
        self.col.create_index([("researched_at", DESCENDING)])
        self.col.create_index([("relevant_job_count", DESCENDING)])
        self.snapshots = self.client[db_name]["company_job_snapshots"]
        self.snapshots.create_index([("domain", ASCENDING), ("day", ASCENDING)], unique=True)
        self.jobs_seen = self.client[db_name]["company_jobs_seen"]
        self.jobs_seen.create_index([("domain", ASCENDING), ("key", ASCENDING)], unique=True)
        log.info(f"[Company Intel] ✅ Connected to '{db_name}.{collection}'" + (" (local file)" if self.local else ""))

    TREND_DAYS = 90

    def record_jobs(self, domain: str, jobs: list[dict], relevant: int, now: datetime | None = None) -> dict:
        """
        Save today's snapshot of the company's open roles and return the trend against the oldest snapshot of the
        last 90 days: {"open_now", "open_before", "since", "new_roles"} ({} on the first sighting).
        """
        now = now or datetime.now(UTC)
        day = now.date().isoformat()
        self.snapshots.update_one({"domain": domain, "day": day},
                                  {"$set": {"open": len(jobs), "relevant": relevant, "at": now}}, upsert=True)
        for key, j in {(j.get("url") or j.get("title") or "").strip(): j for j in jobs}.items():
            if key:
                self.jobs_seen.update_one({"domain": domain, "key": key},
                                          {"$set": {"title": j.get("title") or "", "last_seen": now},
                                           "$setOnInsert": {"first_seen": now}}, upsert=True)
        first = self.snapshots.find_one({"domain": domain, "at": {"$gte": now - timedelta(days=self.TREND_DAYS)}},
                                        sort=[("at", ASCENDING)])
        if not first or first["day"] == day:
            return {}
        first_day_end = datetime.fromisoformat(first["day"]).replace(tzinfo=UTC) + timedelta(days=1)
        new = self.jobs_seen.count_documents({"domain": domain, "first_seen": {"$gte": first_day_end}})
        return {"open_now": len(jobs), "open_before": first.get("open", 0), "since": first["day"], "new_roles": new}

    def recently_researched(self, days: int) -> set[str]:
        if days <= 0:
            return set()
        cutoff = datetime.now(UTC) - timedelta(days=days)
        return {d["domain"] for d in self.col.find({"researched_at": {"$gte": cutoff}}, {"domain": 1})}

    def upsert(self, profile: dict) -> None:
        doc = dict(profile)
        doc["relevant_job_count"] = len(doc.get("relevant_jobs", []))
        doc["email_count"] = len(doc.get("emails", []))
        doc["founder_count"] = len(doc.get("founders", []))
        self.col.update_one({"domain": doc["domain"]},
                            {"$set": doc, "$setOnInsert": {"first_seen_at": datetime.now(UTC)}},
                            upsert=True)

    def stats(self) -> dict:
        return {
            "companies": self.col.count_documents({}),
            "with_emails": self.col.count_documents({"email_count": {"$gt": 0}}),
            "with_founders": self.col.count_documents({"founder_count": {"$gt": 0}}),
            "with_relevant_jobs": self.col.count_documents({"relevant_job_count": {"$gt": 0}}),
        }

    def all_profiles(self) -> list[dict]:
        return list(self.col.find({}, {"_id": 0}).sort("relevant_job_count", DESCENDING))

    def close(self) -> None:
        self.client.close()
