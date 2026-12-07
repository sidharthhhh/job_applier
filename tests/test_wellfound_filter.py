"""
Wellfound: only YOUR roles are scraped/applied — decided by job title, not description keywords, and only from
the person's own search settings. Nothing about any field (DevOps, support, analytics…) is built in.
"""

import pytest

from personal.wellfound.role_filter import (
    is_desired_job,
    is_tech_title,
    post_kinds,
    role_match,
    searched_roles,
    title_keywords_from_slugs,
    title_roles,
)

DEVOPS = ["devops", "sre", "site reliability", "platform engineer", "cloud engineer", "cloud infrastructure",
          "infrastructure engineer", "kubernetes", "mlops", "release engineer"]


def ok(title, keywords=DEVOPS, **kw):
    job = {"title": title, "min_exp": kw.pop("min_exp", 0), "location": kw.pop("location", ""), "remote": kw.pop("remote", True),
           "job_type": kw.pop("job_type", "full-time"), "compensation": kw.pop("pay", "$90k – $120k"),
           "description": kw.pop("description", "")}
    return is_desired_job(job, title_keywords=keywords, exclude=kw.pop("exclude", ["director", "vp"]),
                          max_experience=kw.pop("max_experience", 3), remote_only=kw.pop("remote_only", False),
                          search_terms=kw.pop("search", None), any_tech=kw.pop("any_tech", False),
                          allow=kw.pop("allow", None))[0]


@pytest.mark.parametrize("title", [
    "DevOps Engineer", "Junior DevOps Engineer", "DevOps Engineer II", "Site Reliability Engineer - APAC",
    "Cloud Infrastructure Engineer", "Platform Engineer", "MLOps / DevOps Engineer – AI Infrastructure",
    "Associate DevOps Engineer", "DevOps/SRE Engineer",
])
def test_devops_roles_are_desired(title):
    assert ok(title)


@pytest.mark.parametrize("title", [
    # regressions: these passed the old description-keyword filter
    "Team Leader, Customer Support", "Director of Strategic Accounts (U.S. Mid-Atlantic Education)",
    "Sr. Solutions Architect, Enterprise West (Presales)", "Head of Platform & Infrastructure Engineering",
    "Machine Learning Engineer, Global Public Sector", "Data Engineer II", "Staff Software Engineer",
    "Senior DevOps Engineer", "Lead Site Reliability Engineer", "DevOps Recruiter", "Cloud Infrastructure Evangelist",
    "Product Designer", "AI Field Engineer – Enterprise",
])
def test_unwanted_roles_are_rejected(title):
    assert not ok(title)


def test_whole_words_only():
    assert not ok("Maintenance Technician", keywords=["ai"])        # "ai" inside "maintenance"
    assert not ok("Rapid Prototyper", keywords=["api"])            # "api" inside "rapid"
    assert ok("API Engineer", keywords=["api"])


def test_experience_and_remote_rules():
    assert not ok("DevOps Engineer", min_exp=5)
    assert ok("DevOps Engineer", min_exp=5, max_experience=6)
    assert ok("Senior DevOps Engineer", max_experience=6)          # seniority allowed when you target more years
    assert not ok("DevOps Engineer", remote=False, location="Berlin", remote_only=True)
    assert ok("DevOps Engineer", remote=False, location="Remote (EU)", remote_only=True)


def test_exclusions_come_from_the_profile():
    assert ok("DevOps Engineer, Payments")
    assert not ok("DevOps Engineer, Payments", exclude=["payments"])
    assert not ok("Junior DevOps Engineer (Payments)", exclude=["payments"])   # "junior" never overrides yours


def test_title_keywords_derived_from_role_slugs():
    assert title_keywords_from_slugs(["devops-engineer", "site-reliability-engineer", "software-engineer",
                                      "backend-engineer", "python-developer", "ai-engineer"]) == [
        "devops", "site reliability", "software engineer", "backend", "python", "ai engineer"]


