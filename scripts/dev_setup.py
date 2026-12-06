"""
scripts/dev_setup.py
A safe local sandbox for contributors, in one command. It creates (and never overwrites):
  · .env                       from .env.example, with DRY_RUN=true
  · profiles/dev/profile.env   a fake candidate: no real identity, no SMTP password, no logins, its own database
Then it checks that MongoDB answers. Nothing is sent: the dev profile has no password to send with,
and DRY_RUN=true previews every email instead.

Usage:
    python scripts/dev_setup.py
    job-applier --profile dev --dry-run
"""

import argparse
import re
import sys
from pathlib import Path

from engine.core.log import get_logger, setup_logging
from engine.core.paths import BASE_DIR, CODE_DIR

log = get_logger(__name__)

DEV_PROFILE = """\
# Local development profile, created by scripts/dev_setup.py.
# A fake candidate: no real identity, no SMTP password and no saved logins, so nothing can be sent or applied.
# Run with: job-applier --profile dev --dry-run
YOUR_NAME=Dev Tester
YOUR_ROLE=Software Engineer | Data Analyst
YOUR_EXPERIENCE=2 years
RELEVANT_EXPERIENCE=2 years
YOUR_SKILLS=Python, SQL, Docker, Linux
YOUR_VALUE_PROPOSITION=Builds and tests job-search automation on a local sandbox.
YOUR_LOCATION=Bengaluru, India
YOUR_MOBILE=
YOUR_LINKEDIN=
YOUR_GITHUB=

# Naukri screening answers (fake)
CURRENT_CTC=3 LPA
EXPECTED_CTC=6 LPA
NOTICE_PERIOD=Immediate
HIGHEST_QUALIFICATION=B.Tech in Computer Science
CURRENT_LOCATION=Bengaluru, India

# Never sends: example.com address, no password, preview mode
SMTP_EMAIL=dev.tester@example.com
SMTP_PASSWORD=
DRY_RUN=true

# Its own database, so your real history is never touched
MONGO_DB=job_applier_dev
"""


def _write_new(path: Path, text: str) -> bool:
    """Write text to path only if it doesn't exist yet. True when written."""
    if path.exists():
        log.info(f"  ✓ {path} already exists (left unchanged)")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    log.info(f"  + created {path}")
    return True


def create_files(base_dir: Path, code_dir: Path) -> list[Path]:
    """Create .env and profiles/dev/profile.env in base_dir. Returns the files created."""
    created = []
    example = (code_dir / ".env.example").read_text(encoding="utf-8")
    env_text, n = re.subn(r"(?m)^DRY_RUN=false\b.*$", "DRY_RUN=true   # set by scripts/dev_setup.py: preview only", example)
    if not n:
        env_text = example.rstrip("\n") + "\n\nDRY_RUN=true   # set by scripts/dev_setup.py: preview only\n"
    if _write_new(base_dir / ".env", env_text):
        created.append(base_dir / ".env")
    if _write_new(base_dir / "profiles" / "dev" / "profile.env", DEV_PROFILE):
        created.append(base_dir / "profiles" / "dev" / "profile.env")
    return created


def mongo_reachable(uri: str) -> bool:
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    try:
        MongoClient(uri, serverSelectionTimeoutMS=2000).admin.command("ping")
        return True
    except PyMongoError:
        return False


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="Create a safe local sandbox: .env (DRY_RUN=true) and a fake 'dev' profile. "
                                        "Existing files are never overwritten.").parse_args(argv)
    setup_logging("dev_setup", to_file=False)
    base, code = Path(BASE_DIR), Path(CODE_DIR)
    log.info(f"🧪 Setting up a local sandbox in {base}")
    create_files(base, code)

    from dotenv import dotenv_values

    uri = (dotenv_values(base / ".env").get("MONGO_URI") or "mongodb://localhost:27017").strip()
    if mongo_reachable(uri):
        log.info("  ✓ MongoDB is reachable")
    else:
        log.warning("  ⚠️ MongoDB is not reachable. Start one with:\n     "
                    "docker run -d --name mongodb -p 127.0.0.1:27017:27017 -v mongodb-data:/data/db --restart unless-stopped mongo:9.0")
        log.info("     (the tests that need it are skipped without it; everything else still runs)")

    log.info("\nNext steps:")
    log.info("  job-applier --profile dev --dry-run              # LinkedIn preview with the fake profile")
    log.info("  job-applier --remote-radar --profile dev --dry-run")
    log.info("  ruff check .   then   mypy   then   pytest       # the checks CI runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
