"""
X Radar, Phase 8: hand-offs. Email drafts (drafts mode only, through the shared mailer: one address is never emailed
twice across LinkedIn / X / any profile), apply links for --apply-links, and Company Intel tags.
Made-up posts and addresses; a throwaway MongoDB for the end-to-end part; a fake Drafts folder (no mailbox).
"""

import os
import uuid
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from engine.core.config import Config
from engine.radar import handoff as ho
from personal.x.config import XConfig

GH = "https://boards.greenhouse.io/acmerobotics/jobs/4012345"


def post(pid, email=None, domain="acme-a.dev", bucket="act_now", cls="confirmed_opening", priority=80.0,
         status="public_verified", handle="acme_hiring", links=()):
    return {"post_id": pid, "post_url": f"https://x.com/{handle}/status/{pid}",
            "text": "We're hiring a Platform Engineer in Bengaluru (made up)",
            "author": {"handle": handle, "name": "Acme"},
            "analysis": {"status": "analysed", "hiring_class": cls, "job": {"title": "Platform Engineer"}},
            "extracted": {"emails": [{"email": email, "status": status}] if email else [], "links": list(links)},
            "company": {"domain": domain, "name": domain.split(".")[0].title()},
            "scores": {"priority": priority}, "bucket": bucket}


def link(url, **kw):
    return {"url": url, "host": url.split("/")[2], **kw}


# ── rules ───────────────────────────────────────────────────────


def test_bucket_order():
    assert ho.bucket_at_least("act_now", "watch") and ho.bucket_at_least("watch", "watch")
    assert not ho.bucket_at_least("archived", "watch") and not ho.bucket_at_least(None, "watch")
    assert not ho.bucket_at_least("act_now", "nonsense")
    assert ho.buckets_from("worth_a_look") == ["act_now", "worth_a_look"]


def test_email_candidates_rules():
    posts = [
        post("1", "hello@acme-a.dev", priority=90),
        post("2", "jobs@beta.dev", "beta.dev", status="public_unverified"),        # not checked → not used
        post("3", "hi@gamma.dev", "gamma.dev", cls="hiring_signal"),              # not a confirmed opening
        post("4", "hi@delta.dev", "delta.dev", bucket="worth_a_look"),            # below act_now
        post("5", "hello@acme-a.dev", "epsilon.dev", priority=70),               # same address as post 1
        post("6", "careers@acme-a.dev", priority=60),                            # same company as post 1
        post("7", None, "zeta.dev", handle="zeta_founder", priority=50),          # email only in the author's bio
        dict(post("8", "x@eta.dev", "eta.dev"), handoff={"email": {"status": "drafted"}}),   # done before
        post("9", "hi@busy.dev", "busy.dev", priority=40),                       # outreach already has it
    ]
    people = {"zeta_founder": {"emails": [{"email": "founder@zeta.dev", "status": "public_verified"}]}}
    chosen, skipped = ho.email_candidates(posts, people, "act_now", 10,
                                          lambda d: "outreach has it" if d == "busy.dev" else "")
    assert [(c["post"]["post_id"], c["email"], c["source"]) for c in chosen] == [
        ("1", "hello@acme-a.dev", "post"), ("7", "founder@zeta.dev", "author's bio")]
    assert skipped == {"no checked email in the post or bio": 2,
                       "another discovery of the same company is emailed this run": 1, "outreach has it": 1}
    assert len(ho.email_candidates(posts, people, "act_now", 1)[0]) == 1          # at most `limit`


def test_email_text_has_role_company_and_post():
    text = ho.email_post_text(post("1"))
    assert "Role: Platform Engineer" in text and "Company: Acme-A" in text and "x.com/acme_hiring/status/1" in text


def test_apply_link_records():
    p = post("1", links=[
        link(GH, checked_at="2026-12-14", state="open", job={"title": "Platform Engineer"}, fits=True),
        link("https://bit.ly/abc", resolved_url=GH),                              # the same job through a short link
        link("https://forms.gle/xyz", dead="404"),                                # dead
        link("https://acme-a.dev/about"),                                         # not an apply link
        link("https://docs.google.com/forms/d/e/1FAIpQL/viewform"),
    ])
    recs = ho.apply_link_records(p)
    assert [r["url"] for r in recs] == [GH, "https://docs.google.com/forms/d/e/1FAIpQL/viewform"]
    assert recs[0]["kind"] == "ats" and recs[0]["source"] == "x" and recs[0]["poster"] == "@acme_hiring"
    assert recs[0]["state"] == "open" and recs[0]["fits"] is True                 # the link check X Radar already did
    assert "state" not in recs[1] and recs[1]["kind"] == "form"


