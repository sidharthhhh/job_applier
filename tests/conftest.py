"""
Shared pytest fixtures. Tests are hermetic: no network, no logins. MongoDB-backed tests use a throwaway
database; test_naukri_apply_flow.py drives headless Chromium against local pages (skipped without Chromium).
They never rely on a developer's local .env — every value a test depends on is set explicitly.
"""


import pytest

from engine.core.config import Config


@pytest.fixture
def candidate(monkeypatch):
    """A fully specified fake candidate profile (no real personal data)."""
    Config.load()
    values = {
        "PROFILE_NAME": "test",
        "YOUR_NAME": "Test Candidate",
        "YOUR_ROLE": "DevOps & Cloud Engineer | Platform & AI/MLOps Infrastructure",
        "YOUR_SKILLS": "Kubernetes, Docker, AWS, Terraform, Go (Golang), Python, Linux",
        "YOUR_EXPERIENCE": "2 years",
        "RELEVANT_EXPERIENCE": "2 years",
        "YOUR_MOBILE": "+91 9000000000",
        "SMTP_EMAIL": "test.candidate@example.com",
        "YOUR_LINKEDIN": "https://www.linkedin.com/in/test-candidate/",
        "YOUR_GITHUB": "https://github.com/test-candidate",
        "YOUR_PORTFOLIO": "",
        "YOUR_VALUE_PROPOSITION": "Automated cloud infrastructure with Terraform and Kubernetes.",
        "CURRENT_CTC": "3 LPA",
        "EXPECTED_CTC": "6 LPA",
        "NOTICE_PERIOD": "Immediate",
        "HIGHEST_QUALIFICATION": "B.Tech in Electronics and Communication",
        "CURRENT_LOCATION": "Bahadurgarh, Haryana (Delhi NCR)",
        "CURRENT_COMPANY": "",
        "OFFERS_IN_HAND": "0",
        "OTHER_SKILL_YEARS": "1",
        "HAS_PF": True,
        "WILLING_TO_RELOCATE": True,
        "KUBERNETES_MODE": False,
    }
    for key, val in values.items():
        monkeypatch.setattr(Config, key, val)
    monkeypatch.setattr(Config, "_ENV", {})
    return Config.screening_profile()
