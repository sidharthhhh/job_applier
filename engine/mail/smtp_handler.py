"""
engine/mail/smtp_handler.py
Anti-spam SMTP email sender.
Proper headers, multipart plain+HTML, rate limiting, human-like send delays.
"""

import imaplib
import os
import random
import re
import smtplib
import time
from email.message import Message
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from typing import TYPE_CHECKING

from engine.core.config import Config
from engine.core.log import get_logger

if TYPE_CHECKING:
    from engine.mail.imap_drafts import DraftBox

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# STATIC SIGNATURE BUILDER (config-based, appended to every email)
# ─────────────────────────────────────────────────────────────────────────────
def build_signature() -> str:
    """
    Build a clean, attractive, professional email signature from .env config.
    Always appended to every email body — name, role, email & mobile are fixed.
    """
    lines = [
        "",
        "Best regards,",
        Config.YOUR_NAME,
        Config.YOUR_ROLE,
        f"Mobile: {Config.YOUR_MOBILE}",
        f"Email: {Config.SMTP_EMAIL}",
    ]

    # Optional fields — only added if set in profile/env
    if Config.active_notice_period():
        lines.append(f"Availability: {Config.active_notice_period()}")
    if Config.YOUR_LOCATION:
        lines.append(f"Location: {Config.YOUR_LOCATION}")
    if Config.YOUR_LINKEDIN:
        lines.append(f"LinkedIn: {Config.YOUR_LINKEDIN}")
    if Config.YOUR_GITHUB:
        lines.append(f"GitHub: {Config.YOUR_GITHUB}")
    if Config.YOUR_PORTFOLIO:
        lines.append(f"Portfolio: {Config.YOUR_PORTFOLIO}")

    return "\n".join(lines)


def attach_signature(body: str) -> str:
    """
    Attach static signature to email body.
    Strips any signature the AI may have written, then appends the real one.
    """
    import re
    # Remove any signature AI may have added (after "Best regards" / "Thanks" etc.)
    body = re.split(
        r'\n(?:Best regards?|Thanks?|Regards?|Warm regards?|Cheers?|Sincerely)[,\s]*(?:\n|$)',
        body,
        flags=re.IGNORECASE
    )[0].rstrip()

    # Also strip if AI wrote a "--" separator already
    body = re.split(r'\n--(?:\n|$)', body)[0].rstrip()

    # Guarantee availability (e.g. "Immediate joiner") is stated once, for AI and fallback bodies alike
    from engine.ai.email_templates import ensure_availability_line
    body = ensure_availability_line(body)

    return body + "\n" + build_signature()


# ─────────────────────────────────────────────────────────────────────────────
# PLAIN TEXT → HTML CONVERTER
# ─────────────────────────────────────────────────────────────────────────────
def _text_to_html(plain_text: str) -> str:
    """
    Convert plain text email body to clean, minimal HTML.
    Spam filters prefer emails that have BOTH plain text AND HTML parts.
    Minimal HTML = lower spam score (no flashy styling).
    """
    # Escape HTML special chars
    safe = plain_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    # Convert newlines to <br> and wrap paragraphs
    paragraphs = safe.strip().split("\n\n")
    html_parts = []
    for para in paragraphs:
        lines = para.replace("\n", "<br>")
        html_parts.append(f"<p>{lines}</p>")

    body_html = "\n".join(html_parts)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; font-size: 15px; color: #222; max-width: 600px; margin: 0 auto; padding: 20px;">
  {body_html}
