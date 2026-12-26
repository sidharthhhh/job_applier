"""
engine/linkedin/replies.py — who replied to your LinkedIn emails, shown at the end of every LinkedIn run.

    run_reply_check(db, save=True)   read your mailbox for answers since the last check (engine/mail/replies.py),
                                     save them, then list who replied in the last REPLY_CHECK_DAYS days
                                     (= gather_replies, then show_replies: the run's summary box sits between)
    status_lines(db)                 the latest replies already saved (for --status: the mailbox isn't read)

Saved: each answer in email_responses (one per message and sent email). A reply marks its sent email "replied"; a
delivery failure marks it "bounced" (never over "replied"). The first check reads REPLY_CHECK_DAYS days of mail;
later checks read only what arrived since the last one (with two days' overlap). Every reply in the window goes to
exports/linkedin_replies[_<profile>].csv. Nothing is sent and the mailbox isn't changed.
Settings: CHECK_REPLIES (default true), REPLY_CHECK_DAYS (default 60).
"""

from __future__ import annotations

import csv
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from engine.core.config import Config
from engine.core.log import get_logger
from engine.core.paths import data_path
from engine.mail.replies import MailboxError, is_work, mailbox_login, norm_subject, scan_mailbox

log = get_logger(__name__)

STATE = "reply_check_state"
OVERLAP = timedelta(days=2)
SHOW = 15
FIELDS = ["replied_at", "name", "from_email", "you_emailed", "company", "role", "reply", "reply_subject", "sent_at",
          "days_to_reply", "matched_by", "post_url", "poster_profile"]


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def replies_enabled() -> bool:
    return Config.setting("CHECK_REPLIES", "true").lower() not in ("false", "0", "no", "off")


def reply_days() -> int:
    try:
        return max(1, int(Config.setting("REPLY_CHECK_DAYS", "60")))
    except ValueError:
        return 60


def replies_csv_path(profile: str = "default") -> Path:
    suffix = "" if profile in ("", "default") else f"_{profile}"
    return Path(data_path("exports", f"linkedin_replies{suffix}.csv"))


def _summary(since: datetime) -> dict:
    return {"new": [], "auto": [], "bounced": 0, "read": 0, "since": since, "folders": [], "capped": False,
            "error": "", "skipped": "", "sent": 0, "checked": False}


def _mark(db, found, now: datetime) -> None:
    """A reply marks the email you sent "replied"; a bounce marks it "bounced" unless it was answered."""
    when, email = found.received_at or now, found.sent["email"]
    if found.kind == "reply":
        db.sent.update_one({"_id": found.sent.get("_id")},
                           {"$set": {"status": "replied", "reply_received": True, "updated_at": now},
                            "$min": {"replied_at": when}})
        db.emails.update_one({"email": email}, {"$set": {"status": "replied", "updated_at": now}})
    elif found.kind == "bounce":
        db.sent.update_one({"_id": found.sent.get("_id"), "status": {"$ne": "replied"}},
                           {"$set": {"status": "bounced", "bounced_at": when, "updated_at": now}})
        db.emails.update_one({"email": email, "status": {"$ne": "replied"}},
                             {"$set": {"status": "bounced", "updated_at": now}})


def check_mailbox(db, save: bool = True, factory=None) -> dict:
    """Read the mailbox for answers since the last check and save them (save=False: only report)."""
    me = mailbox_login(Config)[0].lower()
    now = _utcnow()
    start = now - timedelta(days=reply_days())
    last = (db.db[STATE].find_one({"mailbox": me}) or {}).get("checked_at")
    summary = _summary(max(start, last - OVERLAP) if isinstance(last, datetime) else start)
    sent = list(db.sent.find({"sent_at": {"$gte": start}}, {"body": 0}))
    summary["sent"] = len(sent)
    if not sent:
        return summary
    first = "first check, " if not isinstance(last, datetime) else ""
    log.info(f"\n[Replies] 📬 Reading your mailbox for replies to {len(sent)} email(s) ({first}mail since "
             f"{_when(summary['since'])}, read-only)…")
    try:
        scan = scan_mailbox(Config, sent, summary["since"], factory=factory)
    except MailboxError as err:
        summary["error"] = str(err)
        return summary
    summary.update(read=scan.read, folders=scan.folders, capped=scan.capped, checked=True)
    for found in scan.found:
        key = {"message_id": found.message_id, "sent_id": found.sent.get("_id")}
        doc = {"email": found.sent["email"], "from_email": found.from_email, "from_name": found.from_name,
               "subject": found.subject, "snippet": found.snippet, "kind": found.kind, "how": found.how,
               "received_at": found.received_at or now, "sent_at": found.sent.get("sent_at"),
               "sent_subject": found.sent.get("subject", ""), "post_url": found.sent.get("post_url", ""),
               "mailbox": me, "profile": Config.PROFILE_NAME}
        known = db.responses.find_one(key, {"_id": 1}) is not None
        if save:
            db.responses.update_one(key, {"$set": doc, "$setOnInsert": {"found_at": now}}, upsert=True)
            _mark(db, found, now)
        if known:
            continue
        if found.kind == "bounce":
            summary["bounced"] += 1
        else:
            summary["new" if found.kind == "reply" else "auto"].append({**doc, **key})
    if save:
        db.db[STATE].update_one({"mailbox": me}, {"$set": {"checked_at": now, "last_read": scan.read}}, upsert=True)
    return summary


