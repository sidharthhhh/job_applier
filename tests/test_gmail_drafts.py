"""
Drafts-first email mode (EMAIL_DELIVERY=drafts, --drafts, --send-drafts).
Hermetic: a fake IMAP server, a fake SMTP server and an in-memory stand-in for MongoDB. No network, no mailbox.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from engine.mail import draft_queue as dq
from engine.mail.imap_drafts import DraftBox, DraftBoxError, find_folders, imap_date, imap_settings, parse_list_line


@pytest.fixture
def fake_secret(monkeypatch):
    from engine.core.config import Config
    value = "qwerty" + "uiopasdfgh"     # fake app password, assembled so scanners don't flag the fixture
    monkeypatch.setattr(Config, "SMTP_PASSWORD", value)
    return value


GMAIL_LIST = [
    b'(\\HasNoChildren) "/" "INBOX"',
    b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
    b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
    b'(\\Drafts \\HasNoChildren) "/" "[Gmail]/Drafts"',
    b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
    b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"',
]


# ── fakes ────────────────────────────────────────────────────────────────────
class FakeIMAP:
    """Just enough of imaplib.IMAP4 for DraftBox, with Gmail's folder names."""

    def __init__(self, password="app-password", list_lines=None, move=True):
        self.password = password
        self.list_lines = list_lines if list_lines is not None else GMAIL_LIST
        self.capabilities = ("IMAP4REV1", "UIDPLUS") + (("MOVE",) if move else ())
        self.boxes: dict[str, dict[int, dict]] = {"[Gmail]/Drafts": {}, "[Gmail]/Sent Mail": {}, "[Gmail]/Trash": {}}
        self.next_uid = 1
        self.selected: str | None = None
        self.logged_out = False

    @staticmethod
    def _name(quoted: str) -> str:
        return quoted[1:-1] if quoted.startswith('"') else quoted

    def login(self, _user, password):
        import imaplib
        if password != self.password:
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")
        return "OK", [b"logged in"]

    def list(self):
        return "OK", list(self.list_lines)

    def add(self, folder, raw: bytes, when: date | None = None):
        uid = self.next_uid
        self.next_uid += 1
        self.boxes[folder][uid] = {"raw": raw, "flags": set(), "date": when or date.today()}
        return uid

    def append(self, mailbox, flags, _when, raw):
        assert flags == "(\\Draft)"
        self.add(self._name(mailbox), raw)
        return "OK", [b"[APPENDUID 1 1] (Success)"]

    def select(self, mailbox, readonly=False):
        name = self._name(mailbox)
        if name not in self.boxes:
            return "NO", [b"no such folder"]
        self.selected = name
        return "OK", [str(len(self.boxes[name])).encode()]

    def uid(self, command, *args):
        box = self.boxes[self.selected]
        command = command.upper()
        if command == "SEARCH":
            criteria = args[-1]
            uids = sorted(box)
            m = re.match(r'\(TO "([^"]+)" SINCE (\S+)\)', criteria)
            if m:
                since = datetime.strptime(m.group(2), "%d-%b-%Y").date()
                uids = [u for u in uids if m.group(1) in box[u]["raw"].decode(errors="ignore").lower()
                        and box[u]["date"] >= since]
            return "OK", [" ".join(map(str, uids)).encode()]
        if command == "FETCH":
            uid_set, what = args
            out = []
            for u in [int(x) for x in str(uid_set).split(",") if int(x) in box]:
                raw = box[u]["raw"]
                payload = raw.split(b"\r\n\r\n")[0] + b"\r\n\r\n" if "HEADER.FIELDS" in what else raw
                out += [(f"{u} (UID {u} BODY[] {{{len(payload)}}}".encode(), payload), b")"]
            return "OK", out
        if command == "MOVE":
            msg = box.pop(int(args[0]))
            self.boxes[self._name(args[1])][self.next_uid] = msg
            self.next_uid += 1
            return "OK", [b"moved"]
        if command == "COPY":
            self.boxes[self._name(args[1])][self.next_uid] = dict(box[int(args[0])])
            self.next_uid += 1
            return "OK", [b"copied"]
        if command == "STORE":
            box[int(args[0])]["flags"].add("\\Deleted")
            return "OK", [b"stored"]
        raise AssertionError(f"unexpected UID {command}")

    def expunge(self):
        box = self.boxes[self.selected]
        for u in [u for u, m in box.items() if "\\Deleted" in m["flags"]]:
            del box[u]
        return "OK", []

    def close(self):
        self.selected = None

    def logout(self):
        self.logged_out = True


