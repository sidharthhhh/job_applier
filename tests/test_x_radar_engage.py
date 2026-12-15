"""
X Radar, Phase 9: replies that add something (--x-engage). The AI's choice and reply, the quality gate (generic,
invented, salesy and off-topic replies rejected; one rewrite), the pace (never over 5 a day, 20-60 min apart),
posting confirmed or marked failed, a check page → stop + back to review. Made-up posts, a fake AI, a throwaway
MongoDB and local pages in headless Chromium (no X).
"""

import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from engine.core.config import Config
from engine.radar import engage as en
from personal.x.config import XConfig

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)
PROFILE = json.dumps(["DevOps engineer", "kubernetes, terraform, aws, python", "2 years"])
OOM = ("Our Kubernetes pods keep getting OOMKilled after we moved the ingest workers to spot nodes. "
       "Any ideas on memory limits?")
GOOD = ("Are the spot nodes smaller than the old ones? I would check whether the memory limits on the ingest "
        "workers still match the node size.")


def post(pid, text=OOM, handle="alice_builds", hours_old=3, cls="none", types=("technical_problem",), skills=()):
    return {"post_id": pid, "post_url": f"https://x.com/{handle}/status/{pid}", "text": text,
            "author": {"handle": handle, "name": handle.title()},
            "created_at": (NOW - timedelta(hours=hours_old)).isoformat(),
            "analysis": {"status": "analysed", "hiring_class": cls, "post_types": list(types),
                         "job": {"skills": list(skills)}}}


# ── choosing posts ──────────────────────────────────────────────


@pytest.mark.parametrize("p, recent, why", [
    (post("1"), set(), ""),
    (post("1", hours_old=60), set(), "older than 48 hours"),
    (post("1"), {"alice_builds"}, "you replied to this author recently"),
    (post("1", handle="me_bot"), set(), "your own post"),
    (post("1", cls="job_seeker"), set(), "a job seeker, self-promotion or a giveaway"),
    (post("1", types=("spam_or_giveaway",)), set(), "a job seeker, self-promotion or a giveaway"),
    (post("1", text="RIP to the victims of the earthquake, terrible tragedy"), set(), "politics, tragedy or a giveaway"),
    (post("1", text="Who wins the elections? Kubernetes folks only"), set(), "politics, tragedy or a giveaway"),
    ({**post("1"), "analysis": {"status": "unanalysed"}}, set(), "not analysed yet"),
])
def test_skip_reason(p, recent, why):
    assert en.skip_reason(p, recent, own_handle="@Me_Bot", now=NOW) == why


# ── the gate ────────────────────────────────────────────────────


@pytest.mark.parametrize("reply, problem", [
    ("Great post! Love this, so true.", "generic phrase"),
    ("Amazing work on the spot nodes and memory limits for ingest workers.", "opens with praise"),
    ("We fixed spot node memory limits with Karpenter on the ingest workers.", "names karpenter"),
    ("I cut OOM kills on spot nodes by 80% by raising memory limits on ingest workers.", "numbers in neither"),
    ("DM me, I can help with memory limits on spot nodes for ingest workers.", "selling"),
    ("Memory limits on spot nodes bite ingest workers every time #kubernetes", "hashtag"),
    ("@alice_builds memory limits on spot nodes bite ingest workers every time.", "@mention"),
    ("Interesting, what do you think about that approach overall?", "not specific to the post"),
    ("Check whether the memory limits on spot nodes fit: https://example.com/guide", "contains a link"),
    ("One. Two memory limits. Three spot nodes. Four ingest workers.", "more than 3 sentences"),
])
def test_gate_rejects(reply, problem):
    problems = en.comment_problems(reply, post("1"), PROFILE)
    assert any(problem in p for p in problems), problems


def test_gate_accepts_a_specific_reply_and_rejects_a_near_copy():
    assert en.comment_problems(GOOD, post("1"), PROFILE) == []
    assert en.comment_problems(GOOD.replace("old ones", "previous ones"), post("1"), PROFILE, recent=[GOOD]) == [
        "too close to one of your recent replies"]


