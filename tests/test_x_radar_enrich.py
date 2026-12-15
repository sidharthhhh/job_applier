"""
X Radar, Phase 6: the company behind a discovery (researched once, shared with Company Intel's cache) and why it
matters. Made-up posts, companies and domains; the research is a fake that counts its calls, the AI is a fake.
"""

import json
import os
import uuid
from datetime import UTC, datetime

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from engine.core.config import Config
from engine.radar import enrich as en
from personal.x.config import XConfig


def post(pid, handle="acme_hiring", company="Acme Robotics", domain="", links=(), hiring_class="confirmed_opening",
         title="Platform Engineer", skills=("kubernetes", "terraform", "go"), bio=""):
    return {"post_id": pid, "text": "We're hiring", "author": {"handle": handle, "bio": bio},
            "created_at": datetime(2026, 12, 14, 10),
            "analysis": {"status": "analysed", "hiring_class": hiring_class,
                         "author": {"person_role": "recruiter", "company_name": company, "company_domain": domain},
                         "job": {"title": title, "skills": list(skills), "employment_type": "full_time",
                                 "remote": True, "min_years": 2, "max_years": 4},
                         "wants": [{"kind": "employee"}]},
            "extracted": {"links": [dict(lk) for lk in links], "apply_urls": [], "emails": [], "phones": []}}


def link(url, kind, dead=False, resolved=None, resolved_kind=None):
    rec = {"url": url, "kind": kind, "dead": dead}
    if resolved:
        rec.update(resolved_url=resolved, resolved_kind=resolved_kind)
    return rec


# ── which company ───────────────────────────────────────────────


def test_the_company_comes_only_from_what_was_shown():
    assert en.company_candidate(post("1", domain="acmerobotics.dev")) == \
        {"domain": "acmerobotics.dev", "name": "Acme Robotics", "source": "post"}
    careers = post("2", links=[link("https://t.co/x", "short", resolved="https://careers.acmerobotics.dev/jobs/1",
                                    resolved_kind="careers")])
    assert en.company_candidate(careers)["domain"] == "acmerobotics.dev"            # the subdomain's company
    news = post("3", links=[link("https://techcrunch.com/2026/acme-raises", "company"),
                            link("https://linktr.ee/acme", "company"),
                            link("https://boards.greenhouse.io/acme/jobs/1", "ats")])
    assert en.company_candidate(news) is None                       # news, link-in-bio and job boards are not it
    blog = post("4", links=[link("https://someblog.dev/post", "company")])
    assert en.company_candidate(blog) is None                       # a link whose name doesn't match
    named = post("5", company="Acme Robotics", links=[link("https://acmerobotics.dev/about", "company")])
    assert en.company_candidate(named)["source"] == "post link"
    dead = post("6", links=[link("https://acmerobotics.dev/careers", "careers", dead=True)])
    assert en.company_candidate(dead) is None
    assert en.company_candidate(post("7", company="", domain="")) is None


def test_the_author_s_website_counts_only_when_it_matches():
    site = {"website": {"url": "https://t.co/s", "resolved": "https://www.acmerobotics.dev"}, "bio": ""}
    assert en.company_candidate(post("1"), site)["source"] == "author's website"       # name matches the domain
    personal = {"website": {"resolved": "https://janedoe.dev"}, "bio": "Engineer. Opinions mine."}
    assert en.company_candidate(post("2"), personal) is None                           # a personal site
    assert en.company_candidate(post("3", company=""), {"website": {"resolved": "https://nimbus.io"},
                                                        "bio": "Founder @ nimbus.io"})["domain"] == "nimbus.io"


# ── researched once ─────────────────────────────────────────────


class FakeDB:
    """CompanyIntelDB's surface used here: recently_researched, col.find_one, upsert."""

    def __init__(self, profiles=None):
        self.profiles = {p["domain"]: p for p in profiles or []}
        self.col = self

    def recently_researched(self, days):
        return set(self.profiles)

    def find_one(self, flt, proj=None):
        return self.profiles.get(flt["domain"])

    def upsert(self, profile):
        self.profiles[profile["domain"]] = profile


def counting_research(calls, fail=()):
    def research(company):
        calls.append(company["domain"])
        if company["domain"] in fail:
            raise RuntimeError("site down")
        return {"domain": company["domain"], "name": company["name"] or "Acme Robotics",
                "website": f"https://{company['domain']}", "description": "Robots for warehouses",
                "company": {"team_size": 40, "tagline": "Acme Robotics builds warehouse robots"},
                "jobs": [{"title": "Platform Engineer"}, {"title": "Sales"}],
                "relevant_jobs": [{"title": "Platform Engineer"}], "errors": [],
                "socials": {"x": "https://x.com/acme_hiring"},
                "fit": {"score": 70, "level": "good", "reasons": ["1 open role matches your titles"]},
                "researched_at": datetime.now(UTC)}
    return research