def saved_replies(db, days: int) -> list[dict]:
    me = mailbox_login(Config)[0].lower()
    query: dict = {"kind": "reply", "received_at": {"$gte": _utcnow() - timedelta(days=days)}}
    if me:
        query["mailbox"] = me
    return list(db.responses.find(query).sort("received_at", -1))


def _key(row: dict) -> tuple[str, str]:
    return str(row.get("message_id") or ""), str(row.get("sent_id") or "")


def enrich(db, rows: list[dict]) -> list[dict]:
    """Replies → display rows: the person's name, company (from the email domain), the role from the post."""
    from engine.referrals.companies import site_name
    from engine.referrals.hiring_posts import job_title

    urls = sorted({r["post_url"] for r in rows if r.get("post_url")})
    leads = {d["post_url"]: d for d in db.leads.find(
        {"post_url": {"$in": urls}}, {"post_url": 1, "poster_name": 1, "poster_profile_url": 1, "job_title": 1})} \
        if urls else {}
    out = []
    for r in rows:
        lead = leads.get(r.get("post_url") or "", {})
        emailed, sender = str(r.get("email") or ""), str(r.get("from_email") or "")
        name = str(r.get("from_name") or "")
        if not name or "@" in name:
            name = str(lead.get("poster_name") or "")
        work = emailed if is_work(emailed) else sender if is_work(sender) else ""
        sent_at, got = r.get("sent_at"), r.get("received_at")
        days = (got - sent_at).days if isinstance(sent_at, datetime) and isinstance(got, datetime) else None
        out.append({
            "key": _key(r), "replied_at": got, "name": name, "from_email": sender, "you_emailed": emailed,
            "company": site_name(work.split("@")[-1]) if work else "", "role": job_title(lead.get("job_title") or ""),
            "reply": str(r.get("snippet") or ""), "reply_subject": str(r.get("subject") or ""), "sent_at": sent_at,
            "own_subject": norm_subject(str(r.get("subject") or "")) == norm_subject(str(r.get("sent_subject") or "")),
            "days_to_reply": days, "matched_by": str(r.get("how") or ""), "post_url": str(r.get("post_url") or ""),
            "poster_profile": str(lead.get("poster_profile_url") or ""),
        })
    return out


def _local(value: datetime) -> datetime:
    """A stored (naive UTC) time in your computer's time zone, for showing."""
    return value.replace(tzinfo=UTC).astimezone()


def _csv_safe(value) -> str:
    """No spreadsheet formulas from other people's text (=, +, -, @ at the start)."""
    text = "" if value is None else _local(value).strftime("%Y-%m-%d %H:%M") if isinstance(value, datetime) \
        else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def write_csv(rows: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _csv_safe(row.get(k)) for k in FIELDS})
    return path


def _shown(path: Path) -> str:
    try:
        return os.path.relpath(path)
    except ValueError:                       # another drive (Windows)
        return str(path)


def _when(value) -> str:
    return _local(value).strftime("%d %b") if isinstance(value, datetime) else "?"


def _line(row: dict) -> str:
    who = f"{row['name']} <{row['from_email']}>" if row["name"] else row["from_email"]
    bits = " · ".join(b for b in (row["company"], row["role"]) if b)
    other = f" (you emailed {row['you_emailed']})" if row["you_emailed"] and row["you_emailed"] != row["from_email"] \
        else ""
    after = row["days_to_reply"]
    late = "" if after is None else ", same day" if after == 0 else f", {after} day{'s' if after != 1 else ''} later"
    return f"{_when(row['replied_at'])}  {who}{' · ' + bits if bits else ''}{other}{late}"


