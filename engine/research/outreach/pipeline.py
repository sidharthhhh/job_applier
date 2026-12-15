"""
engine/research/outreach/pipeline.py
Plan → draft → send, and run_outreach (`job-applier --company-intel --outreach`). Sends go one by one
through the shared SMTP mailer (global no-repeat guard), with a random 30 s+ delay and a daily cap.
"""

from __future__ import annotations

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from typing import TypeGuard

from engine.core.log import get_logger
from engine.research.outreach.assisted_batch import export_pack, run_import
from engine.research.outreach.drafts import draft_email, strip_footer, validate_draft
from engine.research.outreach.recipients import select_recipient, still_published
from engine.research.outreach.review import approved_items, review_drafts
from engine.research.outreach.storage import DRAFT_MAX_AGE_DAYS, OutreachStore, human_delay, recent, sends_today

log = get_logger(__name__)


DRAFT_RETRY_DAYS = 7


def plan(profiles: list[dict], store: OutreachStore, registry, cfg, limit: int, verify=None,
         redraft: bool = False, profile_name: str | None = None) -> tuple[list[tuple[dict, dict]], dict]:
    """Choose (profile, recipient) pairs: one per company, never a company/address contacted before."""
    chosen: list[tuple[dict, dict]] = []
    skipped: dict[str, int] = {}

    def reason_to_skip(p: dict) -> tuple[str | None, dict | None]:
        domain = p.get("domain")
        if not domain:
            return "no website", None
        if cfg.OUTREACH_REQUIRE_RELEVANT_JOB and not p.get("relevant_jobs"):
            return "no matching open role", None
        if store.contacted_recently(domain, cfg.OUTREACH_RECONTACT_DAYS):
            return "company already contacted", None
        if (p.get("x_radar") or {}).get("emailed_at"):
            return "company already emailed from X Radar", None
        doc = store.get(domain) or {}
        if doc.get("status") == "bounced":
            return "address bounced before", None
        if doc.get("status") == "skipped" and not redraft and recent(doc.get("updated_at"), DRAFT_RETRY_DAYS):
            return "AI draft failed recently", None
        if doc.get("status") == "approved":
            return "approved, waiting to send (--send)", None
        if doc.get("status") == "gmail_draft":
            return "waiting in your Drafts folder (--send-drafts)", None
        if doc.get("status") == "rejected" and not redraft:
            return "rejected by you", None
        if doc.get("status") == "drafted" and not redraft and recent(doc.get("drafted_at"), DRAFT_MAX_AGE_DAYS):
            if doc.get("candidate_profile") == profile_name:
                return "draft waiting for your review (--review)", None
            if doc.get("candidate_profile"):
                # tracks of one person share one record per company: never overwrite the other track's pending draft
                return "drafted by your other profile, waiting for its review", None
        # Any address at this company already emailed (by ANY platform/profile) → company already contacted
        if any(registry.already_sent(e.get("email", "")) for e in p.get("emails") or []):
            return "company already emailed elsewhere", None
        drafted = getattr(registry, "draft_status", None)
        if callable(drafted) and any(drafted(e.get("email", "")) for e in p.get("emails") or []):
            return "already drafted to your mailbox", None
        rcpt = select_recipient(p, cfg.OUTREACH_TARGET)
        if not rcpt:
            return "no suitable founder/company address", None
        if registry.blocked(rcpt["email"]):
            return "on your do-not-contact list", None
        if verify and not verify(rcpt["email"])[0]:
            return "address failed MX/syntax check", None
        return None, rcpt

    for p in profiles:
        if len(chosen) >= limit:
            break
        why, rcpt = reason_to_skip(p)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
        elif rcpt:
            chosen.append((p, rcpt))
    return chosen, skipped


