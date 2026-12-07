"""
engine/research/setup_check.py — `--company-intel --setup`: what works, what is missing, and how to fix it.
Prints setting NAMES only, never their values.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import Callable

OK, WARN, BAD = "✅", "⚠️ ", "❌"
AI_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GROK_API_KEY", "AWS_BEARER_TOKEN_BEDROCK")


def run_checks(base, cfg, db_factory: Callable | None = None, profiles_dir: str = "profiles") -> list[tuple[str, str, str]]:
    """[(icon, what, how to fix)] for the active profile `base` (core Config) and Company Intel config `cfg`."""
    out: list[tuple[str, str, str]] = []
    out.append((OK if sys.version_info >= (3, 11) else BAD, f"Python {sys.version_info.major}.{sys.version_info.minor}",
                "Python 3.11 or newer is needed"))
    missing = [m for m in ("requests", "pymongo", "dotenv", "dns") if importlib.util.find_spec(m) is None]
    out.append((OK if not missing else BAD, "Packages installed" if not missing else f"Missing packages: {', '.join(missing)}",
                "pip install -r requirements.txt"))
    name = getattr(base, "PROFILE_NAME", "default")
    has_profile = name == "default" or os.path.isfile(os.path.join(profiles_dir, name, "profile.env"))
    out.append((OK if has_profile else WARN, f"Profile '{name}'" + ("" if has_profile else " has no profile.env"),
                "Copy profiles/_template to profiles/<name> and fill it in (your role, keywords, city)"))
    try:
        db = db_factory() if db_factory else None
        mode = "local file" if getattr(db, "local", False) else "MongoDB"
        out.append((OK if db is not None else WARN, f"Storage: {mode}" if db is not None else "Storage not checked",
                    "Research and export work with the local file; outreach needs MongoDB (docker start mongodb)"
                    if mode == "local file" else ""))
        if db is not None:
            db.close()
    except Exception as err:
        out.append((BAD, f"Storage failed: {str(err)[:70]}", "Set CI_STORAGE=local to skip MongoDB, or start it: docker start mongodb"))
    has_ai = any(getattr(base, k, "") or os.environ.get(k) for k in AI_KEYS) or bool(getattr(base, "ENABLE_OLLAMA", False))
    out.append((OK if has_ai else WARN, "An AI provider key is set" if has_ai else "No AI provider key found",
                "Optional: research works without it (add --no-ai). Add one key to get summaries and email drafts"))
    smtp = bool(getattr(base, "SMTP_EMAIL", "") and getattr(base, "SMTP_PASSWORD", ""))
    out.append((OK if smtp else WARN, "Email sending is configured" if smtp else "Email sending is not configured",
                "Only needed for --outreach --send. Set SMTP_EMAIL and SMTP_PASSWORD in your profile.env"))
    city = getattr(cfg, "CITY", "")
    out.append((OK if city else WARN, f"City: {city}" if city else "No city set (companies from anywhere)",
                "Optional: CI_CITY=Bengaluru in your profile.env, or --city"))
    return out


def print_report(rows: list[tuple[str, str, str]], log) -> bool:
    """Logs the report; True when nothing blocks a research run (no ❌)."""
    log.info("")
    log.info("[Setup] Company Intel check")
    for icon, what, fix in rows:
        log.info(f"  {icon} {what}" + (f"\n       → {fix}" if fix and icon != OK else ""))
    ok = all(icon != BAD for icon, _, _ in rows)
    log.info("")
    log.info("[Setup] " + ("Ready: try  python main.py --company-intel --limit 5 --no-ai"
                           if ok else "Fix the ❌ items above, then run --setup again"))
    return ok
