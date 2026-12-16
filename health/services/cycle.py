"""Reproductive health: daily cycle entries, and the figures worked out from them.

Nothing here predicts fertility or gives advice. A period is a run of logged
days with flow; a cycle is the gap between two period starts. Every figure is
arithmetic on what was logged, and says how many cycles it rests on.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time as dtime, timedelta

from ..db.connection import tx
from ..domain.timeutil import fmt_utc, now_utc, resolve
from . import modules as MOD
from .clinical import _event, _provenance

MODULE = "womens_health"
FLOWS = ["none", "spotting", "light", "medium", "heavy"]
#: spotting is logged but does not start or extend a period
BLEEDING = {"light", "medium", "heavy"}
SYMPTOMS = ["Cramps", "Headache", "Bloating", "Breast tenderness", "Back pain",
            "Mood changes", "Fatigue", "Hot flashes", "Night sweats"]
#: flow days this close together belong to the same period
SAME_PERIOD_GAP = 3
#: a start-to-start gap outside this range is shown but kept out of the
#: average: it more likely means days were not logged than a real cycle
PLAUSIBLE_CYCLE = (15, 60)


def is_on(con) -> bool:
    return MOD.enabled(con, MODULE)


def turn_on(con) -> None:
    """On for tracking only. Printing it in a report is a separate tick."""
    MOD.set_module(con, MODULE, True)
    MOD.set_in_reports(con, MODULE, False)


def turn_off(con) -> None:
    """Entries are kept, hidden, and stay out of every report."""
    MOD.set_module(con, MODULE, False)


def _iso(day) -> str:
    return day.isoformat() if isinstance(day, date) else str(day)


def entry_on(con, day):
    return con.execute(
        """select c.*, e.local_date from cycle_entry c
           join health_event e on e.event_id = c.event_id
           where e.local_date = ? and c.deleted_at_utc is null
             and e.deleted_at_utc is null""", (_iso(day),)).fetchone()


def log_entry(con, day: date, tz_name="America/Chicago", *, flow=None,
              symptoms=(), notes=None) -> int:
    """Save the entry for a day. A second save for the same day replaces the
    first and leaves a correction in the audit trail."""
    if flow is not None and flow not in FLOWS:
        raise ValueError(f"unknown flow {flow!r}")
    symptoms = [s.strip() for s in symptoms if s and s.strip()]
    notes = (notes or "").strip() or None
    if flow is None and not symptoms and not notes:
        raise ValueError("nothing to save: choose a flow, a symptom or add a note")
    packed = json.dumps(symptoms)
    old = entry_on(con, day)
    with tx(con):
        if old is not None:
            before = {"flow": old["flow"], "symptoms": json.loads(old["symptoms_json"]),
                      "notes": old["notes"]}
            con.execute(
                """update cycle_entry set flow=?, symptoms_json=?, notes=?,
                   updated_at_utc=? where cycle_entry_id=?""",
                (flow, packed, notes, fmt_utc(now_utc()), old["cycle_entry_id"]))
            con.execute("update health_event set event_subtype=? where event_id=?",
                        (flow, old["event_id"]))
            con.execute(
                """insert into provenance (record_table,record_id,field,change_type,
                   source_type,actor,value_before_json,value_after_json)
                   values ('health_event',?,'cycle_entry','correction','user_entered',
                           'local_user',?,?)""",
                (old["event_id"], json.dumps(before),
                 json.dumps({"flow": flow, "symptoms": symptoms, "notes": notes})))
            return int(old["cycle_entry_id"])
        stamp = resolve(datetime.combine(day, dtime(12, 0)), tz_name)
        eid = _event(con, "reproductive", stamp, subtype=flow)
        cur = con.execute(
            "insert into cycle_entry (event_id,flow,symptoms_json,notes) values (?,?,?,?)",
            (eid, flow, packed, notes))
        _provenance(con, "health_event", eid)
        return int(cur.lastrowid)


def remove_entry(con, cycle_entry_id: int) -> None:
    row = con.execute("select event_id from cycle_entry where cycle_entry_id=?",
                      (cycle_entry_id,)).fetchone()
    if row is None:
        return
    stamp = fmt_utc(now_utc())
    with tx(con):
        con.execute("update cycle_entry set deleted_at_utc=? where cycle_entry_id=?",
                    (stamp, cycle_entry_id))
        con.execute("update health_event set deleted_at_utc=? where event_id=?",
                    (stamp, row["event_id"]))
        con.execute(
            """insert into provenance (record_table,record_id,field,change_type,
               source_type,actor,note)
               values ('health_event',?,'*','deletion','user_entered','local_user',
                       'cycle entry removed by the user')""", (row["event_id"],))


def entries(con, start=None, end=None, limit=None) -> list[dict]:
    sql = """select c.cycle_entry_id, c.event_id, c.flow, c.symptoms_json, c.notes,
                    e.local_date
             from cycle_entry c join health_event e on e.event_id = c.event_id
             where c.deleted_at_utc is null and e.deleted_at_utc is null"""
    args: list = []
    if start:
        sql += " and e.local_date >= ?"
        args.append(_iso(start))
    if end:
        sql += " and e.local_date <= ?"
        args.append(_iso(end))
    sql += " order by e.local_date desc"
    if limit:
        sql += f" limit {int(limit)}"
    out = []
    for r in con.execute(sql, args).fetchall():
        d = dict(r)
        d["symptoms"] = json.loads(d.pop("symptoms_json") or "[]")
        out.append(d)
    return out


def periods(con, end=None) -> list[dict]:
    """Runs of flow days, oldest first: {"start", "end", "days"} as dates.
    `days` is the count of days actually logged with flow, not end - start."""
    rows = con.execute(
        """select e.local_date from cycle_entry c
           join health_event e on e.event_id = c.event_id
           where c.deleted_at_utc is null and e.deleted_at_utc is null
             and c.flow in ('light','medium','heavy')
           order by e.local_date""").fetchall()
    days = [date.fromisoformat(r["local_date"]) for r in rows]
    if end is not None:
        days = [d for d in days if d <= end]
    out: list[dict] = []
    for d in days:
        if out and (d - out[-1]["end"]).days <= SAME_PERIOD_GAP:
            out[-1]["end"] = d
            out[-1]["days"] += 1
        else:
            out.append({"start": d, "end": d, "days": 1})
    return out


def summary(con, today: date) -> dict:
    """Figures for the screen. Any figure that cannot be supported is None."""
    ps = periods(con, end=today)
    gaps = [(b["start"] - a["start"]).days for a, b in zip(ps, ps[1:])]
    usable = [g for g in gaps if PLAUSIBLE_CYCLE[0] <= g <= PLAUSIBLE_CYCLE[1]][-6:]
    avg = round(sum(usable) / len(usable)) if usable else None
    last = ps[-1] if ps else None
    lengths = [(p["end"] - p["start"]).days + 1 for p in ps
               if p is not last or (today - p["end"]).days > SAME_PERIOD_GAP][-6:]
    nxt = None
    # an estimate needs at least two measured cycles, and is only a date range
    if last and avg and len(usable) >= 2:
        centre = last["start"] + timedelta(days=avg)
        spread = max(2, (max(usable) - min(usable) + 1) // 2)
        nxt = {"earliest": centre - timedelta(days=spread),
               "latest": centre + timedelta(days=spread), "cycles": len(usable)}
    return {
        "periods": ps,
        "last_start": last["start"] if last else None,
        "cycle_day": (today - last["start"]).days + 1 if last else None,
        "avg_cycle": avg, "cycles_used": len(usable),
        "shortest": min(usable) if usable else None,
        "longest": max(usable) if usable else None,
        "avg_period": round(sum(lengths) / len(lengths)) if lengths else None,
        "next": nxt,
    }


def report_rows(con, start: str, end: str) -> dict:
    """What the report prints: periods that began in the range, plus counts."""
    lo, hi = date.fromisoformat(start), date.fromisoformat(end)
    ps = periods(con)
    rows = []
    for i, p in enumerate(ps):
        if lo <= p["start"] <= hi:
            gap = (p["start"] - ps[i - 1]["start"]).days if i else None
            rows.append({"start": p["start"].isoformat(), "end": p["end"].isoformat(),
                         "length": (p["end"] - p["start"]).days + 1,
                         "days_logged": p["days"], "since_previous": gap})
    logged = entries(con, start, end)
    counts: dict[str, int] = {}
    for e in logged:
        for s in e["symptoms"]:
            counts[s] = counts.get(s, 0) + 1
    dates = sorted(e["local_date"] for e in logged)
    return {"periods": rows, "days_logged": len(logged),
            "first_logged": dates[0] if dates else None,
            "last_logged": dates[-1] if dates else None,
            "symptoms": sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))}
