"""
engine/mail/imap_drafts.py
Your mailbox's Drafts folder over IMAP (Gmail: imap.gmail.com, same app password as SMTP).

  DraftBox.save(raw)          put a ready email in Drafts (you see it in Gmail → Drafts, edit or send it there)
  DraftBox.drafts()           headers of every draft (To / Cc / Subject / Message-ID), cheap: no attachments
  DraftBox.fetch(uid)         the full draft as you left it, edits and attachments included
  DraftBox.sent_to(addr, d)   did you already send something to this address since date d (Sent folder)
  DraftBox.discard(uid)       move a draft to Trash (Gmail's real delete)

Folders are found by their IMAP special-use flags (\\Drafts, \\Sent, \\Trash), so the Gmail names
("[Gmail]/Drafts", "[Gmail]/Sent Mail") and other providers' names work without settings.
Nothing here sends email.
"""

from __future__ import annotations

import imaplib
import re
import time
from datetime import date
from email import message_from_bytes
from email.utils import getaddresses

_LIST_RE = re.compile(rb'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$')
_UID_RE = re.compile(rb"\bUID (\d+)")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_FALLBACK_NAMES = {
    "drafts": ("[Gmail]/Drafts", "[Google Mail]/Drafts", "Drafts", "INBOX.Drafts"),
    "sent": ("[Gmail]/Sent Mail", "[Google Mail]/Sent Mail", "Sent", "Sent Items", "INBOX.Sent"),
    "trash": ("[Gmail]/Trash", "[Google Mail]/Trash", "Trash", "Deleted Items", "INBOX.Trash"),
}
HEADER_FIELDS = "(UID BODY.PEEK[HEADER.FIELDS (TO CC SUBJECT MESSAGE-ID)])"


class DraftBoxError(RuntimeError):
    """IMAP login / folder problem, with a hint a person can act on."""


def quote(name: str) -> str:
    """IMAP quoted string (folder names like "[Gmail]/Sent Mail" contain spaces)."""
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def imap_date(d: date) -> str:
    """08-Dec-2026, independent of the computer's language (strftime %b is not)."""
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


def parse_list_line(line: bytes) -> tuple[set[str], str] | None:
    """One LIST response line → ({'\\drafts', ...}, 'folder name')."""
    m = _LIST_RE.match(line.strip())
    if not m:
        return None
    name = m.group("name").strip()
    if name.startswith(b'"') and name.endswith(b'"'):
        name = name[1:-1].replace(b'\\"', b'"').replace(b"\\\\", b"\\")
    flags = {f.lower() for f in m.group("flags").decode(errors="replace").split()}
    return flags, name.decode("utf-8", errors="replace")


def find_folders(list_lines: list[bytes]) -> dict[str, str]:
    """{'drafts': ..., 'sent': ..., 'trash': ...} from LIST output: special-use flag first, then known names."""
    parsed = [p for p in (parse_list_line(raw) for raw in list_lines if isinstance(raw, bytes)) if p]
    out: dict[str, str] = {}
    for role in ("drafts", "sent", "trash"):
        flagged = next((name for flags, name in parsed if f"\\{role}" in flags), None)
        if flagged:
            out[role] = flagged
            continue
        names = {name.lower(): name for _, name in parsed}
        fallback = next((names[n.lower()] for n in _FALLBACK_NAMES[role] if n.lower() in names), None)
        if fallback:
            out[role] = fallback
    return out


def parse_headers(raw: bytes) -> dict:
    """Header block of a draft → {'to': [...], 'cc': [...], 'subject': str, 'message_id': str} (addresses lowercase)."""
    msg = message_from_bytes(raw)

    def addrs(field: str) -> list[str]:
        return [a.strip().lower() for _, a in getaddresses(msg.get_all(field, [])) if a.strip()]

    return {"to": addrs("To"), "cc": addrs("Cc"), "subject": str(msg.get("Subject", "") or ""),
            "message_id": str(msg.get("Message-ID", "") or "").strip()}


def _fetch_parts(data) -> list[tuple[str, bytes]]:
    """imaplib FETCH data → [(uid, payload bytes)]."""
    out = []
    for part in data or []:
        if isinstance(part, tuple) and len(part) >= 2:
            m = _UID_RE.search(part[0])
            if m:
                out.append((m.group(1).decode(), part[1]))
    return out


