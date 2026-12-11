"""
personal/naukri/database/mongo_handler.py
MongoDB persistence layer for the Naukri pipeline.
Tracks scraped jobs, applications, extracted emails, and sent emails.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

from engine.core.log import get_logger

log = get_logger(__name__)


class NaukriMongoHandler:
    def __init__(self, uri: str, db_name: str,
                 jobs_col: str, applied_col: str,
                 emails_col: str, sent_col: str):
        self.client: MongoClient[dict[str, Any]] = MongoClient(uri, serverSelectionTimeoutMS=5000)
        self.db      = self.client[db_name]
        self.jobs    = self.db[jobs_col]
        self.applied = self.db[applied_col]
        self.emails  = self.db[emails_col]
        self.sent    = self.db[sent_col]
        self._ensure_indexes()
        log.info(f"[Naukri MongoDB] ✅ Connected to '{db_name}'")

    def _ensure_indexes(self):
        # Jobs: unique by job_id
        self.jobs.create_index([("job_id", ASCENDING)], unique=True, sparse=True)
        # Applied: unique by job_id
        self.applied.create_index([("job_id", ASCENDING)], unique=True, sparse=True)
        # Emails: unique by email address
        self.emails.create_index([("email", ASCENDING)], unique=True, sparse=True)
        # Sent: compound index email + sent_at for cooldown queries
        self.sent.create_index([("email", ASCENDING), ("sent_at", ASCENDING)])

    # ── Jobs ─────────────────────────────────────────────────────
    def save_job(self, job: dict) -> bool:
        """Save scraped job. Returns True if new, False if duplicate."""
        try:
            doc = {**job, "scraped_at": datetime.now(UTC)}
            self.jobs.insert_one(doc)
            return True
        except DuplicateKeyError:
            return False
        except Exception as e:
            log.info(f"[Naukri MongoDB] save_job error: {e}")
            return False

    def get_jobs_not_applied(self, cooldown_days: int = 30) -> list[dict]:
        """Return jobs not yet successfully applied to, closed, or ineligible."""
        cutoff = datetime.now(UTC) - timedelta(days=cooldown_days)
        applied_ids = {
            d["job_id"] for d in self.applied.find(
                {
                    "status": {"$in": ["applied", "already_applied", "external_ats", "closed", "ineligible"]},
                    "applied_at": {"$gte": cutoff}
                },
                {"job_id": 1}
            )
        }
        query = {}
        if applied_ids:
            query["job_id"] = {"$nin": list(applied_ids)}
        return list(self.jobs.find(query))

    def clean_irrelevant_jobs(self, job_ids: list[str]) -> int:
        """Remove unapplied rejected jobs from naukri_scraped_jobs so the backlog stays clean."""
        if not job_ids:
            return 0
        try:
            unique_ids = list({jid for jid in job_ids if jid})
            if not unique_ids:
                return 0
            protected_ids = set(self.applied.distinct("job_id", {"job_id": {"$in": unique_ids}}))
            to_delete = [jid for jid in unique_ids if jid not in protected_ids]
            if not to_delete:
                return 0
            res = self.jobs.delete_many({"job_id": {"$in": to_delete}})
            return res.deleted_count
        except Exception as e:
            log.warning(f"[Naukri MongoDB] ⚠️ Error cleaning irrelevant jobs: {e}")
            return 0

    # ── Applied ──────────────────────────────────────────────────
    def save_application(self, result: dict) -> bool:
        """Record or update a job application result."""
        try:
            doc = {**result, "applied_at": datetime.now(UTC)}
            job_id = result.get("job_id")
            if job_id:
                self.applied.update_one({"job_id": job_id}, {"$set": doc}, upsert=True)
            else:
                self.applied.insert_one(doc)
            return True
        except Exception as e:
            log.info(f"[Naukri MongoDB] save_application error: {e}")
            return False

    def was_applied(self, job_id: str) -> bool:
        return self.applied.find_one({"job_id": job_id}) is not None

    def handled_since(self, job_id: str, since: datetime) -> bool:
        """Did any run record this job since `since`? Another profile sharing this database may have applied to it
        after this run built its queue: checked just before applying, so a job is never applied to twice."""
        if not job_id:
            return False
        try:
            return self.applied.find_one({"job_id": job_id, "applied_at": {"$gte": since}}, {"_id": 1}) is not None
        except Exception:
            return False

    def get_applies_last_24h(self) -> int:
        """Count successful applications submitted in the last 24 hours."""
        cutoff = datetime.now(UTC) - timedelta(hours=24)
        try:
            return self.applied.count_documents({
                "status": "applied",
                "applied_at": {"$gte": cutoff},
            })
        except Exception:
            return 0

    # ── Emails (from job descriptions) ───────────────────────────
    def save_email(self, record: dict) -> bool:
        """Save extracted recruiter email. Returns True if new."""
        try:
            doc = {**record, "extracted_at": datetime.now(UTC), "status": "pending"}
            self.emails.insert_one(doc)
            return True
        except DuplicateKeyError:
            return False
        except Exception as e:
            log.info(f"[Naukri MongoDB] save_email error: {e}")
            return False

    def mark_email_invalid(self, email: str, reason: str = "invalid"):
        """Mark an email invalid/bounced so it is not re-queued."""
        try:
            self.emails.update_one(
                {"email": email.lower().strip()},
                {"$set": {"status": "invalid", "invalid_reason": reason, "updated_at": datetime.now(UTC)}},
            )
        except Exception:
            pass

    def get_pending_emails(self, cooldown_days: int = 15) -> list[dict]:
        """Return emails not sent in the last cooldown_days and not marked invalid/bounced."""
        cutoff = datetime.now(UTC) - timedelta(days=cooldown_days)
        recently_sent = {
            d["email"] for d in self.sent.find(
                {"sent_at": {"$gte": cutoff}}, {"email": 1}
            )
        }
        query = {"status": {"$nin": ["invalid", "invalid_mx", "bounced"]}}
        if recently_sent:
            query["email"] = {"$nin": list(recently_sent)}
        return list(self.emails.find(query))

    # ── Sent emails ───────────────────────────────────────────────
    def log_sent_email(self, email: str, subject: str, company: str = ""):
        try:
            self.sent.insert_one({
                "email": email,
                "company": company,
                "subject": subject,
                "sent_at": datetime.now(UTC),
            })
            self.emails.update_one(
                {"email": email},
                {"$set": {"status": "sent", "last_sent_at": datetime.now(UTC)}}
            )
        except Exception as e:
            log.info(f"[Naukri MongoDB] log_sent_email error: {e}")

    def close(self):
        self.client.close()
