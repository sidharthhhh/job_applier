"""
engine/mail/sent_registry.py
Global "already emailed" guard shared by every platform (LinkedIn, Wellfound, Naukri, Remote Radar)
and every profile that uses the same database.

An address counts as already emailed if it appears in ANY of:
  • email_send_ledger   — written by SMTPHandler at the moment an email is actually sent
  • sent_emails / wf_sent_emails / naukri_sent_emails / rr_sent_emails — each platform's own history

Comparison is case- and whitespace-insensitive. By default an address is never emailed twice
(EMAIL_RECONTACT_DAYS=0). Set EMAIL_RECONTACT_DAYS=N to allow a follow-up after N days.

Runs at the same time (other profiles, other platforms, other terminals) never both email one address: each
send first claims the address (collection email_send_claims, one document per address), checks the ledger again,
and gives the claim back after the send is recorded. A claim left by a run that crashed mid-send can be taken
over after CLAIM_STALE_MINUTES.

It also keeps your do-not-contact list (collection do_not_contact): addresses or whole domains that asked not to
be emailed. Every mailer refuses them, on every platform, forever (until you remove the entry yourself):
    job-applier --do-not-contact someone@acme.com     (or acme.com for the whole company)
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

LEDGER_COLLECTION = "email_send_ledger"
DRAFT_QUEUE_COLLECTION = "email_draft_queue"        # engine/mail/draft_queue.py
DRAFT_SKIP_STATUSES = ("queued", "discarded")
DNC_COLLECTION = "do_not_contact"
CLAIMS_COLLECTION = "email_send_claims"
CLAIM_STALE_MINUTES = 15
PLATFORM_SENT_COLLECTIONS = ("sent_emails", "wf_sent_emails", "naukri_sent_emails", "rr_sent_emails")


def normalize(email: str) -> str:
    return (email or "").strip().lower()


def normalize_dnc(entry: str) -> str:
    """An address stays an address; anything else is a domain ('@acme.com', 'https://www.acme.com/x' → acme.com)."""
    e = normalize(entry)
    if "@" in e and not e.startswith("@"):
        return e
    e = e.lstrip("@").split("://")[-1].split("/")[0].split(":")[0].removeprefix("www.")
    return e if "." in e else ""


def _aware(dt) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class SentRegistry:
    """Loads the full send history once, then answers `already_sent()` in memory (plus a live ledger check)."""

    def __init__(self, uri: str, db_names: list[str] | tuple[str, ...], recontact_days: int | None = None):
        if recontact_days is None:
            raw = os.environ.get("EMAIL_RECONTACT_DAYS")
            if raw is None:
                try:
                    from engine.core.config import Config
                    raw = Config.setting("EMAIL_RECONTACT_DAYS", "0")
                except Exception:
                    raw = "0"
            recontact_days = int(raw or 0)
        self.recontact_days = recontact_days
        self._client: MongoClient[dict[str, Any]] = MongoClient(uri, serverSelectionTimeoutMS=8000)
        names = [n for n in dict.fromkeys(db_names) if n]
        self._dbs = [self._client[n] for n in names]
        self._ledger = self._dbs[0][LEDGER_COLLECTION]
        self._ledger.create_index([("email", ASCENDING)], unique=True)
        self._dnc = self._dbs[0][DNC_COLLECTION]
        self._dnc.create_index([("entry", ASCENDING)], unique=True)
        self._last_sent: dict[str, datetime | None] = {}
        self._blocked: set[str] = set()
        self._drafts: dict[str, str] = {}       # address → draft-queue status (queued / discarded)
        self._owner = uuid.uuid4().hex          # this run, in email_send_claims
        self._load()

    @property
    def primary_db(self):
        """The active profile's database (where the ledger, do-not-contact list and draft queue are written)."""
        return self._dbs[0]

    # ── loading ─────────────────────────────────────────────
    def _remember(self, email: str, when) -> None:
        e = normalize(email)
        if not e:
            return
        when = _aware(when)
        prev = self._last_sent.get(e)
        if e not in self._last_sent or (when and (prev is None or when > prev)):
            self._last_sent[e] = when

    def _load(self) -> None:
        for db in self._dbs:
            for col in (LEDGER_COLLECTION, *PLATFORM_SENT_COLLECTIONS):
                for doc in db[col].find({}, {"email": 1, "sent_at": 1, "last_sent_at": 1}):
                    self._remember(doc.get("email", ""), doc.get("last_sent_at") or doc.get("sent_at"))
            self._blocked.update(d["entry"] for d in db[DNC_COLLECTION].find({}, {"entry": 1}) if d.get("entry"))
            for d in db[DRAFT_QUEUE_COLLECTION].find({"status": {"$in": list(DRAFT_SKIP_STATUSES)}},
                                                     {"email": 1, "status": 1}):
                if d.get("email"):
                    self._drafts.setdefault(normalize(d["email"]), d["status"])

    # ── queries ─────────────────────────────────────────────
    def __len__(self) -> int:
        return len(self._last_sent)

    def already_sent(self, email: str) -> bool:
        e = normalize(email)
        if not e:
            return False
        if e not in self._last_sent:
            # Another process (e.g. a second profile running in parallel) may have sent it just now
            doc = self._ledger.find_one({"email": e}, {"last_sent_at": 1})
            if not doc:
                return False
            self._remember(e, doc.get("last_sent_at"))
        if self.recontact_days <= 0:
            return True
        last = self._last_sent.get(e)
        if last is None:
            return True  # sent at an unknown time — be safe
        return last > datetime.now(UTC) - timedelta(days=self.recontact_days)

    def blocked(self, email: str) -> str | None:
        """The do-not-contact entry (address or domain) that covers this address, else None."""
        e = normalize(email)
        if "@" not in e:
            return None
        domain = e.split("@", 1)[1]
        parts = domain.split(".")
        keys = [e] + [".".join(parts[i:]) for i in range(len(parts) - 1)]      # a@x.acme.com, x.acme.com, acme.com
        hit = next((k for k in keys if k in self._blocked), None)
        if hit is None:
            # Another process may have added it since this registry loaded
            doc = self._dnc.find_one({"entry": {"$in": keys}}, {"entry": 1})
            if doc:
                hit = doc["entry"]
                self._blocked.add(hit)
        return hit

    def block(self, entry: str, reason: str = "") -> str:
        """Add an address or a domain to the do-not-contact list. Returns the stored entry."""
        e = normalize_dnc(entry)
        if not e:
            raise ValueError(f"not an email address or domain: {entry!r}")
        now = datetime.now(UTC)
        self._dnc.update_one({"entry": e}, {"$set": {"reason": reason, "updated_at": now},
                                            "$setOnInsert": {"added_at": now}}, upsert=True)
        self._blocked.add(e)
        return e

    def unblock(self, entry: str) -> bool:
        """Remove an entry. True when it was on the list."""
        e = normalize_dnc(entry)
        self._blocked.discard(e)
        if not e:
            return False
        return sum([db[DNC_COLLECTION].delete_one({"entry": e}).deleted_count for db in self._dbs]) > 0

    def draft_status(self, email: str) -> str | None:
        """'queued' (waiting in your Drafts) or 'discarded' (you deleted that draft), else None."""
        e = normalize(email)
        if not e:
            return None
        if e not in self._drafts:
            # Another process may have drafted it since this registry loaded
            doc = self._dbs[0][DRAFT_QUEUE_COLLECTION].find_one({"email": e}, {"status": 1})
            if not doc or doc.get("status") not in DRAFT_SKIP_STATUSES:
                return None
            self._drafts[e] = doc["status"]
        return self._drafts[e]

    def note_draft(self, email: str, status: str | None) -> None:
        """Keep the in-memory draft state in step with the queue (None = no longer skipped)."""
        e = normalize(email)
        if status in DRAFT_SKIP_STATUSES:
            self._drafts[e] = status
        else:
            self._drafts.pop(e, None)

    def blocked_entries(self) -> list[dict]:
        out: dict[str, dict] = {}
        for db in self._dbs:
            for d in db[DNC_COLLECTION].find({}, {"_id": 0}).sort("entry", ASCENDING):
                out.setdefault(d["entry"], d)
        return list(out.values())

    def filter_unsent(self, records: list[dict], key: str = "email") -> tuple[list[dict], int]:
        """Drop records already emailed (and duplicates within the list). Returns (kept, skipped_count)."""
        kept, seen, skipped = [], set(), 0
        for rec in records:
            e = normalize(rec.get(key, ""))
            if not e or e in seen or self.already_sent(e) or self.blocked(e) or self.draft_status(e):
                skipped += 1
                continue
            seen.add(e)
            kept.append(rec)
        return kept, skipped

    # ── writes ──────────────────────────────────────────────
    def record(self, email: str, subject: str = "", source: str = "") -> None:
        e = normalize(email)
        if not e:
            return
        now = datetime.now(UTC)
        try:
            self._ledger.update_one(
                {"email": e},
                {"$set": {"last_sent_at": now, "last_subject": subject, "last_source": source},
                 "$setOnInsert": {"first_sent_at": now},
                 "$inc": {"send_count": 1}},
                upsert=True,
            )
        except DuplicateKeyError:
            pass
        self._last_sent[e] = now

    def claim(self, email: str) -> bool:
        """
        Reserve an address for one send, so two runs at the same time can never both email it. False = another
        run is emailing it right now. A claim older than CLAIM_STALE_MINUTES (a crashed run) is taken over.
        Give it back with release() once the send is recorded (or failed).
        """
        e = normalize(email)
        if not e:
            return False
        now = datetime.now(UTC)
        claims = self.primary_db[CLAIMS_COLLECTION]
        try:
            claims.insert_one({"_id": e, "owner": self._owner, "claimed_at": now})
            return True
        except DuplicateKeyError:
            stale = now - timedelta(minutes=CLAIM_STALE_MINUTES)
            taken = claims.update_one({"_id": e, "$or": [{"owner": self._owner}, {"claimed_at": {"$lt": stale}}]},
                                      {"$set": {"owner": self._owner, "claimed_at": now}})
            return taken.matched_count == 1

    def release(self, email: str) -> None:
        """Give back this run's claim on an address (another run's claim is left alone)."""
        e = normalize(email)
        if not e:
            return
        try:
            self.primary_db[CLAIMS_COLLECTION].delete_one({"_id": e, "owner": self._owner})
        except PyMongoError:
            pass

    def mark_extracted_as_sent(self) -> int:
        """Repair: set status='sent' on saved recruiter emails that were already emailed (any platform)."""
        fixed = 0
        for db in self._dbs:
            for col in ("extracted_emails", "wf_extracted_emails", "naukri_extracted_emails", "rr_extracted_emails"):
                for doc in db[col].find({"status": {"$nin": ["sent", "replied", "invalid", "invalid_mx", "bounced"]}},
                                        {"email": 1}):
                    if normalize(doc.get("email", "")) in self._last_sent:
                        db[col].update_one({"_id": doc["_id"]}, {"$set": {"status": "sent"}})
                        fixed += 1
        return fixed

    def close(self) -> None:
        try:
            self._client.close()
        except PyMongoError:
            pass


def registry_db_names(primary: str, *extra: str) -> list[str]:
    return [n for n in dict.fromkeys([primary, *extra]) if n]
