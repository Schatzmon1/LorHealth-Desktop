"""Phone inbox: a folder on this PC where files from the phone arrive.

The person picks the folder once: their Google Drive or OneDrive folder (which
those programs keep in step with the phone), or Downloads if they use Quick
Share. The app then notices new phone files there and offers to review them.

The app itself still never goes online. It only reads a folder on this disk;
getting the file there is the sync program's job. The file is locked with the
phone passphrase, so the cloud copy is unreadable without it.

Files in the folder are never moved, renamed or deleted: it is the person's
folder. Which files have been dealt with is remembered by their SHA-256 in the
app's settings, so a file is offered once, whatever its name.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import vault

FOLDER_KEY = "phone_inbox"
DONE_KEY = "phone_inbox_done"
PATTERNS = ("lor-phone-*.lhp", "lor-phone-*.lhp.txt", "lor-phone-*.txt")
MAX_BYTES = 50 * 1024 * 1024        # a phone export is far smaller; skip anything odd
KEEP_DONE = 2000                    # remembered file fingerprints

_sha_cache: dict[tuple, str] = {}   # (path, size, mtime) -> sha256


@dataclass
class Found:
    path: Path
    sha: str
    modified: datetime

    @property
    def when(self) -> str:
        return self.modified.strftime("%a %d %b %H:%M")


def folder() -> Path | None:
    p = vault.load_config().get(FOLDER_KEY)
    return Path(p) if p else None


def set_folder(path) -> Path:
    cfg = vault.load_config()
    cfg[FOLDER_KEY] = str(Path(path))
    vault.save_config(cfg)
    return Path(path)


def clear_folder() -> None:
    cfg = vault.load_config()
    cfg.pop(FOLDER_KEY, None)
    vault.save_config(cfg)


def sha_of(path) -> str:
    p = Path(path)
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    if key not in _sha_cache:
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        _sha_cache[key] = h.hexdigest()
    return _sha_cache[key]


def _done() -> set[str]:
    return set(vault.load_config().get(DONE_KEY) or [])


def mark_done(shas) -> None:
    shas = [s for s in shas if s]
    if not shas:
        return
    cfg = vault.load_config()
    done = list(cfg.get(DONE_KEY) or [])
    for s in shas:
        if s not in done:
            done.append(s)
    cfg[DONE_KEY] = done[-KEEP_DONE:]
    vault.save_config(cfg)


LAST_KEY = "phone_last_import_files"


def remember_import(batch: str, shas) -> None:
    """Which inbox files an import covered, so undoing it offers them again."""
    cfg = vault.load_config()
    cfg[LAST_KEY] = {"batch": batch, "shas": [s for s in shas if s]}
    vault.save_config(cfg)


def forget_import(batch: str) -> None:
    cfg = vault.load_config()
    last = cfg.get(LAST_KEY) or {}
    if last.get("batch") != batch:
        return
    undo = set(last.get("shas") or [])
    cfg[DONE_KEY] = [s for s in (cfg.get(DONE_KEY) or []) if s not in undo]
    cfg.pop(LAST_KEY, None)
    vault.save_config(cfg)


def _candidates(root: Path):
    """Phone files in the folder and one level of subfolders (a Drive or
    OneDrive folder often has the file one folder down)."""
    seen: set[Path] = set()
    dirs = [root]
    try:
        dirs += [d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")]
    except OSError:
        pass
    for d in dirs:
        for pattern in PATTERNS:
            try:
                for p in d.glob(pattern):
                    if p not in seen and p.is_file():
                        seen.add(p)
                        yield p
            except OSError:
                continue


def scan(root=None) -> list[Found]:
    """New phone files, newest first. Missing or unreadable folders give []."""
    root = Path(root) if root else folder()
    if root is None or not root.is_dir():
        return []
    done = _done()
    out = []
    for p in _candidates(root):
        try:
            st = p.stat()
            if st.st_size == 0 or st.st_size > MAX_BYTES:
                continue
            sha = sha_of(p)
        except OSError:
            continue                 # still being written, or a cloud placeholder
        if sha in done:
            continue
        out.append(Found(p, sha, datetime.fromtimestamp(st.st_mtime)))
    out.sort(key=lambda f: f.modified, reverse=True)
    # the same file saved twice (Drive and a download) is offered once
    unique, shas = [], set()
    for f in out:
        if f.sha not in shas:
            shas.add(f.sha)
            unique.append(f)
    return unique


def status_text(found: list[Found], root: Path | None) -> str:
    if root is None:
        return "No inbox folder chosen yet."
    if not root.is_dir():
        return f"The inbox folder {root} cannot be found. Choose it again."
    if not found:
        return "No new files from your phone."
    if len(found) == 1:
        return f"1 new file from your phone, saved {found[0].when}."
    return (f"{len(found)} new files from your phone. The newest ({found[0].when}) holds "
            "everything the phone has, so only that one needs importing; the older "
            "ones are marked as done with it.")