def _reusable(existing: dict | None, rcpt: dict, profile_name: str) -> TypeGuard[dict]:
    """A saved dry-run draft is reused only for the same address, the SAME candidate profile, and while fresh."""
    if not existing or existing.get("status") != "drafted" or not existing.get("subject"):
        return False
    if existing.get("email") != rcpt["email"] or existing.get("candidate_profile") != profile_name:
        return False
    when = existing.get("drafted_at")
    if isinstance(when, datetime) and when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return isinstance(when, datetime) and when > datetime.now(UTC) - timedelta(days=DRAFT_MAX_AGE_DAYS)


def draft_all(pairs, store: OutreachStore, cfg, c, redraft: bool = False, draft_fn=None, spam_check=None) -> list[dict]:
    """Draft in parallel (bounded). Reuses a saved draft (same address + profile, fresh, still valid) unless redraft."""
    draft_fn = draft_fn or draft_email
    if spam_check is None:
        from engine.ai.spam_check import check_spam_score as spam_check
    profile_name = getattr(c, "PROFILE_NAME", "default")
    ready: list[dict] = []
    lock = threading.Lock()

    def one(profile, rcpt):
        existing = store.get(profile["domain"])
        if not redraft and _reusable(existing, rcpt, profile_name):
            saved = {"subject": existing["subject"], "body": existing["body"]}
            # Re-check saved drafts: rules may have changed, or the stored text may have been edited
            if not validate_draft({"subject": saved["subject"], "body": strip_footer(saved["body"])}, profile, rcpt,
                                  spam_check):
                return profile, rcpt, saved, [], True
        draft, problems = draft_fn(profile, rcpt, c)
        return profile, rcpt, draft, problems, False

    workers = cfg.OUTREACH_AI_CONCURRENCY
    chain = getattr(c, "ai_provider_chain", None)
    if callable(chain) and "assisted" in chain():
        workers = 1     # assisted mode: a person answers one prompt at a time, in order
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, p, r) for p, r in pairs]
        for fut in as_completed(futures):
            try:
                profile, rcpt, draft, problems, reused = fut.result()
            except Exception as err:   # one failure never stops the batch
                log.warning(f"[Outreach] ❌ draft error: {err}")
                continue
            dom = profile["domain"]
            if not draft:
                store.save(dom, status="skipped", email=rcpt["email"], kind=rcpt["kind"], problems=problems)
                log.info(f"[Outreach] ⏭️  {profile.get('name') or dom}: no safe draft ({'; '.join(problems)[:120]})")
                continue
            if not reused:
                store.save(dom, status="drafted", email=rcpt["email"], kind=rcpt["kind"], recipient_reason=rcpt["reason"],
                           founder=rcpt.get("founder"), greeting_name=rcpt.get("greeting_name") or "",
                           found_on=rcpt.get("found_on") or "", subject=draft["subject"], body=draft["body"],
                           company=profile.get("name"), candidate_profile=profile_name,
                           drafted_at=datetime.now(UTC), problems=[])
            with lock:
                ready.append({"profile": profile, "recipient": rcpt, "draft": draft, "reused": reused})
    return ready


