"""
engine/atsapply/evidence.py — what the page looked like when a job was not applied, so it can be fixed precisely.

    folder = save_evidence(tab, job, result, profile)     # exports/ats_debug/<profile>/<time>_<company>_<status>/

Each folder has page.png (a full-page screenshot), page.html (+ frame_<n>.html for embedded forms) and info.json:
the job, the final address, the outcome and why, the questions left, and what the page offered (forms, frames,
buttons). Your answers are not written to info.json; the screenshot shows the form as it was (your name, email…),
so the folder stays on this computer: exports/ is never committed. The newest KEEP folders are kept.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from engine.core.log import get_logger

log = get_logger("ats_apply")

ROOT = Path(__file__).resolve().parents[2] / "exports" / "ats_debug"
KEEP = 60

_PAGE_FACTS_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  const label = e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 60);
  return {
    title: document.title,
    forms: [...document.forms].map(f => ({id: f.id, action: f.getAttribute('action') || '', visible: vis(f),
      fields: f.querySelectorAll('input:not([type=hidden]), textarea, select').length,
      file: !!f.querySelector('input[type=file]')})),
    buttons: [...document.querySelectorAll('button, input[type=submit], input[type=button], [role=button], a[class*="btn" i]')]
      .filter(vis).map(label).filter(Boolean).slice(0, 40),
    file_inputs: document.querySelectorAll('input[type=file]').length,
    password_inputs: document.querySelectorAll('input[type=password]').length,
  };
}"""


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")[:40] or "job"


def _prune(folder: Path) -> None:
    runs = sorted((p for p in folder.iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in runs[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)


def save_evidence(tab, job: dict, result: dict, profile: str) -> Path | None:
    """Screenshot, HTML and facts of `tab` for a job that ended not applied. None when the tab is gone."""
    try:
        if tab is None or tab.is_closed():
            return None
        base = ROOT / _slug(profile or "default")
        folder = base / f"{datetime.now():%Y%m%d_%H%M%S}_{_slug(str(job.get('company') or ''))}_{result.get('status')}"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            tab.screenshot(path=str(folder / "page.png"), full_page=True, timeout=15000)
        except Exception:
            pass
        frames = []
        try:
            (folder / "page.html").write_text(tab.content(), encoding="utf-8")
            for i, frame in enumerate([f for f in tab.frames[1:] if not f.is_detached()][:6], 1):
                try:
                    (folder / f"frame_{i}.html").write_text(frame.content(), encoding="utf-8")
                    frames.append({"n": i, "url": frame.url})
                except Exception:
                    continue
        except Exception:
            pass
        try:
            facts = tab.evaluate(_PAGE_FACTS_JS) or {}
        except Exception:
            facts = {}
        info = {
            "when": datetime.now().isoformat(timespec="seconds"),
            "job": {k: job.get(k) for k in ("title", "company", "board", "url", "source", "location")},
            "final_url": tab.url,
            "status": result.get("status"), "message": result.get("message"),
            "missing": result.get("missing") or [],
            "questions": [q.get("question") for q in result.get("asked") or [] if isinstance(q, dict)],
            "frames": frames, "page": facts,
        }
        (folder / "info.json").write_text(json.dumps(info, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        _prune(base)
        return folder
    except Exception as err:
        log.debug(f"evidence not saved: {err}")
        return None