def test_interest_only_on_a_matching_opening():
    reply = "Kubernetes and Terraform on AWS is what I work with daily; is the platform role open to someone remote?"
    text = "We're hiring a platform engineer: Kubernetes, Terraform, AWS. Apply at the link."
    opening = post("1", text=text, cls="confirmed_opening", types=("hiring",), skills=("kubernetes", "terraform"))
    assert en.comment_problems(reply, opening, PROFILE, angle="interest", your_skills=["kubernetes"]) == []
    other = post("1", text=text, cls="hiring_signal", types=("hiring",))
    assert "interest only on a confirmed opening that matches your skills" in en.comment_problems(
        reply, other, PROFILE, angle="interest", your_skills=["kubernetes"])


# ── drafting ────────────────────────────────────────────────────

TF = "Shipping our Terraform modules for multi-account AWS setups this week, looking for feedback on the state layout."
CI = "Our GitHub Actions builds take forever since we added integration tests for the ingest service."


def fake_ai(choices: dict, rewrites: dict, calls: list):
    def generate(prompt: str):
        calls.append(prompt)
        if prompt.startswith("You rewrite replies"):
            return json.dumps({"results": [{"id": k, "reply": v} for k, v in rewrites.items()]}), "fake"
        ids = re.findall(r"^id: (\S+)", prompt, re.MULTILINE)
        return json.dumps({"results": [{"id": i, **choices[i]} for i in ids if i in choices]}), "fake"
    return generate


CHOICES = {
    "p1": {"can_add": 8, "worth_knowing": 7, "angle": "question", "reply": GOOD},
    "p2": {"can_add": 7, "worth_knowing": 6, "angle": "question", "reply": "Great post! Love this."},
    "p3": {"can_add": 7, "worth_knowing": 5, "angle": "experience", "reply": "We fixed it with Karpenter at 64 nodes."},
    "p4": {"can_add": 6, "worth_knowing": 2, "angle": "question", "reply": GOOD.replace("old", "earlier")},
    "p5": {"can_add": 2, "worth_knowing": 9, "angle": "question", "reply": "Not much to add on spot nodes here."},
}
REWRITES = {"p2": "How do you split the Terraform state across the AWS accounts: one backend each, or one bucket?",
            "p3": "Karpenter with 64GB nodes solved it for us."}


def drafting_posts():
    return [post("p1"), post("p2", TF, "bob_ships"), post("p3", CI, "carol_ci"), post("p4", handle="alice_builds"),
            post("p5", OOM, "dave_dev")]


def test_draft_comments_gate_and_one_rewrite():
    calls: list = []
    recs = en.draft_comments(drafting_posts(), "profile", PROFILE, fake_ai(CHOICES, REWRITES, calls), batch=10)
    by = {r["post_id"]: r for r in recs}
    assert set(by) == {"p1", "p2", "p3"}                  # p4: same author as p1 (lower score); p5: nothing to add
    assert by["p1"]["status"] == "drafted" and not by["p1"]["rewritten"]
    assert by["p2"]["status"] == "drafted" and by["p2"]["rewritten"] and "generic phrase" in by["p2"]["first_try"][
        "problems"]
    assert by["p3"]["status"] == "skipped" and any("karpenter" in p for p in by["p3"]["problems"])
    assert len(calls) == 2                                # one choice call, one rewrite call for both


def test_ai_judge_can_say_no():
    def judge(prompt):
        return json.dumps({"results": [{"id": "p1", "ok": False, "reason": "sounds automated"}]}), "fake"

    recs = en.draft_comments([post("p1")], "profile", PROFILE, fake_ai(CHOICES, {}, []), judge=judge)
    assert recs[0]["status"] == "skipped" and recs[0]["problems"] == ["AI judge: sounds automated"]


def test_a_broken_ai_answer_drafts_nothing():
    assert en.draft_comments([post("p1")], "p", PROFILE, lambda _p: ("not json", "fake")) == []
    assert en.draft_comments([post("p1")], "p", PROFILE, lambda _p: (_ for _ in ()).throw(RuntimeError("down"))) == []


# ── pace and mode ───────────────────────────────────────────────


def test_wait_and_daily_cap():
    assert en.wait_seconds(5, 5, None, 20) is None                              # never over 5 a day
    assert en.wait_seconds(0, 5, None, 20) == 0
    assert en.wait_seconds(1, 5, NOW - timedelta(minutes=5), 20, NOW) == 15 * 60
    assert en.wait_seconds(1, 5, (NOW - timedelta(hours=2)).replace(tzinfo=None), 20, NOW) == 0
    assert all(20 * 60 <= en.next_gap(20, 60) <= 60 * 60 for _ in range(50))


