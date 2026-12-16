"""Medications and supplements: dated regimens, honest dose status."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ..db.connection import tx
from ..domain.timeutil import Stamp, fmt_utc, now_utc, resolve, stamp_at


def add_substance(con, name, kind="prescription", **kw) -> int:
    cols = {"kind": kind, "name": name}
    for key in ("generic_name", "strength", "form", "rxcui", "status", "prescriber",
                "pharmacy", "indication", "notes", "discontinued_on"):
        if kw.get(key) is not None:
            cols[key] = kw[key]
    with tx(con):
        cur = con.execute(
            f"insert into substance ({','.join(cols)}) values ({','.join('?' * len(cols))})",
            tuple(cols.values()))
        sid = int(cur.lastrowid)
        con.execute(
            """insert into provenance (record_table,record_id,field,change_type,source_type,actor)
               values ('substance',?,'*','origin','user_entered','local_user')""", (sid,))
    return sid


def start_regimen(con, substance_id: int, *, dose_amount=None, dose_unit=None, route=None,
                  schedule_kind="fixed_times", times=None, tz_name="America/Chicago",
                  starts_on=None, interval_hours=None, prn_instructions=None,
                  change_reason=None) -> int:
    """Open a new dated regimen version and close the previous one the day before."""
    starts_on = starts_on or date.today().isoformat()
    if schedule_kind == "fixed_times" and not times:
        raise ValueError("fixed_times regimens need at least one local time")
    end_prev = (date.fromisoformat(starts_on) - timedelta(days=1)).isoformat()
    with tx(con):
        prev = con.execute(
            """select regimen_id, starts_on from regimen where substance_id=?
               and superseded_by_regimen_id is null and status='active'""",
            (substance_id,)).fetchall()
        cur = con.execute(
            """insert into regimen (substance_id,dose_amount,dose_unit,route,schedule_kind,
               times_local_json,interval_hours,tz_name,starts_on,status,change_reason,
               prn_instructions) values (?,?,?,?,?,?,?,?,?,'active',?,?)""",
            (substance_id, dose_amount, dose_unit, route, schedule_kind,
             json.dumps(times) if times else None, interval_hours, tz_name,
             starts_on, change_reason, prn_instructions))
        rid = int(cur.lastrowid)
        for row in prev:
            con.execute(
                """update regimen set ends_on=?, status='superseded',
                   superseded_by_regimen_id=? where regimen_id=?""",
                # a version replaced on the day it began ends that same day;
                # materialize_day leaves its slots to the replacement
                (max(end_prev, row["starts_on"]), rid, row["regimen_id"]))
            _retire_slots(con, row["regimen_id"], starts_on,
                          f"regimen replaced by version {rid}")
    return rid


def _retire_slots(con, regimen_id: int, from_date: str, reason: str) -> int:
    """Withdraw unanswered slots a regimen no longer owns (soft delete + audit).

    A slot that was already answered is history and is left alone.
    """
    rows = con.execute(
        """select d.dose_event_id, d.event_id from dose_event d
           join health_event e on e.event_id = d.event_id
           where d.regimen_id=? and d.status='scheduled'
             and d.scheduled_local_date >= ? and e.deleted_at_utc is null""",
        (regimen_id, from_date)).fetchall()
    now = fmt_utc(now_utc())
    for r in rows:
        con.execute("update health_event set deleted_at_utc=? where event_id=?",
                    (now, r["event_id"]))
        con.execute(
            """insert into provenance (record_table,record_id,field,change_type,
               source_type,actor,note) values ('dose_event',?,'*','deletion',
               'calculated','local_user',?)""", (r["dose_event_id"], reason))
    return len(rows)


def stop_regimen(con, regimen_id: int, on_date: str | None = None,
                 reason: str | None = None) -> None:
    """Stop taking a medication on on_date.

    The regimen keeps its row and its history; it ends the day before, and
    slots from on_date onward that were never answered are withdrawn. Doses
    already answered stay as they are.
    """
    on_date = on_date or date.today().isoformat()
    with tx(con):
        row = con.execute("select substance_id, starts_on from regimen "
                          "where regimen_id=?", (regimen_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown regimen {regimen_id}")
        day_before = (date.fromisoformat(on_date) - timedelta(days=1)).isoformat()
        last = max(day_before, row["starts_on"])
        con.execute(
            """update regimen set ends_on=?, status='discontinued',
               change_reason=coalesce(?, change_reason) where regimen_id=?""",
            (last, reason, regimen_id))
        _retire_slots(con, regimen_id, on_date, reason or "medication stopped")
        con.execute(
            """update substance set status='discontinued', discontinued_on=?
               where substance_id=?""", (last, row["substance_id"]))
        con.execute(
            """insert into provenance (record_table,record_id,field,change_type,
               source_type,actor,note) values ('regimen',?,'status','correction',
               'user_entered','local_user',?)""",
            (regimen_id, reason or "medication stopped"))


def current_regimens(con):
    """The regimens being taken now: one row per medication, newest version."""
    return con.execute(
        """select r.regimen_id, r.substance_id, s.name as substance_name,
                  r.dose_amount, r.dose_unit, r.schedule_kind, r.times_local_json,
                  r.interval_hours, r.prn_instructions, r.starts_on, r.tz_name
           from regimen r join substance s on s.substance_id = r.substance_id
           where r.status='active' and r.superseded_by_regimen_id is null
             and s.status='active' and s.deleted_at_utc is null
           order by s.name""").fetchall()


def regimen_on(con, on_date: str, substance_id: int | None = None):
    sql = """select * from v_regimen_span
             where ? between starts_on and coalesce(ends_on,'9999-12-31')
               and substance_id not in (select substance_id from substance
                                        where deleted_at_utc is not null)"""
    args: list = [on_date]
    if substance_id is not None:
        sql += " and substance_id=?"
        args.append(substance_id)
    return con.execute(sql + " order by substance_name", args).fetchall()


def materialize_day(con, on_date: str) -> list[int]:
    """Create scheduled dose slots for one local day. Idempotent by unique slot."""
    created: list[int] = []
    regimens = con.execute(
        """select v.* from v_regimen_span v
           join substance s on s.substance_id = v.substance_id
           where ? between v.starts_on and coalesce(v.ends_on,'9999-12-31')
             and v.schedule_kind='fixed_times'
             and v.status in ('active','superseded')
             and s.status = 'active' and s.deleted_at_utc is null
             and not exists (select 1 from regimen n
                             where n.regimen_id = v.superseded_by_regimen_id
                               and n.starts_on <= ?)""",
        (on_date, on_date)).fetchall()
    for reg in regimens:
        for t in json.loads(reg["times_local_json"] or "[]"):
            exists = con.execute(
                """select 1 from dose_event where regimen_id=? and
                   scheduled_local_date=? and scheduled_local_time=?""",
                (reg["regimen_id"], on_date, t)).fetchone()
            if exists:
                continue
            stamp = resolve(datetime.fromisoformat(f"{on_date}T{t}"),
                            reg["tz_name"] or "UTC")
            with tx(con):
                cur = con.execute(
                    """insert into health_event (event_type,occurred_at_utc,
                       tz_offset_minutes,tz_name,local_date,local_time,source_type,
                       verification_status) values ('dose',?,?,?,?,?,'calculated','confirmed')""",
                    (stamp.occurred_at_utc, stamp.tz_offset_minutes, stamp.tz_name,
                     stamp.local_date, stamp.local_time))
                eid = int(cur.lastrowid)
                con.execute(
                    """insert into dose_event (event_id,regimen_id,scheduled_local_date,
                       scheduled_local_time,scheduled_at_utc,status)
                       values (?,?,?,?,?,'scheduled')""",
                    (eid, reg["regimen_id"], on_date, t, stamp.occurred_at_utc))
            created.append(eid)
    return created


def log_dose(con, regimen_id: int, when, tz_name: str, *, status="taken",
             scheduled_date=None, scheduled_time=None, amount_taken=None,
             unit_taken=None, skip_reason=None, note=None) -> int:
    if status not in ("taken", "taken_late", "skipped", "unknown", "scheduled"):
        raise ValueError(f"invalid status {status!r}")
    stamp = when if isinstance(when, Stamp) else resolve(when, tz_name)
    taken = stamp.occurred_at_utc if status.startswith("taken") else None
    kind = con.execute("select schedule_kind from regimen where regimen_id=?",
                       (regimen_id,)).fetchone()
    if kind is None:
        raise ValueError(f"unknown regimen_id {regimen_id}")
    is_prn = 1 if kind[0] == "prn" else 0
    with tx(con):
        row = con.execute(
            """select * from dose_event where regimen_id=? and scheduled_local_date=?
               and scheduled_local_time=?""",
            (regimen_id, scheduled_date, scheduled_time)).fetchone()
        before = None
        if row:
            eid, did = row["event_id"], row["dose_event_id"]
            if row["status"] != "scheduled":
                before = {"status": row["status"], "taken_at_utc": row["taken_at_utc"]}
            con.execute(
                """update dose_event set status=?, taken_at_utc=?, amount_taken=?,
                   unit_taken=?, skip_reason=? where dose_event_id=?""",
                (status, taken, amount_taken, unit_taken, skip_reason, did))
        else:
            cur = con.execute(
                """insert into health_event (event_type,occurred_at_utc,tz_offset_minutes,
                   tz_name,local_date,local_time,source_type,verification_status)
                   values ('dose',?,?,?,?,?,'user_entered','confirmed')""",
                (stamp.occurred_at_utc, stamp.tz_offset_minutes, stamp.tz_name,
                 stamp.local_date, stamp.local_time))
            eid = int(cur.lastrowid)
            c2 = con.execute(
                """insert into dose_event (event_id,regimen_id,scheduled_local_date,
                   scheduled_local_time,scheduled_at_utc,is_prn,status,taken_at_utc,
                   amount_taken,unit_taken,skip_reason)
                   values (?,?,?,?,?,?,?,?,?,?,?)""",
                (eid, regimen_id, scheduled_date, scheduled_time,
                 stamp.occurred_at_utc, is_prn, status, taken, amount_taken,
                 unit_taken, skip_reason))
            did = int(c2.lastrowid)
        con.execute(
            """insert into provenance (record_table,record_id,field,change_type,
               source_type,value_before_json,value_after_json,actor,note)
               values ('dose_event',?,'status',?,'user_entered',?,?,'local_user',?)""",
            (did, "correction" if before else "origin",
             json.dumps(before) if before else None,
             json.dumps({"status": status, "taken_at_utc": taken}), note))
    return eid


def pending(con, on_date: str | None = None):
    if on_date:
        return con.execute("""select * from v_dose_pending where scheduled_local_date<=?
                              order by scheduled_local_date, scheduled_local_time""",
                           (on_date,)).fetchall()
    return con.execute("""select * from v_dose_pending
                          order by scheduled_local_date, scheduled_local_time""").fetchall()


# ---------------------------------------------------------------------------
# Reads behind the Medications screen
# ---------------------------------------------------------------------------
def board(con, on_date: str):
    """Every scheduled dose for one local day, with the regimen it came from."""
    return con.execute(
        """select d.dose_event_id, d.event_id, d.regimen_id, d.scheduled_local_date,
                  d.scheduled_local_time, d.scheduled_at_utc, d.status, d.taken_at_utc,
                  d.amount_taken, d.unit_taken, d.skip_reason, d.is_prn,
                  s.name as substance_name, s.strength, s.kind as substance_kind,
                  r.dose_amount, r.dose_unit, r.route
           from dose_event d
           join regimen r on r.regimen_id = d.regimen_id
           join substance s on s.substance_id = r.substance_id
           join health_event e on e.event_id = d.event_id
           where d.scheduled_local_date = ? and e.deleted_at_utc is null
           order by d.scheduled_local_time, s.name""", (on_date,)).fetchall()


def prn_doses(con, on_date: str):
    return con.execute(
        """select d.dose_event_id, d.status, d.taken_at_utc, s.name as substance_name,
                  r.dose_amount, r.dose_unit
           from dose_event d
           join regimen r on r.regimen_id = d.regimen_id
           join substance s on s.substance_id = r.substance_id
           join health_event e on e.event_id = d.event_id
           where d.is_prn = 1 and e.local_date = ? and e.deleted_at_utc is null""",
        (on_date,)).fetchall()


def regimen_history(con, substance_id=None, limit=200):
    """Every version of every regimen, newest first. Nothing is overwritten."""
    sql = """select * from v_regimen_span
             where substance_id not in (select substance_id from substance
                                        where deleted_at_utc is not null)"""
    args = []
    if substance_id is not None:
        sql += " and substance_id = ?"
        args.append(substance_id)
    sql += """ order by substance_name, starts_on desc, regimen_id desc limit ?"""
    args.append(limit)
    return con.execute(sql, args).fetchall()


def active_on(con, on_date: str):
    return con.execute(
        """select * from v_regimen_span
           where ? between starts_on and coalesce(ends_on,'9999-12-31')
             and substance_id not in (select substance_id from substance
                                      where deleted_at_utc is not null)
           order by substance_name""", (on_date,)).fetchall()


def confirm_dose(con, dose_event_id: int, *, status: str = "taken", when=None,
                 tz_name: str | None = None, reason=None) -> int:
    """Answer a scheduled slot. 'taken_late' is derived, never guessed by the caller.

    ``when`` is the moment the dose was taken: an aware datetime (an instant,
    read in the schedule's zone with its real offset, DST included), a naive
    wall-clock datetime in the schedule's zone, or a Stamp. Omitted = now.
    The schedule's own zone wins over ``tz_name``; ``tz_name`` is only the
    fallback for a regimen that has none.
    """
    row = con.execute(
        """select d.regimen_id, d.scheduled_local_date, d.scheduled_local_time,
                  d.scheduled_at_utc, r.tz_name
           from dose_event d join regimen r on r.regimen_id = d.regimen_id
           where d.dose_event_id=?""", (dose_event_id,)).fetchone()
    if row is None:
        raise ValueError(f"unknown dose_event_id {dose_event_id}")
    zone = row["tz_name"] or tz_name or "UTC"
    if when is None:
        when = now_utc()
    if isinstance(when, Stamp):
        stamp = when
    elif isinstance(when, datetime) and when.tzinfo is not None:
        stamp = stamp_at(when, zone)
    else:
        stamp = resolve(when, zone)
    if status == "taken" and row["scheduled_at_utc"] \
            and stamp.occurred_at_utc > row["scheduled_at_utc"]:
        status = "taken_late"
    return log_dose(con, row["regimen_id"], stamp, zone, status=status,
                    scheduled_date=row["scheduled_local_date"],
                    scheduled_time=row["scheduled_local_time"],
                    skip_reason=reason)


def due_counts(con, on_date: str) -> dict:
    rows = board(con, on_date)
    counts = {"due": 0, "taken": 0, "skipped": 0, "unknown": 0}
    for r in rows:
        if r["status"] == "scheduled":
            counts["due"] += 1
        elif r["status"] in ("taken", "taken_late"):
            counts["taken"] += 1
        elif r["status"] == "skipped":
            counts["skipped"] += 1
        else:
            counts["unknown"] += 1
    return counts