def show_replies(db, summary: dict, save: bool = True) -> None:
    days = reply_days()
    log.info(f"\n{'=' * 55}")
    log.info("  💬 REPLIES TO YOUR EMAILS")
    log.info(f"{'=' * 55}")
    new, auto = summary["new"], summary["auto"]
    if summary["skipped"]:
        log.info(f"[Replies] ℹ️  {summary['skipped']}")
    elif summary["error"]:
        log.warning(f"[Replies] ⚠️  Couldn't read your mailbox: {summary['error']}. Replies saved earlier are below.")
    elif not summary["sent"]:
        log.info(f"[Replies] No emails sent in the last {days} days, so there are no replies to look for.")
    elif summary["checked"]:
        folders = ", ".join(summary["folders"]) or "no folders"
        log.info(f"[Replies] 📬 Read {summary['read']} message(s) since {_when(summary['since'])} ({folders}): "
                 f"{len(new)} new repl{'y' if len(new) == 1 else 'ies'}, {len(auto)} automatic answer(s), "
                 f"{summary['bounced']} bounced")
        if summary["capped"]:
            log.info("[Replies]    Only the newest messages of each folder were read (a very full mailbox).")
        if auto:
            who = sorted({r["from_email"] for r in auto})
            log.info(f"[Replies] 🤖 Not counted (out of office, \"we got your email\", no-reply): {', '.join(who[:5])}"
                     + (f" and {len(who) - 5} more" if len(who) > 5 else ""))

    rows = saved_replies(db, days)
    if not save:                              # dry run: this check's finds weren't saved
        have = {_key(r) for r in rows}
        rows = sorted(rows + [r for r in new if _key(r) not in have],
                      key=lambda r: r.get("received_at") or datetime.min, reverse=True)
    rows = enrich(db, rows)
    total, answered = db.sent.count_documents({}), db.sent.count_documents({"status": "replied"})
    rate = f"{answered / total * 100:.1f}%" if total else "0%"
    if not rows:
        log.info(f"[Replies] No replies in the last {days} days. All time: {answered} of {total} emails got a reply.")
        return
    fresh = {_key(r) for r in new}
    log.info(f"[Replies] 💬 {len(rows)} repl{'y' if len(rows) == 1 else 'ies'} in the last {days} days "
             f"({len(fresh)} new) · all time: {answered} of {total} emails got a reply ({rate})")
    for row in rows[:SHOW]:
        log.info(f"  {'🆕' if row['key'] in fresh else '  '} {_line(row)}")
        if row["reply_subject"] and not row["own_subject"]:          # not "Re: <your subject>"
            log.info(f"        Subject: {row['reply_subject'][:120]}")
        if row["reply"]:
            log.info(f"        \"{row['reply'][:160]}{'…' if len(row['reply']) > 160 else ''}\"")
        if row["post_url"]:
            log.info(f"        Post: {row['post_url']}")
    if len(rows) > SHOW:
        log.info(f"  … and {len(rows) - SHOW} more in the CSV")
    if save:
        path = write_csv(rows, replies_csv_path(Config.PROFILE_NAME))
        log.info(f"[Replies] 📄 All of them: {_shown(path)}")


def gather_replies(db, save: bool = True, factory=None) -> dict:
    """Check the mailbox for new answers when SMTP_EMAIL / SMTP_PASSWORD are set (the summary says why not)."""
    user, password = mailbox_login(Config)
    if user and password:
        return check_mailbox(db, save=save, factory=factory)
    summary = _summary(_utcnow())
    summary["skipped"] = "Set SMTP_EMAIL and SMTP_PASSWORD (a Gmail app password) to see who replied to your emails."
    return summary


def run_reply_check(db, save: bool = True, factory=None) -> dict:
    """Check the mailbox, then list who replied."""
    summary = gather_replies(db, save=save, factory=factory)
    show_replies(db, summary, save=save)
    return summary


def status_lines(db, limit: int = 5) -> list[str]:
    """The latest saved replies, one line each (no mailbox read)."""
    rows = enrich(db, saved_replies(db, reply_days())[:limit])
    return [_line(r) + (f" — \"{r['reply'][:80]}\"" if r["reply"] else "") for r in rows]
