"""Conditions, procedures, activity and sleep: the 002 domains.

Nothing here infers a diagnosis or a duration. A field the source did not
give stays NULL and is rendered as absent, never as zero.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time as dtime

from ..db.connection import tx
from ..domain.timeutil import Stamp, resolve


def _event(con, event_type, stamp: Stamp, *, ended_at_utc=None, subtype=None,
           source_type="user_entered", verification="confirmed", notes=None) -> int:
    cur = con.execute(
        """insert into health_event (event_type,event_subtype,occurred_at_utc,
           ended_at_utc,tz_offset_minutes,tz_name,local_date,local_time,
           source_type,verification_status,notes)
           values (?,?,?,?,?,?,?,?,?,?,?)""",
        (event_type, subtype, stamp.occurred_at_utc, ended_at_utc,
         stamp.tz_offset_minutes, stamp.tz_name, stamp.local_date, stamp.local_time,
         source_type, verification, notes))
    return int(cur.lastrowid)


def _provenance(con, table, rid, *, source_type="user_entered"):
    con.execute(
        """insert into provenance (record_table,record_id,field,change_type,source_type,actor)
           values (?,?,'*','origin',?,'local_user')""", (table, rid, source_type))


# -- conditions --------------------------------------------------------------
def add_condition(con, name, *, onset=None, tz_name="America/Chicago", severity=None,
                  status="active", category=None, code=None, code_system=None,
                  laterality=None, provider=None, facility=None, document_id=None,
                  resolved=None, notes=None, verification_status="confirmed") -> int:
    event_id = None
    if isinstance(onset, date) and not isinstance(onset, datetime):
        # a date-only onset is real history: resolve it at local midnight
        # rather than refusing the entry or inventing a clock time
        onset = datetime.combine(onset, dtime(0, 0))
    if onset is not None:
        stamp = onset if isinstance(onset, Stamp) else resolve(onset, tz_name)
        with tx(con):
            event_id = _event(con, "clinical_fact", stamp, subtype="condition",
                              verification=verification_status, notes=notes)
    with tx(con):
        cur = con.execute(
            """insert into condition (event_id,name,code_system,code,category,
               onset_date,onset_precision,resolved_date,status,severity,laterality,
               provider,facility,document_id,verification_status,notes)
               values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (event_id, name, code_system, code, category,
             onset.date().isoformat() if isinstance(onset, datetime) else
             (onset.isoformat() if isinstance(onset, date) else None),
             "day" if onset is not None else "unknown",
             resolved.isoformat() if isinstance(resolved, date) else resolved,
             status, severity, laterality, provider, facility, document_id,
             verification_status, notes))
        cid = int(cur.lastrowid)
        _provenance(con, "condition", cid)
    return cid


def conditions(con, include_resolved=True):
    sql = ("select * from condition where deleted_at_utc is null"
           " and verification_status <> 'rejected'")
    if not include_resolved:
        sql += " and status in ('active','in_remission','suspected')"
    return con.execute(sql + " order by coalesce(onset_date,'9999') desc").fetchall()


# -- procedures --------------------------------------------------------------
def add_procedure(con, name, when, tz_name="America/Chicago", *, category=None,
                  facility=None, provider=None, body_site=None, findings=None,
                  outcome=None, document_id=None, notes=None,
                  verification_status="confirmed") -> int:
    stamp = when if isinstance(when, Stamp) else resolve(when, tz_name)
    with tx(con):
        eid = _event(con, "clinical_fact", stamp, subtype=category or "procedure",
                     verification=verification_status, notes=notes)
        cur = con.execute(
            """insert into procedure (event_id,name,category,facility,provider,
               body_site,findings_text,outcome_text,document_id,verification_status,notes)
               values (?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, name, category, facility, provider, body_site, findings, outcome,
             document_id, verification_status, notes))
        pid = int(cur.lastrowid)
        _provenance(con, "procedure", pid)
    return pid


def procedures(con, category=None):
    sql = """select p.*, e.local_date from procedure p
             join health_event e on e.event_id = p.event_id
             where p.deleted_at_utc is null and e.deleted_at_utc is null
               and p.verification_status <> 'rejected'"""
    args: list = []
    if category:
        sql += " and p.category = ?"
        args.append(category)
    return con.execute(sql + " order by e.occurred_at_utc desc", args).fetchall()


def last_procedure(con, category: str):
    return con.execute(
        """select p.name, e.local_date, e.occurred_at_utc from procedure p
           join health_event e on e.event_id = p.event_id
           where p.category = ? and p.deleted_at_utc is null
             and p.verification_status <> 'rejected'
           order by e.occurred_at_utc desc limit 1""", (category,)).fetchone()


# -- activity ----------------------------------------------------------------
def log_activity(con, activity_type, start, tz_name="America/Chicago", *, minutes=None,
                 intensity=None, distance_m=None, steps=None, energy_kcal=None,
                 energy_source=None, avg_heart_rate=None, source="user_entered",
                 notes=None, end=None) -> int:
    stamp = start if isinstance(start, Stamp) else resolve(start, tz_name)
    ended = None
    if end is not None:
        ended = (end if isinstance(end, Stamp) else resolve(end, tz_name)).occurred_at_utc
    elif minutes and stamp.local_time:
        from datetime import timedelta
        ended = (datetime.fromisoformat(stamp.occurred_at_utc.replace("Z", ""))
                 + timedelta(minutes=minutes)).isoformat() + "Z"
    with tx(con):
        eid = _event(con, "activity", stamp, ended_at_utc=ended, subtype=activity_type,
                     source_type=source, notes=notes)
        cur = con.execute(
            """insert into activity_session (event_id,activity_type,intensity,
               duration_minutes,distance_m,steps,energy_kcal,energy_source,
               avg_heart_rate,source,notes) values (?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, activity_type, intensity, minutes, distance_m, steps, energy_kcal,
             energy_source, avg_heart_rate, source, notes))
        aid = int(cur.lastrowid)
        _provenance(con, "activity_session", aid, source_type=source)
    return eid


