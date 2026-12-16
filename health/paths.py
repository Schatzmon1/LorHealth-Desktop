"""Where the application keeps its files. No Qt, no I/O on import.

Data locations follow each platform's convention:

    Windows   %LOCALAPPDATA%\\PersonalHealth
    macOS     ~/Library/Application Support/PersonalHealth
    Linux     $XDG_DATA_HOME/PersonalHealth  (~/.local/share/PersonalHealth)

Everything the app writes lives under that one folder: the database, its WAL
files, local backups, and the off-machine copy settings and identity key.

With more than one person, each has a folder of their own (see
services/people.py). The first person's folder is the data folder itself, so
records made before people existed stay exactly where they were.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "PersonalHealth"


_person_dir: Path | None = None


def person_dir() -> Path:
    """The folder of the person whose records are open: their database,
    backups and settings. The data folder itself until a person is chosen."""
    return _person_dir if _person_dir is not None else data_dir()


def set_person_dir(path) -> None:
    global _person_dir
    _person_dir = Path(path) if path is not None else None