def test_pipeline_uses_title_filter(monkeypatch):
    import personal.wellfound.main as wm
    from personal.wellfound.config import WellfoundConfig as C

    monkeypatch.setattr(C, "TITLE_KEYWORDS", [])
    monkeypatch.setattr(C, "ROLE_SLUGS", ["devops-engineer", "site-reliability-engineer"])
    monkeypatch.setattr(C, "ROLE_PHRASES", [])
    monkeypatch.setattr(C, "TARGET_ROLE_KEYWORDS", [])
    monkeypatch.setattr(C, "EXCLUDE_TITLE_KEYWORDS", [])
    monkeypatch.setattr(C, "MAX_TARGET_EXPERIENCE", 3.0)
    monkeypatch.setattr(C, "LOCATION_SLUG", "worldwide")
    assert wm.is_job_relevant({"title": "DevOps Engineer", "description": "", "min_exp": 1})[0]
    # description mentioning AWS/Python no longer makes a sales job "relevant"
    assert not wm.is_job_relevant({"title": "Account Executive", "description": "AWS, Python, Kubernetes", "min_exp": 0})[0]


def test_profiles_targeting_non_engineering_roles_are_not_blocked():
    # regression: a Customer Success / Account profile had every desired role excluded as "non-engineering"
    cs = ["customer support", "customer success manager", "account manager", "business analyst"]
    search = ["support specialist"]                                  # from the person's YOUR_ROLE
    assert ok("Customer Support Specialist", keywords=cs, search=search)
    assert ok("Customer Success Manager", keywords=cs, search=search)
    assert ok("Key Account Manager", keywords=cs, search=search)
    assert not ok("Senior Customer Success Manager", keywords=cs, search=search)   # seniority still applies
    assert not ok("Sales Development Representative", keywords=cs, search=search)  # not one of the desired roles
    # ...while a DevOps profile still excludes those words
    assert not ok("DevOps Recruiter") and not ok("Engineering Manager")


# ── which role a title is for, and which roles a person searches for ──
@pytest.mark.parametrize("title, roles", [
    ("DevOps Engineer", ["engineer"]),
    ("Implementation Engineer, Customer Support", ["engineer"]),       # the main part decides
    ("Software Engineer - AI Agents", ["engineer"]),                   # "agents" is the product, not the role
    ("Full-Stack Engineer – Creative Agents", ["engineer"]),
    ("AI Infrastructure Engineer, Open Source (Agents)", ["engineer"]),
    ("Specialist Solutions Architect", ["architect"]),                  # English: the last role word is the role
    ("Data Engineer / Analyst", ["engineer", "analyst"]),              # alternatives
    ("Technical & Infrastructure Co-Founder", ["founder"]),
    ("Customer Success Managers", ["manager"]),
    ("Founder's Associate", []),                                       # a possessive is not the role
    ("DevOps", []), ("SRE (Remote)", []),                              # names no role word
])
def test_title_roles(title, roles):
    assert title_roles(title) == roles


def test_searched_roles_come_from_the_persons_own_search():
    assert searched_roles(["devops-engineer", "kubernetes", "customer success manager", "executive presentation",
                           "support specialists"]) == {"engineer", "manager", "specialist"}
    assert searched_roles(["kubernetes", "excel"]) == set()             # no role named → no role check


FULLSTACK = ["backend", "full stack", "node", "software engineer", "software developer", "api engineer",
             "python developer", "ai engineer", "llm engineer"]
ANALYST = ["customer support", "customer success manager", "account manager", "business analyst", "data analyst",
           "product analyst", "product manager", "operations"]
ANALYST_SEARCH = ["support specialist", "operations analyst"]