def test_auto_mode_only_after_a_week_of_review():
    week_ago = NOW - timedelta(days=8)
    assert en.auto_allowed("review", week_ago, None, NOW)[0] is False
    assert en.auto_allowed("auto", None, None, NOW)[0] is False
    assert en.auto_allowed("auto", NOW - timedelta(days=2), None, NOW)[0] is False
    assert en.auto_allowed("auto", week_ago, None, NOW) == (True, "")
    ok, why = en.auto_allowed("auto", week_ago, NOW - timedelta(days=1), NOW)
    assert not ok and "back to review" in why


# ── posting in the browser (local pages) ────────────────────────

NAV = '<nav><a data-testid="AppTabBar_Home_Link" href="/home">Home</a></nav>'


def post_page(pid, notice=""):
    return (f'<html><body>{NAV}<main data-testid="primaryColumn" id="main">{notice}'
            f'<article data-testid="tweet"><div data-testid="User-Name"><a href="/alice_builds">Alice</a>'
            f'<a href="/alice_builds/status/{pid}"><time datetime="2026-12-15T09:00:00Z">3h</time></a></div>'
            f'<div data-testid="tweetText">{OOM}</div><button data-testid="reply">Reply</button></article></main>'
            """<script>
document.querySelector('[data-testid="reply"]').addEventListener('click', () => {
  document.body.insertAdjacentHTML('beforeend', '<div id="dlg" role="dialog"><div data-testid="tweetTextarea_0" ' +
    'contenteditable="true" style="min-height:40px"></div><button data-testid="tweetButton">Reply</button></div>');
  document.querySelector('[data-testid="tweetButton"]').addEventListener('click', () => {
    const t = document.querySelector('[data-testid="tweetTextarea_0"]').innerText;
    document.getElementById('dlg').remove();
    document.getElementById('main').insertAdjacentHTML('beforeend', '<article data-testid="tweet"><a ' +
      'href="/me_bot/status/777"><time>now</time></a><div data-testid="tweetText"></div></article>');
    document.querySelector('a[href="/me_bot/status/777"]').parentElement
      .querySelector('[data-testid="tweetText"]').innerText = t;
    window.__posted = t;
  });
});
</script></body></html>""")


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    pw = sync_api.sync_playwright().start()
    try:
        b = pw.chromium.launch(headless=True)
    except sync_api.Error as e:
        pw.stop()
        pytest.skip(f"Chromium is not installed: {str(e).splitlines()[0]}")
    yield b
    b.close()
    pw.stop()


@pytest.fixture
def fast(monkeypatch):
    from personal.x.scraper import commenter
    monkeypatch.setattr(commenter, "_pause", lambda *_a: None)
    monkeypatch.setattr(commenter.random, "randint", lambda _a, _b: 0)
    monkeypatch.setattr(commenter.random, "random", lambda: 1.0)
    return commenter


def test_reply_is_typed_sent_and_confirmed(browser, fast):
    context = browser.new_context()
    context.route("https://x.com/**", lambda route: route.fulfill(status=200, content_type="text/html",
                                                                  body=post_page("111")))
    page = context.new_page()
    try:
        res = fast.post_reply(page, "https://x.com/alice_builds/status/111", GOOD, own_handle="@me_bot", delay=(0, 0))
        assert res == {"status": "posted", "comment_url": "https://x.com/me_bot/status/777"}
    finally:
        context.close()


def test_limited_notice_stops(browser, fast):
    context = browser.new_context()
    notice = '<div data-testid="toast">You are over the daily limit for sending posts.</div>'
    context.route("https://x.com/**", lambda route: route.fulfill(status=200, content_type="text/html",
                                                                  body=post_page("111", notice)))
    page = context.new_page()
    try:
        with pytest.raises(fast.XReplyLimited):
            fast.post_reply(page, "https://x.com/alice_builds/status/111", GOOD, own_handle="@me_bot", delay=(0, 0))
        assert page.evaluate("window.__posted") is None
    finally:
        context.close()


def test_a_deleted_post_fails_without_typing(browser, fast):
    context = browser.new_context()
    context.route("https://x.com/**", lambda route: route.fulfill(status=200, content_type="text/html",
                                                                  body=post_page("999")))
    page = context.new_page()
    try:
        res = fast.post_reply(page, "https://x.com/alice_builds/status/111", GOOD, delay=(0, 0))
        assert res["status"] == "failed" and "not on its page" in res["error"]
    finally:
        context.close()