def send_all(ready: list[dict], store: OutreachStore, mailer, cfg, db, daily_cap: int, sleep=time.sleep,
             owner: str = "") -> dict:
    """Sequential, rate-limited sending. Each company is atomically claimed; the mailer refuses repeat addresses."""
    stats = {"sent": 0, "duplicate": 0, "failed": 0}
    owner = owner or f"run-{random.getrandbits(32):08x}"
    for i, item in enumerate(ready):
        if sends_today(db) >= daily_cap:
            log.info(f"[Outreach] 🛑 Daily email cap reached ({daily_cap} across all platforms) — stopping")
            break
        p, rcpt, draft = item["profile"], item["recipient"], item["draft"]
        if not store.claim(p["domain"], owner):
            stats["duplicate"] += 1
            log.info(f"[Outreach] ⏭️  {p.get('name') or p['domain']}: another run already has this company — skipped")
            continue
        res = mailer.send_email(rcpt["email"], draft["subject"], draft["body"])
        status = res.get("status")
        if status == "drafted":
            # EMAIL_DELIVERY=drafts: now in your mailbox's Drafts; --send-drafts sends it and marks it sent
            stats["drafted"] = stats.get("drafted", 0) + 1
            store.save(p["domain"], status="gmail_draft", mailbox_draft_at=datetime.now(UTC))
            log.info(f"[Outreach] 📥 Draft for {rcpt['email']} saved to your Drafts folder — {draft['subject']}")
            continue                                   # nothing sent: no delay needed
        if status == "sent":
            stats["sent"] += 1
            store.save(p["domain"], status="sent", sent_at=datetime.now(UTC))
            log.info(f"[Outreach] ✉️  Sent to {rcpt['email']} ({rcpt['kind']}: {rcpt['reason']}) — {draft['subject']}")
        elif status == "skipped_duplicate":
            stats["duplicate"] += 1
            why = "on your do-not-contact list" if res.get("blocked") else "already emailed (duplicate guard)"
            store.save(p["domain"], status="skipped", problems=[why])
            continue                                   # no delay needed
        else:
            stats["failed"] += 1
            # permanent (e.g. 550 no such user) → never retried; transient → retried next run
            store.save(p["domain"], status="bounced" if res.get("permanent_failure") else "failed",
                       error=str(res.get("error"))[:300])
            log.warning(f"[Outreach] ❌ {rcpt['email']}: {res.get('error')}")
            if "auth" in str(res.get("error", "")).lower() or "daily limit" in str(res.get("error", "")).lower():
                break
        if i < len(ready) - 1:
            wait = human_delay(cfg)
            log.info(f"[Outreach] ⏳ waiting {wait:.0f}s before the next email…")
            sleep(wait)
    return stats


def export_drafts(items: list[dict], export_dir) -> str:
    import csv

    export_dir.mkdir(parents=True, exist_ok=True)
    path = export_dir / f"outreach_drafts_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["company", "domain", "to", "recipient_type", "why_this_address", "subject", "body"])
        for it in items:
            p, r, d = it["profile"], it["recipient"], it["draft"]
            w.writerow([p.get("name"), p.get("domain"), r["email"], r["kind"], r["reason"], d["subject"], d["body"]])
    return str(path)


def for_active_profile(profiles: list[dict], cfg) -> list[dict]:
    """
    Company records are shared by every profile using the same database (e.g. two tracks of one person).
    Re-derive the per-candidate parts for the ACTIVE profile (copies; stored data is untouched):
      · relevant_jobs — re-matched with this profile's job keywords
      · ai_summary.candidate_fit — dropped unless it was written for this profile
    """
    from engine.research.enrichers import relevant_jobs

    me = getattr(cfg, "PROFILE_NAME", "default")
    out = []
    for p in profiles:
        p = dict(p)
        p["relevant_jobs"] = relevant_jobs(p.get("jobs") or [], cfg.JOB_KEYWORDS, cfg.MAX_JOB_EXPERIENCE)
        ai = dict(p.get("ai_summary") or {})
        if ai.get("candidate_fit") and ai.get("candidate_profile") != me:
            ai.pop("candidate_fit", None)
        p["ai_summary"] = ai
        out.append(p)
    return out


def _page_fetcher(cfg):
    """get_page of a polite (robots.txt-respecting) client, created only if a page actually needs checking."""
    client = None

    def fetch(url: str):
        nonlocal client
        if client is None:
            from engine.research.polite_client import PoliteClient
            client = PoliteClient(cfg.USER_AGENT, cfg.REQUEST_TIMEOUT, cfg.DELAY_PER_REQUEST)
        return client.get_page(url)
    return fetch


