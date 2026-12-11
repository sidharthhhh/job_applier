"""
Parallel runs: different profiles and platforms run side by side in separate terminals.
  · one run per platform + profile (a real OS lock, checked from a second process); the second one waits
  · an address is never emailed twice by two runs at the same time (claims on a throwaway MongoDB database)
  · a job another run applied to after this run built its queue is skipped
  · each profile gets its own Remote Radar CSV
"""

import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import run_lock

ROOT = Path(__file__).resolve().parents[1]
MONGO_TEST_URI = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")
HOLD = """
import pathlib, sys, time
from engine.core.run_lock import hold_run_lock
assert hold_run_lock(sys.argv[1], sys.argv[2], wait=False)
pathlib.Path(sys.argv[3]).write_text("held")
time.sleep(float(sys.argv[4]))
"""


@pytest.fixture
def locks(monkeypatch, tmp_path):
    """Lock files in a temp folder; every lock this test takes is given back afterwards."""
    monkeypatch.setattr(run_lock, "LOCK_DIR", tmp_path / "locks")
    monkeypatch.setattr(run_lock, "WAIT_POLL_SECONDS", 0.1)
    held: dict = {}
    monkeypatch.setattr(run_lock, "_held", held)
    notes: list[str] = []
    monkeypatch.setattr(run_lock.log, "info", notes.append)
    monkeypatch.setattr(run_lock.log, "warning", notes.append)
    monkeypatch.delenv("PROFILE", raising=False)
    yield SimpleNamespace(dir=tmp_path / "locks", notes=notes, tmp=tmp_path)
    for fh in list(held.values()):
        run_lock._unlock(fh)
        fh.close()