def _match(doc, query):
    for k, v in query.items():
        if isinstance(v, dict) and "$in" in v:
            if doc.get(k) not in v["$in"]:
                return False
        elif doc.get(k) != v:
            return False
    return True


class FakeCollection:
    def __init__(self, database):
        self.database, self.docs = database, []

    def create_index(self, *_a, **_k):
        pass

    def find_one(self, query, _proj=None):
        return next((dict(d) for d in self.docs if _match(d, query)), None)

    def find(self, query, _proj=None):
        found = [dict(d) for d in self.docs if _match(d, query)]
        return SimpleNamespace(sort=lambda key, _dir=1: sorted(found, key=lambda d: d.get(key) or datetime.min.replace(tzinfo=UTC)))

    def update_one(self, query, update, upsert=False):
        doc = next((d for d in self.docs if _match(d, query)), None)
        if doc is None:
            if not upsert:
                return SimpleNamespace(modified_count=0)
            doc = {k: v for k, v in query.items() if not isinstance(v, dict)}
            self.docs.append(doc)
        doc.update(update.get("$set", {}))
        return SimpleNamespace(modified_count=1)

    def update_many(self, query, update):
        for d in self.docs:
            if _match(d, query):
                d.update(update.get("$set", {}))

    def delete_one(self, query):
        self.docs = [d for d in self.docs if not _match(d, query)]

    def count_documents(self, query):
        return 0

    def aggregate(self, _pipeline):
        counts: dict[str, int] = {}
        for d in self.docs:
            counts[d["status"]] = counts.get(d["status"], 0) + 1
        return [{"_id": k, "n": v} for k, v in counts.items()]


class FakeDB(dict):
    def __missing__(self, name):
        self[name] = FakeCollection(self)
        return self[name]


class FakeRegistry:
    def __init__(self, db, sent=(), blocked=()):
        self.primary_db, self.sent, self.blocked_set = db, set(sent), set(blocked)
        self.recorded: list[str] = []
        self.drafts: dict[str, str] = {}

    def already_sent(self, e):
        return e.lower() in self.sent

    def blocked(self, e):
        return e if e.lower() in self.blocked_set else None

    def draft_status(self, e):
        return self.drafts.get(e.lower())

    def note_draft(self, e, status):
        if status:
            self.drafts[e.lower()] = status
        else:
            self.drafts.pop(e.lower(), None)

    def record(self, e, subject="", source=""):
        self.recorded.append(e)
        self.sent.add(e)


class FakeSMTP:
    def __init__(self):
        self.sent: list[tuple[str, list[str], bytes]] = []

    def sendmail(self, frm, rcpts, data):
        self.sent.append((frm, list(rcpts), data))

    def quit(self):
        pass


def _box(imap: FakeIMAP | None = None, password="app-password") -> DraftBox:
    imap = imap or FakeIMAP()
    return DraftBox("imap.gmail.com", 993, "me@example.com", password, imap_factory=lambda _h, _p: imap).open()