def drop_unpublished(ready: list[dict], store: OutreachStore, fetch_page) -> tuple[list[dict], int]:
    """Skip approved emails whose address has since been removed from the page it was found on."""
    kept, dropped = [], 0
    for it in ready:
        rcpt = it["recipient"]
        if still_published(fetch_page, rcpt["email"], rcpt.get("found_on")) is False:
            dropped += 1
            store.save(it["profile"]["domain"], status="skipped",
                       problems=[f"address no longer published on {rcpt.get('found_on')}"])
            log.info(f"[Outreach] ⏭️  {rcpt['email']}: no longer on {rcpt.get('found_on')} — not sent")
            continue
        kept.append(it)
    return kept, dropped


def run_send(cfg, base_config, mongo_db, store: OutreachStore, companies: dict[str, dict], dry_run: bool,
             limit: int | None, fetch_page=None) -> dict:
    """--send: sends ONLY drafts you approved (unchanged since approval), with every existing protection."""
    from engine.mail.sent_registry import SentRegistry

    registry = SentRegistry(base_config.MONGO_URI, [base_config.MONGO_DB])
    try:
        ready, skipped = approved_items(store, companies, base_config, registry)
    finally:
        registry.close()
    if skipped:
        log.info("[Outreach] ⏭️  Not sent: " + ", ".join(f"{k} ×{v}" for k, v in skipped.items()))
    if not ready:
        log.info("[Outreach] Nothing approved to send. Review drafts first:  --outreach --review")
        return {"approved": 0, "sent": 0, "skipped": skipped}
    daily_cap = base_config.MAX_EMAILS_PER_DAY
    room = max(0, daily_cap - sends_today(mongo_db))
    ready = ready[: min(room, limit or len(ready))]
    if ready and not dry_run:
        ready, gone = drop_unpublished(ready, store, fetch_page or _page_fetcher(cfg))
        if gone:
            skipped["address no longer published"] = skipped.get("address no longer published", 0) + gone
    if dry_run or not ready:
        for it in ready:
            log.info(f"[Outreach] 🧪 would send → {it['recipient']['email']}: {it['draft']['subject']}")
        if not ready and room == 0:
            log.info(f"[Outreach] 🛑 Daily email cap reached ({daily_cap} across all platforms).")
        elif not ready:
            log.info("[Outreach] Nothing left to send: " + ", ".join(f"{k} ×{v}" for k, v in skipped.items()))
        return {"approved": len(ready), "sent": 0, "skipped": skipped}

    from engine.mail.smtp_handler import SMTPHandler

    mailer = SMTPHandler(source="company_intel")
    if mailer.registry is None or not mailer.test_connection():
        log.warning("[Outreach] ❌ Mailer not ready (duplicate guard or SMTP login failed) — nothing sent.")
        return {"approved": len(ready), "sent": 0}
    if getattr(mailer, "delivery", "send") == "drafts":
        log.info(f"[Outreach] 📥 Saving {len(ready)} approved email(s) to your Drafts folder (nothing is sent)…")
    else:
        log.info(f"[Outreach] 📤 Sending {len(ready)} approved email(s) with random "
                 f"{cfg.OUTREACH_DELAY_MIN:.0f}–{cfg.OUTREACH_DELAY_MAX:.0f}s gaps…")
    try:
        stats = send_all(ready, store, mailer, cfg, mongo_db, daily_cap)
    except KeyboardInterrupt:
        log.warning("\n[Outreach] ⚠️  Interrupted — everything sent so far is recorded; the rest stay approved.")
        stats = {}
    return {"approved": len(ready), **stats, "skipped": skipped}


