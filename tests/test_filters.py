"""Role filters: LinkedIn/Naukri Kubernetes mode and Remote Radar DevOps/Cloud focus."""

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


# ── Remote Radar DevOps/Cloud focus ──────────────────────────
@pytest.fixture
def radar(monkeypatch):
    from engine.discovery import config as rr_config
    from engine.discovery.config import RemoteRadarConfig as R

    R.load()
    monkeypatch.setattr(R, "KUBERNETES_MODE", False)
    monkeypatch.setattr(R, "MAX_TARGET_EXPERIENCE", 3.0)
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()]  # noqa: E731
    monkeypatch.setattr(R, "TARGET_ROLE_KEYWORDS", split(rr_config.DEFAULT_RR_KEYWORDS))
    monkeypatch.setattr(R, "TITLE_KEYWORDS", split(rr_config.DEFAULT_RR_TITLE_KEYWORDS))
    monkeypatch.setattr(R, "EXCLUDE_TITLE_KEYWORDS", split(rr_config.DEFAULT_RR_EXCLUDE_TITLE))
    from engine.discovery import main as rm

    return rm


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


def test_remote_radar_rejects_geo_restricted(radar):
    job = {"title": "DevOps Engineer", "description": "Kubernetes", "location": "USA", "eligible": False}
    assert radar.is_remote_job_relevant(job)[0] is False


def test_himalayas_epoch_dates():
    from engine.discovery.scraper.feed_fetcher import _epoch_to_iso

    assert _epoch_to_iso("0") == "1970-01-01 00:00 UTC"
    assert _epoch_to_iso("not-a-number") == "not-a-number"