def _mail(to="hr@acme.dev", subject="Application", body="Hello, I would like to apply.", cc=None, bcc=None,
          msgid="<a1@example.com>") -> bytes:
    m = EmailMessage()
    m["From"] = "Me <me@example.com>"
    m["To"] = to
    if cc:
        m["Cc"] = cc
    if bcc:
        m["Bcc"] = bcc
    m["Subject"] = subject
    m["Message-ID"] = msgid
    m["Date"] = "Mon, 01 Dec 2026 10:00:00 +0530"
    m.set_content(body)
    return m.as_bytes()


def _handler(monkeypatch, registry, imap, smtp=None, delivery="drafts"):
    from engine.mail.smtp_handler import SMTPHandler

    h = SMTPHandler.__new__(SMTPHandler)
    h.registry, h._registry_error = registry, ""
    h._sent_this_run, h._sent_count = set(), 0
    h.email, h.source, h.delivery = "me@example.com", "linkedin", delivery
    h._box = _box(imap)
    monkeypatch.setattr(h, "_build_message", lambda to, subject, body: message_from_bytes(_mail(to, subject, body)),
                        raising=False)
    monkeypatch.setattr("engine.mail.smtp_handler.attach_signature", lambda b: b)
    monkeypatch.setattr(h, "_connect", lambda: smtp or FakeSMTP(), raising=False)
    return h


# ── folders, dates, settings ─────────────────────────────────────────────────
def test_gmail_folders_found_by_special_use_flags():
    assert find_folders(GMAIL_LIST) == {"drafts": "[Gmail]/Drafts", "sent": "[Gmail]/Sent Mail", "trash": "[Gmail]/Trash"}


def test_folders_found_by_name_when_server_has_no_flags():
    lines = [b'() "." "INBOX"', b'(\\HasNoChildren) "." "Drafts"', b'(\\HasNoChildren) "." "Sent Items"']
    assert find_folders(lines) == {"drafts": "Drafts", "sent": "Sent Items"}


def test_list_line_with_unquoted_name():
    assert parse_list_line(b'(\\Drafts) "/" Drafts') == ({"\\drafts"}, "Drafts")


def test_imap_date_does_not_depend_on_the_computer_language():
    assert imap_date(date(2026, 12, 8)) == "08-Dec-2026"


def test_imap_host_follows_smtp_host():
    def cfg(smtp, **vals):
        return SimpleNamespace(SMTP_HOST=smtp, setting=lambda k, d="": vals.get(k, d))

    assert imap_settings(cfg("smtp.gmail.com")) == ("imap.gmail.com", 993)
    assert imap_settings(cfg("smtp.zoho.in")) == ("imap.zoho.in", 993)
    assert imap_settings(cfg("smtp.gmail.com", IMAP_HOST="mail.me.dev", IMAP_PORT="143")) == ("mail.me.dev", 143)


def test_login_failure_explains_how_to_turn_on_imap():
    with pytest.raises(DraftBoxError, match="Enable IMAP"):
        _box(password="wrong")


def test_missing_drafts_folder_is_an_error():
    imap = FakeIMAP(list_lines=[b'(\\HasNoChildren) "/" "INBOX"'])
    with pytest.raises(DraftBoxError, match="No Drafts folder"):
        _box(imap)
    assert imap.logged_out


# ── the mailbox ──────────────────────────────────────────────────────────────
def test_save_list_fetch_and_discard_a_draft():
    imap = FakeIMAP()
    box = _box(imap)
    box.save(_mail(to="Founder <Founder@Acme.dev>", subject="Hello Acme"))
    [d] = box.drafts()
    assert d["to"] == ["founder@acme.dev"] and d["subject"] == "Hello Acme" and d["message_id"] == "<a1@example.com>"
    assert b"I would like to apply" in box.fetch(d["uid"])
    assert box.discard(d["uid"])
    assert box.drafts() == [] and len(imap.boxes["[Gmail]/Trash"]) == 1


def test_discard_without_move_support_flags_and_expunges():
    imap = FakeIMAP(move=False)
    box = _box(imap)
    box.save(_mail())
    assert box.discard(box.drafts()[0]["uid"])
    assert box.drafts() == [] and len(imap.boxes["[Gmail]/Trash"]) == 1


