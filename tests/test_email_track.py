"""Customer Success email track (EMAIL_TRACK=customer_success): templates and subjects."""

from __future__ import annotations

import re

import pytest

from engine.ai import email_templates as t
from engine.core.config import Config


@pytest.fixture
def cs(monkeypatch):
    real = Config.setting.__func__
    monkeypatch.setattr(Config, "setting", classmethod(lambda cls, k, d="": "customer_success" if k == "EMAIL_TRACK" else real(cls, k, d)))
    monkeypatch.setattr(Config, "YOUR_NAME", "Sakshi Puraviya")
    monkeypatch.setattr(Config, "YOUR_EXPERIENCE", "Around 2 years")


@pytest.mark.parametrize("post,sub", [
    ("We are hiring a Customer Success Associate, remote", "success"),
    ("Hiring Key Account Manager, client relationship role", "account"),
    ("Customer Support Specialist (chat & email)", "support"),
    ("Seller Operations Specialist for our marketplace", "ecommerce"),
    ("", "success"),
])
def test_subtrack(cs, post, sub):
    assert t.cs_subtrack(post) == sub


def test_every_body_is_clean_warm_and_resume_true(cs):
    for sub, bodies in t._CS_BODIES.items():
        for raw in bodies:
            body = raw.format(exp=t._exp())
            assert "{" not in body and "around 2 years" in body.lower()
            assert not re.search(r"#\w|[\U0001F300-\U0001FAFF]|https?://|@", body), sub      # no hashtags/emoji/links in emails
            assert "remote" in body.lower() and "resume is attached" in body.lower()
            assert not re.search(r"\d+\s?%|\b\d{2,}\b", body.replace("2 years", "")), "no invented numbers"
            assert 90 <= len(body.split()) <= 200, (sub, len(body.split()))
            assert not body.rstrip().lower().endswith(("regards,", "sincerely,", "thanks,"))   # signature is added later


def test_fallbacks_use_the_track_only_when_asked(cs):
    assert "Flipkart" in t.fallback_email_body("Seller Operations") or "marketplace" in t.fallback_email_body("Seller Operations")
    assert "Sakshi Puraviya" in t.fallback_subject("Acme", "Customer Success role, remote")
    assert len(t.fallback_subject("Acme", "hiring an account manager remote")) <= 85


def test_timezone_posts_get_the_overlap_line(cs):
    assert "US, UK or European hours" in t.customer_success_body("Customer Success, US shift")
    assert "US, UK or European hours" not in t.customer_success_body("Customer Success")


def test_other_profiles_are_unchanged(monkeypatch):
    monkeypatch.setattr(Config, "setting", classmethod(lambda cls, k, d="": d))
    monkeypatch.setattr(Config, "PROFILE_NAME", "someone")
    monkeypatch.setattr(Config, "YOUR_ROLE", "Software Engineer")
    assert not t.uses_customer_success_track()
    assert "Software Engineer" in t.fallback_email_body("devops")


def test_timezone_line_comes_before_the_closing_paragraph(cs):
    body = t.customer_success_body("Customer Success, US shift")
    assert body.rstrip().splitlines()[-1].lower().find("resume is attached") >= 0
    assert body.index("US, UK or European hours") < body.index("resume is attached")
