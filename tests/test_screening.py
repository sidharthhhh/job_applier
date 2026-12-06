"""Naukri screening answers must come from the profile — never hardcoded or misread."""

import pytest

from engine.core.config import Config
from personal.naukri.scraper.auto_apply import (
    _resolve_skill_experience,
    _word_based_screening_answer,
)


def answer(question: str, c: dict) -> str:
    """Same order the live engine uses: per-skill years first, then deterministic rules."""
    yrs = _resolve_skill_experience(question.lower(), c)
    return yrs if yrs is not None else _word_based_screening_answer(question, c, {})


@pytest.mark.parametrize(
    "notice, days, immediate",
    [
        ("Immediate", "0", True),
        ("Immediate joiner", "0", True),
        ("15 days", "15", False),
        ("30 days", "30", False),
        ("1 month", "30", False),
        ("2 months", "60", False),
        ("", "", False),
    ],
)
def test_notice_period_parsing(monkeypatch, candidate, notice, days, immediate):
    monkeypatch.setattr(Config, "NOTICE_PERIOD", notice)
    c = Config.screening_profile()
    assert c["notice_days"] == days
    assert c["immediate_joiner"] is immediate


def test_numbers_extracted_from_profile(candidate):
    assert candidate["current_ctc_num"] == "3"
    assert candidate["expected_ctc_num"] == "6"
    assert candidate["exp_years"] == "2"
    assert candidate["mobile_10"] == "9000000000"
    assert candidate["first_name"] == "Test" and candidate["last_name"] == "Candidate"


@pytest.mark.parametrize(
    "question, expected",
    [
        ("Current CTC?", "3 LPA"),
        ("Current CTC in lakhs (number)", "3"),
        ("Expected CTC in LPA (number)", "6"),
        ("Notice period in days?", "0"),
        ("Are you an immediate joiner?", "Yes"),
        ("Are you currently serving notice?", "No, I am an immediate joiner."),
        ("Highest qualification?", "B.Tech in Electronics and Communication"),
        ("What is your current location?", "Bahadurgarh, Haryana (Delhi NCR)"),
        ("Offers in hand?", "0"),
        ("Have you previously applied to us?", "No"),
        ("Do you have PF in current company?", "Yes"),
        ("Mobile number (10 digits)", "9000000000"),
        ("What is your current company name?", "Available on request"),
    ],
)
def test_deterministic_answers(candidate, question, expected):
    assert answer(question, candidate) == expected


@pytest.mark.parametrize(
    "question, expected",
    [
        ("Total years of experience?", "2"),          # regression: was misread as a skill → "1"
        ("Years of experience?", "2"),
        ("How many years of experience in Kubernetes?", "2"),   # in YOUR_SKILLS
        ("How many years of experience in DevOps?", "2"),       # regression: role word counts
        ("Experience with Terraform (years)?", "2"),
        ("How many years of experience in Java?", "1"),         # not in profile → OTHER_SKILL_YEARS
    ],
)
def test_experience_answers(candidate, question, expected):
    got = answer(question, candidate)
    assert got.split()[0] == expected


def test_relocation_checked_before_notice(candidate):
    # regression: "join" used to route this to the notice-period answer
    assert answer("Are you willing to relocate and join in Pune?", candidate).startswith("Yes, willing to relocate")


def test_no_personal_defaults_leak_when_profile_empty(monkeypatch, candidate):
    for key in ("CURRENT_CTC", "EXPECTED_CTC", "CURRENT_LOCATION", "HIGHEST_QUALIFICATION"):
        monkeypatch.setattr(Config, key, "")
    c = Config.screening_profile()
    assert answer("Current CTC?", c) == ""
    assert answer("What is your current location?", c) == ""
    assert set(Config.missing_screening_fields()) >= {"CURRENT_CTC", "EXPECTED_CTC", "CURRENT_LOCATION", "HIGHEST_QUALIFICATION"}
