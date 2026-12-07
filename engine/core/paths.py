"""
engine/core/paths.py - Where your data lives. The data folder (BASE_DIR) holds .env, profiles/, session/, exports/
and assets/: this project folder, or the folder named by JOB_APPLIER_HOME. Set that in the shell (it says where .env
is), e.g. to keep your data outside the code or after a non-editable `pip install .`.
"""

import os

CODE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # project root
BASE_DIR = os.path.abspath(os.path.expanduser(os.environ.get("JOB_APPLIER_HOME", "").strip() or CODE_DIR))


def data_path(*parts: str) -> str:
    """A path inside your data folder (BASE_DIR), e.g. data_path("exports", "jobs.csv")."""
    return os.path.join(BASE_DIR, *parts)


def resolve_data_path(path: str) -> str:
    """A relative path from your settings (RESUME_PATH=assets/resume.pdf) means inside the data folder, from any cwd."""
    path = os.path.expanduser((path or "").strip())
    return os.path.normpath(path if os.path.isabs(path) else data_path(path)) if path else ""
