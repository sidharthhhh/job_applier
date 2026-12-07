"""
engine/research/outreach/review.py
Human review: you approve, edit or reject every draft. Only approved, unchanged drafts (checked by hash)
that still pass the gates can be sent.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from engine.core.log import get_logger
from engine.research.outreach.drafts import finalize_body, strip_footer, validate_draft
from engine.research.outreach.storage import DRAFT_MAX_AGE_DAYS, OutreachStore, recent

log = get_logger(__name__)


def draft_hash(subject: str, body: str) -> str:
    import hashlib
    return hashlib.sha256(f"{subject}\n{body}".encode()).hexdigest()


def _rcpt_from_doc(doc: dict) -> dict:
    return {"email": doc.get("email"), "kind": doc.get("kind") or "company", "reason": doc.get("recipient_reason") or "",
            "founder": doc.get("founder"), "greeting_name": doc.get("greeting_name") or "",
            "found_on": doc.get("found_on") or ""}


def _check_saved(doc: dict, company: dict, spam_check) -> list[str]:
    body = strip_footer(doc.get("body") or "")
    return validate_draft({"subject": doc.get("subject") or "", "body": body}, company, _rcpt_from_doc(doc), spam_check)


def default_editor() -> list[str]:
    import os
    import shutil
    import sys
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if editor:
        cmd = editor.split()
        name = os.path.basename(cmd[0]).lower().removesuffix(".exe").removesuffix(".cmd")
        # GUI editors return immediately unless told to wait — the edit would be read before you typed anything
        if name in ("code", "code-insiders", "cursor", "windsurf", "codium") and "--wait" not in cmd and "-w" not in cmd:
            cmd.append("--wait")
        elif name in ("subl", "sublime_text", "mate", "atom") and "-w" not in cmd and "--wait" not in cmd:
            cmd.append("-w")
        return cmd
    if sys.platform.startswith("win"):
        return ["notepad"]
    return [shutil.which("nano") or shutil.which("vi") or "vi"]


def edit_in_editor(subject: str, body: str, export_dir) -> tuple[str, str] | None:
    """Open the draft in your text editor ("Subject: …" first line, blank line, body). Returns the edited pair."""
    import subprocess
    folder = Path(export_dir) / "outreach_review"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "draft_being_edited.txt"
    path.write_text(f"Subject: {subject}\n\n{body}\n", encoding="utf-8")
    try:
        subprocess.call([*default_editor(), str(path)])
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    finally:
        path.unlink(missing_ok=True)
    first, _, rest = text.partition("\n")
    if not first.lower().startswith("subject:"):
        return None
    return first.split(":", 1)[1].strip(), rest.strip()


def review_drafts(store: OutreachStore, companies: dict[str, dict], c, export_dir, input_fn=input, edit_fn=None,
                  spam_check=None) -> dict:
    """Show every draft waiting for review; you approve, edit, reject or skip each one."""
    if spam_check is None:
        from engine.ai.spam_check import check_spam_score as spam_check
    edit_fn = edit_fn or (lambda subj, body: edit_in_editor(subj, body, export_dir))
    me = getattr(c, "PROFILE_NAME", "default")
    docs = list(store.col.find({"status": "drafted", "candidate_profile": me}, {"_id": 0}).sort("drafted_at", 1))
    stats = {"approved": 0, "rejected": 0, "edited": 0, "skipped": 0, "waiting": len(docs)}
    if not docs:
        log.info(f"[Review] Nothing to review for profile '{me}'. Draft some first:  --outreach")
        return stats
    log.info(f"[Review] {len(docs)} draft(s) waiting for your review (profile: {me}). Nothing is sent from here.")
    for i, doc in enumerate(docs, 1):
        domain = doc["domain"]
        company = companies.get(domain) or {"domain": domain, "name": doc.get("company")}
        while True:
            problems = _check_saved(doc, company, spam_check)
            log.info(f"\n════ [{i}/{len(docs)}] {doc.get('company') or domain}  →  {doc.get('email')}"
                  f"  ({doc.get('kind')}: {doc.get('recipient_reason')})")
            log.info(f"Subject: {doc.get('subject')}\n\n{doc.get('body')}\n")
            log.info(f"({len((doc.get('body') or '').split())} words)"
                  + (f"  ⚠️  needs fixing: {'; '.join(problems)}" if problems else "  🛡️ checks OK"))
            try:
                choice = input_fn("[a]pprove · [e]dit · [r]eject · [s]kip · [q]uit > ").strip().lower()
            except EOFError:
                choice = "q"
            if choice == "a":
                if problems:
                    log.info("[Review] Can't approve until the problems above are fixed — choose [e]dit.")
                    continue
                store.save(domain, status="approved", approved_at=datetime.now(UTC), approved_by=me,
                           approved_hash=draft_hash(doc["subject"], doc["body"]))
                stats["approved"] += 1
                stats["waiting"] -= 1
                log.info("[Review] ✅ Approved — it will be sent by:  --outreach --send")
                break
            if choice == "e":
                edited = edit_fn(doc.get("subject") or "", doc.get("body") or "")
                if not edited:
                    log.info("[Review] Edit cancelled (keep 'Subject: …' as the first line).")
                    continue
                subj, body = edited
                body = finalize_body(body, doc.get("found_on"))
                doc.update(subject=subj, body=body)
                store.save(domain, subject=subj, body=body, edited_by_you=True, edited_at=datetime.now(UTC))
                stats["edited"] += 1
                continue        # show it again so you can approve the edited text
            if choice == "r":
                store.save(domain, status="rejected", rejected_at=datetime.now(UTC))
                stats["rejected"] += 1
                stats["waiting"] -= 1
                log.info("[Review] 🗑️  Rejected — this company won't be drafted again (unless --redraft).")
                break
            if choice == "s":
                stats["skipped"] += 1
                break
            if choice == "q":
                log.info(f"[Review] Stopped. {stats['approved']} approved so far; the rest stay waiting for review.")
                return stats
            log.info("[Review] Please type a, e, r, s or q.")
    return stats


APPROVAL_MAX_AGE_DAYS = DRAFT_MAX_AGE_DAYS


def approved_items(store: OutreachStore, companies: dict[str, dict], c, registry=None, spam_check=None) -> tuple[list, dict]:
    """Approved, unchanged, fresh and still-safe drafts of this profile → items for send_all()."""
    if spam_check is None:
        from engine.ai.spam_check import check_spam_score as spam_check
    me = getattr(c, "PROFILE_NAME", "default")
    ready: list[dict] = []
    skipped: dict[str, int] = {}

    def skip(why, domain=None, **fields):
        skipped[why] = skipped.get(why, 0) + 1
        if domain and fields:
            store.save(domain, **fields)

    for doc in store.col.find({"status": "approved", "candidate_profile": me}, {"_id": 0}).sort("approved_at", 1):
        domain = doc["domain"]
        if doc.get("approved_hash") != draft_hash(doc.get("subject") or "", doc.get("body") or ""):
            skip("changed after approval → review again", domain, status="drafted")
            continue
        if not recent(doc.get("approved_at"), APPROVAL_MAX_AGE_DAYS):
            skip("approval older than 14 days → review again", domain, status="drafted")
            continue
        company = companies.get(domain) or {"domain": domain, "name": doc.get("company")}
        problems = _check_saved(doc, company, spam_check)
        if problems:
            skip("no longer passes the checks → review again", domain, status="drafted", problems=problems)
            continue
        if registry is not None and registry.blocked(doc.get("email") or ""):
            skip("on your do-not-contact list", domain, status="skipped", problems=["on your do-not-contact list"])
            continue
        if registry is not None and registry.already_sent(doc.get("email") or ""):
            skip("address already emailed elsewhere", domain, status="skipped", problems=["already emailed"])
            continue
        ready.append({"profile": company, "recipient": _rcpt_from_doc(doc),
                      "draft": {"subject": doc["subject"], "body": doc["body"]}, "reused": True})
    return ready, skipped
