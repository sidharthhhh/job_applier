"""
Multi-person safety: every module must follow the ACTIVE profile.
  · a named profile never inherits the default person's root .env (identity, logins, keywords)
  · a profile that sets no module keywords gets defaults derived from ITS OWN role: nothing about a field is built in
  · company records shared between tracks never leak one profile's AI "fit" or job matches into another
Uses temporary .env / profile files only.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import engine.core.config as config_mod
from engine.core.config import Config

ROOT = Path(__file__).resolve().parent.parent

ROOT_ENV = """
YOUR_NAME=Root Person
YOUR_ROLE=DevOps & Cloud Engineer
SMTP_EMAIL=root.person@example.com
SMTP_PASSWORD=rootpassword123
YOUR_MOBILE=+91 90000 00000
NAUKRI_EMAIL=root.naukri@example.com
NAUKRI_PASSWORD=rootnaukri123
NAUKRI_KEYWORDS=devops engineer,sre
RR_SEARCH_KEYWORDS=devops,kubernetes
MONGO_DB=root_db
"""
NEW_PERSON = """
YOUR_NAME=New Person
YOUR_ROLE=Business & Data Analyst | Customer Operations & Support Specialist | Remote (B.Tech)
TARGET_ROLE_KEYWORDS=remote,work from home,customer support,customer success,sql,excel
SMTP_EMAIL=new.person@example.com
"""


@pytest.fixture
def new_person(tmp_path):
    (tmp_path / ".env").write_text(ROOT_ENV, encoding="utf-8")
    prof = tmp_path / "profiles" / "newperson"
    prof.mkdir(parents=True)
    (prof / "profile.env").write_text(NEW_PERSON, encoding="utf-8")
    saved = (config_mod.ROOT_ENV_PATH, config_mod.PROFILES_DIR)
    config_mod.ROOT_ENV_PATH = str(tmp_path / ".env")
    config_mod.PROFILES_DIR = str(tmp_path / "profiles")
    try:
        Config.load("newperson")
        yield Config
    finally:
        config_mod.ROOT_ENV_PATH, config_mod.PROFILES_DIR = saved
        Config.load()
        # module configs loaded by the tests go back to the real default profile too
        from engine.discovery.config import RemoteRadarConfig
        from engine.research.config import CompanyIntelConfig
        from personal.naukri.config import NaukriConfig
        from personal.wellfound.config import WellfoundConfig
        for cfg in (NaukriConfig, RemoteRadarConfig, CompanyIntelConfig, WellfoundConfig):
            cfg.refresh()


def test_new_profile_without_target_keywords_derives_them_from_role(new_person, tmp_path):
    prof = Path(config_mod.PROFILES_DIR) / "analyst2"
    prof.mkdir()
    (prof / "profile.env").write_text("YOUR_NAME=A\nYOUR_ROLE=Data Analyst | Remote\n", encoding="utf-8")
    Config.load("analyst2")
    assert Config.TARGET_ROLE_KEYWORDS == ["data analyst"]
    assert "devops" not in Config.search_terms()


def test_wellfound_devops_profile_without_slugs_never_gets_root_slugs(new_person):
    from personal.wellfound.config import WellfoundConfig as W

    prof = Path(config_mod.PROFILES_DIR) / "ops2"
    prof.mkdir()
    (prof / "profile.env").write_text("YOUR_NAME=B\nYOUR_ROLE=DevOps Engineer\n", encoding="utf-8")
    saved = {k: v for k, v in vars(W).items() if k.isupper() or k == "PROFILE_NAME"}
    try:
        W.ROLE_SLUGS = ["root-person-only-slug"]          # what a root .env value would have set
        W.load("ops2")
        assert "root-person-only-slug" not in W.ROLE_SLUGS
        assert "devops-engineer" in W.ROLE_SLUGS
        # only pages from the person's own search, never the broad backend / AI / data pages
        for other in ("backend-engineer", "data-engineer", "machine-learning-engineer", "full-stack-engineer"):
            assert other not in W.ROLE_SLUGS
    finally:
        for k, v in saved.items():
            setattr(W, k, v)


PROFILES = {
    # own titles (YOUR_ROLE) first, then job titles from TARGET_ROLE_KEYWORDS; skills are not pages
    "k8s3": ("Kubernetes Engineer | Platform Engineer", "TARGET_ROLE_KEYWORDS=kubernetes,site reliability engineer,terraform",
             ["kubernetes-engineer", "platform-engineer", "site-reliability-engineer"]),
    "sec3": ("Cloud Security Engineer", "", ["cloud-security-engineer"]),
    "cs3": ("Customer Success Manager | Remote", "TARGET_ROLE_KEYWORDS=account manager,customer support,excel,sql",
            ["customer-success-manager", "account-manager"]),
    "own3": ("Data Analyst", "WELLFOUND_ROLE_SLUGS=business-analyst,data-analyst", ["business-analyst", "data-analyst"]),
    "cap3": ("Data Analyst | Business Analyst | Product Analyst", "WF_MAX_ROLE_PAGES=2", ["data-analyst", "business-analyst"]),
}


@pytest.mark.parametrize("name", list(PROFILES))
def test_wellfound_role_pages_come_from_the_profiles_own_search(new_person, name):
    from personal.wellfound.config import WellfoundConfig as W
    from personal.wellfound.role_filter import searched_roles

    role, extra, pages = PROFILES[name]
    (Path(config_mod.PROFILES_DIR) / name).mkdir()
    (Path(config_mod.PROFILES_DIR) / name / "profile.env").write_text(f"YOUR_NAME=C\nYOUR_ROLE={role}\n{extra}\n",
                                                                      encoding="utf-8")
    saved = {k: v for k, v in vars(W).items() if k.isupper() or k == "PROFILE_NAME"}
    try:
        W.ROLE_SLUGS = ["devops-engineer"]                     # left over from the previous person
        W.load(name)
        assert pages == W.ROLE_SLUGS
        roles = searched_roles(W.search_terms())
        assert roles and roles <= {"engineer", "manager", "analyst"}
        assert ("engineer" in roles) == (name in ("k8s3", "sec3"))     # nobody gets a role they don't search for
    finally:
        for k, v in saved.items():
            setattr(W, k, v)


def test_wellfound_answers_come_from_the_profile_only(new_person):
    from personal.wellfound.config import WellfoundConfig as W

    prof = Path(config_mod.PROFILES_DIR) / "dev4"
    prof.mkdir()
    (prof / "profile.env").write_text("YOUR_NAME=D\nYOUR_ROLE=Software Developer\nWF_ANY_TECH_JOB=Yes\n"
                                      "WF_INTERNSHIPS=y\nWF_CONTRACT_JOBS=no\nWF_TECH_EXCEPT=support, qa\n",
                                      encoding="utf-8")
    saved = {k: v for k, v in vars(W).items() if k.isupper() or k == "PROFILE_NAME"}
    try:
        W.COFOUNDER_JOBS = W.EQUITY_ONLY_JOBS = W.VOLUNTEER_JOBS = True     # the previous person's answers
        W.load("dev4")
        assert W.ANY_TECH_JOB and W.INTERNSHIPS and not W.CONTRACT_JOBS
        assert W.TECH_EXCEPT == ["support", "qa"]
        assert not W.COFOUNDER_JOBS and not W.EQUITY_ONLY_JOBS and not W.VOLUNTEER_JOBS    # unanswered → default
        assert W.allow() == {"cofounder": False, "equity_only": False, "volunteer": False, "internship": True,
                             "contract": False}
    finally:
        for k, v in saved.items():
            setattr(W, k, v)


# ── identity & logins never come from another person ─────────
def test_named_profile_never_inherits_root_identity(new_person):
    c = new_person
    assert c.YOUR_NAME == "New Person"
    assert c.SMTP_EMAIL == "new.person@example.com"
    assert c.SMTP_PASSWORD == ""                  # not the root person's password
    assert c.YOUR_MOBILE == ""                    # not the root person's phone
    assert c.MONGO_DB == "job_applier_newperson"  # own database → own send history
    assert c.profile_setting("NAUKRI_EMAIL") == ""
    assert c.profile_setting("NAUKRI_PASSWORD") == ""


def test_naukri_and_remote_radar_use_own_role_not_root_devops(new_person):
    from engine.discovery.config import RemoteRadarConfig
    from personal.naukri.config import NaukriConfig

    NaukriConfig.load("newperson")
    RemoteRadarConfig.load("newperson")
    assert NaukriConfig.EMAIL == "" and NaukriConfig.PASSWORD == ""
    assert "devops engineer" not in NaukriConfig.KEYWORDS
    assert "data analyst" in NaukriConfig.KEYWORDS
    assert "devops" not in RemoteRadarConfig.SEARCH_KEYWORDS
    assert "data analyst" in RemoteRadarConfig.TITLE_KEYWORDS
    # no built-in exclusion list or board categories: those are the profile's own answers
    assert RemoteRadarConfig.EXCLUDE_TITLE_KEYWORDS == [] and RemoteRadarConfig.EXCLUDE_UNLESS == []
    assert RemoteRadarConfig.BOARD_CATEGORIES == {}


def test_root_devops_person_gets_lists_from_own_role_too(new_person):
    """The default (root .env) person is not special: a DevOps title gives DevOps terms, nothing more."""
    from engine.discovery.config import RemoteRadarConfig
    from engine.research.config import CompanyIntelConfig
    from personal.naukri.config import NaukriConfig

    Config.load()
    assert Config.TARGET_ROLE_KEYWORDS == ["devops engineer", "cloud engineer"]
    assert Config.LINKEDIN_SEARCH_QUERIES == ['hiring "Devops Engineer" email', 'hiring "Cloud Engineer" email']
    NaukriConfig.load()
    assert NaukriConfig.KEYWORDS == ["devops engineer", "sre"]                # its own NAUKRI_KEYWORDS
    RemoteRadarConfig.load()
    assert RemoteRadarConfig.TITLE_KEYWORDS == ["devops engineer", "cloud engineer"]
    assert RemoteRadarConfig.SEARCH_KEYWORDS == ["devops", "kubernetes"]      # its own RR_SEARCH_KEYWORDS
    assert RemoteRadarConfig.EXCLUDE_TITLE_KEYWORDS == []
    CompanyIntelConfig.load()
    assert CompanyIntelConfig.COMPANY_KEYWORDS == []
    assert CompanyIntelConfig.JOB_KEYWORDS == ["devops engineer", "cloud engineer"]


def test_profile_without_a_role_gets_no_made_up_keywords(new_person):
    from engine.discovery.config import RemoteRadarConfig
    from personal.naukri.config import NaukriConfig

    prof = Path(config_mod.PROFILES_DIR) / "norole"
    prof.mkdir()
    (prof / "profile.env").write_text("YOUR_NAME=N\n", encoding="utf-8")
    NaukriConfig.load("norole")
    RemoteRadarConfig.load("norole")
    assert Config.TARGET_ROLE_KEYWORDS == [] and Config.LINKEDIN_SEARCH_QUERIES == []
    assert NaukriConfig.KEYWORDS == [] and RemoteRadarConfig.TITLE_KEYWORDS == []


def test_board_categories_are_read_per_profile(new_person):
    from engine.discovery.config import RemoteRadarConfig
    from engine.research.config import CompanyIntelConfig

    with open(Path(config_mod.ROOT_ENV_PATH), "a", encoding="utf-8") as f:
        f.write("RR_BOARD_CATEGORIES=remotive:devops,remoteok:devops\n")       # the root person's answer
    RemoteRadarConfig.load("newperson")
    assert RemoteRadarConfig.BOARD_CATEGORIES == {}
    with open(Path(config_mod.PROFILES_DIR) / "newperson" / "profile.env", "a", encoding="utf-8") as f:
        f.write("RR_BOARD_CATEGORIES=remotive:customer-service,wwr:remote-customer-support-jobs\n")
    RemoteRadarConfig.load("newperson")
    CompanyIntelConfig.load("newperson")
    expected = {"remotive": ["customer-service"], "wwr": ["remote-customer-support-jobs"]}
    assert RemoteRadarConfig.BOARD_CATEGORIES == CompanyIntelConfig.BOARD_CATEGORIES == expected
    RemoteRadarConfig.load()
    assert RemoteRadarConfig.BOARD_CATEGORIES == {"remotive": ["devops"], "remoteok": ["devops"]}


def test_company_intel_uses_own_role(new_person):
    from engine.research.config import CompanyIntelConfig

    CompanyIntelConfig.load("newperson")
    assert CompanyIntelConfig.COMPANY_KEYWORDS == []          # no DevOps industry filter
    assert "devops" not in CompanyIntelConfig.JOB_KEYWORDS
    assert "customer support" in CompanyIntelConfig.JOB_KEYWORDS
    assert "devops" not in CompanyIntelConfig.BOARD_SEARCH_KEYWORDS


def test_wellfound_profile_takes_identity_from_profile_only(new_person):
    from personal.wellfound.config import WellfoundConfig as W

    saved = {k: v for k, v in vars(W).items() if k.isupper() or k == "PROFILE_NAME"}
    try:
        W.load("newperson")
        assert W.YOUR_NAME == "New Person"
        assert W.SMTP_EMAIL == "new.person@example.com"
        assert W.SMTP_PASSWORD == "" and W.YOUR_MOBILE == ""
        assert W.MONGO_DB == "job_applier_newperson"
        assert "data-analyst" in W.ROLE_SLUGS and "devops-engineer" not in W.ROLE_SLUGS
    finally:
        for k, v in saved.items():
            setattr(W, k, v)


def test_wellfound_switches_and_limits_follow_the_settings(new_person, tmp_path):
    from personal.wellfound.config import WellfoundConfig as W

    with open(tmp_path / ".env", "a", encoding="utf-8") as f:
        f.write("WF_MAX_APPLIES_PER_DAY=7\nWELLFOUND_EMAIL=root.wf@example.com\nWF_AUTO_APPLY=true\n")
    prof = Path(config_mod.PROFILES_DIR) / "knobs5"
    prof.mkdir()
    (prof / "profile.env").write_text("YOUR_NAME=E\nYOUR_ROLE=Data Analyst\nWF_AUTO_APPLY=false\nWF_SCRAPE_MODE=\n",
                                      encoding="utf-8")
    W.load("knobs5")
    assert not W.AUTO_APPLY                   # the profile's own switch (a named profile's used to be ignored)
    assert not W.SCRAPE_MODE                  # written but blank = off, as always
    assert W.HEADLESS                         # not written anywhere = the default
    assert W.MAX_APPLIES_PER_DAY == 7         # limits may come from the root .env…
    assert W.EMAIL == ""                      # …a login never does
    W.load()
    assert W.AUTO_APPLY and W.SCRAPE_MODE and W.EMAIL == "root.wf@example.com"


@pytest.mark.parametrize("profile", [None, "default"])
def test_wellfound_without_a_profile_is_the_root_person(new_person, profile):
    from personal.wellfound.config import WellfoundConfig as W

    W.load(profile)
    assert W.PROFILE_NAME == "default" and W.YOUR_NAME == "Root Person" and W.MONGO_DB == "root_db"
    assert "devops-engineer" in W.ROLE_SLUGS and "data-analyst" not in W.ROLE_SLUGS
    assert Config.PROFILE_NAME == "default"   # the root Config (mailer, AI writer) is the same person


def test_importing_a_platform_config_keeps_the_loaded_person(new_person):
    """Importing a platform config must not reload the root Config as the default person: a lazy import in the
    middle of a run would switch the sender. A fresh interpreter, so no module is reloaded inside this test run."""
    code = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); import engine.core.config as config; "
            f"config.ROOT_ENV_PATH, config.PROFILES_DIR = {config_mod.ROOT_ENV_PATH!r}, {config_mod.PROFILES_DIR!r}; "
            "config.Config.load('newperson'); "
            "import personal.naukri.config, engine.discovery.config, engine.research.config, personal.wellfound.config; "
            "print(config.Config.PROFILE_NAME, config.Config.YOUR_NAME == 'New Person', "
            "personal.naukri.config.NaukriConfig.PROFILE_NAME, personal.wellfound.config.WellfoundConfig.SMTP_EMAIL)"
            )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT,
                         env={k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "newperson True newperson new.person@example.com"


# ── role derivation ───────────────────────────────────────────
def test_role_phrases_and_own_title_words(monkeypatch):
    monkeypatch.setattr(Config, "YOUR_ROLE", "Business & Data Analyst | Customer Operations & Support Specialist")
    assert Config.role_phrases() == ["business analyst", "data analyst", "customer operations specialist",
                                     "support specialist"]
    assert Config.own_title_words() == {"business", "data", "analyst", "customer", "operations", "support",
                                        "specialist"}
    monkeypatch.setattr(Config, "YOUR_ROLE", "DevOps & Cloud Engineer | Platform & AI/MLOps Infrastructure")
    assert Config.role_phrases() == ["devops engineer", "cloud engineer"]    # skill segments are not titles
    monkeypatch.setattr(Config, "YOUR_ROLE", "")
    assert Config.role_phrases() == [] and Config.own_title_words() == set()


# ── load_dotenv must never leak the root person into os.environ ──
def test_importing_wellfound_config_does_not_touch_os_environ():
    code = (f"import os, sys; sys.path.insert(0, r'{ROOT}'); before = set(os.environ); "
            "import personal.wellfound.config; print(sorted(set(os.environ) - before))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT,
                         env={k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "[]"


# ── shared company records: per-profile parts are re-derived ──
def test_outreach_drops_other_profiles_fit_and_rematches_jobs():
    from types import SimpleNamespace

    from engine.research.outreach.pipeline import for_active_profile

    cfg = SimpleNamespace(PROFILE_NAME="sidharth_fullstack", JOB_KEYWORDS=["backend engineer"], MAX_JOB_EXPERIENCE=3)
    rec = {"domain": "acme.dev",
           "jobs": [{"title": "Backend Engineer"}, {"title": "DevOps Engineer"}],
           "relevant_jobs": [{"title": "DevOps Engineer"}],                    # matched for another profile
           "ai_summary": {"one_liner": "x", "candidate_fit": "A DevOps engineer fits", "candidate_profile": "sidharth"}}
    out = for_active_profile([rec], cfg)[0]
    assert [j["title"] for j in out["relevant_jobs"]] == ["Backend Engineer"]
    assert "candidate_fit" not in out["ai_summary"]
    assert rec["ai_summary"]["candidate_fit"]                                  # stored record untouched
    own = dict(rec, ai_summary=dict(rec["ai_summary"], candidate_profile="sidharth_fullstack"))
    assert for_active_profile([own], cfg)[0]["ai_summary"]["candidate_fit"]