def run_outreach(cfg, base_config, mongo_db, profiles: list[dict], *, dry_run: bool, limit: int | None,
                 redraft: bool, export_dir, batch: str | None = None, answers: str | None = None,
                 review: bool = False, send: bool = False) -> dict:
    """
    Three steps — an email is NEVER sent without your approval:
      draft (default)  plan → AI drafts → saved as "waiting for review" + CSV. Sends nothing.
      review=True      approve / edit / reject each waiting draft.
      send=True        send ONLY approved drafts (unchanged since approval).
    batch="export": write a prompt pack for your chat app instead of drafting; batch="import": load its answer.
    """
    from engine.mail.email_verifier import verify_email
    from engine.mail.sent_registry import SentRegistry

    profiles = for_active_profile(profiles, cfg)
    # stored order used the researching profile's job matches; re-rank with THIS profile's matches
    from engine.research.fit import assess
    profiles.sort(key=lambda p: (-assess(p, cfg)["score"], -len(p.get("relevant_jobs") or []), -(p.get("email_count") or 0)))
    store = OutreachStore(mongo_db)
    companies = {p["domain"]: p for p in profiles if p.get("domain")}
    if batch == "import":
        return run_import(base_config, store, profiles, export_dir, answers)
    if review:
        return review_drafts(store, companies, base_config, export_dir)
    if send:
        return run_send(cfg, base_config, mongo_db, store, companies, dry_run, limit)
    registry = SentRegistry(base_config.MONGO_URI, [base_config.MONGO_DB])
    run_limit = limit or cfg.OUTREACH_MAX_PER_RUN

    pairs, skipped = plan(profiles, store, registry, cfg, run_limit, verify=verify_email, redraft=redraft,
                          profile_name=getattr(base_config, "PROFILE_NAME", "default"))
    registry.close()
    log.info(f"[Outreach] 🎯 {len(pairs)} companies to email (one each)"
          + (f" | skipped: {', '.join(f'{k} ×{v}' for k, v in skipped.items())}" if skipped else ""))
    if not pairs:
        return {"planned": 0, "skipped": skipped}

    if batch == "export":
        pack = export_pack(pairs, base_config, export_dir)
        site = getattr(base_config, "ASSISTED_SITE", "chatgpt")
        log.info(f"[Outreach] 📦 Prompt pack for {pack['count']} companies ({len(pack['parts'])} part(s)) — nothing sent:")
        for part in pack["parts"]:
            log.info(f"           {part}")
        log.info(f"[Outreach] {'✅ Part 1 copied to your clipboard' if pack['copied'] else '📄 Open part 1 and copy it'}"
              f" — paste it into a NEW {site} chat and send it.")
        log.info("[Outreach] Then copy the AI's whole JSON answer and run:")
        log.info(f"           python main.py --company-intel --profile {base_config.PROFILE_NAME} --outreach --assisted-batch import"
              "   (reads the clipboard; or add --answers FILE)")
        if len(pack["parts"]) > 1:
            log.info("[Outreach] Do the same for each further part (import after each one).")
        return {"planned": len(pairs), "exported": pack["count"], "parts": pack["parts"]}

    founders = sum(1 for _, r in pairs if r["kind"] == "founder")
    log.info(f"[Outreach] ✍️  Drafting with AI ({founders} to founders, {len(pairs) - founders} to company inboxes)…")
    ready = draft_all(pairs, store, cfg, base_config, redraft=redraft)
    log.info(f"[Outreach] ✅ {len(ready)} drafts passed the safety & quality checks")

    for it in ready[:5]:
        p, r, d = it["profile"], it["recipient"], it["draft"]
        log.info(f"\n── {p.get('name')} → {r['email']} ({r['kind']}: {r['reason']})\nSubject: {d['subject']}\n{d['body']}")
    path = export_drafts(ready, export_dir) if ready else None
    log.info(f"\n[Outreach] 📝 {len(ready)} draft(s) saved — NOTHING was sent." + (f" CSV: {path}" if path else ""))
    profile_flag = f" --profile {base_config.PROFILE_NAME}" if getattr(base_config, "PROFILE_NAME", "default") != "default" else ""
    log.info(f"[Outreach] Next: review them →  python main.py --company-intel{profile_flag} --outreach --review")
    log.info(f"[Outreach] Then send the approved ones →  python main.py --company-intel{profile_flag} --outreach --send")
    return {"planned": len(pairs), "drafted": len(ready), "sent": 0, "skipped": skipped}