# ── the command end to end ──────────────────────────────────────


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
    for key, value in (("YOUR_ROLE", "DevOps engineer"), ("YOUR_SKILLS", "kubernetes, terraform, aws, python"),
                       ("YOUR_EXPERIENCE", "2 years"), ("YOUR_PROJECTS", ""), ("TARGET_ROLE_KEYWORDS", ["devops"]),
                       ("MAX_TARGET_EXPERIENCE", 3.0), ("YOUR_LOCATION", "")):
        monkeypatch.setattr(Config, key, value, raising=False)
    monkeypatch.setattr(XConfig, "load", classmethod(lambda cls: cls))
    for key, value in (("COMMENT_MODE", "review"), ("COMMENTS_PER_DAY", 5), ("COMMENT_GAP_MIN", 20.0),
                       ("COMMENT_GAP_MAX", 60.0), ("ENGAGE_MAX_AGE_HOURS", 48.0), ("ENGAGE_AUTHOR_DAYS", 30),
                       ("ENGAGE_MAX_POSTS", 40), ("ENGAGE_DRAFTS", 10), ("ENGAGE_AI_JUDGE", False), ("AI_BATCH", 10)):
        monkeypatch.setattr(XConfig, key, value)
    client = MongoClient(uri)
    yield client[name]
    client.drop_database(name)
    client.close()


def save(posts):
    from personal.x.database.mongo_handler import XStore
    store = XStore()
    try:
        now = datetime.now(UTC)
        for p in posts:                               # times relative to the real clock (the store uses it)
            hours = (NOW - datetime.fromisoformat(p["created_at"])).total_seconds() / 3600
            p["created_at"] = (now - timedelta(hours=hours)).isoformat()
        store.save_posts([{k: v for k, v in p.items() if k != "analysis"} for p in posts], "q")
        for p in posts:
            store.posts.update_one({"post_id": p["post_id"]}, {"$set": {"analysis": p["analysis"]}})
    finally:
        store.close()


def fake_browser(results: list, calls: list):
    @contextmanager
    def opener():
        def post_fn(url, text):
            calls.append((url, text))
            r = results.pop(0) if results else {"status": "posted", "comment_url": f"{url}#reply"}
            if isinstance(r, Exception):
                raise r
            return r
        yield post_fn, "@me_bot"
    return opener


def args(**kw):
    return SimpleNamespace(**{"approve": None, "reject": None, "dry_run": False, **kw})


def statuses(db):
    return {d["post_id"]: d["status"] for d in db.x_engagement.find()}


def test_draft_review_approve_post(mongo):
    from personal.x.engage import run_x_engage
    save([*drafting_posts(), post("p6", cls="job_seeker", handle="erin_seeks"), post("p7", hours_old=72, handle="old")])
    out = run_x_engage(args(), generate=fake_ai(CHOICES, REWRITES, []))
    assert out == {"drafted": 3}
    assert statuses(mongo) == {"p1": "drafted", "p2": "drafted", "p3": "skipped"}
    assert run_x_engage(args(), generate=fake_ai(CHOICES, REWRITES, [])) == {"drafted": 0}   # nothing new to draft

    waits: list = []
    calls: list = []
    out = run_x_engage(args(approve="all"), browser=fake_browser([], calls), sleep=waits.append)
    assert out["posted"] == 2 and [c[0].rsplit("/", 1)[1] for c in calls] == ["p1", "p2"]
    assert len(waits) == 1 and 20 * 60 <= waits[0] <= 60 * 60                 # 20-60 min between replies
    doc = mongo.x_engagement.find_one({"post_id": "p1"})
    assert doc["status"] == "posted" and doc["comment_url"].endswith("#reply") and doc["posted_at"]
    assert mongo.x_settings.find_one({"key": "own_handle"})["value"] == "@me_bot"

    save([post("p8", OOM.replace("ingest", "billing"), "alice_builds")])      # the same author again: not drafted
    assert run_x_engage(args(), generate=fake_ai({"p8": CHOICES["p1"]}, {}, [])) == {"drafted": 0}