</body>
</html>"""


# ─────────────────────────────────────────────────────────────────────────────
# SMTP HANDLER
# ─────────────────────────────────────────────────────────────────────────────
_ADDRESS_RE = re.compile(r"[^@\s,;<>\"']{1,64}@[^@\s,;<>\"']{1,190}\.[A-Za-z]{2,24}")


class SMTPHandler:
    def __init__(self, source: str = "", extra_dbs: list[str] | None = None, delivery: str | None = None):
        """
        source:    label stored in the send ledger (e.g. "linkedin", "naukri").
        extra_dbs: other MongoDB databases whose send history must also be respected
                   (e.g. Wellfound's DB when it differs from the profile DB).
        delivery:  "send" (default) or "drafts" (save to your mailbox's Drafts instead of sending);
                   None = the EMAIL_DELIVERY setting (--gmail-drafts sets it for one run).
        """
        self.smtp_host  = Config.SMTP_HOST
        self.smtp_port  = Config.SMTP_PORT
        self.email      = Config.SMTP_EMAIL
        self.password   = Config.SMTP_PASSWORD
        self.resume_path = Config.RESUME_PATH
        self.source = source
        if delivery is None:
            from engine.mail.draft_queue import drafts_mode
            delivery = "drafts" if drafts_mode() else "send"
        self.delivery = delivery
        self._box: DraftBox | None = None
        self._sent_count = 0
        self._sent_this_run: set[str] = set()
        if self.delivery == "drafts":
            log.info("[Mailer] 📥 Drafts mode — emails are saved to your mailbox's Drafts folder, NOT sent. "
                     "Review them in Gmail, then: --send-drafts")

        # Global duplicate guard: never email an address that any platform/profile already emailed
        self.registry = None
        self._registry_error = ""
        try:
            from engine.mail.sent_registry import SentRegistry, registry_db_names
            self.registry = SentRegistry(Config.MONGO_URI, registry_db_names(Config.MONGO_DB, *(extra_dbs or [])))
            log.info(f"[Mailer] 🛡️  Duplicate guard active — {len(self.registry)} address(es) already emailed will be skipped")
        except Exception as e:
            self._registry_error = str(e)
            log.warning(f"[Mailer] ❌ Duplicate guard unavailable ({e}) — sending is blocked to avoid repeat emails")
        self._resume_bytes: bytes | None = None
        self._resume_name = os.path.basename(self.resume_path)
        if os.path.exists(self.resume_path):
            with open(self.resume_path, "rb") as f:
                self._resume_bytes = f.read()

    def _connect(self) -> smtplib.SMTP:
        """Authenticated SMTP connection (supports SSL on 465 and STARTTLS on 587)."""
        server: smtplib.SMTP
        if self.smtp_port == 465:
            server = smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=30)
            server.ehlo()
        else:
            server = smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=30)
            server.ehlo()
            server.starttls()
            server.ehlo()   # Re-identify after STARTTLS (important!)
        server.login(self.email, self.password)
        return server

    def _build_message(self, to_email: str, subject: str, body_plain: str) -> MIMEMultipart:
        """
        Build a properly structured anti-spam email:
        - multipart/mixed  (top level, has attachment)
          └── multipart/alternative  (text vs html)
                ├── text/plain   (for spam filters & text clients)
                └── text/html    (for visual email clients)
          └── application/pdf  (resume attachment)
        """
        # ── Outer container (mixed = body + attachment) ───────
        msg = MIMEMultipart("mixed")

        # ── Standard email headers ─────────────────────────────
        sender_domain = self.email.split("@")[-1] if "@" in self.email else None
        msg["From"]       = formataddr((Config.YOUR_NAME, self.email))
        msg["To"]         = to_email
        msg["Subject"]    = subject
        msg["Date"]       = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=sender_domain)

        # MIME-Version
        msg["MIME-Version"] = "1.0"

        # ── Alternative part (plain + html) ───────────────────
        alt_part = MIMEMultipart("alternative")

        # Plain text FIRST (spam filters read this)
        alt_part.attach(MIMEText(body_plain, "plain", "utf-8"))

        # HTML SECOND (email clients render this)
        body_html = _text_to_html(body_plain)
        alt_part.attach(MIMEText(body_html, "html", "utf-8"))

        msg.attach(alt_part)

        # ── Resume attachment (cached in memory) ──────────────
        if self._resume_bytes is not None:
            attachment = MIMEApplication(self._resume_bytes, _subtype="pdf")
            attachment.add_header(
                "Content-Disposition",
                "attachment",
                filename=self._resume_name
            )
            msg.attach(attachment)
            log.info(f"[Mailer] Resume attached: {self._resume_name}")
        else:
            log.info(f"[Mailer] Resume not found at '{self.resume_path}' — sending without attachment")

        return msg

    def _human_send_delay(self):
        """
        Random delay between emails — mimics human sending behavior.
        Varies around the configured base delay so pattern isn't fixed. No wait in drafts mode (nothing is sent).
        """
        if getattr(self, "delivery", "send") == "drafts":
            return
        base  = Config.DELAY_BETWEEN_EMAILS
        jitter = random.uniform(-base * 0.2, base * 0.4)
        delay = max(15, base + jitter)
        log.info(f"[Mailer] Waiting {delay:.0f}s before next email...")
        time.sleep(delay)

    # ─────────────────────────────────────────────────────────
    # SAFETY CHECKS (shared by sending, drafting and sending a draft)
    # ─────────────────────────────────────────────────────────
    def _precheck(self, to_email: str, subject: str, body: str, result: dict, from_queue: bool = False) -> bool:
        """
        Every guard an email must pass. False = stop (result says why).
        from_queue: the email IS the queued draft being sent, so "already in your drafts" does not apply.
        """
        # Header-injection guard: one plain address, single-line subject (applies to every platform)
        if any(ch in str(to_email or "") + str(subject or "") for ch in ("\r", "\n")) or \
                not _ADDRESS_RE.fullmatch(str(to_email or "").strip()):
            result["error"] = "Rejected unsafe recipient/subject (possible header injection)"
            result["permanent_failure"] = True
            log.info(f"[Mailer] ⛔ {result['error']}: {str(to_email)[:60]!r}")
            return False

        # Secret-leak guard: never send a password / API key / token, whatever generated the text
        from engine.ai.guardrails import contains_secret
        if contains_secret(f"{subject}\n{body}"):
            result["error"] = "Rejected: email content contains a secret / credential"
            log.info(f"[Mailer] ⛔ {result['error']} — not sent to {str(to_email)[:60]!r}")
            return False

        # Duplicate guard (fail closed: if history can't be checked, don't send)
        norm = (to_email or "").strip().lower()
        if self.registry is None:
            result["error"] = f"Duplicate guard unavailable: {self._registry_error}"
            return False
        if norm in self._sent_this_run or self.registry.already_sent(norm):
            result["status"] = "skipped_duplicate"
            result["error"] = "Already emailed earlier — skipped (never sent twice)"
            log.info(f"[Mailer] ⏭️  Skipped {to_email} — already emailed earlier")
            return False
        dnc = self.registry.blocked(norm)
        if dnc:
            # Same status as a duplicate, so every platform treats it as done and never retries it
            result.update(status="skipped_duplicate", blocked=True, error=f"On your do-not-contact list ({dnc}) — skipped")
            log.info(f"[Mailer] ⛔ Skipped {to_email} — on your do-not-contact list ({dnc})")
            return False
        draft_status = getattr(self.registry, "draft_status", None)
        state = draft_status(norm) if callable(draft_status) and not from_queue else None
        if state:
            why = "waiting in your Drafts (--send-drafts)" if state == "queued" else "you deleted its draft earlier"
            result.update(status="skipped_duplicate", error=f"Already drafted — {why}")
            log.info(f"[Mailer] ⏭️  Skipped {to_email} — {why}")
            return False

        # Daily limit guard (sending only: a draft is not an email sent)
        if getattr(self, "delivery", "send") != "drafts" and self._sent_count >= Config.MAX_EMAILS_PER_DAY:
            result["error"] = f"Daily limit reached ({Config.MAX_EMAILS_PER_DAY})"
            log.info(f"[Mailer] Daily limit of {Config.MAX_EMAILS_PER_DAY} reached. Stopping.")
            return False
        return True

    def _claim(self, norm: str, result: dict) -> bool:
        """
        Reserve the address for this send (SentRegistry.claim), then check the ledger again: a run in another
        terminal may have emailed it since this run's check. False = skip it (result says why).
        """
        claim = getattr(self.registry, "claim", None)
        if not callable(claim):
            return True
        if not claim(norm):
            # Same status as a duplicate: every platform treats it as done (the other run is sending it)
            result.update(status="skipped_duplicate", busy=True,
                          error="Another run is emailing this address right now — skipped (never sent twice)")
            log.info(f"[Mailer] ⏭️  Skipped {norm} — another run is emailing it right now")
            return False
        if self.registry is not None and self.registry.already_sent(norm):
            self._release(norm)
            result.update(status="skipped_duplicate", error="Already emailed earlier — skipped (never sent twice)")
            log.info(f"[Mailer] ⏭️  Skipped {norm} — another run emailed it just now")
            return False
        return True

    def _release(self, norm: str) -> None:
        release = getattr(self.registry, "release", None)
        if callable(release):
            try:
                release(norm)
            except Exception:
                pass

    # ─────────────────────────────────────────────────────────
    # DRAFTS MODE
    # ─────────────────────────────────────────────────────────
    def _draftbox(self, fresh: bool = False):
        from engine.mail.imap_drafts import open_draftbox

        if fresh and self._box is not None:
            self._box.close()
            self._box = None
        if self._box is None:
            self._box = open_draftbox(Config)
        return self._box

    def _save_draft(self, to_email: str, norm: str, subject: str, body: str, result: dict) -> dict:
        """Put the finished email (signature + resume) in Drafts and queue it. Nothing is sent."""
        from engine.mail.draft_queue import DraftQueue
        from engine.mail.imap_drafts import DraftBoxError

        assert self.registry is not None
        msg = self._build_message(to_email, subject, attach_signature(body))
        queue = DraftQueue(self.registry.primary_db)
        # Queue first: if the run dies between the two steps, the address is skipped, never drafted twice
        queue.add(norm, subject, self.source, str(msg["Message-ID"]), profile=Config.PROFILE_NAME)
        raw = msg.as_bytes()
        try:
            try:
                self._draftbox().save(raw)
            except (DraftBoxError, OSError, imaplib.IMAP4.error):
                self._draftbox(fresh=True).save(raw)     # one retry on a dropped connection
        except Exception as err:
            queue.remove(norm)
            result["error"] = f"Could not save the draft: {err}"
            log.info(f"[Mailer] ❌ {result['error']}")
            return result
        self.registry.note_draft(norm, "queued")
        self._sent_this_run.add(norm)
        result["status"] = "drafted"
        log.info(f"[Mailer] 📥 Draft saved for {to_email} — review it in your Drafts folder")
        return result

    def send_prepared(self, to_email: str, raw: bytes, source: str = "") -> dict:
        """
        Send a draft from your Drafts folder exactly as you left it (edits, Cc and attachments included),
        through the same guards as any other email. to_email = the address it was queued for.
        """
        from engine.mail.draft_queue import prepare_for_send

        result = {"email": to_email, "subject": "", "status": "failed", "permanent_failure": False, "error": None}
        try:
            data, rcpts, subject, text = prepare_for_send(raw)
        except Exception as err:
            result["error"] = f"Could not read the draft: {err}"
            return result
        result["subject"] = subject
        norm = (to_email or "").strip().lower()
        if norm not in rcpts:
            result["error"] = "The draft is no longer addressed to this recipient"
            return result
        if not self._precheck(norm, subject, text, result, from_queue=True):
            return result
        registry = self.registry
        assert registry is not None
        for extra in rcpts:
            if extra != norm and (not _ADDRESS_RE.fullmatch(extra) or registry.blocked(extra)):
                result["error"] = f"Cc/Bcc address refused ({extra[:60]}: invalid or on your do-not-contact list)"
                result["permanent_failure"] = True
                return result
        if not self._claim(norm, result):        # another run is emailing this address right now
            return result
        try:
            return self._send_prepared_now(norm, rcpts, data, subject, source, result)
        finally:
            self._release(norm)

    def _send_prepared_now(self, norm: str, rcpts: list[str], data: bytes, subject: str, source: str,
                           result: dict) -> dict:
        registry = self.registry
        assert registry is not None
        try:
            server = self._connect()
            server.sendmail(self.email, rcpts, data)
            server.quit()
        except smtplib.SMTPRecipientsRefused:
            result.update(permanent_failure=True, error="Recipient refused — likely invalid email")
            return result
        except smtplib.SMTPAuthenticationError as e:
            detail = e.smtp_error.decode(errors="ignore") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
            result["error"] = f"SMTP auth failed ({e.smtp_code}): {detail}"
            return result
        except smtplib.SMTPResponseException as e:
            detail = e.smtp_error.decode(errors="ignore") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
            result.update(permanent_failure=e.smtp_code in (550, 551, 553), error=f"({e.smtp_code}) {detail}")
            return result
        except Exception as e:
            result["error"] = str(e)
            return result
        self._sent_count += 1
        result["status"] = "sent"
        for addr in rcpts:
            self._sent_this_run.add(addr)
            try:
                registry.record(addr, subject=subject, source=source or self.source)
            except Exception as rec_err:
                log.warning(f"[Mailer] ⚠️  Sent, but could not write send ledger: {rec_err}")
        return result

    # ─────────────────────────────────────────────────────────
    # SEND SINGLE EMAIL
    # ─────────────────────────────────────────────────────────
    def send_email(self, to_email: str, subject: str, body: str) -> dict:
        """
        Send a single email with proper anti-spam structure.
        Returns result dict with status, permanent_failure, and error info.
        """
        result = {
            "email":             to_email,
            "subject":           subject,
            "status":            "failed",
            "permanent_failure": False,
            "error":             None,
        }
        if not self._precheck(to_email, subject, body, result):
            return result
        assert self.registry is not None         # _precheck refuses to go on without the duplicate guard
        norm = (to_email or "").strip().lower()
        if not self._claim(norm, result):        # another run is emailing this address right now
            return result
        try:
            if getattr(self, "delivery", "send") == "drafts":
                return self._save_draft(to_email, norm, subject, body, result)
            return self._send_now(to_email, norm, subject, body, result)
        finally:
            self._release(norm)

    def _send_now(self, to_email: str, norm: str, subject: str, body: str, result: dict) -> dict:
        """Send one email over SMTP and record it in the shared ledger (the guards already passed)."""
        assert self.registry is not None
        try:
            # Always attach static signature (strips AI-written one, adds real one)
            body_with_sig = attach_signature(body)
            msg    = self._build_message(to_email, subject, body_with_sig)
            # read before sending: a reply names it (In-Reply-To), and nothing may fail after the send
            message_id = str(msg.get("Message-ID") or "") if isinstance(msg, Message) else ""
            server = self._connect()
            server.sendmail(self.email, [to_email], msg.as_bytes())
            server.quit()

            self._sent_count += 1
            result["status"] = "sent"
            result["message_id"] = message_id
            self._sent_this_run.add(norm)
            try:
                self.registry.record(norm, subject=subject, source=self.source)
            except Exception as rec_err:
                log.warning(f"[Mailer] ⚠️  Sent, but could not write send ledger: {rec_err}")
            log.info(f"[Mailer] Sent to {to_email} ({self._sent_count}/{Config.MAX_EMAILS_PER_DAY})")

        except smtplib.SMTPRecipientsRefused:
            result["permanent_failure"] = True
            result["error"] = "Recipient refused — likely invalid email"
            log.info(f"[Mailer] Invalid address: {to_email}")

        except smtplib.SMTPAuthenticationError as e:
            err_detail = e.smtp_error.decode(errors="ignore") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
            result["error"] = f"SMTP auth failed ({e.smtp_code}): {err_detail}"
            log.info(f"[Mailer] {result['error']}")

        except smtplib.SMTPResponseException as e:
            result["permanent_failure"] = e.smtp_code in (550, 551, 553)
            detail = e.smtp_error.decode(errors="ignore") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
            result["error"] = f"({e.smtp_code}) {detail}"
            log.info(f"[Mailer] SMTP error for {to_email}: {result['error']}")

        except smtplib.SMTPException as e:
            result["error"] = str(e)
            log.info(f"[Mailer] SMTP error for {to_email}: {e}")

        except Exception as e:
            result["error"] = str(e)
            log.info(f"[Mailer] Unexpected error: {e}")

        return result

    # ─────────────────────────────────────────────────────────
    # SEND BATCH
    # ─────────────────────────────────────────────────────────
    def send_batch(self, email_list: list[dict], on_result=None) -> list[dict]:
        """
        Send a batch of emails with human-like random delays.
        Input: list of {email, subject, body, post_url, company}
        Optional on_result(item, result) callback persists each send immediately.
        Returns: list of result dicts
        """
        results = []
        total   = len(email_list)

        log.info(f"\n[Mailer] Starting batch — {total} emails")
        log.info(f"[Mailer] Base delay: {Config.DELAY_BETWEEN_EMAILS}s | Limit: {Config.MAX_EMAILS_PER_DAY}/day")

        for i, item in enumerate(email_list, 1):
            log.info(f"\n[Mailer] [{i}/{total}] → {item['email']}")

            result = self.send_email(
                to_email=item["email"],
                subject=item["subject"],
                body=item["body"],
            )
            result["post_url"] = item.get("post_url", "")
            result["company"]  = item.get("company", "")
            results.append(result)

            if on_result is not None:
                try:
                    on_result(item, result)
                except Exception as cb_err:
                    log.warning(f"[Mailer] ⚠️  Result callback error for {item['email']}: {cb_err}")

            # Stop immediately on daily limit or auth failure
            err_msg = result.get("error") or ""
            if err_msg.startswith(("Daily limit", "SMTP auth failed")):
                break

            # Human-like delay before next email (no need to wait after a skipped duplicate)
            if i < total and result["status"] != "skipped_duplicate":
                self._human_send_delay()

        sent    = sum(1 for r in results if r["status"] == "sent")
        drafted = sum(1 for r in results if r["status"] == "drafted")
        failed  = sum(1 for r in results if r["status"] == "failed")
        skipped = sum(1 for r in results if r["status"] == "skipped_duplicate")
        log.info(f"\n[Mailer] Done — {sent} sent, " + (f"{drafted} saved to Drafts, " if drafted else "")
                 + f"{failed} failed, {skipped} skipped (already emailed)")
        return results

    # ─────────────────────────────────────────────────────────
    # CONNECTION TEST
    # ─────────────────────────────────────────────────────────
    def test_connection(self) -> bool:
        """Test SMTP connection before batch sending (drafts mode: the mailbox's Drafts folder over IMAP)"""
        if getattr(self, "delivery", "send") == "drafts":
            from engine.mail.imap_drafts import DraftBoxError
            try:
                box = self._draftbox(fresh=True)
                log.info(f"[Mailer] Drafts folder OK ({box.folders['drafts']})")
                return True
            except DraftBoxError as e:
                log.info(f"[Mailer] ❌ {e}")
                return False
        try:
            server = self._connect()
            server.quit()
            log.info("[Mailer] SMTP connection OK")
            return True
        except smtplib.SMTPAuthenticationError as e:
            err_detail = e.smtp_error.decode(errors="ignore") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
            log.info(f"[Mailer] SMTP auth failed ({e.smtp_code}): {err_detail}")
            log.info("[Mailer] Tip: Verify 2-Step Verification & Gmail App Password in .env (SMTP_EMAIL / SMTP_PASSWORD).")
            return False
        except Exception as e:
            log.info(f"[Mailer] SMTP connection failed: {e}")
            return False