def test_a_company_seen_five_times_is_researched_once():
    calls = []
    cr = en.CompanyResearch(FakeDB(), counting_research(calls), days=30, budget=10)
    for _ in range(5):
        assert cr.get("acmerobotics.dev", "Acme Robotics")["name"] == "Acme Robotics"
    assert calls == ["acmerobotics.dev"] and cr.how["acmerobotics.dev"] == "researched"
    again = en.CompanyResearch(cr.db, counting_research(calls), days=30, budget=10)     # the next run
    assert again.get("acmerobotics.dev")["name"] == "Acme Robotics" and again.how["acmerobotics.dev"] == "cached"
    assert calls == ["acmerobotics.dev"]


def test_the_research_budget_and_failures():
    calls = []
    cr = en.CompanyResearch(FakeDB(), counting_research(calls, fail={"down.dev"}), days=30, budget=2)
    assert cr.get("down.dev") is None and cr.how["down.dev"].startswith("failed")
    assert cr.get("one.dev") is not None
    assert cr.get("two.dev") is None and cr.how["two.dev"] == "later"            # over the budget: next run
    assert calls == ["down.dev", "one.dev"]


def test_company_and_author_status():
    profile = counting_research([])({"domain": "acmerobotics.dev", "name": "Acme Robotics"})
    cand = {"domain": "acmerobotics.dev", "name": "Acme Robotics", "source": "post"}
    st = en.company_status(cand, profile, post("1"), None)
    assert st == {"status": "verified", "author_link": "verified"}           # the site links @acme_hiring
    other = en.company_status(cand, {**profile, "socials": {}}, post("2", handle="jane"), {"bio": "Engineer"})
    assert other == {"status": "verified", "author_link": "claimed"}
    bio = en.company_status(cand, {**profile, "socials": {}}, post("3", handle="jane"), {"bio": "SRE @ Acme Robotics"})
    assert bio["author_link"] == "verified"
    down = en.company_status(cand, {**profile, "errors": ["website unreachable or disallowed by robots.txt"]},
                             post("4"), None)
    assert down["status"] == "claimed"
    assert en.company_status(cand, None, post("5", handle="jane"), None) == {"status": "claimed",
                                                                          "author_link": "claimed"}


# ── why it matters ──────────────────────────────────────────────


def test_facts_and_the_sentence_written_by_code():
    company = en.company_summary(counting_research([])({"domain": "acmerobotics.dev", "name": "Acme Robotics"}))
    p = post("1")
    p["extracted"]["emails"] = [{"email": "jobs@acmerobotics.dev", "status": "public_verified"}]
    facts = en.facts_for(p, company, "Kubernetes, Terraform, Python")
    assert facts["your_matching_skills"] == ["kubernetes", "terraform"] and facts["team_size"] == 40
    assert facts["remote"] is True and facts["ways_to_apply"] == 1
    assert "@" not in json.dumps(facts, default=str)                      # no contact details in the facts
    text = en.why_from_facts(facts)
    assert text.startswith("Acme Robotics is hiring Platform Engineer (full-time)")
    assert "kubernetes, terraform" in text and "remote" in text and "team of 40" in text


def fake_ai(answers):
    def generate(prompt):
        ids = [line.split("id: ", 1)[1].strip() for line in prompt.splitlines() if line.startswith("id: ")]
        return json.dumps({"results": [{"id": i, "why": answers.get(i, "")} for i in ids]}), "fake"
    return generate


def test_the_ai_sentence_is_used_only_when_it_sticks_to_the_facts():
    facts = en.facts_for(post("1"), {"name": "Acme Robotics", "team_size": 40}, "kubernetes")
    items = [("1", facts), ("2", facts), ("3", facts), ("4", facts)]
    out = en.write_why(items, "role: sre", fake_ai({
        "1": "Acme Robotics, a team of 40, wants a remote Platform Engineer and you know kubernetes.",
        "2": "Acme Robotics raised $25M and is hiring a Platform Engineer for you.",     # 25 is not in the facts
        "3": "Apply at https://acmerobotics.dev/jobs today, it fits your kubernetes skills.",
        "4": "ok"}))
    assert out["1"]["by"] == "ai" and "team of 40" in out["1"]["text"]
    assert out["2"]["by"] == "rules" and "25" in out["2"]["note"]
    assert out["3"]["by"] == "rules" and "link" in out["3"]["note"]
    assert out["4"]["by"] == "rules"
    assert en.write_why(items[:1], "p", None)["1"]["by"] == "rules"                    # no AI asked

    def broken(prompt):
        raise RuntimeError("provider down")
    assert en.write_why(items[:1], "p", broken)["1"]["by"] == "rules"


