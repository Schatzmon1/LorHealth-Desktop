"""People: more than one person's records on one PC, kept apart.

Each person has a folder of their own holding their database, its backups and
their settings (phone passphrase, inbox folder, off-machine copies). The first
person's folder is the data folder itself, so records made before people
existed are not moved. Others live in <data folder>/people/<id>/.

The list is a small JSON file in the data folder. Deleting a person removes
their folder; by default a final copy of their database is kept first in
<data folder>/deleted people/, so a mistake can be undone.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import paths

REGISTRY = "people.json"
FIRST_ID = "main"
DELETED_DIR = "deleted people"
# what the first person owns inside the shared data folder
FIRST_PERSON_FILES = ("health.db", "health.db-wal", "health.db-shm")
FIRST_PERSON_DIRS = ("backups", "vault")


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    rel: str                 # folder relative to the data folder; "" = the data folder

    @property
    def folder(self) -> Path:
        return paths.data_dir() / self.rel if self.rel else paths.data_dir()

    @property
    def db_path(self) -> Path:
        return self.folder / "health.db"

    @property
    def backups(self) -> Path:
        return self.folder / "backups"


def _path() -> Path:
    return paths.data_dir() / REGISTRY


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(data.get("people"), list):
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return {"version": 1, "people": [{"id": FIRST_ID, "name": "Me", "dir": ""}],
            "last": FIRST_ID}


def _save(data: dict) -> None:
    d = paths.data_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, _path())


def everyone() -> list[Person]:
    return [Person(p["id"], p["name"], p.get("dir", "")) for p in _load()["people"]]


def get(pid: str) -> Person | None:
    return next((p for p in everyone() if p.id == pid), None)


def last_used() -> Person:
    data = _load()
    people = everyone()
    return next((p for p in people if p.id == data.get("last")), people[0])


def set_last(pid: str) -> None:
    data = _load()
    if any(p["id"] == pid for p in data["people"]):
        data["last"] = pid
        _save(data)


def _clean(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("a person needs a name")
    if len(name) > 40:
        raise ValueError("keep the name under 40 letters")
    return name


def _taken(data: dict, name: str, but: str | None = None) -> bool:
    return any(p["name"].lower() == name.lower() and p["id"] != but
               for p in data["people"])


def add(name: str) -> Person:
    """A new person with an empty record. Their folder is made now; the
    database is created when their records are first opened."""
    data = _load()
    name = _clean(name)
    if _taken(data, name):
        raise ValueError(f"there is already someone called {name}")
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20] or "person"
    pid = f"{slug}-{secrets.token_hex(3)}"
    rel = f"people/{pid}"
    (paths.data_dir() / rel).mkdir(parents=True, exist_ok=True)
    data["people"].append({"id": pid, "name": name, "dir": rel})
    _save(data)
    return Person(pid, name, rel)


def rename(pid: str, name: str) -> Person:
    data = _load()
    name = _clean(name)
    if _taken(data, name, but=pid):
        raise ValueError(f"there is already someone called {name}")
    for p in data["people"]:
        if p["id"] == pid:
            p["name"] = name
            _save(data)
            return Person(pid, name, p.get("dir", ""))
    raise ValueError("no such person")


def delete(pid: str, *, keep_copy: bool = True, open_now: str | None = None) -> Path | None:
    """Remove a person and their records. Returns where the final copy of their
    database was kept, if one was. Refuses the last person, and the person
    whose records are open."""
    data = _load()
    if len(data["people"]) <= 1:
        raise ValueError("the last person cannot be deleted")
    if pid == open_now:
        raise ValueError("switch to someone else before deleting this person")
    person = get(pid)
    if person is None:
        raise ValueError("no such person")
    kept = None
    if keep_copy and person.db_path.exists():
        out = paths.data_dir() / DELETED_DIR
        out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H%M")
        safe = re.sub(r'[<>:"/\\|?*]', "", person.name)
        kept = out / f"{safe} {stamp}.db"
        src = sqlite3.connect(f"file:{person.db_path}?mode=ro", uri=True)
        dst = sqlite3.connect(kept)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    if person.rel:
        shutil.rmtree(person.folder, ignore_errors=False)
    else:
        root = paths.data_dir()
        for name in FIRST_PERSON_FILES:
            (root / name).unlink(missing_ok=True)
        for name in FIRST_PERSON_DIRS:
            if (root / name).is_dir():
                shutil.rmtree(root / name)
    data["people"] = [p for p in data["people"] if p["id"] != pid]
    if data.get("last") == pid:
        data["last"] = data["people"][0]["id"]
    _save(data)
    return kept


def open_person(person: Person) -> None:
    """Point the app's settings (vault, inbox, phone) at this person's folder."""
    person.folder.mkdir(parents=True, exist_ok=True)
    paths.set_person_dir(person.folder)
    set_last(person.id)
