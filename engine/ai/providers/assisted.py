"""
engine/ai/providers/assisted.py
Assisted AI mode: use YOUR ChatGPT / Claude / Gemini account in the browser, no API key.

The app builds the prompt (job post / company research from MongoDB / your profile), copies it to the
clipboard and opens the chat site. YOU paste it, send it and copy the answer; the app reads the answer back,
cleans it, checks it with the guardrails and continues. Every answer is checked again by the normal
email/outreach validators afterwards.

Rules:
  · the chat websites are NEVER automated (no typing into them, no reading their pages) — a person does that
  · only drafting tasks (ASSISTED_FOR: email, outreach, summary, radar = X Radar's analysis / why / replies) —
    never live-apply steps
  · never runs without a person at the keyboard (NON_INTERACTIVE / no terminal → unavailable)
"""

from __future__ import annotations

import re
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from engine.ai import clipboard
from engine.ai.guardrails import output_problems
from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger(__name__)

SITES = {"chatgpt": "https://chatgpt.com/", "claude": "https://claude.ai/new", "gemini": "https://gemini.google.com/app"}
SITE_NAMES = {"chatgpt": "ChatGPT", "claude": "Claude", "gemini": "Gemini"}
EXPORT_ROOT = Path(data_path("exports", "assisted"))
JSON_PURPOSES = {"outreach", "summary", "radar"}
_DATA_PURPOSES = {"summary", "radar"}            # answers about third-party text may quote its links and emails
MAX_ATTEMPTS = 5

FOOTER_TEXT = ("\n\nIMPORTANT: Reply with ONLY the requested output — no introduction, no explanation, "
               "no markdown formatting and no code block.")
FOOTER_JSON = ("\n\nIMPORTANT: Reply with ONLY the JSON object — no introduction, no explanation and no code block.")

_lock = threading.RLock()
class _RunState(TypedDict):
    count: int
    stopped: bool
    consented: bool
    limit_notice: bool
    run_dir: Path | None


_state: _RunState = {"count": 0, "stopped": False, "consented": False, "limit_notice": False, "run_dir": None}


def reset() -> None:
    """New run / tests."""
    with _lock:
        _state.update({"count": 0, "stopped": False, "consented": False, "limit_notice": False, "run_dir": None})


# ── Answer cleaning ─────────────────────────────────────────
_FILLER_START = re.compile(r"^\s*(?:sure|certainly|of course|absolutely|okay|ok|great)\b[^\n]*\n+"
                           r"|^\s*here(?:'s| is| are)\b[^\n]*:\s*\n+", re.I)
_FILLER_END = re.compile(r"\n+\s*(?:let me know|i hope this|hope this helps|feel free to|would you like)\b[^\n]*\s*$", re.I)


def clean_answer(raw: str, purpose: str = "general") -> str:
    """Strip chat-site packaging: code fences, 'Sure! Here's…', **bold**, headings, 'Let me know…'."""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ").strip()
    if purpose in JSON_PURPOSES:
        fenced = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S | re.I)
        if fenced:
            text = fenced.group(1).strip()
        starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
        end = max(text.rfind("}"), text.rfind("]"))
        if starts and end > min(starts):
            text = text[min(starts): end + 1]
        return text.strip()
    text = re.sub(r"^```[a-zA-Z]*\s*$", "", text, flags=re.M)          # fence lines
    for _ in range(2):
        text = _FILLER_START.sub("", text, count=1).strip()
        text = _FILLER_END.sub("", text).strip()
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)                         # **bold**
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)                    # # headings
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def check_answer(text: str, purpose: str = "general") -> list[str]:
    """Quick guardrail pass before accepting; the caller's own validators run again afterwards."""
    if not text.strip():
        return ["empty answer"]
    if purpose in JSON_PURPOSES:
        import json
        try:
            json.loads(text)
        except ValueError:
            return ["not valid JSON — copy the whole answer (or ask the chat to reply with only the JSON)"]
        if purpose == "radar":
            # Nested JSON about posts (quotes, links, "}}"): X Radar checks every field of it in code afterwards
            from engine.ai.guardrails import contains_secret
            return ["contains a secret / credential"] if contains_secret(text) else []
        return output_problems(text, min_words=2, max_words=2000, allow_links=purpose in _DATA_PURPOSES,
                               allow_emails=purpose in _DATA_PURPOSES)
    return output_problems(text, min_words=2, max_words=800)


# ── Interaction ─────────────────────────────────────────────
def _run_dir() -> Path:
    path = _state["run_dir"]
    if path is None:
        path = _state["run_dir"] = EXPORT_ROOT / datetime.now().strftime("%Y%m%d_%H%M%S")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_pasted() -> str:
    log.info("    Paste the answer below, then type END on its own line and press Enter:")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if line.strip().upper() == "END":
            break
        lines.append(line)
    return "\n".join(lines)


