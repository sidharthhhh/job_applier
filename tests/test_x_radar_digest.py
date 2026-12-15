"""
X Radar, Phase 10: the digest (sections, HTML + CSV), trends, the entity view, the export, --forget and the 30-day
text limit. Made-up posts; a throwaway MongoDB and pytest's tmp_path for the files.
"""

import csv
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from engine.core.config import Config
from engine.radar import digest as dg
from personal.x.config import XConfig

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)


def read_csv(path) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def post(pid, cls="none", types=(), wants=(), bucket="watch", days=0.1, text="We run Kubernetes and Terraform on AWS",
         handle="acme_hiring", domain="acme.dev", company="Acme", hashtags=(), priority=50.0, emails=()):
    when = NOW - timedelta(days=days)
    return {"post_id": pid, "post_url": f"https://x.com/{handle}/status/{pid}", "text": text,
            "author": {"handle": handle, "name": handle.title()}, "created_at": when.isoformat(),
            "first_seen": when.replace(tzinfo=None), "hashtags": list(hashtags), "topics": ["cloud_devops_infra"],
            "bucket": bucket, "scores": {"priority": priority, "relevance": priority},
            "analysis": {"status": "analysed", "hiring_class": cls, "post_types": list(types),
                         "wants": [{"kind": w} for w in wants], "job": {"title": "SRE", "skills": ["kubernetes"]}},
            "extracted": {"emails": [{"email": e, "status": "public_verified"} for e in emails],
                          "apply_urls": ["https://boards.greenhouse.io/acme/jobs/1"] if cls == "confirmed_opening"
                          else [], "links": [], "phones": []},
            "company": {"domain": domain, "name": company, "status": "verified"} if domain else {}}


DIGEST_POSTS = [
    post("1", "confirmed_opening", ["hiring"], bucket="act_now", priority=90, emails=["jobs@acme.dev"]),
    post("2", "collaboration_request", ["looking_for"], ["cofounder"], handle="founder_b", domain="beta.dev"),
    post("3", types=["launch"], handle="maker_c", domain="gamma.dev"),
    post("4", "hiring_signal", ["funding"], handle="ceo_d", domain="delta.dev"),
    post("5", types=["technical_problem"], handle="dev_e", domain=""),
    post("6", "collaboration_request", ["open_source_release"], ["oss_contributors"], handle="oss_f", domain=""),
    post("7", "job_seeker", ["self_promo_job_seeker"], handle="seeker_g", domain=""),
    post("8", types=["technical_problem"], days=3, handle="old_h", domain=""),             # older than a day
    post("9", "confirmed_opening", ["hiring"], bucket="archived", handle="far_i", domain=""),  # an opening, not for you
]


def test_sections():
    s = dg.build(DIGEST_POSTS, NOW, days=1)
    got = {k: [r["post_url"].rsplit("/", 1)[1] for r in v] for k, v in s.items()}
    assert got == {"act_now": ["1"], "collaborators": ["2"], "open_source": ["6"], "launches": ["3"],
                   "funding": ["4"], "problems": ["5"]}
    first = s["act_now"][0]
    assert first["emails"] == "jobs@acme.dev" and first["company"] == "Acme" and first["apply"]


def test_trends():
    posts = [post(str(i), text="Moving our agents to vLLM and Kubernetes", hashtags=["mlops"]) for i in range(3)]
    posts += [post(f"b{i}", days=10 + i, text="Kubernetes upgrade notes") for i in range(4)]
    tr = dg.trends(posts, NOW)
    by = {r["term"]: r for r in tr["rising"]}
    assert by["vllm"] == {"term": "vllm", "this_week": 3, "weekly_before": 0.0, "change": 4.0}
    assert by["#mlops"]["this_week"] == 3
    assert by["kubernetes"]["this_week"] == 3 and by["kubernetes"]["weekly_before"] == 1.0
    assert tr["rising"][0]["term"] in ("vllm", "#mlops")                  # new terms rise fastest
    assert tr["fields"][0] == {"field": "cloud_devops_infra", "this_week": 3, "weekly_before": 1.0, "change": 2.0}


def test_html_is_escaped_and_self_contained():
    evil = post("1", "confirmed_opening", ["hiring"], bucket="act_now", company="<script>alert(1)</script>",
                text='Join us <img src=x onerror="alert(1)">')
    evil["post_url"] = "javascript:alert(1)"
    page = dg.render_html(dg.build([evil], NOW), dg.trends([evil], NOW), "Digest <x>")
    assert "<script>" not in page and "onerror=\"" not in page and 'href="javascript' not in page
    assert "&lt;script&gt;" in page and "Digest &lt;x&gt;" in page
    assert "http" not in page.split("<body>")[0].replace("http-equiv", "")   # nothing loaded from outside


def test_csv_never_starts_a_formula(tmp_path):
    path = dg.write_csv(tmp_path / "x.csv", [{"a": "=HYPERLINK(1)", "b": "+1", "c": "@me", "d": "ok"}], "abcd")
    row = read_csv(path)[0]
    assert row == {"a": "'=HYPERLINK(1)", "b": "'+1", "c": "'@me", "d": "ok"}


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
    monkeypatch.setattr(XConfig, "DIGEST_DAYS", 1.0)
    monkeypatch.setattr(XConfig, "KEEP_TEXT_DAYS", 30.0)
    import personal.x.views as views
    monkeypatch.setattr(views, "_company_research", lambda domain: (None, None))
    client = MongoClient(uri)
    yield client[name]
    client.drop_database(name)
    client.close()


