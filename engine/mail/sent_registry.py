"""
engine/mail/sent_registry.py
Global "already emailed" guard shared by every platform (LinkedIn, Wellfound, Naukri, Remote Radar)
and every profile that uses the same database.

An address counts as already emailed if it appears in ANY of:
  • email_send_ledger   — written by SMTPHandler at the moment an email is actually sent
  • sent_emails / wf_sent_emails / naukri_sent_emails / rr_sent_emails — each platform's own history

Comparison is case- and whitespace-insensitive. By default an address is never emailed twice
(EMAIL_RECONTACT_DAYS=0). Set EMAIL_RECONTACT_DAYS=N to allow a follow-up after N days.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

LEDGER_COLLECTION = "email_send_ledger"
PLATFORM_SENT_COLLECTIONS = ("sent_emails", "wf_sent_emails", "naukri_sent_emails", "rr_sent_emails")


def normalize(email: str) -> str:
    return (email or "").strip().lower()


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
        self._last_sent: dict[str, datetime | None] = {}
        self._load()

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

    def filter_unsent(self, records: list[dict], key: str = "email") -> tuple[list[dict], int]:
        """Drop records already emailed (and duplicates within the list). Returns (kept, skipped_count)."""
        kept, seen, skipped = [], set(), 0
        for rec in records:
            e = normalize(rec.get(key, ""))
            if not e or e in seen or self.already_sent(e):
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
