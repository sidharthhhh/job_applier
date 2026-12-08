"""
engine/mail/draft_queue.py
"Drafts first" email mode, for every platform (LinkedIn, Naukri, Wellfound, Remote Radar, Company Intel).

  EMAIL_DELIVERY=drafts   (or --gmail-drafts for one run)
      Every email the tool would send is saved to your mailbox's Drafts folder instead (Gmail → Drafts).
      Open them in Gmail: edit, delete, or send any of them yourself. Nothing is sent by the tool.
  --drafts               show the queue: which drafts are still waiting, which you deleted or sent yourself
  --send-drafts          send every waiting draft AS IT IS NOW in Gmail (your edits included), one by one,
                         with the usual daily cap, random gaps and duplicate / do-not-contact / secret checks.

The queue (MongoDB `email_draft_queue`, one document per address) stops the same address being drafted twice.
Its statuses: queued (in your Drafts), sent, discarded (you deleted the draft), failed.
A queued or discarded address is skipped by every platform, so a draft you deleted is never re-created.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from email import message_from_bytes, policy
from email.utils import formatdate, getaddresses, make_msgid

from pymongo import ASCENDING

from engine.core.log import get_logger
from engine.mail.sent_registry import DRAFT_QUEUE_COLLECTION as QUEUE_COLLECTION
from engine.mail.sent_registry import DRAFT_SKIP_STATUSES as SKIP_STATUSES  # noqa: F401  (handled by every platform)

log = get_logger(__name__)

DELIVERY_VALUES = {"drafts", "draft", "gmail_drafts", "gmail-drafts"}


def drafts_mode(cfg=None) -> bool:
    """True when emails go to Drafts instead of being sent (EMAIL_DELIVERY=drafts)."""
    if cfg is None:
        from engine.core.config import Config as cfg
    return cfg.setting("EMAIL_DELIVERY", "send").strip().lower() in DELIVERY_VALUES


def _norm(email: str) -> str:
    return (email or "").strip().lower()


class DraftQueue:
    """email_draft_queue: one document per address."""

    def __init__(self, db):
        self.col = db[QUEUE_COLLECTION]
        self.col.create_index([("email", ASCENDING)], unique=True)
        self.col.create_index([("status", ASCENDING)])

    def get(self, email: str) -> dict | None:
        return self.col.find_one({"email": _norm(email)}, {"_id": 0})

    def add(self, email: str, subject: str, source: str, message_id: str, profile: str = "") -> None:
        now = datetime.now(UTC)
        self.col.update_one({"email": _norm(email)},
                            {"$set": {"status": "queued", "subject": subject, "source": source,
                                      "message_id": message_id, "profile": profile, "queued_at": now,
                                      "updated_at": now, "error": ""}},
                            upsert=True)

    def remove(self, email: str) -> None:
        self.col.delete_one({"email": _norm(email)})

    def mark(self, email: str, status: str, **fields) -> None:
        fields.update(status=status, updated_at=datetime.now(UTC))
        self.col.update_one({"email": _norm(email)}, {"$set": fields})

    def queued(self) -> list[dict]:
        return list(self.col.find({"status": "queued"}, {"_id": 0}).sort("queued_at", ASCENDING))

    def counts(self) -> dict[str, int]:
        return {d["_id"]: d["n"] for d in self.col.aggregate([{"$group": {"_id": "$status", "n": {"$sum": 1}}}])}


# ── matching queue entries to what is really in Drafts ───────────────────────
def reconcile(entries: list[dict], drafts: list[dict], sent_by_hand) -> list[dict]:
    """
    For each queued entry, what is in the mailbox now:
      ready      one draft addressed to it (edited or not) → can be sent
      ambiguous  several drafts addressed to it, none is ours by Message-ID → left alone, you decide
      sent       no draft, but the Sent folder has a message to it since it was queued (you sent it in Gmail)
      deleted    no draft and nothing sent → you deleted it (or changed its recipient)
    `sent_by_hand(email, since_date) -> bool`.
    """
    out: list[dict] = []
    for e in entries:
        addr = _norm(e.get("email", ""))
        mine = [d for d in drafts if addr in d.get("to", [])]
        exact = [d for d in mine if e.get("message_id") and d.get("message_id") == e.get("message_id")]
        if len(exact) == 1 or len(mine) == 1:
            out.append({"entry": e, "state": "ready", "draft": (exact or mine)[0]})
        elif mine:
            out.append({"entry": e, "state": "ambiguous", "draft": None})
        else:
            queued_at = e.get("queued_at")
            since = queued_at.date() if isinstance(queued_at, datetime) else date.today()
            out.append({"entry": e, "state": "sent" if sent_by_hand(addr, since) else "deleted", "draft": None})
    return out


def apply_hand_changes(results: list[dict], queue: DraftQueue, registry) -> dict[str, int]:
    """Record what you did in Gmail: sent by hand → in the send ledger (never emailed again); deleted → discarded."""
    n = {"sent_by_you": 0, "deleted": 0}
    for r in results:
        addr = r["entry"]["email"]
        if r["state"] == "sent":
            registry.record(addr, subject=r["entry"].get("subject", ""), source=f"{r['entry'].get('source', '')} (Gmail)")
            queue.mark(addr, "sent", sent_at=datetime.now(UTC), sent_by="you")
            _mark_platform_records_sent(queue.col.database, addr)
            n["sent_by_you"] += 1
        elif r["state"] == "deleted":
            queue.mark(addr, "discarded", discarded_at=datetime.now(UTC))
            now = datetime.now(UTC)
            queue.col.database["company_outreach"].update_many(
                {"email": addr, "status": "gmail_draft"},
                {"$set": {"status": "rejected", "problems": ["you deleted the draft in your mailbox"], "updated_at": now}})
            n["deleted"] += 1
        else:
            continue
        note = getattr(registry, "note_draft", None)
        if callable(note):
            note(addr, "discarded" if r["state"] == "deleted" else None)
    return n


def prepare_for_send(raw: bytes) -> tuple[bytes, list[str], str, str]:
    """
    A draft as stored in Drafts → (bytes to send, every recipient, subject, plain text for the safety checks).
    Bcc is removed from the headers (still delivered); Date and Message-ID are renewed, so the sent email is
    not mistaken for the draft.
    """
    msg = message_from_bytes(raw, policy=policy.SMTP)
    rcpts: list[str] = []
    for field in ("To", "Cc", "Bcc"):
        for _, a in getaddresses([str(v) for v in msg.get_all(field, [])]):
            a = _norm(a)
            if a and a not in rcpts:
                rcpts.append(a)
    del msg["Bcc"]
    del msg["Date"]
    del msg["Message-ID"]
    del msg["X-Draft-Info"]
    sender = _norm(getaddresses([str(msg.get("From", ""))])[0][1]) if msg.get("From") else ""
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    subject = str(msg.get("Subject", "") or "")
    text = ""
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            text = part.get_content()
            if part.get_content_type() == "text/html":
                text = re.sub(r"<[^>]+>", " ", text)
    except Exception:
        text = ""
    return msg.as_bytes(), rcpts, subject, text


def _mark_platform_records_sent(db, email: str) -> None:
    """Lead / company records that were waiting on this draft now read 'sent'."""
    now = datetime.now(UTC)
    db["company_outreach"].update_many({"email": email, "status": "gmail_draft"},
                                       {"$set": {"status": "sent", "sent_at": now, "updated_at": now}})
    for col in ("extracted_emails", "wf_extracted_emails", "naukri_extracted_emails", "rr_extracted_emails"):
        db[col].update_many({"email": email, "status": "drafted"}, {"$set": {"status": "sent"}})


# ── commands ─────────────────────────────────────────────────────────────────
def show_drafts(cfg, db, registry, box) -> dict:
    """--drafts: sync the queue with the mailbox and list what is waiting."""
    queue = DraftQueue(db)
    results = reconcile(queue.queued(), box.drafts(), box.sent_to)
    changes = apply_hand_changes(results, queue, registry)
    waiting = [r for r in results if r["state"] in ("ready", "ambiguous")]
    log.info(f"[Drafts] 📥 {len(waiting)} draft(s) waiting in your {box.folders['drafts']} folder"
             f" ({cfg.SMTP_EMAIL or 'mailbox'})")
    for r in waiting:
        e, d = r["entry"], r["draft"]
        note = "  ⚠️ several drafts to this address — send it yourself in Gmail" if r["state"] == "ambiguous" else ""
        subject = (d or {}).get("subject") or e.get("subject", "")
        log.info(f"  → {e['email']:<38} [{e.get('source', '')}] {subject[:70]}{note}")
    if changes["sent_by_you"]:
        log.info(f"[Drafts] ✅ {changes['sent_by_you']} you sent yourself in Gmail — recorded, never emailed again")
    if changes["deleted"]:
        log.info(f"[Drafts] 🗑️  {changes['deleted']} you deleted — skipped from now on")
    if waiting:
        profile = getattr(cfg, "PROFILE_NAME", "default")
        flag = f" --profile {profile}" if profile != "default" else ""
        log.info(f"[Drafts] Edit or delete any of them in Gmail, then send the rest:  python main.py{flag} --send-drafts")
    return {"waiting": len(waiting), **changes, "totals": queue.counts()}


def send_drafts(cfg, db, mailer, box, limit: int | None = None, dry_run: bool = False, sleep=None) -> dict:
    """--send-drafts: send every waiting draft as it is now in the mailbox, then remove it from Drafts."""
    from engine.research.outreach.storage import sends_today

    queue = DraftQueue(db)
    results = reconcile(queue.queued(), box.drafts(), box.sent_to)
    changes = apply_hand_changes(results, queue, mailer.registry)
    ready = [r for r in results if r["state"] == "ready"]
    ambiguous = sum(1 for r in results if r["state"] == "ambiguous")
    stats = {"ready": len(ready), "sent": 0, "failed": 0, "skipped": 0, "ambiguous": ambiguous, **changes}
    if ambiguous:
        log.info(f"[Drafts] ⚠️  {ambiguous} address(es) have several drafts — not sent; send or delete them in Gmail")
    room = max(0, cfg.MAX_EMAILS_PER_DAY - sends_today(db))
    batch = ready[: min(room, limit or len(ready))]
    if not batch:
        log.info("[Drafts] Nothing to send." if ready else "[Drafts] No drafts waiting.")
        if ready and room == 0:
            log.info(f"[Drafts] 🛑 Daily email cap reached ({cfg.MAX_EMAILS_PER_DAY} across all platforms).")
        return stats
    if dry_run:
        for r in batch:
            log.info(f"[Drafts] 🧪 would send → {r['entry']['email']}: {r['draft'].get('subject', '')}")
        return stats

    log.info(f"[Drafts] 📤 Sending {len(batch)} draft(s) from your mailbox (your edits included)…")
    for i, r in enumerate(batch):
        addr, uid = r["entry"]["email"], r["draft"]["uid"]
        raw = box.fetch(uid)
        if raw is None:
            log.info(f"[Drafts] ⏭️  {addr}: draft disappeared before sending — will re-check next time")
            stats["skipped"] += 1
            continue
        res = mailer.send_prepared(addr, raw, source=r["entry"].get("source", ""))
        status = res.get("status")
        if status == "sent":
            stats["sent"] += 1
            queue.mark(addr, "sent", sent_at=datetime.now(UTC), sent_by="tool", subject=res.get("subject", ""))
            _mark_platform_records_sent(db, addr)
            if not box.discard(uid):
                log.warning(f"[Drafts] ⚠️  Sent to {addr}, but could not remove the draft — delete it in Gmail")
            log.info(f"[Drafts] ✉️  Sent to {addr} — {res.get('subject', '')}")
        elif status == "skipped_duplicate":
            stats["skipped"] += 1
            queue.mark(addr, "discarded", error=str(res.get("error") or "")[:200])
            log.info(f"[Drafts] ⏭️  {addr}: {res.get('error')} — the draft stays in Gmail")
            continue
        else:
            stats["failed"] += 1
            err = str(res.get("error") or "")
            queue.mark(addr, "failed" if res.get("permanent_failure") else "queued", error=err[:300])
            log.warning(f"[Drafts] ❌ {addr}: {err}")
            if "auth" in err.lower() or "daily limit" in err.lower():
                break
        if i < len(batch) - 1:
            (sleep or mailer._human_send_delay)()
    log.info(f"[Drafts] Done — {stats['sent']} sent, {stats['failed']} failed, {stats['skipped']} skipped")
    return stats


def run_drafts_command(args) -> None:
    """CLI entry for --drafts / --send-drafts (needs MongoDB and the mailbox login)."""
    from pymongo import MongoClient

    from engine.core.config import Config
    from engine.mail.imap_drafts import DraftBoxError, open_draftbox

    Config.load(args.profile)
    client: MongoClient = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=8000)
    db = client[Config.MONGO_DB]
    try:
        box = open_draftbox(Config)
    except DraftBoxError as err:
        log.error(f"[Drafts] ❌ {err}")
        client.close()
        return
    try:
        if args.send_drafts:
            from engine.mail.smtp_handler import SMTPHandler

            mailer = SMTPHandler(source="drafts", delivery="send")
            if mailer.registry is None:
                log.warning("[Drafts] ❌ Duplicate guard unavailable (MongoDB) — nothing sent.")
                return
            if not args.dry_run and not mailer.test_connection():
                log.warning("[Drafts] ❌ SMTP login failed — nothing sent.")
                return
            try:
                send_drafts(Config, db, mailer, box, limit=args.limit, dry_run=args.dry_run)
            except KeyboardInterrupt:
                log.warning("\n[Drafts] ⚠️  Interrupted — everything sent so far is recorded; the rest stay in Drafts.")
            finally:
                mailer.registry.close()
        else:
            from engine.mail.sent_registry import SentRegistry

            registry = SentRegistry(Config.MONGO_URI, [Config.MONGO_DB])
            try:
                show_drafts(Config, db, registry, box)
            finally:
                registry.close()
    finally:
        box.close()
        client.close()
