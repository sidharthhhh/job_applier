"""
engine/mail/replies.py — who answered the emails you sent: reads your mailbox (IMAP, read-only) and matches each
message to one of your sent emails.

    scan = scan_mailbox(Config, sent_docs, since)      # ScanResult: found (replies, auto answers, bounces), folders

How a message is matched to an email you sent, strongest first:
  thread    its In-Reply-To / References names that email's Message-ID (also catches a colleague answering)
  address   it comes from the address you emailed, after you emailed it
  subject   it is "Re: <your subject>" from the same company (a work address), or that subject is yours alone
Automatic answers (out of office, "we got your email", no-reply senders, newsletters) are kind "auto" and never
count as a reply. A delivery failure (X-Failed-Recipients) is kind "bounce".

Read-only: folders are opened with EXAMINE and only headers are downloaded for the scan (a matched reply's body
too, for a one-line preview), so nothing is marked read, moved or deleted. Folders: All Mail when the mailbox has
one (Gmail: the inbox plus everything archived), else INBOX, and Spam. Uses SMTP_EMAIL / SMTP_PASSWORD (a Gmail app
password) and IMAP_HOST (else derived from SMTP_HOST).
"""

from __future__ import annotations

import html as html_lib
import imaplib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes, message_from_string
from email.message import Message
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from typing import Any

from engine.atsapply.inbox import _bodies, _decode, base_domain
from engine.mail.email_verifier import PERSONAL_DOMAINS
from engine.mail.imap_drafts import imap_date, imap_settings, parse_list_line, quote

HEADERS = ("FROM", "SUBJECT", "DATE", "MESSAGE-ID", "IN-REPLY-TO", "REFERENCES", "AUTO-SUBMITTED", "X-AUTOREPLY",
           "X-AUTORESPOND", "PRECEDENCE", "LIST-ID", "LIST-UNSUBSCRIBE", "X-FAILED-RECIPIENTS")
FETCH_HEADERS = f"(UID RFC822.SIZE BODY.PEEK[HEADER.FIELDS ({' '.join(HEADERS)})])"
CHUNK = 250                    # UIDs per FETCH
MAX_PER_FOLDER = 20000         # newest messages read per folder
MAX_BODY = 2_000_000           # a bigger reply (attachments) gets no preview
SLACK = timedelta(minutes=5)   # clock difference between your send time and their Date header

_PREFIX = re.compile(r"^\s*(?:(?:re|fwd?|aw|wg|sv|antw|tr)\s*(?:\[\d+\])?\s*:\s*)+", re.I)
_REPLY_PREFIX = re.compile(r"^\s*(?:re|aw|sv|antw)\s*(?:\[\d+\])?\s*:", re.I)
_NO_REPLY = re.compile(r"^(?:no-?reply|do-?not-?reply|donotreply|mailer-daemon|postmaster|bounces?|notifications?|"
                       r"alerts?|newsletters?)\b", re.I)
_AUTO_SUBJECT = re.compile(
    r"^\s*(?:automatic reply|auto[- ]?reply|autoreply|auto[- ]?response|auto:|out of (?:the )?office|ooo\b|"
    r"away from (?:the )?office|on (?:leave|vacation|holiday)|absence|undeliverable|delivery status notification|"
    r"thank(?:s| you) for (?:your (?:email|mail|message|application|interest)|contacting|reaching out|applying)|"
    r"we(?:'ve| have)? received your|your (?:email|message|application) (?:has been|was|is) received)", re.I)
_MSGID = re.compile(r"<[^<>\s]+>")
_UID = re.compile(rb"\bUID (\d+)")
_SIZE = re.compile(rb"\bRFC822\.SIZE (\d+)")
_QUOTED = re.compile(r"^\s*(?:On\b.{0,250}\bwrote:|-{2,}\s*Original Message|_{6,}|From:\s|Sent from my\b|"
                     r"Get Outlook for\b)", re.I | re.M)


class MailboxError(RuntimeError):
    """Login / connection problem, with a hint a person can act on."""


