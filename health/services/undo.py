"""Session undo — a visible correction, not a hidden rollback.

Undo writes the same provenance rows any other correction would, so a reverted
record is *visibly* reverted rather than silently absent. Nothing here bypasses
the service layer or the audit trail.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from ..db.connection import tx


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@dataclass
class UndoAction:
    """One reversible write. `run()` returns a human sentence for the status strip."""

    label: str
    run: Callable[[], str]
    seconds: int = 10


def meal_undo(con, event_id: int, description: str) -> UndoAction:
    """Void a logged meal. The items survive; the event is flagged deleted."""

    def _run() -> str:
        with tx(con):
            row = con.execute(
                "select deleted_at_utc from health_event where event_id=?",
                (event_id,)).fetchone()
            if row is None:
                return "That meal is already gone"
            if row["deleted_at_utc"] is not None:
                return "That meal was already removed"
            con.execute(
                "update health_event set deleted_at_utc=? where event_id=?",
                (_now(), event_id))
            con.execute(
                """insert into provenance (record_table,record_id,field,change_type,
                   source_type,value_before_json,value_after_json,actor,note)
                   values ('health_event',?,'deleted_at_utc','deletion','user_entered',
                           'null',?,?, 'undo')""",
                (event_id, f'"{_now()}"', "local_user"))
        return f"Removed {description} · the entry stays in the audit log"

    return UndoAction(label=f"Undo {description}", run=_run)


def dose_undo(con, dose_event_id: int, prior: dict, description: str) -> UndoAction:
    """Restore a dose slot to the status it had before the last change."""

    def _run() -> str:
        with tx(con):
            row = con.execute(
                """select status, taken_at_utc, amount_taken, unit_taken, skip_reason
                   from dose_event where dose_event_id=?""",
                (dose_event_id,)).fetchone()
            if row is None:
                return "That dose no longer exists"
            con.execute(
                """update dose_event set status=?, taken_at_utc=?, amount_taken=?,
                   unit_taken=?, skip_reason=? where dose_event_id=?""",
                (prior["status"], prior["taken_at_utc"], prior["amount_taken"],
                 prior["unit_taken"], prior["skip_reason"], dose_event_id))
            con.execute(
                """insert into provenance (record_table,record_id,field,change_type,
                   source_type,value_before_json,value_after_json,actor,note)
                   values ('dose_event',?,'status','correction','user_entered',?,?,?,'undo')""",
                (dose_event_id, f'"{row["status"]}"', f'"{prior["status"]}"', "local_user"))
        was = prior["status"].replace("_", " ")
        return f"{description} returned to “{was}” · correction recorded"

    return UndoAction(label=f"Undo {description}", run=_run)


def snapshot_dose(con, dose_event_id: int) -> dict:
    row = con.execute(
        """select status, taken_at_utc, amount_taken, unit_taken, skip_reason
           from dose_event where dose_event_id=?""", (dose_event_id,)).fetchone()
    return {k: row[k] for k in ("status", "taken_at_utc", "amount_taken",
                                "unit_taken", "skip_reason")} if row else {}
