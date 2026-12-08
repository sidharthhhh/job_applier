"""
--dedupe-posts: repeat copies of one LinkedIn post (saved again because its age label changed) are removed, the oldest
copy is kept with everything the copies knew, and the database's duplicate check recognises the post afterwards.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.linkedin.dedupe import find_copies
from engine.linkedin.incremental import content_hash

POST = "Alex Rivera\n• 2nd\nHiring for USA\n{age} •\nHiring SRE, share your CV to jobs@example.com"


def test_oldest_copy_is_kept_with_what_the_copies_knew():
    docs = [
        {"_id": 2, "post_text": POST.format(age="16m"), "content_hash": "old-b", "seen_by": ["them"],
         "search_query": "#sre #hiring", "post_url": "https://www.linkedin.com/jobs/view/1/"},
        {"_id": 1, "post_text": POST.format(age="15m"), "content_hash": "old-a", "seen_by": ["me"],
         "search_query": "", "post_url": ""},
        {"_id": 3, "post_text": POST.format(age="2h"), "content_hash": "old-c", "seen_by": ["me"]},
        {"_id": 4, "post_text": "A different post", "content_hash": content_hash("A different post")},
        {"_id": 5, "post_text": ""},
    ]
    updates, remove, with_copies = find_copies(docs)
    assert sorted(remove) == [2, 3] and with_copies == 1
    assert updates == [(1, {"content_hash": content_hash(POST.format(age="15m")), "seen_by": ["me", "them"],
                            "search_query": "#sre #hiring", "post_url": "https://www.linkedin.com/jobs/view/1/"})]


def test_nothing_to_do_on_a_clean_database():
    docs = [{"_id": i, "post_text": f"Post {i}", "content_hash": content_hash(f"Post {i}")} for i in range(3)]
    assert find_copies(docs) == ([], [], 0)


def test_only_outdated_fingerprints_are_refreshed():
    updates, remove, _ = find_copies([{"_id": 1, "post_text": "Hiring SRE", "content_hash": "250-char-era"}])
    assert remove == [] and updates == [(1, {"content_hash": content_hash("Hiring SRE")})]


def test_cli_flag():
    from engine import cli

    args = cli.parse_args(["--dedupe-posts", "--dry-run", "--profile", "x"])
    assert args.dedupe_posts and args.dry_run


def test_clean_up_on_real_mongodb(monkeypatch, tmp_path):
    """The real indexes, a dry run, the clean-up, its backup, and the duplicate check afterwards."""
    import os
    import uuid

    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    import engine.core.paths as paths
    from engine.core.config import Config
    from engine.linkedin.dedupe import run_dedupe
    from personal.linkedin.database.mongo_handler import MongoHandler, _utcnow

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
    monkeypatch.setattr(Config, "KUBERNETES_MODE", False)
    monkeypatch.setattr(Config, "load", classmethod(lambda cls, profile=None: None))
    monkeypatch.setattr(paths, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    db = MongoHandler()                                     # creates the unique indexes on link and fingerprint
    try:
        # as the old duplicate check stored them: one post three times (age label changed), each with its own hash
        for age, url, hash_ in (("15m", "", "old-a"), ("16m", "https://www.linkedin.com/jobs/view/9/", "old-b"),
                                ("2h", "", "old-c")):
            db.posts.insert_one({"post_text": POST.format(age=age), "post_url": url, "content_hash": hash_,
                                 "seen_by": ["me"], "scraped_at": _utcnow()})
        db.posts.insert_one({"post_text": "Another post, saved once", "content_hash": "old-d", "scraped_at": _utcnow()})

        dry = run_dedupe(SimpleNamespace(profile=None, dry_run=True))
        assert (dry["copies"], dry["kept"], db.posts.count_documents({})) == (2, 2, 4)      # dry run: no change

        done = run_dedupe(SimpleNamespace(profile=None, dry_run=False))
        assert (done["copies"], done["fingerprints_updated"], db.posts.count_documents({})) == (2, 2, 2)
        kept = db.posts.find_one({"post_text": POST.format(age="15m")})
        assert kept["post_url"] == "https://www.linkedin.com/jobs/view/9/" and kept["content_hash"] != "old-a"
        backup = json.loads(Path(done["backup"]).read_text(encoding="utf-8"))
        assert sorted(d["post_text"][-60:] for d in backup) == sorted(
            POST.format(age=a)[-60:] for a in ("16m", "2h"))

        # the same post found again with a newer label is now a duplicate for the database itself
        assert db.save_post({"post_text": POST.format(age="3h"), "post_url": ""}) is False
        assert db.save_post({"post_text": "Another post, saved once\n5d •"}) is False
        assert run_dedupe(SimpleNamespace(profile=None, dry_run=False))["copies"] == 0      # nothing left to do
    finally:
        db.client.drop_database(name)
        db.close()