@dataclass
class Found:
    sent: dict                      # the email you sent (its sent_emails record)
    kind: str                       # reply | auto | bounce
    how: str                        # thread | address | subject | failed
    from_email: str
    from_name: str
    subject: str
    received_at: datetime | None    # naive UTC, like sent_at
    message_id: str
    snippet: str = ""


@dataclass
class ScanResult:
    found: list[Found] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    read: int = 0                   # messages whose headers were read
    capped: bool = False            # a folder had more than MAX_PER_FOLDER messages in the window


def norm_subject(subject: str) -> str:
    """'RE: Fwd:  DevOps role' → 'devops role' (to compare a reply's subject with yours)."""
    return " ".join(_PREFIX.sub("", subject or "").lower().split())


def _utc(value) -> datetime | None:
    """A Date header → naive UTC (how sent_at is stored); None when it can't be read."""
    try:
        when = parsedate_to_datetime(str(value or ""))
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(UTC).replace(tzinfo=None)


def _domain(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].lower() if "@" in addr else ""


def is_work(addr: str) -> bool:
    d = _domain(addr)
    return bool(d) and d not in PERSONAL_DOMAINS


def _latest_before(docs: list[dict], when: datetime | None) -> dict | None:
    """The latest of `docs` sent before `when`; None when all were sent after it (then it can't answer them)."""
    ok = [d for d in docs if when is None or d["sent_at"] <= when + SLACK]
    return max(ok, key=lambda d: d["sent_at"]) if ok else None


class SentIndex:
    """Your sent emails, looked up by Message-ID, address and subject."""

    def __init__(self, sent: list[dict]):
        self.by_id: dict[str, dict] = {}
        self.by_email: dict[str, list[dict]] = {}
        self.by_subject: dict[str, list[dict]] = {}
        for doc in sent:
            email = str(doc.get("email") or "").strip().lower()
            if not email or not isinstance(doc.get("sent_at"), datetime):
                continue
            doc = {**doc, "email": email}
            mid = str(doc.get("message_id") or "").strip()
            if mid:
                self.by_id[mid] = doc
            self.by_email.setdefault(email, []).append(doc)
            subject = norm_subject(str(doc.get("subject") or ""))
            if subject:
                self.by_subject.setdefault(subject, []).append(doc)

    def __len__(self) -> int:
        return sum(len(v) for v in self.by_email.values())

    def match(self, sender: str, subject: str, refs: list[str], when: datetime | None) -> tuple[dict | None, str]:
        for mid in refs:
            if mid in self.by_id:
                return self.by_id[mid], "thread"
        hit = _latest_before(self.by_email.get(sender, []), when)
        if hit:
            return hit, "address"
        key = norm_subject(subject)
        if not key or not _REPLY_PREFIX.match(subject or ""):
            return None, ""
        same = self.by_subject.get(key, [])
        if is_work(sender):
            site = base_domain(_domain(sender))
            hit = _latest_before([d for d in same if base_domain(_domain(d["email"])) == site], when)
            if hit:
                return hit, "subject"
        if len(same) == 1:                      # a subject only one of your emails had
            hit = _latest_before(same, when)
            if hit:
                return hit, "subject"
        return None, ""


def is_auto(msg: Message, sender: str, subject: str, subject_is_yours: bool) -> bool:
    """An automatic answer: out of office, "we got your email", a no-reply sender or a newsletter."""
    submitted = str(msg.get("Auto-Submitted") or "").strip().lower()
    if submitted and submitted != "no":
        return True
    if msg.get("X-Autoreply") or msg.get("X-Autorespond"):
        return True
    precedence = str(msg.get("Precedence") or "").strip().lower()
    if precedence == "auto_reply" or _NO_REPLY.match(sender.split("@")[0]):
        return True
    if subject_is_yours:                         # "Re: <your subject>", written by a person
        return False
    if precedence in ("bulk", "junk", "list") or msg.get("List-Id") or msg.get("List-Unsubscribe"):
        return True
    return bool(_AUTO_SUBJECT.match(_PREFIX.sub("", subject or "")))


