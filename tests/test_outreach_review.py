"""
Company Intel outreach: NOTHING is sent without the person's approval.
draft → review (approve / edit / reject) → send approved only. Throwaway MongoDB database; fake mailer.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from engine.research.outreach import drafts, pipeline, review, storage

URI = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")


def _body(company, greeting="Hi there,"):
    return (f"{greeting}\n\nI have been following {company} and how your platform helps small teams ship reliable "
            "software without a dedicated platform group. The focus on simple defaults stood out to me.\n\n"
            "Over the last two years I have run Kubernetes clusters on AWS and built GitHub Actions pipelines with "
            "Prometheus and Grafana monitoring, and I use AI coding assistants daily to move faster.\n\n"
            "I would love to help with your deployment reliability. I want to contribute, learn and grow with your "
            "team. Would you be open to a short chat? My resume is attached.")


COMPANIES = [{"name": n, "domain": f"{n.lower()}.dev", "email_count": 1, "jobs": [],
              "emails": [{"email": f"careers@{n.lower()}.dev", "mx_valid": True}]} for n in ("Acme", "Beta", "Gamma")]


@pytest.fixture
def env(monkeypatch):
    client = MongoClient(URI, serverSelectionTimeoutMS=1500)
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {URI}")
    name = f"job_applier_test_{uuid.uuid4().hex[:8]}"
    db = client[name]
    base = SimpleNamespace(PROFILE_NAME="sidharth", MONGO_URI=URI, MONGO_DB=name, MAX_EMAILS_PER_DAY=10,
                           ai_provider_chain=lambda: [])
    cfg = SimpleNamespace(OUTREACH_MAX_PER_RUN=10, OUTREACH_REQUIRE_RELEVANT_JOB=False, OUTREACH_RECONTACT_DAYS=0,
                          OUTREACH_TARGET="auto", OUTREACH_AI_CONCURRENCY=1, JOB_KEYWORDS=[], MAX_JOB_EXPERIENCE=3,
                          PROFILE_NAME="sidharth", OUTREACH_DELAY_MIN=30, OUTREACH_DELAY_MAX=31)
    import engine.mail.email_verifier as ev
    import engine.mail.smtp_handler as smtp

    monkeypatch.setattr(ev, "verify_email", lambda e: (True, "ok"))
    monkeypatch.setattr(pipeline, "draft_email", lambda p, r, c: ({"subject": f"Platform work at {p['name']}",
                                                           "body": drafts.finalize_body(_body(p["name"]))}, []))
    import engine.ai.spam_check as spam
    monkeypatch.setattr(spam, "check_spam_score", lambda t: {})

    class NeverSend:
        def __init__(self, *a, **k):
            raise AssertionError("drafting / reviewing must never create a mailer")

    monkeypatch.setattr(smtp, "SMTPHandler", NeverSend)
    yield SimpleNamespace(db=db, base=base, cfg=cfg, store=storage.OutreachStore(db), smtp=smtp)
    client.drop_database(name)
    client.close()


def run(env, tmp_path, **kw):
    return pipeline.run_outreach(env.cfg, env.base, env.db, [dict(c) for c in COMPANIES], dry_run=False, limit=None,
                          redraft=False, export_dir=tmp_path, **kw)


def test_outreach_without_flags_only_drafts(env, tmp_path):
    res = run(env, tmp_path)                                   # no --dry-run: still never sends
    assert res["drafted"] == 3 and res["sent"] == 0
    assert {d["status"] for d in env.db["company_outreach"].find()} == {"drafted"}
    assert all(d["greeting_name"] == "" for d in env.db["company_outreach"].find())
    again = run(env, tmp_path)                                 # waiting drafts are not re-drafted
    assert again.get("planned") == 0
    assert "draft waiting for your review (--review)" in again["skipped"]


def test_review_approve_edit_reject(env, tmp_path):
    run(env, tmp_path)
    answers = iter(["a", "e", "a", "r"])
    edited = ("Better subject for Beta", _body("Beta").replace("short chat", "15-minute call"))
    stats = review.review_drafts(env.store, {c["domain"]: c for c in COMPANIES}, env.base, tmp_path,
                            input_fn=lambda _: next(answers), edit_fn=lambda s, b: edited,
                            spam_check=lambda t: {})
    assert stats["approved"] == 2 and stats["rejected"] == 1 and stats["edited"] == 1
    docs = {d["domain"]: d for d in env.db["company_outreach"].find()}
    assert docs["acme.dev"]["status"] == "approved" and docs["acme.dev"]["approved_hash"]
    assert docs["beta.dev"]["subject"] == "Better subject for Beta" and docs["beta.dev"]["edited_by_you"]
    assert "won't follow up" in docs["beta.dev"]["body"]            # opt-out line kept after editing
    assert docs["gamma.dev"]["status"] == "rejected"
    assert run(env, tmp_path)["skipped"].get("rejected by you") == 1   # rejected ones are not re-drafted


def test_a_draft_that_fails_the_checks_cannot_be_approved(env, tmp_path):
    run(env, tmp_path)
    env.db["company_outreach"].update_one({"domain": "acme.dev"},
                                          {"$set": {"body": "Call me on +91 98765 43210 " + _body("Acme")}})
    answers = iter(["a", "s", "q"])
    stats = review.review_drafts(env.store, {}, env.base, tmp_path, input_fn=lambda _: next(answers),
                            spam_check=lambda t: {})
    assert stats["approved"] == 0
    assert env.db["company_outreach"].find_one({"domain": "acme.dev"})["status"] == "drafted"


def _approve_all(env, tmp_path):
    run(env, tmp_path)
    answers = iter(["a", "a", "a"])
    review.review_drafts(env.store, {}, env.base, tmp_path, input_fn=lambda _: next(answers), spam_check=lambda t: {})


def test_only_unchanged_fresh_approvals_are_sendable(env, tmp_path):
    _approve_all(env, tmp_path)
    col = env.db["company_outreach"]
    col.update_one({"domain": "beta.dev"}, {"$set": {"body": col.find_one({"domain": "beta.dev"})["body"] + " P.S. hi"}})
    col.update_one({"domain": "gamma.dev"},
                   {"$set": {"approved_at": datetime.now(timezone.utc) - timedelta(days=30)}})
    ready, skipped = review.approved_items(env.store, {}, env.base, spam_check=lambda t: {})
    assert [it["recipient"]["email"] for it in ready] == ["careers@acme.dev"]
    assert skipped == {"changed after approval → review again": 1, "approval older than 14 days → review again": 1}
    assert col.find_one({"domain": "beta.dev"})["status"] == "drafted"      # back in the review queue


def test_send_sends_only_approved_drafts(env, tmp_path, monkeypatch):
    run(env, tmp_path)
    answers = iter(["a", "s", "r"])                     # approve Acme, skip Beta, reject Gamma
    review.review_drafts(env.store, {}, env.base, tmp_path, input_fn=lambda _: next(answers), spam_check=lambda t: {})
    sent = []

    class FakeMailer:
        registry = object()

        def __init__(self, *a, **k):
            pass

        def test_connection(self):
            return True

        def send_email(self, to, subject, body):
            sent.append(to)
            return {"status": "sent"}

    monkeypatch.setattr(env.smtp, "SMTPHandler", FakeMailer)
    res = run(env, tmp_path, send=True)
    assert sent == ["careers@acme.dev"] and res["sent"] == 1
    statuses = {d["domain"]: d["status"] for d in env.db["company_outreach"].find()}
    assert statuses == {"acme.dev": "sent", "beta.dev": "drafted", "gamma.dev": "rejected"}
    assert run(env, tmp_path, send=True)["sent"] == 0             # never twice


def test_send_dry_run_lists_without_sending(env, tmp_path):
    _approve_all(env, tmp_path)
    res = pipeline.run_outreach(env.cfg, env.base, env.db, [dict(c) for c in COMPANIES], dry_run=True, limit=None,
                         redraft=False, export_dir=tmp_path, send=True)
    assert res["approved"] == 3 and res["sent"] == 0              # NeverSend mailer was not touched


def test_other_tracks_pending_draft_is_never_overwritten(env, tmp_path):
    run(env, tmp_path)                                         # profile "sidharth" drafts all three
    env.base.PROFILE_NAME = "sidharth_fullstack"               # the other track, same database
    env.cfg.PROFILE_NAME = "sidharth_fullstack"
    res = run(env, tmp_path)
    assert res.get("planned") == 0
    assert res["skipped"] == {"drafted by your other profile, waiting for its review": 3}
    assert {d["candidate_profile"] for d in env.db["company_outreach"].find()} == {"sidharth"}


@pytest.mark.parametrize("editor, expected", [
    ("code", ["code", "--wait"]), ("code --wait", ["code", "--wait"]), ("subl", ["subl", "-w"]),
    ("notepad", ["notepad"]), ("nano", ["nano"]),
])
def test_gui_editors_are_told_to_wait(monkeypatch, editor, expected):
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", editor)
    assert review.default_editor() == expected


def test_review_or_send_flags_never_start_a_research_run(monkeypatch):
    import engine.research.main as cim

    seen = {}

    class StopHere(Exception):
        pass

    def fake_db(*a, **k):
        raise StopHere

    monkeypatch.setattr(cim, "CompanyIntelDB", fake_db)
    for flag in ("review", "send"):
        args = SimpleNamespace(profile=None, outreach=False, **{flag: True})
        with pytest.raises(SystemExit):              # stops at the (faked) database step
            cim.run_pipeline(args)
        seen[flag] = args.outreach
    assert seen == {"review": True, "send": True}              # treated as outreach, not a research run