def other_terminal(locks, platform, profile, seconds):
    """Another process (another terminal) holding the lock for `seconds`. Returns once it holds it."""
    signal = locks.tmp / f"held-{uuid.uuid4().hex[:6]}"
    env = {**os.environ, "JOB_APPLIER_LOCK_DIR": str(locks.dir), "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([sys.executable, "-c", HOLD, platform, profile, str(signal), str(seconds)], env=env)
    deadline = time.monotonic() + 30
    while not signal.exists():
        assert proc.poll() is None, "the other process could not take the lock"
        assert time.monotonic() < deadline, "the other process never took the lock"
        time.sleep(0.05)
    return proc


# ── one run per platform + profile ────────────────────────────
def test_other_profiles_and_platforms_run_side_by_side(locks):
    proc = other_terminal(locks, "naukri", "pat", 30)
    try:
        assert run_lock.hold_run_lock("naukri", "pat", wait=False) is False          # same platform + profile
        assert "already running" in locks.notes[-1] and "PID" in locks.notes[-1]
        assert run_lock.hold_run_lock("naukri", "sam", wait=False) is True           # another profile
        assert run_lock.hold_run_lock("linkedin", "pat", wait=False) is True         # another platform
        assert run_lock.hold_run_lock("linkedin", "pat", wait=False) is True         # again in the same run: free
    finally:
        proc.kill()
        proc.wait()


def test_the_second_run_waits_and_starts_by_itself(locks):
    proc = other_terminal(locks, "wellfound", "pat", 1.5)
    try:
        started = time.monotonic()
        assert run_lock.hold_run_lock("wellfound", "pat", wait=True) is True
        assert time.monotonic() - started > 0.5                                       # it waited for the other run
        assert any("starts by itself" in n for n in locks.notes) and any("starting now" in n for n in locks.notes)
    finally:
        proc.kill()
        proc.wait()


def test_a_crashed_run_leaves_no_lock_behind(locks):
    proc = other_terminal(locks, "linkedin", "pat", 30)
    proc.kill()                                                                       # closed terminal / crash
    proc.wait()
    assert run_lock.hold_run_lock("linkedin", "pat", wait=False) is True


def test_scheduled_runs_exit_instead_of_waiting(locks, monkeypatch):
    monkeypatch.setattr(run_lock, "_non_interactive", lambda: True)
    proc = other_terminal(locks, "naukri", "pat", 30)
    try:
        assert run_lock.hold_run_lock("naukri", "pat") is False                       # NON_INTERACTIVE: no waiting
    finally:
        proc.kill()
        proc.wait()


def test_the_profile_is_resolved_like_the_config(locks, monkeypatch):
    assert run_lock._key("linkedin", None) == "linkedin-default"
    assert run_lock._key("linkedin", " Pat ") == "linkedin-pat"
    monkeypatch.setenv("PROFILE", "sam")
    assert run_lock._key("remote_radar", None) == "remote_radar-sam"


@pytest.mark.parametrize("argv, locked", [(["--naukri", "--profile", "pat"], True),
                                          (["--naukri", "--profile", "pat", "--status"], False)])
def test_the_cli_takes_the_lock_before_a_run(monkeypatch, argv, locked):
    import engine.cli as cli
    import personal.naukri.main as naukri

    taken, ran = [], []
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(run_lock, "hold_run_lock", lambda platform, profile: taken.append((platform, profile)) or False)
    monkeypatch.setattr(naukri, "run_pipeline", ran.append)
    with pytest.raises(SystemExit) as end:
        cli.cli(argv)
    assert end.value.code == 0
    if locked:
        assert taken == [("naukri", "pat")] and ran == []        # held elsewhere: this run exits, nothing ran
    else:
        assert taken == [] and len(ran) == 1                       # --status is read-only: never waits


# ── emails: never sent twice by two runs at once ──────────────
@pytest.fixture
def test_db():
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    client = MongoClient(MONGO_TEST_URI, serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {MONGO_TEST_URI}")
    name = f"job_applier_test_{uuid.uuid4().hex[:10]}"
    yield client[name], name
    client.drop_database(name)
    client.close()


def registry(name):
    from engine.mail.sent_registry import SentRegistry

    return SentRegistry(MONGO_TEST_URI, [name])


def test_one_run_at_a_time_can_claim_an_address(test_db):
    db, name = test_db
    a, b = registry(name), registry(name)
    try:
        assert a.claim("HR@Acme.dev") is True
        assert b.claim("hr@acme.dev") is False                     # another run is emailing it
        assert a.claim("hr@acme.dev") is True                      # the same run again: fine
        b.release("hr@acme.dev")                                   # not b's claim: left alone
        assert b.claim("hr@acme.dev") is False
        a.release("hr@acme.dev")
        assert b.claim("hr@acme.dev") is True
        db["email_send_claims"].update_one({"_id": "hr@acme.dev"},
                                           {"$set": {"claimed_at": datetime.now(UTC) - timedelta(hours=1)}})
        assert a.claim("hr@acme.dev") is True                      # a crashed run's claim is taken over
    finally:
        a.close()
        b.close()


class FakeServer:
    sent: list = []

    def sendmail(self, frm, rcpts, data):
        FakeServer.sent.append(rcpts)

    def quit(self):
        pass


def mailer(monkeypatch, name):
    from engine.core.config import Config
    from engine.mail.smtp_handler import SMTPHandler

    monkeypatch.setattr(Config, "MONGO_URI", MONGO_TEST_URI)
    monkeypatch.setattr(Config, "MONGO_DB", name)
    handler = SMTPHandler(source="test")
    handler.delivery = "send"
    monkeypatch.setattr(handler, "_build_message", lambda *a: SimpleNamespace(as_bytes=lambda: b"x"), raising=False)
    monkeypatch.setattr(handler, "_connect", FakeServer, raising=False)
    return handler


def test_a_run_skips_an_address_another_run_is_emailing(test_db, monkeypatch):
    db, name = test_db
    FakeServer.sent = []
    other_run = registry(name)
    try:
        other_run.claim("hr@acme.dev")                                         # sending right now, elsewhere
        result = mailer(monkeypatch, name).send_email("hr@acme.dev", "Application", "Hello")
        assert result["status"] == "skipped_duplicate" and result.get("busy") and FakeServer.sent == []
        other_run.release("hr@acme.dev")
        result = mailer(monkeypatch, name).send_email("hr@acme.dev", "Application", "Hello")
        assert result["status"] == "sent" and FakeServer.sent == [["hr@acme.dev"]]
        assert db["email_send_ledger"].count_documents({"email": "hr@acme.dev"}) == 1
        assert db["email_send_claims"].count_documents({}) == 0                # given back after the send
    finally:
        other_run.close()


def test_an_address_emailed_by_another_run_just_now_is_skipped(test_db, monkeypatch):
    _db, name = test_db
    FakeServer.sent = []
    handler = mailer(monkeypatch, name)
    other_run = registry(name)
    real_claim = handler.registry.claim

    def claim_after_the_other_run_sent(email):                 # the other run sends between our check and claim
        other_run.record(email)
        return real_claim(email)

    monkeypatch.setattr(handler.registry, "claim", claim_after_the_other_run_sent)
    try:
        result = handler.send_email("cto@beta.io", "Application", "Hello")
        assert result["status"] == "skipped_duplicate" and FakeServer.sent == []
    finally:
        other_run.close()


# ── applying: a job handled by another run is skipped ─────────
def test_handled_since_sees_another_runs_application(test_db):
    from personal.wellfound.database.mongo_handler import WellfoundMongoHandler

    _db, name = test_db
    db = WellfoundMongoHandler(uri=MONGO_TEST_URI, db_name=name, jobs_col="jobs", applied_col="applied",
                               emails_col="emails", sent_col="sent")
    try:
        queued_at = datetime.now(UTC) - timedelta(seconds=5)
        assert db.handled_since("42", queued_at) is False
        db.save_application({"job_id": "42", "status": "applied"})            # the other profile's run
        assert db.handled_since("42", queued_at) is True
        assert db.handled_since("42", datetime.now(UTC) + timedelta(seconds=5)) is False
    finally:
        db.close()


def test_wellfound_skips_a_job_another_run_applied_to(monkeypatch):
    import personal.wellfound.main as wm
    from personal.wellfound.config import WellfoundConfig as C

    jobs = [{"job_id": jid, "title": "DevOps Engineer", "description": "", "min_exp": 0, "max_exp": 99,
             "remote": True, "location": "", "company": "Acme"} for jid in ("a", "b", "c")]
    applied = []

    class FakeDB:
        applied = SimpleNamespace(find=lambda *a, **k: [])
        jobs = SimpleNamespace(find=lambda *a, **k: [])

        def __init__(self, **kw):
            pass

        def clean_false_already_applied(self):
            pass

        def get_jobs_not_applied(self, *a, **k):
            return [dict(j) for j in jobs]

        def handled_since(self, job_id, since):
            return job_id == "b"                                   # the other profile's run got there first

        def stats(self):
            return dict.fromkeys(("total_jobs_scraped", "total_applied", "total_emails_found", "total_emails_sent"), 0)

        def close(self):
            pass

    closer = SimpleNamespace(close=lambda: None, stop=lambda: None)
    monkeypatch.setattr(wm, "WellfoundMongoHandler", FakeDB)
    monkeypatch.setattr(wm, "get_authenticated_browser", lambda *a, **k: (closer, closer, None, object()))
    monkeypatch.setattr(wm, "check_llm_status", dict)
    monkeypatch.setattr(wm, "auto_apply_to_job",
                        lambda page, j, *a, **k: applied.append(j["job_id"]) or {"status": "dry_run", "message": "ok"})
    monkeypatch.setattr(wm.time, "sleep", lambda s: None)
    for k, v in {"PROFILE_NAME": "test", "ROLE_SLUGS": ["devops-engineer"], "EMAIL": "me@example.com",
                 "PASSWORD": "x", "AUTO_APPLY": True, "DELAY_BETWEEN_ACTIONS": 0, "LOCATION_SLUG": "worldwide",
                 "TITLE_KEYWORDS": ["devops"], "EXCLUDE_TITLE_KEYWORDS": [], "MAX_TARGET_EXPERIENCE": 3.0,
                 "ROLE_PHRASES": ["devops engineer"], "TARGET_ROLE_KEYWORDS": ["devops"], "ANY_TECH_JOB": False,
                 "TECH_EXCEPT": [], "SORT": "relevance"}.items():
        monkeypatch.setattr(C, k, v)
    monkeypatch.setattr(C, "load", classmethod(lambda cls, profile=None: None))
    wm.run_pipeline(wm.parse_args(["--apply-only", "--dry-run", "--profile", "test"]))
    assert applied == ["a", "c"]


# ── exports ───────────────────────────────────────────────────
@pytest.mark.parametrize("profile, k8s, name", [("default", False, "remote_contract_jobs.csv"),
                                                ("pat", False, "remote_contract_jobs_pat.csv"),
                                                ("pat", True, "remote_contract_jobs_k8s_pat.csv")])
def test_each_profile_gets_its_own_remote_radar_csv(monkeypatch, profile, k8s, name):
    import engine.discovery.main as rr

    monkeypatch.setattr(rr.Config, "PROFILE_NAME", profile)
    monkeypatch.setattr(rr.Config, "KUBERNETES_MODE", k8s)
    monkeypatch.setattr(rr, "_TITLE_SUFFIX", "")
    monkeypatch.setattr(rr, "_SOURCES_SUFFIX", "")
    assert rr._export_path().name == name