def _consent(cfg) -> bool:
    if _state["consented"]:
        return True
    site = SITE_NAMES[cfg.ASSISTED_SITE]
    log.info(f"\n[Assisted] You'll paste prompts into {site} ({SITES[cfg.ASSISTED_SITE]}) and copy the answers back.\n"
          f"           The prompts contain your profile and the job/company text, and will be saved in your {site} history.\n"
          "           Nothing is typed into the website by this app — you stay in control.")
    try:
        ans = input("[Assisted] Continue? [Y/n] ").strip().lower()
    except EOFError:
        ans = "n"
    if ans in ("n", "no", "q"):
        _state["stopped"] = True
        log.info("[Assisted] Off for this run — using the next provider / templates.")
        return False
    _state["consented"] = True
    return True


def generate(prompt: str, cfg, purpose: str = "general", label: str = "") -> str | None:
    """Show one prompt to the person and return their (cleaned, checked) answer, or None to move on."""
    with _lock:
        if _state["stopped"] or purpose not in cfg.ASSISTED_FOR or not cfg.assisted_available():
            return None
        if _state["count"] >= cfg.ASSISTED_MAX_PER_RUN:
            if not _state["limit_notice"]:
                _state["limit_notice"] = True
                log.info(f"[Assisted] Reached ASSISTED_MAX_PER_RUN={cfg.ASSISTED_MAX_PER_RUN} — no more prompts this run.")
            return None
        if not _consent(cfg):
            return None
        _state["count"] += 1
        n = _state["count"]
        full_prompt = prompt + (FOOTER_JSON if purpose in JSON_PURPOSES else FOOTER_TEXT)
        site, site_name = cfg.ASSISTED_SITE, SITE_NAMES[cfg.ASSISTED_SITE]

        log.info(f"\n──────── Assisted AI [{n}] {label or purpose} ────────")
        mode = cfg.ASSISTED_INPUT
        prompt_file = answer_file = None
        if mode != "file" and clipboard.copy(full_prompt):
            log.info(f" ✅ Prompt copied to your clipboard ({len(full_prompt):,} characters).")
        else:
            if mode != "file":
                log.warning(" ⚠️  Couldn't use the clipboard — using files instead.")
                mode = "file"
            prompt_file = _run_dir() / f"{n:03d}_prompt.txt"
            answer_file = _run_dir() / f"{n:03d}_answer.txt"
            prompt_file.write_text(full_prompt, encoding="utf-8")
            log.info(f" 📄 Prompt saved to: {prompt_file}")
        if cfg.ASSISTED_OPEN_BROWSER:
            try:
                webbrowser.open(SITES[site], new=2)
                log.info(f" 🌐 Opened {SITES[site]}")
            except Exception:
                log.info(f" 🌐 Open {SITES[site]} in your browser")
        log.info(f" 1. Paste the prompt into a NEW {site_name} chat and send it.")
        if mode == "file":
            log.info(f" 2. Save the whole answer as: {answer_file}")
            log.info(" 3. Press Enter here.   (p = paste here instead · s = skip · q = stop assisted mode)")
        else:
            log.info(" 2. Copy the whole answer (the copy button under the reply).")
            log.info(" 3. Press Enter here.   (p = paste here instead · s = skip · q = stop assisted mode)")

        for _ in range(MAX_ATTEMPTS):
            try:
                choice = input(" > ").strip().lower()
            except EOFError:
                return None
            if choice == "s":
                log.info(" ⏭️  Skipped — using the next provider / template.")
                return None
            if choice == "q":
                _state["stopped"] = True
                log.info(" ⏹️  Assisted mode stopped for this run.")
                return None
            if choice == "p":
                raw = _read_pasted()
            elif mode == "file":
                raw = answer_file.read_text(encoding="utf-8") if answer_file and answer_file.exists() else ""
                if not raw:
                    log.info(f" ⏳ No answer file yet at {answer_file}")
                    continue
            else:
                raw = clipboard.read() or ""
            if not raw.strip() or raw.strip() in (full_prompt.strip(), prompt.strip()):
                log.info(" 📋 That's still the prompt (or empty) — copy the ANSWER first, then press Enter.")
                continue

            text = clean_answer(raw, purpose)
            problems = check_answer(text, purpose)
            if problems:
                log.info(f" 🛡️  Guardrails rejected this answer: {'; '.join(problems)}")
                log.info("    Ask the chat to fix it (or regenerate), copy the new answer and press Enter · p · s · q")
                continue
            words = len(text.split())
            log.info(f" 📋 Answer received ({words} words) — 🛡️ guardrails OK")
            log.info("    " + text[:600].replace("\n", "\n    ") + (" …" if len(text) > 600 else ""))
            if cfg.ASSISTED_AUTO_ACCEPT:
                return text
            try:
                ok = input(" Use this answer? [Y = yes · r = use a different answer · s = skip] ").strip().lower()
            except EOFError:
                return None
            if ok in ("", "y", "yes"):
                return text
            if ok == "s":
                return None
            log.info(" Copy the other answer and press Enter (or p / s / q).")
        log.info(" ⏭️  Too many attempts — moving on.")
        return None
