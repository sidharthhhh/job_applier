"""engine/research/database.py — MongoDB storage for company profiles (one document per domain)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient

from engine.core.log import get_logger

log = get_logger(__name__)


class CompanyIntelDB:
    def __init__(self, uri: str, db_name: str, collection: str = "company_profiles"):
        self.client: MongoClient[dict[str, Any]] = MongoClient(uri, serverSelectionTimeoutMS=8000)
        self.client.admin.command("ping")
        self.col = self.client[db_name][collection]
        self.col.create_index([("domain", ASCENDING)], unique=True)
        self.col.create_index([("researched_at", DESCENDING)])
        self.col.create_index([("relevant_job_count", DESCENDING)])
        log.info(f"[Company Intel] ✅ Connected to '{db_name}.{collection}'")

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
