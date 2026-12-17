"""
engine/core/log.py - logging for every platform.

  log = get_logger(__name__)               # in each module, instead of print()
  setup_logging("wellfound", profile)      # once per run, at the entry point

The console shows the same text print() showed. setup_logging() adds a log file for the run (timestamps and
levels) in logs/ of your data folder. Secrets are masked on the console AND in the file: passwords, API keys
and tokens from your settings, key-shaped strings (sk-…, AKIA…, gsk_…) and Mongo URI passwords.

Settings (.env / profile / shell):
  LOG_LEVEL=INFO        WARNING shows only problems
  LOG_TO_FILE=true      false = console only
  LOG_KEEP_DAYS=14      older log files are deleted at the start of a run
  LOG_DIR=              default: logs/ in your data folder
This module imports nothing from the project at load time: engine/core/config.py itself logs through it.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime

APP = "job_applier"
MASK = "[redacted]"
_root = logging.getLogger(APP)


# ── Redaction ───────────────────────────────────────────────
def _mask_match(m) -> str:
    found = m.group(0)
    if found.startswith("mongodb"):                       # keep scheme and user: mongodb://user:[redacted]@
        scheme, _, rest = found.partition("://")
        return f"{scheme}://{rest.split(':', 1)[0]}:{MASK}@"
    return MASK


def redact(text: str) -> str:
    """`text` with every known secret masked (values from your settings + key-shaped strings)."""
    if not text:
        return text
    try:
        from engine.ai.guardrails import SECRET_SHAPES, configured_secrets
    except Exception:            # partly imported (a module logging while it loads): nothing to compare against yet
        return text
    text = SECRET_SHAPES.sub(_mask_match, text)
    for secret in sorted(configured_secrets(), key=len, reverse=True):
        text = text.replace(secret, MASK)
        if " " in secret:                                  # Gmail app passwords are written with spaces
            text = text.replace(secret.replace(" ", ""), MASK)
    return text


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        record.where = record.name.removeprefix(APP + ".")     # "personal.wellfound.main", not "job_applier.personal.…"
        return redact(super().format(record))


# ── Handlers ────────────────────────────────────────────────
CONSOLE_ONLY = {"console_only": True}     # log.info(msg, extra=CONSOLE_ONLY): shown, never written to the log file


class _NotConsoleOnly(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not getattr(record, "console_only", False)


class _Console(logging.StreamHandler):
    """Writes to whatever sys.stdout is at that moment (a UTF-8 reconfigured stream, pytest's capture), as print did."""

    def __init__(self) -> None:
        logging.Handler.__init__(self)

    @property
    def stream(self):
        return sys.stdout


def _ensure_console() -> None:
    if any(isinstance(h, _Console) for h in _root.handlers):
        return
    console = _Console()
    console.setFormatter(_RedactingFormatter("%(message)s"))
    _root.addHandler(console)
    _root.setLevel(logging.INFO)
    _root.propagate = False      # never mixed into third-party logging (httpx, urllib3…) or pytest's root logger


def get_logger(name: str) -> logging.Logger:
    """The logger for a module: get_logger(__name__)."""
    _ensure_console()
    return logging.getLogger(f"{APP}.{name}")


log = get_logger(__name__)


# ── Per-run setup ───────────────────────────────────────────
def _setting(key: str, default: str) -> str:
    try:
        from engine.core.config import Config
        return Config.setting(key, default)
    except Exception:
        return os.environ.get(key) or default


def _prune(folder: str, keep_days: float) -> None:
    cutoff = time.time() - keep_days * 86400
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if name.endswith(".log") and os.path.isfile(path) and os.path.getmtime(path) < cutoff:
            try:
                os.remove(path)
            except OSError:
                pass             # open in another run (Windows): next time


def _log_uncaught(kind, value, tb) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, value, tb)
        return
    _root.critical("Unexpected error — the full traceback is in this run's log file", exc_info=(kind, value, tb))


def setup_logging(platform: str, profile: str | None = None, to_file: bool = True) -> str | None:
    """
    Once per run: the level from LOG_LEVEL and, unless LOG_TO_FILE=false (or to_file=False), a log file named
    <date>_<time>_<platform>_<profile>.log. Unexpected crashes are logged with their traceback. Returns the file.
    """
    _ensure_console()
    _root.setLevel(getattr(logging, _setting("LOG_LEVEL", "INFO").upper(), logging.INFO))
    for handler in [h for h in _root.handlers if isinstance(h, logging.FileHandler)]:
        _root.removeHandler(handler)
        handler.close()
    sys.excepthook = _log_uncaught
    if not to_file or _setting("LOG_TO_FILE", "true").lower() in ("0", "false", "no", "off"):
        return None

    from engine.core.paths import data_path
    folder = _setting("LOG_DIR", "") or data_path("logs")
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in f"{platform}_{profile or 'default'}")
    path = os.path.join(folder, f"{datetime.now():%Y-%m-%d_%H%M%S}_{safe}.log")
    try:
        os.makedirs(folder, exist_ok=True)
        try:
            keep = float(_setting("LOG_KEEP_DAYS", "14"))
        except ValueError:
            keep = 14.0
        _prune(folder, keep)
        file_handler = logging.FileHandler(path, encoding="utf-8", delay=True)
    except OSError as e:
        log.warning(f"[Log] ⚠️  No log file for this run ({e}); the console still shows everything.")
        return None
    file_handler.setFormatter(_RedactingFormatter("%(asctime)s %(levelname)-7s %(where)s | %(message)s",
                                                  "%Y-%m-%d %H:%M:%S"))
    file_handler.addFilter(_NotConsoleOnly())
    _root.addHandler(file_handler)
    return path
