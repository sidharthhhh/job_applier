"""Follow-up tracking for sent outreach emails (engine/research/outreach/followups.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from engine.research.outreach import followups

NOW = datetime(2026, 12, 20, tzinfo=UTC)


class Col:
    def __init__(self, docs):
        self.docs = docs

    def find(self, q, proj=None):
        return [dict(d) for d in self.docs if all(d.get(k) == v for k, v in q.items())]

    def update_one(self, q, upd, upsert=False):
        doc = next(d for d in self.docs if d["domain"] == q["domain"])
        doc.update(upd["$set"])


class Store:
    def __init__(self, docs):
        self.col = Col(docs)

    def get(self, domain):
        return next((dict(d) for d in self.col.docs if d["domain"] == domain), None)

    def save(self, domain, **fields):
        self.col.update_one({"domain": domain}, {"$set": fields})


def sent(domain, days_ago, **extra):
    return {"domain": domain, "status": "sent", "email": f"hi@{domain}", "subject": "Hello",
            "sent_at": NOW - timedelta(days=days_ago), **extra}


def test_due_lists_old_unanswered_oldest_first():
    store = Store([sent("a.io", 8), sent("b.io", 20), sent("c.io", 3), {"domain": "d.io", "status": "drafted"}])
    out = followups.due(store, 7, NOW)
    assert [d["domain"] for d in out] == ["b.io", "a.io"] and out[0]["days_waiting"] == 20 and out[0]["followup_number"] == 1


def test_due_skips_replied_stopped_snoozed_capped_and_blocked():
    store = Store([sent("replied.io", 30, replied_at=NOW), sent("stop.io", 30, followup_stopped=True),
                   sent("snooze.io", 30, snoozed_until=NOW + timedelta(days=2)),
                   sent("capped.io", 30, followup_count=followups.MAX_FOLLOWUPS), sent("dnc.io", 30), sent("ok.io", 30)])
    out = followups.due(store, 7, NOW, blocked=lambda e: e.endswith("@dnc.io"))
    assert [d["domain"] for d in out] == ["ok.io"]


def test_a_followup_restarts_the_wait_and_numbers_the_next_nudge():
    store = Store([sent("a.io", 10)])
    assert followups.mark(store, "a.io", "followed-up", now=NOW - timedelta(days=2))
    assert followups.due(store, 7, NOW) == []                          # nudged 2 days ago
    out = followups.due(store, 7, NOW + timedelta(days=6))
    assert out[0]["followup_number"] == 2 and "last nudge" in followups.note(out[0])


def test_mark_actions():
    store = Store([sent("a.io", 10), {"domain": "x.io", "status": "drafted"}])
    assert not followups.mark(store, "x.io", "replied") and not followups.mark(store, "nope.io", "stop")
    assert followups.mark(store, "a.io", "snooze", 3, NOW) and followups.due(store, 7, NOW) == []
    assert followups.mark(store, "a.io", "replied", now=NOW) and store.get("a.io")["replied_at"] == NOW
    with pytest.raises(ValueError):
        followups.mark(store, "a.io", "bogus")


def test_export_has_a_suggested_note(tmp_path):
    out = followups.due(Store([sent("a.io", 9)]), 7, NOW)
    text = Path(followups.export(out, tmp_path)).read_text(encoding="utf-8-sig")
    assert "a.io" in text and "follow-up on my email (Hello)" in text and "days_waiting" in text