def test_sent_folder_search():
    imap = FakeIMAP()
    imap.add("[Gmail]/Sent Mail", _mail(to="hr@acme.dev"), when=date.today())
    box = _box(imap)
    assert box.sent_to("hr@acme.dev", date.today() - timedelta(days=1))
    assert not box.sent_to("other@acme.dev", date.today() - timedelta(days=1))
    assert not box.sent_to('x" OR ALL "@y.z', date.today())       # never builds a search from unsafe text


# ── matching the queue with the mailbox ──────────────────────────────────────
def _entry(email, msgid="<a1@example.com>", days_ago=1):
    return {"email": email, "message_id": msgid, "subject": "S", "source": "linkedin",
            "queued_at": datetime.now(UTC) - timedelta(days=days_ago)}


def test_reconcile_finds_an_edited_draft_even_with_a_new_message_id():
    drafts = [{"uid": "7", "to": ["hr@acme.dev"], "message_id": "<new@mail.gmail.com>", "subject": "Edited"}]
    [r] = dq.reconcile([_entry("hr@acme.dev")], drafts, lambda *_: False)
    assert r["state"] == "ready" and r["draft"]["uid"] == "7"


def test_reconcile_prefers_the_exact_message_id_among_several():
    drafts = [{"uid": "1", "to": ["hr@acme.dev"], "message_id": "<other@x>"},
              {"uid": "2", "to": ["hr@acme.dev"], "message_id": "<a1@example.com>"}]
    [r] = dq.reconcile([_entry("hr@acme.dev")], drafts, lambda *_: False)
    assert r["state"] == "ready" and r["draft"]["uid"] == "2"


def test_reconcile_leaves_several_unknown_drafts_alone():
    drafts = [{"uid": "1", "to": ["hr@acme.dev"], "message_id": "<x>"},
              {"uid": "2", "to": ["hr@acme.dev"], "message_id": "<y>"}]
    assert dq.reconcile([_entry("hr@acme.dev")], drafts, lambda *_: False)[0]["state"] == "ambiguous"


def test_reconcile_tells_sent_by_hand_from_deleted():
    seen = []

    def sent_by_hand(addr, since):
        seen.append(since)
        return addr == "sent@acme.dev"

    results = dq.reconcile([_entry("sent@acme.dev", days_ago=3), _entry("gone@acme.dev")], [], sent_by_hand)
    assert [r["state"] for r in results] == ["sent", "deleted"]
    assert seen[0] == (datetime.now(UTC) - timedelta(days=3)).date()


def test_hand_changes_are_recorded():
    db = FakeDB()
    queue = dq.DraftQueue(db)
    queue.add("sent@acme.dev", "S", "company_intel", "<1>")
    queue.add("gone@acme.dev", "S", "company_intel", "<2>")
    db["company_outreach"].docs += [{"email": "sent@acme.dev", "status": "gmail_draft"},
                                    {"email": "gone@acme.dev", "status": "gmail_draft"}]
    reg = FakeRegistry(db)
    results = dq.reconcile(queue.queued(), [], lambda addr, _since: addr == "sent@acme.dev")
    assert dq.apply_hand_changes(results, queue, reg) == {"sent_by_you": 1, "deleted": 1}
    assert reg.recorded == ["sent@acme.dev"]                     # never emailed again
    assert queue.get("sent@acme.dev")["status"] == "sent" and queue.get("gone@acme.dev")["status"] == "discarded"
    assert reg.drafts == {"gone@acme.dev": "discarded"}          # a deleted draft is never re-created
    assert [d["status"] for d in db["company_outreach"].docs] == ["sent", "rejected"]


