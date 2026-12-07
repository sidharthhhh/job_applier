"""Role filters: LinkedIn/Naukri Kubernetes mode, and Remote Radar keeping only the profile's own titles."""

import pytest

from engine.core.config import Config


# ── LinkedIn relevance (+ --k8s) ─────────────────────────────
@pytest.fixture
def k8s_mode(monkeypatch):
    Config.load()
    monkeypatch.setattr(Config, "KUBERNETES_MODE", True)
    monkeypatch.setattr(Config, "KUBERNETES_KEYWORDS", ["kubernetes", "k8s", "eks", "cka", "helm chart"])
    monkeypatch.setattr(Config, "TARGET_ROLE_KEYWORDS", ["kubernetes", "k8s", "eks", "cka", "helm chart"])
    monkeypatch.setattr(Config, "MAX_TARGET_EXPERIENCE", 3.0)
    monkeypatch.setattr(Config, "EXCLUDE_TITLE_KEYWORDS", ["director", "principal"])


@pytest.mark.parametrize(
    "post, relevant",
    [
        ("We're hiring a Platform Engineer - Kubernetes (EKS), 2-3 years. Email resume", True),
        ("Hiring K8s admin, CKA preferred, 1-3 yrs", True),
        ("Hiring Java Developer, 2 yrs. Knowledge of Docker/Kubernetes is a plus", False),
        ("We're hiring a DevOps Engineer with AWS & Terraform, 2 yrs", False),
        ("Hiring Kubernetes engineer 6+ years", False),
    ],
)
def test_linkedin_k8s_filter(k8s_mode, post, relevant):
    from engine.ai.relevance_filter import is_job_relevant

    assert is_job_relevant(post)[0] is relevant


def test_availability_line_only_with_k8s(monkeypatch):
    from engine.ai.email_templates import ensure_availability_line

    Config.load()
    monkeypatch.setattr(Config, "YOUR_NOTICE_PERIOD", "Immediate joiner")
    body = "Hi there,\n\nPlease find my resume attached."
    monkeypatch.setattr(Config, "KUBERNETES_MODE", False)
    assert "immediate joiner" not in ensure_availability_line(body).lower()
    monkeypatch.setattr(Config, "KUBERNETES_MODE", True)
    assert "immediate joiner" in ensure_availability_line(body).lower()


# ── Remote Radar: a DevOps profile's answers (RR_* settings) ──
def _split(s: str) -> list[str]:
    return [x.strip() for x in s.split(",") if x.strip()]


DEVOPS_RR = {
    "TARGET_ROLE_KEYWORDS": _split(
        "devops,dev ops,sre,site reliability,platform engineer,platform engineering,cloud engineer,"
        "cloud infrastructure,cloud operations,infrastructure engineer,kubernetes,k8s,docker,terraform,"
        "ansible,helm,aws,gcp,azure,ci/cd,cicd,jenkins,github actions,gitlab ci,linux,sysadmin,"
        "system administrator,devsecops,observability,prometheus,grafana,openshift,eks,aks,gke"),
    "TITLE_KEYWORDS": _split(
        "devops,dev ops,devsecops,sre,site reliability,reliability,platform,cloud,infrastructure,infra,"
        "kubernetes,k8s,openshift,sysadmin,system administrator,systems administrator,systems engineer,"
        "build engineer,release engineer,deployment engineer,aws,azure,gcp,linux,observability,"
        "production engineer,operations engineer"),
    "EXCLUDE_TITLE_KEYWORDS": _split(
        "machine learning,ml engineer,ai engineer,ai/ml,ml/ai,data scientist,data science,deep learning,"
        "llm,nlp,computer vision,genai,generative ai,ai researcher,research scientist,data analyst,"
        "data engineer,prompt engineer,ai trainer,ai tutor"),
    "EXCLUDE_UNLESS": _split("devops,sre,platform,infrastructure,infra,mlops,reliability,kubernetes"),
}


def _radar(monkeypatch, role: str, **lists):
    from engine.discovery.config import RemoteRadarConfig as R

    R.load()
    monkeypatch.setattr(Config, "YOUR_ROLE", role)          # own titles: their words are never filtered out
    monkeypatch.setattr(R, "KUBERNETES_MODE", False)
    monkeypatch.setattr(R, "MAX_TARGET_EXPERIENCE", 3.0)
    for name in ("TARGET_ROLE_KEYWORDS", "TITLE_KEYWORDS", "EXCLUDE_TITLE_KEYWORDS", "EXCLUDE_UNLESS"):
        monkeypatch.setattr(R, name, lists.get(name, []))
    from engine.discovery import main as rm

    return rm


@pytest.fixture
def radar(monkeypatch):
    return _radar(monkeypatch, "DevOps & Cloud Engineer", **DEVOPS_RR)


