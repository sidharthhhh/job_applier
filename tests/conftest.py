"""
Shared pytest fixtures. Tests are hermetic: no network, no logins. MongoDB-backed tests use a throwaway
database; test_naukri_apply_flow.py drives headless Chromium against local pages (skipped without Chromium).
They never rely on a developer's local .env — every value a test depends on is set explicitly.

Watch the browser tests: TEST_HEADED=1 opens every browser a test uses as a visible window, slowed down by
TEST_SLOWMO milliseconds per action (default 400). The pages are still the made-up local copies; nothing goes online.
"""

import os

import pytest

from engine.core.config import Config


def _headed() -> bool:
    return os.environ.get("TEST_HEADED", "").strip().lower() in ("1", "true", "yes", "on")


@pytest.fixture(autouse=True, scope="session")
def _visible_browsers():
    """TEST_HEADED=1: every Playwright browser a test opens is a visible, slowed-down window."""
    if not _headed():
        yield
        return
    try:
        from playwright.sync_api import BrowserType
    except ImportError:
        yield
        return
    try:
        slow = max(0.0, float(os.environ.get("TEST_SLOWMO", "400") or 0))
    except ValueError:
        slow = 400.0
    launch, persistent = BrowserType.launch, BrowserType.launch_persistent_context

    def visible_launch(self, *args, **kwargs):
        kwargs.update(headless=False, slow_mo=kwargs.get("slow_mo") or slow)
        return launch(self, *args, **kwargs)

    def visible_persistent(self, *args, **kwargs):
        kwargs.update(headless=False, slow_mo=kwargs.get("slow_mo") or slow)
        return persistent(self, *args, **kwargs)

    BrowserType.launch = visible_launch                         # type: ignore[method-assign]
    BrowserType.launch_persistent_context = visible_persistent  # type: ignore[method-assign]
    try:
        yield
    finally:
        BrowserType.launch, BrowserType.launch_persistent_context = launch, persistent  # type: ignore[method-assign]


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