# ── sending the draft as edited ──────────────────────────────────────────────
def test_prepare_for_send_keeps_bcc_recipient_but_hides_the_header_and_renews_ids():
    raw = _mail(to="hr@acme.dev", cc="Boss <boss@acme.dev>", bcc="me+log@example.com", body="Edited in Gmail")
    data, rcpts, subject, text = dq.prepare_for_send(raw)
    msg = message_from_bytes(data)
    assert rcpts == ["hr@acme.dev", "boss@acme.dev", "me+log@example.com"]
    assert msg["Bcc"] is None and msg["Message-ID"] != "<a1@example.com>" and "2026 10:00:00" not in msg["Date"]
    assert subject == "Application" and "Edited in Gmail" in text


# ── the mailer in drafts mode ────────────────────────────────────────────────
def test_drafts_mode_saves_to_drafts_and_queues_without_sending(monkeypatch):
    db, imap = FakeDB(), FakeIMAP()
    reg = FakeRegistry(db)
    h = _handler(monkeypatch, reg, imap)
    monkeypatch.setattr(h, "_connect", lambda: (_ for _ in ()).throw(AssertionError("must not send")), raising=False)

    res = h.send_email("HR@acme.dev", "Application", "Hello, I would like to apply.")
    assert res["status"] == "drafted"
    assert len(imap.boxes["[Gmail]/Drafts"]) == 1
    assert dq.DraftQueue(db).get("hr@acme.dev")["status"] == "queued"
    assert reg.drafts == {"hr@acme.dev": "queued"} and reg.recorded == []      # drafted is not "sent"

    again = h.send_email("hr@acme.dev", "Application", "Hello again.")
    assert again["status"] == "skipped_duplicate" and len(imap.boxes["[Gmail]/Drafts"]) == 1


def test_drafts_mode_keeps_every_guard(monkeypatch, fake_secret):
    db, imap = FakeDB(), FakeIMAP()
    h = _handler(monkeypatch, FakeRegistry(db, sent={"done@acme.dev"}, blocked={"no@acme.dev"}), imap)
    assert h.send_email("done@acme.dev", "S", "Hi")["status"] == "skipped_duplicate"
    assert h.send_email("no@acme.dev", "S", "Hi")["blocked"] is True
    assert "secret" in h.send_email("ok@acme.dev", "S", f"token {fake_secret}")["error"]
    assert h.send_email("a@b.co\r\nBcc: x@y.z", "S", "Hi")["permanent_failure"] is True
    assert imap.boxes["[Gmail]/Drafts"] == {} and dq.DraftQueue(db).queued() == []


def test_a_failed_draft_save_leaves_nothing_queued(monkeypatch):
    db, imap = FakeDB(), FakeIMAP()
    h = _handler(monkeypatch, FakeRegistry(db), imap)

    def broken(_raw):
        raise OSError("connection reset")

    monkeypatch.setattr(h._box, "save", broken)
    monkeypatch.setattr(h, "_draftbox", lambda fresh=False: SimpleNamespace(save=broken))
    res = h.send_email("hr@acme.dev", "S", "Hi")
    assert res["status"] == "failed" and "Could not save the draft" in res["error"]
    assert dq.DraftQueue(db).get("hr@acme.dev") is None          # can be drafted again next run


def test_send_mode_skips_an_address_waiting_in_drafts(monkeypatch):
    db = FakeDB()
    reg = FakeRegistry(db)
    reg.drafts["hr@acme.dev"] = "queued"
    smtp = FakeSMTP()
    h = _handler(monkeypatch, reg, FakeIMAP(), smtp=smtp, delivery="send")
    assert h.send_email("hr@acme.dev", "S", "Hi")["status"] == "skipped_duplicate" and smtp.sent == []


def test_no_pause_between_drafts(monkeypatch):
    h = _handler(monkeypatch, FakeRegistry(FakeDB()), FakeIMAP())
    monkeypatch.setattr("engine.mail.smtp_handler.time.sleep", lambda _s: (_ for _ in ()).throw(AssertionError("slept")))
    h._human_send_delay()


