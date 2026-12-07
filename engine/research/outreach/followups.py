"""
engine/research/outreach/followups.py
Follow-up tracking for emails you already sent. Nothing here sends or drafts anything with AI:
it lists who has not replied after N days, gives a short note you can paste and send yourself, and
remembers what you did (replied / followed up / stop). At most MAX_FOLLOWUPS nudges per company.
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

DEFAULT_DAYS = 7
MAX_FOLLOWUPS = 2


def _aware(when) -> datetime | None:
    if not isinstance(when, datetime):
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def due(store, days: int = DEFAULT_DAYS, now: datetime | None = None, blocked=None) -> list[dict]:
    """Sent emails with no reply and no stop, whose last touch (send or follow-up) is `days`+ old. Oldest first.
    `blocked(email)` (optional) hides anyone on the do-not-contact list."""
    now = now or datetime.now(UTC)
    out = []
    for d in store.col.find({"status": "sent"}, {"_id": 0}):
        last = _aware(d.get("last_followup_at")) or _aware(d.get("sent_at"))
        snoozed = _aware(d.get("snoozed_until"))
        if last is None or d.get("replied_at") or d.get("followup_stopped"):
            continue
        if (d.get("followup_count") or 0) >= MAX_FOLLOWUPS or (snoozed and snoozed > now) or last > now - timedelta(days=days):
            continue
        if blocked and d.get("email") and blocked(d["email"]):
            continue
        out.append({**d, "days_waiting": (now - last).days, "followup_number": (d.get("followup_count") or 0) + 1})
    out.sort(key=lambda d: -d["days_waiting"])
    return out


def note(d: dict) -> str:
    """A short, polite nudge to paste into a reply on the original thread."""
    subject = d.get("subject") or "my earlier note"
    if d["followup_number"] == 1:
        return (f"Hi, just a quick follow-up on my email ({subject}). I know inboxes get busy. "
                "If it's not a fit, no worries at all, and if there's a better person to talk to, a pointer would help. Thanks!")
    return (f"Hi, one last nudge on my note ({subject}). If the timing isn't right I'll leave it here. "
            "Thanks for reading, and good luck with everything.")


def mark(store, domain: str, action: str, days: int = DEFAULT_DAYS, now: datetime | None = None) -> bool:
    """action: replied | followed-up | stop | snooze. False when that company was never emailed (status sent)."""
    now = now or datetime.now(UTC)
    doc = store.get(domain)
    if not doc or doc.get("status") != "sent":
        return False
    if action == "replied":
        store.save(domain, replied_at=now)
    elif action == "followed-up":
        store.save(domain, last_followup_at=now, followup_count=(doc.get("followup_count") or 0) + 1)
    elif action == "stop":
        store.save(domain, followup_stopped=True)
    elif action == "snooze":
        store.save(domain, snoozed_until=now + timedelta(days=days))
    else:
        raise ValueError(f"unknown follow-up action: {action}")
    return True


def export(items: list[dict], export_dir) -> str:
    Path(export_dir).mkdir(parents=True, exist_ok=True)
    path = Path(export_dir) / f"followups_{datetime.now():%Y%m%d_%H%M}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["company", "domain", "email", "sent", "days_waiting", "follow_up_no", "subject", "suggested_note"])
        for d in items:
            sent = _aware(d.get("sent_at"))
            w.writerow([d.get("company") or d["domain"], d["domain"], d.get("email", ""), f"{sent:%Y-%m-%d}" if sent else "",
                        d["days_waiting"], d["followup_number"], d.get("subject", ""), note(d)])
    return str(path)