def test_company_tags():
    tags = ho.company_tags([post("1", bucket="watch"), post("2", bucket="act_now"), post("3", domain="")])
    assert list(tags) == ["acme-a.dev"]
    assert tags["acme-a.dev"]["discoveries"] == 2 and tags["acme-a.dev"]["best_bucket"] == "act_now"


# ── end to end ──────────────────────────────────────────────────


@pytest.fixture
def mongo(monkeypatch):
    uri = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")
    probe = MongoClient(uri, serverSelectionTimeoutMS=1500)
    try:
        probe.admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {uri}")
    finally:
        probe.close()
    name = f"job_applier_test_{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(Config, "MONGO_URI", uri)
    monkeypatch.setattr(Config, "MONGO_DB", name)
    monkeypatch.setattr(Config, "PROFILE_NAME", "me")
    monkeypatch.setattr(XConfig, "load", classmethod(lambda cls: cls))
    monkeypatch.setattr(XConfig, "MIN_BUCKET_EMAIL", "act_now")
    monkeypatch.setattr(XConfig, "MIN_BUCKET_LINKS", "watch")
    monkeypatch.setattr(XConfig, "MAX_EMAILS_PER_RUN", 5)
    client = MongoClient(uri)
    yield SimpleNamespace(uri=uri, name=name, db=client[name])
    client.drop_database(name)
    client.close()


def save(posts, people=None):
    from personal.x.database.mongo_handler import XStore
    store = XStore()
    try:
        store.save_posts(posts, "q")
        for handle, emails in (people or {}).items():
            store.save_person_contacts(handle, {"emails": emails}, None)
    finally:
        store.close()


def company_db(m):
    from engine.research.database import CompanyIntelDB
    from engine.research.outreach.storage import OutreachStore
    return CompanyIntelDB(m.uri, m.name, "company_profiles", "mongo"), OutreachStore(m.db)


def mailer(monkeypatch, m, box):
    """The real mailer and duplicate guard on the throwaway database; Drafts is a list."""
    from engine.mail.sent_registry import SentRegistry
    from engine.mail.smtp_handler import SMTPHandler

    def build(to, subject, body):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = "me@example.com", to, subject
        msg["Message-ID"] = f"<{uuid.uuid4().hex}@example.com>"
        msg.set_content(body)
        return msg

    h = SMTPHandler.__new__(SMTPHandler)
    h.registry, h._registry_error = SentRegistry(m.uri, [m.name]), ""
    h._sent_this_run, h._sent_count = set(), 0
    h.email, h.source, h.delivery = "me@example.com", "x_radar", "drafts"
    h._box = SimpleNamespace(save=box.append, close=lambda: None)
    monkeypatch.setattr(h, "_build_message", build, raising=False)
    monkeypatch.setattr(h, "_human_send_delay", lambda: None, raising=False)
    monkeypatch.setattr("engine.mail.smtp_handler.attach_signature", lambda b: b)
    return h


def write(_post):
    return "Platform Engineer role at Acme", "Hello, I saw your post on X about the Platform Engineer role."


class NoMailer:
    registry = object()

    def send_batch(self, *_a, **_k):
        raise AssertionError("must not email")


def statuses(m):
    return {d["post_id"]: ((d.get("handoff") or {}).get("email") or {}).get("status") for d in m.db.x_posts.find()}


