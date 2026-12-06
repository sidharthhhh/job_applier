"""Naukri limit detection (no false positives from job descriptions) and CLI wiring."""

import pytest


@pytest.mark.parametrize(
    "text, is_limit",
    [
        ("Your daily quota is expired. Please try tomorrow.", True),
        ("You have reached your daily application limit", True),
        ("Daily apply limit exceeded", True),
        ("Maximum application limit reached", True),
        # Job-description wording that must NOT stop the run (regression)
        ("Design APIs that handle rate limit exceeded errors.", False),
        ("Monitor daily limit of log ingestion; quota exceeded alerts in Prometheus.", False),
        ("Connection limit reached for the database pool during load tests", False),
    ],
)
def test_naukri_limit_regex(text, is_limit):
    from personal.naukri.scraper.auto_apply import _LIMIT_RE

    assert bool(_LIMIT_RE.search(text)) is is_limit


def test_root_cli_parses_platform_flags():
    import engine.cli as main

    args = main.parse_args(["--naukri", "--profile", "x", "--k8s", "--dry-run", "--limit", "5"])
    assert args.naukri and args.kubernetes and args.dry_run and args.limit == 5
    args = main.parse_args(["--remote-radar", "--sources", "himalayas", "--title", "devops", "--open"])
    assert args.remote_radar and args.sources == "himalayas" and args.title == "devops" and args.open


def test_naukri_cli_standalone():
    from personal.naukri.main import parse_args

    args = parse_args(["--apply-only", "--limit", "3", "--no-email"])
    assert args.apply_only and args.limit == 3 and args.no_email


def test_remote_radar_cli_standalone():
    from engine.discovery.main import parse_args

    args = parse_args(["--scrape-only", "--sources", "remotive,jobicy", "--k8s"])
    assert args.scrape_only and args.sources == "remotive,jobicy" and args.kubernetes


def test_session_dirs_overridable(monkeypatch, tmp_path):
    """Docker relies on these env overrides to keep cookies on mounted volumes."""
    import importlib

    monkeypatch.setenv("NAUKRI_SESSION_DIR", str(tmp_path / "naukri"))
    monkeypatch.setenv("WELLFOUND_SESSION_DIR", str(tmp_path / "wellfound"))
    import personal.naukri.session.session_manager as ns
    import personal.wellfound.session.session_manager as ws

    assert importlib.reload(ns).SESSION_DIR == tmp_path / "naukri"
    assert importlib.reload(ws).SESSION_DIR == tmp_path / "wellfound"
    monkeypatch.delenv("NAUKRI_SESSION_DIR")
    monkeypatch.delenv("WELLFOUND_SESSION_DIR")
    importlib.reload(ns)
    importlib.reload(ws)


def test_linkedin_profile_dir_override(monkeypatch, tmp_path):
    from engine.core.config import Config

    monkeypatch.setattr(Config, "PROFILE_NAME", "someone")
    monkeypatch.setenv("LINKEDIN_CHROME_PROFILE_DIR", str(tmp_path))
    assert Config.get_chrome_profile_dir() == str(tmp_path / "someone")
