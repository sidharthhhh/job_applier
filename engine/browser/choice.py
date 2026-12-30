"""
engine/browser/choice.py — which browser the bots open, and how light it runs.

    BROWSER=chrome | msedge | brave | chromium   (default chrome; --browser NAME for one run)
    BROWSER_PATH=                                 the browser's program file, when it isn't found by itself
    BROWSER_LOW_MEMORY=true                       background features off (extensions, sync, translate, updates…)
    BROWSER_BLOCK_IMAGES=false                    true: no images or video on Naukri / Wellfound (saves the most RAM;
                                                  leave off if a site shows you an image check to solve)

Every bot opens the browser through launch_persistent() (a saved profile: LinkedIn, X, career sites) or
launch_browser() (a fresh one with saved cookies: Naukri, Wellfound). When the chosen browser can't start, Playwright's
own Chromium is used and the log says so. Each browser keeps its own profile folder (`chrome_profile_msedge`…), so
switching never breaks the login saved in another one; Chrome keeps the existing folders.
All four are built on Chromium, so they use about the same memory: BROWSER_LOW_MEMORY and BROWSER_BLOCK_IMAGES are
what save RAM. Nothing here hides automation or gets past a bot check.
"""

from __future__ import annotations

import os
import shutil
from typing import Any

from engine.core.log import get_logger

log = get_logger(__name__)

BROWSERS = ("chrome", "msedge", "brave", "chromium")
_ALIASES = {"google chrome": "chrome", "google-chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge",
            "ms edge": "msedge", "brave browser": "brave", "playwright": "chromium", "bundled": "chromium"}
_NAMES = {"chrome": "Chrome", "msedge": "Edge", "brave": "Brave", "chromium": "Chromium"}

# Background work a bot's window never needs (each is a Chromium switch; none changes how a page looks)
LOW_MEMORY_ARGS = [
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-sync",
    "--disable-default-apps",
    "--disable-component-update",
    "--no-first-run",
    "--no-default-browser-check",
    "--process-per-site",
    "--disable-features=Translate,MediaRouter,OptimizationHints,AutofillServerCommunication",
]

_override = ""                                    # --browser NAME for this run


def _setting(key: str, default: str) -> str:
    try:
        from engine.core.config import Config
        return str(Config.setting(key, default) or default)
    except Exception:
        return default


def set_browser(name: str | None) -> None:
    """--browser NAME: this run's browser, over BROWSER."""
    global _override
    _override = normalize(name) if name else ""


def normalize(name: str | None) -> str:
    raw = " ".join(str(name or "").strip().lower().split())
    raw = _ALIASES.get(raw, raw)
    return raw if raw in BROWSERS else ""


def browser_name() -> str:
    """The browser to open: --browser, else BROWSER, else chrome (an unknown name → chrome, with a warning)."""
    if _override:
        return _override
    raw = _setting("BROWSER", "chrome")
    name = normalize(raw)
    if not name:
        log.warning(f"[Browser] ⚠️  BROWSER={raw!r} isn't one of {', '.join(BROWSERS)}: using chrome")
        return "chrome"
    return name


def _on(key: str, default: bool) -> bool:
    return _setting(key, "true" if default else "false").strip().lower() in ("1", "true", "yes", "on")


def low_memory() -> bool:
    return _on("BROWSER_LOW_MEMORY", True)


def block_images() -> bool:
    return _on("BROWSER_BLOCK_IMAGES", False)


def brave_path() -> str:
    """Brave's program file: the usual install places on Windows, macOS and Linux ('' when not found)."""
    found = [os.path.join(os.environ.get(base, ""), "BraveSoftware", "Brave-Browser", "Application", "brave.exe")
             for base in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(base)]
    found += ["/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"]
    found += [p for p in (shutil.which("brave-browser"), shutil.which("brave")) if p]
    return next((p for p in found if os.path.isfile(p)), "")


