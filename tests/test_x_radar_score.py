"""
X Radar, Phase 7: relevance / potential scores with a reason for every point, buckets, --list and --calibrate
(👍 / 👎 refit the weights). Made-up posts; a throwaway MongoDB for the end-to-end part.
"""

import os
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from engine.core.config import Config
from engine.radar import score as sc
from personal.x.config import XConfig

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)
YOU = sc.You(skills=["kubernetes", "terraform", "python", "aws"], roles=["platform engineer", "sre", "devops"],
             max_years=3, places=["bengaluru", "karnataka", "india"], domains=["cloud_devops_infra"])


def discovery(pid="1", hiring_class="confirmed_opening", title="Platform Engineer", skills=("kubernetes", "terraform", "aws"),
              years=(2, 4), remote=True, location="", hours_old=5, role="founder", org="startup_early", apply=True,
              fit=72, verified=True, topics=("cloud_devops_infra",), text="We're hiring a Platform Engineer"):
    return {
        "post_id": pid, "post_url": f"https://x.com/acme/status/{pid}", "text": text,
        "created_at": (NOW - timedelta(hours=hours_old)).isoformat(), "topics": list(topics),
        "analysis": {"status": "analysed", "hiring_class": hiring_class, "post_types": ["hiring"],
                     "author": {"person_role": role, "org_type": org},
                     "job": {"title": title, "skills": list(skills), "min_years": years[0] if years else None,
                             "max_years": years[1] if years else None, "remote": remote, "location": location}},
        "extracted": {"apply_urls": ["https://acmerobotics.dev/careers"] if apply else [], "emails": []},
        "company": {"domain": "acmerobotics.dev", "status": "verified" if verified else "claimed",
                    "author_link": "verified" if verified else "claimed",
                    "profile": {"fit": {"score": fit, "level": "good"}, "funding": ["raised a $3M seed"]}},
    }


EMPTY = {"post_id": "e", "text": "", "analysis": {"status": "analysed", "hiring_class": "none"}}


@pytest.mark.parametrize("post", [
    discovery(), discovery(hiring_class="hiring_signal", title="", skills=(), years=None, apply=False, fit=None),
    discovery(remote=False, location="Berlin", years=(6, 8), hours_old=24 * 9, verified=False),
    EMPTY, {"post_id": "x"}, discovery(hiring_class="job_seeker", role="engineer", org="unknown"),
])
def test_every_score_has_reasons(post):
    s = sc.score_post(post, YOU, now=NOW)
    for group in ("relevance", "potential"):
        mine = [r for r in s["reasons"] if r.startswith(group + ":")]
        assert mine, group                                                  # never a bare number
        assert s[group] == min(100, sum(v for k, v in s["parts"].items() if k.startswith(group + ".")))
        for key, points in s["parts"].items():                              # every point has its reason
            if key.startswith(group + ".") and points:
                assert any(r.startswith(f"{group}: +{points} ") for r in mine), key
    mixed = round(s["relevance"] * 0.6 + s["potential"] * 0.4, 1)
    assert s["bucket"] in sc.BUCKET_NAMES and s["priority"] in (mixed, 34)


def test_a_strong_fresh_opening_is_act_now_and_noise_is_archived():
    s = sc.score_post(discovery(), YOU, now=NOW)
    assert s["parts"]["relevance.skills"] == 35 and s["parts"]["relevance.role"] == 20
    assert s["parts"]["relevance.experience"] == 15 and s["parts"]["relevance.location"] == 10
    assert s["parts"]["relevance.domain"] == 10 and s["parts"]["relevance.company_fit"] == 7
    assert s["parts"]["potential.hiring_class"] == 30 and s["parts"]["potential.route"] == 20
    assert s["parts"]["potential.freshness"] == 15 and s["parts"]["potential.decision_maker"] == 10
    assert s["parts"]["potential.stage"] == 10 and s["parts"]["potential.verification"] == 10
    assert (s["relevance"], s["potential"], s["bucket"]) == (97, 95, "act_now")
    assert "relevance: +35 skills you have: kubernetes, terraform, aws (3 of 3 asked)" in s["reasons"]
    assert sc.score_post(EMPTY, YOU, now=NOW)["bucket"] == "archived"
    seeker = sc.score_post(discovery(hiring_class="job_seeker", apply=False, role="engineer", org="unknown",
                                     verified=False, fit=None, hours_old=100), YOU, now=NOW)
    assert seeker["parts"]["potential.hiring_class"] == 0 and seeker["potential"] == 5   # only the funding mention
    assert seeker["bucket"] == "archived" and seeker["priority"] == 34
    assert any(r.startswith("priority: capped at 34 — job seeker") for r in seeker["reasons"])


def test_the_parts_say_why_not_too():
    s = sc.score_post(discovery(remote=False, location="Berlin", years=(6, 8), hours_old=50), YOU, now=NOW)
    assert "relevance: 0 asks 6-8 years, more than your 3" in s["reasons"]
    assert "relevance: 0 in Berlin, not your place" in s["reasons"]
    assert s["parts"]["potential.freshness"] == 8 and "potential: +8 posted in the last 3 days" in s["reasons"]
    local = sc.score_post(discovery(remote=False, location="Bengaluru, India"), YOU, now=NOW)
    assert local["parts"]["relevance.location"] == 10
    unstated = sc.score_post(discovery(years=None), YOU, now=NOW)
    assert unstated["parts"]["relevance.experience"] == 8 and "relevance: +8 years not stated" in unstated["reasons"]
    few = sc.score_post({**discovery(), "metrics": {"replies": 2}}, YOU, now=NOW)
    assert few["parts"]["potential.engagement"] == 5


