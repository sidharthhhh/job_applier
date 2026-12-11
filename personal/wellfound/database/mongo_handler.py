"""
personal/wellfound/database/mongo_handler.py
MongoDB persistence layer for the Wellfound pipeline.
Tracks scraped jobs, applications, extracted emails, and sent emails.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

from engine.core.log import get_logger

log = get_logger(__name__)

# A job whose page kept failing to load is saved as "retry" and tried again in the next run, at most this many
# runs in all; after that it is saved as "failed" like any other failure.
MAX_TRIES = 3
# Results saved by older versions that were the bot misreading the apply form, not anything about the job:
# --retry-failed tries those jobs again too.
MISREAD_FORM_MESSAGES = ["Submit button not found in modal"]


class WellfoundMongoHandler:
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
        log.info(f"[WF MongoDB] ✅ Connected to '{db_name}'")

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
    def save_job(self, job: dict, profile: str | None = None) -> bool:
        """Save scraped job. Returns True if new, False if duplicate.
        profile: tags the job with the profile it was scraped for ("scraped_for"), so profiles that share a
        database (e.g. sidharth + sidharth_fullstack) can tell whose search found it."""
        try:
            doc = {**job, "scraped_at": datetime.utcnow()}
            if profile:
                doc["scraped_for"] = [profile]
            self.jobs.insert_one(doc)
            return True
        except DuplicateKeyError:
            update: dict[str, dict] = {}
            if profile:
                update["$addToSet"] = {"scraped_for": profile}
            if job.get("posted_at"):                    # jobs saved before posting dates were read get one;
                update["$set"] = {"posted_at": job["posted_at"]}    # a reposted job moves to its new date
            if update and job.get("job_id"):
                try:
                    self.jobs.update_one({"job_id": job["job_id"]}, update)
                except Exception as e:                  # never stop a run over a tag or a date
                    log.info(f"[WF MongoDB] save_job update error: {e}")
            return False
        except Exception as e:
            log.info(f"[WF MongoDB] save_job error: {e}")
            return False

    TERMINAL_STATUSES = [
        "applied",
        "already_applied",
        "external_ats",
        "closed",
        "ineligible",
        "not_available",
        "unavailable",
        "failed",
    ]

    def get_jobs_not_applied(self, cooldown_days: int = 30, include_failed: bool = False) -> list[dict]:
        """Return jobs not yet successfully applied to, closed, ineligible, or unavailable."""
        cutoff_aware = datetime.now(UTC) - timedelta(days=cooldown_days)
        cutoff_naive = datetime.utcnow() - timedelta(days=cooldown_days)

        excluded_statuses = [
            "applied",
            "already_applied",
            "external_ats",
            "closed",
            "ineligible",
            "not_available",
            "unavailable",
        ]
        if not include_failed:
            excluded_statuses.append("failed")

        handled: dict = {
            "status": {"$in": excluded_statuses},
            "$or": [
                {"applied_at": {"$gte": cutoff_naive}},
                {"applied_at": {"$gte": cutoff_aware}},
                {"applied_at": {"$exists": False}},
            ],
        }
        if include_failed:
            handled["message"] = {"$nin": MISREAD_FORM_MESSAGES}
        applied_ids = {d["job_id"] for d in self.applied.find(handled, {"job_id": 1})}
        query = {}
        if applied_ids:
            query["job_id"] = {"$nin": list(applied_ids)}
        return list(self.jobs.find(query))

    def clean_false_already_applied(self):
        """Clean up records falsely marked as already_applied due to navbar 'Applied' link."""
        try:
            res = self.applied.delete_many({"status": "already_applied", "message": "Already applied"})
            if res.deleted_count > 0:
                log.info(f"[WF MongoDB] 🧹 Cleaned {res.deleted_count} false 'already applied' entries for retry")
        except Exception:
            pass

    # ── Applied ──────────────────────────────────────────────────
    def save_application(self, result: dict) -> bool:
        """Record or update a job application result. A "retry" (the job page kept failing to load) counts the
        runs it was tried in; after MAX_TRIES it is saved as "failed", and `result` is changed to match so the
        run reports what was saved."""
        try:
            doc = {**result, "applied_at": datetime.utcnow()}
            job_id = result.get("job_id")
            if result.get("status") == "retry" and job_id:
                before = self.applied.find_one({"job_id": job_id}, {"status": 1, "tries": 1}) or {}
                tries = (int(before.get("tries") or 0) if before.get("status") == "retry" else 0) + 1
                doc["tries"] = tries
                if tries >= MAX_TRIES:
                    doc.update(status="failed", message=f"{result.get('message', '')} (gave up after {tries} runs)")
                    result.update(status=doc["status"], message=doc["message"])
            if job_id:
                self.applied.update_one({"job_id": job_id}, {"$set": doc}, upsert=True)
            else:
                self.applied.insert_one(doc)
            return True
        except Exception as e:
            log.info(f"[WF MongoDB] save_application error: {e}")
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

    # ── Emails (from job descriptions) ───────────────────────────
    def save_email(self, record: dict) -> bool:
        """Save extracted recruiter email. Returns True if new."""
        try:
            doc = {**record, "extracted_at": datetime.utcnow(), "status": "pending"}
            self.emails.insert_one(doc)
            return True
        except DuplicateKeyError:
            return False
        except Exception as e:
            log.info(f"[WF MongoDB] save_email error: {e}")
            return False

    def get_pending_emails(self, cooldown_days: int = 15) -> list[dict]:
        """Return emails not sent in the last cooldown_days."""
        cutoff = datetime.utcnow() - timedelta(days=cooldown_days)
        recently_sent = {
            d["email"] for d in self.sent.find(
                {"sent_at": {"$gte": cutoff}}, {"email": 1}
            )
        }
        # Only leads never emailed (status "sent"/"invalid"/"bounced" are excluded permanently)
        query = {"status": {"$nin": ["sent", "replied", "invalid", "invalid_mx", "bounced"]}}
        if recently_sent:
            query["email"] = {"$nin": list(recently_sent)}
        return list(self.emails.find(query))

    # ── Sent emails ───────────────────────────────────────────────
    def log_sent_email(self, email: str, subject: str, company: str = ""):
        try:
            self.sent.insert_one({
                "email":   email,
                "subject": subject,
                "company": company,
                "sent_at": datetime.utcnow(),
                "source":  "wellfound",
            })
            # Mark the saved lead as sent so it is never queued again
            self.emails.update_one(
                {"email": email},
                {"$set": {"status": "sent", "last_sent_at": datetime.utcnow()}},
            )
        except Exception as e:
            log.info(f"[WF MongoDB] log_sent_email error: {e}")

    # ── Stats ─────────────────────────────────────────────────────
    def stats(self) -> dict:
        return {
            "total_jobs_scraped": self.jobs.count_documents({}),
            "total_applied":      self.applied.count_documents({}),
            "total_emails_found": self.emails.count_documents({}),
            "total_emails_sent":  self.sent.count_documents({}),
        }

    def close(self):
        self.client.close()
