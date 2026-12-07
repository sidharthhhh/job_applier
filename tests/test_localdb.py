"""The local file database (no MongoDB) and the --setup check."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine.research.database import CompanyIntelDB
from engine.research.localdb import LocalClient
from engine.research.setup_check import BAD, OK, WARN, run_checks

NOW = datetime(2026, 12, 20, tzinfo=UTC)


def col(tmp_path):
    return LocalClient(str(tmp_path / "t.sqlite"))["db"]["things"]


def test_upsert_set_and_set_on_insert(tmp_path):
    c = col(tmp_path)
    c.create_index([("domain", 1)], unique=True)
    c.update_one({"domain": "a.io"}, {"$set": {"n": 1, "when": NOW}, "$setOnInsert": {"first": 1}}, upsert=True)
    c.update_one({"domain": "a.io"}, {"$set": {"n": 2, "city.x": "y"}, "$setOnInsert": {"first": 2}}, upsert=True)
    doc = c.find_one({"domain": "a.io"}, {"_id": 0})
    assert doc == {"domain": "a.io", "n": 2, "when": NOW, "first": 1, "city": {"x": "y"}}
    assert c.count_documents({}) == 1
    assert c.update_one({"domain": "none"}, {"$set": {"n": 1}}).matched_count == 0


def test_query_operators_projection_and_sort(tmp_path):
    c = col(tmp_path)
    for i, (dom, n) in enumerate([("a", 3), ("b", 1), ("c", 2)]):
        c.update_one({"domain": dom}, {"$set": {"n": n, "at": NOW - timedelta(days=i), "tags": ["x", dom]}}, upsert=True)
    assert [d["domain"] for d in c.find({"n": {"$gt": 1}}).sort("n", -1)] == ["a", "c"]
    assert {d["domain"] for d in c.find({"domain": {"$in": ["a", "z"]}})} == {"a"}
    assert {d["domain"] for d in c.find({"$or": [{"n": 1}, {"domain": "c"}]})} == {"b", "c"}
    assert {d["domain"] for d in c.find({"domain": {"$nin": ["a"]}, "tags": "x"})} == {"b", "c"}
    assert {d["domain"] for d in c.find({"at": {"$gte": NOW - timedelta(days=1)}})} == {"a", "b"}
    assert set(c.find_one({"domain": "a"}, {"domain": 1, "n": 1})) == {"_id", "domain", "n"}
    assert "n" not in c.find_one({"domain": "a"}, {"n": 0})
    assert c.find_one({}, sort=[("n", 1)])["domain"] == "b"
    assert c.delete_one({"domain": "a"}) and c.count_documents({}) == 2


def test_replace_one_keeps_custom_id(tmp_path):
    c = col(tmp_path)
    c.replace_one({"_id": "u"}, {"_id": "u", "v": 1}, upsert=True)
    c.replace_one({"_id": "u"}, {"_id": "u", "v": 2}, upsert=True)
    assert c.count_documents({}) == 1 and c.find_one({"_id": "u"})["v"] == 2


def test_company_intel_db_works_without_mongodb(tmp_path):
    db = CompanyIntelDB("mongodb://127.0.0.1:1", "x", storage="local", local_path=str(tmp_path / "c.sqlite"))
    assert db.local
    db.upsert({"domain": "a.io", "relevant_jobs": [{"title": "SRE"}], "emails": [], "founders": [],
               "researched_at": datetime.now(UTC)})
    assert db.stats()["companies"] == 1 and db.stats()["with_relevant_jobs"] == 1
    assert db.recently_researched(3) == {"a.io"} and [p["domain"] for p in db.all_profiles()] == ["a.io"]
    db.record_jobs("a.io", [{"title": "SRE", "url": "u1"}], 1, now=NOW - timedelta(days=5))
    trend = db.record_jobs("a.io", [{"title": "SRE", "url": "u1"}, {"title": "Dev", "url": "u2"}], 2, now=NOW)
    assert trend["open_before"] == 1 and trend["open_now"] == 2 and trend["new_roles"] == 1
    db.close()


def test_auto_storage_falls_back_to_a_local_file(tmp_path):
    db = CompanyIntelDB("mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=200", "x", storage="auto",
                        local_path=str(tmp_path / "c.sqlite"))
    assert db.local
    db.close()


class Base:
    PROFILE_NAME = "default"
    SMTP_EMAIL = SMTP_PASSWORD = ""


class Cfg:
    CITY = ""


def test_setup_check_reports_without_printing_secrets(tmp_path):
    class Local:
        local = True

        def close(self):
            pass

    rows = run_checks(Base, Cfg, lambda: Local(), profiles_dir=str(tmp_path))
    icons = {what: icon for icon, what, _ in rows}
    assert icons["Storage: local file"] == OK and icons["Email sending is not configured"] == WARN
    assert icons["No AI provider key found"] == WARN and icons["No city set (companies from anywhere)"] == WARN
    base = type("B", (Base,), {"PROFILE_NAME": "me", "SMTP_EMAIL": "me@x.io", "SMTP_PASSWORD": "pw-" + "z" * 12})
    rows = run_checks(base, Cfg, lambda: Local(), profiles_dir=str(tmp_path))
    assert any(icon == WARN and "no profile.env" in what for icon, what, _ in rows)
    assert not any("zzzz" in str(r) or "me@x.io" in str(r) for r in rows)

    def broken():
        raise OSError("no server")
    assert any(icon == BAD and "Storage failed" in what for icon, what, _ in run_checks(Base, Cfg, broken))