def save(posts):
    """Saved as a run would, with times relative to the real clock."""
    from personal.x.database.mongo_handler import XStore
    store = XStore()
    shift = datetime.now(UTC) - NOW
    try:
        store.save_posts([{k: v for k, v in p.items() if k in ("post_id", "post_url", "text", "author", "created_at",
                                                              "hashtags")} for p in posts], "q")
        for p in posts:
            store.posts.update_one({"post_id": p["post_id"]}, {"$set": {
                **{k: p[k] for k in ("analysis", "extracted", "company", "bucket", "scores", "topics")},
                "first_seen": p["first_seen"] + shift}})
        store.save_person_contacts("founder_b", {"emails": [{"email": "me@beta.dev", "status": "public_verified"}],
                                                 "phones": [{"number": "+15550100", "status": "valid"}]}, None)
    finally:
        store.close()


def test_digest_and_export_files(mongo, tmp_path):
    from personal.x import views
    save(DIGEST_POSTS)
    out = views.digest_command(tmp_path)
    assert out["counts"] == {"act_now": 1, "collaborators": 1, "open_source": 1, "launches": 1, "funding": 1,
                             "problems": 1}
    assert out["html"].name.startswith("x_radar_me_digest_") and "Open the post on X" in out["html"].read_text("utf-8")
    assert len(read_csv(out["csv"])) == 6

    files = views.export_command(tmp_path)
    rows = {k: read_csv(v) for k, v in files.items()}
    assert len(rows["discoveries"]) == len(DIGEST_POSTS)
    assert {r["email"] for r in rows["emails"]} == {"jobs@acme.dev", "me@beta.dev"}
    assert [r["phone"] for r in rows["phones"]] == ["'+15550100"]           # written safely for spreadsheets
    assert {r["handle"] for r in rows["people"]} >= {"founder_b", "acme_hiring"}


def test_entity_view(mongo):
    from personal.x import views
    from personal.x.database.mongo_handler import XStore
    save(DIGEST_POSTS)
    store = XStore()
    try:
        store.save_enrichment(DIGEST_POSTS[0], DIGEST_POSTS[0]["company"], {"text": "why", "by": "rules"}, 1)
    finally:
        store.close()
    company = views.entity_command("acme.dev")
    assert company["entity"]["key"] == "acme.dev" and [p["post_id"] for p in company["posts"]] == ["1"]
    assert [p["post_id"] for p in views.entity_command("ACME")["posts"]] == ["1"]       # by name too
    person = views.entity_command("@Founder_B")
    assert person["person"]["emails"][0]["email"] == "me@beta.dev" and [p["post_id"] for p in person["posts"]] == ["2"]
    assert views.entity_command("nobody.dev") == {}


def test_forget_deletes_and_never_saves_again(mongo):
    from personal.x import views
    from personal.x.database.mongo_handler import XStore
    save(DIGEST_POSTS)
    mongo.x_engagement.insert_many([
        {"profile": "me", "post_id": "2", "author_lc": "founder_b", "status": "posted", "post_text": "t",
         "author": {"handle": "founder_b", "name": "B"}, "comment_url": "https://x.com/me/status/9"},
        {"profile": "me", "post_id": "2b", "author_lc": "founder_b", "status": "drafted"}])
    assert views.forget_command("@Founder_B") == {"people": 1, "posts": 1, "replies": 1}
    assert mongo.x_posts.count_documents({"author.handle": "founder_b"}) == 0
    assert mongo.x_people.count_documents({"handle_lc": "founder_b"}) == 0
    kept = mongo.x_engagement.find_one({"post_id": "2"})
    assert kept["comment_url"] and "post_text" not in kept and "name" not in kept["author"]
    store = XStore()
    try:
        assert store.save_posts([{"post_id": "20", "author": {"handle": "FOUNDER_B"}, "text": "again"}], "q") == 0
        assert store.save_people([{"handle": "founder_b", "name": "B"}], "q") == 0
    finally:
        store.close()
    assert views.forget_command("") == {}


def test_old_text_is_deleted(mongo):
    import personal.x.main as xm
    save([post("1"), post("2", days=40, handle="old_one")])
    assert xm.drop_old_text() == 1
    old, new = mongo.x_posts.find_one({"post_id": "2"}), mongo.x_posts.find_one({"post_id": "1"})
    assert "text" not in old and old["text_dropped_at"] and old["extracted"] and old["scores"]
    assert new["text"]


def test_run_x_radar_routes_the_views(monkeypatch):
    import personal.x.main as xm
    from personal.x import views
    calls = []
    for name in ("digest_command", "trends_command", "entity_command", "export_command", "forget_command"):
        monkeypatch.setattr(views, name, lambda *a, n=name: calls.append((n, a)))
    base = {"preview_search": False, "status": False, "eval_analysis": False, "x_list": None, "calibrate": False,
            "reanalyse": False, "digest": False, "trends": False, "entity": None, "x_export": False, "forget": None}
    for flag, value in (("digest", True), ("trends", True), ("entity", "acme.dev"), ("x_export", True),
                        ("forget", "@x")):
        xm.run_x_radar(SimpleNamespace(**{**base, flag: value}))
    assert calls == [("digest_command", ()), ("trends_command", ()), ("entity_command", ("acme.dev",)),
                     ("export_command", ()), ("forget_command", ("@x",))]


def test_cli_flags():
    from engine import cli
    a = cli.parse_args(["--x-radar", "--entity", "acme.dev", "--export"])
    assert a.entity == "acme.dev" and a.x_export
    for flags in (["--digest"], ["--trends"], ["--export"], ["--forget", "@x"], ["--entity", "a.dev"]):
        with pytest.raises(SystemExit) as e:
            cli._route(cli.parse_args(flags))
        assert e.value.code == 2