def activity_days(con, limit=60):
    return con.execute("select * from v_activity_daily order by local_date desc limit ?",
                       (limit,)).fetchall()


# -- sleep -------------------------------------------------------------------
def log_sleep(con, bed, wake, tz_name="America/Chicago", *, minutes_asleep=None,
              minutes_in_bed=None, quality=None, awakenings=None, kind="night",
              source="user_entered", stages=None, notes=None) -> int:
    bed_s = bed if isinstance(bed, Stamp) else resolve(bed, tz_name)
    wake_s = wake if isinstance(wake, Stamp) else resolve(wake, tz_name)
    if wake_s.occurred_at_utc <= bed_s.occurred_at_utc:
        raise ValueError("wake time must be after bedtime")
    with tx(con):
        eid = _event(con, "sleep", bed_s, ended_at_utc=wake_s.occurred_at_utc,
                     subtype=kind, source_type=source, notes=notes)
        cur = con.execute(
            """insert into sleep_record (event_id,sleep_kind,wake_local_date,
               minutes_asleep,minutes_in_bed,awakenings,quality,stages_json,
               source,notes)
               values (?,?,?,?,?,?,?,?,?,?)""",
            (eid, kind, wake_s.local_date, minutes_asleep, minutes_in_bed,
             awakenings, quality, json.dumps(stages) if stages else None,
             source, notes))
        sid = int(cur.lastrowid)
        _provenance(con, "sleep_record", sid, source_type=source)
    return eid


def sleep_nights(con, limit=60):
    return con.execute(
        """select s.*, coalesce(s.wake_local_date, e.local_date) as wake_date,
                  e.local_time as wake_time,
                  e.occurred_at_utc as bed_utc, e.ended_at_utc as wake_utc
           from sleep_record s join health_event e on e.event_id = s.event_id
           where s.deleted_at_utc is null and e.deleted_at_utc is null
           order by e.occurred_at_utc desc limit ?""", (limit,)).fetchall()


# ---------------------------------------------------------------------------
# Reads behind the screens
# ---------------------------------------------------------------------------
def recent_activity(con, limit=200):
    return con.execute(
        """select a.*, e.local_date, e.local_time, e.occurred_at_utc, e.ended_at_utc
           from activity_session a join health_event e on e.event_id = a.event_id
           where a.deleted_at_utc is null and e.deleted_at_utc is null
           order by e.occurred_at_utc desc, a.activity_id desc limit ?""",
        (limit,)).fetchall()


def activity_detail(con, activity_id: int):
    return con.execute(
        """select a.*, e.local_date, e.local_time from activity_session a
           join health_event e on e.event_id = a.event_id
           where a.activity_id = ?""", (activity_id,)).fetchone()


def sleep_days(con):
    return con.execute("select * from v_sleep_daily order by wake_date desc").fetchall()


def sleep_detail(con, sleep_id: int):
    return con.execute(
        """select s.*, coalesce(s.wake_local_date, e.local_date) as wake_date,
                  e.local_time as wake_time, e.occurred_at_utc as bed_utc,
                  e.ended_at_utc as wake_utc
           from sleep_record s join health_event e on e.event_id = s.event_id
           where s.sleep_id = ?""", (sleep_id,)).fetchone()


def clinical_history(con, kind=None):
    sql = "select * from v_clinical_history"
    args = []
    if kind:
        sql += " where kind = ?"
        args.append(kind)
    return con.execute(sql + " order by coalesce(sort_date,'9999') desc", args).fetchall()


def condition_detail(con, condition_id: int):
    return con.execute(
        """select c.*, d.title as document_title from condition c
           left join document d on d.document_id = c.document_id
           where c.condition_id = ? and c.deleted_at_utc is null""",
        (condition_id,)).fetchone()


def procedure_detail(con, procedure_id: int):
    return con.execute(
        """select p.*, e.local_date, d.title as document_title from procedure p
           join health_event e on e.event_id = p.event_id
           left join document d on d.document_id = p.document_id
           where p.procedure_id = ? and p.deleted_at_utc is null""",
        (procedure_id,)).fetchone()