def test_one_address_never_emailed_twice_across_linkedin_and_x(mongo, monkeypatch):
    import personal.x.main as xm
    from engine.mail.draft_queue import DraftQueue
    from engine.mail.sent_registry import SentRegistry

    reg = SentRegistry(mongo.uri, [mongo.name])
    reg.record("hr@beta.dev", "Hello", "linkedin")                     # LinkedIn emailed it last week
    reg.block("gamma.dev")                                             # asked not to be contacted
    reg.close()
    DraftQueue(mongo.db).add("jobs@delta.dev", "Hi", "linkedin", "<1@example.com>")   # waiting in your Drafts
    save([post("1", "hello@acme-a.dev", priority=90), post("2", "hr@beta.dev", "beta.dev", priority=85),
          post("3", "team@gamma.dev", "gamma.dev", priority=84), post("4", "jobs@delta.dev", "delta.dev", priority=83),
          post("5", "hello@acme-a.dev", "epsilon.dev", priority=82)])
    cdb, outreach = company_db(mongo)
    cdb.col.insert_one({"domain": "acme-a.dev", "name": "Acme A", "sources": ["ats"]})
    box: list = []
    try:
        out = xm.handoff_saved(mailer=mailer(monkeypatch, mongo, box), write=write, cdb=cdb, outreach=outreach,
                               drafts=True)
        assert len(box) == 1 and b"hello@acme-a.dev" in box[0]
        assert out["emails"]["drafted"] == 1 and out["emails"]["already"] == 3
        assert statuses(mongo) == {"1": "drafted", "2": "skipped_duplicate", "3": "skipped_duplicate",
                                   "4": "skipped_duplicate", "5": None}
        prof = cdb.col.find_one({"domain": "acme-a.dev"})
        assert prof["sources"] == ["ats", "x_radar"] and prof["x_radar"]["emailed_at"]
        assert prof["x_radar"]["discoveries"] == 1 and prof["x_radar"]["best_bucket"] == "act_now"

        # Next run: a new account posts the same address → the shared queue knows it's already drafted
        save([post("6", "hello@acme-a.dev", "zeta.dev", handle="zeta_jobs", priority=95)])
        out = xm.handoff_saved(mailer=mailer(monkeypatch, mongo, box), write=write, cdb=cdb, outreach=outreach,
                               drafts=True)
        assert len(box) == 1 and out["emails"]["drafted"] == 0
        assert statuses(mongo)["6"] == "skipped_duplicate"
        assert cdb.col.find_one({"domain": "acme-a.dev"})["x_radar"]["emailed_at"]     # kept by the re-tag
    finally:
        cdb.close()


def test_company_outreach_already_has_it(mongo):
    import personal.x.main as xm
    save([post("1", "hello@acme-a.dev")])
    cdb, outreach = company_db(mongo)
    outreach.col.insert_one({"domain": "acme-a.dev", "status": "gmail_draft"})
    try:
        out = xm.handoff_saved(mailer=NoMailer(), write=write, cdb=cdb, outreach=outreach, drafts=True)
    finally:
        cdb.close()
    assert out["emails"] == {"ready": 0, "skipped": {"Company Intel outreach already has this company": 1}}


@pytest.mark.parametrize("drafts, dry_run", [(False, False), (True, True)])
def test_no_email_unless_drafts_mode(mongo, drafts, dry_run):
    import personal.x.main as xm
    save([post("1", "hello@acme-a.dev", links=[link(GH)]), post("2", bucket="archived", links=[link(GH + "9")])])
    cdb, outreach = company_db(mongo)
    try:
        out = xm.handoff_saved(dry_run=dry_run, mailer=NoMailer(), write=write, cdb=cdb, outreach=outreach,
                               drafts=drafts)
    finally:
        cdb.close()
    assert out["emails"]["ready"] == 1 and statuses(mongo) == {"1": None, "2": None}
    assert out["links"] == {"discoveries": 1, "links": 1, "new": 1}               # archived discoveries: no links


def test_apply_links_collects_x_discoveries(mongo):
    from engine.applylinks.main import ApplyLinkStore, collect_x
    save([post("1", links=[link(GH), link("https://acme-a.dev/about")]), post("2", bucket="archived", links=[link(GH)]),
          post("3", bucket="watch", handle="other", links=[link(GH)])])
    store = ApplyLinkStore(mongo.db)
    assert collect_x(mongo.db, store, "me") == {"discoveries": 2, "links": 2, "new": 1}
    doc = store.col.find_one({"url": GH})
    assert doc["source"] == "x" and sorted(doc["post_urls"]) == ["https://x.com/acme_hiring/status/1",
                                                                 "https://x.com/other/status/3"]
    assert collect_x(mongo.db, store, "me", "act_now")["new"] == 0                # re-running adds nothing


def test_no_email_when_company_intel_cannot_be_checked(mongo, monkeypatch):
    import personal.x.main as xm

    def unreachable():
        raise ConnectionError("store unreachable")

    monkeypatch.setattr(xm, "_company_db", unreachable)
    save([post("1", "hello@acme-a.dev", links=[link(GH)])])
    out = xm.handoff_saved(mailer=NoMailer(), write=write, drafts=True)
    assert out["emails"] == {"ready": 0, "skipped": {"Company Intel's store is unavailable": 1}}
    assert out["links"]["new"] == 1                                               # the rest still runs
