"""Fit score: how well a researched company matches you, with reasons (engine/research/fit.py)."""

from __future__ import annotations

from engine.research.fit import GOOD, STRONG, assess, sort_key


class Cfg:
    CANDIDATE_SKILLS = "Kubernetes, Terraform, Python (FastAPI), C++"
    COMPANY_KEYWORDS = ["devops", "fintech"]


def company(**kw) -> dict:
    return {"name": "Acme", "relevant_jobs": [], "emails": [], "founders": [], **kw}


def test_a_company_with_nothing_scores_zero():
    out = assess(company(), Cfg)
    assert out == {"score": 0, "level": "weak", "reasons": []}


def test_strong_fit_has_reasons_for_every_point():
    p = company(relevant_jobs=[{"title": "DevOps Engineer"}, {"title": "SRE"}],
                description="We run Kubernetes and Terraform for fintech teams",
                emails=[{"email": "jobs@acme.io", "type": "role"}], founders=[{"name": "A"}],
                job_trend={"open_now": 8, "open_before": 5}, yc={"team_size": 30},
                city_matches={"bengaluru": {"match": "yes", "evidence": "based in Bengaluru (yc)", "city": "Bengaluru"}})
    out = assess(p, Cfg, "bengaluru")
    assert out["level"] == "strong" and out["score"] >= STRONG
    text = " | ".join(out["reasons"])
    for part in ("2 open roles match your titles (DevOps Engineer, SRE)", "kubernetes, terraform", "devops, fintech",
                 "based in Bengaluru (yc)", "public email, 1 founder(s) named", "5 → 8", "team of 30"):
        assert part in text, part


def test_skills_match_whole_words_only_and_handle_symbols():
    cfg = type("C", (Cfg,), {"CANDIDATE_SKILLS": "Go, C++, R"})
    assert assess(company(description="We use Django and gopher tools"), cfg)["reasons"] == []
    assert "go" in assess(company(description="Backend in Go"), cfg)["reasons"][0]
    assert "c++" in assess(company(description="Low-latency C++ engine"), cfg)["reasons"][0]


def test_city_only_counts_when_asked_for_and_likely_is_worth_less():
    p = company(city_matches={"pune": {"match": "likely", "city": "Pune"}})
    assert assess(p, Cfg)["score"] == 0
    assert 0 < assess(p, Cfg, "pune")["score"] < assess(
        company(city_matches={"pune": {"match": "yes", "city": "Pune"}}), Cfg, "pune")["score"]


def test_levels_and_score_cap():
    assert assess(company(relevant_jobs=[{"title": "SRE"}], emails=[{"type": "role"}]), Cfg)["level"] == "good"
    assert GOOD <= assess(company(relevant_jobs=[{"title": "SRE"}], emails=[{"type": "role"}]), Cfg)["score"] < STRONG
    big = company(relevant_jobs=[{"title": "x"}] * 5, description="kubernetes terraform python fastapi c++ devops fintech",
                  emails=[{"type": "founder"}], founders=[{}], job_trend={"open_now": 9, "open_before": 1},
                  yc={"team_size": 20})
    assert assess(big, Cfg)["score"] <= 100


def test_sort_key_puts_best_fit_first_then_roles_then_emails():
    a = {"fit": {"score": 50}, "relevant_jobs": [1], "emails": []}
    b = {"fit": {"score": 80}, "relevant_jobs": [], "emails": []}
    c = {"fit": {"score": 50}, "relevant_jobs": [1, 2], "emails": []}
    assert sorted([a, b, c], key=sort_key) == [b, c, a]
