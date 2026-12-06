"""
engine/core/log.py: the console shows what print() showed, each run gets a log file with timestamps and levels, and secrets
are masked in both. Fake keys are built at runtime so no key-shaped literal sits in the repo.
"""

import logging
import os
import sys
import time
from pathlib import Path

import pytest

import engine.core.log as applog
from engine.core.config import Config

GMAIL_PW = "abcd efgh ijkl mnop"
FAKE_KEYS = ["sk-" + "a1" * 12, "gsk_" + "x" * 24, "AKIA" + "Z" * 16]


@pytest.fixture
def logs(monkeypatch, tmp_path):
    """A clean logging state and settings that point log files at tmp_path; restored afterwards."""
    root = logging.getLogger(applog.APP)
    saved = (root.level, list(root.handlers))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(Config, "_ENV", dict(Config._ENV, LOG_DIR=str(tmp_path), LOG_LEVEL="INFO", LOG_TO_FILE="true"))
    monkeypatch.setattr(Config, "SMTP_PASSWORD", GMAIL_PW)
    yield tmp_path
    for h in [h for h in root.handlers if h not in saved[1]]:
        root.removeHandler(h)
        h.close()
    root.setLevel(saved[0])


def test_console_shows_the_message_only(logs, capsys):
    applog.get_logger("demo").info("[Demo] ✅ hello")
    assert capsys.readouterr().out == "[Demo] ✅ hello\n"


def test_secrets_are_masked_on_the_console(logs, capsys):
    log = applog.get_logger("demo")
    log.info(f"password {GMAIL_PW} / {GMAIL_PW.replace(' ', '')}")
    log.warning("keys: " + " ".join(FAKE_KEYS))
    log.info("db mongodb://admin:s3cretpass@mongo:27017/?authSource=admin")
    out = capsys.readouterr().out
    assert GMAIL_PW not in out and GMAIL_PW.replace(" ", "") not in out
    assert not any(k in out for k in FAKE_KEYS)
    assert out.count(applog.MASK) == 6
    assert "mongodb://admin:[redacted]@mongo:27017" in out           # user and host stay readable


def test_ordinary_text_is_left_alone():
    text = "task-scheduling-microservices, risk-assessment-dashboard, 4 years of AWS"
    assert applog.redact(text) == text


def test_each_run_gets_a_log_file_with_levels_and_masked_secrets(logs, capsys):
    path = applog.setup_logging("wellfound", "pat")
    assert os.path.dirname(path) == str(logs) and path.endswith("_wellfound_pat.log")
    log = applog.get_logger("wellfound.main")
    log.info("[Apply] applied")
    log.warning(f"[Mailer] ⚠️  login failed for {GMAIL_PW}")
    applog.setup_logging("wellfound", "pat", to_file=False)           # closes the file
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    assert lines[0].endswith("INFO    wellfound.main | [Apply] applied")
    assert "WARNING wellfound.main | [Mailer] ⚠️  login failed for [redacted]" in lines[1]
    assert capsys.readouterr().out.count("[Apply] applied") == 1     # the console still shows it once


def test_old_log_files_are_pruned_and_file_logging_can_be_off(logs, monkeypatch):
    old, recent, other = logs / "2020-01-01_000000_linkedin_default.log", logs / "recent.log", logs / "notes.txt"
    for f in (old, recent, other):
        f.write_text("x", encoding="utf-8")
    month_ago = time.time() - 30 * 86400
    os.utime(old, (month_ago, month_ago))
    os.utime(other, (month_ago, month_ago))
    monkeypatch.setitem(Config._ENV, "LOG_TO_FILE", "false")
    assert applog.setup_logging("naukri", None) is None                # LOG_TO_FILE=false: console only
    monkeypatch.setitem(Config._ENV, "LOG_TO_FILE", "true")
    applog.setup_logging("naukri", None)
    applog.setup_logging("naukri", None, to_file=False)
    assert not old.exists() and recent.exists() and other.exists()    # only .log files older than LOG_KEEP_DAYS


def test_log_level_setting(logs, monkeypatch, capsys):
    monkeypatch.setitem(Config._ENV, "LOG_LEVEL", "warning")
    applog.setup_logging("linkedin", None, to_file=False)
    log = applog.get_logger("demo")
    log.info("routine")
    log.warning("problem")
    assert capsys.readouterr().out == "problem\n"


@pytest.mark.parametrize("argv, expected", [
    (["--naukri", "--profile", "pat"], ("naukri", "pat", True)),
    (["--wellfound"], ("wellfound", None, True)),
    (["--apply-only", "--profile", "pat"], ("wellfound", "pat", True)),
    (["--remote-radar", "--status"], ("remote_radar", None, False)),          # --status: read-only, no file
    (["--company-intel", "--profile", "pat"], ("company_intel", "pat", True)),
])
def test_the_cli_starts_logging_for_the_platform_it_runs(monkeypatch, argv, expected):
    import engine.cli as main

    calls = []
    monkeypatch.setattr(main, "setup_logging", lambda platform, profile, to_file=True: calls.append((platform, profile, to_file)))
    for module in ("personal.naukri.main", "personal.wellfound.main", "engine.discovery.main", "engine.research.main"):
        monkeypatch.setattr(f"{module}.run_pipeline", lambda args: None)
    with pytest.raises(SystemExit) as stop:
        main.cli(argv)
    assert stop.value.code == 0 and calls == [expected]


def test_a_crash_is_logged_with_its_traceback_and_masked(logs, capsys):
    path = applog.setup_logging("company_intel", "pat")
    assert sys.excepthook is applog._log_uncaught
    try:
        raise ValueError(f"bad key {FAKE_KEYS[0]}")
    except ValueError as e:
        sys.excepthook(type(e), e, e.__traceback__)
    applog.setup_logging("company_intel", "pat", to_file=False)
    text = Path(path).read_text(encoding="utf-8")
    assert "CRITICAL" in text and "Traceback" in text and "ValueError: bad key [redacted]" in text
    assert FAKE_KEYS[0] not in text and FAKE_KEYS[0] not in capsys.readouterr().out
