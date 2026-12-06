"""
engine/ai/clipboard.py
Copy / read the system clipboard with the standard library only (used by assisted mode).

Order: tkinter (built into Python on Windows/macOS) → OS tools (PowerShell, pbcopy/pbpaste, wl-copy, xclip).
Windows `clip.exe` is deliberately NOT used: it garbles non-ASCII text (₹, é, emoji).
Every function fails soft: copy() → False, read() → None, so callers can fall back to files.
"""

from __future__ import annotations

import shutil
import subprocess
import sys


def _tk_copy(text: str) -> bool:
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()            # hand the data to the OS clipboard before the window closes
        root.destroy()
        return True
    except Exception:
        return False


def _tk_read() -> str | None:
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        try:
            return root.clipboard_get()
        finally:
            root.destroy()
    except Exception:
        return None


def _run(cmd: list[str], data: str | None = None) -> str | None:
    try:
        res = subprocess.run(cmd, input=data, capture_output=True, text=True, encoding="utf-8", timeout=10)
        return res.stdout if res.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _os_commands() -> tuple[list[list[str]], list[list[str]]]:
    """(copy commands, read commands) to try for this OS."""
    if sys.platform.startswith("win"):
        ps = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]
        # read UTF-8 from stdin explicitly so non-ASCII text survives
        set_cmd = ps + ["$in=[Console]::In.ReadToEnd(); Set-Clipboard -Value $in"]
        get_cmd = ps + ["[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"]
        return [set_cmd], [get_cmd]
    if sys.platform == "darwin":
        return [["pbcopy"]], [["pbpaste"]]
    copies, reads = [], []
    if shutil.which("wl-copy"):
        copies.append(["wl-copy"])
        reads.append(["wl-paste", "--no-newline"])
    if shutil.which("xclip"):
        copies.append(["xclip", "-selection", "clipboard"])
        reads.append(["xclip", "-selection", "clipboard", "-o"])
    return copies, reads


def copy(text: str) -> bool:
    """Put text on the clipboard. True only if it verifiably got there."""
    if _tk_copy(text):
        return True
    copies, _ = _os_commands()
    for cmd in copies:
        if _run(cmd, text) is not None:
            return True
    return False


def read() -> str | None:
    """Current clipboard text, or None if the clipboard can't be read."""
    text = _tk_read()
    if text is not None:
        return text
    _, reads = _os_commands()
    for cmd in reads:
        out = _run(cmd)
        if out is not None:
            return out
    return None