def test_daily_cap_failure_and_check_page(mongo):
    from personal.x.engage import run_x_engage
    from personal.x.scraper.commenter import XReplyLimited

    XConfig.COMMENTS_PER_DAY = 1
    save(drafting_posts())
    run_x_engage(args(), generate=fake_ai(CHOICES, REWRITES, []))
    calls: list = []
    out = run_x_engage(args(approve="p1,p2"), browser=fake_browser([], calls), sleep=lambda _s: None)
    assert out["posted"] == 1 and out["waiting"] == 1 and len(calls) == 1      # never over the daily cap
    assert statuses(mongo)["p2"] == "approved"                                  # waits for the next run

    XConfig.COMMENTS_PER_DAY = 5
    mongo.x_engagement.update_many({"status": "posted"}, {"$set": {"posted_at": datetime(2026, 1, 1)}})
    blocked = XReplyLimited("X says \"you are over the\". Replies stopped and switched back to review.")
    out = run_x_engage(args(approve="all"), browser=fake_browser([blocked], []), sleep=lambda _s: None)
    assert out["failed"] == 1 and statuses(mongo)["p2"] == "failed"
    assert mongo.x_settings.find_one({"key": "forced_review"})["value"] is True

    XConfig.COMMENT_MODE = "auto"                     # a week of replies, but a check page yesterday: no auto
    save([post("p9", TF.replace("this week", "today"), "frank_ops")])
    out = run_x_engage(args(), generate=fake_ai({"p9": CHOICES["p1"] | {"reply": REWRITES["p2"]}}, {}, []),
                       browser=fake_browser([], []))
    assert out == {"drafted": 1} and statuses(mongo)["p9"] == "drafted"


def test_failed_post_is_never_retried_and_reject(mongo):
    from personal.x.engage import run_x_engage
    save(drafting_posts())
    run_x_engage(args(), generate=fake_ai(CHOICES, REWRITES, []))
    failed = {"status": "failed", "error": "sent, but the reply could not be seen afterwards: check the post on X"}
    calls: list = []
    run_x_engage(args(approve="p1"), browser=fake_browser([failed], calls), sleep=lambda _s: None)
    assert statuses(mongo)["p1"] == "failed"
    run_x_engage(args(approve="all"), browser=fake_browser([], calls), sleep=lambda _s: None)
    assert [c[0].rsplit("/", 1)[1] for c in calls] == ["p1", "p2"]            # p1 is not posted again
    save([post("p10", TF, "gina_infra")])
    reply = "Do you keep one Terraform state per AWS account, or a shared state with workspaces for the modules?"
    run_x_engage(args(), generate=fake_ai({"p10": CHOICES["p1"] | {"reply": reply}}, {}, []))
    assert run_x_engage(args(reject="all")) == {"rejected": 1} and statuses(mongo)["p10"] == "rejected"


def test_auto_mode_after_a_week(mongo):
    from personal.x.engage import run_x_engage
    mongo.x_engagement.insert_one({"profile": "me", "post_id": "old", "author_lc": "someone", "status": "posted",
                                   "text": "an old reply", "posted_at": datetime.now() - timedelta(days=9),
                                   "created_at": datetime.now() - timedelta(days=9)})
    XConfig.COMMENT_MODE = "auto"
    save([post("p1")])
    calls: list = []
    out = run_x_engage(args(), generate=fake_ai(CHOICES, {}, []), browser=fake_browser([], calls),
                       sleep=lambda _s: None)
    assert out["drafted"] == 1 and out["posted"] == 1 and len(calls) == 1
    assert mongo.x_engagement.find_one({"post_id": "p1"})["approved_by"] == "auto"


def test_dry_run_posts_nothing(mongo):
    from personal.x.engage import run_x_engage
    save([post("p1")])
    run_x_engage(args(), generate=fake_ai(CHOICES, {}, []))

    @contextmanager
    def no_browser():
        raise AssertionError("must not open the browser")
        yield

    out = run_x_engage(args(approve="all", dry_run=True), browser=no_browser)
    assert out["posted"] == 0 and statuses(mongo)["p1"] == "approved"


def test_cli_flags():
    from engine import cli
    a = cli.parse_args(["--x-engage", "--approve"])
    assert a.x_engage and a.approve == "all"
    assert cli.parse_args(["--x-engage", "--approve", "1,2"]).approve == "1,2"
    for flags in (["--approve"], ["--reject", "all"], ["--x-radar", "--x-engage"]):
        with pytest.raises(SystemExit) as e:
            cli._route(cli.parse_args(flags))
        assert e.value.code == 2