# ── end to end on a throwaway MongoDB (Company Intel's store too) ──────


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
    monkeypatch.setattr(Config, "YOUR_SKILLS", "Kubernetes, Terraform", raising=False)
    monkeypatch.setattr(XConfig, "load", classmethod(lambda cls: cls))
    for k, v in {"MAX_ENRICH": 50, "MAX_COMPANIES": 10, "RESEARCH_DAYS": 30, "WHY_AI": True, "AI_BATCH": 10}.items():
        monkeypatch.setattr(XConfig, k, v)
    yield uri, name
    MongoClient(uri).drop_database(name)


def saved(store, posts):
    rows = []
    for p in posts:
        rows.append({k: v for k, v in p.items() if k not in ("analysis", "extracted")} | {"prefilter": {"keep": True}})
    store.save_posts(rows, "q")
    store.save_analyses({p["post_id"]: p["analysis"] for p in posts})
    for p in posts:
        store.save_extracted(p, p["extracted"])


def test_enrich_saved_end_to_end(mongo):
    import personal.x.main as xm
    from engine.research.database import CompanyIntelDB
    from personal.x.database.mongo_handler import XStore

    uri, name = mongo
    store = XStore()
    saved(store, [post(str(i), handle=f"person{i}", domain="acmerobotics.dev") for i in range(1, 6)]
          + [post("6", company="", handle="someone"), post("7", hiring_class="discussion"),
             post("8", hiring_class="job_seeker")])
    store.close()

    calls, prompts = [], []

    def ai(prompt):
        prompts.append(prompt)
        return fake_ai({"1": "Acme Robotics wants a remote Platform Engineer and you know kubernetes."})(prompt)

    db = CompanyIntelDB(uri, name, "company_profiles", storage="mongo")
    try:
        counts = xm.enrich_saved(research=counting_research(calls), generate=ai, db=db)
        assert calls == ["acmerobotics.dev"]                              # five posts, one research
        assert counts == {"discoveries": 6, "with_company": 5, "researched": 1, "cached": 0, "why_ai": 1}
        assert len(prompts) == 1 and en.UNTRUSTED_NOTE in prompts[0] and "<facts>" in prompts[0]

        store = XStore()
        one = store.posts.find_one({"post_id": "1"})
        assert one["company"]["domain"] == "acmerobotics.dev" and one["company"]["status"] == "verified"
        assert one["company"]["profile"]["matching_roles"] == ["Platform Engineer"]
        assert one["why_it_matters"]["by"] == "ai"
        assert store.posts.find_one({"post_id": "2"})["why_it_matters"]["by"] == "rules"
        assert store.posts.find_one({"post_id": "6"})["company"]["status"] == "unknown"
        assert "company" not in store.posts.find_one({"post_id": "7"})          # not an opening / signal / collab
        acme = store.entities.find_one({"kind": "company", "key": "acmerobotics.dev"})
        assert sorted(acme["post_ids"]) == ["1", "2", "3", "4", "5"] and len(acme["handles"]) == 5
        assert store.enrichment_counts()["companies"] == 1
        assert db.col.count_documents({"domain": "acmerobotics.dev"}) == 1     # in Company Intel's store
        store.close()

        assert xm.enrich_saved(research=counting_research(calls), generate=ai, db=db) == {}  # nothing new

        store = XStore()                                                       # a new post the next run
        saved(store, [post("9", handle="person9", domain="acmerobotics.dev")])
        store.close()
        counts = xm.enrich_saved(research=counting_research(calls), generate=None, db=db)
        assert counts["cached"] == 1 and counts["researched"] == 0 and calls == ["acmerobotics.dev"]
    finally:
        db.close()


def test_over_the_budget_waits_for_the_next_run(mongo, monkeypatch):
    import personal.x.main as xm
    from personal.x.database.mongo_handler import XStore
    monkeypatch.setattr(XConfig, "MAX_COMPANIES", 1)
    store = XStore()
    saved(store, [post("1", domain="acmerobotics.dev"), post("2", company="Nimbus", domain="nimbus.io")])
    store.close()
    calls: list = []
    counts = xm.enrich_saved(research=counting_research(calls), generate=None, db=FakeDB())
    assert counts["discoveries"] == 1 and len(calls) == 1
    store = XStore()
    try:
        assert len(store.posts_to_enrich(10, en.VERSION, en.PRIORITY_CLASSES)) == 1        # the other one: next run
    finally:
        store.close()
