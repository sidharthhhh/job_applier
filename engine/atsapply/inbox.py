"""
engine/atsapply/inbox.py — read a sign-up's "verify your email" message (a link or a code) from your mailbox.

    inbox = inbox_for(Config, account_email)     # None when that address isn't the mailbox the app can read
    found = inbox.wait_for({"cisco.com", "myworkday.com"}, since=signed_up_at)   # {"link": ...} / {"code": ...}

Read-only. Folders are opened with EXAMINE, so nothing is marked read, moved or deleted. Only messages that
arrived after the sign-up are read: the inbox, then spam. A link is returned only when it is on the site's own
domain or its job board's (e.g. myworkday.com), never a link that merely sits in a matching email. Uses
SMTP_EMAIL / SMTP_PASSWORD (a Gmail app password) and IMAP_HOST (else derived from SMTP_HOST, as the Gmail
drafts do).
"""

from __future__ import annotations

import html as html_lib
import imaplib
import re
import time
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from urllib.parse import urlparse

from engine.core.log import get_logger

log = get_logger("ats_apply")

_TWO_LEVEL = {"co.in", "co.uk", "com.au", "org.in", "net.in", "ac.in", "gov.in", "com.br", "co.jp", "com.sg",
              "co.nz", "com.mx", "co.za", "com.cn", "com.hk", "org.uk"}
_LINK_WORDS = re.compile(r"verif|activat|confirm|validat|registr|register|token|signup|sign-up|account|password|reset|"
                         r"email[_-]?link|magic", re.I)
_SKIP_LINK = re.compile(r"unsubscribe|privacy|terms|help|support|faq|facebook|twitter|linkedin|instagram|"
                        r"youtube|\.png|\.jpg|\.gif", re.I)
_CODE = re.compile(r"(?:code|otp|pin|passcode|one[- ]time password)\D{0,40}?\b(\d{4,8})\b|"
                   r"\b(\d{4,8})\b\D{0,30}?(?:is|as) (?:your|the) (?:verification |security |one[- ]time )?(?:code|otp|pin)",
                   re.I | re.S)
# Codes with letters too (Greenhouse's security code): "…code…: Ab3dE9fG", must hold a digit
_CODE_ALNUM = re.compile(r"(?:code|otp|passcode)[^\n:]{0,60}:\s*([A-Za-z0-9]{6,10})\b", re.I)


def base_domain(host: str) -> str:
    """'careers.acme.co.in' → 'acme.co.in', 'cisco.wd5.myworkdayjobs.com' → 'myworkdayjobs.com'."""
    parts = (host or "").lower().strip(".").split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _TWO_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _decode(value) -> str:
    try:
        return str(make_header(decode_header(value or "")))
    except Exception:
        return str(value or "")


def _bodies(msg) -> tuple[str, str]:
    text: list[str] = []
    html: list[str] = []
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        kind = part.get_content_type()
        if kind not in ("text/plain", "text/html") or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            body = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        (html if kind == "text/html" else text).append(body)
    return "\n".join(text), "\n".join(html)


def _links(text: str, html: str) -> list[str]:
    found = [html_lib.unescape(u) for u in re.findall(r'href=["\'](https?://[^"\']+)["\']', html, re.I)]
    found += re.findall(r"https?://[^\s<>\"')\]]+", text)
    return list(dict.fromkeys(u.rstrip(".,;") for u in found))


def find_verification(raw: bytes, domains: set[str], names: tuple[str, ...] = (), want: str = "any") -> dict | None:
    """The verify link or code in one email, when the email is from / about one of `domains` (base domains) or
    mentions one of `names` (the company). {'link': url} | {'code': '123456'} | None. want="code": codes only."""
    msg = message_from_bytes(raw)
    sender = parseaddr(_decode(msg.get("From")))[1].lower()
    subject = _decode(msg.get("Subject"))
    text, html = _bodies(msg)
    plain = text or re.sub(r"<[^>]+>", " ", html)
    links = _links(text, html)
    ours = [u for u in links if base_domain(urlparse(u).netloc) in domains]
    about_us = (base_domain(sender.rsplit("@", 1)[-1]) in domains or bool(ours)
                or any(n and n.lower() in (subject + " " + plain).lower() for n in names))
    if not about_us:
        return None
    for u in ours if want != "code" else []:
        if _LINK_WORDS.search(urlparse(u).path + "?" + urlparse(u).query) and not _SKIP_LINK.search(u):
            return {"link": u, "subject": subject[:120]}
    m = _CODE.search(subject + "\n" + plain)
    if m:
        return {"code": m.group(1) or m.group(2), "subject": subject[:120]}
    if want == "code":
        for m2 in _CODE_ALNUM.finditer(plain):
            if re.search(r"\d", m2.group(1)):
                return {"code": m2.group(1), "subject": subject[:120]}
    return None


