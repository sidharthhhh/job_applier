"""
One data folder: .env, profiles/, session/, exports/ and relative paths from your settings (RESUME_PATH) all
live in paths.BASE_DIR — the project folder, or JOB_APPLIER_HOME — whatever the current directory is.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import engine.core.config as config_mod
import engine.core.paths as paths
from engine.core.config import Config

ROOT = Path(__file__).resolve().parent.parent


def test_the_project_folder_is_the_default_data_folder():
    assert Path(paths.CODE_DIR) == ROOT            # the project root, not engine/core/ where the module lives
    if not os.environ.get("JOB_APPLIER_HOME"):
        assert paths.BASE_DIR == paths.CODE_DIR
    assert os.path.join(paths.BASE_DIR, ".env") == config_mod.ROOT_ENV_PATH


def test_relative_paths_from_settings_are_inside_the_data_folder(tmp_path):
    resolve = paths.resolve_data_path
    assert resolve("assets/resume.pdf") == os.path.normpath(os.path.join(paths.BASE_DIR, "assets", "resume.pdf"))
    assert resolve(str(tmp_path / "cv.pdf")) == os.path.normpath(str(tmp_path / "cv.pdf"))    # absolute: as written
    assert resolve("") == "" and resolve("   ") == ""
    assert not Config.RESUME_PATH or os.path.isabs(Config.RESUME_PATH)


def test_job_applier_home_moves_every_data_path(tmp_path):
    home = tmp_path / "my data"
    (home / "profiles" / "pat").mkdir(parents=True)
    (home / ".env").write_text("YOUR_NAME=Home Person\n", encoding="utf-8")
    (home / "profiles" / "pat" / "profile.env").write_text("YOUR_NAME=Pat\nRESUME_PATH=cv/pat.pdf\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    code = ("import json; import engine.core.paths as paths; from engine.core.config import Config; "
            "first = Config.YOUR_NAME; Config.load('pat'); "
            "import engine.ai.providers.assisted as a, engine.research.main as ci, engine.discovery.main as rr; "
            "import personal.naukri.session.session_manager as ns, personal.wellfound.session.session_manager as ws; "
            "print(json.dumps({'base': paths.BASE_DIR, 'first': first, 'name': Config.YOUR_NAME, "
            "'resume': Config.RESUME_PATH, 'session': Config.get_session_dir(), 'assisted': str(a.EXPORT_ROOT), "
            "'exports': str(ci.EXPORT_DIR), 'radar_csv': str(rr.EXPORT_CSV), 'naukri': str(ns.SESSION_DIR), "
            "'wellfound': str(ws.SESSION_DIR)}))")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    env.update(JOB_APPLIER_HOME=str(home), PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=elsewhere, env=env)
    assert out.returncode == 0, out.stderr
    got = {k: Path(v) if k not in ("first", "name") else v
           for k, v in json.loads(out.stdout.strip().splitlines()[-1]).items()}

    assert got["base"] == home
    assert got["first"] == "Home Person" and got["name"] == "Pat"        # .env and profiles/ from the data folder
    assert got["resume"] == home / "cv" / "pat.pdf"                      # relative to the data folder, not the cwd
    assert got["session"] == home / "session" / "pat"
    assert got["assisted"] == home / "exports" / "assisted"
    assert got["exports"] == home / "exports"
    assert got["radar_csv"] == home / "exports" / "remote_contract_jobs.csv"
    assert got["naukri"] == home / "session" / "naukri"            # every saved login lives in session/
    assert got["wellfound"] == home / "session" / "wellfound"