@pytest.mark.parametrize("title, keywords, search", [
    ("DevOps Recruiter", DEVOPS, None),
    ("Cloud Infrastructure Evangelist", DEVOPS, None),
    ("Platform Partnerships Specialist", ["platform"], ["platform engineer"]),
    ("Machine Learning Python Expert - Tier 2", ["python"], ["python developer"]),
    ("Technical & Infrastructure Co-Founder", ["infrastructure"], ["infrastructure engineer"]),
    ("Account Executive, Cloud Platform", ["platform", "cloud engineer"], None),
    ("Implementation Engineer, Customer Support", ANALYST, ANALYST_SEARCH),
    ("Customer Success Engineer", ANALYST, ANALYST_SEARCH),
    ("Security Operations Engineer", ANALYST, ANALYST_SEARCH),
    ("Team Leader, Customer Support", ANALYST, ANALYST_SEARCH),
])
def test_a_title_for_a_role_you_dont_search_for_is_rejected(title, keywords, search):
    assert not ok(title, keywords=keywords, search=search, max_experience=6)


@pytest.mark.parametrize("title, keywords", [
    ("Software Engineer", FULLSTACK), ("Backend Developer (Node.js)", FULLSTACK), ("Full Stack Engineer", FULLSTACK),
    ("Software Engineer, Agents", FULLSTACK), ("Full-Stack Engineer - Creative Agents", FULLSTACK),
    ("Platform Engineer", ["platform engineer"]), ("Python Developer", ["python developer"]),
    ("Customer Success Manager", ANALYST), ("Data Analyst", ANALYST), ("Account Manager", ANALYST),
    ("Operations Manager", ANALYST), ("Business Analyst – Client Implementation & QA", ANALYST),
    ("Customer Support Specialist", ANALYST), ("DevOps", DEVOPS),
])
def test_your_own_roles_are_kept(title, keywords):
    search = ANALYST_SEARCH if keywords is ANALYST else None
    assert ok(title, keywords=keywords, search=search)


def test_the_same_title_depends_only_on_whose_search_it_is():
    title = "Implementation Engineer, Customer Support"
    assert not ok(title)                                                          # DevOps: no keyword
    assert not ok(title, keywords=ANALYST, search=ANALYST_SEARCH)                 # analyst: not an engineer
    assert ok(title, keywords=["customer support", "implementation engineer"])     # someone who searches for it
    # a recruiter who searches for tech recruiting gets "DevOps Recruiter"
    assert ok("DevOps Recruiter", keywords=["devops"], search=["technical recruiter"])
    # a search that names no role at all checks keywords only
    assert ok("Platform Partnerships Specialist", keywords=["platform"])


def test_pipeline_filter_uses_the_profiles_search(monkeypatch):
    import personal.wellfound.main as wm
    from personal.wellfound.config import WellfoundConfig as C

    monkeypatch.setattr(C, "TITLE_KEYWORDS", ["platform"])
    monkeypatch.setattr(C, "ROLE_SLUGS", ["platform-engineer"])
    monkeypatch.setattr(C, "ROLE_PHRASES", [])
    monkeypatch.setattr(C, "TARGET_ROLE_KEYWORDS", [])
    monkeypatch.setattr(C, "EXCLUDE_TITLE_KEYWORDS", [])
    monkeypatch.setattr(C, "MAX_TARGET_EXPERIENCE", 3.0)
    monkeypatch.setattr(C, "LOCATION_SLUG", "worldwide")
    monkeypatch.setattr(C, "ANY_TECH_JOB", False)
    job = {"title": "Platform Partnerships Specialist", "min_exp": 0}
    relevant, why = wm.is_job_relevant(job)
    assert not relevant and why == "not a role you search for: specialist"
    monkeypatch.setattr(C, "TARGET_ROLE_KEYWORDS", ["partnerships specialist"])    # add it to your search…
    assert wm.is_job_relevant(job)[0]                                              # …and it's yours


