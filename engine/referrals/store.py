"""
engine/referrals/store.py — the people you know and the referral asks, per profile.

  referral_people  one per (profile, person): name, company, title, profile link, email if shared, and where it
                   came from (source: "linkedin export" — the default — or "github"); gone = no longer in that
                   source's latest list (not connected any more): never suggested. Your own list and hiring-post
                   authors aren't saved here: they're read fresh on every run
  referral_asks    one per (profile, person, company): the roles, score and reasons, the message, and its status

Uses only find / update_one / count_documents, so it works on MongoDB and on Company Intel's local file database.
"""

from __future__ import annotations

from datetime import UTC, datetime

PEOPLE = "referral_people"
ASKS = "referral_asks"
STATUSES = ("drafted", "sent", "followed_up", "replied", "referred", "interview", "declined", "skipped")
EXPIRED = "expired"     # a draft whose openings closed, or whose person isn't connected any more (set by a run)
ASKED = ("sent", "followed_up", "replied", "referred", "interview", "declined")   # you wrote to them
OPEN = ("drafted", "sent", "followed_up", "replied", "referred", "interview")     # still counts for the company


class ReferralStore:
    def __init__(self, db, profile: str):
        self.profile = profile or "default"
        self.people = db[PEOPLE]
        self.asks = db[ASKS]
        for col, keys in ((self.people, [("profile", 1), ("key", 1)]),
                          (self.asks, [("profile", 1), ("person_key", 1), ("company_key", 1)])):
            try:
                col.create_index(keys, unique=True)
            except Exception:
                pass

    # ── people ──
    def save_person(self, person: dict) -> bool:
        """Insert or update one person (True when new)."""
        now = datetime.now(UTC)
        query = {"profile": self.profile, "key": person["key"]}
        new = self.people.find_one(query, {"key": 1}) is None
        fields = {k: v for k, v in person.items() if k not in ("_id", "first_seen", "updated_at")}
        self.people.update_one(query, {"$set": {**fields, **query, "gone": False, "updated_at": now},
                                       "$setOnInsert": {"first_seen": now}}, upsert=True)
        return new

    def all_people(self, with_gone: bool = False, source: str = "") -> list[dict]:
        """Saved people (not gone ones unless with_gone); only one source's when given."""
        people = list(self.people.find({"profile": self.profile}, {"_id": 0}))
        if source:
            people = [p for p in people if (p.get("source") or "linkedin export") == source]
        return people if with_gone else [p for p in people if not p.get("gone")]

    def mark_gone(self, keys_in_list: set[str], source: str = "linkedin export") -> int:
        """People of this source saved before but not in its newest list (your export, your GitHub network): you're
        no longer connected. They stay saved, with their asks, but are never suggested again. How many were
        marked."""
        now = datetime.now(UTC)
        gone = [p["key"] for p in self.all_people(source=source) if p.get("key") not in keys_in_list]
        for key in gone:
            self.people.update_one({"profile": self.profile, "key": key}, {"$set": {"gone": True, "gone_at": now}})
        return len(gone)

    # ── asks ──
    def all_asks(self) -> list[dict]:
        return list(self.asks.find({"profile": self.profile}, {"_id": 0}))

    def next_id(self) -> int:
        last = list(self.asks.find({"profile": self.profile}, {"id": 1}).sort("id", -1).limit(1))
        return int(last[0].get("id") or 0) + 1 if last else 1

    def save_ask(self, ask: dict) -> None:
        query = {"profile": self.profile, "person_key": ask["person_key"], "company_key": ask["company_key"]}
        self.asks.update_one(query, {"$set": {**ask, **query, "updated_at": datetime.now(UTC)}}, upsert=True)

    def mark(self, ask_id: int, status: str) -> dict | None:
        """Set an ask's status (sent, replied…) and when; the updated ask, or None when there's no such id."""
        query = {"profile": self.profile, "id": ask_id}
        if self.asks.find_one(query, {"id": 1}) is None:
            return None
        now = datetime.now(UTC)
        self.asks.update_one(query, {"$set": {"status": status, f"{status}_at": now, "updated_at": now}})
        return self.asks.find_one(query, {"_id": 0})