class DraftBox:
    """One IMAP session. Use as a context manager: with DraftBox(...) as box: ..."""

    def __init__(self, host: str, port: int, email: str, password: str, imap_factory=None):
        self.host, self.port, self.email, self.password = host, port, email, password
        self._factory = imap_factory or (lambda h, p: imaplib.IMAP4_SSL(h, p, timeout=30))
        self.imap: imaplib.IMAP4 | None = None
        self.folders: dict[str, str] = {}
        self._selected: tuple[str, bool] | None = None

    # ── session ─────────────────────────────────────────────
    def open(self) -> DraftBox:
        if not (self.email and self.password):
            raise DraftBoxError("SMTP_EMAIL / SMTP_PASSWORD are not set — the same login is used for Drafts.")
        try:
            imap = self._factory(self.host, self.port)
            self.imap = imap
            imap.login(self.email, self.password)
            typ, lines = imap.list()
        except imaplib.IMAP4.error as err:
            text = str(err)
            hint = (" Turn IMAP on in Gmail → Settings → See all settings → Forwarding and POP/IMAP → Enable IMAP,"
                    " and use the same app password as for SMTP.") if "gmail" in self.host.lower() else ""
            self.close()
            raise DraftBoxError(f"IMAP login to {self.host} failed ({text[:160]}).{hint}") from err
        except OSError as err:
            self.close()
            raise DraftBoxError(f"Cannot reach {self.host}:{self.port} ({err}).") from err
        self.folders = find_folders([ln for ln in lines if isinstance(ln, bytes)] if typ == "OK" else [])
        if "drafts" not in self.folders:
            self.close()
            raise DraftBoxError(f"No Drafts folder found on {self.host}.")
        return self

    def close(self) -> None:
        if self.imap is None:
            return
        try:
            if self._selected:
                self.imap.close()
        except Exception:
            pass
        try:
            self.imap.logout()
        except Exception:
            pass
        self.imap, self._selected = None, None

    def __enter__(self) -> DraftBox:
        return self.open()

    def __exit__(self, *_exc) -> None:
        self.close()

    def _select(self, role: str, readonly: bool) -> bool:
        name = self.folders.get(role)
        if not name or self.imap is None:
            return False
        if self._selected == (name, readonly):
            return True
        typ, _ = self.imap.select(quote(name), readonly=readonly)
        self._selected = (name, readonly) if typ == "OK" else None
        return typ == "OK"

    # ── drafts ──────────────────────────────────────────────
    def save(self, raw: bytes) -> None:
        """Add one email to Drafts (flag \\Draft, so Gmail shows it as an editable draft)."""
        assert self.imap is not None
        self._selected = None        # APPEND does not need a selected folder; re-select later
        typ, data = self.imap.append(quote(self.folders["drafts"]), "(\\Draft)",
                                     imaplib.Time2Internaldate(time.time()), raw)
        if typ != "OK":
            raise DraftBoxError(f"Could not save the draft: {data!r}"[:200])

    def drafts(self) -> list[dict]:
        """Every draft's uid + headers (no bodies, no attachments)."""
        assert self.imap is not None
        if not self._select("drafts", readonly=True):
            raise DraftBoxError("Could not open the Drafts folder.")
        typ, data = self.imap.uid("SEARCH", "ALL")
        uids = data[0].split() if typ == "OK" and data and data[0] else []
        if not uids:
            return []
        typ, data = self.imap.uid("FETCH", b",".join(uids).decode(), HEADER_FIELDS)
        if typ != "OK":
            raise DraftBoxError("Could not read the Drafts folder.")
        return [{"uid": uid, **parse_headers(raw)} for uid, raw in _fetch_parts(data)]

    def fetch(self, uid: str) -> bytes | None:
        """The full draft (as edited in Gmail), attachments included."""
        assert self.imap is not None
        if not self._select("drafts", readonly=True):
            return None
        typ, data = self.imap.uid("FETCH", uid, "(UID BODY.PEEK[])")
        parts = _fetch_parts(data) if typ == "OK" else []
        return parts[0][1] if parts else None

    def discard(self, uid: str) -> bool:
        """Remove a draft: move it to Trash when possible (Gmail), else flag deleted + expunge."""
        assert self.imap is not None
        if not self._select("drafts", readonly=False):
            return False
        caps = {c.upper() if isinstance(c, str) else c.decode().upper() for c in (self.imap.capabilities or ())}
        trash = self.folders.get("trash")
        if trash and "MOVE" in caps:
            typ, _ = self.imap.uid("MOVE", uid, quote(trash))
            if typ == "OK":
                return True
        if trash:
            self.imap.uid("COPY", uid, quote(trash))
        typ, _ = self.imap.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
        self.imap.expunge()
        return typ == "OK"

    # ── sent ────────────────────────────────────────────────
    def sent_to(self, address: str, since: date) -> bool:
        """True when the Sent folder has a message to this address on/after `since` (you sent it by hand)."""
        assert self.imap is not None
        if not re.fullmatch(r"[^@\s\"\\]+@[^@\s\"\\]+", address or ""):
            return False
        if not self._select("sent", readonly=True):
            return False
        typ, data = self.imap.uid("SEARCH", f'(TO "{address}" SINCE {imap_date(since)})')
        return typ == "OK" and bool(data and data[0] and data[0].split())


def imap_settings(cfg) -> tuple[str, int]:
    """IMAP host/port: IMAP_HOST / IMAP_PORT, else derived from SMTP_HOST (smtp.gmail.com → imap.gmail.com)."""
    host = cfg.setting("IMAP_HOST", "")
    if not host:
        smtp = (getattr(cfg, "SMTP_HOST", "") or "smtp.gmail.com").strip().lower()
        host = "imap.gmail.com" if "gmail" in smtp or "googlemail" in smtp else re.sub(r"^smtp\.", "imap.", smtp)
    return host, int(cfg.setting("IMAP_PORT", "993") or "993")


def open_draftbox(cfg, imap_factory=None) -> DraftBox:
    host, port = imap_settings(cfg)
    return DraftBox(host, port, cfg.SMTP_EMAIL, cfg.SMTP_PASSWORD, imap_factory=imap_factory).open()
