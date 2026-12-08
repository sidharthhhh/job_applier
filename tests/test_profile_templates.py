"""Per-profile email templates: they live in profiles/<name>/email_templates.json, never in the source code."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from engine.ai import email_templates as t
from engine.core.config import Config

TPL = {
    "default_track": "main", "remote_triggers": ["remote"], "timezone_triggers": ["us shift"],
    "timezone_line": "TZLINE.",
    "tracks": {
        "main": {"title": "Alpha", "keywords": ["alpha role"], "bodies": ["Hi,\n\nMAIN {exp} {name}.\n\nClosing."],
                 "subjects": ["Plain {title} — {name}"], "subjects_remote": ["Remote {title} — {name}"],
                 "subjects_company": ["{title} at {company}"], "ai_guidance": "GUIDE-MAIN"},
        "other": {"title": "Beta", "keywords": ["beta", "beta role"], "bodies": ["OTHER body {title}"],
                  "subjects": ["Beta — {name}"], "ai_guidance": "GUIDE-OTHER"},
    },
}


@pytest.fixture
def profile(tmp_path, monkeypatch):
    def make(data, name="someone"):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        text = data if isinstance(data, str) else json.dumps(data)
        (folder / "email_templates.json").write_text(text, encoding="utf-8")
        monkeypatch.setattr(t, "PROFILES_DIR", str(tmp_path))
        monkeypatch.setattr(Config, "PROFILE_NAME", name)
        monkeypatch.setattr(Config, "YOUR_NAME", "Pat Example")
        monkeypatch.setattr(Config, "YOUR_EXPERIENCE", "Around 2 years")
        monkeypatch.setattr(Config, "YOUR_ROLE", "Software Engineer")
        t._CACHE.clear()
    yield make
    t._CACHE.clear()


def test_the_profile_file_is_used_for_body_and_subject(profile):
    profile(TPL)
    assert t.fallback_email_body("hiring").startswith("Hi,\n\nMAIN around 2 years Pat Example.")
    assert t.fallback_subject("", "hiring") == "Plain Alpha — Pat Example"


def test_track_is_picked_by_keywords_and_ties_use_the_default(profile):
    profile(TPL)
    assert t.fallback_email_body("we need a beta role") == "OTHER body Beta"
    assert t.ai_guidance("a beta role") == "GUIDE-OTHER" and t.ai_guidance("nothing") == "GUIDE-MAIN"
    assert t.fallback_email_body("alpha role and beta").startswith("Hi,")       # 1 hit each: a tie uses default_track


def test_remote_company_and_timezone_variants(profile):
    profile(TPL)
    assert t.fallback_subject("", "this is remote") == "Remote Alpha — Pat Example"
    assert t.fallback_subject("Acme", "x") in {"Plain Alpha — Pat Example", "Alpha at Acme"}
    body = t.fallback_email_body("US shift")
    assert body.index("TZLINE.") < body.index("Closing.")
    assert "TZLINE." not in t.fallback_email_body("no shift here")


@pytest.mark.parametrize("data", ["{not json", "[]", {"tracks": {}}, {"tracks": {"a": {"bodies": []}}}, {"tracks": {"a": 5}}])
def test_a_broken_or_empty_file_falls_back_to_the_generic_templates(profile, data):
    profile(data)
    assert t.profile_templates() is None
    assert "Software Engineer" in t.fallback_email_body("devops")
    assert t.fallback_subject("", "devops")


def test_a_typo_in_one_template_never_breaks_sending(profile):
    bad = {"tracks": {"a": {"bodies": ["Broken {nope}", "Good {name}"], "subjects": ["Bad {oops}", "Fine {name}"]}}}
    profile(bad)
    assert t.fallback_email_body("") == "Good Pat Example"
    assert t.fallback_subject("", "") == "Fine Pat Example"
    profile({"tracks": {"a": {"bodies": ["Only {nope}"]}}})        # nothing usable in the track: generic fallback
    assert "Software Engineer" in t.fallback_email_body("")


def test_no_file_means_generic_and_no_guidance(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(t, "PROFILES_DIR", str(tmp_path))
    monkeypatch.setattr(Config, "PROFILE_NAME", "nobody")
    monkeypatch.setattr(Config, "YOUR_ROLE", "Software Engineer")
    t._CACHE.clear()
    assert t.profile_templates() is None and t.ai_guidance("x") == ""


def test_profile_names_cannot_escape_the_profiles_folder(profile, tmp_path, monkeypatch):
    profile(TPL)
    monkeypatch.setattr(Config, "PROFILE_NAME", "../someone")
    t._CACHE.clear()
    assert t.profile_templates() is not None            # basename("../someone") = "someone": stays inside profiles/


def test_the_source_code_holds_no_personal_template_text():
    root = Path(t.__file__).resolve().parent
    for name in ("email_templates.py", "email_writer.py"):
        src = (root / name).read_text(encoding="utf-8").lower()
        for word in ("flipkart", "shopsy", "teleperformance", "sakshi", "puraviya"):
            assert word not in src, f"{name} mentions {word}"


def test_the_example_file_and_any_local_profile_files_are_valid():
    base = Path(t.PROFILES_DIR)
    files = [base / "_template" / "email_templates.example.json", *base.glob("*/email_templates.json")]
    assert files[0].is_file()
    for f in files:
        assert t._valid(json.loads(f.read_text(encoding="utf-8"))) is not None, f
        data = json.loads(f.read_text(encoding="utf-8"))
        for track in data["tracks"].values():
            for body in track["bodies"]:
                assert body.format(name="N", exp="e", title="T", company="C")
    assert os.path.isdir(base)
