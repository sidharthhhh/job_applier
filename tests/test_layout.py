"""
Project layout: engine/ (shared product code) never imports personal/ (the bots that use your own logins),
except engine/cli.py, which routes to them; nothing imports the old top-level names; and `job-applier` accepts
every flag the platform commands accept.
"""

import argparse
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OLD_NAMES = {"config", "applog", "ai", "mailer", "company_intel", "remote_radar", "scraper", "database",
             "naukri", "wellfound", "main"}


def _absolute_imports(path: Path) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.lineno, node.module))
    return found


def _python_files(*folders: str) -> list[Path]:
    return [p for folder in folders for p in (ROOT / folder).rglob("*.py") if "__pycache__" not in p.parts]


def test_engine_never_imports_personal():
    bad = [f"{p.relative_to(ROOT)}:{line} imports {mod}"
           for p in _python_files("engine") if p != ROOT / "engine" / "cli.py"
           for line, mod in _absolute_imports(p) if mod.split(".")[0] == "personal"]
    assert not bad, "\n".join(bad)


def test_nothing_imports_the_old_top_level_names():
    files = [*_python_files("engine", "personal", "scripts", "tests"), ROOT / "main.py"]
    bad = [f"{p.relative_to(ROOT)}:{line} imports {mod}"
           for p in files for line, mod in _absolute_imports(p) if mod.split(".")[0] in OLD_NAMES]
    assert not bad, "\n".join(bad)


def test_no_module_hides_a_standard_library_module():
    """`python engine/research/main.py` puts engine/research/ first on sys.path: an http.py there broke requests."""
    import sys

    bad = [str(p.relative_to(ROOT)) for p in _python_files("engine", "personal", "scripts")
           if p.stem in sys.stdlib_module_names]
    assert not bad, bad


def _options(parse_args, monkeypatch) -> dict[str, str]:
    """{option string: dest} of the parser that parse_args() builds."""
    with monkeypatch.context() as m:
        m.setattr(argparse.ArgumentParser, "parse_args", lambda self, *a, **k: self)
        parser = parse_args([])
    return {opt: action.dest for action in parser._actions for opt in action.option_strings}


@pytest.mark.parametrize("module", ["personal.naukri.main", "personal.wellfound.main",
                                    "engine.discovery.main", "engine.research.main"])
def test_job_applier_accepts_every_platform_flag(module, monkeypatch):
    """`python -m <platform>.main --x` and `job-applier --<platform> --x` must mean the same thing."""
    import importlib

    import engine.cli

    platform = _options(importlib.import_module(module).parse_args, monkeypatch)
    cli = _options(engine.cli.parse_args, monkeypatch)
    missing = sorted(opt for opt in platform if opt not in cli)
    assert not missing, f"job-applier lacks {module} flags: {missing}"
    assert {opt: cli[opt] for opt in platform} == platform      # same argument name, so args.<name> works
