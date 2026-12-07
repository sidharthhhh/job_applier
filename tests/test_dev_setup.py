"""
scripts/dev_setup.py: a contributor's sandbox is safe (fake identity, no password, preview only, own database)
and an existing .env or profile is never overwritten. Uses a temporary data folder only.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import dev_setup  # noqa: E402


def test_creates_a_safe_sandbox_and_never_overwrites(tmp_path):
    created = dev_setup.create_files(tmp_path, ROOT)
    assert created == [tmp_path / ".env", tmp_path / "profiles" / "dev" / "profile.env"]
    env = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "DRY_RUN=true" in env and "DRY_RUN=false" not in env

    (tmp_path / ".env").write_text("MY_OWN=1\n", encoding="utf-8")
    assert dev_setup.create_files(tmp_path, ROOT) == []                       # second run: nothing replaced
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "MY_OWN=1\n"


def test_dev_profile_loads_as_a_fake_preview_only_person(tmp_path):
    dev_setup.create_files(tmp_path, ROOT)
    code = ("import json; from engine.core.config import Config; Config.load('dev'); "
            "print(json.dumps({'name': Config.YOUR_NAME, 'email': Config.SMTP_EMAIL, 'password': Config.SMTP_PASSWORD, "
            "'dry_run': Config.DRY_RUN, 'db': Config.MONGO_DB, 'keywords': Config.TARGET_ROLE_KEYWORDS}))")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    env.update(JOB_APPLIER_HOME=str(tmp_path), PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path, env=env)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got == {"name": "Dev Tester", "email": "dev.tester@example.com", "password": "", "dry_run": True,
                   "db": "job_applier_dev", "keywords": ["software engineer", "data analyst"]}