def test_buckets_and_your_terms():
    assert [sc.bucket_of(p) for p in (75, 74.9, 55, 54.9, 35, 34.9)] == \
        ["act_now", "worth_a_look", "worth_a_look", "watch", "watch", "archived"]
    assert sc.split_terms("Kubernetes, Terraform (IaC); Python") == ["kubernetes", "terraform", "iac", "python"]
    assert sc.place_words("Bengaluru, Karnataka", "Remote") == ["bengaluru", "karnataka"]


# ── calibration ─────────────────────────────────────────────────


def rows_where_skills_decide(n=40, seed=7):
    rng = random.Random(seed)
    names = [f"{g}.{p}" for g, parts in sc.WEIGHTS.items() for p in parts]
    rows = []
    for _ in range(n):
        x = {k: rng.random() for k in names}
        rows.append((x, 1 if x["relevance.skills"] > 0.5 else 0))
    return rows


def test_calibration_moves_points_to_what_you_like():
    new = sc.fit_weights(rows_where_skills_decide())
    assert sum(new["relevance"].values()) == 100 and sum(new["potential"].values()) == 100
    assert new["relevance"]["skills"] > sc.WEIGHTS["relevance"]["skills"]
    assert new["relevance"]["role"] < sc.WEIGHTS["relevance"]["role"]
    assert all(v >= 0 for g in new.values() for v in g.values())


def test_too_few_or_one_sided_marks_change_nothing():
    rows = rows_where_skills_decide()
    assert sc.fit_weights(rows[:sc.MIN_LABELS - 1]) == sc.WEIGHTS
    assert sc.fit_weights([(x, 1) for x, _ in rows]) == sc.WEIGHTS


def test_cli_flags(monkeypatch):
    from engine import cli
    assert cli.parse_args(["--x-radar", "--list"]).x_list == "act_now"
    assert cli.parse_args(["--x-radar", "--list", "watch"]).x_list == "watch"
    assert cli.parse_args(["--x-radar", "--calibrate"]).calibrate
    for flags in (["--list"], ["--calibrate"]):
        with pytest.raises(SystemExit) as e:
            cli._route(cli.parse_args(flags))
        assert e.value.code == 2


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
    monkeypatch.setattr(Config, "is_non_interactive", classmethod(lambda cls: False))
    monkeypatch.setattr(XConfig, "load", classmethod(lambda cls: cls))
    monkeypatch.setattr(XConfig, "RESCORE_DAYS", 7.0)
    import personal.x.main as xm
    monkeypatch.setattr(xm, "_you", lambda: YOU)
    yield name
    MongoClient(uri).drop_database(name)


def save(posts):
    from personal.x.database.mongo_handler import XStore
    store = XStore()
    try:
        rows = [{k: v for k, v in p.items() if k not in ("analysis", "extracted", "company")} | {"prefilter": {"keep": True}}
                for p in posts]
        store.save_posts(rows, "q")
        for p in posts:
            store.posts.update_one({"post_id": p["post_id"]}, {"$set": {k: p[k] for k in ("analysis", "extracted",
                                                                                         "company") if k in p}})
    finally:
        store.close()


def test_score_list_and_calibrate_end_to_end(mongo, caplog):
    import logging

    import personal.x.main as xm
    from personal.x.database.mongo_handler import XStore
    good = [discovery(str(i)) for i in range(1, 9)]
    weak = [discovery(str(i), hiring_class="hiring_signal", title="Sales Lead", skills=("salesforce",), years=(7, 9),
                      remote=False, location="Berlin", apply=False, role="engineer", org="unknown", fit=10,
                      verified=False, topics=(), text="growing the sales team") for i in range(9, 17)]
    save(good + weak + [{**EMPTY, "post_id": "17"}])
    counts = xm.score_saved(now=NOW)
    assert sum(counts.values()) == 17 and counts["act_now"] == 8

    with caplog.at_level(logging.INFO):
        shown = xm.list_bucket("act_now")
    assert len(shown) == 8 and shown[0]["scores"]["priority"] >= shown[-1]["scores"]["priority"]
    assert "relevance: +35 skills you have" in caplog.text and "https://x.com/acme/status/" in caplog.text
    assert xm.list_bucket("nonsense") == []

    answers = iter(["y" if i % 2 else "n" for i in range(1, 30)])
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return next(answers)

    xm.calibrate(ask=ask, count=4)                           # 4 marks: not enough to refit yet
    store = XStore()
    try:
        assert len(store.labelled_rows()) == 4 and store.get_weights() is None
    finally:
        store.close()

    # 👍 for the good ones, 👎 for the weak ones: the weights move towards skills / role / route
    def like_good(prompt):
        post = state["posts"].pop(0)
        return "y" if int(post["post_id"]) <= 8 else "n"

    store = XStore()
    state = {"posts": store.for_calibration(20, sc.BUCKET_NAMES)}
    store.close()
    new = xm.calibrate(ask=like_good, count=20)
    store = XStore()
    try:
        assert store.get_weights() == new and len(store.labelled_rows()) >= sc.MIN_LABELS
        assert sum(new["relevance"].values()) == 100
        assert store.posts.find_one({"post_id": "1"})["feedback"]["label"] in ("up", "down")
    finally:
        store.close()


def test_calibrate_needs_a_person(mongo, monkeypatch):
    import personal.x.main as xm
    monkeypatch.setattr(Config, "is_non_interactive", classmethod(lambda cls: True))
    assert xm.calibrate(ask=lambda p: pytest.fail("must not ask")) is None
