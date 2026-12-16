"""Guard the PyInstaller spec against excluding something the app really imports.

The v4 .exe showed "No module named 'unittest'" the moment a chart was drawn:
matplotlib imports unittest at import time (through pyparsing.testing), and the
spec listed "unittest" under excludes. This test blocks exactly the modules the
spec excludes, then imports the app's runtime modules — reproducing the frozen
environment — so re-adding a needed module to excludes fails the build here, not
on the user's machine.
"""
import importlib
import re
import sys
from pathlib import Path

import pytest

SPEC = Path(__file__).resolve().parent.parent / "packaging" / "personal_health.spec"

#: modules imported when the real app runs (charts, PDF, phone sync, UI).
RUNTIME_MODULES = [
    "health.reporting.charts",       # matplotlib -> pyparsing -> unittest
    "health.reporting.report",
    "health.reporting.pdf",
    "health.services.phone_sync",
    "health.services.foodpack",
    "health.ui.app",
    "health.ui.reports",             # Qt PDF preview + printing
    "health.reporting.patterns_export",
    "health.services.dictation",
    "health.ui.dictation",
    "health.services.vault",
    "health.analytics.exposure",
]


def spec_excludes():
    text = SPEC.read_text()
    m = re.search(r"excludes=\[(.*?)\]", text, re.S)
    assert m, "excludes list not found in the spec"
    return re.findall(r'"([^"]+)"', m.group(1))


def test_unittest_is_not_excluded():
    # matplotlib needs it; see the comment in the spec.
    assert "unittest" not in spec_excludes()


def test_app_imports_with_every_excluded_module_blocked():
    excluded = spec_excludes()

    class Block:
        def find_spec(self, name, path=None, target=None):
            top = name.split(".")[0]
            if name in excluded or (top in excluded and name.startswith(top + ".")):
                raise ModuleNotFoundError(f"No module named '{name}'")
            return None

    for name in list(sys.modules):
        if any(name == e or name.startswith(e + ".") for e in excluded):
            del sys.modules[name]
    finder = Block()
    sys.meta_path.insert(0, finder)
    try:
        for mod in RUNTIME_MODULES:
            try:
                importlib.import_module(mod)
            except ModuleNotFoundError as exc:
                pytest.fail(f"{mod} needs '{exc.name}', which the spec excludes — "
                            f"the frozen .exe would crash. Remove it from excludes.")
    finally:
        sys.meta_path.remove(finder)