def classify(raw: bytes, index: SentIndex, me: str) -> list[Found]:
    """One message's headers → what it is to your sent emails (usually [] : most mail is unrelated)."""
    msg = message_from_string(raw.decode("utf-8", errors="replace"))     # raw UTF-8 headers (RFC 6532) read right
    name, sender = parseaddr(_decode(msg.get("From")))
    sender = sender.strip().lower()
    if not sender or sender == me:
        return []
    subject = " ".join(_decode(msg.get("Subject")).split())
    when = _utc(msg.get("Date"))
    mid = str(msg.get("Message-ID") or "").strip()
    if not mid:                                  # rare; still one key per message, so it's saved once
        mid = f"<no-id:{sender}|{when:%Y%m%d%H%M%S}|{norm_subject(subject)[:60]}>" if when else \
            f"<no-id:{sender}|{norm_subject(subject)[:60]}>"
    name = " ".join(_decode(name).split())
    failed = [a.strip().lower() for _, a in getaddresses([_decode(v) for v in msg.get_all("X-Failed-Recipients") or []])]
    if failed:
        found = []
        for addr in dict.fromkeys(a for a in failed if a):
            hit = _latest_before(index.by_email.get(addr, []), when)
            if hit:
                found.append(Found(hit, "bounce", "failed", sender, name, subject[:200], when, mid))
        return found
    refs = _MSGID.findall(" ".join(str(msg.get(k) or "") for k in ("In-Reply-To", "References")))
    hit, how = index.match(sender, subject, refs, when)
    if not hit:
        return []
    yours = norm_subject(subject) == norm_subject(str(hit.get("subject") or ""))
    kind = "auto" if is_auto(msg, sender, subject, yours) else "reply"
    return [Found(hit, kind, how, sender, name, subject[:200], when, mid)]


def _html_text(markup: str) -> str:
    markup = re.split(r"<div[^>]+class=[\"']?gmail_quote|<blockquote|id=[\"']?divRplyFwdMsg", markup, maxsplit=1,
                      flags=re.I)[0]
    markup = re.sub(r"<(script|style)\b.*?</\1>", " ", markup, flags=re.I | re.S)
    markup = re.sub(r"<br\s*/?>|</p>|</div>", "\n", markup, flags=re.I)
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", markup))


def preview(raw: bytes, limit: int = 300) -> str:
    """The new text of a reply on one line (the quoted email you sent and "Sent from my phone" cut off)."""
    text, markup = _bodies(message_from_bytes(raw))
    if not text.strip() and markup:
        text = _html_text(markup)
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(">"))
    # Gmail wraps a long "On <date>, <name> <address>" line before "wrote:"
    body = re.sub(r"^On\b[^\n]{0,250}\n[^\n]{0,250}\bwrote:", lambda m: m.group(0).replace("\n", " "), body,
                  flags=re.M)
    cut = _QUOTED.search(body)
    if cut:
        body = body[:cut.start()]
    return " ".join(body.split())[:limit]


def _parse_fetch(parts: list) -> list[tuple[bytes, int, bytes]]:
    """A FETCH response → [(uid, size, header bytes)] (UID / RFC822.SIZE may come before or after the literal)."""
    out = []
    for i, part in enumerate(parts):
        if not isinstance(part, tuple) or len(part) < 2 or not isinstance(part[1], bytes):
            continue
        meta = part[0] if isinstance(part[0], bytes) else b""
        tail = parts[i + 1] if i + 1 < len(parts) and isinstance(parts[i + 1], bytes) else b""
        uid = _UID.search(meta) or _UID.search(tail)
        size = _SIZE.search(meta) or _SIZE.search(tail)
        if uid:
            out.append((uid.group(1), int(size.group(1)) if size else 0, part[1]))
    return out