class Inbox:
    """One read-only IMAP session on your mailbox."""

    def __init__(self, host: str, port: int, user: str, password: str, factory=None):
        self.host, self.port, self.user, self.password = host, port, user, password
        self._factory = factory or (lambda h, p: imaplib.IMAP4_SSL(h, p, timeout=30))

    def _folders(self, imap) -> list[str]:
        from engine.mail.imap_drafts import parse_list_line, quote

        folders = ["INBOX"]
        try:
            _typ, lines = imap.list()
            for line in lines or []:
                hit = parse_list_line(line) if isinstance(line, bytes) else None
                if hit and "\\junk" in hit[0]:
                    folders.append(quote(hit[1]))
        except Exception:
            pass
        return folders

    def wait_for(self, domains: set[str], since: datetime, names: tuple[str, ...] = (), timeout: int = 180,
                 poll: int = 8, want: str = "any") -> dict | None:
        """Wait up to `timeout` s for a verify link / code from one of `domains` that arrived after `since`
        (want="code": a one-time code only)."""
        domains = {base_domain(d) for d in domains if d}
        end = time.time() + timeout
        try:
            imap = self._factory(self.host, self.port)
            imap.login(self.user, self.password)
        except Exception as err:
            log.warning(f"[ATS Apply]     ✉️  Mailbox not readable ({type(err).__name__}): check SMTP_EMAIL / "
                        "SMTP_PASSWORD (a Gmail app password) and that IMAP is on in Gmail's settings")
            return None
        try:
            folders = self._folders(imap)
            while time.time() < end:
                for folder in folders:
                    found = self._look(imap, folder, domains, since, names, want)
                    if found:
                        return found
                time.sleep(poll)
            return None
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    def _look(self, imap, folder: str, domains: set[str], since: datetime, names: tuple[str, ...],
              want: str = "any") -> dict | None:
        try:
            typ, _ = imap.select(folder, readonly=True)       # EXAMINE: nothing is changed
            if typ != "OK":
                return None
            day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
            typ, data = imap.uid("SEARCH", None, f"SINCE {day}")
            uids = (data[0].split() if typ == "OK" and data and data[0] else [])[-15:]
            for uid in reversed(uids):                       # newest first
                typ, parts = imap.uid("FETCH", uid, "(BODY.PEEK[])")
                raw = next((p[1] for p in parts or [] if isinstance(p, tuple) and len(p) > 1), None)
                if not raw:
                    continue
                msg = message_from_bytes(raw)
                try:
                    when = parsedate_to_datetime(str(msg.get("Date") or ""))
                    when = when if when.tzinfo else when.replace(tzinfo=UTC)
                except Exception:
                    when = None
                if when is not None and when < since - timedelta(minutes=2):
                    break                                    # older than the sign-up: nothing newer below
                found = find_verification(raw, domains, names, want)
                if found:
                    return found
        except Exception:
            return None
        return None


def inbox_for(cfg, account_email: str) -> Inbox | None:
    """The mailbox of `account_email`, when it is the one the app can read (SMTP_EMAIL with its app password)."""
    from engine.mail.imap_drafts import imap_settings

    user = str(getattr(cfg, "SMTP_EMAIL", "") or "").strip()
    password = str(getattr(cfg, "SMTP_PASSWORD", "") or "")
    if not (user and password and account_email and user.lower() == account_email.strip().lower()):
        return None
    host, port = imap_settings(cfg)
    return Inbox(host, port, user, password)