# ── --send-drafts end to end ─────────────────────────────────────────────────
def _cfg(cap=30):
    return SimpleNamespace(MAX_EMAILS_PER_DAY=cap, SMTP_EMAIL="me@example.com", PROFILE_NAME="default")


def _queue_two(monkeypatch):
    db, imap = FakeDB(), FakeIMAP()
    reg = FakeRegistry(db)
    drafter = _handler(monkeypatch, reg, imap)
    drafter.send_email("a@acme.dev", "Hello A", "Original A")
    drafter.send_email("b@beta.dev", "Hello B", "Original B")
    monkeypatch.setattr("engine.research.outreach.storage.sends_today", lambda _db: 0)
    return db, imap, reg


def test_send_drafts_sends_your_edited_version_and_cleans_up(monkeypatch):
    db, imap, reg = _queue_two(monkeypatch)
    drafts = imap.boxes["[Gmail]/Drafts"]
    uid_a = next(u for u, m in drafts.items() if b"a@acme.dev" in m["raw"])
    drafts[uid_a]["raw"] = _mail(to="a@acme.dev", subject="Hello A (edited)", body="My own words", msgid="<gm@x>")
    db["extracted_emails"].docs.append({"email": "a@acme.dev", "status": "drafted"})

    smtp = FakeSMTP()
    sender = _handler(monkeypatch, reg, imap, smtp=smtp, delivery="send")
    stats = dq.send_drafts(_cfg(), db, sender, sender._box, sleep=lambda: None)

    assert stats["sent"] == 2 and stats["failed"] == 0
    sent_a = next(s for s in smtp.sent if s[1] == ["a@acme.dev"])
    assert b"My own words" in sent_a[2] and b"Hello A (edited)" in sent_a[2]
    assert imap.boxes["[Gmail]/Drafts"] == {} and len(imap.boxes["[Gmail]/Trash"]) == 2
    assert sorted(reg.recorded) == ["a@acme.dev", "b@beta.dev"]
    assert {d["status"] for d in db[dq.QUEUE_COLLECTION].docs} == {"sent"}
    assert db["extracted_emails"].docs[0]["status"] == "sent"


def test_send_drafts_respects_the_daily_cap_and_limit(monkeypatch):
    db, imap, reg = _queue_two(monkeypatch)
    smtp = FakeSMTP()
    sender = _handler(monkeypatch, reg, imap, smtp=smtp, delivery="send")
    assert dq.send_drafts(_cfg(), db, sender, sender._box, limit=1, sleep=lambda: None)["sent"] == 1
    monkeypatch.setattr("engine.research.outreach.storage.sends_today", lambda _db: 30)
    assert dq.send_drafts(_cfg(cap=30), db, sender, sender._box, sleep=lambda: None)["sent"] == 0
    assert len(smtp.sent) == 1 and len(imap.boxes["[Gmail]/Drafts"]) == 1


def test_send_drafts_dry_run_sends_nothing(monkeypatch):
    db, imap, reg = _queue_two(monkeypatch)
    smtp = FakeSMTP()
    sender = _handler(monkeypatch, reg, imap, smtp=smtp, delivery="send")
    assert dq.send_drafts(_cfg(), db, sender, sender._box, dry_run=True)["ready"] == 2
    assert smtp.sent == [] and len(imap.boxes["[Gmail]/Drafts"]) == 2


def test_send_drafts_refuses_a_blocked_cc_and_a_new_secret(monkeypatch, fake_secret):
    db, imap, reg = _queue_two(monkeypatch)
    drafts = imap.boxes["[Gmail]/Drafts"]
    for m in drafts.values():
        if b"a@acme.dev" in m["raw"]:
            m["raw"] = _mail(to="a@acme.dev", cc="legal@blocked.dev")
        else:
            m["raw"] = _mail(to="b@beta.dev", body=f"token {fake_secret}")
    reg.blocked_set.add("legal@blocked.dev")
    smtp = FakeSMTP()
    sender = _handler(monkeypatch, reg, imap, smtp=smtp, delivery="send")
    stats = dq.send_drafts(_cfg(), db, sender, sender._box, sleep=lambda: None)
    assert stats["sent"] == 0 and stats["failed"] == 2 and smtp.sent == []
    assert len(imap.boxes["[Gmail]/Drafts"]) == 2                   # left for you to fix in Gmail