@pytest.mark.parametrize(
    "title, desc, relevant",
    [
        ("DevOps Engineer", "AWS, Terraform, Kubernetes", True),
        ("Junior Cloud Engineer", "AWS, Linux", True),
        ("Site Reliability Engineer", "Prometheus, k8s", True),
        ("ML Platform Engineer", "Kubernetes, Kubeflow", True),            # infra role, allowed
        ("Linux System Administrator", "Ansible, Bash", True),
        ("Google Cloud AI/ML Engineer", "Vertex AI, LLM, GCP", False),      # AI/ML title
        ("Machine Learning Engineer", "Python, AWS", False),
        ("Full-Stack Developer", "React, Node, AWS deploy", False),
        ("Data Engineer", "Spark, Azure", False),
        ("Engineering Manager - Infrastructure", "Kubernetes", False),      # too senior
        ("DevOps Engineer (Remote, UK)", "Kubernetes, AWS", False),         # country lock in title
    ],
)
def test_remote_radar_devops_focus(radar, title, desc, relevant):
    job = {"title": title, "description": desc, "location": "Worldwide", "eligible": True}
    assert radar.is_remote_job_relevant(job)[0] is relevant


def test_remote_radar_exclude_unless_is_the_profiles_own_answer(monkeypatch):
    job = {"title": "Machine Learning Platform Engineer", "description": "Kubernetes", "location": "Worldwide",
           "eligible": True}
    assert _radar(monkeypatch, "DevOps Engineer", **DEVOPS_RR).is_remote_job_relevant(job)[0] is True   # "platform"
    rm = _radar(monkeypatch, "DevOps Engineer", **{**DEVOPS_RR, "EXCLUDE_UNLESS": []})
    assert rm.is_remote_job_relevant(job) == (
        False, "Excluded title (RR_EXCLUDE_TITLE_KEYWORDS): Machine Learning Platform Engineer")


@pytest.mark.parametrize(
    "title, relevant",
    [
        ("Customer Support Specialist", True),     # "support" is one of the person's own title words
        ("Technical Support Specialist", True),
        ("Support Team Lead", True),               # "lead" too: not a seniority word for a team lead
        ("Senior Support Specialist", False),
        ("Sales Development Representative", False),
        ("DevOps Engineer", False),                # not one of the person's titles
    ],
)
def test_remote_radar_support_profile_keeps_its_own_titles(monkeypatch, title, relevant):
    own = ["customer support specialist", "support specialist", "support team lead"]
    rm = _radar(monkeypatch, "Customer Support Specialist | Support Team Lead",
                TARGET_ROLE_KEYWORDS=["support", "zendesk"], TITLE_KEYWORDS=["support specialist", "support", *own])
    job = {"title": title, "description": "Zendesk, customer support, 1 year", "location": "Worldwide", "eligible": True}
    assert rm.is_remote_job_relevant(job)[0] is relevant


def test_remote_radar_devops_profile_still_skips_support_titles(radar):
    job = {"title": "Technical Support Engineer, Cloud", "description": "AWS", "location": "Worldwide", "eligible": True}
    assert radar.is_remote_job_relevant(job) == (False, "Off-target title excluded: Technical Support Engineer, Cloud")


def test_board_categories_are_the_profiles_own(monkeypatch):
    from types import SimpleNamespace

    from engine.discovery.config import parse_board_categories
    from engine.discovery.scraper import feed_fetcher as ff

    cats = parse_board_categories("remotive:customer-service, jobicy-industry:supporting,jobicy:zendesk,"
                                  "remoteok:support,wwr:remote-customer-support-jobs,monster:x,remotive:")
    assert cats == {"remotive": ["customer-service"], "jobicy-industry": ["supporting"], "jobicy": ["zendesk"],
                    "remoteok": ["support"], "wwr": ["remote-customer-support-jobs"]}   # unknown / blank skipped

    urls: list[str] = []
    monkeypatch.setattr(ff, "requests", SimpleNamespace(get=lambda url, **_k: urls.append(url) or SimpleNamespace(
        status_code=500, json=dict, raise_for_status=lambda: (_ for _ in ()).throw(OSError()))))
    boards = ["remotive", "jobicy", "remoteok", "weworkremotely"]
    ff.fetch_all_remote_feeds(boards, keywords=["support specialist"], categories=cats)
    assert urls == ["https://remotive.com/api/remote-jobs?category=customer-service&limit=50",
                    "https://jobicy.com/api/v2/remote-jobs?count=50&industry=supporting",
                    "https://jobicy.com/api/v2/remote-jobs?count=50&tag=zendesk",
                    "https://remoteok.com/api?tag=support",
                    "https://weworkremotely.com/categories/remote-customer-support-jobs.rss"]
    urls.clear()
    ff.fetch_all_remote_feeds(boards, keywords=["support specialist"])       # no categories: one general request each
    assert urls == ["https://remotive.com/api/remote-jobs?limit=50", "https://jobicy.com/api/v2/remote-jobs?count=50",
                    "https://remoteok.com/api", "https://weworkremotely.com/remote-jobs.rss"]


def test_remote_radar_rejects_geo_restricted(radar):
    job = {"title": "DevOps Engineer", "description": "Kubernetes", "location": "USA", "eligible": False}
    assert radar.is_remote_job_relevant(job)[0] is False


def test_himalayas_epoch_dates():
    from engine.discovery.scraper.feed_fetcher import _epoch_to_iso

    assert _epoch_to_iso("0") == "1970-01-01 00:00 UTC"
    assert _epoch_to_iso("not-a-number") == "not-a-number"
