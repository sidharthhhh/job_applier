"""
personal/linkedin/database/mongo_handler.py
Handles all MongoDB operations for the LinkedIn Scraper pipeline
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, OperationFailure

from engine.core.config import Config
from engine.core.log import get_logger
from engine.linkedin.incremental import content_hash, post_keys

log = get_logger(__name__)


def _utcnow() -> datetime:
    """Naive UTC (same format as every other timestamp in this database), without the deprecated utcnow()."""
    return datetime.now(UTC).replace(tzinfo=None)


class MongoHandler:
    def __init__(self):
        self.client: MongoClient[dict[str, Any]] = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=5000)
        self.client.admin.command("ping")
        self.db = self.client[Config.MONGO_DB]

        # Collections
        self.posts = self.db[Config.MONGO_POSTS_COLLECTION]
        self.emails = self.db[Config.MONGO_EMAILS_COLLECTION]
        self.sent = self.db[Config.MONGO_SENT_COLLECTION]
        self.responses = self.db[Config.MONGO_RESPONSES_COLLECTION]
        # one record per LinkedIn search query: when it last finished (resume-after-restart / no repeat searches)
        self.queries = self.db["scrape_query_state"]
        # structured hiring leads (job title, poster, exp, location, phones, emails, apply links)
        self.leads = self.db["linkedin_job_leads"]

        self._create_indexes()
        log.info(f"[MongoDB] ✅ Connected to '{Config.MONGO_DB}'")

    def _create_indexes(self):
        """Create indexes for faster queries and uniqueness"""
        # Unique email in extracted_emails
        self.emails.create_index([("email", ASCENDING)], unique=True)
        # Index on sent_at for cooldown and daily quota queries
        self.sent.create_index([("email", ASCENDING), ("sent_at", DESCENDING)])
        self.sent.create_index([("sent_at", DESCENDING)])
        # Index on email_responses so the collection is provisioned & fast to query
        self.responses.create_index([("email", ASCENDING), ("received_at", DESCENDING)])
        self.responses.create_index([("message_id", ASCENDING), ("sent_id", ASCENDING)])
        self.responses.create_index([("kind", ASCENDING), ("received_at", DESCENDING)])
        # Checkpoints are per PROFILE: two tracks of one person share this DB but filter posts with different role
        # keywords, so one track's finished search must not make the other track skip it.
        try:
            old = self.queries.index_information().get("query_key_1")
            if old and old.get("unique"):
                self.queries.drop_index("query_key_1")       # earlier version: unique per query only
        except OperationFailure:
            pass
        self.queries.create_index([("profile", ASCENDING), ("query_key", ASCENDING)], unique=True)

        # Partial unique index on non-empty post_url so posts lacking URLs don't collide on ""
        try:
            existing = self.posts.index_information()
            if "post_url_1" in existing and "partialFilterExpression" not in existing["post_url_1"]:
                self.posts.drop_index("post_url_1")
            self.posts.create_index(
                [("post_url", ASCENDING)],
                unique=True,
                partialFilterExpression={"post_url": {"$type": "string", "$gt": ""}},
            )
        except OperationFailure:
            self.posts.create_index([("post_url", ASCENDING)])

        self.posts.create_index(
            [("content_hash", ASCENDING)],
            unique=True,
            partialFilterExpression={"content_hash": {"$type": "string", "$gt": ""}},
        )
        self.leads.create_index(
            [("post_url", ASCENDING)],
            unique=True,
            partialFilterExpression={"post_url": {"$type": "string", "$gt": ""}},
        )
        self.leads.create_index(
            [("content_hash", ASCENDING)],
            unique=True,
            partialFilterExpression={"content_hash": {"$type": "string", "$gt": ""}},
        )

    # ─── POSTS ──────────────────────────────────────────────
    def save_post(self, post: dict) -> bool:
        """Save scraped LinkedIn post. Returns True if new, False if duplicate.
        seen_by records which profile/mode found it, so a track sharing this database still reads it with its own
        filters (it is only skipped while scrolling for the profiles that already saw it)."""
        doc = dict(post)
        doc["scraped_at"] = datetime.utcnow()
        h = content_hash(doc.get("post_text") or "")
        if h:
            doc["content_hash"] = h
        scope = self._query_scope()
        doc["seen_by"] = [scope]
        try:
            self.posts.insert_one(doc)
            return True
        except DuplicateKeyError:
            match = [{"post_url": doc["post_url"]}] if doc.get("post_url") else []
            match += [{"content_hash": h}] if h else []
            if match:
                self.posts.update_many({"$or": match}, {"$addToSet": {"seen_by": scope}})
            return False

    def known_post_keys(self, days: int) -> set[str]:
        """Links and text hashes ("hash:…") of posts this profile/mode saved or found again in the last `days` days.
        Posts saved before seen_by existed don't count: which profile saved them is unknown (two profiles can share a
        database without both having search history), so they are read once more and get seen_by then."""
        keys: set[str] = set()
        since = _utcnow() - timedelta(days=days)
        query = {"scraped_at": {"$gte": since}, "seen_by": self._query_scope()}
        # fingerprints are computed from the text here, so they always match the scraper's (not a stored older hash)
        for d in self.posts.find(query, {"post_url": 1, "post_text": 1, "_id": 0}):
            keys.update(post_keys(d.get("post_url") or "", d.get("post_text") or ""))
        return keys

    def get_all_posts(self) -> list:
        """Get all scraped posts"""
        return list(self.posts.find({}, {"_id": 0}))

    # ─── EMAILS ─────────────────────────────────────────────
    def save_email(self, email_data: dict, waiting: bool = False) -> bool:
        """Save extracted email. Returns True if new, False if already exists.

        waiting=True (a scraping run): the email is marked as waiting to be sent by this profile/mode, also when it
        was saved before and is still unsent (found again in a new post). A run stopped before its send step leaves
        the mark, so the next run sends these too instead of treating them as old backlog."""
        doc = dict(email_data)
        doc["email"] = doc["email"].lower().strip()
        doc["extracted_at"] = datetime.utcnow()
        if "status" not in doc:
            doc["status"] = "pending"
        if waiting:
            doc["awaiting_send"] = [self._query_scope()]
        try:
            self.emails.insert_one(doc)
            return True
        except DuplicateKeyError:
            if waiting:
                self.emails.update_one({"email": doc["email"], "status": "pending"},
                                       {"$addToSet": {"awaiting_send": self._query_scope()}})
            return False

    def done_waiting(self, emails) -> None:
        """These emails got their final decision in this run (skipped for good): no longer waiting to be sent."""
        normalized = [e.lower().strip() for e in emails if e]
        if normalized:
            self.emails.update_many({"email": {"$in": normalized}}, {"$pull": {"awaiting_send": self._query_scope()}})

    def is_email_on_cooldown(self, email: str) -> bool:
        """
        Check if we already mailed this address within EMAIL_COOLDOWN_DAYS.
        Returns True if on cooldown (skip), False if safe to send.
        """
        cutoff = datetime.utcnow() - timedelta(days=Config.EMAIL_COOLDOWN_DAYS)
        record = self.sent.find_one({
            "email": email.lower().strip(),
            "sent_at": {"$gte": cutoff}
        })
        return record is not None

    def mark_email_invalid(self, email: str, reason: str = "invalid_mx"):
        """Mark an email as invalid in extracted_emails so it's not picked up again"""
        self.emails.update_one(
            {"email": email.lower().strip()},
            {"$set": {"status": "invalid", "invalid_reason": reason, "updated_at": datetime.utcnow()}}
        )

    def get_pending_emails(self, only_emails: set[str] | None = None, waiting: bool = False) -> list:
        """
        Get unsent pending emails, excluding already sent/invalid/bounced/replied ones.
        If only_emails is provided, restrict strictly to those newly scraped addresses.
        waiting=True: only those a scraping run of this profile/mode saved and no run has finished with yet.
        """
        query: dict = {"status": "pending"}
        if waiting:
            query["awaiting_send"] = self._query_scope()
        if only_emails is not None:
            normalized = [e.lower().strip() for e in only_emails if e]
            if not normalized:
                return []
            query["email"] = {"$in": normalized}

        all_emails = list(self.emails.find(query, {"_id": 0}))
        if not all_emails:
            return []

        cutoff = datetime.utcnow() - timedelta(days=Config.EMAIL_COOLDOWN_DAYS)
        cooled_down = {
            e.lower().strip()
            for e in self.sent.distinct("email", {"sent_at": {"$gte": cutoff}})
            if isinstance(e, str)
        }
        return [e for e in all_emails if e.get("email", "").lower().strip() not in cooled_down]

    def get_sent_count_today(self) -> int:
        """Count emails sent since start of current UTC day."""
        today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        return self.sent.count_documents({"sent_at": {"$gte": today}})

    # ─── SENT EMAILS ────────────────────────────────────────
    def log_sent_email(self, email: str, subject: str, body: str,
                       post_url: str, company: str = "", message_id: str = "") -> str:
        """Log a successfully sent email into sent_emails and update extracted_emails."""
        norm_email = email.lower().strip()
        now = datetime.utcnow()
        doc = {
            "email": norm_email,
            "subject": subject,
            "body": body,
            "post_url": post_url,
            "company": company,
            "sent_at": now,
            "status": "sent",       # sent / replied / bounced
            "reply_received": False,
            "message_id": message_id,   # a reply names it (In-Reply-To), see engine/linkedin/replies.py
        }
        result = self.sent.insert_one(doc)

        # Also update extracted_emails collection
        self.emails.update_one(
            {"email": norm_email},
            {"$set": {"status": "sent", "last_sent_at": now}}
        )
        return str(result.inserted_id)

    def update_email_status(self, email: str, status: str):
        """Update status on the latest sent_emails entry and extracted_emails"""
        norm_email = email.lower().strip()
        now = datetime.utcnow()
        self.sent.find_one_and_update(
            {"email": norm_email},
            {"$set": {"status": status, "updated_at": now}},
            sort=[("sent_at", DESCENDING)],
        )
        self.emails.update_one(
            {"email": norm_email},
            {"$set": {"status": status, "updated_at": now}}
        )

    # ─── RESPONSES ──────────────────────────────────────────
    def save_response(self, email: str, reply_body: str, sentiment: str = "unknown"):
        """Log a reply received for a sent email"""
        doc = {
            "email": email.lower().strip(),
            "reply_body": reply_body,
            "sentiment": sentiment,   # positive / negative / neutral
            "received_at": datetime.utcnow()
        }
        self.responses.insert_one(doc)
        # Also update sent email status
        self.update_email_status(email, "replied")

    # ─── SEARCH-QUERY STATE (resume after restart) ──────────
    @staticmethod
    def query_key(query: str) -> str:
        return " ".join((query or "").lower().split())

    @staticmethod
    def _query_scope() -> str:
        """Checkpoints are per profile AND per mode: --k8s filters posts more strictly, so a query finished in one
        mode must not be skipped in the other (4 of Sidharth's queries appear in both lists)."""
        return Config.PROFILE_NAME + (":k8s" if getattr(Config, "KUBERNETES_MODE", False) else "")

    def recently_searched(self, hours: float) -> set[str]:
        """Query keys that FINISHED within the last `hours` (0 or less = none, i.e. search everything)."""
        if not hours or hours <= 0:
            return set()
        since = _utcnow() - timedelta(hours=hours)
        cursor = self.queries.find({"profile": self._query_scope(), "completed_at": {"$gte": since}}, {"query_key": 1})
        return {d["query_key"] for d in cursor}

    def last_searched(self) -> dict[str, datetime]:
        """query_key → when this profile/mode last FINISHED searching it (an interrupted search doesn't count)."""
        cursor = self.queries.find({"profile": self._query_scope()}, {"query_key": 1, "completed_at": 1})
        return {d["query_key"]: d["completed_at"] for d in cursor if d.get("completed_at")}

    def mark_query_done(self, query: str, posts_found: int) -> None:
        """Record a finished search (called only AFTER its posts were saved)."""
        now = _utcnow()
        self.queries.update_one(
            {"profile": self._query_scope(), "query_key": self.query_key(query)},
            {"$set": {"query": query, "completed_at": now, "last_posts_found": posts_found},
             "$inc": {"times_searched": 1}, "$setOnInsert": {"first_searched_at": now}},
            upsert=True,
        )

    # ─── JOB LEADS ──────────────────────────────────────────
    def save_job_lead(self, lead: dict) -> bool:
        """Save or update a structured LinkedIn job lead (returns True if newly inserted)."""
        doc = {k: v for k, v in lead.items() if k != "_id"}
        doc["profile"] = Config.PROFILE_NAME
        doc["updated_at"] = _utcnow()
        post_url = (doc.get("post_url") or "").strip()
        chash = (doc.get("content_hash") or "").strip()

        filt: dict[str, Any] = {}
        if post_url:
            filt = {"post_url": post_url}
        elif chash:
            filt = {"content_hash": chash}

        if not filt:
            self.leads.insert_one(doc)
            return True

        try:
            res = self.leads.update_one(
                filt,
                {"$set": doc, "$setOnInsert": {"created_at": _utcnow()}},
                upsert=True,
            )
            return res.upserted_id is not None
        except DuplicateKeyError:
            if chash and post_url:
                self.leads.update_one({"content_hash": chash}, {"$set": doc})
            return False

    # ─── STATS ──────────────────────────────────────────────
    def get_stats(self) -> dict:
        """Return overall stats for display"""
        total_sent = self.sent.count_documents({})
        replied = self.sent.count_documents({"status": "replied"})
        bounced = self.sent.count_documents({"status": "bounced"})
        today = datetime.utcnow().replace(hour=0, minute=0, second=0)
        sent_today = self.sent.count_documents({"sent_at": {"$gte": today}})

        return {
            "total_posts_scraped": self.posts.count_documents({}),
            "total_emails_extracted": self.emails.count_documents({}),
            "total_job_leads": self.leads.count_documents({}),
            "total_sent": total_sent,
            "sent_today": sent_today,
            "replied": replied,
            "bounced": bounced,
            "reply_rate": f"{(replied/total_sent*100):.1f}%" if total_sent > 0 else "0%"
        }

    def close(self):
        self.client.close()