def choices(name: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    """(label, launch options) to try in order: the chosen browser, then Playwright's Chromium."""
    name = name or browser_name()
    own = _setting("BROWSER_PATH", "").strip().strip('"')
    tries: list[tuple[str, dict[str, Any]]] = []
    if own and not os.path.isfile(own):
        log.warning(f"[Browser] ⚠️  BROWSER_PATH points at no file: {own} (looking for {_NAMES[name]} as usual)")
        own = ""
    if own:
        tries.append((_NAMES.get(name, "your browser"), {"executable_path": own}))
    elif name in ("chrome", "msedge"):
        tries.append((_NAMES[name], {"channel": name}))
    elif name == "brave":
        path = brave_path()
        if path:
            tries.append(("Brave", {"executable_path": path}))
        else:
            log.warning("[Browser] ⚠️  Brave isn't installed where it usually is: set BROWSER_PATH to brave.exe. "
                        "Using Chromium for now")
    tries.append(("Chromium", {}))
    return tries


def profile_dir(base: str, name: str | None = None) -> str:
    """A saved profile folder per browser: Chrome keeps `base` (the existing logins), others get `base_<name>`."""
    name = name or browser_name()
    return base if name == "chrome" or not base else f"{base.rstrip(os.sep + '/')}_{name}"


def args_for(args: list[str] | None = None) -> list[str]:
    """The caller's switches plus the low-memory ones (BROWSER_LOW_MEMORY), each once."""
    out = list(args or [])
    if low_memory():
        out += [a for a in LOW_MEMORY_ARGS if a not in out]
    return out


def launch_persistent(playwright, base_dir: str, tag: str = "[Browser]", **kwargs):
    """A saved-profile browser (cookies, logins and passed checks kept). Returns (context, label, folder).
    kwargs = Playwright's launch_persistent_context options (headless, args, locale…)."""
    folder = profile_dir(base_dir)
    os.makedirs(folder, exist_ok=True)
    kwargs = {**kwargs, "args": args_for(kwargs.get("args"))}
    last: Exception | None = None
    for label, extra in choices():
        try:
            context = playwright.chromium.launch_persistent_context(user_data_dir=folder, **kwargs, **extra)
            _said(tag, label, folder)
            return context, label, folder
        except Exception as err:
            last = err
    raise last if last else RuntimeError("no browser could start")


def launch_browser(playwright, tag: str = "[Browser]", **kwargs):
    """A fresh browser (no saved profile). Returns (browser, label). kwargs = Playwright's launch options."""
    kwargs = {**kwargs, "args": args_for(kwargs.get("args"))}
    last: Exception | None = None
    for label, extra in choices():
        try:
            browser = playwright.chromium.launch(**kwargs, **extra)
            _said(tag, label, "")
            return browser, label
        except Exception as err:
            last = err
    raise last if last else RuntimeError("no browser could start")


def _said(tag: str, label: str, folder: str) -> None:
    want = _NAMES.get(browser_name(), browser_name())
    note = "" if label == want else f" ({want} couldn't start: BROWSER={browser_name()})"
    lean = ", low-memory" if low_memory() else ""
    where = f", profile {os.path.basename(folder)}" if folder else ""
    log.info(f"{tag} 🌐 {label}{where}{lean}{note}")


def lighten(context, tag: str = "[Browser]") -> bool:
    """BROWSER_BLOCK_IMAGES=true: images and video aren't downloaded in this browser (pages still work; pictures
    are blank). Playwright turns the browser's cache off while it filters requests, so scripts load fresh each
    page: less memory, a little more data. True when it was switched on."""
    if not block_images():
        return False
    heavy = {"image", "media"}

    def handle(route):
        try:
            if route.request.resource_type in heavy:
                route.abort()
            else:
                route.fallback()
        except Exception:
            pass

    try:
        context.route("**/*", handle)
        log.info(f"{tag} 🖼️  Images and video aren't loaded (BROWSER_BLOCK_IMAGES=true)")
        return True
    except Exception:
        return False

