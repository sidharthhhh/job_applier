"""
engine/core/run_lock.py
Parallel runs: different profiles and different platforms run side by side, each in its own terminal.

Only two runs of the SAME platform for the SAME profile can't: they would share one browser profile folder
(LinkedIn's Chrome profile can't be opened twice), one saved login and one apply queue. So the second one waits
for the first to finish and then starts by itself. In Docker / cron (NON_INTERACTIVE=true) it exits instead, so
scheduled runs never pile up.

The lock is an operating-system file lock on session/.locks/<platform>-<profile>.lock. The system releases it
when the run ends, also when it crashes or its terminal is closed, so a lock is never left behind.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import IO

from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger(__name__)

LOCK_DIR = Path(os.environ.get("JOB_APPLIER_LOCK_DIR") or data_path("session", ".locks"))
WAIT_POLL_SECONDS = 5.0
WAIT_NOTE_SECONDS = 60.0
_NAMES = {"linkedin": "LinkedIn", "naukri": "Naukri", "wellfound": "Wellfound", "remote_radar": "Remote Radar",
          "company_intel": "Company Intel", "x": "X"}
_held: dict[str, IO[str]] = {}


def profile_name(profile: str | None) -> str:
    """The profile a run is for, the way the config resolves it: --profile, else PROFILE=, else default."""
    return (profile or os.environ.get("PROFILE") or "default").strip().lower() or "default"


def _key(platform: str, profile: str | None) -> str:
    return re.sub(r"[^a-z0-9_-]+", "_", f"{platform}-{profile_name(profile)}".lower())


def _try_lock(fh: IO[str]) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh: IO[str]) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _holder(key: str) -> str:
    """'PID 1234, started 10:42' for the run holding the lock (from its note next to the lock)."""
    try:
        note = json.loads((LOCK_DIR / f"{key}.json").read_text(encoding="utf-8"))
        started = datetime.fromisoformat(note["started"]).strftime("%H:%M")
        return f"PID {note['pid']}, started {started}"
    except (OSError, ValueError, KeyError, TypeError):
        return "another terminal"


def _non_interactive() -> bool:
    try:
        from engine.core.config import Config
        return Config.is_non_interactive()
    except Exception:
        return (os.environ.get("NON_INTERACTIVE") or "").strip().lower() in ("1", "true", "yes")


def hold_run_lock(platform: str, profile: str | None = None, wait: bool | None = None) -> bool:
    """
    Take this platform + profile for the rest of the run (released when the process ends, or by
    release_run_lock). While another run holds it: wait for it (wait=None: wait unless NON_INTERACTIVE), or
    return False. Taking it again in the same run is free.
    """
    key = _key(platform, profile)
    if key in _held:
        return True
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    fh = open(LOCK_DIR / f"{key}.lock", "a+", encoding="utf-8")       # noqa: SIM115  (held until the run ends)
    name, prof = _NAMES.get(platform, platform), profile_name(profile)
    wait = (not _non_interactive()) if wait is None else wait
    started = noted = time.monotonic()
    announced = False
    while not _try_lock(fh):
        if not wait:
            fh.close()
            log.warning(f"[Run] ⏭️  {name} for profile '{prof}' is already running ({_holder(key)}): "
                        "this run exits. Different profiles and platforms can run at the same time.")
            return False
        now = time.monotonic()
        if not announced:
            log.info(f"[Run] ⏳ {name} for profile '{prof}' is already running in another terminal "
                     f"({_holder(key)}). This run starts by itself when that one ends (Ctrl+C to cancel).")
            announced = True
            noted = now
        elif now - noted >= WAIT_NOTE_SECONDS:
            log.info(f"[Run] ⏳ Still waiting for the other {name} run for '{prof}' ({int(now - started)}s)…")
            noted = now
        time.sleep(WAIT_POLL_SECONDS)
    if announced:
        log.info(f"[Run] ▶️  The other {name} run for '{prof}' ended: starting now.")
    _held[key] = fh
    try:
        (LOCK_DIR / f"{key}.json").write_text(json.dumps({"pid": os.getpid(), "started": datetime.now().isoformat()}),
                                              encoding="utf-8")
    except OSError:
        pass
    return True


def release_run_lock(platform: str, profile: str | None = None) -> None:
    """Give the lock back before the run ends (the process ending does the same)."""
    fh = _held.pop(_key(platform, profile), None)
    if fh is not None:
        _unlock(fh)
        fh.close()
