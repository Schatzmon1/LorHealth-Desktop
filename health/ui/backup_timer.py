"""Session checkpoints: a backup that does not need a clean quit.

`closeEvent` is a promise the process can break — a power cut, a kill, a crash,
and no backup is written. So the same verified snapshot runs on a timer while
the window is open.

What the timer deliberately does NOT do:
  * write when nothing changed (a directory of identical files is not a backup)
  * write mid-transaction (VACUUM INTO cannot run inside one)
  * write when the newest snapshot is younger than `min_minutes`
    (an editor open for eight hours must not produce 480 snapshots)
  * touch the network or any path other than the backup directory

The Qt object lives here and the policy lives in the service layer, so the
service layer stays importable without Qt.
"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..services import maintenance

#: how often the policy is consulted (cheap: two stat calls and a counter read)
TICK_MS = 60_000
#: minimum spacing between checkpoints during active editing
MIN_MINUTES = 30
#: snapshots retained; 48 × 30 min covers a full day of active use
KEEP = 48


class BackupTimer(QObject):
    """Writes verified checkpoints while the app stays open."""

    written = Signal(dict)
    skipped = Signal(dict)
    failed = Signal(dict)

    def __init__(self, con, directory=None, tick_ms: int = TICK_MS,
                 min_minutes: float = MIN_MINUTES, keep: int = KEEP,
                 parent=None):
        super().__init__(parent)
        self.con = con
        self.directory = Path(directory) if directory else None
        self.min_minutes = min_minutes
        self.keep = keep
        self._changes = con.total_changes
        self._last_path: str | None = None
        self._last_attempt = 0.0
        self.writes = 0
        self.skips = 0

        self.timer = QTimer(self)
        self.timer.setInterval(max(250, tick_ms))
        self.timer.timeout.connect(self.tick)

    # -- lifecycle ------------------------------------------------------
    def start(self) -> None:
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()

    @property
    def running(self) -> bool:
        return self.timer.isActive()

    # -- policy ---------------------------------------------------------
    def tick(self) -> dict:
        return self.checkpoint()

    def checkpoint(self, force: bool = False) -> dict:
        result = self._attempt(force)
        if result["written"]:
            self.writes += 1
            self.written.emit(result)
        elif result["reason"] == "failed":
            self.failed.emit(result)
        else:
            self.skips += 1
            self.skipped.emit(result)
        return result

    def _attempt(self, force: bool) -> dict:
        self._last_attempt = time.time()
        changes = self.con.total_changes

        if not force and changes == self._changes and self._last_path:
            return {"written": False, "reason": "unchanged", "changes": changes,
                    "message": "Nothing changed since the last backup"}

        newest = maintenance.latest_backup(self.directory)
        if not force and newest is not None and self.min_minutes > 0:
            age_min = (time.time() - newest.stat().st_mtime) / 60
            if age_min < self.min_minutes:
                return {"written": False, "reason": "too_soon",
                        "age_minutes": round(age_min, 1),
                        "message": f"Last backup {age_min:.0f} min ago"}

        try:
            result = maintenance.checkpoint(
                self.con, self.directory, keep=self.keep, reason="timer")
        except Exception as exc:  # a failed snapshot is reported, never swallowed
            return {"written": False, "reason": "failed", "error": repr(exc),
                    "message": f"Backup failed: {exc}"}

        if result["written"]:
            self._changes = changes
            self._last_path = result["path"]
        return result


def status_line(result: dict) -> str:
    """One honest line for the status strip."""
    if result["written"]:
        return result["message"]
    if result["reason"] == "empty":
        return "No records yet — nothing to back up"
    if result["reason"] == "transaction":
        return "Backup deferred — a write was in progress"
    if result["reason"] == "too_soon":
        return f"Backup recent ({result['age_minutes']:.0f} min ago)"
    return result.get("message", "Backup skipped")
