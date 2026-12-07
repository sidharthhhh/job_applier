"""
engine/discovery/database/mongo_handler.py
MongoDB persistence layer for the Global Remote / Contract / Freelance Radar.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

from engine.core.log import get_logger

log = get_logger(__name__)


class RemoteRadarMongoHandler:
    def __init__(self, uri: str, db_name: str, jobs_col: str, emails_col: str, sent_col: str):
        self.client: MongoClient[dict[str, Any]] = MongoClient(uri, serverSelectionTimeoutMS=5000)
        self.db     = self.client[db_name]
        self.jobs   = self.db[jobs_col]
        self.emails = self.db[emails_col]
        self.sent   = self.db[sent_col]
        self._ensure_indexes()
        log.info(f"[RR MongoDB] ✅ Connected to '{db_name}'")

    def _ensure_indexes(self):
        self.jobs.create_index([("job_id", ASCENDING)], unique=True, sparse=True)
        self.emails.create_index([("email", ASCENDING)], unique=True, sparse=True)
        self.sent.create_index([("email", ASCENDING), ("sent_at", ASCENDING)])

    def save_job(self, job: dict) -> bool:
        """Save fetched job or refresh metadata on duplicate. Returns True if new."""
        now = datetime.now(UTC)
        try:
            self.jobs.insert_one({**job, "scraped_at": now, "last_seen_at": now})
            return True
        except DuplicateKeyError:
            jid = job.get("job_id")
            if jid:
                try:
                    self.jobs.update_one(
                        {"job_id": jid},
                        {"$set": {
                            "title":        job.get("title", ""),
                            "company":      job.get("company", ""),
                            "job_type":     job.get("job_type", ""),
                            "location":     job.get("location", ""),
                            "description":  job.get("description", ""),
                            "apply_url":    job.get("apply_url", ""),
                            "emails":       job.get("emails", []),
                            "eligible":     job.get("eligible", True),
                            "last_seen_at": now,
                        }},
                    )
                except Exception:
                    pass
            return False
        except Exception as e:
            log.info(f"[RR MongoDB] save_job error: {e}")
            return False

    def clean_irrelevant_jobs(self, job_ids: list[str]) -> int:
        """Remove rejected/ineligible jobs from rr_scraped_jobs so the backlog stays clean."""
        if not job_ids:
            return 0
        try:
            unique_ids = list({jid for jid in job_ids if jid})
            if not unique_ids:
                return 0
            res = self.jobs.delete_many({"job_id": {"$in": unique_ids}})
            return res.deleted_count
        except Exception as e:
            log.warning(f"[RR MongoDB] ⚠️ Error cleaning irrelevant jobs: {e}")
            return 0

    def save_email(self, record: dict) -> bool:
        try:
            self.emails.insert_one({**record, "extracted_at": datetime.now(UTC), "status": "pending"})
            return True
        except DuplicateKeyError:
            return False
        except Exception as e:
            log.info(f"[RR MongoDB] save_email error: {e}")
            return False

    def mark_email_invalid(self, email: str, reason: str = "invalid"):
        try:
            self.emails.update_one(
                {"email": email.lower().strip()},
                {"$set": {"status": "invalid", "invalid_reason": reason, "updated_at": datetime.now(UTC)}},
            )
        except Exception:
            pass

    def get_pending_emails(self, cooldown_days: int = 15) -> list[dict]:
        cutoff = datetime.now(UTC) - timedelta(days=cooldown_days)
        naive_cutoff = cutoff.replace(tzinfo=None)
        recently_sent = {
            d["email"].lower().strip()
            for d in self.sent.find(
                {"$or": [{"sent_at": {"$gte": cutoff}}, {"sent_at": {"$gte": naive_cutoff}}]},
                {"email": 1},
            )
            if d.get("email")
        }
        query = {"status": {"$nin": ["invalid", "invalid_mx", "bounced"]}}
        if recently_sent:
            query["email"] = {"$nin": list(recently_sent)}
        return list(self.emails.find(query))

    def log_sent_email(self, email: str, subject: str, company: str = "", source: str = "remote_radar"):
        now = datetime.now(UTC)
        norm = email.lower().strip()
        try:
            self.sent.insert_one({
                "email": norm,
                "subject": subject,
                "company": company,
                "sent_at": now,
                "source": source,
            })
            self.emails.update_one(
                {"email": norm},
                {"$set": {"status": "sent", "last_sent_at": now}},
            )
        except Exception as e:
            log.info(f"[RR MongoDB] log_sent_email error: {e}")

    def close(self):
        self.client.close()