def test_pipeline_uses_the_profiles_answers(monkeypatch):
    import personal.wellfound.main as wm
    from personal.wellfound.config import WellfoundConfig as C

    for k, v in {"TITLE_KEYWORDS": ["backend"], "ROLE_SLUGS": ["backend-engineer"], "ROLE_PHRASES": [],
                 "TARGET_ROLE_KEYWORDS": [], "EXCLUDE_TITLE_KEYWORDS": [], "MAX_TARGET_EXPERIENCE": 3.0,
                 "LOCATION_SLUG": "worldwide", "TECH_EXCEPT": [], "ANY_TECH_JOB": False, "COFOUNDER_JOBS": False,
                 "EQUITY_ONLY_JOBS": False, "VOLUNTEER_JOBS": False, "INTERNSHIPS": False, "CONTRACT_JOBS": True}.items():
        monkeypatch.setattr(C, k, v)
    data = {"title": "Data Engineer", "compensation": "$90k – $120k"}
    founding = {"title": "Founding Backend Engineer", "job_type": "cofounder", "compensation": "$90k – $120k"}
    assert not wm.is_role_for_profile(data)[0] and not wm.is_job_relevant(data)[0]
    assert wm.is_role_for_profile(founding)[0] and not wm.is_job_relevant(founding)[0]
    monkeypatch.setattr(C, "ANY_TECH_JOB", True)
    monkeypatch.setattr(C, "COFOUNDER_JOBS", True)
    assert wm.is_role_for_profile(data)[0] and wm.is_job_relevant(data)[0]
    assert wm.is_job_relevant(founding)[0]
    assert "any tech job: yes" in C.answers_line() and "co-founder: yes" in C.answers_line()


# ── the profile's answers: kinds of post ──────────────────────
@pytest.mark.parametrize("job, kinds", [
    ({"title": "Founding Backend Engineer", "job_type": "cofounder", "compensation": "0.5% – 2.0%"},
     ["cofounder", "equity_only"]),
    ({"title": "CTO / Co-Founder", "compensation": "10.0% – 25.0%"}, ["cofounder", "equity_only"]),
    ({"title": "Site Reliability Platform Engineer - Equity only (0.5% - 1%)", "job_type": "contract"},
     ["equity_only", "contract"]),
    ({"title": "React Developer", "description": "This is an equity-only, fractional role."}, ["equity_only"]),
    ({"title": "Python Developer Internship", "job_type": "internship", "compensation": "No equity",
      "description": "**Job Type:** Unpaid Internship"}, ["equity_only", "internship"]),
    ({"title": "Volunteer DevOps Engineer (Oracle Cloud Infrastructure)", "job_type": "contract"},
     ["volunteer", "contract"]),
    ({"title": "Cloud Engineer", "job_type": "internship"}, ["internship"]),        # Wellfound's own job type
    ({"title": "DevOps Trainee"}, ["internship"]), ({"title": "Cloud Apprentice"}, ["internship"]),
    ({"title": "Technical Founder"}, ["cofounder"]),                                 # a title FOR a founder
    ({"title": "Founder's Associate, Operations"}, []),                              # works for one: not a founder
    # ordinary paid jobs, whatever their description or pay mentions
    ({"title": "DevOps Engineer", "compensation": "$150k – $185k • 0.1% – 0.3%",
      "description": "I report to our Co-Founder and CTO. Volunteering time off. Not an unpaid commercial build."}, []),
    ({"title": "Internal Tools Engineer", "compensation": "No equity"}, []),
    ({"title": "Smart Contract Engineer", "compensation": "$90k – $120k"}, []),
])
def test_post_kinds(job, kinds):
    assert post_kinds(job) == kinds


def test_answers_decide_kinds_of_post():
    cofounder = "Co-founder, Global Security, DevSecOps, DevOps | Equity Only"
    assert not ok(cofounder, pay="1.0% – 1.0%")                                  # default: no
    assert not ok(cofounder, pay="1.0% – 1.0%", allow={"cofounder": True})      # still equity-only
    assert ok(cofounder, pay="1.0% – 1.0%", allow={"cofounder": True, "equity_only": True})
    assert not ok("Volunteer DevOps Engineer")
    assert ok("Volunteer DevOps Engineer", allow={"volunteer": True})
    assert not ok("Volunteer DevOps Engineer", allow={"volunteer": True}, exclude=["volunteer"])  # your exclusions win
    assert not ok("Devops Engineer Intern (Fall 2026)")
    assert ok("Devops Engineer Intern (Fall 2026)", allow={"internship": True})   # intern is a kind, not a role
    assert not ok("DevOps Trainee")                                               # a trainee post is an internship
    assert ok("DevOps Trainee", allow={"internship": True})
    assert not ok("DevOps Founder")
    assert ok("DevOps Engineer", job_type="contract")                             # contract: yes by default
    assert not ok("DevOps Engineer", job_type="contract", allow={"contract": False})


