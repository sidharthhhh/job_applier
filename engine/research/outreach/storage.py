"""
engine/research/outreach/storage.py
MongoDB `company_outreach` (one document per company and its draft / review / send state), the daily
send count, and the time windows shared by planning and review.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from pymongo import ASCENDING


class OutreachStore:
    """company_outreach: one document per company domain (status drafted | sent | failed | skipped)."""

    def __init__(self, db):
        self.col = db["company_outreach"]
        self.col.create_index([("domain", ASCENDING)], unique=True)
        self.col.create_index([("status", ASCENDING)])

    def get(self, domain: str) -> dict | None:
        return self.col.find_one({"domain": domain}, {"_id": 0})

    def contacted_recently(self, domain: str, days: int) -> bool:
        doc = self.get(domain)
        if not doc or doc.get("status") != "sent":
            return False
        if days <= 0:
            return True
        sent = doc.get("sent_at")
        if isinstance(sent, datetime) and sent.tzinfo is None:
            sent = sent.replace(tzinfo=timezone.utc)
        return not isinstance(sent, datetime) or sent > datetime.now(timezone.utc) - timedelta(days=days)

    CLAIM_STALE_MINUTES = 15

    def claim(self, domain: str, owner: str) -> bool:
        """
        Atomically reserve a company for sending, so two runs (e.g. two profiles in parallel) can never
        email the same company. A 'sending' claim older than CLAIM_STALE_MINUTES (crashed run) can be retaken.
        """
        now = datetime.now(timezone.utc)
        stale = now - timedelta(minutes=self.CLAIM_STALE_MINUTES)
        res = self.col.update_one(
            {"domain": domain, "$or": [{"status": {"$nin": ["sent", "sending", "bounced"]}},
                                       {"status": "sending", "claimed_at": {"$lt": stale}}]},
            {"$set": {"status": "sending", "claimed_by": owner, "claimed_at": now, "updated_at": now}},
        )
        return res.modified_count == 1

    def save(self, domain: str, **fields) -> None:
        fields["updated_at"] = datetime.now(timezone.utc)
        self.col.update_one({"domain": domain}, {"$set": fields, "$setOnInsert": {"created_at": fields["updated_at"]}},
                            upsert=True)


def sends_today(db) -> int:
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return db["email_send_ledger"].count_documents({"last_sent_at": {"$gte": start}})


def human_delay(cfg) -> float:
    """Random pause between sends: never below 30 s."""
    return max(30.0, random.uniform(cfg.OUTREACH_DELAY_MIN, cfg.OUTREACH_DELAY_MAX))


def recent(when, days: int) -> bool:
    if isinstance(when, datetime) and when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return isinstance(when, datetime) and when > datetime.now(timezone.utc) - timedelta(days=days)


DRAFT_MAX_AGE_DAYS = 14