def test_send_drafts_records_what_you_did_in_gmail(monkeypatch):
    db, imap, reg = _queue_two(monkeypatch)
    drafts = imap.boxes["[Gmail]/Drafts"]
    for u in [u for u, m in drafts.items() if b"a@acme.dev" in m["raw"]]:
        imap.add("[Gmail]/Sent Mail", drafts.pop(u)["raw"])          # you sent A yourself
    for u in list(drafts):
        drafts.pop(u)                                                 # and deleted B
    smtp = FakeSMTP()
    sender = _handler(monkeypatch, reg, imap, smtp=smtp, delivery="send")
    stats = dq.send_drafts(_cfg(), db, sender, sender._box, sleep=lambda: None)
    assert stats["sent_by_you"] == 1 and stats["deleted"] == 1 and smtp.sent == []
    assert "a@acme.dev" in reg.recorded and reg.drafts.get("b@beta.dev") == "discarded"


# ── the shared duplicate guard on real MongoDB (throwaway database) ──────────
def test_registry_skips_queued_and_deleted_drafts_on_every_platform():
    import os
    import uuid

    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from engine.mail.sent_registry import SentRegistry

    uri = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")
    client: MongoClient = MongoClient(uri, serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {uri}")
    name = f"job_applier_test_{uuid.uuid4().hex[:10]}"
    try:
        queue = dq.DraftQueue(client[name])
        queue.add("Waiting@Acme.dev", "S", "linkedin", "<1>")
        queue.add("deleted@acme.dev", "S", "naukri", "<2>")
        queue.mark("deleted@acme.dev", "discarded")
        queue.add("done@acme.dev", "S", "naukri", "<3>")
        queue.mark("done@acme.dev", "sent")
        reg = SentRegistry(uri, [name])
        assert reg.draft_status("waiting@acme.dev") == "queued"
        assert reg.draft_status("deleted@acme.dev") == "discarded"
        assert reg.draft_status("done@acme.dev") is None
        queue.add("later@acme.dev", "S", "linkedin", "<4>")            # drafted by another run after loading
        assert reg.draft_status("later@acme.dev") == "queued"
        kept, skipped = reg.filter_unsent([{"email": e} for e in
                                           ("waiting@acme.dev", "deleted@acme.dev", "new@acme.dev")])
        assert [k["email"] for k in kept] == ["new@acme.dev"] and skipped == 2
        reg.close()
    finally:
        client.drop_database(name)
        client.close()


# ── settings and CLI ─────────────────────────────────────────────────────────
def test_drafts_mode_setting():
    def cfg(v):
        return SimpleNamespace(setting=lambda _k, d="": v or d)

    assert dq.drafts_mode(cfg("drafts")) and dq.drafts_mode(cfg("Gmail_Drafts"))
    assert not dq.drafts_mode(cfg("")) and not dq.drafts_mode(cfg("send"))


def test_cli_flags(monkeypatch):
    from engine import cli

    monkeypatch.setenv("EMAIL_DELIVERY", "send")          # restored after the test
    cli._apply_ai_flag(["--wellfound", "--gmail-drafts"])
    import os
    assert os.environ["EMAIL_DELIVERY"] == "drafts"
    args = cli.parse_args(["--send-drafts", "--limit", "5", "--dry-run"])
    assert args.send_drafts and args.limit == 5 and args.dry_run and not args.drafts
    assert cli.parse_args(["--draft-only"]).gmail_drafts