def test_reasons_name_the_answer_to_change():
    job = {"title": "Founding Backend Engineer", "job_type": "cofounder", "compensation": "$120k – $150k"}
    assert is_desired_job(job, title_keywords=["backend"]) == (False, "co-founder post (WF_COFOUNDER_JOBS=no)")
    job = {"title": "Backend Engineer", "compensation": "0.5% – 1.0%"}
    assert is_desired_job(job, title_keywords=["backend"]) == (False, "equity-only / unpaid (WF_EQUITY_ONLY_JOBS=no)")


def test_scraping_is_broad_applying_is_strict():
    # saved while scraping: it's one of your roles…
    for title in ("Senior DevOps Engineer", "Co-founder, DevOps | Equity Only", "Volunteer DevOps Engineer",
                  "DevOps Intern"):
        assert role_match({"title": title}, title_keywords=DEVOPS)[0], title
        assert not ok(title), title                                              # …but not applied to
    # other roles are never saved
    for title in ("DevOps Recruiter", "Account Executive", "Head of Sales"):
        assert not role_match({"title": title}, title_keywords=DEVOPS)[0], title


# ── WF_ANY_TECH_JOB=yes: every software/tech job ──────────────
@pytest.mark.parametrize("title, tech", [
    ("Data Engineer", True), ("Site Reliability Engineer - APAC", True), ("Frontend Engineer", True),
    ("Founding Engineer (DevOps/Infra)", True), ("Engineer II", True), ("SRE", True), ("Super SWE", True),
    ("Software Engineer, Hardware Integration", True),                     # the main part decides
    ("Mechanical Engineer", False), ("Senior Mechanical Platform Engineer", False), ("Sales Engineer", False),
    ("Founding GTM Engineer (AI agent infrastructure)", False), ("Engineer II, Thermal Design and Analysis", False),
    ("Data Scientist", False), ("Engineering Manager", False), ("Account Executive, Cloud Platform", False),
])
def test_is_tech_title(title, tech):
    assert is_tech_title(title) is tech


def test_any_tech_job_answer():
    fullstack = ["backend", "full stack", "software engineer", "python developer"]
    assert not ok("Data Engineer", keywords=fullstack)                             # no: only your titles
    assert ok("Data Engineer", keywords=fullstack, any_tech=True)                  # yes: every tech job
    assert ok("Junior DevOps Engineer", keywords=fullstack, any_tech=True)
    assert not ok("Senior Data Engineer", keywords=fullstack, any_tech=True)       # your other answers still apply
    assert not ok("Mechanical Engineer", keywords=fullstack, any_tech=True)
    assert not ok("DevOps Recruiter", keywords=fullstack, any_tech=True)
    assert not ok("Account Executive", keywords=fullstack, any_tech=True)
    # your own titles always count, even ones that aren't "tech" by default
    assert ok("Hardware Engineer", keywords=["hardware engineer"], any_tech=True)
    # more exceptions from the profile (WF_TECH_EXCEPT) add to the defaults
    job = {"title": "Technical Support Engineer", "compensation": "$60k – $80k"}
    assert is_desired_job(job, title_keywords=fullstack, any_tech=True)[0]
    assert not is_desired_job(job, title_keywords=fullstack, any_tech=True, tech_except=["support"])[0]
    assert not is_desired_job({"title": "Mechanical Engineer"}, title_keywords=fullstack, any_tech=True,
                              tech_except=["support"])[0]
