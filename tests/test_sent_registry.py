"""
Duplicate-email guard: an address emailed once (by ANY platform) must never be emailed again.
Uses a throwaway database on MONGO_TEST_URI (default: local MongoDB); skipped if unreachable.
Never touches real data.
"""

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

MONGO_TEST_URI = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")


@pytest.fixture
def test_db():
    client = MongoClient(MONGO_TEST_URI, serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {MONGO_TEST_URI}")
    name = f"job_applier_test_{uuid.uuid4().hex[:10]}"
    yield client[name], name
    client.drop_database(name)
    client.close()


def _registry(name, **kw):
    from engine.mail.sent_registry import SentRegistry

    return SentRegistry(MONGO_TEST_URI, [name], **kw)


def test_sent_on_any_platform_blocks_all_platforms(test_db):
    db, name = test_db
    db["sent_emails"].insert_one({"email": "li@corp.com", "sent_at": datetime.now(UTC)})
    db["wf_sent_emails"].insert_one({"email": "WF@Startup.io ", "sent_at": datetime.now(UTC)})  # case/space
    db["naukri_sent_emails"].insert_one({"email": "hr@naukri-co.in", "sent_at": datetime.now(UTC)})
    db["rr_sent_emails"].insert_one({"email": "founder@remote.dev", "sent_at": datetime.now(UTC)})
    reg = _registry(name)
    for e in ("li@corp.com", "wf@startup.io", "HR@naukri-co.in", "founder@remote.dev"):
        assert reg.already_sent(e), e
    assert not reg.already_sent("new@company.com")
    reg.close()


def test_old_sends_are_never_repeated_by_default(test_db):
    db, name = test_db
    long_ago = datetime.now(UTC) - timedelta(days=400)
    db["wf_sent_emails"].insert_one({"email": "old@corp.com", "sent_at": long_ago})
    reg = _registry(name, recontact_days=0)
    assert reg.already_sent("old@corp.com")  # regression: cooldown expiry used to allow a re-send
    reg.close()


def test_recontact_window_is_opt_in(test_db):
    db, name = test_db
    db["sent_emails"].insert_one({"email": "old@corp.com", "sent_at": datetime.now(UTC) - timedelta(days=60)})
    db["sent_emails"].insert_one({"email": "recent@corp.com", "sent_at": datetime.now(UTC) - timedelta(days=2)})
    reg = _registry(name, recontact_days=30)
    assert not reg.already_sent("old@corp.com")
    assert reg.already_sent("recent@corp.com")
    reg.close()


def test_filter_unsent_drops_sent_and_in_batch_duplicates(test_db):
    db, name = test_db
    db["sent_emails"].insert_one({"email": "done@corp.com", "sent_at": datetime.now(UTC)})
    reg = _registry(name)
    kept, skipped = reg.filter_unsent([
        {"email": "done@corp.com"}, {"email": "new@corp.com"}, {"email": "NEW@corp.com"}, {"email": "other@corp.com"},
    ])
    assert [r["email"] for r in kept] == ["new@corp.com", "other@corp.com"]
    assert skipped == 2
    reg.close()


def test_record_is_seen_by_a_second_process(test_db):
    _db, name = test_db
    first, second = _registry(name), _registry(name)  # e.g. two profiles running in parallel
    assert not second.already_sent("fresh@corp.com")
    first.record("Fresh@Corp.com", subject="hi", source="linkedin")
    assert second.already_sent("fresh@corp.com")  # live ledger lookup
    first.close()
    second.close()


def test_repair_marks_stale_pending_leads_as_sent(test_db):
    db, name = test_db
    db["wf_sent_emails"].insert_one({"email": "a@corp.com", "sent_at": datetime.now(UTC)})
    db["wf_extracted_emails"].insert_one({"email": "a@corp.com", "status": "pending"})
    db["extracted_emails"].insert_one({"email": "a@corp.com", "status": "pending"})  # same person, other platform
    db["extracted_emails"].insert_one({"email": "b@corp.com", "status": "pending"})
    reg = _registry(name)
    assert reg.mark_extracted_as_sent() == 2
    assert db["extracted_emails"].find_one({"email": "b@corp.com"})["status"] == "pending"
    reg.close()


def test_smtp_handler_refuses_duplicates_without_connecting(test_db, monkeypatch):
    db, name = test_db
    db["sent_emails"].insert_one({"email": "done@corp.com", "sent_at": datetime.now(UTC)})
    from engine.core.config import Config
    from engine.mail.smtp_handler import SMTPHandler

    monkeypatch.setattr(Config, "MONGO_URI", MONGO_TEST_URI)
    monkeypatch.setattr(Config, "MONGO_DB", name)
    handler = SMTPHandler(source="test")

    def no_network():
        raise AssertionError("must not connect to SMTP for a duplicate")

    monkeypatch.setattr(handler, "_connect", no_network)
    result = handler.send_email("DONE@corp.com", "subject", "body")
    assert result["status"] == "skipped_duplicate"


def test_outreach_claim_is_atomic_on_real_mongodb(test_db):
    from datetime import datetime, timedelta

    from engine.research.outreach.storage import OutreachStore

    db, _name = test_db
    store = OutreachStore(db)
    store.save("acme.dev", status="drafted", email="careers@acme.dev")
    assert store.claim("acme.dev", "run-A") is True           # first run wins
    assert store.claim("acme.dev", "run-B") is False          # second run (other profile) is refused
    store.save("acme.dev", status="sent")
    assert store.claim("acme.dev", "run-C") is False          # never again once sent
    # a crashed run's claim goes stale and can be retaken
    store.save("beta.io", status="drafted")
    assert store.claim("beta.io", "run-A")
    db["company_outreach"].update_one({"domain": "beta.io"},
                                      {"$set": {"claimed_at": datetime.now(UTC) - timedelta(hours=1)}})
    assert store.claim("beta.io", "run-B") is True
    store.save("gone.io", status="bounced")
    assert store.claim("gone.io", "run-A") is False           # bounced addresses are never retried


# ── Do-not-contact list ─────────────────────────────────────
@pytest.mark.parametrize(("raw", "stored"), [
    ("Jane@Acme.dev ", "jane@acme.dev"), ("@acme.dev", "acme.dev"), ("https://www.acme.dev/about", "acme.dev"),
    ("ACME.dev", "acme.dev"), ("not a domain", ""),
])
def test_do_not_contact_entries_are_normalized(raw, stored):
    from engine.mail.sent_registry import normalize_dnc

    assert normalize_dnc(raw) == stored


def test_do_not_contact_blocks_addresses_and_whole_domains(test_db):
    _db, name = test_db
    reg = _registry(name)
    assert reg.block("Jane@Acme.dev") == "jane@acme.dev"
    assert reg.block("https://beta.io/") == "beta.io"
    assert reg.blocked("jane@acme.dev") == "jane@acme.dev"
    assert reg.blocked("bob@acme.dev") is None                          # only Jane asked
    assert reg.blocked("anyone@beta.io") == "beta.io"
    assert reg.blocked("hr@jobs.beta.io") == "beta.io"                  # subdomains of a blocked domain too
    assert reg.blocked("x@notbeta.io") is None
    kept, skipped = reg.filter_unsent([{"email": "anyone@beta.io"}, {"email": "ok@gamma.dev"}])
    assert [r["email"] for r in kept] == ["ok@gamma.dev"] and skipped == 1
    assert [d["entry"] for d in reg.blocked_entries()] == ["beta.io", "jane@acme.dev"]
    with pytest.raises(ValueError):
        reg.block("nonsense")
    # another process (e.g. a second profile) sees an entry added after it loaded
    other = _registry(name)
    reg.block("carol@delta.dev")
    assert other.blocked("carol@delta.dev") == "carol@delta.dev"
    assert reg.unblock("beta.io") is True and reg.unblock("beta.io") is False
    assert reg.blocked("anyone@beta.io") is None
    other.close()
    reg.close()


def test_smtp_handler_never_emails_do_not_contact_entries(test_db, monkeypatch):
    _db, name = test_db
    setup = _registry(name)
    setup.block("acme.dev")
    setup.close()
    from engine.core.config import Config
    from engine.mail.smtp_handler import SMTPHandler

    monkeypatch.setattr(Config, "MONGO_URI", MONGO_TEST_URI)
    monkeypatch.setattr(Config, "MONGO_DB", name)
    handler = SMTPHandler(source="test")

    def no_network():
        raise AssertionError("must not connect to SMTP for a do-not-contact address")

    monkeypatch.setattr(handler, "_connect", no_network)
    result = handler.send_email("Founder@Acme.dev", "subject", "body")
    assert result["status"] == "skipped_duplicate" and result["blocked"] is True
    assert "do-not-contact" in result["error"]
