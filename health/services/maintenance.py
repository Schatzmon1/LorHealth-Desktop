"""Backup/restore with verification, and CSV exports.

Copying a live SQLite file gives you a corrupt backup; VACUUM INTO produces a
consistent snapshot while the app is open.
"""
from __future__ import annotations

import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def backup(con, dest) -> dict:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(f"{dest} already exists; refusing to overwrite")
    con.execute("VACUUM INTO ?", (str(dest),))
    return verify(dest)


def verify(path) -> dict:
    check = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        fk = check.execute("PRAGMA foreign_key_check").fetchall()
        tables = check.execute(
            "select count(*) from sqlite_master where type='table'").fetchone()[0]
        events = check.execute("select count(*) from health_event").fetchone()[0]
        version = check.execute("PRAGMA user_version").fetchone()[0]
    finally:
        check.close()
    return {"path": str(path), "integrity": integrity, "fk_violations": len(fk),
            "tables": tables, "events": events, "user_version": version,
            "ok": integrity == "ok" and not fk,
            "verified_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}


def restore(backup_path, target_path) -> dict:
    """Copy a verified backup over the target. The backup itself is never
    consumed: a restore that goes wrong must still have its source to retry."""
    Path(target_path).parent.mkdir(parents=True, exist_ok=True)
    report = verify(backup_path)
    if not report["ok"]:
        raise RuntimeError(f"refusing to restore an invalid backup: {report}")
    target = Path(target_path)
    if target.exists():
        side = target.with_suffix(target.suffix + ".pre-restore")
        if side.exists():
            side = target.with_suffix(
                target.suffix + f".pre-restore-{datetime.now():%Y%m%dT%H%M%S}")
        target.replace(side)
        report["previous_moved_to"] = str(side)
    # stale WAL/SHM files from the old database would be replayed onto the
    # restored file; they belong to the copy that was just moved aside
    for suffix in ("-wal", "-shm"):
        Path(str(target) + suffix).unlink(missing_ok=True)
    src = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    after = verify(target)
    if not after["ok"]:
        raise RuntimeError(f"restored copy failed verification: {after}")
    report["restored_to"] = str(target)
    return report


def write_csv(rows, path, header=None) -> int:
    """UTF-8 with BOM so Excel opens non-ASCII names correctly."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return 0
    cols = header or list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row))
    return len(rows)


# ---------------------------------------------------------------------------
# Backup policy. The rail reads the same functions the quit hook writes with, so
# "Backup today" in the UI and the file on disk cannot disagree.
# ---------------------------------------------------------------------------
DEFAULT_BACKUP_DIR_NAME = ("PersonalHealth", "backups")
PATTERN = "health-*.db"


def backup_dir() -> Path:
    return Path.home().joinpath(*DEFAULT_BACKUP_DIR_NAME)


def backups(directory=None) -> list[Path]:
    d = Path(directory) if directory else backup_dir()
    if not d.is_dir():
        return []
    return sorted(d.glob(PATTERN), key=lambda p: p.name)


def latest_backup(directory=None) -> Path | None:
    found = backups(directory)
    return found[-1] if found else None


def backup_age_text(directory=None) -> str:
    """'Backup today' / 'Backup 3 days ago' — real mtimes, no placeholder."""
    newest = latest_backup(directory)
    if newest is None:
        return "No backup yet"
    made = datetime.fromtimestamp(newest.stat().st_mtime).date()
    days = (datetime.now().date() - made).days
    if days <= 0:
        return "Backup today"
    if days == 1:
        return "Backup yesterday"
    return f"Backup {days} days ago"


def prune(directory, keep: int = 14) -> list[str]:
    """Keep the newest `keep` snapshots. Returns the names removed."""
    found = backups(directory)
    if len(found) <= keep:
        return []
    removed = []
    for old in found[: len(found) - keep]:
        old.unlink(missing_ok=True)
        removed.append(old.name)
    return removed


def _new_snapshot_path(directory: Path) -> Path:
    """A name that cannot collide with an existing good snapshot."""
    stamp = datetime.now().strftime("%Y-%m-%dT%H%M%S")
    dest = Path(directory) / f"health-{stamp}.db"
    n = 1
    while dest.exists():
        dest = Path(directory) / f"health-{stamp}-{n}.db"
        n += 1
    return dest


def checkpoint(con, directory=None, keep: int = 48, reason: str = "timer") -> dict:
    """Write one verified snapshot now, if it is safe to do so.

    Safe means: no open transaction (VACUUM INTO cannot run inside one) and at
    least one record to protect. Used by both the in-session timer and any
    caller that wants a snapshot without going through the age policy.
    """
    if con.in_transaction:
        return {"written": False, "reason": "transaction", "reason_detail": reason,
                "message": "A write was in progress; checkpoint deferred"}

    events = con.execute("select count(*) from health_event").fetchone()[0]
    if events == 0:
        return {"written": False, "reason": "empty", "events": 0,
                "message": "No records yet — nothing to back up"}

    d = Path(directory) if directory else backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    dest = _new_snapshot_path(d)
    report = backup(con, dest)              # VACUUM INTO + verification
    return {
        "written": True,
        "reason": reason,
        "path": str(dest),
        "report": report,
        "pruned": prune(d, keep),
        "message": (f"Backup written · {report['events']} events · "
                    f"integrity {report['integrity']}"),
    }


def backup_on_quit(con, directory=None, keep: int = 14,
                   min_hours: float = 20.0) -> dict:
    """Write one verified snapshot if the newest one is stale.

    Deliberately not "a backup on every quit": twenty snapshots a day is not a
    backup policy, it is a directory of near-identical copies. One per day,
    verified, pruned to `keep`.
    """
    d = Path(directory) if directory else backup_dir()
    events = con.execute("select count(*) from health_event").fetchone()[0]
    if events == 0:
        return {"written": False, "reason": "empty", "events": 0,
                "message": "No records yet — nothing to back up"}

    newest = latest_backup(d)
    if newest is not None:
        age_h = (datetime.now().timestamp() - newest.stat().st_mtime) / 3600
        if age_h < min_hours:
            return {"written": False, "reason": "recent", "path": str(newest),
                    "age_hours": round(age_h, 1),
                    "message": f"Backup from {backup_age_text(d).lower()} is still current"}

    d.mkdir(parents=True, exist_ok=True)
    dest = _new_snapshot_path(d)              # never overwrite a good snapshot
    report = backup(con, dest)                # VACUUM INTO + integrity_check
    removed = prune(d, keep)
    return {
        "written": True,
        "path": str(dest),
        "report": report,
        "pruned": removed,
        "message": (f"Backup written · {report['events']} events · "
                    f"integrity {report['integrity']}"),
    }
