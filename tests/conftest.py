"""Every test in this suite runs with outbound networking blocked.

Installing the guard here rather than in one test means the whole application —
parsing, logging, meds, search, backup, encrypted copies, PDF, UI — is proven to
work with the network unreachable, and any future code that reaches out fails
the suite instead of shipping.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from health import guard

guard.install()


@pytest.fixture(scope="session")
def network_is_blocked():
    return guard.is_installed()


@pytest.fixture(autouse=True)
def _private_data_dir(tmp_path_factory, monkeypatch):
    """Every test gets its own app data folder, so no test reads or writes the
    real settings (inbox folder, off-machine copies, identity key) of whoever
    runs the suite, and a real setting cannot change a test's result."""
    from health import paths
    d = tmp_path_factory.mktemp("appdata")
    monkeypatch.setattr(paths, "data_dir", lambda: d)
    monkeypatch.setattr(paths, "_person_dir", None)     # nobody chosen yet
    return d