class Mailbox:
    """One read-only IMAP session."""

    def __init__(self, host: str, port: int, user: str, password: str, factory=None):
        self.host, self.port, self.user, self.password = host, port, user, password
        self._factory = factory or (lambda h, p: imaplib.IMAP4_SSL(h, p, timeout=30))
        self.imap: Any = None

    def __enter__(self) -> Mailbox:
        try:
            self.imap = self._factory(self.host, self.port)
            self.imap.login(self.user, self.password)
        except (imaplib.IMAP4.error, OSError) as err:
            raise MailboxError(f"could not log in to {self.host} ({type(err).__name__}): check SMTP_EMAIL / "
                               "SMTP_PASSWORD (a Gmail app password) and that IMAP is on in your mail settings") from err
        return self

    def __exit__(self, *_exc) -> None:
        try:
            if self.imap is not None:
                self.imap.logout()
        except Exception:
            pass

    def folders(self) -> list[str]:
        """All Mail (else INBOX), then Spam: found by their special-use flags, so names in any language work."""
        try:
            typ, lines = self.imap.list()
        except (imaplib.IMAP4.error, OSError):
            typ, lines = "NO", []
        parsed = [p for p in (parse_list_line(x) for x in lines or [] if isinstance(x, bytes)) if p] if typ == "OK" else []
        main = next((name for flags, name in parsed if "\\all" in flags), "INBOX")
        junk = next((name for flags, name in parsed if "\\junk" in flags), None)
        return [main] + ([junk] if junk else [])

    def headers(self, folder: str, since: date, me: str, result: ScanResult) -> Iterator[tuple[bytes, int, bytes]]:
        typ, _ = self.imap.select(quote(folder), readonly=True)          # EXAMINE: nothing is changed
        if typ != "OK":
            return
        criteria = f"SINCE {imap_date(since)}" + (f" NOT FROM {quote(me)}" if me else "")
        typ, data = self.imap.uid("SEARCH", None, criteria)
        uids = data[0].split() if typ == "OK" and data and data[0] else []
        if len(uids) > MAX_PER_FOLDER:
            uids, result.capped = uids[-MAX_PER_FOLDER:], True
        for i in range(0, len(uids), CHUNK):
            typ, parts = self.imap.uid("FETCH", b",".join(uids[i:i + CHUNK]).decode(), FETCH_HEADERS)
            if typ == "OK":
                yield from _parse_fetch(parts or [])

    def message(self, uid: bytes) -> bytes | None:
        typ, parts = self.imap.uid("FETCH", uid.decode(), "(BODY.PEEK[])")
        if typ != "OK":
            return None
        return next((p[1] for p in parts or [] if isinstance(p, tuple) and len(p) > 1 and isinstance(p[1], bytes)),
                    None)


def mailbox_login(cfg) -> tuple[str, str]:
    return str(getattr(cfg, "SMTP_EMAIL", "") or "").strip(), str(getattr(cfg, "SMTP_PASSWORD", "") or "")


def scan_mailbox(cfg, sent: list[dict], since: datetime, factory=None) -> ScanResult:
    """Mail that arrived since `since` (a day early: IMAP dates are whole days), matched to `sent`."""
    user, password = mailbox_login(cfg)
    if not (user and password):
        raise MailboxError("SMTP_EMAIL / SMTP_PASSWORD are not set")
    index, result = SentIndex(sent), ScanResult()
    if not len(index):
        return result
    me = user.lower()
    host, port = imap_settings(cfg)
    seen: set[tuple[str, str]] = set()
    try:
        with Mailbox(host, port, user, password, factory) as box:
            for folder in box.folders():
                result.folders.append(folder)
                for uid, size, raw in box.headers(folder, (since - timedelta(days=1)).date(), me, result):
                    result.read += 1
                    for found in classify(raw, index, me):
                        key = (found.message_id, str(found.sent.get("_id") or found.sent["email"]))
                        if key in seen:
                            continue
                        seen.add(key)
                        if found.kind == "reply" and size <= MAX_BODY:
                            full = box.message(uid)
                            found.snippet = preview(full) if full else ""
                        result.found.append(found)
    except (imaplib.IMAP4.error, OSError) as err:
        raise MailboxError(f"the mailbox stopped answering ({type(err).__name__}: {err})") from err
    return result
